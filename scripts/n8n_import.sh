#!/bin/sh
# Load the credentials (from .env) and the five workflows into the local n8n and
# publish them. Safe to re-run: ids are fixed, so it updates instead of duplicating.
set -eu
cd "$(dirname "$0")/.."
set -a; . ./.env; set +a

# The credentials file exists only inside the container, and only during import.
docker compose exec -T -e GATEWAY_ADMIN_KEY -e DEMO_TEAM_KEY -e POSTGRES_USER -e POSTGRES_PASSWORD n8n sh -c '
  umask 077
  trap "rm -f /tmp/creds.json" EXIT
  node -e "
    const e = process.env;
    const header = (id, name, h, v) => ({ id, name, type: \"httpHeaderAuth\", data: { name: h, value: v } });
    console.log(JSON.stringify([
      header(\"gatewayAdminKey\", \"Gateway admin key\", \"X-Admin-Key\", e.GATEWAY_ADMIN_KEY),
      header(\"gatewayDemoTeamKey\", \"Gateway demo team key\", \"Authorization\", \"Bearer \" + e.DEMO_TEAM_KEY),
      { id: \"portfolioPostgres\", name: \"Portfolio Postgres (ops)\", type: \"postgres\", data: {
        host: \"postgres\", port: 5432, database: \"ops\", user: e.POSTGRES_USER, password: e.POSTGRES_PASSWORD, ssl: \"disable\" } }
    ]))" > /tmp/creds.json
  n8n import:credentials --input=/tmp/creds.json
  n8n import:workflow --separate --input=/workflows
  for f in /workflows/*.json; do n8n publish:workflow --id="$(basename "$f" .json)"; done
'
docker compose restart n8n
docker compose up -d --wait n8n
echo "Flows are live. Open http://localhost:5678 to see them."
