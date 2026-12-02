import test from 'node:test'
import assert from 'node:assert/strict'
import { buildUsageSeries, monthlyLimitPercent } from './usageSeries.js'

const base = {
  year: 2026,
  month: 11,
  period_start_date: '2026-11-01',
  period_end_date: '2026-11-30',
  measured_volume_m3: 100,
  monthly_reference_limit_m3: 200,
  unassigned_cross_day_volume_m3: 0,
  daily: [],
}

test('detecta a divergência do print sem forçar total mensal e série a coincidirem', () => {
  const weekTotals = [52375.4, 25615.5, 68826.5, 55672.2, 9771]
  const dates = ['2026-11-03', '2026-11-10', '2026-11-17', '2026-11-24', '2026-11-30']
  const comparison = {
    ...base,
    measured_volume_m3: 202259.5,
    monthly_reference_limit_m3: 267750,
    daily: weekTotals.map((volume_m3, index) => ({ date: dates[index], volume_m3, reading_count: 1, status: 'validada' })),
  }
  const series = buildUsageSeries(comparison)
  const weeklyTotal = series.weekly.reduce((sum, week) => sum + Number(week.value || 0), 0)
  assert.ok(Math.abs(weeklyTotal - 212260.6) < 0.00001)
  assert.ok(Math.abs(series.reconciliationDifference - (-10001.1)) < 0.00001)
  assert.equal(monthlyLimitPercent(comparison).toFixed(1), '75.5')
})

test('série sintética UFU de novembro reconcilia total diário e semanal', () => {
  const volumes = [9889.495, 11332.858, 11048.149, 12521.839, 0, 0, 7583.011, 13968.337, 0, 1077.989, 0, 11.251, 0, 10557.896, 9665.417, 0, 11625.972, 6718.952, 8410.794, 12627.968, 9776.428, 10791.62, 8063.245, 0, 9170.431, 8021.958, 10163.368, 9461.538, 9770.979]
  const daily = volumes.map((volume_m3, index) => ({
    date: `2026-11-${String(index + 1).padStart(2, '0')}`,
    volume_m3,
    reading_count: 1,
    status: 'validada',
  }))
  const total = volumes.reduce((sum, value) => sum + value, 0)
  const series = buildUsageSeries({
    ...base,
    period_end_date: '2026-11-29',
    measured_volume_m3: total,
    monthly_reference_limit_m3: 267750,
    daily,
  })
  const weeklyTotal = series.weekly.reduce((sum, week) => sum + (week.value || 0), 0)
  assert.equal(daily.length, 29)
  assert.equal(series.dailyAssignedVolume, total)
  assert.ok(Math.abs(weeklyTotal - total) < 0.000001)
  assert.equal(series.reconciliationDifference, 0)
  assert.ok(Math.abs(total - 202259.5) < 0.05)
})

test('zero válido é barra zero; ausência permanece lacuna', () => {
  const series = buildUsageSeries({
    ...base,
    period_end_date: '2026-11-03',
    daily: [{ date: '2026-11-01', volume_m3: 0, reading_count: 1, status: 'sem captação' }],
    measured_volume_m3: 0,
  })
  assert.equal(series.daily[0].value, 0)
  assert.equal(series.daily[0].hasReading, true)
  assert.equal(series.daily[1].value, null)
  assert.equal(series.daily[1].hasReading, false)
  assert.equal(series.daily.length, 3)
})

test('semanas de calendário identificam as semanas parciais no início e no fim do mês', () => {
  const series = buildUsageSeries({
    ...base,
    period_start_date: '2026-11-03',
    period_end_date: '2026-11-30',
    daily: [
      { date: '2026-11-03', volume_m3: 5, reading_count: 1 },
      { date: '2026-11-08', volume_m3: 7, reading_count: 1 },
      { date: '2026-11-30', volume_m3: 11, reading_count: 1 },
    ],
  })
  assert.equal(series.weekly[0].partial, true)
  assert.equal(series.weekly[0].periodDays, 5)
  assert.equal(series.weekly.at(-1).partial, true)
  assert.equal(series.weekly.at(-1).periodDays, 2)
  assert.equal(series.weekly[0].value, 5)
  assert.match(series.weekly[0].detail, /1 de 5 dias/)
  assert.equal(series.weekly[0].label, '03–07/11')
  assert.equal(series.weekly.at(-1).label, '29–30/11')
  assert.match(series.weekly.at(-1).detail, /1 de 2 dias/)
})

test('semanas reconciliam com os dias e o total mensal separa intervalos sem atribuição', () => {
  const comparison = {
    ...base,
    measured_volume_m3: 62,
    daily: [
      { date: '2026-11-02', volume_m3: 20, reading_count: 1 },
      { date: '2026-11-03', volume_m3: 32, reading_count: 1 },
    ],
    unassigned_cross_day_volume_m3: 10,
  }
  const series = buildUsageSeries(comparison)
  assert.equal(series.dailyAssignedVolume, 52)
  assert.equal(series.weekly.reduce((sum, week) => sum + (week.value || 0), 0), 52)
  assert.equal(series.unassignedCrossDayVolume, 10)
  assert.equal(series.reconciliationDifference, 0)
})

test('percentual mensal usa o mesmo total e limite exibidos nos cartões', () => {
  assert.equal(monthlyLimitPercent({ measured_volume_m3: 202259.5, monthly_reference_limit_m3: 267750 }).toFixed(1), '75.5')
  assert.equal(monthlyLimitPercent({ measured_volume_m3: null, monthly_reference_limit_m3: 267750 }), null)
})
