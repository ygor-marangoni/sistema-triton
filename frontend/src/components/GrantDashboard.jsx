import { Activity, CalendarDays, Droplets, Gauge } from 'lucide-react'
import UsageVolumeChart from './UsageVolumeChart'
import { buildUsageSeries, monthlyLimitPercent } from './usageSeries'

const fmt = (value, digits = 1) => value == null || !Number.isFinite(Number(value)) ? '—' : Number(value).toLocaleString('pt-BR', { maximumFractionDigits: digits })
const ptDate = (value) => value ? value.split('-').reverse().join('/') : '—'
const operationalMonth = (value) => {
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ''
  const parts = new Intl.DateTimeFormat('en-US', { timeZone: 'America/Sao_Paulo', year: 'numeric', month: '2-digit' }).formatToParts(date)
  return `${parts.find((part) => part.type === 'year').value}-${parts.find((part) => part.type === 'month').value}`
}

function averageFlow(readings) {
  const valid = readings.filter((item) => item.flow_m3_h != null && Number.isFinite(Number(item.flow_m3_h)) && Number(item.flow_m3_h) >= 0 && item.interval_start_at && item.observed_at && new Date(item.observed_at) > new Date(item.interval_start_at))
  if (!valid.length) return null
  const weighted = valid.reduce((sum, item) => {
    const duration = (new Date(item.observed_at) - new Date(item.interval_start_at)) / 3600000
    return { hours: sum.hours + duration, total: sum.total + Number(item.flow_m3_h) * duration }
  }, { hours: 0, total: 0 })
  return weighted.hours ? weighted.total / weighted.hours : null
}

