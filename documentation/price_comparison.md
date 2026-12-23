# Price comparison

`GET /api/v1/medicines/{medicine_id}/price-comparison`

## Composition matching vs strict substitute matching

| | Price comparison | Strict substitute matching |
|---|---|---|
| Ingredient set, strengths, units, denominators | Exact match required | Exact match required |
| Dosage form | Exact match required | Exact match required |
| Release type | **Reported only**, never required | Must be stated and equal |
| Result label | Catalogue comparison | Verified catalogue match |
| Clinical claim | None | None |

Both features reuse the same deterministic normalization and comparison
functions. Price comparison deliberately does **not** require release-type
equivalence, so it can return composition-matched products even when release
type is unknown. Every response states that release equivalence is unverified,
and no result is called a substitute.

"Composition-matched" never means clinically equivalent. The response warning
says so explicitly.

## Candidate SQL strategy

1. Load the reference medicine and validate its composition.
2. One SQL query narrows candidates: active medicines only, same
   `dosage_form_id`, not the reference, sharing every normalized reference
   ingredient name, grouped by medicine with `count(*) = ingredient count`,
   ordered by ID and capped at 500.
3. Load those candidates' ingredients in one query (no N+1).
4. Compare each candidate in Python: exact multiset of
   `(name, strength_value, strength_unit, denominator_value, denominator_unit)`
   and exact dosage-form name. Release type is compared and reported.
5. Retrieval of the latest price per candidate is a single window-ranked query.

Candidates with a different dosage form, missing ingredients or inactive status
are removed by SQL before the bounded Python comparison.

## Price retrieval

- Latest price record per medicine: the row with the greatest
  `effective_date`, then greatest `id` (one query for all page candidates).
- `mrp` is the published package price.
- `price_per_unit` is never calculated; it is returned as stored (currently
  NULL everywhere).
- Currency is taken from the price row (INR).
- Prices are never updated or overwritten; this endpoint is read-only.

## Package price semantics

- Package MRP refers to the pack shown in `pack_size` (for example a 10-tablet
  strip). It is not a per-tablet or per-dose price.
- Sorting by package price can rank a small pack above a large one; pack sizes
  are always displayed so the difference is visible.
- A lower package price is not presented as clinically better.

## Release-type limitations

All 247,255 real medicines have `release_type = 'unspecified'`. The endpoint
therefore reports `release_type_verified: false` and classifies every result as
`composition_match_release_unverified`. `unspecified` is never treated as
immediate release or as equivalent to another value.

## Missing prices

Medicines without a price record are still returned when their composition
matches, with `price_availability_status: "missing"`, `package_mrp: null` and
`currency: null`. They sort last for both ascending and descending price order;
they are never treated as zero-priced.

## Ranking

- `package_price` (default): lowest available MRP first; missing prices last.
- `brand_name`: case-insensitive brand order.
- Tie-breakers: brand name, then medicine ID. Fully deterministic.

## Response

```
reference_medicine, candidates[{id, source_product_id, brand_name,
generic_name, manufacturer, dosage_form, release_type, pack_size,
package_mrp, currency, price_effective_date, price_effective_date_basis,
price_per_unit, price_availability_status, release_type_verified,
comparison_classification, composition[]}],
total, page, page_size, total_pages, matching_available,
release_type_verified, excluded_candidates, limitations, warning, message
```

## Known limitations

- Release-type equivalence cannot be verified with the current catalogue.
- The candidate set is capped at 500 medicine IDs per request.
- No unit conversion between mcg, mg and g.
- Package prices are not comparable across different pack sizes without
  per-unit information, which is deliberately not computed.
