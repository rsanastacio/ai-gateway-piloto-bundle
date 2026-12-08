# Objetos criados pelo piloto

Inventário de tudo que o piloto cria, quem cria, quando e para quê. `<S>` = schema do piloto
(`<catalogo>.ai_gateway_piloto`; no target `dev`, com prefixo `dev_<usuario>_`).

| Coluna | Significado |
|---|---|
| **Quem cria** | `bundle` = `bundle deploy` (YAML em `resources/`); `bundle (flag)` = recurso Python em `resources_py/`, só com o flag ligado; `setup` = job `00 setup`; `script` = `scripts/*.sh`; `teste` = notebook de teste |
| **Quando** | `sempre` ou a condição (flag / variável preenchida) |
| **Atividade** | Número da atividade do plano que o objeto atende |

## Identidade e segredos (scripts)

| Objeto | Tipo | Quem cria | Quando | Uso | Atividade |
|---|---|---|---|---|---|
| `sp-piloto-ai-gateway-app` | Service principal (+ entitlement `workspace-consume`) | `script` 00_prereqs.sh | sempre | Simula a aplicação consumidora: acesso, revogação, contorno, rate limit e budget | 10, 15, 16, 18 |
| Secret OAuth do SP (2 anos) | Credencial do SP | `script` 00_prereqs.sh | sempre | Autenticação M2M do SP nos testes | 15, 18 |
| `ai-gateway-piloto` | Secret scope | `script` 00_prereqs.sh | sempre | Guarda as credenciais; só admins leem | 15 |
| `ai-gateway-piloto/sp_app_client_id`, `sp_app_client_secret` | Secrets | `script` 00_prereqs.sh | sempre | Client ID e secret do SP, lidos pelos notebooks | 15 |
| `ai-gateway-piloto/azure_openai_api_key`, `anthropic_api_key` | Secrets | você (`databricks secrets put-secret`) | opcional | Chaves de providers externos; nunca vão para o YAML | 01, 02 |
| `ai-gateway-piloto/account_sp_client_id`, `account_sp_client_secret` | Secrets | você | opcional (`account_id`) | SP account admin para o setup criar o budget | 10 |

## Unity Catalog e Unity AI Gateway (bundle)

| Objeto | Tipo | Quem cria | Quando | Uso | Atividade |
|---|---|---|---|---|---|
| `<S>` | Schema (+ grants) | `bundle` | sempre | Contém services, tabelas, views e funções do piloto. Grants: governança com leitura; consumidores e SP só `USE SCHEMA` | 15, 17 |
| `<S>.piloto_atendimento` | Model service | `bundle` | sempre | App de atendimento (área Comercial). Modelo homologado + fallback Databricks, rate limit de serviço e de usuário, inference table, alvo dos guardrails | 01, 02, 05, 13, 15, 19 |
| `<S>.piloto_backoffice` | Model service | `bundle` | sempre | App de backoffice (área Financeiro). Mesmo modelo, outro centro de custo; limite de 3 req/min para o SP | 08, 18, 20 |
| `<S>.piloto_roteamento` | Model service | `bundle` | sempre | Alvo do teste de roteamento: o destino muda via API (A → B → 50/50) sem mudar a aplicação | 19 |
| `<S>.piloto_nao_homologado` | Model service | `bundle` | sempre | Modelo não homologado: só a governança tem `EXECUTE`; teste de bloqueio e de grant/revogação | 15, 16 |
| `<S>.piloto_prov_indisponivel` | Model provider service (custom, `httpbin.org` → 503) | `bundle (flag)` | `provider_externo_simulado=true` | Provider externo simulado fora do ar | 19 |
| `<S>.piloto_failover` | Model service | `bundle (flag)` | `provider_externo_simulado=true` | Primário externo simulado (503) → fallback Databricks; força o fallback | 19 |
| `<S>.piloto_prov_azure_openai` + `<S>.piloto_azure_openai` | Provider + model service | `setup` | `azure_openai_base_url` preenchido | Provider Azure OpenAI com chave do secret scope | 01, 02, 15 |
| `<S>.piloto_prov_anthropic` + `<S>.piloto_anthropic` | Provider + model service | `setup` | `anthropic_habilitado=true` | Provider Anthropic com chave do secret scope | 02, 15 |
| `<S>.piloto_mcp` | MCP service | `teste` 12_mcp_governance | `mcp_connection` preenchido | MCP próprio com filtro de ferramentas, rate limit e grant | MCP |
| Tags `aplicacao`, `area_negocio`, `centro_custo`, `ambiente`, `projeto`, `budget_piloto` | Tags UC nas model services | `setup` | sempre | Atribuição de custo (FinOps) e escopo do budget | 08, 09, 10 |
| `USE CATALOG` no catálogo | Grant | `setup` | sempre | Consumidores e SP precisam de `USE CATALOG` + `USE SCHEMA` + `EXECUTE` para chamar as services | 15 |

