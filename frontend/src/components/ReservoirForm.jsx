import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import { Check, UploadCloud } from 'lucide-react'
import { buildPolygonKml, extractKmlFromKmzBuffer, extractKmlVertices } from '../map/mapUtils'
import { clearReservoirDraft, restoreReservoirDraft, saveReservoirDraft } from '../map/navigationState'

const ReservoirPerimeterMap = lazy(() => import('./ReservoirPerimeterMap'))

const sessionStorageOrNull = () => { try { return window.sessionStorage } catch { return null } }

function Field({ label, children }) {
  return <label className="reservoir-modal-field"><span>{label}</span>{children}</label>
}

export default function ReservoirForm({ userId, propertyId, property, busy, error, onSave, onOpenChange }) {
  const [draft, setDraft] = useState(() => restoreReservoirDraft(sessionStorageOrNull(), userId, propertyId))
  const [geometry, setGeometry] = useState(() => typeof draft.geometry === 'string' ? draft.geometry : '')
  const [vertices, setVertices] = useState(() => {
    if (Array.isArray(draft.vertices) && draft.vertices.length) return draft.vertices
    if (typeof draft.geometry === 'string' && draft.geometry) return extractKmlVertices(draft.geometry)
    return []
  })
  const [fitTrigger, setFitTrigger] = useState(() => (typeof draft.geometry === 'string' && draft.geometry ? 1 : 0))
  const [fileName, setFileName] = useState(() => typeof draft.fileName === 'string' ? draft.fileName : '')
  const [fileError, setFileError] = useState('')
  const [reading, setReading] = useState(false)
  const [dragging, setDragging] = useState(false)
  const fileRef = useRef(null)
  const readerRef = useRef(null)
  const busyRef = useRef(busy)
  busyRef.current = busy

  function closeModal() {
    if (busyRef.current) return
    readerRef.current?.abort()
    readerRef.current = null
    clearReservoirDraft(sessionStorageOrNull(), userId, propertyId)
    onOpenChange(false)
  }

  useEffect(() => () => { readerRef.current?.abort() }, [])
  useEffect(() => {
    saveReservoirDraft(sessionStorageOrNull(), userId, propertyId, { ...draft, geometry, vertices, fileName })
  }, [draft, geometry, vertices, fileName, userId, propertyId])

  function updateDraft(event) {
    const { name, value } = event.target
    setDraft((current) => ({ ...current, [name]: value }))
  }

  function syncVerticesToKml(nextVertices, clearFile = true) {
    setVertices(nextVertices)
    setFileError('')
    if (clearFile) {
      setFileName('')
      if (fileRef.current) fileRef.current.value = ''
    }
    if (nextVertices.length >= 3) {
      setGeometry(buildPolygonKml(nextVertices, draft.name || 'Reservatório'))
    } else {
      setGeometry('')
    }
  }

  function handleAddPoint(point) {
    syncVerticesToKml([...vertices, point])
  }

  function handleMovePoint(index, point) {
    syncVerticesToKml(vertices.map((item, idx) => (idx === index ? point : item)))
  }

  function handleRemovePoint(index) {
    syncVerticesToKml(vertices.filter((_, idx) => idx !== index))
  }

  function handleUndoPoint() {
    syncVerticesToKml(vertices.slice(0, -1))
  }

  function handleClearPoints() {
    syncVerticesToKml([])
  }

  function applyUploadedKml(kmlText, uploadedName) {
    const extracted = extractKmlVertices(kmlText)
    if (extracted.length < 3) {
      setFileError('O arquivo não contém um polígono KML válido com pelo menos 3 coordenadas.')
      setGeometry('')
      setFileName('')
      if (fileRef.current) fileRef.current.value = ''
      return
    }
    setGeometry(kmlText)
    setVertices(extracted)
    setFileName(uploadedName)
    setFitTrigger((value) => value + 1)
  }

  function loadFile(file) {
    setFileError('')
    if (!file) return
    setGeometry('')
    setFileName('')
    const lowerName = file.name.toLowerCase()
    const isKml = lowerName.endsWith('.kml')
    const isKmz = lowerName.endsWith('.kmz')
    if (file.size > 1_000_000 || (!isKml && !isKmz)) {
      setFileError('Selecione um arquivo .kml ou .kmz de até 1 MB.')
      if (fileRef.current) fileRef.current.value = ''
      return
    }
    const reader = new FileReader()
    readerRef.current = reader
    setReading(true)
    reader.onload = async () => {
      if (readerRef.current !== reader) return
      readerRef.current = null
      try {
        if (isKmz) {
          const kmlText = await extractKmlFromKmzBuffer(reader.result)
          applyUploadedKml(kmlText, file.name)
        } else {
          applyUploadedKml(String(reader.result || ''), file.name)
        }
      } catch (err) {
        setFileError(err?.message || 'Não foi possível ler o arquivo de perímetro.')
        if (fileRef.current) fileRef.current.value = ''
      } finally {
        setReading(false)
      }
    }
    reader.onerror = () => {
      if (readerRef.current !== reader) return
      readerRef.current = null
      setFileError('Não foi possível ler o arquivo selecionado.')
      setReading(false)
    }
    if (isKmz) reader.readAsArrayBuffer(file)
    else reader.readAsText(file)
  }

  function handleManualGeometryChange(event) {
    const value = event.target.value
    setGeometry(value)
    setFileName('')
    setFileError('')
    if (fileRef.current) fileRef.current.value = ''
    const extracted = extractKmlVertices(value)
    if (extracted.length >= 3) {
      setVertices(extracted)
      setFitTrigger((t) => t + 1)
    }
  }

  async function submit(event) {
    event.preventDefault()
    if (reading || busy) return
    const finalKml = geometry.trim().length >= 20
      ? geometry
      : vertices.length >= 3
        ? buildPolygonKml(vertices, draft.name || 'Reservatório')
        : ''
    if (finalKml.trim().length < 20) {
      setFileError('Marque ao menos 3 pontos no mapa ao lado ou envie um arquivo .kml/.kmz válido antes de salvar.')
      return
    }
    setFileError('')
    const form = new FormData(event.currentTarget)
    const saved = await onSave({
      name: form.get('name'),
      base_width_m: form.get('base_width_m'),
      base_length_m: form.get('base_length_m'),
      top_width_m: form.get('top_width_m'),
      top_length_m: form.get('top_length_m'),
      height_m: form.get('height_m'),
      geometry_kml: finalKml,
    })
    if (saved) {
      clearReservoirDraft(sessionStorageOrNull(), userId, propertyId)
      onOpenChange(false)
    }
  }

  return (
    <main className="reservoir-page reservoir-page-split" aria-labelledby="reservoir-modal-title">
      <div className="reservoir-split-layout">
        <div className="reservoir-split-left">
          <header className="reservoir-modal-header">
            <div className="reservoir-modal-art"><img src="/images/property-switcher.png" alt="" /></div>
            <span>Cadastrar reservatório</span>
            <h2 id="reservoir-modal-title">Dados do reservatório</h2>
            <p>Informe as dimensões em metros e defina o perímetro no mapa ao lado ou por arquivo.</p>
          </header>
          <form className="reservoir-modal-form" onSubmit={submit}>
            <div className="reservoir-modal-body">
              <Field label="Nome do reservatório">
                <input name="name" value={draft.name || ''} onChange={updateDraft} required minLength="2" placeholder="Ex.: Reservatório principal" />
              </Field>
              <div className="reservoir-dimensions">
                <div className="reservoir-dimensions-heading"><strong>Dimensões</strong></div>
                <div className="reservoir-dimension-grid">
                  <Field label="Largura da base"><input type="number" name="base_width_m" value={draft.base_width_m || ''} onChange={updateDraft} step="0.001" min="0.001" placeholder="0,00 m" required /></Field>
                  <Field label="Comprimento da base"><input type="number" name="base_length_m" value={draft.base_length_m || ''} onChange={updateDraft} step="0.001" min="0.001" placeholder="0,00 m" required /></Field>
                  <Field label="Largura do topo"><input type="number" name="top_width_m" value={draft.top_width_m || ''} onChange={updateDraft} step="0.001" min="0.001" placeholder="0,00 m" required /></Field>
                  <Field label="Comprimento do topo"><input type="number" name="top_length_m" value={draft.top_length_m || ''} onChange={updateDraft} step="0.001" min="0.001" placeholder="0,00 m" required /></Field>
                  <Field label="Altura total"><input type="number" name="height_m" value={draft.height_m || ''} onChange={updateDraft} step="0.001" min="0.001" placeholder="0,00 m" required /></Field>
                </div>
              </div>
              <div className="reservoir-upload-field">
                <span>Perímetro do reservatório (opcional se desenhado no mapa)</span>
                <label
                  className={`reservoir-upload${dragging ? ' is-dragging' : ''}`}
                  onDragOver={(event) => { event.preventDefault(); if (!busy && !reading) setDragging(true) }}
                  onDragLeave={() => setDragging(false)}
                  onDrop={(event) => { event.preventDefault(); setDragging(false); if (!busy && !reading) loadFile(event.dataTransfer.files?.[0]) }}
                >
                  <input
                    ref={fileRef}
                    type="file"
                    disabled={busy || reading}
                    accept=".kml,.kmz,application/vnd.google-earth.kml+xml,application/vnd.google-earth.kmz"
                    onChange={(event) => loadFile(event.target.files?.[0])}
                  />
                  <span className="reservoir-upload-icon">
                    {fileName || vertices.length >= 3 ? <Check size={22} aria-hidden="true" /> : <UploadCloud size={22} aria-hidden="true" />}
                  </span>
                  <strong>
                    {reading
                      ? 'Lendo arquivo…'
                      : fileName
                        ? `${fileName} (${vertices.length} pontos no mapa)`
                        : vertices.length >= 3
                          ? `Perímetro desenhado no mapa (${vertices.length} pontos)`
                          : 'Clique para selecionar ou arraste um arquivo .kml / .kmz'}
                  </strong>
                  <small>Arquivo KML ou KMZ · até 1 MB · ou clique direto no mapa à direita</small>
                </label>
                <small>Ao enviar um arquivo .kml ou .kmz, os pontos aparecem no mapa ao lado e podem ser ajustados.</small>
              </div>
              <details className="reservoir-manual-kml">
                <summary>Colar geometria KML manualmente</summary>
                <label className="reservoir-modal-field">
                  <span>Geometria KML</span>
                  <textarea rows="5" value={geometry} onChange={handleManualGeometryChange} placeholder="Cole o conteúdo do arquivo KML" />
                </label>
              </details>
              {fileError && <p className="reservoir-modal-error" role="alert">{fileError}</p>}
              {error && <p className="reservoir-modal-error" role="alert">{error}</p>}
              <p className="reservoir-modal-note">O volume usa o modelo retangular com paredes planas. O perímetro, por si só, não define a relação entre nível e volume.</p>
            </div>
            <footer className="reservoir-modal-actions">
              <button type="button" className="button secondary" onClick={closeModal} disabled={busy}>Cancelar</button>
              <button type="submit" className="button primary" disabled={busy || reading}>{busy ? 'Salvando…' : 'Salvar reservatório'}</button>
            </footer>
          </form>
        </div>
        <div className="reservoir-split-right" aria-label="Mapa para desenho do perímetro do reservatório">
          <Suspense fallback={<div className="reservoir-map-loading"><span className="spinner" />Carregando mapa do perímetro…</div>}>
            <ReservoirPerimeterMap
              property={property}
              vertices={vertices}
              fitTrigger={fitTrigger}
              onAddPoint={handleAddPoint}
              onMovePoint={handleMovePoint}
              onRemovePoint={handleRemovePoint}
              onUndoPoint={handleUndoPoint}
              onClearPoints={handleClearPoints}
            />
          </Suspense>
        </div>
      </div>
    </main>
  )
}
