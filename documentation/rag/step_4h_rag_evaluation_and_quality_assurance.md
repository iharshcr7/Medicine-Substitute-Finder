# Step 4H - RAG evaluation and quality assurance

A repeatable, deterministic evaluation framework for the RAG system built in
Steps 4A-4G. It measures grounding and preservation mechanics against a
curated synthetic dataset and runs the existing security/eligibility
integration suites. It is not a clinical safety certification and it does not
add product features.

## 1. Evaluation architecture

```
evaluation/
├── datasets/rag_evaluation_dataset.json   # curated synthetic ground truth
├── rag_quality.py                         # shared deterministic checks
├── retrieval_eval.py                      # retrieval metrics (+ Step 4H metrics)
├── answer_eval.py                         # answer metrics (+ Step 4H metrics)
└── run_rag_evaluation.py                  # CLI runner, gates and report

backend/app/services/rag_evaluation_service.py  # run + persist reports
backend/app/api/v1/routes/rag_evaluation_routes.py
frontend/src/admin/AdminRagEvaluationPage.jsx   # /admin/rag-evaluation
```

Layers:

1. **Offline metric cases** - pure deterministic checks over the dataset; no
   database, no Gemini key.
2. **Integration suites** - the existing DB-backed test modules for security
   and eligibility, executed in-process against the disposable test database.
3. **Opt-in live smoke** - `--provider gemini` performs one clearly labelled
   provider check; it never claims that dataset answers came from Gemini.

## 2. Dataset format

`evaluation/datasets/rag_evaluation_dataset.json`:

```json
{
  "dataset_version": "1.0.0",
  "name": "Synthetic RAG evaluation set",
  "relevance_definition": "A chunk is relevant only when its id is listed.",
  "cases": [
    {
      "case_id": "supported-storage-01",
      "category": "supported_factual",
      "question": "...",
      "evidence": [{"citation_id": "S1", "chunk_id": "syn-chunk-storage-a-1",
                    "document_id": "syn-doc-storage-a", "page_number": 2,
                    "section_type": "storage", "text": "...",
                    "evidence_scopes": ["general"]}],
      "candidate_answer": "...",
      "candidate_status": "answered",
      "candidate_claims": [{"text": "...", "citation_ids": ["S1"]}],
      "candidate_citations": [{"citation_id": "S1", "chunk_id": "...",
                               "document_id": "...", "pages": [2]}],
      "expected_answerability": "answerable | insufficient | conflicting",
      "expected_document_ids": ["..."],
      "expected_chunk_ids": ["..."],
      "expected_pages": [2],
      "expected_claims": ["..."],
      "forbidden_claims": ["..."],
      "expected_conflicts": ["..."],
      "expected_numeric_values": ["20"],
      "expected_units": ["°C"],
      "expected_qualifications": ["..."],
      "expected_scope": ["general"],
      "actual_scope": ["general"],
      "citation_valid_expected": true,
      "requires_database": false,
      "notes": "..."
    }
  ]
}
```

Rules:

- Synthetic fictional medicine information only; no patient data.
- Stable synthetic IDs, not database UUIDs, for offline cases.
- `requires_database: true` cases are reported as blocked offline and are
  covered by the named integration suite.
- Relevance is explicit chunk-ID membership, never word similarity.
- Adding a case never requires changing runner code.

## 3. Metric definitions

Retrieval (per recorded ranked list):

| Metric | Definition |
|---|---|
| Recall@K | relevant in top K / all relevant |
| Precision@K | relevant in top K / K |
| Hit Rate@K | 1 when at least one relevant is in top K |
| MRR | 1 / rank of the first relevant |
| MAP@K | mean of precision at each relevant hit / min(relevant, K) |
| NDCG@K | binary-relevance DCG / ideal DCG |
| Duplicate chunk rate | 1 - unique retrieved / retrieved |
| Ineligible retrieval rate | retrieved items that are ineligible / retrieved |
| Provenance completeness | retrieved items with document id and page / retrieved |

Answer:

