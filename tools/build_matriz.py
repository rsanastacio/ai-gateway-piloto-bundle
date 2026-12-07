"""Gera docs/Matriz_Requisitos_Piloto_AI_Gateway.md (+ PDF) com o resultado real dos testes.

Uso: python3 -I tools/build_matriz.py <catalog.schema> <warehouse_id> <profile>
O resultado por atividade vem de tb_resultados_testes (último resultado de cada verificação).
"""
import json
import os
import re
import pathlib
import subprocess
import sys
from datetime import date

RAIZ = pathlib.Path(__file__).resolve().parents[1]
MD = RAIZ / "docs" / "Matriz_Requisitos_Piloto_AI_Gateway.md"
PDF = MD.with_suffix(".pdf")
CSS = RAIZ / "docs" / "estilo" / "matriz.css"
CONVERSOR = pathlib.Path.home() / ".vibe/marketplace/plugins/fe-specialized-agents/skills/markdown-to-pdf/resources/markdown_to_pdf.py"
PY_PDF = pathlib.Path.home() / ".venvs/md2pdf/bin/python"

AN, AC, AD, NA, NV = ("Atende nativamente", "Atende mediante configuração", "Atende mediante desenvolvimento complementar",
                      "Não atende", "Não validado")

# id, pilar, atividade, feature, implementação, como validar, classificação
ATIVIDADES = [
    ("01", "Centralização", "Provider e aplicação Azure integrados ao gateway",
     "Model Provider Service (Azure OpenAI) + Model Service",
     "`00_setup` cria `piloto_prov_azure_openai` (chave lida do secret scope) e `piloto_azure_openai` quando `azure_openai_base_url` é informado. Aplicação usa o SDK OpenAI com `base_url=<ws>/ai-gateway/mlflow/v1`.",
     "Job `testes` → task `centralizacao` (seção 4). Concluído pela Ipiranga; a bundle replica o padrão.", AC),
    ("02", "Centralização", "Outros providers (Anthropic, modelos nativos Databricks)",
     "Model Services `system.ai.*` (pay-per-token) e Model Provider Service Anthropic",
     "`piloto_atendimento` usa `system.ai.${modelo_principal}` com fallback `system.ai.${modelo_fallback}`. Provider Anthropic opcional (`anthropic_habilitado=true`).",
     "Task `centralizacao`: mesmo modelo por API OpenAI, Anthropic Messages e SDK `openai`; modelo nativo `system.ai.gpt-oss-120b`.", AC),
    ("03", "Centralização", "Copilot Studio e IA embarcada",
     "Conector Databricks (Power Platform), Genie como ferramenta, MCP services",
     "Fora da bundle. Documentado no manual *Microsoft Copilot Studio com Databricks e Unity AI Gateway*: o LLM do Copilot Studio não é roteável pelo gateway; dados e ferramentas, sim.",
     "Manual separado. Teste de MCP service pelo Copilot Studio a validar no tenant da Ipiranga.", NA + " (LLM) / " + AC + " (dados e ferramentas)"),
    ("04", "Observabilidade", "Dashboard complementar de Genie Agent / Genie One",
     "AI/BI Dashboard sobre `system.access.audit` e `system.access.assistant_events`",
     "Concluído (dashboard *Genie - Usage Monitor* no ipp-sandbox). A bundle traz o dashboard do gateway (`resources/observabilidade.yml`).",
     "Dashboard **[piloto-ai-gateway] Observabilidade e governança**.", AC),
    ("05", "Observabilidade", "Rastreabilidade: usuário, prompt, resposta, modelo, tokens, custo, latência, ferramentas",
     "`system.ai_gateway.usage` + inference tables (`*_payload`) + billing",
     "`vw_uso_piloto` (uso + tags), `vw_interacoes_piloto` (prompt, resposta, `tool_calls`, guardrail) e `vw_custo_piloto` (billing rateado).",
     "Task `rastreabilidade`: chamada simples + function calling com `teste_id`; job `evidencias` reconfere após a entrega (até 1 h).", AC),
    ("06", "Observabilidade", "Rastreabilidade ponta a ponta de RAG e agentes",
     "MLflow Tracing + Vector Search (índice delta sync) + MCP (system.ai.dbsql pelo gateway e MCP de Vector Search)",
     "`00_setup` cria `tb_base_conhecimento` e, com `vector_search_habilitado=true`, o índice `idx_base_conhecimento` (endpoint `piloto-ai-gateway-vs`, STORAGE_OPTIMIZED, embeddings `databricks-qwen3-embedding-0-6b`); com `false`, a busca é por palavra-chave e não há endpoint. `03_rag_agente_tracing`: RAG com span `RETRIEVER` (índice, documentos e scores) e agente cujas ferramentas vêm de `tools/list` em dois servidores MCP; LLM pelo gateway.",
     "Experimento MLflow: no trace do RAG, span `recuperar` com `vector_search.index` e score por documento; no trace do agente, spans `TOOL` com `mcp.server`, a busca no índice e a SQL em `tb_pedidos`.", AD),
    ("07", "Observabilidade", "Evaluators de qualidade, groundedness, alucinação e relevância",
     "MLflow GenAI `evaluate()` com juízes gerenciados",
     "`04_evaluators`: Correctness, RetrievalGroundedness, RelevanceToQuery, RetrievalRelevance, Safety e Guidelines (política corporativa); caso de controle alucinado.",
     "Run de avaliação no experimento; o caso alucinado precisa ser reprovado em groundedness.", AD),
    ("08", "FinOps", "Custos por provider, modelo, aplicação, usuário e área",
     "`system.ai_gateway.usage`, `system.billing.usage` (`AI_GATEWAY`) × `list_prices`",
     "`vw_custo_piloto` rateia o custo faturado por hora e service, proporcional aos tokens, entre usuário, aplicação, área e centro de custo.",
     "Task `finops` (seções 2 e 3) e página **FinOps** do dashboard.", AD),
    ("09", "FinOps", "Tags de aplicação, ambiente, projeto e centro de custo",
     "Tags UC na model service (`service_tags`) + header `Databricks-Ai-Gateway-Request-Tags`",
     "`00_setup` aplica `aplicacao`, `area_negocio`, `centro_custo`, `ambiente`, `projeto` e a tag de budget; a aplicação sobrescreve por requisição.",
     "Task `finops` (seção 1): `service_tags` e sobrescrita `CC-PROJETO-X` no registro de uso.", AC),
    ("10", "FinOps", "Budgets e bloqueio no atingimento",
     "Budget de conta `BUDGET_RESOURCE_TYPE_UNITY_AI_GATEWAY` por usuário com `BLOCK_USAGE`",
     "`scripts/01_budget.sh` (ou `00_setup` com `account_id`): escopo workspace + tag `budget_piloto`, limite mensal por usuário, e-mail.",
     "Job `teste_budget`: o SP consome até receber `403 ... Budget ... has reached its limit`; o usuário do job segue liberado.", AC),
    ("11", "Alertas", "Alertas de consumo, custo, erros, latência e indisponibilidade",
     "Alertas SQL (v2) sobre as views do piloto",
     "7 alertas em `resources/observabilidade.yml`: tokens/h, custo do dia, % de erro, p95, 5xx, 429 e teste de disparo.",
     "Lista de alertas no workspace; o alerta *Teste de disparo* notifica sempre que há uso no dia.", AC),
    ("12", "Alertas", "Notificações por Teams, e-mail, webhooks e ferramentas corporativas",
     "Notification destinations (Microsoft Teams, webhook genérico, e-mail)",
     "`00_setup` cria o destino a partir de `webhook_url`; os alertas usam `alert_subscriptions` (e-mail e/ou `destination_id`). Webhook genérico permite integrar ferramenta corporativa (ex.: Datadog).",
     "Receber o *Teste de disparo* no canal configurado. No fevm, o e-mail *Databricks SQL Alert: … Teste de disparo da notificação (TRIGGERED)* chegou.", AC),
    ("13", "Governança", "Guardrails nativos de segurança, privacidade e conteúdo",
     "Service policies: `system.ai.block_jailbreak`, `detect_sensitive_data`, `block_unsafe_content` (Beta)",
     "Anexo na UI da service (Beta). `00_setup` verifica se o recurso está habilitado e registra o motivo literal quando não está.",
     "Task `guardrails`: prompt injection, dado pessoal fictício e conteúdo inadequado precisam voltar com `databricks_service_policy`.", NV),
    ("14", "Governança", "Guardrails customizados (políticas corporativas)",
     "Service policy com função SQL do UC (`ALLOW`/`DENY`)",
     "`fn_guardrail_dados_pessoais_br` (CPF/CNPJ, LGPD) e `fn_guardrail_classificacao_informacao` (CONFIDENCIAL/RESTRITO), criadas e testadas pelo `00_setup`.",
     "`00_setup` (6 casos por SQL) e task `guardrails` (bloqueio real depois de anexar).", AD),
    ("15", "Governança", "Controle centralizado de acesso a modelos, providers e credenciais (UC)",
     "Grants UC (`EXECUTE`) em model services; credenciais no provider service",
     "Grants na bundle; SP da aplicação só nas services homologadas; chave do provider fora do alcance da aplicação.",
     "Task `acesso_credenciais`: homologado 200, revogação → negado, novo grant → 200; GET do provider sem a chave; SP sem leitura do secret.", AN),
    ("16", "Governança", "Bloqueio de modelos não autorizados e de contorno do gateway",
     "Ausência de `EXECUTE` (UC esconde o objeto) + restrição de `system.ai`",
     "`piloto_nao_homologado` sem grant para aplicações. O teste também tenta `system.ai.*` e `/serving-endpoints/<modelo>` direto.",
     "Task `acesso_credenciais` (seções 1 e 3). Contorno liberado vira FALHOU com a mitigação descrita.", AC),
    ("17", "Governança", "Permissões, segregação, auditoria, retenção e proteção dos logs",
     "UC grants, `system.access.audit`, propriedades Delta das inference tables",
     "Schema do piloto com leitura só para o grupo de governança; targets `dev`/`ipiranga` segregam ambiente; auditoria por `system.access.audit`.",
     "`00_setup` (grants) e task `acesso_credenciais` (seção 5).", AC),
    ("18", "Governança", "Rate limits por serviço e usuário",
     "Rate limits da model service (serviço, usuário padrão, SP, grupo)",
     "`piloto_atendimento`: 600/min serviço e limite por usuário; `piloto_backoffice`: 3/min para o SP da aplicação.",
     "Task `rate_limit`: sequência `[200,200,200,429,…]` e outro usuário com 200.", AN),
    ("19", "Escalabilidade", "Roteamento, fallback e resiliência",
     "Routing destinations (split de tráfego) e fallback destinations",
     "`piloto_atendimento`: fallback entre modelos hospedados pela Databricks. Com `provider_externo_simulado=true`, `piloto_failover` (primário externo simulado, HTTP 503) força o fallback. `piloto_roteamento`: troca de destino via API (A → B → 50/50) e restauração.",
     "Task `roteamento_fallback` e `routing_information.attempts` (`primario_indisponivel:502 → fallback_homologado:200`).", AN),
    ("20", "Escalabilidade", "Impacto na latência, performance e disponibilidade",
     "Medição cliente + `latency_ms` / `time_to_first_byte_ms` do gateway",
     "`11_latencia`: N chamadas intercaladas model service × endpoint pay-per-token direto, p50/p95 e taxa de sucesso.",
     "Task `latencia` e página **Operação** do dashboard.", AC),
    ("21", "Escalabilidade", "Esforço de integração, automação e padronização",
     "Bundle (IaC), SDK OpenAI/Anthropic padrão, `ug` para coding agents",
     "Nova aplicação = um bloco `model_services` no YAML + `base_url` e token no cliente. Sem chave de provider na aplicação.",
     "Task `centralizacao` (SDK em 3 linhas) e `bundle deploy` de um novo bloco.", AC),
    ("22", "Viabilidade financeira", "Custos do gateway, logs, processamento, avaliações e dashboards",
     "Billing `AI_GATEWAY`, tamanho das inference tables, `external_model_spend`",
     "Task `finops` (seção 3): SKUs faturados, bytes das inference tables e gasto de modelos externos.",
     "Task `finops` e página **FinOps** do dashboard.", AC),
    ("23", "Diagnóstico", "Matriz comparativa Datadog × Databricks AI Gateway",
     "Evidências consolidadas",
     "`13_evidencias` consolida `tb_matriz_evidencias` (último resultado por verificação); este documento.",
     "Tabela `tb_matriz_evidencias` e página **Evidências do piloto**. A comparação com o Datadog fica com o Escritório de IA.", AC),
    ("24", "Diagnóstico", "Recomendação de arquitetura de observabilidade e governança",
     "Arquitetura complementar (seção 5 do plano)",
     "Seção *Arquitetura de referência* deste documento.", "Revisão pelo Escritório de IA.", AC),
]

