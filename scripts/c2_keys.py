"""C2 live-validation admin tool (docs: agent-backend/docs/implementation/c2-live-validation-plan.md).

C2 temporary gateway keys (infrastructure-administrator action; master key read from the gateway .env, never printed).

    python c2_keys.py create   -> registers c2-validation (USD 2.00 ceiling) and c2-rpm1; writes their values to c2_keys.env
    python c2_keys.py status   -> spend per temporary key
    python c2_keys.py revoke   -> deletes both keys at the gateway and removes c2_keys.env
Key values are written only to c2_keys.env in this session's scratchpad and never printed.
"""
import os
import secrets
import sys
from pathlib import Path

import httpx

GW = "http://127.0.0.1:4000"
OUT = Path(os.environ.get("C2_KEYS_FILE", "c2_keys.env"))  # keep it outside the repository (e.g. a temp dir)
M = {"Authorization": "Bearer " + os.environ["LITELLM_MASTER_KEY"]}
ALL = ["fast-model", "standard-model", "reasoning-model"]
# C13: C2_MODELS=fast-model (Haiku only), C2_RPM=10, C2_SKIP_RPM1=1 (no second key). Defaults = the C2 set-up.
MODELS = [m.strip() for m in os.environ.get("C2_MODELS", ",".join(ALL)).split(",") if m.strip()]
KEYS = {
    "C2_KEY": {"key_alias": os.environ.get("C2_KEY_ALIAS", "c2-validation"), "models": MODELS,
               "max_budget": float(os.environ.get("C2_MAX_BUDGET", "2.00")), "budget_duration": "1d",
               "rpm_limit": int(os.environ.get("C2_RPM", "10")),
               "max_parallel_requests": 1, "duration": "24h",
               "metadata": {"purpose": os.environ.get("C2_PURPOSE", "C2 live validation"), "agent_id": "C2"}},
    "C2_RPM1_KEY": {"key_alias": "c2-rpm1", "models": ["fast-model"], "max_budget": 0.05, "budget_duration": "1d", "rpm_limit": 1,
                    "max_parallel_requests": 1, "duration": "24h", "metadata": {"purpose": "C2-08 rate-limit check", "agent_id": "C2"}},
}
if os.environ.get("C2_SKIP_RPM1") == "1":
    KEYS.pop("C2_RPM1_KEY")


def read_env() -> dict:
    return dict(line.split("=", 1) for line in OUT.read_text().splitlines() if "=" in line) if OUT.exists() else {}


def main(cmd: str) -> int:
    if cmd == "create":
        if OUT.exists():
            print("c2_keys.env exists already: revoke first"); return 1
        values = {}
        for env, spec in KEYS.items():
            value = "sk-c2-" + secrets.token_urlsafe(32)
            r = httpx.post(f"{GW}/key/generate", headers=M, json={"key": value, **spec}, timeout=30)
            r.raise_for_status()
            values[env] = value
            print(f"created {spec['key_alias']}: models={spec['models']} max_budget={spec['max_budget']} rpm={spec['rpm_limit']} "
                  f"parallel={spec['max_parallel_requests']} expires={r.json().get('expires')}")
        OUT.write_text("".join(f"{k}={v}\n" for k, v in values.items()))
        return 0
    if cmd == "status":
        for env, v in read_env().items():
            info = httpx.get(f"{GW}/key/info", headers=M, params={"key": v}, timeout=30).json().get("info", {})
            print(f"{info.get('key_alias')}: spend={info.get('spend')} max_budget={info.get('max_budget')}")
        return 0
    if cmd == "revoke":
        vals = list(read_env().values())
        if vals:
            r = httpx.post(f"{GW}/key/delete", headers=M, json={"keys": vals}, timeout=30)
            print("revoke:", r.status_code, "deleted", len(r.json().get("deleted_keys", [])) if r.status_code == 200 else r.text[:200])
            for v in vals:  # proof: the key no longer authenticates
                t = httpx.post(f"{GW}/v1/messages", headers={"x-api-key": v, "anthropic-version": "2023-06-01"},
                               json={"model": "fast-model", "max_tokens": 1, "messages": [{"role": "user", "content": "x"}]}, timeout=30)
                print("  revoked key now answers:", t.status_code)
        OUT.unlink(missing_ok=True)
        return 0
    print(__doc__); return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else ""))
