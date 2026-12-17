from datetime import UTC, datetime
from typing import Annotated, Literal
from uuid import UUID, uuid4

from pydantic import Field, UUID4

from sdk.capsule import Record
from sdk.sanitizer import Body


class FaultConfig(Record):
    fault_type: Literal["normal", "timeout", "http_error", "malformed_response"]


class LatencyConfig(Record):
    fault_type: Literal["latency"]
    delay_ms: int = Field(strict=True, ge=0, le=2500)


Scenario = Annotated[FaultConfig | LatencyConfig, Field(discriminator="fault_type")]


class FaultExperimentResult(Record):
    experiment_id: UUID4 = Field(default_factory=uuid4)
    capsule_id: UUID
    app_version: str
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    config: Scenario
    actual_status: int | None = None
    actual_body: Body | None = None
    exception_type: str | None = None
    injected: Scenario | None = None
    dependency_status: int | None = None
    dependency_exception: str | None = None
    dependency_calls: int = Field(default=0, ge=0)
    duration_ms: float = Field(default=0, ge=0, allow_inf_nan=False)
    outcome: Literal["completed", "blocked", "dependency_mismatch", "deadline_exceeded",
                     "execution_error"] = "blocked"
    diagnostics: list[str] = []
    persisted: bool = False


class SuiteResult(Record):
    results: list[FaultExperimentResult]
    outcomes: dict[str, int]
    observed_statuses: dict[str, int]
    persisted_count: int
