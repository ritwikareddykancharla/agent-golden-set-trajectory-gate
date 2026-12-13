"""Model access behind one interface.

``BedrockClient`` calls Amazon Bedrock Converse at temperature 0 (native tool use; prompt
caching on models that support it). ``ReplayClient`` serves recorded responses and checks
that each request the current code builds hashes to the recorded one; it is what the CI
gate uses, so CI needs no credentials. ``ScriptedClient`` replays a fixed list of replies
for unit tests and never produces a number shown as a result.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import random
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

# Amazon Bedrock on-demand prices, USD per 1M tokens, us-west-2, Standard tier.
# Source: AWS Price List API (AmazonBedrock / AmazonBedrockFoundationModels), as recorded by
# this portfolio on 2026-12-11; re-checked entries are noted in bench/results/prices.json.
PRICES_USD_PER_1M: dict[str, dict[str, float]] = {
    "us.anthropic.claude-haiku-5-5": {"input": 0.11, "output": 0.55, "cache_read": 0.011, "cache_write": 0.1375},
    "us.anthropic.claude-sonnet-5-5": {"input": 2.20, "output": 11.00, "cache_read": 0.11, "cache_write": 2.75},
    "qwen.qwen3-32b-v1:0": {"input": 0.15, "output": 0.60, "cache_read": 0.15, "cache_write": 0.15},
    "qwen.qwen3-235b-a22b-2507-v1:0": {"input": 0.22, "output": 0.88, "cache_read": 0.22, "cache_write": 0.22},
    "us.amazon.nova-lite-v1:0": {"input": 0.06, "output": 0.24, "cache_read": 0.015, "cache_write": 0.06},
}
MODEL_LABELS = {
    "us.anthropic.claude-haiku-5-5": "Claude Haiku 5.5",
    "us.anthropic.claude-sonnet-5-5": "Claude Sonnet 5.5",
    "qwen.qwen3-32b-v1:0": "Qwen3-32B (open weight)",
    "qwen.qwen3-235b-a22b-2507-v1:0": "Qwen3-235B-A22B (open weight)",
    "us.amazon.nova-lite-v1:0": "Amazon Nova Lite",
}
CACHING_MODELS_PREFIX = ("us.anthropic.", "us.amazon.nova")
# Claude 5.5 models on Bedrock reject `temperature` ("deprecated for this model"); they run with
# the provider's fixed sampling. Every other model here runs at temperature 0.
NO_TEMPERATURE_MODELS = ("us.anthropic.claude-haiku-5-5", "us.anthropic.claude-sonnet-5-5")


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0

    def cost(self, model: str) -> float:
        p = PRICES_USD_PER_1M.get(model)
        if p is None:
            return 0.0
        return (
            self.input_tokens * p["input"]
            + self.output_tokens * p["output"]
            + self.cache_read_tokens * p["cache_read"]
            + self.cache_write_tokens * p["cache_write"]
        ) / 1e6

    def add(self, other: Usage) -> None:
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.cache_read_tokens += other.cache_read_tokens
        self.cache_write_tokens += other.cache_write_tokens

    def as_dict(self) -> dict[str, int]:
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "cache_write_tokens": self.cache_write_tokens,
        }


@dataclass
class LLMResponse:
    content: list[dict[str, Any]]  # Converse content blocks
    stop_reason: str
    usage: Usage
    latency_ms: float
    model: str
    request_hash: str = ""
    simulated: bool = False

    @property
    def text(self) -> str:
        return "\n".join(b["text"] for b in self.content if "text" in b).strip()

    @property
    def tool_uses(self) -> list[dict[str, Any]]:
        return [b["toolUse"] for b in self.content if "toolUse" in b]


class LLMTransientError(Exception):
    """Throttling, timeout or another error worth retrying."""


class ReplayMismatch(Exception):
    """The current code built a request that differs from the recorded one."""


def request_hash(
    model: str,
    system: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None,
    max_tokens: int,
    temperature: float,
) -> str:
    """Hash of everything that determines the model's reply. A change to the prompt, the tool
    definitions, a tool's output or the conversation so far changes the hash."""
    payload = {
        "model": model,
        "system": system,
        "messages": messages,
        "tools": tools or [],
        "max_tokens": max_tokens,
        "temperature": temperature,
    }
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:24]