## Tabelas, views e funções em `<S>`

| Objeto | Tipo | Quem cria | Quando | Uso | Atividade |
|---|---|---|---|---|---|
| `piloto_atendimento_payload`, `piloto_backoffice_payload`, `piloto_roteamento_payload` | Inference tables | gateway (config da service na bundle) | sempre | Prompt, resposta, status, latência e request tags de cada chamada | 05, 17, 22 |
| `piloto_failover_payload` | Inference table | gateway | `provider_externo_simulado=true` | Payload do teste de fallback | 19 |
| `fn_guardrail_dados_pessoais_br` | Função SQL (service policy) | `setup` | sempre | Guardrail customizado: nega CPF/CNPJ (LGPD) | 14 |
| `fn_guardrail_classificacao_informacao` | Função SQL (service policy) | `setup` | sempre | Guardrail customizado: nega conteúdo CONFIDENCIAL/RESTRITO | 14 |
| `tb_base_conhecimento` | Tabela (Change Data Feed) | `setup` | sempre | Base de conhecimento fictícia (10 FAQs) do RAG e do agente | 06, 07 |
| `idx_base_conhecimento` | Índice Vector Search (delta sync, embeddings `databricks-qwen3-embedding-0-6b`) | `setup` | `vector_search_habilitado=true` | Busca semântica do RAG e ferramenta MCP do agente | 06 |
| `tb_pedidos` | Tabela | `setup` | sempre | Pedidos fictícios consultados pelo agente via MCP `system.ai.dbsql` | 06 |
| `vw_uso_piloto` | View | `setup` | sempre | Uma linha por requisição às services do piloto (`system.ai_gateway.usage`) com tags e fallback | 05, 08, 09, 11, 19, 20 |
| `vw_custo_piloto` | View | `setup` | sempre | Custo faturado (tokens `MODEL_SERVING` + taxa `AI_GATEWAY`) rateado por usuário, aplicação, área e centro de custo | 05, 08, 22 |
| `vw_interacoes_piloto` | View | `setup` | sempre | Interações governadas: usuário, prompt, resposta, modelo, tokens, latência, ferramentas e guardrail | 05, UTT |
| `tb_resultados_testes` | Tabela | `setup` (criação) e notebooks (registros) | sempre | Uma linha por verificação: atividade, teste, PASSOU/FALHOU/NAO_VALIDADO e evidência | 23 |
| `tb_matriz_evidencias` | Tabela | `teste` 13_evidencias | sempre | Último resultado conclusivo de cada verificação; fonte da matriz em PDF/HTML | 23, 24 |

## Compute e observabilidade (bundle)

