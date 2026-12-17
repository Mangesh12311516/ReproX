from heapq import nlargest
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import UUID

from sdk.capsule import FailureCapsule, IncidentSummary

DIRECTORY = Path(__file__).resolve().parents[1] / "data" / "incidents"


class LocalStore:
    def __init__(self, directory=DIRECTORY):
        self.directory = Path(directory).resolve()

    def save(self, capsule: FailureCapsule) -> None:
        validated = FailureCapsule.model_validate(capsule.model_dump())
        self.directory.mkdir(parents=True, exist_ok=True)
        target = self.directory / f"{validated.request_id}.json"
        file = NamedTemporaryFile(dir=self.directory, delete=False)
        temp = Path(file.name)
        try:
            with file:
                file.write(validated.model_dump_json(indent=2).encode())
            temp.replace(target)
        finally:
            temp.unlink(missing_ok=True)

    def get(self, capsule_id: UUID) -> FailureCapsule:
        identifier = UUID(str(capsule_id))
        path = self.directory / f"{identifier}.json"
        if path.is_symlink():
            raise FileNotFoundError
        capsule = FailureCapsule.model_validate_json(path.read_bytes())
        if capsule.request_id != identifier:
            raise ValueError("Mismatched capsule ID")
        return capsule

    def list(self, limit: int = 20) -> list[IncidentSummary]:
        def summaries():
            for path in self.directory.glob("*.json"):
                try:
                    yield self.get(UUID(path.stem)).summary
                except (ValueError, FileNotFoundError):
                    continue

        return nlargest(min(limit, 100), summaries(), key=lambda item: item.timestamp)


store = LocalStore()
