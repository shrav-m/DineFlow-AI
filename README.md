# DineFlow AI

DineFlow AI is a small restaurant-management application for a single fine-dining restaurant. It is intentionally built as a learning project for an AI-native software development lifecycle rather than as a production commercial system.

The project starts with reliable, deterministic restaurant operations and adds AI assistance only where it is helpful and safe.

## Learning objectives

- Build a clear Python application with FastAPI, Streamlit, and SQLite.
- Learn how deterministic application services and AI workflows work together.
- Explore LangChain, LangGraph, LangFlow, and LangSmith incrementally.
- Practice tracing, evaluation, and safe tool boundaries for AI agents.

## Current capabilities

- Deterministic menu and order management with explicit confirmation.
- Guest table reservations: availability, booking, authorized lookup, modification,
  cancellation, lifecycle/status management, and idempotent transactional writes.
- Conversational reservation drafts and approval through the checkpointed LangGraph
  workflow, alongside the existing menu/order assistant.
- FastAPI, Streamlit, and a responsive Next.js customer/admin experience.

## Roadmap

The agreed six-feature learning roadmap is:

1. Intelligent table reservations (implemented).
2. AI food recommendations.
3. Kitchen management.
4. Multi-agent restaurant assistant.
5. Intelligent admin dashboard.
6. AI observability and evaluation.

Only Feature 1 is implemented. Inventory, payments, feedback, and authenticated accounts
are not replacement roadmap features; they remain possible supporting work outside this
six-feature sequence.

## Technology stack

- Python 3.11
- FastAPI and Streamlit (introduced in their respective milestones)
- SQLite
- Ollama
- LangChain and ChatOllama (for the read-only customer assistant)
- Pytest

Dependencies are added only when a milestone needs them. The current assistant milestone uses FastAPI, Streamlit, Uvicorn, Pytest, LangChain, and LangChain-Ollama.

## Repository layout

```text
docs/       Project intent, specification, and phased plan
src/        Application modules (to be implemented)
tests/      Automated tests (to be implemented)
```

## Setup

1. Install Python 3.11.
2. Create and activate a virtual environment:

   ```powershell
   py -3.11 -m venv .venv
   .\.venv\Scripts\Activate.ps1
   ```

3. Optionally copy the environment template as a reference for local configuration:

   ```powershell
   Copy-Item .env.example .env
   ```

4. Install the current milestone dependencies:

   ```powershell
   pip install -r requirements.txt
   ```

5. Initialize and seed the local database with 15 sample menu items:

   ```powershell
   $env:PYTHONPATH = "src"
   python -m dineflow.seed
   ```

## Run the application

### Start all local services (recommended)

From the project root, start Ollama first, then run:

```powershell
.\start.ps1
```

The script checks Ollama on port 11434, verifies that ports 8000, 7860, and 8501 are free, loads `.env` for the FastAPI and Streamlit child processes, and starts FastAPI, LangFlow, and Streamlit with their explicit virtual-environment Python executables. It waits for `/health`, `/health_check`, and the Streamlit page before reporting success.

LangFlow continues to use `.venv-langflow\Lib\site-packages\langflow\langflow.db`. The script does not create a replacement database or overwrite an existing authentication setting, and it never turns automatic login on. When no authentication setting exists, it runs LangFlow with automatic login disabled. If normal LangFlow authentication needs a password that is not already configured, it prompts with `Read-Host -AsSecureString`; the value is only passed to the LangFlow child process and is not written to logs or state files. It also sets `LANGFLOW_SSRF_ALLOWED_HOSTS=localhost,127.0.0.1` for that process.

Stop only the processes started by `start.ps1` with:

```powershell
.\stop.ps1
```

Process IDs and their start times are tracked in the ignored `.dineflow-runtime\processes.json`. If a service port is already occupied, `start.ps1` exits rather than attaching to or replacing that process.

### Start services manually

Activate the virtual environment and set the source path in each PowerShell terminal:

```powershell
.\.venv\Scripts\Activate.ps1
$env:PYTHONPATH = "src"
```

Start the API at `http://127.0.0.1:8000` (interactive API documentation is at `/docs`):

```powershell
uvicorn dineflow.api:app --reload
```

Start the Streamlit interface in a second terminal:

```powershell
streamlit run src/dineflow/streamlit_app.py
```

The Customer Assistant and LangGraph Assistant require a locally running Ollama service and the configured model:

```powershell
ollama list
ollama run llama3.2:3b
```

By default DineFlow uses `llama3.2:3b` at `http://localhost:11434`. Override `OLLAMA_MODEL` or `OLLAMA_BASE_URL` in your shell when needed. (The application does not load `.env` automatically.)

Reservations use `Asia/Kolkata` by default. Set `DINEFLOW_RESTAURANT_TIME_ZONE` to another
valid IANA zone when required. Reservation availability and guest-safe operations are under
`/reservations`; conversational reservation drafts use `/graph/chat` and `/graph/resume`.

The LangGraph Assistant stores checkpoints in `data/checkpoints.db` by default, so pending drafts can be resumed after a restart. Set `DINEFLOW_CHECKPOINT_DATABASE_PATH` to choose another local checkpoint file.

The optional LangFlow Assistant calls a separately running local LangFlow server. Set `DINEFLOW_LANGFLOW_URL`, `DINEFLOW_LANGFLOW_FLOW_ID`, and `LANGFLOW_API_KEY`; LangFlow itself is not installed in this virtual environment.

LangSmith tracing is optional. Set `LANGSMITH_TRACING=true`, `LANGSMITH_API_KEY`, and optionally `LANGSMITH_PROJECT` to record assistant traces; leave tracing false or unset to run normally without it. See [the LangSmith learning note](docs/learning/langsmith.md) for trace names, safe metadata, and limitations.

Run tests:

```powershell
$env:PYTHONPATH = "src"
pytest
```

Run the real local-model smoke test separately after starting Ollama:

```powershell
$env:DINEFLOW_RUN_OLLAMA_SMOKE = "1"
pytest -m ollama
```

All prices are integer minor currency units (for example, `1450` displays as `₹14.50`). Set `DINEFLOW_DATABASE_PATH` to use a different local SQLite path.

See [docs/intent.md](docs/intent.md), [docs/spec.md](docs/spec.md), and [docs/plan.md](docs/plan.md) for the current design.
The reservation specification, implementation plan, and measured evaluation assets are in
[`docs/features/reservations/`](docs/features/reservations/) and [`evaluations/`](evaluations/).

## Replacement web frontend

The existing Streamlit interface remains available while the Next.js frontend is introduced. Start FastAPI first, then in another terminal:

```powershell
Set-Location frontend
Copy-Item .env.example .env.local
npm install
npm run dev
```

Open `http://localhost:3000`. The frontend proxies browser requests to FastAPI through its own `/api/dineflow` route. `DINEFLOW_API_URL` in `frontend/.env.local` defaults to `http://127.0.0.1:8000`; do not place API keys in `NEXT_PUBLIC_*` variables.

## Status

Feature 1, Intelligent Table Reservations, is implemented through the R7 documentation
and Git review milestone. Deterministic and graph tests are green, while browser
acceptance is still manual/unverified and LangSmith verification is limited by the
configured quota/credentials. See the [reservation evaluation report](docs/features/reservations/evaluation.md).
