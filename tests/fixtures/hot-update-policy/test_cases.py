import copy
import itertools
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from jsonschema import Draft202012Validator


HERE = Path(__file__).resolve().parent
SCHEMA = HERE.parents[2] / "contracts/hot-update.v1.schema.json"
VERSION = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)")
ID = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
UPDATES = (None, "ask", "auto-patches")


def unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON field: {key}")
        result[key] = value
    return result


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_object)


def fields(value, required, where):
    if not isinstance(value, dict) or set(value) != set(required.split()):
        raise ValueError(f"{where}: expected exactly {required}")


def version(value, where):
    if not isinstance(value, str) or not VERSION.fullmatch(value):
        raise ValueError(f"{where}: expected a numeric release version")


def validate(matrix, validator):
    fields(matrix, "offers cases", "matrix")
    offers, cases = matrix["offers"], matrix["cases"]
    if not isinstance(offers, dict) or not offers or not isinstance(cases, list) or not cases:
        raise ValueError("matrix: expected non-empty offers and cases")
    for name, offer in offers.items():
        fields(offer, "selected verification release", f"offer {name}")
        version(offer["selected"], f"offer {name}")
        if offer["verification"] not in ("verified", "checksum-invalid"):
            raise ValueError(f"offer {name}: unknown verification result")
        record = offer["release"]
        if not isinstance(record, dict) or record.get("record") != "release-record":
            raise ValueError(f"offer {name}: expected a release record")
        if not validator.is_valid(record):
            raise ValueError(f"offer {name}: release record fails the hot-update schema")

    ids, combinations = set(), set()
    for case in cases:
        fields(case, "id offer updates yes expected", "case")
        name = case["id"]
        if not isinstance(name, str) or not ID.fullmatch(name):
            raise ValueError("case: invalid id")
        if name in ids:
            raise ValueError(f"duplicate case id: {name}")
        ids.add(name)

        offer, updates, yes = case["offer"], case["updates"], case["yes"]
        if not isinstance(offer, str) or offer not in offers:
            raise ValueError(f"case {name}: unknown offer")
        if updates not in UPDATES or type(yes) is not bool:
            raise ValueError(f"case {name}: invalid settings or consent")
        key = (offer, updates, yes)
        if key in combinations:
            raise ValueError(f"case {name}: duplicate offer, settings and consent")
        combinations.add(key)

        expected = case["expected"]
        fields(expected, "decision selected may_change_selection may_restart", f"case {name} expected")
        if expected["decision"] not in ("apply", "await-confirmation", "refuse-checksum-invalid"):
            raise ValueError(f"case {name}: unknown decision")
        version(expected["selected"], f"case {name} expected selection")
        for flag in ("may_change_selection", "may_restart"):
            if type(expected[flag]) is not bool:
                raise ValueError(f"case {name}: {flag} must be boolean")
        changes = expected["selected"] != offers[offer]["selected"]
        if changes != expected["may_change_selection"] or changes != (expected["decision"] == "apply"):
            raise ValueError(f"case {name}: decision and selection disagree")
        if expected["may_restart"] and not changes:
            raise ValueError(f"case {name}: cannot restart without changing selection")

    if combinations != set(itertools.product(offers, UPDATES, (False, True))):
        raise ValueError("matrix: every offer needs both consent cases for each setting")


class PolicyFixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.matrix = read_json(HERE / "cases.json")
        schema = read_json(SCHEMA)
        Draft202012Validator.check_schema(schema)
        cls.validator = Draft202012Validator(schema)

    def test_golden_matrix_is_consistent(self):
        validate(self.matrix, self.validator)

    def test_missing_field_and_duplicate_id_are_refused(self):
        matrix = copy.deepcopy(self.matrix)
        del matrix["cases"][0]["yes"]
        with self.assertRaisesRegex(ValueError, "expected exactly id offer updates yes expected"):
            validate(matrix, self.validator)
        matrix = copy.deepcopy(self.matrix)
        matrix["cases"].append(matrix["cases"][0])
        with self.assertRaisesRegex(ValueError, "duplicate case id"):
            validate(matrix, self.validator)

    def test_malformed_release_record_is_refused(self):
        matrix = copy.deepcopy(self.matrix)
        del next(iter(matrix["offers"].values()))["release"]["pulled"]
        with self.assertRaisesRegex(ValueError, "release record fails the hot-update schema"):
            validate(matrix, self.validator)

    def test_numeric_patch_applies_without_consent(self):
        matrix = read_json(HERE / "cases.json")
        validate(matrix, self.validator)
        case = next(row for row in matrix["cases"] if row["id"] == "syn-patch-no-auto")
        self.assertEqual((case["updates"], case["yes"]), ("auto-patches", False))
        offer = matrix["offers"][case["offer"]]
        self.assertEqual((offer["verification"], offer["selected"]), ("verified", "0.2.9"))
        self.assertEqual(offer["release"]["latest"], "0.2.10")
        self.assertEqual(case["expected"], {
            "decision": "apply",
            "selected": "0.2.10",
            "may_change_selection": True,
            "may_restart": False,
        })

    def test_failed_read_leaves_matrix_intact_for_retry(self):
        original = (HERE / "cases.json").read_bytes()
        with TemporaryDirectory() as directory:
            path = Path(directory) / "cases.json"
            path.write_bytes(original)
            with patch.object(Path, "read_text", side_effect=OSError("synthetic read failure")):
                with self.assertRaisesRegex(OSError, "synthetic read failure"):
                    read_json(path)
            self.assertEqual(path.read_bytes(), original)
            matrix = read_json(path)
            validate(matrix, self.validator)
            self.assertEqual(matrix, self.matrix)
            self.assertEqual(path.read_bytes(), original)


if __name__ == "__main__":
    unittest.main()
