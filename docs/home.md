# Set up your Wiz home

This page is a **0.2.0 preview** until the [owner's live check in #3442](https://github.com/openwizdev/OpenWiz/issues/3442) passes. The rules it follows are the [home contract](../contracts/home.v1.md). The planned behavior is the [Wiz home spec in #3432](https://github.com/openwizdev/OpenWiz/issues/3432).

## What a home is

Your factory's home is one always-on machine with one [T3 Code](https://github.com/pingdotgg/t3code) project on it. The factory keeps running there while your laptop is closed.

- **The Wiz chat.** One thread, pinned and titled `Wiz`, is your only chat with the factory. Its harness, model and effort come from the orchestrator row in your [settings](settings.md). A change applies to the next Wiz session.
- **The loops.** Each factory loop runs as a T3 scheduled task with a fresh session every run. Every home runs the watchdog, the settings backup and the update check, plus a fleet check for each running fleet. Other loops, such as triage, run only if you opt in. Loop state lives in files under `.openwiz/home/` in your project.
- **The watchdog.** One more loop checks that every loop really ran, from each loop's own ok lines. A loop that stopped gets one recovery run. A loop that keeps failing shows up in Needs-you.

Agents report through GitHub and never write in the Wiz chat. Nothing of OpenWiz's runs as a server: T3's own server is all there is.

## Pick a machine

Any always-on macOS or Linux machine works. None of these is a default:

- **Your own Mac.** T3's background service starts at login and stops at logout, so keep the Mac logged in and awake.
- **A Linux box or a VPS.** T3's background service is a systemd user service. Turn on lingering for your user so it starts at boot and keeps running after you log out.
- **A Boat box.** Boat ships turned off. Use a Boat box only after you turn Boat on.

The machine needs [OpenWiz installed](install.md), `git`, and one coding agent that T3 can drive, installed and signed in on that machine. T3's [provider list](https://github.com/pingdotgg/t3code/blob/v0.1.14/docs/user/install.md#providers) says how to sign in to each one.

## Set it up

Run these on the home machine. The commands come from T3's own docs at [v0.1.14](https://github.com/pingdotgg/t3code/tree/v0.1.14/docs/user) and the home skill's checks.

1. **Install the `t3` command.** T3's [install page](https://github.com/pingdotgg/t3code/blob/v0.1.14/docs/user/install.md) lists other ways, including for Intel Macs.

   ```sh no-run: downloads and installs T3 Code
   curl -fsSL https://t3.codes/install.sh | sh
   ```

2. **Run T3 as a service and sign in to T3 Connect.** `t3 up` installs T3's background service and prints a sign-in link. Open the link on any device and finish signing in.

   ```sh no-run: interactive; installs T3's background service
   t3 up
   ```

   Then check both. `t3 status --json` shows the service installed and T3 Connect on. `t3 connect status --json` shows this machine linked.

   ```sh no-run: needs T3's service on this machine
   t3 status --json
   t3 connect status --json
   ```

3. **Add your project.** Use your own OpenWiz project checkout, a clone of your repository on GitHub. From the checkout, make sure it has a GitHub remote:

   ```sh no-run: needs your project checkout
   git remote -v
   ```

   Then add the checkout to T3, where `<path>` is the checkout's folder. T3 shows that repository's GitHub issues as the project's tracker.

   ```sh no-run: needs T3's service and your project checkout
   t3 project add <path>
   ```

4. **Check your settings.** Wiz runs on your orchestrator row. From the checkout, the answer must include a `roles.orchestrator` row. If it has none, set one in [Settings](settings.md).

   ```sh no-run: needs OpenWiz and your settings file
   openwiz settings show --json
   ```

5. **Boot Wiz.** In T3, open a new thread in the project and say:

   > boot wiz

   Boot reads your project's handoff page, the page the [handoff skill](https://github.com/openwizdev/WizSkills/blob/b6405b2daec703582794260dc7e06900d77f9777/skills/handoff/SKILL.md) keeps at the path your project's instructions name, and checks the T3 service, T3 Connect, the GitHub remote and the orchestrator row. If one fails, Wiz replies with one line naming the fix and writes nothing. A missing or unreadable handoff page stops boot before Wiz pins the thread and before it creates `.openwiz/home/`. Fix it and say "boot wiz" again. When all pass, Wiz pins the thread, titles it `Wiz`, creates `.openwiz/home/` and replies in one line with what it found, naming any late loop. Boot never overwrites a loop's existing state or ok log, so you can boot again at any time.

## Reach it from your phone

Install the T3 Code app from the [App Store](https://apps.apple.com/us/app/t3-code-remote-claude-more/id6787819824) or [Google Play](https://play.google.com/store/apps/details?id=com.t3tools.t3code). Sign in to the same T3 Connect account, pick your home machine, and open the pinned `Wiz` thread. A browser works too, at [app.t3.codes](https://app.t3.codes). See T3's [remote access](https://github.com/pingdotgg/t3code/blob/v0.1.14/docs/user/remote-access.md) page for more.

## Updates wait for your yes

Wiz tells you when a verified OpenWiz release is out, with its one-line changelog, and asks once in the Wiz chat. An update installs only after your yes, and it keeps your drivers and settings. Without a yes, nothing is installed.

## Voice

To talk instead of type, use T3's mic button or your phone's dictation.
