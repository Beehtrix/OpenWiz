# Ghost text in T3 Code

T3 Code's composer is a Tiptap editor (`data-testid="composer-editor"`). This integration ships as a sidecar because T3 Code closes unsolicited feature hooks. [GS7 decision](https://github.com/openwizdev/OpenWiz/issues/3154#issuecomment-7143278142)

The sidecar draws the gray suffix in an open shadow root at the caret. Tab accepts the rest, Right arrow (or Ctrl/Option+Right, or a tap) accepts the next word and its trailing space, Esc dismisses it until the next word, and a long-press accepts the rest. Accepted text goes in through `document.execCommand("insertText")`, the editor's own input path. Calls are `complete` and `feedback` on `127.0.0.1` only, with redirects refused, as [ghost.v1](../../contracts/ghost.v1.md) describes.

The sidecar starts a fresh engine session for each composer document, including after reload. A multiline prefix preserves paragraph and hard-break separators. When typing contradicts a ghost, the sidecar requests the next completion while it sends feedback about the old one. [Ghost v1 contract](../../contracts/ghost.v1.md)

## Desktop

Start the engine, start Chrome with a remote debugging port, and put the pairing token in a one-line file:

```sh
python3 -I tools/ghost-t3/inject.py --debug-port 9222 --engine-port 17417 --token-file token.txt --target-url http://127.0.0.1:3773
```

The injector attaches only to page targets matching `--target-url`, runs the sidecar and binding in an isolated execution world, reinstalls automatically on reload, and sends the token with no Origin header and redirects disabled. Page scripts cannot see the token or the bridge.

## Web

Load this folder as an unpacked extension. In its options, enter the T3 Code origin (such as `http://127.0.0.1:3773`), the pairing token, and the engine port. Save, grant site access if Chrome asks, then reload T3 Code. Registration matches the saved scheme, host, and port in top-level documents. The authenticated relay independently checks the sender's origin and Chrome site permission before contacting the loopback engine.

The service worker's session-scoped request rule omits its own Origin header on the configured loopback `complete` and `feedback` routes. Web page requests keep their own Origin headers. [Chrome match patterns](https://developer.chrome.com/docs/extensions/develop/concepts/match-patterns)

## Proof

```sh
python3 -I tools/ghost-t3/test_sidecar.py
```

Chrome drives a page whose composer element has T3 Code's attributes, replays `contracts/fixtures/ghost/recall-cases.json`, verifies the desktop injector's isolated world, target restriction, and reload handling, and exercises the unpacked web extension against the engine's refusal rules. It also checks separate streams across reloads and tabs, multiline acceptance, delayed typed-over feedback, and settings rollback and retry after a failed write. The run does not boot the T3 Code application.
