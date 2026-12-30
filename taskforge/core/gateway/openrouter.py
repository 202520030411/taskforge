"""OpenRouter provider (OpenAI-style chat completions): the weak model under test, and the open models that write and
check tasks (DESIGN.md section 6).

  - one host per model, no fallback to others: every attempt in a run comes from the same serving setup
  - a model that thinks gets its own thinking back with the next request; without it a long tool loop forgets why
    it did things, and some hosts refuse the request
  - the cost of each call is read from OpenRouter's reply (`usage.cost`), else computed from the price
  - an empty reply (no text and no tool call) is treated as a fault to retry; an earlier project lost
    attempts to a host that silently returned nothing
  - HTTP 402 (no credit left) pauses the run instead of failing steps
"""
from __future__ import annotations

import json
import re
from typing import Any, Mapping

import httpx

from ..errors import BudgetExceeded
from .types import ModelRequest, ModelResponse, ProviderError, Route, ToolCall, Usage

URL = "https://openrouter.ai/api/v1/chat/completions"


_BAD_NAME = re.compile(r"[^a-zA-Z0-9_-]")


def clean_name(name: str) -> str:
    """Hosts such as Amazon Bedrock reject a whole request if any tool name in the history has other
    characters. A model sometimes glues markup to a name (`finish</function`); the call already failed as
    an unknown tool, so only the name sent back as history is cleaned."""
    return _BAD_NAME.sub("_", name or "")[:64] or "unknown_tool"


def to_openai_messages(system: str, messages) -> list[dict]:
    out: list[dict] = [{"role": "system", "content": system}] if system else []
    for m in messages:
        role = m["role"]
        if role == "user":
            out.append({"role": "user", "content": m["content"]})
        elif role == "assistant":
            msg: dict[str, Any] = {"role": "assistant", "content": m.get("content") or ""}
            if m.get("tool_calls"):
                msg["tool_calls"] = [{"id": c["id"], "type": "function",
                                      "function": {"name": clean_name(c["name"]), "arguments": json.dumps(dict(c["arguments"]))}}
                                     for c in m["tool_calls"]]
            if m.get("raw"):
                msg["reasoning_details"] = m["raw"]
            out.append(msg)
        elif role == "tool":
            out.append({"role": "tool", "tool_call_id": m["tool_call_id"], "content": m["content"]})
        else:
            raise ValueError(f"unknown message role {role!r}")
    return out


class OpenRouterProvider:
    def __init__(self, api_key: str, *, host: str, price_in: float, price_out: float, timeout_s: float = 600.0,
                 transport: httpx.BaseTransport | None = None, routes: Mapping[str, Route] | None = None):
        self.default = Route(host, price_in, price_out)       # for every model without a route of its own
        self.routes = dict(routes or {})                      # model name -> route
        self.http = httpx.Client(timeout=httpx.Timeout(timeout_s, connect=15.0), transport=transport,
                                 headers={"Authorization": f"Bearer {api_key}", "X-Title": "taskforge"})

    def route(self, request: ModelRequest) -> Route:
        return self.routes.get(request.model_name, self.default)

    def estimate_cost(self, request: ModelRequest) -> float:
        at = self.route(request)
        chars = len(request.system) + sum(len(json.dumps(m, default=str)) for m in request.messages)
        return (chars // 3 * at.price_in + min(request.max_tokens, 4000) * at.price_out) / 1e6

    def call(self, request: ModelRequest, *, role: str) -> ModelResponse:
        at = self.route(request)
        body: dict[str, Any] = {
            "model": request.model_name,
            "messages": to_openai_messages(request.system, request.messages),
            "max_tokens": request.max_tokens,
            "provider": {"order": [at.host], "allow_fallbacks": False},
            "usage": {"include": True},
            **{k: v for k, v in request.params.items() if k in ("temperature", "top_p", "top_k")},
        }
        if at.thinks and request.params.get("effort"):
            body["reasoning"] = {"effort": request.params["effort"]}
        if request.tools:
            body["tools"] = [{"type": "function", "function": {"name": t.name, "description": t.description,
                                                               "parameters": dict(t.parameters)}} for t in request.tools]
        try:
            r = self.http.post(URL, json=body)
        except httpx.HTTPError as e:
            raise ProviderError(f"{type(e).__name__}: {e}", retryable=True) from e
        if r.status_code == 402:
            raise BudgetExceeded("the OpenRouter balance is too low - top up, then raise the budget to resume")
        if r.status_code == 404 and "No endpoints found" in r.text:
            raise ProviderError(f"host {at.host} is not serving this model: {r.text[:300]}", retryable=True,
                                unavailable=True)
        if r.status_code >= 400:
            raise ProviderError(f"{r.status_code}: {r.text[:500]}", retryable=r.status_code in (408, 429) or r.status_code >= 500,
                                rate_limited=r.status_code == 429)
        try:
            data = r.json()
        except ValueError as e:                               # a long call that the host dropped: only blank lines arrived
            raise ProviderError(f"unreadable reply from {at.host}: {r.text.strip()[:200]!r}", retryable=True) from e
        if "error" in data:                                   # errors can also arrive with HTTP 200
            err = data["error"]
            code = err.get("code") if isinstance(err, dict) else None
            if "No endpoints found" in str(err):
                raise ProviderError(f"host {at.host} is not serving this model", retryable=True, unavailable=True)
            raise ProviderError(f"{code}: {str(err)[:500]}", retryable=code in (408, 429, 502, 503) or code is None,
                                rate_limited=code == 429)
        choice = (data.get("choices") or [{}])[0]
        msg = choice.get("message") or {}
        calls = []
        for c in msg.get("tool_calls") or []:
            fn = c.get("function") or {}
            try:
                args = json.loads(fn.get("arguments") or "{}")
                if not isinstance(args, dict):
                    args = {"_raw": fn.get("arguments")}
            except json.JSONDecodeError:
                args = {"_raw": fn.get("arguments")}            # the tool then answers "missing argument"
            calls.append(ToolCall(c.get("id") or f"call_{len(calls)}", fn.get("name") or "", args))
        text = msg.get("content") or ""
        usage = data.get("usage") or {}
        p_in, p_out = usage.get("prompt_tokens", 0), usage.get("completion_tokens", 0)
        cost = usage.get("cost")
        if cost is None:
            cost = (p_in * at.price_in + p_out * at.price_out) / 1e6
        if not text.strip() and not calls:
            raise ProviderError(f"empty reply from {data.get('provider', at.host)} "
                                f"(finish_reason={choice.get('finish_reason')})", retryable=True, cost_usd=float(cost))
        cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
        thinking = msg.get("reasoning_details") if at.thinks else None
        return ModelResponse(text=text, tool_calls=tuple(calls), stop_reason=choice.get("finish_reason") or "",
                             usage=Usage(p_in, p_out, cached), cost_usd=float(cost),
                             raw=tuple(dict(b) for b in thinking) if thinking else None,
                             served_by=f"{data.get('provider', '?')}/{data.get('model', request.model_name)}")
