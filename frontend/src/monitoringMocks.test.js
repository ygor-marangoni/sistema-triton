import { after, before, test } from 'node:test'
import assert from 'node:assert/strict'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { createServer } from 'vite'
import { createPropertyRequestGuard } from './services/propertyRequestGuard.js'

// Fixtures sintéticas: não usam a API nem gravam no banco da aplicação.
let server, GrantTab, GrantDashboard, LevelTab, EnergyTab, HydrometerTab, WorkspaceSummary, ReservoirBanner, PropertyEditor, ResidualHistoryChart, validMonthlyResiduals, BalanceEntry, MonthlyCoverage, PermitDocuments, RecordManagement, EvaporationTab, WaterUseOverview, documentErrorMessage
before(async () => {
  server = await createServer({ server: { middlewareMode: true }, appType: 'custom', logLevel: 'error' })
  ;({ GrantTab, LevelTab, EnergyTab } = await server.ssrLoadModule('/src/App.jsx'))
  ;({ default: GrantDashboard } = await server.ssrLoadModule('/src/components/GrantDashboard.jsx'))
  ;({ default: HydrometerTab } = await server.ssrLoadModule('/src/components/HydrometerTab.jsx'))
  ;({ default: WorkspaceSummary } = await server.ssrLoadModule('/src/components/WorkspaceSummary.jsx'))
  ;({ default: ReservoirBanner } = await server.ssrLoadModule('/src/components/ReservoirBanner.jsx'))
  ;({ default: PropertyEditor } = await server.ssrLoadModule('/src/components/PropertyEditor.jsx'))
  ;({ default: ResidualHistoryChart, validMonthlyResiduals } = await server.ssrLoadModule('/src/components/ResidualHistoryChart.jsx'))
  ;({ default: BalanceEntry } = await server.ssrLoadModule('/src/components/BalanceEntry.jsx'))
  ;({ default: MonthlyCoverage } = await server.ssrLoadModule('/src/components/MonthlyCoverage.jsx'))
  ;({ default: PermitDocuments, documentErrorMessage } = await server.ssrLoadModule('/src/components/PermitDocuments.jsx'))
  ;({ default: RecordManagement } = await server.ssrLoadModule('/src/components/RecordManagement.jsx'))
  ;({ default: EvaporationTab } = await server.ssrLoadModule('/src/components/EvaporationTab.jsx'))
  ;({ default: WaterUseOverview } = await server.ssrLoadModule('/src/components/WaterUseOverview.jsx'))
})
after(async () => { await server?.close() })

const render = (component, props) => renderToStaticMarkup(React.createElement(component, props))
const noop = () => {}
const reservoir = { id: 1, name: 'Reservatório de teste' }
const meter = { id: 2, name: 'Medidor de teste', kind: 'entrada', reservoir_id: 1, outorga_id: null, rated_power_kw: 2 }
const station = { id: 3, name: 'Régua de teste', reservoir_id: 1, minimum_m: 0, maximum_m: 5 }
const dashboard = { reservoirs: [reservoir], recent_hydrometers: [{ hydrometer: meter, readings: [{ volume_m3: 12, source: 'simulada' }] }], latest_levels: [{ reservoir_id: 1, latest: { level_m: 2, source: 'manual' }, volume_m3: null }] }

test('estados vazios levam ao próximo cadastro adequado', () => {
  const grantHtml = render(GrantTab, { outorgas: [], comparisons: [] })
  assert.match(grantHtml, /Cadastrar outorga/)
  assert.match(grantHtml, /Preencher a partir do PDF da outorga/)
  assert.match(grantHtml, /Escolher PDF/)
  assert.match(render(HydrometerTab, { meters: [], outorgas: [], dashboard, onAddReservoir: noop }), /Cadastrar hidrômetro/)
  assert.match(render(LevelTab, { propertyId: 1, reservoirs: [], stations: [], onAddReservoir: noop }), /Cadastrar reservatório/)
  assert.match(render(LevelTab, { propertyId: 1, reservoirs: [reservoir], stations: [] }), /Cadastrar estação/)
})

