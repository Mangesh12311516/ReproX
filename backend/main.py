
from fastapi import FastAPI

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