#!/usr/bin/env bash
# Creates or updates the whole environment. Run in Azure Cloud Shell, signed in as the subscription owner:
#   ./infra/deploy.sh <image> [region]
# Passwords are generated here and stored only as Azure secrets, so every run also rotates them.
set -euo pipefail

image=${1:?usage: deploy.sh <image> [region]}
location=${2:-polandcentral}
group=spinmee-rg

# Everything below is created in, and paid from, the subscription shown here
az account show --query '{account: user.name, subscription: name, id: id}' --output table
read -r -p "Deploy to this subscription? [y/N] " answer
if [ "$answer" != y ]; then
  echo "Cancelled, nothing was changed"
  exit 1
fi

# A repeated run keeps the current database size, domain and certificate
current() { az "$@" --only-show-errors --output tsv 2> /dev/null || true; }
db_sku=${DB_SKU:-$(current postgres flexible-server list -g "$group" --query '[0].sku.name')}
db_sku=${db_sku:-Standard_B1ms}
binding='properties.configuration.ingress.customDomains[0]'
domain=$(current containerapp show -g "$group" -n spinmee-app --query "$binding.name")
certificate=$(current containerapp show -g "$group" -n spinmee-app --query "$binding.certificateId")
certificate=${certificate##*/}
echo "Database: $db_sku, domain: ${domain:-none}"

params=$(mktemp)
trap 'rm -f "$params"' EXIT
chmod 600 "$params"

# A file instead of arguments keeps the passwords out of the process list
cat > "$params" <<JSON
{
  "\$schema": "https://schema.management.azure.com/schemas/2019-04-01/deploymentParameters.json#",
  "contentVersion": "1.0.0.0",
  "parameters": {
    "image": { "value": "$image" },
    "dbSku": { "value": "$db_sku" },
    "customDomain": { "value": "$domain" },
    "certificateName": { "value": "$certificate" },
    "dbAdminPassword": { "value": "Aa1$(openssl rand -hex 32)" },
    "dbOwnerPassword": { "value": "$(openssl rand -hex 32)" },
    "dbAppPassword": { "value": "$(openssl rand -hex 32)" }
  }
}
JSON

deploy() {
  az deployment group create --resource-group "$group" --name spinmee --only-show-errors \
    --template-file "$(dirname "$0")/main.bicep" --parameters "@$params" --parameters deployApp="$1" \
    --query properties.outputs --output json
}

az group create --name "$group" --location "$location" --output none

echo "1/4 Network, database and logs (about 10-15 minutes)"
deploy false > /dev/null
echo "2/4 Database roles"
"$(dirname "$0")/run-job.sh" "$group" spinmee-db-setup
echo "3/4 Migrations"
"$(dirname "$0")/run-job.sh" "$group" spinmee-migrate
echo "4/4 Application"
deploy true
# A changed secret reaches the app only after a restart
revision=$(az containerapp show -g "$group" -n spinmee-app --query properties.latestRevisionName -o tsv)
az containerapp revision restart -g "$group" -n spinmee-app --revision "$revision" --output none
