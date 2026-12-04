# %% [markdown]
# # 11 · Impacto do gateway na latência, performance e disponibilidade (atividade 20)
#
# Mesmo modelo e mesmo prompt por dois caminhos, intercalados para dividir a variação do provider:
#
# * **Com governança**: model service `piloto_backoffice` (rate limit, tags, inference table, audit).
# * **Sem a service do piloto**: endpoint pay-per-token direto (`/serving-endpoints/<modelo>/invocations`).
#
# Mede p50/p95 de latência ponta a ponta no cliente, taxa de sucesso, e o `time_to_first_byte_ms` que o gateway registra.

# %% COMUM

# %%
dbutils.widgets.text("amostras", "20")
N = int(dbutils.widgets.get("amostras"))
endpoint = P["modelo_principal"] if P["modelo_principal"].startswith("databricks-") else f"databricks-{P['modelo_principal']}"
PROMPT = "Responda em uma frase: por que medir latência em aplicações de IA?"
med = []
for i in range(N):
    r1 = gw.chat(SVC["backoffice"], PROMPT, max_tokens=60, tags={"teste": "11-latencia"})
    r2 = gw.serving_direto(endpoint, PROMPT, max_tokens=60)
    med += [("gateway (model service)", r1.status, r1.latencia_ms), ("endpoint direto", r2.status, r2.latencia_ms)]
df = spark.createDataFrame(med, "caminho string, status int, latencia_ms double")
df.createOrReplaceTempView("medicoes")
res = spark.sql("""SELECT caminho, count(*) n, round(avg(CASE WHEN status = 200 THEN 1 ELSE 0 END) * 100, 1) sucesso_pct,
                          round(percentile(latencia_ms, 0.5)) p50_ms, round(percentile(latencia_ms, 0.95)) p95_ms
                   FROM medicoes GROUP BY caminho""")
display(res)

# %%
d = {r.caminho: r for r in res.collect()}
gwm, dirm = d["gateway (model service)"], d["endpoint direto"]
overhead = gwm.p50_ms - dirm.p50_ms
print(f"diferença de p50: {overhead:+.0f} ms ({overhead / dirm.p50_ms * 100:+.1f}%)")
assert gwm.sucesso_pct >= 95, f"Disponibilidade abaixo de 95% pelo gateway: {gwm}"
reg("20", "Latência e disponibilidade: model service × endpoint direto", "PASSOU",
    f"gateway p50={gwm.p50_ms} p95={gwm.p95_ms} sucesso={gwm.sucesso_pct}% | direto p50={dirm.p50_ms} p95={dirm.p95_ms} "
    f"sucesso={dirm.sucesso_pct}% | diferença p50={overhead:+.0f} ms (N={N} por caminho)")

# %%
ttfb = spark.sql(f"""SELECT service_name, count(*) n, round(percentile(latency_ms, 0.5)) p50_ms, round(percentile(latency_ms, 0.95)) p95_ms,
                            round(percentile(time_to_first_byte_ms, 0.5)) ttfb_p50_ms
                     FROM {FQ}.vw_uso_piloto WHERE event_time >= current_timestamp() - INTERVAL 7 DAYS GROUP BY 1""")
display(ttfb)
