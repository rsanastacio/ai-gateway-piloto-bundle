"""Gera dashboards/piloto_ai_gateway.lvdash.json e testa as queries dos datasets.

Uso:
  python3 -I tools/build_dashboard.py                      # só gera o JSON
  python3 -I tools/build_dashboard.py --testar <catalog.schema> <warehouse_id> <profile>
As queries usam nomes de tabela sem prefixo; catalog/schema vêm de dataset_catalog/dataset_schema na bundle.
"""
import json
import pathlib
import subprocess
import sys

RAIZ = pathlib.Path(__file__).resolve().parents[1]
OUT = RAIZ / "dashboards" / "piloto_ai_gateway.lvdash.json"

DATASETS = {
    "ds_uso": ("Uso por requisição", """
SELECT event_time, date_trunc('HOUR', event_time) AS hora, requester AS usuario,
       element_at(split(service_name, '\\\\.'), -1) AS service, destination_name, destination_model,
       status_code, latency_ms, coalesce(input_tokens, 0) AS tokens_entrada, coalesce(output_tokens, 0) AS tokens_saida,
       coalesce(total_tokens, 0) AS tokens, coalesce(aplicacao, '(sem tag)') AS aplicacao,
       coalesce(area_negocio, '(sem tag)') AS area_negocio, coalesce(centro_custo, '(sem tag)') AS centro_custo,
       CASE WHEN usou_fallback THEN 1 ELSE 0 END AS fallback,
       CASE WHEN status_code = 200 THEN 'sucesso' WHEN status_code = 429 THEN 'rate limit (429)'
            WHEN status_code >= 500 THEN 'erro do servidor (5xx)' ELSE 'erro do cliente (4xx)' END AS status_grupo,
       CASE WHEN status_code >= 400 AND status_code <> 429 THEN 1 ELSE 0 END AS erro,
       CASE WHEN status_code = 429 THEN 1 ELSE 0 END AS rate_limit,
       1 AS requisicoes
FROM vw_uso_piloto
WHERE event_time >= date_sub(current_date(), 30)
"""),
    "ds_latencia": ("Latência por hora e service", """
SELECT date_trunc('HOUR', event_time) AS hora, element_at(split(service_name, '\\\\.'), -1) AS service,
       count(*) AS requisicoes, percentile(latency_ms, 0.5) AS p50_ms, percentile(latency_ms, 0.95) AS p95_ms,
       avg(CASE WHEN status_code = 200 THEN 1.0 ELSE 0.0 END) AS disponibilidade
FROM vw_uso_piloto
WHERE event_time >= date_sub(current_date(), 30)
GROUP BY 1, 2
ORDER BY 1
"""),
    "ds_custo": ("Custo faturado rateado", """
SELECT hora, requester AS usuario, element_at(split(service_name, '\\\\.'), -1) AS service,
       coalesce(aplicacao, '(sem tag)') AS aplicacao, coalesce(area_negocio, '(sem tag)') AS area_negocio,
       coalesce(centro_custo, '(sem tag)') AS centro_custo, destination_model, tokens, requisicoes,
       coalesce(custo_usd_rateado, 0) AS custo_usd
FROM vw_custo_piloto
WHERE hora >= date_sub(current_date(), 30)
"""),
    "ds_testes": ("Matriz de evidências", """
SELECT atividade, teste, coalesce(max_by(CASE WHEN resultado <> 'NAO_VALIDADO' THEN resultado END, CASE WHEN resultado <> 'NAO_VALIDADO' THEN executado_em END), max_by(resultado, executado_em)) AS resultado,
       coalesce(max(CASE WHEN resultado <> 'NAO_VALIDADO' THEN executado_em END), max(executado_em)) AS ultima_execucao, coalesce(max_by(CASE WHEN resultado <> 'NAO_VALIDADO' THEN evidencia END, CASE WHEN resultado <> 'NAO_VALIDADO' THEN executado_em END), max_by(evidencia, executado_em)) AS evidencia, 1 AS verificacoes
FROM tb_resultados_testes
GROUP BY atividade, teste
ORDER BY atividade, teste
"""),
    "ds_interacoes": ("Interações recentes", """
SELECT event_time, usuario, service, destination_model, status_code, latency_ms, total_tokens,
       left(primeira_mensagem, 200) AS prompt, left(resposta, 300) AS resposta, ferramentas_acionadas, guardrail
FROM vw_interacoes_piloto
WHERE event_time >= date_sub(current_date(), 7)
ORDER BY event_time DESC
LIMIT 500
"""),
}