DIFERENCIAIS = [
    ("Guardrails nativos", "13", "Service policies `system.ai.*` em `piloto_atendimento`"),
    ("Guardrails customizados", "14", "Funções UC `fn_guardrail_*` como service policy"),
    ("Budget Management", "10", "Budget por usuário com `BLOCK_USAGE` escopado por tag"),
    ("Rate Limiting", "18", "Limites por serviço, usuário e SP"),
    ("Model Access Control", "15, 16", "Grants UC; `piloto_nao_homologado` sem grant"),
    ("Gestão de credenciais", "15", "Chave no provider service, lida do secret scope pelo setup"),
    ("Model Routing", "19", "Troca de destino de `piloto_roteamento` sem mudar a aplicação"),
    ("Fallback", "19", "`piloto_failover` com primário simulado fora do ar"),
    ("Unity Catalog", "15, 17", "Grants, revogação e `system.access.audit`"),
    ("MCP Governance", "MCP, 06", "`system.ai.dbsql` pelo gateway; agente do notebook 03 com ferramentas MCP (dbsql + Vector Search); MCP service próprio com filtro de ferramentas, rate limit e grant (com `mcp_connection`)"),
    ("Request Tagging", "09", "Header `Databricks-Ai-Gateway-Request-Tags` + tags da service"),
    ("Unified Trace Table", "UTT", "`vw_interacoes_piloto` (inference tables + usage); trace table nativa quando configurada (`trace_table`)"),
]


