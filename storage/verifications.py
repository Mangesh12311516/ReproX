from heapq import nlargest
from uuid import UUID

from .cloud import S3Store, connection

from engine.verification import VerificationReport, VerificationSummary
from .local import DIRECTORY, atomic_save, read_record, record_paths


class VerificationStore:
    directory = DIRECTORY.parent / "verifications"

    def save(self, report: VerificationReport):
        data = report.model_dump()
        data["persisted"] = True
        validated = VerificationReport.model_validate(data)
        atomic_save(self.directory, validated.verification_id, validated)

    def get(self, verification_id: UUID) -> VerificationReport:
        identifier = UUID(str(verification_id))
        report = VerificationReport.model_validate_json(read_record(self.directory, identifier))
        if report.verification_id != identifier or report.timestamp.utcoffset() is None:
            raise ValueError("Invalid verification record")
        return report

    def list(self, limit: int = 20):
        def summaries():
            for path in record_paths(self.directory):
                try:
                    report = self.get(UUID(path.stem))
                    yield VerificationSummary(**report.model_dump(exclude={"scenarios"}))
                except (ValueError, FileNotFoundError):
                    continue

        return nlargest(min(limit, 100), summaries(), key=lambda row: row.timestamp)


def summarize(report):
    return VerificationSummary(**report.model_dump(exclude={"scenarios"}))


verifications = (S3Store(connection, "verifications", VerificationReport, summarize)
                 if connection else VerificationStore())
