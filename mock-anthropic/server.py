"""Deterministic stand-in for the Anthropic Messages API, used ONLY to test the LiteLLM gateway without spending tokens.

It is the *upstream* of LiteLLM in the `mock` compose profile (ANTHROPIC_API_BASE=http://mock-anthropic:8080), so every
request in a gateway test really passes through LiteLLM: virtual-key auth, model allowlists, rate limits, spend logs and
request translation are all exercised; only the model at the end is fake. It is never used with real data.

Standard library only (runs inside the pinned LiteLLM image; no extra image to trust).

Behaviour is selected by markers in the request text, so tests can drive LiteLLM end to end:
    [[mock:status=429;retry_after=2]]   provider rate limit (429 rate_limit_error + retry-after)
    [[mock:status=529]]                 provider overloaded (529 overloaded_error); also 500/503
    [[mock:fail_times=2;key=abc]]       fail the first N requests carrying key=abc with 529, then answer normally
    [[mock:delay_ms=800]]               wait before answering (timeouts, load tests)
    [[mock:refusal]]                    stop_reason=refusal with empty text
    [[mock:max_tokens]]                 stop_reason=max_tokens (truncated output)
    [[mock:invalid_json]]               text that is not JSON (structured-output validation failure)
    [[mock:context_window]]             400 invalid_request_error "prompt is too long"
    [[mock:json=<base64 JSON>]]         return exactly this JSON as the text answer
    [[mock:tool=<name>:<base64 JSON>]]  answer with a tool_use block (only if that tool was offered)
    [[mock:rogue_tool=<name>]]          answer with a tool_use block for a tool that was NOT offered (guardrail tests)
Without markers: a JSON instance synthesised from output_config.format.schema, else a short text.

Inspection (test harness only): GET /__mock/requests, POST /__mock/reset.
Replay rules (test harness only): POST /__mock/rules {"sha256": <sha256 of the last user message text>, "json": {...}}
answers that exact request with that JSON - used to run whole business workflows through the real gateway with the
same answers the deterministic fixture extractors give.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PROVIDER_KEY = os.environ.get("MOCK_PROVIDER_KEY", "")
KNOWN_MODELS = [m.strip() for m in os.environ.get("MOCK_KNOWN_MODELS", "claude-haiku-5-5,claude-sonnet-5-5,claude-opus-5-5").split(",") if m.strip()]
MAX_RECORDED = 500
MARKER = re.compile(r"\[\[mock:([^\]]*)\]\]")

_lock = threading.Lock()
_requests: list[dict] = []
_fail_counts: dict[str, int] = {}
_rules: dict[str, str] = {}  # sha256(last user text) -> JSON text answer


# ------------------------------------------------------------------ helpers
def _text_of(content) -> str:
    if isinstance(content, str):
        return content
    out = []
    for b in content or []:
        if isinstance(b, dict):
            if b.get("type") == "text":
                out.append(b.get("text", ""))
            elif b.get("type") == "tool_result":
                c = b.get("content")
                out.append(_text_of(c) if not isinstance(c, str) else c)
    return "\n".join(out)


def _last_user_text(body: dict) -> str:
    msgs = [m for m in body.get("messages", []) if m.get("role") == "user"]
    return _text_of(msgs[-1]["content"]) if msgs else ""


def _directives(body: dict) -> dict[str, str]:
    """Markers from the LAST user message only, so a tool round-trip can answer differently from the first turn."""
    text = _last_user_text(body)
    d: dict[str, str] = {}
    for m in MARKER.finditer(text):
        for part in m.group(1).split(";"):
            k, _, v = part.partition("=")
            d[k.strip()] = v.strip()
    return d


def _synth(schema: dict, defs: dict, depth: int = 0):
    """Minimal instance that validates against a JSON Schema (the subset Pydantic emits)."""
    if depth > 12:
        return None
    if "$ref" in schema:
        return _synth(defs.get(schema["$ref"].split("/")[-1], {}), defs, depth + 1)
    if "const" in schema:
        return schema["const"]
    if "enum" in schema:
        return schema["enum"][0]
    for k in ("anyOf", "oneOf"):
        if k in schema:
            opts = schema[k]
            non_null = [o for o in opts if o.get("type") != "null"]
            if any(o.get("type") == "null" for o in opts):
                return None
            return _synth(non_null[0], defs, depth + 1)
    t = schema.get("type")
    if isinstance(t, list):
        t = next((x for x in t if x != "null"), "null")
    if t == "object" or "properties" in schema:
        props = schema.get("properties", {})
        return {k: _synth(props[k], defs, depth + 1) for k in schema.get("required", list(props))}
    if t == "array":
        n = schema.get("minItems", 0)
        return [_synth(schema.get("items", {}), defs, depth + 1) for _ in range(n)]
    if t == "string":
        return "x" * schema.get("minLength", 0) if schema.get("minLength") else "mock"
    if t in ("number", "integer"):
        lo = schema.get("minimum", schema.get("exclusiveMinimum", 0))
        hi = schema.get("maximum", None)
        v = lo if hi is None else min(max(lo, 0.5 if t == "number" else 0), hi)
        return int(v) if t == "integer" else v
    if t == "boolean":
        return False
    return None


def _usage(body: dict, out_text: str) -> dict:
    inp = len(json.dumps(body.get("system", ""))) + len(json.dumps(body.get("messages", [])))
    return {"input_tokens": max(1, inp // 4), "output_tokens": max(1, len(out_text) // 4)}


def _error(status: int, etype: str, msg: str) -> tuple[int, dict]:
    return status, {"type": "error", "error": {"type": etype, "message": msg}}


# ------------------------------------------------------------------ the fake model
def answer(body: dict) -> tuple[int, dict, dict]:
    """Returns (status, response JSON, extra headers)."""
    d = _directives(body)
    if "delay_ms" in d:
        time.sleep(int(d["delay_ms"]) / 1000)
    if body.get("model") not in KNOWN_MODELS:
        s, e = _error(404, "not_found_error", f"model: {body.get('model')}")
        return s, e, {}
    if "fail_times" in d:
        key = d.get("key", "default")
        with _lock:
            _fail_counts[key] = _fail_counts.get(key, 0) + 1
            n = _fail_counts[key]
        if n <= int(d["fail_times"]):
            s, e = _error(529, "overloaded_error", "Overloaded (mock)")
            return s, e, {}
    if "status" in d:
        st = int(d["status"])
        etype = {429: "rate_limit_error", 529: "overloaded_error", 400: "invalid_request_error"}.get(st, "api_error")
        s, e = _error(st, etype, f"mock status {st}")
        hdr = {"retry-after": d["retry_after"]} if "retry_after" in d else {}
        return s, e, hdr
    if "context_window" in d:
        s, e = _error(400, "invalid_request_error", "prompt is too long: 1200000 tokens > 1000000 maximum")
        return s, e, {}

    stop, content = "end_turn", []
    offered = {t.get("name") for t in body.get("tools", []) or []}
    if "refusal" in d:
        stop = "refusal"
        content = [{"type": "text", "text": ""}]
    elif "rogue_tool" in d:
        stop = "tool_use"
        content = [{"type": "tool_use", "id": f"toolu_{uuid.uuid4().hex[:20]}", "name": d["rogue_tool"], "input": {}}]
    elif "tool" in d:
        name, _, b64 = d["tool"].partition(":")
        if name in offered:
            stop = "tool_use"
            content = [{"type": "tool_use", "id": f"toolu_{uuid.uuid4().hex[:20]}", "name": name,
                        "input": json.loads(base64.b64decode(b64) or b"{}")}]
        else:
            content = [{"type": "text", "text": f"tool {name} was not offered"}]
    elif "json" in d:
        content = [{"type": "text", "text": base64.b64decode(d["json"]).decode()}]
    elif (rule := _rules.get(hashlib.sha256(_last_user_text(body).encode()).hexdigest())) is not None:
        content = [{"type": "text", "text": rule}]
    elif "invalid_json" in d:
        content = [{"type": "text", "text": "Sure! Here is the data you asked for (not JSON)."}]
    else:
        fmt = ((body.get("output_config") or {}).get("format") or {})
        if fmt.get("type") == "json_schema":
            sch = fmt.get("schema", {})
            content = [{"type": "text", "text": json.dumps(_synth(sch, sch.get("$defs", {})))}]
        else:
            content = [{"type": "text", "text": "mock answer"}]
    if "max_tokens" in d:
        stop = "max_tokens"
    out_text = json.dumps(content)
    msg = {"id": f"msg_mock_{uuid.uuid4().hex[:16]}", "type": "message", "role": "assistant", "model": body.get("model"),
           "content": content, "stop_reason": stop, "stop_sequence": None, "usage": _usage(body, out_text)}
    if stop == "refusal":
        msg["stop_details"] = {"type": "refusal", "category": None, "explanation": "mock refusal"}
    return 200, msg, {}


def sse_events(msg: dict):
    """The same message as an Anthropic SSE stream."""
    start = {**msg, "content": [], "stop_reason": None, "usage": {"input_tokens": msg["usage"]["input_tokens"], "output_tokens": 0}}
    yield "message_start", {"type": "message_start", "message": start}
    for i, b in enumerate(msg["content"]):
        if b["type"] == "text":
            yield "content_block_start", {"type": "content_block_start", "index": i, "content_block": {"type": "text", "text": ""}}
            txt = b["text"]
            for j in range(0, max(len(txt), 1), 40):
                yield "content_block_delta", {"type": "content_block_delta", "index": i,
                                              "delta": {"type": "text_delta", "text": txt[j:j + 40]}}
        else:
            yield "content_block_start", {"type": "content_block_start", "index": i,
                                          "content_block": {"type": "tool_use", "id": b["id"], "name": b["name"], "input": {}}}
            yield "content_block_delta", {"type": "content_block_delta", "index": i,
                                          "delta": {"type": "input_json_delta", "partial_json": json.dumps(b["input"])}}
        yield "content_block_stop", {"type": "content_block_stop", "index": i}
    yield "message_delta", {"type": "message_delta", "delta": {"stop_reason": msg["stop_reason"], "stop_sequence": None},
                            "usage": {"output_tokens": msg["usage"]["output_tokens"]}}
    yield "message_stop", {"type": "message_stop"}


# ------------------------------------------------------------------ HTTP
class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # keep container logs quiet; no request bodies in logs
        pass

    def _send(self, status: int, obj, headers: dict | None = None) -> None:
        raw = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(raw)))
        self.send_header("request-id", f"req_mock_{uuid.uuid4().hex[:12]}")
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(raw)

    def _authorised(self) -> bool:
        return not PROVIDER_KEY or self.headers.get("x-api-key") == PROVIDER_KEY

    def do_GET(self):  # noqa: N802
        if self.path == "/health":
            return self._send(200, {"status": "ok"})
        if self.path.startswith("/__mock/requests"):
            with _lock:
                return self._send(200, list(_requests))
        if not self._authorised():
            return self._send(*_error(401, "authentication_error", "invalid x-api-key"))
        m = re.match(r"^/v1/models/([^/?]+)", self.path)
        if m:
            mid = m.group(1)
            if mid in KNOWN_MODELS:
                return self._send(200, {"type": "model", "id": mid, "display_name": mid, "created_at": "2026-01-01T00:00:00Z"})
            return self._send(*_error(404, "not_found_error", f"model: {mid}"))
        if self.path.startswith("/v1/models"):
            return self._send(200, {"data": [{"type": "model", "id": m} for m in KNOWN_MODELS], "has_more": False})
        return self._send(*_error(404, "not_found_error", "unknown path"))

    def do_POST(self):  # noqa: N802
        n = int(self.headers.get("content-length") or 0)
        raw = self.rfile.read(n) if n else b"{}"
        if self.path == "/__mock/reset":
            with _lock:
                _requests.clear()
                _fail_counts.clear()
                _rules.clear()
            return self._send(200, {"ok": True})
        if self.path == "/__mock/rules":
            rule = json.loads(raw or b"{}")
            with _lock:
                _rules[rule["sha256"]] = json.dumps(rule["json"])
            return self._send(200, {"ok": True, "rules": len(_rules)})
        # "/anthropic/v1/messages" is the Microsoft Foundry form of the same API (LLM_UPSTREAM=foundry)
        if not self.path.removeprefix("/anthropic").startswith("/v1/messages"):
            return self._send(*_error(404, "not_found_error", "unknown path"))
        try:
            body = json.loads(raw or b"{}")
        except ValueError:
            return self._send(*_error(400, "invalid_request_error", "body is not JSON"))
        key = self.headers.get("x-api-key") or ""
        with _lock:
            _requests.append({"path": self.path, "body": body, "headers": {
                "x_api_key_matches_provider_key": bool(PROVIDER_KEY) and key == PROVIDER_KEY,
                "x_api_key_prefix": key[:7], "anthropic_version": self.headers.get("anthropic-version"),
                "anthropic_beta": self.headers.get("anthropic-beta"), "has_authorization": "authorization" in self.headers}})
            del _requests[:-MAX_RECORDED]
        if not self._authorised():
            return self._send(*_error(401, "authentication_error", "invalid x-api-key"))
        status, obj, hdr = answer(body)
        if status != 200 or not body.get("stream"):
            return self._send(status, obj, hdr)
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("cache-control", "no-cache")
        self.send_header("connection", "close")
        self.end_headers()
        for ev, data in sse_events(obj):
            self.wfile.write(f"event: {ev}\ndata: {json.dumps(data)}\n\n".encode())
            self.wfile.flush()
        self.close_connection = True


def main() -> None:
    port = int(os.environ.get("MOCK_PORT", "8080"))
    srv = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    srv.daemon_threads = True
    print(f"mock-anthropic listening on :{port}; models={KNOWN_MODELS}", flush=True)
    srv.serve_forever()


if __name__ == "__main__":
    main()
