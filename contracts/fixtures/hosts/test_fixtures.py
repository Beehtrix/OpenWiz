#!/usr/bin/env python3
from datetime import datetime, timedelta
import importlib.util
import json
from pathlib import Path
import re
import sys
import unittest

sys.dont_write_bytecode = True

HERE = Path(__file__).resolve().parent
CONTRACTS = HERE.parents[1]
ROOT = CONTRACTS.parent
DOC, SCHEMA = CONTRACTS / "hosts.v1.md", CONTRACTS / "hosts.v1.schema.json"
SETTINGS_DOC, SETTINGS_SCHEMA = CONTRACTS / "settings.v1.md", CONTRACTS / "settings.v1.schema.json"
DRIVER_DOC = ROOT / "kernel" / "driver.v1.md"
VALID, INVALID = HERE / "valid", HERE / "invalid"

FULL_NEXT = "this host is full: start on the next host, or wait for a free place"
NO_TURNED_ON = "no turned-on driver for the {role} role: turn one on in Settings, or tell Wiz"
ROSTER_WARNING = "hosts: the home settings file decides where agents run; the Roster's Driver column is ignored"
SETTINGS_FIELDS = ("hosts.home.<role>", "hosts.overflow.host", "hosts.overflow.serves", "hosts.max_agents",
                   "hosts.projects.<project>", "drivers.<driver>")
RULES = {"builder_spill", "builder_list_follows", "reviewer_no_spill", "orchestrator_home", "max_agents_unset",
         "off_driver_dropped", "empty_list_refused", "project_override", "no_settings_host_md",
         "settings_over_roster", "snapshot_fresh", "snapshot_stale", "snapshot_missing", "snapshot_bad"}
UTC = "%Y-%m-%dT%H:%M:%SZ"


