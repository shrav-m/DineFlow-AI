# Reservation integration and AI evaluation (R6)

Run date: 2026-12-10 (Asia/Calcutta). All guest details in the evaluation are synthetic.

## Reproducible evaluation assets

- Dataset: [`evaluations/reservation_dataset.json`](../../../evaluations/reservation_dataset.json)
- Harness: [`evaluations/run_reservation_evaluation.py`](../../../evaluations/run_reservation_evaluation.py)
- Local report: [`evaluations/reservation_local_report.json`](../../../evaluations/reservation_local_report.json)
- Ollama report: [`evaluations/reservation_real_report.json`](../../../evaluations/reservation_real_report.json)

The harness creates an isolated temporary SQLite database, fixes the clock to 2026-12-01 in `Asia/Kolkata`, seeds only the reservations needed by authorization cases, and records per-case latency and observed public state. Model-required menu/order cases are explicitly marked unavailable when run without a real model.

## Deterministic automated verification

| Check | Result |
| --- | --- |
| Complete Python regression suite | **158 passed, 3 skipped** |
| Reservation API and graph tests | **39 passed** |
| Frontend tests (Vitest) | **8 passed** |
| TypeScript (`npx tsc --noEmit`) | **passed** |
| Next.js production build | **passed**; 8 static routes generated |
| Streamlit smoke import and Python compilation | **passed** |
| `git diff --check` | **passed** (only normal line-ending warnings) |

The reservation API/graph tests exercise availability, booking approval, lookup authorization, modification and cancellation drafts/approval, stale and duplicate resumes, restart checkpoints, isolation, and privacy-safe responses. The service tests cover transactional conflict protection and lifecycle behavior.

## Mock/deterministic graph evaluation

Command:

```text
$env:PYTHONPATH="src"; python evaluations/run_reservation_evaluation.py --output evaluations/reservation_local_report.json
```

13 of 15 cases were executable without a model and all 13 passed. Intent accuracy was **100% (13/13)**, structured extraction accuracy **100% (13/13)**, and mean graph latency **570.7 ms**. The two menu/order cases were correctly reported as model-required and were not counted as passes or failures. No reservation database writes were performed for draft-only cases.

## Real-model evaluation

The configured Ollama endpoint was exercised with `--real-model`. The recorded report contains **15 completed cases, 14 passed**, intent accuracy **93.3% (14/15)**, extraction accuracy **100% (15/15)**, and mean latency **2702.5 ms**. The one failure was the menu-intent case, where the model returned `unsupported` rather than `menu_question`; this is a model/evaluation failure, not a reservation mutation.

## LangSmith

Existing test execution attempted tracing but LangSmith rejected multipart traces with HTTP **429** (`monthly unique traces usage limit exceeded`). A direct dataset API check also returned HTTP **401** (`Invalid token`). Therefore no successful LangSmith dataset, trace, or evaluation is claimed; the local JSON reports are the authoritative reproducible results for this run.

## Browser and manual verification

No browser automation is available in this environment, so visual/browser acceptance is **unverified**. Start the applications with:

```text
$env:PYTHONPATH="src"; uvicorn dineflow.api:app --reload
cd frontend; npm run dev
streamlit run src/dineflow/streamlit_app.py
```

Manual checklist:

1. Open `/concierge` and verify availability, clarification, booking draft, approve/reject, lookup, modification draft, cancellation draft, and terminal/error states.
2. Confirm approval controls submit the displayed operation's key once, become disabled while loading, and reject stale or cross-operation keys.
3. Refresh/reopen the same thread while an approval is pending and verify the draft remains; verify a second thread cannot see it.
4. Confirm public cards never show contact details, confirmation keys, snapshots, or checkpoint internals.
5. Check keyboard labels, visible focus, responsive cards, and the existing French café typography/colours at mobile and desktop widths.
6. Verify the existing menu and order pages still work and Streamlit shows reservation results without breaking ordering.

## Defects and acceptance status

No reproducible application defect was found during R6; no application code was changed. Deterministic reservation acceptance criteria and regression suites pass. Real-model behavior is measurable but not perfect (one menu-intent miss), LangSmith verification is blocked by credentials/quota, and browser acceptance remains manual/unverified.
