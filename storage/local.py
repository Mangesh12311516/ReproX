from heapq import nlargest
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import UUID

from .cloud import S3Store, connection

from sdk.capsule import FailureCapsule, IncidentSummary

DIRECTORY = Path(__file__).resolve().parents[1] / "data" / "incidents"


def atomic_save(directory: Path, identifier: UUID, validated):
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"{identifier}.json"
    file = NamedTemporaryFile(dir=directory, delete=False)
    temp = Path(file.name)
    try:
        with file:
            file.write(validated.model_dump_json(indent=2).encode())
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)


def read_record(directory: Path, record_id: UUID) -> bytes:
    identifier = UUID(str(record_id))
    path = directory / f"{identifier}.json"
    if path.is_symlink():
        raise FileNotFoundError
    # Bound reads before parsing even if a file was replaced outside the SDK.
    limit = 256 * 1024
    with path.open("rb") as file:
        raw = file.read(limit + 1)
    if len(raw) > limit:
        raise ValueError("Record exceeds storage size limit")
    return raw


def record_paths(directory: Path):
    # Path.glob silently ignores directory access errors on Python 3.13.
    try:
        for path in directory.iterdir():
            if path.suffix == ".json":
                yield path
    except FileNotFoundError:
        return


class LocalStore:
    def __init__(self, directory=DIRECTORY):
        self.directory = Path(directory).resolve()

    def save(self, capsule: FailureCapsule) -> None:
        validated = FailureCapsule.model_validate(capsule.model_dump())
        atomic_save(self.directory, validated.request_id, validated)

    def get(self, capsule_id: UUID) -> FailureCapsule:
        identifier = UUID(str(capsule_id))
        raw = read_record(self.directory, identifier)
        capsule = FailureCapsule.model_validate_json(raw)
        if capsule.request_id != identifier:
            raise ValueError("Mismatched capsule ID")
        return capsule

    def list(self, limit: int = 20) -> list[IncidentSummary]:
        def summaries():
            for path in record_paths(self.directory):
                try:
                    yield self.get(UUID(path.stem)).summary
                except (ValueError, FileNotFoundError):
                    continue

        return nlargest(min(limit, 100), summaries(), key=lambda item: item.timestamp)


store = (S3Store(connection, "incidents", FailureCapsule, lambda c: c.summary)
         if connection else LocalStore())
