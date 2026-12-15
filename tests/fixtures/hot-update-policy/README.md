# Hot-update policy golden cases

These synthetic cases specify what an update decision permits. The future
`openwiz update --hot` proof can use each case to compare the observable result
with its literal expectation. The policy comes from
[hot-update v1](../../../contracts/hot-update.v1.md#update-setting).

Each case names an entry in `offers`. That entry supplies the currently
selected release, the verification result, and a synthetic `release-record`
in the channel's format. The bad-checksum offer supplies a structurally
valid record describing the candidate. Its verification result says that the
payload failed verification.

- `updates: null` means the owner setting is absent. `yes` models the presence
  of confirmation for this exact offer.
- `expected.decision` says whether the command may apply, must wait for
  confirmation, or must refuse because the checksum failed.
- `expected.selected` is the selection after a successful permitted update
  or the unchanged selection when the command waits or refuses.
- `may_change_selection` and `may_restart` are permissions for that decision.
  A permitted minor or major offer may use the full install path. A permitted
  hot patch or same-minor pulled-release return leaves running launches alone.

The five offers cover a same-minor patch from 9 to 10, a minor, a major, an
installed pulled release with a verified last good version, and a bad
checksum. Each has both consent values for each of the three setting states.

Run the consistency proof from the repository root, with the same
`jsonschema` dependency available as for the existing
[hot-update fixture check](../../../contracts/fixtures/hot-update/README.md).

```sh
python3 -I tests/fixtures/hot-update-policy/test_cases.py
```

The proof checks the matrix and validates each embedded release record with
the hot-update schema's Draft 2020-12 validator. It reads synthetic files only.
