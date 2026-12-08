# Deploy da bundle

Confira antes os [pré-requisitos](PRE_REQUISITOS.md). Os comandos usam o target `ipiranga`; para um ambiente de
validação, use `-t dev` e informe as variáveis por `--var` ou por `.databricks/bundle/dev/variable-overrides.json`.

## 0. Crie os profiles da Databricks CLI (opcional)

Pule se já tiver profiles autenticados; use os nomes deles no lugar de `ipiranga` e `ipiranga-conta`.

O login é OAuth no browser e grava o profile em `~/.databrickscfg`.

```bash
# Workspace (deploy, jobs e testes)
databricks auth login --host https://adb-<workspace-id>.<n>.azuredatabricks.net --profile ipiranga

# Conta (só para o budget; exige account admin)
databricks auth login --host https://accounts.azuredatabricks.net --account-id <account-id> --profile ipiranga-conta
```

Confira:

```bash
databricks current-user me --profile ipiranga
databricks account budgets list --profile ipiranga-conta
```

## 1. Prepare o ambiente local

```bash
git clone https://github.com/rsanastacio/ai-gateway-piloto-bundle.git
cd ai-gateway-piloto-bundle

# Ambiente virtual padrão do Python: a bundle usa .venv para os recursos condicionais (resources_py/)
python3 -m venv .venv
.venv/bin/pip install databricks-bundles
```

## 2. Configure o target

Em `databricks.yml`, troque os valores `<...>` do target `ipiranga`:

| Campo | Exemplo |
|---|---|
| `workspace.host` | `https://adb-1234567890123456.7.azuredatabricks.net` |
| `catalog` | `ai_governanca` |
| `warehouse_id` | ID de um SQL warehouse serverless (`databricks warehouses list --profile ipiranga`) |
| `grupo_consumidores` | Grupo de conta dos desenvolvedores |
| `grupo_admins_ia` e o `CAN_MANAGE` em `permissions` | Grupo de conta do Escritório de IA |
| `CAN_VIEW` em `permissions` | Grupo que precisa ver as runs e a saída dos notebooks (padrão: desenvolvedores) |

Variáveis frequentes (as demais estão descritas em `databricks.yml`):

| Variável | Padrão | Uso |
|---|---|---|
| `modelo_principal` | `databricks-claude-sonnet-4-6` | Modelo homologado |
| `modelo_fallback` | `gpt-oss-120b` | Fallback em 429/5xx |
| `modelo_nao_homologado` | `llama-4-maverick` | Teste de bloqueio de modelo |
| `budget_limite_usd` | `1` | Limite mensal por usuário do budget |
| `email_alertas` / `alert_subscriptions` | usuário do deploy | Destinatários dos alertas (e-mail e/ou `destination_id`) |
| `webhook_url` | vazio | Workflow do Teams ou webhook genérico |

### Modelos e providers externos

Por padrão, só modelos hospedados pela Databricks (`system.ai`). Testes que precisam de provider externo ficam desligados:

| Variável | Padrão | Com o valor ligado |
|---|---|---|
| `provider_externo_simulado` | `false` | Cria o provider custom que devolve 503 (`httpbin.org`) e `piloto_failover`, para forçar o fallback |
| `azure_openai_base_url` + `azure_openai_deployment` | vazio | Provider Azure OpenAI e `piloto_azure_openai` (chave no secret scope) |
| `anthropic_habilitado` | `false` | Provider Anthropic e `piloto_anthropic` (chave no secret scope) |

Sem provider externo, o fallback forçado e o teste de credencial de provider ficam `NAO_VALIDADO` com o motivo;
o fallback entre modelos Databricks da `piloto_atendimento` continua configurado e verificado.

### Flag do Vector Search

| `vector_search_habilitado` | O que o deploy faz |
|---|---|
| `true` | Cria o endpoint `vs_endpoint_name` (`vs_endpoint_type`, padrão STORAGE_OPTIMIZED); o setup cria o índice; RAG e agente usam busca semântica |
| `false` (padrão) | Não cria o endpoint (sem custo de Vector Search); RAG e agente usam busca por palavra-chave em `tb_base_conhecimento`. Se o endpoint já existia, o deploy o remove junto com o índice |

O endpoint é um recurso Python da bundle (`resources_py/`), porque YAML não tem condicional; por isso o `.venv` do passo 1.

## 3. Crie o SP da aplicação e o secret scope

