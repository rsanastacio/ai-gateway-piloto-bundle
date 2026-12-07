"""Utilitários do piloto Databricks AI Gateway: chamadas ao gateway, API REST e registro de evidências.

Os notebooks importam este pacote a partir dos arquivos da bundle (sys.path aponta para ../src).
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import requests
from databricks.sdk import WorkspaceClient

# docs: https://docs.databricks.com/aws/en/ai-gateway/usage-tracking
HEADER_TAGS = "Databricks-Ai-Gateway-Request-Tags"


@dataclass
class Resposta:
    status: int
    corpo: dict
    latencia_ms: float
    headers: dict = field(default_factory=dict)

    @property
    def texto(self) -> str:
        if "choices" in self.corpo:
            esc = (self.corpo.get("choices") or [{}])[0]
            msg = esc.get("message") or {}
            if msg.get("content"):
                return msg["content"]
            # Sem texto: recusa do modelo, chamada de ferramenta ou limite de tokens.
            return f"[sem texto: finish_reason={esc.get('finish_reason')} refusal={msg.get('refusal')} tool_calls={bool(msg.get('tool_calls'))}]"
        if "content" in self.corpo and isinstance(self.corpo["content"], list):
            return "".join(b.get("text", "") for b in self.corpo["content"] if isinstance(b, dict))
        return json.dumps(self.corpo, ensure_ascii=False)[:500]

    @property
    def politica(self) -> dict | None:
        """Bloqueio de guardrail: o gateway devolve 200 com o motivo em databricks_service_policy."""
        return self.corpo.get("databricks_service_policy")

    @property
    def erro(self) -> str:
        e = self.corpo.get("error") or self.corpo.get("message") or self.corpo.get("raw") or ""
        return e if isinstance(e, str) else json.dumps(e, ensure_ascii=False)

    def resumo(self) -> str:
        base = f"HTTP {self.status} | {self.latencia_ms:.0f} ms"
        if self.politica:
            return f"{base} | POLICY: {json.dumps(self.politica, ensure_ascii=False)[:300]}"
        if self.status >= 400:
            return f"{base} | {self.erro[:300]}"
        return f"{base} | {self.texto[:200]!r}"


class Gateway:
    """Cliente do Unity AI Gateway com a identidade do WorkspaceClient informado (usuário do job ou SP)."""

    def __init__(self, w: WorkspaceClient | None = None):
        self.w = w or WorkspaceClient()
        self.host = self.w.config.host.rstrip("/")

    def _headers(self, tags: dict | None = None) -> dict:
        h = dict(self.w.config.authenticate())
        h["Content-Type"] = "application/json"
        if tags:
            h[HEADER_TAGS] = json.dumps(tags)
        return h

    def _post(self, path: str, body: dict, tags: dict | None, timeout: int) -> Resposta:
        t0 = time.perf_counter()
        r = requests.post(f"{self.host}{path}", headers=self._headers(tags), json=body, timeout=timeout)
        ms = (time.perf_counter() - t0) * 1000
        try:
            corpo = r.json()
        except ValueError:
            corpo = {"raw": r.text[:2000]}
        return Resposta(r.status_code, corpo if isinstance(corpo, dict) else {"raw": corpo}, ms, dict(r.headers))

    def chat(self, model: str, messages: list | str, max_tokens: int = 300, tags: dict | None = None,
             timeout: int = 180, **extra) -> Resposta:
        """API unificada (formato OpenAI chat completions)."""
        if isinstance(messages, str):
            messages = [{"role": "user", "content": messages}]
        body = {"model": model, "messages": messages, "max_tokens": max_tokens, **extra}
        return self._post("/ai-gateway/mlflow/v1/chat/completions", body, tags, timeout)

    def anthropic(self, model: str, prompt: str, max_tokens: int = 300, tags: dict | None = None,
                  timeout: int = 180) -> Resposta:
        """API nativa Anthropic Messages, para services com destino Claude."""
        body = {"model": model, "max_tokens": max_tokens, "messages": [{"role": "user", "content": prompt}]}
        return self._post("/ai-gateway/anthropic/v1/messages", body, tags, timeout)

    def serving_direto(self, endpoint: str, prompt: str, max_tokens: int = 50, timeout: int = 180) -> Resposta:
        """Chamada direta ao endpoint pay-per-token, sem passar por uma model service do piloto."""
        body = {"messages": [{"role": "user", "content": prompt}], "max_tokens": max_tokens}
        return self._post(f"/serving-endpoints/{endpoint}/invocations", body, None, timeout)


def cliente_sp(dbutils, scope: str, host: str) -> WorkspaceClient:
    """WorkspaceClient com o SP da aplicação (OAuth M2M). O secret vem do secret scope."""
    return WorkspaceClient(
        host=host,
        client_id=dbutils.secrets.get(scope, "sp_app_client_id"),
        client_secret=dbutils.secrets.get(scope, "sp_app_client_secret"),
        auth_type="oauth-m2m",
    )


def bloqueio_budget(gw: "Gateway", servico: str) -> "Resposta | None":
    """Devolve a resposta se o principal estiver bloqueado por budget (403 com 'Budget' no erro); senão None."""
    r = gw.chat(servico, "Responda só: ok", max_tokens=5, tags={"teste": "verificacao-budget"})
    return r if r.status == 403 and "budget" in r.erro.lower() else None


def api(w: WorkspaceClient, method: str, path: str, body: dict | None = None, query: dict | None = None) -> Any:
    return w.api_client.do(method, path, body=body, query=query)


def api_seguro(w: WorkspaceClient, method: str, path: str, body: dict | None = None,
               query: dict | None = None) -> tuple[bool, Any]:
    """Para chamadas cuja falha é um resultado de teste (ex.: preview desligado). Devolve (ok, resposta|erro)."""
    try:
        return True, api(w, method, path, body, query)
    except Exception as e:  # noqa: BLE001 - o erro vira evidência e o chamador decide se re-sobe
        return False, f"{type(e).__name__}: {e}"


def tabela_resultados(catalog: str, schema: str) -> str:
    return f"`{catalog}`.`{schema}`.tb_resultados_testes"


def registrar(spark, catalog: str, schema: str, atividade: str, teste: str, resultado: str, evidencia: str) -> None:
    """Grava uma evidência. resultado: PASSOU | FALHOU | NAO_VALIDADO (pré-requisito ausente, motivo na evidência)."""
    assert resultado in ("PASSOU", "FALHOU", "NAO_VALIDADO"), resultado
    linha = [(datetime.now(timezone.utc), atividade, teste, resultado, evidencia[:4000])]
    df = spark.createDataFrame(linha, "executado_em timestamp, atividade string, teste string, resultado string, evidencia string")
    df.write.mode("append").saveAsTable(tabela_resultados(catalog, schema))
    print(f"[{resultado}] {atividade} | {teste} | {evidencia[:300]}")


def esperar_uso(spark, filtro_sql: str, minimo: int = 1, timeout_s: int = 900, intervalo_s: int = 60) -> int:
    """Espera linhas em system.ai_gateway.usage (entrega típica em minutos, até 1 h). Devolve a contagem final."""
    fim = time.time() + timeout_s
    n = 0
    while time.time() < fim:
        n = spark.sql(f"SELECT count(*) n FROM system.ai_gateway.usage WHERE {filtro_sql}").first()["n"]
        if n >= minimo:
            return n
        time.sleep(intervalo_s)
    return n
