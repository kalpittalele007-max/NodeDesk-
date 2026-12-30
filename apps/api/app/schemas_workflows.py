from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# What the model must return for a natural-language workflow request
# ---------------------------------------------------------------------------


class WorkflowStepDraft(BaseModel):
    name: str
    kind: str = "action"            # ai | validation | knowledge | approval | action | notify
    module: str | None = None
    description: str = ""
    requires_approval: bool = False
    on_failure: str | None = None


class WorkflowDraft(BaseModel):
    name: str
    summary: str
    trigger: str
    trigger_detail: str | None = None
    steps: list[WorkflowStepDraft] = Field(default_factory=list)
    approval_gates: list[str] = Field(default_factory=list)
    failure_paths: list[str] = Field(default_factory=list)
    required_integrations: list[str] = Field(default_factory=list)
    estimated_cost_per_run_micros: int = 0


# ---------------------------------------------------------------------------
# API models
# ---------------------------------------------------------------------------


class WorkflowFromDescriptionIn(BaseModel):
    description: str = Field(min_length=10, max_length=2000)


class WorkflowOut(BaseModel):
    id: UUID
    name: str
    description: str | None = None
    status: str
    version: int
    definition: dict[str, Any]
    activation_approval_id: UUID | None = None
    created_at: datetime
    updated_at: datetime


class WorkflowVersionOut(BaseModel):
    version: int
    note: str | None = None
    created_at: datetime


class WorkflowDetailOut(WorkflowOut):
    versions: list[WorkflowVersionOut] = Field(default_factory=list)


class SimulationRequest(BaseModel):
    scenarios: list[str] | None = None


class SimulationOut(BaseModel):
    id: UUID
    workflow_id: UUID
    scenario: str
    passed: bool
    summary: str
    steps: list[dict[str, Any]]
    estimated_cost_micros: int
    created_at: datetime


class RunIn(BaseModel):
    input: dict[str, Any] = Field(default_factory=dict)


class StepOut(BaseModel):
    step_index: int
    name: str
    kind: str
    status: str
    detail: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class RunOut(BaseModel):
    id: UUID
    workflow_id: UUID
    status: str
    is_simulation: bool
    replay_of: UUID | None = None
    input: dict[str, Any] = Field(default_factory=dict)
    result: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None
    started_at: datetime
    finished_at: datetime | None = None


class RunDetailOut(RunOut):
    steps: list[StepOut] = Field(default_factory=list)


class TemplateOut(BaseModel):
    id: UUID
    key: str
    name: str
    description: str | None = None
    category: str
    definition: dict[str, Any]
    is_builtin: bool = False


class CloneIn(BaseModel):
    workspace_id: UUID