ACHADOS = [
    ("Acesso herdado por grupo", "Revogar o EXECUTE direto do SP não bloqueou: o SP herdava EXECUTE do grupo `account users`. Bloquear uma aplicação exige revogar todos os caminhos (grant direto e grupos).",
     "Run de testes 776243080673658 (task acesso_credenciais, 1ª tentativa)"),
    ("Contorno pelo `system.ai`", "O SP da aplicação chamou `system.ai.claude-sonnet-4-6` e `/serving-endpoints/databricks-claude-sonnet-4-6` direto (HTTP 200), fora das regras da service do piloto. Mitigação: metastore admin restringe EXECUTE em `system.ai` e CAN_QUERY nos endpoints `databricks-*`.",
     "Atividade 16, verificações *Contorno bloqueado*"),
    ("Custo em dois componentes", "O billing separa a taxa do gateway (`AI_GATEWAY`, com o nome da service, atraso de cerca de 1 h) e os tokens do modelo (`MODEL_SERVING`, no endpoint pay-per-token compartilhado, atraso de cerca de 6 h). `vw_custo_piloto` soma os dois e rateia os tokens pela fatia do piloto no endpoint.",
     "Consulta a `system.billing.usage` em 04/12/2026"),
    ("Entrega das tabelas de sistema", "`system.ai_gateway.usage` chegou entre 35 e 60 min depois das chamadas; as inference tables, em minutos. O job `evidencias` reconfere o que dependia dessa entrega.",
     "Tasks rastreabilidade, finops e rag_agente_tracing (NAO_VALIDADO → PASSOU no job evidencias)"),
    ("Vector Search como MCP", "O índice é exposto como ferramenta MCP em `/api/2.0/mcp/vector-search/<catalog>/<schema>` (mesmo endpoint que o `ug` registra) e respeita o grant do usuário no índice, mas essas chamadas **não** entram em `system.ai_gateway.usage` (sem uso, rate limit ou policy de MCP service). As chamadas ao `system.ai.dbsql` pela rota `/ai-gateway/mcp-services/` entram. Para governar o Vector Search pelo gateway, registre-o como MCP service sobre uma UC connection (exige `CREATE CONNECTION`, ausente no fevm: `PERMISSION_DENIED`).",
     "Agente do notebook 03 em 04/12/2026 23:51 UTC: 3 linhas MCP_SERVICE de system.ai.dbsql e nenhuma do Vector Search (uso entregue até 00:07 UTC)"),
    ("Request tags não valem para MCP", "Chamadas a MCP services entram em `system.ai_gateway.usage` (usuário, método JSON-RPC, ferramenta, status), mas `request_tags` vem vazio mesmo com o header. Atribuição de MCP por aplicação depende do principal (SP por aplicação).",
     "Consulta a `system.ai_gateway.usage` (service_type = MCP_SERVICE) em 04/12/2026"),
    ("Rate limit por janela fixa", "Com limite de 3/min, a sequência foi `[200, 200, 200, 429, 200, 200]`: o contador zera na virada do minuto, não é janela deslizante.",
     "Atividade 18"),
    ("Deploy reverte o roteamento", "`bundle deploy` durante o teste de roteamento restaurou a config de `piloto_roteamento` no meio da fase B. Não implantar com o job `testes` em execução; em produção, a troca de destino deve ser feita no YAML da bundle.",
     "Run de testes 117324427075073"),
    ("Guardrail devolve HTTP 200", "Pela documentação, o bloqueio por service policy volta como HTTP 200 com o motivo em `databricks_service_policy` (não 4xx). Clientes precisam tratar esse campo.",
     "Documentação de service policies (não validado: preview desligado no fevm)"),
    ("Cross-geo no Brasil", "Em `brazilsouth`, todos os modelos pay-per-token exigem cross-geo; em `eastus2`, Claude Sonnet 4.6 e gpt-oss-120b rodam na região.",
     "Página *Model region availability* (Azure Databricks, 02/12/2026)"),
    ("Nomes de modelo no UC", "O destino pay-per-token usa o nome do modelo no UC, que não segue um padrão (`databricks-claude-sonnet-4-6`, `gpt-oss-120b`, `llama_v3_3_70b_instruct`).",
     "Erro de deploy `Destination model ... does not exist`"),
]


