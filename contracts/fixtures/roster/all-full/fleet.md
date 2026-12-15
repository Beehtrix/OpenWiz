# Fleet settings

Synthetic fixture for the roster contract (`openwiz.roster.v1`): every candidate answers full, so the start waits.

## Models

| Role | Harness | Model | Effort | `room-cli thread spawn` flags |
| --- | --- | --- | --- | --- |
| Orchestrator | Claude Code | Opus 5.5 | Medium | `--provider claude-code --model claude-opus-5-5 --reasoning-level medium` |
| Builder | Claude Code | Opus 5.5 | Medium | `--provider claude-code --model claude-opus-5-5 --reasoning-level medium` |
| Reviewer | Codex | Sol 6.2 | Medium | `--provider codex --model gpt-6.2-sol --reasoning-level medium` |
| Small builder | follows Builder | | | |
| Fixer | follows Builder | | | |

## Roster

Own computer first, Cloud sandbox when it is full; nobody takes the helper role.

| Name | Kind | Driver | Roles | Writes as |
| --- | --- | --- | --- | --- |
| Own computer | host | local | builder | syn-owner's App |
| Cloud sandbox | host | boat | builder | syn-owner's App |
| Codex | harness | cloudroom | reviewer | syn-owner's App |
