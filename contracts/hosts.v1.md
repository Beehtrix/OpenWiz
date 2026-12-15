# Hosts contract, version 1 (`openwiz.hosts.v1`)

Spec #3426 (hosts: a home host per role and one overflow host), ticket HO1
(#3427). This contract fixes how each start's ordered host list is made
from the home settings file, and the shape of the busy snapshot.
[`hosts.v1.schema.json`](hosts.v1.schema.json) pins the snapshot and the
fixture cases; [`fixtures/hosts/`](fixtures/hosts/) holds one fixture per
rule, and every reader runs them and must agree on each list and refusal.

Readers: launch-fleet's `role_hosts.py` and `host.py` (#3428), the busy
snapshot writer (#3429) and the Settings tab. It reads the settings file's
`hosts` and `drivers` sections, whose fields the
[settings contract](settings.v1.md) owns: `hosts.home.<role>`,
`hosts.overflow.serves`, `hosts.overflow.host`, `hosts.max_agents`,
`hosts.projects.<project>` and `drivers.<driver>`. It builds on
[records v1, section 6](../kernel/records.v1.md#6-the-host-setting) (the
ordered host line and the all-full wait), [driver v1, Full](../kernel/driver.v1.md#full)
and the [Roster](roster.v1.md), and changes none of them.

**This contract grants nothing.** It starts, installs and turns on nothing.
A fixture that passes proves the contract is consistent, never that any
host is live. Every example is synthetic: the projects are `example/...`
and the hosts are driver names.

## Which file decides

- **A home settings file decides,** for every role of every project.
- **Without one,** the project's `docs/agents/host.md` decides exactly as
  records v1 section 6 says, with #3028's ordered form, for every role:
  the list is its `Host:` line, and no `max_agents` applies.
- **A settings file and a Roster with a Driver column:** the settings file
  decides the host, and the launcher prints one warning naming both,
  exactly `hosts: the home settings file decides where agents run; the Roster's Driver column is ignored`.
  A settings file and a `host.md` file: the settings file decides, with no
  warning.

## Each role's list

With a home settings file, a start's ordered host list is:

| Role | List |
| --- | --- |
| `builder`, `small_builder`, `fixer` | `hosts.home.builder`, then `hosts.overflow.host` when an overflow is set and `hosts.max_agents` is not null |
| `reviewer` | `hosts.home.reviewer` only: a reviewer never spills |
| `orchestrator` (fleet threads) | `hosts.home.orchestrator` only |

- **Project override.** When `hosts.projects.<project>` names the start's
  project (`owner/name`), that ordered list, in #3028's ordered form (1 to
  8 drivers, none twice), replaces every role's list for that project only.
  It changes nothing else, and every other project keeps its role's list.
  Every driver it names must be turned on: an override naming an off
  driver is refused, as the settings contract's rule 10 refuses it.
- **Turned-on drivers only.** A host whose `drivers.<driver>` is not `true`
  is dropped from every list, and a driver is listed once. The settings
  writer never saves a home or overflow host that is off (settings rule
  10); the drop is every reader's own guard, so an off driver is never
  started. A start whose list is empty starts nothing and refuses with
  exactly `no turned-on driver for the <role> role: turn one on in Settings, or tell Wiz`,
  `<role>` the starting role as the settings file names it.

## Max agents and full

`hosts.max_agents` is how many agents may run at once on a home host (any
driver named in `hosts.home`), counting every role on that host. It never
applies to a host that is only the overflow or only in a `host.md` line.

- **A driver with #3028's cap** (its README's `Cap:` line names a variable,
  driver v1 F5, such as `OPENWIZ_LOCAL_MAX` or `OPENWIZ_BOAT_MAX`): the
  launcher passes `max_agents` as that variable for that start, so the
  driver itself answers full, its `next` exactly
  `this host is full: start on the next host, or wait for a free place`.
- **Any other driver:** the launcher counts its own running starts saved on
  that host (starting, or last turn running, as #3028 counts) and, at
  `max_agents`, treats the host as full without calling the driver.
- **Unset** (`null`): no spill. The overflow is left out of the builder's
  list, and every builder starts on home, as today.

A start tries its list in order as records v1 section 6 says: a full host
moves on to the next, any other refusal ends the start, and when every host
is full the start waits for a later wake; it is not a failed start. A wake
or a stop always uses the run's saved host (records v1, H2), unchanged.

## The busy snapshot

`.openwiz/hosts.v1.json` in the home checkout, one JSON object:

| Field | What |
| --- | --- |
| `schema` | `openwiz.hosts.v1` |
| `read_at` | UTC time, `YYYY-MM-DDTHH:MM:SSZ`, when the counts were read |
| `hosts` | one entry per host in use, each driver once |
| `hosts[].driver` | the driver's name |
| `hosts[].home_for` | the roles (`orchestrator`, `builder`, `reviewer`) that call it home |
| `hosts[].overflow` | `true` for the one overflow host, else `false` |
| `hosts[].running` | agents running there, counted as above |
| `hosts[].max_agents` | `hosts.max_agents` for a home host, else `null` |
| `hosts[].full` | `true` exactly when `max_agents` is set and `running` has reached it |

A reader treats a missing file, a file the schema or these rules refuse, or
a `read_at` older than two fleet ticks (or later than now) as
**unavailable**, never as zero running.

## The rules and their fixtures

Each case fixture holds a synthetic settings file's `hosts` and `drivers`
sections (or `null` for none), the project's `host.md` text, the Roster's
Driver column, a role, a project, the drivers with a cap variable, the
running counts, the fake drivers that answer full, and the expected list,
start and warning, or the refusal.

| Rule | Fixtures in `valid/` |
| --- | --- |
| Builder spill, counted and capped | `builder-spill.json`, `builder-spill-capped.json` |
| Small builder and fixer follow | `small-builder-follows.json`, `fixer-follows.json` |
| Reviewer, no spill | `reviewer-no-spill.json` |
| Orchestrator home | `orchestrator-home.json` |
| Max agents unset | `max-agents-unset.json` |
| Off driver dropped | `off-driver-dropped.json` |
| Empty list refused | `empty-list-refused.json` |
| Project override | `project-override.json`, `project-override-other.json` |
| No settings file | `no-settings-host-md.json` |
| Settings and Roster | `settings-and-roster.json` |
| Busy snapshot | `snapshot.json`, `snapshot-fresh.json`, `snapshot-stale.json`, `snapshot-missing.json`, `snapshot-bad.json` |

[`invalid/expect.json`](fixtures/hosts/invalid/expect.json) names each
refused fixture with its field and whether the schema or the check after
it refuses: an off driver in an override (check), a negative `max_agents`
(schema) and a busy snapshot without `read_at` (schema). JSON Schema can't
compare one section with another, so every reader checks after the schema
that an override names only turned-on drivers and that a snapshot names
each driver once, has at most one overflow and is `full` exactly as above;
the fixture test's `rule_errors` is the reference.

```sh
python3 -I contracts/fixtures/hosts/test_fixtures.py
```

It runs the schema over `valid/` and `invalid/`, reads each case with the
reference reader `hosts_for`, checks each settings section against the
settings contract's schema, the exact texts above against driver v1, and
that nothing real appears. Its red run is in `evidence/red.txt`.

## Gaps

- The fixtures prove the contract agrees with its schema and rules; they
  prove no launcher. #3428's and #3429's tests must run them.
- Which driver has a cap variable is each driver's README (`Cap:`); the
  fixtures give it as `caps`.
