# Audit v1 (`openwiz.audit.v1`)

AUD0 of 0.1.6, ticket #6012. `openwiz audit` and `/wiz audit` print one
report of numbers measured on the user's own machine from records that
already exist. Each number carries its unit, its method and its source, or it
is `unknown` with a reason. [`audit.v1.schema.json`](audit.v1.schema.json)
checks the report; [`fixtures/audit/`](fixtures/audit/) holds the synthetic
fixtures and their proof.

**This contract grants nothing.** It ships the shape and the rules only. The
`openwiz audit` and `/wiz audit` tickets build the readers and the text form
against it. A fixture that passes proves the documents agree, never that a
reader has run.

Where this prose and the schema disagree, the contract is wrong and must be
fixed. Rules a schema cannot see (repeated keys, non-finite numbers, each
total against its rows, the 14-day window, uniqueness of rows, and the
comparison wording below) are stated here and checked by
`contracts/fixtures/audit/test_fixtures.py`.

## The pin

```audit-v1
{
  "schema": "openwiz.audit.v1",
  "scope": "this-machine",
  "sent": false,
  "footer": "Measured on this machine. Nothing was sent.",
  "sections": {
    "context_trimmed": {
      "labels": {"unit": "tokens", "method": "utf8-bytes-div-4-ceil", "label": "estimate", "source": "context-apply-records"},
      "unknown_reasons": ["no-records", "no-before-state", "unreadable"]
    },
    "usage": {
      "labels": {"unit": "readings", "method": "usage-history-14d", "source": "usage-history"},
      "unknown_reasons": ["no-records", "unreadable"]
    },
    "waste_avoided": {
      "labels": {"unit": "events", "method": "receipt-event-count", "source": "fleet-receipts"},
      "unknown_reasons": ["no-records", "unreadable", "incomplete-read"]
    },
    "spend": {
      "labels": {"unit": "credits", "method": "metered-cost-sum", "source": "fleet-cost-records"},
      "unknown_reasons": ["no-records", "unreadable", "incomplete-read", "unmetered"]
    }
  },
  "banned_phrases": [
    "vs", "vs.", "versus", "saved vs", "compared to", "compared with",
    "single agent", "single-agent", "baseline", "counterfactual",
    "faster than", "cheaper than", "better than", "instead of a"
  ]
}
```

## Rules

1. **No comparison wording.** No report text, label, reason or rendering
   uses a phrase from the pin's `banned_phrases`, matched without case at
   word edges. The report states what was measured here; it claims nothing
   about another product or another way of working.
2. **No invented starting point.** Every number is read or summed from a
   record on this machine. Nothing is subtracted from a guess of what might
   have happened otherwise.
3. **`unknown` is never `0`.** An unknown section has `state` and `reason`
   and nothing else: no `value`, no unit. A renderer shows it as unknown with
   its reason, never as `0` or a blank. A `0` appears only as a measured value.
4. **Nothing is sent.** Building or printing the report makes no network
   write, starts no upload and adds no telemetry. `sent` is always `false`
   and the last line of every rendering is the footer, exactly:
   `Measured on this machine. Nothing was sent.`
5. **Readers take the exact shape.** Every object is closed. A reader refuses
   a repeated JSON key at any depth and a non-finite number (`NaN`,
   `Infinity`) before it applies the schema.
6. **Private values stay out.** No absolute path, home folder, email address,
   account id, conversation text, prompt or tool output. Lanes appear by
   their [usage v1](usage.v1.md) lane id; repositories as `owner/name`.

## The report

| Field | Rule |
| --- | --- |
| `schema`, `kind` | `openwiz.audit.v1`, `report` |
| `measured_at` | When the report was built, UTC, whole seconds (`2026-12-15T12:00:00Z`) |
| `scope` | Always `this-machine` |
| `sent` | Always `false` |
| `sections` | Exactly `context_trimmed`, `usage`, `waste_avoided` and `spend`, in that order |
| `footer` | The pin's footer, exactly |

Each section is **measured** or **unknown**.

