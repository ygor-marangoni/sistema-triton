# Matriz de requisitos do Sistema Triton

Matriz conferida em 19/11/2026 com o código do repositório e os materiais acessíveis ao pedido.

**Fontes:** `P` = requisitos do prompt; `Plano` = `plano.txt` em Downloads; `E1` = `entrega 1 sistema triton.pdf`; `A1–A6/A9` = slides de venv, FastAPI, Postman, Pydantic, PostgreSQL, SQLAlchemy e FastAPI + React; `A10` = slide de bot Telegram e persistência. Os materiais de aula foram localizados em `C:\Users\drz\Downloads\OneDrive_1_19-11-2026`; o plano está em `C:\Users\drz\Downloads\plano.txt`. Eles não foram copiados para o repositório.

| Requisito | Fonte | Estado atual | Lacuna / limite conhecido |
|---|---|---|---|
| Conta, senha segura, sessão, papéis e isolamento por propriedade | P; Plano; A2/A4/A6 | Parcial | Registro/login/logout com cookie HttpOnly, hash Argon2id, CPF cifrado e rotas de propriedade isoladas. Administração básica existe; testes de API SQLite sintéticos passaram. O banco PostgreSQL não foi usado nem validado. |
| Propriedades: CRUD, localização e perímetro | P; Plano; E1 | Parcial | Cadastro, edição, arquivamento/restauração com auditoria e mapa Leaflet implementados sem exclusão física de dados associados. Posição é própria, opcional, editável e validada; sem posição, aparece como pendente. Não há inferência por cidade, outorga ou reservatório. KML de propriedade continua opcional e validado, mas KMZ não é aceito e a gestão administrativa completa segue limitada. |
| Reservatório e relação cota–volume | P; Plano; E1 | Parcial | Curvas versionadas podem ser cadastradas e aprovadas por vigência. O balanço seleciona curva única aplicável e interpola sem extrapolar. KML continua sendo apenas perímetro; pontos reais de levantamento ainda são necessários. |
| Outorga com doze meses e histórico de correções | P; Plano; E1 | Parcial | Exige demanda para cada mês, checa a fórmula mensal e guarda revisões. PDF privado, seleção literal, estados de revisão e adaptador OCR local estão implementados; valores não alimentam demandas automaticamente e falta validar documento real. |
| Hidrômetros, estação de nível e leituras manuais/simuladas | P; Plano; A4/A6/A9 | Parcial | Intervalos, estado de validação e origem são preservados. Vínculo temporal meter/outorga, fechamento e auditoria estão implementados; mudanças de vigência não reinterpretam histórico. Telemetria física não está habilitada. |
| Limites diários, dias autorizados, sobras e excessos | P; Plano; E1 | Parcial | Comparação só agrega intervalos medidos elegíveis; início/fim são preservados, intervalos que cruzam dias não são distribuídos e ausência de leitura não é zero. Sobra diária não compensa outro dia. |
| Balanço hídrico e evaporação | P; Plano; E1 | Parcial | Montagem automática verifica intervalos revisados de chuva/fluxos, níveis de fronteira, cobertura, unidades e uma curva vigente. Períodos incompletos retornam dados insuficientes; o gráfico aceita somente cobertura comprovada. A perda residual não é evaporação medida. Cobertura real ainda depende dos registros oficiais/campo. |
| Energia e tarifa | P; Plano; E1 | Parcial; importação CEMIG bloqueada por validação de unidade/vigência | Consulta sob demanda preserva os valores e unidades publicados para B2 Rural, sem rotular irrigante ou inferir vigência. Parser tem fixtures sintéticas; não houve resposta real consultada nesta execução. Tarifas manuais permanecem identificadas. Custo estimado não reproduz fatura; unidade consumidora, vigência e eventual elegibilidade de irrigação precisam de confirmação. |
| Meteorologia INMET | P; Plano; E1 3.3, 5.2.1 e 5.3; documenta??o oficial INMET | Parcial (adaptador, persist?ncia, API, interface e fixtures implementados) | Importa ZIP anual oficial sob demanda. A origem n?o ? tempo real; o cabe?alho, unidades e fuso ainda dependem de mapeamento confirmado com um arquivo ZIP oficial. Telemetria e feed operacional recente n?o foram escolhidos. |
| Alertas persistidos, revisão e histórico | P; Plano; E1 | Parcial (código implementado; integração API/DB não executada) | Avaliação explícita e manual de leituras atrasadas, hidrômetro de entrada sem outorga, outorga vencida, leituras pendentes/inconsistentes/inconclusivas e excesso diário; deduplicação por fingerprint, resolução/reabertura e histórico. Sem agendador e sem aviso configurável de aproximação de limite. |
| PDFs de outorga e OCR | P; E1 | Parcial | Upload privado, texto, hash, revisão humana e histórico estão implementados. OCR local só é tentado com `OCR_ENABLED=true`, Tesseract e Poppler; Tesseract não está instalado neste ambiente. Nenhum documento real foi processado. |
| Imagens da régua | E1 5.2.3 | Descontinuada por decisão do usuário | Envio e revisão por imagem removidos da interface e bloqueados na API; histórico anterior e leituras de nível são preservados. |
| Telemetria HTTP/MQTT | P; Plano; E1 | Parcial (contrato e persistência interna) | Eventos normalizados podem ser registrados como dados brutos; fonte `equipment` continua bloqueada. Faltam fabricante/modelo, protocolo, mensagem real, autenticação e broker. |
| Fontes, coletas e falhas rastreáveis | P; E1; A6 | Parcial | Modelo de execução de coleta existe, sem rotinas externas. Valores manuais/simulados têm origem indicada; integrações não devem sobrescrever registros válidos antes da validação. |
| Persistencia/migracoes e Postman | P; A2/A3/A5/A6/A9 | Parcial | Migração 0011 aplicada ao PostgreSQL de teste; banco principal preservado. Instalação limpa e integrações reais ainda exigem validação. |
| Mapa de propriedades e navegação sincronizada | P; Plano; E1 | Implementado | Leaflet/OSM, busca, filtro por município e posição pendente, sincronização lista/marcador, resumo de dados existentes, edição por clique/coordenadas e camada KML de reservatório separada. OSM público não tem garantia de disponibilidade para produção; percurso visual e tiles ao vivo não foram verificados no navegador. |
| Interface responsiva, estados e integracao Axios | P; Plano; A9 | Parcial | React/Vite com Axios, light mode, verde-agua, Manrope/Figtree, estados vazios compactos e atalhos para cadastro; build passou. Pagina meteorologica mostra origem e atualizacao. Percurso visual responsivo ainda nao foi verificado em navegador. |