test('medições simuladas e manuais conservam origem e ausência de volume', () => {
  const meters = render(HydrometerTab, { meters: [meter], outorgas: [], dashboard })
  assert.match(meters, /Medidor de teste/)
  assert.match(meters, /12 m³ · simulada/)
  assert.doesNotMatch(meters, /12 m³ · simulada · Pendente/)
  const levels = render(LevelTab, { propertyId: 1, reservoirs: [reservoir], stations: [station], dashboard })
  assert.doesNotMatch(levels, /Curvas cota/)
  assert.match(levels, /2 m · manual/)
  assert.match(levels, /Indisponível/)
})

test('cadastro de estação fica recolhido quando já existe estação', () => {
  const withStation = render(LevelTab, { propertyId: 1, reservoirs: [reservoir], stations: [station], dashboard, onAddReservoir: noop })
  assert.match(withStation, /Cadastrar estação/)
  assert.doesNotMatch(withStation, /Registrar leitura|Salvar leitura/)
  assert.doesNotMatch(withStation, /Salvar estação/)
  const withoutStation = render(LevelTab, { propertyId: 1, reservoirs: [reservoir], stations: [], dashboard, onAddReservoir: noop })
  assert.match(withoutStation, /Cadastrar estação/)
  assert.doesNotMatch(withoutStation, /Salvar estação/)
})

test('listas de equipamentos exibem apenas dez registros por página', () => {
  const manyStations = Array.from({ length: 100 }, (_, index) => ({ ...station, id: index + 1, reservoir_id: index + 1, name: `Estação teste ${String(index + 1).padStart(3, '0')}` }))
  const manyReservoirs = Array.from({ length: 100 }, (_, index) => ({ id: index + 1, name: `Reservatório ${index + 1}` }))
  const levelHtml = render(LevelTab, { propertyId: 1, reservoirs: manyReservoirs, stations: manyStations, dashboard, onAddReservoir: noop })
  assert.match(levelHtml, /<b>Estação teste 010<\/b>/)
  assert.doesNotMatch(levelHtml, /<b>Estação teste 011<\/b>/)
  assert.match(levelHtml, /página 1 de 10/)
  const manyMeters = Array.from({ length: 100 }, (_, index) => ({ ...meter, id: index + 1, name: `Hidrômetro teste ${String(index + 1).padStart(3, '0')}` }))
  const meterHtml = render(HydrometerTab, { meters: manyMeters, outorgas: [], dashboard, onAddReservoir: noop })
  assert.match(meterHtml, /Hidrômetro teste 010/)
  assert.doesNotMatch(meterHtml, /Hidrômetro teste 011/)
  assert.match(meterHtml, /página 1 de 10/)
})

test('energia incompleta não inventa tarifa ou custo e tolera período parcial', () => {
  const html = render(EnergyTab, { tariffs: [], energy: { period: { start: '2026-11-01' }, energy_kwh: 10, tariff_brl_kwh: null, estimated_cost_brl: null, pumps: [] } })
  assert.match(html, /10 kWh/)
  assert.match(html, /Sem tarifa para o período/)
  assert.match(html, /Nenhuma tarifa cadastrada/)
  assert.match(html, /Aguardando leituras recebidas do equipamento/)
  assert.doesNotMatch(html, /class="monitor-status"/)
})

test('fluxos normais não oferecem anexo ou lançamento manual de medições operacionais', () => {
  const meters = render(HydrometerTab, { meters: [meter], outorgas: [], dashboard })
  const levels = render(LevelTab, { propertyId: 1, reservoirs: [reservoir], stations: [station], dashboard })
  const energy = render(EnergyTab, {
    tariffs: [], energy: { energy_kwh: null, pumps: [] }, selected: { id: 1, name: 'Fazenda de teste' },
  })
  for (const html of [meters, levels, energy]) {
    assert.doesNotMatch(html, /type="file"|Anexar leitura|Importar leitura manual|Registrar leitura manual/i)
  }
  assert.doesNotMatch(meters, /name="(?:volume_m3|interval_start_at|observed_at)"/)
  assert.doesNotMatch(levels, /name="(?:level_m|observed_at)"/)
  assert.doesNotMatch(energy, /name="(?:consumption_kwh|energy_kwh|volume_m3|observed_at|value_brl_kwh)"/)
  assert.doesNotMatch(energy, /Informar tarifa da conta|Salvar tarifa/)
})

