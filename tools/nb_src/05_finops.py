# %% [markdown]
# # 05 · FinOps: granularidade de custo, tags e viabilidade financeira (atividades 08, 09 e 22)
#
# * **08** Custo e consumo por provider, modelo, aplicação, usuário e área de negócio.
# * **09** Tags no securable (`service_tags`) e por requisição (`request_tags`, sobrescrevem as da service).
# * **22** Custos do próprio gateway: uso de modelos, armazenamento de logs (inference tables) e avaliações.
#
# O custo real sai de `system.billing.usage` (produto `AI_GATEWAY`) × `system.billing.list_prices`,
# rateado por tokens dentro da hora e da service (`vw_custo_piloto`). O faturamento chega com horas de atraso.

# %% COMUM

# %%
import uuid
TESTE_ID = f"finops-{uuid.uuid4().hex[:8]}"
sp = Gateway(cliente_sp(dbutils, P["secret_scope"], w.config.host))
parar_se_sp_bloqueado(sp, "08", "Consumo (requisições e tokens) por provider, modelo, aplicação, usuário e área")
cenarios = [
    (gw, SVC["atendimento"], {"teste_id": TESTE_ID}),
    (gw, SVC["backoffice"], {"teste_id": TESTE_ID}),
    (sp, SVC["atendimento"], {"teste_id": TESTE_ID}),
    # A request tag sobrescreve o centro de custo da service (rateio de um projeto específico).
    (gw, SVC["atendimento"], {"teste_id": TESTE_ID, "centro_custo": "CC-PROJETO-X", "projeto": "campanha-verao"}),
]
for cliente, svc, tags in cenarios:
    r = cliente.chat(svc, "Resuma em 2 linhas os benefícios de um programa de fidelidade.", max_tokens=120, tags=tags)
    print(svc.split(".")[-1], tags.get("centro_custo", "(tag da service)"), "->", r.resumo())
    assert r.status == 200, r.resumo()
time.sleep(2)

# %% [markdown]
# ## 1. Tags no registro do gateway (atividade 09)

# %%
n = esperar_uso(spark, f"request_tags['teste_id'] = '{TESTE_ID}'", minimo=len(cenarios))
if n >= len(cenarios):
    df = spark.sql(f"""SELECT requester, service_name, aplicacao, area_negocio, centro_custo, ambiente, request_tags, service_tags
                       FROM {FQ}.vw_uso_piloto WHERE request_tags['teste_id'] = '{TESTE_ID}'""")
    display(df)
    linhas = df.collect()
    sobrescrita = [l for l in linhas if l.centro_custo == "CC-PROJETO-X"]
    da_service = [l for l in linhas if l.service_tags and l.service_tags.get("centro_custo")]
    assert sobrescrita, "Request tag de centro de custo não apareceu"
    assert da_service, "Tags da service (service_tags) não apareceram no registro"
    reg("09", "Tags de service e de requisição no registro de uso", "PASSOU",
        f"{len(linhas)} linhas; service_tags ex.: {dict(da_service[0].service_tags)}; sobrescrita por request tag: {len(sobrescrita)}")
else:
    reg("09", "Tags de service e de requisição no registro de uso", "NAO_VALIDADO",
        f"{n}/{len(cenarios)} linhas após 15 min (teste_id={TESTE_ID}). Reconferir no notebook 13.")

# %% [markdown]
# ## 2. Consumo por provider, modelo, aplicação, usuário e área (atividade 08)

# %%
dims = {
    "provider (tipo de destino)": "destination_type",
    "modelo": "destination_model",
    "aplicação": "aplicacao",
    "usuário": "requester",
    "área de negócio": "area_negocio",
    "centro de custo": "centro_custo",
}
for rotulo, col in dims.items():
    print(f"\n### por {rotulo}")
    display(spark.sql(f"""SELECT {col} AS {col}, count(*) requisicoes, sum(input_tokens) tokens_entrada, sum(output_tokens) tokens_saida
                          FROM {FQ}.vw_uso_piloto WHERE event_time >= current_timestamp() - INTERVAL 30 DAYS GROUP BY 1 ORDER BY 2 DESC"""))
granular = spark.sql(f"SELECT count(DISTINCT requester) u, count(DISTINCT aplicacao) a, count(DISTINCT area_negocio) ar FROM {FQ}.vw_uso_piloto").first()
print(granular)
if granular.u >= 2 and granular.a >= 2 and granular.ar >= 2:
    reg("08", "Consumo (requisições e tokens) por provider, modelo, aplicação, usuário e área", "PASSOU",
        f"{granular.u} usuários, {granular.a} aplicações, {granular.ar} áreas em vw_uso_piloto")
else:
    reg("08", "Consumo (requisições e tokens) por provider, modelo, aplicação, usuário e área", "NAO_VALIDADO",
        f"Granularidade ainda insuficiente no registro (usuários={granular.u}, apps={granular.a}, áreas={granular.ar}); aguardar entrega")

# %% [markdown]
# ## 3. Custo faturado e rateado (atividades 08 e 22)

# %%
custo = spark.sql(f"""SELECT aplicacao, area_negocio, centro_custo, requester, destination_model,
                             round(sum(dbus_rateados), 6) dbus, round(sum(custo_usd_rateado), 6) custo_usd
                      FROM {FQ}.vw_custo_piloto WHERE custo_usd_rateado IS NOT NULL GROUP BY ALL ORDER BY custo_usd DESC""")
display(custo)
skus = spark.sql(f"""SELECT b.sku_name, b.usage_unit, round(sum(b.usage_quantity), 4) quantidade
                     FROM system.billing.usage b WHERE b.billing_origin_product = 'AI_GATEWAY'
                       AND b.usage_metadata.endpoint_name LIKE '{FQ}.%' GROUP BY ALL""")
display(skus)
if custo.count():
    reg("08", "Custo faturado rateado por aplicação, área, centro de custo, usuário e modelo", "PASSOU",
        f"{custo.count()} combinações com custo. SKUs: {[r.sku_name for r in skus.collect()]}")
else:
    reg("08", "Custo faturado rateado por aplicação, área, centro de custo, usuário e modelo", "NAO_VALIDADO",
        "Sem linhas de billing AI_GATEWAY para as services do piloto ainda (atraso de horas). Reconferir no notebook 13.")

# %%
tamanho = []
for t in spark.sql(f"SHOW TABLES IN {FQ} LIKE '*_payload'").collect():
    d = spark.sql(f"DESCRIBE DETAIL {FQ}.{t.tableName}").first()
    tamanho.append((t.tableName, d.numFiles, d.sizeInBytes))
display(spark.createDataFrame(tamanho, "tabela string, arquivos long, bytes long"))
# Tabela de conta: filtrar pelo workspace para não expor uso de outros workspaces.
externo = spark.sql(f"SELECT * FROM system.ai_gateway.external_model_spend WHERE workspace_id = '{w.get_workspace_id()}' LIMIT 20")
display(externo)
reg("22", "Componentes de custo do gateway levantados (modelos, logs, avaliações, externos)", "PASSOU",
    f"Storage de logs: {sum(b for *_, b in tamanho)} bytes em {len(tamanho)} inference tables; "
    f"custo de modelos em vw_custo_piloto; externos em system.ai_gateway.external_model_spend ({externo.count()} linhas)")
