"""Pluggable LLM adapters (OpenAI-compatible for DeepSeek/OpenAI/local + native Gemini REST API)."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable

from brain.config import BrainConfig


class LLMError(RuntimeError):
    """Raised when an LLM request fails (never includes secret API keys)."""


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]


@dataclass(frozen=True)
class ToolCall:
    call_id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class LLMReply:
    text: str
    tool_calls: tuple[ToolCall, ...] = field(default_factory=tuple)
    finish_reason: str = ""


class LLMClient:
    """Base interface for pluggable LLM providers."""

    def chat(
        self,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[ToolSpec],
    ) -> LLMReply:
        raise NotImplementedError


def _build_opener(proxy: str) -> urllib.request.OpenerDirector:
    if proxy:
        return urllib.request.build_opener(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    return urllib.request.build_opener()


def _safe_parse_json_args(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        raw = raw.strip()
        if not raw:
            return {}
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {"value": parsed}
        except json.JSONDecodeError:
            return {"raw": raw}
    return {}


class OpenAICompatibleAdapter(LLMClient):
    """Calls /chat/completions (works with DeepSeek, OpenAI, Gemini OpenAI-compat, Ollama, vLLM)."""

    def __init__(self, config: BrainConfig):
        self.config = config
        self._opener = _build_opener(config.proxy)

    def build_payload(
        self,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[ToolSpec],
    ) -> dict[str, Any]:
        api_messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        for msg in messages:
            role = msg["role"]
            if role == "user":
                api_messages.append({"role": "user", "content": msg.get("content", "")})
            elif role == "assistant":
                entry: dict[str, Any] = {"role": "assistant", "content": msg.get("content") or ""}
                tcalls = msg.get("tool_calls") or []
                if tcalls:
                    entry["tool_calls"] = [
                        {
                            "id": tc.call_id,
                            "type": "function",
                            "function": {
                                "name": tc.name,
                                "arguments": json.dumps(tc.arguments, ensure_ascii=False),
                            },
                        }
                        for tc in tcalls
                    ]
                api_messages.append(entry)
            elif role == "tool":
                api_messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": msg["tool_call_id"],
                        "content": msg.get("content", "{}"),
                    }
                )

        payload: dict[str, Any] = {
            "model": self.config.model,
            "messages": api_messages,
            "temperature": self.config.temperature,
            "max_tokens": self.config.max_tokens,
        }
        if tools:
            payload["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t.name,
                        "description": t.description,
                        "parameters": t.parameters,
                    },
                }
                for t in tools
            ]
            payload["tool_choice"] = "auto"
        return payload

    @staticmethod
    def parse_response(data: dict[str, Any]) -> LLMReply:
        choices = data.get("choices") or []
        if not choices:
            raise LLMError("OpenAI-compatible response contained no choices.")
        choice = choices[0]
        message = choice.get("message") or {}
        text = str(message.get("content") or "").strip()
        parsed_calls: list[ToolCall] = []
        for idx, tc in enumerate(message.get("tool_calls") or []):
            fn = tc.get("function") or {}
            name = str(fn.get("name") or "").strip()
            if not name:
                continue
            call_id = str(tc.get("id") or f"call_{idx + 1}")
            args = _safe_parse_json_args(fn.get("arguments"))
            parsed_calls.append(ToolCall(call_id=call_id, name=name, arguments=args))
        return LLMReply(
            text=text,
            tool_calls=tuple(parsed_calls),
            finish_reason=str(choice.get("finish_reason") or ""),
        )

    def chat(
        self,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[ToolSpec],
    ) -> LLMReply:
        if not self.config.api_key and "127.0.0.1" not in self.config.base_url and "localhost" not in self.config.base_url:
            raise LLMError("LLM_API_KEY is missing. Set LLM_API_KEY or DEEPSEEK_API_KEY in data/local/brain.env.")

        url = f"{self.config.base_url}/chat/completions"
        payload = self.build_payload(system_prompt, messages, tools)
        headers = {"Content-Type": "application/json; charset=utf-8"}
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"

        req = urllib.request.Request(
            url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with self._opener.open(req, timeout=self.config.timeout_sec) as resp:
                body = resp.read().decode("utf-8")
                return self.parse_response(json.loads(body))
        except urllib.error.HTTPError as exc:
            raise LLMError(f"OpenAI-compatible HTTP {exc.code}") from exc
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            raise LLMError(f"OpenAI-compatible request failed: {exc}") from exc


class GeminiNativeAdapter(LLMClient):
    """Calls Google AI Studio native Gemini REST API (v1beta/models/{model}:generateContent)."""

    def __init__(self, config: BrainConfig):
        self.config = config
        self._opener = _build_opener(config.proxy)

    def build_payload(
        self,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[ToolSpec],
    ) -> dict[str, Any]:
        contents: list[dict[str, Any]] = []
        pending_fn_responses: list[dict[str, Any]] = []

        def flush_tool_responses() -> None:
            nonlocal pending_fn_responses
            if pending_fn_responses:
                contents.append({"role": "user", "parts": pending_fn_responses})
                pending_fn_responses = []

        for msg in messages:
            role = msg["role"]
            if role == "tool":
                raw_content = msg.get("content", "{}")
                try:
                    parsed = json.loads(raw_content) if isinstance(raw_content, str) else raw_content
                    response_obj = parsed if isinstance(parsed, dict) else {"result": parsed}
                except json.JSONDecodeError:
                    response_obj = {"result": str(raw_content)}
                pending_fn_responses.append(
                    {
                        "functionResponse": {
                            "name": msg.get("name", "tool"),
                            "response": response_obj,
                        }
                    }
                )
                continue

            flush_tool_responses()
            if role == "user":
                contents.append({"role": "user", "parts": [{"text": str(msg.get("content", ""))}]})
            elif role == "assistant":
                parts: list[dict[str, Any]] = []
                text = str(msg.get("content") or "").strip()
                if text:
                    parts.append({"text": text})
                for tc in msg.get("tool_calls") or []:
                    parts.append({"functionCall": {"name": tc.name, "args": tc.arguments}})
                if parts:
                    contents.append({"role": "model", "parts": parts})

        flush_tool_responses()

        payload: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": contents,
            "generationConfig": {
                "temperature": self.config.temperature,
                "maxOutputTokens": self.config.max_tokens,
            },
        }
        if tools:
            payload["tools"] = [
                {
                    "functionDeclarations": [
                        {
                            "name": t.name,
                            "description": t.description,
                            "parameters": t.parameters,
                        }
                        for t in tools
                    ]
                }
            ]
        return payload

    @staticmethod
    def parse_response(data: dict[str, Any]) -> LLMReply:
        candidates = data.get("candidates") or []
        if not candidates:
            raise LLMError("Gemini response contained no candidates.")
        cand = candidates[0]
        parts = (cand.get("content") or {}).get("parts") or []
        texts: list[str] = []
        calls: list[ToolCall] = []
        for idx, part in enumerate(parts):
            if "text" in part and part["text"]:
                texts.append(str(part["text"]))
            if "functionCall" in part:
                fc = part["functionCall"] or {}
                name = str(fc.get("name") or "").strip()
                if name:
                    calls.append(
                        ToolCall(
                            call_id=f"gemini_call_{idx + 1}",
                            name=name,
                            arguments=_safe_parse_json_args(fc.get("args")),
                        )
                    )
        return LLMReply(
            text="\n".join(texts).strip(),
            tool_calls=tuple(calls),
            finish_reason=str(cand.get("finishReason") or ""),
        )

    def chat(
        self,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[ToolSpec],
    ) -> LLMReply:
        if not self.config.api_key:
            raise LLMError("GEMINI_API_KEY / LLM_API_KEY is missing. Get one at https://aistudio.google.com/apikey.")

        url = f"{self.config.base_url}/models/{self.config.model}:generateContent"
        payload = self.build_payload(system_prompt, messages, tools)
        headers = {
            "Content-Type": "application/json; charset=utf-8",
            "x-goog-api-key": self.config.api_key,
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with self._opener.open(req, timeout=self.config.timeout_sec) as resp:
                body = resp.read().decode("utf-8")
                return self.parse_response(json.loads(body))
        except urllib.error.HTTPError as exc:
            raise LLMError(f"Gemini API HTTP {exc.code}") from exc
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            raise LLMError(f"Gemini API request failed: {exc}") from exc


class MockLLMAdapter(LLMClient):
    """Deterministic adapter for offline unit tests."""

    def __init__(self, handler: Callable[[str, list[dict[str, Any]], list[ToolSpec]], LLMReply]):
        self._handler = handler
        self.calls: list[dict[str, Any]] = []

    def chat(
        self,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[ToolSpec],
    ) -> LLMReply:
        self.calls.append({"system_prompt": system_prompt, "messages": list(messages), "tools": [t.name for t in tools]})
        return self._handler(system_prompt, messages, tools)


def create_llm_client(config: BrainConfig) -> LLMClient:
    if config.provider == "gemini":
        return GeminiNativeAdapter(config)
    if config.provider == "openai_compatible":
        return OpenAICompatibleAdapter(config)
    raise ValueError(f"Unsupported LLM_PROVIDER: {config.provider}")