| `state` | Fields |
| --- | --- |
| `measured` | `value`, `unit`, `method`, `source` (and the section's own fields below), each `unit`, `method` and `source` exactly the pin's for that section |
| `unknown` | `reason`, one of that section's `unknown_reasons` in the pin, and nothing else |

| Reason | When |
| --- | --- |
| `no-records` | The source has no records on this machine |
| `no-before-state` | An applied recommendation has no recorded launch load from before it was applied |
| `unreadable` | A record exists but cannot be read or does not validate |
| `incomplete-read` | Some of the records the number depends on were read, not all |
| `unmetered` | No ticket has a metered cost; every cost record is unmetered |

A section is measured only when every record its number depends on was read.
There is no partial total in this version.

### 1. Context trimmed (`context_trimmed`)

Launch-loaded tokens before and after each applied `openwiz context apply`
recommendation ([context window v1](context-window.v1.md#apply-and-undo-answers)).

| Field | Rule |
| --- | --- |
| `value` | Integer `>= 0`: the sum over `applied` of `before - after` |
| `unit`, `method`, `label`, `source` | `tokens`, `utf8-bytes-div-4-ceil`, `estimate`, `context-apply-records` |
| `applied` | One or more rows: `agent` (`claude-code` or `codex`), `applied_at` (UTC, not after `measured_at`), `before` and `after` |

`before` and `after` are the agent's launch `known_tokens` total, by the
existing estimate (UTF-8 bytes divided by four, rounded up), recorded by the
apply itself just before and just after it changed the setting. `after` is
never above `before`. Every rendering of this number says `estimate`. When
any applied recommendation has no recorded before-state, the section is
`unknown` with `no-before-state`; with no applied recommendation it is
`unknown` with `no-records`.

### 2. Usage (`usage`)

The `openwiz usage --record` readings in its 14-day history
([usage v1](usage.v1.md#history)). Readings, not savings.

| Field | Rule |
| --- | --- |
| `value` | Integer `>= 1`: the number of readings counted in `lanes` |
| `unit`, `method`, `source` | `readings`, `usage-history-14d`, `usage-history` |
| `window` | `days` is `14`; `to` is `measured_at`; `from` is `to` minus 14 days |
| `lanes` | One or more rows, one per lane id and window label: `lane`, `window` (the reading's window label), `readings` (integer `>= 1`), `latest_used_percent` and `max_used_percent` (0 through 100, latest not above max), and `last_checked_at` inside `window` |

Only `signed-in` readings carry windows, so only they are counted. A
`signed-out` or `unavailable` line is not a reading. With no history file,
or no reading inside the window, the section is `unknown` with `no-records`.

### 3. Waste avoided (`waste_avoided`)

Counts of events that happened, read from the proof lines of
[receipt v1](receipt.v1.md#proof) for the fleets run from this machine.

| Field | Rule |
| --- | --- |
| `value` | Integer `>= 0`: the sum of the four `counts` |
| `unit`, `method`, `source` | `events`, `receipt-event-count`, `fleet-receipts` |
| `receipts` | Integer `>= 1`: how many receipts were read |
| `counts` | `duplicate_starts`, `unapproved_agents`, `left_running` and `caught_before_merge`, each an integer `>= 0` summed over the receipts |

Each count is the receipt line of the same name. When any of those lines is
`unknown` in any receipt read, the section is `unknown` with
`incomplete-read`. With no receipt, it is `unknown` with `no-records`.
A renderer shows the four counts beside the total.

### 4. Spend (`spend`)

Credits from the fleet's own cost records, as [receipt v1](receipt.v1.md#spend)
reads them.

| Field | Rule |
| --- | --- |
| `value` | Number `>= 0`: the sum of `credits` over metered rows |
| `unit`, `method`, `source` | `credits`, `metered-cost-sum`, `fleet-cost-records` |
| `metered_count`, `unmetered_count` | How many rows are metered (at least 1) and unmetered |
| `tickets` | One row per `repository` (compared without case) and `ticket`: `state` `metered` with `credits` (number `>= 0`) and `reason` `null`, or `state` `unmetered` with `credits` `null` and a non-empty `reason` |

Unmetered stays unmetered: an unmetered row adds nothing to `value`, is never
written as `0` credits, and a rendering says how many tickets were left out.
When no row is metered, the section is `unknown` with `unmetered`.

## Text form

The text form prints the four sections in order. A measured section prints
its value and unit, `(estimate)` for context trimmed, and its method and
source. An unknown section prints `unknown` and its reason. The last line is
the footer.

## Fixtures

[`fixtures/audit/`](fixtures/audit/) holds synthetic documents only.

| File | What it locks |
| --- | --- |
| `valid/complete.json` | Every section measured, including a measured `0` and an unmetered ticket |
| `valid/all-unknown.json` | Every section `unknown`, each with a reason and no value |

The invalid cases are built in memory from `complete.json`, one change each:
a number without its method or source, an unknown without a reason or with a
value, a total that disagrees with its rows, a sent report, comparison
wording, and the rest listed in the test. Boundary values the contract allows
(100 percent, a measured `0`, a reading at either edge of the window) are
checked to pass.

```sh
python3 -I contracts/fixtures/audit/test_fixtures.py
```
