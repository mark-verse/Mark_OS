"""The full tool catalog: every tool module registered into one registry."""

from __future__ import annotations

import sqlite3

from jarvis.config import JarvisConfig
from jarvis.tools.apps import register_app_tools
from jarvis.tools.clipboard import register_clipboard_tools
from jarvis.tools.files import register_file_tools
from jarvis.tools.files_more import register_more_file_tools
from jarvis.tools.files_write import register_write_tools
from jarvis.tools.plan import register_plan_tool
from jarvis.tools.registry import ToolRegistry
from jarvis.tools.reminders import register_reminder_tools
from jarvis.tools.shell import register_shell_tool
from jarvis.tools.system import register_system_tools
from jarvis.tools.web import SearchBackend, register_web_tools


def build_registry(config: JarvisConfig, conn: sqlite3.Connection,
                   web_search: SearchBackend | None = None) -> ToolRegistry:
    registry = ToolRegistry()
    register_file_tools(registry)
    register_more_file_tools(registry)
    register_write_tools(registry)
    register_app_tools(registry, config.apps.extra)
    register_clipboard_tools(registry)
    register_system_tools(registry)
    register_web_tools(registry, search=web_search)
    register_plan_tool(registry)
    register_shell_tool(registry, timeout_s=config.safety.shell_timeout_s,
                        output_limit=config.safety.shell_output_limit)
    register_reminder_tools(registry, conn)
    return registry