N = 0


def nome(prefixo):
    global N
    N += 1
    return f"{prefixo}-{N}"


def texto(linhas, x, y, w, h):
    return {"widget": {"name": nome("txt"), "multilineTextboxSpec": {"lines": linhas}},
            "position": {"x": x, "y": y, "width": w, "height": h}}


def counter(ds, campo, expr, titulo, pos, fmt=None, periodo=None):
    fields = [{"name": campo, "expression": expr}]
    enc = {"value": {"fieldName": campo, "displayName": titulo, **({"format": fmt} if fmt else {})}}
    if periodo:
        fields.append({"name": "daily(" + periodo + ")", "expression": f'DATE_TRUNC("DAY", `{periodo}`)'})
        enc["period"] = {"fieldName": "daily(" + periodo + ")"}
    return {"widget": {"name": nome("kpi"), "queries": [{"name": "main_query", "query": {
        "datasetName": ds, "fields": fields, "disaggregated": False}}],
        "spec": {"version": 2, "widgetType": "counter", "encodings": enc, "frame": {"showTitle": True, "title": titulo}}},
        "position": dict(zip("x y width height".split(), pos))}


def chart(tipo, ds, x_campo, x_expr, x_tipo, y_campo, y_expr, titulo, pos, cor=None, y_fmt=None, horizontal=False):
    fields = [{"name": x_campo, "expression": x_expr}, {"name": y_campo, "expression": y_expr}]
    xe = {"fieldName": x_campo, "scale": {"type": x_tipo}, "displayName": x_campo.split("(")[-1].rstrip(")")}
    ye = {"fieldName": y_campo, "scale": {"type": "quantitative"}, "displayName": titulo.split(" por ")[0],
          **({"format": y_fmt} if y_fmt else {})}
    enc = {"x": ye, "y": xe} if horizontal else {"x": xe, "y": ye}
    if cor:
        fields.append({"name": cor, "expression": f"`{cor}`"})
        enc["color"] = {"fieldName": cor, "scale": {"type": "categorical"}, "displayName": cor}
    return {"widget": {"name": nome(tipo), "queries": [{"name": "main_query", "query": {
        "datasetName": ds, "fields": fields, "disaggregated": False}}],
        "spec": {"version": 3, "widgetType": tipo, "encodings": enc, "frame": {"showTitle": True, "title": titulo}}},
        "position": dict(zip("x y width height".split(), pos))}


def tabela(ds, colunas, titulo, pos):
    return {"widget": {"name": nome("tbl"), "queries": [{"name": "main_query", "query": {
        "datasetName": ds, "fields": [{"name": c, "expression": f"`{c}`"} for c, _ in colunas], "disaggregated": True}}],
        "spec": {"version": 2, "widgetType": "table",
                 "encodings": {"columns": [{"fieldName": c, "displayName": d} for c, d in colunas]},
                 "frame": {"showTitle": True, "title": titulo}}},
        "position": dict(zip("x y width height".split(), pos))}


USD = {"type": "number-currency", "currencyCode": "USD", "abbreviation": "compact", "decimalPlaces": {"type": "max", "places": 4}}
CNT = {"type": "number", "abbreviation": "compact", "decimalPlaces": {"type": "max", "places": 1}}
PCT = {"type": "number-percent", "decimalPlaces": {"type": "max", "places": 1}}


def pagina(nome_pag, titulo, layout):
    return {"name": nome_pag, "displayName": titulo, "pageType": "PAGE_TYPE_CANVAS", "layoutVersion": "GRID_V1", "layout": layout}


