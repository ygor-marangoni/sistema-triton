import { useEffect, useMemo, useState } from 'react'
import { ArrowRight, FileText, Waves } from 'lucide-react'
import GrantDashboard from './GrantDashboard'
import UsageVolumeChart from './UsageVolumeChart'
import { waterUseDemo } from './waterUseDemo'
import { waterService } from '../services/triton'

const months = ['Jan', 'Fev', 'Mar', 'Abr', 'Mai', 'Jun', 'Jul', 'Ago', 'Set', 'Out', 'Nov', 'Dez']
const fmt = (value) => Number(value).toLocaleString('pt-BR', { maximumFractionDigits: 1 })
const date = (value) => value ? value.split('-').reverse().join('/') : 'Não informada'

function DailyAvailability({ comparison }) {
  const parts = new Intl.DateTimeFormat('en-US', { timeZone: 'America/Sao_Paulo', year: 'numeric', month: '2-digit', day: '2-digit' }).formatToParts(new Date())
  const get = (type) => parts.find((part) => part.type === type).value
  const today = `${get('year')}-${get('month')}-${get('day')}`
  const reading = (comparison?.daily || []).find((item) => item.date === today)
  return <article className="water-charge-card"><span className="water-charge-icon"><Waves size={20} /></span><div><h3>Uso de hoje</h3><p>{reading ? `${fmt(reading.volume_m3)} m³ registrados` : 'Sem leitura hoje'}</p><small>{comparison?.daily_reference_limit_m3 == null ? 'Limite diário não informado.' : `Limite diário: ${fmt(comparison.daily_reference_limit_m3)} m³. A disponibilidade depende da cobertura das leituras.`}</small></div></article>
}

function AnnualChart({ data, loading, error }) {
  const entries = months.map((label, index) => {
    const row = data?.months?.find(({ month }) => month === index + 1)
    const crossDayKnown = row?.unassigned_cross_day_volume_m3 != null
    const crossDay = crossDayKnown ? Number(row.unassigned_cross_day_volume_m3) : null
    const daily = Number(row?.daily_assigned_volume_m3 || 0)
    const difference = row?.measured_volume_m3 == null || crossDay == null
      ? null
      : Number(row.measured_volume_m3) - daily - crossDay
    const detail = row
      ? `${row.days_with_reading ?? 0} dia(s) com volume atribuído${crossDay > 0 ? ` · ${fmt(crossDay)} m³ sem atribuição diária` : ''}${difference != null && Math.abs(difference) > 0.001 ? ` · diferença de reconciliação ${fmt(difference)} m³` : ''}${row.measured_volume_m3 != null && !crossDayKnown ? ' · reconciliação indisponível nesta resposta' : ''}${row.coverage ? ` · ${row.coverage}` : ''}`
      : 'Sem período consultado'
    return { label, value: row?.measured_volume_m3 ?? null, detail }
  })
  return <UsageVolumeChart title={"Hist\u00f3rico anual de uso"} subtitle={data?.is_demo ? `${data.year} \u00b7 s\u00e9rie sint\u00e9tica de demonstra\u00e7\u00e3o` : data?.year ? `${data.year} ? volumes com cobertura parcial` : "Volumes registrados por mes"} entries={entries} loading={loading} error={error} empty="Sem registros para este ano" />
}
function DailyTable({ comparison }) {
  if (!comparison?.daily?.length) return null
  return <section className="dashboard-section water-use-table">
    <header className="usage-volume-heading"><div><h4>Registros diários</h4><p>Dias com volume atribuível à outorga.</p></div></header>
    <div className="table-wrap responsive-data-wrap"><table className="responsive-data-table">
      <thead><tr><th scope="col">Data</th><th scope="col">Volume registrado</th><th scope="col">Excesso diário</th></tr></thead>
      <tbody>{comparison.daily.map((row) => <tr key={row.date}>
        <td data-label="Data">{date(row.date)}</td>
        <td data-label="Volume registrado">{row.volume_m3 == null ? '—' : `${fmt(row.volume_m3)} m³`}</td>
        <td data-label="Excesso diário">{row.extrapolated_m3 == null ? '—' : Number(row.extrapolated_m3) > 0
          ? <strong className="water-use-excess">{fmt(row.extrapolated_m3)} m³</strong> : 'Sem excesso registrado'}</td>
      </tr>)}</tbody>
    </table></div>
  </section>
}

