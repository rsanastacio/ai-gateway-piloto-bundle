# Como testar cada item do plano

Roteiro para validar as atividades do *Plano de Avaliação Técnica — Piloto Databricks AI Gateway* depois do
[deploy](DEPLOY.md). Cada item diz o que rodar, onde conferir e o resultado esperado.

Nos comandos e consultas:

| Marcador | Valor |
|---|---|
| `<profile>` | Profile da Databricks CLI do workspace |
| `<target>` | `ipiranga` (ou `dev` no ambiente de validação) |
| `<host>` | URL do workspace, ex.: `https://adb-1234567890123456.7.azuredatabricks.net` |
| `<S>` | Schema do piloto: `<catalogo>.ai_gateway_piloto` (no target `dev`, o schema leva o prefixo `dev_<usuario>_`) |

## Antes de começar

1. Confirme que o deploy e o setup terminaram (passos 0 a 5 do [DEPLOY.md](DEPLOY.md)).
2. Rode os testes:

   ```bash
   databricks bundle run testes -t <target> --profile <profile>
   ```

3. Abra o job **[piloto-ai-gateway] testes** → última run. Todas as tasks devem ficar verdes.
4. Confira a saída de cada célula (o `SUCCESS` sozinho não basta):

   ```bash
   python3 -I tools/dump_run_cells.py <run_id> <profile>
   ```

5. Veja o resultado consolidado:

   ```sql
   SELECT atividade, teste, resultado, evidencia FROM <S>.tb_matriz_evidencias ORDER BY atividade, teste;
   ```

### Status "Disabled" numa task

**Disabled** na run significa que a task **não foi selecionada** naquela execução (run parcial): ela não rodou e não
tem log. Acontece com **Run now with different settings** marcando só algumas tasks, ou com
`databricks jobs run-now ... "only": [...]`. Para rodar todas:

- CLI: `databricks bundle run testes -t <target> --profile <profile>`
- UI: **Jobs & Pipelines** → **[piloto-ai-gateway] testes** → **Run now**
- Na mesma run: **Repair run** → marque as tasks → **Repair run**

Para ver o log de uma task que rodou, clique no nome dela na run: abre o notebook com a saída de cada célula.
Se aparecer aviso de permissão, peça `CAN_VIEW` no job (o target `ipiranga` já dá `CAN_VIEW` ao grupo de
desenvolvedores e `CAN_MANAGE` ao grupo do Escritório de IA).

### Como ler o resultado

| Resultado | Significado | O que fazer |
|---|---|---|
| `PASSOU` | A verificação foi feita e deu o esperado | Nada |
| `FALHOU` | A verificação foi feita e não deu o esperado | Ler a evidência; a task também fica vermelha quando a falha é obrigatória |
| `NAO_VALIDADO` | Pré-requisito ausente ou dado ainda não entregue | Ler o motivo na evidência e seguir a coluna **Se der NAO_VALIDADO** abaixo |

> As tabelas de sistema chegam com atraso: `system.ai_gateway.usage` em até 1 h e o custo de tokens em algumas horas.
> Itens que dependem delas ficam `NAO_VALIDADO` na primeira run. Rode o job **[piloto-ai-gateway] 13 evidências
> consolidadas** depois de 1 a 2 h (ele também roda sozinho a cada 6 h):
>
> ```bash
> databricks bundle run evidencias -t <target> --profile <profile>
> ```

### Teste manual rápido (qualquer item que chame modelo)

```bash
TOKEN=$(databricks auth token -p <profile> | python3 -c 'import sys,json; print(json.load(sys.stdin)["access_token"])')
curl -s <host>/ai-gateway/mlflow/v1/chat/completions \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -H 'Databricks-Ai-Gateway-Request-Tags: {"aplicacao":"teste-manual","centro_custo":"CC-0000"}' \
  -d '{"model":"<S>.piloto_atendimento","messages":[{"role":"user","content":"Responda só: ok"}],"max_tokens":20}'
```

Esperado: JSON com `choices[0].message.content` = `ok` e `usage` com os tokens.

---

## Centralização

### 01 — Aplicação e provider integrados ao gateway

