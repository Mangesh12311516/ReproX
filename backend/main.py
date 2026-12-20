
import asyncio
from uuid import UUID

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from backend.local_access import LocalAccess

from backend.dashboard import DashboardIncident, describe, router
from engine.experiment import FaultExperimentResult, Scenario, SuiteResult
from engine.faultlab import experiment, suite
from storage.experiments import experiments
from engine.replay import ReplayResult, replay
from sdk.capsule import FailureCapsule, IncidentSummary
from storage.local import store
from storage.cloud import CloudError, connection
from storage.verifications import verifications
from engine.verification import IneligibleCapsule, VerificationReport, VerificationSummary, verify

app = FastAPI(
    title="ReproX API",
    description="Incident-driven debugging and resilience testing platform",
    version="0.1.0"
)

app.add_middleware(LocalAccess)
app.include_router(router)


@app.exception_handler(OSError)
async def storage_unavailable(request: Request, exc: OSError):
    detail = str(exc) if isinstance(exc, CloudError) else "Local storage unavailable"
    return JSONResponse({"detail": detail}, status_code=503)


@app.get("/storage")
def storage_status():
    """Check list access now. This does not prove write permissions."""
    if connection is None:
        return {"backend": "local", "status": "configured"}
    try:
        connection.probe()
    except CloudError as exc:
        return {"backend": "s3", "status": "unavailable", "detail": str(exc)}
    return {"backend": "s3", "status": "list_verified"}


@app.get("/")
def root():
    return {
        "project": "ReproX",
        "version": "0.1.0",
        "message": "Welcome to ReproX API"
    }

@app.get("/health")
def health_check():
    return {
        "status": "healthy",
        "service": "reprox-backend"
    }

@app.get("/incidents")
def incidents(limit: int = Query(20, ge=1, le=100), eligibility: bool = False) -> list[DashboardIncident | IncidentSummary]:
    summaries = store.list(limit)
    return [describe(item) for item in summaries] if eligibility else summaries


@app.get("/incidents/{capsule_id}")
def incident(capsule_id: UUID) -> FailureCapsule:
    try:
        return store.get(capsule_id)
    except (FileNotFoundError, ValueError):
        raise HTTPException(status_code=404, detail="Incident not found") from None


@app.post("/replay/{capsule_id}")
async def replay_incident(capsule_id: UUID) -> ReplayResult:
    """HTTP 200 carries the run outcome, including blocked and failed attempts."""
    try:
        return await replay(capsule_id, store)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Incident not found") from None


@app.post("/faults/{capsule_id}")
async def run_fault(capsule_id: UUID, config: Scenario) -> FaultExperimentResult:
    """Run one offline experiment. Completed indicates execution, not resilience."""
    try:
        return await experiment(capsule_id, config, store)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Incident not found") from None


@app.post("/faults/{capsule_id}/suite")
async def run_suite(capsule_id: UUID) -> SuiteResult:
    """Execute five independent payment scenarios sequentially."""
    try:
        return await suite(capsule_id, store)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Incident not found") from None


@app.get("/experiments")
def history(limit: int = Query(20, ge=1, le=100)) -> list[FaultExperimentResult]:
    return experiments.list(limit)


@app.get("/experiments/{experiment_id}")
def experiment_detail(experiment_id: UUID) -> FaultExperimentResult:
    try:
        return experiments.get(experiment_id)
    except (FileNotFoundError, ValueError):
        raise HTTPException(status_code=404, detail="Experiment not found") from None


@app.post("/verify/{capsule_id}")
async def verify_checkout(capsule_id: UUID) -> VerificationReport:
    """Compare the original and fixed checkout using the five predefined scenarios."""
    try:
        report = await verify(capsule_id, store)
    except FileNotFoundError:
        raise HTTPException(404, "Incident not found") from None
    except IneligibleCapsule as exc:
        raise HTTPException(409, str(exc)) from None
    try:
        await asyncio.to_thread(verifications.save, report)
        report.persisted = True
    except Exception:
        report.diagnostics.append("Verification history write failed")
    return report


@app.get("/verifications")
def verification_history(limit: int = Query(20, ge=1, le=100)) -> list[VerificationSummary]:
    return verifications.list(limit)


@app.get("/verifications/{verification_id}")
def verification_detail(verification_id: UUID) -> VerificationReport:
    try:
        return verifications.get(verification_id)
    except (FileNotFoundError, ValueError):
        raise HTTPException(404, "Verification not found") from None
