# %% [markdown]
# # 03 · Rastreabilidade ponta a ponta de RAG e agentes (atividade 06)
#
# RAG com **Vector Search** (índice `idx_base_conhecimento`, criado pelo setup) e um agente com ferramenta, instrumentados com **MLflow Tracing**.
# O LLM é chamado pelo AI Gateway; o trace mostra a busca no índice (`RETRIEVER`, com scores), a ferramenta (`TOOL`) e cada chamada ao LLM.
# O `teste_id` vai como request tag, então o trace do MLflow e a linha do gateway se cruzam.
# docs: https://docs.databricks.com/aws/en/mlflow3/genai/tracing/

# %%
%pip install -q "mlflow[databricks]>=3.4" "openai>=1.60"
dbutils.library.restartPython()

# %% COMUM

# %%
import uuid, mlflow
from mlflow.entities import SpanType, Document
from openai import OpenAI

EXPERIMENTO = P.get("experimento") or f"/Users/{EU}/piloto-ai-gateway"
mlflow.set_experiment(EXPERIMENTO)
mlflow.openai.autolog()
TESTE_ID = f"rag-{uuid.uuid4().hex[:8]}"
token = w.config.authenticate()["Authorization"].split(" ", 1)[1]
llm = OpenAI(base_url=f"{gw.host}/ai-gateway/mlflow/v1", api_key=token,
             default_headers={"Databricks-Ai-Gateway-Request-Tags": json.dumps({"teste_id": TESTE_ID, "aplicacao": "app-atendimento"})})
MODELO = SVC["atendimento"]
print("experimento:", EXPERIMENTO, "| teste_id:", TESTE_ID)

# %% [markdown]
# ## 1. RAG instrumentado

# %%
IDX_KB = f"{FQ}.idx_base_conhecimento"  # criado pelo job de setup (seção 7b) quando vector_search_habilitado=true

if VS_ON:
    @mlflow.trace(span_type=SpanType.RETRIEVER, attributes={"retriever": "vector_search", "vector_search.index": IDX_KB,
                                                            "vector_search.endpoint": P["vs_endpoint"],
                                                            "vector_search.embedding_model": P["vs_embedding_model"]})
    def recuperar(pergunta: str, k: int = 2) -> list[Document]:
        """Busca semântica no índice Vector Search; o span mostra índice, consulta, chunks e scores."""
        r = w.vector_search_indexes.query_index(index_name=IDX_KB, columns=["id", "titulo", "conteudo"],
                                                 query_text=pergunta, num_results=k)
        return [Document(page_content=row[2], metadata={"doc_uri": row[0], "titulo": row[1], "score": round(row[-1], 4)})
                for row in r.result.data_array]
else:
    BASE_KB = [r.asDict() for r in spark.table(f"{FQ}.tb_base_conhecimento").collect()]

    @mlflow.trace(span_type=SpanType.RETRIEVER, attributes={"retriever": "palavra-chave (vector_search_habilitado=false)",
                                                            "tabela": f"{FQ}.tb_base_conhecimento"})
    def recuperar(pergunta: str, k: int = 2) -> list[Document]:
        """Sem Vector Search: pontua documentos pela quantidade de termos da pergunta."""
        termos = {t.strip("?.,!").lower() for t in pergunta.split() if len(t) > 3}
        pont = sorted(((sum(t in d["conteudo"].lower() for t in termos), d) for d in BASE_KB), key=lambda x: -x[0])
        return [Document(page_content=d["conteudo"], metadata={"doc_uri": d["id"], "titulo": d["titulo"], "score": float(n)})
                for n, d in pont[:k]]
print("retriever:", "Vector Search" if VS_ON else "palavra-chave")

@mlflow.trace(span_type=SpanType.CHAIN)
def rag(pergunta: str) -> str:
    docs = recuperar(pergunta)
    contexto = "\n".join(f"[{d.metadata['doc_uri']}] {d.page_content}" for d in docs)
    r = llm.chat.completions.create(model=MODELO, max_tokens=200, messages=[
        {"role": "system", "content": "Responda só com base no contexto e cite o id do documento. Se não souber, diga que não sabe."},
        {"role": "user", "content": f"Contexto:\n{contexto}\n\nPergunta: {pergunta}"}])
    return r.choices[0].message.content

resp_rag = rag("Quantos pontos preciso para ganhar a troca de óleo?")
trace_rag = mlflow.get_last_active_trace_id()
print(resp_rag, "\ntrace:", trace_rag)

