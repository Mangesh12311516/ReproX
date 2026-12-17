
from uuid import UUID

from fastapi import FastAPI, HTTPException, Query

from engine.experiment import FaultExperimentResult, Scenario, SuiteResult
from engine.faultlab import experiment, suite
from storage.experiments import experiments
from engine.replay import ReplayResult, replay
from sdk.capsule import FailureCapsule, IncidentSummary
from storage.local import store

app = FastAPI(
    title="ReproX API",
    description="Incident-driven debugging and resilience testing platform",
    version="0.1.0"
)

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
def incidents(limit: int = Query(20, ge=1, le=100)) -> list[IncidentSummary]:
    return store.list(limit)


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
