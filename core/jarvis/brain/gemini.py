"""Gemini adapter: the only module that talks to Google (google-genai SDK, manual function calling).

The agent loop sees only the provider-neutral types in `jarvis.brain.types`. Model turns are kept exactly as
Gemini returned them (`ModelReply.message`), so thought signatures go back unchanged on the next request.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any

import httpcore
import httpx
from google import genai
from google.genai import errors, types

from jarvis.brain.schema import clean_schema
from jarvis.brain.types import (
    LOCAL_ID_PREFIX,
    AuthError,
    BlockedError,
    BrainError,
    ModelError,
    ModelReply,
    RateLimitedError,
    SearchAnswer,
    ToolCall,
    ToolResultItem,
    TransientError,
    Usage,
)
from jarvis.logging_setup import get_logger
from jarvis.safety.redact import redact_text
from jarvis.storage.settings import KeyType

log = get_logger(__name__)

_BLOCKED_FINISHES = frozenset({
    "SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION",
    "IMAGE_SAFETY", "IMAGE_PROHIBITED_CONTENT", "IMAGE_RECITATION", "MODEL_ARMOR",
})
_RETRY_DELAY = re.compile(r"^\s*(\d+(?:\.\d+)?)s\s*$")


def _transport_errors() -> tuple[type[BaseException], ...]:
    found: list[type[BaseException]] = [TimeoutError, ConnectionError, httpx.TransportError,
                                        httpcore.NetworkError, httpcore.TimeoutException,
                                        httpcore.ProtocolError, httpcore.ProxyError]
    try:  # the SDK can also run on httpx2 when it is installed
        import httpx2

        found.append(httpx2.TransportError)
    except ImportError:
        pass
    return tuple(found)


_TRANSPORT_ERRORS = _transport_errors()


# -- tools ------------------------------------------------------------------------------------------


def function_declarations(tools: list[dict[str, Any]]) -> list[types.FunctionDeclaration]:
    declarations = []
    for tool in tools:
        schema = clean_schema(tool["input_schema"])
        declarations.append(types.FunctionDeclaration(
            name=tool["name"], description=tool["description"],
            parameters_json_schema=schema if schema.get("properties") else None))
    return declarations


# -- responses --------------------------------------------------------------------------------------


def _name(value: Any) -> str:
    """Enum member or plain string -> its name ("STOP")."""
    return str(getattr(value, "name", value) or "")


def parse_response(response: types.GenerateContentResponse) -> ModelReply:
    candidates = response.candidates or []
    if not candidates:
        feedback = response.prompt_feedback
        if feedback is not None and feedback.block_reason:
            raise BlockedError(f"Gemini blocked the request ({_name(feedback.block_reason)}).")
        raise ModelError("Gemini returned no answer.")

    candidate = candidates[0]
    content = candidate.content
    parts = (content.parts if content is not None else None) or []
    finish = _name(candidate.finish_reason)

    text = "".join(part.text for part in parts if part.text and not part.thought)
    calls = [part.function_call for part in parts if part.function_call is not None]
    tool_calls = [ToolCall(call.id or f"{LOCAL_ID_PREFIX}{index}", call.name or "", dict(call.args or {}))
                  for index, call in enumerate(calls)]
    if finish in _BLOCKED_FINISHES and not text and not tool_calls:
        raise BlockedError(f"Gemini stopped the answer ({finish}).")

    meta = response.usage_metadata
    usage = Usage(
        input_tokens=(meta.prompt_token_count or 0) if meta else 0,
        cached_tokens=(meta.cached_content_token_count or 0) if meta else 0,
        output_tokens=((meta.candidates_token_count or 0) + (meta.thoughts_token_count or 0)) if meta else 0,
    )
    if tool_calls:
        reason = "tool_calls"
    elif finish == "MAX_TOKENS":
        reason = "max_tokens"
    elif finish == "MALFORMED_FUNCTION_CALL":
        reason = "malformed_function_call"
    else:
        reason = "stop"
    return ModelReply(text=text, tool_calls=tool_calls, usage=usage, message=content, finish_reason=reason)


# -- errors -----------------------------------------------------------------------------------------


def _details(exc: errors.APIError) -> list[dict[str, Any]]:
    body = exc.details
    if isinstance(body, dict):
        inner = body.get("error", body)
        found = inner.get("details") if isinstance(inner, dict) else None
        if isinstance(found, list):
            return [item for item in found if isinstance(item, dict)]
    return []


def _rate_limit(exc: errors.APIError, message: str) -> RateLimitedError:
    retry_after: float | None = None
    daily = False
    for detail in _details(exc):
        kind = str(detail.get("@type", ""))
        if kind.endswith("google.rpc.RetryInfo"):
            match = _RETRY_DELAY.match(str(detail.get("retryDelay", "")))
            if match:
                retry_after = float(match.group(1))
        elif kind.endswith("google.rpc.QuotaFailure"):
            for violation in detail.get("violations") or []:
                if isinstance(violation, dict) and "PerDay" in str(violation.get("quotaId", "")):
                    daily = True
    return RateLimitedError(message, retry_after_s=retry_after, daily=daily)


def map_error(exc: BaseException) -> BrainError:
    """Sort any failure from a Gemini request into the brain's error kinds. Messages are redacted."""
    if isinstance(exc, BrainError):
        return exc
    if isinstance(exc, errors.APIError):
        message = redact_text(exc.message or exc.status or f"HTTP {exc.code}")
        code = exc.code or 0
        if code in (401, 403) or (code == 400 and "api key" in message.lower()):
            return AuthError(message)
        if code == 429:
            return _rate_limit(exc, message)
        if code == 408 or code >= 500:
            return TransientError(message)
        return ModelError(message)
    if isinstance(exc, _TRANSPORT_ERRORS):
        return TransientError(redact_text(f"{type(exc).__name__}: {exc}"))
    return ModelError(redact_text(f"{type(exc).__name__}: {exc}"))


