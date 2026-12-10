import { useState } from 'react'
import { Archive, FilePenLine, Gauge, RotateCcw, Save } from 'lucide-react'
import { waterService } from '../services/triton'
import { IntegrationField, IntegrationHeader, IntegrationNotice } from './IntegrationUI'

const permitFields = [
  ['name', 'Nome', 'text'], ['permit_number', 'Número da outorga', 'text'], ['issued_on', 'Emissão', 'date'],
  ['valid_from', 'Início da vigência', 'date'], ['valid_until', 'Fim da vigência', 'date'], ['water_body', 'Corpo hídrico', 'text'],
  ['municipality', 'Município', 'text'], ['coordinates_gms', 'Coordenadas', 'text'], ['state', 'UF', 'text'], ['irrigated_area_ha', 'Área irrigada (ha)', 'number'],
]
const meterFields = [['name', 'Nome', 'text'], ['rated_power_kw', 'Potência elétrica (kW)', 'number'], ['rated_power_cv', 'Potência mecânica (CV)', 'number'], ['latitude', 'Latitude', 'number'], ['longitude', 'Longitude', 'number']]

export default function RecordManagement({ kind, records, outorgas = [], onUpdated, compact = false }) {
  const [selectedId, setSelectedId] = useState(() => compact && records[0] ? String(records[0].id) : '')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)
  const selected = records.find((record) => String(record.id) === selectedId)
  const permit = kind === 'outorga'

  async function save(event) {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const fields = permit ? permitFields : meterFields
    const data = Object.fromEntries(fields.map(([key]) => [key, form.get(key) === '' ? null : form.get(key)]))
    if (!permit && selected.kind === 'entrada') {
      const outorgaRaw = form.get('outorga_id')
      data.outorga_id = outorgaRaw ? Number(outorgaRaw) : null
    }
    setBusy(true)
    try {
      await (permit ? waterService.editPermit(selected.id, data) : waterService.editMeter(selected.id, data))
      await onUpdated()
      setNotice('Alteração salva.')
      setError('')
    } catch (e) {
      setError(e.response?.data?.detail || 'Não foi possível salvar.')
    } finally {
      setBusy(false)
    }
  }

  async function changeState() {
    setBusy(true)
    try {
      await (permit ? waterService.permitState(selected.id, !selected.is_active) : waterService.meterState(selected.id, !selected.is_active))
      await onUpdated()
      setNotice('Estado atualizado.')
      setError('')
    } catch (e) {
      setError(e.response?.data?.detail || 'Não foi possível alterar o estado.')
    } finally {
      setBusy(false)
    }
  }

  return <section className={`integration-panel record-management${compact ? ' integration-panel-compact' : ''}`}>
    {!compact && <IntegrationHeader title={permit ? 'Gerenciar outorgas' : 'Gerenciar hidrômetros'} description="Edite as informações ou altere o estado do cadastro." />}
    {!compact && <div className="integration-selector"><IntegrationField label={permit ? 'Outorga' : 'Hidrômetro'}><select value={selectedId} onChange={(e) => { setSelectedId(e.target.value); setNotice(''); setError('') }}><option value="">Selecione um cadastro</option>{records.map((record) => <option key={record.id} value={record.id}>{record.name} · {record.is_active ? 'ativo' : 'inativo'}</option>)}</select></IntegrationField></div>}
    <IntegrationNotice type="error">{typeof error === 'string' ? error : error ? 'Dados inválidos. Confira os campos.' : ''}</IntegrationNotice>
    <IntegrationNotice type="success">{notice}</IntegrationNotice>
    {selected && typeof selected.is_active === 'boolean' && <div className="integration-record">
      {!compact && <div className="integration-record-heading"><div><span className="integration-row-icon">{permit ? <FilePenLine size={18} /> : <Gauge size={18} />}</span><div><strong>{selected.name}</strong><small>{permit ? `Outorga ${selected.permit_number}` : `Hidrômetro de ${selected.kind}`}</small></div></div><span className={`integration-status ${selected.is_active ? 'is-success' : 'is-pending'}`}>{selected.is_active ? 'Ativo' : 'Inativo'}</span></div>}
      <form key={`${kind}-${selected.id}`} className="integration-review-form" onSubmit={save}>
        <div className="integration-section-title"><div><h5>Informações do cadastro</h5></div></div>
        <div className="integration-form-grid">
          {(permit ? permitFields : meterFields).map(([key, label, type]) => (
            <IntegrationField key={key} label={label}>
              <input name={key} type={type} step={type === 'number' ? (key === 'latitude' || key === 'longitude' ? '0.000001' : '0.001') : undefined} defaultValue={selected[key] ?? ''} required={permit || key === 'name'} />
            </IntegrationField>
          ))}
          {!permit && selected.kind === 'entrada' && (
            <IntegrationField label="Outorga vinculada">
              <select name="outorga_id" defaultValue={selected.outorga_id ?? ''}>
                <option value="">Sem vínculo</option>
                {outorgas.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
              </select>
            </IntegrationField>
          )}
        </div>
        <div className="integration-form-actions">
          <span />
          <div>
            <button type="button" className="button secondary" onClick={changeState} disabled={busy}>
              {selected.is_active ? <Archive size={15} /> : <RotateCcw size={15} />}
              {selected.is_active ? 'Inativar' : 'Reativar'}
            </button>
            <button className="button primary" disabled={busy}><Save size={15} />Salvar alterações</button>
          </div>
        </div>
      </form>
    </div>}
  </section>
}
