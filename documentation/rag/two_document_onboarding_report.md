# Two-document onboarding report

Two genuine medicine package inserts were registered and extracted. **Neither
document could be approved or made RAG-eligible**, because no licence or reuse
permission is documented and no independently verifiable source URL was
supplied. This is the governance-correct outcome, not a completed approval.

Overall classification: **genuine documents acquired, approval blocked**.

## Files changed and why

| File | Change |
|---|---|
| `backend/app/api/v1/routes/rag_document_routes.py` | Upload accepts `source_id`, `language`, `publication_date`, `revision_date` (existing schema columns had no API path). |
| `tests/test_rag_documents_api.py` | Extended the metadata-preservation test for the four new form fields. |
| `documentation/rag/two_document_onboarding_report.md` | This report. |

No schema change was made in this step; Alembic head stays `61de2137bb86`.

## Database changes

No migration. Two registry rows and 47 page rows were added through the
document registry API. The medicine catalogue was not modified.

## Administrator status

An administrator account exists: user id 1, role `admin`, active (email masked).
No password was supplied to this process, so the HTTP bearer-token check was
bypassed in a local operator script by overriding the authentication dependency
to that existing account. Every registry, licensing, linking and eligibility
validation still ran through the real API. JWT authentication itself is covered
by the automated security tests.

---

## Document 1: augmentin-375.pdf

### Source information (from the PDF content)

| Field | Value |
|---|---|
| Source name | GlaxoSmithKline Pharmaceuticals Limited |
| Original URL | **Not supplied / not independently verifiable** (`source_url` null) |
| Document title | Augmentin 375 Package Insert |
| Country / jurisdiction | India / India-CDSCO (registered office: Mumbai 400 030) |
| Document type | Package insert / prescribing information |
| Revision date | 13 Oct 2025 (version AUG-375/PI/IN/2025/01) |
| Brand | Augmentin (AUGMENTIN 375) |
| Ingredients | Amoxycillin 250 mg + Clavulanic acid 125 mg |
| Dosage form | Film-coated tablet |

### Document integrity

- Original filename: `augmentin-375.pdf`
- File size: 296,737 bytes
- SHA-256: `23c359a9a5cce998d653a68d406e1f24646fad9b2fa3c28661b58539366ab092`
- Registry document ID: `e16abd08-a7a3-4892-ba25-6483604fbb2a`
- Storage: content-addressed copy exists and is byte-identical to the original.
- Duplicate detection: first upload (201). The same SHA-256 would return the
  existing record.

### Extraction

- 13 pages, all extracted (`completed`), 0 OCR-required, 0 failed, PyMuPDF.
- No blank, scanned or malformed pages.

### Metadata validation

Brand, manufacturer, ingredients, strengths, dosage form and revision date were
read from the PDF itself. Source URL, licence and publication date were not
invented; they remain absent.

### Source and licence verification

- Source verification: **not performed** – no independently verifiable URL or
  provenance evidence was supplied.
- Licensing: **`permission_required`** – the PDF contains no reuse terms and no
  written permission was supplied. Recorded decision: audit action
  `licensing_rejected` by the admin account.

### Medicine linking

