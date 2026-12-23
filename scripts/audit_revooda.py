"""Reproducible quality audit of the Revooda Indian pharma dataset.

Reads datasets/raw/indian_pharmaceutical_products_clean.csv (never writes to it)
and writes audit artifacts to datasets/reports/.

Automated checks only: internal consistency says nothing about clinical accuracy.
"""

import ast
import hashlib
import json
import re
from collections import Counter
from pathlib import Path

import pandas as pd
import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CSV_PATH = PROJECT_ROOT / "datasets" / "raw" / "indian_pharmaceutical_products_clean.csv"
REPORTS_DIR = PROJECT_ROOT / "datasets" / "reports"
SEED = 42
SAMPLE_SIZE = 100

# Strength patterns we can interpret today, matched after digits become '#'.
SUPPORTED_STRENGTH_PATTERNS = re.compile(
    r"^#\s*(?:mg|mcg|g|gm|kg|ml|iu|units?)"
    r"(?:\s*/\s*(?:#\s*)?(?:ml|g|dose|actuation|mg))?$"
    r"|^#\s*%(?:\s*(?:w/w|w/v|v/v))?$"
)

EXTENDED_RELEASE = re.compile(
    r"\b(?:SR|XR|ER|CR|MR|PR|DR|TR|XL|LA)\b|extended|sustained|prolonged|modified release|retard",
    re.IGNORECASE,
)
LIQUID_FORMS = {"syrup", "suspension", "drops", "solution", "respules", "emulsion", "elixir"}


# --------------------------------------------------------------------------- helpers


def parse_ingredients(raw: str) -> tuple[list | None, str | None]:
    """Safely parse the Python-repr ingredient list. Never uses eval()."""
    if not isinstance(raw, str) or not raw.strip():
        return None, "empty"
    try:
        value = ast.literal_eval(raw.strip())
    except (ValueError, SyntaxError):
        return None, "unparseable"
    if not isinstance(value, list):
        return None, "not_a_list"
    return value, None


def strength_pattern(strength: str) -> str | None:
    text = " ".join(strength.lower().split())
    if not text:
        return None
    return re.sub(r"\d+(?:\.\d+)?", "#", text)


def parse_price(raw: str) -> float | None:
    """Parse the numeric part but keep the raw value for every output."""
    text = str(raw).strip().replace(",", "").replace("\u20b9", "")
    try:
        return float(text)
    except ValueError:
        return None


def pct(part: int, whole: int) -> float:
    return round(100 * part / whole, 4) if whole else 0.0


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def has_duplicate_names(names: list[str]) -> bool:
    cleaned = [name.lower() for name in names if name]
    return len(cleaned) != len(set(cleaned))


def join_examples(values, limit: int = 3) -> str:
    seen: list[str] = []
    for value in values:
        text = str(value)
        if text not in seen:
            seen.append(text)
        if len(seen) == limit:
            break
    return " | ".join(seen)


# --------------------------------------------------------------------------- load + derive


def load_dataset() -> pd.DataFrame:
    # Everything as text so no original value is coerced or lost.
    return pd.read_csv(CSV_PATH, dtype=str, keep_default_na=False)


def derive_columns(df: pd.DataFrame) -> pd.DataFrame:
    parsed, errors = [], []
    names, strengths, descriptions = [], [], []
    for raw in df["active_ingredients"]:
        items, error = parse_ingredients(raw)
        errors.append(error)
        if items is None:
            parsed.append(None)
            names.append([])
            strengths.append([])
            descriptions.append([])
            continue
        clean = [item for item in items if isinstance(item, dict)]
        parsed.append(len(items))
        names.append([str(item.get("name") or "").strip() for item in clean])
        strengths.append([str(item.get("strength") or "").strip() for item in clean])
        descriptions.append([str(item.get("full_description") or "").strip() for item in clean])

    out = df.copy()
    out["_parsed_count"] = parsed
    out["_parse_error"] = errors
    out["_names"] = names
    out["_strengths"] = strengths
    out["_descriptions"] = descriptions
    out["_declared_count"] = pd.to_numeric(df["num_active_ingredients"], errors="coerce")
    out["_price"] = df["price_inr"].map(parse_price)
    out["_pack_size"] = pd.to_numeric(df["pack_size"], errors="coerce")
    return out


