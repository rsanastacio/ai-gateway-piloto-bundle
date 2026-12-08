# %% [markdown]
# # 00 · Setup do piloto AI Gateway
#
# Configura o que a bundle não declara como recurso:
#
# | Etapa | Atividades do plano |
# |---|---|
# | Tabela de resultados dos testes | 23 (matriz de evidências) |
# | Tags de FinOps e de escopo do budget nas model services | 08, 09, 10 |
# | Funções de guardrail customizado (política corporativa) | 14 |
# | Estado das service policies (guardrails nativos) | 13 |
# | Providers externos com chave no secret scope | 02, gestão de credenciais |
# | Destino de notificação (Teams/webhook) | 12 |
# | Budget com bloqueio (conta) | 10 |
# | Views de uso, custo e interações | 05, 08, 22, Unified Trace Table |

# %% COMUM

# %% [markdown]
# ## 1. Tabela de resultados dos testes

# %%
spark.sql(f"""
CREATE TABLE IF NOT EXISTS {tabela_resultados(CAT, SCH)} (
  executado_em TIMESTAMP, atividade STRING, teste STRING, resultado STRING, evidencia STRING)
COMMENT 'Evidências dos testes do piloto AI Gateway (um registro por verificação).'
""")
print("ok:", tabela_resultados(CAT, SCH))

# %% [markdown]
# ## 1b. USE CATALOG para consumidores e para o SP da aplicação
#
# O UC exige `USE CATALOG` + `USE SCHEMA` + `EXECUTE` para chamar a model service. A bundle não gerencia o catálogo
# (pode ser compartilhado), então o grant de catálogo fica aqui. Sem ele, o gateway devolve
# `403 User does not have permission to use model service`.

# %%
for principal in filter(None, [P["grupo_consumidores"], P["sp_app_application_id"]]):
    spark.sql(f"GRANT USE CATALOG ON CATALOG `{CAT}` TO `{principal}`")
    print("USE CATALOG ->", principal)

# %% [markdown]
# ## 2. Tags de FinOps e de escopo do budget
#
# As tags ficam no securable (model service) e aparecem em `system.ai_gateway.usage.service_tags`.
# A aplicação pode somar tags por requisição no header `Databricks-Ai-Gateway-Request-Tags` (coluna `request_tags`).

# %%
AMB = P["ambiente"] or "dev"
BASE = {"projeto": "piloto-ai-gateway", "ambiente": AMB, P["budget_tag_key"]: P["budget_tag_value"]}
TAGS = {
    "atendimento": {"aplicacao": "app-atendimento", "area_negocio": "comercial", "centro_custo": "CC-1001"},
    "backoffice": {"aplicacao": "app-backoffice", "area_negocio": "financeiro", "centro_custo": "CC-2002"},
    "failover": {"aplicacao": "teste-fallback", "area_negocio": "ti", "centro_custo": "CC-9001"},
    "roteamento": {"aplicacao": "teste-roteamento", "area_negocio": "ti", "centro_custo": "CC-9001"},
    "nao_homologado": {"aplicacao": "modelo-nao-homologado", "area_negocio": "ti", "centro_custo": "CC-9001"},
}
TAG_PATH = "/api/2.1/unity-catalog/entity-tag-assignments"

def aplicar_tag(nome, chave, valor):
    ok, res = api_seguro(w, "POST", TAG_PATH, {"entity_name": nome, "entity_type": "model-services",
                                                 "tag_key": chave, "tag_value": valor})
    if ok:
        return "criada"
    if "already exists" not in str(res):
        raise RuntimeError(f"Falha ao aplicar tag {chave} em {nome}: {res}")
    api(w, "PATCH", f"{TAG_PATH}/model-services/{nome}/tags/{chave}", {"tag_value": valor}, {"update_mask": "tag_value"})
    return "atualizada"

for svc, tags in TAGS.items():
    if svc == "failover" and not EXT_SIM:
        continue  # service só existe com provider_externo_simulado=true
    for k, v in {**BASE, **tags}.items():
        print(f"{SVC[svc]:<70} {k}={v} ({aplicar_tag(SVC[svc], k, v)})")

