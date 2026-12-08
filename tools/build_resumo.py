"""Gera docs/Resumo_Execucao_<profile>.html: o que rodou no ambiente, números, resultados, evidências-chave e links.

Uso: python3 -I tools/build_resumo.py <catalog.schema> <warehouse_id> <profile> [target]
Dados: views do piloto, tb_matriz_evidencias, runs dos jobs e bundle summary do target.
"""
import html
import json
import os
import pathlib
import subprocess
import sys
from datetime import datetime, timezone

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from build_matriz import ACHADOS, links_ambiente  # noqa: E402
from md_to_html import CSS, fontes_css  # noqa: E402

RAIZ = pathlib.Path(__file__).resolve().parents[1]


def q(wh, profile, *sqls):
    out = subprocess.run(["databricks", "experimental", "aitools", "tools", "query", "--output", "json", *sqls, "--profile", profile],
                         capture_output=True, text=True, check=True, env={**os.environ, "DATABRICKS_WAREHOUSE_ID": wh})
    res = json.loads(out.stdout)
    if len(sqls) == 1:
        return res
    for r in res:
        if r["state"] != "SUCCEEDED":
            raise RuntimeError(f"Consulta falhou: {r.get('error')}\n{r['sql'][:300]}")
    return [[dict(zip(r["columns"], row)) for row in r["rows"]] if "columns" in r else r["rows"] for r in res]


def runs(profile, jobs):
    linhas = []
    for chave, (rot, url) in jobs.items():
        job_id = url.split("/jobs/")[1].split("?")[0]
        r = subprocess.run(["databricks", "jobs", "list-runs", "--job-id", job_id, "--limit", "25", "--profile", profile, "-o", "json"],
                           capture_output=True, text=True)
        for run in json.loads(r.stdout or "[]"):
            st = run.get("state", {})
            ini, fim = run.get("start_time"), run.get("end_time")
            dur = round((fim - ini) / 60000) if ini and fim else None
            linhas.append({"job": chave, "run_id": run["run_id"], "inicio": ini, "dur_min": dur,
                           "estado": st.get("result_state") or st.get("life_cycle_state"),
                           "url": url.split("?")[0] + f"/runs/{run['run_id']}?" + url.split("?")[1]})
    return sorted(linhas, key=lambda x: x["inicio"] or 0)


def e(t):
    return html.escape(str(t if t is not None else "—"))


def selo(r):
    cls = {"PASSOU": "st-ok", "NAO_VALIDADO": "st-nv", "FALHOU": "st-fa"}.get(r, "")
    return f'<span class="st {cls}">{e(r.replace("NAO_VALIDADO", "NÃO VALIDADO"))}</span>'


def tabela(cab, linhas):
    th = "".join(f"<th>{c}</th>" for c in cab)
    tr = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in l) + "</tr>" for l in linhas)
    return f'<div class="tabela"><table><thead><tr>{th}</tr></thead><tbody>{tr}</tbody></table></div>'


def card(titulo, valor, sub=""):
    return f'<div class="card"><div class="c-tit">{titulo}</div><div class="c-val">{valor}</div><div class="c-sub">{sub}</div></div>'