| Objeto | Tipo | Quem cria | Quando | Uso | Atividade |
|---|---|---|---|---|---|
| `piloto-ai-gateway-vs` | Endpoint Vector Search (STORAGE_OPTIMIZED) | `bundle (flag)` | `vector_search_habilitado=true` | Hospeda `idx_base_conhecimento`. **Cobrado enquanto existir** | 06 |
| `[piloto-ai-gateway] 00 setup` | Job | `bundle` | sempre | Configura o que não é recurso de bundle (tags, funções, providers externos, destino de notificação, budget, base, índice e views) | — |
| `[piloto-ai-gateway] testes` | Job (11 tasks) | `bundle` | sempre | Testes das atividades 01 a 21 e MCP | 01–21 |
| `[piloto-ai-gateway] teste de budget (bloqueia o SP)` | Job | `bundle` | sempre | Consome com o SP até o budget bloquear | 10 |
| `[piloto-ai-gateway] 13 evidências consolidadas` | Job (a cada 6 h) | `bundle` | sempre | Reconfere itens com entrega atrasada e gera `tb_matriz_evidencias` | 23 |
| `piloto-ai-gateway-experimento` | Experimento MLflow | `bundle` | sempre | Traces de RAG/agente e runs de avaliação | 06, 07 |
| `[piloto-ai-gateway] Observabilidade e governança` | Dashboard AI/BI | `bundle` | sempre | Visão geral, operação, FinOps e evidências | 04, 05, 08, 11, 20, 23 |
| `[piloto-ai-gateway] Consumo: tokens na última hora` | Alerta SQL | `bundle` | sempre | Consumo acima de `alerta_tokens_hora` | 11 |
| `[piloto-ai-gateway] Custo: faturado hoje (US$)` | Alerta SQL | `bundle` | sempre | Custo do dia acima de `alerta_custo_diario_usd` | 11 |
| `[piloto-ai-gateway] Erros: % de falhas na última hora` | Alerta SQL | `bundle` | sempre | Taxa de erro acima de `alerta_taxa_erro_pct` | 11 |
| `[piloto-ai-gateway] Latência: p95 na última hora (ms)` | Alerta SQL | `bundle` | sempre | p95 acima de `alerta_latencia_p95_ms` | 11, 20 |
| `[piloto-ai-gateway] Indisponibilidade: respostas 5xx sem fallback` | Alerta SQL | `bundle` | sempre | Qualquer 5xx na última hora | 11 |
| `[piloto-ai-gateway] Rate limit: respostas 429 na última hora` | Alerta SQL | `bundle` | sempre | 429 acima de `alerta_429_hora` | 11, 18 |
| `[piloto-ai-gateway] Teste de disparo da notificação` | Alerta SQL | `bundle` | sempre | Dispara sempre que há uso no dia: valida o caminho de notificação | 12 |
| `piloto-ai-gateway-alertas` | Notification destination (Teams ou webhook) | `setup` | `webhook_url` preenchido | Destino dos alertas fora do e-mail | 12 |
| Pasta da bundle (`.bundle/ai-gateway-piloto/<target>`) | Arquivos no workspace | `bundle` | sempre | Notebooks e o pacote `src/piloto_gw` usados pelos jobs | — |

## Conta (scripts / setup)

| Objeto | Tipo | Quem cria | Quando | Uso | Atividade |
|---|---|---|---|---|---|
| `piloto-ai-gateway-<workspace_id>` | Budget de conta (`UNITY_AI_GATEWAY`, por usuário, `BLOCK_USAGE` + e-mail) | `script` 01_budget.sh, ou `setup` com `account_id` | opcional | Escopo: este workspace + tag `budget_piloto`. Bloqueia o principal que passa do limite no mês | 10 |

## Alterações temporárias feitas pelos testes

| Teste | Alteração | Desfeita? |
|---|---|---|
| `roteamento_fallback` | Troca o destino de `piloto_roteamento` (A → B → 50/50) | Sim: restaura a config original no fim (bloco `finally`) |
| `acesso_credenciais` | Concede e revoga `EXECUTE` do SP em `piloto_nao_homologado` | Sim: termina revogado |
| `setup` | Tenta criar uma service policy de sondagem (`piloto_probe_service_policy`) para saber se o recurso está habilitado | Com o preview desligado, nada é criado |
| `teste_budget` | Consome até bloquear o SP | Não: o SP fica bloqueado até o fim do mês ou até subir o limite |

## Remoção

```bash
databricks bundle destroy -t <target> --profile <profile>
```

Remove jobs, dashboard, alertas, experimento, model services, providers e o endpoint Vector Search (o índice sai
junto). Remova à parte:

| Objeto | Comando |
|---|---|
| Inference tables, tabelas, views e funções que sobrarem em `<S>` (remover uma model service não apaga a inference table dela) | `DROP SCHEMA <S> CASCADE` (SQL) |
| Budget | `databricks account budgets delete <budget_id> --profile <profile-conta>` |
| SP | `databricks service-principals delete <sp_id> --profile <profile>` |
| Secret scope | `databricks secrets delete-scope ai-gateway-piloto --profile <profile>` |
| Destino de notificação | `databricks notification-destinations delete <destination_id> --profile <profile>` (o ID é impresso pelo setup) |
| Providers externos e `piloto_mcp` criados pelo setup/teste | `databricks ai-gateway delete-model-service model-services/<S>.piloto_azure_openai --profile <profile>` (idem `piloto_anthropic`); providers com `delete-model-provider-service model-provider-services/<S>.<nome>`; MCP com `delete-mcp-service mcp-services/<S>.piloto_mcp` |
