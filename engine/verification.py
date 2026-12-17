"""Evaluate the same sanitized checkout against two registered applications."""

import asyncio
from collections import Counter
from datetime import UTC, datetime
from time import perf_counter
from typing import Literal
from uuid import UUID, uuid4

from pydantic import Field, UUID4

from sdk.capsule import FailureCapsule, Record
from storage.base import IncidentStore
from . import faultlab
from .experiment import FaultExperimentResult, Scenario
from .replay import unsupported


class Expectation(Record):
    status: int
    detail: str | None = None
    confirmed: bool
    dependency_status: int | None
    dependency_exception: str | None = None
    unhandled_exception: Literal[False] = False


HEALTHY = Expectation(status=200, confirmed=True, dependency_status=200)
EXPECTATIONS = {
    "normal": HEALTHY,
    "latency": HEALTHY,
    "timeout": Expectation(status=504, detail="Payment gateway timed out", confirmed=False,
                           dependency_status=None, dependency_exception="ReadTimeout"),
    "http_error": Expectation(status=503, detail="Payment gateway unavailable", confirmed=False,
                              dependency_status=503),
    "malformed_response": Expectation(status=502, detail="Invalid payment gateway response",
                                      confirmed=False, dependency_status=200),
}


class Evaluation(Record):
    result: FaultExperimentResult
    assertion: Literal["passed", "failed", "inconclusive", "execution_error"]
    reasons: list[str] = []


class Comparison(Record):
    config: Scenario
    expected: Expectation
    baseline: Evaluation
    candidate: Evaluation


class Score(Record):
    passed: int
    failed: int
    inconclusive: int
    execution_errors: int
    denominator: int
    pass_rate_percent: float


class VerificationSummary(Record):
    verification_id: UUID4 = Field(default_factory=uuid4)
    capsule_id: UUID
    timestamp: datetime
    baseline_version: str
    candidate_version: str
    baseline: Score
    candidate: Score
    improvement_percentage_points: float
    newly_passing: list[str]
    regressions: list[str]
    verdict: Literal["verified", "not_verified", "inconclusive"]
    persisted: bool = False
    diagnostics: list[str] = []


class VerificationReport(VerificationSummary):
    scenarios: list[Comparison] = Field(min_length=5, max_length=5)


def evaluate(result, capsule, version, config, expected) -> Evaluation:
    def assessment(assertion, *reasons):
        return Evaluation(result=result, assertion=assertion, reasons=list(reasons))

    if result.outcome in ("execution_error", "deadline_exceeded"):
        return assessment("execution_error", "Experiment did not finish successfully")
    if (result.outcome != "completed" or result.app_version != version
            or result.capsule_id != capsule.request_id or result.config != config
            or result.dependency_calls != 1 or result.injected != config
            or result.dependency_status != expected.dependency_status
            or result.dependency_exception != expected.dependency_exception):
        return assessment("inconclusive", "Expected payment interaction was not established")

    reasons = []
    if result.exception_type is not None:
        reasons.append("Unhandled application exception")
    if result.actual_status is not None and result.actual_status != expected.status:
        reasons.append(f"Expected checkout HTTP {expected.status}, observed {result.actual_status}")
    if reasons:
        return assessment("failed", *reasons)
    body = result.actual_body
    if result.actual_status is None or body is None or body.limitations or body.data is None:
        return assessment("inconclusive", "Incomplete sanitized checkout response")

    if expected.confirmed:
        order = capsule.request_body.data
        payment = {"order_id": order["order_id"], "amount": order["amount"],
                   "payment_status": "success"}
        required = {**order, "order_status": "confirmed", "payment": payment}
    else:
        # Exact equality also excludes confirmations and payment data on error.
        required = {"detail": expected.detail}
    if body.data != required:
        return assessment("failed", "Checkout response did not match the expected contract")
    return assessment("passed")


async def run(capsule: FailureCapsule, version: str, config: Scenario) -> Evaluation:
    result = FaultExperimentResult(capsule_id=capsule.request_id, app_version=version,
                                   config=config.model_copy())
    started = perf_counter()
    try:
        async with asyncio.timeout(faultlab.DEADLINE_SECONDS):
            await faultlab.execute(capsule, result)
    except TimeoutError:
        result.outcome = "deadline_exceeded"
        result.diagnostics.append("Experiment deadline exceeded")
    except Exception:
        result.outcome = "execution_error"
        result.diagnostics.append("Unable to execute checkout")
    result.duration_ms = round((perf_counter() - started) * 1000, 3)
    return evaluate(result, capsule, version, config, EXPECTATIONS[config.fault_type])


def score(evaluations: list[Evaluation]) -> Score:
    counts = Counter(item.assertion for item in evaluations)
    total = len(evaluations)
    return Score(passed=counts["passed"], failed=counts["failed"],
                 inconclusive=counts["inconclusive"], execution_errors=counts["execution_error"],
                 denominator=total, pass_rate_percent=100 * counts["passed"] / total)


class IneligibleCapsule(ValueError):
    pass


async def verify(capsule_id: UUID, storage: IncidentStore) -> VerificationReport:
    timestamp = datetime.now(UTC)
    try:
        capsule = await asyncio.to_thread(storage.get, capsule_id)
        reason = unsupported(capsule, faultlab.BASELINE)
    except (ValueError, RecursionError):
        raise IneligibleCapsule("Invalid or oversized capsule") from None
    if reason or capsule.request_id != capsule_id or len(capsule.dependencies) != 1:
        raise IneligibleCapsule(reason or "Expected one payment interaction for this capsule")

    comparisons = []
    for config in faultlab.scenarios():
        original = await run(capsule, faultlab.BASELINE, config)
        fixed = await run(capsule, faultlab.CANDIDATE, config)
        comparisons.append(Comparison(config=config, expected=EXPECTATIONS[config.fault_type],
                                      baseline=original, candidate=fixed))

    baseline = score([row.baseline for row in comparisons])
    candidate = score([row.candidate for row in comparisons])
    gains = [row.config.fault_type for row in comparisons
             if row.baseline.assertion == "failed" and row.candidate.assertion == "passed"]
    regressions = [row.config.fault_type for row in comparisons
                   if row.baseline.assertion == "passed" and row.candidate.assertion == "failed"]
    exercised = {row.config.fault_type for row in comparisons}
    if exercised != EXPECTATIONS.keys() or any(
        s.inconclusive or s.execution_errors for s in (baseline, candidate)
    ):
        verdict = "inconclusive"
    elif candidate.passed == len(EXPECTATIONS) and not regressions:
        verdict = "verified"
    else:
        verdict = "not_verified"
    return VerificationReport(
        timestamp=timestamp, capsule_id=capsule_id, baseline_version=faultlab.BASELINE,
        candidate_version=faultlab.CANDIDATE, baseline=baseline, candidate=candidate,
        improvement_percentage_points=candidate.pass_rate_percent - baseline.pass_rate_percent,
        newly_passing=gains, regressions=regressions, verdict=verdict, scenarios=comparisons,
    )