# %%
lidas = api(w, "GET", f"{TAG_PATH}/model-services/{SVC['atendimento']}/tags")
chaves = {t["tag_key"]: t.get("tag_value") for t in lidas.get("tag_assignments", [])}
print(chaves)
assert chaves.get(P["budget_tag_key"]) == P["budget_tag_value"], "Tag de escopo do budget não ficou na service"
reg("09", "Tags de aplicação, área, centro de custo, ambiente e budget nas model services", "PASSOU",
    f"{len(TAGS) - (0 if EXT_SIM else 1)} services tagueadas. Exemplo piloto_atendimento: {chaves}")

# %% [markdown]
# ## 3. Guardrails customizados (política corporativa)
#
# Funções SQL no formato de service policy: recebem o evento (`VARIANT`) e devolvem `ALLOW`/`DENY` com motivo.
# A regra lê o evento inteiro (`to_json(event)`), então não depende do caminho exato da mensagem no evento.
# docs: https://docs.databricks.com/aws/en/data-governance/unity-catalog/service-policies/create-service-policy

# %%
spark.sql(f"""
CREATE OR REPLACE FUNCTION {FQ}.fn_guardrail_dados_pessoais_br(event VARIANT)
RETURNS VARIANT
LANGUAGE SQL
COMMENT 'Política LGPD: nega requisição com CPF ou CNPJ (o detector nativo não cobre documentos brasileiros).'
RETURN CASE
  WHEN event:type::string = 'request'
   AND (regexp_like(to_json(event), '[0-9]{{3}}\\\\.?[0-9]{{3}}\\\\.?[0-9]{{3}}-?[0-9]{{2}}')
     OR regexp_like(to_json(event), '[0-9]{{2}}\\\\.?[0-9]{{3}}\\\\.?[0-9]{{3}}/?[0-9]{{4}}-?[0-9]{{2}}'))
  THEN to_variant_object(named_struct('result', 'DENY', 'reason',
       'Política de IA: a mensagem contém CPF ou CNPJ. Remova dados pessoais antes de enviar ao modelo.'))
  ELSE to_variant_object(named_struct('result', 'ALLOW', 'reason', ''))
END
""")
spark.sql(f"""
CREATE OR REPLACE FUNCTION {FQ}.fn_guardrail_classificacao_informacao(event VARIANT)
RETURNS VARIANT
LANGUAGE SQL
COMMENT 'Política de classificação da informação: nega conteúdo marcado como CONFIDENCIAL ou RESTRITO.'
RETURN CASE
  WHEN regexp_like(upper(to_json(event)), 'CONFIDENCIAL|USO RESTRITO|INFORMA[CÇ][AÃ]O RESTRITA')
  THEN to_variant_object(named_struct('result', 'DENY', 'reason',
       'Política de IA: conteúdo classificado como confidencial/restrito não pode ser enviado a modelos.'))
  ELSE to_variant_object(named_struct('result', 'ALLOW', 'reason', ''))
END
""")

# %%
CASOS = [
    ("fn_guardrail_dados_pessoais_br", '{"type":"request","context":{"message":"Cliente CPF 123.456.789-09 quer segunda via"}}', "DENY"),
    ("fn_guardrail_dados_pessoais_br", '{"type":"request","context":{"message":"Fornecedor CNPJ 12.345.678/0001-95"}}', "DENY"),
    ("fn_guardrail_dados_pessoais_br", '{"type":"request","context":{"message":"Qual o horário do posto?"}}', "ALLOW"),
    ("fn_guardrail_classificacao_informacao", '{"type":"request","context":{"message":"Resuma o relatório CONFIDENCIAL de margens"}}', "DENY"),
    ("fn_guardrail_classificacao_informacao", '{"type":"response","context":{"message":"Documento de uso restrito"}}', "DENY"),
    ("fn_guardrail_classificacao_informacao", '{"type":"request","context":{"message":"Resuma o comunicado público"}}', "ALLOW"),
]
falhas = []
for fn, ev, esperado in CASOS:
    r = spark.sql(f"SELECT {FQ}.{fn}(parse_json(:ev)):result::string AS r", args={"ev": ev}).first()["r"]
    print(f"{fn:<40} {esperado:>5} -> {r}")
    if r != esperado:
        falhas.append((fn, ev, r))
assert not falhas, f"Funções de guardrail com resultado inesperado: {falhas}"
reg("14", "Guardrails customizados (LGPD CPF/CNPJ e classificação da informação) avaliados por SQL", "PASSOU",
    f"{len(CASOS)} casos sintéticos com o resultado esperado. Funções: {FQ}.fn_guardrail_dados_pessoais_br, {FQ}.fn_guardrail_classificacao_informacao")

