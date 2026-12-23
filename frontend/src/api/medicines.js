import { apiClient, compactParams } from './client'

export async function searchMedicines(params, signal) {
  const response = await apiClient.get('/api/v1/medicines/search', {
    params: compactParams(params),
    signal,
  })
  return response.data
}

export async function getMedicineDetail(medicineId, signal) {
  const response = await apiClient.get(`/api/v1/medicines/${medicineId}`, { signal })
  return response.data
}

export async function getFilters(signal) {
  const response = await apiClient.get('/api/v1/medicines/filters', { signal })
  return response.data
}

export async function getSubstitutes(medicineId, params, signal) {
  const response = await apiClient.get(
    `/api/v1/medicines/${medicineId}/substitutes`,
    { params: compactParams(params), signal },
  )
  return response.data
}

export async function getPriceComparison(medicineId, params, signal) {
  const response = await apiClient.get(
    `/api/v1/medicines/${medicineId}/price-comparison`,
    { params: compactParams(params), signal },
  )
  return response.data
}

export async function getHealth(signal) {
  const response = await apiClient.get('/api/v1/medicines/health', { signal })
  return response.data
}
