# b5 fake gh rendezvous, before the fix

The normal run schedules all three jobs promptly. To exercise contention,
temporarily insert this line after `save(); unlock();` in `rendezvous()`
in `tests/fleet/b5_fake.rs` and remove it after the run.

```js
if (group === 'workflow-single' && key === '1103') wait(5000);
```

Run `cargo test -p openwiz-tests --test fleet b5_review_r10_workflow_jobs_share`.
This catches: a late third arrival turning a valid review into an unread record.
The existing assertion requires first_review for every action.

Synthetic failure excerpt (unrelated fields omitted):

```text
tests/fleet/b5_edges.rs:1037:9
"reason":"records unread"
"rule":"look"
test result: FAILED. 0 passed; 1 failed
```

For a missing peer, save the embedded SCRIPT as executable `gh` beside a
fresh `world.json` containing
`{"overrides":{},"inventory_barrier":true,"issues":[],"prs":[]}`.
Run `./gh issue list` alone. This catches: a stalled inventory read that
reports no group or arrival count. Expect a nonzero exit, empty stdout and
stderr naming inventory with 1/3 arrived.

```text
3.03 s, exit 97, stdout='', stderr=''
```
