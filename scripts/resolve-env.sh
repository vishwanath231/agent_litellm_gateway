# Sourced by start-litellm.sh (Docker) and run-local.sh (no Docker). Resolves the Claude upstream and checks secrets.
#  LLM_UPSTREAM=anthropic (default)  ANTHROPIC_API_KEY, ANTHROPIC_API_BASE (default https://api.anthropic.com)
#  LLM_UPSTREAM=foundry              ANTHROPIC_FOUNDRY_API_KEY + ANTHROPIC_FOUNDRY_RESOURCE (or _BASE_URL);
#                                    CLAUDE_*_MODEL are then the Foundry DEPLOYMENT names
# Exports LLM_UPSTREAM_PROVIDER / LLM_UPSTREAM_API_KEY / LLM_UPSTREAM_API_BASE (read by config.yaml) and removes the
# original key variables, so only the resolved key stays in the process environment. An empty LITELLM_MASTER_KEY
# would run the proxy WITHOUT authentication, so the checks below are a security control, not a convenience.

die() { echo "litellm: $*" >&2; exit 1; }
need() { for v in "$@"; do eval "val=\${$v:-}"; [ -n "$val" ] || die "$v is not set"; done; }

case "${LLM_UPSTREAM:-anthropic}" in
  anthropic)
    need ANTHROPIC_API_KEY
    LLM_UPSTREAM_PROVIDER=anthropic
    LLM_UPSTREAM_API_KEY=$ANTHROPIC_API_KEY
    LLM_UPSTREAM_API_BASE=${ANTHROPIC_API_BASE:-https://api.anthropic.com}
    ;;
  foundry)
    need ANTHROPIC_FOUNDRY_API_KEY
    if [ -n "${ANTHROPIC_FOUNDRY_BASE_URL:-}" ] && [ -n "${ANTHROPIC_FOUNDRY_RESOURCE:-}" ]; then
      die "set ANTHROPIC_FOUNDRY_RESOURCE or ANTHROPIC_FOUNDRY_BASE_URL, not both"
    elif [ -n "${ANTHROPIC_FOUNDRY_BASE_URL:-}" ]; then
      LLM_UPSTREAM_API_BASE=$ANTHROPIC_FOUNDRY_BASE_URL
    elif [ -n "${ANTHROPIC_FOUNDRY_RESOURCE:-}" ]; then
      case "$ANTHROPIC_FOUNDRY_RESOURCE" in *[!a-zA-Z0-9-]*) die "ANTHROPIC_FOUNDRY_RESOURCE is the resource NAME only, not a URL" ;; esac
      LLM_UPSTREAM_API_BASE="https://${ANTHROPIC_FOUNDRY_RESOURCE}.services.ai.azure.com/anthropic"
    else
      die "set ANTHROPIC_FOUNDRY_RESOURCE (or ANTHROPIC_FOUNDRY_BASE_URL)"
    fi
    LLM_UPSTREAM_PROVIDER=azure_ai          # LiteLLM's Foundry route: <base>/anthropic/v1/messages with x-api-key
    LLM_UPSTREAM_API_KEY=$ANTHROPIC_FOUNDRY_API_KEY
    ;;
  *) die "LLM_UPSTREAM must be anthropic or foundry (got '${LLM_UPSTREAM}')" ;;
esac
export LLM_UPSTREAM_PROVIDER LLM_UPSTREAM_API_KEY LLM_UPSTREAM_API_BASE
unset ANTHROPIC_API_KEY ANTHROPIC_FOUNDRY_API_KEY

need LITELLM_MASTER_KEY LITELLM_DB_PASSWORD CLAUDE_FAST_MODEL CLAUDE_STANDARD_MODEL CLAUDE_REASONING_MODEL
case "$LITELLM_MASTER_KEY" in sk-*) ;; *) die "LITELLM_MASTER_KEY must start with sk-" ;; esac
