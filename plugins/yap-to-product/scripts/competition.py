"""Record one dated, private competitor snapshot. No external notifications."""

import argparse
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sources
from economics import dated, number
from market import digest, line, read, require, write

# All operator text is a literal anchor. Do not run user or page supplied regex.
RATE = re.compile(
    r"(?:(?P<pre>[A-Z]{3})\s+)?(?P<symbol>[$€£]?)\s*(?P<price>[0-9]+(?:\.[0-9]+)?)"
    r"\s*(?P<post>[A-Z]{3})?\s*(?:(?:per|/)\s*(?P<unit>user|seat|workspace|account)\s*)?"
    r"(?:/|per)\s*(?P<period>month|year)\b"
    r"(?:\s*[,(-]?\s*billed\s+(?P<billing>annually|yearly|monthly)\b)?"
)


def parse_page(text, anchor):
    text = line(text, 100_000)
    require(text.count(anchor) == 1, "missing or ambiguous anchor")
    tail = text.partition(anchor)[2].lstrip()
    match = RATE.match(tail)
    require(match, "missing or ambiguous price, currency or period")
    currency = match["pre"] or match["post"]
    require(
        currency and not (match["pre"] and match["post"]),
        "missing or ambiguous currency",
    )
    symbol = match["symbol"]
    if symbol:
        require(
            (symbol == "$" and currency in ("USD", "CAD", "AUD", "NZD", "SGD", "HKD"))
            or (symbol == "€" and currency == "EUR")
            or (symbol == "£" and currency == "GBP"),
            "conflicting currency",
        )
    return {
        "price": match["price"],
        "currency": currency,
        "period": match["period"],
        "billing": {"annually": "year", "yearly": "year", "monthly": "month"}.get(
            match["billing"], "unspecified"
        ),
        "unit": match["unit"] or "unspecified",
        "excerpt": anchor + " " + match[0],
        "content_sha256": digest(text),
    }


def observation(offer, raw, day, provider):
    if "pages" in raw:
        matches = [p for p in raw["pages"] if p.get("url") == offer["url"]]
        require(len(matches) == 1, "missing or duplicate page")
        content = line(matches[0].get("text"), 100_000)
        row = parse_page(content, offer["anchor"])
    else:
        matches = [item for item in raw["offers"] if item.get("id") == offer["id"]]
        require(len(matches) == 1, "missing or duplicate offer")
        row = matches[0]
        require(row.get("url") == offer["url"], "source URL changed")
        content = row.get("excerpt")
    for field in ("price", "currency", "period", "unit", "excerpt"):
        require(field in row and row[field] is not None, "missing " + field)
    price = number(row["price"])
    require(
        isinstance(row["currency"], str) and re.fullmatch("[A-Z]{3}", row["currency"]),
        "invalid currency",
    )
    require(row["period"] in ("month", "year"), "invalid period")
    billing = row.get("billing", "unspecified")
    require(billing in ("month", "year", "unspecified"), "invalid billing cycle")
    unit = line(row["unit"], 60)
    excerpt = line(row["excerpt"], 600)
    require(
        any(
            number(n) == price
            for n in re.findall(r"(?<![\d.,])[0-9]+(?:\.[0-9]+)?(?![\d.,])", excerpt)
        ),
        "price absent from excerpt",
    )
    return {
        "observed": str(day),
        "provider": provider,
        "url": offer["url"],
        "anchor": offer["anchor"],
        "billing": billing,
        "mentions": {
            term: term.casefold() in content.casefold() for term in offer["signals"]
        },
        "price": format(price, "f"),
        "currency": row["currency"],
        "period": row["period"],
        "unit": unit,
        "excerpt": excerpt,
        "content_sha256": row.get("content_sha256")
        if "pages" in raw
        else digest(excerpt),
    }


def compare(previous, current):
    if not previous:
        return {"status": "baseline"}
    changed = [
        k
        for k in ("url", "anchor", "currency", "period", "billing", "unit")
        if previous[k] != current[k]
    ]
    if changed:
        return {"status": "not_comparable", "changed_fields": changed}
    delta = number(current["price"]) - number(previous["price"])
    if delta:
        return {"status": "price_changed", "delta": format(delta, "f")}
    if current["content_sha256"] != previous["content_sha256"]:
        return {"status": "content_changed"}
    return {"status": "unchanged"}