# -- the chat model ---------------------------------------------------------------------------------


def _make_client(api_key: str, timeout_s: float) -> genai.Client:
    """A client with our timeout and no SDK retries (callers retry transient errors once themselves)."""
    return genai.Client(api_key=api_key,
                        http_options=types.HttpOptions(timeout=int(timeout_s * 1000),
                                                       retry_options=types.HttpRetryOptions(attempts=1)))


async def _close(client: Any) -> None:
    aclose = getattr(getattr(client, "aio", None), "aclose", None)
    if aclose is not None:
        await aclose()


class GeminiChatModel:
    def __init__(self, api_key: str, *, store: bool | None, timeout_s: float = 60.0, client: Any = None,
                 retry_delay_s: float = 1.5) -> None:
        # False on paid keys (Google logs paid requests unless told not to); None means the field is not sent.
        self._store = store
        self._retry_delay_s = retry_delay_s
        self._client = client if client is not None else _make_client(api_key, timeout_s)

    def _config(self, system: str, tools: list[dict[str, Any]], thinking: str | None,
                max_output_tokens: int) -> types.GenerateContentConfig:
        return types.GenerateContentConfig(
            system_instruction=system,
            tools=[types.Tool(function_declarations=function_declarations(tools))] if tools else None,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            max_output_tokens=max_output_tokens,
            thinking_config=(types.ThinkingConfig(thinking_level=types.ThinkingLevel(thinking.upper()))
                             if thinking else None),
            store=self._store,
        )

    async def complete(self, *, model: str, system: str, history: list[Any], tools: list[dict[str, Any]],
                       thinking: str | None, max_output_tokens: int) -> ModelReply:
        config = self._config(system, tools, thinking, max_output_tokens)
        retried_transient = retried_malformed = False
        while True:
            try:
                response = await self._client.aio.models.generate_content(
                    model=model, contents=history, config=config)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - every failure is sorted by map_error
                error = map_error(exc)
                if isinstance(error, TransientError) and not retried_transient:
                    retried_transient = True
                    log.warning("brain.gemini_retry", model=model, reason=str(error))
                    await asyncio.sleep(self._retry_delay_s)
                    continue
                raise error from exc
            reply = parse_response(response)
            if reply.finish_reason == "malformed_function_call" and not retried_malformed:
                retried_malformed = True
                log.warning("brain.gemini_malformed_call", model=model)
                continue
            return reply

    def user_message(self, text: str) -> types.Content:
        return types.Content(role="user", parts=[types.Part.from_text(text=text)])

    def assistant_message(self, text: str) -> types.Content:
        return types.Content(role="model", parts=[types.Part.from_text(text=text)])

    def tool_results_message(self, results: list[ToolResultItem]) -> types.Content:
        """All of one step's results in a single content, as Gemini requires after parallel calls."""
        parts = [
            types.Part.from_function_response(
                name=item.call.name,
                response={"error": item.output} if item.is_error else {"output": item.output},
                id=None if item.call.id.startswith(LOCAL_ID_PREFIX) else item.call.id)
            for item in results
        ]
        return types.Content(role="tool", parts=parts)

    async def aclose(self) -> None:
        await _close(self._client)


