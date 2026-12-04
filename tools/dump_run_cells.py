"""Mostra a saída de cada célula de cada task de uma run de job (validação célula a célula).

Uso: python3 -I tools/dump_run_cells.py <run_id> <profile> [max_chars_por_celula]
"""
import base64
import json
import re
import subprocess
import sys
import urllib.parse


def cli(*args):
    return json.loads(subprocess.check_output(["databricks", *args, "-o", "json"], text=True))


def celulas(task_run_id, profile):
    exp = cli("jobs", "export-run", str(task_run_id), "--views-to-export", "CODE", "--profile", profile)
    html = exp["views"][0]["content"]
    m = re.search(r"__DATABRICKS_NOTEBOOK_MODEL = '([^']+)'", html)
    modelo = json.loads(urllib.parse.unquote(base64.b64decode(m.group(1)).decode()))
    return modelo["commands"]


def texto_resultado(res):
    if not res:
        return ""
    t = res.get("type")
    d = res.get("data")
    if t == "table":
        cols = [c.get("name") for c in res.get("schema", [])]
        return f"[tabela {len(d or [])} linhas] cols={cols} primeira={d[0] if d else None}"
    if isinstance(d, list):
        return "\n".join(str(x.get("data", x)) if isinstance(x, dict) else str(x) for x in d)
    return str(d)


def main():
    run_id, profile = sys.argv[1], sys.argv[2]
    lim = int(sys.argv[3]) if len(sys.argv) > 3 else 1500
    run = cli("jobs", "get-run", run_id, "--profile", profile)
    for task in run.get("tasks", []):
        estado = task.get("state", {})
        print(f"\n{'=' * 100}\nTASK {task['task_key']} | {estado.get('result_state')} | {estado.get('state_message', '')[:200]}")
        try:
            cmds = celulas(task["run_id"], profile)
        except Exception as e:  # noqa: BLE001 - task sem notebook exportável (ex.: pulada)
            print("  (sem export:", e, ")")
            continue
        for i, c in enumerate(cmds, 1):
            src = c.get("command", "").strip().splitlines()
            if not src or src[0].startswith("%md"):
                continue
            res = c.get("results") or {}
            erro = c.get("errorSummary") or c.get("error") or ""
            print(f"\n--- célula {i}: {src[0][:90]}")
            saida = texto_resultado(res)
            if saida.strip():
                print(saida[:lim])
            if erro:
                print("ERRO:", re.sub(r"\x1b\[[0-9;]*m", "", str(erro))[:lim])


if __name__ == "__main__":
    main()
