export function waterUseDemo(now = new Date()) {
  const today = new Intl.DateTimeFormat('sv-SE', { timeZone: 'America/Sao_Paulo', dateStyle: 'short' }).format(now)
  const [year, month, day] = today.split('-').map(Number)
  const period = today.slice(0, 7)
  const samples = [[1, 42], [3, 61], [5, 95], [8, 0], [12, 78], [16, 54], [20, 91], [23, 32]]
  const past = samples.filter(([date]) => date < day)
  const daily = [...past, [day, 68]].map(([date, volume_m3]) => ({
    date: `${period}-${String(date).padStart(2, '0')}`,
    volume_m3,
    extrapolated_m3: Math.max(0, volume_m3 - 80),
  }))
  const measured = daily.reduce((sum, row) => sum + row.volume_m3, 0)
  const interval = { interval_start_at: `${today}T08:00:00-03:00`, observed_at: `${today}T10:00:00-03:00` }
  const sampleMonths = [275, 410, 365, null, 510, 480, 338, 590, null, 425, 610, 390]

  return {
    permit: { id: 'demo-usage', name: 'Captação demonstrativa', permit_number: 'DEMO-01', water_body: 'Córrego fictício', issued_on: `${year}-01-01`, valid_until: `${year + 1}-12-31` },
    comparison: {
      year, month, daily, measured_volume_m3: measured, daily_reference_limit_m3: 80,
      monthly_reference_limit_m3: 1200, missing_days: new Date(year, month, 0).getDate() - daily.length,
      eligible_intervals: [{ ...interval, flow_m3_h: 34 }],
    },
    dashboard: {
      recent_hydrometers: [{ hydrometer: { kind: 'saída' }, readings: [{ ...interval, flow_m3_h: 22, source: 'manual', quality: 'validada' }] }],
    },
    annual: {
      year,
      months: sampleMonths.map((value, index) => ({
        month: index + 1,
        measured_volume_m3: index + 1 === month ? measured : index + 1 < month ? value : null,
      })),
    },
  }
}