class LLMClient(ABC):
    model: str
    simulated: bool
    temperature: float = 0.0

    @abstractmethod
    def converse(
        self,
        system: str,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        max_tokens: int = 2048,
    ) -> LLMResponse: ...

    def complete(self, system: str, prompt: str, *, max_tokens: int = 2048) -> LLMResponse:
        return self.converse(system, [{"role": "user", "content": [{"text": prompt}]}], max_tokens=max_tokens)


# --------------------------------------------------------------------------- Bedrock
_GLOBAL_SLOTS = threading.BoundedSemaphore(int(os.getenv("BEDROCK_MAX_CONCURRENCY", "6")))


def clean_block(block: dict[str, Any]) -> dict[str, Any]:
    """Strip response-only keys and reasoning blocks so a block can be sent back as history."""
    if "toolUse" in block:
        tu = block["toolUse"]
        return {"toolUse": {"toolUseId": tu["toolUseId"], "name": tu["name"], "input": tu.get("input", {})}}
    if "text" in block:
        return {"text": block["text"]}
    return block


def _history_block(block: dict[str, Any]) -> bool:
    return "reasoningContent" not in block


class BedrockClient(LLMClient):
    """Amazon Bedrock Runtime Converse. Credentials and region come from the environment
    (AWS_PROFILE, AWS_REGION). At most BEDROCK_MAX_CONCURRENCY requests (default 6) are in
    flight across the process; throttling backs off exponentially with jitter."""

    simulated = False
    MAX_TRIES = 10
    RETRYABLE = {
        "ThrottlingException",
        "TooManyRequestsException",
        "ServiceUnavailableException",
        "ModelTimeoutException",
        "InternalServerException",
        "ModelNotReadyException",
        "ModelErrorException",
    }

    def __init__(
        self, model_id: str, region_name: str | None = None, temperature: float = 0.0, thinking_off: bool = False
    ) -> None:
        import boto3
        from botocore.config import Config

        self.model = model_id
        self.temperature = temperature
        self.send_temperature = model_id not in NO_TEMPERATURE_MODELS
        self.region_name = region_name or os.getenv("AWS_REGION", "us-west-2")
        self.cache_prompts = model_id.startswith(CACHING_MODELS_PREFIX)
        self.retries = 0
        # Claude Haiku 5.5 reasons by default; for short probes the reasoning can use the whole token
        # budget and leave no text, so probes turn it off. Agent runs keep the model default.
        self.thinking_off = thinking_off and model_id.startswith("us.anthropic.")
        self._client = boto3.client(
            "bedrock-runtime",
            region_name=self.region_name,
            config=Config(retries={"max_attempts": 1}, read_timeout=180, connect_timeout=15),
        )

    def _payload(
        self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None, max_tokens: int
    ) -> dict[str, Any]:
        sys_blocks: list[dict[str, Any]] = [{"text": system}]
        msgs = [
            {"role": m["role"], "content": [clean_block(b) for b in m["content"] if _history_block(b)]}
            for m in messages
        ]
        kwargs: dict[str, Any] = {
            "modelId": self.model,
            "system": sys_blocks,
            "messages": msgs,
            "inferenceConfig": {"maxTokens": max_tokens},
        }
        if self.send_temperature:
            kwargs["inferenceConfig"]["temperature"] = self.temperature
        if self.thinking_off:
            kwargs["additionalModelRequestFields"] = {"thinking": {"type": "disabled"}}
        if tools:
            tool_list = list(tools)
            if self.cache_prompts and self.model.startswith("us.anthropic."):
                tool_list = tool_list + [{"cachePoint": {"type": "default"}}]
            kwargs["toolConfig"] = {"tools": tool_list}
        if self.cache_prompts:
            sys_blocks.append({"cachePoint": {"type": "default"}})
            # A moving cache point on the newest user message: each agent step re-reads the
            # earlier conversation from the cache and pays the write price only for the new part.
            # Nova rejects cache points beside tool results, and its cache writes cost the full
            # input price, so for Nova only the system prompt is cached (measured in the pilot).
            if self.model.startswith("us.anthropic.") and len(msgs) >= 3 and msgs[-1]["role"] == "user":
                msgs[-1] = {"role": "user", "content": msgs[-1]["content"] + [{"cachePoint": {"type": "default"}}]}
        return kwargs

    def converse(
        self,
        system: str,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        max_tokens: int = 2048,
    ) -> LLMResponse:
        from botocore.exceptions import BotoCoreError, ClientError

        rhash = request_hash(self.model, system, messages, tools, max_tokens, self.temperature)
        kwargs = self._payload(system, copy.deepcopy(messages), tools, max_tokens)
        delay = 2.0
        err: Exception = LLMTransientError("no attempt")
        for attempt in range(self.MAX_TRIES):
            with _GLOBAL_SLOTS:
                t0 = time.perf_counter()
                try:
                    resp = self._client.converse(**kwargs)
                    latency = round((time.perf_counter() - t0) * 1000.0, 1)
                except ClientError as exc:
                    code = exc.response.get("Error", {}).get("Code", "")
                    retryable, err = code in self.RETRYABLE, exc
                except BotoCoreError as exc:
                    retryable, err = True, exc
                else:
                    u = resp.get("usage", {})
                    usage = Usage(
                        int(u.get("inputTokens", 0)),
                        int(u.get("outputTokens", 0)),
                        int(u.get("cacheReadInputTokens", 0)),
                        int(u.get("cacheWriteInputTokens", 0)),
                    )
                    content = [clean_block(b) for b in resp["output"]["message"]["content"] if _history_block(b)]
                    return LLMResponse(content, resp.get("stopReason", ""), usage, latency, self.model, rhash)
            if not retryable or attempt == self.MAX_TRIES - 1:
                if retryable:
                    raise LLMTransientError(str(err)) from err
                raise err
            self.retries += 1
            time.sleep(delay * (0.5 + random.random()))
            delay = min(delay * 2, 30.0)
        raise LLMTransientError("retries exhausted")


