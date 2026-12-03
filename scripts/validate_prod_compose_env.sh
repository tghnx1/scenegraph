#!/usr/bin/env bash

set -euo pipefail

repo_root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
compose_file="$repo_root/docker-compose.prod.yml"
docker_bin="$(command -v docker)"
temp_dir="$(mktemp -d)"
trap 'rm -rf "$temp_dir"' EXIT

required_variables=(
  DATABASE_URL
  JWT_SECRET_KEY
  PUBLIC_API_KEY
  OPENAI_API_KEY
  OPENAI_EMBEDDING_MODEL
  OPENAI_EMBEDDING_DIMENSIONS
  SUPERVISOR_TELEGRAM_BOT_TOKEN
  SUPERVISOR_TELEGRAM_ALLOWED_USER_IDS
  SUPERVISOR_TELEGRAM_CHAT_IDS
)

complete_env="$temp_dir/complete.env"
cat >"$complete_env" <<'EOF'
DATABASE_URL=postgresql://compose_test:compose_test@example.invalid:5432/scenegraph
JWT_SECRET_KEY=compose-validation-jwt-secret
PUBLIC_API_KEY=compose-validation-public-api-key
OPENAI_API_KEY=compose-validation-openai-key
OPENAI_EMBEDDING_MODEL=text-embedding-3-small
OPENAI_EMBEDDING_DIMENSIONS=1536
AZURE_OPENAI_API_KEY=compose-validation-azure-key
AZURE_OPENAI_ENDPOINT=https://example.invalid
AZURE_OPENAI_CHAT_API_VERSION=2025-01-01-preview
AZURE_OPENAI_EXTRACTION_DEPLOYMENT=compose-validation-deployment
SUPERVISOR_TELEGRAM_BOT_TOKEN=compose-validation-telegram-token
SUPERVISOR_TELEGRAM_ALLOWED_USER_IDS=12345
SUPERVISOR_TELEGRAM_CHAT_IDS=12345
EOF

run_compose_config() {
  local env_file="$1"
  shift
  env -i \
    HOME="${HOME:-}" \
    PATH="$PATH" \
    DOCKER_CONFIG="${DOCKER_CONFIG:-${HOME:-}/.docker}" \
    COMPOSE_PROFILES=promoter-roles \
    "$docker_bin" compose \
      --project-directory "$repo_root" \
      --env-file "$env_file" \
      -f "$compose_file" \
      config "$@"
}

run_compose_config "$complete_env" >/dev/null
printf 'PASS complete production environment\n'

provider_env="$temp_dir/provider.env"
cp "$complete_env" "$provider_env"
cat >>"$provider_env" <<'EOF'
EXTRACTION_PROVIDER=kimi_code
KIMI_API_KEY=compose-validation-kimi-key
KIMI_EXTRACTION_MODEL=compose-validation-model
PROMOTER_ROLE_QUEUE_ENABLED=true
PROMOTER_ROLE_WORKER_ENABLED=true
PROMOTER_ROLE_SHADOW_ENABLED=true
PROMOTER_ROLE_SHADOW_USER_IDS=42
EOF
run_compose_config "$provider_env" --format json >"$temp_dir/provider.json"
python3 - "$temp_dir/provider.json" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as stream:
    config = json.load(stream)
for service in ("ingestion-runner", "coverage-worker", "coverage-reconcile-worker"):
    environment = config["services"][service]["environment"]
    assert environment["EXTRACTION_PROVIDER"] == "kimi_code", service
    assert environment["KIMI_API_KEY"] == "compose-validation-kimi-key", service
    assert environment["KIMI_EXTRACTION_MODEL"] == "compose-validation-model", service
    assert environment["PROMOTER_ROLE_QUEUE_ENABLED"] == "true", service
print("PASS ingestion services receive extraction and optional queue settings")
worker = config["services"]["promoter-role-worker"]["environment"]
assert worker["PROMOTER_ROLE_WORKER_ENABLED"] == "true"
assert worker["EXTRACTION_PROVIDER"] == "kimi_code"
assert worker["KIMI_API_KEY"] == "compose-validation-kimi-key"
assert worker["KIMI_EXTRACTION_MODEL"] == "compose-validation-model"
print("PASS promoter role worker receives its provider settings")
recommendations = config["services"]["recommendation-worker"]["environment"]
assert recommendations["PROMOTER_ROLE_SHADOW_ENABLED"] == "true"
assert recommendations["PROMOTER_ROLE_SHADOW_USER_IDS"] == "42"
assert recommendations["EXTRACTION_PROVIDER"] == "kimi_code"
assert recommendations["KIMI_EXTRACTION_MODEL"] == "compose-validation-model"
print("PASS recommendation worker receives opt-in shadow settings")
PY

openrouter_env="$temp_dir/openrouter.env"
sed '/^AZURE_OPENAI_/d' "$complete_env" >"$openrouter_env"
cat >>"$openrouter_env" <<'EOF'
LLM_API_KEY=sk-or-v1-compose-test
EOF
run_compose_config "$openrouter_env" --format json >"$temp_dir/openrouter.json"
python3 - "$temp_dir/openrouter.json" <<'PY'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as stream:
    config = json.load(stream)
for service in ("backend", "promoter-role-worker", "ingestion-runner",
                "coverage-worker", "coverage-reconcile-worker", "recommendation-worker"):
    environment = config["services"][service]["environment"]
    assert environment["LLM_API_KEY"] == "sk-or-v1-compose-test", service
    assert not environment.get("AZURE_OPENAI_API_KEY"), service
print("PASS one OpenRouter key reaches extraction services without Azure credentials")
PY

for variable in "${required_variables[@]}"; do
  missing_env="$temp_dir/missing-$variable.env"
  empty_env="$temp_dir/empty-$variable.env"
  error_output="$temp_dir/error-$variable.txt"

  grep -v "^${variable}=" "$complete_env" >"$missing_env"
  if run_compose_config "$missing_env" >/dev/null 2>"$error_output"; then
    printf 'FAIL missing %s was accepted\n' "$variable" >&2
    exit 1
  fi
  if ! grep -Fq "$variable is required" "$error_output"; then
    printf 'FAIL missing %s produced an unexpected error\n' "$variable" >&2
    cat "$error_output" >&2
    exit 1
  fi

  sed "s|^${variable}=.*$|${variable}=|" "$complete_env" >"$empty_env"
  if run_compose_config "$empty_env" >/dev/null 2>"$error_output"; then
    printf 'FAIL empty %s was accepted\n' "$variable" >&2
    exit 1
  fi
  if ! grep -Fq "$variable is required" "$error_output"; then
    printf 'FAIL empty %s produced an unexpected error\n' "$variable" >&2
    cat "$error_output" >&2
    exit 1
  fi

  printf 'PASS %s rejects missing and empty values\n' "$variable"
done
