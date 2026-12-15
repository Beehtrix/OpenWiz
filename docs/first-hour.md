# Your first hour with OpenWiz

The aim: install OpenWiz, give it one small idea for your own repository, and
see your first pull request reviewed, checked and merged within an hour.

**Status:** a real first hour, and how long it takes, are not yet verified.
The current release is **OpenWiz 0.1.1** ("OpenWiz 0.02"), published
2026-12-01, with automatic fleets on this computer, boat.dev and CloudRoom
and self-checking first-fleet onboarding. Using the previous release,
OpenWiz 0.1.0? See [OpenWiz 0.1.0](#openwiz-010) below.

## What happens, in order

Your coding agent walks you through the published **OpenWiz 0.1.1** install
and first fleet in chat, and you can watch progress on GitHub or in the web
app at [openwiz.dev/app](https://openwiz.dev/app/):

1. **Install OpenWiz.** Tell your coding agent:

   > Install OpenWiz

   That phrase is the whole install instruction. The agent follows
   [Install OpenWiz](../AGENTS.md#install-openwiz) and the
   [0.1.1 install guide](install.md).
2. **Pick a host and connect GitHub.** Choose where your agents run: **this
   computer**, **boat.dev**, or **CloudRoom** (CloudRoom is optional). Your
   installing agent checks each connection on its own (`setup.py check` and
   `github_login.py`, plus CloudRoom sign-in only if you chose CloudRoom),
   sets the acting GitHub identity (recommending your personal GitHub login
   via `github_login.py skip-app`, or your own OpenWiz App if you ask for it)
   and initializes the project's private brain (`openwiz init`).
3. **Give your first idea.** Your installing agent continues through 0.1.1's
   [onboarding road](https://github.com/openwizdev/WizSkills/blob/cf2abfe13020661b47c47adb71afa993caaf16bf/skills/install/SKILL.md#6-the-onboarding-road)
   (WizSkills `v0.5.0`) with one repository (a new private demo repository or
   one of yours), then grills you briefly (one short round) until you confirm
   the grill summary.
4. **Self-checking plan and launch approval.** Once you confirm the grill
   summary, `to-tickets` cuts about three small tickets, checks the
   first-fleet plan and records its own approval (no manual spec or plan
   approval for that first fleet). Nothing still starts until your agent
   previews the launch — naming the host and what it can cost — and you say
   yes.
5. **Watch the fleet build.** Automatic fleets run on every host: on **this
   computer** (via the local session runner in chat, with an opt-in local
   heartbeat to keep running after chat closes), on **boat.dev** (via the
   local heartbeat), or in **CloudRoom** (via a fleet thread's loop). Builders
   work ready tickets, an independent reviewer from the other model family
   checks pull requests when available (or the same family, marked
   "same-family review", when you have only one), and approved, green work
   merges. Follow progress on GitHub or at [openwiz.dev/app](https://openwiz.dev/app/).
   See [How OpenWiz works](how-openwiz-works.md) and
   [Choose CI for your project](ci.md).
6. **First verified merge.** A merge counts as verified only when GitHub
   reports the pull request merged and the merge commit has been read back on
   its base. A closed pull request or a progress count is never a verified
   merge.

## OpenWiz 0.1.0

OpenWiz 0.1.0 ("OpenWiz 0.01") is the previous release. Its commands are the
[0.1.0 steps](install.md#openwiz-010); do not use 0.1.1's Connect commands on
0.1.0, where `openwiz models` does not take `--host`.

- **With CloudRoom:** your installing agent continues through 0.1.0's
  [first-fleet onboarding](https://github.com/openwizdev/WizSkills/blob/33eef93ba30cd8db256f6fe270e3ed28747a79bd/skills/install/SKILL.md#6-first-fleet),
  writes the spec (`to-spec`) and waits for your spec confirmation, cuts 4 to
  7 small tickets (`to-tickets`) and waits for your exact-plan approval, then
  previews the launch (naming the fleet thread, loop, builders, reviewer and
  Cloud Credits) and waits for your separate yes to start. One fleet thread on
  a CloudRoom Loop runs builders, independent reviews and merges.
- **Without CloudRoom (this computer or boat.dev):** follow 0.1.0's
  [Without CloudRoom](https://github.com/openwizdev/WizSkills/blob/33eef93ba30cd8db256f6fe270e3ed28747a79bd/skills/install/SKILL.md#without-cloudroom)
  steps to run `setup` and `grill` in your project's clone; `to-spec` and
  `to-tickets` write the spec, create the tickets and record the machine plan
  approval, and you start each builder by hand through its driver and review,
  wake and merge its pull request yourself — no automatic fleet or reviewer
  starts without CloudRoom on 0.1.0.

## When something goes wrong

- **Interrupted:** start a new session of your coding agent and say
  `continue the OpenWiz install`; each step checks what is already done before
  acting. See [If it is interrupted or fails](install.md#if-it-is-interrupted-or-fails).
- **Refused:** nothing took effect. Follow the step's next action.
- **Uncertain result:** if a reply was lost so OpenWiz cannot tell whether a
  step took effect, check its state before retrying and never start it a second
  time.

OpenWiz is free now. Paid plans come later. CloudRoom, boat.dev and model
charges are separate and not included.
