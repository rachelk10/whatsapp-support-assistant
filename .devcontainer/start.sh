#!/usr/bin/env bash
# Starts the system in a Codespace. Runs on every start of the Codespace.
set -euo pipefail
cd "$(dirname "$0")/.."

# First start only: create .env. Generated secrets stay inside this Codespace.
if [ ! -f .env ]; then
  if [ -z "${OPENAI_API_KEY:-}" ]; then
    echo "Warning: no OPENAI_API_KEY Codespaces secret. Every message will go to the secretary."
  fi
  cat > .env <<EOF
ENVIRONMENT=staging
POSTGRES_USER=wigbot
POSTGRES_DB=wigbot
POSTGRES_PASSWORD=$(openssl rand -hex 24)
ENCRYPTION_KEY=$(openssl rand -base64 32 | tr '+/' '-_')
COOKIE_SECURE=true
AUTH__SKIP_MFA=false
OPENAI_API_KEY=${OPENAI_API_KEY:-}
COMPOSE_PROFILES=dev
SMTP__HOST=mailpit
SMTP__PORT=1025
SMTP__SECURITY=none
SMTP__FROM_ADDRESS=bot@localhost
ALERTS__ALERT_EMAIL=secretary@example.com
ALERTS__ADMIN_EMAIL=admin@example.com
PUBLIC_URL=https://${CODESPACE_NAME}-8080.${GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN}
EOF
  chmod 600 .env
fi

echo "Waiting for Docker..."
for _ in $(seq 1 60); do
  docker info > /dev/null 2>&1 && break
  sleep 2
done

docker compose up -d --build
docker compose exec -T api python -m app.cli sync-knowledge

echo
echo "Ready: https://${CODESPACE_NAME}-8080.${GITHUB_CODESPACES_PORT_FORWARDING_DOMAIN}"
echo "To share it, set port 8080 to Public in the Ports tab."