def main(fq, wh, profile, target="dev"):
    links = links_ambiente(profile, target, fq)
    uso, custo, por_svc, matriz, chave, status = q(wh, profile,
        f"""SELECT count(*) req, sum(total_tokens) tok, count(DISTINCT requester) identidades, min(event_time) ini, max(event_time) fim,
                   sum(CASE WHEN status_code = 200 THEN 1 ELSE 0 END) ok, sum(CASE WHEN status_code = 429 THEN 1 ELSE 0 END) rl,
                   sum(CASE WHEN status_code = 403 THEN 1 ELSE 0 END) bloq, sum(CASE WHEN usou_fallback THEN 1 ELSE 0 END) fb
            FROM {fq}.vw_uso_piloto""",
        f"""SELECT round(sum(custo_modelo_usd), 4) modelo, round(sum(custo_gateway_usd), 4) gateway, round(sum(custo_usd_rateado), 4) total
            FROM {fq}.vw_custo_piloto""",
        f"""SELECT element_at(split(service_name, '\\\\.'), -1) service, count(*) req, sum(total_tokens) tok,
                   round(percentile(latency_ms, 0.5)) p50, round(percentile(latency_ms, 0.95)) p95,
                   round(100 * avg(CASE WHEN status_code = 200 THEN 1 ELSE 0 END), 1) sucesso
            FROM {fq}.vw_uso_piloto GROUP BY 1 ORDER BY 2 DESC""",
        f"SELECT atividade, teste, resultado, ultima_execucao, evidencia FROM {fq}.tb_matriz_evidencias ORDER BY atividade, teste",
        f"""SELECT atividade, teste, evidencia FROM {fq}.tb_matriz_evidencias
            WHERE resultado = 'PASSOU' AND teste IN (
              'Bloqueio ao atingir o budget', 'Fallback registrado no gateway (tentativa no primário → fallback)',
              'Rate limit por SP (3 req/min) devolve 429 ao exceder', 'Latência e disponibilidade: model service × endpoint direto',
              'Índice Vector Search da base de conhecimento pronto e consultável', 'Grant de EXECUTE libera o SP; revogação bloqueia (propagação medida)',
              'Detecção de alucinação (controle negativo reprovado em groundedness)', 'Custo faturado rateado por aplicação, área, centro de custo, usuário e modelo')
              OR teste LIKE 'Agente com ferramentas MCP%Vector Search MCP%'""",
        f"SELECT resultado, count(*) n FROM {fq}.tb_matriz_evidencias GROUP BY 1")
    u, c = uso[0], custo[0]
    cont = {s["resultado"]: int(s["n"]) for s in status}
    jobs = {k.split(":", 1)[1]: v for k, v in links.items() if k.startswith("job:")}
    lista_runs = runs(profile, jobs)
    gerado = datetime.now(timezone.utc).strftime("%d/%m/%Y %H:%M UTC")

    css_extra = """
    .cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 12px; margin: 14px 0 6px; }
    .card { background: #fff; border: 1px solid var(--borda); border-radius: 10px; padding: 14px 16px; }
    .c-tit { font-size: 12.5px; color: #5C6B73; text-transform: uppercase; letter-spacing: .04em; }
    .c-val { font-size: 26px; font-weight: 700; color: var(--navy); margin-top: 4px; }
    .c-sub { font-size: 12.5px; color: #6B7A82; margin-top: 2px; }
    .nota { background: #FFF4F2; border-left: 4px solid var(--lava); padding: 10px 14px; border-radius: 6px; margin: 10px 0; }
    """
    secoes = []

    secoes.append(("visao", "Visão geral", f"""
      <p>Validação da bundle <code>ai-gateway-piloto</code> no workspace <code>{e(profile)}</code>, target <code>{e(target)}</code>,
      schema <code>{e(fq)}</code>. Período das chamadas: {e(u['ini'][:16].replace('T', ' '))} a {e(u['fim'][:16].replace('T', ' '))} UTC.</p>
      <div class="cards">
        {card('Verificações', sum(cont.values()), f"{cont.get('PASSOU', 0)} passou · {cont.get('NAO_VALIDADO', 0)} não validado · {cont.get('FALHOU', 0)} falhou")}
        {card('Requisições pelo gateway', f"{int(u['req']):,}".replace(',', '.'), f"{int(u['ok'])} com HTTP 200")}
        {card('Tokens', f"{int(u['tok']):,}".replace(',', '.'), 'entrada + saída')}
        {card('Custo faturado', f"US$ {float(c['total']):.2f}", f"modelo US$ {float(c['modelo']):.2f} · gateway US$ {float(c['gateway']):.4f}")}
        {card('Bloqueios', f"{int(u['bloq'])} × 403 · {int(u['rl'])} × 429", 'budget e rate limit')}
        {card('Fallback', int(u['fb']), 'requisições atendidas pelo fallback')}
      </div>
      <div class="nota">NÃO VALIDADO = pré-requisito ausente no fevm (preview de service policies desligado, sem provider externo,
      webhook ou UC connection). FALHOU = achado real: o SP chama <code>system.ai</code> direto, fora das services do piloto.</div>"""))

    secoes.append(("services", "Uso por model service", tabela(
        ["Service", "Requisições", "Tokens", "Latência p50 (ms)", "Latência p95 (ms)", "Sucesso"],
        [[f"<code>{e(s['service'])}</code>", e(s["req"]), e(s["tok"]), e(s["p50"]), e(s["p95"]), f"{e(s['sucesso'])}%"] for s in por_svc])
        + "<p>O p95 alto de <code>piloto_atendimento</code> vem do teste de budget (respostas de 4.000 tokens).</p>"))

    secoes.append(("evidencias", "Evidências-chave", tabela(
        ["Atividade", "Verificação", "Evidência"],
        [[e(k["atividade"]), e(k["teste"]), e(k["evidencia"][:420])] for k in chave])))

    secoes.append(("matriz", "Resultado por verificação", tabela(
        ["Atividade", "Verificação", "Resultado", "Última execução", "Evidência (resumo)"],
        [[e(m["atividade"]), e(m["teste"]), selo(m["resultado"]), e((m["ultima_execucao"] or "")[:16].replace("T", " ")),
          e((m["evidencia"] or "")[:220])] for m in matriz])))

    def fmt_ini(ms):
        return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).strftime("%d/%m %H:%M") if ms else "—"
    secoes.append(("runs", "Execuções dos jobs", tabela(
        ["Início (UTC)", "Job", "Run", "Duração", "Resultado"],
        [[e(fmt_ini(r["inicio"])), e(r["job"]), f'<a href="{e(r["url"])}" target="_blank" rel="noopener">{e(r["run_id"])}</a>',
          f"{e(r['dur_min'])} min" if r["dur_min"] is not None else "—", e(r["estado"])] for r in lista_runs])
        + "<p>Runs parciais (<code>only</code>) e repairs foram usados para repetir tasks depois de correções; o detalhe está no histórico de cada job.</p>"))

    grupos = [("Model services e providers", ("ms:", "mps:")), ("Jobs (última run)", ("run:",)), ("Jobs", ("job:",)),
              ("Observabilidade", ("dash", "exp", "alert:")), ("Dados", ("schema", "tab:")), ("Código", ("repo",))]
    blocos = []
    for nome, prefs in grupos:
        itens = [f'<a href="{e(v[1])}" target="_blank" rel="noopener">{e(v[0])}</a>' for k, v in links.items()
                 if any(k == p or k.startswith(p) for p in prefs)]
        if itens:
            blocos.append([e(nome), " · ".join(itens)])
    secoes.append(("recursos", "Recursos implantados", tabela(["Grupo", "Links"], blocos)))

    secoes.append(("achados", "Achados", tabela(["Achado", "O que foi observado", "Evidência"],
                                               [[e(a), e(b), e(c_)] for a, b, c_ in ACHADOS])))

    indice = "".join(f'<a href="#{i}">{t}</a>' for i, t, _ in secoes)
    corpo = "".join(f'<h2 id="{i}">{t}</h2>{h}' for i, t, h in secoes)
    titulo = f"Piloto AI Gateway — resumo da execução no {profile}"
    pagina = f"""<!DOCTYPE html><html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(titulo)}</title><style>{fontes_css()}{CSS}{css_extra}</style></head>
<body><header class="topo"><h1>{e(titulo)}</h1></header><nav class="indice">{indice}</nav>
<main>{corpo}</main><footer>Gerado em {gerado} por tools/build_resumo.py a partir das views do piloto, de tb_matriz_evidencias,
das runs dos jobs e do bundle summary do target.</footer></body></html>"""
    saida = RAIZ / "docs" / f"Resumo_Execucao_{profile}.html"
    saida.write_text(pagina, encoding="utf-8")
    print(saida)


if __name__ == "__main__":
    main(*sys.argv[1:5])
