#!/usr/bin/env python3
import hashlib
from pathlib import Path
import runpy
import shutil
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True

ROOT = Path(__file__).resolve().parents[3]
PERSONAS = ROOT / "personas"
FIXTURES = ROOT / "contracts" / "fixtures"
validator = runpy.run_path(str(FIXTURES / "value-meter" / "test_fixtures.py"))
load, errors = validator["load"], validator["errors"]

FAMILY = ("gen-z-intern", "shakespearean", "sports-play-by-play")
WIZPLUGINS_SPEECH_PRESETS = {"formant-low", "formant-steady", "formant-bright"}
FILES = {"persona.json", "theme.json"}


def luminance(colour):
    parts = [int(colour[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in parts]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def contrast(one, other):
    high, low = sorted((luminance(one), luminance(other)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def pack_problems(folder, pack_id):
    try:
        schema = load(FIXTURES.parent / "persona.v1.schema.json")
        names = {entry.name for entry in folder.iterdir()}
        if names != FILES:
            return [f"files: expected {sorted(FILES)}, found {sorted(names)}"]
        persona = load(folder / "persona.json")
        theme = load(folder / "theme.json")
    except (OSError, ValueError) as error:
        return [f"unreadable: {type(error).__name__}"]
    found = [f"persona {e}" for e in errors(persona, schema["$defs"]["persona"], schema)]
    found += [f"theme {e}" for e in errors(theme, schema["$defs"]["theme"], schema)]
    if found:
        return found
    if persona["id"] != pack_id:
        found.append("persona id is not the folder name")
    if theme["id"] != persona["id"]:
        found.append("theme id does not match its persona")
    if persona["family"] != "fun":
        found.append("family is not fun")
    if persona["speech"]["voice_id"] not in WIZPLUGINS_SPEECH_PRESETS:
        found.append("voice_id is not in the reviewed voice registry")
    if not persona["vocabulary"]:
        found.append("vocabulary is empty")
    if set(theme["sounds"]) != {"needs_you", "status"}:
        found.append("sounds must carry both cues")
    for mode in ("light", "dark"):
        tokens = theme[mode]
        for field, floor in (("text", 4.5), ("muted", 4.5), ("accent", 3)):
            for ground in ("background", "surface"):
                if contrast(tokens[field], tokens[ground]) < floor:
                    found.append(f"{mode}.{field} is below {floor}:1 on {ground}")
    return found


def digests(folder):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(folder.iterdir())}


class FunPacks(unittest.TestCase):
    def test_each_pack_passes_the_contract(self):
        for pack_id in FAMILY:
            with self.subTest(pack=pack_id):
                folder = PERSONAS / pack_id
                self.assertTrue((folder / "persona.json").is_file(),
                                f"personas/{pack_id}/persona.json is missing")
                self.assertEqual(pack_problems(folder, pack_id), [])

    def test_names_are_distinct_and_listed(self):
        readme = PERSONAS / "README.md"
        self.assertTrue(readme.is_file(), "personas/README.md is missing")
        rows = readme.read_text(encoding="utf-8").splitlines()
        names = []
        for pack_id in FAMILY:
            persona = load(PERSONAS / pack_id / "persona.json")
            names.append(persona["name"])
            row = f"| [{pack_id}]({pack_id}/) | {persona['name']} | Fun | {persona['vibe']} |"
            with self.subTest(row=pack_id):
                self.assertEqual(rows.count(row), 1)
        self.assertEqual(len(set(names)), len(FAMILY))

    def test_broken_and_partial_packs_are_refused_and_left_alone(self):
        source = PERSONAS / "gen-z-intern"
        self.assertTrue(source.is_dir(), "personas/gen-z-intern/ is missing")
        self.assertEqual(pack_problems(source, "gen-z-intern"), [])
        before = digests(source)
        persona_text = (source / "persona.json").read_text(encoding="utf-8")
        theme_text = (source / "theme.json").read_text(encoding="utf-8")
        voice = load(source / "persona.json")["speech"]["voice_id"]
        self.assertEqual(persona_text.count(f'"{voice}"'), 1)
        self.assertEqual(theme_text.count('"gen-z-intern"'), 1)
        cases = {
            "an unreviewed voice": ("persona.json", persona_text.replace(f'"{voice}"', '"syn-local-voice"')),
            "a field granting authority": ("persona.json", persona_text.replace(
                '"schema"', '"permissions": ["all"], "schema"', 1)),
            "a repeated key": ("persona.json", persona_text.replace(
                '"schema"', '"family": "pro", "schema"', 1)),
            "a partial write": ("persona.json", persona_text[:len(persona_text) // 2]),
            "an empty file": ("theme.json", ""),
            "another pack's theme": ("theme.json", theme_text.replace('"gen-z-intern"', '"shakespearean"')),
            "a cue switch": ("theme.json", theme_text.replace('"sounds": {', '"sounds": {"enabled": true, ', 1)),
        }
        with tempfile.TemporaryDirectory() as temp:
            for name, (file, text) in cases.items():
                with self.subTest(refused=name):
                    self.assertNotEqual(text, (source / file).read_text(encoding="utf-8"))
                    copy = Path(temp) / name.replace(" ", "-") / "gen-z-intern"
                    shutil.copytree(source, copy)
                    self.assertEqual(pack_problems(copy, "gen-z-intern"), [])
                    (copy / file).write_text(text, encoding="utf-8")
                    self.assertTrue(pack_problems(copy, "gen-z-intern"))
                    (copy / file).write_bytes((source / file).read_bytes())
                    self.assertEqual(pack_problems(copy, "gen-z-intern"), [], "a retry with the good bytes passes")
            missing = Path(temp) / "missing-theme" / "gen-z-intern"
            shutil.copytree(source, missing)
            (missing / "theme.json").unlink()
            self.assertTrue(pack_problems(missing, "gen-z-intern"))
            self.assertTrue(pack_problems(source, "shakespearean"))
        self.assertEqual(digests(source), before)


if __name__ == "__main__":
    unittest.main()