test('tarifas vigentes da CEMIG salvas calculam os custos das bandeiras ao abrir a página', () => {
  const html = render(EnergyTab, {
    selected: { id: 2, name: 'Propriedade UFU-MC' },
    tariffs: [
      { id: 16, source: 'aneel_cemig', source_reference: 'https://www.cemig.com.br/valores-e-tarifas/tarifas-vigentes/', distributor: 'CEMIG-D', tariff_class: 'B2 Rural', modality: 'Convencional · Bandeira verde', value_brl_kwh: '0.903290', valid_from: '2026-12-01', valid_until: '2026-12-31' },
      { id: 19, source: 'aneel_cemig', source_reference: 'https://www.cemig.com.br/valores-e-tarifas/tarifas-vigentes/', distributor: 'CEMIG-D', tariff_class: 'B2 Rural', modality: 'Convencional · Bandeira vermelha 2', value_brl_kwh: '0.982060', valid_from: '2026-12-01', valid_until: '2026-12-31' },
    ],
    energy: {
      is_demo: false,
      period: { start: '2026-12-01', end: '2026-12-09' },
      energy_kwh: 100,
      flag_costs: {
        verde: { rate_brl_kwh: '0.903290', cost_brl: '90.329' },
        vermelha_2: { rate_brl_kwh: '0.982060', cost_brl: '98.206' },
      },
      pumps: [
        { hydrometer_id: 2, name: 'Hidrometro de entrada da fazenda UFU', kwh: 50, status: 'estimativa' },
        { hydrometer_id: 3, name: 'Hidrometro de saída da fazenda UFU', kwh: 50, status: 'estimativa' },
      ],
    },
  })
  assert.match(html, /R\$\s*90,33/)
  assert.match(html, /R\$\s*98,21/)
  assert.match(html, /0,90329/)
  assert.match(html, /Hidrometro de entrada da fazenda UFU/)
  assert.match(html, /Hidrometro de saída da fazenda UFU/)
})

test('tarifa manual legada de uma propriedade demo nao vira custo ou tarifa real', () => {
  const html = render(EnergyTab, {
    selected: { id: 9, name: '[DEMO] Propriedade sint?tica' },
    tariffs: [{ id: 4, source: 'manual', distributor: 'CEMIG', tariff_class: 'Rural', modality: 'Convencional', value_brl_kwh: '0.650000', valid_from: '2026-01-01' }],
    energy: { is_demo: true, period: { start: '2026-11-01', end: '2026-11-30' }, energy_kwh: 10, tariff_brl_kwh: 0.65, pumps: [] },
  })
  assert.match(html, /Tarifa demonstrativa antiga/)
  assert.match(html, /Sem tarifa para o per/)
  assert.doesNotMatch(html, /R\$ 0,65/)
})


