#!/usr/bin/env python3
USAGE = """Check docs/home.md against the acceptance criteria of #3441.

Usage:
  python3 -I docs/evidence/3441/check_page.py <repo root> <home.py> <t3 doc>...

<home.py> is home.py, the script of the home skill in openwizdev/WizSkills.
Each <t3 doc> is a Markdown page of T3 Code's own docs (docs/user/*.md).
Prints one line per check and exits 1 when any check fails, 2 on unreadable input."""

import ast
import re
import sys
from pathlib import Path

COMMAND_WORDS = ("t3", "git", "openwiz", "curl", "brew", "npx", "sudo", "systemctl", "loginctl")
MACHINES = {
    "your own Mac": re.compile(r"\b(?:Mac|macOS)\b"),
    "a Linux box": re.compile(r"\bLinux\b"),
    "a VPS": re.compile(r"\bVPS\b"),
    "a Boat box": re.compile(r"\bBoat\b"),
}
NEGATION = re.compile(r"\b(?:no|none|not|never|nothing)\b", re.I)
PRIVATE_SHAPES = [
    re.compile(r"\b(?:thr|proj|prj|mch|usr|acct|auto|cr)_[A-Za-z0-9]{4,}"),
    re.compile(r"/(?:Users|home)/[A-Za-z0-9._-]+"),
    re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"),
    re.compile(r"\bjparker2006\b|\bClosedWiz\b", re.I),
]


def skill_fix_names(tree):
    return {t.id for node in ast.walk(tree) if isinstance(node, ast.Assign)
            for t in node.targets if isinstance(t, ast.Name) and t.id.endswith("_FIX")}


def skill_argv_commands(tree):
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.List) and node.elts and all(
                isinstance(e, ast.Constant) and isinstance(e.value, str) for e in node.elts):
            words = [e.value for e in node.elts]
            if words[0] in COMMAND_WORDS:
                found.add(" ".join(words))
    return found


def fenced_lines_and_command_spans(text):
    commands, fence = [], None
    for number, line in enumerate(text.splitlines(), 1):
        opening = re.match(r"^\s*```(\S*)", line)
        if opening:
            fence = None if fence is not None else opening.group(1)
            continue
        if fence is not None:
            if fence in ("sh", "bash", "shell") and line.strip() and not line.lstrip().startswith("#"):
                commands.append((number, line.strip()))
            continue
        for span in re.findall(r"`([^`]+)`", line):
            if span.split(" ", 1)[0] in COMMAND_WORDS:
                commands.append((number, span.strip()))
    return commands


def sentences(text):
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n\s*\n|\n[-*|#]", text) if s.strip()]


def main(argv):
    if len(argv) < 4:
        print(USAGE, file=sys.stderr)
        return 2
    root, home_py, t3_docs = Path(argv[1]), Path(argv[2]), [Path(p) for p in argv[3:]]
    page_path, install_path = root / "docs/home.md", root / "docs/install.md"
    try:
        tree = ast.parse(home_py.read_text(encoding="utf-8"))
        known, fixes = skill_argv_commands(tree), skill_fix_names(tree)
        t3_help = "\n".join(p.read_text(encoding="utf-8") for p in t3_docs)
        install = install_path.read_text(encoding="utf-8")
        page = page_path.read_text(encoding="utf-8") if page_path.is_file() else ""
    except (OSError, UnicodeDecodeError, SyntaxError, ValueError) as error:
        print(f"unreadable input: {type(error).__name__}", file=sys.stderr)
        return 2
    if not known or "t3 up" not in t3_help:
        print("unreadable sources: home.py has no commands or the T3 docs lack t3 up", file=sys.stderr)
        return 2
    results = []

    linked = re.findall(r"\]\((?:\./)?home\.md(?:#[^)]*)?\)", install)
    results.append(("install.md links home.md in one line", len(linked) == 1, f"{len(linked)} links"))

    kinds = [name for name, pattern in MACHINES.items() if pattern.search(page)]
    defaults = [s for s in sentences(page) if re.search(r"\bdefault\b", s, re.I) and not NEGATION.search(s)]
    results.append(("at least three kinds of machine", len(kinds) >= 3, ", ".join(kinds) or "none"))
    results.append(("no host named as a default", bool(page) and not defaults,
                    "; ".join(defaults) or ("no page" if not page else "none")))

    commands = fenced_lines_and_command_spans(page)
    unknown = [f"line {n}: {c}" for n, c in commands if c not in known and c not in t3_help]
    results.append(("every command is in the home skill's checks or T3's help",
                    bool(commands) and not unknown, "; ".join(unknown) or f"{len(commands)} commands"))

    yes = [s for s in sentences(page) if not s.startswith("#") and re.search(r"\bupdates?\b", s, re.I) and re.search(r"\byes\b", s, re.I)
           and re.search(r"\b(?:only|never|waits?)\b", s, re.I)]
    results.append(("updates install only on the user's yes", bool(yes), yes[0] if yes else "no such sentence"))

    leaks = [m.group(0) for pattern in PRIVATE_SHAPES for m in pattern.finditer(page)]
    results.append(("no real account, project or identifier", bool(page) and not leaks,
                    ", ".join(leaks) or ("no page" if not page else "none")))

    boot = page.split("**Boot Wiz.**", 1)[1].split("\n## ", 1)[0] if "**Boot Wiz.**" in page else ""
    stops = [s for s in sentences(boot) if re.search(r"\bhandoff page\b", s, re.I)
             and re.search(r"\bmissing\b", s, re.I) and re.search(r"\bunreadable\b", s, re.I)
             and re.search(r"\bstops?\b[^.]*\bbefore\b[^.]*\bpins?\b", s, re.I) and ".openwiz/home/" in s]
    results.append(("boot says a missing handoff page stops before the pin and .openwiz/home/",
                    "HANDOFF_FIX" in fixes and bool(stops),
                    "home.py has no handoff check" if "HANDOFF_FIX" not in fixes
                    else (stops[0] if stops else "no such sentence in the Boot Wiz step")))

    for name, ok, detail in results:
        print(f"{'PASS' if ok else 'FAIL'} {name}: {detail}")
    return 0 if all(ok for _, ok, _ in results) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
