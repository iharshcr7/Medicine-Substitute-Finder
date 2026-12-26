import { apiClient, compactParams } from '../api/client'

// Authentication
export async function login(email, password) {
  const response = await apiClient.post('/api/v1/auth/login', { email, password })
  return response.data
}

export async function fetchMe() {
  return (await apiClient.get('/api/v1/auth/me')).data
}

// Account administration
export async function listUsers() {
  return (await apiClient.get('/api/v1/admin/users')).data
}

export async function createUser(payload) {
  return (await apiClient.post('/api/v1/admin/users', payload)).data
}

export async function updateUser(userId, payload) {
  return (await apiClient.patch(`/api/v1/admin/users/${userId}`, payload)).data
}

export async function resetUserPassword(userId, payload) {
  return (await apiClient.post(`/api/v1/admin/users/${userId}/reset-password`, payload)).data
}

// Document registry
export async function listDocuments(params = {}, signal) {
  const response = await apiClient.get('/api/v1/rag/documents', {
    params: compactParams(params), signal,
  })
  return response.data
}

export async function getDocument(documentId, signal) {
  return (await apiClient.get(`/api/v1/rag/documents/${documentId}`, { signal })).data
}

export async function getDocumentStats(signal) {
  return (await apiClient.get('/api/v1/rag/documents/stats', { signal })).data
}

export async function getDocumentPages(documentId, params = {}, signal) {
  const response = await apiClient.get(`/api/v1/rag/documents/${documentId}/pages`, {
    params: compactParams(params), signal,
  })
  return response.data
}

// Review, licensing and source verification
export async function getReview(documentId, signal) {
  return (await apiClient.get(`/api/v1/rag/documents/${documentId}/review`, { signal })).data
}

export async function updateDocumentMetadata(documentId, payload) {
  return (await apiClient.patch(`/api/v1/rag/documents/${documentId}/metadata`, payload)).data
}

export async function submitSourceEvidence(documentId, payload) {
  return (await apiClient.post(`/api/v1/rag/documents/${documentId}/source-evidence`, payload)).data
}

export async function submitLicenceEvidence(documentId, payload) {
  return (await apiClient.post(`/api/v1/rag/documents/${documentId}/licence-evidence`, payload)).data
}

export async function reviewExternalProcessing(documentId, payload) {
  return (await apiClient.post(
    `/api/v1/rag/documents/${documentId}/external-processing-review`, payload,
  )).data
}

export async function attachLicenceEvidenceFile(documentId, file, reason) {
  const form = new FormData()
  form.append('file', file)
  form.append('reason', reason)
  return (await apiClient.post(
    `/api/v1/rag/documents/${documentId}/licence-evidence/file`, form,
  )).data
}

export async function downloadLicenceEvidenceFile(documentId) {
  return apiClient.get(
    `/api/v1/rag/documents/${documentId}/licence-evidence/file`,
    { responseType: 'blob' },
  )
}

export async function submitReview(documentId, payload) {
  return (await apiClient.post(`/api/v1/rag/documents/${documentId}/review/submit`, payload)).data
}

export async function approveDocument(documentId, payload) {
  return (await apiClient.post(`/api/v1/rag/documents/${documentId}/review/approve`, payload)).data
}

export async function rejectDocument(documentId, payload) {
  return (await apiClient.post(`/api/v1/rag/documents/${documentId}/review/reject`, payload)).data
}

export async function requestChanges(documentId, payload) {
  return (await apiClient.post(`/api/v1/rag/documents/${documentId}/review/request-changes`, payload)).data
}

export async function revokeDocument(documentId, payload) {
  return (await apiClient.post(`/api/v1/rag/documents/${documentId}/review/revoke`, payload)).data
}

export async function reviewLicensing(documentId, payload) {
  return (await apiClient.post(`/api/v1/rag/documents/${documentId}/licensing-review`, payload)).data
}

export async function verifySource(documentId, payload) {
  return (await apiClient.post(`/api/v1/rag/documents/${documentId}/source-verification`, payload)).data
}

// Medicine links
export async function listMedicineLinks(documentId, signal) {
  return (await apiClient.get(`/api/v1/rag/documents/${documentId}/medicine-links`, { signal })).data
}

export async function searchMedicineCandidates(documentId, params = {}, signal) {
  const response = await apiClient.get(
    `/api/v1/rag/documents/${documentId}/medicine-candidates`,
    { params: compactParams(params), signal },
  )
  return response.data
}

export async function createMedicineLink(documentId, payload) {
  return (await apiClient.post(`/api/v1/rag/documents/${documentId}/medicine-links`, payload)).data
}

export async function decideMedicineLink(documentId, linkId, decision, payload) {
  return (await apiClient.post(
    `/api/v1/rag/documents/${documentId}/medicine-links/${linkId}/${decision}`, payload,
  )).data
}

// Chunks and eligibility
export async function generateChunks(documentId, payload) {
  return (await apiClient.post(`/api/v1/rag/documents/${documentId}/chunks/generate`, payload)).data
}