| | |
|---|---|
| **Como testar** | Task `centralizacao` |
| **Onde conferir** | **Catalog** → `<S>` → **Model services**: `piloto_atendimento`, `piloto_backoffice`, `piloto_roteamento`, `piloto_nao_homologado` |
| **Esperado** | `[PASSOU] 01 \| Catálogo de model services governadas` com 4 services (5 com `provider_externo_simulado=true`) |
| **Se der NAO_VALIDADO** | — |

### 02 — Outros providers e modelos nativos

| | |
|---|---|
| **Como testar** | Task `centralizacao` (o mesmo modelo por API OpenAI, Anthropic Messages e SDK `openai`; modelo nativo `system.ai.gpt-oss-120b`) |
| **Onde conferir** | Saída da célula 2 da task: três chamadas com `HTTP 200` |
| **Esperado** | `[PASSOU] 02 \| Modelo homologado via API OpenAI, Anthropic nativa e SDK openai` e `[PASSOU] 02 \| Modelo nativo Databricks` |
| **Se der NAO_VALIDADO** | `Providers externos com chave no secret scope` é opcional: informe `azure_openai_base_url` / `azure_openai_deployment` ou `anthropic_habilitado=true`, grave a chave no secret scope e rode o setup |

### 03 — Copilot Studio

Avaliação documental (manual *Microsoft Copilot Studio com Databricks e Unity AI Gateway*). O LLM do Copilot Studio
não é roteável pelo gateway; dados e ferramentas, sim (conector Databricks, Genie, MCP).

---

## Observabilidade

### 04 — Dashboard

| | |
|---|---|
| **Como testar** | Abra **Dashboards** → **[piloto-ai-gateway] Observabilidade e governança** |
| **Esperado** | Quatro páginas com dados: **Visão geral**, **Operação e alertas**, **FinOps** e **Evidências do piloto** |
| **Se estiver vazio** | Rode os testes e aguarde a entrega de `system.ai_gateway.usage` (até 1 h) |

### 05 — Rastreabilidade (usuário, prompt, resposta, modelo, tokens, custo, latência, ferramenta)

| | |
|---|---|
| **Como testar** | Task `rastreabilidade` (chamada simples + chamada com ferramenta, com `teste_id` em request tag) |
| **Onde conferir** | Consulta abaixo |
| **Esperado** | `[PASSOU] 05 \| Usuário, prompt, resposta, modelo, tokens, latência e ferramenta no registro governado` e `[PASSOU] 05 \| Custo por interação` |
| **Se der NAO_VALIDADO** | Dado ainda não entregue: rode o job de evidências depois de 1 a 2 h |

```sql
SELECT event_time, usuario, destination_model, input_tokens, output_tokens, latency_ms,
       left(primeira_mensagem, 80) AS prompt, left(resposta, 120) AS resposta, ferramentas_acionadas
FROM <S>.vw_interacoes_piloto ORDER BY event_time DESC LIMIT 20;
```

### 06 — RAG e agentes ponta a ponta

| | |
|---|---|
| **Como testar** | Task `rag_agente_tracing` |
| **Onde conferir** | **Experiments** → `piloto-ai-gateway-experimento` → aba **Traces** |
| **Esperado — RAG** | Trace com `rag` → `recuperar` (RETRIEVER) → `Completions`. Em `recuperar`: atributo `retriever` = `palavra-chave` (padrão) ou, com `vector_search_habilitado=true`, `vector_search.index` = `<S>.idx_base_conhecimento`; nas saídas, os documentos com `doc_uri` e `score` |
| **Esperado — agente** | Trace com `agente` → `Completions` → `ferramenta_mcp` (TOOL) → `ferramenta_mcp` (TOOL) → `Completions`. Nos spans TOOL: `mcp.server` = `system.ai.dbsql` (SQL em `tb_pedidos` e na base). Com `vector_search_habilitado=true`, a busca na base usa `vector-search:<S>` |
| **Se der NAO_VALIDADO** | `Chamadas do trace registradas no gateway`: dado ainda não entregue; rode o job de evidências depois |

Para testar com Vector Search, faça o deploy com `--var vector_search_habilitado=true`, rode o setup (cria o índice;
na primeira vez leva de 20 a 40 min) e depois o job `testes` inteiro. Para rodar só esta parte, use **Run now with
different settings** → marque `rag_agente_tracing` e `evaluators`; as outras tasks aparecem como **Disabled** nessa run
(não rodaram, não falharam).

