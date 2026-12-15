<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/openwizdev/.github/main/profile/art/lockup-dark.png">
    <img alt="OpenWiz" src="https://raw.githubusercontent.com/openwizdev/.github/main/profile/art/lockup-light.png" width="320">
  </picture>
</h1>

**OpenWiz is the open kernel for agent factories: you approve a plan, and coding agents build, review and merge its tickets.** Bring your own everything. Owned by no one. This repo is the kernel itself; the [other repos](https://github.com/openwizdev) add skills, loops and the app on top.

![How OpenWiz runs a factory from an approved plan to merged pull requests](docs/how-openwiz-works.png)

**Install in one line** — tell your coding agent (Claude Code, Codex, Cursor or another) `Install OpenWiz`, then check your first run:

```sh no-run: needs an installed OpenWiz release
~/.local/lib/openwiz/current/openwiz --help
```

If OpenWiz is useful to you, starring this repository helps other developers find it.

**Status:** OpenWiz 0.1.3 is the current release, published 2026-12-15: the [release](https://github.com/openwizdev/OpenWiz/releases/tag/v0.1.3) installs on macOS (Apple silicon or Intel) and on Linux on x86_64 or ARM64 (aarch64) with glibc 2.34 or later, with no CloudRoom. CloudRoom offers no Intel Mac build and no ARM64 Linux build today, so on an Intel Mac or ARM64 Linux your agents run on this computer or on boat.dev. On ARM64 Linux, install from the [0.1.3 install guide](https://github.com/openwizdev/OpenWiz/blob/v0.1.3/docs/install.md#what-happens-in-order) for now, because the install skill shipped with 0.1.3 still turns ARM Linux away. The previous release is OpenWiz 0.1.2. OpenWiz builds itself, in public, in this repo.

## Quick start

Tell your coding agent (Claude Code, Codex, Cursor or another):

> Install OpenWiz

That phrase is the whole install instruction. The agent follows [Install OpenWiz](AGENTS.md#install-openwiz): it reads GitHub's Latest release and that release's install skill, then runs the install. Any release other than 0.1.0 is cloned only when the whole value of `<tag>` matches `v(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)`, using `git clone --depth 1 --branch "$tag" -- https://github.com/openwizdev/OpenWiz "$openwiz"`, and follows the `commit` in that clone's `wizskills.lock`. You need Python 3.9 or later, `git`, and the GitHub CLI (`gh`). It asks where your agents run: **this computer**, with the Claude Code or Codex you're signed in to; **boat.dev**; or **[CloudRoom](https://cloudroom.dev)**. CloudRoom is optional: the install never needs it, and its install and sign-in run only if you pick it. It checks your computer, installs the verified prebuilt release (no Rust or Node), puts OpenWiz's skills into your agents, and checks each connection. Nothing starts until you approve a plan. OpenWiz is free. Your model and host charges are your own.

### OpenWiz 0.1.3

OpenWiz 0.1.3 is the current release ([v0.1.3](https://github.com/openwizdev/OpenWiz/releases/tag/v0.1.3), published 2026-12-15): see what your fleet did, and prove it. From a source clone, `tools/install/proof/proof.py` reads your own fleet merges back from GitHub and prints a card you can check and a redacted card you can show anyone. `openwiz receipt <spec>` now keeps unknown agents as rows with their reason and never credits an agent with another pull request's cost. The presence contract is written down, a presence line and an opt-in run card on fleet pull requests ([openwiz.dev/docs/run-card](https://openwiz.dev/docs/run-card/)); 0.1.3 still installs WizSkills 0.5.1, so you won't see either yet. A real fleet using newer WizSkills was live-checked on a throwaway repository; everything else is tested on synthetic fixtures only.

### OpenWiz 0.1.2

OpenWiz 0.1.2 is the previous release ([v0.1.2](https://github.com/openwizdev/OpenWiz/releases/tag/v0.1.2), published 2026-12-13): a safer install and update, and many more places to run your builders. Updating from 0.1.1 is the same install line and keeps your previous build on disk; then run `install skills` again so your agents get WizSkills 0.5.1 and its stronger privacy guards. Preflight now stops when `awk` is missing, instead of reporting ready and failing at your first fleet. There are new local harness rows (Gemini CLI, Goose, Amp, Copilot CLI, Kimi Code, Qwen Code and more), cloud drivers (Cursor cloud agents, GitHub Codespaces, OpenHands Cloud and more), and a cap on how many agents run on your computer at once. The live checks ran on an earlier 0.1.2 candidate build on Linux x86_64; nothing was live-checked on a Mac or on ARM64 Linux, and the new harness rows, cloud drivers and commands are tested on synthetic fixtures only.

### OpenWiz 0.1.1

OpenWiz 0.1.1 ("OpenWiz 0.02") is an earlier release ([v0.1.1](https://github.com/openwizdev/OpenWiz/releases/tag/v0.1.1), published 2026-12-01). In 0.1.1 the automatic fleet also runs on this computer or on boat.dev: on this computer it starts in your session, and on boat.dev (or on this computer, if you opt in) a local heartbeat, a scheduled job on this computer shown first and installed on your yes, checks GitHub every ten minutes and starts or wakes the fleet only when work is due. The [install guide](docs/install.md) describes its steps.

### OpenWiz 0.1.0

OpenWiz 0.1.0 ("OpenWiz 0.01") is an earlier release. Its commands are the [install guide's 0.1.0 steps](docs/install.md#openwiz-010). In 0.1.0 the automatic fleet runs in CloudRoom; without CloudRoom you plan, start each builder by hand on this computer or on boat.dev, and review its pull request yourself.

## How it works

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/openwizdev/.github/main/profile/art/map-dark.png">
  <img alt="How the repos fit: WizSkills and WizLoops feed OpenWiz, the kernel. OpenWiz drives your agents and machines and writes records to GitHub. WizSite's app reads GitHub." src="https://raw.githubusercontent.com/openwizdev/.github/main/profile/art/map-light.png" width="560">
</picture>

The kernel is small. Three parts:

- **Records on GitHub.** Specs, tickets and one status note per agent live in your repo's issues. Anything that follows [the rules](kernel/records.v1.md) can read and write your factory. The [records kit](kernel/records-kit/README.md) checks them.
- **Drivers.** A driver is a tiny program, in any language, that answers four commands: `version`, `start`, `wake`, `stop` ([driver v1](kernel/driver.v1.md)). Copy [the template](adapters/template/README.md) to plug in your own host. The 0.1.0 release carries drivers for your computer or a VPS, CloudRoom and boat.dev; `adapters/` on `main` adds drivers for Capy, Conductor, Cursor cloud agents, Devin, Factory, Fly Sprites, GitHub Codespaces, Hermes, Ona, OpenClaw, OpenHands Cloud, Pane, SSH and Tembo.
- **A test kit.** The [driver kit](kernel/driver-kit/README.md) checks a driver on its real host. A driver that passes can merge.

OpenWiz never touches a login. Your agents use their own signed-in tools, and there is no server of ours.

## Chrome

The [Chrome side panel](extensions/chrome/README.md) chats with a local agent about the page you are on. Load it unpacked, start its loopback bridge, and the agent can read, click, type or navigate only in tabs you allow. You can revoke that while the panel and the page show that the agent is acting. It does not call CloudRoom and it does not add a hosted service.

| Path | What it is |
| --- | --- |
| `kernel/` | The records and driver rules, and their test kits |
| `adapters/` | The drivers, one folder per host |
| `crates/` | The `openwiz` command (Rust) |
| `extensions/chrome` | The Chrome side panel and the loopback bridge it talks to |
| `docs/` | Guides and public decisions |

## Versions

What each version adds is in the [changelog](CHANGELOG.md). A version has at most five outcomes, each one something a user can see or check, and claims nothing its evidence doesn't show; tests alone never prove live behaviour.

## Links

- [openwiz.dev](https://openwiz.dev) · [the app](https://openwiz.dev/app/) · [Changelog](CHANGELOG.md)
- Agents start at [AGENTS.md](AGENTS.md). For anything beyond a small fix, open an issue first. Everything here is public: use synthetic examples only, never personal data, secrets or private links. A new dependency needs the maintainer's approval.
- [Apache License 2.0](LICENSE). A contribution is licensed under the same terms; there is no separate contributor agreement.