export default function WaterUseOverview({ outorgas = [], comparisons = [], dashboard, onNavigate, loadError = '', isDemo = false }) {
  // Demo permits use a visibly synthetic local series; saved demo readings are never presented as measured.
  const permits = useMemo(() => outorgas, [outorgas])
  const [selectedId, setSelectedId] = useState('')
  const apiSelected = permits.find((item) => String(item.id) === selectedId) || permits[0]
  const demo = useMemo(() => isDemo && (!apiSelected || apiSelected.is_demo) ? waterUseDemo(new Date(), apiSelected) : null, [isDemo, apiSelected])
  const selected = apiSelected || demo?.permit
  const comparison = demo?.comparison ?? comparisons.find((item) => item.outorga_id === selected?.id)
  const year = Number(new Intl.DateTimeFormat('en', { timeZone: 'America/Sao_Paulo', year: 'numeric' }).format(new Date()))
  const [annual, setAnnual] = useState(null)
  const [annualLoading, setAnnualLoading] = useState(false)
  const [annualError, setAnnualError] = useState('')
  useEffect(() => {
    if (!selected?.id || demo) { setAnnual(null); return }
    let active = true
    setAnnual(null); setAnnualError(''); setAnnualLoading(true)
    waterService.annualOutorgaUsage(selected.id, year).then(({ data }) => { if (active) setAnnual(data) })
      .catch(() => { if (active) setAnnualError('Não foi possível carregar o histórico anual.') })
      .finally(() => { if (active) setAnnualLoading(false) })
    return () => { active = false }
  }, [selected?.id, year, demo])
  if (loadError) return <section className="water-use-empty" role="alert"><strong>Não foi possível carregar o uso hídrico.</strong><span>{loadError}</span></section>
  if (!selected) return <section className="water-use-overview water-use-unconfigured" aria-label="Acompanhamento da outorga"><div className="water-use-empty"><span className="water-use-empty-icon"><FileText size={23} /></span><div><h3>Comece por uma outorga</h3><p>Cadastre os limites para acompanhar o uso da água.</p></div>{onNavigate && <button type="button" className="button primary" onClick={() => onNavigate('Outorga')}>Cadastrar outorga <ArrowRight size={16} /></button>}</div></section>
  return <section className="water-use-overview" aria-label="Acompanhamento da outorga">
    {permits.length > 1 && <div className="water-use-toolbar"> <label className="water-use-select"><span>Outorga</span><select value={String(selected.id)} onChange={(event) => setSelectedId(event.target.value)}>{permits.map((item) => <option value={item.id} key={item.id}>{item.name} · {item.permit_number}</option>)}</select></label></div>}
    <div className="water-use-summary"><div><span className="water-summary-icon"><FileText size={19} /></span><div><small>OUTORGA</small><h3>{selected.name}</h3><p>Portaria {selected.permit_number} · {selected.water_body}</p>{(demo || selected.is_demo) && <small className="water-use-demo-notice">Dados de demonstração</small>}</div></div><div className="water-summary-dates"><span>Emissão <strong>{date(selected.issued_on)}</strong></span><span>Válida até <strong>{date(selected.valid_until)}</strong></span></div></div>
    <GrantDashboard comparison={comparison} dashboard={demo?.dashboard ?? dashboard} />
    <div className="water-use-extra"><AnnualChart data={demo?.annual ?? annual} loading={!demo && annualLoading} error={demo ? '' : annualError} /><DailyAvailability comparison={comparison} /></div>
    <DailyTable comparison={comparison} />
  </section>
}