### 07 — Evaluators (qualidade, groundedness, alucinação, relevância)

| | |
|---|---|
| **Como testar** | Task `evaluators` |
| **Onde conferir** | **Experiments** → `piloto-ai-gateway-experimento` → aba **Evaluations** (ou **Runs**) → run mais recente |
| **Esperado** | Métricas `correctness`, `retrieval_groundedness`, `relevance_to_query`, `retrieval_relevance`, `safety` e `politica_atendimento`; o caso alucinado (pergunta sobre validade dos pontos) com `retrieval_groundedness = no` |
| **Para ver o motivo de um Fail** | Clique na seta **›** ao lado do assessment: aparece a justificativa do juiz |

A regra `politica_atendimento` está em `tools/nb_src/04_evaluators.py` (scorer `Guidelines`).

---

## FinOps

### 08 — Custo por provider, modelo, aplicação, usuário e área

| | |
|---|---|
| **Como testar** | Task `finops` (tráfego de dois usuários, duas aplicações e um centro de custo sobrescrito por request tag) |
| **Onde conferir** | Consulta abaixo e página **FinOps** do dashboard |
| **Esperado** | `[PASSOU] 08 \| Consumo ... por provider, modelo, aplicação, usuário e área` e `[PASSOU] 08 \| Custo faturado rateado ...` |
| **Se der NAO_VALIDADO** | O custo de tokens é faturado com horas de atraso; rode o job de evidências mais tarde |

```sql
SELECT aplicacao, area_negocio, centro_custo, requester, destination_model,
       sum(tokens) AS tokens, round(sum(custo_modelo_usd), 6) AS custo_modelo,
       round(sum(custo_gateway_usd), 6) AS custo_gateway, round(sum(custo_usd_rateado), 6) AS custo_total
FROM <S>.vw_custo_piloto GROUP BY ALL ORDER BY custo_total DESC;
```

### 09 — Tags (aplicação, ambiente, projeto, centro de custo)

| | |
|---|---|
| **Como testar** | Job `setup` (aplica as tags) e task `finops` |
| **Onde conferir** | **Catalog** → `<S>` → `piloto_atendimento` → **Tags**; e a consulta abaixo |
| **Esperado** | Tags `aplicacao`, `area_negocio`, `centro_custo`, `ambiente`, `projeto` e `budget_piloto`; na consulta, `service_tags` preenchido e uma linha com `centro_custo = CC-PROJETO-X` (sobrescrita por request tag) |

```sql
SELECT requester, service_name, aplicacao, centro_custo, request_tags, service_tags
FROM <S>.vw_uso_piloto ORDER BY event_time DESC LIMIT 20;
```

### 10 — Budget e bloqueio no atingimento

O teste bloqueia o SP da aplicação até o fim do mês (ou até subir o limite). Rode depois do job `testes`.

1. Crie o budget (account admin):

   ```bash
   scripts/01_budget.sh <profile-conta> <workspace_id> <email> 3
   ```

2. Rode o teste:

   ```bash
   databricks bundle run teste_budget -t <target> --profile <profile> --params budget_externo=true
   ```

| | |
|---|---|
| **Onde conferir** | Job **[piloto-ai-gateway] teste de budget** → última run → última célula; e **Account console** → **Usage** → **Budgets** |
| **Esperado** | `HTTP 403 ... Budget "piloto-ai-gateway-<workspace_id>" ... has reached its limit` para o SP e `HTTP 200` para o usuário do job |
| **Depois do teste** | Os testes que usam o SP (finops, acesso_credenciais, rate_limit) passam a registrar `NAO_VALIDADO: SP bloqueado pelo budget`. Suba o limite do budget para rodá-los de novo |

---

## Alertas

### 11 — Alertas de consumo, custo, erros, latência e indisponibilidade

| | |
|---|---|
| **Onde conferir** | **Alerts** → filtre por `piloto-ai-gateway` |
| **Esperado** | 7 alertas com estado `OK` ou `TRIGGERED` e **Last evaluated** recente (avaliam a cada 15 min ou 1 h) |
| **Como forçar um disparo** | Rode o teste de rate limit e confira o alerta **Rate limit: respostas 429 na última hora** (dispara acima de `alerta_429_hora`) |

