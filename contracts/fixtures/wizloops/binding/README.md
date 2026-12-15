# Loop binding fixtures (OpenWiz)

OpenWiz's own fixtures for the cron and systemd loop binding,
`crates/core/src/loops/binding.rs`. They are not pinned from WizLoops: the
README one folder up and its SHA-256 record do not cover this folder.

- `loop.md` is a synthetic loop file. Every binding here records its SHA-256.
- `cases.json` maps each binding file to `null` (it reads back as a binding
  for the loop id `synthetic-loop`) or to the exact refusal it gets.
  The core tests check that every `.json` file here has exactly one case.

Everything is synthetic.
