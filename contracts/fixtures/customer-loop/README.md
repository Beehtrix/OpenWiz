# Customer loop fixtures

Every person, number, handle, email, message, account and link here is invented.
Phone numbers use the fictional `555 01xx` range, emails `example.com`, and
GitHub accounts start with `synthetic-`. Run the offline proof from the
repository root with `python3 -I contracts/fixtures/customer-loop/test_fixtures.py`.

- `valid.json` names complete `openwiz.customer-loop.v1` records; each is one of
  the contract's examples. The schema accepts every one.
- `reused.json` holds the context engine's own shapes as the loop uses them: the
  `imessage-manifest`, `x-manifest` and `linkedin-manifest` connector manifests and
  a `transcript`. They validate against `contracts/context-engine.v1.schema.json`
  unchanged, and every ledger item nested in a valid record does too.
- Each `broken.json` row changes one field of its named valid record and the
  schema refuses the result. A row with no `value` removes the field; a `join`
  row sets the field to its fragments joined in memory, so no secret shape rests
  on disk. Paths are arrays of property names or zero-based array indices.
- `people-file.json` is the exact bytes of a private `people.json`; the valid
  bug item's `people_file.blob` is its Git blob id, and its `verified_literals`
  are what the filer rebuilds from it.
- `retry.json` holds release follow-up retries: the private files before and
  after a run that finishes an interrupted one, with one draft per item.
- `red-run.txt` is the failing run before the schema and fixtures existed;
  `red-run-review.txt` the failing run before the review fixes (verified
  literals, the unavailable gate, release evidence and the retry record);
  `red-run-recheck.txt` the failing run before the people-file hand-off and the
  fixed it-shipped draft id.

| Case | Valid record | Rule |
| --- | --- | --- |
| verified-how | `people` | A person is verified only by the owner's yes or by a payment. |
| payer-match | `people` | A payer is matched by email or phone only. |
| person-identities | `people` | A verified person covers at least one source identity. |
| team-list | `people` | The team list is always present. |
| excluded-source | `people` | A listed identity names a known source. |
| declined-kept | `people` | A no is kept, so nobody is proposed twice. |
| position-text | `read-positions` | A read position keeps the last message read and nothing else. |
| position-digest | `read-positions` | A conversation is kept only as a digest, never as a handle. |
| position-connector | `read-positions` | Positions belong to one of the loop's three connectors. |
| item-state | `customer-file` | Each item has exactly one closed state. |
| item-redaction | `customer-file` | Secret shapes are redacted before any write. |
| engine-sent | `customer-file` | The loop never sends a reply. |
| security-issue-link | `customer-file` | A security item never links a public issue. |
| security-ticketed | `customer-file` | A security item never becomes Ticketed. |
| advisory-only-exists | `customer-file` | The file records only that a private report exists. |
| waiting-flag | `customer-file` | The file says whether the person is waiting on an answer. |
| draft-pending | `waiting-on-you` | The file lists only pending drafts. |
| verify-one-line | `waiting-on-you` | A verify proposal gives a one-line reason. |
| verify-identity | `waiting-on-you` | A verify proposal names the identity it would verify. |
| refusal-no-text | `waiting-on-you` | A privacy refusal names the rule and line, never the matched text. |
| first-issue-text | `waiting-on-you` | The first issue waits for a yes to its exact text. |
| target-public | `private-target` | A public repository refuses. |
| target-unknown | `private-target` | An unknown visibility refuses. |
| target-foreign | `private-target` | A repository the owner does not own refuses. |
| target-default-branch | `private-target` | The loop commits straight to the default branch. |
| draft-extra-label | `bug-item` | An issue draft carries no label but `from-a-user`. |
| draft-other-label | `bug-item` | An issue draft carries exactly the `from-a-user` label. |
| draft-milestone | `bug-item` | An issue draft sets no milestone. |
| draft-title-line | `bug-item` | An issue title is one line. |
| security-answer | `bug-item` | Security is `no`, `yes` or `unsure`. |
| owner-yes-digest | `bug-item` | The owner's yes is bound to the exact text by its digest. |
| bug-literals-missing | `bug-item` | The filer gets every verified person's literals with the bug item. |
| bug-literals-empty | `bug-item` | An empty literals list is no list: it refuses. |
| bug-literals-person | `bug-item` | Each verified person brings at least one literal. |
| people-file-missing | `bug-item` | The hand-off names the private people file it was built from. |
| people-file-blob | `bug-item` | The people file is named by its exact Git blob id. |
| people-file-count | `bug-item` | The hand-off states how many verified people the file holds. |
| gate-owner-literals | `privacy-gate-passed` | The owner's literals list is required. |
| gate-people-literals | `privacy-gate-passed` | A gate that ran checked at least one verified person's literals. |
| unavailable-never-passes | `privacy-gate-unavailable` | Missing literals refuse; they never pass as an empty list. |
| gate-no-text | `privacy-gate-refused` | A gate refusal never holds the matched text. |
| gate-names-rule | `privacy-gate-refused` | A gate refusal names its rule. |
| advisory-never-issue | `security-route` | A security item becomes a private advisory, never an issue. |
| advisory-no-label | `security-route` | An advisory report carries no public label. |
| filed-link | `filed-as-app` | A filed issue is named by its link. |
| filed-identity | `filed-as-app` | The identity is the App or the owner's login. |
| app-login | `filed-as-app` | The App files as `openwiz[bot]`. |
| owner-login | `filed-as-owner` | The owner's identity is their GitHub login. |
| advisory-result-private | `filed-advisory` | An advisory result names no public issue. |
| linked-issue | `linked` | A linked item names the open issue it joined. |
| held-decide | `held` | A held issue points to the owner's Decide item. |
| refused-files-nothing | `refused` | A refusal files nothing. |
| uncertain-read | `uncertain` | A lost response is reconciled by reading, never retried. |
| release-comment | `release-closing` | A closed issue gets exactly `Fixed in <version>.` |
| release-fix-evidence | `release-closing` | A closed issue names the fix the published version contains. |
| release-published | `release-closing` | Only a published version closes issues. |
| shipped-draft | `release-closing` | The it-shipped note is a draft the loop never sends. |
| shipped-draft-id | `release-closing` | An it-shipped draft's id is its item's id, `-shipped-`, then the version. |
| shipped-draft-item | `release-closing` | An it-shipped draft names the item it follows up. |
| release-proof | `release-closing` | Done carries the release's link as proof. |
| retry-public-state | `release-closing-retry` | Each closed issue says whether this run posted or found the public close. |
| stripe-name | `pass-request` | The Stripe key is looked up only by its fixed name. |
| stripe-no-key | `pass-request` | The request never carries the key itself. |
| sweep-window | `pass-request` | The sweep window is 1 to 365 days. |
| pass-connector | `pass-request` | The pass turns on only the loop's connectors. |
| pass-sent | `pass-report` | Nothing is ever sent. |
| pass-identity | `pass-report` | Each run's report names the identity it used. |
| request-no-sign-in | `connector-request` | A connector request carries no sign-in. |
| run-reads-only | `connector-run` | A connector only reads. |
| run-no-text | `connector-run` | A connector run's summary keeps no message text. |