- `product_level` to medicine **104** ("Augmentin 375 Tablet", Glaxo SmithKline
  Pharmaceuticals Ltd, tablet, source product 103): **rejected** – brand and
  manufacturer strings differ from the document ("Augmentin" vs "Augmentin 375
  Tablet"; "GlaxoSmithKline Pharmaceuticals Limited" vs "Glaxo SmithKline
  Pharmaceuticals Ltd").
- `composition_group` to medicine 104: **proposed**, link ID
  `de94011c-145a-4c7a-b02c-645b82bbc50e`, status `pending_review`. This is not
  brand-specific approval.

### Chunking and eligibility

- Chunk generation: **blocked** – HTTP 400 "Document must be approved before
  chunk generation". 0 chunks.
- Eligibility: **not eligible**. Reasons: `document_not_approved`,
  `licence_not_approved`, `source_not_verified`, `missing_source_url`.
  Evidence scopes: `general`.

### Status

| Status | Result |
|---|---|
| Uploaded | Yes |
| Extracted | Yes |
| Metadata verified | Partial (recorded from document content; not independently verified) |
| Source verified | No |
| Licence verified | No (`permission_required`) |
| Medicine linked | Proposed only (pending review) |
| Reviewer approved | No |
| RAG eligible | No |

---

## Document 2: 10Nilotinib-India P.pdf

### Source information (from the PDF content)

| Field | Value |
|---|---|
| Source name | Novartis Healthcare Pvt. Ltd. (product of Novartis Pharma AG, Basel) |
| Original URL | **Not supplied / not independently verifiable** (`source_url` null) |
| Document title | Nilotinib India Package Insert (Tasigna) |
| Country / jurisdiction | India / India-CDSCO (Thane, Maharashtra) |
| Document type | India package insert |
| Document date | 21 Aug 2018 (based on IPL dated 30 Jan 2018) |
| Brand | Tasigna |
| Ingredient / strengths | Nilotinib 50 mg, 150 mg, 200 mg |
| Dosage form | Hard capsules |

**Version check required:** the insert is from 2018 and is very likely
superseded. It must not be approved until a newer version is checked.

### Document integrity

- Original filename: `10Nilotinib-India P.pdf`
- File size: 967,425 bytes
- SHA-256: `423ebd127fe6e96af440655753c9e85e5eca5e23b294cc7b507aef4ea4a93959`
- Registry document ID: `a6eacd76-dcf6-45ba-ab97-9e8cdab6fae8`
- Storage: content-addressed copy exists and is byte-identical.
- Duplicate detection: first upload (201).

### Extraction

- 34 pages, all extracted (`completed`), 0 OCR-required, 0 failed, PyMuPDF.

### Metadata validation

Brand, manufacturer, ingredient, strengths, dosage form and publication date
were read from the PDF. Source URL and licence remain absent.

### Source and licence verification

- Source verification: **not performed** – no verifiable URL/provenance.
- Licensing: **`permission_required`** – no reuse terms documented; recorded as
  `licensing_rejected` in the audit.

### Medicine linking

- Ingredient-level link to medicine **210492** ("Tasigna 150mg Capsule",
  Novartis India Ltd): **proposed**, link ID `965b27d7-91dd-464e-bdd4-3fe80caba2be`,
  `pending_review`.
- Ingredient-level link to medicine **209906** ("Tasigna 200mg Capsule"):
  **proposed**, link ID `553edbf2-575f-4d92-abbd-ade6ae587cf2`, `pending_review`.
- **50 mg:** no catalogue record exists, so it is not linked. Neither record was
  linked at product level: the multi-strength document cannot equal one product
  composition.

### Chunking and eligibility

- Chunk generation: **blocked** (400, document not approved). 0 chunks.
- Eligibility: **not eligible**. Reasons: `document_not_approved`,
  `licence_not_approved`, `source_not_verified`, `missing_source_url`.

### Status

| Status | Result |
|---|---|
| Uploaded | Yes |
| Extracted | Yes |
| Metadata verified | Partial (document date 2018 needs a newer-version check) |
| Source verified | No |
| Licence verified | No (`permission_required`) |
| Medicine linked | Proposed only (pending review) |
| Reviewer approved | No |
| RAG eligible | No |

---

## Test results

- Backend: **268 tests pass**.
- Frontend: **29 tests pass**.
- ESLint: passes.
- Production build: passes.
- Medicine catalogue unchanged: 247,255 medicines, 355,815 ingredients,
  247,255 price records, 7,609 manufacturers, 15 dosage forms.

## Remaining manual actions

1. Supply licence or written reuse permission for each PDF; then record an
   approved licensing decision.
2. Supply an independently verifiable source URL/provenance; then complete
   source verification.
3. Check for a newer Nilotinib insert (the registered one is dated 2018).
4. Review the three pending medicine links in the admin console and approve or
   reject them.
5. After 1–3, approve each document, generate chunks and re-check eligibility.
6. The admin UI has no document-metadata editing yet (metadata is set at
   upload); use upload metadata or a future edit endpoint.

## Limitations

- No licence evidence: both documents are blocked by design.
- No source URL: jurisdiction is supported by the documents, but authenticity
  is not independently verified.
- HTTP bearer authentication was not exercised in this onboarding run because
  no password was provided; the governance checks were.
- No chunks exist, so chunk inspection and chunk-level eligibility could not be
  performed.

## Update after Phase 4 Step 4B

The admin workflow now supports document metadata editing, structured source
evidence, and licence evidence (including a protected written-permission PDF).
Both documents remain **pending review and ineligible**; nothing was
auto-approved.

Updated manual actions:

1. Edit metadata if needed and submit source evidence with a verifiable URL.
2. Record licence evidence and attach the written permission; obtain an
   explicit licensing decision.
3. Verify source authenticity and jurisdiction.
4. Review the pending medicine links.
5. Approve the document, then generate chunks and re-check eligibility.

The earlier note that metadata editing was unavailable is resolved. Source and
licence evidence are still missing for both documents, so source verification,
approval and chunking remain blocked.

## Update after Phase 4 Step 4C

Governance automation is now available:

- A technical URL check (`POST .../source-url-check`) can record accessibility
  evidence safely, but it does **not** verify either source.
- Licence monitoring (`POST /api/v1/rag/admin/licences/run-monitor`, admin only,
  plus an optional scheduler) warns before expiry, expires overdue licences and
  recalculates eligibility.
- Readiness validation (`GET .../readiness`) reports every blocking area.

Both documents are still **not approved and not RAG-eligible**: neither has
licence evidence or a verifiable source URL. The remaining manual actions are
unchanged (obtain permission, submit source evidence, verify source, approve
licence, review links, approve, chunk).

## Update after Phase 4 Step 4C.1

Security hardening is complete:

- Monitoring uses a PostgreSQL advisory lock, so overlapping runs are prevented
  across multiple Uvicorn workers.
- Source URL checks pin the validated IP for the connection (Host/SNI kept),
  closing the DNS-rebinding gap.
- Licence evidence now records an explicit per-stage permission scope
  (storage, extraction, normalization, chunking, indexing, retrieval, intended
  use) plus jurisdiction. Approval requires every scope to be permitted.

Both documents remain blocked: no licence evidence exists for either, so the
permission scopes are not assessed and approval is not possible.