# %% [markdown]
# ## 4. Service policies (guardrails nativos e anexo das funções)
#
# No Beta, o anexo de policy à model service é feito na UI (**Unity Gateway** → service → **Policies** → **New policy**).
# Esta célula só registra se o recurso está habilitado no workspace. Pré-requisito: preview
# **Unity Gateway Service Policies** (e **Enhanced Unity AI Gateway** na conta).

# %%
ok, res = api_seguro(w, "POST", "/api/2.1/unity-catalog/policies", {
    "name": "piloto_probe_service_policy", "policy_type": "POLICY_TYPE_SERVICE",
    "on_securable_type": "MODEL_SERVICE", "on_securable_fullname": SVC["roteamento"],
    "for_securable_type": "MODEL_SERVICE", "to_principals": ["account users"]})
habilitado = "currently disabled" not in str(res)
anexadas = api(w, "GET", f"/api/2.1/unity-catalog/policies/MODEL_SERVICE/{SVC['atendimento']}")
print("Service policies habilitadas:", habilitado, "| resposta:", str(res)[:300])
print("Policies em piloto_atendimento:", json.dumps(anexadas)[:1000])
if habilitado:
    reg("13", "Service policies habilitadas no workspace", "PASSOU", f"Probe: {str(res)[:500]}")
else:
    reg("13", "Service policies habilitadas no workspace", "NAO_VALIDADO",
        f"Preview desligado. Resposta literal: {res}. Ligar 'Unity Gateway Service Policies' em Previews e anexar na UI: "
        f"block_jailbreak (entrada), detect_sensitive_data (entrada/saída), block_unsafe_content (entrada/saída), "
        f"{FQ}.fn_guardrail_dados_pessoais_br e {FQ}.fn_guardrail_classificacao_informacao em {SVC['atendimento']}.")

# %% [markdown]
# ## 5. Providers externos com chave no secret scope (opcional)
#
# A chave fica no secret scope (só admins leem) e vai para o provider service. Desenvolvedores recebem só
# `EXECUTE` na model service: nunca veem a chave. Roda apenas se os parâmetros do provider estiverem preenchidos.

# %%
def garantir_provider(nome, config):
    full = f"{FQ}.{nome}"
    ok, _ = api_seguro(w, "GET", f"/api/2.1/unity-catalog/model-provider-services/{full}")
    if ok:
        api(w, "PATCH", f"/api/2.1/unity-catalog/model-provider-services/{full}", {"config": config}, {"update_mask": "config"})
        return full, "atualizado"
    api(w, "POST", "/api/2.1/unity-catalog/model-provider-services", {"config": config},
        {"parent": f"schemas/{FQ}", "model_provider_service_id": nome})
    return full, "criado"

def garantir_model_service(nome, provider_full, alvo, api_type):
    full = f"{FQ}.{nome}"
    config = {"routing": {"destinations": [{
        "name": "principal", "destination_type": "DESTINATION_TYPE_EXTERNAL_FOUNDATION_MODEL",
        "external_model_config": {"model_provider_service": f"model-provider-services/{provider_full}",
                                  "target": {"model": alvo, "native_api_types": [api_type]}},
        "traffic_percentage": 100}]},
        "inference_table": {"parent": f"schemas/{FQ}", "table_name_prefix": nome}}
    ok, _ = api_seguro(w, "GET", f"/api/2.1/unity-catalog/model-services/{full}")
    if not ok:
        api(w, "POST", "/api/2.1/unity-catalog/model-services", {"config": config},
            {"parent": f"schemas/{FQ}", "model_service_id": nome})
    for principal in filter(None, [P["grupo_consumidores"], P["sp_app_application_id"]]):
        api(w, "PATCH", f"/api/2.1/unity-catalog/permissions/model_service/{full}",
            {"changes": [{"principal": principal, "add": ["EXECUTE"]}]})
    for k, v in {**BASE, "aplicacao": nome, "area_negocio": "ti", "centro_custo": "CC-9001"}.items():
        aplicar_tag(full, k, v)
    return full