# %% [markdown]
# ## 2. Agente com ferramentas MCP + Vector Search
#
# As ferramentas vêm de dois servidores MCP, descobertas em tempo de execução (`tools/list`):
#
# | Servidor MCP | Rota | Uso |
# |---|---|---|
# | `system.ai.dbsql` | `/ai-gateway/mcp-services/system.ai.dbsql` (MCP service do Unity Gateway) | `execute_sql` em `tb_pedidos` |
# | Vector Search do schema | `/api/2.0/mcp/vector-search/<catalog>/<schema>` (MCP gerenciado, o mesmo que o `ug` registra) | busca no índice `idx_base_conhecimento` |
#
# Registrar o índice como MCP service em `/ai-gateway/mcp-services/` exige uma UC connection (`CREATE CONNECTION`).
# As duas rotas usam a identidade do usuário: grants do UC no índice e nas tabelas valem nas chamadas.
# No trace, cada chamada é um span `TOOL` com servidor, ferramenta, argumentos e resultado.

# %%
import requests
MCP_DBSQL = "system.ai.dbsql"

class ClienteMCP:
    """Cliente JSON-RPC mínimo (sem sessão) para um servidor MCP do workspace."""
    def __init__(self, gateway: Gateway, nome: str, path: str):
        self.gw, self.nome, self.url, self.rid = gateway, nome, f"{gateway.host}{path}", 0

    def chamar(self, metodo: str, params: dict | None = None) -> dict:
        self.rid += 1
        h = self.gw._headers({"teste_id": TESTE_ID})
        h["Accept"] = "application/json, text/event-stream"
        r = requests.post(self.url, headers=h, timeout=180,
                          json={"jsonrpc": "2.0", "id": self.rid, "method": metodo, **({"params": params} if params else {})})
        r.raise_for_status()
        corpo = r.json()
        if "error" in corpo:
            raise RuntimeError(f"MCP {self.nome} {metodo}: {corpo['error']}")
        return corpo["result"]

servidores = [ClienteMCP(gw, MCP_DBSQL, f"/ai-gateway/mcp-services/{MCP_DBSQL}")]
if VS_ON:
    servidores.append(ClienteMCP(gw, f"vector-search:{FQ}", f"/api/2.0/mcp/vector-search/{CAT}/{SCH}"))
