# ReproX local dashboard

Open two PowerShell terminals in the repository root after following the [installation instructions](../README.md#install-once). The dashboard and API are unauthenticated. Keep both bound to loopback and use only synthetic checkout data.

## Terminal 1 - FastAPI

```powershell
$env:REPROX_STORAGE_BACKEND = "local"
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 --no-proxy-headers
```

API docs are at http://127.0.0.1:8000/docs.

## Terminal 2 - Vite

```powershell
Set-Location .\frontend
npm.cmd ci
npm.cmd run dev
```

Run npm ci on first setup or after a lockfile change. Skip it if dependencies are already installed. Open http://127.0.0.1:5173. Use Ctrl+C in each terminal to stop. Node 22.18 and npm 10.9 were used for development.

Vite proxies /api to http://127.0.0.1:8000 and strips the prefix in development and preview. The static files in dist require an equivalent proxy if served separately. No CORS or external cloud service is required.

## Demonstration checklist

1. Leave the standalone order and payment servers stopped. Confirm the Overview shows Connected. Refresh reloads health and the 100 most recent records per collection. Filters and counts apply to the loaded records only.
2. Select Generate Demo Incident. The backend runs an in-memory POST /checkout for DEMO-7500, amount 7500, using the synthetic payment app. Verify checkout 500, payment 503, request ID, safe JSON and copy controls. This creates a real local incident.
3. Open Incidents, search the ID and inspect the capsule. Replay eligibility comes from GET /incidents?eligibility=true. The normal incident list stays unchanged.
4. Open BugReplay. Run replay and check reproduced, matching bodies, 1 of 1 matched and no unused calls. Results are held only in the current UI session. A successful management request can also return a blocked or mismatched outcome.
5. Open FaultLab. Select Latency, check that invalid delays disable individual runs, then use 250 ms. Run the five-scenario suite. Check diagnostics and saved results in Experiments. A completed run can have a checkout error. Assertions are evaluated only by Fix Verification.
6. Verify the fix. Inspect both versions, score denominators, per-scenario reasons and report persistence. With the bundled versions the demo should show 2/5 and 5/5. This covers only the five defined scenarios.
7. Reload the page. Inspect the saved report and experiment details. Confirm that the incident count did not grow from testing. Stop FastAPI and refresh to check the offline message. Restart it and retry.

Storage defaults to local JSON. For private S3 persistence and required AWS settings see the [root README](../README.md#amazon-s3-mode). Each demo click creates a new capsule. Only the demo capture uses capture middleware. No replay history is stored. Long-running requests use the backend's own execution deadlines.

## Checks

```powershell
.\.venv\Scripts\python.exe -m pytest -q
Set-Location .\frontend
npm.cmd run typecheck
npm.cmd run build
npm.cmd run preview
```

Preview uses http://127.0.0.1:4173 with the same FastAPI server. The dev server and preview need not run together.
