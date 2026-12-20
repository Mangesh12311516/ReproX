# ReproX

**Capture the failure. Reproduce the bug. Verify the fix.**

ReproX is a local debugging and resilience testing tool for a synthetic FastAPI checkout. A payment gateway returns HTTP 503 during a shopping rush, but the order service reports only HTTP 500. ReproX records the relationship between these calls, runs checkout again with the recorded payment response, and compares two versions of the application under controlled payment failures.

## AWS Winter Hacks use case

During a festive-season sale, a shopper sees a failed checkout. The e-commerce engineering team needs to know whether payment failed, what the order service returned and whether a proposed fix still confirms valid orders. ReproX captures the payment 503 behind the checkout 500 and lets the team reproduce it without sending a second payment request to a live gateway.

The team can then compare timeout, unavailable gateway and malformed response handling alongside healthy and delayed payments. A passing timeout check means the service returned a controlled 504 and did not confirm the order. The demo uses a synthetic amount threshold to trigger failure and does not measure holiday traffic capacity.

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
    SDK -->|Validated synthetic JSON| Store[Configured repositories]
    Store -->|local default| Files[(Local JSON files)]
    Store -->|s3 via Boto3| S3[(Private Amazon S3 bucket)]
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
| Storage | Atomic local JSON files or private Amazon S3 Standard objects via Boto3 |
| Dashboard | React, TypeScript, Vite, Lucide React, custom CSS, Fetch |
| Tests | pytest, pytest-asyncio, temporary storage |

**The React dashboard, API and execution engine run locally.** Optional Amazon S3 storage persists synthetic records across backend restarts. Local mode requires no AWS login. The payment mock and checkout logic do not contact AWS. In S3 mode only persistence and its authentication checks use AWS. No dashboard or application compute is hosted in AWS.

## Run locally on Windows

Use PowerShell with Python 3.13 and Node.js 22.18.0 with npm 10.x. Open each PowerShell terminal in the repository root (the directory containing `requirements.txt`). Run the installation once, then start the backend and dashboard in separate terminals. The default demo works without an AWS account.

### Install once

```powershell
if (-not (Test-Path .\.venv\Scripts\python.exe)) {
    py -3.13 -m venv .venv
}
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Set-Location .\frontend
npm.cmd ci
```

### Terminal 1 - backend with local storage (default)

```powershell
$env:REPROX_STORAGE_BACKEND = "local"
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 --no-proxy-headers
```

