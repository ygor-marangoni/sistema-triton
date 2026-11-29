import { useEffect, useMemo, useRef } from 'react'
import L from 'leaflet'
import { MapContainer, Marker, Polygon, Polyline, TileLayer, useMap, useMapEvents } from 'react-leaflet'
import { MapPin, RotateCcw, Trash2 } from 'lucide-react'
import { propertyCoordinates } from '../map/mapUtils'
import 'leaflet/dist/leaflet.css'

const DEFAULT_CENTER = [-14.235, -51.925]
const TILE_URL = import.meta.env.VITE_OSM_TILE_URL || 'https://tile.openstreetmap.org/{z}/{x}/{y}.png'
const TILE_ATTRIBUTION = '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>'

function vertexIcon(index) {
  return L.divIcon({
    className: 'reservoir-vertex-marker',
    html: `<span class="reservoir-vertex-dot">${index + 1}</span>`,
    iconSize: [24, 24],
    iconAnchor: [12, 12],
  })
}

function MapClickHandler({ onAddPoint }) {
  useMapEvents({
    click(event) {
      onAddPoint([Number(event.latlng.lat.toFixed(6)), Number(event.latlng.lng.toFixed(6))])
    },
  })
  return null
}

function MapResizeController() {
  const map = useMap()
  useEffect(() => {
    const observer = new ResizeObserver(() => map.invalidateSize({ pan: false }))
    observer.observe(map.getContainer())
    return () => observer.disconnect()
  }, [map])
  return null
}

function FitVerticesController({ vertices, fitTrigger }) {
  const map = useMap()
  const lastTrigger = useRef(0)
  useEffect(() => {
    if (!fitTrigger || fitTrigger === lastTrigger.current || !vertices.length) return
    lastTrigger.current = fitTrigger
    if (vertices.length === 1) {
      map.setView(vertices[0], 15)
    } else {
      map.fitBounds(vertices, { padding: [40, 40], maxZoom: 17 })
    }
  }, [fitTrigger, map, vertices])
  return null
}

export default function ReservoirPerimeterMap({ property, vertices, fitTrigger, onAddPoint, onMovePoint, onRemovePoint, onUndoPoint, onClearPoints }) {
  const propCenter = propertyCoordinates(property)
  const initialCenter = vertices[0] || propCenter || DEFAULT_CENTER
  const initialZoom = vertices.length || propCenter ? 14 : 4
  const icons = useMemo(() => vertices.map((_, index) => vertexIcon(index)), [vertices])

  return (
    <div className="reservoir-map-panel">
      <div className="reservoir-map-toolbar">
        <div className="reservoir-map-title">
          <span className="reservoir-map-badge"><MapPin size={15} aria-hidden="true" /> Perímetro no mapa</span>
          <strong>{vertices.length} {vertices.length === 1 ? 'ponto marcado' : 'pontos marcados'}</strong>
          <small>Clique no mapa para adicionar vértices, arraste um ponto para ajustar ou clique nele para remover.</small>
        </div>
        <div className="reservoir-map-actions">
          <button type="button" className="small-button" disabled={vertices.length === 0} onClick={onUndoPoint} title="Remover último ponto">
            <RotateCcw size={13} aria-hidden="true" /> Desfazer
          </button>
          <button type="button" className="small-button" disabled={vertices.length === 0} onClick={onClearPoints} title="Limpar todos os pontos">
            <Trash2 size={13} aria-hidden="true" /> Limpar
          </button>
        </div>
      </div>
      <div className="reservoir-map-canvas-wrap">
        <MapContainer center={initialCenter} zoom={initialZoom} scrollWheelZoom={true} className="reservoir-map-canvas" style={{ height: '100%', width: '100%' }}>
          <TileLayer url={TILE_URL} attribution={TILE_ATTRIBUTION} />
          <MapResizeController />
          <MapClickHandler onAddPoint={onAddPoint} />
          <FitVerticesController vertices={vertices} fitTrigger={fitTrigger} />
          {vertices.length >= 3 && (
            <Polygon
              positions={vertices}
              pathOptions={{ color: '#08786e', weight: 2.5, fillColor: '#148b75', fillOpacity: 0.22 }}
            />
          )}
          {vertices.length === 2 && (
            <Polyline
              positions={vertices}
              pathOptions={{ color: '#08786e', weight: 2.5, dashArray: '6 6' }}
            />
          )}
          {vertices.map((position, index) => (
            <Marker
              key={`vertex-${index}`}
              position={position}
              icon={icons[index]}
              draggable={true}
              bubblingMouseEvents={false}
              eventHandlers={{
                dragend(event) {
                  const latlng = event.target.getLatLng()
                  onMovePoint(index, [Number(latlng.lat.toFixed(6)), Number(latlng.lng.toFixed(6))])
                },
                click(event) {
                  L.DomEvent.stopPropagation(event)
                  onRemovePoint(index)
                },
              }}
            />
          ))}
        </MapContainer>
      </div>
      <div className="reservoir-map-footer">
        <span>{vertices.length < 3 ? `Adicione mais ${3 - vertices.length} ponto(s) para fechar a área do reservatório.` : 'Polígono fechado e pronto para salvar.'}</span>
      </div>
    </div>
  )
}