# Recursos (chaves do bundle summary ou objetos UC) que evidenciam cada atividade.
LINKS_ATIVIDADE = {
    "01": ["ms:atendimento", "run:testes"],
    "02": ["ms:atendimento", "ms:failover", "run:testes"],
    "03": ["repo"],
    "04": ["dash"],
    "05": ["tab:vw_interacoes_piloto", "tab:vw_uso_piloto", "run:testes", "dash"],
    "06": ["exp", "run:testes", "run:setup"],
    "07": ["exp", "run:testes"],
    "08": ["tab:vw_custo_piloto", "dash"],
    "09": ["ms:atendimento", "tab:vw_uso_piloto"],
    "10": ["job:teste_budget", "run:teste_budget"],
    "11": ["alert:consumo_tokens", "alert:custo_diario", "alert:taxa_erro", "alert:latencia_p95", "alert:indisponibilidade", "alert:rate_limit"],
    "12": ["alert:teste_disparo"],
    "13": ["ms:atendimento", "run:testes"],
    "14": ["schema", "ms:atendimento", "run:setup"],
    "15": ["ms:atendimento", "ms:nao_homologado", "run:testes"],
    "16": ["ms:nao_homologado", "run:testes"],
    "17": ["schema", "tab:piloto_atendimento_payload", "run:testes"],
    "18": ["ms:backoffice", "run:testes"],
    "19": ["ms:failover", "ms:roteamento", "mps:prov_indisponivel", "run:testes"],
    "20": ["run:testes", "dash"],
    "21": ["repo", "run:testes"],
    "22": ["tab:vw_custo_piloto", "dash"],
    "23": ["tab:tb_matriz_evidencias", "run:evidencias", "dash"],
    "24": ["repo"],
}
REPO = "https://github.com/rsanastacio/ai-gateway-piloto-bundle"


