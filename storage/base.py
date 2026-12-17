from typing import Protocol
from uuid import UUID

from sdk.capsule import FailureCapsule, IncidentSummary


class IncidentStore(Protocol):
    def save(self, capsule: FailureCapsule) -> None: ...
    def get(self, capsule_id: UUID) -> FailureCapsule: ...
    def list(self, limit: int) -> list[IncidentSummary]: ...
