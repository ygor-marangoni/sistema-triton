import { CloudSun, ExternalLink, MapPin, Search } from 'lucide-react'

function formatBrDate(iso) {
  if (!iso) return ''
  const parts = String(iso).split('-')
  return parts.length === 3 ? `${parts[2]}/${parts[1]}/${parts[0]}` : iso
}

export default function ScrapingSearchLoader({
  property,
  progress,
  elapsedSeconds = 0,
  scopeLabel = 'série histórica do ano atual',
}) {
  const city = progress?.requested_city || property?.city || 'sua região'
  const state = progress?.requested_state || property?.state || ''
  const regionLabel = state ? `${city} / ${state}` : city
  const stationName = progress?.localidade_referencia
  const sourceUrl = progress?.url_fonte
  const completed = Number(progress?.completed_blocks || 0)
  const total = Number(progress?.total_blocks || 0)
  const pct = total > 0 ? Math.min(100, Math.round((completed / total) * 100)) : null
  const periodText = progress?.period_start && progress?.period_end
    ? `${formatBrDate(progress.period_start)} a ${formatBrDate(progress.period_end)}`
    : null

  return (
    <section className="scraping-loader-card" role="status" aria-live="polite">
      <div className="scraping-loader-visual" aria-hidden="true">
        <span className="scraping-loader-ring scraping-loader-ring-outer" />
        <span className="scraping-loader-ring scraping-loader-ring-inner" />
        <span className="scraping-loader-cloud">
          <CloudSun size={26} strokeWidth={1.6} />
        </span>
        <span className="scraping-loader-magnifier">
          <Search size={24} strokeWidth={2.2} />
        </span>
      </div>

      <div className="scraping-loader-body">
        <p className="eyebrow">WEB SCRAPING EM EXECUÇÃO</p>
        <h3>Estamos buscando os dados de meteorologia da sua região</h3>
        <p className="scraping-loader-copy">
          {stationName
            ? <>Coletando em tempo real a {scopeLabel} na estação mais próxima localizada para <b>{regionLabel}</b>. Isso pode demorar alguns segundos — você pode navegar livremente pelo sistema enquanto a busca é concluída.</>
            : <>Localizando automaticamente a estação meteorológica mais próxima de <b>{regionLabel}</b> e preparando os lotes de leitura. Isso pode demorar alguns segundos.</>}
        </p>

        <div className="scraping-loader-meta">
          <span className="scraping-origin-pill">
            <MapPin size={14} aria-hidden="true" />
            {stationName ? <>Estação: <b>{stationName}</b></> : <>Buscando estação para <b>{regionLabel}</b>…</>}
          </span>
          {sourceUrl && (
            <a className="scraping-source-link" href={sourceUrl} target="_blank" rel="noreferrer">
              Fonte: meteostat.net <ExternalLink size={13} aria-hidden="true" />
            </a>
          )}
          {periodText && <span className="scraping-period-pill">Período: {periodText}</span>}
        </div>

        {total > 0 && (
          <div className="scraping-progress-wrap">
            <div className="scraping-progress-labels">
              <span>
                {stationName
                  ? `Processando lotes horários e calculando radiação FAO-56 (${completed} de ${total} lotes)`
                  : `Preparando ${total} lote(s) de consulta…`}
              </span>
              <b>{pct}% {elapsedSeconds > 0 ? `· ${Math.round(elapsedSeconds)}s` : ''}</b>
            </div>
            <div className="scraping-progress-track" aria-hidden="true">
              <span
                className={`scraping-progress-fill${completed === 0 ? ' is-indeterminate' : ''}`}
                style={completed > 0 ? { width: `${Math.max(6, pct)}%` } : undefined}
              />
            </div>
          </div>
        )}
      </div>
    </section>
  )
}
