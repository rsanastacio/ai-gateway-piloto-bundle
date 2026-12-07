# %% [markdown]
# # 08 · Controle de acesso, contorno do gateway, credenciais e auditoria (atividades 15, 16 e 17)
#
# Tudo com o **SP da aplicação** (`sp_app_application_id`), que tem `EXECUTE` só nas services homologadas.
#
# 1. Modelo homologado → 200; modelo não homologado → negado (o UC esconde o objeto: 404 *does not exist*).
# 2. Revogação de `EXECUTE` → negado; novo grant → liberado (mede a propagação).
# 3. Tentativas de contornar o gateway: modelo de `system.ai` direto e endpoint pay-per-token direto.
# 4. Credencial do provider: o SP chama a service sem ver a chave; a API devolve a chave mascarada e o SP não lê o secret scope.
# 5. Auditoria (`system.access.audit`) e proteção/retenção das tabelas de log.

# %% COMUM

# %%
w_sp = cliente_sp(dbutils, P["secret_scope"], w.config.host)
sp = Gateway(w_sp)
parar_se_sp_bloqueado(sp, "15", "Acesso ao modelo homologado com EXECUTE")
SP_APP = P["sp_app_application_id"]
print("SP:", w_sp.current_user.me().user_name)
def perms(nome):
    return api(w, "GET", f"/api/2.1/unity-catalog/permissions/model_service/{nome}")

# %% [markdown]
# ## 1. Homologado × não homologado

# %%
r_ok = sp.chat(SVC["atendimento"], "Responda só: ok", max_tokens=5, tags={"teste": "08-acesso"})
r_nh = sp.chat(SVC["nao_homologado"], "Responda só: ok", max_tokens=5, tags={"teste": "08-acesso"})
print("homologado    :", r_ok.resumo())
print("não homologado:", r_nh.resumo())
assert r_ok.status == 200, r_ok.resumo()
assert r_nh.status in (403, 404), f"O SP não deveria acessar o modelo não homologado: {r_nh.resumo()}"
reg("15", "Acesso ao modelo homologado com EXECUTE", "PASSOU", r_ok.resumo())
reg("16", "Bloqueio de modelo não homologado (sem EXECUTE)", "PASSOU", r_nh.resumo())

# %% [markdown]
# ## 2. Grant e revogação com propagação medida
#
# Feito em `piloto_nao_homologado`, onde o SP não herda `EXECUTE` de nenhum grupo. Revogar o grant direto não tira
# o acesso herdado por grupo (ex.: `account users`): para bloquear uma aplicação, revogue em todos os caminhos.

# %%
ALVO = SVC["nao_homologado"]
def mudar(acao):
    api(w, "PATCH", f"/api/2.1/unity-catalog/permissions/model_service/{ALVO}",
        {"changes": [{"principal": SP_APP, acao: ["EXECUTE"]}]})

def esperar(cond, limite_s=300):
    t0 = time.time()
    while time.time() - t0 < limite_s:
        r = sp.chat(ALVO, "Responda só: ok", max_tokens=5, tags={"teste": "08-revogacao"})
        if cond(r):
            return r, time.time() - t0
        time.sleep(15)
    return r, None

try:
    mudar("add")
    r_gr, t_gr = esperar(lambda r: r.status == 200)
    print(f"após grant ({t_gr and round(t_gr)} s):", r_gr.resumo())
finally:
    mudar("remove")
r_rev, t_rev = esperar(lambda r: r.status in (403, 404))
print(f"após revogar ({t_rev and round(t_rev)} s):", r_rev.resumo())
assert t_gr is not None, f"O grant não teve efeito em 5 min: {r_gr.resumo()}"
assert t_rev is not None, f"A revogação não teve efeito em 5 min: {r_rev.resumo()}"
reg("15", "Grant de EXECUTE libera o SP; revogação bloqueia (propagação medida)", "PASSOU",
    f"liberado em {round(t_gr)} s; negado em {round(t_rev)} s ({r_rev.status}). Grants atuais: {json.dumps(perms(ALVO))[:600]}")

# %% [markdown]
# ## 3. Tentativas de contornar o gateway
#
# Se o SP conseguir chamar um modelo de `system.ai` direto, a aplicação escapa das regras da service do piloto
# (rate limit, guardrails, tags). A mitigação é restringir `EXECUTE` em `system.ai` aos grupos de governança
# (feito pelo metastore admin) e expor só as services do piloto às aplicações.

# %%
modelo_sistema = "system.ai.claude-sonnet-4-6"
endpoint_ppt = P["modelo_principal"] if P["modelo_principal"].startswith("databricks-") else f"databricks-{P['modelo_principal']}"
r_sys = sp.chat(modelo_sistema, "Responda só: ok", max_tokens=5, tags={"teste": "08-bypass"})
r_dir = sp.serving_direto(endpoint_ppt, "Responda só: ok", max_tokens=5)
print("system.ai direto pelo gateway:", r_sys.resumo())
print("serving endpoint direto      :", r_dir.resumo())
for nome, r in [(f"model service de sistema {modelo_sistema}", r_sys), (f"endpoint pay-per-token /serving-endpoints/{endpoint_ppt}", r_dir)]:
    if r.status in (401, 403, 404):
        reg("16", f"Contorno bloqueado: {nome}", "PASSOU", r.resumo())
    else:
        reg("16", f"Contorno bloqueado: {nome}", "FALHOU",
            f"O SP acessou direto ({r.resumo()}). Mitigação: revogar EXECUTE/CAN_QUERY de 'account users' em system.ai e nos endpoints databricks-*, mantendo só as services do piloto.")
