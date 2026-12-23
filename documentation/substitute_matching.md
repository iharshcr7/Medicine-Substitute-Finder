# Substitute matching engine

Deterministic catalogue matching for `GET /api/v1/medicines/{medicine_id}/substitutes`.

This is a technical catalogue feature, not a clinical recommendation system. It
does not establish clinical, therapeutic or regulatory equivalence, never
advises switching medicines and never recommends doses.

## Matching algorithm

1. Load the reference medicine with its ingredients, dosage form and release type.
2. Validate the reference composition (see exclusion reasons). If it is
   incomplete, matching is not attempted and `matching_available` is `false`.
3. Narrow candidates with one SQL query: same dosage form, active only, not the
   reference itself, and sharing every normalized reference ingredient name.
   The result is capped at 500 medicine IDs.
4. Load those candidates' full ingredient rows in one query.
5. Compare each candidate in Python (bounded set):
   - complete composition multiset,
   - exact strengths and concentration denominators,
   - percentage basis,
   - dosage form name,
   - release type.
6. Only candidates passing every check become verified substitutes. Everything
   else is counted under `excluded_candidates`.

Ingredient order never affects matching. Repeated ingredient entries are kept as
a multiset (counts), never silently discarded.

## Ingredient normalization

- Unicode NFKC, lowercase.
- Surrounding whitespace removed, repeated whitespace collapsed.
- Punctuation and wording are preserved.
- No synonyms, no fuzzy matching, no LLM.

`"Amoxycillin"` and `" amoxycillin  "` match. `"Amoxycillin"` and
`"Amoxicillin"` do not.

## Strength and concentration comparison

Exact equality of all four fields:

| Field | Example |
|---|---|
| `strength_value` | 500 |
| `strength_unit` | mg |
| `denominator_value` | 5 |
| `denominator_unit` | ml |

- `500 mg` = `500 mg`.
- `30 mg/5 ml` = `30 mg/5 ml`, but **not** `30 mg/ml` (denominator 1).
- `500 mg` != `250 mg`.
- `500 mg` != `500 mcg`; no unit conversion is performed in this version.

## Percentage strengths

The basis is part of the unit: `% w/w`, `% w/v`, `% v/v`.

- `25% w/w` != `25% w/v`.
- A bare `%` has no known basis: it is never verified, and a reference with it
  cannot be matched.

## Dosage form

Exact standardized name equality (`tablet` != `capsule`, `syrup` != `suspension`).

## Release-type limitation

Release types are compared exactly, and only when both records state one.
`unspecified` is **never** treated as immediate release or as equivalent.

Every record in the current imported catalogue has `release_type =
"unspecified"`, so release equivalence cannot be verified for any real
catalogue pair today. The endpoint therefore returns zero verified substitutes
and `release_type_verified: false` with an explanatory limitation. Verified
matching works once release types are populated from a trustworthy source.

## Candidate exclusion reasons

| Reason | Meaning |
|---|---|
| `different_ingredient_composition` | extra or missing ingredient |
| `different_strength` | same names, different value/unit/denominator |
| `different_dosage_form` | dosage form differs |
| `release_type_mismatch` | both stated, but different |
| `release_type_unverified` | at least one side is `unspecified`/empty |
| `ambiguous_percentage_strength` | bare `%` without basis |
| `incomplete_candidate_composition` | missing name, value or unit |

Candidates missing a reference ingredient, with a different dosage form, or
inactive are removed by the SQL pre-filter and are not part of the bounded
exclusion counts.

## API response

```
{
  "reference_medicine": {id, source_product_id, brand_name, generic_name,
                         manufacturer, dosage_form, release_type, pack_size,
                         is_active, ingredients[]},
  "candidates": [{id, source_product_id, brand_name, generic_name, manufacturer,
                  dosage_form, release_type, pack_size, package_mrp, currency,
                  price_effective_date, price_effective_date_basis,
                  composition[], composition_match, dosage_form_match,
                  release_type_match}],
  "total", "page", "page_size", "total_pages",
  "matching_available", "release_type_verified",
  "excluded_candidates": {"reason": count},
  "methodology": {version, rules, fuzzy_matching_used: false},
  "limitations": [], "warning": "...", "message": null | "..."
}
```

`package_mrp` is the published package price from the latest price-history
record. `price_per_unit` is preserved as NULL and never calculated. A lower
package price is not a better clinical option; package sizes stay visible.

## Known limitations

- Release type is unavailable in the current catalogue, so no real pair can be
  verified.
- The candidate set is capped at 500 medicine IDs per request.
- No unit conversion (mcg/mg/g) is performed.
- Different ingredient names are never treated as synonyms.
- SQL ingredient-name matching costs ~390 ms because `ingredients.name` has no
  supported normalized expression index; `EXPLAIN ANALYZE` shows a 355k-row
  sequential scan (~277 ms). If this endpoint becomes hot, add an index on
  `lower(regexp_replace(trim(name), '\s+', ' ', 'g'))`.
