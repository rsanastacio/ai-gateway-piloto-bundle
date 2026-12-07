# Deploy da bundle

Confira antes os [pré-requisitos](PRE_REQUISITOS.md). Os comandos usam o target `ipiranga`; para um ambiente de
validação, use `-t dev` e informe as variáveis por `--var` ou por `.databricks/bundle/dev/variable-overrides.json`.

## 1. Configure o target

Em `databricks.yml`, troque os valores `<...>` do target `ipiranga`:

| Campo | Exemplo |
|---|---|
| `workspace.host` | `https://adb-1234567890123456.7.azuredatabricks.net` |
| `catalog` | `ai_governanca` |
| `warehouse_id` | ID de um SQL warehouse serverless |
| `grupo_consumidores` | Grupo de conta dos desenvolvedores |
| `grupo_admins_ia` e `permissions.group_name` | Grupo de conta do Escritório de IA |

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
| `true` (padrão) | Cria o endpoint `vs_endpoint_name` (`vs_endpoint_type`, padrão STORAGE_OPTIMIZED); o setup cria o índice; RAG e agente usam busca semântica |
| `false` | Não cria o endpoint (sem custo de Vector Search); RAG e agente usam busca por palavra-chave em `tb_base_conhecimento`. Se o endpoint já existia, o deploy o remove junto com o índice |

```bash
databricks bundle deploy -t ipiranga --profile <profile> --var vector_search_habilitado=false
```

O endpoint é um recurso Python da bundle (`resources_py/`), porque YAML não tem condicional. O deploy precisa do
`.venv` com `databricks-bundles`:

```bash
uv venv .venv && uv pip install --python .venv/bin/python databricks-bundles
```

## 2. Crie o SP da aplicação e o secret scope

```bash
scripts/00_prereqs.sh <profile> ai-gateway-piloto
```

A última linha da saída é o **application ID** do SP. Use em `--var sp_app_application_id=<app_id>`.

## 3. Valide e implante

```bash
databricks bundle validate --strict -t ipiranga --profile <profile> --var sp_app_application_id=<app_id>
databricks bundle deploy -t ipiranga --profile <profile> --var sp_app_application_id=<app_id>
```

Com providers externos ou Teams, acrescente:

```bash
  --var azure_openai_base_url=https://<recurso>.openai.azure.com --var azure_openai_deployment=<deployment> \
  --var webhook_url=<url-do-workflow-teams>
```

## 4. Rode o setup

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

## 5. Anexe os guardrails (UI, Beta)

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

## 6. Rode os testes

O roteiro item a item (onde conferir e resultado esperado de cada atividade) está em [TESTES.md](TESTES.md).

```bash
databricks bundle run testes -t ipiranga --profile <profile>
```

> **Não rode `bundle deploy` com o job `testes` em execução.** O teste de roteamento altera a config de
> `piloto_roteamento` e o deploy reverte essa config para o YAML no meio do teste.

Cada verificação grava `PASSOU`, `FALHOU` ou `NAO_VALIDADO` em `<catalog>.ai_gateway_piloto.tb_resultados_testes`.
`NAO_VALIDADO` indica pré-requisito ausente ou dado ainda não entregue, com o motivo na coluna `evidencia`.

## 7. Crie o budget e rode o teste de budget

O teste bloqueia o SP da aplicação até o fim do mês (ou até subir o limite). Rode **depois** do job `testes`.

```bash
scripts/01_budget.sh <profile-conta> <workspace_id> <email> 3
databricks bundle run teste_budget -t ipiranga --profile <profile> --params budget_externo=true
```

Esperado: `403 Budget "piloto-ai-gateway-<workspace_id>" ... has reached its limit` para o SP e `200` para o usuário do job.

## 8. Consolide as evidências

As tabelas de sistema chegam com atraso (uso: até 1 h; billing de tokens: algumas horas). Rode depois de 1 a 2 h
(o job também roda sozinho a cada 6 h):

```bash
databricks bundle run evidencias -t ipiranga --profile <profile>
```

Resultado em `<catalog>.ai_gateway_piloto.tb_matriz_evidencias` e na página **Evidências do piloto** do dashboard
**[piloto-ai-gateway] Observabilidade e governança**.

## 9. Gere a matriz em PDF com os resultados do ambiente

```bash
python3 -m venv ~/.venvs/md2pdf && ~/.venvs/md2pdf/bin/pip install weasyprint markdown pygments
python3 -I tools/build_matriz.py <catalog>.ai_gateway_piloto <warehouse_id> <profile> ipiranga
```

O script lê `tb_resultados_testes` e o `bundle summary` do target (coluna **Links** e roteiro de validação) e grava `docs/Matriz_Requisitos_Piloto_AI_Gateway.md` e `.pdf`
(requer o conversor `markdown_to_pdf.py`; ajuste `CONVERSOR` e `PY_PDF` no início do script, se necessário).

## Remoção

```bash
databricks bundle destroy -t ipiranga --profile <profile>
databricks account budgets delete <budget_id> --profile <profile-conta>
```

O `destroy` remove o endpoint Vector Search; o índice `idx_base_conhecimento` sai junto com o endpoint.
Remova também o SP `sp-piloto-ai-gateway-app` e o secret scope `ai-gateway-piloto`, se não forem mais usados.
