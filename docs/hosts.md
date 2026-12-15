# Choose where agents run: home hosts and the overflow

This page is a **0.2.0 preview** until the [owner's live check in #3431](https://github.com/openwizdev/OpenWiz/issues/3431) passes. The rules it follows are the [hosts contract](../contracts/hosts.v1.md), and the fields are the [settings contract](../contracts/settings.v1.md)'s. The planned behavior is the [hosts spec in #3426](https://github.com/openwizdev/OpenWiz/issues/3426).

A **host** is a driver, named as its folder in [`adapters/`](../adapters/): `local` is your own machine, and every other driver is another place agents can run. Every example on this page is synthetic. In the examples, `boat` stands for any driver you turn on; none is a default.

## Each role's home, and the overflow

Each role has a **home host**: where its agents start first. Builders also get one **overflow host**: where new builders start when the builder home is full.

| Role | Starts on |
| --- | --- |
| Orchestrator (fleet threads) | `hosts.home.orchestrator` only |
| Builder, small builder and fixer | `hosts.home.builder`, then the overflow host `hosts.overflow.host` when the home is full |
| Reviewer | `hosts.home.reviewer` only |

Reviewers and fleet threads never spill to the overflow: they wait for room on their own home.

## Max agents and the spill

`hosts.max_agents` is how many agents may run on a home host at once, counting every role on it. It is not a spend cap.

- **Below max agents,** new builders start on the builder home.
- **At max agents,** the home is full and new builders start on the overflow host.
- **When home and overflow are both full,** the start waits for a later wake. Nothing starts, nothing is reported as failed, and it is tried again later.
- **Unset** (`null`, as in a new settings file): no spill. Every builder starts on its home, even with an overflow set.

A driver that has its own cap gets `max_agents` as that cap for the start and answers full itself. For any other driver, the launcher counts its own running starts on that host. `max_agents` never applies to the overflow host: it is full when its own driver says so. A full host is a signal to try the next host, never a failure. Any other refusal ends the start.

A run that started is woken and stopped on the host that started it, even after home fills up or you change these settings.

## Turned-on drivers only

Out of the box only `local` is on: a new settings file has every home on `local`, no overflow and `max_agents` unset. Every other driver, CloudRoom included, stays off until you turn it on. Nothing third-party runs unless you choose it.

- Settings refuses a home, overflow or project host whose driver is off, and leaves the file unchanged. Turn the driver on first.
- A driver still used as a home, the overflow or a project host can't be turned off. Point that setting at another turned-on driver first.
- If a role is left with no turned-on host, its start runs nothing and says exactly `no turned-on driver for the <role> role: turn one on in Settings, or tell Wiz`.

## Set it by telling Wiz or in Settings

Tell Wiz in the Wiz chat, or use the **Where agents run** card in the Settings tab. The card shows each role's home, its busy count (for example, 6 of 8 busy) and where builders go when the home is full. Change any of it there with one tap.

Each row shows a sentence for Wiz and the change it saves:

| Tell Wiz | Saved change |
| --- | --- |
| Turn on the boat driver | `changed drivers.boat: false -> true` |
| Put builders on boat when home is full | `changed hosts.overflow: null -> {"host":"boat","serves":"builder"}` |
| Home runs 8 agents at most | `changed hosts.max_agents: null -> 8` |
| Stop sending builders to an overflow | `changed hosts.overflow: {"host":"boat","serves":"builder"} -> null` |

Wiz saves each change with `openwiz settings set <path> <value> --by 'Wiz chat'`, and the Settings tab uses the same command. Only you start a change: an agent can only propose one, and it waits for your yes in Needs-you. Say "Undo" to put the last change back. To read what is set now:

```sh no-run: needs a home settings file
openwiz settings show hosts
openwiz settings show drivers
```

The busy count comes from `.openwiz/hosts.v1.json` in your home checkout, written each fleet tick. If that file is missing, unreadable or older than two fleet ticks, the card shows the count as unavailable, never as zero.

## One project's own hosts

A project can override only its hosts. `hosts.projects.<project>` gives one project (`owner/name`) an ordered list of 1 to 8 turned-on drivers, none twice. That list replaces every role's list for that project's agents, reviewers and fleet threads included. Every other project keeps its role's list, and nothing else changes.

The project's starts try the list in order: a full host moves on to the next, and when every host is full the start waits. With only `local` in the list, extra builders wait instead of spilling.

| Tell Wiz | Saved change |
| --- | --- |
| For example/widgets, run agents on local only | `changed hosts.projects.example/widgets: null -> ["local"]` |

## Projects with no home settings file

A project with no home settings file keeps reading `docs/agents/host.md` exactly as before, as [records v1, section 6](../kernel/records.v1.md#6-the-host-setting) says. Its one line lists 1 to 8 hosts in order, such as `Host: local` or `Host: local, boat`, and no `max_agents` applies.

When a home settings file exists, it decides for every project, and `docs/agents/host.md` is ignored without a warning. If a project's Roster also has a Driver column, the launcher prints one warning, exactly `hosts: the home settings file decides where agents run; the Roster's Driver column is ignored`.
