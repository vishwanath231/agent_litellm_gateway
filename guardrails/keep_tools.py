"""Keep the request's tool definitions intact through the guardrails (LiteLLM 1.112.1 workaround).

On the Anthropic /v1/messages route, when a guardrail hands back an `inputs` dict that still contains "tools", LiteLLM
converts the tools to OpenAI format and back. The way back (AnthropicConfig._map_tool_helper) rebuilds each tool from
name, input_schema and description only, so `strict: true` is lost and the upstream no longer constrains tool input
to the schema. None of our guardrails changes tool definitions, so they return their result WITHOUT "tools" and
LiteLLM leaves the request's tools untouched. Tool calls themselves stay screened (tool_calls are kept).

Verified in agent-backend tests/gateway/test_guardrails_gateway.py::test_tool_definitions_reach_the_provider_unchanged.
"""
from __future__ import annotations

from litellm.proxy.guardrails.guardrail_hooks.litellm_content_filter.content_filter import ContentFilterGuardrail


def without_tools(result):
    if isinstance(result, dict) and "tools" in result:
        return {k: v for k, v in result.items() if k != "tools"}
    return result


class KeepToolsContentFilter(ContentFilterGuardrail):
    """LiteLLM's content filter (same patterns, block and mask behaviour); only the returned "tools" is dropped."""

    def __init__(self, **kwargs):
        kwargs.pop("guardrail", None)
        super().__init__(**kwargs)
        self.guardrail_provider = "litellm_content_filter"

    async def apply_guardrail(self, inputs, request_data, input_type, logging_obj=None):
        return without_tools(await super().apply_guardrail(inputs, request_data, input_type, logging_obj))
