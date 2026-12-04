# %% [markdown]
# # 06 · Budget com bloqueio no atingimento do orçamento (atividade 10)
#
# **Teste com efeito real**: consome tokens com o SP da aplicação até o budget bloquear (`BLOCK_USAGE`).
# O budget é **por usuário**, escopado ao workspace e à tag `budget_tag_key=budget_tag_value` (só services do piloto).
# Outros usuários e services não são afetados. O SP fica bloqueado até o fim do mês ou até alguém subir o limite.
#
# * O bloqueio usa estimativa quase em tempo real: pode passar um pouco do limite.
# * A UI do budget atrasa; a prova é a resposta da API: `403 ... Budget ... has reached its limit`.
# * Sem budget configurado (setup ou `scripts/01_budget.sh`), o teste fica `NAO_VALIDADO`.

# %% COMUM

# %%
dbutils.widgets.text("max_chamadas", "400")
dbutils.widgets.text("espera_max_min", "90")
MAX_CHAMADAS = int(dbutils.widgets.get("max_chamadas"))
ESPERA_MAX = int(dbutils.widgets.get("espera_max_min"))
sp = Gateway(cliente_sp(dbutils, P["secret_scope"], w.config.host))
ultimo = spark.sql(f"""SELECT resultado, evidencia FROM {tabela_resultados(CAT, SCH)}
                       WHERE atividade = '10' AND teste = 'Budget com bloqueio criado' ORDER BY executado_em DESC LIMIT 1""").collect()
budget_ok = bool(ultimo) and ultimo[0].resultado == "PASSOU"
print("budget configurado pelo setup:", budget_ok, ultimo[0].evidencia if ultimo else "")
dbutils.widgets.text("budget_externo", "false")
budget_ok = budget_ok or dbutils.widgets.get("budget_externo").lower() == "true"

# %% [markdown]
# ## 1. Consumo até o bloqueio
#
# Respostas longas no modelo homologado para chegar ao limite com poucas chamadas. Para quando vier o 403 do budget.

# %%
def bloqueio_budget(r: Resposta) -> bool:
    return r.status == 403 and "budget" in r.erro.lower()

historico, bloqueado = [], None
if not budget_ok:
    reg("10", "Bloqueio ao atingir o budget", "NAO_VALIDADO",
        "Nenhum budget configurado (setup sem account_id e budget_externo=false). Crie com scripts/01_budget.sh e rode de novo com budget_externo=true.")
    dbutils.notebook.exit("NAO_VALIDADO: sem budget")

inicio = time.time()
for i in range(MAX_CHAMADAS):
    r = sp.chat(SVC["atendimento"], "Escreva um texto de 2.500 palavras sobre a história da distribuição de combustíveis no Brasil.",
                max_tokens=4000, tags={"teste": "06-budget"}, timeout=300)
    historico.append((i, r.status, round(r.latencia_ms), r.corpo.get("usage", {}).get("total_tokens")))
    if bloqueio_budget(r):
        bloqueado = r
        break
    if r.status == 429:
        time.sleep(20)
    if i % 20 == 0:
        print(i, r.resumo())
print("chamadas:", len(historico), "| bloqueado na fase de consumo:", bool(bloqueado))

# %% [markdown]
# ## 2. Espera pelo enforcement (estimativa de gasto atrasa minutos)

# %%
while not bloqueado and time.time() - inicio < ESPERA_MAX * 60:
    time.sleep(120)
    r = sp.chat(SVC["atendimento"], "Responda só: ok", max_tokens=5, tags={"teste": "06-budget-probe"})
    print(time.strftime("%H:%M:%S"), r.resumo())
    if bloqueio_budget(r):
        bloqueado = r

# %%
tokens = sum(t or 0 for *_, t in historico)
if bloqueado:
    print("Resposta de bloqueio:", bloqueado.resumo())
    # O usuário do job (escopo próprio) continua liberado: o bloqueio é por usuário.
    r_eu = gw.chat(SVC["atendimento"], "Responda só: ok", max_tokens=5, tags={"teste": "06-budget-controle"})
    print("Usuário do job:", r_eu.resumo())
    reg("10", "Bloqueio ao atingir o budget", "PASSOU",
        f"SP bloqueado após {len(historico)} chamadas (~{tokens} tokens): {bloqueado.resumo()} | usuário do job: HTTP {r_eu.status}")
else:
    reg("10", "Bloqueio ao atingir o budget", "FALHOU",
        f"Sem 403 de budget após {len(historico)} chamadas (~{tokens} tokens) e {ESPERA_MAX} min de espera. Conferir limite e escopo do budget.")
    raise AssertionError("Budget não bloqueou dentro da janela do teste")
