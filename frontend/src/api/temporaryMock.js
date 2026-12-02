import { waterUseDemo } from '../components/waterUseDemo.js'
import { buildPolygonKml } from '../map/mapUtils.js'

const property = {
  id: 1, name: '[DEMO] Fazenda Horizonte', city: 'Monte Carmelo', state: 'MG',
  cep: '38500-000', latitude: -18.72, longitude: -47.49,
}
const reservoir = {
  id: 2, property_id: 1, name: 'Reservatório Norte', height_m: 8,
  latitude: -18.721, longitude: -47.49,
}
const sample = waterUseDemo(new Date('2026-11-29T15:00:00-03:00'))
const permit = {
  ...sample.permit, id: 3, property_id: 1, valid_from: '2026-01-01', is_active: true,
  municipality: property.city, state: property.state, irrigated_area_ha: 12,
  demands: Array.from({ length: 12 }, (_, index) => ({
    month: index + 1, max_flow_m3_h: 40, daily_hours: 2, authorized_days: 15, monthly_volume_m3: 1200,
  })),
}
const comparison = {
  ...sample.comparison, outorga_id: permit.id, operating_days_authorized: 15,
  operating_days_used: sample.comparison.daily.filter((row) => row.volume_m3 > 0).length,
}
const meters = [
  { id: 4, name: 'Captação Norte', kind: 'entrada', outorga_id: permit.id, rated_power_kw: 18, latitude: -18.721, longitude: -47.491 },
  { id: 5, name: 'Saída para irrigação', kind: 'saída', latitude: -18.722, longitude: -47.489 },
].map((meter) => ({ ...meter, reservoir_id: reservoir.id, is_active: true, is_demo: true }))
const recentMeters = meters.map((hydrometer, index) => ({
  hydrometer,
  readings: [{
    ...comparison.eligible_intervals[0], id: 10 + index, source: 'simulada',
    quality: 'simulada', volume_m3: index ? 44 : 68, flow_m3_h: index ? 22 : 34, unit: 'm³',
  }],
}))
const station = { id: 6, reservoir_id: reservoir.id, name: 'Sensor Norte', minimum_m: 0, maximum_m: 8 }
const observedAt = '2026-11-29T13:00:00Z'
const latestLevel = { id: 12, level_m: 4.2, source: 'simulada', quality: 'simulada', observed_at: observedAt }
const weatherStation = { ...property, id: 7, name: 'Estação demonstrativa', station_code: 'MOCK-01', source: 'simulada' }
const observations = [
  ['temperature_air', 26.4, '°C'], ['relative_humidity', 64, '%'], ['wind_speed', 2.8, 'm/s'],
  ['wind_direction', 135, '°'], ['precipitation', 0, 'mm'],
].map(([variable, value, unit], index) => ({
  id: index + 1, variable, value, unit, observed_at: observedAt, collected_at: observedAt, quality: 'simulada',
}))
const balanceHistory = [315, 278, 435].map((loss_residual_m3, index) => ({
  reservoir_id: reservoir.id, period_start: `2026-${String(index + 8).padStart(2, '0')}-01`,
  period_end: ['2026-08-31', '2026-09-30', '2026-10-31'][index],
  status: 'perda residual estimada pelo balanço hídrico', loss_residual_m3,
  origin: 'simulada', coverage: 'completa',
}))
const geometry = buildPolygonKml([
  [-18.7205, -47.491], [-18.7205, -47.489], [-18.7225, -47.489], [-18.7225, -47.491],
], reservoir.name)
const alert = {
  id: 8, severity: 'warning', rule: 'Leitura pendente de revisão', status: 'open',
  origin: 'Simulação', occurred_at: observedAt, details: { message: 'Exemplo de evento recebido com intervalo incompleto.' },
}

const fixtures = new Map([
  ['/auth/session', { authenticated: true, user: { id: -5186, email: 'preview@example.invalid', name: 'Prévia do Triton', role: 'user' } }],
  ['/properties', [property]],
  ['/dashboard/1', {
    reservoirs: [reservoir], recent_hydrometers: recentMeters, outorgas: [permit],
    latest_levels: [{ reservoir_id: reservoir.id, reservoir_name: reservoir.name, latest: latestLevel, volume_m3: 4500 }],
    monthly_comparisons: [comparison],
  }],
  ['/properties/1/reservoirs', [reservoir]],
  ['/properties/1/map-geometry', { boundary_kml: geometry }],
  ['/reservoirs/2/map-geometry', { id: reservoir.id, name: reservoir.name, geometry_kml: geometry }],
  ['/properties/1/outorgas', [permit]],
  ['/outorgas/3/usage/annual', sample.annual],
  ['/hydrometers', meters],
  ['/level-stations', [station]],
  ['/energy/tariffs/1', []],
  ['/energy/estimate/1', {
    is_demo: true, energy_kwh: 252, period: { start: '2026-11-01', end: '2026-11-29' },
    mock_rates: { verde: 0.8, amarela: 0.85, vermelha_1: 0.9, vermelha_2: 1 },
    pumps: [{ hydrometer_id: 4, name: meters[0].name, kwh: 252, status: '14 horas simuladas × 18 kW' }],
  }],
  ['/evaporation/estimate/1', { ...balanceHistory.at(-1), history: balanceHistory, is_demo: true }],
  ['/alerts/1', [alert]],
  ['/properties/1/meteorology', {
    station: weatherStation, is_demo: true, latest_observations: observations,
    recent_observations: observations, last_observation_at: observedAt, last_collected_at: observedAt,
  }],
  ['/properties/1/permit-documents', []],
  ['/reservoirs/2/stage-volume-curves', []],
  ['/hydrometers/4/outorga-links', [{ id: 1, outorga_id: permit.id, valid_from_at: '2026-01-01T03:00:00Z' }]],
  ...['/outorgas/3/history', '/hydrometers/4/history', '/hydrometers/5/history',
    '/hydrometers/4/totalizer-events', '/hydrometers/5/totalizer-events'].map((path) => [path, []]),
])

export function mockRequest(config) {
  const path = config.url
  const status = config.method !== 'get' ? 405 : fixtures.has(path) ? 200 : 404
  let data = fixtures.get(path)
  if (path === '/alerts/1' && config.params?.status === 'resolved') data = []
  if (Array.isArray(data)) {
    const skip = config.params?.skip ?? 0
    data = data.slice(skip, skip + (config.params?.limit ?? data.length))
  }
  if (status !== 200) {
    const detail = status === 405 ? 'A prévia simulada permite apenas consultas.' : 'Consulta sem exemplo na prévia simulada.'
    throw Object.assign(new Error(detail), { response: { status, data: { detail } } })
  }
  return { data: structuredClone(data), status, statusText: 'OK', headers: {}, config }
}
