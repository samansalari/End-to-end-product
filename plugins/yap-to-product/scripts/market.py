"""Collect public leads and turn reviewed evidence into a feasibility report and plan."""

import argparse
import datetime as dt
import http.client
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sources
from yap import digest, require, validate

ROUTE = "treg.google.serp.organic"
QUESTIONS = {
    "pain": "Validate the problem in recent, independent customer accounts.",
    "competition": "Compare live alternatives against the same customer workflow.",
    "pricing": "Record comparable prices, currency, billing period and limits.",
    "payment": "Test a paid pilot and record actual commitments and refusals.",
    "feasibility": "Measure delivery time, cost and failure rate on a representative workload.",
}
PROVIDERS = (*sources.KEYS, "treg")
IMPORTS = {
    "treg": "Treg organic search MCP result",
    "tinyfish": "TinyFish Search results",
    "exa": "Exa search results with highlights",
    "parallel": "Parallel search results with excerpts",
    "apify-news": "Apify Google News items, unverified leads only",
    "records": "local redacted primary evidence",
}


def read(path):
    require(path.is_file() and path.stat().st_size <= 8_000_000, "invalid input file")
    return json.loads(path.read_bytes())


def write(path, data):
    with path.open("x", encoding="utf-8") as out:
        json.dump(data, out, ensure_ascii=False, indent=2, allow_nan=False)
        out.write("\n")


def line(value, limit=500):
    require(
        isinstance(value, str) and 0 < len(value.strip()) <= limit,
        "invalid or empty text",
    )
    return " ".join(value.split())


def treg(query, limit):
    key = os.getenv("TREG_TOKEN", "")
    require(re.fullmatch(r"[!-~]+", key), "set TREG_TOKEN for a team API key")
    conn = http.client.HTTPSConnection("treg.to", timeout=30)
    try:
        conn.request(
            "POST",
            "/call/" + ROUTE + ":free",
            json.dumps({"q": query, "limit": limit}).encode(),
            {
                "Content-Type": "application/json",
                "X-Treg-Token": key,
                "Accept": "application/json",
            },
        )
        res = conn.getresponse()
        require(res.status == 200, f"Treg HTTP {res.status}, no paid fallback")
        require(
            res.getheader("X-Treg-Cost-Micro", "0") == "0", "unexpected Treg charge"
        )
        raw = res.read(4_000_001)
        require(len(raw) <= 4_000_000, "oversized Treg response")
        return json.loads(raw)
    finally:
        conn.close()


def search_rows(data, provider):
    """Keep review fields only. Never include the raw provider response."""
    if provider == "records":
        require(
            isinstance(data, list) and all(isinstance(r, dict) for r in data),
            "records must be an array",
        )
        yield from data
        return
    if provider == "treg":
        if "body" in data:
            require(
                data.get("status") == 200
                and data.get("endpoint_id") in (ROUTE, ROUTE + ":free"),
                "wrong Treg endpoint",
            )
            data = data["body"]
        data = data["output"]
    items = data.get("results") if isinstance(data, dict) else None
    require(isinstance(items, list), "invalid results")
    for item in items:
        if not isinstance(item, dict):
            continue
        if provider in ("exa", "parallel"):
            # Match the API adapters' URL, date and excerpt normalization.
            try:
                row = sources._row(provider, item)
            except ValueError:
                continue
        else:
            row = {
                "url": item.get("url") or item.get("link"),
                "title": item.get("title"),
                "text": item.get("snippet") or item.get("description"),
                "published": item.get("date"),
            }
        yield row


def news_leads(data, limit):
    """A headline has no article text. Keep it outside the citable source index."""
    items = data.get("items") if isinstance(data, dict) else data
    require(isinstance(items, list), "expected Apify Google News items")
    leads = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        try:
            url = sources.public_url(item.get("url"))
            title = line(item.get("title"), 4000)[:300]
        except ValueError:
            continue
        published = item.get("publishedAt")
        leads[url] = {
            "url": url,
            "title": title,
            "published": published[:40] if isinstance(published, str) else None,
            "via": ["apify-news-import"],
            "verified": False,
        }
        if len(leads) == limit:
            break
    return leads


def merge(index, rows, provider, limit):
    used = 0
    for item in rows:
        try:
            url = sources.public_url(item["url"])
            text = line(item["text"], 100_000)[:4000]
            title = line(item.get("title") or urlsplit(url).hostname, 4000)[:300]
        except (ValueError, KeyError, TypeError):
            continue
        # One citation per URL, keep all discovery routes. A longer text wins.
        record = index.setdefault(url, {"url": url, "via": [], "text": ""})
        if provider not in record["via"]:
            record["via"].append(provider)
        if len(text) > len(record["text"]):
            published = item.get("published")
            record.update(
                title=title,
                text=text,
                published=published[:40] if isinstance(published, str) else None,
            )
        used += 1
        if used == limit:
            break
    return used


