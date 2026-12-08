# Piloto Databricks AI Gateway — bundle

Bundle (Declarative Automation Bundle) que implementa e testa as atividades do *Plano de Avaliação Técnica —
Piloto Databricks AI Gateway*: centralização, observabilidade, FinOps, alertas, governança e escalabilidade.

| Documento | Conteúdo |
|---|---|
| [docs/Matriz_Requisitos_Piloto_AI_Gateway.pdf](docs/Matriz_Requisitos_Piloto_AI_Gateway.pdf) · [HTML](docs/Matriz_Requisitos_Piloto_AI_Gateway.html) | Requisito → feature → implementação → como validar → links → resultado, roteiro de validação, achados e arquitetura de referência. O HTML abre offline dentro da pasta `docs/` (CSS embutido; fontes em `docs/estilo/fonts`) |
| [docs/PRE_REQUISITOS.md](docs/PRE_REQUISITOS.md) | Ferramentas, workspace, previews, identidades e opcionais, com o comando para conferir cada item |
| [docs/DEPLOY.md](docs/DEPLOY.md) | Passo a passo: configurar, implantar, setup, guardrails, testes, budget, evidências e remoção |
| [docs/OBJETOS.md](docs/OBJETOS.md) | Inventário de tudo que o piloto cria: quem cria, quando, para quê (atividade do plano) e como remover |
| [docs/TESTES.md](docs/TESTES.md) | Como testar cada item do plano: o que rodar, onde conferir (UI e SQL), resultado esperado e o que fazer se der `NAO_VALIDADO` |

## O que a bundle cria

| Recurso | Arquivo | Para quê |
|---|---|---|
| Schema `ai_gateway_piloto` | `resources/gateway.yml` | Model services, inference tables, views e funções do piloto |
| 4 model services (só modelos hospedados pela Databricks) | `resources/gateway.yml` | `piloto_atendimento` e `piloto_backoffice` (homologadas), `piloto_roteamento`, `piloto_nao_homologado` |
| Provider externo simulado (HTTP 503) + `piloto_failover`, opcional | `resources_py/__init__.py` (flag `provider_externo_simulado`, padrão `false`) | Força o fallback sem depender de falha real |
| Jobs `setup`, `testes`, `teste_budget`, `evidencias` | `resources/jobs.yml` | Configuração complementar e testes das atividades |
| Experimento MLflow | `resources/jobs.yml` | Traces de RAG/agentes e avaliações de qualidade |
| Endpoint Vector Search `piloto-ai-gateway-vs` (STORAGE_OPTIMIZED), opcional | `resources_py/__init__.py` (flag `vector_search_habilitado`, padrão `false`) | Índice da base de conhecimento do RAG e do agente (o setup cria tabela e índice) |
| Dashboard e 7 alertas SQL | `resources/observabilidade.yml` | Observabilidade, FinOps, alertas e evidências |

O modelo homologado padrão é `system.ai.databricks-claude-sonnet-4-6` (disponível no Azure Databricks), com fallback
para `system.ai.gpt-oss-120b`. Os dois são parametrizáveis.

## Início rápido

Detalhes de cada etapa em [docs/DEPLOY.md](docs/DEPLOY.md); testes item a item em [docs/TESTES.md](docs/TESTES.md).

### 1. Crie o profile da Databricks CLI (opcional)

Pule se já tiver um profile autenticado no workspace; use o nome dele no lugar de `ipiranga` nos comandos abaixo.

```bash
databricks auth login --host https://adb-<workspace-id>.<n>.azuredatabricks.net --profile ipiranga
databricks current-user me --profile ipiranga
```

### 2. Clone o repositório

```bash
git clone https://github.com/rsanastacio/ai-gateway-piloto-bundle.git
cd ai-gateway-piloto-bundle
```

### 3. Crie o ambiente virtual

```bash
python3 -m venv .venv
.venv/bin/pip install databricks-bundles
```

### 4. Crie o SP da aplicação e o secret scope

```bash
APP_ID=$(scripts/00_prereqs.sh ipiranga ai-gateway-piloto sp-piloto-ai-gateway-app)
echo "$APP_ID"
```

| Posição | Parâmetro | Obrigatório | Padrão | O que é |
|---|---|---|---|---|
| 1 | Profile da CLI | Sim | — | Profile do workspace (etapa 1) |
| 2 | Secret scope | Não | `ai-gateway-piloto` | Scope que guarda as credenciais do SP e, se houver, as chaves de providers externos. Se mudar, use o mesmo nome em `--var secret_scope=<nome>` no deploy |
| 3 | Nome do SP | Não | `sp-piloto-ai-gateway-app` | Display name do service principal que simula a aplicação consumidora |

O que o script faz:

1. Cria o SP (ou reaproveita, se já existir um com o mesmo nome).
2. Dá o entitlement `workspace-consume` (sem ele, o gateway responde 403).
3. Cria o secret scope, se não existir.
4. Gera um secret OAuth de 2 anos para o SP e grava em `<scope>/sp_app_client_secret`, sem mostrar o valor.
   Se o secret já existir, não gera outro.
5. Grava o application ID em `<scope>/sp_app_client_id`.

Saída: as mensagens de progresso vão para a tela (stderr) e só o **application ID** vai para stdout, por isso o
`APP_ID=$(...)` acima. Pode rodar de novo: não duplica o SP nem o secret. Exige workspace admin.

### 5. Valide e implante

```bash
databricks bundle validate --strict -t ipiranga --profile ipiranga --var sp_app_application_id=$APP_ID
databricks bundle deploy -t ipiranga --profile ipiranga --var sp_app_application_id=$APP_ID
```

O Vector Search vem desligado. Para ligar, acrescente `--var vector_search_habilitado=true` aos dois comandos.

### 6. Rode o setup

```bash
databricks bundle run setup -t ipiranga --profile ipiranga
```

### 7. Rode os testes

```bash
databricks bundle run testes -t ipiranga --profile ipiranga
```

### 8. Consolide as evidências (1 a 2 h depois)

```bash
databricks bundle run evidencias -t ipiranga --profile ipiranga
```

## Estrutura

| Pasta | Conteúdo |
|---|---|
| `resources/` | Recursos da bundle (gateway, jobs, dashboard e alertas) |
| `resources_py/` | Recursos condicionais em Python (endpoint Vector Search) |
| `notebooks/` | Notebooks `.ipynb` dos jobs (gerados; não edite à mão) |
| `tools/nb_src/` | Fonte dos notebooks (formato percent). Gere com `python3 -I tools/build_notebooks.py` |
| `src/piloto_gw/` | Cliente do gateway, chamadas REST e registro de evidências |
| `dashboards/` | Dashboard AI/BI (gerado por `tools/build_dashboard.py`, que também testa as queries) |
| `scripts/` | Pré-requisitos (SP, secret scope) e budget de conta |
| `tools/` | Geradores, validação célula a célula (`dump_run_cells.py`) e matriz em PDF (`build_matriz.py`) |
| `docs/` | Matriz em PDF, pré-requisitos e deploy |