def make_gemini_model(api_key: str, key_type: KeyType, timeout_s: float) -> GeminiChatModel:
    return GeminiChatModel(api_key, store=False if key_type == "paid" else None, timeout_s=timeout_s)


# -- web search (Google Search grounding) -----------------------------------------------------------

_SEARCH_SYSTEM = (
    "Answer the question with Google Search. Reply in plain sentences without Markdown, in at most about "
    "150 words. Give the facts you found and their dates when they matter. If the results don't answer "
    "the question, say so."
)


def parse_search_response(response: types.GenerateContentResponse) -> SearchAnswer:
    reply = parse_response(response)  # same block and empty-answer handling as chat replies
    if not reply.text.strip():
        raise ModelError("Gemini returned an empty search answer.")
    candidates = response.candidates or []
    meta = candidates[0].grounding_metadata if candidates else None
    sources: list[tuple[str, str]] = []
    seen: set[str] = set()
    for chunk in (meta.grounding_chunks if meta else None) or []:
        web = chunk.web
        if web is None or not web.uri or web.uri in seen:
            continue
        seen.add(web.uri)
        sources.append((web.title or web.domain or web.uri, web.uri))
    listed = {query.strip() for query in (meta.web_search_queries if meta else None) or [] if query.strip()}
    # Google bills every unique non-empty query it runs, and can run more than it lists: count at least one.
    return SearchAnswer(text=reply.text, sources=sources, queries=max(1, len(listed)), usage=reply.usage)


class GeminiSearcher:
    """One grounded request with the Google Search tool only. Used with paid keys (store is off)."""

    def __init__(self, api_key: str = "", *, timeout_s: float = 60.0, client: Any = None,
                 thinking: str | None = "low", max_output_tokens: int = 2048,
                 retry_delay_s: float = 1.5) -> None:
        self._client = client if client is not None else _make_client(api_key, timeout_s)
        self._config = types.GenerateContentConfig(
            system_instruction=_SEARCH_SYSTEM,
            tools=[types.Tool(google_search=types.GoogleSearch())],
            max_output_tokens=max_output_tokens,
            thinking_config=(types.ThinkingConfig(thinking_level=types.ThinkingLevel(thinking.upper()))
                             if thinking else None),
            store=False,
        )
        self._retry_delay_s = retry_delay_s

    async def search(self, *, model: str, query: str) -> SearchAnswer:
        retried = False
        while True:
            try:
                response = await self._client.aio.models.generate_content(
                    model=model, contents=query, config=self._config)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001 - every failure is sorted by map_error
                error = map_error(exc)
                if isinstance(error, TransientError) and not retried:
                    retried = True
                    log.warning("brain.gemini_search_retry", model=model, reason=str(error))
                    await asyncio.sleep(self._retry_delay_s)
                    continue
                raise error from exc
            return parse_search_response(response)

    async def aclose(self) -> None:
        await _close(self._client)


def make_gemini_searcher(api_key: str, timeout_s: float) -> GeminiSearcher:
    return GeminiSearcher(api_key, timeout_s=timeout_s)