### 12 — Notificações (Teams, e-mail, webhook)

| | |
|---|---|
| **Como testar** | O alerta **Teste de disparo da notificação** dispara sempre que há uso no dia |
| **Esperado — e-mail** | E-mail *Databricks SQL Alert: ... Teste de disparo da notificação (TRIGGERED)* para `email_alertas` |
| **Esperado — Teams** | Com `webhook_url` informado, o setup imprime o `destination_id`; inclua em `alert_subscriptions`, faça o deploy e confira a mensagem no canal |
| **Se der NAO_VALIDADO** | `webhook_url` vazio: só e-mail |

---

## Governança

### 13 — Guardrails nativos

1. Ligue o preview **Unity Gateway Service Policies** (workspace) e **Enhanced Unity AI Gateway** (conta).
2. Anexe as policies em **Unity Gateway** → `piloto_atendimento` → **Policies** (passo 6 do [DEPLOY.md](DEPLOY.md)).
3. Rode a task `guardrails`.

| | |
|---|---|
| **Esperado** | Prompt injection, dado pessoal fictício e conteúdo inadequado com `bloqueou=True`; a resposta volta com **HTTP 200** e o motivo em `databricks_service_policy`. O controle benigno passa |
| **Se der NAO_VALIDADO** | Evidência `SERVICE policies is currently disabled in UC`: o preview está desligado ou as policies não foram anexadas |

### 14 — Guardrails customizados (política corporativa)

| | |
|---|---|
| **Como testar** | Job `setup` (6 casos por SQL) e, depois de anexar as funções como policy, task `guardrails` |
| **Teste direto por SQL** | Consulta abaixo |
| **Esperado** | `DENY` para CPF e para documento CONFIDENCIAL; na task `guardrails`, os casos *CPF (política LGPD)* e *documento confidencial* bloqueados |

```sql
SELECT <S>.fn_guardrail_dados_pessoais_br(parse_json('{"type":"request","context":{"message":"CPF 123.456.789-09"}}')):result::string AS cpf,
       <S>.fn_guardrail_classificacao_informacao(parse_json('{"type":"request","context":{"message":"relatório CONFIDENCIAL"}}')):result::string AS confidencial;
```

### 15 — Controle de acesso (UC) e credenciais

| | |
|---|---|
| **Como testar** | Task `acesso_credenciais` |
| **Onde conferir** | **Catalog** → `piloto_atendimento` → **Permissions**; saída das seções 1, 2 e 4 da task |
| **Esperado** | SP com `EXECUTE` → `HTTP 200`; grant e revogação em `piloto_nao_homologado` com o tempo de propagação; SP sem leitura do secret scope (`PermissionDenied`) |
| **Se der NAO_VALIDADO** | `SP bloqueado pelo budget`: suba o limite do budget. `Credencial do provider`: só há teste com provider externo configurado |

### 16 — Bloqueio de modelo não autorizado e contorno do gateway

| | |
|---|---|
| **Como testar** | Task `acesso_credenciais` (seções 1 e 3) |
| **Esperado** | `piloto_nao_homologado` → `HTTP 403`/`404` para o SP |
| **Atenção** | As verificações *Contorno bloqueado* dão `FALHOU` enquanto o SP puder chamar `system.ai.*` e `/serving-endpoints/databricks-*` direto. Mitigação (metastore admin): restringir `EXECUTE` em `system.ai` e `CAN_QUERY` nos endpoints `databricks-*` aos grupos de governança; rode de novo e espere `PASSOU` |

### 17 — Permissões, auditoria, retenção e proteção dos logs

| | |
|---|---|
| **Como testar** | Job `setup` (grants do schema) e task `acesso_credenciais` (seção 5) |
| **Onde conferir** | Consulta abaixo e **Catalog** → `<S>.piloto_atendimento_payload` → **Permissions** |
| **Esperado** | Ações de UC sobre as services em `system.access.audit`; SP sem `SELECT` na inference table |

```sql
SELECT event_time, user_identity.email, action_name, request_params
FROM system.access.audit
WHERE event_date >= current_date() - 7 AND service_name = 'unityCatalog'
  AND to_json(request_params) LIKE '%piloto_atendimento%'
ORDER BY event_time DESC LIMIT 20;
```

### 18 — Rate limits por serviço e usuário

