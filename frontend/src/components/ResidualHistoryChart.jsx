import UsageVolumeChart from './UsageVolumeChart'

const acceptedStatus = 'perda residual estimada pelo balanço hídrico'
const originLabels = { manual: 'manual', medida: 'medida', estimada: 'estimada', simulada: 'simulada', mista: 'mista' }

export function validMonthlyResiduals(history, isDemo = false) {
  if (!Array.isArray(history)) return []
  const months = new Map()
  const reservoirs = new Set()
  for (const item of history) {
    const start = String(item.period_start || '')
    const end = String(item.period_end || '')
    const reservoirId = String(item.reservoir_id ?? '')
    if (!/^[1-9]\d*$/.test(reservoirId) || !/^\d{4}-\d{2}-01$/.test(start) || !/^\d{4}-\d{2}-\d{2}$/.test(end) || item.status !== acceptedStatus || (item.coverage !== 'comprovada' && !(isDemo && item.coverage === 'completa' && item.origin === 'simulada')) || !originLabels[item.origin] || item.loss_residual_m3 == null) continue
    const [year, month] = start.split('-').map(Number)
    if (month < 1 || month > 12) continue
    const lastDay = new Date(Date.UTC(year, month, 0)).getUTCDate()
    if (end !== `${start.slice(0, 7)}-${String(lastDay).padStart(2, '0')}`) continue
    if (!['string', 'number'].includes(typeof item.loss_residual_m3) || String(item.loss_residual_m3).trim() === '') continue
    const value = Number(item.loss_residual_m3)
    if (!Number.isFinite(value) || value < 0) continue
    reservoirs.add(reservoirId)
    const key = start.slice(0, 7)
    months.set(key, months.has(key) ? null : { month: key, value, origin: item.origin })
  }
  if (reservoirs.size > 1) return []
  return [...months.values()].filter(Boolean).sort((a, b) => a.month.localeCompare(b.month)).slice(-12)
}

export default function ResidualHistoryChart({ history, toolbar, loading = false, isDemo = false }) {
  const values = validMonthlyResiduals(history, isDemo)
  const byMonth = new Map(values.map((item) => [item.month, item]))
  const slots = []
  if (values.length) {
    const [firstYear, firstMonth] = values[0].month.split('-').map(Number)
    const [lastYear, lastMonth] = values.at(-1).month.split('-').map(Number)
    for (let cursor = firstYear * 12 + firstMonth - 1; cursor <= lastYear * 12 + lastMonth - 1; cursor += 1) {
      const month = `${Math.floor(cursor / 12)}-${String(cursor % 12 + 1).padStart(2, '0')}`
      slots.push(byMonth.get(month) || { month, value: null })
    }
  }
  const entries = slots.slice(-12).map(({ month, value, origin }) => ({
    label: month.slice(5) + '/' + month.slice(2, 4),
    value,
    detail: originLabels[origin],
  }))
  return <UsageVolumeChart
    title="Perda residual ao longo dos meses"
    subtitle={isDemo ? 'Estimativa mensal · dados simulados' : 'Estimativa por mês completo'}
    volumeLabel="Perda residual estimada" missing="Sem dados válidos" empty="Sem histórico calculado"
    entries={entries} loading={loading} toolbar={toolbar}
  />
}
