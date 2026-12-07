"""Recursos condicionais da bundle (YAML não tem condicional; o carregador Python lê as variáveis e decide).

* vector_search_habilitado=true: endpoint Vector Search. Em false, os notebooks usam busca por palavra-chave.
* provider_externo_simulado=true: provider externo custom que devolve HTTP 503 + service piloto_failover, para forçar
  o fallback. Em false (padrão), o piloto usa só modelos hospedados pela Databricks e o teste de fallback forçado
  fica NAO_VALIDADO.
docs: https://docs.databricks.com/aws/en/dev-tools/bundles/python/
"""
from databricks.bundles.core import Bundle, Resources, Variable, variables
from databricks.bundles.model_provider_services import ModelProviderService
from databricks.bundles.model_services import ModelService
from databricks.bundles.vector_search_endpoints import VectorSearchEndpoint

SCHEMA = "schemas/${resources.schemas.piloto.catalog_name}.${resources.schemas.piloto.name}"


@variables
class Variaveis:
    vector_search_habilitado: Variable[str]
    vs_endpoint_name: Variable[str]
    vs_endpoint_type: Variable[str]
    provider_externo_simulado: Variable[str]


def _ligado(bundle: Bundle, variavel: Variable[str]) -> bool:
    return str(bundle.resolve_variable(variavel)).strip().lower() == "true"


def _failover_simulado(resources: Resources) -> None:
    # Provider OpenAI-compatível que sempre devolve 503: força o fallback sem depender de falha real.
    # A query string (?x=) absorve o path que o gateway anexa (/chat/completions).
    resources.add_model_provider_service("prov_indisponivel", ModelProviderService.from_dict({
        "parent": SCHEMA,
        "model_provider_service_id": "piloto_prov_indisponivel",
        "comment": "Provider externo simulado (HTTP 503) para o teste de fallback. Chave fictícia.",
        "config": {
            "provider_type": "EXTERNAL_MODEL_PROVIDER_TYPE_CUSTOM",
            "targets": [{"model": "modelo-indisponivel", "native_api_types": ["openai/v1/chat/completions"]}],
            "custom": {"direct": {"base_url": "https://httpbin.org/status/503?x=",
                                  "api_key": {"plaintext": "chave-ficticia-nao-usada"}}},
        },
    }))
    resources.add_model_service("failover", ModelService.from_dict({
        "parent": SCHEMA,
        "model_service_id": "piloto_failover",
        "comment": "Teste de fallback. O primário (provider externo simulado) devolve 503 e o gateway usa o fallback hospedado pela Databricks.",
        "config": {
            "routing": {
                "destinations": [{
                    "name": "primario_indisponivel",
                    "destination_type": "DESTINATION_TYPE_EXTERNAL_FOUNDATION_MODEL",
                    "external_model_config": {
                        "model_provider_service": "model-provider-services/${resources.schemas.piloto.catalog_name}.${resources.schemas.piloto.name}.piloto_prov_indisponivel",
                        "target": {"model": "modelo-indisponivel", "native_api_types": ["openai/v1/chat/completions"]},
                    },
                    "traffic_percentage": 100,
                }],
                "fallback": {"destinations": [{
                    "name": "fallback_homologado",
                    "destination_type": "DESTINATION_TYPE_PAY_PER_TOKEN_FOUNDATION_MODEL",
                    "pay_per_token_config": {"model": "models/system.ai.${var.modelo_principal}"},
                }]},
            },
            "inference_table": {"parent": SCHEMA, "table_name_prefix": "piloto_failover"},
        },
        "grants": [{"principal": "${var.grupo_admins_ia}", "privileges": ["EXECUTE", "MANAGE"]},
                   {"principal": "${var.grupo_consumidores}", "privileges": ["EXECUTE"]}],
    }))


def load_resources(bundle: Bundle) -> Resources:
    resources = Resources()
    if _ligado(bundle, Variaveis.provider_externo_simulado):
        _failover_simulado(resources)
    if _ligado(bundle, Variaveis.vector_search_habilitado):
        resources.add_vector_search_endpoint(
            "vs_piloto",
            VectorSearchEndpoint(
                name=bundle.resolve_variable(Variaveis.vs_endpoint_name),
                # STORAGE_OPTIMIZED: menor custo; latência de centenas de ms, suficiente para o piloto.
                endpoint_type=bundle.resolve_variable(Variaveis.vs_endpoint_type),
            ),
        )
    return resources
