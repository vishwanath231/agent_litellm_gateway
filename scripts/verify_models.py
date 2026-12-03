"""Verify that the Claude models behind the gateway aliases are reachable with THIS gateway's upstream credentials.

    docker compose exec litellm python /etc/litellm/scripts/verify_models.py            # free (Models API)
    docker compose exec litellm python /etc/litellm/scripts/verify_models.py --probe    # 1 tiny call per alias

Runs inside the litellm container, so the provider key never leaves it. Resolves the upstream the same way
start-litellm.sh does (LLM_UPSTREAM=anthropic|foundry).

- default: GET <base>/v1/models/{id} (metadata only, no tokens). The Anthropic API supports it; Microsoft Foundry may
  not, in which case the result is UNVERIFIED rather than OK or FAIL.
- --probe: POST <base>/v1/messages with max_tokens=1 per alias (a few input tokens each: well under USD 0.001 in
  total). On Foundry this is the only reliable check that a DEPLOYMENT name exists. Run it only with approval.

Exit 0 = every alias OK; 1 = at least one FAIL; 3 = some UNVERIFIED (no failures).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

ALIASES = {"fast-model": "CLAUDE_FAST_MODEL", "standard-model": "CLAUDE_STANDARD_MODEL", "reasoning-model": "CLAUDE_REASONING_MODEL"}


def upstream() -> tuple[str, str, str]:
    """(name, base ending before /v1, key) - mirrors scripts/start-litellm.sh."""
    mode = os.environ.get("LLM_UPSTREAM", "anthropic")
    if mode == "anthropic":
        return mode, os.environ.get("ANTHROPIC_API_BASE", "https://api.anthropic.com").rstrip("/"), os.environ.get("ANTHROPIC_API_KEY", "")
    if mode == "foundry":
        base = os.environ.get("ANTHROPIC_FOUNDRY_BASE_URL", "")
        res = os.environ.get("ANTHROPIC_FOUNDRY_RESOURCE", "")
        if not base and res:
            base = f"https://{res}.services.ai.azure.com/anthropic"
        base = base.rstrip("/")
        if base and not base.endswith("/anthropic"):
            base += "/anthropic"
        return mode, base, os.environ.get("ANTHROPIC_FOUNDRY_API_KEY", "")
    raise SystemExit(f"LLM_UPSTREAM must be anthropic or foundry (got {mode!r})")


def _call(req: urllib.request.Request) -> tuple[int, dict | str]:
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, e.read()[:300].decode(errors="replace")
    except (urllib.error.URLError, OSError) as e:
        return 0, str(e)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--probe", action="store_true", help="send one max_tokens=1 request per alias (spends a few tokens)")
    args = ap.parse_args()
    mode, base, key = upstream()
    # never print the URL with credentials or the key; the base URL itself is not secret
    print(f"upstream={mode} base={base or '(unset)'}")
    if not key or not base:
        print("the upstream key or base URL is not set in this container")
        return 2
    headers = {"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"}
    failed = unverified = 0
    for alias, var in ALIASES.items():
        mid = os.environ.get(var, "")
        if not mid:
            print(f"FAIL       {alias}: {var} is empty")
            failed += 1
            continue
        if args.probe:
            body = json.dumps({"model": mid, "max_tokens": 1, "messages": [{"role": "user", "content": "ping"}]}).encode()
            code, out = _call(urllib.request.Request(f"{base}/v1/messages", data=body, headers=headers, method="POST"))
            if code == 200:
                print(f"OK         {alias:16} -> {mid}  (answered; model={out.get('model')}, usage={out.get('usage')})")
            else:
                print(f"FAIL       {alias:16} -> {mid}: HTTP {code} {out}")
                failed += 1
            continue
        code, out = _call(urllib.request.Request(f"{base}/v1/models/{mid}", headers=headers))
        if code == 200:
            extra = {k: out[k] for k in ("display_name", "max_input_tokens", "max_tokens") if isinstance(out, dict) and k in out}
            print(f"OK         {alias:16} -> {mid}  {extra}")
        elif code in (401, 403):
            print(f"FAIL       {alias:16} -> {mid}: HTTP {code} (credentials rejected) {out}")
            failed += 1
        elif mode == "foundry" and code in (404, 405):
            print(f"UNVERIFIED {alias:16} -> {mid}: the Foundry endpoint has no Models API here (HTTP {code}); use --probe")
            unverified += 1
        else:
            print(f"FAIL       {alias:16} -> {mid}: HTTP {code} {out}")
            failed += 1
    return 1 if failed else (3 if unverified else 0)


if __name__ == "__main__":
    sys.exit(main())