| | |
|---|---|
| **Como testar** | Task `rate_limit` |
| **Onde conferir** | **Catalog** → `piloto_backoffice` → configuração (rate limits); saída da task |
| **Esperado** | Sequência como `[200, 200, 200, 429, ...]` (limite de 3/min do SP) e o usuário do job com `HTTP 200`. A janela é fixa por minuto: depois da virada, volta a dar 200 |

### MCP — Governança de ferramentas dos agentes

| | |
|---|---|
| **Como testar** | Task `mcp` |
| **Onde conferir** | Consulta abaixo |
| **Esperado** | `initialize`, `tools/list` e `tools/call` (`execute_sql`) de `system.ai.dbsql` com o usuário e o status |
| **Atenção** | Chamadas MCP não carregam request tags (`request_tags` vazio). Chamadas ao MCP de Vector Search (`/api/2.0/mcp/vector-search/...`) não aparecem nesta tabela |
| **Se der NAO_VALIDADO** | *MCP service próprio*: informe `mcp_connection` (UC connection HTTP; exige `CREATE CONNECTION`) |

```sql
SELECT event_time, requester, service_name, mcp_metadata.json_rpc_method, mcp_metadata.tool_name, status_code
FROM system.ai_gateway.usage
WHERE service_type = 'MCP_SERVICE' AND service_name = 'system.ai.dbsql' AND requester = current_user()
  AND event_time >= current_timestamp() - INTERVAL 1 DAY
ORDER BY event_time DESC LIMIT 50;
```

---

## Escalabilidade

### 19 — Roteamento, fallback e resiliência

| | |
|---|---|
| **Como testar** | Task `roteamento_fallback` |
| **Esperado — sempre** | `[PASSOU] 19 \| Fallback configurado entre modelos hospedados pela Databricks` e `Roteamento alterado sem mudar a aplicação (A → B → 50/50)` |
| **Esperado — fallback forçado** | Só com `provider_externo_simulado=true`: `piloto_failover` responde `200` e, na consulta abaixo, `primario_indisponivel:502 → fallback_homologado:200` |
| **Atenção** | Não rode `bundle deploy` durante esta task: o deploy reverte a config de `piloto_roteamento` |

```sql
SELECT request_tags['fase'] AS fase, service_name, destination_name,
       transform(routing_information.attempts, a -> concat(a.destination, ':', cast(a.status_code AS string))) AS tentativas
FROM <S>.vw_uso_piloto
WHERE service_name LIKE '%piloto_roteamento' OR service_name LIKE '%piloto_failover'
ORDER BY event_time DESC LIMIT 40;
```

### 20 — Latência, performance e disponibilidade

| | |
|---|---|
| **Como testar** | Task `latencia` (20 chamadas intercaladas: model service × endpoint pay-per-token direto) |
| **Onde conferir** | Saída da task e página **Operação e alertas** do dashboard |
| **Esperado** | p50/p95 dos dois caminhos e sucesso de 100%. No ambiente de validação, a diferença de p50 foi de cerca de +180 ms |

### 21 — Esforço de integração

| | |
|---|---|
| **Como testar** | Task `centralizacao` (SDK `openai` em 3 linhas) |
| **Como integrar uma nova aplicação** | Copie um bloco de `model_services` em `resources/gateway.yml`, ajuste nome, tags e grants e faça `bundle deploy`. Na aplicação: `base_url=<host>/ai-gateway/mlflow/v1`, `model=<S>.<service>` e o token do usuário ou SP |

---

## Viabilidade financeira e diagnóstico

### 22 — Custos do gateway, logs, processamento e avaliações

| | |
|---|---|
| **Como testar** | Task `finops` (seção 3) |
| **Esperado** | SKUs `AI_GATEWAY` e `MODEL_SERVING` faturados, bytes das inference tables e gasto de modelos externos (se houver) |

### 23 e 24 — Matriz comparativa e recomendação de arquitetura

Gere a matriz com os resultados do seu ambiente:

```bash
python3 -I tools/build_matriz.py <S> <warehouse_id> <profile> <target>
```

Saída: `docs/Matriz_Requisitos_Piloto_AI_Gateway.pdf` e `.html`, com coluna de links para os recursos do seu
workspace, roteiro de validação, achados e arquitetura de referência.
