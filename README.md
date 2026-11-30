# DineFlow AI

DineFlow AI is a small restaurant-management application for a single fine-dining restaurant. It is intentionally built as a learning project for an AI-native software development lifecycle rather than as a production commercial system.

The project starts with reliable, deterministic restaurant operations and adds AI assistance only where it is helpful and safe.

## Learning objectives

- Build a clear Python application with FastAPI, Streamlit, and SQLite.
- Learn how deterministic application services and AI workflows work together.
- Explore LangChain, LangGraph, LangFlow, and LangSmith incrementally.
- Practice tracing, evaluation, and safe tool boundaries for AI agents.

## Planned capabilities

- Customer assistance
- Menu, order, reservation, inventory, payment, analytics, and feedback management
- Waiter-assisted, QR-based customer, and staff-entered phone orders
- Guest and registered customers

## Technology stack

- Python 3.11
- FastAPI and Streamlit (introduced in their respective milestones)
- SQLite
- Ollama
- LangChain, LangGraph, LangFlow, and LangSmith
- Pytest

Dependencies are added only when a milestone needs them. The current menu-and-order milestone uses FastAPI, Streamlit, Uvicorn, and Pytest; AI libraries remain intentionally absent.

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

3. Copy the environment template when a later milestone needs configuration:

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

Run tests:

```powershell
$env:PYTHONPATH = "src"
pytest
```

All prices are integer minor currency units (for example, `1450` displays as `₹14.50`). Set `DINEFLOW_DATABASE_PATH` to use a different local SQLite path.

See [docs/intent.md](docs/intent.md), [docs/spec.md](docs/spec.md), and [docs/plan.md](docs/plan.md) for the current design.

## Status

Project foundation and design are complete. Application business logic has not yet been implemented.
