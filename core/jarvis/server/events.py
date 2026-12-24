"""Typed WebSocket protocol. Single source of truth: TS types are generated from these models.

Every event is {"type": ..., "id": ..., "payload": ...}.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field, TypeAdapter

from jarvis.orchestrator.state import AssistantState


def new_id() -> str:
    return uuid.uuid4().hex


class _Event(BaseModel):
    id: str = Field(default_factory=new_id)


# ---------- UI -> core ----------
class AuthPayload(BaseModel):
    token: str


class Auth(_Event):
    type: Literal["auth"] = "auth"
    payload: AuthPayload


class UserTextPayload(BaseModel):
    text: str
    voice_mode: bool = False


class UserText(_Event):
    type: Literal["user_text"] = "user_text"
    payload: UserTextPayload


class EmptyPayload(BaseModel):
    pass


class StartListening(_Event):
    type: Literal["start_listening"] = "start_listening"
    payload: EmptyPayload = Field(default_factory=EmptyPayload)


class StopListening(_Event):
    type: Literal["stop_listening"] = "stop_listening"
    payload: EmptyPayload = Field(default_factory=EmptyPayload)


class Cancel(_Event):
    type: Literal["cancel"] = "cancel"
    payload: EmptyPayload = Field(default_factory=EmptyPayload)


class ApprovalResponsePayload(BaseModel):
    request_id: str
    choice: Literal["approve", "edit", "deny", "always_allow"]
    edited_args: dict[str, Any] | None = None


class ApprovalResponse(_Event):
    type: Literal["approval_response"] = "approval_response"
    payload: ApprovalResponsePayload


class UndoPayload(BaseModel):
    tool_call_id: str | None = None  # None: undo the most recent action


class Undo(_Event):
    type: Literal["undo"] = "undo"
    payload: UndoPayload = Field(default_factory=UndoPayload)


class MemoryEditPayload(BaseModel):
    memory_id: str
    content: str | None = None
    pinned: bool | None = None


class MemoryEdit(_Event):
    type: Literal["memory_edit"] = "memory_edit"
    payload: MemoryEditPayload


class MemoryDeletePayload(BaseModel):
    memory_id: str


class MemoryDelete(_Event):
    type: Literal["memory_delete"] = "memory_delete"
    payload: MemoryDeletePayload


KeyTypeName = Literal["free", "paid"]  # free tier, or paid / credits (billed per token)


class SettingsUpdatePayload(BaseModel):
    gemini_api_key: str | None = None  # stored in the OS keychain, never echoed back
    key_type: KeyTypeName | None = None
    changes: dict[str, Any] = Field(default_factory=dict)


class SettingsUpdate(_Event):
    type: Literal["settings_update"] = "settings_update"
    payload: SettingsUpdatePayload


ClientEvent = Annotated[
    Auth | UserText | StartListening | StopListening | Cancel | ApprovalResponse | Undo
    | MemoryEdit | MemoryDelete | SettingsUpdate,
    Field(discriminator="type"),
]


# ---------- core -> UI ----------
class AuthOkPayload(BaseModel):
    version: str
    assistant_name: str
    has_api_key: bool
    key_type: KeyTypeName = "free"


class AuthOk(_Event):
    type: Literal["auth_ok"] = "auth_ok"
    payload: AuthOkPayload


class StateChangedPayload(BaseModel):
    state: AssistantState
    previous: AssistantState | None = None


class StateChanged(_Event):
    type: Literal["state_changed"] = "state_changed"
    payload: StateChangedPayload


class TranscriptPayload(BaseModel):
    text: str


class TranscriptPartial(_Event):
    type: Literal["transcript_partial"] = "transcript_partial"
    payload: TranscriptPayload


class TranscriptFinal(_Event):
    type: Literal["transcript_final"] = "transcript_final"
    payload: TranscriptPayload


class AssistantDeltaPayload(BaseModel):
    turn_id: str
    text: str


class AssistantDelta(_Event):
    type: Literal["assistant_delta"] = "assistant_delta"
    payload: AssistantDeltaPayload


class AssistantDonePayload(BaseModel):
    turn_id: str
    text: str
    stop_reason: str = "end_turn"


class AssistantDone(_Event):
    type: Literal["assistant_done"] = "assistant_done"
    payload: AssistantDonePayload


class PlanStep(BaseModel):
    text: str
    status: Literal["pending", "active", "done", "failed"] = "pending"


class PlanUpdatedPayload(BaseModel):
    turn_id: str
    steps: list[PlanStep]


class PlanUpdated(_Event):
    type: Literal["plan_updated"] = "plan_updated"
    payload: PlanUpdatedPayload


class ToolStartedPayload(BaseModel):
    tool_call_id: str
    tool: str
    args: dict[str, Any]
    risk_tier: int


class ToolStarted(_Event):
    type: Literal["tool_started"] = "tool_started"
    payload: ToolStartedPayload


class ToolFinishedPayload(BaseModel):
    tool_call_id: str
    status: Literal["ok", "error", "denied", "blocked", "cancelled"]
    summary: str
    undoable: bool = False
    audit_id: str | None = None  # the activity log id of this call, used by its undo button


class ToolFinished(_Event):
    type: Literal["tool_finished"] = "tool_finished"
    payload: ToolFinishedPayload


class ApprovalRequestedPayload(BaseModel):
    request_id: str
    tool: str
    args: dict[str, Any]
    reason: str  # why the policy asks (never the AI's words)
    model_note: str | None = None  # what the AI said it is doing, shown apart and labelled as the AI's
    risk_tier: int
    untrusted_warning: bool
    allow_always_option: bool
    timeout_s: int
    readback: str
    preview: str | None = None  # e.g. a unified diff of an edit, or the files a delete removes


class ApprovalRequested(_Event):
    type: Literal["approval_requested"] = "approval_requested"
    payload: ApprovalRequestedPayload


class NotificationPayload(BaseModel):
    title: str
    body: str
    level: Literal["info", "success", "warning", "error"] = "info"


class Notification(_Event):
    type: Literal["notification"] = "notification"
    payload: NotificationPayload


class UsageUpdatedPayload(BaseModel):
    key_type: KeyTypeName
    summary: str  # one line for the UI, e.g. "Gemini free: 480 of 500 requests left today, resets 1:30 PM"
    warn: bool = False
    requests_today: int = 0
    request_limit: int | None = None
    today_usd: float = 0.0
    month_usd: float = 0.0
    daily_cap_usd: float = 0.0
    monthly_cap_usd: float = 0.0


class UsageUpdated(_Event):
    type: Literal["usage_updated"] = "usage_updated"
    payload: UsageUpdatedPayload


class ErrorPayload(BaseModel):
    message: str
    code: str = "error"


class Error(_Event):
    type: Literal["error"] = "error"
    payload: ErrorPayload


ServerEvent = Annotated[
    AuthOk | StateChanged | TranscriptPartial | TranscriptFinal | AssistantDelta | AssistantDone
    | PlanUpdated | ToolStarted | ToolFinished | ApprovalRequested | Notification | UsageUpdated
    | Error,
    Field(discriminator="type"),
]

client_event_adapter: TypeAdapter[ClientEvent] = TypeAdapter(ClientEvent)
server_event_adapter: TypeAdapter[ServerEvent] = TypeAdapter(ServerEvent)
