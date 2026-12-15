# Cron and systemd runner rules v1

These rules follow the [runner contract](runner.v1.md) and the
[loop format](../format/loop.v1.md). Cron uses the user's crontab on Linux or
macOS. systemd uses the user's timer manager on Linux. The user chooses the
runner and an explicit starter, `t3` or `harness:<name>`. Apply without a
starter is refused. Neither runner supplies a default.

Plan shows the exact bytes for the marked job or pair, the changes to existing
managed objects and every refusal. Keep the loop file and starter binding in
local state keyed by project and loop id. The bound starter starts a fresh
thread or session. If it cannot honor an explicit agent choice or grant
exactly the secrets named in the file, refuse the loop.

## Crontab job

```text
{cron} openwiz loop fire {id} --project {project} --starter {starter} # {name} [wizloop:{id}]
```

Write one scheduled job line. In this template, `{project}` is the absolute
project directory quoted as one POSIX shell argument. The marker is at the end
of the shell comment. Refuse control characters in the project path and
percent signs in the cron project path or name. Cron processes a percent
before the shell sees its quotes or comment.

Use the five loop cron fields. A step on a single number starts at that
number and runs through the field's upper bound. Expand such a step, or
one written with three or more digits, into an ascending numeric list.
When both day fields are restricted and one contains a wildcard step,
expand that field too so cron uses day-of-month **or** weekday matching.
Refuse a schedule the target cron still cannot express exactly.

## Crontab time zone

```text
CRON_TZ={zone}
```

If the job's effective zone is the requested zone, the job line needs no
additional settings. Otherwise require proven `CRON_TZ` support and a known
zone to restore. Write the new zone immediately before the job and restore
the previous effective zone immediately after it. The machine zone is the
effective zone when no earlier assignment changes it. Treat the two
assignments as part of the managed block only when their ownership and exact
bytes are recorded and verified. This preserves the scheduling zone of
every other line. See [Cronie's crontab manual](https://github.com/cronie-crond/cronie/blob/master/man/crontab.5).

## User service

```text
[Unit]
Description={name} [wizloop:{id}]

[Service]
Type=oneshot
ExecStart=openwiz loop fire {id} --project {project} --starter {starter}
```

## User timer

```text
[Unit]
Description={name} [wizloop:{id}]

[Timer]
{calendar}
AccuracySec=1us
Unit=wizloop-{id}.service

[Install]
WantedBy=timers.target
```

The pair is `wizloop-<id>.service` and `wizloop-<id>.timer` in
`~/.config/systemd/user/`, each with a final newline. The matching two
markers identify one managed pair. Escape literal `%` as `%%` in the
description and command. In the project argument, double `$` and escape
quotes and backslashes inside double quotes. Both templates use literal
arguments without a shell.

For cron triggers, write `OnCalendar=` with any year, the requested month
and day, hour, minute, second `00`, and the requested timezone. Keep bare
wildcards, and expand other numeric fields into ascending two-digit lists.
Use weekday names in Monday-through-Sunday order. If both day fields are
restricted, use two `OnCalendar=` entries to preserve the union. Write the
day-of-month entry first when it has a matching date. A day-of-month entry
without a matching date is omitted. Refuse when no exact calendar remains.
See [systemd.time](https://www.freedesktop.org/software/systemd/man/latest/systemd.time.html)
and [systemd.timer](https://www.freedesktop.org/software/systemd/man/latest/systemd.timer.html).

For `at`, write one absolute UTC calendar entry. For `in`, resolve one
absolute UTC deadline using the apply plan's time and the loop's delay in
elapsed minutes, hours or days. Retain that deadline across retries. Write
fractional seconds only when present, to exact microsecond precision, with
trailing zeroes removed. Refuse a new deadline in the past, or a time or
precision systemd cannot represent. The timer has one deadline for a
one-shot trigger.

## Apply and read back

Read before any write. Replace only the marked line or the matching unit
pair and any verified zone lines belonging to the job. Refuse a duplicate
marker or unowned unit-name collision. Install the complete crontab or
stage each unit before replacement. For systemd, reload and enable the
timer after both files match the plan. Read back before reporting success.
An unreadable snapshot prevents a write. A failed read after a write leaves
the apply unconfirmed. On retry, read the scheduler again and reconcile only
the owned bytes still needing change. A matching job or pair requires no
rewrite. An unconfirmed apply is a failed apply.

Export reads managed jobs and pairs together with their recorded loop and
starter bindings. It writes a loop file only when those inputs describe the
scheduler object exactly. An unreadable or unmatched object is refused.

## Fire

`openwiz loop fire` runs the check by its shebang with the loop's timeout,
params and only the granted secrets. Keep secret values out of plans,
unit files, crontabs and logs. On check output, pass the output as data
with the loop prompt to the bound starter, `t3 thread start` or the
named harness's headless command. A failed starter is a failed run.

| Check outcome | Agent starts | Success record |
| --- | --- | --- |
| quiet | 0 | quiet |
| output | 1 | ok |
| no check | 1 | ok |
| failed | 0 | - |

Exit 0 or 1 with empty stdout is quiet. Either exit with stdout is output.
Other exits and timeouts fail even when they printed something. A quiet run
appends `<UTC> <id> quiet check printed nothing` to `<state>/<id>/ok.log`.
Append an `ok` line only after the starter succeeds.

## Refusals

| Code | Field | Message |
| --- | --- | --- |
| `cron-timezone` | `trigger.timezone` | this crontab cannot scope the requested timezone |
| `cron-expression` | `trigger.cron` | this cron cannot express the schedule exactly |
| `cron-once` | `trigger.at`, `trigger.in` | cron has no one-shot trigger |
| `systemd-calendar` | `trigger.cron`, `trigger.at`, `trigger.in` | no exact calendar event is available |
| `no-webhook` | `trigger.webhook` | this runner has no webhook trigger |
| `cron-starter` | `starter` | choose t3 or a named harness starter |
| `cron-thread` | `thread` | this runner starts a fresh thread or session |
| `cron-agent` | `agent` | the starter cannot honor this agent choice |
| `cron-secrets` | `secrets` | the starter or check cannot receive exactly these grants |
| `cron-text` | `name`, `project` | this field cannot be written safely in the scheduler |
| `cron-read` | `scheduler` | scheduler read failed before changes could be confirmed |
| `cron-marker` | `id` | the scheduler marker is ambiguous or the unit name is already owned |

The [fixtures](fixtures/cron/) validate a loop file, compare exact job and
unit bytes, and cover refusals, check outcomes and a failed read followed
by an idempotent retry on synthetic scheduler state. Run
`python3 -I ci/validate.py` from WizLoops.