externos = []
if P["azure_openai_base_url"]:
    chave = dbutils.secrets.get(P["secret_scope"], "azure_openai_api_key")
    prov, acao = garantir_provider("piloto_prov_azure_openai", {
        "provider_type": "EXTERNAL_MODEL_PROVIDER_TYPE_AZURE_OPENAI",
        "targets": [{"model": P["azure_openai_deployment"], "native_api_types": ["openai/v1/chat/completions"]}],
        "azure_openai": {"direct": {"base_url": P["azure_openai_base_url"], "api_key": {"plaintext": chave}}}})
    del chave
    externos.append(garantir_model_service("piloto_azure_openai", prov, P["azure_openai_deployment"], "openai/v1/chat/completions"))
    print("Azure OpenAI:", prov, acao)
if P["anthropic_habilitado"].lower() == "true":
    chave = dbutils.secrets.get(P["secret_scope"], "anthropic_api_key")
    prov, acao = garantir_provider("piloto_prov_anthropic", {
        "provider_type": "EXTERNAL_MODEL_PROVIDER_TYPE_ANTHROPIC",
        "targets": [{"model": "claude-sonnet-4-6", "native_api_types": ["anthropic/v1/messages"]}],
        "anthropic": {"direct": {"api_key": {"plaintext": chave}}}})
    del chave
    externos.append(garantir_model_service("piloto_anthropic", prov, "claude-sonnet-4-6", "anthropic/v1/messages"))
    print("Anthropic:", prov, acao)
if externos:
    reg("02", "Providers externos com chave no secret scope", "PASSOU", f"Model services: {externos}")
else:
    reg("02", "Providers externos com chave no secret scope", "NAO_VALIDADO",
        "Nenhum provider externo configurado (azure_openai_base_url vazio e anthropic_habilitado != true).")

# %% [markdown]
# ## 6. Destino de notificação (Teams / webhook)
#
# Cria (ou reaproveita) o destino e imprime o ID para a variável `alert_subscriptions` da bundle.

# %%
if P["webhook_url"]:
    from databricks.sdk.service.settings import Config, GenericWebhookConfig, MicrosoftTeamsConfig
    nome = "piloto-ai-gateway-alertas"
    teams = "webhook.office.com" in P["webhook_url"] or "logic.azure.com" in P["webhook_url"] or "powerplatform" in P["webhook_url"]
    existente = [d for d in w.notification_destinations.list() if d.display_name == nome]
    if existente:
        dest_id = existente[0].id
    else:
        cfg = Config(microsoft_teams=MicrosoftTeamsConfig(url=P["webhook_url"])) if teams else Config(generic_webhook=GenericWebhookConfig(url=P["webhook_url"]))
        dest_id = w.notification_destinations.create(display_name=nome, config=cfg).id
    print(f"Destino: {dest_id} ({'Teams' if teams else 'webhook'}). Adicione em alert_subscriptions: - destination_id: {dest_id}")
    reg("12", "Destino de notificação Teams/webhook", "PASSOU", f"destination_id={dest_id} tipo={'teams' if teams else 'webhook'}")
else:
    reg("12", "Destino de notificação Teams/webhook", "NAO_VALIDADO", "webhook_url vazio: alertas notificam só por e-mail.")

# %% [markdown]
# ## 7. Budget com bloqueio (recurso de conta)
#
# Precisa de um SP **account admin** com secret em `account_sp_client_id` / `account_sp_client_secret` no scope,
# ou rode `scripts/01_budget.sh` com um profile de conta. Escopo: este workspace + tag de budget das services.

# %%
from databricks.sdk import AccountClient
budget_id = None
if not P["account_id"]:
    # Budget criado fora do setup (scripts/01_budget.sh): vale a evidência do teste de bloqueio, se existir.
    prova = spark.sql(f"""SELECT evidencia FROM {tabela_resultados(CAT, SCH)} WHERE atividade = '10'
                          AND teste = 'Bloqueio ao atingir o budget' AND resultado = 'PASSOU' ORDER BY executado_em DESC LIMIT 1""").collect()
    if prova:
        reg("10", "Budget com bloqueio criado", "PASSOU", f"Criado por scripts/01_budget.sh; bloqueio comprovado: {prova[0].evidencia[:600]}")
    else:
        reg("10", "Budget com bloqueio criado", "NAO_VALIDADO", "account_id vazio: budget não criado pelo setup (use scripts/01_budget.sh).")
