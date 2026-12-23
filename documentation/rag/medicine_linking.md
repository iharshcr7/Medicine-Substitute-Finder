# Medicine linking

Linking a document to a medicine is a separate human decision from approving
the document. No link is created or approved automatically.

## Link types

| Type | Requires | Evidence meaning |
|---|---|---|
| `product_level` | Brand, manufacturer, dosage form, complete composition, strengths, denominators, India-compatible jurisdiction | Applies to that specific product |
| `composition_group` | Complete composition, strengths, denominators, dosage form | Applies to the composition, not a brand |
| `ingredient_level` | At least one shared ingredient | General ingredient context only |

Approving a link never changes the document's verification status, and one
approved product link does not make the whole document product-specific in the
audit trail; eligibility reports the evidence scopes separately.

## Deterministic matching conditions

All comparisons are exact after normalization (lowercase, trimmed, repeated
whitespace collapsed):

- ingredient names: no synonyms, no fuzzy matching;
- strengths: `strength_value`, `strength_unit`, `denominator_value`,
  `denominator_unit` must all be equal;
- dosage form: exact standardized name;
- brand and manufacturer: exact for product-level links;
- jurisdiction: product-level links require an India-compatible country or
  jurisdiction.

Release type is never inferred, and no release-type comparison is used to
create links. International documents (US-FDA, EMA, etc.) are rejected for
product-level links to the Indian catalogue.

## Link states

`pending_review` → `approved` / `rejected`; `approved` → `revoked`.

A partial unique index allows one active (`pending_review` or `approved`) link
per document + medicine while preserving rejected/revoked history. A new
proposal is allowed after rejection or revocation.

The document's `link_status` is a rollup of approved links
(`product_level` > `composition_group` > `ingredient_level` > `unlinked`), and
`linked_medicine_ids` caches the approved medicine IDs. The relational link
table is authoritative.

## Manual review cases

- Multiple medicines share the same identity fields.
- Structured strength evidence is missing (plain ingredient names only).
- Source and medicine disagree on any identity field.
- Jurisdiction is unverified or international.

## Endpoints

| Method | Path |
|---|---|
| GET | `/api/v1/rag/documents/{id}/medicine-links` |
| GET | `/api/v1/rag/documents/{id}/medicine-candidates?q=` |
| POST | `/api/v1/rag/documents/{id}/medicine-links` |
| POST | `.../medicine-links/{link_id}/approve` |
| POST | `.../medicine-links/{link_id}/reject` |
| POST | `.../medicine-links/{link_id}/revoke` |

Candidate discovery uses the existing catalogue search; it is only for finding
records. Link creation itself is strict and never fuzzy.
