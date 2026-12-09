import { useCallback, useEffect, useRef, useState } from 'react'
import {
  CloudRain,
  Droplets,
  ExternalLink,
  Gauge,
  MapPin,
  RefreshCw,
  Sun,
  Thermometer,
  Wind,
} from 'lucide-react'
import ScrapingSearchLoader from './ScrapingSearchLoader'
import { errorMessage } from '../api/client'
import { meteorologyService } from '../services/triton'

const PAGE_SIZE = 10

const fmt = (val, digits = 1) => (
  val == null || !Number.isFinite(Number(val))
    ? '—'
    : Number(val).toLocaleString('pt-BR', { maximumFractionDigits: digits })
)

const fmtBrDate = (iso) => {
  if (!iso) return '—'
  const p = String(iso).split('-')
  return p.length === 3 ? `${p[2]}/${p[1]}/${p[0]}` : iso
}

export default function MeteorologyTab({ propertyId, property, initialWeather = null }) {
  const [status, setStatus] = useState(initialWeather ? 'ready' : 'scraping')
  const [progress, setProgress] = useState(null)
  const [elapsed, setElapsed] = useState(0)
  const [weather, setWeather] = useState(initialWeather)
  const [isDemo, setIsDemo] = useState(Boolean(initialWeather?.is_demo))
  const [error, setError] = useState('')
  const [page, setPage] = useState(1)
  const timerRef = useRef(null)
  const mountedRef = useRef(true)

  const clearTimer = () => {
    if (timerRef.current) {
      clearTimeout(timerRef.current)
      timerRef.current = null
    }
  }

  const runLiveMonthlyScrape = useCallback(async () => {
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
        const res = await meteorologyService.pollLiveMonthly(propertyId, jobId)
        if (!mountedRef.current) return
        const payload = res.data
        if (payload.status === 'ready') {
          setWeather(payload.weather)
          setIsDemo(Boolean(payload.is_demo))
          setElapsed(payload.elapsed_seconds || 0)
          setStatus('ready')
          setPage(1)
          return
        }
        if (payload.status === 'failed') {
          setError(payload.error || 'Não foi possível coletar os dados meteorológicos do mês atual.')
          setStatus('failed')
          return
        }
        setProgress(payload.progress || null)
        setElapsed(payload.elapsed_seconds || 0)
        timerRef.current = setTimeout(() => poll(jobId), 1100)
      } catch (err) {
        if (!mountedRef.current) return
        setError(errorMessage(err))
        setStatus('failed')
      }
    }

    try {
      const startRes = await meteorologyService.startLiveMonthly(propertyId)
      if (!mountedRef.current) return
      const payload = startRes.data
      if (payload.status === 'ready') {
        setWeather(payload.weather)
        setIsDemo(Boolean(payload.is_demo))
        setStatus('ready')
        return
      }
      setProgress(payload.progress || null)
      timerRef.current = setTimeout(() => poll(payload.job_id), 900)
    } catch (err) {
      if (!mountedRef.current) return
      setError(errorMessage(err))
      setStatus('failed')
    }
  }, [propertyId, property?.city, property?.state])

  useEffect(() => {
    mountedRef.current = true
    if (!initialWeather) runLiveMonthlyScrape()
    return () => {
      mountedRef.current = false
      clearTimer()
    }
  }, [initialWeather, runLiveMonthlyScrape])

  const summary = weather?.resumo_periodo || {}
  const dailyRows = [...(weather?.relatorio_diario || [])].reverse()
  const totalPages = Math.max(1, Math.ceil(dailyRows.length / PAGE_SIZE))
  const currentPage = Math.min(page, totalPages)
  const visibleRows = dailyRows.slice((currentPage - 1) * PAGE_SIZE, currentPage * PAGE_SIZE)

  const cards = [
    { label: 'TEMPERATURA MÉDIA', value: summary.temp_media_c, unit: '°C', digits: 1, Icon: Thermometer, note: 'Média diária no mês atual' },
    { label: 'CHUVA ACUMULADA', value: summary.chuva_acumulada_mm, unit: 'mm', digits: 1, Icon: CloudRain, note: 'Total precipitado no mês' },
    { label: 'UMIDADE RELATIVA MÉDIA', value: summary.umidade_media_pct, unit: '%', digits: 1, Icon: Droplets, note: 'Escala de 1 a 100%' },
    { label: 'PONTO DE ORVALHO MÉDIO', value: summary.ponto_orvalho_medio_c, unit: '°C', digits: 1, Icon: Thermometer, note: 'Temperatura de saturação do ar' },
    { label: 'VELOCIDADE DO VENTO', value: summary.vento_medio_kmh, unit: 'km/h', digits: 1, Icon: Wind, note: 'Velocidade média diária' },
    { label: 'PRESSÃO ATMOSFÉRICA', value: summary.pressao_media_hpa, unit: 'hPa', digits: 1, Icon: Gauge, note: 'Pressão barométrica média' },
    { label: 'LUMINOSIDADE / RADIAÇÃO (FAO-56)', value: summary.radiacao_solar_media_mj_m2, unit: 'MJ/m²/dia', digits: 2, Icon: Sun, note: 'Equação Hargreaves-Samani (FAO-56)' },
  ]

  return (
    <div className="monitor-page weather-page">
      <header className="monitor-heading">
        <div>
          <p className="eyebrow">METEOROLOGIA · RETROSPECTIVA MENSAL</p>
          <h2>Condições meteorológicas do mês atual</h2>
          <p>Coleta ao vivo da estação mais próxima a partir do município e UF cadastrados na propriedade.</p>
        </div>
        {status === 'ready' && !isDemo && (
          <div className="level-heading-actions">
            <button type="button" className="button secondary" onClick={runLiveMonthlyScrape}>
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
          scopeLabel="retrospectiva meteorológica do mês atual"
        />
      )}

      {status === 'failed' && (
        <div className="dashboard-error" role="alert">
          <div>
            <b>Não foi possível coletar a retrospectiva meteorológica do mês</b>
            <p>{error}</p>
          </div>
          <button type="button" className="button secondary" onClick={runLiveMonthlyScrape}>
            Tentar novamente
          </button>
        </div>
      )}

      {status === 'ready' && weather && (
        <>
          <div className="weather-summary">
            <div>
              <span className="metric-label">ESTAÇÃO MAIS PRÓXIMA LOCALIZADA</span>
              <strong>{weather.localidade_referencia || `${weather.municipio_solicitado} - ${weather.uf}`}</strong>
              <small>
                Propriedade em {weather.municipio_solicitado}/{weather.uf}
                {weather.altitude_m != null ? ` · Altitude ${fmt(weather.altitude_m, 0)} m` : ''}
              </small>
            </div>
            <div>
              <span className="metric-label">PERÍODO COLETADO (MÊS ATUAL)</span>
              <strong>{fmtBrDate(summary.data_inicio)} a {fmtBrDate(summary.data_fim)}</strong>
              <small>{summary.dias_analisados || dailyRows.length} dia(s) consolidados em tempo real.</small>
            </div>
            <div>
              <span className="metric-label">FONTE DO WEB SCRAPING</span>
              <strong>
                {isDemo ? 'Simulação local' : 'Meteostat + FAO-56'}
              </strong>
              <small>
                {weather.url_fonte ? (
                  <a className="scraping-source-link" href={weather.url_fonte} target="_blank" rel="noreferrer">
                    Abrir tabela de origem <ExternalLink size={12} aria-hidden="true" />
                  </a>
                ) : (
                  <span className="inline-link"><MapPin size={12} aria-hidden="true" /> Consulta sem persistência em BD</span>
                )}
              </small>
            </div>
          </div>

          <div className="weather-variable-grid">
            {cards.map(({ label, value, unit, digits, Icon, note }) => (
              <article className={`weather-variable${value == null ? ' missing' : ''}`} key={label}>
                <div className="evap-kpi-top">
                  <span className="metric-label">{label}</span>
                  <span className="evap-kpi-icon"><Icon size={16} aria-hidden="true" /></span>
                </div>
                {value != null ? (
                  <>
                    <strong>{fmt(value, digits)} <small>{unit}</small></strong>
                    <span>{note}</span>
                  </>
                ) : (
                  <>
                    <strong>Sem leitura</strong>
                    <span>Variável indisponível na estação para o período.</span>
                  </>
                )}
              </article>
            ))}
          </div>

          <section className="plain-panel weather-history">
            <div className="evap-panel-head">
              <div>
                <p className="eyebrow">LEITURAS DIÁRIAS DO MÊS</p>
                <h3>Histórico diário consolidado</h3>
              </div>
              <span className="status-tag">{dailyRows.length} dias</span>
            </div>

            <div className="table-wrap responsive-data-wrap">
              <table className="responsive-data-table">
                <thead>
                  <tr>
                    <th>Data</th>
                    <th>Temp. média</th>
                    <th>Chuva diária</th>
                    <th>Umidade média</th>
                    <th>Ponto de orvalho</th>
                    <th>Vento médio</th>
                    <th>Pressão atm.</th>
                    <th>Luminosidade FAO-56</th>
                  </tr>
                </thead>
                <tbody>
                  {visibleRows.map((day) => (
                    <tr key={day.data}>
                      <td data-label="Data"><b>{fmtBrDate(day.data)}</b></td>
                      <td data-label="Temp. média">{day.temp_media_c == null ? '—' : `${fmt(day.temp_media_c, 1)} °C`}</td>
                      <td data-label="Chuva diária">{day.chuva_mm == null ? '—' : `${fmt(day.chuva_mm, 1)} mm`}</td>
                      <td data-label="Umidade média">{day.umidade_media_pct == null ? '—' : `${fmt(day.umidade_media_pct, 1)}%`}</td>
                      <td data-label="Ponto de orvalho">{day.ponto_orvalho_medio_c == null ? '—' : `${fmt(day.ponto_orvalho_medio_c, 1)} °C`}</td>
                      <td data-label="Vento médio">{day.vento_medio_kmh == null ? '—' : `${fmt(day.vento_medio_kmh, 1)} km/h`}</td>
                      <td data-label="Pressão atm.">{day.pressao_media_hpa == null ? '—' : `${fmt(day.pressao_media_hpa, 1)} hPa`}</td>
                      <td data-label="Luminosidade FAO-56">{day.radiacao_solar_mj_m2 == null ? '—' : `${fmt(day.radiacao_solar_mj_m2, 2)} MJ/m²/dia`}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            {dailyRows.length > PAGE_SIZE && (
              <div className="level-pagination">
                <span>{dailyRows.length} dias · página {currentPage} de {totalPages}</span>
                <div>
                  <button type="button" className="small-button" disabled={currentPage <= 1} onClick={() => setPage(currentPage - 1)}>
                    Anterior
                  </button>
                  <button type="button" className="small-button" disabled={currentPage >= totalPages} onClick={() => setPage(currentPage + 1)}>
                    Próxima
                  </button>
                </div>
              </div>
            )}
          </section>
        </>
      )}
    </div>
  )
}
