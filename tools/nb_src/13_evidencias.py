# %% [markdown]
# # 13 · Evidências consolidadas (atividades 23 e 24, Unified Trace Table)
#
# Roda depois dos testes (o job agenda a cada 6 h). Reconfere o que depende de entrega atrasada
# (`system.ai_gateway.usage`, inference tables, billing, audit) e consolida a matriz em `tb_matriz_evidencias`,
# insumo da matriz comparativa Datadog × Databricks e da recomendação de arquitetura.

# %% COMUM

# %%
R = tabela_resultados(CAT, SCH)
pendentes = spark.sql(f"""
  SELECT atividade, teste, max_by(resultado, executado_em) AS ultimo, max_by(evidencia, executado_em) AS evidencia
  FROM {R} GROUP BY atividade, teste HAVING ultimo = 'NAO_VALIDADO' ORDER BY atividade""")
display(pendentes)

# %% [markdown]
# ## 1. Reconferência do que depende de entrega atrasada

# %%
def reconferir(atividade, teste, sql, minimo=1):
    linhas = spark.sql(sql).collect()
    if len(linhas) >= minimo:
        reg(atividade, teste, "PASSOU", f"(reconferido) {str([l.asDict() for l in linhas[:5]])[:1500]}")
    else:
        print(f"ainda sem dados: {atividade} | {teste}")

reconferir("05", "Usuário, prompt, resposta, modelo, tokens, latência e ferramenta no registro governado", f"""
  SELECT usuario, destination_model, total_tokens, latency_ms, left(primeira_mensagem, 80) prompt, ferramentas_acionadas
  FROM {FQ}.vw_interacoes_piloto WHERE request_tags['teste_id'] LIKE 'rastreio-%' AND usuario IS NOT NULL
    AND total_tokens IS NOT NULL AND ferramentas_acionadas IS NOT NULL LIMIT 5""")
reconferir("05", "Custo por interação (billing rateado)", f"""
  SELECT hora, requester, aplicacao, round(custo_usd_rateado, 6) custo FROM {FQ}.vw_custo_piloto
  WHERE custo_usd_rateado IS NOT NULL LIMIT 5""")
reconferir("08", "Custo faturado rateado por aplicação, área, centro de custo, usuário e modelo", f"""
  SELECT aplicacao, area_negocio, centro_custo, requester, round(sum(custo_usd_rateado), 6) custo
  FROM {FQ}.vw_custo_piloto WHERE custo_usd_rateado IS NOT NULL GROUP BY ALL""", minimo=2)
reconferir("08", "Consumo (requisições e tokens) por provider, modelo, aplicação, usuário e área", f"""
  SELECT count(DISTINCT requester) usuarios, count(DISTINCT aplicacao) aplicacoes, count(DISTINCT area_negocio) areas,
         count(DISTINCT destination_model) modelos, count(DISTINCT destination_type) tipos_provider
  FROM {FQ}.vw_uso_piloto HAVING usuarios >= 2 AND aplicacoes >= 2 AND areas >= 2""")
reconferir("10", "Budget com bloqueio criado", f"""
  SELECT executado_em, evidencia FROM {R}
  WHERE atividade = '10' AND teste = 'Bloqueio ao atingir o budget' AND resultado = 'PASSOU' LIMIT 1""")
reconferir("09", "Tags de service e de requisição no registro de uso", f"""
  SELECT requester, aplicacao, centro_custo, service_tags FROM {FQ}.vw_uso_piloto
  WHERE request_tags['teste_id'] LIKE 'finops-%' AND centro_custo = 'CC-PROJETO-X' LIMIT 5""")
reconferir("06", "Chamadas do trace registradas no gateway (mesmo teste_id)", f"""
  SELECT request_tags['teste_id'] t, count(*) n FROM {FQ}.vw_uso_piloto WHERE request_tags['teste_id'] LIKE 'rag-%' GROUP BY 1""")
reconferir("19", "Fallback registrado no gateway (tentativa no primário → fallback)", f"""
  SELECT event_time, destination_name, transform(routing_information.attempts, a -> concat(a.destination, ':', cast(a.status_code AS string))) tentativas
  FROM {FQ}.vw_uso_piloto WHERE service_name = '{SVC['failover']}' AND usou_fallback LIMIT 5""")
reconferir("19", "Destino efetivo mudou entre as fases de roteamento", f"""
  SELECT request_tags['fase'] fase, destination_name, count(*) n FROM {FQ}.vw_uso_piloto
  WHERE service_name = '{SVC['roteamento']}' AND request_tags['fase'] IN ('A_original', 'B_trocado') GROUP BY ALL""", minimo=2)
reconferir("17", "Auditoria de grants e acessos às model services", f"""
  SELECT event_time, user_identity.email u, action_name FROM system.access.audit
  WHERE event_date >= current_date() - 7 AND service_name = 'unityCatalog' AND to_json(request_params) LIKE '%{SVC['atendimento']}%' LIMIT 5""")