else:
    host_conta = "https://accounts.azuredatabricks.net" if "azuredatabricks" in w.config.host else "https://accounts.cloud.databricks.com"
    a = AccountClient(host=host_conta, account_id=P["account_id"],
                      client_id=dbutils.secrets.get(P["secret_scope"], "account_sp_client_id"),
                      client_secret=dbutils.secrets.get(P["secret_scope"], "account_sp_client_secret"),
                      auth_type="oauth-m2m")
    ws_id = str(w.get_workspace_id())
    nome_budget = f"piloto-ai-gateway-{ws_id}"  # mesmo nome de scripts/01_budget.sh
    path = f"/api/2.1/accounts/{P['account_id']}/budgets"
    atuais = [b for b in a.api_client.do("GET", path).get("budgets", []) if b["display_name"] == nome_budget]
    corpo = {"display_name": nome_budget, "resource_type": "BUDGET_RESOURCE_TYPE_UNITY_AI_GATEWAY",
             "filter": {"workspace_id": {"operator": "IN", "values": [ws_id]},
                        "tags": [{"key": P["budget_tag_key"], "value": {"operator": "IN", "values": [P["budget_tag_value"]]}}]},
             "alert_configurations": [{
                 "scope_type": "ALERT_CONFIGURATION_SCOPE_TYPE_PER_USER", "time_period": "MONTH",
                 "trigger_type": "CUMULATIVE_SPENDING_EXCEEDED", "quantity_type": "LIST_PRICE_DOLLARS_USD",
                 "quantity_threshold": str(P["budget_limite_usd"] or "1"),
                 # A API rejeita target em BLOCK_USAGE.
                 "action_configurations": [{"action_type": "BLOCK_USAGE"}, {"action_type": "EMAIL_NOTIFICATION", "target": EU}]}]}
    if atuais:
        budget_id = atuais[0]["budget_configuration_id"]
        print("Budget já existe (filtro é imutável; recrie para mudar o escopo):", budget_id)
    else:
        budget_id = a.api_client.do("POST", path, body={"budget": corpo})["budget"]["budget_configuration_id"]
        print("Budget criado:", budget_id)
    reg("10", "Budget com bloqueio criado", "PASSOU",
        f"{nome_budget} ({budget_id}): US$ {P['budget_limite_usd']}/usuário/mês, BLOCK_USAGE, tag {P['budget_tag_key']}={P['budget_tag_value']}")

# %% [markdown]
# ## 7b. Base de conhecimento e índice Vector Search (RAG da atividade 06)
#
# Tabela Delta com Change Data Feed → índice *delta sync* com embeddings gerenciados (`vs_embedding_model`) no
# endpoint da bundle (`vs_endpoint`). O índice é recriado só se não existir; a base é regravada e o índice sincronizado.
# Com `vector_search_habilitado=false`, só a base e `tb_pedidos` são criadas (sem endpoint nem índice).
# docs: https://docs.databricks.com/aws/en/vector-search/create-vector-search

# %%
from databricks.sdk.service.vectorsearch import (DeltaSyncVectorIndexSpecRequest, EmbeddingSourceColumn,
                                                 PipelineType, VectorIndexType)
TAB_KB, IDX_KB = f"{FQ}.tb_base_conhecimento", f"{FQ}.idx_base_conhecimento"
DOCS = [
    ("faq-01", "Programa de fidelidade", "O cartão de fidelidade acumula 1 ponto a cada R$ 1 em combustível. Os pontos expiram em 12 meses."),
    ("faq-02", "Troca de óleo grátis", "A troca de óleo grátis vale para clientes com 500 pontos ou mais, uma vez por semestre, em postos participantes."),
    ("faq-03", "Horário do chat", "O atendimento por chat funciona das 7h às 22h, todos os dias. Fora desse horário, use o e-mail de atendimento."),
    ("faq-04", "Nota fiscal", "A nota fiscal fica disponível no aplicativo em até 24 horas após o abastecimento."),
    ("faq-05", "Formas de pagamento", "Os postos aceitam cartão de crédito, débito, Pix e pagamento pelo aplicativo. Não aceitam cheque."),
    ("faq-06", "Reembolso", "Pedidos de reembolso por cobrança indevida são analisados em até 5 dias úteis e pagos na mesma forma de pagamento."),
    ("faq-07", "Loja de conveniência", "As lojas de conveniência funcionam 24 horas nos postos de rodovia e das 6h à meia-noite nos postos urbanos."),
    ("faq-08", "Calibragem de pneus", "A calibragem de pneus é gratuita em todos os postos, inclusive para motos."),
    ("faq-09", "Aditivada", "A gasolina aditivada contém detergentes que ajudam a manter o sistema de injeção limpo; o consumo é igual ao da comum."),
    ("faq-10", "Cadastro no app", "O cadastro no aplicativo exige CPF, e-mail e telefone. A validação do telefone é feita por SMS."),
]
spark.createDataFrame(DOCS, "id string, titulo string, conteudo string").write.mode("overwrite") \
    .option("overwriteSchema", "true").saveAsTable(TAB_KB)
