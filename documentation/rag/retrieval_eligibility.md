# Retrieval eligibility

Central rules in `backend/app/services/rag_eligibility_service.py`.
No retrieval endpoint is exposed in this phase; this only decides what would be
allowed.

## Document eligibility

A document is eligible only when **all** hold:

1. `verification_status = approved` (rejected/revoked are explicitly ineligible),
2. `licence_status = approved`,
3. `source_verification_status = verified`,
4. country and jurisdiction are recorded,
5. `source_url` is present,
6. extraction is `completed` (or `partial` with an explicit approval that
   acknowledged the limitations).

## Chunk eligibility

A chunk is eligible only when:

1. its document is eligible,
2. `is_active` is true,
3. its page exists, belongs to the same document, has the same page number and
   was extracted successfully (`completed`, not `ocr_required`),
4. `content_hash` is a valid 64-character hash that matches the stored text,
5. provenance fields (token count, section type, page ID) are present.

## Medicine links and evidence scope

Document approval and link approval are independent. Evidence scopes:

| Approved links | Scope |
|---|---|
| none | `general` (general safety information only) |
| `ingredient_level` | `ingredient_level` |
| `composition_group` | `composition_group` |
| `product_level` | `product_specific` |

An ingredient-level link can never satisfy product-level eligibility. A
document with one approved product link is not automatically product-specific
for all of its content; the scopes are reported alongside the document.

## Licensing requirements

`approved` is the only licence state that permits eligibility. `restricted`,
`permission_required`, `rejected` and `unreviewed` all block it. Licensing is a
human decision with evidence; it is never inferred from a domain, government
branding, filename or PDF metadata.

## Revocation behavior

Revoking an approved document sets it to `revoked` and deactivates all its
active chunks. Since eligibility requires both an approved document and an
active chunk, revoked content becomes ineligible immediately while the audit
history and old chunk versions remain stored.
