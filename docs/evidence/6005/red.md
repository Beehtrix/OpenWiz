# Fleet width before implementation

The schema case passes, but the JSON tick omits width on both the serial graph and the retry.

```text
$ cargo test -p openwiz-tests --test fleet k2_width
test k2_width::k2_fleet_tick_schema_validates_width_fixtures_and_refuses_bad_shapes ... ok
test k2_width::k2_live_blockers_and_pairwise_path_collisions ... FAILED
test k2_width::k2_failed_inventory_retries_without_changes_and_off_matches_main ... FAILED
  left: Null
 right: Object {"collisions": Array [], "share": Number(0.3333), "startable": Number(1), "total": Number(3)}
  left: Null
 right: 1
test result: FAILED. 1 passed; 2 failed; 0 ignored; 0 measured; 167 filtered out; finished in 0.08s
```

Folder and glob target probe against the first implementation:

```text
$ cargo test -p openwiz-tests --test fleet k2_live
  left: Array [Object {"path": String("lib/abc.rs"), "tickets": Array [Number(10), Number(11)]}, Object {"path": String("src/"), "tickets": Array [Number(10), Number(11)]}]
 right: Array [Object {"path": String("lib/abc.rs"), "tickets": Array [Number(10), Number(11)]}, Object {"path": String("src/*.rs"), "tickets": Array [Number(10), Number(11)]}]
test result: FAILED. 0 passed; 1 failed; 0 ignored; 0 measured; 169 filtered out; finished in 0.24s
```
