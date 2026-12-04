"""C2-07 admin reconciliation (run with the master key, in its own process; never inside the app): app ledger (agent_runs evidence) <-> gateway spend log, joined on litellm_call_id."""
import datetime as dt
import json
import os
from pathlib import Path

import httpx

EVIDENCE = os.environ["C2_EVIDENCE"]  # written by agent-backend/tests/live
H = {"Authorization": "Bearer " + os.environ["LITELLM_MASTER_KEY"]}
today = dt.date.today()
logs = httpx.get("http://127.0.0.1:4000/spend/logs", headers=H, timeout=60, params={"api_key": os.environ["C2_KEY"], "start_date": str(today),
                 "end_date": str(today + dt.timedelta(days=1)), "summarize": "false"}).json()
rpm1 = httpx.get("http://127.0.0.1:4000/spend/logs", headers=H, timeout=60, params={"api_key": os.environ["C2_RPM1_KEY"], "start_date": str(today),
                 "end_date": str(today + dt.timedelta(days=1)), "summarize": "false"}).json()
allg = logs + rpm1
by_call = {l.get("litellm_call_id"): l for l in allg}
ledger = [json.loads(x) for x in Path(EVIDENCE).read_text(encoding="utf-8").splitlines() if x.strip()]
billed = [c for c in ledger if c["gateway_call_id"] and c["input_tokens"]]
mism, leaks, missing = [], [], []
for c in billed:
    l = by_call.get(c["gateway_call_id"])
    if l is None:
        missing.append((c["c2"], c["gateway_call_id"])); continue
    if (l.get("prompt_tokens"), l.get("completion_tokens")) != (c["input_tokens"], c["output_tokens"]):
        mism.append((c["c2"], "tokens", l.get("prompt_tokens"), l.get("completion_tokens"), c["input_tokens"], c["output_tokens"]))
    if abs(float(l.get("spend") or 0) - c["cost_inr_recorded"] / 84) > 1e-6:
        mism.append((c["c2"], "cost", float(l.get("spend") or 0), round(c["cost_inr_recorded"] / 84, 7)))
for l in allg:
    if l.get("messages") not in (None, {}, [], "", "{}") or l.get("response") not in (None, {}, [], "", "{}"):
        leaks.append(l.get("litellm_call_id"))
gw_total = sum(float(l.get("spend") or 0) for l in allg)
unmatched_billed = [l for l in allg if float(l.get("spend") or 0) > 0 and l.get("litellm_call_id") not in {c["gateway_call_id"] for c in ledger}]
per_model = {}
for l in allg:
    m = l.get("model"); per_model.setdefault(m, [0, 0, 0, 0.0]); pm = per_model[m]
    pm[0] += 1; pm[1] += l.get("prompt_tokens") or 0; pm[2] += l.get("completion_tokens") or 0; pm[3] += float(l.get("spend") or 0)
print(f"gateway entries: c2-validation={len(logs)} c2-rpm1={len(rpm1)}; gateway spend USD {gw_total:.6f}")
print(f"app ledger: {len(ledger)} runs, billed {len(billed)}; recorded USD {sum(c['cost_inr_recorded'] for c in ledger)/84:.6f}; conservative USD {sum(c['cost_usd'] for c in ledger):.6f}")
print("per model (entries, prompt, completion, USD):", {k: (v[0], v[1], v[2], round(v[3], 6)) for k, v in per_model.items()})
print("billed calls missing at gateway:", missing or "none")
print("token/cost mismatches:", mism or "none")
print("gateway-billed calls unknown to the app:", [(l.get('model'), l.get('spend')) for l in unmatched_billed] or "none")
print("prompt/response stored in spend log:", leaks or "none")
