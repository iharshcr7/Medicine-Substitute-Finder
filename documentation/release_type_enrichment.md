# Release-type enrichment

## Source investigation (December 2026)

Live web search was unavailable in this environment; the sources below were
checked by direct access where possible and are otherwise marked unverified.

| Source | URL | Data availability | Licence / restrictions | Explicit release type? | Medicine-level identifiers? |
|---|---|---|---|---|---|
| CDSCO (regulator) | https://cdsco.gov.in | Public website; prescribing information and approvals are individual documents/pages | Government of India site; bulk-reuse terms not reviewed | No structured field. Package inserts may state it, but they are PDFs | No product identifier comparable to `source_product_id` |
| Drugs@CDSCO | https://cdscoonline.gov.in/CDSCO/cdscoDrugs | Searchable approvals portal by year/month/drug type; no documented public API or bulk export found | Government of India portal | No. Approval-oriented fields only | Drug name/applicant only |
| Indian Pharmacopoeia Commission | https://ipc.gov.in | Unreachable during this investigation; pharmacopoeial publications are subscription-based | Copyrighted publications | Monographs describe dosage forms, not brand products | None for Indian brand products |
| NPPA | https://nppa.gov.in | Public price ceilings and DPCO schedules (not re-checked live) | Government publication | No: pricing only | Brand names, no composition-level key |
| Manufacturer documentation | Various | Package inserts and product pages | No reuse licence, no machine-readable feed | Sometimes stated in prose | None shared across manufacturers |
| International databases (RxNorm, openFDA, EMA) | Various | Structured dose forms (e.g. extended-release tablet) | Open licences | Yes, for their markets | No Indian brand mapping; cross-mapping would be unsafe |
| Existing Revooda dataset | `datasets/raw/indian_pharmaceutical_products_clean.csv` | Already imported | Project dataset | No release column (15 columns, none release-related) | Yes (`product_id`) |

**Conclusion:** no trustworthy, machine-readable source with Indian
medicine-level identifiers and explicit release-type documentation is
available. Production `release_type` therefore stays `unspecified`; nothing is
guessed or inferred from brand names, strengths, dosage forms or manufacturers.

## Pipeline

`backend/app/services/release_type_enrichment_service.py`
CLI: `scripts/enrich_release_types.py`

### Input format

A CSV with these columns:

```
source_record_id, brand_name, manufacturer, dosage_form,
active_ingredients, release_term, source_name, source_url, evidence
```

`active_ingredients` uses the same Python-repr list as the Revooda dataset
(`[{'name': ..., 'strength': ..., 'full_description': ...}]`), parsed with the
existing audit parser and the existing strength normalizer.

### Release-term classification

Only explicit terminology is mapped; everything else stays `unspecified` and
the original term is preserved in the report.

| Source term | Canonical value |
|---|---|
| immediate release, IR | `immediate_release` |
| extended release, ER, XR, XL, prolonged release | `extended_release` |
| delayed release, DR | `delayed_release` |
| modified release, MR, sustained release, SR, controlled release, CR | `modified_release` |
| unspecified, unknown, anything else | `unspecified` |

### Record matching

A source record matches a medicine only when **all** of these match exactly
after normalization (lowercase, trimmed, repeated whitespace collapsed):

- brand name,
- manufacturer name,
- dosage form,
- complete ingredient composition with strengths, units and concentration
  denominators (order-independent multiset).

Name-only or fuzzy matches are never accepted. Multiple exact matches are
ambiguous and go to manual review. Sources that disagree about one medicine are
reported as conflicts. Existing stated release types are never overwritten.

### Report sections

`verified_candidates`, `already_verified`, `conflicts_with_existing`,
`conflicting_sources`, `ambiguous_matches`, `no_release_information`,
`unmatched_source_records`, `invalid_source_records`, plus duplicate counts,
release-term counts and the matching policy.

### Database changes

None. `medicines.release_type` is `VARCHAR(50)` and already represents every
canonical value. Provenance and evidence live in the deterministic JSON review
report; no apply step exists until an approved source and conflict-resolution
process are in place.

### Usage

```
python scripts/enrich_release_types.py --source path/to/release_source.csv \
    --report datasets/reports/release_type_enrichment_report.json
```

The command is review-only and prints that the database was not modified.

### Tests

`tests/test_release_type_enrichment.py` covers explicit immediate, extended and
delayed evidence, missing release information, ambiguous evidence, conflicting
sources, manufacturer mismatch, ingredient composition mismatch, strength
mismatch, duplicate source records, idempotent reruns, preservation of existing
verified values, and invalid source records.