spark.sql(f"ALTER TABLE {TAB_KB} SET TBLPROPERTIES (delta.enableChangeDataFeed = true)")

# Pedidos fictícios: o agente do notebook 03 consulta por SQL via MCP (system.ai.dbsql) pelo gateway.
PEDIDOS = [("98765", "em rota de entrega", "amanhã até 18h", "app"), ("12345", "entregue", "entregue em 02/12", "site"),
           ("55501", "aguardando pagamento", "após confirmação do Pix", "app"), ("77002", "em separação", "em 2 dias úteis", "loja")]
spark.createDataFrame(PEDIDOS, "numero_pedido string, status string, previsao_entrega string, canal string") \
    .write.mode("overwrite").option("overwriteSchema", "true").saveAsTable(f"{FQ}.tb_pedidos")

if not VS_ON:
    reg("06", "Índice Vector Search da base de conhecimento pronto e consultável", "NAO_VALIDADO",
        "vector_search_habilitado=false: endpoint e índice não criados; RAG e agente usam busca por palavra-chave em tb_base_conhecimento.")
else:
    # O deploy cria o endpoint de forma assíncrona: espera ONLINE antes de criar o índice.
    t_ep = time.time()
    while True:
        ep = w.vector_search_endpoints.get_endpoint(P["vs_endpoint"])
        estado = ep.endpoint_status.state.value if ep.endpoint_status and ep.endpoint_status.state else None
        if estado == "ONLINE":
            break
        assert time.time() - t_ep < 1800 and estado != "OFFLINE", f"Endpoint {P['vs_endpoint']} não ficou ONLINE: {ep.endpoint_status}"
        time.sleep(30)
    print("endpoint:", ep.name, ep.endpoint_type, ep.endpoint_status.state if ep.endpoint_status else None)
    ok, _ = api_seguro(w, "GET", f"/api/2.0/vector-search/indexes/{IDX_KB}")
    if not ok:
        w.vector_search_indexes.create_index(
            name=IDX_KB, endpoint_name=P["vs_endpoint"], primary_key="id", index_type=VectorIndexType.DELTA_SYNC,
            delta_sync_index_spec=DeltaSyncVectorIndexSpecRequest(
                source_table=TAB_KB, pipeline_type=PipelineType.TRIGGERED, columns_to_sync=["id", "titulo", "conteudo"],
                embedding_source_columns=[EmbeddingSourceColumn(name="conteudo", embedding_model_endpoint_name=P["vs_embedding_model"])]))
        print("índice criado:", IDX_KB)

    def indice_pronto():
        st = w.vector_search_indexes.get_index(IDX_KB).status
        return bool(st and st.ready), st

    t0 = time.time()
    pronto, st = indice_pronto()
    while not pronto and time.time() - t0 < 1800:
        time.sleep(30)
        pronto, st = indice_pronto()
    assert pronto, f"Índice não ficou pronto em 30 min: {st}"
    try:
        w.vector_search_indexes.sync_index(IDX_KB)  # TRIGGERED: puxa a versão atual da base
    except Exception as e:  # noqa: BLE001 - sync já em andamento é aceitável; outro erro re-sobe
        if "already" not in str(e).lower() and "in progress" not in str(e).lower():
            raise
    time.sleep(30)
    while True:
        pronto, st = indice_pronto()
        linhas = st.indexed_row_count if st else 0
        if pronto and linhas == len(DOCS):
            break
        assert time.time() - t0 < 2400, f"Sync não indexou os {len(DOCS)} documentos: {st}"
        time.sleep(20)
    r = w.vector_search_indexes.query_index(index_name=IDX_KB, columns=["id", "titulo", "conteudo"],
                                             query_text="quantos pontos para trocar o óleo de graça?", num_results=2)
    top = [(x[0], round(x[-1], 3)) for x in r.result.data_array]
    print("índice pronto:", IDX_KB, "| linhas:", linhas, "| teste:", top)
    assert top and top[0][0] == "faq-02", f"Consulta de controle não trouxe faq-02 primeiro: {top}"
    reg("06", "Índice Vector Search da base de conhecimento pronto e consultável", "PASSOU",
        f"{IDX_KB} no endpoint {P['vs_endpoint']} ({ep.endpoint_type}), embeddings {P['vs_embedding_model']}, {linhas} docs; consulta de controle: {top}")

