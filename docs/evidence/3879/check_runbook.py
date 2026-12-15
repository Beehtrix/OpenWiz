import json, pathlib, re, sys, tomllib

kit = pathlib.Path(sys.argv[1])
ledger = pathlib.Path(sys.argv[2]) if len(sys.argv) > 2 else pathlib.Path("tools/skills-eval/ledger.json")
posts = sorted(p.relative_to(kit).as_posix() for p in kit.rglob("*.md") if p.read_text(encoding="utf-8").startswith("+++"))
named = [p for p in posts if not p.startswith("video/")]
text = (kit / "runbook.md").read_text(encoding="utf-8") if (kit / "runbook.md").exists() else ""
fails = [] if text else ["runbook.md is missing"]

def sec(name):
    m = re.search(rf"(?m)^## {re.escape(name)}.*$", text)
    nxt = re.search(r"(?m)^## ", text[m.end():]) if m else None
    return "" if not m else (text[m.start():m.end() + nxt.start()] if nxt else text[m.start():])

intro, s1, s2, s3, sup = text[:text.find("## 1.")] if "## 1." in text else text, sec("1. "), sec("2. "), sec("3. "), sec("Support")
if not re.search(r"(?i)status:\s*\*\*draft\*\*.*nothing here is posted, scheduled or uploaded", intro):
    fails.append("draft-only guard is missing in intro")
if re.search(r"(?i)\bno scheduling tool\b", intro) and "third-party" not in intro.lower():
    fails.append("R1: intro bans all scheduling instead of permitting owner native platform controls")
rows = [[c.strip() for c in l.strip().strip("|").split("|")] for l in s2.splitlines() if l.startswith("|") and not re.match(r"^\|\s*-+", l)]
rows = [r for r in rows if len(r) == 5 and r[0] != "Time (PT)"]
fails += [f"{p}: in the schedule {n} times, want 1" for p in named if (n := sum(r[1].count(f"`{p}`") for r in rows)) != 1]
vrows = [r for r in rows if "`video/`" in r[1]]
if len(vrows) != 1:
    fails.append("video/: no 9 AM batch row")
elif not re.fullmatch(r"9:00\s*AM", vrows[0][0]):
    fails.append(f"video/: batch row time is {vrows[0][0]!r}, want '9:00 AM'")
bad_ap = re.compile(r"(?i)\b(?:without|no|skip(?:ping)?)\s+approval\b|\bunapproved\b|\bauto-?post\b|\bagent\s+posts\b")
for r in rows:
    if not re.search(r"\bA1[–-]A[45]\b", r[3]) or bad_ap.search(r[3]):
        fails.append(f"{r[1]}: schedule row has no valid owner approval step")
    if not r[4].lower().startswith("the owner") or re.search(r"(?i)\b(?:agent|bot|automated)\b", r[4]):
        fails.append(f"{r[1]}: schedule row must be posted only by the owner")
ph = next((r for r in rows if "`product-hunt.md`" in r[1]), None)
if ph and ("12:01 AM" not in ph[0] or not all(k in ph[3].lower() for k in ("schedule", "maker comment", "launch editor", "verify")) or "as soon as the launch is live" in ph[3].lower()):
    fails.append("R1: product-hunt.md must use advance scheduling, maker comment in launch editor, and 12:01 AM live verification")
if s1 and not re.search(r"(?i)\bfuture weekday\b", s1):
    fails.append("R1: preflight must pick a future weekday for advance Product Hunt scheduling")
if (rp := kit / "reddit.md").exists():
    rt = rp.read_text(encoding="utf-8")
    subs, hdr = re.findall(r"(?m)^## (r/[A-Za-z0-9_]+)\s*$", rt), tomllib.loads(rt.split("\n+++\n", 1)[0].removeprefix("+++\n"))
    if len(subs) > 1 and isinstance(hdr.get("status"), str) and isinstance(hdr.get("posted_link"), str):
        if not re.search(r"(?i)both dated[^\n]*reddit\.md|reddit\.md[^\n]*both dated", s1):
            fails.append("R2: preflight must update both dated Post: lines in reddit.md")
        rs = (s2 + "\n" + s3).lower()
        if not all(s.lower() in rs for s in subs) or "per-subreddit" not in rs or "docs/evidence/3882/" not in rs:
            fails.append("R2: missing per-subreddit receipt rules in docs/evidence/3882/")
        if not re.search(r"(?i)shared[^\n]*header[^\n]*(?:settled|both)|keep `reddit\.md`[^\n]*approved[^\n]*settled", s2 + "\n" + s3):
            fails.append("R2: missing shared TOML header update rule for reddit.md")
if not re.search(r"(?i)resume|interruption", s3) or "docs/evidence/3882/" not in s3 or not re.search(r"(?i)never overwrite|without overwriting|preserve|keep existing", s3):
    fails.append("R2: Section 3 must instruct resuming from docs/evidence/3882/ receipts without overwriting existing receipts")
if not (0 <= text.find("## 1. ") < text.find("## 2. ")) or "published" not in s1:
    fails.append("the release-published check does not come before the schedule")
if re.search(r"(?i)changelog\.md`\s+on\s+`main`|--changelog\s+CHANGELOG\.md\b", s1):
    fails.append("R4: preflight must read the 0.2.0 changelog entry from the verified v0.2.0 release tag, not main")
if "v0.2.0" not in s1 or "tools/release/check.py" not in s1 or "tools/launch/check_posts.py" not in s1:
    fails.append("R4: preflight must extract the 0.2.0 entry from the verified v0.2.0 tag and pass it to check_posts.py")
if s2 and not re.search(r"(?i)v0\.2\.0[^\n]*0\.2\.0 entry|verified[^\n]*v0\.2\.0[^\n]*changelog", s2):
    fails.append("R4: A2 must check claims against the verified v0.2.0 tag's 0.2.0 changelog entry")
if not sup or not all(k in sup.lower() for k in ("github issues", "discussions", "only")):
    fails.append("support does not route exclusively to GitHub issues and discussions")
if re.search(r"(?i)\b(?:discord|slack|telegram|zendesk|intercom|email|forum)\b", sup):
    fails.append("support mentions a non-GitHub support channel")
if ledger.exists():
    fails += [f"R3: support names non-shipped skill {sk} ({m.get('status')})" for sk, m in sorted(json.loads(ledger.read_text(encoding="utf-8")).get("skills", {}).items()) if m.get("status") != "shipped" and re.search(rf"(?<![A-Za-z0-9-]){re.escape(sk)}(?![A-Za-z0-9-])", sup)]
if sup and (not re.search(r"(?i)`triage`", sup) or "contracts/feedback-loop.v1.md" not in sup):
    fails.append("R3: support must document the shipped triage skill under contracts/feedback-loop.v1.md for issues")
if sup and (not re.search(r"(?i)owner-triggered[^\n]*draft-only|draft-only[^\n]*handoff", sup) or not re.search(r"(?i)no installed skill[^\n]*discussions", sup)):
    fails.append("R3: support must document an owner-triggered draft-only handoff for GitHub Discussions")
if sup and (not re.search(r"(?i)owner[^\n]*approv", sup) or not re.search(r"(?i)no agent replies|owner posts it|owner-only posting", sup)):
    fails.append("R3: support must preserve owner approval of exact replies and owner-only posting")
print(f"post files: {len(posts)} ({len(named)} named, {len(posts) - len(named)} in video/)")
print(*[f"FAIL {f}" for f in fails], sep="\n") if fails else None
print("result:", "red" if fails else "green")
sys.exit(1 if fails else 0)
