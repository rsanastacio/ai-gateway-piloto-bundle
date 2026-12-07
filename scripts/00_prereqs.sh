#!/usr/bin/env bash
# Pré-requisitos do piloto (rodar uma vez, como workspace admin):
#   1. SP que simula a aplicação consumidora + entitlement de consumo.
#   2. Secret OAuth do SP guardado no secret scope (o valor nunca é impresso).
#   3. Chaves opcionais de providers externos (Azure OpenAI, Anthropic) no mesmo scope.
# Uso: scripts/00_prereqs.sh <profile> [secret_scope] [nome_sp]
# Saída: o application ID do SP, para --var sp_app_application_id=<id>.
set -euo pipefail

PROFILE="${1:?informe o profile da Databricks CLI}"
SCOPE="${2:-ai-gateway-piloto}"
SP_NAME="${3:-sp-piloto-ai-gateway-app}"
DBX=(databricks --profile "$PROFILE" -o json)

SP_JSON="$("${DBX[@]}" service-principals list --filter "displayName eq \"$SP_NAME\"")"
SP_ID="$(printf '%s' "$SP_JSON" | python3 -c 'import sys,json; d=json.load(sys.stdin); print(d[0]["id"] if d else "")')"
if [[ -z "$SP_ID" ]]; then
  SP_ID="$("${DBX[@]}" service-principals create --display-name "$SP_NAME" | python3 -c 'import sys,json; print(json.load(sys.stdin)["id"])')"
  echo "SP criado: $SP_NAME (id $SP_ID)" >&2
else
  echo "SP já existe: $SP_NAME (id $SP_ID)" >&2
fi
APP_ID="$("${DBX[@]}" service-principals get "$SP_ID" | python3 -c 'import sys,json; print(json.load(sys.stdin)["applicationId"])')"

# Sem workspace-consume o gateway responde 403 "This API is disabled for users without the workspace-consume entitlement".
"${DBX[@]}" service-principals patch "$SP_ID" --json '{
  "schemas": ["urn:ietf:params:scim:api:messages:2.0:PatchOp"],
  "Operations": [{"op": "add", "path": "entitlements", "value": [{"value": "workspace-consume"}]}]
}' >/dev/null

if ! "${DBX[@]}" secrets list-scopes | python3 -c "import sys,json; sys.exit(0 if any(s['name']=='$SCOPE' for s in json.load(sys.stdin)) else 1)"; then
  "${DBX[@]}" secrets create-scope "$SCOPE" >/dev/null
  echo "Secret scope criado: $SCOPE" >&2
fi

if ! "${DBX[@]}" secrets list-secrets "$SCOPE" | python3 -c "import sys,json; sys.exit(0 if any(s['key']=='sp_app_client_secret' for s in json.load(sys.stdin)) else 1)"; then
  # O secret vai por stdin (não aparece na tela nem na lista de processos).
  "${DBX[@]}" service-principal-secrets-proxy create "$SP_ID" --lifetime 63072000s \
    | python3 -c 'import sys,json; print(json.load(sys.stdin)["secret"], end="")' \
    | databricks --profile "$PROFILE" secrets put-secret "$SCOPE" sp_app_client_secret
  echo "Secret OAuth do SP gravado em $SCOPE/sp_app_client_secret" >&2
fi
databricks --profile "$PROFILE" secrets put-secret "$SCOPE" sp_app_client_id --string-value "$APP_ID"

# Opcional: chaves de providers externos (nunca vão para o YAML da bundle).
#   databricks secrets put-secret <scope> azure_openai_api_key --profile <p>
#   databricks secrets put-secret <scope> anthropic_api_key   --profile <p>

echo "$APP_ID"