test('painel de outorga apresenta registros parciais sem inventar cobertura', () => {
  const grant = { id: 4, name: 'Outorga de teste', valid_until: '2030-12-31', water_body: 'Córrego de teste', permit_number: '123', municipality: 'Cidade', state: 'MG', irrigated_area_ha: 2, demands: Array.from({ length: 12 }, (_, i) => ({ month: i + 1, max_flow_m3_h: 5, daily_hours: 2, authorized_days: 10, monthly_volume_m3: 100 })) }
  const comparison = { outorga_id: 4, year: 2026, month: 1, measured_volume_m3: 12, monthly_reference_limit_m3: 100, operating_days_used: 1, operating_days_authorized: 10, non_transferable_surplus_m3: 0, extrapolated_m3: 2, missing_days: 30, daily: [{ date: '2026-01-01', volume_m3: 12, status: 'extrapolado', extrapolated_m3: 2, non_transferable_surplus_m3: 0 }], notes: 'Leituras registradas não comprovam cobertura contínua.' }
  const registry = render(GrantTab, { outorgas: [grant] })
  assert.match(registry, /Limite m³\/mês/)
  assert.doesNotMatch(registry, /Uso diário|Uso semanal/)
  const html = render(GrantDashboard, { comparison })
  assert.match(html, /12 m³/)
  assert.match(html, /Uso parcial registrado/)
  assert.match(html, /Uso diário/)
  assert.match(html, /Uso semanal/)
  assert.match(html, /01: 12 m³, com excesso diário/)
  assert.match(html, /02: sem leitura/)
  assert.match(html, /08–14\/01: sem leitura válida registrada, 0 de 7 dias com leitura válida/)
  assert.match(html, /Uso do limite mensal/)
  assert.match(html, /Vazões informadas/)
  assert.match(html, /Ausência de leitura não significa consumo zero/)
})

test('uso hídrico vazio mostra o caminho de cadastro sem inventar valores', () => {
  const html = render(WaterUseOverview, { outorgas: [], comparisons: [], onNavigate: noop })
  assert.match(html, /Comece por uma outorga/)
  assert.doesNotMatch(html, /Histórico anual de uso|Uso diário/)
  assert.doesNotMatch(html, /0 m³/)
  const failed = render(WaterUseOverview, { outorgas: [], comparisons: [], loadError: 'Falha de consulta' })
  assert.match(failed, /Falha de consulta/)
  assert.doesNotMatch(failed, /Comece por uma outorga/)
})

test('uso hídrico apresenta a outorga sem inventar leituras ou cobrança', () => {
  const permit = { id: 7, name: 'Outorga sintética', permit_number: 'FIXTURE', water_body: 'Rio fictício', issued_on: '2025-01-01', valid_until: '2027-12-31' }
  const comparison = { outorga_id: 7, year: 2026, month: 1, measured_volume_m3: null, daily_reference_limit_m3: 10, monthly_reference_limit_m3: 100, missing_days: 31, daily: [], eligible_intervals: [] }
  const html = render(WaterUseOverview, { outorgas: [permit], comparisons: [comparison], dashboard: {} })
  assert.match(html, /Outorga sintética/)
  assert.match(html, /Histórico anual de uso/)
  assert.match(html, /Uso de hoje/)
  assert.match(html, /Sem leitura hoje/)
  assert.doesNotMatch(html, /Cobrança pelo uso da água/)
  assert.doesNotMatch(html, /R\$ 0/)
})

test('uso hídrico demonstra gráficos e tabela apenas no painel demo sem outorga', () => {
  const example = render(WaterUseOverview, { isDemo: true })
  assert.match(example, /Dados de demonstração/)
  assert.match(example, /Captação demonstrativa/)
  assert.match(example, /Uso diário/)
  assert.match(example, /Uso semanal/)
  assert.match(example, /Histórico anual de uso/)
  assert.match(example, /Registros diários/)
  assert.match(example, /68 m³/)
  const real = render(WaterUseOverview, { isDemo: true, outorgas: [{ id: 4, name: 'Outorga cadastrada' }] })
  assert.match(real, /Outorga cadastrada/)
  assert.doesNotMatch(real, /Dados de demonstração|Dados simulados|Captação demonstrativa/)
})

