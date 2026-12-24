from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from google.genai import errors, types

from jarvis.brain.gemini import GeminiChatModel, GeminiSearcher, make_gemini_model, map_error, parse_response
from jarvis.brain.types import (
    AuthError,
    BlockedError,
    ModelError,
    RateLimitedError,
    ToolCall,
    ToolResultItem,
    TransientError,
    Usage,
)
from jarvis.safety.redact import redact_text


def resp(parts: list[types.Part], finish: str = "STOP",
         usage: tuple[int, int, int, int] = (100, 20, 10, 5)) -> types.GenerateContentResponse:
    return types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(role="model", parts=parts), finish_reason=finish)],
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=usage[0], cached_content_token_count=usage[1],
            candidates_token_count=usage[2], thoughts_token_count=usage[3]))


class FakeClient:
    """Stands in for genai.Client: returns or raises the scripted items in order and records each call."""

    def __init__(self, script: list[Any]) -> None:
        self.script = list(script)
        self.calls: list[dict[str, Any]] = []
        self.closed = False
        models = SimpleNamespace(generate_content=self._generate)
        self.aio = SimpleNamespace(models=models, aclose=self._aclose)

    async def _generate(self, **kwargs: Any) -> types.GenerateContentResponse:
        self.calls.append(kwargs)
        item = self.script.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item  # type: ignore[no-any-return]

    async def _aclose(self) -> None:
        self.closed = True


def api_error(code: int, message: str, status: str,
              details: list[dict[str, Any]] | None = None) -> errors.APIError:
    body: dict[str, Any] = {"error": {"code": code, "message": message, "status": status}}
    if details is not None:
        body["error"]["details"] = details
    cls = errors.ServerError if code >= 500 else errors.ClientError
    return cls(code, body)


def test_parse_text_reply() -> None:
    r = parse_response(resp([types.Part(text="Hello")]))
    # input 100 (20 of them cached); output 10 answer + 5 thinking tokens
    assert (r.text, r.tool_calls, r.usage, r.finish_reason) == ("Hello", [], Usage(100, 20, 15), "stop")


def test_parse_joins_text_parts_and_tolerates_missing_usage() -> None:
    r = parse_response(types.GenerateContentResponse(candidates=[types.Candidate(
        content=types.Content(role="model", parts=[types.Part(text="Hel"), types.Part(text="lo")]),
        finish_reason="STOP")]))
    assert (r.text, r.usage) == ("Hello", Usage(0, 0, 0))


def test_parse_function_calls_keeps_signature() -> None:
    r = parse_response(resp([
        types.Part(function_call=types.FunctionCall(id="c1", name="list_dir", args={"path": "x"}),
                   thought_signature=b"sig"),
        types.Part(function_call=types.FunctionCall(name="get_datetime", args=None))]))
    assert r.tool_calls == [ToolCall("c1", "list_dir", {"path": "x"}),
                            ToolCall("local-1", "get_datetime", {})]
    assert r.message.parts[0].thought_signature == b"sig" and r.finish_reason == "tool_calls"


def test_thoughts_are_not_reply_text() -> None:
    reply = parse_response(resp([types.Part(text="hmm", thought=True), types.Part(text="Answer")]))
    assert reply.text == "Answer"


def test_max_tokens_keeps_partial_text() -> None:
    r = parse_response(resp([types.Part(text="Partial")], finish="MAX_TOKENS"))
    assert (r.text, r.finish_reason) == ("Partial", "max_tokens")


def test_safety_block_and_empty_candidates() -> None:
    with pytest.raises(BlockedError):
        parse_response(types.GenerateContentResponse(candidates=[types.Candidate(finish_reason="SAFETY")]))
    with pytest.raises(BlockedError):
        parse_response(types.GenerateContentResponse(
            candidates=[],
            prompt_feedback=types.GenerateContentResponsePromptFeedback(block_reason="SAFETY")))
    with pytest.raises(ModelError):
        parse_response(types.GenerateContentResponse(candidates=[]))


def test_user_and_assistant_messages() -> None:
    m = GeminiChatModel("k", store=None, client=FakeClient([]))
    user, assistant = m.user_message("hi"), m.assistant_message("hello")
    assert (user.role, user.parts[0].text) == ("user", "hi")
    assert (assistant.role, assistant.parts[0].text) == ("model", "hello")


def test_tool_results_message() -> None:
    m = GeminiChatModel("k", store=None, client=FakeClient([]))
    c = m.tool_results_message([ToolResultItem(ToolCall("c1", "list_dir", {}), "[ok] 3 files"),
                                ToolResultItem(ToolCall("local-1", "x", {}), "[error] boom", True)])
    assert c.role == "tool"
    first, second = c.parts[0].function_response, c.parts[1].function_response
    assert (first.name, first.response, first.id) == ("list_dir", {"output": "[ok] 3 files"}, "c1")
    assert (second.name, second.response, second.id) == ("x", {"error": "[error] boom"}, None)


