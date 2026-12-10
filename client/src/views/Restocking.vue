<script setup>
import { ref, computed, onMounted, onBeforeUnmount } from 'vue'
import { api } from '../api'
import { useI18n } from '../composables/useI18n'
import { formatCurrency, formatCurrencyWithDecimals } from '../utils/currency'

const { t, currentLocale, currentCurrency } = useI18n()

const STEP = 500
const DEFAULT_RATIO = 0.25
const DEBOUNCE_MS = 250

const loading = ref(true)
const refreshing = ref(false)
const error = ref(null)
const recommendation = ref(null)
const sliderMax = ref(0)
const budget = ref(0)

const submitting = ref(false)
const submitError = ref(null)
const placedOrder = ref(null)

let debounceTimer = null
let requestSeq = 0

const items = computed(() => recommendation.value?.items ?? [])
const canPlaceOrder = computed(() => items.value.length > 0 && !submitting.value && !refreshing.value)

const fmt = (amount) => formatCurrency(amount, currentCurrency.value)
const fmtPrice = (amount) => formatCurrencyWithDecimals(amount, currentCurrency.value, 2)

const formatDate = (value) => {
  const date = new Date(value)
  if (!value || isNaN(date.getTime())) return '-'
  return date.toLocaleDateString(currentLocale.value === 'ja' ? 'ja-JP' : 'en-US', {
    year: 'numeric',
    month: 'short',
    day: 'numeric'
  })
}

const fetchRecommendations = async (value) => {
  const seq = ++requestSeq
  refreshing.value = true
  error.value = null
  try {
    const data = await api.getRestockingRecommendations(value)
    if (seq !== requestSeq) return null // a newer request superseded this one
    recommendation.value = data
    return data
  } catch (err) {
    if (seq !== requestSeq) return null
    console.error('Failed to load recommendations:', err)
    error.value = t('restocking.loadError')
    return null
  } finally {
    if (seq === requestSeq) refreshing.value = false
  }
}

const onBudgetInput = () => {
  clearTimeout(debounceTimer)
  debounceTimer = setTimeout(() => fetchRecommendations(budget.value), DEBOUNCE_MS)
}

const init = async () => {
  loading.value = true
  error.value = null
  clearTimeout(debounceTimer)
  try {
    // Initial call just to learn full_restock_cost
    const initial = await api.getRestockingRecommendations(0)
    sliderMax.value = Math.max(STEP, Math.ceil(initial.full_restock_cost / STEP) * STEP)
    budget.value = Math.round((sliderMax.value * DEFAULT_RATIO) / STEP) * STEP
    ++requestSeq
    recommendation.value = initial
    await fetchRecommendations(budget.value)
  } catch (err) {
    console.error('Failed to initialise restocking:', err)
    error.value = t('restocking.loadError')
  } finally {
    loading.value = false
  }
}

const placeOrder = async () => {
  if (!canPlaceOrder.value) return
  submitting.value = true
  submitError.value = null
  placedOrder.value = null
  try {
    placedOrder.value = await api.createRestockingOrder({
      budget: budget.value,
      items: items.value.map(i => ({ item_sku: i.item_sku, quantity: i.recommended_quantity }))
    })
  } catch (err) {
    console.error('Failed to place order:', err)
    const detail = err.response?.data?.detail
    submitError.value = typeof detail === 'string' ? detail : t('restocking.orderError')
  } finally {
    submitting.value = false
  }
}

onMounted(init)
onBeforeUnmount(() => {
  clearTimeout(debounceTimer)
  requestSeq++
})
</script>

