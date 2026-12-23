# Admin workflow

Admin area: `/admin` (React). All calls go to the existing FastAPI backend;
the backend enforces every role check.

## Login

1. Open `/admin/login`.
2. Enter the account email and password.
3. The backend returns a short-lived bearer token and the user record.
4. The token is stored in `sessionStorage` and expires automatically.
5. Log out from the header clears the session.

There is no public registration; accounts are created by an administrator
(see `admin_authentication.md`).

## Document inspection

- `/admin/documents` lists registered documents with filters (extraction,
  review, link status, country, source category) and pagination.
- `/admin/documents/:documentId` shows metadata, extraction pages (including
  OCR-required pages and page text), medicine links, chunk versions and audit
  history.

## Licensing review

In the document page, the licensing form records:

- licence status: `approved`, `restricted`, `rejected`, `permission_required`
- evidence reference
- supporting URL (optional)
- reason

No approval is inferred from a domain, government branding, filename or PDF
metadata. Only `approved` unblocks document approval and retrieval
eligibility.

## Source verification

The source form explicitly confirms source authenticity, source category,
country, jurisdiction and classification (`product_specific` or
`general_safety`). The values are stored on the document and in the audit
metadata.

## Document approval

The review-decision form supports submit, approve, reject, request changes and
(admin only) revoke. Approval requires:

- usable extraction (partial extraction needs the acknowledgement checkbox),
- verified source and jurisdiction,
- approved licence,
- complete metadata.

Revocation deactivates generated chunks.

## Medicine linking

1. Search the catalogue from the link panel.
2. Select one candidate.
3. Choose `product_level`, `composition_group` or `ingredient_level` and give a
   reason.
4. The backend validates exact brand/manufacturer/composition/strength/
   denominator/dosage-form agreement (India jurisdiction for product level).
   Fuzzy matches are rejected.
5. Approve, reject or revoke the proposed link with a reason.

Ingredient-level links never count as product-specific evidence.

## Chunk inspection

- Generate a chunk version with target/overlap tokens and a reason.
- The chunk table shows version, index, page, section/type, token count,
  active flag, content hash and text preview.
- Regeneration deactivates the previous version; history is preserved.

## Audit history

The timeline shows every review event with actor email, actor role, action,
previous/new state, reason, timestamp and metadata. Records are append-only.

## Routes

| Route | Access |
|---|---|
| `/admin/login` | Public |
| `/admin` | Any authenticated role |
| `/admin/documents` | Any authenticated role |
| `/admin/documents/:documentId` | Any authenticated role (actions role-gated) |
| `/admin/reviewers` | Admin only |

Client-side route checks are convenience only; the API enforces authorization.