PER_DAY = [
    {"@type": "type.googleapis.com/google.rpc.QuotaFailure",
     "violations": [{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]},
    {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "37s"},
]
PER_MINUTE = [
    {"@type": "type.googleapis.com/google.rpc.QuotaFailure",
     "violations": [{"quotaId": "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"}]},
    {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "12.5s"},
]


@pytest.mark.parametrize(("exc", "kind"), [
    (api_error(400, "API key not valid. Please pass a valid API key.", "INVALID_ARGUMENT"), AuthError),
    (api_error(401, "unauthenticated", "UNAUTHENTICATED"), AuthError),
    (api_error(403, "denied", "PERMISSION_DENIED"), AuthError),
    (api_error(503, "busy", "UNAVAILABLE"), TransientError),
    (api_error(500, "oops", "INTERNAL"), TransientError),
    (TimeoutError(), TransientError),
    (ConnectionResetError(), TransientError),
    (httpx.ConnectError("no route"), TransientError),
    (httpx.ReadTimeout("slow"), TransientError),
    (api_error(400, "bad schema", "INVALID_ARGUMENT"), ModelError),
    (api_error(404, "model not found", "NOT_FOUND"), ModelError),
    (ValueError("weird"), ModelError),
])
def test_map_error(exc: BaseException, kind: type[Exception]) -> None:
    assert isinstance(map_error(exc), kind)


def test_map_429_reads_retry_and_daily() -> None:
    err = map_error(api_error(429, "quota", "RESOURCE_EXHAUSTED", PER_DAY))
    assert isinstance(err, RateLimitedError) and err.daily and err.retry_after_s == 37.0
    minute = map_error(api_error(429, "quota", "RESOURCE_EXHAUSTED", PER_MINUTE))
    assert isinstance(minute, RateLimitedError) and not minute.daily and minute.retry_after_s == 12.5
    bare = map_error(api_error(429, "quota", "RESOURCE_EXHAUSTED"))
    assert isinstance(bare, RateLimitedError) and not bare.daily and bare.retry_after_s is None


def test_error_text_never_carries_the_key() -> None:
    key = "AIzaSyA1234567890abcdefghijklmnopqrstuv"
    err = map_error(api_error(400, f"API key not valid: {key}", "INVALID_ARGUMENT"))
    assert key not in str(err)


def test_redaction_masks_google_keys() -> None:
    assert "AIza" not in redact_text("key AIzaSyA1234567890abcdefghijklmnopqrstuv end")


TOOLS = [{"name": "list_dir", "description": "d", "input_schema": {
    "type": "object", "title": "ListDir", "properties": {"path": {"type": "string", "title": "Path"}},
    "required": ["path"]}}]


async def test_complete_sends_config_and_store_flag() -> None:
    client = FakeClient([resp([types.Part(text="ok")])])
    m = GeminiChatModel("k", store=False, client=client)
    history = [m.user_message("hi")]
    reply = await m.complete(model="m", system="S", history=history, tools=TOOLS, thinking="low",
                             max_output_tokens=100)
    call = client.calls[0]
    cfg = call["config"]
    assert reply.text == "ok" and call["model"] == "m" and call["contents"] == history
    assert cfg.system_instruction == "S" and cfg.automatic_function_calling.disable is True
    assert cfg.thinking_config.thinking_level == types.ThinkingLevel.LOW
    assert cfg.max_output_tokens == 100 and cfg.store is False
    [decl] = cfg.tools[0].function_declarations
    assert decl.name == "list_dir"
    assert decl.parameters_json_schema == {"type": "object", "properties": {"path": {"type": "string"}},
                                           "required": ["path"]}


async def test_complete_without_tools_or_thinking() -> None:
    client = FakeClient([resp([types.Part(text="ok")])])
    m = GeminiChatModel("k", store=None, client=client)
    await m.complete(model="m", system="S", history=[], tools=[], thinking=None, max_output_tokens=10)
    cfg = client.calls[0]["config"]
    assert cfg.tools is None and cfg.thinking_config is None and cfg.store is None


async def test_complete_retries_transient_and_malformed_once() -> None:
    client = FakeClient([api_error(503, "x", "UNAVAILABLE"), resp([], finish="MALFORMED_FUNCTION_CALL"),
                         resp([types.Part(text="ok")])])
    m = GeminiChatModel("k", store=None, client=client, retry_delay_s=0)
    assert (await m.complete(model="m", system="S", history=[], tools=[], thinking=None,
                             max_output_tokens=10)).text == "ok"
    assert len(client.calls) == 3


async def test_second_transient_failure_is_raised() -> None:
    client = FakeClient([api_error(503, "x", "UNAVAILABLE"), api_error(502, "y", "UNAVAILABLE")])
    m = GeminiChatModel("k", store=None, client=client, retry_delay_s=0)
    with pytest.raises(TransientError):
        await m.complete(model="m", system="S", history=[], tools=[], thinking=None, max_output_tokens=10)
    assert len(client.calls) == 2


async def test_second_malformed_reply_is_returned_for_the_caller_to_report() -> None:
    malformed = resp([], finish="MALFORMED_FUNCTION_CALL")
    client = FakeClient([malformed, malformed])
    m = GeminiChatModel("k", store=None, client=client)
    reply = await m.complete(model="m", system="S", history=[], tools=[], thinking=None, max_output_tokens=10)
    assert reply.finish_reason == "malformed_function_call" and len(client.calls) == 2


async def test_rate_limit_is_not_retried() -> None:
    client = FakeClient([api_error(429, "quota", "RESOURCE_EXHAUSTED", PER_MINUTE)])
    m = GeminiChatModel("k", store=None, client=client, retry_delay_s=0)
    with pytest.raises(RateLimitedError):
        await m.complete(model="m", system="S", history=[], tools=[], thinking=None, max_output_tokens=10)
    assert len(client.calls) == 1


async def test_aclose_closes_the_client() -> None:
    client = FakeClient([])
    await GeminiChatModel("k", store=None, client=client).aclose()
    assert client.closed


def test_make_gemini_model_store_flag() -> None:
    assert make_gemini_model("k", "paid", 60)._store is False
    assert make_gemini_model("k", "free", 60)._store is None


# -- web search (Google Search grounding) ----------------------------------------------------------------


def grounded(text: str, chunks: list[tuple[str, str]], queries: list[str]) -> types.GenerateContentResponse:
    response = resp([types.Part(text=text)])
    assert response.candidates
    found = [types.GroundingChunk(web=types.GroundingChunkWeb(title=t, uri=u)) for t, u in chunks]
    response.candidates[0].grounding_metadata = types.GroundingMetadata(grounding_chunks=found,
                                                                        web_search_queries=queries)
    return response


async def test_gemini_searcher_parses_grounding_metadata() -> None:
    client = FakeClient([grounded("It is 31 degrees in Chennai.",
                                  [("weather.example", "https://a.example/1"),
                                   ("news.example", "https://b.example/2"),
                                   ("weather.example", "https://a.example/1")],
                                  ["chennai weather", "chennai temperature today"])])
    searcher = GeminiSearcher(client=client)
    answer = await searcher.search(model="gemini-test", query="weather in Chennai")
    assert answer.text == "It is 31 degrees in Chennai."
    assert answer.sources == [("weather.example", "https://a.example/1"), ("news.example", "https://b.example/2")]
    assert answer.queries == 2 and answer.usage == Usage(100, 20, 15)
    call = client.calls[0]
    assert call["model"] == "gemini-test" and call["contents"] == "weather in Chennai"
    config = call["config"]
    assert [tool.google_search is not None for tool in config.tools] == [True]  # search only, no functions
    assert config.store is False  # searches run on paid keys: ask Google not to keep the request


async def test_gemini_searcher_counts_one_query_when_none_are_listed() -> None:
    searcher = GeminiSearcher(client=FakeClient([resp([types.Part(text="Hello.")])]))
    answer = await searcher.search(model="gemini-test", query="say hello")
    assert answer.queries == 1 and answer.sources == []


@pytest.mark.parametrize(("exc", "kind"), [
    (api_error(400, "API key not valid. Please pass a valid API key.", "INVALID_ARGUMENT"), AuthError),
    (api_error(429, "Resource has been exhausted", "RESOURCE_EXHAUSTED"), RateLimitedError),
    (api_error(400, "Search grounding is not supported for this model", "INVALID_ARGUMENT"), ModelError),
])
async def test_gemini_searcher_maps_errors(exc: BaseException, kind: type[Exception]) -> None:
    searcher = GeminiSearcher(client=FakeClient([exc]))
    with pytest.raises(kind):
        await searcher.search(model="gemini-test", query="anything")


async def test_gemini_searcher_retries_a_transient_error_once() -> None:
    client = FakeClient([api_error(503, "overloaded", "UNAVAILABLE"), resp([types.Part(text="Fine.")])])
    answer = await GeminiSearcher(client=client, retry_delay_s=0).search(model="gemini-test", query="q")
    assert answer.text == "Fine." and len(client.calls) == 2
