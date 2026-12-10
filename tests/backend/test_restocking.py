"""
Tests for restocking API endpoints (recommendations and restocking orders).
"""
from datetime import date, datetime, timedelta

import pytest

import main


@pytest.fixture(autouse=True)
def clear_restocking_orders():
    """Restocking orders live in module memory; isolate each test."""
    main.restocking_orders.clear()
    yield
    main.restocking_orders.clear()


TREND_RANK = {"increasing": 0, "stable": 1, "decreasing": 2}


class TestRestockingRecommendations:
    """Test suite for GET /api/restocking/recommendations."""

    def test_get_recommendations(self, client):
        """Test getting recommendations for a budget."""
        response = client.get("/api/restocking/recommendations?budget=20000")
        assert response.status_code == 200

        data = response.json()
        for field in ["budget", "total_cost", "remaining_budget", "full_restock_cost",
                      "max_lead_time_days", "items"]:
            assert field in data
        assert isinstance(data["items"], list)
        assert len(data["items"]) > 0

        item = data["items"][0]
        for field in ["item_sku", "item_name", "trend", "forecasted_demand", "quantity_on_hand",
                      "shortfall", "recommended_quantity", "unit_cost", "line_total",
                      "lead_time_days", "partial"]:
            assert field in item

    def test_recommendations_stay_within_budget(self, client):
        """Test that the recommended total never exceeds the budget."""
        for budget in [0, 50, 1000, 20000, 75000, 1_000_000]:
            data = client.get(f"/api/restocking/recommendations?budget={budget}").json()
            assert data["total_cost"] <= budget + 0.01
            assert abs(data["remaining_budget"] - (budget - data["total_cost"])) < 0.01

    def test_recommendation_totals_calculation(self, client):
        """Test that line totals and the overall total add up."""
        data = client.get("/api/restocking/recommendations?budget=50000").json()

        for item in data["items"]:
            assert item["recommended_quantity"] > 0
            assert item["recommended_quantity"] <= item["shortfall"]
            assert abs(item["line_total"] - item["recommended_quantity"] * item["unit_cost"]) < 0.01
            assert item["partial"] == (item["recommended_quantity"] < item["shortfall"])

        assert abs(data["total_cost"] - sum(i["line_total"] for i in data["items"])) < 0.01
        expected_lead = max((i["lead_time_days"] for i in data["items"]), default=0)
        assert data["max_lead_time_days"] == expected_lead

    def test_recommendations_priority_order(self, client):
        """Test that items are ranked by trend, then by largest shortfall."""
        data = client.get("/api/restocking/recommendations?budget=1000000").json()
        keys = [(TREND_RANK[i["trend"].lower()], -i["shortfall"]) for i in data["items"]]
        assert keys == sorted(keys)

    def test_only_last_item_can_be_partial(self, client):
        """Test the greedy fill: only the final item may be partially bought."""
        data = client.get("/api/restocking/recommendations?budget=20000").json()
        for item in data["items"][:-1]:
            assert item["partial"] is False

    def test_large_budget_covers_full_restock(self, client):
        """Test that a budget at the full restock cost covers every shortfall."""
        full = client.get("/api/restocking/recommendations?budget=0").json()["full_restock_cost"]
        data = client.get(f"/api/restocking/recommendations?budget={full}").json()

        assert abs(data["total_cost"] - full) < 0.01
        assert all(not i["partial"] for i in data["items"])

    def test_items_with_enough_stock_excluded(self, client):
        """Test that forecast items already covered by stock are not recommended."""
        inventory = {i["sku"]: i["quantity_on_hand"] for i in client.get("/api/inventory").json()}
        demand = client.get("/api/demand").json()
        covered = {d["item_sku"] for d in demand
                   if inventory.get(d["item_sku"], 0) >= d["forecasted_demand"]}

        data = client.get("/api/restocking/recommendations?budget=1000000").json()
        recommended = {i["item_sku"] for i in data["items"]}
        assert covered.isdisjoint(recommended)

    def test_zero_budget_returns_no_items(self, client):
        """Test that a zero budget recommends nothing."""
        data = client.get("/api/restocking/recommendations?budget=0").json()
        assert data["items"] == []
        assert data["total_cost"] == 0
        assert data["max_lead_time_days"] == 0
        assert data["full_restock_cost"] > 0

    def test_budget_required(self, client):
        """Test that the budget query param is required."""
        assert client.get("/api/restocking/recommendations").status_code == 422

    def test_negative_budget_rejected(self, client):
        """Test that a negative budget is a validation error."""
        assert client.get("/api/restocking/recommendations?budget=-1").status_code == 422