# -------------------------------------------------------------------------- replay
class ReplayClient(LLMClient):
    """Serves recorded responses in order. With ``strict`` (the default), a request whose
    hash differs from the recorded one raises ``ReplayMismatch``: the recording is stale for
    the code under test and must be re-recorded."""

    simulated = False

    def __init__(self, model: str, recorded: list[dict[str, Any]], temperature: float = 0.0, strict: bool = True):
        self.model = model
        self.temperature = temperature
        self.recorded = list(recorded)
        self.strict = strict
        self.position = 0

    def converse(
        self,
        system: str,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        max_tokens: int = 2048,
    ) -> LLMResponse:
        rhash = request_hash(self.model, system, messages, tools, max_tokens, self.temperature)
        if self.position >= len(self.recorded):
            raise ReplayMismatch(f"request {self.position} has no recorded response (hash {rhash})")
        rec = self.recorded[self.position]
        if self.strict and rec["request_hash"] != rhash:
            raise ReplayMismatch(
                f"request {self.position}: built {rhash}, recorded {rec['request_hash']}; re-record this task"
            )
        self.position += 1
        return LLMResponse(
            copy.deepcopy(rec["content"]),
            rec["stop_reason"],
            Usage(**rec["usage"]),
            rec["latency_ms"],
            self.model,
            rhash,
        )


# -------------------------------------------------------------------------- scripted
@dataclass
class ScriptedTurn:
    text: str = ""
    tools: list[tuple[str, dict[str, Any]]] = field(default_factory=list)


class ScriptedClient(LLMClient):
    """Replays ``turns`` in order, one per call. For tests only."""

    simulated = True

    def __init__(self, turns: list[ScriptedTurn], model: str = "scripted") -> None:
        self.turns = list(turns)
        self.model = model
        self.calls: list[list[dict[str, Any]]] = []

    def converse(
        self,
        system: str,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        max_tokens: int = 2048,
    ) -> LLMResponse:
        self.calls.append(copy.deepcopy(messages))
        if not self.turns:
            raise RuntimeError("ScriptedClient ran out of turns")
        turn = self.turns.pop(0)
        content: list[dict[str, Any]] = []
        if turn.text:
            content.append({"text": turn.text})
        for i, (name, args) in enumerate(turn.tools):
            content.append({"toolUse": {"toolUseId": f"t{len(self.calls)}_{i}", "name": name, "input": args}})
        rhash = request_hash(self.model, system, messages, tools, max_tokens, self.temperature)
        usage = Usage(len(json.dumps(messages)) // 4, max(1, len(json.dumps(content)) // 4))
        return LLMResponse(content, "tool_use" if turn.tools else "end_turn", usage, 1.0, self.model, rhash, True)