# --------------------------------------------------------------------------- checks


def build_checks(df: pd.DataFrame) -> pd.DataFrame:
    total = len(df)
    entries = sum(len(s) for s in df["_strengths"])
    parsed_ok = df["_parse_error"].isna()

    dup_brand_pack = df[df["brand_name"].ne("") & df["manufacturer"].ne("")].duplicated(
        ["brand_name", "manufacturer", "pack_size", "pack_unit"], keep=False
    ).sum()
    missing_strength_products = int(
        (df["_strengths"].map(lambda s: any(not x for x in s))).sum()
    )
    entries_missing_strength = sum(1 for s in df["_strengths"] for x in s if not x)
    entries_missing_name = sum(1 for n in df["_names"] for x in n if not x)
    count_mismatch = int(
        (parsed_ok & df["_declared_count"].notna()
         & (df["_parsed_count"] != df["_declared_count"])).sum()
    )
    duplicate_ingredients = int(df["_names"].map(has_duplicate_names).sum())
    invalid_discontinued = int(
        (~df["is_discontinued"].str.strip().str.lower().isin({"true", "false"})).sum()
    )
    invalid_pack = int(
        (df["pack_size"].ne("") & (df["_pack_size"].isna() | (df["_pack_size"] <= 0))).sum()
    )

    checks = [
        ("duplicate_product_id", "identity", int(df["product_id"].duplicated().sum()), total, "high",
         "product_id is expected to be unique"),
        ("duplicate_brand_manufacturer_pack", "identity", int(dup_brand_pack), total, "medium",
         "same brand + manufacturer + pack size/unit; may be legitimate variants"),
        ("missing_brand_name", "completeness", int(df["brand_name"].eq("").sum()), total, "high", ""),
        ("missing_manufacturer", "completeness", int(df["manufacturer"].eq("").sum()), total, "high", ""),
        ("missing_ingredient_array", "completeness", int(df["active_ingredients"].eq("").sum()), total, "high",
         "empty active_ingredients field"),
        ("unparseable_ingredient_array", "composition", int((~parsed_ok).sum()), total, "high",
         "literal_eval failed or value is not a list"),
        ("missing_ingredient_name", "composition", entries_missing_name, entries, "high",
         "counted over ingredient entries, not products"),
        ("missing_strength", "composition", entries_missing_strength, entries, "high",
         "counted over ingredient entries; products affected: "
         f"{missing_strength_products}"),
        ("declared_vs_parsed_ingredient_count_mismatch", "composition", count_mismatch, total, "high",
         "num_active_ingredients differs from len(active_ingredients)"),
        ("duplicate_ingredient_within_product", "composition", duplicate_ingredients, total, "medium",
         "same ingredient name (case-insensitive) repeated in one product"),
        ("missing_price", "price", int(df["_price"].isna().sum()), total, "high", ""),
        ("zero_price", "price", int((df["_price"] == 0).sum()), total, "medium", ""),
        ("negative_price", "price", int((df["_price"] < 0).sum()), total, "high", ""),
        ("missing_dosage_form", "dosage_form", int(df["dosage_form"].eq("").sum()), total, "high", ""),
        ("invalid_pack_size", "packaging", invalid_pack, total, "medium",
         "missing, non-numeric or <= 0 pack_size"),
        ("invalid_discontinued_flag", "flags", invalid_discontinued, total, "high",
         "expected only True/False"),
        ("missing_primary_strength", "completeness", int(df["primary_strength"].eq("").sum()), total, "low",
         "primary_strength is a convenience field; ingredients may still carry strength"),
        ("missing_pack_size", "completeness", int(df["pack_size"].eq("").sum()), total, "low", ""),
    ]
    return pd.DataFrame(
        checks, columns=["check", "category", "affected", "denominator", "severity", "notes"]
    ).assign(pct=lambda d: d.apply(lambda r: pct(int(r.affected), int(r.denominator)), axis=1))