def links_ambiente(profile, target, fq):
    """Monta {chave: (rótulo, url)} a partir do bundle summary do target e da última run de cada job."""
    out = subprocess.run(["databricks", "bundle", "summary", "-t", target, "--profile", profile, "-o", "json"],
                         capture_output=True, text=True, check=True, cwd=RAIZ)
    res = json.loads(out.stdout).get("resources", {})
    from urllib.parse import urlparse
    qualquer = next(v["url"] for itens in res.values() for v in itens.values() if v.get("url"))
    host = "{0.scheme}://{0.netloc}".format(urlparse(qualquer))
    ws = ""
    links = {"repo": ("repositório", REPO)}
    for tipo, pref in [("model_services", "ms"), ("model_provider_services", "mps"), ("alerts", "alert"), ("jobs", "job")]:
        for k, v in res.get(tipo, {}).items():
            url = v.get("url", "")
            ws = ws or (url.split("?w=")[-1] if "?w=" in url else "")
            rot = v.get("model_service_id") or v.get("model_provider_service_id") or ("job " + k if pref == "job" else "alerta " + k)
            links[f"{pref}:{k}"] = (rot, url)
    for k, v in res.get("dashboards", {}).items():
        links["dash"] = ("dashboard", v["url"])
    for k, v in res.get("experiments", {}).items():
        links["exp"] = ("experimento MLflow", v["url"])
    for k, v in res.get("schemas", {}).items():
        links["schema"] = ("schema do piloto", v["url"])
    cat, sch = fq.split(".")
    for t in ["vw_interacoes_piloto", "vw_uso_piloto", "vw_custo_piloto", "tb_matriz_evidencias", "piloto_atendimento_payload"]:
        links[f"tab:{t}"] = (t, f"{host}/explore/data/{cat}/{sch}/{t}?w={ws}")
    for k, v in res.get("jobs", {}).items():
        job_id = v.get("id")
        r = subprocess.run(["databricks", "jobs", "list-runs", "--job-id", str(job_id), "--limit", "1", "--completed-only",
                            "--profile", profile, "-o", "json"], capture_output=True, text=True)
        runs = json.loads(r.stdout or "[]")
        if runs:
            links[f"run:{k}"] = (f"última run {k}", f"{host}/jobs/{job_id}/runs/{runs[0]['run_id']}?w={ws}")
    return links


def celula_links(chaves, links):
    return "<br>".join(f"[{esc(links[c][0])}]({links[c][1]})" for c in chaves if c in links) or "—"


def consultar(fq, wh, profile, sql):
    out = subprocess.run(["databricks", "experimental", "aitools", "tools", "query", "--output", "json", sql, "--profile", profile],
                         capture_output=True, text=True, env={**os.environ, "DATABRICKS_WAREHOUSE_ID": wh}, check=True)
    return json.loads(out.stdout)


