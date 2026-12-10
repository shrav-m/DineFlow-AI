# AI Food Recommendations — Implementation Plan

## Guardrails

- Keep recommendation rules deterministic and separate from prompts and UI code.
- Do not infer allergy safety from descriptions or missing fields.
- Keep LangChain, LangGraph, LangFlow, FastAPI, Streamlit, and Next.js integrations
  read-only until an existing explicit order confirmation is invoked.
- Do not add a vector database or embedding dependency without a later approved milestone.

## Milestones

### F2.1 — Product intent and codebase exploration (complete)

Profile the 15-item menu, existing query tools, graph state, LangFlow components, tests,
dependencies, and available retrieval infrastructure.

### F2.2 — Menu enrichment and metadata (current)

Add the additive SQLite metadata contract, validation, synthetic demonstration seed data,
pairing foreign keys, provenance, explicit unknown handling, and Unicode corrections.

### F2.3 — Deterministic lexical retrieval and hybrid candidate service

Build a small recommendation service that applies availability, dietary/allergen, and
budget hard constraints before ranking lexical taste/texture/category matches. Define
stable tie-breaking and total-meal budget semantics. Add focused unit and API tests.

### F2.4 — Optional local embedding retrieval

Evaluate Ollama embeddings only if the local model and latency are acceptable. Store model
version and vectors in a minimal SQLite table or a rebuildable local artifact. Embeddings
remain ranking hints and cannot bypass metadata filters. No external vector database.

### F2.5 — Hybrid ranking and deterministic explanations

Combine lexical and optional embedding scores with explicit weights. Return canonical item
IDs, prices, availability, matched signals, provenance, and uncertainty notices. Add
pairing and multi-course composition rules using canonical IDs only.

### F2.6 — LangChain integration

Expose a narrow read-only recommendation tool alongside `query_menu`. Structured model
output proposes preference fields; the service validates and retrieves candidates. Preserve
existing menu-tool behavior and refusal boundaries.

### F2.7 — LangGraph conversational workflow

Add recommendation intent/state, multi-turn clarification, contextual follow-ups, and
thread isolation. Keep recommendation drafts separate from order drafts and require the
existing order confirmation before any write.

### F2.8 — LangFlow integration

Reuse the deterministic recommendation API/tool and grounded renderer. Extend intent
guarding only where necessary, retaining menu-only write boundaries.

### F2.9 — FastAPI, Streamlit, and Next.js integration

Add typed read-only recommendation contracts and responsive loading, empty, unavailable,
clarification, and grounded-success states. Allow selected canonical items to flow into
the existing order cart without changing order authority.

### F2.10 — Evaluation and regression handoff

Create cases for dietary/allergen unknowns, budgets, semantic preferences, pairings,
multi-course meals, follow-ups, availability changes, hallucination resistance, and order
handoff. Measure grounding, hard-constraint violations, latency, and model behavior.

## Likely files

F2.2 creates or modifies:

- `src/dineflow/db.py`
- `src/dineflow/recommendation_metadata.py`
- `src/dineflow/seed.py`
- `tests/test_recommendation_metadata.py`
- `docs/features/recommendations/spec.md`
- `docs/features/recommendations/plan.md`

Later milestones may modify the recommendation service, menu query/tool modules,
`graph_service.py`, `api.py`, Streamlit, frontend types/components, LangFlow components,
and evaluation assets.