# --------------------------------------------------------------------------- artifacts


def missing_data(df: pd.DataFrame) -> pd.DataFrame:
    total = len(df)
    return pd.DataFrame(
        [
            {"column": c, "missing_count": int(df[c].eq("").sum()),
             "missing_pct": pct(int(df[c].eq("").sum()), total)}
            for c in df.columns
        ]
    )


def duplicates(df: pd.DataFrame) -> pd.DataFrame:
    rows = []
    id_dupes = df[df["product_id"].duplicated(keep=False)]
    for product_id, group in id_dupes.groupby("product_id"):
        rows.append({"duplicate_type": "product_id", "key": product_id,
                     "count": len(group), "product_ids": ";".join(group["product_id"])})

    keyed = df[df["brand_name"].ne("") & df["manufacturer"].ne("")]
    keys = ["brand_name", "manufacturer", "pack_size", "pack_unit"]
    for key, group in keyed[keyed.duplicated(keys, keep=False)].groupby(keys, dropna=False):
        rows.append({"duplicate_type": "brand_manufacturer_pack", "key": " | ".join(map(str, key)),
                     "count": len(group), "product_ids": ";".join(group["product_id"])})
    return pd.DataFrame(rows, columns=["duplicate_type", "key", "count", "product_ids"])


def invalid_prices(df: pd.DataFrame) -> pd.DataFrame:
    rows = []
    positive = df.loc[df["_price"] > 0, "_price"]
    # Prices are heavy-tailed, so outlier bounds are computed on log1p(price).
    log_price = positive.map(lambda value: float(np.log1p(value))) if len(positive) else positive
    q1, q3 = log_price.quantile([0.25, 0.75]) if len(log_price) else (0, 0)
    iqr = q3 - q1
    upper, lower = q3 + 3 * iqr, max(0.0, q1 - 3 * iqr)

    for product_id, brand_name, price_raw, price in zip(
        df["product_id"], df["brand_name"], df["price_inr"], df["_price"]
    ):
        issue = None
        if price is None:
            issue = "missing_or_non_numeric"
        elif price == 0:
            issue = "zero"
        elif price < 0:
            issue = "negative"
        elif not lower <= float(np.log1p(price)) <= upper:
            issue = "extreme_outlier"
        if issue:
            rows.append({"product_id": product_id, "brand_name": brand_name,
                         "price_raw": price_raw, "price_value": price, "issue": issue})
    return pd.DataFrame(
        rows, columns=["product_id", "brand_name", "price_raw", "price_value", "issue"]
    )


def composition_issues(df: pd.DataFrame) -> pd.DataFrame:
    rows = []
    columns = zip(
        df["product_id"], df["brand_name"], df["active_ingredients"],
        df["_declared_count"], df["_parsed_count"], df["_parse_error"],
        df["_names"], df["_strengths"],
    )
    for product_id, brand_name, raw, declared, parsed, error, names, strengths in columns:
        base = {"product_id": product_id, "brand_name": brand_name,
                "declared_count": declared, "parsed_count": parsed}
        if error:
            rows.append({**base, "issue": error, "detail": str(raw)[:200]})
            continue
        missing_names = sum(1 for name in names if not name)
        missing_strengths = sum(1 for strength in strengths if not strength)
        if missing_names:
            rows.append({**base, "issue": "missing_name",
                         "detail": f"{missing_names} of {len(names)} entries"})
        if missing_strengths:
            rows.append({**base, "issue": "missing_strength",
                         "detail": f"{missing_strengths} of {len(strengths)} entries"})
        if has_duplicate_names(names):
            repeated = sorted({n for n in (x.lower() for x in names if x)
                               if [y.lower() for y in names if y].count(n) > 1})
            rows.append({**base, "issue": "duplicate_ingredient", "detail": ", ".join(repeated)})
        if pd.notna(declared) and declared != parsed:
            rows.append({**base, "issue": "count_mismatch",
                         "detail": f"declared {int(declared)}, parsed {parsed}"})
    return pd.DataFrame(
        rows,
        columns=["product_id", "brand_name", "issue", "detail", "declared_count", "parsed_count"],
    )