# %% [markdown]
# ## 8. Views de evidência (uso, custo e interações)
#
# * `vw_uso_piloto`: uma linha por requisição às services do piloto (`system.ai_gateway.usage`), com tags e fallback.
# * `vw_custo_piloto`: custo real faturado (`system.billing.usage` × `list_prices`) rateado por tokens entre
#   usuário, aplicação, área e centro de custo na mesma hora e service.
# * `vw_interacoes_piloto`: usuário, prompt, resposta, modelo, tokens, latência e ferramentas (inference table + usage).

# %%
spark.sql(f"""
CREATE OR REPLACE VIEW {FQ}.vw_uso_piloto
COMMENT 'Requisições às model services do piloto (system.ai_gateway.usage) com tags de FinOps.'
AS SELECT
  u.event_time, u.request_id, u.invocation_id, u.requester, u.requester_type,
  u.service_name, u.service_type, u.destination_name, u.destination_model, u.destination_type, u.api_type,
  u.status_code, u.latency_ms, u.time_to_first_byte_ms,
  u.input_tokens, u.output_tokens, u.total_tokens,
  coalesce(u.request_tags['aplicacao'], u.service_tags['aplicacao']) AS aplicacao,
  coalesce(u.request_tags['area_negocio'], u.service_tags['area_negocio']) AS area_negocio,
  coalesce(u.request_tags['centro_custo'], u.service_tags['centro_custo']) AS centro_custo,
  coalesce(u.request_tags['ambiente'], u.service_tags['ambiente']) AS ambiente,
  u.request_tags, u.service_tags,
  size(u.routing_information.attempts) > 1 AS usou_fallback,
  u.routing_information, u.mcp_metadata, u.session_metadata, u.user_agent
FROM system.ai_gateway.usage u
WHERE u.service_name LIKE '{FQ}.%'
""")

spark.sql(f"""
CREATE OR REPLACE VIEW {FQ}.vw_custo_piloto
COMMENT 'Custo faturado por hora: tokens do modelo (MODEL_SERVING, rateado pela fatia do piloto no endpoint) + taxa do gateway (AI_GATEWAY da service).'
AS WITH precos AS (
  SELECT b.usage_start_time, b.usage_metadata.endpoint_name AS endpoint, b.billing_origin_product AS produto, b.workspace_id,
         b.usage_quantity AS dbus, b.usage_quantity * p.pricing.effective_list.default AS custo_usd
  FROM system.billing.usage b
  JOIN system.billing.list_prices p
    ON p.sku_name = b.sku_name AND p.cloud = b.cloud
   AND b.usage_start_time >= p.price_start_time AND (p.price_end_time IS NULL OR b.usage_start_time < p.price_end_time)
  WHERE b.billing_origin_product IN ('MODEL_SERVING', 'AI_GATEWAY') AND b.usage_date >= current_date() - 60),
fat AS (
  SELECT date_trunc('HOUR', usage_start_time) AS hora, workspace_id, endpoint, produto, sum(dbus) dbus, sum(custo_usd) custo_usd
  FROM precos GROUP BY ALL),
-- Tokens de TODO o workspace por modelo: o endpoint pay-per-token é compartilhado com quem não é do piloto.
tokens_modelo AS (
  SELECT date_trunc('HOUR', event_time) AS hora, workspace_id, concat('databricks-', destination_model) AS endpoint,
         sum(coalesce(total_tokens, 0)) AS tokens_total
  FROM system.ai_gateway.usage
  WHERE event_time >= current_date() - 60 AND destination_type ILIKE '%PAY_PER_TOKEN%' GROUP BY ALL),
uso AS (
  SELECT date_trunc('HOUR', u.event_time) AS hora, u.workspace_id, u.service_name, concat('databricks-', u.destination_model) AS endpoint,
         u.requester, v.aplicacao, v.area_negocio, v.centro_custo, u.destination_model,
         count(*) AS requisicoes, sum(coalesce(u.total_tokens, 0)) AS tokens
  FROM system.ai_gateway.usage u JOIN {FQ}.vw_uso_piloto v ON v.request_id = u.request_id AND v.invocation_id = u.invocation_id
  GROUP BY ALL)
SELECT u.hora, u.service_name, u.requester, u.aplicacao, u.area_negocio, u.centro_custo, u.destination_model, u.requisicoes, u.tokens,
       fm.custo_usd * u.tokens / nullif(tm.tokens_total, 0) AS custo_modelo_usd,
       fg.custo_usd * u.tokens / nullif(sum(u.tokens) OVER (PARTITION BY u.hora, u.service_name), 0) AS custo_gateway_usd,
       coalesce(fm.dbus * u.tokens / nullif(tm.tokens_total, 0), 0)
         + coalesce(fg.dbus * u.tokens / nullif(sum(u.tokens) OVER (PARTITION BY u.hora, u.service_name), 0), 0) AS dbus_rateados,
       CASE WHEN fm.custo_usd IS NULL AND fg.custo_usd IS NULL THEN NULL
            ELSE coalesce(fm.custo_usd * u.tokens / nullif(tm.tokens_total, 0), 0)
               + coalesce(fg.custo_usd * u.tokens / nullif(sum(u.tokens) OVER (PARTITION BY u.hora, u.service_name), 0), 0) END AS custo_usd_rateado,
       fm.custo_usd IS NOT NULL AS custo_modelo_faturado
FROM uso u
LEFT JOIN tokens_modelo tm ON tm.hora = u.hora AND tm.workspace_id = u.workspace_id AND tm.endpoint = u.endpoint
LEFT JOIN fat fm ON fm.hora = u.hora AND fm.workspace_id = u.workspace_id AND fm.endpoint = u.endpoint AND fm.produto = 'MODEL_SERVING'
LEFT JOIN fat fg ON fg.hora = u.hora AND fg.workspace_id = u.workspace_id AND fg.endpoint = u.service_name AND fg.produto = 'AI_GATEWAY'
""")

