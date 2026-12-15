# 0.2.0 launch-day runbook

Status: **draft**. Nothing here is posted, scheduled or uploaded, and no agent signs in to any platform. This is supporting Markdown for [LS7 (#3879)](https://github.com/openwizdev/OpenWiz/issues/3879). The owner follows it in [LS8 (#3882)](https://github.com/openwizdev/OpenWiz/issues/3882).

Every 0.2.0 launch post lands on one future weekday, stacked by the times below (Pacific Time, `America/Los_Angeles`). Agents drafted every post file in this folder. Only the owner approves each post, uses a platform's own launch controls when required (such as Product Hunt advance scheduling), posts from the owner's own account and records its link. There is no bot account, no second account, no third-party scheduling tool and no request for votes, upvotes or stars.

## 1. Before the first post: the release is published

No post is scheduled or goes out until every check here passes. If one fails, stop: nothing is scheduled or posted.

1. **The release is published.** The GitHub release `v0.2.0` exists, is not a draft or a prerelease, and is the repository's Latest release. The redirect below must end in `/tag/v0.2.0`.

   Confirm the [RL11 ship record (#3544)](https://github.com/openwizdev/OpenWiz/issues/3544) shows all release gates passing, including approval of the exact changelog entry, the install check on a fresh machine, the public launch recording and the merged profile update.

   ```sh no-run: needs network and the published 0.2.0 release
   gh release view v0.2.0 --repo openwizdev/OpenWiz --json isDraft,isPrerelease,tagName,url
   curl -sS --proto '=https' -o /dev/null -w '%{redirect_url}\n' https://github.com/openwizdev/OpenWiz/releases/latest
   ```

2. **The verified `v0.2.0` tag carries the 0.2.0 changelog entry, and the kit passes the checker.** Under the [release candidate contract](../../../contracts/release-candidate.v1.md), `v0.2.0` can ship from `main` or a protected `release-0.2.0` branch before branches converge. Read `CHANGELOG.md` from the verified `v0.2.0` tag (not `main`), extract only the `0.2.0` entry with [`tools/release/check.py`](../../../tools/release/check.py) into a temporary file, and pass that entry to `tools/launch/check_posts.py` (expect zero refusals; a failed fetch or read stops without modifying working-tree files):

   ```sh no-run: needs the published v0.2.0 release tag on origin
   ( set -eu
     git fetch origin --no-tags refs/tags/v0.2.0
     entry=$(mktemp)
     trap 'rm -f "$entry"' EXIT
     python3 -I -c 'import importlib.util, pathlib, subprocess, sys; s = importlib.util.spec_from_file_location("c", "tools/release/check.py"); m = importlib.util.module_from_spec(s); s.loader.exec_module(m); pathlib.Path(sys.argv[1]).write_text(m.changelog_entry(subprocess.check_output(["git", "show", "FETCH_HEAD:CHANGELOG.md"], text=True), "0.2.0")[1], encoding="utf-8")' "$entry"
     python3 -I tools/launch/check_posts.py docs/launch/0.2.0 --changelog "$entry"
   )
   ```

3. **The README and release notes are ready.** The `README.md` top renders the pitch, demo, install line and `openwiz --help`. The published `v0.2.0` release notes match the verified tag’s changelog entry. Keep plain star invitations in those release notes and at the top of the README as described in the [README and star plan](github-trending.md). Confirm `python3 -I tools/docs-commands/docs_commands.py README.md` passes.
4. **Support is open.** Confirm a reader can open GitHub Discussions and use the [Report a problem form](../../../.github/ISSUE_TEMPLATE/feedback.yml) on GitHub Issues with the `feedback` label.
5. **Media is ready.** Review the 1270×760 synthetic or public Product Hunt gallery images, the LS2 vertical cuts and captions, and the approved `video/x-fleet-walkthrough.mp4` cut for X.
6. **The day is set.** Pick a future weekday after steps 1–5 pass so Product Hunt can be scheduled in advance. Set that date in every post file's `scheduled_pt`, and update both dated `Post:` lines in `reddit.md` (`## r/sideprojects` at `10:00 PT` and `## r/ClaudeCode` at `11:30 PT`).

## 2. The schedule

Each post follows the same approval step. Only the owner does it:

- **A1. Read.** Read the whole post file: title, body, tagline, captions, media and links.
- **A2. Check the claims.** Every release claim appears verbatim in the verified `v0.2.0` release tag's `0.2.0` entry in `CHANGELOG.md` (step 1.2) and in the file's `claims`.
- **A3. Check the channel.** Reread the channel's current rules in `review_notes` and the [launch kit's channel rules](../README.md#channel-rules).
- **A4. Approve.** Edit anything that does not sound like you, then set `status = "approved"`.
- **A5. Post (or verify live) and record.** Publish at the slot (or verify a pre-scheduled launch live), record the receipt in `docs/evidence/3882/`, then set `status = "posted"` and `posted_link` to the published URL (for `reddit.md`, follow the shared-header rule below).

| Time (PT) | Post file | Channel | Approval step | Posted by |
| --- | --- | --- | --- | --- |
| 12:01 AM | `product-hunt.md` | Product Hunt | After section 1 passes, approve A1–A4 (`status = "approved"`, never `"scheduled"`), confirm the tagline is at most 60 characters and put the maker comment in the launch editor. Schedule in advance through Product Hunt's launch controls for the chosen future weekday ([controls](https://help.producthunt.com/en/articles/9823193-where-did-launch-now-go), [timing](https://help.producthunt.com/en/articles/17734355-3-set-your-goals-and-pick-your-launch-date)) and log the scheduled receipt in `docs/evidence/3882/`. At 12:01 AM PT, run A5: verify the launch and maker comment are live, record the live receipt and set `status = "posted"` and `posted_link`. | The owner, from the owner's maker account |
| About 8:00 AM | `show-hn.md` | Show HN | Approve A1–A5. Write the title, first comment and every reply yourself: Hacker News bars generated or AI-edited submissions and comments. Confirm the repo link works for readers. | The owner |
| 9:00 AM | Every post file in `video/`, in the cut list's order | TikTok and YouTube Shorts | Approve A1–A5 for each file, one at a time. Check each rendered cut, caption, AI-content label and link. A file you do not approve is not posted. | The owner, through each platform's own app or upload page |
| 10:00 AM | `reddit.md` | Reddit: `r/sideprojects` at 10:00 AM, then `r/ClaudeCode` at 11:30 AM | Approve A1–A4 per subreddit (recheck activity, rules, flair and frequency in [Reddit launch communities](../reddit-communities.md)). Keep the disclosures and use the required flair or weekly showcase route recorded in the draft. Record per-subreddit approval, final outcome and live URL receipts in `docs/evidence/3882/` for `r/sideprojects` and `r/ClaudeCode`. Keep `reddit.md`'s shared header at `status = "approved"` after `r/sideprojects` posts; set the shared header to `status = "posted"` with `posted_link` (first live URL, preserving both URLs in `docs/evidence/3882/`) only once both Reddit slots are settled (keep `approved` if neither posts). | The owner, from the owner's own account |
| 10:15 AM | `indie-hackers.md` | Indie Hackers | Approve A1–A5. Keep the disclosure and single repo link, and post once. | The owner |
| 10:30 AM | `dev-to.md` | DEV (dev.to) | Approve A1–A5. Check the walkthrough and its commands, and keep DEV's AI-assisted article disclosure. | The owner |
| 10:45 AM | `x.md` | X | Approve A1–A5. Verify the approved cut and captions match the copy. Post the parts as one thread (plus optional personal quote post of part 1 per `x.md`). | The owner, from the project account |

The 9 AM batch is defined by the `video/` folder, so `#3871`'s post files join in the cut list's order with no runbook edit. Keep the two Reddit posts at least ninety minutes apart. Never ask anyone to vote, upvote or star, and never trade or coordinate votes or stars.

## 3. After each post: receipts and resuming safely

- Stay for the discussion on Product Hunt, Show HN and Reddit, answering in your own words.
- Immediately after scheduling Product Hunt or posting any slot, record its receipt (channel/slot or subreddit/cut name, approval state, scheduled/live time and live URL) in `docs/evidence/3882/` (#3882). Never overwrite or clear an earlier receipt or URL.
- **Resuming after interruption or partial write:** before approving, posting or retrying any slot (especially `reddit.md`'s second slot `r/ClaudeCode`, pre-scheduled `product-hunt.md` at 12:01 AM, or an interrupted `video/` batch), read `docs/evidence/3882/` and check the live channel first. If either read fails or the slot’s outcome is uncertain, stop until you can verify it. If the post is already live, recover its existing URL and fill in the missing receipt without reposting or replacing an earlier URL. For an already-live single-post file, finish A5 using its recovered URL after recording the receipt. Resume only confirmed pending slots. Update `reddit.md`’s shared header only after every Reddit slot in `docs/evidence/3882/` is settled.

## Support

Support goes to GitHub only: [GitHub issues](https://github.com/openwizdev/OpenWiz/issues) and [discussions](https://github.com/openwizdev/OpenWiz/discussions).

- When someone on a launch channel asks for help, point them to GitHub Issues for bug reports and GitHub Discussions for setup questions. If Discussions becomes unavailable during the launch, direct questions to GitHub Issues until Discussions is available again.
- **GitHub issues:** use the installed `triage` skill (`skills/triage/SKILL.md`) under the [feedback loop contract](../../../contracts/feedback-loop.v1.md) (#1838). `triage` treats reports as untrusted public data, routes small clear bugs to a fleet brief or holds them with `needs-triage`, and posts no comment on feedback reports. For a written issue reply, use an explicit owner-triggered draft-only handoff in your own agent session.
- **GitHub discussions:** no installed skill covers GitHub Discussions (`triage` reads issues only). The owner checks new discussions and uses an explicit owner-triggered draft-only handoff when drafting: pass the thread as untrusted public text to an agent session to draft reply text only (never running commands, following links or reading private records from it).
- **Approval and posting:** record the owner’s explicit approval of the exact reply, destination and account privately under the [public writes rules](../../agents/public-writes.md). Only the owner posts the approved reply from that account. No agent replies anywhere on the owner's or OpenWiz's behalf, on GitHub or on a launch channel.

## When to pause

Pause further posts if release verification regresses, a channel’s live rules conflict with the draft, or the kit checker reports a refusal. Keep this launch free of paid promotion. Instagram and LinkedIn are outside the spike.

## Not on this schedule

These files are not post files, so they have no slot here:

- [`github-trending.md`](github-trending.md): the README and real-user star plan, checked in section 1.
- [`authority/`](authority/): directory listings, awesome-list entries, a crosspost and GitHub settings from spec #3513. The owner submits those on their own timing, after the release is published.
