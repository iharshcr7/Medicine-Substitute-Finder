# RAG source research

Research only. No documents were downloaded, and no vector store or generation
code was implemented in this step.

## Method and caveats

- Checked in December 2026 by direct HTTP access where the environment allowed
  it. Web search was unavailable, so only known canonical URLs were visited.
- "Verified live" means the URL was fetched successfully during this research.
  "Not verified" means it could not be reached from this environment; it is not
  evidence that the source does not exist.
- No source is assumed reliable because it contains medicine names. Reliability
  is about who publishes the document and whether it is product-specific.
- An international label is never evidence for an Indian brand. See
  [Reliability classification](#reliability-classification).

## Source catalogue

### A. Official Indian product-specific information

| Field | CDSCO | Drugs@CDSCO | Manufacturer package inserts |
|---|---|---|---|
| Source name | Central Drugs Standard Control Organisation | CDSCO approved drugs portal | Individual manufacturer labels/inserts |
| Official URL | https://cdsco.gov.in | https://cdscoonline.gov.in/CDSCO/cdscoDrugs | No central repository |
| Country / jurisdiction | India / CDSCO-DCGI | India / CDSCO-DCGI | India / CDSCO-regulated |
| Document types | Acts, rules, notices, approvals, prescribing-information pages, alerts | Approval listings by year/month/drug type | Package inserts, patient information leaflets |
| Medicine uses documented | In some prescribing information documents | No (approval metadata) | Yes, product-specific |
| Side effects documented | In some prescribing information documents | No | Yes |
| Warnings / precautions | Yes, in alerts and inserts | No | Yes |
| Brand and formulation identifiers | Brand/manufacturer in approvals; no stable product ID for the catalogue | Trade name and applicant; no ID comparable with `source_product_id` | Brand, composition, pack, batch |
| Data access method | Website browsing; documents as pages/PDFs | Web form search | Manufacturer websites, physical packs |
| API / bulk download | No documented public API found | No documented public API or bulk export found | None |
| Licensing / redistribution | Government of India site; bulk reuse terms not reviewed | Government of India portal | Manufacturer copyright; no reuse licence |
| Update frequency | Continuous site updates; no dataset cadence documented | Periodic approvals | Per product revision |
| Live verification | Verified live | Verified live | Not applicable |

### B. Official Indian general medicine safety information

| Field | CDSCO alerts / banned drugs / ADR notifications | Indian Pharmacopoeia Commission (IPC) | NPPA |
|---|---|---|---|
| Official URL | https://cdsco.gov.in (sections under Alerts) | https://ipc.gov.in | https://nppa.gov.in |
| Country / jurisdiction | India | India | India |
| Document types | Safety alerts, banned drugs, notices | Pharmacopoeial standards, PvPI pharmacovigilance information | Price ceilings, DPCO schedules |
| Uses / side effects / warnings | General safety information, not product-specific | Standards and safety information, not brand-specific | No |
| Brand / formulation identifiers | Limited | None for Indian brands | Brand names, no composition-level key |
| Access | Website | Publications (subscription) | Website |
| API / bulk | None found | None found | None found |
| Licensing | Government of India site | Copyrighted publications | Government of India publication |
| Update frequency | Irregular notices | Per edition | Periodic price revisions |
| Live verification | Verified live (site) | **Not verified** (unreachable in this environment) | **Not verified** (unreachable in this environment) |

### C. Official international product information

| Field | DailyMed | openFDA drug APIs | FDA Drugs@FDA | EMA medicines |
|---|---|---|---|---|
| Official URL | https://dailymed.nlm.nih.gov/dailymed/ | https://open.fda.gov/apis/drug/ | https://www.fda.gov/drugs/drug-approvals-and-databases/drugsfda | https://www.ema.europa.eu/en/medicines |
| Country / jurisdiction | United States (FDA/NLM) | United States (FDA) | United States (FDA) | European Union (EMA) |
| Document types | Structured Product Labeling (SPL) for drugs, biologics, supplements, devices | Labeling, NDC directory, adverse events, recalls, enforcement, Drugs@FDA, shortages | Approval packages, labels | Product information, EPARs, patient leaflets |
| Uses / side effects / warnings | Yes, in the label sections | Yes (labeling documents) | Yes | Yes |
| Brand / formulation identifiers | Brand, manufacturer, NDC, SPL set ID | NDC, labeler, brand/generic names | Application number, NDA/ANDA | EU product number, brand, manufacturer |
| Access | Web search, web services, bulk downloads | REST API | Web search | Web search, Excel downloads |
| API / bulk | Web services + bulk download files | Yes (API) | Bulk files historically; not verified live | Excel data download |
| Licensing | Publicly accessible; NLM terms/copyright apply to site content; manufacturer-submitted labeling | Published by the FDA for public use; confirm terms for redistribution | US government content; confirm terms | EMA copyright; reuse conditions apply |
| Update frequency | Continuous as labels are submitted | Periodic API refreshes | Periodic | As procedures complete |
| Live verification | Verified live | Verified live | **Not verified** (fetch failed) | Verified live |

RxNorm (https://www.nlm.nih.gov/research/umls/rxnorm/, verified live) is not a
document source. It is a normalized US drug vocabulary useful for ingredient and
dose-form normalization, under UMLS/NLM terms.

### D. Secondary pharmaceutical references

Commercial Indian drug databases and aggregators (for example subscription
formularies or public drug websites) can contain Indian brand information.
They are secondary references: copyrighted, often subscription-only, with
uneven provenance and no stable identifiers. They are not accepted as evidence
for the assistant's factual answers; they can at most help a human reviewer.
WHO INN/ATC and essential-medicines lists are general references, not
product-specific documentation.

## Reliability classification

| Class | Meaning | Examples | Allowed use |
|---|---|---|---|
| **A** | Official Indian product-specific information | CDSCO prescribing information/approvals, manufacturer inserts | Primary evidence for Indian products, only when the document is product-specific and linked |
| **B** | Official Indian general safety information | CDSCO alerts, IPC/PvPI publications | Safety context, clearly labelled as not product-specific |
| **C** | Official international product information | DailyMed, openFDA, FDA, EMA, RxNorm (vocabulary) | General information only, labelled with its jurisdiction; never presented as Indian product evidence |
| **D** | Secondary pharmaceutical references | Commercial formularies, aggregators | Manual review aid only; never cited as primary evidence |

## Cross-cutting findings

1. **No Indian source with machine-readable, product-level labels and stable
   identifiers was found.** CDSCO has the regulatory material, but it is a mix of
   web pages and PDFs without a documented public API or bulk export.
2. **International sources are rich and machine-readable but jurisdiction-
   bound.** DailyMed and openFDA describe US products; EMA describes EU products.
   Their ingredient-level content can support general explanations, but a US
   label for "metformin tablet" says nothing specific about an Indian brand.
3. **Licensing must be checked before ingesting.** DailyMed/EMA/manufacturer
   content is not assumed redistributable. openFDA is the most clearly reusable.
4. **Brand-only matching is unsafe.** International labels identify products by
   NDC/SPL/EMA numbers that do not exist in the Indian catalogue.
5. **The Revooda catalogue itself carries no uses, side effects or warnings.**
   Any RAG content must come from external documents with provenance.

## Practical source priority

1. Indian manufacturer inserts obtained legitimately (A), if a licensed channel
   exists.
2. CDSCO documents (A/B) where product-specific and linkable.
3. DailyMed/openFDA/EMA (C) for general ingredient-level information, always
   labelled by jurisdiction.
4. Secondary references (D) only for human review.

Documents from all classes must be preserved unmodified with their original URL,
retrieval date and licence note. See
[`data_strategy.md`](data_strategy.md) and [`architecture.md`](architecture.md).
