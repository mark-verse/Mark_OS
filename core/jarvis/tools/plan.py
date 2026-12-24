"""update_plan (Tier 0): the checklist the model keeps for a task with several steps.

The agent shows it in the window as a plan checklist (PlanUpdated). It changes nothing on the PC.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from jarvis.safety.tiers import RiskTier
from jarvis.tools.registry import ToolRegistry, ToolResult, ToolSpec

MAX_STEPS = 20


class PlanStepInput(BaseModel):
    text: str = Field(min_length=1, max_length=200, description="What this step does, in a few words")
    status: Literal["pending", "active", "done", "failed"] = Field(
        "pending", description="pending, active (being done now), done or failed")


class UpdatePlanInput(BaseModel):
    steps: list[PlanStepInput] = Field(min_length=1, max_length=MAX_STEPS,
                                       description="Every step of the task, in order, with its status")


async def update_plan(args: UpdatePlanInput) -> ToolResult:
    done = sum(step.status == "done" for step in args.steps)
    return ToolResult(summary=f"Plan updated: {done} of {len(args.steps)} steps done.",
                      data={"steps": [step.model_dump() for step in args.steps]})


def register_plan_tool(registry: ToolRegistry) -> None:
    registry.register(ToolSpec(
        "update_plan", "Show the user a checklist for a task with three or more steps, and update it as "
        "each step starts, finishes or fails.", UpdatePlanInput, update_plan, RiskTier.READ_ONLY,
        timeout_s=5))
