# Piloto Databricks AI Gateway — bundle

Bundle (Declarative Automation Bundle) que implementa e testa as atividades do *Plano de Avaliação Técnica —
Piloto Databricks AI Gateway*: centralização, observabilidade, FinOps, alertas, governança e escalabilidade.

| Documento | Conteúdo |
|---|---|
| [docs/Matriz_Requisitos_Piloto_AI_Gateway.pdf](docs/Matriz_Requisitos_Piloto_AI_Gateway.pdf) · [HTML](docs/Matriz_Requisitos_Piloto_AI_Gateway.html) | Requisito → feature → implementação → como validar → links → resultado, roteiro de validação, achados e arquitetura de referência. O HTML abre offline dentro da pasta `docs/` (CSS embutido; fontes em `docs/estilo/fonts`) |
| [docs/PRE_REQUISITOS.md](docs/PRE_REQUISITOS.md) | Ferramentas, workspace, previews, identidades e opcionais, com o comando para conferir cada item |
| [docs/DEPLOY.md](docs/DEPLOY.md) | Passo a passo: configurar, implantar, setup, guardrails, testes, budget, evidências e remoção |
| [docs/TESTES.md](docs/TESTES.md) | Como testar cada item do plano: o que rodar, onde conferir (UI e SQL), resultado esperado e o que fazer se der `NAO_VALIDADO` |

## O que a bundle cria

| Recurso | Arquivo | Para quê |
|---|---|---|
| Schema `ai_gateway_piloto` | `resources/gateway.yml` | Model services, inference tables, views e funções do piloto |
| 4 model services (só modelos hospedados pela Databricks) | `resources/gateway.yml` | `piloto_atendimento` e `piloto_backoffice` (homologadas), `piloto_roteamento`, `piloto_nao_homologado` |
| Provider externo simulado (HTTP 503) + `piloto_failover`, opcional | `resources_py/__init__.py` (flag `provider_externo_simulado`, padrão `false`) | Força o fallback sem depender de falha real |
| Jobs `setup`, `testes`, `teste_budget`, `evidencias` | `resources/jobs.yml` | Configuração complementar e testes das atividades |
| Experimento MLflow | `resources/jobs.yml` | Traces de RAG/agentes e avaliações de qualidade |
| Endpoint Vector Search `piloto-ai-gateway-vs` (STORAGE_OPTIMIZED), opcional | `resources_py/__init__.py` (flag `vector_search_habilitado`) | Índice da base de conhecimento do RAG e do agente (o setup cria tabela e índice) |
| Dashboard e 7 alertas SQL | `resources/observabilidade.yml` | Observabilidade, FinOps, alertas e evidências |

O modelo homologado padrão é `system.ai.databricks-claude-sonnet-4-6` (disponível no Azure Databricks), com fallback
para `system.ai.gpt-oss-120b`. Os dois são parametrizáveis.

## Início rápido

```bash
databricks auth login --host https://adb-<workspace-id>.<n>.azuredatabricks.net --profile ipiranga
git clone https://github.com/rsanastacio/ai-gateway-piloto-bundle.git && cd ai-gateway-piloto-bundle
python3 -m venv .venv && .venv/bin/pip install databricks-bundles      # recursos Python da bundle
scripts/00_prereqs.sh ipiranga ai-gateway-piloto                        # SP da aplicação + secret scope (imprime o app ID)
databricks bundle deploy -t ipiranga --profile ipiranga --var sp_app_application_id=<app_id>
databricks bundle run setup  -t ipiranga --profile ipiranga
databricks bundle run testes -t ipiranga --profile ipiranga
```

Sem Vector Search, acrescente `--var vector_search_habilitado=false` ao deploy. Criação do SP comando a comando,
exemplo completo sem Vector Search, guardrails, budget e evidências: [docs/DEPLOY.md](docs/DEPLOY.md).
Testes item a item: [docs/TESTES.md](docs/TESTES.md).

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
