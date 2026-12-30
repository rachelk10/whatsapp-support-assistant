#!/usr/bin/env bash
# One-time setup of an Ubuntu cloud server (Oracle Cloud), then start the system.
# Run from the repository folder: bash deploy/setup-server.sh
# Safe to run again: it skips what is already done and keeps an existing .env.
set -euo pipefail
cd "$(dirname "$0")/.."

if ! command -v docker > /dev/null; then
  echo "== Installing Docker"
  curl -fsSL https://get.docker.com | sudo sh
  sudo usermod -aG docker "$USER"
fi

echo "== Opening ports 80 and 443 in the server firewall"
# Oracle's Ubuntu images reject every port except SSH in iptables.
for port in 80 443; do
  if ! sudo iptables -C INPUT -p tcp --dport "$port" -m state --state NEW -j ACCEPT 2> /dev/null; then
    sudo iptables -I INPUT 5 -p tcp --dport "$port" -m state --state NEW -j ACCEPT
  fi
done
sudo netfilter-persistent save > /dev/null 2>&1 || true

if [ ! -f .env ]; then
  echo "== Creating .env"
  ip=$(curl -fsS https://api.ipify.org)
  read -r -s -p "Paste the OpenAI API key (nothing is shown) and press Enter: " openai_key
  echo
  cat > .env <<EOF
COMPOSE_FILE=docker-compose.yml:docker-compose.server.yml
ENVIRONMENT=staging
POSTGRES_USER=wigbot
POSTGRES_DB=wigbot
POSTGRES_PASSWORD=$(openssl rand -hex 24)
ENCRYPTION_KEY=$(openssl rand -base64 32 | tr '+/' '-_')
COOKIE_SECURE=true
AUTH__SKIP_MFA=false
OPENAI_API_KEY=${openai_key}
COMPOSE_PROFILES=dev
SMTP__HOST=mailpit
SMTP__PORT=1025
SMTP__SECURITY=none
SMTP__FROM_ADDRESS=bot@localhost
ALERTS__ALERT_EMAIL=secretary@example.com
ALERTS__ADMIN_EMAIL=admin@example.com
SITE_ADDRESS=${ip//./-}.sslip.io
PUBLIC_URL=https://${ip//./-}.sslip.io
EOF
  chmod 600 .env
fi

echo "== Building and starting (the first time takes several minutes)"
sudo docker compose up -d --build
sudo docker compose exec -T api python -m app.cli sync-knowledge

echo
echo "Ready: $(grep '^PUBLIC_URL=' .env | cut -d= -f2)"