class TestRestockingOrders:
    """Test suite for /api/restocking-orders."""

    def test_get_restocking_orders_empty(self, client):
        """Test that no orders exist before one is submitted."""
        response = client.get("/api/restocking-orders")
        assert response.status_code == 200
        assert response.json() == []

    def test_create_restocking_order(self, client):
        """Test submitting a restocking order."""
        payload = {"budget": 5000, "items": [{"item_sku": "FLT-405", "quantity": 100},
                                             {"item_sku": "MTR-304", "quantity": 2}]}
        response = client.post("/api/restocking-orders", json=payload)
        assert response.status_code == 201

        order = response.json()
        assert order["id"].startswith("RST-")
        assert order["status"] == "Submitted"
        assert len(order["items"]) == 2
        assert order["budget"] == 5000
        assert abs(order["total_value"] - (100 * 14.20 + 2 * 685.00)) < 0.01

    def test_order_lead_time_is_slowest_item(self, client):
        """Test that order lead time is the max item lead time and sets expected delivery."""
        payload = {"items": [{"item_sku": "FLT-405", "quantity": 10},
                             {"item_sku": "MTR-304", "quantity": 1}]}
        order = client.post("/api/restocking-orders", json=payload).json()

        assert order["lead_time_days"] == max(i["lead_time_days"] for i in order["items"])
        submitted = datetime.fromisoformat(order["submitted_at"]).date()
        expected = date.fromisoformat(order["expected_delivery"])
        assert expected - submitted == timedelta(days=order["lead_time_days"])

    def test_server_prices_order(self, client):
        """Test that prices come from forecast data, not the client."""
        demand = {d["item_sku"]: d for d in client.get("/api/demand").json()}
        payload = {"items": [{"item_sku": "GSK-203", "quantity": 4, "unit_cost": 0.01}]}
        order = client.post("/api/restocking-orders", json=payload).json()

        assert order["items"][0]["unit_cost"] == demand["GSK-203"]["unit_cost"]

    def test_submitted_order_is_listed(self, client):
        """Test that submitted orders are returned, newest first."""
        first = client.post("/api/restocking-orders",
                            json={"items": [{"item_sku": "FLT-405", "quantity": 1}]}).json()
        second = client.post("/api/restocking-orders",
                             json={"items": [{"item_sku": "GSK-203", "quantity": 1}]}).json()

        orders = client.get("/api/restocking-orders").json()
        assert [o["id"] for o in orders] == [second["id"], first["id"]]

    def test_recommendation_can_be_ordered(self, client):
        """Test the end-to-end flow: order exactly what was recommended."""
        rec = client.get("/api/restocking/recommendations?budget=20000").json()
        payload = {"budget": 20000, "items": [
            {"item_sku": i["item_sku"], "quantity": i["recommended_quantity"]} for i in rec["items"]]}
        order = client.post("/api/restocking-orders", json=payload).json()

        assert abs(order["total_value"] - rec["total_cost"]) < 0.01
        assert order["lead_time_days"] == rec["max_lead_time_days"]

    def test_order_over_budget_rejected(self, client):
        """Test that an order costing more than its budget is rejected."""
        payload = {"budget": 100, "items": [{"item_sku": "MTR-304", "quantity": 1}]}
        response = client.post("/api/restocking-orders", json=payload)
        assert response.status_code == 400
        assert "exceeds budget" in response.json()["detail"]
        assert client.get("/api/restocking-orders").json() == []

    def test_unknown_sku_rejected(self, client):
        """Test that an unknown SKU returns 404."""
        payload = {"items": [{"item_sku": "NOPE-999", "quantity": 1}]}
        response = client.post("/api/restocking-orders", json=payload)
        assert response.status_code == 404
        assert "not found" in response.json()["detail"].lower()

    def test_duplicate_sku_rejected(self, client):
        """Test that the same SKU twice in one order is rejected."""
        payload = {"items": [{"item_sku": "FLT-405", "quantity": 1},
                             {"item_sku": "FLT-405", "quantity": 2}]}
        assert client.post("/api/restocking-orders", json=payload).status_code == 400

    @pytest.mark.parametrize("payload", [
        {"items": []},
        {"items": [{"item_sku": "FLT-405", "quantity": 0}]},
        {"items": [{"item_sku": "FLT-405", "quantity": -5}]},
        {"items": [{"item_sku": "FLT-405"}]},
        {"budget": -10, "items": [{"item_sku": "FLT-405", "quantity": 1}]},
    ])
    def test_invalid_payload_rejected(self, client, payload):
        """Test that malformed orders are validation errors."""
        assert client.post("/api/restocking-orders", json=payload).status_code == 422