def scope(brief):
    require(
        isinstance(brief, dict)
        and {"repo", "project", "segment", "region", "question"}
        <= set(brief)
        <= {"repo", "project", "segment", "region", "question", "urls"},
        "brief fields",
    )
    validate(
        {
            "repo": brief["repo"],
            "project": brief["project"],
            "tasks": [
                {
                    "id": "scope",
                    "title": "Research",
                    "criteria": ["Confirm"],
                    "needs": [],
                }
            ],
        }
    )
    for name in ("segment", "region", "question"):
        line(brief[name])
    urls = brief.get("urls", [])
    require(isinstance(urls, list) and len(urls) <= 10, "too many URLs")
    return [sources.public_url(v) for v in urls]


def discover(brief, live, imports, limit, dest):
    urls = scope(brief)
    if "urls" in brief:
        brief = dict(brief, urls=urls)
    require(
        1 <= limit <= 10 and len(live) == len(set(live)),
        "invalid limit or duplicate provider",
    )
    for name in live:
        require(name in PROVIDERS, "unknown provider")
        if name in ("tinyfish", "apify"):
            require(1 <= len(urls) <= limit, "supply public URLs within limit")
        key = "TREG_TOKEN" if name == "treg" else sources.KEYS[name]
        require(re.fullmatch(r"[!-~]+", os.getenv(key, "")), f"set {key}")
    index = {}
    leads = {}
    counts = {}
    for name, path in imports.items():
        require(name in IMPORTS, "unknown import")
        if path:
            if name == "apify-news":
                leads = news_leads(read(path), limit)
                counts["apify-news-import"] = len(leads)
                continue
            counts[name + "-import"] = merge(
                index, search_rows(read(path), name), name + "-import", limit
            )
    dest.mkdir(mode=0o700)
    for name in live:
        query = line(brief["question"])
        rows = (
            search_rows(treg(query, limit), name)
            if name == "treg"
            else sources.collect(name, query, urls, limit)
        )
        # Save each response before starting another potentially metered request.
        batch = {}
        counts[name] = merge(batch, rows, name, limit)
        write(dest / (name + ".json"), list(batch.values()))
        merge(index, batch.values(), name, limit)
    for url in leads.keys() & index.keys():
        index[url]["via"].append("apify-news-import")
    for row in index.values():
        row["id"] = digest([row["url"], row["text"]])[:16]
    evidence = {
        "brief": brief,
        "collected_utc": dt.datetime.now(dt.UTC).isoformat(),
        "results": counts,
        "sources": list(index.values()),
        "leads": list(leads.values()),
    }
    write(dest / "evidence.json", evidence)
    write(dest / "review.json", {"evidence": digest(evidence), "findings": []})
    return {
        "unique_urls": len(index.keys() | leads.keys()),
        "source_urls": len(index),
        "lead_only_urls": len(leads.keys() - index.keys()),
        "results": counts,
        "status": "review_required"
        if index
        else "leads_only"
        if leads
        else "no_evidence",
    }