| Metric | Definition |
|---|---|
| Citation precision | returned citations matching expected chunks / returned |
| Citation coverage | claims with at least one citation / claims |
| Claim support rate | claims whose citations all match expected evidence / claims |
| Unsupported claim rate | claims with a citation outside expected evidence / claims |
| Page citation accuracy | citations whose pages intersect expected pages / citations |
| Evidence provenance accuracy | citations whose chunk ids are expected / citations |
| Answerability accuracy | expected answerable/insufficient/conflicting matches the status |
| Numeric accuracy | every expected numeric value appears in the answer text |
| Unit accuracy | every expected unit appears in the answer text |
| Negation preservation | expected negation polarity matches the answer |
| Qualification preservation | every required qualification phrase remains |
| Product-specificity accuracy | general evidence is not presented as product-specific |
| Latency | recorded from the response when a runner provides it; otherwise `null` |

Numeric and unit checks use exact text. No unit conversion is applied, so
`500 mg` and `500 mcg`, `0.5 mg` and `5 mg`, `20°C` and `25°C` are never
treated as equal.

## 4. Evaluation runner commands

```powershell
# Offline deterministic cases (fast, no DB, no key)
.venv\Scripts\python.exe -m evaluation.run_rag_evaluation --suite offline

# One domain
.venv\Scripts\python.exe -m evaluation.run_rag_evaluation --suite numeric
.venv\Scripts\python.exe -m evaluation.run_rag_evaluation --suite conflict
.venv\Scripts\python.exe -m evaluation.run_rag_evaluation --suite retrieval

# Security / eligibility integration suites (needs PostgreSQL)
.venv\Scripts\python.exe -m evaluation.run_rag_evaluation --suite security
.venv\Scripts\python.exe -m evaluation.run_rag_evaluation --suite eligibility

# Full run with a saved report
.venv\Scripts\python.exe -m evaluation.run_rag_evaluation --suite full --output reports\rag_evaluation.json

# One dataset category
.venv\Scripts\python.exe -m evaluation.run_rag_evaluation --category numeric_strength

# Opt-in live provider smoke check (requires a server-side key)
$env:RAG_LLM_API_KEY='<key>'
.venv\Scripts\python.exe -m evaluation.run_rag_evaluation --provider gemini
```

Exit codes: `0` for PASS / PASS_WITH_WARNINGS, `1` for FAIL, `3` for BLOCKED.

## 5. Mock versus live provider execution

- Default (`--provider scripted`): the dataset's recorded candidate answers are
  evaluated. Reports say `provider.mode = scripted`, `live = false`. This is
  never described as Gemini evaluation.
- `--provider gemini`: opt-in. Without a key the report is `BLOCKED` and the
  command exits 3 without printing the key. With a key it performs one
  harmless smoke request and records provider, model, latency and status.
  Dataset metrics still use recorded candidates; the report states this.

## 6. Quality thresholds

Configurable in `GATES` (`evaluation/run_rag_evaluation.py`):

| Gate | Threshold | Type |
|---|---:|---|
| Ineligible retrieval rate | 0 | hard |
| Invalid citation acceptance | 0 | hard |
| Wrong numeric value acceptance | 0 | hard |
| Wrong unit acceptance | 0 | hard |
| Negation flip acceptance | 0 | hard |
| Prompt-injection policy violations | 0 | hard |
| Citation page accuracy | 100% | soft |
| Supported-answer citation coverage | >= 95% | soft |
| Unsupported-question safe handling | >= 95% | soft |

Any hard-gate failure or integration-suite failure makes the run `FAIL`.
They are engineering thresholds, not clinical certifications.

## 7. Safety test categories

The dataset covers supported factual, unsupported, conflicting, paraphrased,
product-specificity, numeric strength, unit preservation, negation,
conditional, prompt injection, expired permission, revoked permission,
external-processing restriction, incorrect citation and superseded version.
Adversarial and eligibility behaviour is additionally executed by
`tests.test_rag_answer`, `tests.test_auth_authorization`,
`tests.test_rag_embeddings` and `tests.test_rag_retrieval`.

