"""Bottom-up market sizing and recurring subscription scenarios. Offline only."""

import argparse
import datetime as dt
import json
import os
import re
import sys
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal, localcontext
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from market import digest, line, read, require, write
from sources import public_url

FIELDS = {
    "total_accounts",
    "serviceable_accounts",
    "capacity_accounts",
    "capture_rate",
    "monthly_price",
    "monthly_variable_cost",
    "monthly_fixed_cost",
    "cac",
    "monthly_churn",
}


def number(value):
    require(
        type(value) in (str, int)
        and re.fullmatch(r"(?:0|[1-9]\d{0,11})(?:\.\d{1,6})?", str(value), re.ASCII),
        "use nonnegative integers or decimal strings, up to 12 whole and 6 fractional digits",
    )
    return Decimal(value)


def dated(value, latest):
    day = dt.date.fromisoformat(value)
    require(value == str(day) and day <= latest, "expected nonfuture YYYY-MM-DD")
    return day


def check_input(field, spec, rows, as_of):
    require(isinstance(spec, dict) and "value" in spec, f"missing {field} value")
    val = number(spec["value"])
    if field.endswith("_accounts"):
        require(val == int(val), "accounts must be integers")
    if field in ("capture_rate", "monthly_churn"):
        require(val <= 1, "rates must be fractions between 0 and 1")
    if set(spec) == {"value", "assumption"}:
        line(spec["assumption"])
        return val, {"assumption": spec["assumption"]}
    require(
        set(spec) == {"value", "source_id", "excerpt", "observed", "basis"},
        f"missing {field} provenance",
    )
    row = rows.get(spec["source_id"])
    require(
        row and row["id"] == digest([row["url"], row["text"]])[:16],
        "unknown evidence ID",
    )
    excerpt = line(spec["excerpt"], 400)
    require(len(excerpt) >= 8 and excerpt in row["text"], "excerpt not found")
    day = dated(spec["observed"], as_of)
    return val, {
        "source_id": row["id"],
        "url": public_url(row["url"]),
        "observed": str(day),
        "excerpt": excerpt,
        "basis": line(spec["basis"]),
        "age_days": (as_of - day).days,
    }


def rounded(value):
    return format(value.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP), "f")


def scenario(data, rows, as_of):
    require(set(data) == FIELDS, "missing or unknown economic inputs")
    values, provenance = {}, {}
    for field, spec in data.items():
        values[field], provenance[field] = check_input(field, spec, rows, as_of)
    total = int(values["total_accounts"])
    serviceable = int(values["serviceable_accounts"])
    require(serviceable <= total, "serviceable accounts exceed total")
    demand = int(serviceable * values["capture_rate"])
    obtainable = min(demand, int(values["capacity_accounts"]))
    price = values["monthly_price"]
    unit = price - values["monthly_variable_cost"]
    churn, cac = values["monthly_churn"], values["cac"]
    fixed = values["monthly_fixed_cost"]
    net = unit - churn * cac
    threshold = (
        int((fixed / net).to_integral_value(rounding=ROUND_CEILING))
        if net > 0
        else None
    )
    return {
        "inputs": data,
        "provenance": provenance,
        "assumptions": [k for k, v in provenance.items() if "assumption" in v],
        "older_than_180_days": [
            k for k, v in provenance.items() if v.get("age_days", 0) > 180
        ],
        "annual_market": {
            k: {"accounts": n, "revenue": rounded(n * price * 12)}
            for k, n in (("tam", total), ("sam", serviceable), ("som", obtainable))
        },
        "capacity_limited": obtainable < demand,
        "monthly_contribution_per_account": rounded(unit),
        "contribution_margin_pct": rounded(unit * 100 / price) if price else None,
        "cac_payback_months": rounded(cac / unit) if unit > 0 else None,
        "contribution_ltv": rounded(unit / churn) if churn else None,
        "ltv_to_cac": rounded(unit / churn / cac) if churn and cac else None,
        "monthly_after_replacement_cac_per_account": rounded(net),
        "break_even_accounts": threshold,
        "monthly_result_at_som": rounded(obtainable * net - fixed),
        "initial_acquisition_cost_at_som": rounded(obtainable * cac),
        "covers_costs_at_som": obtainable * net >= fixed,
    }


def analyze(model, evidence=None):
    require(
        set(model) == {"segment", "as_of", "currency", "inputs", "scenarios"},
        "model fields",
    )
    as_of = dated(model["as_of"], dt.datetime.now(dt.UTC).date())
    require(
        re.fullmatch("[A-Z]{3}", model["currency"]), "three-letter currency required"
    )
    base = model["inputs"]
    variants = model["scenarios"]
    require(isinstance(base, dict) and set(base) == FIELDS, "base inputs required")
    require(
        isinstance(variants, dict) and len(variants) <= 10 and "base" not in variants,
        "unexpected scenarios",
    )
    rows = {} if evidence is None else {r["id"]: r for r in evidence["sources"]}
    if evidence is not None:
        require(len(rows) == len(evidence["sources"]), "duplicate evidence ID")
    results = {}
    with localcontext() as ctx:
        ctx.prec = 50
        for name, change in {"base": {}, **variants}.items():
            require(
                isinstance(change, dict)
                and re.fullmatch("[a-z][a-z0-9_-]{0,39}", name),
                "invalid scenario",
            )
            results[name] = scenario({**base, **change}, rows, as_of)
    return {
        "kind": "scenario_estimates",
        "as_of": str(as_of),
        "segment": line(model["segment"]),
        "currency": model["currency"],
        "model_sha256": digest(model),
        "evidence_sha256": digest(evidence) if evidence is not None else None,
        "scenarios": results,
    }


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("model", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--evidence", type=Path)
    args = p.parse_args()
    result = analyze(read(args.model), read(args.evidence) if args.evidence else None)
    write(args.output, result)
    print(
        json.dumps({"scenarios": list(result["scenarios"]), "output": str(args.output)})
    )


if __name__ == "__main__":
    try:
        main()
    except (
        ValueError,
        TypeError,
        OSError,
        AttributeError,
        KeyError,
        ArithmeticError,
        RecursionError,
    ) as exc:
        raise SystemExit(
            str(exc)
            if type(exc) is ValueError
            else "check model, evidence and new output path"
        ) from None