def settings_kit():
    spec = importlib.util.spec_from_file_location("settings_fixtures", HERE.parent / "settings" / "test_fixtures.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


KIT = settings_kit()


def rule_errors(doc):
    found = []
    if doc.get("schema") == "openwiz.hosts.v1.case" and doc.get("settings"):
        on = {name for name, turned_on in doc["settings"]["drivers"].items() if turned_on}
        for project, names in doc["settings"]["hosts"]["projects"].items():
            found += [f"$.settings.hosts.projects.{project}[{i}]: {name!r} is not a turned-on driver"
                      for i, name in enumerate(names) if name not in on]
    if doc.get("schema") == "openwiz.hosts.v1":
        drivers = [host["driver"] for host in doc["hosts"]]
        if len(set(drivers)) != len(drivers):
            found.append("$.hosts: a driver twice")
        if sum(host["overflow"] for host in doc["hosts"]) > 1:
            found.append("$.hosts: more than one overflow")
        for i, host in enumerate(doc["hosts"]):
            if host["full"] != (host["max_agents"] is not None and host["running"] >= host["max_agents"]):
                found.append(f"$.hosts[{i}].full: not running >= max_agents")
    return found


def host_line(text):
    lines = [line for line in text.splitlines() if line.startswith("Host:")]
    names = [name.strip() for name in lines[0][len("Host:"):].split(",")] if len(lines) == 1 else []
    if not 1 <= len(names) <= 8 or len(set(names)) != len(names) or not all(
            len(name) <= 40 and re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", name) for name in names):
        raise ValueError("no valid Host: line")
    return names


def hosts_for(case):
    settings, role = case["settings"], case["role"]
    if settings is None:
        names, max_agents, homes = host_line(case["host_md"]), None, set()
    else:
        hosts = settings["hosts"]
        on = {name for name, turned_on in settings["drivers"].items() if turned_on}
        homes, max_agents = set(hosts["home"].values()), hosts["max_agents"]
        if case["project"] in hosts["projects"]:
            names = list(hosts["projects"][case["project"]])
        elif role in ("orchestrator", "reviewer"):
            names = [hosts["home"][role]]
        else:
            spill = hosts["overflow"] is not None and max_agents is not None
            names = [hosts["home"]["builder"]] + ([hosts["overflow"]["host"]] if spill else [])
        names = [name for i, name in enumerate(names) if name in on and name not in names[:i]]
        if not names:
            return {"refused": NO_TURNED_ON.format(role=role)}
    listed = []
    for name in names:
        cap = max_agents if name in homes else None
        env = {case["caps"][name]: str(cap)} if cap is not None and name in case["caps"] else {}
        listed.append({"driver": name, "max_agents": cap, "env": env})
    start = "wait"
    for entry in listed:
        name = entry["driver"]
        counted = entry["max_agents"] is not None and not entry["env"]
        if (counted and case["running"].get(name, 0) >= entry["max_agents"]) or name in case["answers_full"]:
            continue
        start = name
        break
    warning = ROSTER_WARNING if settings is not None and case["roster_drivers"] else None
    return {"hosts": listed, "start": start, "warning": warning}


def available(case, schema):
    raw = case["file"]
    if raw is None:
        return False
    try:
        doc = json.loads(raw, object_pairs_hook=KIT.pairs) if isinstance(raw, str) else raw
    except ValueError:
        return False
    if not isinstance(doc, dict) or doc.get("schema") != "openwiz.hosts.v1":
        return False
    if KIT.errors(doc, schema, schema) or rule_errors(doc):
        return False
    age = datetime.strptime(case["now"], UTC) - datetime.strptime(doc["read_at"], UTC)
    return timedelta(0) <= age <= timedelta(minutes=2 * case["tick_minutes"])


def fixtures(folder):
    return sorted(path for path in folder.glob("*.json") if path.name != "expect.json")


class HostsFixtures(unittest.TestCase):
    def setUp(self):
        self.schema = KIT.load(SCHEMA)

    def test_every_valid_fixture_is_accepted(self):
        for path in fixtures(VALID):
            doc = KIT.load(path)
            with self.subTest(fixture=path.name):
                self.assertEqual([], KIT.errors(doc, self.schema, self.schema) + rule_errors(doc))

    def test_every_invalid_fixture_is_refused_at_its_field(self):
        expect = KIT.load(INVALID / "expect.json")
        self.assertEqual(sorted(expect), [path.name for path in fixtures(INVALID)])
        for name, want in expect.items():
            doc = KIT.load(INVALID / name)
            by_schema, by_check = KIT.errors(doc, self.schema, self.schema), rule_errors(doc)
            with self.subTest(fixture=name):
                found = by_schema if want["by"] == "schema" else by_check
                if want["by"] == "check":
                    self.assertEqual([], by_schema, "a check fixture must pass the schema")
                self.assertTrue(any(error.startswith(want["at"] + ":") for error in found),
                                f"{name} accepted at {want['at']}: {by_schema + by_check}")

    def test_every_rule_has_a_fixture(self):
        self.assertEqual(RULES, {KIT.load(path).get("rule") for path in fixtures(VALID)} - {None})

    def test_each_case_reads_as_its_fixture_says(self):
        for path in fixtures(VALID):
            case = KIT.load(path)
            with self.subTest(fixture=path.name):
                if case["schema"] == "openwiz.hosts.v1.case":
                    self.assertEqual(case["expect"], hosts_for(case))
                elif case["schema"] == "openwiz.hosts.v1.snapshot-case":
                    self.assertEqual(case["expect"]["available"], available(case, self.schema))

    def test_settings_sections_read_as_the_settings_contract_defines_them(self):
        settings = KIT.load(SETTINGS_SCHEMA)
        for path in fixtures(VALID) + fixtures(INVALID):
            case = KIT.load(path)
            if case.get("schema") != "openwiz.hosts.v1.case" or case["settings"] is None:
                continue
            for section in ("hosts", "drivers"):
                with self.subTest(fixture=path.name, section=section):
                    found = KIT.errors(case["settings"][section], settings["$defs"][section], settings)
                    self.assertEqual(path.name == "negative-max-agents.json" and section == "hosts", bool(found))

    def test_the_contract_cites_the_exact_texts(self):
        doc, driver, settings = (p.read_text(encoding="utf-8") for p in (DOC, DRIVER_DOC, SETTINGS_DOC))
        self.assertIn(f"Its `next` is exactly `{FULL_NEXT}`", driver)
        for text in (f"`{FULL_NEXT}`", f"`{NO_TURNED_ON.format(role='<role>')}`", f"`{ROSTER_WARNING}`"):
            self.assertIn(text, doc)
        for field in SETTINGS_FIELDS:
            self.assertIn(f"`{field}`", settings)
            self.assertIn(f"`{field}`", doc)

    def test_every_example_is_synthetic(self):
        drivers = {path.name for path in (ROOT / "adapters").iterdir() if path.is_dir()}
        for path in fixtures(VALID) + fixtures(INVALID) + [DOC]:
            text = path.read_text(encoding="utf-8")
            with self.subTest(file=path.name):
                self.assertIsNone(KIT.PRIVATE.search(text))
                self.assertEqual([], [p for p in re.findall(r'"([A-Za-z0-9-]+/[A-Za-z0-9._-]+)"', text)
                                      if not p.startswith("example/")])
                named = set(re.findall(r'"(?:driver|host|orchestrator|builder|reviewer)": "([^"]+)"', text))
                self.assertLessEqual(named, drivers)


if __name__ == "__main__":
    unittest.main(verbosity=1)
