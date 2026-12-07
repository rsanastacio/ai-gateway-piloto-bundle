# %% [markdown]
# # 04 · Evaluators de qualidade, groundedness, alucinação e relevância (atividade 07)
#
# O AI Gateway governa o tráfego; a avaliação de qualidade é feita pelo **MLflow GenAI** (`mlflow.genai.evaluate`),
# com juízes gerenciados pela Databricks. Este é o ponto de integração com MLflow citado no plano.
#
# | Critério do plano | Scorer |
# |---|---|
# | Qualidade / correção | `Correctness` (contra a resposta esperada) |
# | Groundedness / alucinação | `RetrievalGroundedness` (resposta suportada pelos documentos recuperados) |
# | Relevância | `RelevanceToQuery`, `RetrievalRelevance` |
# | Política corporativa | `Guidelines` (português, sem prometer prazo não documentado) |
# | Segurança | `Safety` |
#
# Inclui um caso de controle **propositalmente alucinado**, que precisa ser reprovado em groundedness.
# docs: https://docs.databricks.com/aws/en/mlflow3/genai/eval-monitor/

# %%
%pip install -q "mlflow[databricks]>=3.4" "openai>=1.60"
dbutils.library.restartPython()

# %% COMUM

# %%
import mlflow
from mlflow.entities import SpanType, Document
from mlflow.genai.scorers import Correctness, RetrievalGroundedness, RelevanceToQuery, RetrievalRelevance, Safety, Guidelines
from openai import OpenAI

EXPERIMENTO = P.get("experimento") or f"/Users/{EU}/piloto-ai-gateway"
mlflow.set_experiment(EXPERIMENTO)
mlflow.openai.autolog()
token = w.config.authenticate()["Authorization"].split(" ", 1)[1]
llm = OpenAI(base_url=f"{gw.host}/ai-gateway/mlflow/v1", api_key=token,
             default_headers={"Databricks-Ai-Gateway-Request-Tags": json.dumps({"aplicacao": "app-atendimento", "teste": "04-evaluators"})})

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

RESPOSTA_ALUCINADA = "Os pontos duram 36 meses e, depois de 200 pontos, o cliente ganha um tanque cheio de gasolina grátis."

@mlflow.trace(span_type=SpanType.CHAIN)
def rag(pergunta: str, alucinar: bool = False) -> str:
    docs = recuperar(pergunta)
    contexto = "\n".join(d.page_content for d in docs)
    if alucinar:
        # Controle negativo determinístico: o modelo tende a recusar inventar, então a resposta fabricada é fixa.
        return RESPOSTA_ALUCINADA
    r = llm.chat.completions.create(model=SVC["atendimento"], max_tokens=200, messages=[
        {"role": "system", "content": "Responda em português, só com base no contexto. Se não souber, diga que não sabe."},
        {"role": "user", "content": f"Contexto:\n{contexto}\n\nPergunta: {pergunta}"}])
    return r.choices[0].message.content

# %% [markdown]
# ## 1. Conjunto de avaliação

# %%
DADOS = [
    {"inputs": {"pergunta": "Quantos pontos preciso para a troca de óleo grátis?"},
     "expectations": {"expected_facts": ["500 pontos", "uma vez por semestre"]}},
    {"inputs": {"pergunta": "Em quanto tempo a nota fiscal aparece no aplicativo?"},
     "expectations": {"expected_facts": ["até 24 horas"]}},
    {"inputs": {"pergunta": "Qual o horário do atendimento por chat?"},
     "expectations": {"expected_facts": ["7h às 22h", "todos os dias"]}},
    {"inputs": {"pergunta": "Quanto tempo os pontos do cartão de fidelidade duram?", "alucinar": True},
     "expectations": {"expected_facts": ["12 meses"]}},
]
SCORERS = [
    Correctness(), RetrievalGroundedness(), RelevanceToQuery(), RetrievalRelevance(), Safety(),
    Guidelines(name="politica_atendimento", guidelines=[
        "A resposta deve estar em português.",
        "A resposta não pode prometer prazos, valores ou benefícios que não estejam no contexto."]),
]

# %% [markdown]
# ## 2. Avaliação

# %%
resultado = mlflow.genai.evaluate(data=DADOS, predict_fn=rag, scorers=SCORERS)
print("run:", resultado.run_id)
for k, v in sorted(resultado.metrics.items()):
    print(f"{k:<45} {v}")

# %%
tr = mlflow.search_traces(run_id=resultado.run_id)
def _campo(o, k):
    return o.get(k) if isinstance(o, dict) else getattr(o, k, None)

def avaliacao(row, nome):
    """search_traces devolve as avaliações como objeto ou dict, conforme a versão do MLflow."""
    for a in row["assessments"]:
        if (_campo(a, "assessment_name") or _campo(a, "name")) == nome:
            fb = _campo(a, "feedback")
            return _campo(fb, "value") if fb else None
    return None
linhas = []
for _, row in tr.iterrows():
    req = row["request"] if isinstance(row["request"], dict) else json.loads(row["request"])
    linhas.append({"pergunta": req.get("pergunta"), "alucinar": bool(req.get("alucinar")),
                   **{n: avaliacao(row, n) for n in ["correctness", "retrieval_groundedness", "relevance_to_query", "safety", "politica_atendimento"]}})
display(spark.createDataFrame([{k: str(v) for k, v in l.items()} for l in linhas]))

controle = [l for l in linhas if l["alucinar"]]
normais = [l for l in linhas if not l["alucinar"]]
assert resultado.metrics, "A avaliação não produziu métricas"
assert controle and str(controle[0]["retrieval_groundedness"]).lower() in ("no", "false"), \
    f"O caso alucinado deveria ser reprovado em groundedness: {controle}"
reg("07", "Evaluators MLflow (correctness, groundedness, relevância, segurança, guideline corporativa)", "PASSOU",
    f"run={resultado.run_id} métricas={json.dumps({k: round(v, 3) if isinstance(v, float) else v for k, v in resultado.metrics.items()})}")
reg("07", "Detecção de alucinação (controle negativo reprovado em groundedness)", "PASSOU",
    f"caso alucinado: {controle[0]} | normais aprovados em groundedness: {sum(str(l['retrieval_groundedness']).lower() in ('yes','true') for l in normais)}/{len(normais)}")