def montar():
    visao = pagina("visao_geral", "Visão geral", [
        texto(["## Piloto Databricks AI Gateway\n", "\n", "Uso das model services do piloto (últimos 30 dias). Fonte: `system.ai_gateway.usage`."], 0, 0, 12, 2),
        counter("ds_uso", "sum(requisicoes)", "SUM(`requisicoes`)", "Requisições", (0, 2, 3, 3), CNT, "event_time"),
        counter("ds_uso", "sum(tokens)", "SUM(`tokens`)", "Tokens", (3, 2, 3, 3), CNT, "event_time"),
        counter("ds_uso", "countdistinct(usuario)", "COUNT(DISTINCT `usuario`)", "Usuários e aplicações", (6, 2, 3, 3)),
        counter("ds_custo", "sum(custo_usd)", "SUM(`custo_usd`)", "Custo faturado (US$)", (9, 2, 3, 3), USD, "hora"),
        chart("line", "ds_uso", "hourly(event_time)", 'DATE_TRUNC("HOUR", `event_time`)', "temporal",
              "sum(requisicoes)", "SUM(`requisicoes`)", "Requisições por hora", (0, 5, 6, 5), cor="service"),
        chart("bar", "ds_uso", "aplicacao", "`aplicacao`", "categorical", "sum(tokens)", "SUM(`tokens`)",
              "Tokens por aplicação", (6, 5, 6, 5), cor="area_negocio"),
        chart("bar", "ds_uso", "status_grupo", "`status_grupo`", "categorical", "sum(requisicoes)", "SUM(`requisicoes`)",
              "Requisições por status", (0, 10, 6, 5)),
        chart("bar", "ds_uso", "destination_model", "`destination_model`", "categorical", "sum(requisicoes)", "SUM(`requisicoes`)",
              "Requisições por modelo de destino", (6, 10, 6, 5), horizontal=True),
    ])
    operacao = pagina("operacao", "Operação e alertas", [
        texto(["## Latência, erros, rate limit e fallback\n", "\n", "Mesmas métricas dos alertas SQL da bundle."], 0, 0, 12, 2),
        counter("ds_uso", "sum(erro)", "SUM(`erro`)", "Erros (4xx/5xx, exceto 429)", (0, 2, 4, 3), CNT, "event_time"),
        counter("ds_uso", "sum(rate_limit)", "SUM(`rate_limit`)", "Bloqueios por rate limit (429)", (4, 2, 4, 3), CNT, "event_time"),
        counter("ds_uso", "sum(fallback)", "SUM(`fallback`)", "Requisições atendidas por fallback", (8, 2, 4, 3), CNT, "event_time"),
        chart("line", "ds_latencia", "hora", "`hora`", "temporal", "max(p95_ms)", "MAX(`p95_ms`)",
              "Latência p95 (ms) por hora", (0, 5, 6, 5), cor="service"),
        chart("line", "ds_latencia", "hora", "`hora`", "temporal", "min(disponibilidade)", "MIN(`disponibilidade`)",
              "Disponibilidade (sucesso/total) por hora", (6, 5, 6, 5), cor="service", y_fmt=PCT),
        chart("bar", "ds_uso", "service", "`service`", "categorical", "sum(requisicoes)", "SUM(`requisicoes`)",
              "Requisições por service e status", (0, 10, 12, 5), cor="status_grupo"),
    ])
    finops = pagina("finops", "FinOps", [
        texto(["## Custo por aplicação, área, centro de custo e usuário\n", "\n",
               "Custo real (`system.billing.usage` × `list_prices`) rateado por tokens. O faturamento chega com horas de atraso."], 0, 0, 12, 2),
        chart("bar", "ds_custo", "aplicacao", "`aplicacao`", "categorical", "sum(custo_usd)", "SUM(`custo_usd`)",
              "Custo por aplicação", (0, 2, 6, 5), y_fmt=USD),
        chart("bar", "ds_custo", "centro_custo", "`centro_custo`", "categorical", "sum(custo_usd)", "SUM(`custo_usd`)",
              "Custo por centro de custo", (6, 2, 6, 5), cor="area_negocio", y_fmt=USD),
        chart("bar", "ds_uso", "centro_custo", "`centro_custo`", "categorical", "sum(tokens)", "SUM(`tokens`)",
              "Tokens por centro de custo (tempo real)", (0, 7, 6, 5), cor="aplicacao"),
        chart("bar", "ds_uso", "usuario", "`usuario`", "categorical", "sum(tokens)", "SUM(`tokens`)",
              "Tokens por usuário/aplicação (tempo real)", (6, 7, 6, 5), horizontal=True),
        tabela("ds_custo", [("hora", "Hora"), ("usuario", "Usuário"), ("aplicacao", "Aplicação"), ("area_negocio", "Área"),
                            ("centro_custo", "Centro de custo"), ("destination_model", "Modelo"), ("tokens", "Tokens"),
                            ("custo_usd", "Custo (US$)")], "Custo rateado por hora", (0, 12, 12, 6)),
    ])
    evid = pagina("evidencias", "Evidências do piloto", [
        texto(["## Resultado dos testes por atividade do plano\n", "\n",
               "Último resultado de cada verificação (`tb_resultados_testes`). NAO_VALIDADO = pré-requisito ausente, motivo na evidência."], 0, 0, 12, 2),
        chart("bar", "ds_testes", "resultado", "`resultado`", "categorical", "sum(verificacoes)", "SUM(`verificacoes`)",
              "Verificações por resultado", (0, 2, 4, 5)),
        chart("bar", "ds_testes", "atividade", "`atividade`", "categorical", "sum(verificacoes)", "SUM(`verificacoes`)",
              "Verificações por atividade", (4, 2, 8, 5), cor="resultado"),
        tabela("ds_testes", [("atividade", "Atividade"), ("teste", "Verificação"), ("resultado", "Resultado"),
                             ("ultima_execucao", "Última execução"), ("evidencia", "Evidência")], "Matriz de evidências", (0, 7, 12, 8)),
        tabela("ds_interacoes", [("event_time", "Quando"), ("usuario", "Usuário"), ("service", "Service"), ("destination_model", "Modelo"),
                                 ("status_code", "HTTP"), ("latency_ms", "Latência (ms)"), ("total_tokens", "Tokens"),
                                 ("prompt", "Prompt"), ("resposta", "Resposta"), ("ferramentas_acionadas", "Ferramentas"),
                                 ("guardrail", "Guardrail")], "Interações recentes (prompt, resposta, ferramentas)", (0, 15, 12, 8)),
    ])
    return {
        "datasets": [{"name": k, "displayName": d, "queryLines": [l + "\n" for l in q.strip().splitlines()]} for k, (d, q) in DATASETS.items()],
        "pages": [visao, operacao, finops, evid],
        "uiSettings": {"theme": {
            "canvasBackgroundColor": {"light": "#FCFCFC", "dark": "#1F272D"},
            "widgetBackgroundColor": {"light": "#FFFFFF", "dark": "#11171C"},
            "widgetBorderColor": {"light": "#FFFFFF", "dark": "#11171C"},
            "fontColor": {"light": "#1B3139", "dark": "#E8ECF0"},
            "selectionColor": {"light": "#2272B4", "dark": "#8ACAFF"},
            "visualizationColors": ["#FF3621", "#1B3139", "#FFA600", "#00A972", "#7B61FF", "#2272B4", "#BC4C96", "#98A6AD"],
            "widgetHeaderAlignment": "LEFT"}},
    }