O SP simula a aplicação consumidora nos testes de acesso, rate limit e budget. O secret OAuth vai direto do comando
de criação para o secret scope, sem aparecer na tela.

```bash
PROFILE=ipiranga
SP_NAME=sp-piloto-ai-gateway-app
SCOPE=ai-gateway-piloto

# 1. Cria o SP e guarda o ID interno e o application ID
SP_ID=$(databricks service-principals create --display-name "$SP_NAME" --profile $PROFILE -o json \
  | python3 -c 'import sys,json; print(json.load(sys.stdin)["id"])')
APP_ID=$(databricks service-principals get $SP_ID --profile $PROFILE -o json \
  | python3 -c 'import sys,json; print(json.load(sys.stdin)["applicationId"])')
echo "application ID: $APP_ID"

# 2. Entitlement de consumo (sem ele o gateway responde 403 "...workspace-consume entitlement")
databricks service-principals patch $SP_ID --profile $PROFILE --json '{
  "schemas": ["urn:ietf:params:scim:api:messages:2.0:PatchOp"],
  "Operations": [{"op": "add", "path": "entitlements", "value": [{"value": "workspace-consume"}]}]}'

# 3. Secret scope
databricks secrets create-scope $SCOPE --profile $PROFILE

# 4. Secret OAuth do SP (2 anos) direto no scope, e o application ID
databricks service-principal-secrets-proxy create $SP_ID --lifetime 63072000s --profile $PROFILE -o json \
  | python3 -c 'import sys,json; print(json.load(sys.stdin)["secret"], end="")' \
  | databricks secrets put-secret $SCOPE sp_app_client_secret --profile $PROFILE
databricks secrets put-secret $SCOPE sp_app_client_id --string-value "$APP_ID" --profile $PROFILE

# 5. Confira
databricks secrets list-secrets $SCOPE --profile $PROFILE
```

Esperado no passo 5: as chaves `sp_app_client_id` e `sp_app_client_secret`.

> O script `scripts/00_prereqs.sh <profile> ai-gateway-piloto` faz os mesmos passos e pode ser rodado de novo
> sem duplicar o SP nem o secret.

O SP **não** pode ser membro de `grupo_consumidores`: herdaria `EXECUTE` e o teste de revogação não mediria nada.

## 4. Valide e implante

```bash
databricks bundle validate --strict -t ipiranga --profile ipiranga --var sp_app_application_id=$APP_ID
databricks bundle deploy -t ipiranga --profile ipiranga --var sp_app_application_id=$APP_ID
```

Com providers externos ou Teams, acrescente:

```bash
  --var azure_openai_base_url=https://<recurso>.openai.azure.com --var azure_openai_deployment=<deployment> \
  --var webhook_url=<url-do-workflow-teams>
```

### Exemplo completo: deploy sem Vector Search (padrão)

Sem endpoint Vector Search e só com modelos hospedados pela Databricks. Os dois flags já vêm desligados; o
`--var vector_search_habilitado=false` abaixo só deixa a escolha explícita:

```bash
cd ai-gateway-piloto-bundle

databricks bundle validate --strict -t ipiranga --profile ipiranga \
  --var sp_app_application_id=$APP_ID \
  --var vector_search_habilitado=false

databricks bundle deploy -t ipiranga --profile ipiranga \
  --var sp_app_application_id=$APP_ID \
  --var vector_search_habilitado=false

databricks bundle run setup -t ipiranga --profile ipiranga
databricks bundle run testes -t ipiranga --profile ipiranga
```

Confira que nenhum endpoint Vector Search foi criado:

```bash
databricks vector-search-endpoints list-endpoints --profile ipiranga
```

Esperado: nenhum endpoint `piloto-ai-gateway-vs`. No setup, a verificação *Índice Vector Search ... pronto* fica
`NAO_VALIDADO` com o motivo `vector_search_habilitado=false`; no trace do RAG, o span `recuperar` mostra
`retriever = palavra-chave`.

> Para ligar o Vector Search, use `--var vector_search_habilitado=true` no validate, no deploy e em todos os deploys
> seguintes. Um deploy sem o `true` remove o endpoint e o índice.

## 5. Rode o setup

```bash
databricks bundle run setup -t ipiranga --profile <profile>
```

Confira a saída de cada célula (o status `SUCCESS` sozinho não basta):

```bash
python3 -I tools/dump_run_cells.py <run_id> <profile>
```

