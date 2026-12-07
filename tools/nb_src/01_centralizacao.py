# %% [markdown]
# # 01 · Centralização do ecossistema de IA (atividades 01, 02 e 21)
#
# * Catálogo de modelos governados: o que as aplicações podem chamar pelo gateway.
# * O mesmo modelo homologado por três formatos de API (OpenAI, Anthropic nativa e SDK `openai` padrão).
# * Modelo nativo da Databricks e providers externos (Azure OpenAI / Anthropic) pelo mesmo endpoint.

# %%
%pip install -q "openai>=1.60"
dbutils.library.restartPython()

# %% COMUM

# %% [markdown]
# ## 1. Catálogo de model services do piloto e de modelos de sistema

# %%
servicos = api(w, "GET", "/api/2.1/unity-catalog/model-services", query={"parent": f"schemas/{FQ}"})
itens = servicos.get("model_services", servicos if isinstance(servicos, list) else [])
itens = [api(w, "GET", f"/api/2.1/unity-catalog/{x['name']}") for x in itens]  # a lista não traz a config
for s in itens:
    dest = [d.get("pay_per_token_config", {}).get("model") or d.get("external_model_config", {}).get("model_provider_service")
            for d in s["config"]["routing"].get("destinations", [])]
    fb = [d["name"] for d in s["config"]["routing"].get("fallback", {}).get("destinations", [])]
    print(f"{s['name']:<85} destinos={dest} fallback={fb} apis={s.get('supported_api_types')}")
sistema = api(w, "GET", "/api/2.1/unity-catalog/model-services", query={"parent": "schemas/system.ai"})
nomes_sistema = sorted(x["name"].split("/")[-1] for x in sistema.get("model_services", []))
print(f"\n{len(nomes_sistema)} modelos em system.ai:", nomes_sistema)
esperadas = 5 if EXT_SIM else 4  # piloto_failover só existe com provider_externo_simulado=true
assert len(itens) >= esperadas, f"Esperava {esperadas} model services do piloto, achei {len(itens)}"
reg("01", "Catálogo de model services governadas", "PASSOU",
    f"{len(itens)} services no piloto ({FQ}); {len(nomes_sistema)} modelos de sistema disponíveis")

# %% [markdown]
# ## 2. Mesmo modelo, três formatos de API

# %%
r_openai = gw.chat(SVC["atendimento"], "Em uma frase: o que é um gateway de IA?", max_tokens=80,
                   tags={"aplicacao": "app-atendimento", "teste": "01-centralizacao"})
r_anth = gw.anthropic(SVC["atendimento"], "Em uma frase: o que é governança de IA?", max_tokens=80,
                      tags={"aplicacao": "app-atendimento", "teste": "01-centralizacao"})
print("OpenAI chat  :", r_openai.resumo())
print("Anthropic    :", r_anth.resumo())

from openai import OpenAI
cli = OpenAI(base_url=f"{gw.host}/ai-gateway/mlflow/v1", api_key=w.config.authenticate()["Authorization"].split(" ", 1)[1],
             default_headers={"Databricks-Ai-Gateway-Request-Tags": json.dumps({"aplicacao": "app-atendimento", "teste": "01-sdk"})})
t0 = time.perf_counter()
c = cli.chat.completions.create(model=SVC["atendimento"], messages=[{"role": "user", "content": "Responda só: integração ok"}], max_tokens=20)
print(f"SDK openai   : {(time.perf_counter()-t0)*1000:.0f} ms | {c.choices[0].message.content!r} | tokens={c.usage.total_tokens}")

assert r_openai.status == 200 and r_anth.status == 200, (r_openai.resumo(), r_anth.resumo())
reg("02", "Modelo homologado via API OpenAI, Anthropic nativa e SDK openai", "PASSOU",
    f"chat={r_openai.resumo()} | anthropic={r_anth.resumo()} | sdk={c.choices[0].message.content!r}")
reg("21", "Integração de nova aplicação com SDK padrão (base_url + token)", "PASSOU",
    "OpenAI SDK com base_url=<workspace>/ai-gateway/mlflow/v1, model=<catalog.schema.service> e header de tags. Nenhuma chave de provider na aplicação.")

# %% [markdown]
# ## 3. Modelo nativo da Databricks direto pelo gateway
#
# Modelos de `system.ai` também são model services. O piloto mostra a chamada direta e, no notebook 08, como isso
# afeta o controle de modelos não homologados.

# %%
nativo = f"system.ai.{P['modelo_fallback'].replace('databricks-', '')}"
# gpt-oss é modelo de raciocínio: com poucos tokens a resposta sai vazia.
r_nat = gw.chat(nativo, "Responda só: modelo nativo ok", max_tokens=400, tags={"teste": "01-nativo"})
print(nativo, "->", r_nat.resumo())
assert r_nat.status == 200 and r_nat.texto, r_nat.resumo()
reg("02", f"Modelo nativo Databricks ({nativo}) pelo gateway", "PASSOU", r_nat.resumo())

# %% [markdown]
# ## 4. Providers externos (Azure OpenAI / Anthropic), se o setup os criou

# %%
for nome in ["piloto_azure_openai", "piloto_anthropic"]:
    ok, _ = api_seguro(w, "GET", f"/api/2.1/unity-catalog/model-services/{FQ}.{nome}")
    if not ok:
        print(f"{nome}: não configurado (setup sem parâmetros do provider)")
        continue
    r = gw.chat(f"{FQ}.{nome}", "Responda só: provider externo ok", max_tokens=20, tags={"teste": "01-externo"})
    print(nome, "->", r.resumo())
    assert r.status == 200, r.resumo()
    reg("02", f"Provider externo {nome} pelo gateway", "PASSOU", r.resumo())