def esc(t):
    return str(t).replace("|", "\\|").replace("\n", " ")


def limpo(t, n):
    """Evidência sem markdown (respostas do modelo trazem #, **, listas) para não virar formatação no PDF."""
    t = re.sub(r"[#*`>]+|-{3,}", " ", str(t))
    return esc(re.sub(r"\s+", " ", t).strip()[:n])


DOCUMENTAIS = {"03": "documental (manual Copilot Studio)", "04": "concluído pela Ipiranga",
               "23": "documental (este documento + tb_matriz_evidencias)", "24": "documental (seção Arquitetura)"}


def resumo(linhas, atividade=None):
    if not linhas:
        return DOCUMENTAIS.get(atividade, "não executado")
    cont = {}
    for l in linhas:
        cont[l["resultado"]] = cont.get(l["resultado"], 0) + 1
    rot = {"PASSOU": "PASSOU", "NAO_VALIDADO": "NÃO VALIDADO", "FALHOU": "FALHOU"}
    return " · ".join(f"{v} {rot[k]}" for k, v in sorted(cont.items(), key=lambda kv: ["PASSOU", "NAO_VALIDADO", "FALHOU"].index(kv[0])))


def main(fq, wh, profile, target="dev"):
    links = links_ambiente(profile, target, fq)
    linhas = consultar(fq, wh, profile, f"""
      SELECT atividade, teste, coalesce(max_by(CASE WHEN resultado <> 'NAO_VALIDADO' THEN resultado END, CASE WHEN resultado <> 'NAO_VALIDADO' THEN executado_em END), max_by(resultado, executado_em)) AS resultado, coalesce(max(CASE WHEN resultado <> 'NAO_VALIDADO' THEN executado_em END), max(executado_em)) AS ultima, coalesce(max_by(CASE WHEN resultado <> 'NAO_VALIDADO' THEN evidencia END, CASE WHEN resultado <> 'NAO_VALIDADO' THEN executado_em END), max_by(evidencia, executado_em)) AS evidencia
      FROM {fq}.tb_resultados_testes GROUP BY atividade, teste ORDER BY atividade, teste""")
    por_ativ = {}
    for l in linhas:
        por_ativ.setdefault(l["atividade"], []).append(l)

    md = []
    md.append("# Piloto Databricks AI Gateway — matriz de requisitos e implementação\n")
    md.append("**Escopo de modelos.** Só modelos hospedados pela Databricks (`system.ai`); testes que dependem de provider externo são parametrizados e desligados por padrão (`provider_externo_simulado`, `azure_openai_*`, `anthropic_habilitado`).\n")
    md.append(f"Referência: *Plano de Avaliação Técnica — Piloto Databricks AI Gateway* (Ipiranga / Escritório de IA, dez/2026). "
              f"Bundle `ai-gateway-piloto`. Resultados do ambiente de validação `{profile}` em {date.today():%d/%m/%Y}.\n")
    md.append("**Como ler.** Para cada atividade: a feature do Databricks, como a bundle implementa, como validar e o resultado "
              "obtido no ambiente de validação. *Classificação* usa a escala do plano. *Resultado* conta as verificações gravadas em "
              "`tb_resultados_testes` (último resultado conclusivo de cada verificação): NÃO VALIDADO significa que a verificação nunca teve resultado conclusivo, por pré-requisito ausente no ambiente de validação (motivo no anexo), e não falha do produto.\n")
    md.append("## Componentes da bundle\n")
    md.append("| Componente | Onde | Função |\n|---|---|---|")
    for c in [
        ("4 model services (modelos hospedados pela Databricks)", "`resources/gateway.yml`", "Atendimento e backoffice (homologados), roteamento e modelo não homologado"),
        ("Recursos opcionais (flags)", "`resources_py/__init__.py`", "Endpoint Vector Search (`vector_search_habilitado`) e provider externo simulado + `piloto_failover` (`provider_externo_simulado`, padrão false)"),
        ("Job `setup`", "`notebooks/00_setup.ipynb`", "Tags, `USE CATALOG`, guardrails customizados, providers externos, destino Teams/webhook, budget e views"),
        ("Job `testes` (11 tasks)", "`notebooks/01..12`", "Um notebook por grupo de atividades; cada verificação grava PASSOU / FALHOU / NAO_VALIDADO"),
        ("Job `teste_budget`", "`notebooks/06_budget.ipynb`", "Consumo com o SP até o bloqueio do budget (isolado: bloqueia só o SP)"),
        ("Job `evidencias` (6/6 h)", "`notebooks/13_evidencias.ipynb`", "Reconfere itens com entrega atrasada e gera `tb_matriz_evidencias`"),
        ("Dashboard + 7 alertas SQL", "`resources/observabilidade.yml`", "Visão geral, operação, FinOps e evidências; alertas de consumo, custo, erro, latência, 5xx e 429"),
        ("Scripts", "`scripts/00_prereqs.sh`, `scripts/01_budget.sh`", "SP da aplicação + secret scope; budget de conta"),
    ]:
        md.append("| " + " | ".join(c) + " |")
    md.append("")

    L = lambda c: f"[{esc(links[c][0])}]({links[c][1]})" if c in links else f"`{c}`"
    md.append("## Roteiro de validação\n")
    md.append("Siga na ordem. Cada passo diz onde clicar e o que conferir.\n")
    passos = [
        f"Abra o {L('repo')} e confira `databricks.yml` (variáveis e targets) e `resources/` (model services, jobs, dashboard e alertas).",
        f"Abra o {L('schema')} e confira as 5 model services, as inference tables `*_payload`, as views `vw_*` e as funções `fn_guardrail_*`.",
        f"Abra {L('ms:atendimento')}: em **Details**, destino `principal` ({esc('modelo homologado')}) e fallback; em **Permissions**, `EXECUTE` só para consumidores, governança e o SP; em **Tags**, `aplicacao`, `area_negocio`, `centro_custo`, `ambiente` e `budget_piloto`.",
        f"Abra {L('ms:backoffice')} e confira os rate limits (usuário padrão e 3/min para o SP); {L('ms:failover')} e {L('mps:prov_indisponivel')} (primário que devolve 503); {L('ms:nao_homologado')} sem grant para aplicações.",
        f"Abra a {L('run:setup')}: confira a saída de cada célula (tags aplicadas, `USE CATALOG`, 6 casos de guardrail customizado e views criadas). No terminal: `python3 -I tools/dump_run_cells.py <run_id> <profile>`.",
        f"Abra a {L('run:testes')}: todas as tasks verdes; em cada task, as linhas `[PASSOU]`, `[NAO_VALIDADO]` e `[FALHOU]` mostram a verificação e a evidência.",
        f"Abra a {L('run:teste_budget')}: na última célula, `HTTP 403 ... Budget ... has reached its limit` para o SP e `HTTP 200` para o usuário do job.",
        f"Abra a {L('tab:tb_matriz_evidencias')} (aba **Sample Data**): último resultado de cada verificação. A {L('run:evidencias')} reconfere o que dependia de entrega atrasada.",
        f"Abra o {L('dash')}: **Visão geral** (requisições, tokens, custo), **Operação e alertas** (p95, disponibilidade, 429, fallback), **FinOps** (custo por aplicação, centro de custo e usuário) e **Evidências do piloto**.",
        f"Abra a {L('tab:vw_interacoes_piloto')}: por interação, usuário, prompt, resposta, modelo, tokens, latência, ferramenta acionada e guardrail.",
        f"Abra o {L('exp')}: aba **Traces** (RAG com span `RETRIEVER`, agente com span `TOOL`) e a run de avaliação (correctness, groundedness, relevância, segurança, guideline).",
        f"Abra os alertas ({L('alert:teste_disparo')}, {L('alert:taxa_erro')}, {L('alert:latencia_p95')}): estado `OK`/`TRIGGERED` e última avaliação. O *Teste de disparo* envia e-mail quando há uso no dia.",
        "Budget na conta: **Account console** → **Usage** → **Budgets** → `piloto-ai-gateway-<workspace_id>`: escopo (workspace + tag `budget_piloto`), limite por usuário e ação **Block usage**.",
    ]
    for n, p_ in enumerate(passos, 1):
        md.append(f"{n}. {p_}")
    md.append("")

    pilares = []
    for a in ATIVIDADES:
        if a[1] not in pilares:
            pilares.append(a[1])
    for pilar in pilares:
        md.append(f"## {pilar}\n")
        md.append("| ID | Atividade | Feature | Como foi implementado | Como validar | Links | Classificação | Resultado (validação) |")
        md.append("|---|---|---|---|---|---|---|---|")
        for i, p, ativ, feat, impl, valid, cls in ATIVIDADES:
            if p != pilar:
                continue
            md.append(f"| {i} | {esc(ativ)} | {esc(feat)} | {esc(impl)} | {esc(valid)} | {celula_links(LINKS_ATIVIDADE.get(i, []), links)} | {esc(cls)} | {esc(resumo(por_ativ.get(i, []), i))} |")
        md.append("")

    md.append("## Diferenciais (seção 3 do plano)\n")
    md.append("| Funcionalidade | Atividade | Implementação | Resultado (validação) |\n|---|---|---|---|")
    for f, ids, impl in DIFERENCIAIS:
        lin = [l for k in [x.strip() for x in ids.split(",")] for l in por_ativ.get(k, [])]
        md.append(f"| {f} | {ids} | {esc(impl)} | {esc(resumo(lin))} |")
    md.append("")

    md.append("## Achados do piloto\n")
    md.append("| Achado | O que foi observado | Evidência |\n|---|---|---|")
    for a in ACHADOS:
        md.append("| " + " | ".join(esc(x) for x in a) + " |")
    md.append("")

    md.append("## Pendências do ambiente de validação\n")
    md.append("| Item | Motivo | Ação na Ipiranga |\n|---|---|---|")
    for l in linhas:
        if l["resultado"] != "PASSOU":
            md.append(f"| {l['atividade']} · {esc(l['teste'])} | {limpo(l['evidencia'], 260)} | {esc(acao(l))} |")
    md.append("")

    md.append("## Arquitetura de referência (atividade 24)\n")
    md.append("| Camada | Componente | Papel validado no piloto |\n|---|---|---|")
    for c in [
        ("Consumo", "Apps Azure, agentes, apps Databricks", "Chamam só model services do piloto (`<catalog>.<schema>.<service>`), com o SDK OpenAI/Anthropic padrão e request tags"),
        ("Governança e controle", "Databricks Unity AI Gateway + Unity Catalog", "Grants, guardrails, budgets, rate limits, roteamento/fallback e credenciais dos providers"),
        ("Providers", "Modelos `system.ai` (Databricks), Azure OpenAI, Anthropic", "Destinos e fallbacks das model services; chaves só nos provider services"),
        ("Registro governado", "`system.ai_gateway.usage`, inference tables, audit, billing", "Views do piloto: uso, interações e custo rateado"),
        ("Qualidade", "MLflow Tracing e MLflow GenAI evaluate", "Traces de RAG/agentes e evaluators (complementa ou substitui evaluators do Datadog)"),
        ("Observabilidade operacional", "Datadog (APM, infraestrutura)", "Pode receber alertas por webhook; telemetria de aplicação a validar"),
        ("Inventário", "LeanIX", "Fonte de verdade de aplicações e responsáveis; a tag `aplicacao` liga os dois"),
    ]:
        md.append("| " + " | ".join(c) + " |")
    md.append("")
    md.append("**Pré-requisitos do ambiente Ipiranga.** Preview **Enhanced Unity AI Gateway** (conta) e **Unity Gateway Service Policies** "
              "(workspace) para guardrails; **cross-geo** habilitado se o workspace estiver em `brazilsouth` (todos os modelos "
              "pay-per-token da região exigem); grupos de conta para consumidores e governança; account admin para o budget.\n")

    md.append("## Anexo — verificações e evidências (último resultado)\n")
    md.append("| Atividade | Verificação | Resultado | Última execução | Evidência (resumo) |\n|---|---|---|---|---|")
    for l in linhas:
        md.append(f"| {l['atividade']} | {esc(l['teste'])} | {l['resultado']} | {l['ultima'][:16].replace('T', ' ')} | {limpo(l['evidencia'], 300)} |")
    MD.write_text("\n".join(md) + "\n", encoding="utf-8")
    print("md:", MD)
    env = {**os.environ, "DYLD_FALLBACK_LIBRARY_PATH": "/opt/homebrew/lib"}
    subprocess.run([str(PY_PDF), str(CONVERSOR), "--input", str(MD), "--output", str(PDF), "--css", str(CSS)], check=True, env=env)
    subprocess.run([str(PY_PDF), "-I", str(RAIZ / "tools" / "md_to_html.py"), str(MD), str(MD.with_suffix(".html"))], check=True)


def acao(l):
    t = (l["teste"] + " " + l["evidencia"]).lower()
    if "service polic" in t or "guardrail" in t:
        return "Ligar o preview Unity Gateway Service Policies, anexar os guardrails na UI e rodar a task guardrails"
    if "provider" in t:
        return "Informar azure_openai_base_url/deployment (ou anthropic_habilitado) e gravar a chave no secret scope"
    if "webhook" in t or "notifica" in t:
        return "Informar webhook_url (Teams Workflows) e incluir o destination_id em alert_subscriptions"
    if "mcp service próprio" in t:
        return "Criar uma UC connection HTTP para o servidor MCP e informar mcp_connection"
    if "budget" in t:
        return "Criar o budget (scripts/01_budget.sh) e rodar o job teste_budget"
    if "contorno" in t:
        return "Metastore admin: restringir EXECUTE em system.ai e CAN_QUERY nos endpoints databricks-* aos grupos de governança"
    return "Rodar o job evidencias depois da entrega das tabelas de sistema (até 1 h; billing, algumas horas)"


if __name__ == "__main__":
    main(*sys.argv[1:5])
