from datetime import datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, UUID4, field_validator

from .sanitizer import Body


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Dependency(Record):
    sequence: int = Field(ge=1)
    method: Literal["POST"]
    host: str | None
    port: int | None
    path: str
    status: int | None
    exception_type: str | None
    duration_ms: float = Field(ge=0)
    request_body: Body
    response_body: Body


class IncidentSummary(Record):
    request_id: UUID4
    timestamp: datetime
    service: str
    app_version: str
    method: str
    path: str
    observed_status: int | None
    exception_type: str | None
    duration_ms: float = Field(ge=0)

    @field_validator("timestamp")
    @classmethod
    def require_utc(cls, value):
        if value.utcoffset() != timedelta(0):
            raise ValueError("UTC timestamp required")
        return value


class FailureCapsule(IncidentSummary):
    schema_version: Literal["1.0"] = "1.0"
    privacy_policy: Literal["synthetic-demo-v1"] = "synthetic-demo-v1"
    excluded: list[str] = ["headers", "query strings", "URL credentials"]
    request_body: Body
    response_body: Body
    dependencies: list[Dependency]
    replay_blockers: list[str]

    @property
    def summary(self):
        return IncidentSummary(**self.model_dump(include=set(IncidentSummary.model_fields)))


def blockers(request, response, calls, context):
    reasons = []
    if request.limitations or response.limitations:
        reasons.append("Incomplete application body capture")
    if not calls:
        reasons.append("No payment interaction captured")
    if context.call_count > len(calls):
        reasons.append("Incomplete dependency sequence")
    for call in calls:
        if call.status is None:
            reasons.append(f"No observed status for dependency {call.sequence}")
        if (call.path != "/pay" or call.host != "127.0.0.1" or call.port != 8002
                or call.exception_type or call.request_body.limitations
                or call.response_body.limitations):
            reasons.append(f"Unsupported or incomplete dependency {call.sequence}")
    return reasons
