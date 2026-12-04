"""Administrator reconciliation: app ledger (agent_runs) <-> gateway spend log. Run with the master key, in its own process;
never inside the app (the app never reads the spend log).

Two modes:
  C2 (unchanged, C2-07):   C2_EVIDENCE=<ledger.jsonl> C2_KEY=... C2_RPM1_KEY=... python c2_reconcile.py
                           joins on litellm_call_id (one row per model step, its last call).
  Steps (MA-1):            python c2_reconcile.py --steps <agent_runs.jsonl> [--key <virtual key>]... [--date yyyy-mm-dd]
                           groups every gateway call by its `step:` tag and checks each agent_runs row (by step_id)
                           against all calls of its step: tool rounds (seq), retries (att), failures, fallback /
                           escalation steps, and gateway calls with no app row (orphaned, e.g. a process interruption).
  The agent_runs export comes from agent-backend `scripts/export_attribution.py` (ids, counts and cost only).
Env: LITELLM_MASTER_KEY (required), RECON_GATEWAY (default http://127.0.0.1:4000), USD_INR (default 84).
Nothing here prints prompts, responses or keys; it reports whether the spend log holds any message content.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
from pathlib import Path

GATEWAY = os.environ.get("RECON_GATEWAY", "http://127.0.0.1:4000")


# ------------------------------------------------------------------ pure functions (tested in agent-backend/tests/gateway)
def tags_of(entry: dict) -> dict[str, str]:
    out = {}
    for t in entry.get("request_tags") or []:
        if isinstance(t, str) and ":" in t and not t.lower().startswith("user-agent"):
            k, v = t.split(":", 1)
            out[k] = v
    return out


def _secs(ts: str | None) -> float | None:
    if not ts:
        return None
    try:
        return dt.datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def has_content(entry: dict) -> bool:
    return entry.get("messages") not in (None, {}, [], "", "{}") or entry.get("response") not in (None, {}, [], "", "{}")


def reconcile_steps(runs: list[dict], logs: list[dict], usd_inr: float = 84.0, tol_usd: float = 1e-6) -> dict:
    """Join agent_runs rows (by step_id) with every gateway call tagged step:<id>. Returns a report dict."""
    steps: dict[str, list[dict]] = {}
    untagged = []
    for e in logs:
        tg = tags_of(e)
        if "step" not in tg:
            untagged.append(e.get("litellm_call_id") or e.get("request_id"))
            continue
        steps.setdefault(tg["step"], []).append({
            "call_id": e.get("litellm_call_id") or e.get("request_id"), "seq": int(tg["seq"]) if tg.get("seq", "").isdigit() else None,
            "att": int(tg["att"]) if tg.get("att", "").isdigit() else None, "rt": tg.get("rt"), "task": tg.get("task"),
            "agent": tg.get("agent"), "skill": tg.get("skill"), "status": e.get("status"), "model": e.get("model"),
            "alias": e.get("model_group"), "in": e.get("prompt_tokens") or 0, "out": e.get("completion_tokens") or 0,
            "spend": float(e.get("spend") or 0), "start": _secs(e.get("startTime")), "end": _secs(e.get("endTime"))})
    by_step = {r["step_id"]: r for r in runs if r.get("step_id")}
    report: dict = {"steps": {}, "orphaned_calls": [], "runs_without_calls": [], "mismatches": [], "untagged_calls": untagged}
    for sid, calls in steps.items():
        calls.sort(key=lambda c: (c["seq"] or 0, c["att"] or 0))
        ok = [c for c in calls if c["status"] == "success"]
        starts = [c["start"] for c in calls if c["start"] is not None]
        ends = [c["end"] for c in calls if c["end"] is not None]
        summary = {"calls": len(calls), "seqs": sorted({c["seq"] for c in calls if c["seq"] is not None}),
                   "retries": sum(1 for c in calls if (c["att"] or 0) > 0), "failed": sum(1 for c in calls if c["status"] != "success"),
                   "models": sorted({c["model"] for c in calls if c["model"]}), "in": sum(c["in"] for c in ok),
                   "out": sum(c["out"] for c in ok), "spend_usd": round(sum(c["spend"] for c in calls), 9),
                   "latency_s": round(max(ends) - min(starts), 3) if starts and ends else None,
                   "task": calls[0]["task"], "agent": calls[0]["agent"], "skill": calls[0]["skill"], "rt": calls[0]["rt"],
                   "call_ids": [c["call_id"] for c in calls]}
        report["steps"][sid] = summary
        run = by_step.get(sid)
        if run is None:
            report["orphaned_calls"].append({"step": sid, "billed_usd": summary["spend_usd"], "calls": summary["call_ids"],
                                             "task": summary["task"]})
            continue
        if (summary["in"], summary["out"]) != (run.get("input_tokens") or 0, run.get("output_tokens") or 0):
            report["mismatches"].append({"step": sid, "what": "tokens", "gateway": (summary["in"], summary["out"]),
                                         "app": (run.get("input_tokens"), run.get("output_tokens"))})
        app_usd = float(run.get("cost_inr") or 0) / usd_inr
        if abs(summary["spend_usd"] - app_usd) > tol_usd:
            report["mismatches"].append({"step": sid, "what": "cost_usd", "gateway": summary["spend_usd"], "app": round(app_usd, 9)})
        if ok and run.get("gateway_call_id") and run["gateway_call_id"] != ok[-1]["call_id"]:
            report["mismatches"].append({"step": sid, "what": "last_call_id", "gateway": ok[-1]["call_id"], "app": run["gateway_call_id"]})
    for sid, run in by_step.items():
        if sid not in steps and run.get("provider") != "fixture":
            report["runs_without_calls"].append({"step": sid, "status": run.get("status"), "error_category": run.get("error_category")})
    report["content_in_spend_log"] = [e.get("litellm_call_id") for e in logs if has_content(e)]
    return report


# ------------------------------------------------------------------ IO
def fetch_logs(master: str, keys: list[str] | None, day: dt.date) -> list[dict]:
    import httpx

    h = {"Authorization": "Bearer " + master}
    params = {"start_date": str(day), "end_date": str(day + dt.timedelta(days=1)), "summarize": "false"}
    out = []
    for k in keys or [None]:
        p = {**params, **({"api_key": k} if k else {})}
        r = httpx.get(f"{GATEWAY}/spend/logs", headers=h, timeout=60, params=p)
        r.raise_for_status()
        out += r.json()
    return out


def main_steps(argv: list[str]) -> int:
    runs_file = argv[argv.index("--steps") + 1]
    keys = [argv[i + 1] for i, a in enumerate(argv) if a == "--key"]
    day = dt.date.fromisoformat(argv[argv.index("--date") + 1]) if "--date" in argv else dt.date.today()
    runs = [json.loads(x) for x in Path(runs_file).read_text(encoding="utf-8").splitlines() if x.strip()]
    logs = fetch_logs(os.environ["LITELLM_MASTER_KEY"], keys, day)
    rep = reconcile_steps(runs, logs, float(os.environ.get("USD_INR", "84")))
    print(f"gateway calls: {len(logs)} ({len(rep['untagged_calls'])} without a step tag); steps: {len(rep['steps'])}; app runs: {len(runs)}")
    for sid, s in rep["steps"].items():
        print(f"  step {sid}: calls={s['calls']} seqs={s['seqs']} retries={s['retries']} failed={s['failed']} models={s['models']} "
              f"tokens={s['in']}/{s['out']} spend_usd={s['spend_usd']} latency_s={s['latency_s']} task={s['task']} rt={s['rt']}")
    print("orphaned gateway calls (no agent_runs row):", rep["orphaned_calls"] or "none")
    print("agent_runs without gateway calls:", rep["runs_without_calls"] or "none")
    print("mismatches:", rep["mismatches"] or "none")
    print("prompt/response stored in spend log:", rep["content_in_spend_log"] or "none")
    return 1 if rep["mismatches"] or rep["content_in_spend_log"] else 0


def main_c2() -> int:
    """C2-07 mode, unchanged behaviour."""
    import httpx

    evidence = os.environ["C2_EVIDENCE"]  # written by agent-backend/tests/live
    h = {"Authorization": "Bearer " + os.environ["LITELLM_MASTER_KEY"]}
    today = dt.date.today()
    keys = [os.environ["C2_KEY"]] + ([os.environ["C2_RPM1_KEY"]] if os.environ.get("C2_RPM1_KEY") else [])
    per_key = [httpx.get(f"{GATEWAY}/spend/logs", headers=h, timeout=60, params={"api_key": k, "start_date": str(today),
                         "end_date": str(today + dt.timedelta(days=1)), "summarize": "false"}).json() for k in keys]
    allg = [e for lst in per_key for e in lst]
    by_call = {e.get("litellm_call_id"): e for e in allg}
    ledger = [json.loads(x) for x in Path(evidence).read_text(encoding="utf-8").splitlines() if x.strip()]
    billed = [c for c in ledger if c["gateway_call_id"] and c["input_tokens"]]
    mism, missing = [], []
    for c in billed:
        e = by_call.get(c["gateway_call_id"])
        if e is None:
            missing.append((c["c2"], c["gateway_call_id"]))
            continue
        if (e.get("prompt_tokens"), e.get("completion_tokens")) != (c["input_tokens"], c["output_tokens"]):
            mism.append((c["c2"], "tokens", e.get("prompt_tokens"), e.get("completion_tokens"), c["input_tokens"], c["output_tokens"]))
        if abs(float(e.get("spend") or 0) - c["cost_inr_recorded"] / 84) > 1e-6:
            mism.append((c["c2"], "cost", float(e.get("spend") or 0), round(c["cost_inr_recorded"] / 84, 7)))
    leaks = [e.get("litellm_call_id") for e in allg if has_content(e)]
    gw_total = sum(float(e.get("spend") or 0) for e in allg)
    known = {c["gateway_call_id"] for c in ledger}
    unmatched_billed = [e for e in allg if float(e.get("spend") or 0) > 0 and e.get("litellm_call_id") not in known]
    per_model: dict = {}
    for e in allg:
        pm = per_model.setdefault(e.get("model"), [0, 0, 0, 0.0])
        pm[0] += 1
        pm[1] += e.get("prompt_tokens") or 0
        pm[2] += e.get("completion_tokens") or 0
        pm[3] += float(e.get("spend") or 0)
    print(f"gateway entries: {[len(x) for x in per_key]} per key; gateway spend USD {gw_total:.6f}")
    print(f"app ledger: {len(ledger)} runs, billed {len(billed)}; recorded USD {sum(c['cost_inr_recorded'] for c in ledger)/84:.6f}; "
          f"conservative USD {sum(c['cost_usd'] for c in ledger):.6f}")
    print("per model (entries, prompt, completion, USD):", {k: (v[0], v[1], v[2], round(v[3], 6)) for k, v in per_model.items()})
    print("billed calls missing at gateway:", missing or "none")
    print("token/cost mismatches:", mism or "none")
    print("gateway-billed calls unknown to the app:", [(e.get("model"), e.get("spend"), tags_of(e).get("step")) for e in unmatched_billed] or "none")
    print("prompt/response stored in spend log:", leaks or "none")
    return 0


if __name__ == "__main__":
    sys.exit(main_steps(sys.argv) if "--steps" in sys.argv else main_c2())