# Chamadas MCP não carregam request tags: filtra pela service e pela ferramenta chamada no notebook 12.
reconferir("MCP", "Chamadas MCP registradas (usuário, ferramenta, método, status)", f"""
  SELECT event_time, requester, service_name, mcp_metadata.tool_name t, mcp_metadata.json_rpc_method m, status_code
  FROM system.ai_gateway.usage
  WHERE service_type = 'MCP_SERVICE' AND service_name = 'system.ai.dbsql' AND requester = '{EU}'
    AND mcp_metadata.tool_name = 'execute_sql' AND event_time >= current_timestamp() - INTERVAL 7 DAYS LIMIT 5""")

# %% [markdown]
# ## 1b. Alertas SQL (atividades 11 e 12)
#
# Os alertas avaliam a cada 15 min. O alerta *Teste de disparo* fica TRIGGERED sempre que há uso no dia e notifica as
# assinaturas (`alert_subscriptions`): é a prova do caminho de notificação.

# %%
alertas = [a for a in api(w, "GET", "/api/2.0/alerts", query={"page_size": 100}).get("alerts", [])
           if "piloto-ai-gateway" in a.get("display_name", "")]
estados = {a["display_name"].split("] ")[-1]: (a.get("evaluation") or {}).get("state") for a in alertas}
for k, v in estados.items():
    print(f"{v:<10} {k}")
avaliados = [k for k, v in estados.items() if v in ("OK", "TRIGGERED")]
if len(avaliados) == len(estados) and estados:
    reg("11", "Alertas de consumo, custo, erros, latência, indisponibilidade e 429 avaliando", "PASSOU", json.dumps(estados, ensure_ascii=False))
else:
    reg("11", "Alertas de consumo, custo, erros, latência, indisponibilidade e 429 avaliando", "NAO_VALIDADO",
        f"Alertas ainda sem avaliação: {estados}")
disparo = [a for a in alertas if "Teste de disparo" in a["display_name"]]
assin = disparo[0]["evaluation"]["notification"].get("subscriptions", []) if disparo else []
if disparo and (disparo[0].get("evaluation") or {}).get("state") == "TRIGGERED":
    reg("12", "Notificação de alerta disparada para as assinaturas", "PASSOU",
        f"Teste de disparo TRIGGERED; assinaturas={assin}")
else:
    reg("12", "Notificação de alerta disparada para as assinaturas", "NAO_VALIDADO", f"Teste de disparo ainda não disparou: {estados}")

# %% [markdown]
# ## 2. Unified Trace Table (se configurada pelo metastore admin)
#
# Configuração na UI: **Unity Gateway** → **Observability** → **Traces** → **Configure tracing** (Beta,
# Enhanced Unity Gateway). Sem o parâmetro `trace_table`, a centralização é coberta por `vw_interacoes_piloto`.

# %%
if P["trace_table"]:
    tt = spark.sql(f"""SELECT service_name, count(*) spans, count(DISTINCT trace_id) traces
                       FROM {P['trace_table']} WHERE time >= current_timestamp() - INTERVAL 7 DAYS AND service_name LIKE '{FQ}.%' GROUP BY 1""")
    display(tt)
    reg("UTT", "Unified Trace Table com spans das services do piloto", "PASSOU" if tt.count() else "NAO_VALIDADO",
        str([r.asDict() for r in tt.collect()])[:1000] or "tabela sem spans do piloto")
else:
    n = spark.sql(f"SELECT count(*) n FROM {FQ}.vw_interacoes_piloto").first().n
    reg("UTT", "Interações centralizadas em tabela governada (inference tables + usage)", "PASSOU" if n else "NAO_VALIDADO",
        f"{n} interações em {FQ}.vw_interacoes_piloto. Unified Trace Table nativa não configurada (parâmetro trace_table vazio).")

# %% [markdown]
# ## 3. Matriz consolidada

# %%
spark.sql(f"""
CREATE OR REPLACE TABLE {FQ}.tb_matriz_evidencias
COMMENT 'Último resultado conclusivo de cada verificação do piloto (insumo das atividades 23 e 24).' AS
SELECT atividade, teste,
       -- último resultado conclusivo (PASSOU/FALHOU); NAO_VALIDADO só se nunca houve conclusivo
       coalesce(max_by(CASE WHEN resultado <> 'NAO_VALIDADO' THEN resultado END, CASE WHEN resultado <> 'NAO_VALIDADO' THEN executado_em END), max_by(resultado, executado_em)) AS resultado,
       coalesce(max(CASE WHEN resultado <> 'NAO_VALIDADO' THEN executado_em END), max(executado_em)) AS ultima_execucao,
       coalesce(max_by(CASE WHEN resultado <> 'NAO_VALIDADO' THEN evidencia END, CASE WHEN resultado <> 'NAO_VALIDADO' THEN executado_em END), max_by(evidencia, executado_em)) AS evidencia
FROM {R} GROUP BY atividade, teste""")
m = spark.sql(f"SELECT * FROM {FQ}.tb_matriz_evidencias ORDER BY atividade, teste")
display(m)
resumo = {r.resultado: r.n for r in spark.sql(f"SELECT resultado, count(*) n FROM {FQ}.tb_matriz_evidencias GROUP BY 1").collect()}
print(resumo)
falhas = spark.sql(f"SELECT atividade, teste, evidencia FROM {FQ}.tb_matriz_evidencias WHERE resultado = 'FALHOU'").collect()
for f in falhas:
    print("FALHOU:", f.atividade, f.teste, f.evidencia[:200])
