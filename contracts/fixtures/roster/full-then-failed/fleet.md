# Fleet settings

Synthetic fixture for the roster contract (`openwiz.roster.v1`): a failed start after a full answer stays with its entry.

## Models

| Role | Harness | Model | Effort | `room-cli thread spawn` flags |
| --- | --- | --- | --- | --- |
| Orchestrator | Claude Code | Opus 5.5 | Medium | `--provider claude-code --model claude-opus-5-5 --reasoning-level medium` |
| Builder | Claude Code | Opus 5.5 | Medium | `--provider claude-code --model claude-opus-5-5 --reasoning-level medium` |
| Reviewer | Codex | Sol 6.2 | Medium | `--provider codex --model gpt-6.2-sol --reasoning-level medium` |
| Small builder | follows Builder | | | |
| Fixer | follows Builder | | | |

## Roster

Own computer answers full; Cloud sandbox is picked and its start fails with an ordinary driver error, so it is retried and reported there, and Spare sandbox is never tried.

| Name | Kind | Driver | Roles | Writes as |
| --- | --- | --- | --- | --- |
| Own computer | host | local | builder | syn-owner's App |
| Cloud sandbox | host | boat | builder | syn-owner's App |
| Spare sandbox | host | boat-spare | builder | syn-owner's App |
| Codex | harness | cloudroom | reviewer | syn-owner's App |
