# Source acquisition and licensing validation

## Purpose

Validate the document lifecycle with a genuine, legally reusable
medicine-information document. This investigation found no document whose
reuse permission is clear enough for the intended processing and storage, so no
genuine document was acquired or approved.

## Sources investigated

| Source | URL | Jurisdiction | Document types | Access | Reuse assessment |
|---|---|---|---|---|---|
| CDSCO | https://cdsco.gov.in | India (CDSCO-DCGI) | Notices, approvals, prescribing-information pages, alerts | Website, PDFs | Publicly accessible, but no explicit bulk-reuse licence was found. **Permission required / unverified.** |
| Drugs@CDSCO | https://cdscoonline.gov.in/CDSCO/cdscoDrugs | India | Approval listings (year/month/drug type) | Web form | No documented API or bulk export; approval metadata only. **Not a label source.** |
| Indian Pharmacopoeia Commission | https://ipc.gov.in | India | Pharmacopoeial publications | Subscription | Copyrighted, and unreachable from this environment. **Permission required.** |
| NPPA | https://nppa.gov.in | India | Price ceilings | Website | Pricing only; no release/label content. **Not a label source.** |
| Manufacturer package inserts | No central repository | India | Product inserts | Manufacturer channels | Copyrighted, no reuse licence, no machine-readable identifiers. **Permission required.** |
| DailyMed | https://dailymed.nlm.nih.gov/dailymed/ | United States (FDA/NLM) | SPL labels (uses, warnings, precautions, contraindications, storage) | Web services, bulk download | Manufacturer-submitted labeling under NLM terms; reuse is not clearly public domain. **Permission required for redistribution; local processing terms unverified.** |
| openFDA | https://open.fda.gov/apis/drug/ | United States (FDA) | Labeling, NDC, adverse events, recalls | REST API | Published by the FDA for public use, but the data is JSON, not a PDF document. **Not usable as a PDF through this pipeline.** |
| FDA Drugs@FDA | https://www.fda.gov/drugs/drug-approvals-and-databases/drugsfda | United States | Approval packages and labels | Website | US government content; the URL was unreachable during this investigation. **Unverified.** |
| EMA | https://www.ema.europa.eu/en/medicines | European Union | Product information, EPARs, leaflets | Web, Excel downloads | EMA copyright and reuse conditions apply. **Permission/conditions required.** |
| RxNorm | https://www.nlm.nih.gov/research/umls/rxnorm/ | United States | Normalized drug vocabulary | API, files | UMLS/NLM terms; it is a vocabulary, not a document. **Not a label source.** |

## Licensing evidence

No candidate document had a documented, unambiguous reuse permission that
covers downloading, local processing, storage and later retrieval:

- Public accessibility is not a licence.
- Government branding is not a licence (CDSCO, FDA, EMA terms differ).
- API access is not unrestricted content reuse (DailyMed/EMA/RxNorm terms).
- US labels are jurisdiction-bound and cannot be treated as Indian
  product-specific evidence.

## Selected document

**None.** No genuine document was selected, downloaded, hashed or approved.

- SHA-256: not applicable.
- Registry document ID: not applicable.

## Acquisition outcome

Blocked by source licensing and availability. To avoid fabricating evidence,
no document was marked as genuine or approved.

For technical validation only, the automated tests use clearly labelled
synthetic PDFs generated at test time. They exercise authentication,
authorization, review transitions, linking, chunking and eligibility against a
disposable test database. Synthetic material is never presented as medical
evidence and never marked production-approved.

## Ready for a user-provided document

The pipeline is ready for a licensed document:

1. Upload it through `POST /api/v1/rag/documents` (authenticated).
2. Record source, jurisdiction, ingredients and licence information.
3. Verify source and licensing in the admin interface.
4. Approve, link medicines where identity is proven, and generate chunks.

## Limitations

- No genuine document was processed end-to-end in this step.
- Indian product-specific machine-readable sources remain unavailable.
- Reuse terms for CDSCO/DailyMed/EMA content require legal review before any
  production ingestion.