test('evaporação mostra perda em metros cúbicos e identifica período e simulação', () => {
  const result = { is_demo: true, status: 'perda residual estimada pelo balanço hídrico', loss_residual_m3: 435.5, loss_residual_mm_day: 4.01, period_start: '2026-10-01', period_end: '2026-10-31', history: [] }
  const html = render(EvaporationTab, { propertyId: 1, balance: result, onNavigate: noop, outorgas: [{ id: 7, name: 'Outorga sintética' }], dashboard: {} })
  assert.doesNotMatch(html, /Outorga sintética|Acompanhamento da outorga/)
  assert.match(html, /435,5 m³/)
  assert.match(html, /01\/10\/2026 a 31\/10\/2026/)
  assert.match(html, /simulação/)
  assert.doesNotMatch(html, /4,01 mm\/dia/)
  const inconsistent = render(EvaporationTab, { propertyId: 1, balance: { ...result, status: 'inconsistente', loss_residual_m3: -2 }, onNavigate: noop })
  assert.match(inconsistent, /Dados insuficientes/)
  assert.doesNotMatch(inconsistent, /-2 m³/)
})

test('respostas antigas ou de outra propriedade são descartadas', () => {
  let selected = 1
  const guard = createPropertyRequestGuard(() => selected)
  const first = guard.start(1)
  const newer = guard.start(1)
  assert.equal(first(), false)
  assert.equal(newer(), true)
  selected = 2
  assert.equal(newer(), false)
  const other = guard.start(2)
  assert.equal(other(), true)
  guard.invalidate()
  assert.equal(other(), false)
})

test('resumo mostra os dados da propriedade e preserva a origem da leitura', () => {
  const html = render(WorkspaceSummary, { properties: [{ id: 1, latitude: -18, longitude: -47 }], selectedProperty: { id: 1 }, dashboard, meters: [meter], outorgas: [], latestActivity: { label: 'Nível do reservatório', value: '2 m', observedAt: '2026-11-24T12:00:00Z', source: 'simulada' }, onNavigate: noop })
  assert.match(html, /Reservatórios/)
  assert.match(html, /2 m/)
  assert.match(html, /simulado/)
  assert.doesNotMatch(html, /Alertas/)
  assert.doesNotMatch(html, /Ainda não há medições/)
})

test('resumo sem propriedade ou com falha não exibe dados antigos', () => {
  const props = { properties: [], selectedProperty: null, dashboard, meters: [meter], outorgas: [], latestActivity: { label: 'Leitura antiga', value: '2 m' }, onNavigate: noop }
  assert.match(render(WorkspaceSummary, props), /Selecione uma propriedade/)
  assert.doesNotMatch(render(WorkspaceSummary, props), /Leitura antiga/)
  assert.match(render(WorkspaceSummary, { ...props, selectedProperty: { id: 1 }, error: 'Erro' }), /Dados indisponíveis/)
})

test('resumo mantém contagens disponíveis e indica falha', () => {
  const html = render(WorkspaceSummary, { properties: [], selectedProperty: { id: 1 }, dashboard, meters: null, outorgas: [], onNavigate: noop })
  assert.match(html, /Falha ao carregar/)
  assert.match(html, /Reservatórios/)
})

test('novos fluxos mostram estados e preservam o significado da cobertura sintética', () => {
  const period = { reservoir_id: 1, reservoir_name: 'Reservatório sintético', period_start: '2025-01-01', period_end: '2025-01-31', period_start_utc: '2025-01-01T03:00:00Z', period_end_utc_exclusive: '2025-02-01T03:00:00Z', period_complete: true, status: 'dados insuficientes', missing: ['rain_mm'], available_records: { level_readings: 1, hydrometer_readings: 0, precipitation_observations: 0 } }
  assert.match(render(BalanceEntry, { history: [period] }), /Balanço mensal/)
  assert.match(render(BalanceEntry, { history: [period] }), /Selecione um período/)
  const coverage = render(MonthlyCoverage, { history: [period] })
  assert.match(coverage, /Dados insuficientes/)
  assert.match(coverage, /Precipitação/)
  assert.match(render(PermitDocuments, { propertyId: 1 }), /Documentos de outorga/)
  assert.match(render(RecordManagement, { kind: 'outorga', records: [] }), /Gerenciar outorgas/)
  assert.match(documentErrorMessage({ response: { status: 404, data: { detail: 'Not Found' } } }), /Reinicie a API/)
  assert.match(documentErrorMessage({ message: 'Network Error' }), /não foi possível conectar à API/i)
  assert.equal(documentErrorMessage({ response: { status: 404, data: { detail: 'Propriedade não encontrada' } } }), 'Propriedade não encontrada')
  const balance = render(EvaporationTab, { propertyId: 1, balance: { status: 'dados insuficientes', history: [] }, onNavigate: noop })
  assert.doesNotMatch(balance, /class="monitor-status"/)
  assert.match(balance, /<select aria-label="Ano do histórico"/)
  assert.match(balance, /<option value="2000"/)
  assert.doesNotMatch(balance, /type="number"[^>]*Ano do histórico/)
})

