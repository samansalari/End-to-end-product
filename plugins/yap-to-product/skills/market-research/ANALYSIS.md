# Market size, unit economics and price monitoring

Run the selected steps inside Claude Code from the private run directory. Use the resolved plugin root from the skill. The bundled numbers and companies in the examples are fictional. Replace them before making a decision.

## Estimate a subscription market

Use [model.example.json](model.example.json) to test the workflow offline.

    sh "${CLAUDE_PLUGIN_ROOT}/scripts/claude.sh" run economics "${CLAUDE_PLUGIN_ROOT}/skills/market-research/model.example.json" example-model-output.json

Write `model.json` from the approved inputs using the example schema. Define the segment and region, choose an observation date and use one currency throughout. Count paying accounts once across overlapping channels. The model assumes a single plan per account and constant monthly rates. Use net revenue after discounts and taxes, and include service delivery, refunds and support consistently in costs.

Each input has an explicit assumption or a citation. To cite a source, replace the entire input with an object like this one. Supply the ID from the discovery output and a short exact excerpt. Explain any calculation or conversion in `basis`.

```json
{
  "value": "25",
  "source_id": "replace-with-id",
  "observed": "2025-01-01",
  "excerpt": "The annual plan costs USD 300 per account.",
  "basis": "USD 300 divided by 12 months."
}
```

    sh "${CLAUDE_PLUGIN_ROOT}/scripts/claude.sh" run economics model.json results.json --evidence scan/evidence.json

The calculator verifies source IDs against the URL and text, checks excerpt membership and flags observations older than 180 days. You must verify whether the figures apply to the segment and whether the conversion is sound. Every result is an estimate. Check assumptions and source dates before presenting it. Model and evidence digests identify the exact inputs.

Use nonnegative integers or decimal strings with at most 12 whole and 6 fractional digits. Rates range from 0 to 1. Account counts are whole numbers. Up to 10 named scenarios can override individual inputs, including their provenance. The base case always runs. Results use decimal arithmetic with final display rounding to two places.

| Output | Calculation |
| --- | --- |
| Total addressable market (TAM) | All potential accounts × monthly price × 12 |
| Serviceable available market (SAM) | Accounts reachable with the current offering × monthly price × 12 |
| Serviceable obtainable market (SOM) | The smaller of operational capacity and reachable accounts × capture rate, rounded down to whole accounts, then multiplied by annual price |
| Monthly contribution | Net monthly price less variable cost per active account |
| Customer acquisition cost (CAC) payback | CAC divided by monthly contribution, assuming retention through payback |
| Contribution lifetime value (LTV) | Monthly contribution divided by monthly churn, without discounting or expansion revenue |
| Break-even accounts | Fixed monthly cost divided by contribution after replacement acquisition costs, rounded up |
| Monthly result at SOM | SOM accounts × (monthly contribution − churn × CAC) − fixed cost |

The result at SOM assumes replacing churned accounts to hold volume steady. Initial acquisition cost appears separately. Annualized SOM does not include the sales ramp. Undefined ratios and break-even with nonpositive contribution after replacement costs return `null`. Zero churn cannot support a finite lifetime estimate. Compare downside results with a documented stop condition before proposing a pilot.

## Monitor public competitors

Test without network access using [watch.example.json](watch.example.json) and [observations.example.json](observations.example.json).

    sh "${CLAUDE_PLUGIN_ROOT}/scripts/claude.sh" run competition "${CLAUDE_PLUGIN_ROOT}/skills/market-research/watch.example.json" example-history --snapshot "${CLAUDE_PLUGIN_ROOT}/skills/market-research/observations.example.json"

Create `watch.json` from the approved offers in the example format. Use one private history directory per watch list. Assign each offer a stable ID, its exact public HTTPS URL and a unique literal phrase immediately before the displayed price. For a plan labeled `Team plan USD 12.50 per seat / month`, the anchor is `Team plan`. Optionally set `"signals": ["SSO", "audit logs"]` to track case-insensitive mentions. Verify changes before treating them as product changes.

- For structured observations supply a date and `offers` as in the example. Attach a short source excerpt containing the amount, and supply currency, price period and unit explicitly. Use `"billing": "year"` for monthly prices billed annually. Human reviewers verify these labels.
- For page replay use `{"observed":"2025-01-02","pages":[{"url":"https://vendor.example.org/pricing","text":"Team plan USD 13.00 per seat / month"}]}`. You can copy URL and text from a saved market discovery page, keeping the original observation date. Never insert a new date merely to make imported data appear fresh.
- For approved live reads choose exactly one provider from [provider setup](PROVIDERS.md). One request covers up to ten offers and deduplicates page URLs. TinyFetch uses `TINYFISH_API_KEY` and prefers a fresh fetch. Apify uses `APIFY_TOKEN`. Check spend limits first. Only public URLs are sent.

    sh "${CLAUDE_PLUGIN_ROOT}/scripts/claude.sh" run competition watch.json history --live tinyfish

The parser examines the first 4,000 characters of each live page. It accepts an explicit three-letter currency code before or after the amount, a month or year, and optional per-user, seat, account or workspace units. It recognizes trailing `billed annually`, `billed yearly` and `billed monthly`. A bare dollar sign is ambiguous. Use structured observations for complex or localized price tables. Feature mentions cover the returned text or supplied excerpt only.

The first successful observation establishes a baseline. Further runs compare exact amounts with the last successful observation. A different currency, unit, billing cycle, price period, URL or anchor yields `not_comparable` without a numeric delta. Other statuses include `price_changed`, `content_changed`, `unchanged`, `removed_from_watch` and `error`. Missing data and failed reads preserve the previous valid price. The dated JSON keeps the source excerpt, text digest, before and after terms, and changed mentions. Keep the original inputs for auditing.

### Schedule one daily check

Daily checks are optional. Claude sessions do not provide an always-on scheduler. Default to an on-demand run. Only after explicit approval of the service, recurring cost, time zone and schedule may a separate host scheduler use this example. Use a stable reviewed installation rather than a changing plugin cache. Adjust both absolute paths. No schedule is installed automatically.

    15 8 * * * umask 077 && cd /path/to/private-run && /bin/sh "/opt/yap/plugins/yap-to-product/scripts/claude.sh" run competition watch.json history --live tinyfish >> monitor.log 2>&1

A history accepts one run per increasing UTC date, including a run with provider errors. The program checks the date and takes a lock before fetching. Exit 0 means the comparison completed, 2 indicates a per-offer error or bad arguments, and 1 indicates a run failure. Monitor the local JSON status log and check dated files for details. No notifications are sent. If the host stops during collection, inspect the provider and any pending `.collecting` directory before clearing a stale lock. Avoid repeating a metered call.