## Prioridade restante conforme a Entrega 1

A leitura assistida por imagem foi descontinuada por decisão do usuário. A consulta CEMIG/ANEEL e o INMET ainda aguardam validação com fontes reais; telemetria depende do equipamento e protocolo confirmados.

O arquivo `Aula 10.pdf` ensina um bot Telegram e também mostra SQLAlchemy/PostgreSQL. Foi consultada somente a parte de persistência; nenhum bot foi criado. Não foi localizado um slide independente sobre extração de PDF entre os anexos encontrados; essa parte foi conferida na Entrega 1.

### Atualizacao de experiencia em 19/11/2026

Apos login, restauracao de sessao e primeiro acesso, o destino e **Minhas propriedades**. Nao ha selecao automatica; o usuario abre uma previa no marcador e entra no painel pela acao **Abrir painel**. O dashboard foi reduzido a atividade recente, leitura mais recente, alertas existentes, comparacao de outorga quando ha leituras elegiveis e reservatorios cadastrados. Sem dados, orienta a proxima configuracao sem completar valores ausentes com zero. A build e os testes de utilitarios do mapa passaram; a verificacao visual em navegador e mobile continua pendente porque o Vite local foi bloqueado pelo ambiente (`spawn EPERM`).
# Atualização de 25/11/2026

O [registro de integrações e verificação](integracoes-verificacao-2026-11-25.md) prevalece sobre estados históricos deste documento: filtros temporais, auditoria indicativa de totalizador, proteção da exclusão de propriedade e carregamento parcial avançaram; PDF/OCR, histórico integral de vínculos, balanço mensal real, curva persistida e telemetria física continuam pendentes. Os testes de API com SQLite não validam PostgreSQL nem fontes reais.

## Etapa posterior: integrações e histórico

O [registro da etapa atual](integracoes-etapa-atual.md) prevalece sobre as situações anteriores: comparação de intervalos, vínculo histórico, cálculo mensal automático com cobertura verificada, consulta de curva aprovada, captura/revisão de evidências, adaptador OCR local e catálogo CEMIG/ANEEL sob demanda foram implementados e testados com fixtures sintéticas. Permanecem pendentes OCR real, validação das fontes reais, telemetria física e validação PostgreSQL. A revisão `0009` gera SQL offline e não foi aplicada a banco de teste.


## Revisao de 01/12/2026

Esta revisao prevalece sobre o retrato historico acima. O seed foi limitado a conta `demo@example.com` e aos bancos locais `triton_demo`/`triton_integration_test`, tornou-se aditivo e marca leituras/tarifas sinteticas; testes verificaram bloqueio de alvo incorreto, idempotencia e preservacao de registros preexistentes. O banco `triton_integration_test` foi inspecionado em READ ONLY e estava na revisao 0011; nenhuma migracao ou suite PostgreSQL foi executada nesta etapa. A suite backend (SQLite/in-memory e fixtures sinteticas) passou 140 testes; frontend passou 33 testes e build.

| Integracao/risco | Estado verificado | Evidencia ou bloqueio |
|---|---|---|
| Seed demonstrativo | Implementado; fixtures sinteticas aprovadas | Nao apaga registros, nao escolhe primeiro usuario, nao cria leitura/cobertura como medicao real. |
| Causa real da divergencia do painel | Nao comprovada | Fixture sintetica indica que o bloco semanal foi 10.001,0 m3 maior (+0,1 m3 de arredondamento exibido); export v2 anonimo/READ ONLY em `backend/scripts/export_usage_diagnostic.py` precisa ser executado na copia que contenha a captura. |
| INMET | Indice/link oficial conferido; parser somente com fixture sintetica | Portal lista `2026.zip`, mas leitura do binario foi recusada por MIME `application/zip`; falta inspecionar o arquivo e confirmar estacao/codigo, unidade, fuso e marcadores. |
| CEMIG | Consulta/parsing sob demanda; importacao/custo bloqueados para a tabela atual | Unidade publicada conflita com cabecalho e vigencia nao informada; nao usar como preco/kWh nem rotular como irrigante. |
| PDF/OCR | Fluxo local de revisao implementado; fixture sint?tica | Falta PDF real autorizado e Tesseract/Poppler locais para validar OCR. |
| Telemetria | Contrato interno; dispositivo fisico bloqueado | Faltam fabricante/modelo, protocolo, mensagem, autenticacao e broker. |
