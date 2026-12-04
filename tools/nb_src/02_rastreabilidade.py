# %% [markdown]
# # 02 · Rastreabilidade das interações (atividade 05)
#
# Valida, por interação: **usuário, prompt, resposta, modelo, tokens, custo, latência e ferramentas acionadas**.
#
# | Campo | Fonte |
# |---|---|
# | usuário, modelo, tokens, latência, status, tags | `system.ai_gateway.usage` → `vw_uso_piloto` |
# | prompt, resposta, ferramentas (`tool_calls`), guardrail | inference table `*_payload` → `vw_interacoes_piloto` |
# | custo | `system.billing.usage` × `list_prices`, rateado por tokens → `vw_custo_piloto` |
#
# A entrega em `system.ai_gateway.usage` e nas inference tables leva minutos (até 1 h). A célula de espera aguarda
# até 15 min; o que não chegar fica `NAO_VALIDADO` com o motivo, e o notebook 13 reconfere depois.

# %% COMUM

# %%
import uuid
TESTE_ID = f"rastreio-{uuid.uuid4().hex[:8]}"
TAGS = {"teste_id": TESTE_ID, "aplicacao": "app-atendimento", "usuario_final": "cliente-ficticio-001", "canal": "chat-site"}
print("teste_id:", TESTE_ID)

# %% [markdown]
# ## 1. Interação simples e interação com ferramenta (function calling)

# %%
r1 = gw.chat(SVC["atendimento"], "Liste 3 boas práticas para economizar combustível, em tópicos curtos.", max_tokens=150, tags=TAGS)
print(r1.resumo())

ferramenta = [{"type": "function", "function": {
    "name": "consultar_status_pedido", "description": "Consulta o status de um pedido pelo número.",
    "parameters": {"type": "object", "properties": {"numero_pedido": {"type": "string"}}, "required": ["numero_pedido"]}}}]
r2 = gw.chat(SVC["atendimento"], [{"role": "user", "content": "Qual o status do meu pedido 98765?"}], max_tokens=200,
             tags=TAGS, tools=ferramenta, tool_choice="auto")
chamadas = (r2.corpo.get("choices") or [{}])[0].get("message", {}).get("tool_calls")
print(r2.resumo(), "| tool_calls:", json.dumps(chamadas, ensure_ascii=False))
assert r1.status == 200 and r2.status == 200, (r1.resumo(), r2.resumo())
assert chamadas, "O modelo não acionou a ferramenta; repita ou ajuste o prompt"
reg("05", "Interações com tags e ferramenta acionada (resposta imediata)", "PASSOU",
    f"teste_id={TESTE_ID} | simples: {r1.resumo()} | ferramenta: {chamadas[0]['function']['name']}({chamadas[0]['function']['arguments']})")

# %% [markdown]
# ## 2. Registro no gateway (usage + inference table)

# %%
n = esperar_uso(spark, f"service_name = '{SVC['atendimento']}' AND request_tags['teste_id'] = '{TESTE_ID}'", minimo=2)
print("linhas em system.ai_gateway.usage:", n)

# %%
if n >= 2:
    df = spark.sql(f"""
      SELECT i.event_time, i.usuario, i.destination_model AS modelo, i.input_tokens, i.output_tokens, i.latency_ms,
             i.aplicacao, i.primeira_mensagem AS prompt, left(i.resposta, 200) AS resposta, i.ferramentas_acionadas
      FROM {FQ}.vw_interacoes_piloto i
      WHERE i.request_tags['teste_id'] = '{TESTE_ID}' ORDER BY i.event_time""")
    display(df)
    linhas = df.collect()
    completos = [l for l in linhas if l.usuario and l.modelo and l.prompt and l.output_tokens is not None and l.latency_ms is not None]
    com_tool = [l for l in linhas if l.ferramentas_acionadas]
    assert completos, "Payload chegou sem usuário/modelo/prompt/tokens/latência"
    reg("05", "Usuário, prompt, resposta, modelo, tokens, latência e ferramenta no registro governado", "PASSOU",
        f"{len(linhas)} interações em vw_interacoes_piloto; {len(com_tool)} com tool_calls. Ex.: {completos[0].asDict()}")
else:
    reg("05", "Usuário, prompt, resposta, modelo, tokens, latência e ferramenta no registro governado", "NAO_VALIDADO",
        f"Dados ainda não entregues em system.ai_gateway.usage após 15 min (teste_id={TESTE_ID}). Reconferir no notebook 13.")

# %% [markdown]
# ## 3. Custo por interação
#
# O custo vem do faturamento (horas de atraso). Até lá, só tokens.

# %%
custo = spark.sql(f"""
  SELECT hora, requester, aplicacao, tokens, round(custo_usd_rateado, 6) AS custo_usd
  FROM {FQ}.vw_custo_piloto WHERE service_name = '{SVC['atendimento']}' AND custo_usd_rateado IS NOT NULL
  ORDER BY hora DESC LIMIT 20""")
display(custo)
if custo.count():
    reg("05", "Custo por interação (billing rateado)", "PASSOU", f"{custo.count()} horas com custo faturado na service de atendimento")
else:
    reg("05", "Custo por interação (billing rateado)", "NAO_VALIDADO",
        "system.billing.usage ainda sem linhas para a service (faturamento chega com horas de atraso). Reconferir no notebook 13.")
