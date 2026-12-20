from heapq import nlargest
from uuid import UUID

from .cloud import S3Store, connection

from engine.experiment import FaultExperimentResult
from .local import DIRECTORY, atomic_save, read_record, record_paths


class ExperimentStore:
    directory = DIRECTORY.parent / "experiments"

    def save(self, result: FaultExperimentResult):
        data = result.model_dump()
        data["persisted"] = True
        validated = FaultExperimentResult.model_validate(data)
        atomic_save(self.directory, validated.experiment_id, validated)

    def get(self, experiment_id: UUID) -> FaultExperimentResult:
        identifier = UUID(str(experiment_id))
        result = FaultExperimentResult.model_validate_json(read_record(self.directory, identifier))
        if result.experiment_id != identifier or result.timestamp.utcoffset() is None:
            raise ValueError("Invalid experiment record")
        return result

    def list(self, limit: int = 20):
        def records():
            for path in record_paths(self.directory):
                try:
                    yield self.get(UUID(path.stem))
                except (ValueError, FileNotFoundError):
                    continue

        return nlargest(min(limit, 100), records(), key=lambda item: item.timestamp)


experiments = (S3Store(connection, "experiments", FaultExperimentResult)
               if connection else ExperimentStore())
