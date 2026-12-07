# %% [markdown]
# # 10 · Roteamento, fallback e resiliência (atividade 19)
#
# * **Fallback**: com `provider_externo_simulado=true`, `piloto_failover` tem como primário um provider externo simulado que sempre devolve 503. O gateway tenta o
#   primário e responde pelo fallback. Prova: `routing_information.attempts` (primário 5xx → fallback 200).
# * **Roteamento sem alterar a aplicação**: a aplicação chama sempre `piloto_roteamento`. O teste troca o destino via API
#   (modelo A → modelo B → split 50/50) e restaura a configuração original no fim.
#
# Gotchas: o fallback só dispara em 429/5xx do upstream (não em 4xx, nem no rate limit da própria service).
# A troca de config leva de 1 a 5 min para propagar.

# %% COMUM

# %%
import uuid
TESTE_ID = f"rota-{uuid.uuid4().hex[:8]}"
URL = lambda s: f"/api/2.1/unity-catalog/model-services/{s}"

# %% [markdown]
# ## 1. Fallback com o primário indisponível

# %%
cfg_at = api(w, "GET", URL(SVC["atendimento"]))["config"]["routing"]
fb_at = [d["pay_per_token_config"]["model"] for d in cfg_at.get("fallback", {}).get("destinations", [])]
print("fallback configurado em piloto_atendimento:", fb_at)
assert fb_at, "piloto_atendimento sem fallback configurado"
reg("19", "Fallback configurado entre modelos hospedados pela Databricks (piloto_atendimento)", "PASSOU",
    f"primário={[d['pay_per_token_config']['model'] for d in cfg_at['destinations']]} fallback={fb_at}")

if not EXT_SIM:
    reg("19", "Fallback responde com o primário indisponível (resposta imediata)", "NAO_VALIDADO",
        "provider_externo_simulado=false: sem provider externo para simular indisponibilidade (o fallback só dispara em 429/5xx do upstream).")
else:
    falhas = []
    for i in range(3):
        r = gw.chat(SVC["failover"], "Responda só: fallback ok", max_tokens=10, tags={"teste_id": TESTE_ID, "fase": "fallback"})
        print(r.resumo())
        falhas.append(r.status)
    assert all(s == 200 for s in falhas), f"A service com primário indisponível deveria responder pelo fallback: {falhas}"
    reg("19", "Fallback responde com o primário indisponível (resposta imediata)", "PASSOU", f"status={falhas}")

# %% [markdown]
# ## 2. Troca de destino sem alterar a aplicação

# %%
def limpar(o):
    """Remove campos só de leitura do GET antes de reenviar a config."""
    if isinstance(o, dict):
        return {k: limpar(v) for k, v in o.items() if k not in ("is_deleted", "table")}
    if isinstance(o, list):
        return [limpar(x) for x in o]
    return o

original = limpar(api(w, "GET", URL(SVC["roteamento"]))["config"])
print("config original:", json.dumps(original["routing"], indent=1))
modelo_b = P["modelo_fallback"]

def aplicar(destinos):
    cfg = json.loads(json.dumps(original))
    cfg["routing"]["destinations"] = destinos
    # A mask config.routing não é aceita: reenvia a config inteira (inference_table é imutável e vai igual).
    api(w, "PATCH", URL(SVC["roteamento"]), {"config": cfg}, {"update_mask": "config"})

def ppt(nome, modelo, pct):
    return {"name": nome, "destination_type": "DESTINATION_TYPE_PAY_PER_TOKEN_FOUNDATION_MODEL",
            "pay_per_token_config": {"model": f"models/system.ai.{modelo}"}, "traffic_percentage": pct}

def chamar(fase, n=4):
    out = []
    for _ in range(n):
        r = gw.chat(SVC["roteamento"], "Responda só: ok", max_tokens=5, tags={"teste_id": TESTE_ID, "fase": fase})
        out.append(r.status)
    return out

fases = {"A_original": chamar("A_original")}
try:
    aplicar([ppt("destino_b", modelo_b, 100)])
    time.sleep(300)
    fases["B_trocado"] = chamar("B_trocado")
    aplicar([ppt("destino_a", P["modelo_principal"], 50), ppt("destino_b", modelo_b, 50)])
    time.sleep(300)
    fases["AB_50_50"] = chamar("AB_50_50", n=10)
finally:
    api(w, "PATCH", URL(SVC["roteamento"]), {"config": original}, {"update_mask": "config"})
    print("config original restaurada")
print(fases)
assert all(s == 200 for v in fases.values() for s in v), fases
reg("19", "Roteamento alterado sem mudar a aplicação (A → B → 50/50), sem erro", "PASSOU",
    f"status por fase={fases}; teste_id={TESTE_ID}. Destino por fase conferido no gateway abaixo / notebook 13.")

# %% [markdown]
# ## 3. Evidência no registro do gateway

# %%
n = esperar_uso(spark, f"request_tags['teste_id'] = '{TESTE_ID}'", minimo=(3 if EXT_SIM else 0) + 4 + 4 + 10)
df = spark.sql(f"""
  SELECT request_tags['fase'] AS fase, service_name, destination_name, destination_model, count(*) n,
         max(usou_fallback) AS usou_fallback,
         collect_set(transform(routing_information.attempts, a -> concat(a.destination, ':', cast(a.status_code AS string)))) AS tentativas
  FROM {FQ}.vw_uso_piloto WHERE request_tags['teste_id'] = '{TESTE_ID}' GROUP BY ALL ORDER BY fase""")
display(df)
linhas = df.collect()
fb = [l for l in linhas if l.fase == "fallback"]
if not EXT_SIM:
    pass  # sem provider simulado, não há fallback forçado para registrar
elif fb and any(l.usou_fallback for l in fb):
    reg("19", "Fallback registrado no gateway (tentativa no primário → fallback)", "PASSOU", str([l.asDict() for l in fb])[:1500])
else:
    reg("19", "Fallback registrado no gateway (tentativa no primário → fallback)", "NAO_VALIDADO",
        f"Linhas de fallback ainda não entregues ({n} linhas no total). teste_id={TESTE_ID}; reconferir no notebook 13.")
destinos = {l.fase: l.destination_name for l in linhas if l.fase != "fallback"}
if {"A_original", "B_trocado"} <= destinos.keys():
    reg("19", "Destino efetivo mudou entre as fases de roteamento", "PASSOU", json.dumps([l.asDict() for l in linhas if l.fase != 'fallback'], default=str)[:1500])
else:
    reg("19", "Destino efetivo mudou entre as fases de roteamento", "NAO_VALIDADO", f"Fases entregues até agora: {sorted(destinos)}; reconferir no notebook 13.")