test('card de reservatório permanece disponível antes e depois do cadastro', () => {
  assert.match(render(ReservoirBanner, { hasReservoirs: false }), /Comece pelo reservatório/)
  const html = render(ReservoirBanner, { hasReservoirs: true })
  assert.match(html, /Seus reservatórios/)
  assert.match(html, /Cadastrar reservatório/)
})

test('edição inicia com os valores salvos e sem alterações pendentes', () => {
  const html = render(PropertyEditor, { property: { id: 1, name: 'Fazenda de teste', cep: '00000-000', city: 'Cidade', state: 'MG', latitude: null, longitude: null }, busy: false, onSave: noop })
  assert.match(html, /Fazenda de teste/)
  assert.match(html, /Salvar alteração/)
  assert.match(html, /Excluir propriedade/)
  assert.doesNotMatch(html, />Cancelar</)
})

test('gráfico não transforma lacunas, duplicidades ou períodos parciais em dados válidos', () => {
  const status = 'perda residual estimada pelo balanço hídrico'
  const jan = { reservoir_id: 1, period_start: '2026-01-01', period_end: '2026-01-31', status, coverage: 'comprovada', origin: 'medida', loss_residual_m3: 2.5 }
  const feb = { period_start: '2026-02-01', period_end: '2026-02-28', status, coverage: 'declarada completa', loss_residual_m3: null }
  const march = { period_start: '2026-03-01', period_end: '2026-03-15', status, coverage: 'comprovada', loss_residual_m3: 3 }
  assert.deepEqual(validMonthlyResiduals([jan, feb, march]), [{ month: '2026-01', value: 2.5, origin: 'medida' }])
  assert.deepEqual(validMonthlyResiduals([jan, jan]), [])
  assert.match(render(ResidualHistoryChart, { history: [] }), /Sem histórico calculado/)
  assert.match(render(ResidualHistoryChart, { history: [jan] }), /2,5/)
  assert.match(render(ResidualHistoryChart, { history: [jan] }), /medida/)
  assert.match(render(ResidualHistoryChart, { history: [jan, { ...jan, period_start: '2026-03-01', period_end: '2026-03-31' }] }), /sem dados/)
  assert.deepEqual(validMonthlyResiduals([{ ...jan, loss_residual_m3: '' }]), [])
  assert.deepEqual(validMonthlyResiduals([{ ...jan, coverage: 'declarada completa' }]), [])
  const simulated = { ...jan, coverage: 'completa', origin: 'simulada' }
  assert.deepEqual(validMonthlyResiduals([simulated]), [])
  assert.match(render(ResidualHistoryChart, { history: [simulated], isDemo: true }), /simulada/)
  assert.deepEqual(validMonthlyResiduals([jan, { ...jan, reservoir_id: 2, period_start: '2026-02-01', period_end: '2026-02-28' }]), [])
})

test('tabelas de equipamentos expõem ações e rótulos para dispositivos móveis', () => {
  const html = render(LevelTab, { propertyId: 1, reservoirs: [reservoir], stations: [station], dashboard, onAddReservoir: noop })
  assert.match(html, /data-label="Reservatório"/)
  assert.match(html, /aria-label="Ações para Régua de teste"/)
  assert.match(html, /Excluir/)
})