Esperado: `USE CATALOG` concedido, tags aplicadas, 6 casos de guardrail customizado corretos, índice Vector Search pronto
(consulta de controle com `faq-02` em primeiro) e views criadas. Na primeira execução, o provisionamento do índice leva de 20 a 40 min.
Se `webhook_url` foi informado, o setup imprime o `destination_id`: inclua em `alert_subscriptions` e faça o deploy de novo.

## 6. Anexe os guardrails (UI, Beta)

1. Abra **Unity Gateway** → service `piloto_atendimento` → **Policies** → **New policy**.
2. Crie as policies nativas:

   | Guardrail type | Fase |
   |---|---|
   | `block_jailbreak` | Entrada |
   | `detect_sensitive_data` | Entrada e saída |
   | `block_unsafe_content` | Entrada e saída |

3. Crie duas policies com **Guardrail type** = **Custom** e **Implementation** = **Custom function**:
   `<catalog>.ai_gateway_piloto.fn_guardrail_dados_pessoais_br` e
   `<catalog>.ai_gateway_piloto.fn_guardrail_classificacao_informacao`.
4. Aguarde alguns minutos para a propagação antes de testar.

## 7. Rode os testes

O roteiro item a item (onde conferir e resultado esperado de cada atividade) está em [TESTES.md](TESTES.md).

```bash
databricks bundle run testes -t ipiranga --profile <profile>
```

> **Não rode `bundle deploy` com o job `testes` em execução.** O teste de roteamento altera a config de
> `piloto_roteamento` e o deploy reverte essa config para o YAML no meio do teste.

Cada verificação grava `PASSOU`, `FALHOU` ou `NAO_VALIDADO` em `<catalog>.ai_gateway_piloto.tb_resultados_testes`.
`NAO_VALIDADO` indica pré-requisito ausente ou dado ainda não entregue, com o motivo na coluna `evidencia`.

## 8. Crie o budget e rode o teste de budget

O teste bloqueia o SP da aplicação até o fim do mês (ou até subir o limite). Rode **depois** do job `testes`.

```bash
scripts/01_budget.sh <profile-conta> <workspace_id> <email> 3
databricks bundle run teste_budget -t ipiranga --profile <profile> --params budget_externo=true
```

Esperado: `403 Budget "piloto-ai-gateway-<workspace_id>" ... has reached its limit` para o SP e `200` para o usuário do job.

## 9. Consolide as evidências

As tabelas de sistema chegam com atraso (uso: até 1 h; billing de tokens: algumas horas). Rode depois de 1 a 2 h
(o job também roda sozinho a cada 6 h):

```bash
databricks bundle run evidencias -t ipiranga --profile <profile>
```

Resultado em `<catalog>.ai_gateway_piloto.tb_matriz_evidencias` e na página **Evidências do piloto** do dashboard
**[piloto-ai-gateway] Observabilidade e governança**.

## 10. Gere a matriz em PDF com os resultados do ambiente

```bash
python3 -m venv ~/.venvs/md2pdf && ~/.venvs/md2pdf/bin/pip install weasyprint markdown pygments
python3 -I tools/build_matriz.py <catalog>.ai_gateway_piloto <warehouse_id> <profile> ipiranga
```

O script lê `tb_resultados_testes` e o `bundle summary` do target (coluna **Links** e roteiro de validação) e grava `docs/Matriz_Requisitos_Piloto_AI_Gateway.md` e `.pdf`
(requer o conversor `markdown_to_pdf.py`; ajuste `CONVERSOR` e `PY_PDF` no início do script, se necessário).

### Resumo da execução em HTML

```bash
python3 -I tools/build_resumo.py <catalog>.ai_gateway_piloto <warehouse_id> <profile> ipiranga
```

Gera `docs/Resumo_Execucao_<profile>.html`: números de uso e custo, resultado por verificação, evidências-chave,
runs dos jobs com link, recursos implantados e achados. Fica fora do git (tem links e e-mails do ambiente).

## Remoção

```bash
databricks bundle destroy -t ipiranga --profile <profile>
databricks account budgets delete <budget_id> --profile <profile-conta>
```

O `destroy` remove o endpoint Vector Search; o índice `idx_base_conhecimento` sai junto com o endpoint.
Remova também o SP `sp-piloto-ai-gateway-app` e o secret scope `ai-gateway-piloto`, se não forem mais usados.
