# DineFlow AI final demo guide

This is a local learning demo. It uses SQLite, deterministic services and optional local AI;
it is not production-ready and has no authentication or payment processor.

## Start

```powershell
$env:PYTHONPATH = "src"
$env:DINEFLOW_DATABASE_PATH = "data/dineflow.sqlite3"
python -m dineflow.seed
uvicorn dineflow.api:app --reload
```

In another terminal:

```powershell
streamlit run src/dineflow/streamlit_app.py
Set-Location frontend
npm run dev
```

Open `http://localhost:3000`. The customer pages include menu, reservations, recommendations,
ordering and concierge. Local learning pages include kitchen, analytics, admin and observability.

Application URLs:

- Next.js customer UI: `http://localhost:3000`
- FastAPI and OpenAPI: `http://127.0.0.1:8000/docs`
- Streamlit: `http://localhost:8501`
- LangFlow (when separately configured): `http://localhost:7860`

## AI options

Run `ollama run llama3.2:3b` for the LangChain/LangGraph assistant. LangFlow is optional and
uses the existing local configuration. Recommendation retrieval currently reports lexical mode;
no embedding model or vector database is required. LangSmith is optional and may be unavailable
when credentials or quota are missing. Never enter real guest contact or API-key data in demos.

## Verification checklist

1. Ask for a vegetarian recommendation under a budget and confirm each result is from the menu.
2. Create, look up, modify and cancel a synthetic reservation through the reservation page.
3. Submit a confirmed order, move it through the kitchen queue, and inspect analytics.
4. Open the observability page and confirm it reports actual configuration rather than fabricated
   traces. Browser acceptance remains a manual check unless browser automation is installed.

## Example conversations

- Recommendations: “Suggest a vegetarian, earthy dish under ₹25.”
- Reservation: “Find a table for four tomorrow at 7 pm.”
- Lookup: “Find reservation DF-…; my contact is …”
- Ordering: “Add the mushroom tart and espresso, then show me the total.”
- Kitchen: submit a confirmed order, then move it from pending to accepted to preparing.

## Closure limitations

This is a local AI-native learning demonstration. Embeddings and hybrid retrieval are not
enabled, recommendation metadata is synthetic, and the multi-agent behavior is a lightweight
routing demonstration. LangSmith remains subject to the known quota/authentication failures
(HTTP 429/401), and browser acceptance is unverified unless tested manually. Administrative
interfaces have no authentication and must remain local-only. No payment, delivery, account,
inventory forecasting or production deployment capability is included.
