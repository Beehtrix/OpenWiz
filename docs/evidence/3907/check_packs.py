#!/usr/bin/env python3
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
PACKS = ROOT / "personas"
CHECKER = ROOT / "tools" / "personas" / "check_personas.py"
MINE = ("drill-sergeant", "hype-coach", "zen-monk")
FILES = ("persona.json", "theme.json")
BRANDS_FOUND_IN_REVIEW = ("RallyBright",)


def plain(name):
    return "".join(c for c in name.casefold() if c.isalnum())


def check(root):
    return subprocess.run([sys.executable, "-I", str(CHECKER), str(root)],
                          capture_output=True, text=True, check=False).returncode


def read(pack, name):
    return json.loads((PACKS / pack / name).read_text(encoding="utf-8"))


def luminance(colour):
    channels = (int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5))
    r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(one, other):
    high, low = sorted((luminance(one), luminance(other)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def nonempty_greetings_are_distinct(greetings):
    nonempty = [value.casefold() for value in greetings if value]
    return len(set(nonempty)) == len(nonempty)


class CharacterPacks(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def isolate(self, pack):
        target = self.root / f"only-{pack}" / pack
        target.parent.mkdir()
        if (PACKS / pack).is_dir():
            shutil.copytree(PACKS / pack, target)
        else:
            target.mkdir()
        return target

    def test_each_pack_passes_the_schema_check_alone(self):
        for pack in MINE:
            with self.subTest(pack=pack):
                self.assertEqual(check(self.isolate(pack).parent), 0,
                                 f"{pack} must pass the persona and theme schema")

    def test_family_and_names_are_distinct_across_every_shipped_pack(self):
        shipped = sorted(path.name for path in PACKS.iterdir() if path.is_dir())
        self.assertEqual([pack for pack in MINE if pack not in shipped], [], "every pack folder must ship")
        for pack in MINE:
            self.assertEqual(read(pack, "persona.json")["family"], "character", pack)
        for field in ("name", "vibe"):
            values = [read(pack, "persona.json")[field].casefold() for pack in shipped]
            self.assertEqual(len(set(values)), len(shipped), f"each pack needs its own {field}")
        greetings = [read(pack, "persona.json")["greeting"] for pack in shipped]
        self.assertTrue(nonempty_greetings_are_distinct(greetings), "each nonempty greeting must be distinct")
        names = [plain(read(pack, "persona.json")["name"]) for pack in shipped]
        self.assertEqual(len(set(names)), len(shipped), "names may not differ only by spacing or case")

    def test_empty_greetings_are_allowed_while_duplicate_nonempty_greetings_fail(self):
        self.assertTrue(nonempty_greetings_are_distinct(["", "", "Hello.", "Hi."]))
        self.assertFalse(nonempty_greetings_are_distinct(["", "Hello.", "hello."]))

    def test_names_avoid_brands_even_with_spacing_or_case_changed(self):
        taken = {plain(name) for name in BRANDS_FOUND_IN_REVIEW}
        for name in ("Rally Bright", "rally-bright", "RALLYBRIGHT"):
            self.assertIn(plain(name), taken, f"the check must catch {name!r}")
        for pack in MINE:
            self.assertNotIn(plain(read(pack, "persona.json")["name"]), taken, f"{pack} needs an original name")

    def test_themes_carry_both_cues_quietly_and_readable_colours(self):
        for pack in MINE:
            self.assertTrue((PACKS / pack / "theme.json").is_file(), f"{pack} must ship a theme")
            theme = read(pack, "theme.json")
            self.assertEqual(sorted(theme["sounds"]), ["needs_you", "status"], pack)
            for cue in theme["sounds"].values():
                self.assertLessEqual(cue["gain"], 0.06, f"{pack} cues stay subtle")
            for mode in ("light", "dark"):
                tokens = theme[mode]
                for back in ("background", "surface"):
                    for front, least in (("text", 7), ("muted", 4.5), ("accent", 4.5)):
                        self.assertGreaterEqual(contrast(tokens[front], tokens[back]), least,
                                                f"{pack} {mode} {front} on {back}")

    def test_inventory_has_exactly_one_matching_row_per_pack(self):
        rows = [[cell.strip() for cell in line.strip("|\n").split("|")]
                for line in (PACKS / "README.md").read_text(encoding="utf-8").splitlines(True)
                if line.startswith("| [")]
        for pack in MINE:
            mine = [row for row in rows if row[0] == f"[{pack}]({pack}/)"]
            self.assertEqual(len(mine), 1, f"{pack} needs exactly one inventory row")
            persona = read(pack, "persona.json")
            self.assertEqual(mine[0][1:], [persona["name"], "Character", persona["vibe"]])

    def test_half_written_theme_is_refused_and_a_retry_keeps_the_pack(self):
        pack = self.isolate("drill-sergeant")
        root = pack.parent
        self.assertEqual(sorted(path.name for path in pack.iterdir()), sorted(FILES),
                         "the pack must ship exactly its two files")
        before = {name: (pack / name).read_bytes() for name in FILES}
        (pack / "theme.json").write_bytes(before["theme.json"][:len(before["theme.json"]) // 2])
        self.assertEqual(check(root), 1, "a half-written theme must be refused")
        self.assertEqual((pack / "persona.json").read_bytes(), before["persona.json"])
        (pack / "theme.json").write_bytes(before["theme.json"])
        self.assertEqual(check(root), 0, "the retry with the whole file must pass")
        self.assertEqual({name: (pack / name).read_bytes() for name in FILES}, before)
        self.assertEqual({name: (PACKS / "drill-sergeant" / name).read_bytes() for name in FILES}, before)


if __name__ == "__main__":
    unittest.main()
