# %% [markdown]
# # 03 · Rastreabilidade ponta a ponta de RAG e agentes (atividade 06)
#
# Um RAG mínimo (base de conhecimento em memória) e um agente com ferramenta, instrumentados com **MLflow Tracing**.
# O LLM é chamado pelo AI Gateway; o trace mostra recuperação (`RETRIEVER`), ferramenta (`TOOL`) e cada chamada ao LLM.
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
BASE = [
    {"id": "faq-01", "texto": "O cartão de fidelidade acumula 1 ponto a cada R$ 1 em combustível. Pontos expiram em 12 meses."},
    {"id": "faq-02", "texto": "A troca de óleo grátis vale para clientes com 500 pontos ou mais, uma vez por semestre."},
    {"id": "faq-03", "texto": "O atendimento por chat funciona das 7h às 22h, todos os dias. Fora desse horário, use o e-mail."},
    {"id": "faq-04", "texto": "Notas fiscais ficam disponíveis no aplicativo em até 24 horas após o abastecimento."},
]

@mlflow.trace(span_type=SpanType.RETRIEVER)
def recuperar(pergunta: str, k: int = 2) -> list[Document]:
    termos = {t.strip("?.,!").lower() for t in pergunta.split() if len(t) > 3}
    pont = sorted(BASE, key=lambda d: -sum(t in d["texto"].lower() for t in termos))
    return [Document(page_content=d["texto"], metadata={"doc_uri": d["id"]}) for d in pont[:k]]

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
# ## 2. Agente com ferramenta (etapas intermediárias)

# %%
@mlflow.trace(span_type=SpanType.TOOL)
def consultar_status_pedido(numero_pedido: str) -> dict:
    return {"numero_pedido": numero_pedido, "status": "em rota de entrega", "previsao": "amanhã até 18h"}

FERRAMENTAS = [{"type": "function", "function": {
    "name": "consultar_status_pedido", "description": "Consulta o status de um pedido pelo número.",
    "parameters": {"type": "object", "properties": {"numero_pedido": {"type": "string"}}, "required": ["numero_pedido"]}}}]

@mlflow.trace(span_type=SpanType.AGENT)
def agente(pergunta: str) -> str:
    msgs = [{"role": "user", "content": pergunta}]
    for _ in range(3):
        r = llm.chat.completions.create(model=MODELO, max_tokens=300, messages=msgs, tools=FERRAMENTAS)
        m = r.choices[0].message
        if not m.tool_calls:
            return m.content
        msgs.append(m.model_dump(exclude_none=True))
        for tc in m.tool_calls:
            saida = consultar_status_pedido(**json.loads(tc.function.arguments))
            msgs.append({"role": "tool", "tool_call_id": tc.id, "content": json.dumps(saida, ensure_ascii=False)})
    return m.content or ""

resp_ag = agente("Onde está o meu pedido 98765?")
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
reg("06", "Trace de RAG com documentos recuperados e chamada ao LLM via gateway", "PASSOU",
    f"experimento={EXPERIMENTO} trace={trace_rag} spans={sp_rag} docs={[d.get('metadata', {}).get('doc_uri') if isinstance(d, dict) else d for d in docs_rec]}")
reg("06", "Trace de agente com etapas intermediárias (LLM → ferramenta → LLM)", "PASSOU",
    f"trace={trace_ag} spans={sp_ag} teste_id={TESTE_ID}")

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
