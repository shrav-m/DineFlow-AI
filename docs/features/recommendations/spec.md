# AI Food Recommendations — Metadata Specification

## Scope

Feature 2 adds grounded food recommendations over the canonical menu. F2.2 establishes
only the metadata contract and demonstration data. Ranking, embeddings, conversational
recommendations, and UI integration are later milestones.

The recommendation layer must never invent menu items, prices, availability, ingredients,
allergens, dietary safety, or pairings. Existing menu IDs, prices, descriptions,
availability flags, order history, and reservation behavior remain authoritative and
unchanged.

## Hard constraints

The following constraints remove candidates before ranking:

- The menu item is currently available.
- Verified dietary restrictions match the request.
- Verified allergen exclusions are respected.
- The requested budget is respected.
- Pairing references resolve to existing canonical menu item IDs.

Missing or unknown dietary/allergen metadata is not evidence of safety. A recommendation
must disclose when a requested constraint cannot be verified. Budget defaults to the total
requested meal cost; ambiguous per-person/per-dish budgets require clarification.

## Soft preferences

Taste tags, texture tags, spice level, category preference, semantic food language, and
pairing affinity are ranking signals only. They cannot override a hard constraint.

## Metadata contract

`menu_item_metadata` has one row per menu item:

| Field | Representation | Rule |
| --- | --- | --- |
| `menu_item_id` | FK to `menu_items.id` | Stable canonical identity; primary key |
| `ingredients_json` | JSON string array | Curated ingredient terms; empty means not supplied |
| `dietary_json` | JSON object | `{status, values}` where status is `known`, `unknown`, or `synthetic` |
| `allergens_json` | JSON object | `{status, values}`; unknown is never treated as safe |
| `taste_tags_json` | JSON string array | Ranking-only tags |
| `texture_tags_json` | JSON string array | Ranking-only tags |
| `spice_level` | `unknown`, `mild`, `medium`, or `hot` | Ranking signal; unknown remains unknown |
| `metadata_status` | `verified`, `synthetic`, or `unknown` | Overall trust state |
| `provenance` | `restaurant_verified`, `synthetic_demo`, or `unknown` | Human-readable provenance |

`menu_item_pairings` stores directed relationships using `menu_item_id` and
`paired_menu_item_id`, both foreign keys to `menu_items`. Pairings carry a relationship
label and the same provenance/status distinction. Self-pairings are rejected.

The initial 15 records use `metadata_status=synthetic` and
`provenance=synthetic_demo`. They are demonstration metadata, not restaurant-certified
allergen or dietary information.

## Compatibility and privacy

Schema initialization is idempotent and additive. Existing menu/order rows and IDs are
preserved. Existing `/menu`, `/menu/query`, order APIs, LangChain tools, LangGraph flows,
LangFlow flows, Streamlit pages, and Next.js interfaces remain backward compatible in F2.2.
No nutrition, calorie, user-profile, or persistent preference data is introduced.

## Future recommendation architecture

Later milestones may combine deterministic lexical retrieval with optional local embedding
retrieval. Hard constraints always run against SQLite metadata first; embeddings can only
rank the surviving canonical candidates. A recommendation response must expose item IDs,
canonical names/prices, availability, matched soft signals, and any unknown/uncertainty
notice before an existing explicit order-confirmation flow is used.

## Acceptance criteria for F2.2

1. Fresh and upgraded databases create the metadata and pairing tables without data loss.
2. All 15 seeded menu items have idempotently seeded synthetic demonstration metadata.
3. Invalid JSON shapes, statuses, spice values, provenance values, and pairing references
   are rejected.
4. Unknown dietary/allergen state is stored explicitly and is not interpreted as safe.
5. Correct Unicode descriptions are persisted and retrieved.
6. Existing menu and order tests remain green.
