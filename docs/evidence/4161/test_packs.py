from json import JSONDecodeError
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[3]
PACKS = ("sre-on-call", "security-auditor")
contract = runpy.run_path(str(ROOT / "contracts/fixtures/persona/test_fixtures.py"))
load, errors = contract["load"], contract["errors"]
SCHEMA = load(contract["SCHEMA"])


def read_pack(directory):
    persona, theme = (load(directory / f"{kind}.json") for kind in ("persona", "theme"))
    for kind, document in (("persona", persona), ("theme", theme)):
        problems = errors(document, SCHEMA["$defs"][kind], SCHEMA)
        if problems:
            raise ValueError(problems)
        if document["id"] != directory.name:
            raise ValueError(f"{kind} id does not match its pack directory")
    return persona, theme


class PersonaPacks(unittest.TestCase):
    def test_inventory_links_resolve_to_complete_packs(self):
        inventory = ROOT / "personas/README.md"
        self.assertTrue(inventory.is_file(), "persona inventory is missing")
        rows = inventory.read_text(encoding="utf-8").splitlines()
        for slug in PACKS:
            with self.subTest(pack=slug):
                pattern = re.compile(
                    rf"^\| \[{slug}\]\((?P<path>{slug}/)\) \| (?P<name>[^|]+) \| Pro \| [^|]+ \|$"
                )
                matches = [match for row in rows if (match := pattern.search(row))]
                self.assertEqual(len(matches), 1, "each pack needs one inventory link")
                directory = inventory.parent / matches[0]["path"]
                persona, theme = read_pack(directory)
                self.assertEqual(persona["family"], "pro")
                self.assertEqual(persona["name"], matches[0]["name"])
                self.assertEqual(set(theme["sounds"]), {"needs_you", "status"})

    def test_retry_after_partial_theme_read_preserves_existing_data(self):
        source = ROOT / "personas" / PACKS[0]
        self.assertTrue((source / "theme.json").is_file(), "pack theme is missing")
        with TemporaryDirectory() as temp:
            packs = Path(temp)
            directory = packs / source.name
            shutil.copytree(source, directory)
            checker = [sys.executable, "-I", ROOT / "tools/personas/check_personas.py", packs]
            persona = directory / "persona.json"
            theme = directory / "theme.json"
            original_persona = persona.read_bytes()
            original_theme = theme.read_bytes()
            theme.write_bytes(b'{"schema":')
            with self.assertRaises(JSONDecodeError):
                read_pack(directory)
            failed = subprocess.run(checker, capture_output=True, text=True)
            self.assertEqual(failed.returncode, 1)
            self.assertEqual(failed.stdout, "")
            self.assertEqual(failed.stderr, "persona pack 1: invalid or unreadable theme.json\n")
            self.assertEqual(persona.read_bytes(), original_persona)
            self.assertEqual(theme.read_bytes(), b'{"schema":')
            theme.write_bytes(original_theme)
            self.assertEqual(read_pack(directory), read_pack(source))
            retried = subprocess.run(checker, capture_output=True, text=True, check=True)
            self.assertEqual(retried.stdout, "persona packs: 1 valid\n")
            self.assertEqual(retried.stderr, "")
            self.assertEqual(persona.read_bytes(), original_persona)
            self.assertEqual(theme.read_bytes(), original_theme)


if __name__ == "__main__":
    unittest.main()
