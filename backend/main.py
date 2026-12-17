
from uuid import UUID

from fastapi import FastAPI, HTTPException, Query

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
