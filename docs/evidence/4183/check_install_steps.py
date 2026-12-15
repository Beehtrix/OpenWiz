import json
from pathlib import Path
import re
import shlex
import sys


def check_settings(example, expected):
    args = shlex.split(example.replace("<driver>", "synthetic-driver"))
    assert args[:4] == ["openwiz", "settings", "set", "drivers.synthetic-driver"], (
        "expected a settings write for the selected driver"
    )
    failures = []
    if args[5:] != ["--by", "Wiz chat"]:
        failures.append("expected --by with Wiz chat as one argument")
    try:
        value = json.loads(args[4])
    except (IndexError, json.JSONDecodeError):
        value = None
    if value is not expected:
        failures.append(f"expected the JSON boolean {json.dumps(expected)}")
    assert not failures, ", ".join(failures)


def check_cleanup(page):
    records = [json.loads(block) for block in re.findall(r"```json\n(.*?)\n```", page, re.S)]
    assert len(records) == 3, "expected populated, machine-only and empty cleanup examples"
    for record in records:
        assert isinstance(record, dict) and set(record) == {"runs", "machines"}, (
            "expected an object with both resource arrays"
        )
        for ids in record.values():
            assert isinstance(ids, list) and all(
                isinstance(item, str) and item for item in ids
            ), "expected arrays of nonempty IDs"
    assert all(records[0].values()), "the populated example must exercise both resource types"
    assert not records[1]["runs"] and records[1]["machines"], (
        "the machine-only example must have a machine ID with no run ID"
    )
    assert not any(records[2].values()), "the empty example must require no cleanup"


def check_cleanup_call(page):
    calls = re.findall(r"`(live_check\.py --cleanup [^`]+)`", page)
    assert len(calls) == 1, "expected one cleanup-only invocation"
    args = shlex.split(
        calls[0].replace("<driver>", "synthetic-driver").replace("<work-folder>", "synthetic-work")
    )
    assert args == ["live_check.py", "--cleanup", "synthetic-driver", "synthetic-work"], (
        "expected live_check.py --cleanup with <driver> and <work-folder>"
    )
    section = page.split("## Cleanup-only call", 1)
    assert len(section) == 2, "expected a Cleanup-only call section"
    body = section[1].split("\n## ", 1)[0]
    lower = body.lower()
    assert "runs" in body and "machines" in body and "before" in lower, (
        "expected runs stopped before machines"
    )
    assert "already stopped" in lower and "success" in lower, (
        "expected already stopped resources to count as success"
    )
    assert "untouched" in lower and "retries" in lower, (
        "expected recorded IDs kept untouched for retries on failure"
    )
    assert "exit `2`" in body and "exit `0`" in body, (
        "expected exit 0 on absent/empty and exit 2 on failure"
    )


def check_kit(page):
    blocks = re.findall(r"```text\n(.*?)\n```", page, re.S)
    lines = [block.splitlines() for block in blocks]
    assert all(": " in line and line.split(": ", 1)[1] for kit in lines for line in kit), (
        "expected a result message on each kit line"
    )
    checks = [[line.split(": ", 1)[0] for line in kit] for kit in lines]
    complete = ["pass version", "pass start", "pass wake", "pass stop", "pass token"]
    assert checks == [complete, complete[:-1]], "expected a complete kit and a kit missing token"


def check_steps(page):
    assert re.findall(r"^\d+\. `(\w+\.py)`", page, re.M) == [
        "fetch.py", "key.py", "live_check.py",
    ], "expected fetch, key and live check in order"
    assert "`<driver> <work-folder>`" in page, "expected both positional arguments"
    assert re.findall(r"^\| `(\d+)` \|", page, re.M) == ["0", "1", "2"], (
        "expected separate success, refusal and error exits"
    )


def main():
    path = Path(sys.argv[1]) if len(sys.argv) == 2 else Path("docs/drivers/install-steps.md")
    page = path.read_text(encoding="utf-8")
    commands = re.findall(r"`(openwiz settings set [^`]+)`", page)
    assert len(commands) == 2, "expected both the enable command and the turn-off instruction"

    checks = [
        ("enable command", check_settings, (commands[0], True)),
        ("turn-off instruction", check_settings, (commands[1], False)),
        ("cleanup examples", check_cleanup, (page,)),
        ("cleanup-only call", check_cleanup_call, (page,)),
        ("kit examples", check_kit, (page,)),
        ("step arguments, order and exits", check_steps, (page,)),
    ]
    failed = False
    for name, check, args in checks:
        try:
            check(*args)
        except AssertionError as error:
            print(f"FAIL {name}: {error}")
            failed = True
        else:
            print(f"PASS {name}")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
