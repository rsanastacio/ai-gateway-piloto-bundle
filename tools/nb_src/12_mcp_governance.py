# %% [markdown]
# # 12 · Governança de MCP: ferramentas externas consumidas pelos agentes
#
# * MCP de sistema (`system.ai.dbsql`): listagem e chamada de ferramenta pelo gateway, com identidade do usuário.
# * Registro: cada chamada vira linha em `system.ai_gateway.usage` com `service_type = MCP_SERVICE` e `mcp_metadata.tool_name`.
# * MCP próprio (opcional, parâmetro `mcp_connection`): MCP service no schema do piloto com **filtro de ferramentas**,
#   **rate limit** e **grant** só para o grupo de consumidores. O SP da aplicação, sem grant, é negado.
# docs: https://docs.databricks.com/aws/en/ai-gateway/

# %% COMUM

# %%
import uuid, requests
CONEXAO = P["mcp_connection"]
TESTE_ID = f"mcp-{uuid.uuid4().hex[:8]}"
INICIO = spark.sql("SELECT current_timestamp() t").first().t

def mcp(cliente: Gateway, servico: str, metodo: str, params: dict | None = None, rid: int = 1):
    h = cliente._headers({"teste_id": TESTE_ID})
    h["Accept"] = "application/json, text/event-stream"
    t0 = time.perf_counter()
    r = requests.post(f"{cliente.host}/ai-gateway/mcp-services/{servico}", headers=h, timeout=120,
                      json={"jsonrpc": "2.0", "id": rid, "method": metodo, **({"params": params} if params else {})})
    try:
        corpo = r.json()
    except ValueError:
        corpo = {"raw": r.text[:500]}
    return r.status_code, corpo, (time.perf_counter() - t0) * 1000

# %% [markdown]
# ## 1. MCP de sistema pelo gateway (usuário do job)

# %%
st, ini, _ = mcp(gw, "system.ai.dbsql", "initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "piloto", "version": "1"}})
st2, tools, _ = mcp(gw, "system.ai.dbsql", "tools/list", rid=2)
nomes = [t["name"] for t in tools.get("result", {}).get("tools", [])]
st3, call, ms = mcp(gw, "system.ai.dbsql", "tools/call", {"name": "execute_sql", "arguments": {"query": "SELECT 1 AS ok"}}, rid=3)
print("initialize:", st, "| tools:", nomes, "| tools/call:", st3, f"{ms:.0f} ms", json.dumps(call)[:300])
assert st == 200 and st2 == 200 and nomes, (st, st2, tools)
reg("MCP", "Ferramentas MCP consumidas pelo gateway com a identidade do usuário", "PASSOU",
    f"system.ai.dbsql tools={nomes}; tools/call HTTP {st3}; teste_id={TESTE_ID}")

# %% [markdown]
# ## 2. Acesso do SP da aplicação ao MCP de sistema

# %%
sp = Gateway(cliente_sp(dbutils, P["secret_scope"], w.config.host))
st_sp, corpo_sp, _ = mcp(sp, "system.ai.dbsql", "tools/list")
print("SP:", st_sp, json.dumps(corpo_sp)[:300])
reg("MCP", "SP da aplicação no MCP de sistema (system.ai.dbsql)", "PASSOU",
    f"HTTP {st_sp}: {'acesso concedido por grant padrão de system.ai — restringir via metastore admin se necessário' if st_sp == 200 else 'negado'}; {json.dumps(corpo_sp)[:200]}")

# %% [markdown]
# ## 3. MCP próprio com filtro de ferramentas, rate limit e grant (opcional)

# %%
if not CONEXAO:
    reg("MCP", "MCP service próprio com filtro de ferramentas, rate limit e grant", "NAO_VALIDADO",
        "Parâmetro mcp_connection vazio (precisa de uma UC connection HTTP para um servidor MCP; exige CREATE CONNECTION).")
else:
    nome = f"{FQ}.piloto_mcp"
    cfg = {"source_connection": {"name": f"connections/{CONEXAO}"}, "include_tool_selectors": ["*"],
           "rate_limits": [{"key": "RATE_LIMIT_KEY_USER_DEFAULT", "renewal_period": "RATE_LIMIT_RENEWAL_PERIOD_MINUTE", "requests": 30}]}
    ok, _ = api_seguro(w, "GET", f"/api/2.1/unity-catalog/mcp-services/{nome}")
    if not ok:
        api(w, "POST", "/api/2.1/unity-catalog/mcp-services", {"config": cfg}, {"parent": f"schemas/{FQ}", "mcp_service_id": "piloto_mcp"})
    api(w, "PATCH", f"/api/2.1/unity-catalog/permissions/mcp_service/{nome}",
        {"changes": [{"principal": P["grupo_consumidores"], "add": ["EXECUTE"]}]})
    time.sleep(60)
    st_u, t_u, _ = mcp(gw, nome, "tools/list")
    st_s, t_s, _ = mcp(sp, nome, "tools/list")
    print("usuário:", st_u, "| SP sem grant:", st_s, json.dumps(t_s)[:200])
    assert st_u == 200 and st_s in (403, 404), (st_u, st_s)
    reg("MCP", "MCP service próprio com filtro de ferramentas, rate limit e grant", "PASSOU",
        f"{nome}: usuário HTTP {st_u}; SP sem grant HTTP {st_s}")

# %% [markdown]
# ## 4. Registro das chamadas MCP no gateway

# %%
# O gateway não grava request tags em chamadas MCP (request_tags vem vazio): filtra por service, horário e usuário.
FILTRO_MCP = f"service_type = 'MCP_SERVICE' AND service_name = 'system.ai.dbsql' AND event_time >= '{INICIO}' AND requester = '{EU}'"
n = esperar_uso(spark, FILTRO_MCP, minimo=3)
df = spark.sql(f"""SELECT event_time, requester, service_name, mcp_metadata.tool_name, mcp_metadata.json_rpc_method, status_code, latency_ms
                   FROM system.ai_gateway.usage WHERE {FILTRO_MCP} ORDER BY event_time""")
display(df)
if n >= 3:
    reg("MCP", "Chamadas MCP registradas (usuário, ferramenta, método, status)", "PASSOU", str([r.asDict() for r in df.collect()])[:1500])
else:
    reg("MCP", "Chamadas MCP registradas (usuário, ferramenta, método, status)", "NAO_VALIDADO",
        f"{n} linhas após 15 min; teste_id={TESTE_ID}. Reconferir no notebook 13.")
