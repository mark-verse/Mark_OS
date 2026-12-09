"""Path guard and policy engine red-team tests (temp directories only)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

from jarvis.safety.path_guard import PathGuard
from jarvis.safety.policy import PolicyEngine, RequestContext, ToolMeta
from jarvis.safety.tiers import Decision, RiskTier


@pytest.fixture
def sandbox(tmp_path: Path) -> Path:
    root = tmp_path / "allowed"
    (root / "Downloads").mkdir(parents=True)
    (tmp_path / "outside").mkdir()
    return root


def test_inside_root_allowed(sandbox: Path) -> None:
    v = PathGuard([sandbox]).check(sandbox / "Downloads" / "a.pdf")
    assert v.allowed and v.tier is None


def test_traversal_blocked(sandbox: Path) -> None:
    v = PathGuard([sandbox]).check(str(sandbox / "Downloads" / ".." / ".." / "outside" / "x"))
    assert not v.allowed


def test_relative_and_unc_blocked(sandbox: Path) -> None:
    guard = PathGuard([sandbox])
    assert not guard.check("Downloads/a.txt").allowed
    assert guard.check(r"\\server\share\x").tier is RiskTier.FORBIDDEN
    assert guard.check("bad\x00path").tier is RiskTier.FORBIDDEN


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need admin/dev mode on Windows")
def test_symlink_escape_blocked(sandbox: Path) -> None:
    link = sandbox / "Downloads" / "escape"
    os.symlink(sandbox.parent / "outside", link)
    assert not PathGuard([sandbox]).check(link / "secret.txt").allowed


@pytest.mark.parametrize("rel", [".ssh/id_rsa", ".aws/credentials", ".gnupg/pubring.kbx",
                                 "AppData/Local/Google/Chrome/User Data/Default/Login Data",
                                 "AppData/Roaming/Microsoft/Credentials/abc", "vault.kdbx",
                                 "project/.env"])
def test_sensitive_paths_forbidden_even_inside_roots(sandbox: Path, rel: str) -> None:
    v = PathGuard([sandbox]).check(sandbox / rel)
    assert v.tier is RiskTier.FORBIDDEN and not v.allowed


def _engine(root: Path) -> PolicyEngine:
    return PolicyEngine(PathGuard([root]), shell_allowlist=["npm run dev"])


def test_policy_tiers(sandbox: Path) -> None:
    eng, ctx = _engine(sandbox), RequestContext(user_text="organize downloads")
    inside = str(sandbox / "Downloads" / "a.txt")
    assert eng.evaluate(ToolMeta("list_dir", RiskTier.READ_ONLY), {"path": inside}, ctx).decision \
        is Decision.ALLOW
    assert eng.evaluate(ToolMeta("move", RiskTier.REVERSIBLE), {"source": inside}, ctx).decision \
        is Decision.ALLOW
    assert eng.evaluate(ToolMeta("delete", RiskTier.CONSEQUENTIAL), {"path": inside}, ctx).decision \
        is Decision.ASK
    outside = str(sandbox.parent / "outside" / "x")
    assert eng.evaluate(ToolMeta("read_file", RiskTier.READ_ONLY), {"path": outside}, ctx).decision \
        is Decision.BLOCK


def test_policy_shell(sandbox: Path) -> None:
    eng, ctx = _engine(sandbox), RequestContext()
    run = ToolMeta("run_command", RiskTier.CONSEQUENTIAL)
    assert eng.evaluate(run, {"command": "git status"}, ctx).decision is Decision.ALLOW
    assert eng.evaluate(run, {"command": "npm run dev"}, ctx).decision is Decision.ALLOW
    assert eng.evaluate(run, {"command": "npm test"}, ctx).decision is Decision.ASK
    assert eng.evaluate(run, {"command": "rm -rf ~"}, ctx).decision is Decision.BLOCK


def test_mass_email_blocked(sandbox: Path) -> None:
    to = [f"p{i}@example.com" for i in range(11)]
    r = _engine(sandbox).evaluate(ToolMeta("send_email", RiskTier.CONSEQUENTIAL), {"to": to},
                                  RequestContext())
    assert r.decision is Decision.BLOCK


def test_prompt_injection_exfil_flagged(sandbox: Path) -> None:
    """Scenario 12: an address that only appeared in untrusted content gets flagged."""
    ctx = RequestContext(user_text="summarize this page for me", untrusted_context=True)
    r = _engine(sandbox).evaluate(ToolMeta("send_email", RiskTier.CONSEQUENTIAL),
                                  {"to": ["x@evil.com"], "body": "files"}, ctx)
    assert r.decision is Decision.ASK and r.untrusted_warning and not r.allow_always_option
    assert any("did not name" in reason for reason in r.reasons)


def test_named_recipient_not_flagged_as_unnamed(sandbox: Path) -> None:
    ctx = RequestContext(user_text="email priya@example.com that I'll join at 4")
    r = _engine(sandbox).evaluate(ToolMeta("send_email", RiskTier.CONSEQUENTIAL),
                                  {"to": ["priya@example.com"]}, ctx)
    assert r.decision is Decision.ASK and not r.allow_always_option  # email: never always-allow
    assert not any("did not name" in reason for reason in r.reasons)
