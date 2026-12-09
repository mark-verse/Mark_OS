"""System tools (Tier 0): get_datetime, system_info."""

from __future__ import annotations

import platform
import shutil
from datetime import datetime
from pathlib import Path

import psutil
from pydantic import BaseModel

from jarvis.safety.tiers import RiskTier
from jarvis.tools.registry import ToolRegistry, ToolResult, ToolSpec


class NoInput(BaseModel):
    pass


async def get_datetime(_: NoInput) -> ToolResult:
    now = datetime.now().astimezone()
    return ToolResult(summary=now.strftime("%A, %d %B %Y, %I:%M %p %Z"), data={"iso": now.isoformat()})


async def system_info(_: NoInput) -> ToolResult:
    disk = shutil.disk_usage(Path.home().anchor or "/")
    battery = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
    info = {
        "os": f"{platform.system()} {platform.release()}",
        "cpu_percent": float(psutil.cpu_percent(interval=0.2)),
        "ram_percent": float(psutil.virtual_memory().percent),
        "disk_free_gb": round(disk.free / 1e9, 1),
        "battery_percent": float(battery.percent) if battery else None,
        "plugged_in": bool(battery.power_plugged) if battery else None,
    }
    return ToolResult(summary=str(info), data=info)


async def list_running_apps(_: NoInput) -> ToolResult:
    names: set[str] = set()
    for proc in psutil.process_iter(["name"]):
        name = proc.info.get("name")
        if name:
            names.add(str(name))
    ordered = sorted(names, key=str.lower)
    return ToolResult(summary=f"{len(ordered)} running programs: " + ", ".join(ordered[:200]),
                      data=ordered)


def register_system_tools(registry: ToolRegistry) -> None:
    registry.register(ToolSpec("get_datetime", "Current local date and time.", NoInput, get_datetime,
                               RiskTier.READ_ONLY, timeout_s=2))
    registry.register(ToolSpec("system_info", "Battery, disk, CPU and RAM.", NoInput, system_info,
                               RiskTier.READ_ONLY, timeout_s=5))
    registry.register(ToolSpec("list_running_apps", "Names of running programs.", NoInput,
                               list_running_apps, RiskTier.READ_ONLY, timeout_s=10))
