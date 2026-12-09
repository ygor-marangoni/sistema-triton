import { lazy, Suspense, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  Activity,
  BookOpen,
  CloudRain,
  CloudSun,
  Droplets,
  ExternalLink,
  Gauge,
  MapPin,
  RefreshCw,
  Sun,
  Waves,
} from 'lucide-react'
import ScrapingSearchLoader from './ScrapingSearchLoader'
import MonitoringEmptyState from './MonitoringEmptyState'
import { errorMessage } from '../api/client'
import { waterService } from '../services/triton'

const BalanceMap = lazy(() => import('./BalanceMap'))

const MONTH_NAMES = [
  'Janeiro', 'Fevereiro', 'Março', 'Abril', 'Maio', 'Junho',
  'Julho', 'Agosto', 'Setembro', 'Outubro', 'Novembro', 'Dezembro',
]
const MONTH_SHORT = ['Jan', 'Fev', 'Mar', 'Abr', 'Mai', 'Jun', 'Jul', 'Ago', 'Set', 'Out', 'Nov', 'Dez']
const PAGE_SIZE = 10

const fmt = (val, digits = 2) => (
  val == null || !Number.isFinite(Number(val))
    ? '—'
    : Number(val).toLocaleString('pt-BR', { maximumFractionDigits: digits })
)

const fmtBrDate = (iso) => {
  if (!iso) return '—'
  const p = String(iso).split('-')
  return p.length === 3 ? `${p[2]}/${p[1]}/${p[0]}` : iso
}

function MonthlyEvaporationChart({ monthlySeries = [], selectedPeriod, onSelectMonth }) {
  if (!monthlySeries.length) return null
  const maxVal = Math.max(
    1,
    ...monthlySeries.flatMap((m) => [Number(m.evap_penman_total_m3 || 0), Number(m.rain_total_m3 || 0)]),
  )

  return (
    <section className="plain-panel evap-chart-panel" aria-label="Evolução mensal de evaporação e chuva">
      <div className="evap-panel-head">
        <div>
          <p className="eyebrow">SÉRIE MENSAL DO ANO ATUAL</p>
          <h3>Evaporação da lâmina vs. precipitação direta (m³)</h3>
        </div>
        <div className="evap-chart-legend">
          <span><i className="is-evap" />Evaporação Penman (m³)</span>
          <span><i className="is-rain" />Chuva na lâmina (m³)</span>
        </div>
      </div>

      <div className="evap-bars-grid">
        {monthlySeries.map((item) => {
          const evap = Number(item.evap_penman_total_m3 || 0)
          const rain = Number(item.rain_total_m3 || 0)
          const evapPct = Math.max(4, Math.round((evap / maxVal) * 100))
          const rainPct = rain > 0 ? Math.max(4, Math.round((rain / maxVal) * 100)) : 0
          const isSelected = String(selectedPeriod) === String(item.month)
          return (
            <button
              type="button"
              key={item.month}
              className={`evap-bar-col${isSelected ? ' is-selected' : ''}`}
              onClick={() => onSelectMonth(isSelected ? 'annual' : String(item.month))}
              title={`${MONTH_NAMES[item.month - 1]}: Evaporação ${fmt(evap, 2)} m³ · Chuva ${fmt(rain, 2)} m³`}
            >
              <div className="evap-bar-pair">
                <span className="evap-bar is-evap" style={{ height: `${evapPct}%` }} />
                <span className="evap-bar is-rain" style={{ height: `${rainPct}%` }} />
              </div>
              <strong>{MONTH_SHORT[item.month - 1]}</strong>
              <small>{fmt(evap, 1)} m³</small>
            </button>
          )
        })}
      </div>
    </section>
  )
}