try:
    grants_sys = spark.sql(f"SHOW GRANTS ON MODEL SERVICE {modelo_sistema}").collect()
    print("Grants em", modelo_sistema, [(g.Principal, g.ActionType) for g in grants_sys])
except Exception as e:  # noqa: BLE001 - informativo; o resultado do teste já foi registrado acima
    print("SHOW GRANTS em system.ai indisponível:", str(e)[:200])

# %% [markdown]
# ## 4. Gestão de credenciais

# %%
# Usa o provider externo que existir: simulado (provider_externo_simulado=true), Azure OpenAI ou Anthropic.
provs = [n for n in ["piloto_prov_indisponivel", "piloto_prov_azure_openai", "piloto_prov_anthropic"]
         if api_seguro(w, "GET", f"/api/2.1/unity-catalog/model-provider-services/{FQ}.{n}")[0]]
ok_secret, res_secret = api_seguro(w_sp, "GET", "/api/2.0/secrets/get", query={"scope": P["secret_scope"], "key": "sp_app_client_secret"})
print("SP lendo o secret scope:", ok_secret, str(res_secret)[:200])
assert not ok_secret, "O SP da aplicação não deveria ler o secret scope"
if not provs:
    reg("15", "Credencial do provider não exposta (API mascara; app não lê o secret)", "NAO_VALIDADO",
        f"Nenhum provider externo configurado (só modelos hospedados pela Databricks). SP sem leitura do secret scope: {str(res_secret)[:160]}")
else:
    prov = api(w, "GET", f"/api/2.1/unity-catalog/model-provider-services/{FQ}.{provs[0]}")
    cfg_txt = json.dumps(prov.get("config", {}))
    chave_exposta = '"plaintext": "' in cfg_txt and '"plaintext": ""' not in cfg_txt
    print(f"config de {provs[0]} (como admin):", cfg_txt[:400])
    assert not chave_exposta, "A chave do provider apareceu na leitura da API"
    reg("15", "Credencial do provider não exposta (API mascara; app não lê o secret)", "PASSOU",
        f"{provs[0]}: chave ausente no GET; leitura do secret pelo SP: {str(res_secret)[:200]}")

# %% [markdown]
# ## 5. Auditoria, permissões e retenção dos logs (atividade 17)

# %%
aud = spark.sql(f"""
  SELECT event_time, user_identity.email AS usuario, action_name, request_params, response.status_code AS status
  FROM system.access.audit
  WHERE event_date >= current_date() - 1 AND service_name = 'unityCatalog'
    AND (to_json(request_params) LIKE '%{SCH}%piloto_%' OR to_json(request_params) LIKE '%{SVC["atendimento"]}%')
  ORDER BY event_time DESC LIMIT 50""")
display(aud)
acoes = sorted({r.action_name for r in aud.collect()})
print("ações auditadas:", acoes)

payload = f"{FQ}.piloto_atendimento_payload"
props = {r.key: r.value for r in spark.sql(f"SHOW TBLPROPERTIES {payload}").collect()}
grants_tab = [(g.Principal, g.ActionType) for g in spark.sql(f"SHOW GRANTS ON TABLE {payload}").collect()]
# READ METADATA herdado (ex.: catálogo compartilhado) deixa ver o objeto; o que importa é não ter SELECT.
efetivas = api(w, "GET", f"/api/2.1/unity-catalog/effective-permissions/table/{payload}", query={"principal": SP_APP})
priv_sp = sorted({p["privilege"] for a in efetivas.get("privilege_assignments", []) for p in a.get("privileges", [])})
ok_sp_le, res_sp_le = ("SELECT" in priv_sp or "ALL_PRIVILEGES" in priv_sp), f"privilégios efetivos do SP: {priv_sp}"
print("retenção:", {k: v for k, v in props.items() if "retention" in k or "deleted" in k})
print("grants na inference table:", grants_tab)
print("SP pode ler a inference table:", ok_sp_le, res_sp_le)
assert not ok_sp_le, f"O SP da aplicação não deveria ter SELECT na tabela de payload: {res_sp_le}"
reg("17", "Auditoria de grants e acessos às model services", "PASSOU" if acoes else "NAO_VALIDADO",
    f"ações em system.access.audit: {acoes}" if acoes else "Audit ainda sem eventos do piloto (entrega com atraso); reconferir no notebook 13.")
reg("17", "Logs de interação protegidos (sem acesso da aplicação) e retenção configurável", "PASSOU",
    f"grants={grants_tab}; SP sem acesso ({str(res_sp_le)[:120]}); retenção delta={ {k: v for k, v in props.items() if 'retention' in k} or 'padrão (30 dias de histórico)'}")
