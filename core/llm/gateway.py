"""Provider gateway client — the app talks to ONE LiteLLM endpoint (ADR-0004).

Provider-agnostic by construction: the app requests a ROUTE NAME (LLM_PROVIDER: cloud/local)
and LiteLLM maps it to the configured vendor/model. The app authenticates with
LITELLM_MASTER_KEY and never holds a model-vendor key (that is confined to the gateway
service). Every call carries an explicit timeout and a bounded backoff retry on transient
provider errors (429 quota / 5xx high-demand) so a slow/unreachable provider fails fast
rather than hanging the loop.
"""

from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any

from openai import (
    APIConnectionError,
    APITimeoutError,
    InternalServerError,
    OpenAI,
    RateLimitError,
)

logger = logging.getLogger("llm")

_TRANSIENT = (RateLimitError, InternalServerError, APIConnectionError, APITimeoutError)


class GatewayError(Exception):
    """Raised when a gateway call fails after exhausting bounded retries."""


@dataclass
class LLMResponse:
    text: str | None = None
    # [{"id": str, "name": str, "arguments": dict}] — tool calls the model requested.
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    # Per-call token usage from the response (prompt = what went IN, completion = what came OUT).
    # Surfaced in-app (UI trace + OTel span + logs). Per-call USD cost is computed at the LiteLLM
    # gateway and read from there (its headers / UI), not in the app.
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None


class LLMGateway:
    def __init__(
        self,
        *,
        base_url: str | None = None,
        api_key: str | None = None,
        model: str | None = None,
        timeout: float = 20.0,
        max_retries: int = 4,
    ) -> None:
        self._client = OpenAI(
            base_url=base_url or os.environ["LITELLM_BASE_URL"],
            api_key=api_key or os.environ["LITELLM_MASTER_KEY"],
            timeout=timeout,
            max_retries=0,  # we own the retry loop for visibility/control
        )
        # The model is the ROUTE NAME (LLM_PROVIDER); LiteLLM maps it to a concrete model.
        self._model = model or os.environ.get("LLM_PROVIDER", "cloud")
        self._timeout = timeout
        self._max_retries = max_retries

    def chat(
        self,
        messages: list[dict],
        tool_specs: list[dict] | None = None,
        *,
        deadline_s: float | None = None,
    ) -> LLMResponse:
        """One provider round-trip. Returns the model's text or the tool calls it requested.

        If ``deadline_s`` is given, each attempt's timeout is capped to the time remaining and
        retries stop at the deadline — so the call actually aborts near the caller's budget
        (important because provider quota is precious) rather than retrying past it.
        """
        start = time.monotonic()

        def remaining() -> float | None:
            return None if deadline_s is None else deadline_s - (time.monotonic() - start)

        attempt = 0
        while True:
            left = remaining()
            if left is not None and left <= 0:
                raise GatewayError("gateway deadline exceeded before a response")
            call_timeout = self._timeout if left is None else max(min(self._timeout, left), 1.0)
            try:
                # Plain .create() so the OpenInference auto-instrumentation keeps capturing the
                # LLM input/output span in Phoenix; token usage comes off the parsed response.
                resp = self._client.with_options(timeout=call_timeout).chat.completions.create(
                    model=self._model,
                    messages=messages,
                    tools=tool_specs or None,
                    temperature=0,
                )
                break
            except _TRANSIENT as exc:
                attempt += 1
                if attempt > self._max_retries:
                    raise GatewayError(
                        f"gateway call failed after {attempt} attempts: {exc}"
                    ) from exc
                backoff = min(2**attempt, 8) * 0.5
                left = remaining()
                if left is not None:
                    if left <= 0.5:
                        raise GatewayError("gateway deadline exceeded during retry") from exc
                    backoff = min(backoff, left - 0.5)
                logger.warning(
                    "gateway transient error (%s); retry %d in %.1fs",
                    type(exc).__name__,
                    attempt,
                    backoff,
                )
                time.sleep(backoff)

        usage = resp.usage
        prompt_tokens = usage.prompt_tokens if usage else None
        completion_tokens = usage.completion_tokens if usage else None
        total_tokens = usage.total_tokens if usage else None
        if total_tokens is not None:
            logger.info(
                "llm call: route=%s prompt_tokens=%s completion_tokens=%s total_tokens=%s",
                self._model,
                prompt_tokens,
                completion_tokens,
                total_tokens,
            )
        message = resp.choices[0].message
        tool_calls: list[dict[str, Any]] = []
        for call in message.tool_calls or []:
            try:
                args = json.loads(call.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}
            tool_calls.append({"id": call.id, "name": call.function.name, "arguments": args})
        return LLMResponse(
            text=message.content,
            tool_calls=tool_calls,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
        )

    def embed(self, texts: list[str]) -> list[list[float]]:
        """Embed texts via the gateway's `embed` route — a LOCAL, CPU-friendly nomic-embed model in
        its own container, so the RAG corpus never leaves the estate (the data-sovereignty story,
        live). Same auth + bounded-retry discipline as ``chat``; a plain ``.embeddings.create()`` so
        OpenInference captures the span WHEREVER setup_tracing() ran — the app process and, since F22,
        the MCP process too (the runtime query-embed path). The bootstrap embed in the standalone
        `embedder` container is untraced by design. Returns one vector per input, order preserved.
        """
        if not texts:
            return []
        attempt = 0
        while True:
            try:
                resp = self._client.embeddings.create(model="embed", input=texts)
                break
            except _TRANSIENT as exc:
                attempt += 1
                if attempt > self._max_retries:
                    raise GatewayError(
                        f"embed call failed after {attempt} attempts: {exc}"
                    ) from exc
                backoff = min(2**attempt, 8) * 0.5
                logger.warning(
                    "embed transient error (%s); retry %d in %.1fs",
                    type(exc).__name__,
                    attempt,
                    backoff,
                )
                time.sleep(backoff)
        return [list(d.embedding) for d in resp.data]