def monitor(watch, history, *, snapshot=None, live=None):
    require(isinstance(watch, list) and 1 <= len(watch) <= 10, "watch 1 to 10 offers")
    targets = {}
    for item in watch:
        require(
            isinstance(item, dict)
            and set(item) - {"signals"} == {"id", "url", "anchor"},
            "watch fields",
        )
        key = item["id"]
        require(
            re.fullmatch("[a-z][a-z0-9_-]{0,79}", key) and key not in targets,
            "invalid or duplicate id",
        )
        signals = item.get("signals", [])
        require(
            isinstance(signals, list) and len(signals) <= 20, "up to 20 tracked phrases"
        )
        targets[key] = {
            "id": key,
            "url": sources.public_url(item["url"]),
            "anchor": line(item["anchor"], 400),
            "signals": [line(s, 80) for s in signals],
        }
    today = dt.datetime.now(dt.UTC).date()
    if snapshot is not None:
        require(
            live is None
            and isinstance(snapshot, dict)
            and set(snapshot) in ({"observed", "offers"}, {"observed", "pages"}),
            "snapshot fields",
        )
        data = snapshot.get("pages", snapshot.get("offers"))
        require(
            isinstance(data, list)
            and len(data) <= 10
            and all(isinstance(r, dict) for r in data),
            "invalid snapshot",
        )
        day = dated(snapshot["observed"], today)
    else:
        require(live in ("tinyfish", "apify"), "choose an explicit page reader")
        day = today
    history.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock = history / ".collecting"
    lock.mkdir(mode=0o700)
    try:
        files = sorted(history.glob("????-??-??.json"))
        require(not files or files[-1].stem < str(day), "snapshot date must advance")
        previous = read(files[-1]) if files else {}
        last = previous.get("last_good", {})
        changes = {}
        failure = None
        if live:
            urls = list(dict.fromkeys(x["url"] for x in targets.values()))
            try:
                snapshot = {"pages": sources.collect(live, "", urls, len(urls))}
            except RuntimeError as exc:
                failure = str(exc)
                snapshot = {"pages": []}
        for key, item in targets.items():
            before = last.get(key)
            try:
                require(not failure, failure)
                current = observation(item, snapshot, day, live or "import")
                changes[key] = {
                    **compare(before, current),
                    "before": before,
                    "current": current,
                    "changed_mentions": [
                        term
                        for term, present in current["mentions"].items()
                        if before
                        and term in before["mentions"]
                        and before["mentions"][term] != present
                    ],
                }
                last[key] = current
            except ValueError as exc:
                changes[key] = {"status": "error", "reason": str(exc), "before": before}
        for key in set(previous.get("watch", {})) - set(targets):
            changes[key] = {"status": "removed_from_watch"}
            last.pop(key, None)
        result = {
            "observed": str(day),
            "watch": targets,
            "input_sha256": digest(snapshot),
            "provider": live or "import",
            "changes": changes,
            "last_good": last,
        }
        temp = lock / "snapshot.json"
        write(temp, result)
        temp.replace(history / (str(day) + ".json"))
        return result
    finally:
        (lock / "snapshot.json").unlink(missing_ok=True)
        lock.rmdir()


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("watch", type=Path)
    p.add_argument("history", type=Path)
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--live", choices=["apify", "tinyfish"])
    src.add_argument("--snapshot", type=Path)
    args = p.parse_args()
    if args.live:
        key = sources.KEYS[args.live]
        if not re.fullmatch("[!-~]+", os.getenv(key, "")):
            p.error(f"set {key} before scheduling")
    result = monitor(
        read(args.watch),
        args.history,
        snapshot=read(args.snapshot) if args.snapshot else None,
        live=args.live,
    )
    statuses = {k: v["status"] for k, v in result["changes"].items()}
    print(json.dumps({"observed": result["observed"], "statuses": statuses}))
    return 2 if "error" in statuses.values() else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (
        ValueError,
        TypeError,
        OSError,
        KeyError,
        RecursionError,
        AttributeError,
    ) as exc:
        raise SystemExit(
            str(exc)
            if type(exc) is ValueError
            else "check watch, history lock and source files"
        ) from None
