# Using OpenWiz from a terminal

OpenWiz's command line is for agents, scripts and people alike: explicit commands, each with `--json`. It is a thin client: nothing here adds a CloudRoom operation or a safety limit. People who want a visual view use [the app](https://openwiz.dev/app).

## Explicit commands

- `openwiz help --agent` prints one compact JSON catalogue of every shipped command, flag, effect, result schema and exit code ([`contracts/cli.v1.md`](../contracts/cli.v1.md)). It reads no source and writes no state.
- Every command but `help --agent` (always JSON) and `github token` (the token alone) takes `--json` and then prints exactly one document on stdout, its existing report or an `openwiz.cli-error.v1` error. Exit codes are fixed per command in the catalogue.
- Explicit commands never prompt or wait for a terminal.
- `openwiz` with no arguments prints the help (`openwiz --help`) in a terminal. Piped, it is a usage error (exit 2), as is `openwiz ui`.

## Experimental

`tools/memo` is not an `openwiz` command and is not in `help --agent`. Any harness can run `python3 -I tools/memo/memo.py`. See [MeMo](memo.md).

## `openwiz settings show`

From the home checkout, run `openwiz settings show [<path>] [--json]`
to read `.openwiz/settings.json`. A path selects one value, for example
`roles.reviewer.model`. Escape a literal dot with `\.` and a literal
backslash with `\\`. Each key's `last_used_at` comes from the home
key-use log and reads `never` when no use is recorded.

The command exits 3 with a missing-file answer when no settings file
exists, 1 on a failed read or invalid file, and 2 for invalid arguments
or a path that selects no value. See the
[settings command contract](../contracts/settings-cli.v1.md) for JSON answers.

## `openwiz settings set`

From the home checkout, run
`openwiz settings set <path> <value> --by <settings tab|Wiz chat> [--json]`
on the owner's request. Pass the source as one argument, for example
`openwiz settings set telemetry false --by 'Wiz chat' --json`.
The value is one argument and keeps its JSON type when it is valid JSON.
Use the same member path escaping as `show`.

The command validates the whole proposed file against the stored settings
contract. It checks new or changed model picks and accounts against the saved
offered-models snapshot, and new or changed driver entries against the installed
drivers. It refuses an invalid change with exit 5 and leaves the file byte for
byte unchanged. A successful save reports the old and new value and keeps the
ten most recent earlier versions. See the
[settings command contract](../contracts/settings-cli.v1.md) for exit codes and
JSON answers.

## `openwiz settings undo` and `openwiz settings history`

From the home checkout, run `openwiz settings history [--json]` to list up to
ten earlier versions, newest first. Each entry has the time, the source of
the change, and the paths that changed from the preceding retained version.
The path list is empty when the preceding version is unavailable.

On the owner's request, run
`openwiz settings undo [<n>] --by <settings tab|Wiz chat> [--json]`.
For example, `openwiz settings undo 3 --by 'Wiz chat' --json` restores the
values from three versions back as a new version. The default is one version
back. Undo can itself be undone. A request beyond the retained history exits
5 and leaves the settings file unchanged. See the
[settings command contract](../contracts/settings-cli.v1.md) for JSON answers.

## `openwiz usage`

From the home checkout, run `openwiz usage [--json] [--record]` to read usage
meters from each driver marked on in `.openwiz/settings.json` and merge their
lanes by label. Off drivers are never executed and report `unavailable: driver off`
for any configured account or budgeted lane. A driver that times out, refuses,
returns invalid output or has no `usage` command reports `unavailable` with its
fixed reason and never zero.

Budgets from `.openwiz/settings.json` are attached with their margin and pace
against `.openwiz/usage/history.v1.jsonl` (see the
[usage contract](../contracts/usage.v1.md) and
[optional driver usage](../kernel/driver.v1.md#optional-usage)). Without
`--record`, nothing is written. With `--record`, readings are appended to
`.openwiz/usage/history.v1.jsonl` and entries older than 14 days are dropped.
The command exits 0 on a usage report, 3 when `.openwiz/settings.json` is
missing, 2 for invalid arguments and 1 for unreadable or invalid settings or
history or a failed write.

## `openwiz loop new`

Run `openwiz loop new "<description>" [--id <id>] [--name <name>] [--out <path>] [--timezone <zone>] [--cron <expr>] [--project <project>] [--runner github-actions --repo-dir <dir> [--starter <starter>] [--utc] [--harnesses <file>]] [--yes] [--json]`
to turn a plain-words schedule description (for example, `"every morning at 8, summarize what merged overnight"`) into a valid WizLoops Markdown file and show the exact plan.

Without `--yes`, `openwiz loop new` writes nothing and applies nothing. With `--yes`, it writes the new loop file without overwriting an existing file (exiting 5 if the target already exists) and applies it when a host (`--project` or `--runner github-actions --repo-dir`) is given; for `--runner github-actions`, relative paths write inside `--repo-dir`, and if host apply fails, the error is reported on stderr and the newly written loop file is removed so the same command can be retried safely. Default loops such as `loops/fleet-wake.md` are ordinary files in your project that you can edit, replace, or turn off on their host (`room-cli loop pause <loop-id>` on Cloudroom or disabling/deleting `.github/workflows/wizloop-<id>.yml` on GitHub Actions); updates and reinstalls keep edited loop files unchanged.
