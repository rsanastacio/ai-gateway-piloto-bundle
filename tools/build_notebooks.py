"""Gera notebooks/*.ipynb a partir de tools/nb_src/*.py (formato percent).

Marcadores:
  # %% [markdown]   célula markdown (linhas com "# " no início)
  # %%              célula de código
  # %% COMUM        insere a célula de parâmetros/imports comum a todos os notebooks
Uso: python3 -I tools/build_notebooks.py
"""
import json
import pathlib

RAIZ = pathlib.Path(__file__).resolve().parents[1]
SRC = RAIZ / "tools" / "nb_src"
OUT = RAIZ / "notebooks"

PARAMS = [
    "catalog", "schema", "warehouse_id", "ambiente", "secret_scope", "sp_app_application_id",
    "modelo_principal", "modelo_fallback", "modelo_nao_homologado", "grupo_consumidores", "grupo_admins_ia",
    "budget_tag_key", "budget_tag_value", "budget_limite_usd", "account_id",
    "azure_openai_base_url", "azure_openai_deployment", "anthropic_habilitado", "webhook_url", "trace_table",
    "experimento", "mcp_connection", "vs_endpoint", "vs_embedding_model", "vector_search_habilitado", "provider_externo_simulado",
]

COMUM = f'''# Parâmetros vêm dos parâmetros do job (bundle). Rodando à mão, preencha os widgets.
PARAMS = {PARAMS!r}
for _p in PARAMS:
    dbutils.widgets.text(_p, "")
P = {{p: dbutils.widgets.get(p).strip() for p in PARAMS}}
assert P["catalog"] and P["schema"], "Informe catalog e schema (parâmetros do job)."

import os, sys, json, time
sys.path.append(os.path.abspath("../src"))
from databricks.sdk import WorkspaceClient
from piloto_gw import Gateway, Resposta, api, api_seguro, bloqueio_budget, cliente_sp, registrar, esperar_uso, tabela_resultados

CAT, SCH = P["catalog"], P["schema"]
FQ = f"{{CAT}}.{{SCH}}"
SVC = {{n: f"{{FQ}}.piloto_{{n}}" for n in ["atendimento", "backoffice", "failover", "roteamento", "nao_homologado"]}}
w = WorkspaceClient()
gw = Gateway(w)
EU = w.current_user.me().user_name
print("Workspace:", w.config.host, "| executando como:", EU)
print("Model services:", json.dumps(SVC, indent=1))

VS_ON = P["vector_search_habilitado"].lower() == "true"  # padrão (e execução manual sem parâmetro) = desligado
EXT_SIM = P["provider_externo_simulado"].lower() == "true"  # provider externo simulado só com o flag ligado

def reg(atividade, teste, resultado, evidencia):
    registrar(spark, CAT, SCH, atividade, teste, resultado, evidencia)

def parar_se_sp_bloqueado(sp_gw, atividade, teste):
    """O teste de budget (06) bloqueia o SP até o fim do mês. Sem SP, os testes dele não têm como rodar: registra e para."""
    b = bloqueio_budget(sp_gw, SVC["atendimento"])
    if b:
        reg(atividade, teste, "NAO_VALIDADO",
            f"SP da aplicação bloqueado pelo budget do piloto (efeito esperado do teste 10). Suba o limite do budget ou rode no próximo mês. {{b.resumo()}}")
        dbutils.notebook.exit("NAO_VALIDADO: SP bloqueado pelo budget")
'''


def celula(tipo, linhas):
    texto = "\n".join(linhas).strip("\n")
    if tipo == "markdown":
        texto = "\n".join(l[2:] if l.startswith("# ") else l.lstrip("#") for l in texto.splitlines())
        return {"cell_type": "markdown", "metadata": {}, "source": texto.splitlines(keepends=True)}
    return {"cell_type": "code", "metadata": {}, "execution_count": None, "outputs": [],
            "source": texto.splitlines(keepends=True)}


def converter(caminho):
    cells, tipo, buf = [], None, []

    def fechar():
        if tipo and "\n".join(buf).strip():
            cells.append(celula(tipo, buf))

    for linha in caminho.read_text(encoding="utf-8").splitlines():
        if linha.startswith("# %%"):
            fechar()
            buf = []
            marca = linha[4:].strip()
            if marca == "COMUM":
                cells.append(celula("code", COMUM.splitlines()))
                tipo = None
            else:
                tipo = "markdown" if marca == "[markdown]" else "code"
            continue
        buf.append(linha)
    fechar()
    return {
        "cells": cells,
        "metadata": {
            "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
            "language_info": {"name": "python"},
        },
        "nbformat": 4,
        "nbformat_minor": 5,
    }


def main():
    OUT.mkdir(exist_ok=True)
    for src in sorted(SRC.glob("*.py")):
        nb = converter(src)
        (OUT / f"{src.stem}.ipynb").write_text(json.dumps(nb, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"{src.stem}.ipynb ({len(nb['cells'])} células)")


if __name__ == "__main__":
    main()