def strength_patterns(df: pd.DataFrame) -> pd.DataFrame:
    counter, examples = Counter(), {}
    for strengths in df["_strengths"]:
        for strength in strengths:
            pattern = strength_pattern(strength)
            if pattern is None:
                counter["(missing)"] += 1
                examples.setdefault("(missing)", strength)
                continue
            counter[pattern] += 1
            examples.setdefault(pattern, strength)

    total = sum(counter.values())
    rows = [
        {"pattern": pattern, "count": count, "pct": pct(count, total),
         "supported": pattern != "(missing)" and bool(SUPPORTED_STRENGTH_PATTERNS.match(pattern)),
         "examples": examples[pattern]}
        for pattern, count in counter.most_common()
    ]
    return pd.DataFrame(rows, columns=["pattern", "count", "pct", "supported", "examples"])


def dosage_form_summary(df: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for form, group in df.groupby("dosage_form", dropna=False):
        label = form if form else "(missing)"
        rows.append({
            "dosage_form": label,
            "count": len(group),
            "pct": pct(len(group), len(df)),
            "top_pack_units": join_examples(group["pack_unit"].replace("", "(missing)")),
            "example_brand": group["brand_name"].iloc[0],
        })
    return pd.DataFrame(rows).sort_values("count", ascending=False).reset_index(drop=True)


def stratified_sample(df: pd.DataFrame) -> tuple[pd.DataFrame, dict[str, int]]:
    strata = ["extended_release", "injection", "liquid", "combination", "single_ingredient"]
    labelled = df.copy()

    # Priority order: later assignments override earlier ones.
    text = labelled["brand_name"] + " " + labelled["packaging_raw"]
    parsed_count = labelled["_parsed_count"].fillna(0)
    stratum = pd.Series("other", index=labelled.index)
    stratum[parsed_count == 1] = "single_ingredient"
    stratum[parsed_count >= 2] = "combination"
    stratum[labelled["dosage_form"].isin(LIQUID_FORMS) | labelled["pack_unit"].eq("ml")] = "liquid"
    stratum[labelled["dosage_form"].eq("injection")
            | labelled["packaging_raw"].str.lower().str.contains("injection")] = "injection"
    stratum[text.str.contains(EXTENDED_RELEASE)] = "extended_release"
    labelled["_stratum"] = stratum

    picked, counts = [], {}
    per_stratum = SAMPLE_SIZE // len(strata)
    for stratum in strata:
        group = labelled[labelled["_stratum"] == stratum]
        take = min(per_stratum, len(group))
        counts[stratum] = take
        if take:
            picked.append(group.sample(n=take, random_state=SEED))

    chosen = pd.concat(picked) if picked else labelled.iloc[0:0]
    remaining = labelled.drop(index=chosen.index)
    shortfall = SAMPLE_SIZE - len(chosen)
    if shortfall > 0 and len(remaining):
        extra = remaining.sample(n=min(shortfall, len(remaining)), random_state=SEED)
        chosen = pd.concat([chosen, extra])
        counts["filled_from_remaining"] = len(extra)
    else:
        counts["filled_from_remaining"] = 0

    sample = chosen.drop(columns=[c for c in chosen.columns if c.startswith("_") and c != "_stratum"])
    sample = sample.assign(_pid=pd.to_numeric(sample["product_id"], errors="coerce"))
    sample = sample.sort_values(["_stratum", "_pid"]).drop(columns="_pid")
    return sample, counts


# --------------------------------------------------------------------------- main


def main() -> None:
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    raw = load_dataset()
    df = derive_columns(raw)

    checks = build_checks(df)
    missing = missing_data(raw)
    dupes = duplicates(df)
    prices = invalid_prices(df)
    issues = composition_issues(df)
    strengths = strength_patterns(df)
    forms = dosage_form_summary(df)
    sample, sample_counts = stratified_sample(df)

    checks.to_csv(REPORTS_DIR / "revooda_quality_report.csv", index=False)
    missing.to_csv(REPORTS_DIR / "revooda_missing_data.csv", index=False)
    dupes.to_csv(REPORTS_DIR / "revooda_duplicates.csv", index=False)
    prices.to_csv(REPORTS_DIR / "revooda_invalid_prices.csv", index=False)
    issues.to_csv(REPORTS_DIR / "revooda_composition_issues.csv", index=False)
    strengths.to_csv(REPORTS_DIR / "revooda_strength_patterns.csv", index=False)
    forms.to_csv(REPORTS_DIR / "revooda_dosage_form_summary.csv", index=False)
    sample.to_csv(REPORTS_DIR / "revooda_audit_sample.csv", index=False)

    positive = df.loc[df["_price"] > 0, "_price"]
    profile = {
        "dataset": {
            "path": CSV_PATH.relative_to(PROJECT_ROOT).as_posix(),
            "sha256": sha256(CSV_PATH),
            "rows": len(raw),
            "columns": len(raw.columns),
        },
        "seed": SEED,
        "columns": {
            c: {"missing": int(missing.loc[missing.column == c, "missing_count"].iloc[0]),
                "missing_pct": float(missing.loc[missing.column == c, "missing_pct"].iloc[0]),
                "unique": int(raw[c].nunique())}
            for c in raw.columns
        },
        "composition": {
            "parsed_ok": int(df["_parse_error"].isna().sum()),
            "unparseable": int((~df["_parse_error"].isna()).sum()),
            "single_ingredient": int(df["_parsed_count"].eq(1).sum()),
            "combination": int((df["_parsed_count"] >= 2).sum()),
            "declared_count_mismatch": int(checks.loc[
                checks.check == "declared_vs_parsed_ingredient_count_mismatch", "affected"].iloc[0]),
            "entries_missing_name": int(checks.loc[checks.check == "missing_ingredient_name", "affected"].iloc[0]),
            "entries_missing_strength": int(checks.loc[checks.check == "missing_strength", "affected"].iloc[0]),
            "products_with_missing_strength": int(
                df["_strengths"].map(lambda s: any(not x for x in s)).sum()),
        },
        "strength": {
            "distinct_patterns": int(len(strengths)),
            "unsupported_patterns": int((~strengths["supported"]).sum()),
            "entries": int(strengths["count"].sum()),
        },
        "dosage_form": {"distinct": int(raw["dosage_form"].nunique()),
                        "missing": int(raw["dosage_form"].eq("").sum())},
        "price": {
            "min": float(positive.min()), "max": float(positive.max()),
            "median": float(positive.median()), "mean": round(float(positive.mean()), 4),
            "q1": float(positive.quantile(0.25)), "q3": float(positive.quantile(0.75)),
            "zero_or_negative": int((df["_price"] <= 0).sum()),
            "invalid_or_missing": int(df["_price"].isna().sum()),
            "extreme_outliers": int((prices["issue"] == "extreme_outlier").sum()),
            "outlier_method": "3x IQR on log1p(price); flagged only, never removed",
            "note": "price_inr is the package price as published, not a per-unit price",
        },
        "sample": {"requested": SAMPLE_SIZE, "actual": len(sample), "by_stratum": sample_counts},
    }
    (REPORTS_DIR / "revooda_profile_report.json").write_text(
        json.dumps(profile, indent=2, sort_keys=True), encoding="utf-8"
    )

    print(f"Audited {len(df):,} records -> {REPORTS_DIR}")
    print(checks[["check", "affected", "denominator", "severity"]].to_string(index=False))
    print(f"Sample: {len(sample)} records {sample_counts}")
    print("Automated checks only; this is not clinical verification.")


if __name__ == "__main__":
    main()
