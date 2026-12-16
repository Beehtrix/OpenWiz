# `openwiz fleet tick --dry-run` lease fixtures (#6004)

Synthetic launch-fleet `lease` records for `tests/fleet/k1_leases.rs`. Every value is synthetic. `cases.json` holds one fresh bot lease, one expired bot lease and one expired human lease, each on an open ticket with one open pull request. A lease line has no form in the fixture scan, so the test writes each record's first line, `launch-fleet: lease <login> until <time>`, from these values and serves it through the fake `gh` (`tests/fake-gh/main.rs`).

Only the expired bot lease's pull request is a reap candidate: a human's pull request never is, and a fresh lease is still held.
