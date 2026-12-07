# Pré-requisitos

Confira cada item antes do deploy. A coluna **Como conferir** mostra o comando ou a tela.

## Ferramentas locais

| Item | Como conferir |
|---|---|
| Databricks CLI 1.17 ou superior | `databricks --version` |
| Profile autenticado no workspace (OAuth) | `databricks current-user me --profile <profile>` |
| Profile de conta (só para o budget) | `databricks account budgets list --profile <profile-conta>` |
| Python 3 (scripts e geração dos notebooks) | `python3 --version` |
| Ambiente virtual `.venv` com `databricks-bundles` (recursos Python da bundle: Vector Search e provider externo condicionais) | `python3 -m venv .venv && .venv/bin/pip install databricks-bundles` |

## Workspace

| Item | Por quê | Como conferir |
|---|---|---|
| Unity Catalog e serverless habilitados | Jobs e views rodam em serverless | **Settings** → **Compute** / o workspace tem metastore atribuído |
| Unity AI Gateway com model services de sistema | Destinos das services do piloto | `databricks ai-gateway list-model-services --parent schemas/system.ai --profile <profile>` |
| Modelos da bundle existem em `system.ai` | O deploy falha com `Destination model ... does not exist` | `databricks ai-gateway get-model-service model-services/system.ai.claude-sonnet-4-6 --profile <profile>` (campo `pay_per_token_config.model`) |
| **Cross-geo** habilitado em `brazilsouth` | Na região, todos os modelos pay-per-token exigem cross-geo | [Cross-geo processing](https://learn.microsoft.com/en-us/azure/databricks/resources/databricks-geos#cross-geo-processing) |
| Vector Search e endpoint de embeddings `databricks-qwen3-embedding-0-6b` (só com `vector_search_habilitado=true`) | RAG e agente (atividade 06). O endpoint Vector Search é cobrado enquanto existir | `databricks serving-endpoints get databricks-qwen3-embedding-0-6b --profile <profile>` |
| SQL warehouse serverless | Dashboard, alertas e views | `databricks warehouses list --profile <profile>` |
| Saída de rede para `httpbin.org` (só com `provider_externo_simulado=true`) | O provider externo simulado (teste de fallback forçado) chama `https://httpbin.org/status/503` | Se houver serverless network policy, libere o domínio ou o teste de fallback falha |

> Os nomes dos modelos no UC não seguem um padrão único: `databricks-claude-sonnet-4-6`, `gpt-oss-120b`,
> `llama-4-maverick`. Use o valor de `pay_per_token_config.model` (sem o prefixo `models/system.ai.`) nas variáveis
> `modelo_principal`, `modelo_fallback` e `modelo_nao_homologado`.

## Previews

| Preview | Onde | Quem | Necessário para |
|---|---|---|---|
| **Enhanced Unity AI Gateway** | Account console → **Previews** | Account admin | Service policies, MCP de sistema, unified tracing |
| **Unity Gateway Service Policies** | Workspace → **Settings** → **Previews** | Workspace admin | Guardrails nativos e customizados (atividades 13 e 14) |

Sem o preview de service policies, o setup registra `NAO_VALIDADO` com a mensagem
`SERVICE policies is currently disabled in UC`.

## Identidades e permissões

| Item | Detalhe |
|---|---|
| Quem faz o deploy | Workspace admin |
| Catálogo do piloto | `CREATE SCHEMA` no catálogo (ou schema existente) e `MANAGE`/owner para o setup conceder `USE CATALOG`. Recomendado: catálogo dedicado, para não herdar grants de outros times |
| Grupos | Dois grupos **de conta** (o UC não aceita grupos locais do workspace): desenvolvedores (`grupo_consumidores`) e Escritório de IA (`grupo_admins_ia`) |
| SP da aplicação de teste | Criado por `scripts/00_prereqs.sh`. **Não** pode ser membro de `grupo_consumidores`: herdaria `EXECUTE` e o teste de revogação não mede nada |
| Budget | Account admin para `scripts/01_budget.sh` |
| Mitigação de contorno | Metastore admin, para restringir `EXECUTE` em `system.ai` e `CAN_QUERY` nos endpoints `databricks-*` |
| Unified Trace Table (opcional) | Metastore admin configura em **Unity Gateway** → **Observability** → **Traces** → **Configure tracing** |

## Opcionais

Por padrão, o piloto usa só modelos hospedados pela Databricks (`system.ai`). Tudo que aponta para provider externo é opcional e parametrizado.


| Item | Variável / secret | Usado em |
|---|---|---|
| Provider externo simulado (HTTP 503) para forçar o fallback | `provider_externo_simulado=true` | Atividade 19 (fallback forçado) e gestão de credenciais |
| Recurso Azure OpenAI + deployment | `azure_openai_base_url`, `azure_openai_deployment`; secret `azure_openai_api_key` | Atividades 01 e 02, gestão de credenciais |
| Chave Anthropic | `anthropic_habilitado=true`; secret `anthropic_api_key` | Atividade 02 |
| Workflow do Teams (URL de webhook) | `webhook_url` | Atividade 12 |
| UC connection HTTP para um servidor MCP | `mcp_connection` (exige `CREATE CONNECTION`) | Governança de MCP com service própria |
| Unified Trace Table configurada | `trace_table` | Centralização em tabela nativa |

As chaves de provider ficam só no secret scope `ai-gateway-piloto`, nunca no YAML:

```bash
databricks secrets put-secret ai-gateway-piloto azure_openai_api_key --profile <profile>
databricks secrets put-secret ai-gateway-piloto anthropic_api_key --profile <profile>
```
