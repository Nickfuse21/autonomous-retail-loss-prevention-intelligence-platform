# Autonomous Retail Loss Prevention Intelligence Platform

> Agentic retail intelligence platform that combines behavioral sequence analysis, zone-aware trajectory modeling, POS validation, and explainable reasoning chains for incident decisions.

<p align="center">
  <img src="assets/hero-banner.svg" alt="Autonomous Retail Shrinkage Agent Banner" width="100%" />
</p>

![Python](https://img.shields.io/badge/Python-3.11+-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-Production%20API-009688?logo=fastapi&logoColor=white)
![CI](https://img.shields.io/badge/CI-Ready-111827)
![MLOps](https://img.shields.io/badge/MLOps-Agentic%20Pipeline-6D28D9)
![Status](https://img.shields.io/badge/Status-Active%20Build-059669)

## Project description

An end-to-end AI loss-prevention platform designed to emulate real retail operations, not just computer-vision demos. The system combines live object detection, behavioral pattern analysis, zone-aware trajectory reasoning, POS cross-checks, incident packaging, and an agentic copilot for operator guidance.

<p align="center">
  <img src="assets/console-queue.jpg" alt="Review queue: open alerts ranked by risk, item value and age, with the selected alert's reasoning chain, POS check and decision buttons" width="100%" />
</p>

## The problem it solves

Retail shrink costs the industry over $100 billion a year, and most of the
camera analytics sold against it fail for the same reason: **alert fatigue**.
When most alerts are false, staff stop looking, and the system is switched off.
The expensive mistakes are the opposite ones too: stopping a customer who paid
because a till was offline, or a camera's thresholds nobody has tuned since
installation.

This platform is built around the review loop, not the detector:

- **One queue, ranked by what matters.** Open alerts ordered by risk × item
  value × age, with a review SLA, so a staff member on the floor sees the $89
  phone before the $1.20 apple, and nothing sits forever.
- **Every decision makes the system better.** Confirm theft, false alarm or
  escalate to security; the decisions feed alert precision per camera and a
  concrete tuning recommendation ("raise cam-01 to 0.74: removes 13 of 16
  false alarms, keeps 17 of 19 thefts").
- **No accusation without evidence.** An alert only escalates when the POS was
  actually checked. If the POS is unreachable, the alert is marked *needs
  review* with the reason, never escalated as theft.
- **Plugs into existing tools.** Slack alerts and HMAC-signed webhooks for case
  management, SIEM or ticketing; CSV and JSON evidence exports with a full
  audit trail.

## What's new in 0.7

**Case files.** The same person or group is often behind several incidents, and what a manager or the police need is one file, not five exports.

<p align="center">
  <img src="assets/console-cases.jpg" alt="Cases: a case with four confirmed incidents, its police reference, notes and the report button" width="100%" />
</p>

- Put confirmed incidents in a case, with notes and a police or ticket reference. The case shows total value, stores and time span.
- Download one printable report: timeline, till check, decision and reviewer for every incident.
- The report carries a SHA-256 for every record and clip. The console says whether anything changed since the last report, and each export is in the case history with its hash.
- Evidence in an open case is kept past `INCIDENT_RETENTION_DAYS`. After closing, it is kept for one more retention period and then deleted with the case.
- Only confirmed incidents can be added, and people choose them. The system does not match or identify anyone.

To check a record hash, take the incident from `POST /cases/{id}/report?format=json`, write it as JSON with sorted keys, no spaces and unescaped UTF-8, and hash it with SHA-256.

**Fixed:** Evidence bundle and Export CSV failed in the console outside development, because a link cannot send the role header. They now download like every other request, and the API token is no longer put in the URL.

## What's new in 0.6

| | |
|---|---|
| **Operator console (new)** | Replaces the old dashboard. Review queue with keyboard triage (`J`/`K`, `C` confirm, `F` false alarm, `E` escalate), alert detail with the reasoning chain, POS check, evidence and audit trail, a live camera view with detection overlay and zone map, and an Insights page with per-camera precision and tuning advice. Dark and light themes, works on a phone. |
| **Review operations API** | `GET /incidents/queue` (priority, age, SLA flags), `GET /analytics/summary` (precision overall and per camera, value confirmed, value at risk, median time to review, threshold recommendation), `GET /incidents/{id}`, `POST /demo/seed` (two-week sample history). |
| **Item values** | SKU prices from your item master (`SKU_CATALOG_PATH`, JSON) so the queue and reports speak in money. |
| **Alert delivery that works** | Slack Block Kit messages and a signed generic webhook (`ALERT_WEBHOOK_URL`, `ALERT_WEBHOOK_SECRET`, `X-Signature-256`), with a local outbox for audit. |

### Fixed in 0.6

- **POS outages became theft alerts.** When the POS could not be reached, the
  incident was treated as "no matching scan", given a confidence bonus and
  escalated. It is now `needs_review`, gets no bonus, and the reasoning chain
  says the scan was not verified.
- **The POS window was anchored on "now".** Any delay between the event and
  the check (a backed-up queue, replayed footage) missed the real scan. The
  client now sends the event time and the POS searches around it.
- **Cameras shared detector state.** One pipeline served every camera, so a
  pickup on one camera plus a disappearance on another could raise an alert.
  Each store/camera now has its own pipeline.
- **Slack was never called.** The webhook URL was read and ignored; alerts went
  only to a local file while the console reported them dispatched.
- **`POST /vision/observations` had no auth.** Anyone could create incidents;
  it now requires the API token like every other write.
- **The audit trail could contradict the action.** The reasoning chain said
  RESOLVED for low-confidence mismatches that were escalated anyway; both now
  come from one decision function.
- **"Mark reviewed" erased decisions.** It overwrote approved/dismissed with
  "reviewed", removing the outcome from every metric. It now adds a note and
  keeps the decision.
- **Review errors all looked the same.** Unknown incident, unknown action and
  "already decided" returned `200 {"ok": false}`; they are now 404, 422 and 409.
- **CSV exports were open to formula injection** (CWE-1236) through SKUs and
  notes; cells are neutralised.
- **Clips ignored `CLIPS_DIR`** and always cut the first seconds of the source
  video; they are now centred on the event when the recording start time is set.
- **Demo endpoints were live in production**; they are now off unless
  `DEMO_ENABLED=true` outside development.

## Business outcomes this demonstrates

- Reduce false-positive alerts by validating suspicious behavior against POS signals.
- Improve response speed with auto-generated incident clips and recommended actions.
- Improve auditability with explainable reasoning chains for each decision.
- Enable frontline teams with a natural-language copilot that summarizes risk in plain terms.

## What makes this unique

Most portfolio projects stop at "object missing => alert". This platform implements three core intelligence layers:

- **Behavioral sequence engine:** tracks micro-behaviors (`lingering`, `pickup`, `look-around`, `conceal`, `move-to-exit`) and matches known theft signatures.
- **Zone intelligence engine:** classifies person trajectories across store layout zones and estimates checkout-vs-exit intent.
- **Explainable reasoning engine:** generates a step-by-step decision chain (`observation -> behavior -> zone -> POS -> confidence -> verdict`) for audit-ready transparency.

This design produces richer, lower-noise incident decisions and gives operations teams explainable evidence instead of black-box alerts.

## System architecture

```mermaid
flowchart LR
  cameraFeed[CameraFeed] --> streamProcessor[StreamProcessor]
  streamProcessor --> behaviorDetector[BehaviorDetector]
  behaviorDetector --> candidateEvent[CandidateEvent]
  candidateEvent --> decisionEngine[DecisionEngine]
  decisionEngine --> posClient[POSClient]
  posClient --> mockPOS[MockPOSAPI]
  decisionEngine -->|NoPOSMatch| incidentManager[IncidentManager]
  incidentManager --> clipGenerator[ClipGenerator]
  clipGenerator --> evidenceStore[EvidenceStore]
  incidentManager --> slackNotifier[SlackNotifier]
  slackNotifier --> managerChannel[StoreManagerChannel]
  decisionEngine --> auditLog[AuditLog]
  incidentManager --> auditLog
```

## What the agent does

1. Watches webcam/video stream for suspicious concealment behavior.
2. Creates a candidate event with timestamp and confidence.
3. Queries POS scans in a configurable time window.
4. Flags mismatch between observed item behavior and scanned inventory.
5. Generates an incident-centered 5-second clip.
6. Sends a structured Slack alert with evidence and reason code.

## Production capabilities delivered

- GPU-accelerated detection pipeline (RTX-ready) with realtime overlay rendering.
- Pretrained YOLO mode for broad object classes (person, bottle, bag, phone, etc.).
- Local fine-tuning workflow for custom detector training on retail-relevant classes.
- Agentic copilot APIs for incident briefs and contextual operator Q&A.
- Human review workflow with filtering, export, and incident lifecycle controls.
- SQLite-backed persistent incident repository with retention policy controls.
- Audit timeline + evidence package per incident (clip, detector snapshot, POS correlation, reasoning chain).
- Production role policy for review/export operations and request correlation headers.

## Operator console

Open `http://localhost:8080/`. Click **Load sample history** to fill it with a
two-week, partly reviewed history across three stores.

<details>
<summary><b>More screens</b>: Insights, light theme</summary>
<br>
<img src="assets/console-insights.jpg" alt="Insights: per-camera alert precision, confirmed value and tuning advice" width="100%">
<img src="assets/console-light.jpg" alt="Review queue in the light theme" width="100%">
</details>

<details>
<summary>Previous dashboard feature list (0.5)</summary>

- **Command-center UI:** workspace tabs (Live / Cases / Intel), fixed right operator dock (collapsible), NVR-style feed controls (grid, fullscreen, snapshot), and enterprise dark theme
- Live camera/simulated feed with detection HUD
- **Site context:** store/camera IDs on each observation (persisted on incidents + filterable in the incident feed)
- **Pipeline control:** pause/resume vision observation posts and YOLO calls (keyboard `P`)
- **Detector tuning:** live confidence threshold slider (syncs with speed/balanced/accuracy profiles)
- Status bar: last sync time, last API **correlation ID** (support/debug), and API health
- Live object-detection overlays (bounding boxes + labels) on camera layout; confidence-colored boxes (green high / amber low), **Mirror** (preview matches inference frame), **Reticle** crosshair, and on-screen **weights name + inference latency**
- Incident metrics and real-time event stream
- Explainable reasoning chain panel (latest verdict with steps)
- Behavioral timeline (micro-behavior chips)
- Zone map + trajectory verdict + checkout/exit probability bars
- One-click advanced theft scenario simulation

</details>

## Core intelligence modules

- `src/vision/behaviors.py` - behavioral sequence analysis and theft signature matching
- `src/vision/zones.py` - zone-aware trajectory classification
- `src/vision/reasoning.py` - explainable reasoning chain generation
- `src/incidents/manager.py` - confidence fusion and incident decision lifecycle

## Tech stack

- **Core:** Python, FastAPI, Pydantic
- **Vision/data plane:** OpenCV-ready architecture, frame-stream inference loop
- **Transport:** HTTPX for POS and webhook calls
- **Quality:** Pytest, Ruff, MyPy, GitHub Actions
- **Deployment:** Docker Compose (agent + POS mock)

## Project layout

```text
autonomous-retail-loss-prevention-intelligence-platform/
  docs/
    architecture.md
  src/
    agent/main.py
    api/mock_pos_api.py
    vision/
    pos/
    incidents/
    alerts/
  tests/test_smoke.py
  docker-compose.yml
  pyproject.toml
  README.md
```

## Quick start

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e .[dev]
uvicorn src.agent.main:app --reload --port 8080
```

### GPU setup (recommended for RTX 3050)

```powershell
.\scripts\setup_gpu.ps1
```

This installs CUDA-enabled PyTorch (`cu121`) and runs YOLO inference on `cuda:0` when available.

Advanced pretrained detector:
- Default pretrained detector is **YOLOv8** (`yolov8m.pt`) with automatic fallback to other YOLOv8 sizes, then newer YOLO families if weights are missing.

### Download retail-relevant dataset assets

```powershell
python .\scripts\download_retail_relevant_data.py --sample-count 300
```

This downloads COCO validation assets and builds `data/datasets/coco/retail_relevant_val_manifest.json`
with retail-relevant classes (person, backpack, handbag, bottle, phone, etc.).

### Prepare local training dataset + train on RTX 3050

```powershell
python .\scripts\prepare_retail_yolo_dataset.py --sample-count 600 --val-split 0.2
python .\scripts\train_local_detector.py --epochs 30 --imgsz 640 --batch 16 --device 0
```

Recommended starting config for your laptop GPU:
- `model`: `yolov8n.pt`
- `imgsz`: `640`
- `batch`: `16` (drop to `8` if VRAM gets tight)
- `epochs`: `30` for baseline, `60+` for better quality

After training, point the live detector to your custom checkpoint:

```powershell
$env:DETECTOR_MODEL_PATH = "runs\detect\train\weights\best.pt"
$env:DETECTOR_DEVICE = "cuda:0"
uvicorn src.agent.main:app --reload --port 8080
```

The Live camera page has a minimum-confidence slider for the overlay.

Run mock POS in another terminal:

```powershell
uvicorn src.api.mock_pos_api:app --reload --port 8081
```

Health checks:

- Agent: `http://localhost:8080/health`
- Mock POS: `http://localhost:8081/health`

Endpoints:
- `GET /` operator console
- `GET /incidents/queue` open alerts in review order, with age and SLA flags
- `GET /incidents/{incident_id}` one incident with its reasoning chain and audit trail
- `GET /cases`, `POST /cases`, `GET /cases/{case_id}`, `PATCH /cases/{case_id}` list, open, read, edit, close and reopen cases
- `POST /cases/{case_id}/incidents`, `DELETE /cases/{case_id}/incidents/{incident_id}` add confirmed incidents or remove one
- `POST /cases/{case_id}/report?format=html|json` the case as one file; written to the case history
- `GET /analytics/summary?days=30` precision overall and per camera, value confirmed and at risk, time to review, threshold advice
- `POST /demo/seed` load a two-week sample history (development / `DEMO_ENABLED`)
- `POST /demo/run` run multi-stage theft scenario with zone progression
- `GET /vision/events` suspicious event stream
- `POST /vision/detect-frame` real-time object detection for UI overlay
- `GET /copilot/status` agentic copilot status (Ollama/local fallback mode)
- `GET /copilot/brief` live AI operations brief with risk + actions
- `POST /copilot/chat` ask copilot natural-language questions
- `GET /incidents` processed incident objects
- `GET /incidents/{incident_id}/evidence` export JSON evidence bundle
- `GET /metrics` dashboard counters (includes **review queue**, **POS mismatch**, **high-risk unreviewed**)
- `GET /theft/hot-spots` ranked store/camera pairs for ops (escalations + open reviews)
- `GET /metrics/extended` endpoint-latency and API config telemetry
- `GET /behavior/history` recent micro-behavior signals
- `GET /zones` store layout and zone metadata
- `GET /health` service status, `product: theft-detection`, version, capabilities
- `GET /health/dependencies` detector/copilot/dependency health details

## Agentic Copilot (Ollama + FastAPI)

The dashboard now includes an **Agentic Copilot** that explains what is happening,
estimates risk level, suggests actions, and answers operator questions.

Run in guaranteed local mode (no external API dependency):

```powershell
$env:COPILOT_PROVIDER = "local"
```

Optional local LLM mode with Ollama:

```powershell
$env:COPILOT_PROVIDER = "ollama"
$env:COPILOT_MODEL = "llama3.1:8b-instruct-q4_K_M"
$env:OLLAMA_API_URL = "http://127.0.0.1:11434"
```

If Ollama is unavailable, copilot automatically falls back to deterministic local reasoning.

## Azure hosting readiness

The repository now supports direct hosting on Azure App Service:

- Single-container Docker deployment target
- Health endpoint at `/health` for platform checks
- Environment-driven runtime config for detector + copilot

Recommended App Service startup env vars:

```text
AGENT_PORT=8080
APP_ENV=production
CORS_ALLOWED_ORIGINS=https://<your-app>.azurewebsites.net
COPILOT_PROVIDER=local
DETECTOR_PRETRAINED_MODEL=yolov8m.pt
DETECTOR_DEVICE=cpu
API_TOKEN=<strong-random-token>
```

## Essential production hardening included

- Environment-driven CORS policy (no wildcard by default)
- Optional API token guard (`X-API-Token`) for sensitive write/compute routes
- Basic per-client rate limits on heavy endpoints (`/vision/detect-frame`, `/copilot/chat`)
- Payload size guard for detection frame uploads

Sensitive routes that support API token:
- `POST /vision/observations`
- `POST /vision/detect-frame`
- `POST /incidents/{incident_id}/review`
- `POST /demo/run`, `POST /demo/seed` (and both are off outside development unless `DEMO_ENABLED=true`)
- `GET /incidents/export.csv`
- everything under `/cases`: reading and reports need an export role, changes need a review role
- `GET /incidents/{incident_id}/evidence`

Production governance headers:
- `X-API-Token` for protected endpoints
- `X-Actor-Role` (`analyst`, `manager`, `admin`, `auditor`) for policy enforcement in non-dev environments

## Docker run

```powershell
docker compose up --build
```

## Engineering roadmap (7-day sprint)

- Day 1: project scaffold, quality gates, architecture
- Day 2: video ingestion pipeline + event schema
- Day 3: POS mock/service client + temporal correlation logic
- Day 4: decision engine state machine + incident lifecycle
- Day 5: deterministic 5-second clip generation + evidence package
- Day 6: Slack incident cards + operational hardening
- Day 7: polishing, tests, benchmark notes, and demo assets

## Alert integrations

```text
SLACK_WEBHOOK_URL=https://hooks.slack.com/services/...      # Block Kit alert
ALERT_WEBHOOK_URL=https://cases.example.com/hooks/retail    # any HTTPS endpoint
ALERT_WEBHOOK_SECRET=<random secret>                        # signs the body
SKU_CATALOG_PATH=./config/sku_prices.json                   # {"sku-123": 24.99, ...}
REVIEW_SLA_MINUTES=15
```

Webhook requests carry `X-Signature-Timestamp` and
`X-Signature-256: sha256=<hex HMAC of "<timestamp>.<body>">`. Verify both and
reject timestamps older than a few minutes.

## Validation status

- 59 automated tests passing (`pytest`), lint clean (`ruff`)
- Review operations: queue ranking, SLA flags, precision, threshold recommendation, distinct review errors, decision preserved on notes
- POS correctness: outage → needs review, event-anchored window, single verdict function
- Multi-camera isolation, auth on observations, CSV formula neutralisation
- Case files: confirmed incidents only, one case per incident, recomputable hashes, escaped report, retention hold, roles
- Slack + signed webhook delivery and failure reporting, clip centring
- Behavior engine tests (sequence matching + normal behavior rejection)
- Zone engine tests (exit/checkout trajectory classification)
- Reasoning engine tests (escalated/resolved chain generation)
- End-to-end smoke tests for API + demo scenario

## Key implementation highlights

- Multi-stage intent inference instead of single-trigger alerting
- Spatially aware trajectory analysis tied to business outcomes
- Explainable, auditable decision narratives for each incident
- Operator console built for triage speed: keyboard review, SLA, money-ranked queue
