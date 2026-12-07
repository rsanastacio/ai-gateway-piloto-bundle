# %% [markdown]
# # 09 · Rate limits por serviço e por usuário (atividade 18)
#
# Limites configurados na bundle (`resources/gateway.yml`):
#
# | Service | Chave | Limite |
# |---|---|---|
# | `piloto_atendimento` | serviço | 600 req/min |
# | `piloto_atendimento`, `piloto_backoffice` | usuário (padrão) | `rate_limit_usuario_rpm` req/min e `rate_limit_usuario_tpm` tokens/min |
# | `piloto_backoffice` | SP da aplicação | `rate_limit_app_rpm` req/min |
#
# O teste excede de propósito o limite do SP no backoffice. Esperado: `429` depois do limite, e o usuário do job,
# com limite próprio, continua recebendo `200`.

# %% COMUM

# %%
cfg = api(w, "GET", f"/api/2.1/unity-catalog/model-services/{SVC['backoffice']}")["config"]["rate_limits"]
print(json.dumps(cfg, indent=1))
limite_sp = next(int(r["requests"]) for r in cfg if r["key"] == "RATE_LIMIT_KEY_SERVICE_PRINCIPAL")
sp = Gateway(cliente_sp(dbutils, P["secret_scope"], w.config.host))
parar_se_sp_bloqueado(sp, "18", "Rate limit por SP (3 req/min) devolve 429 ao exceder")

# %%
time.sleep(61)  # janela limpa: o contador renova por minuto
seq = []
for i in range(limite_sp + 3):
    r = sp.chat(SVC["backoffice"], "Responda só: ok", max_tokens=5, tags={"teste": "09-rate-limit"})
    seq.append(r.status)
    print(i + 1, r.resumo())
r_eu = gw.chat(SVC["backoffice"], "Responda só: ok", max_tokens=5, tags={"teste": "09-rate-limit-controle"})
print("usuário do job:", r_eu.resumo())

# %%
primeiros, depois = seq[:limite_sp], seq[limite_sp:]
assert all(s == 200 for s in primeiros), f"Chamadas dentro do limite falharam: {seq}"
assert 429 in depois, f"O limite de {limite_sp}/min não gerou 429: {seq}"
assert r_eu.status == 200, f"O limite do SP afetou outro usuário: {r_eu.resumo()}"
reg("18", f"Rate limit por SP ({limite_sp} req/min) devolve 429 ao exceder", "PASSOU", f"sequência={seq}; usuário do job: HTTP {r_eu.status}")
reg("18", "Rate limits configurados por serviço, usuário padrão e SP", "PASSOU",
    json.dumps({s: api(w, 'GET', f'/api/2.1/unity-catalog/model-services/{SVC[s]}')['config'].get('rate_limits') for s in ['atendimento', 'backoffice']})[:1500])
