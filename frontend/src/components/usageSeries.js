const DAY_MS = 86_400_000

const toUtcDate = (value) => {
  const [year, month, day] = value.split('-').map(Number)
  return new Date(Date.UTC(year, month - 1, day))
}

const isoDate = (value) => value.toISOString().slice(0, 10)
export function buildUsageSeries(comparison) {
  if (!comparison) return { daily: [], weekly: [], dailyAssignedVolume: null, unassignedCrossDayVolume: null, reconciliationDifference: null }

  const monthStart = comparison.period_start_date || `${comparison.year}-${String(comparison.month).padStart(2, '0')}-01`
  const lastDay = new Date(Date.UTC(comparison.year, comparison.month, 0)).getUTCDate()
  const monthEnd = `${comparison.year}-${String(comparison.month).padStart(2, '0')}-${String(lastDay).padStart(2, '0')}`
  const hasPeriodEnd = Object.hasOwn(comparison, 'period_end_date')
  const periodEnd = hasPeriodEnd ? comparison.period_end_date : monthEnd
  const byDate = new Map((comparison.daily || []).map((row) => [row.date, row]))
  const daily = []

  if (periodEnd && periodEnd >= monthStart) {
    for (let cursor = toUtcDate(monthStart), end = toUtcDate(periodEnd); cursor <= end; cursor = new Date(cursor.getTime() + DAY_MS)) {
      const key = isoDate(cursor)
      const row = byDate.get(key)
      const hasReading = Boolean(row)
      daily.push({
        label: key.slice(8, 10),
        date: key,
        value: hasReading ? row.volume_m3 : null,
        over: hasReading && Number(row.extrapolated_m3) > 0,
        hasReading,
        detail: hasReading ? `${row.reading_count ?? 1} leitura(s) elegível(is) · ${row.status || 'validada'}` : 'Nenhuma leitura elegível registrada; frequência de coleta não configurada.',
      })
    }
  }

  const weekBuckets = new Map()
  for (const entry of daily) {
    const dayOfMonth = Number(entry.date.slice(8, 10))
    const startDay = Math.floor((dayOfMonth - 1) / 7) * 7 + 1
    const key = `${comparison.year}-${String(comparison.month).padStart(2, '0')}-${String(startDay).padStart(2, '0')}`
    const bucket = weekBuckets.get(key) || { start: key, startDay, dates: [], entries: [] }
    bucket.dates.push(entry.date)
    bucket.entries.push(entry)
    weekBuckets.set(key, bucket)
  }

  const weekly = [...weekBuckets.values()].map((bucket) => {
    const valid = bucket.entries.filter((entry) => entry.hasReading)
    const monthLastDay = new Date(Date.UTC(comparison.year, comparison.month, 0)).getUTCDate()
    const endDay = Math.min(bucket.startDay + 6, monthLastDay)
    const expectedDays = bucket.entries.length
    const actualStartDay = Number(bucket.dates[0].slice(8, 10))
    const actualEndDay = Number(bucket.dates.at(-1).slice(8, 10))
    const partial = actualStartDay !== bucket.startDay || actualEndDay !== endDay || endDay - bucket.startDay + 1 < 7
    const startLabel = String(actualStartDay).padStart(2, '0')
    const endLabel = String(actualEndDay).padStart(2, '0')
    const sum = valid.reduce((total, entry) => total + Number(entry.value), 0)
    return {
      label: `${startLabel}–${endLabel}/${String(comparison.month).padStart(2, '0')}`,
      date: `${bucket.dates[0]} a ${bucket.dates.at(-1)}`,
      value: valid.length ? sum : null,
      over: valid.some((entry) => entry.over),
      detail: `${valid.length} de ${expectedDays} dias com leitura válida${partial ? ' · semana parcial' : ''}`,
      coverageDays: valid.length,
      periodDays: expectedDays,
      partial,
    }
  })

  const dailyAssignedVolume = daily.reduce((sum, entry) => sum + (entry.value == null ? 0 : Number(entry.value)), 0)
  const crossDay = comparison.unassigned_cross_day_volume_m3
  const unassignedCrossDayVolume = crossDay == null ? null : Number(crossDay)
  const monthly = comparison.measured_volume_m3
  const reconciliationDifference = monthly == null || unassignedCrossDayVolume == null
    ? null
    : Number(monthly) - dailyAssignedVolume - unassignedCrossDayVolume

  return { daily, weekly, dailyAssignedVolume, unassignedCrossDayVolume, reconciliationDifference }
}

export function monthlyLimitPercent(comparison) {
  const volume = comparison?.measured_volume_m3
  const limit = comparison?.monthly_reference_limit_m3
  if (volume == null || limit == null || !Number.isFinite(Number(limit)) || Number(limit) <= 0) return null
  return Number(volume) / Number(limit) * 100
}
