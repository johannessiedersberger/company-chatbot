#!/usr/bin/env bash
# Creates .env (random secrets) and a local TLS certificate for Keycloak.
# Safe to re-run: existing values and certificates are kept.
set -euo pipefail
cd "$(dirname "$0")"

if [ ! -f .env ]; then
  (umask 077 && cp .env.example .env)
  chmod 600 .env
  echo "Created .env"
fi

fill() { # fill NAME BYTES: set NAME to random hex if it is empty
  if grep -q "^$1=$" .env; then
    sed -i.bak "s/^$1=$/$1=$(openssl rand -hex "$2")/" .env && rm -f .env.bak
  fi
}
for name in KEYCLOAK_ADMIN_PASSWORD DEMO_USER_PASSWORD DEMO_ADMIN_PASSWORD; do fill "$name" 10; done
for name in OPENID_CLIENT_SECRET OPENID_SESSION_SECRET JWT_SECRET JWT_REFRESH_SECRET; do fill "$name" 32; done
fill CREDS_KEY 32 # LibreChat needs exactly 32 bytes
fill CREDS_IV 16  # LibreChat needs exactly 16 bytes

# LibreChat only accepts an HTTPS identity provider, so Keycloak gets a
# certificate from a throwaway CA. The CA key is deleted after signing.
if [ ! -f certs/keycloak.crt ]; then
  mkdir -p certs
  tmp=$(mktemp -d)
  trap 'rm -rf "$tmp"' EXIT
  openssl req -x509 -newkey rsa:2048 -nodes -days 825 -subj "/CN=company-chatbot local CA" \
    -addext "keyUsage=critical,keyCertSign,cRLSign" \
    -keyout "$tmp/ca.key" -out certs/ca.crt 2>/dev/null
  openssl req -newkey rsa:2048 -nodes -subj "/CN=keycloak.localhost" \
    -keyout certs/keycloak.key -out "$tmp/keycloak.csr" 2>/dev/null
  printf '%s\n' "subjectAltName=DNS:keycloak.localhost" "basicConstraints=CA:FALSE" \
    "extendedKeyUsage=serverAuth" > "$tmp/ext"
  openssl x509 -req -in "$tmp/keycloak.csr" -CA certs/ca.crt -CAkey "$tmp/ca.key" -CAcreateserial \
    -CAserial "$tmp/ca.srl" -days 825 -extfile "$tmp/ext" -out certs/keycloak.crt 2>/dev/null
  chmod 644 certs/* # the Keycloak container runs as a different user
  echo "Created certs/"
fi

for name in ANTHROPIC_API_KEY HUBSPOT_ACCESS_TOKEN; do
  if grep -q "^$name=$" .env; then echo "Still empty in .env: $name"; fi
done
echo "Next: docker compose up -d --build"
