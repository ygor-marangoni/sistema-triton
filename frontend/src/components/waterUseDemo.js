export function waterUseDemo(now = new Date(), sourcePermit = null) {
  const today = new Intl.DateTimeFormat('sv-SE', { timeZone: 'America/Sao_Paulo', dateStyle: 'short' }).format(now)
  const [year, month, day] = today.split('-').map(Number)
  const period = today.slice(0, 7)
  const samples = [[1, 42], [3, 61], [5, 95], [8, 0], [12, 78], [16, 54], [20, 91], [23, 32]]
  const monthlyDemand = sourcePermit?.demands?.find((item) => Number(item.month) === month)
  const dailyLimit = monthlyDemand ? Number(monthlyDemand.max_flow_m3_h) * Number(monthlyDemand.daily_hours) : 80
  const monthlyLimit = monthlyDemand?.monthly_volume_m3 == null ? 1200 : Number(monthlyDemand.monthly_volume_m3)
  const past = samples.filter(([sampleDay]) => sampleDay < day)
  const daily = [...past, [day, 68]].map(([sampleDay, volume_m3]) => ({
    date: `${period}-${String(sampleDay).padStart(2, '0')}`,
    volume_m3,
    reading_count: 1,
    status: 'synthetic demo only',
    extrapolated_m3: Math.max(0, volume_m3 - dailyLimit),
  }))
  const measured = daily.reduce((sum, row) => sum + row.volume_m3, 0)
  const interval = { interval_start_at: `${today}T08:00:00-03:00`, observed_at: `${today}T10:00:00-03:00` }
  const sampleMonths = [275, 410, 365, null, 510, 480, 338, 590, null, 425, 610, 390]
  return {
    permit: sourcePermit ? { ...sourcePermit, is_demo: true } : {
      id: 'demo-usage', name: 'Capta\u00e7\u00e3o demonstrativa', permit_number: 'DEMO-01', water_body: 'C\u00f3rrego fict\u00edcio',
      issued_on: `${year}-01-01`, valid_until: `${year + 1}-12-31`, is_demo: true,
    },
    comparison: {
      year, month, daily, measured_volume_m3: measured, daily_reference_limit_m3: dailyLimit, is_demo: true,
      daily_assigned_volume_m3: measured, unassigned_cross_day_volume_m3: 0,
      unassigned_cross_day_interval_count: 0, reconciliation_difference_m3: 0,
      period_start_date: `${period}-01`, period_end_date: today,
      days_with_reading: daily.length, expected_reading_days: null,
      monthly_reference_limit_m3: monthlyLimit, missing_days: null,
      eligible_intervals: [{ ...interval, flow_m3_h: 34, source: 'simulada', quality: 'synthetic_demo' }],
    },
    dashboard: {
      recent_hydrometers: [{ hydrometer: { kind: 'saida' }, readings: [{ ...interval, flow_m3_h: 22, source: 'simulada', quality: 'synthetic_demo' }] }],
    },
    annual: {
      year,
      is_demo: true,
      months: sampleMonths.map((value, index) => ({
        month: index + 1,
        measured_volume_m3: index + 1 === month ? measured : index + 1 < month ? value : null,
      })),
    },
  }
}