export default function EvaporationTab({
  propertyId,
  property,
  meters = [],
  reservoirs = [],
  metersError = false,
  reservoirsError = false,
  onNavigate,
  onAddReservoir,
  initialDashboard = null,
}) {
  const [status, setStatus] = useState(initialDashboard ? 'ready' : 'scraping')
  const [progress, setProgress] = useState(null)
  const [elapsed, setElapsed] = useState(0)
  const [data, setData] = useState(initialDashboard)
  const [isDemo, setIsDemo] = useState(Boolean(initialDashboard?.is_demo))
  const [error, setError] = useState('')
  const [selectedPeriod, setSelectedPeriod] = useState('annual')
  const [page, setPage] = useState(1)
  const timerRef = useRef(null)
  const mountedRef = useRef(true)

  const clearTimer = () => {
    if (timerRef.current) {
      clearTimeout(timerRef.current)
      timerRef.current = null
    }
  }

  const runLiveScrape = useCallback(async () => {
    if (!propertyId) return
    clearTimer()
    setStatus('scraping')
    setError('')
    setProgress({
      requested_city: property?.city,
      requested_state: property?.state,
      completed_blocks: 0,
      total_blocks: null,
    })

    const poll = async (jobId) => {
      try {
        const res = await waterService.pollLiveEvaporation(propertyId, jobId)
        if (!mountedRef.current) return
        const payload = res.data
        if (payload.status === 'ready') {
          setData(payload.dashboard)
          setIsDemo(Boolean(payload.is_demo))
          setElapsed(payload.elapsed_seconds || 0)
          setStatus('ready')
          setPage(1)
          return
        }
        if (payload.status === 'failed') {
          setError(payload.error || 'Não foi possível concluir a busca meteorológica.')
          setStatus('failed')
          return
        }
        setProgress(payload.progress || null)
        setElapsed(payload.elapsed_seconds || 0)
        timerRef.current = setTimeout(() => poll(jobId), 1300)
      } catch (err) {
        if (!mountedRef.current) return
        setError(errorMessage(err))
        setStatus('failed')
      }
    }

    try {
      const startRes = await waterService.startLiveEvaporation(propertyId)
      if (!mountedRef.current) return
      const payload = startRes.data
      if (payload.status === 'ready') {
        setData(payload.dashboard)
        setIsDemo(Boolean(payload.is_demo))
        setStatus('ready')
        return
      }
      setProgress(payload.progress || null)
      timerRef.current = setTimeout(() => poll(payload.job_id), 1000)
    } catch (err) {
      if (!mountedRef.current) return
      setError(errorMessage(err))
      setStatus('failed')
    }
  }, [propertyId, property?.city, property?.state])

  useEffect(() => {
    mountedRef.current = true
    if (!initialDashboard) runLiveScrape()
    return () => {
      mountedRef.current = false
      clearTimer()
    }
  }, [initialDashboard, runLiveScrape])

  const activeSummary = useMemo(() => {
    if (!data) return null
    if (selectedPeriod === 'annual') return data.annual_summary
    return (data.monthly_series || []).find((m) => String(m.month) === String(selectedPeriod)) || data.annual_summary
  }, [data, selectedPeriod])

  const filteredDaily = useMemo(() => {
    const rows = [...(data?.daily_series || [])].reverse()
    if (selectedPeriod === 'annual') return rows
    return rows.filter((r) => String(r.month) === String(selectedPeriod))
  }, [data?.daily_series, selectedPeriod])

  const totalPages = Math.max(1, Math.ceil(filteredDaily.length / PAGE_SIZE))
  const currentPage = Math.min(page, totalPages)
  const visibleDaily = filteredDaily.slice((currentPage - 1) * PAGE_SIZE, currentPage * PAGE_SIZE)

  const weather = data?.weather
  const scrapedStation = weather?.coordinates?.latitude != null && weather?.coordinates?.longitude != null
    ? {
        name: weather.reference_locality || `${weather.requested_city}/${weather.requested_state}`,
        latitude: weather.coordinates.latitude,
        longitude: weather.coordinates.longitude,
      }
    : null

  return (
    <div className="monitor-page water-balance-page">
      <header className="monitor-heading">
        <div>
          <p className="eyebrow">RESERVATÓRIO E CLIMA</p>
          <h2>Evaporação e balanço hídrico</h2>
          <p>Estimativa física (Penman / FAO-56) e balanço operacional cruzando clima ao vivo, área da lâmina e hidrômetros.</p>
        </div>
        {status === 'ready' && !isDemo && (
          <div className="level-heading-actions">
            <button type="button" className="button secondary" onClick={runLiveScrape}>
              <RefreshCw size={15} aria-hidden="true" />
              Executar nova coleta
            </button>
          </div>
        )}
      </header>

      {status === 'scraping' && (
        <ScrapingSearchLoader
          property={property}
          progress={progress}
          elapsedSeconds={elapsed}
          scopeLabel="série diária de 01/01 até hoje"
        />
      )}

      {status === 'failed' && (
        <div className="dashboard-error" role="alert">
          <div>
            <b>Não foi possível coletar os dados meteorológicos da região</b>
            <p>{error}</p>
          </div>
          <button type="button" className="button secondary" onClick={runLiveScrape}>
            Tentar novamente
          </button>
        </div>
      )}

      {status === 'ready' && data && !data.has_reservoir && (
        <MonitoringEmptyState
          icon={Waves}
          label="RESERVATÓRIO NECESSÁRIO"
          title="Cadastre um reservatório para calcular a evaporação"
          description={`Os dados meteorológicos de ${weather?.reference_locality || property?.city || 'sua região'} foram coletados, mas o cálculo de volume evaporado depende das dimensões da lâmina d'água.`}
          actionLabel={onAddReservoir ? 'Cadastrar reservatório' : 'Ver estação e nível'}
          onAction={onAddReservoir || (() => onNavigate?.('Estação / nível'))}
        />
      )}

      {status === 'ready' && data?.has_reservoir && activeSummary && (
        <>
          <div className="evap-toolbar-bar">
            <div className="evap-origin-info">
              <span className="scraping-origin-pill">
                <MapPin size={14} aria-hidden="true" />
                Estação: <b>{weather?.reference_locality || `${property?.city} - ${property?.state}`}</b>
                {weather?.altitude_m != null && ` · ${fmt(weather.altitude_m, 0)} m`}
              </span>
              {weather?.source_url && (
                <a className="scraping-source-link" href={weather.source_url} target="_blank" rel="noreferrer">
                  Ver fonte Meteostat <ExternalLink size={13} aria-hidden="true" />
                </a>
              )}
              {isDemo && <span className="status-tag">Dados de simulação</span>}
            </div>

            <label className="evap-period-picker">
              <span>Período</span>
              <select
                aria-label="Período de análise"
                value={selectedPeriod}
                onChange={(e) => { setSelectedPeriod(e.target.value); setPage(1) }}
              >
                <option value="annual">
                  Acumulado no ano ({fmtBrDate(data.annual_summary?.period_start)} a {fmtBrDate(data.annual_summary?.period_end)})
                </option>
                {(data.monthly_series || []).map((m) => (
                  <option key={m.month} value={String(m.month)}>
                    {MONTH_NAMES[m.month - 1]} ({m.days_count} dias)
                  </option>
                ))}
              </select>
            </label>
          </div>

          <div className="evap-kpi-grid">
            <article className="evap-kpi-card is-primary">
              <div className="evap-kpi-top">
                <span className="metric-label">EVAPORAÇÃO FÍSICA (PENMAN / FAO-56)</span>
                <span className="evap-kpi-icon"><Sun size={18} aria-hidden="true" /></span>
              </div>
              <strong>
                {activeSummary.evap_penman_total_m3 == null
                  ? 'Sem nível medido'
                  : `${fmt(activeSummary.evap_penman_total_m3, 2)} m³`}
              </strong>
              <small>
                Taxa média: <b>{fmt(activeSummary.evap_penman_mean_mm_day, 2)} mm/dia</b>
                {' · '}Lâmina acumulada: {fmt(activeSummary.evap_penman_total_mm, 1)} mm
                {activeSummary.et0_fao56_mean_mm_day != null && ` · ET₀ ref.: ${fmt(activeSummary.et0_fao56_mean_mm_day, 2)} mm/dia`}
              </small>
            </article>

            <article className="evap-kpi-card">
              <div className="evap-kpi-top">
                <span className="metric-label">PERDA PELO BALANÇO HÍDRICO</span>
                <span className="evap-kpi-icon"><Activity size={18} aria-hidden="true" /></span>
              </div>
              <strong>
                {activeSummary.balance_residual_m3 == null
                  ? 'Dados parciais'
                  : activeSummary.balance_residual_m3 < 0
                    ? `Ganho líquido (+${fmt(Math.abs(activeSummary.balance_residual_m3), 2)} m³)`
                    : `${fmt(activeSummary.balance_residual_m3, 2)} m³`}
              </strong>
              <small>
                {activeSummary.balance_residual_m3 == null
                  ? 'Requer leituras simultâneas de entrada, saída e nível.'
                  : activeSummary.balance_residual_m3 < 0
                    ? 'Aporte externo ou recarga além do volume bombeado no período.'
                    : `Equivalente a ${fmt(activeSummary.balance_residual_mm_day, 2)} mm/dia (Entrada + Chuva − Saída − ΔV).`}
              </small>
            </article>

            <article className="evap-kpi-card">
              <div className="evap-kpi-top">
                <span className="metric-label">ÁREA DA LÂMINA D’ÁGUA</span>
                <span className="evap-kpi-icon"><Waves size={18} aria-hidden="true" /></span>
              </div>
              <strong>
                {activeSummary.current_area_m2 == null ? '—' : `${fmt(activeSummary.current_area_m2, 1)} m²`}
              </strong>
              <small>
                Nível atual: <b>{fmt(activeSummary.current_level_m, 2)} m</b>
                {' · '}Volume: {fmt(activeSummary.current_volume_m3, 1)} m³
                {' · '}Área média: {fmt(activeSummary.mean_area_m2, 1)} m²
              </small>
            </article>

            <article className="evap-kpi-card">
              <div className="evap-kpi-top">
                <span className="metric-label">CHUVA DIRETA NO RESERVATÓRIO</span>
                <span className="evap-kpi-icon"><CloudRain size={18} aria-hidden="true" /></span>
              </div>
              <strong>
                {activeSummary.rain_total_m3 == null ? `${fmt(activeSummary.rain_total_mm, 1)} mm` : `${fmt(activeSummary.rain_total_m3, 2)} m³`}
              </strong>
              <small>
                Precipitação acumulada: <b>{fmt(activeSummary.rain_total_mm, 1)} mm</b> em {activeSummary.days_count} dias analisados.
              </small>
            </article>
          </div>

          <section className="plain-panel evap-flow-strip" aria-label="Componentes do balanço operacional no período">
            <div className="evap-flow-item">
              <span>Entrada (hidrômetros)</span>
              <strong className="is-positive">{activeSummary.inflow_total_m3 == null ? '—' : `+ ${fmt(activeSummary.inflow_total_m3, 1)} m³`}</strong>
            </div>
            <div className="evap-flow-item">
              <span>Chuva na lâmina</span>
              <strong className="is-positive">{activeSummary.rain_total_m3 == null ? '—' : `+ ${fmt(activeSummary.rain_total_m3, 1)} m³`}</strong>
            </div>
            <div className="evap-flow-item">
              <span>Saída (hidrômetros)</span>
              <strong className="is-negative">{activeSummary.outflow_total_m3 == null ? '—' : `− ${fmt(activeSummary.outflow_total_m3, 1)} m³`}</strong>
            </div>
            <div className="evap-flow-item">
              <span>Variação armazenada (ΔV)</span>
              <strong>{activeSummary.delta_volume_m3 == null ? '—' : `${activeSummary.delta_volume_m3 >= 0 ? '+' : ''}${fmt(activeSummary.delta_volume_m3, 1)} m³`}</strong>
            </div>
          </section>

          <MonthlyEvaporationChart
            monthlySeries={data.monthly_series}
            selectedPeriod={selectedPeriod}
            onSelectMonth={(next) => { setSelectedPeriod(next); setPage(1) }}
          />

          {property && (
            <Suspense fallback={<div className="balance-map-placeholder">Carregando mapa…</div>}>
              <BalanceMap
                property={property}
                meters={meters}
                reservoirs={reservoirs}
                scrapedStation={scrapedStation}
                metersError={metersError}
                reservoirsError={reservoirsError}
              />
            </Suspense>
          )}

          <section className="plain-panel evap-table-panel">
            <div className="evap-panel-head">
              <div>
                <p className="eyebrow">MEMÓRIA DE CÁLCULO DIÁRIA</p>
                <h3>Clima, lâmina d’água e evaporação dia a dia</h3>
              </div>
              <span className="status-tag">{filteredDaily.length} dias no período</span>
            </div>

            <div className="table-wrap responsive-data-wrap">
              <table className="responsive-data-table">
                <thead>
                  <tr>
                    <th>Data</th>
                    <th>Nível / Área</th>
                    <th>Temp. / Orvalho</th>
                    <th>Umidade</th>
                    <th>Vento / Pressão</th>
                    <th>Radiação FAO-56</th>
                    <th>Chuva</th>
                    <th>Entrada / Saída</th>
                    <th>Evap. Penman</th>
                  </tr>
                </thead>
                <tbody>
                  {visibleDaily.map((row) => (
                    <tr key={row.date}>
                      <td data-label="Data"><b>{fmtBrDate(row.date)}</b></td>
                      <td data-label="Nível / Área">
                        {row.level_m == null ? '—' : `${fmt(row.level_m, 2)} m · ${fmt(row.area_m2, 0)} m²`}
                      </td>
                      <td data-label="Temp. / Orvalho">
                        {fmt(row.temp_media_c, 1)} °C <small className="muted">/ {fmt(row.ponto_orvalho_medio_c, 1)} °C</small>
                      </td>
                      <td data-label="Umidade">{row.umidade_media_pct == null ? '—' : `${fmt(row.umidade_media_pct, 1)}%`}</td>
                      <td data-label="Vento / Pressão">
                        {fmt(row.vento_medio_kmh, 1)} km/h <small className="muted">· {fmt(row.pressao_media_hpa, 0)} hPa</small>
                      </td>
                      <td data-label="Radiação FAO-56">
                        {row.radiacao_solar_mj_m2 == null ? '—' : `${fmt(row.radiacao_solar_mj_m2, 2)} MJ/m²`}
                      </td>
                      <td data-label="Chuva">
                        {fmt(row.chuva_mm, 1)} mm{row.rain_m3 != null && row.chuva_mm > 0 ? ` (${fmt(row.rain_m3, 2)} m³)` : ''}
                      </td>
                      <td data-label="Entrada / Saída">
                        +{fmt(row.inflow_m3, 0)} / −{fmt(row.outflow_m3, 0)} m³
                      </td>
                      <td data-label="Evap. Penman">
                        <b>{row.evap_penman_m3 == null ? '—' : `${fmt(row.evap_penman_m3, 2)} m³`}</b>
                        {row.evap_penman_mm != null && <small className="muted"> ({fmt(row.evap_penman_mm, 2)} mm)</small>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            <div className="level-pagination">
              <span>{filteredDaily.length} dias · página {currentPage} de {totalPages}</span>
              <div>
                <button type="button" className="small-button" disabled={currentPage <= 1} onClick={() => setPage(currentPage - 1)}>
                  Anterior
                </button>
                <button type="button" className="small-button" disabled={currentPage >= totalPages} onClick={() => setPage(currentPage + 1)}>
                  Próxima
                </button>
              </div>
            </div>
          </section>

          <section className="evap-explainers-grid" aria-label="Explicação dos métodos de cálculo">
            <article className="evap-explainer-card">
              <div className="evap-explainer-head">
                <span className="evap-explainer-icon"><CloudSun size={20} aria-hidden="true" /></span>
                <div>
                  <p className="eyebrow">MÉTODO 1 · FÍSICO-ATMOSFÉRICO</p>
                  <h3>Como funciona a Evaporação Penman / FAO-56</h3>
                </div>
              </div>
              <p>
                Estima diretamente a perda de água livre para a atmosfera combinando o <b>termo radiativo</b> (luminosidade/radiação solar global FAO-56 em MJ/m²/dia com albedo da água aberta de 8%) e o <b>termo aerodinâmico</b> (déficit de pressão de vapor calculado via temperatura média, umidade e ponto de orvalho, ponderado pela pressão atmosférica e pela velocidade do vento convertida a 2 m de altura).
              </p>
              <p>
                A lâmina evaporada diária (em <code>mm/dia</code>) é multiplicada pela <b>área real do espelho d’água</b> <code>A(z)</code> naquele dia — obtida da geometria tronco-piramidal do reservatório e do nível medido pela estação fluviométrica — resultando no volume evaporado em <code>m³</code>.
              </p>
            </article>

            <article className="evap-explainer-card">
              <div className="evap-explainer-head">
                <span className="evap-explainer-icon"><BookOpen size={20} aria-hidden="true" /></span>
                <div>
                  <p className="eyebrow">MÉTODO 2 · CONSERVAÇÃO DE VOLUME</p>
                  <h3>Como funciona o Balanço Hídrico Operacional</h3>
                </div>
              </div>
              <p>
                Aplica o balanço de massa sobre o reservatório no intervalo analisado: soma todo o volume bombeado pelos <b>hidrômetros de entrada</b> com o ganho direto da <b>chuva incidente sobre a lâmina</b>, subtrai o volume retirado pelos <b>hidrômetros de saída</b> e compara com a <b>variação de volume armazenado (ΔV)</b> medida pela estação de nível.
              </p>
              <p>
                Enquanto o Método 1 isola especificamente a evaporação atmosférica, o Balanço Hídrico revela a <b>perda residual operacional total</b> — permitindo identificar também infiltrações no solo, extravasamentos ou aportes superficiais externos não medidos pelos hidrômetros.
              </p>
            </article>
          </section>
        </>
      )}
    </div>
  )
}