DONO, FERRAMENTAS = {}, []
for srv in servidores:
    srv.chamar("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "piloto-agente", "version": "1"}})
    for t in srv.chamar("tools/list")["tools"]:
        DONO[t["name"]] = srv
        # O inputSchema do MCP vira o JSON Schema de function calling: o modelo vê as ferramentas dos servidores.
        FERRAMENTAS.append({"type": "function", "function": {"name": t["name"], "description": t.get("description", "")[:1000],
                                                             "parameters": t.get("inputSchema", {"type": "object", "properties": {}})}})
FERR_VS = next((n for n, srv in DONO.items() if srv.nome.startswith("vector-search:") and "idx_base_conhecimento" in n), None)
print({n: srv.nome for n, srv in DONO.items()})

@mlflow.trace(span_type=SpanType.TOOL)
def ferramenta_mcp(nome: str, argumentos: dict) -> str:
    """Executa a ferramenta no servidor MCP que a expôs; o span guarda servidor, URL, argumentos e resultado."""
    srv = DONO[nome]
    mlflow.get_current_active_span().set_attributes({"mcp.server": srv.nome, "mcp.url": srv.url, "mcp.tool": nome})
    res = srv.chamar("tools/call", {"name": nome, "arguments": argumentos})
    return "\n".join(c.get("text", "") for c in res.get("content", []))[:6000]

COMO_BUSCAR = (f"use a ferramenta {FERR_VS} (busca semântica na base de conhecimento)" if FERR_VS else
               f"use execute_sql com SELECT id, titulo, conteudo FROM {FQ}.tb_base_conhecimento WHERE conteudo ILIKE '%<termo>%'")
SISTEMA = f"""Você é o assistente de atendimento. Use SOMENTE as ferramentas para buscar informação; responda em português.
- Dúvidas sobre programa de fidelidade, horários, pagamento, nota fiscal e serviços: {COMO_BUSCAR} e cite o id do documento.
- Status de pedido: use execute_sql com SELECT numero_pedido, status, previsao_entrega FROM {FQ}.tb_pedidos WHERE numero_pedido = '<numero>'.
  Se execute_sql devolver statement_id pendente, use poll_sql_result."""

@mlflow.trace(span_type=SpanType.AGENT)
def agente(pergunta: str) -> str:
    msgs = [{"role": "system", "content": SISTEMA}, {"role": "user", "content": pergunta}]
    for _ in range(6):
        r = llm.chat.completions.create(model=MODELO, max_tokens=500, messages=msgs, tools=FERRAMENTAS)
        m = r.choices[0].message
        if not m.tool_calls:
            return m.content
        msgs.append(m.model_dump(exclude_none=True))
        for tc in m.tool_calls:
            saida = ferramenta_mcp(tc.function.name, json.loads(tc.function.arguments or "{}"))
            msgs.append({"role": "tool", "tool_call_id": tc.id, "content": saida})
    raise RuntimeError("O agente não concluiu em 6 voltas")

resp_ag = agente("Onde está o meu pedido 98765? E quantos pontos preciso para ganhar a troca de óleo?")
trace_ag = mlflow.get_last_active_trace_id()
print(resp_ag, "\ntrace:", trace_ag)

# %% [markdown]
# ## 3. Conferência dos spans

# %%
def spans(trace_id):
    t = mlflow.get_trace(trace_id)
    return [(s.name, str(s.span_type)) for s in t.data.spans], t

sp_rag, t_rag = spans(trace_rag)
sp_ag, t_ag = spans(trace_ag)
print("RAG   :", sp_rag)
print("Agente:", sp_ag)
docs_rec = [s for s in t_rag.data.spans if str(s.span_type) == "RETRIEVER"][0].outputs
print("Documentos recuperados:", docs_rec)
tipos_rag = {t for _, t in sp_rag}
tipos_ag = {t for _, t in sp_ag}
assert "RETRIEVER" in tipos_rag and "CHAT_MODEL" in tipos_rag, tipos_rag
assert "TOOL" in tipos_ag and "AGENT" in tipos_ag, tipos_ag
sqls = [json.dumps(s_.inputs, ensure_ascii=False) for s_ in t_ag.data.spans if str(s_.span_type) == "TOOL"]
print("chamadas MCP do agente:", sqls)
busca = FERR_VS or "tb_base_conhecimento"
assert any(busca in q for q in sqls), f"O agente não consultou a base de conhecimento ({busca}) pelo MCP"
assert any("tb_pedidos" in q for q in sqls), "O agente não consultou os pedidos pelo MCP (system.ai.dbsql)"
assert all("score" in (d.get("metadata") or {}) for d in docs_rec), f"O retriever não devolveu score: {docs_rec}"
reg("06", "Trace de RAG com documentos recuperados do Vector Search e chamada ao LLM via gateway" if VS_ON
    else "Trace de RAG com documentos recuperados (palavra-chave, sem Vector Search) e chamada ao LLM via gateway", "PASSOU",
    f"experimento={EXPERIMENTO} trace={trace_rag} spans={sp_rag} índice={IDX_KB} docs={[(d['metadata']['doc_uri'], d['metadata']['score']) for d in docs_rec]}")
reg("06", "Agente com ferramentas MCP (system.ai.dbsql pelo gateway + Vector Search MCP) consultando base e pedidos" if VS_ON
    else "Agente com ferramentas MCP (system.ai.dbsql pelo gateway) consultando base e pedidos, sem Vector Search", "PASSOU",
    f"trace={trace_ag} spans={sp_ag} ferramentas={ {n: s_.nome for n, s_ in DONO.items()} } chamadas={sqls}"[:3900])

# %% [markdown]
# ## 4. Cruzamento trace MLflow × registro do gateway
#
# As chamadas ao LLM do trace aparecem em `system.ai_gateway.usage` com a mesma tag `teste_id`.

# %%
n = esperar_uso(spark, f"request_tags['teste_id'] = '{TESTE_ID}'", minimo=3)
print("chamadas do RAG/agente registradas no gateway:", n)
if n >= 3:
    display(spark.sql(f"SELECT event_time, requester, destination_model, input_tokens, output_tokens, latency_ms FROM {FQ}.vw_uso_piloto WHERE request_tags['teste_id'] = '{TESTE_ID}' ORDER BY event_time"))
    reg("06", "Chamadas do trace registradas no gateway (mesmo teste_id)", "PASSOU", f"{n} linhas em system.ai_gateway.usage")
else:
    reg("06", "Chamadas do trace registradas no gateway (mesmo teste_id)", "NAO_VALIDADO",
        f"{n} linhas após 15 min (entrega até 1 h). teste_id={TESTE_ID}; reconferir no notebook 13.")
