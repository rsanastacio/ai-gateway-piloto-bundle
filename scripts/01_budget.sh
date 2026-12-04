#!/usr/bin/env bash
# Cria o budget com bloqueio do piloto (recurso de conta; exige account admin).
# Escopo: um workspace + tag de budget das model services do piloto. Limite por usuário, mensal, BLOCK_USAGE + e-mail.
# Uso: scripts/01_budget.sh <profile_conta> <workspace_id> <email_alerta> [limite_usd] [tag_key] [tag_value]
# Depois: rode o job "teste de budget" com budget_externo=true.
# docs: https://docs.databricks.com/aws/en/admin/account-settings/budgets
set -euo pipefail

PROFILE="${1:?profile de conta (account admin)}"
WS_ID="${2:?workspace_id}"
EMAIL="${3:?e-mail para o alerta}"
LIMITE="${4:-1}"
TAG_KEY="${5:-budget_piloto}"
TAG_VALUE="${6:-ai-gateway-piloto}"
NOME="piloto-ai-gateway-${WS_ID}"

EXISTENTE="$(databricks account budgets list --profile "$PROFILE" -o json | python3 -c "
import sys, json
d = json.load(sys.stdin)
d = d if isinstance(d, list) else d.get('budgets', [])
print(next((b['budget_configuration_id'] for b in d if b['display_name'] == '$NOME'), ''))")"
if [[ -n "$EXISTENTE" ]]; then
  echo "Budget já existe: $NOME ($EXISTENTE). O filtro é imutável: para mudar escopo, apague e recrie." >&2
  echo "$EXISTENTE"
  exit 0
fi

# A API rejeita target em BLOCK_USAGE; o bloqueio vem primeiro (ordem fixa entre execuções).
databricks account budgets create --profile "$PROFILE" -o json --json "{
  \"budget\": {
    \"display_name\": \"$NOME\",
    \"resource_type\": \"BUDGET_RESOURCE_TYPE_UNITY_AI_GATEWAY\",
    \"filter\": {
      \"workspace_id\": {\"operator\": \"IN\", \"values\": [$WS_ID]},
      \"tags\": [{\"key\": \"$TAG_KEY\", \"value\": {\"operator\": \"IN\", \"values\": [\"$TAG_VALUE\"]}}]
    },
    \"alert_configurations\": [{
      \"scope_type\": \"ALERT_CONFIGURATION_SCOPE_TYPE_PER_USER\",
      \"time_period\": \"MONTH\",
      \"trigger_type\": \"CUMULATIVE_SPENDING_EXCEEDED\",
      \"quantity_type\": \"LIST_PRICE_DOLLARS_USD\",
      \"quantity_threshold\": \"$LIMITE\",
      \"action_configurations\": [
        {\"action_type\": \"BLOCK_USAGE\"},
        {\"action_type\": \"EMAIL_NOTIFICATION\", \"target\": \"$EMAIL\"}
      ]
    }]
  }
}" | python3 -c "import sys, json; print(json.load(sys.stdin)['budget']['budget_configuration_id'])"
