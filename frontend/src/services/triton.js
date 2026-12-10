import { api } from '../api/client'

async function listAll(path, params = {}) {
  const data = []
  let skip = 0
  while (true) {
    const response = await api.get(path, { params: { ...params, skip, limit: 100 } })
    data.push(...response.data)
    if (response.data.length < 100) return { ...response, data }
    skip += 100
  }
}

export const authService = {
  session: () => api.get('/auth/session'),
  me: () => api.get('/auth/me'),
  login: (data) => api.post('/auth/login', data),
  register: (data) => api.post('/auth/register', data),
  logout: () => api.post('/auth/logout'),
}

export const adminService = {
  users: () => api.get('/admin/users'),
  createUser: (data) => api.post('/admin/users', data),
}

export const propertyService = {
  list: () => listAll('/properties'),
  archived: () => listAll('/properties', { include_archived: true }).then((response) => ({ ...response, data: response.data.filter((property) => property.is_archived) })),
  create: (data) => api.post('/properties', data),
  update: (id, data) => api.patch(`/properties/${id}`, data),
  archive: (id) => api.delete(`/properties/${id}`),
  restore: (id) => api.post(`/properties/${id}/restore`),
  dashboard: (id) => api.get(`/dashboard/${id}`),
  reservoirs: (id) => api.get(`/properties/${id}/reservoirs`),
  geometry: (id) => api.get(`/properties/${id}/map-geometry`),
  reservoirGeometry: (reservoirId) => api.get(`/reservoirs/${reservoirId}/map-geometry`),
  createReservoir: (propertyId, data) => api.post(`/properties/${propertyId}/reservoirs`, data),
}

export const waterService = {
  outorgas: (propertyId) => listAll(`/properties/${propertyId}/outorgas`),
  annualOutorgaUsage: (id, year) => api.get(`/outorgas/${id}/usage/annual`, { params: { year } }),
  createOutorga: (data) => api.post('/outorgas', data),
  editPermit: (id, data) => api.patch(`/outorgas/${id}`, data),
  permitState: (id, is_active) => api.patch(`/outorgas/${id}/state`, { is_active }),
  updateDemand: (outorgaId, month, data) => api.patch(`/outorgas/${outorgaId}/monthly-demands/${month}`, data),
  meters: (propertyId) => listAll('/hydrometers', { property_id: propertyId }),
  createMeter: (data) => api.post('/hydrometers', data),
  editMeter: (id, data) => api.patch(`/hydrometers/${id}`, data),
  meterState: (id, is_active) => api.patch(`/hydrometers/${id}/state`, { is_active }),
  readMeter: (id, data) => api.post(`/hydrometers/${id}/readings`, data),
  stations: (propertyId) => listAll('/level-stations', { property_id: propertyId }),
  createStation: (data) => api.post('/level-stations', data),
  updateStation: (id, data) => api.patch(`/level-stations/${id}`, data),
  deleteStation: (id) => api.delete(`/level-stations/${id}`),
  readLevel: (id, data) => api.post(`/level-stations/${id}/readings`, data),
  energy: (propertyId) => api.get(`/energy/estimate/${propertyId}`),
  startLiveEvaporation: (propertyId) => api.post(`/properties/${propertyId}/evaporation/live-jobs`),
  pollLiveEvaporation: (propertyId, jobId, reservoirId = null) => api.get(`/properties/${propertyId}/evaporation/live-jobs/${jobId}`, { params: reservoirId ? { reservoir_id: reservoirId } : {} }),
  uploadPermitDocument: (propertyId, file) => {
    const form = new FormData()
    form.append('file', file)
    return api.post(`/properties/${propertyId}/permit-documents`, form, { headers: { 'Content-Type': undefined } })
  },
  permitDocumentFile: (id) => api.get(`/permit-documents/${id}/file`, { responseType: 'blob' }),
}

export const meteorologyService = {
  startLiveMonthly: (propertyId) => api.post(`/properties/${propertyId}/meteorology/live-jobs`),
  pollLiveMonthly: (propertyId, jobId) => api.get(`/properties/${propertyId}/meteorology/live-jobs/${jobId}`),
}