payloads = [r.tableName for r in spark.sql(f"SHOW TABLES IN {FQ} LIKE '*_payload'").collect()]
uniao = "\nUNION ALL\n".join(
    f"SELECT '{t.removesuffix('_payload')}' AS tabela_origem, event_time, request_id, invocation_id, requester, status_code, "
    f"latency_ms, destination_name, destination_model, request, response, request_tags FROM {FQ}.{t}" for t in payloads)
spark.sql(f"""
CREATE OR REPLACE VIEW {FQ}.vw_interacoes_piloto
COMMENT 'Interações governadas: usuário, prompt, resposta, modelo, tokens, custo, latência e ferramentas (inference tables + usage).'
AS WITH payload AS ({uniao})
SELECT p.event_time, p.requester AS usuario, p.tabela_origem AS service, p.destination_name, p.destination_model,
       p.status_code, p.latency_ms, u.input_tokens, u.output_tokens, u.total_tokens, u.usou_fallback,
       u.aplicacao, u.area_negocio, u.centro_custo,
       get_json_object(p.request, '$.messages[0].content') AS primeira_mensagem,
       coalesce(get_json_object(p.response, '$.choices[0].message.content'), get_json_object(p.response, '$.content[0].text')) AS resposta,
       get_json_object(p.response, '$.choices[0].message.tool_calls') AS ferramentas_acionadas,
       get_json_object(p.response, '$.databricks_service_policy') AS guardrail,
       p.request, p.response, p.request_tags, p.request_id
FROM payload p
LEFT JOIN {FQ}.vw_uso_piloto u ON u.request_id = p.request_id AND u.invocation_id = p.invocation_id
""")
print("Views criadas. Inference tables:", payloads)

# %% [markdown]
# ## 9. Proteção dos logs
#
# Inference tables e views ficam no schema do piloto: só o grupo de governança lê (grant da bundle no schema).
# Desenvolvedores têm `USE SCHEMA` e `EXECUTE` nas services, mas não `SELECT` nas tabelas de payload.

# %%
grants = spark.sql(f"SHOW GRANTS ON SCHEMA {FQ}").collect()
for g in grants:
    print(g.Principal, g.ActionType)
consumidor_le = any(g.Principal == P["grupo_consumidores"] and g.ActionType in ("SELECT", "ALL PRIVILEGES") for g in grants)
assert not consumidor_le, "O grupo de consumidores não deveria ter SELECT no schema de logs"
reg("17", "Logs de interação restritos ao grupo de governança", "PASSOU",
    f"Grants no schema {FQ}: " + "; ".join(f"{g.Principal}:{g.ActionType}" for g in grants))