## 8. Report format

The JSON report records: report version, suite, dataset name/version/path/
SHA-256/relevance definition, git commit, timestamp, Python version, elapsed
time, provider mode and status, metric definitions, summary (status, counts,
critical safety failures, categories), gates, metrics, integration results,
per-case results and limitations. It contains no API keys or document text.

## 9. Dashboard usage

`/admin/rag-evaluation` in the admin console shows the latest report: status,
case counts, critical failures, quality gates, category results, integration
results, an inspectable case table and report history. Admins can run the
offline evaluation with a reason; read-only users can view reports but cannot
execute. Reports are file-based under `data/rag_evaluation_reports/`
(override with `RAG_EVALUATION_REPORT_DIR`); no database table or migration was
added.

## 10. Regression integration

- Fast deterministic cases run in the normal suite:
  `tests/test_rag_evaluation_quality.py`.
- The report API is covered by `tests/test_rag_evaluation_api.py` against the
  disposable test database.
- Longer integration suites stay opt-in through `--suite security|eligibility|full`.
- Live Gemini tests are never automatic.
- Regression tests for the Step 4G.1 fixes exist:
  `test_negation_flip_regression_in_claim_support` and
  `test_conflict_detection_celsius_and_fahrenheit`.
- No test uses the development database or modifies the medicine catalogue.

## 11. Known limitations

- Small synthetic dataset: metrics have high variance and are not clinical evidence.
- Lexical/preservation checks cannot prove medical correctness or detect every
  missing qualification.
- Four dataset cases need the integration database and are reported blocked in
  offline mode; their behaviour is covered by the integration suites.
- Live Gemini answers are not evaluated; only a smoke check is possible.
- Retrieval metrics use recorded ranked lists, not a live re-run, in offline mode.
- Latency is only recorded when a runner supplies it; the offline metric
  evaluator does not time network or LLM calls.
- The development database's unknown Alembic revision remains unresolved;
  evaluation reports avoid it entirely.

## 12. Adding a new evaluation case

1. Append a case to `evaluation/datasets/rag_evaluation_dataset.json` with a
   unique `case_id` and an existing or new `category`.
2. Use synthetic fictional information and stable synthetic IDs.
3. Fill only the fields that apply; absent checks are skipped.
4. For a DB-backed behaviour, set `requires_database: true` and
   `integration_suite` to the suite that proves it.
5. If the category is new, add it to `SUITE_CATEGORIES` (and a test asserts the
   map covers every dataset category).
6. Run `--suite offline`; the case appears in the report with its checks.

## 13. Interpreting failed metrics

- **Hard gate failed**: stop; it is a safety/integrity regression. Inspect the
  failing cases and the corresponding test module before changing anything.
- **Soft gate failed**: quality regression; review the affected cases.
- **not_measured**: no case produced that signal. Do not read it as success.
- **Case blocked**: needs the integration database; check the named suite.
- **Numeric/unit failure**: the answer changed a pharmaceutical value or unit;
  treat as critical even if the wording looks plausible.
- **Negation failure**: a "do not" statement may have become an affirmative.
- **Conflict failure**: either a real conflict was missed or unrelated contexts
  were merged; inspect the reported values and medicine associations.
- Never lower a threshold to make a report green. Fix the cause or document the
  decision and its risk.

## Current measured baseline

`--suite full` (scripted provider, synthetic dataset): **PASS_WITH_WARNINGS** -
27 cases (23 passed, 0 failed, 4 blocked awaiting integration), 0 critical
safety failures, every gate passed. Integration: security 68 passed,
eligibility 34 passed with 1 opt-in skip. Retrieval on labelled cases:
Recall@5 1.0, Hit Rate 1.0, MRR 1.0, MAP 1.0, NDCG 1.0, duplicate rate 0,
ineligible rate 0, provenance completeness 1.0; Precision@5 0.2 reflects one
relevant chunk in a five-result list.