<template>
  <div class="restocking">
    <div class="page-header">
      <h2>{{ t('restocking.title') }}</h2>
      <p>{{ t('restocking.description') }}</p>
    </div>

    <div v-if="loading" class="loading">{{ t('common.loading') }}</div>
    <div v-else-if="error && !recommendation" class="error">{{ error }}</div>
    <div v-else>
      <div class="card budget-card">
        <div class="budget-row">
          <label for="budget-slider" class="budget-label">{{ t('restocking.budgetSlider') }}</label>
          <span class="budget-value">{{ fmt(budget) }}</span>
        </div>
        <input
          id="budget-slider"
          v-model.number="budget"
          class="budget-slider"
          type="range"
          min="0"
          :max="sliderMax"
          :step="STEP"
          @input="onBudgetInput"
        />
        <div class="budget-scale">
          <span>{{ fmt(0) }}</span>
          <span>{{ t('restocking.fullRestockCost') }}: {{ fmt(recommendation?.full_restock_cost ?? sliderMax) }}</span>
        </div>
      </div>

      <div v-if="error" class="error">{{ error }}</div>

      <div v-if="recommendation" class="stats-grid">
        <div class="stat-card info">
          <div class="stat-label">{{ t('restocking.budget') }}</div>
          <div class="stat-value">{{ fmt(recommendation.budget) }}</div>
        </div>
        <div class="stat-card success">
          <div class="stat-label">{{ t('restocking.recommendedTotal') }}</div>
          <div class="stat-value">{{ fmt(recommendation.total_cost) }}</div>
        </div>
        <div class="stat-card warning">
          <div class="stat-label">{{ t('restocking.remaining') }}</div>
          <div class="stat-value">{{ fmt(recommendation.remaining_budget) }}</div>
        </div>
        <div class="stat-card">
          <div class="stat-label">{{ t('restocking.leadTime') }}</div>
          <div class="stat-value">{{ t('restocking.days', { count: recommendation.max_lead_time_days }) }}</div>
        </div>
      </div>

      <div v-if="placedOrder" class="confirmation">
        <strong>{{ t('restocking.orderPlaced') }}</strong>
        <span>{{ t('restocking.orderNumber') }}: {{ placedOrder.order_number }}</span>
        <span>{{ t('restocking.orderTotal') }}: {{ fmt(placedOrder.total_value) }}</span>
        <span>{{ t('restocking.expectedDelivery') }}: {{ formatDate(placedOrder.expected_delivery) }}</span>
        <router-link to="/orders" class="confirmation-link">{{ t('restocking.viewOrders') }}</router-link>
      </div>
      <div v-if="submitError" class="error">{{ submitError }}</div>

      <div class="card">
        <div class="card-header table-header">
          <h3 class="card-title">
            {{ t('restocking.recommendedItems') }} ({{ items.length }})
            <span v-if="refreshing" class="updating">{{ t('restocking.updating') }}</span>
          </h3>
          <button class="place-order-btn" type="button" :disabled="!canPlaceOrder" @click="placeOrder">
            {{ submitting ? t('restocking.placingOrder') : t('restocking.placeOrder') }}
          </button>
        </div>

        <div v-if="items.length === 0" class="empty-state">{{ t('restocking.noItems') }}</div>
        <div v-else class="table-container">
          <table>
            <thead>
              <tr>
                <th>{{ t('restocking.table.sku') }}</th>
                <th>{{ t('restocking.table.itemName') }}</th>
                <th>{{ t('restocking.table.trend') }}</th>
                <th>{{ t('restocking.table.forecast') }}</th>
                <th>{{ t('restocking.table.onHand') }}</th>
                <th>{{ t('restocking.table.shortfall') }}</th>
                <th>{{ t('restocking.table.recommendedQty') }}</th>
                <th>{{ t('restocking.table.unitCost') }}</th>
                <th>{{ t('restocking.table.lineTotal') }}</th>
                <th>{{ t('restocking.table.leadTime') }}</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="item in items" :key="item.item_sku">
                <td><strong>{{ item.item_sku }}</strong></td>
                <td>{{ item.item_name }}</td>
                <td>
                  <span :class="['badge', item.trend]">{{ t(`trends.${item.trend}`) }}</span>
                </td>
                <td>{{ item.forecasted_demand }}</td>
                <td>{{ item.quantity_on_hand }}</td>
                <td>{{ item.shortfall }}</td>
                <td>
                  <strong>{{ item.recommended_quantity }}</strong>
                  <span v-if="item.partial" class="badge warning partial-badge" :title="t('restocking.partialHint')">
                    {{ t('restocking.partial') }}
                  </span>
                </td>
                <td>{{ fmtPrice(item.unit_cost) }}</td>
                <td><strong>{{ fmt(item.line_total) }}</strong></td>
                <td>{{ t('restocking.days', { count: item.lead_time_days }) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.budget-card {
  padding: 1.25rem;
  margin-bottom: 1.5rem;
}

.budget-row {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  margin-bottom: 0.75rem;
}

.budget-label {
  color: #64748b;
  font-size: 0.875rem;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.5px;
}

.budget-value {
  font-size: 1.75rem;
  font-weight: 700;
  color: #0f172a;
}

.budget-slider {
  width: 100%;
  accent-color: #3b82f6;
}

.budget-scale {
  display: flex;
  justify-content: space-between;
  margin-top: 0.375rem;
  font-size: 0.813rem;
  color: #64748b;
}

.table-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
}

.updating {
  margin-left: 0.75rem;
  font-size: 0.813rem;
  font-weight: 500;
  color: #64748b;
}

.place-order-btn {
  background: #0f172a;
  color: white;
  border: none;
  border-radius: 8px;
  padding: 0.625rem 1.25rem;
  font-size: 0.875rem;
  font-weight: 600;
  cursor: pointer;
  transition: background 0.15s ease;
}

.place-order-btn:hover:not(:disabled) {
  background: #1e293b;
}

.place-order-btn:disabled {
  background: #cbd5e1;
  cursor: not-allowed;
}

.partial-badge {
  margin-left: 0.5rem;
}

.empty-state {
  padding: 2rem 1.5rem;
  text-align: center;
  color: #64748b;
}

.confirmation {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 1.25rem;
  background: #d1fae5;
  border: 1px solid #a7f3d0;
  color: #065f46;
  padding: 1rem;
  border-radius: 8px;
  margin-bottom: 1.5rem;
  font-size: 0.938rem;
}

.confirmation-link {
  margin-left: auto;
  color: #1e40af;
  font-weight: 600;
}
</style>