export async function listChunks(documentId, params = {}, signal) {
  const response = await apiClient.get(`/api/v1/rag/documents/${documentId}/chunks`, {
    params: compactParams(params), signal,
  })
  return response.data
}

export async function getChunk(documentId, chunkId, signal) {
  return (await apiClient.get(
    `/api/v1/rag/documents/${documentId}/chunks/${chunkId}`, { signal },
  )).data
}

export async function listChunkVersions(documentId, signal) {
  return (await apiClient.get(
    `/api/v1/rag/documents/${documentId}/chunk-versions`, { signal },
  )).data
}

export async function validateChunks(documentId, payload) {
  return (await apiClient.post(
    `/api/v1/rag/documents/${documentId}/validate-chunks`, payload,
  )).data
}

export async function getRetrievalReadiness(documentId, signal) {
  return (await apiClient.get(
    `/api/v1/rag/documents/${documentId}/retrieval-readiness`, { signal },
  )).data
}

// OCR processing and review
export async function getOcrStatus(documentId, params = {}, signal) {
  const response = await apiClient.get(
    `/api/v1/rag/documents/${documentId}/ocr/status`,
    { params: compactParams(params), signal },
  )
  return response.data
}

export async function getPageOcr(documentId, pageId, signal) {
  return (await apiClient.get(
    `/api/v1/rag/documents/${documentId}/pages/${pageId}/ocr`, { signal },
  )).data
}

export async function processOcr(documentId, payload) {
  return (await apiClient.post(
    `/api/v1/rag/documents/${documentId}/ocr/process`, payload,
  )).data
}

export async function reprocessPageOcr(documentId, pageId, payload) {
  return (await apiClient.post(
    `/api/v1/rag/documents/${documentId}/pages/${pageId}/ocr/reprocess`, payload,
  )).data
}

export async function reviewPageOcr(documentId, pageId, payload) {
  return (await apiClient.patch(
    `/api/v1/rag/documents/${documentId}/pages/${pageId}/ocr/review`, payload,
  )).data
}

export async function getPagePreview(documentId, pageId) {
  return apiClient.get(
    `/api/v1/rag/documents/${documentId}/pages/${pageId}/preview`,
    { responseType: 'blob' },
  )
}

// Embedding management
export async function getEmbeddingStatus(documentId, signal) {
  return (await apiClient.get(
    `/api/v1/rag/documents/${documentId}/embeddings/status`, { signal },
  )).data
}

export async function generateEmbeddings(documentId, payload) {
  return (await apiClient.post(
    `/api/v1/rag/documents/${documentId}/embeddings/generate`, payload,
  )).data
}

export async function validateEmbeddings(documentId, payload) {
  return (await apiClient.post(
    `/api/v1/rag/documents/${documentId}/embeddings/validate`, payload,
  )).data
}

export async function getEmbeddingStats(signal) {
  return (await apiClient.get('/api/v1/rag/admin/embeddings/stats', { signal })).data
}

export async function reprocessFailedEmbeddings(payload) {
  return (await apiClient.post(
    '/api/v1/rag/admin/embeddings/reprocess-failed', payload,
  )).data
}

// Evidence-grounded answers
export async function askRagQuestion(payload) {
  return (await apiClient.post('/api/v1/rag/answer', payload)).data
}

// RAG evaluation reports
export async function runRagEvaluation(payload) {
  return (await apiClient.post(
    '/api/v1/rag/admin/evaluations/run', payload,
  )).data
}

export async function getLatestRagEvaluation(signal) {
  return (await apiClient.get(
    '/api/v1/rag/admin/evaluations/latest', { signal },
  )).data
}

export async function getRagEvaluationHistory(signal) {
  return (await apiClient.get(
    '/api/v1/rag/admin/evaluations/history', { signal },
  )).data
}

export async function getEligibility(documentId, signal) {
  return (await apiClient.get(`/api/v1/rag/documents/${documentId}/eligibility`, { signal })).data
}

export async function getReadiness(documentId, signal) {
  return (await apiClient.get(`/api/v1/rag/documents/${documentId}/readiness`, { signal })).data
}

export async function validateReadiness(documentId, payload) {
  return (await apiClient.post(`/api/v1/rag/documents/${documentId}/validate-readiness`, payload)).data
}

export async function checkSourceUrl(documentId, payload) {
  return (await apiClient.post(`/api/v1/rag/documents/${documentId}/source-url-check`, payload)).data
}

export async function getExpiringLicences(signal) {
  return (await apiClient.get('/api/v1/rag/admin/licences/expiring', { signal })).data
}

export async function getExpiredLicences(signal) {
  return (await apiClient.get('/api/v1/rag/admin/licences/expired', { signal })).data
}

export async function runLicenceMonitor() {
  return (await apiClient.post('/api/v1/rag/admin/licences/run-monitor')).data
}
