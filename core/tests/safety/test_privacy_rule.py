"""Privacy rule: private tool output must not reach Google's free tier (or any AI, for the screen) unasked."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from jarvis.safety.path_guard import PathGuard
from jarvis.safety.policy import PolicyEngine, RequestContext, ToolMeta
from jarvis.safety.tiers import Decision, RiskTier
from jarvis.tools.clipboard import register_clipboard_tools
from jarvis.tools.files import register_file_tools
from jarvis.tools.files_more import register_more_file_tools
from jarvis.tools.registry import ToolRegistry, ToolResult, ToolSpec
from jarvis.tools.shell import register_shell_tool

READ = ToolMeta("read_file", RiskTier.READ_ONLY, private_data="file_content")
SCREEN = ToolMeta("take_screenshot", RiskTier.READ_ONLY, private_data="screen")
SHELL = ToolMeta("run_command", RiskTier.CONSEQUENTIAL, private_data="command_output")


@pytest.fixture
def engine(tmp_path: Path) -> PolicyEngine:
    return PolicyEngine(PathGuard([tmp_path]))


@pytest.fixture
def allowed_file(tmp_path: Path) -> Path:
    path = tmp_path / "notes.txt"
    path.write_text("office plan", encoding="utf-8")
    return path


def test_free_key_asks_before_file_content_goes_to_ai(engine: PolicyEngine, allowed_file: Path) -> None:
    gate = engine.evaluate(READ, {"path": str(allowed_file)}, RequestContext(ai_sharing="free"))
    assert gate.decision is Decision.ASK and gate.tier is RiskTier.CONSEQUENTIAL
    assert "sends this file content to Google's free Gemini tier, where people may review it" in gate.reasons
    assert gate.allow_always_option


@pytest.mark.parametrize("mode", ["paid", "none"])
def test_no_card_for_paid_or_local(engine: PolicyEngine, allowed_file: Path, mode: Any) -> None:
    gate = engine.evaluate(READ, {"path": str(allowed_file)}, RequestContext(ai_sharing=mode))
    assert gate.decision is Decision.ALLOW and gate.tier is RiskTier.READ_ONLY


@pytest.mark.parametrize(("mode", "expected"), [("free", Decision.ASK), ("paid", Decision.ASK),
                                                ("none", Decision.ALLOW)])
def test_screen_asks_whenever_ai_sees_it(engine: PolicyEngine, mode: Any, expected: Decision) -> None:
    gate = engine.evaluate(SCREEN, {}, RequestContext(ai_sharing=mode))
    assert gate.decision is expected
    assert ("shares your screen with the AI" in gate.reasons) is (expected is Decision.ASK)


@pytest.mark.parametrize(("mode", "expected"), [("free", Decision.ASK), ("paid", Decision.ALLOW)])
def test_read_only_command_output_follows_key_type(engine: PolicyEngine, mode: Any,
                                                    expected: Decision) -> None:
    gate = engine.evaluate(SHELL, {"command": "type notes.txt"}, RequestContext(ai_sharing=mode))
    assert gate.decision is expected


def test_privacy_never_lowers_a_block(engine: PolicyEngine) -> None:
    gate = engine.evaluate(READ, {"path": str(Path.home() / ".ssh" / "id_rsa")}, RequestContext())
    assert gate.decision is Decision.BLOCK and gate.tier is RiskTier.FORBIDDEN


def test_default_context_fails_closed(engine: PolicyEngine, allowed_file: Path) -> None:
    assert engine.evaluate(READ, {"path": str(allowed_file)}, RequestContext()).decision is Decision.ASK


def test_tools_are_tagged() -> None:
    reg = ToolRegistry()
    register_more_file_tools(reg)
    register_clipboard_tools(reg)
    register_shell_tool(reg)
    register_file_tools(reg)
    tagged = {name: spec.meta.private_data for name in ("read_file", "read_clipboard", "run_command",
                                                         "list_dir") if (spec := reg.get(name))}
    assert tagged == {"read_file": "file_content", "read_clipboard": "clipboard",
                      "run_command": "command_output", "list_dir": None}


class _NoInput(BaseModel):
    pass


async def _noop(_: Any) -> ToolResult:
    return ToolResult("ok")


def test_register_rejects_unknown_private_kind() -> None:
    with pytest.raises(ValueError):
        ToolRegistry().register(ToolSpec("x", "d", _NoInput, _noop, RiskTier.READ_ONLY, private_data="dna"))