[Swagger UI](http://127.0.0.1:8000/docs) provides the API reference. Use `GET /health` to check connectivity.

### Terminal 2 - dashboard

```powershell
Set-Location .\frontend
npm.cmd run dev
```

Open [ReproX](http://127.0.0.1:5173). Vite proxies requests under `/api` to the backend and strips the prefix. Use the dashboard URL consistently. Stop each server with Ctrl+C.

## Amazon S3 mode

Use a dedicated general-purpose private bucket in the project region. The live demo used ap-south-1. The application never creates resources on startup. Keep all four S3 Block Public Access settings enabled, Object Ownership set to Bucket owner enforced (ACLs disabled), and default encryption set to SSE-S3. Keep the bucket name and account details out of public screenshots.

### Authentication and startup

Use a current AWS CLI v2 with browser login and the temporary named profile `reprox`. For initial setup or session renewal, use `aws login --profile reprox` and complete the browser sign-in for the intended project. Confirm the configured region matches the project. If login is already valid, skip renewal. The Python requirements include Boto3 with CRT. Never paste keys or session tokens into code, Vite variables or configuration files. See [Boto3 credential providers](https://docs.aws.amazon.com/boto3/latest/guide/credentials.html).

Use this **instead of** the local Terminal 1 command. Terminal 2 stays the same.

```powershell
$env:AWS_PROFILE = "reprox"
$env:AWS_REGION = aws configure get region --profile reprox
if (-not $env:AWS_REGION) { throw "Configure the project region on the reprox profile." }
aws sts get-caller-identity --profile reprox --region $env:AWS_REGION --query 'length(Account)' --output text --no-cli-pager
if ($LASTEXITCODE -ne 0) { throw "Renew the reprox browser login before continuing." }
$env:REPROX_STORAGE_BACKEND = "s3"
$env:REPROX_S3_BUCKET = Read-Host "Dedicated private ReproX bucket name"
.\.venv\Scripts\python.exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 --no-proxy-headers
```

The STS check prints only the length of the account field. Configuration is read from process environment variables at startup. See [.env.example](.env.example) for names. No automatic .env loading is required. To switch back, stop the backend, set `$env:REPROX_STORAGE_BACKEND = "local"`, restart and reload the dashboard. Switching does not copy, merge or delete history.

### Permissions and storage checks

- Scope the runtime identity to the intended bucket. Allow `s3:GetBucketPublicAccessBlock` and `s3:GetBucketOwnershipControls` on that bucket. Allow `s3:ListBucket` for the three prefixes. Allow `s3:GetObject` and `s3:PutObject` only under `incidents/*`, `experiments/*` and `verifications/*`. No runtime delete or bucket administration permissions are needed. Prefix-scoped listing may cause S3 to return access denied for a missing key. See [S3 permissions](https://docs.aws.amazon.com/AmazonS3/latest/userguide/using-with-s3-policy-actions.html).
- The first connection uses STS to identify the expected bucket owner and checks public access blocks and ACL settings. Each JSON write uses SSE-S3, Standard storage and a create-only UUID key. Reads verify record identity and enforce a 256 KiB limit. The dashboard demo is the only capture entry point enabled for S3. Other SDK captures cannot upload arbitrary requests.
- `GET /health` checks FastAPI. `GET /storage` probes S3 listing on refresh. **S3 / List verified** indicates that listing succeeded, without guaranteeing write access. Check actual save status and reopen the record. The app reports cloud errors without automatically falling back to disk. Renew expired credentials and restart the backend if needed.
- Access is limited by the signed-in project's permissions. If Free plan or project policies deny access, stop and review with the project owner. No account upgrade is needed to run locally.

### Costs and cleanup after judging

Confirm Free plan eligibility, remaining credits and project region before using AWS. S3 storage, PUT, GET, LIST and applicable data transfer can consume credits or incur charges. See [Amazon S3 pricing](https://aws.amazon.com/s3/pricing/). Dashboard refreshes scan paginated UUID keys and read records to sort by their original timestamps. Request volume grows with history size. Keep the demo small. Review S3 access logging, CloudTrail data events and CloudWatch metrics with their costs before broader use. Those optional services are outside this demo.

1. Stop the backend and remove any S3 startup configuration. Save any records you need to keep.
2. In the S3 console confirm the account, region and dedicated bucket. Review all objects, including any versions and delete markers. Never empty a shared bucket.
3. After judging and only if the contents are disposable, empty that dedicated bucket, delete it and check that it is gone. See [AWS bucket deletion guidance](https://docs.aws.amazon.com/AmazonS3/latest/userguide/delete-bucket.html).
4. Review billing and credit usage. Sign out of the temporary profile with `aws logout --profile reprox` when finished.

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
.\.venv\Scripts\python.exe -m pytest -q
Set-Location .\frontend
npm.cmd run typecheck
npm.cmd run build
npm.cmd run preview
```

Preview uses [127.0.0.1:4173](http://127.0.0.1:4173) with the backend running. The development server can be stopped first.

The submission review passed all 85 backend tests, TypeScript checking and the Vite production build using the existing development environment. Ordinary pytest runs force local mode and use temporary directories or an injected in-memory S3 client.

An earlier, separate live S3 smoke test used a fresh demo incident, BugReplay, one five-scenario suite and one verification. It reproduced HTTP 500 with payment 503, measured 40% and 100% scenario pass rates and verified seven SSE-S3 objects totaling 12,211 bytes. All seven API documents matched after a backend process restart. This run omitted the optional individual experiment. Each additional run creates new records. See the [dashboard guide](frontend/README.md) for additional manual checks.

## Security boundaries and limitations

- Use **synthetic data only**. The capture allowlist removes unknown fields and excludes headers, query strings and URL credentials. Allowed labels such as product and order ID can still contain personal information. Sanitization cannot guarantee removal of all personal or sensitive data.
- Files in `data/incidents`, `data/experiments` and `data/verifications` are plaintext. Restrict local filesystem access. No automatic retention policy is configured. BugReplay history is session-only.
- Keep both servers on loopback. The API checks the connection address and browser origin metadata. Vite preserves the browser-facing Host. Local clients without browser headers can call the API. These checks do not authenticate users or isolate untrusted local processes. Do not expose the services through a public tunnel, port forward or reverse proxy.
- The API runs trusted bundled applications with fixed payment destinations and injected transports. It does not sandbox arbitrary code. The optional standalone original service uses the synthetic payment server on loopback. The dashboard does not require that live path.
- Streaming, oversized or incomplete bodies may be unavailable. BugReplay rejects incompatible versions and incomplete recordings. FaultLab and verification support one matched synthetic payment interaction per checkout.
- Listing scans the selected storage backend and returns up to 100 records per collection. Filters apply to loaded rows. The dashboard has no persistent replay history.
- Keep credentials, generated builds, virtual environments and runtime records out of Git. Review staged files before sharing the repository.

## AI assistance disclosure

ChatGPT was used for architecture, planning and review. OpenAI Codex was used for implementation and testing.
