"""run_command: policy-checked shell execution with a scrubbed environment, timeout and truncation.

The tier comes from safety.shell_policy via the policy engine; this module only executes.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import re

import psutil
from pydantic import BaseModel, Field

from jarvis.platform import get_platform
from jarvis.safety.redact import redact_text
from jarvis.safety.tiers import RiskTier
from jarvis.tools.registry import ToolRegistry, ToolResult, ToolSpec

_SAFE_ENV_KEYS = {"PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP", "USERPROFILE",
                  "HOMEDRIVE", "HOMEPATH", "HOME", "LANG", "APPDATA", "LOCALAPPDATA", "PROGRAMFILES",
                  "PROGRAMFILES(X86)", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "OS", "USERNAME"}
_SECRETISH = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|AUTH)", re.I)


class RunCommandInput(BaseModel):
    command: str = Field(description="The exact command to run (PowerShell on Windows)")
    cwd: str | None = Field(None, description="Absolute working directory inside allowed folders")
    background: bool = Field(False, description="Start it in its own window and return at once, for dev "
                             "servers and other programs that keep running")


def scrubbed_env() -> dict[str, str]:
    return {k: v for k, v in os.environ.items()
            if k.upper() in _SAFE_ENV_KEYS and not _SECRETISH.search(k)}


def kill_tree(pid: int) -> None:
    """Stop a command and everything it started. The command is frozen first, so it can neither start
    more processes nor move on to its next step while its children are being killed."""
    try:
        parent = psutil.Process(pid)
        parent.suspend()
        children = parent.children(recursive=True)
    except psutil.Error:
        children = []
        with contextlib.suppress(OSError):
            os.kill(pid, 9)  # signal 9 is SIGKILL on POSIX; os.kill terminates the process on Windows
        return
    for proc in (parent, *children):
        with contextlib.suppress(psutil.Error):
            proc.kill()


def make_run_command(timeout_s: float = 60.0, output_limit: int = 20_000) -> ToolSpec:
    async def run_command(args: RunCommandInput) -> ToolResult:
        platform = get_platform()
        if args.background:
            # Its own window, not tied to JARVIS: Stop and the kill switch leave it running (it was
            # approved as a long-running program); the owner closes the window to end it.
            pid = await asyncio.to_thread(platform.start_background,
                                          platform.shell_argv(args.command, keep_open=True), args.cwd,
                                          scrubbed_env())
            return ToolResult(summary=f"Started in its own window (process id {pid}). It keeps running until "
                                      "you close that window.", data={"pid": pid})
        proc = await asyncio.create_subprocess_exec(
            *platform.shell_argv(args.command),
            cwd=args.cwd, env=scrubbed_env(),
            stdin=asyncio.subprocess.DEVNULL,  # no interactive prompts
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
        )
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout_s)
        except (TimeoutError, asyncio.CancelledError):
            kill_tree(proc.pid)  # kill switch / timeout: never leave the command or its children running
            await proc.wait()
            raise
        text = redact_text(out.decode("utf-8", errors="replace"))
        if len(text) > output_limit:
            text = text[:output_limit] + "\n[output truncated]"
        return ToolResult(summary=f"exit code {proc.returncode}\n{text}", untrusted=True,
                          data={"exit_code": proc.returncode})

    # Default tier 2; the policy engine lowers allowlisted read-only commands to tier 0.
    return ToolSpec("run_command", "Run a shell command (PowerShell on Windows).", RunCommandInput,
                    run_command, RiskTier.CONSEQUENTIAL, timeout_s=timeout_s + 5,
                    private_data="command_output")


def register_shell_tool(registry: ToolRegistry, timeout_s: float = 60.0, output_limit: int = 20_000) -> None:
    registry.register(make_run_command(timeout_s, output_limit))
