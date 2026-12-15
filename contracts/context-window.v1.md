# Context window v1

`openwiz.context-window.v1` is the one data format for what each coding agent
loads into its context window before the user types: `openwiz context` prints
it and the app's Context panel reads it. CW1 of spec #4892 (0.2.0), ticket
#4893. [`context-window.v1.schema.json`](context-window.v1.schema.json) is the
schema; [`fixtures/context-window/`](fixtures/context-window/) holds the
synthetic golden homes, golden reports, answers and broken fixtures.

It is named for the context window to keep it apart from
`openwiz.context-engine.v1`, the conversation engine (#3737).

**Implementation boundary.** CW1 ships the shapes, the rules below and the
command's skeleton: show prints an honest report in which every agent is
`unknown` (`not-read`) and nothing is recommended, and apply and undo refuse
with `not-built`. The later tickets fill in their own files: what loads and the
estimate (CW2, #4895), skill triggers (CW3, #4896), recommendations (CW4,
#4898), apply and undo (CW5, #4903), the app panel (CW6, #4900) and the measured
margin (CW7, #4901). Fixture proof establishes no live behaviour.

## Privacy

Every object in the schema is closed. A report or answer carries no
conversation text, prompt, tool argument or tool output, no description of a
skill, no absolute path, no home folder and no account id. The project appears
by its folder name only; files appear by their path relative to the agent's
config folder (origin `user`) or to the project root (origin `project`). Skill
use is read as skill names only: nothing else from a session log is stored,
printed or passed on. Nothing leaves the computer: no network call, no child
process, and OpenWiz never starts a tool server.

## The report

| Field | Meaning |
| --- | --- |
| `schema`, `kind` | `openwiz.context-window.v1`, `report` |
| `read_at` | When it was read, UTC, whole seconds (`2026-11-30T12:00:00Z`) |
| `project.folder` | The project root's folder name. The project root is the nearest folder at or above the current directory holding `.git` (a folder or a file); with none, the current directory |
| `window` | `days` is always `14`; `from` is `read_at` minus 14 days; `to` is `read_at` |
| `estimate` | `method` `utf8-bytes-div-4-ceil`, `label` `estimate`, and `margins` per agent family |
| `agents` | Exactly two entries, `claude-code` then `codex` |
| `recommendations` | Zero or more, in the order below |

An **agent entry** is one of:

- `installed`: its `config_folder` is `default` or `moved` (moved by its
  config-folder setting), with its `items` and `totals`;
- `not-installed`: its config folder does not exist;
- `unknown`, with `reason` `not-read` (this build does not read agent folders)
  or `unreadable` (the folder exists but can't be read). Never shown as empty.

An **item** has `kind` (`skill`, `instruction-file`, `tool-server`), `name`,
`origin` (`user`, `project`, `plugin`, `openwiz`), `loads` (`launch` or
`on-demand`) and `tokens`: `{"state": "estimate", "value": n}` or
`{"state": "unknown", "reason": r}`, where `r` is `not-started` (a tool server
whose tool list the agent has not stored), `unreadable` or `not-read`. A skill
also has `triggers`: `{"state": "count", "value": n}` or `{"state": "unknown",
"reason": r}` with `r` `unparseable-log`, `unreadable` or `not-read`; no other
kind has `triggers`. An unknown is never written as zero.

Items are ordered by kind (`skill`, `instruction-file`, `tool-server`), then
origin (`user`, `project`, `plugin`, `openwiz`), then name in byte order.

The **totals** count only `launch` items: `known_tokens` is the sum of their
known estimates and `unknown_items` how many have unknown tokens. `on-demand`
items are listed with their own estimate and left out of the totals.

## The estimate

Every count is the item's UTF-8 bytes divided by four, rounded up
(`ceil(bytes / 4)`), labelled `estimate` in JSON and "about" on every surface.
There is no shared offline tokenizer for both agents, and a vendor's online
counter would send text off the computer.

| Item | Its bytes |
| --- | --- |
| A skill that loads at launch | Its name followed directly by its description, as the agent lists them (below) |
| A skill that loads on demand | Its whole `SKILL.md` |
| An instruction file | The whole file, or, for Codex project files, the part inside `project_doc_max_bytes` |
| A tool server | Unknown, `not-started`: OpenWiz never starts a server, and neither agent stores a tool list at a documented place |

The **margin** is per agent family: `claude` for Claude Code, `gpt` for Codex.
It comes from the margin file, `contracts/context-window.v1.margin.json`, which
the maintainers' calibration writes (CW7) and the build embeds. Until that file
holds a measured band for a family, the family is `{"status": "unmeasured"}`.
A measured band is `{"status": "measured", "low_percent": l, "high_percent": h,
"measured_on": "YYYY-MM-DD", "counter": "<the official counter used>"}`: the
real count lies between the estimate times `1 + l/100` and `1 + h/100`. The
margin file is `{"schema": "openwiz.context-window-margin.v1", "families":
{"claude": <margin>, "gpt": <margin>}}` (`$defs/margin_file`).

## What loads, per agent

Read-only check of the agents' public docs and source, 2026-11-30. Claude Code
docs: [skills](https://code.claude.com/docs/en/skills),
[memory](https://code.claude.com/docs/en/memory),
[MCP](https://code.claude.com/docs/en/mcp),
[.claude directory](https://code.claude.com/docs/en/claude-directory),
[settings](https://code.claude.com/docs/en/settings). Codex docs:
[skills](https://learn.chatgpt.com/docs/build-skills),
[AGENTS.md](https://learn.chatgpt.com/docs/agent-configuration/agents-md),
[config reference](https://learn.chatgpt.com/docs/config-file/config-reference),
[advanced config](https://learn.chatgpt.com/docs/config-file/config-advanced),
[MCP](https://learn.chatgpt.com/docs/extend/mcp); Codex source
`openai/codex` at commit `092fc09d9a5cfa67a512b4af673cc0ba7dc4402a`, cited by
path below.

A skill folder holding `.openwiz-skill` whose content is
`openwiz.skill-copy.v1`, a newline, 40 lowercase hex digits and a newline is a
copy OpenWiz installed: origin `openwiz`, wherever it sits.

### Claude Code

- **Config folder:** `CLAUDE_CONFIG_DIR` when set and not empty (`moved`),
  otherwise `$HOME/.claude` (`default`). "Every `~/.claude` path on this page
  lives under that directory instead" (.claude directory). Installed when that
  folder exists.
- **Skills at launch:** `<config>/skills/*/SKILL.md` (origin `user`);
  `.claude/skills/*/SKILL.md` in each folder from the project root down to the
  current directory (`project`); and the skills of each enabled plugin
  (`plugin`): a plugin is enabled when `enabledPlugins["<plugin>@<market>"]` is
  `true` in the last of `<config>/settings.json`, `.claude/settings.json` and
  `.claude/settings.local.json` that sets it, and its skills are
  `<installPath>/skills/*/SKILL.md`, with `installPath` from
  `<config>/plugins/installed_plugins.json`. A plugin skill is named
  `<plugin>:<skill>`. "Claude Code loads a listing of skill names and
  descriptions into context" (skills).
- **What a skill costs:** its name (frontmatter `name`, else the folder name)
  and its description: frontmatter `description`, then one space and
  `when_to_use` when present, cut at 1,536 characters: "the combined
  `description` and `when_to_use` text is truncated at 1,536 characters in the
  skill listing" (skills).
- **Turned off already:** `skillOverrides` (below) set to `off` leaves the skill
  out; `name-only` counts the name alone; `user-invocable-only` and frontmatter
  `disable-model-invocation: true` keep the description out of context, so the
  skill is `on-demand` ("Description not in context, full skill loads when
  invoked", skills).
- **Instruction files at launch:** `<config>/CLAUDE.md` and
  `<config>/rules/**/*.md` (`user`); `CLAUDE.md`, `.claude/CLAUDE.md`,
  `CLAUDE.local.md` and `.claude/rules/**/*.md` in each folder from the project
  root down to the current directory (`project`); and each file a launch file
  imports with `@path`, up to four hops, with its importer's origin. "CLAUDE.md
  and CLAUDE.local.md files in the directory hierarchy above the working
  directory are loaded at launch. Files in subdirectories load on demand."
  (memory). A rules file whose frontmatter has `paths:` is `on-demand`: "Rules
  without `paths` frontmatter are loaded at launch" (memory).
- **Tool servers:** each `mcpServers` key in the project's `.mcp.json`
  (`project`), in `$HOME/.claude.json` (or `<config>/.claude.json` when moved)
  at the top level (`user`) and under its entry for the project root
  (`project`). "Only tool names and server instructions load at session start"
  with tool search on by default (MCP), and those are known only once the
  server runs: tokens `unknown`, `not-started`.
- **Not read in 0.2.0, and so missing from the totals:** managed policy files,
  auto memory (`MEMORY.md`, whose project folder naming is not documented),
  skills and instruction files in folders below the current directory (they
  load on demand), `--add-dir` folders, plugin tool servers, and skills built
  into Claude Code itself.

### Codex

- **Config folder:** `CODEX_HOME` when set and not empty (`moved`), otherwise
  `$HOME/.codex` (`default`). "Codex stores its local state under `CODEX_HOME`
  (defaults to `~/.codex`)" (advanced config). Installed when that folder exists.
- **Skills at launch:** `$CODEX_HOME/skills/*/SKILL.md` and
  `$HOME/.agents/skills/*/SKILL.md` (`user`); `.agents/skills/*/SKILL.md` in each
  folder from the project root down to the current directory, and
  `.codex/skills/*/SKILL.md` of a trusted project (`project`). Source:
  `codex-rs/ext/skills/src/host_roots.rs` (`roots_from_layer_stack`,
  `repo_agents_skill_roots`). "start with each skill's name and description,
  then load the full `SKILL.md` instructions when they decide to use that
  skill" (skills).
- **What a skill costs:** its name (frontmatter `name`, else the folder name,
  at most 64 characters) and its description with every run of white space
  made one space (`codex-rs/skills/src/parser.rs`). Codex also lists each
  skill's path; the margin covers it.
- **Turned off already:** a `[[skills.config]]` entry with `enabled = false`
  in the user's `$CODEX_HOME/config.toml`, by `name` or by `path`; the last
  matching entry wins.
- **Instruction files at launch:** in `$CODEX_HOME`, the first non-empty of
  `AGENTS.override.md` and `AGENTS.md` (`user`); in each folder from the project
  root down to the current directory, the first of `AGENTS.override.md`,
  `AGENTS.md` and the names in `project_doc_fallback_filenames` (`project`),
  together capped at `project_doc_max_bytes` (32 KiB by default). "Codex
  includes at most one file per directory." (AGENTS.md).
- **Tool servers:** each `[mcp_servers.<name>]` table in `$CODEX_HOME/config.toml`
  (`user`) and in the project's `.codex/config.toml` when the project is
  trusted (`project`). A project is trusted when the user's config has
  `[projects."<project root>"]` with `trust_level = "trusted"`. "Codex loads
  project-scoped config files only when the project is trusted" (advanced
  config). Its tools: `unknown`, `not-started`.
- **Not read in 0.2.0, and so missing from the totals:** admin skills
  (`/etc/codex/skills`), Codex's own system skills (`$CODEX_HOME/skills/.system`),
  plugin skills (their install layout is not documented) and managed
  configuration.

## Which skills triggered

Over the window, in this project only, reading only skill names. Claude Code's
transcript and Codex's rollout formats are not public interfaces: Claude Code's
docs list the transcript's location and contents but not its format, and Codex
documents neither (checked 2026-11-30). These rules follow the formats each
agent writes today, with synthetic logs in the fixtures; a log they can't parse
makes the counts it could affect `unknown`, never zero.

- **Claude Code:** the logs are `<config>/projects/<key>/*.jsonl`, where `<key>`
  is the project root's absolute path with every character other than an ASCII
  letter or digit replaced by `-`. Each line is one JSON object. A line counts
  when its `timestamp` is inside the window and its `cwd` is the project root
  or a folder inside it, and either
  - it is `"type": "assistant"` and its `message.content` holds a `tool_use`
    block named `Skill` whose `input.skill` names a listed skill: one trigger
    of that skill; or
  - it is `"type": "user"` and its `message.content` text holds
    `<command-name>/S</command-name>` where `S` is a listed skill: one trigger
    of `S`.

  Nothing else in a line is kept. A file in that folder with a line that is not
  JSON, or a `.jsonl` file that can't be read, makes every Claude Code skill's
  count `unknown` (`unparseable-log` or `unreadable`).
- **Codex:** the logs are `$CODEX_HOME/sessions/**/rollout-*.jsonl`. A file whose
  first line is a `session_meta` with `payload.cwd` the project root or a
  folder inside it belongs to this project; any other file is skipped. A line
  counts when its `timestamp` is inside the window, it is a `response_item`
  whose `payload.type` is `function_call` or `custom_tool_call`, and its
  `arguments` or `input` text holds the absolute path of a listed skill's
  `SKILL.md`: one trigger of that skill. Codex has no skill event, so reading a
  skill's instruction file is the trigger; a listing never reads it. A
  `rollout-*.jsonl` (or compressed `rollout-*.jsonl.zst`) file changed inside
  the window that can't be read or parsed, or has no `session_meta` first line,
  makes every Codex skill's count `unknown`.

## Recommendations

In 0.2.0 one action, `turn-off-for-project`. A skill is recommended only when
it loads at launch, its tokens and its count are known, its count is zero, and
no word of its name or description is one of the project's words. A word is a
run of ASCII letters and digits, compared in lower case. The project's words
come from the files under the project root, skipping folders whose name starts
with `.` and `target`, `node_modules`, `vendor` and `dist`:

| A file named or ending | Adds |
| --- | --- |
| `Cargo.toml`, `.rs` | `rust`, `cargo` |
| `pyproject.toml`, `requirements.txt`, `.py` | `python`, `pip` |
| `package.json`, `.js`, `.mjs`, `.cjs` | `javascript`, `node`, `npm` |
| `.ts`, `.tsx` | `typescript` |
| `go.mod`, `.go` | `golang` |
| `Gemfile`, `.rb` | `ruby` |
| `pom.xml`, `build.gradle`, `.java`, `.kt` | `java`, `kotlin`, `gradle`, `maven` |
| `.swift`, `Package.swift` | `swift` |
| `.c`, `.h`, `.cpp`, `.cc`, `.hpp` | `c`, `cpp` |
| `.sql` | `sql` |
| `.html`, `.css` | `html`, `css`, `web` |
| `Dockerfile` | `docker` |

Recommended skills are grouped per agent into at most two recommendations: one
`can-apply` holding every skill the agent's switch reaches, and one
`cant-apply` holding the rest. `skills` are in byte order; `tokens_saved` is
the sum of their estimates. Recommendations are ordered by `tokens_saved`,
largest first, then agent, then id. No model call and no market data.

- **id:** `ctx-` and the 64-bit FNV-1a hash, as 16 lowercase hex digits, of the
  UTF-8 text `<agent>`, `turn-off-for-project`, the project folder and each
  skill, joined by single newlines with no trailing newline. The same skills in
  the same project give the same id; a changed set gives a new one, so an old
  id is stale.
- **reason:** for one skill, `This skill hasn't triggered in this project in 14
  days and doesn't name its languages, frameworks or file types.`; for `n`
  skills, `These n skills haven't triggered in this project in 14 days and don't
  name its languages, frameworks or file types.`
- **apply:** `{"state": "can-apply", "setting": {"file":
  ".claude/settings.local.json", "key": "skillOverrides"}}`, or `{"state":
  "cant-apply", "reason": <one of the reasons below>}`.

## The per-project switch

| Agent | Switch | Reaches | Can't-apply reason |
| --- | --- | --- | --- |
| Claude Code | `skillOverrides` in the project's `.claude/settings.local.json`: `{"skillOverrides": {"<skill>": "off"}}`; values `on`, `name-only`, `user-invocable-only`, `off` (skills); the local settings file is the project's own uncommitted one (settings) | User and project skills | A plugin skill: "Plugin skills are not affected by `skillOverrides`. Manage those through `/plugin` instead." (skills). Reason: `Claude Code can turn a plugin's skill off only with its whole plugin, which OpenWiz never offers.` |
| Codex | None for one project | Nothing | Codex reads `[[skills.config]]` only from the user's own configuration and the session's flags, never from a project's `.codex/config.toml`: `skill_config_rules_from_stack` keeps only `ConfigLayerSource::User` and `SessionFlags` layers (`codex-rs/config/src/skills_config.rs`), and the docs place the entries in `~/.codex/config.toml` (skills). A user-wide entry would touch every project. Reason: `Codex reads its per-skill switch only from the user's own configuration, never a project's, so OpenWiz can't turn a skill off for one project.` |

So in 0.2.0 every Codex recommendation is `cant-apply`.

## Apply and undo answers

`openwiz context apply <id>` answers `kind: apply` with `outcome`:

- `preview` (without `--yes`): `agent`, `setting` and `changes`, each
  `{"skill", "from", "to"}` with values `absent`, `on`, `name-only`,
  `user-invocable-only` or `off`; nothing changes;
- `applied` (with `--yes`): the same, plus `undo_id` (`undo-` and 16 lowercase
  hex digits);
- `refused`: `reason` `not-built`, `unknown-id` (including a stale id),
  `cant-apply` or `unreadable-setting`, and a plain `message`; nothing changes.

`openwiz context undo <undo_id>` answers `kind: undo` with `restored` (`agent`,
`setting`, `changes`) or `refused` (`not-built`, `unknown-id`,
`changed-since-apply`, `unreadable-setting`). Apply changes only the named
project setting and an undo record in the OpenWiz state folder; undo restores
the setting byte for byte, removing a settings file the apply created. Neither
deletes, moves or edits a skill, changes a user-wide setting or touches
another project. The undo record's format belongs to the apply module.

## The command

`openwiz context [--json]`, `openwiz context apply <id> [--yes] [--json]` and
`openwiz context undo <undo_id> [--json]` are listed in `openwiz help --agent`
as `context`, `context.apply` and `context.undo`. Show prints human text by
default and the report with `--json`. Exits: `0` printed (or, for apply,
previewed or applied; for undo, restored), `1` a failed read, write or output,
`2` a usage error (with `--json`, an `openwiz.cli-error.v1` document), `5`
refused.

## Fixtures

All invented: no real account, project or conversation.

- `homes/<name>/fake-home/` is a synthetic home folder and `case.json` names the
  current directory, the environment and the golden report. The test copies a
  home into a sandbox first: a name starting `dot-` becomes `.` (so `dot-claude`
  is `.claude`), a trailing `.in` is dropped (`CLAUDE.md.in` is `CLAUDE.md`),
  and `@HOME@` (the sandbox home), `@PROJECT_KEY@` (the Claude Code key of the
  project root) and `@DAYS_AGO_<n>@` (that many days before the run) are filled
  in. Stored this way, no agent working in this repository loads them.
  - `full`: Claude Code and Codex in their default folders, with user, project,
    plugin and OpenWiz skills, a skill already turned off for each agent, a
    model-hidden skill, launch and on-demand instruction files, tool servers,
    logs inside and outside the window and from another project, and a log
    with the planted marker `PLANTED-MARKER-CW1-7f3a` in every message, tool
    argument and output.
  - `moved`: Claude Code moved by `CLAUDE_CONFIG_DIR`, with one unparseable
    log; Codex not installed.
- `reports/<name>.json` is the exact report each home must produce once CW2 to
  CW4 have merged. Before comparing, the test replaces `read_at`,
  `window.from` and `window.to` with the golden values.
- `answers/` holds one valid apply and undo answer of each outcome, and an
  example margin file whose numbers are invented.
- `invalid/` holds broken documents, at least one per shape, named
  `<shape>-<what is broken>.json`; the schema refuses each.
