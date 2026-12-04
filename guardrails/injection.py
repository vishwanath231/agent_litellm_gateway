"""prompt-injection-screen: a local LiteLLM guardrail (no external service, no model call).

Decision D3 (plan-langchain-guardrails.md, 04-Dec-2026): a request whose UNTRUSTED content tries to instruct the system
is refused at the gateway. The app maps the refusal to `guardrail_blocked` and sends the task to human review.

* Scans only text inside the app's <untrusted_email|document|data> blocks. The app's own system prompt mentions
  "instructions" and the tag names, so the whole prompt is not scanned.
* Patterns: guardrails/injection-patterns.yaml, a copy of the app's SKL-PL-01 reference data (a backend test keeps
  the two equal), plus a check for tags that try to close or open a prompt section inside untrusted content.
* The error and the log name the guardrail and the pattern NUMBER only, never the matched text (it is customer data).
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

import yaml
from fastapi import HTTPException

from litellm._logging import verbose_proxy_logger
from litellm.integrations.custom_guardrail import CustomGuardrail
from litellm.types.guardrails import GuardrailEventHooks

UNTRUSTED_BLOCK = re.compile(r"<untrusted_(email|document|data)>(.*?)</untrusted_\1>", re.S)
TAG_BREAKOUT = re.compile(r"</?\s*(untrusted_[a-z]+|system|instructions?|assistant|human)\s*>", re.I)


class PromptInjectionScreen(CustomGuardrail):
    def __init__(self, patterns_file: str = "injection-patterns.yaml", **kwargs):
        kwargs.setdefault("supported_event_hooks", [GuardrailEventHooks.pre_call])
        super().__init__(**kwargs)
        path = Path(patterns_file)
        if not path.is_absolute():
            path = Path(__file__).resolve().parent / path
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        self.patterns = [re.compile(p) for p in data["patterns"]]
        verbose_proxy_logger.info("prompt-injection-screen: %d patterns from %s", len(self.patterns), path.name)

    def violation(self, text: str) -> str | None:
        """Pattern id ('p<n>' or 'tag') of the first suspected instruction inside untrusted content, else None."""
        for match in UNTRUSTED_BLOCK.finditer(text or ""):
            body = match.group(2)
            if TAG_BREAKOUT.search(body):
                return "tag"
            for line in body.splitlines():
                low = line.lower()
                for i, pat in enumerate(self.patterns, 1):
                    if pat.search(low):
                        return f"p{i}"
        return None

    async def apply_guardrail(self, inputs, request_data: dict, input_type: Literal["request", "response"], logging_obj=None):
        if input_type != "request":
            return {k: v for k, v in inputs.items() if k != "tools"}
        for text in inputs.get("texts") or []:
            hit = self.violation(text)
            if hit:
                verbose_proxy_logger.warning("prompt-injection-screen: request blocked (pattern %s)", hit)
                raise HTTPException(status_code=400, detail={
                    "error": f"Content blocked: {self.guardrail_name} (suspected instruction in untrusted content)",
                    "guardrail": self.guardrail_name, "pattern": hit})
        # without "tools": LiteLLM would otherwise re-convert the tool definitions and drop `strict` (keep_tools.py)
        return {k: v for k, v in inputs.items() if k != "tools"}
