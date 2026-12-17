# ReproX

**Capture the failure. Reproduce the bug. Verify the fix.**

ReproX is a local debugging and resilience testing tool for a synthetic FastAPI checkout. A payment gateway returns HTTP 503 during a shopping rush, but the order service reports only HTTP 500. ReproX records the relationship between these calls, runs checkout again with the recorded payment response, and compares two versions of the application under controlled payment failures.

## What it does

- **Capture SDK** records failed requests, ordered HTTP interactions, elapsed time and observed errors. A Failure Capsule is a validated JSON record with sanitized bodies and capture limitations.
- **BugReplay** runs the bundled baseline checkout against ordered recordings. Reproduction requires a matching status, sanitized response and dependency sequence.
- **FaultLab** replaces the payment response with a healthy response, a delay, a timeout, an HTTP 503 or invalid JSON.
- **Fix Verification** runs the same scenarios sequentially on the original and candidate versions. It evaluates response content, exceptions and evidence that the intended fault occurred.
- **React dashboard** lets you inspect incidents, run tests and reopen saved experiment and verification results.

## Architecture

```mermaid
flowchart TD
    UI[React dashboard] -->|Vite /api proxy| API[Local FastAPI backend]
    API -->|Generate demo incident| Demo[Original checkout with capture enabled]
    Demo -->|In-process ASGI| Payment[Synthetic payment service]
    Demo --> SDK[Request context and sanitizer]
    SDK -->|Atomic JSON save| Store[(Local data directory)]
    Store -->|Read capsule| API
    API --> Replay[BugReplay]
    API --> Lab[FaultLab]
    API --> Verify[Fix Verification]
    Verify -->|Baseline and candidate| Lab
    Replay -->|Recorded transport| App[Trusted checkout via ASGI]
    Lab -->|Fault transport| App
    App --> Mock[Matched payment call in memory]
    Lab -->|Standalone experiments| Store
    Verify -->|Comparison reports| Store
```

The dashboard demo runs both synthetic services inside the backend process. Replay and testing use fresh application instances without capture middleware. They do not start the standalone payment server or persist new incidents.

| Layer | Technology |
| --- | --- |
| API and capture | Python 3.13, FastAPI, Uvicorn, Pydantic, ContextVar |
| Execution | asyncio, HTTPX ASGITransport and MockTransport |
| Storage | Local JSON files with atomic replacement |
| Dashboard | React, TypeScript, Vite, Lucide React, custom CSS, Fetch |
| Tests | pytest, pytest-asyncio, temporary storage |

**AWS integration is pending.** The local workflow requires no cloud account, credentials or deployment.

## Run locally on Windows

Use PowerShell with Python 3.13 and Node.js 22.18.0 with npm 10.x. The commands below assume a checkout at `C:\Users\DEll\Projects\ReproX`. Adjust the first path in each terminal for a different location.

### Install once

```powershell
Set-Location C:\Users\DEll\Projects\ReproX
if (-not (Test-Path .\.venv\Scripts\python.exe)) {
    py -3.13 -m venv .venv
}
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Set-Location .\frontend
npm.cmd ci
```

### Terminal 1 - backend

```powershell
Set-Location C:\Users\DEll\Projects\ReproX
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 --no-proxy-headers
```

[Swagger UI](http://127.0.0.1:8000/docs) provides the API reference. Use `GET /health` to check connectivity.

### Terminal 2 - dashboard

```powershell
Set-Location C:\Users\DEll\Projects\ReproX\frontend
npm.cmd run dev
```

Open [ReproX](http://127.0.0.1:5173). Vite proxies requests under `/api` to the backend and strips the prefix. Use the dashboard URL consistently. Stop each server with Ctrl+C.

## End-to-end demo

Leave the standalone order and payment services stopped.

1. **Overview** - Check for Connected and select **Generate Demo Incident**. The backend runs a checkout for 7500 through the real capture pipeline. The synthetic gateway rejects amounts above 5000.
2. **Incidents** - Inspect the request, payment 503, checkout 500, privacy limitations and replay eligibility.
3. **BugReplay** - Run replay. Look for one matched 503 payment response, checkout 500 and a reproduced outcome. The management API's own HTTP 200 only indicates it returned a result.
4. **FaultLab** - Run latency with a whole-number delay from 0 to 2500 ms, then run the suite. Completed describes experiment execution. Check the payment and checkout columns separately.
5. **Fix Verification** - Select **Verify fix**. Inspect the assertion next to each HTTP response. A controlled 504 is the expected handling of a payment timeout. Confirming the order would be an error.
6. **History** - Reopen individual runs under Experiments or select a report under Fix Verification. An older capsule outside the latest 100 is identified in the selector. Select a loaded incident before starting another run.

### Bundled checkout expectations

| Scenario | Baseline 0.1.0 | Candidate 0.2.0 | Required behavior |
| --- | --- | --- | --- |
| Normal | 200 | 200 | Confirm the matching paid order |
| Latency | 200 | 200 | Preserve the same success contract |
| Timeout | 500 | 504 | Handle the timeout without confirming payment |
| Payment unavailable | 500 | 503 | Return a controlled gateway error |
| Malformed payment JSON | 500 | 502 | Reject invalid payment data |

The integration tests observed 2/5 baseline and 5/5 candidate assertions passing, a change of 60 percentage points. This covers only the listed checks. Missing evidence or an execution error makes verification inconclusive.

## Validation

```powershell
Set-Location C:\Users\DEll\Projects\ReproX
.\.venv\Scripts\python.exe -m pytest -q
Set-Location .\frontend
npm.cmd run typecheck
npm.cmd run build
npm.cmd run preview
```

Preview uses [127.0.0.1:4173](http://127.0.0.1:4173) with the backend running. The development server can be stopped first.

The local hardening run passed 78 backend tests, TypeScript checking and the Vite production build. Tests use temporary directories and in-process application transports. See the [dashboard guide](frontend/README.md) for additional manual checks.

## Security boundaries and limitations

- Use **synthetic data only**. The capture allowlist removes unknown fields and excludes headers, query strings and URL credentials. Allowed labels such as product and order ID can still contain personal information. Sanitization cannot guarantee removal of all personal or sensitive data.
- Files in `data/incidents`, `data/experiments` and `data/verifications` are plaintext. Restrict local filesystem access. No automatic retention policy is configured. BugReplay history is session-only.
- Keep both servers on loopback. The API checks the connection address and browser origin metadata. Vite preserves the browser-facing Host. Local clients without browser headers can call the API. These checks do not authenticate users or isolate untrusted local processes. Do not expose the services through a public tunnel, port forward or reverse proxy.
- The API runs trusted bundled applications with fixed payment destinations and injected transports. It does not sandbox arbitrary code. The optional standalone original service uses the synthetic payment server on loopback. The dashboard does not require that live path.
- Streaming, oversized or incomplete bodies may be unavailable. BugReplay rejects incompatible versions and incomplete recordings. FaultLab and verification support one matched synthetic payment interaction per checkout.
- Listing scans local JSON files and returns up to 100 records per collection. Filters apply to loaded rows. The dashboard has no persistent replay history.
- Keep credentials, generated builds, virtual environments and runtime records out of Git. Review staged files before sharing the repository.