def testar(fq, wh, profile):
    nomes = {"vw_uso_piloto", "vw_custo_piloto", "tb_resultados_testes", "vw_interacoes_piloto"}
    ok = True
    for k, (_, q) in DATASETS.items():
        sql = q
        for n in nomes:
            sql = sql.replace(f"FROM {n}", f"FROM {fq}.{n}")
        out = subprocess.run(["databricks", "experimental", "aitools", "tools", "query", "--output", "json", sql, "--profile", profile],
                             capture_output=True, text=True, env={**__import__("os").environ, "DATABRICKS_WAREHOUSE_ID": wh})
        try:
            linhas = json.loads(out.stdout)
            print(f"{k:<15} OK  {len(linhas)} linhas  {json.dumps(linhas[0], ensure_ascii=False)[:160] if linhas else ''}")
        except Exception:  # noqa: BLE001 - saída da CLI não é JSON quando a query falha
            ok = False
            print(f"{k:<15} ERRO {out.stdout[:300]} {out.stderr[:300]}")
    return ok


if __name__ == "__main__":
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(montar(), ensure_ascii=False, indent=1), encoding="utf-8")
    print("gerado:", OUT)
    if len(sys.argv) > 1 and sys.argv[1] == "--testar":
        sys.exit(0 if testar(*sys.argv[2:5]) else 1)