export default function GrantDashboard({ comparison, dashboard }) {
  if (!comparison) return <section className="grant-dashboard" aria-label="Painel da outorga"><div className="grant-dashboard-title"><div><p className="eyebrow">ACOMPANHAMENTO</p><h3>Uso da outorga</h3><p>Os indicadores serão preenchidos com leituras elegíveis.</p></div></div><div className="grant-stats triton-kpi-grid">{['Volume registrado', 'Dias com leitura', 'Vazão média de entrada', 'Vazão média de saída'].map((label) => <div key={label}><span><Gauge size={19} />{label}</span><strong>—</strong><small>Sem dados disponíveis</small></div>)}</div><div className="grant-charts"><UsageVolumeChart title="Uso diário" subtitle="Dias com volume atribuível" entries={[]} /><UsageVolumeChart title="Uso semanal" subtitle="Soma dos dias registrados" entries={[]} /></div><p className="grant-dashboard-note">Cadastre uma outorga e vincule leituras para acompanhar o uso.</p></section>
  const days = comparison.daily || []
  const series = buildUsageSeries(comparison)
  const daily = series.daily
  const weekly = series.weekly
  const entryFlow = averageFlow(comparison.eligible_intervals || [])
  const month = `${comparison.year}-${String(comparison.month).padStart(2, '0')}`
  const exitReadings = (dashboard?.recent_hydrometers || []).filter((item) => item.hydrometer.kind === 'saída').flatMap((item) => item.readings || []).filter((reading) => reading.quality === 'validada' && reading.source !== 'simulada' && reading.observed_at && reading.interval_start_at && operationalMonth(reading.interval_start_at) === month && operationalMonth(reading.observed_at) === month)
  const exitFlow = averageFlow(exitReadings)
  const measured = comparison.measured_volume_m3
  const exceeded = measured != null && comparison.monthly_reference_limit_m3 != null && Number(measured) > Number(comparison.monthly_reference_limit_m3)
  const authorizedDaysExceeded = comparison.authorized_operating_days_exceeded === true
  const percent = monthlyLimitPercent(comparison)
  const reconciliationMismatch = series.reconciliationDifference != null && Math.abs(series.reconciliationDifference) > 0.001
  const reconciliationUnavailable = measured != null && series.unassignedCrossDayVolume == null
  const chartWeeklyTotal = weekly.reduce((sum, entry) => sum + (entry.value == null ? 0 : Number(entry.value)), 0)
  const weekDayTotalMismatch = Math.abs(chartWeeklyTotal - series.dailyAssignedVolume) > 0.001
  const periodLabel = `${ptDate(comparison.period_start_date || `${comparison.year}-${String(comparison.month).padStart(2, '0')}-01`)} a ${ptDate(comparison.period_end_date)}`
  const flows = [{ label: 'Entrada · outorga', value: entryFlow }, { label: 'Saída · propriedade', value: exitFlow }].filter((item) => item.value != null)
  const flowScale = Math.max(1, ...flows.map((item) => item.value))
  return <section className="grant-dashboard" aria-label="Painel da outorga"><div className="grant-dashboard-title"><div><p className="eyebrow">ACOMPANHAMENTO · {String(comparison.month).padStart(2, '0')}/{comparison.year}</p><h3>Uso da outorga</h3><p>Registros disponíveis no mês, sujeitos à cobertura das leituras.</p></div><span className={`grant-dashboard-status${exceeded ? ' is-over' : ''}`}>{comparison.is_demo ? 'Dados simulados' : measured == null ? 'Aguardando leituras' : exceeded ? 'Limite mensal ultrapassado' : 'Uso parcial registrado'}</span></div>
    <div className="grant-stats triton-kpi-grid"><div><span><Droplets size={19} />Volume registrado</span><strong>{measured == null ? 'Sem dados' : `${fmt(measured)} m³`}</strong><small>Limite mensal: {fmt(comparison.monthly_reference_limit_m3)} m³</small>{series.unassignedCrossDayVolume > 0 && <small>{fmt(series.unassignedCrossDayVolume)} m³ em {comparison.unassigned_cross_day_interval_count} intervalo(s) entre dias</small>}</div><div><span><CalendarDays size={19} />Dias com leitura</span><strong>{comparison.days_with_reading ?? days.length}</strong><small>Frequência esperada não cadastrada; ausências não são contadas.</small>{comparison.pending_readings > 0 && <small>{comparison.pending_readings} leitura(s) para revisão</small>}</div><div><span><Gauge size={19} />Vazão média de entrada</span><strong>{entryFlow == null ? 'Sem dados' : `${fmt(entryFlow)} m³/h`}</strong><small>Média ponderada das leituras elegíveis desta outorga.</small></div><div><span><Gauge size={19} />Vazão média de saída</span><strong>{exitFlow == null ? 'Sem dados' : `${fmt(exitFlow)} m³/h`}</strong><small>Média ponderada das leituras revisadas da propriedade.</small></div></div>
    <div className="grant-charts"><UsageVolumeChart title="Uso diário" subtitle={`Volume atribuível · ${periodLabel}`} entries={daily} limit={comparison.daily_reference_limit_m3} limitDetail={`Outorga · ${String(comparison.month).padStart(2, '0')}/${comparison.year}`} /><UsageVolumeChart title="Uso semanal" subtitle="Soma dos dias com volume atribuível" entries={weekly} />
    </div>
    {(reconciliationMismatch || weekDayTotalMismatch || reconciliationUnavailable || series.unassignedCrossDayVolume > 0) && <div className={reconciliationMismatch || weekDayTotalMismatch || reconciliationUnavailable ? 'grant-reconciliation-warning' : 'grant-reconciliation-note'} role={reconciliationMismatch || weekDayTotalMismatch || reconciliationUnavailable ? 'alert' : 'status'}>
      {reconciliationUnavailable ? <><strong>Reconciliação indisponível</strong><span>Esta resposta não informa o volume de intervalos entre dias. Não é possível confirmar que o total mensal e os gráficos usam a mesma base; atualize a API antes de comparar.</span></>
        : reconciliationMismatch || weekDayTotalMismatch ? <><strong>Totais com escopos diferentes</strong><span>{weekDayTotalMismatch ? `Soma semanal ${fmt(chartWeeklyTotal)} m³; soma diária ${fmt(series.dailyAssignedVolume)} m³.` : `Total mensal ${fmt(measured)} m³; volume diário atribuível mais intervalos sem atribuição ${fmt(series.dailyAssignedVolume + (series.unassignedCrossDayVolume || 0))} m³; diferença ${fmt(Math.abs(series.reconciliationDifference))} m³.`} Confira período, origem e atualização da API antes de comparar os indicadores.</span></> : <><strong>Volume sem atribuição diária</strong><span>{fmt(series.unassignedCrossDayVolume)} m³ em {comparison.unassigned_cross_day_interval_count} intervalo(s) que atravessam dias permanecem no total mensal; não entram nos gráficos diário e semanal porque não há método de distribuição aprovado.</span></>}
    </div>}
    {authorizedDaysExceeded && <div className="grant-reconciliation-warning" role="status"><strong>Quantidade de dias autorizados excedida</strong><span>Há captação em {comparison.operating_days_used} dias, mas a demanda vigente autoriza {comparison.operating_days_authorized}. A outorga não informa quais datas são autorizadas; por isso o painel não marca dias específicos como irregulares.</span></div>}
    <div className="grant-insights"><article className="grant-chart grant-quota"><div><h4>Uso do limite mensal</h4><p>Considera somente o volume registrado.</p></div><div className="grant-quota-ring" role="img" aria-label={percent == null ? 'Percentual indisponível' : `${fmt(percent)} por cento do limite mensal nos registros disponíveis`} style={{ background: percent == null ? '#e8f0eb' : `conic-gradient(${exceeded ? '#cf7168' : '#1a967e'} ${Math.min(percent, 100)}%, #e8f0eb 0)` }}><div><strong>{percent == null ? '—' : `${fmt(percent)}%`}</strong><small>registrado</small></div></div></article><article className="grant-chart grant-flow"><h4>Vazões informadas</h4><p>Média ponderada pela duração das leituras disponíveis.</p>{flows.length ? flows.map((item) => <div className="grant-flow-row" key={item.label}><span>{item.label}</span><b>{fmt(item.value)} m³/h</b><div><i style={{ width: `${item.value / flowScale * 100}%` }} /></div></div>) : <div className="grant-chart-empty"><Gauge size={22} /><strong>Sem vazões revisadas</strong><span>Adicione leituras com vazão e intervalo.</span></div>}</article></div>
    <p className="grant-dashboard-note">Os gráficos mostram apenas leituras elegíveis. Ausência de leitura não significa consumo zero; intervalos entre dias não são distribuídos. A outorga informa a quantidade de dias autorizados, mas não as datas de operação.</p>
  </section>
}