def assess(evidence, review, today):
    scope(evidence["brief"])
    require(
        set(review) == {"evidence", "findings"}
        and review["evidence"] == digest(evidence),
        "evidence changed",
    )
    require(
        isinstance(review["findings"], list) and len(review["findings"]) <= 200,
        "findings",
    )
    rows = {row["id"]: row for row in evidence["sources"]}
    require(len(rows) == len(evidence["sources"]), "duplicate ID")
    groups = {k: {"support": [], "against": [], "excluded": []} for k in QUESTIONS}
    owners = {}
    seen = set()
    quotes = set()
    for finding in review["findings"]:
        require(
            set(finding)
            == {
                "id",
                "topic",
                "stance",
                "publisher",
                "observed",
                "excerpt",
                "interpretation",
                "verified",
            },
            "finding fields",
        )
        row = rows.get(finding["id"])
        require(
            row is not None and row["id"] == digest([row["url"], row["text"]])[:16],
            "unknown citation",
        )
        url = sources.public_url(row["url"])
        excerpt = line(finding["excerpt"], 400)
        require(len(excerpt) >= 8 and excerpt in row["text"], "excerpt not in evidence")
        line(finding["interpretation"])
        publisher = line(finding["publisher"], 100).casefold()
        host = urlsplit(url).hostname.removeprefix("www.")
        require(
            owners.setdefault(host, publisher) == publisher,
            "conflicting publisher on one host",
        )
        topic = finding["topic"]
        stance = finding["stance"]
        require(
            topic in QUESTIONS and stance in ("support", "against"),
            "unknown topic or stance",
        )
        observed = dt.date.fromisoformat(finding["observed"])
        require(
            observed <= today and type(finding["verified"]) is bool, "invalid review"
        )
        key = topic, stance, row["id"]
        require(key not in seen, "repeated finding")
        seen.add(key)
        require(
            (row["id"], excerpt.casefold()) not in quotes,
            "each claim needs a distinct excerpt",
        )
        quotes.add((row["id"], excerpt.casefold()))
        if (
            finding["verified"]
            and stance == "support"
            and topic in ("payment", "feasibility")
        ):
            require(
                "records-import" in row["via"] and len(row["via"]) == 1,
                "supply direct, reviewed evidence separately",
            )
        fresh = (today - observed).days <= 180
        bucket = stance if fresh and finding["verified"] else "excluded"
        groups[topic][bucket].append(
            {**finding, "publisher": publisher, "url": url, "fresh": fresh}
        )
    gaps = []
    disputes = []
    for topic, group in groups.items():
        count = len({f["publisher"] for f in group["support"]})
        required = 2 if topic in ("pain", "payment") else 1
        group.update(supporting_publishers=count, minimum=required)
        if count < required:
            gaps.append(topic)
        if group["against"]:
            disputes.append(topic)
    action = (
        "investigate_counterevidence"
        if disputes
        else "gather_evidence"
        if gaps
        else "consider_limited_pilot"
    )
    report = {
        "as_of": str(today),
        "evidence": digest(evidence),
        "decision": action,
        "gaps": gaps,
        "counterevidence": disputes,
        "topics": groups,
    }
    # Keep untrusted excerpts, customer names and prompts out of public issues.
    tasks = []
    # Re-running the same review tomorrow must not fork its issue identities.
    decision_id = digest({k: v for k, v in report.items() if k != "as_of"})
    report["decision_id"] = decision_id
    prefix = "research-" + digest(evidence["brief"])[:12]
    for topic in dict.fromkeys(disputes + gaps):
        tasks.append(
            {
                "id": prefix + "-" + topic,
                "title": QUESTIONS[topic],
                "needs": [],
                "criteria": [
                    "Record dated sources, counterexamples and limits in the private review.",
                    "Resolve disputed evidence or document the remaining uncertainty.",
                ],
            }
        )
    tasks.append(
        {
            "id": prefix + "-decision",
            "title": "Review the pilot decision",
            "needs": [t["id"] for t in tasks],
            "criteria": [
                "Compare cost per outcome with actual commitments and agree a stop condition.",
                "Record an explicit decision against private report "
                + decision_id
                + ".",
            ],
        }
    )
    plan = {
        "repo": evidence["brief"]["repo"],
        "project": evidence["brief"]["project"],
        "tasks": tasks,
    }
    validate(plan)
    return report, plan


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    cmds = parser.add_subparsers(dest="action", required=True)
    collect = cmds.add_parser("discover")
    collect.add_argument("brief", type=Path)
    collect.add_argument("dest", type=Path)
    collect.add_argument(
        "--live",
        action="append",
        choices=PROVIDERS,
        default=[],
        help="one external request per selected provider, may incur fees",
    )
    for name, description in IMPORTS.items():
        collect.add_argument(
            "--" + name, type=Path, help="import saved " + description + " JSON"
        )
    collect.add_argument("--limit", type=int, default=5)
    check = cmds.add_parser("assess")
    check.add_argument("directory", type=Path)
    check.add_argument("dest", type=Path)
    args = parser.parse_args()
    if args.action == "discover":
        imports = {name: getattr(args, name.replace("-", "_")) for name in IMPORTS}
        require(
            args.live or any(imports.values()),
            "explicit source required",
        )
        return discover(
            read(args.brief),
            args.live,
            imports,
            args.limit,
            args.dest,
        )
    report, plan = assess(
        read(args.directory / "evidence.json"),
        read(args.directory / "review.json"),
        dt.datetime.now(dt.UTC).date(),
    )
    args.dest.mkdir(mode=0o700)
    write(args.dest / "report.json", report)
    write(args.dest / "plan.json", plan)
    return {
        "decision": report["decision"],
        "gaps": report["gaps"],
        "counterevidence": report["counterevidence"],
    }


if __name__ == "__main__":
    try:
        print(json.dumps(main()))
    except (
        TypeError,
        ValueError,
        KeyError,
        AttributeError,
        RuntimeError,
        RecursionError,
        OSError,
        http.client.HTTPException,
    ) as exc:
        reason = (
            str(exc)
            if type(exc) in (ValueError, RuntimeError)
            else "check files, network and provider schemas"
        )
        raise SystemExit(
            f"research stopped: {reason}. Inspect partial output before retrying."
        ) from None
