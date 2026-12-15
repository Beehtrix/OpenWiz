"use strict";

(function () {
  if (document.documentElement.dataset.openwizGhost === "on") return;
  var sessionPrefix = globalThis.__openwizGhostSession;
  if (typeof sessionPrefix !== "string" || sessionPrefix.length === 0) return;
  var sessionNonce = Array.from(crypto.getRandomValues(new Uint8Array(16)), function (byte) {
    return byte.toString(16).padStart(2, "0");
  }).join("");
  var sessionId = sessionPrefix + "-" + sessionNonce;
  var longPressMs = globalThis.__openwizGhostLongPressMs;
  if (typeof longPressMs !== "number" || !Number.isFinite(longPressMs) || longPressMs < 1) {
    longPressMs = 500;
  }
  document.documentElement.dataset.openwizGhost = "on";

  var SELECTOR = '[data-testid="composer-editor"][contenteditable="true"]';
  var TIERS = { recall: 1, small_model: 1, draft: 1 };
  var state = {
    sessionId: sessionId,
    seq: 0,
    editor: null,
    prefix: "",
    suggestion: null,
    ghost: "",
    shown: Object.create(null),
    suppress: null,
    applying: false,
    composing: false,
  };

  function stamp(date) {
    return date.toISOString().replace(/\.\d{3}Z$/, "Z");
  }

  function settle() {
    var next = Number(document.documentElement.dataset.openwizSettled || "0") + 1;
    document.documentElement.dataset.openwizSettled = String(next);
  }

  function composerFrom(node) {
    var el = node && node.nodeType === 1 ? node : node && node.parentElement;
    return el && el.closest ? el.closest(SELECTOR) : null;
  }

  function activeEditor() {
    var focused = composerFrom(document.activeElement);
    if (!focused) return null;
    var sel = window.getSelection();
    if (sel && sel.anchorNode) {
      var fromSel = composerFrom(sel.anchorNode);
      if (fromSel && fromSel !== focused) return null;
    }
    return focused;
  }

  var EDITOR_BLOCKS = new Set(["P", "DIV", "PRE", "BLOCKQUOTE", "UL", "OL", "LI",
    "H1", "H2", "H3", "H4", "H5", "H6"]);

  function draftText(editor, boundaryNode, boundaryOffset) {
    var parts = [];

    function walk(node) {
      if (node.nodeType === Node.TEXT_NODE) {
        parts.push(node === boundaryNode ? node.data.slice(0, boundaryOffset) : node.data);
        return node === boundaryNode;
      }
      if (node.nodeName === "BR") {
        var placeholder = node.classList.contains("ProseMirror-trailingBreak")
          || (!node.nextSibling && (!node.previousSibling || node.previousSibling.nodeName === "BR"));
        if (!placeholder) parts.push("\n");
        return false;
      }
      var children = node.childNodes;
      var end = node === boundaryNode ? boundaryOffset : children.length;
      for (var i = 0; i < end; i += 1) {
        var child = children[i];
        if (i > 0 && (EDITOR_BLOCKS.has(child.nodeName) || EDITOR_BLOCKS.has(children[i - 1].nodeName))) {
          parts.push("\n");
        }
        if (walk(child)) return true;
      }
      return node === boundaryNode;
    }

    walk(editor);
    return parts.join("");
  }

  function collapsedCaretPrefix(editor) {
    if (!editor || !editor.isConnected) return null;
    var sel = window.getSelection();
    if (!sel || !sel.rangeCount || !sel.isCollapsed || !sel.anchorNode || !editor.contains(sel.anchorNode)) {
      return null;
    }
    return draftText(editor, sel.anchorNode, sel.anchorOffset);
  }

  function caretAtEnd(editor) {
    var prefix = collapsedCaretPrefix(editor);
    return prefix !== null && prefix === draftText(editor);
  }

  function canAccept(editor) {
    if (!editor || !state.suggestion || !state.ghost || state.editor !== editor) return false;
    var prefix = collapsedCaretPrefix(editor);
    return prefix !== null && prefix === state.prefix;
  }

  function exactKeys(obj, keys) {
    if (!obj || typeof obj !== "object" || Array.isArray(obj)) return false;
    var got = Object.keys(obj);
    if (got.length !== keys.length) return false;
    for (var i = 0; i < keys.length; i += 1) {
      if (got.indexOf(keys[i]) === -1) return false;
    }
    return true;
  }

  function validSuggestion(suggestion, prefix) {
    if (!exactKeys(suggestion, ["id", "text", "full_text", "tier", "confidence", "latency_ms"])) {
      return false;
    }
    if (typeof suggestion.id !== "string" || suggestion.id.length === 0) return false;
    if (typeof suggestion.text !== "string" || suggestion.text.length === 0) return false;
    if (suggestion.full_text !== prefix + suggestion.text) return false;
    if (!TIERS[suggestion.tier]) return false;
    if (typeof suggestion.confidence !== "number" || !Number.isFinite(suggestion.confidence)) return false;
    if (suggestion.confidence < 0 || suggestion.confidence > 1) return false;
    if (typeof suggestion.latency_ms !== "number" || !Number.isFinite(suggestion.latency_ms)) return false;
    if (suggestion.latency_ms < 0) return false;
    var words = suggestion.text.split(/\s+/).filter(Boolean);
    return words.length >= 1 && words.length <= 8;
  }

  function extensionTransport(route, body) {
    var runtime = globalThis.chrome && globalThis.chrome.runtime;
    if (!runtime || typeof runtime.id !== "string" || !runtime.sendMessage) return null;
    return new Promise(function (resolve) {
      try {
        runtime.sendMessage({ route: route, body: body }, function (response) {
          if (runtime.lastError || !response || response.status !== 200) resolve(null);
          else resolve(response.body || null);
        });
      } catch (error) {
        resolve(null);
      }
    });
  }

  function transport(route, body) {
    if (typeof globalThis.__openwizGhostCall === "function") {
      return globalThis.__openwizGhostCall(route, body).then(function (result) {
        if (!result || result.ok !== true || !result.body || typeof result.body !== "object") return null;
        return result.body;
      }, function () { return null; });
    }
    var viaExtension = extensionTransport(route, body);
    if (viaExtension) return viaExtension;
    return Promise.resolve(null);
  }

  function host() {
    var node = document.getElementById("openwiz-ghost-host");
    if (node) return node;
    node = document.createElement("div");
    node.id = "openwiz-ghost-host";
    node.style.cssText = "position:fixed;inset:0;pointer-events:none;z-index:2147483646;";
    node.attachShadow({ mode: "open" });
    document.documentElement.appendChild(node);
    return node;
  }

  function caretRect(editor) {
    var sel = window.getSelection();
    if (sel && sel.rangeCount && sel.anchorNode && editor.contains(sel.anchorNode)) {
      var range = sel.getRangeAt(0).cloneRange();
      range.collapse(false);
      var rects = range.getClientRects();
      var rect = rects.length ? rects[rects.length - 1] : range.getBoundingClientRect();
      if (rect && rect.height > 0) return rect;
    }
    return editor.getBoundingClientRect();
  }

  function render() {
    var root = host().shadowRoot;
    root.textContent = "";
    if (!state.ghost) return;
    var editor = activeEditor();
    if (!canAccept(editor)) return;
    var rect = caretRect(editor);
    var style = getComputedStyle(editor);
    var span = document.createElement("span");
    span.setAttribute("data-ghost", "");
    span.textContent = state.ghost;
    span.style.position = "fixed";
    span.style.left = rect.left + "px";
    span.style.top = (rect.top || editor.getBoundingClientRect().top) + "px";
    span.style.color = style.color;
    span.style.opacity = "0.45";
    span.style.font = style.font;
    span.style.whiteSpace = "pre";
    span.style.pointerEvents = "auto";
    span.addEventListener("pointerdown", onPointerDown);
    root.appendChild(span);
  }

  function clearSuggestion() {
    state.suggestion = null;
    state.ghost = "";
    render();
  }

  function feedback(outcome, chars, target) {
    var suggestion = target || state.suggestion;
    if (!suggestion) return Promise.resolve();
    return transport("feedback", {
      schema: "openwiz.ghost.v1",
      kind: "event",
      at: stamp(new Date()),
      suggestion_id: suggestion.id,
      session_id: state.sessionId,
      surface: "t3-code",
      outcome: outcome,
      tier: suggestion.tier,
      confidence: suggestion.confidence,
      latency_ms: suggestion.latency_ms,
      chars_accepted: chars,
    });
  }

  function insertText(editor, text) {
    editor.focus();
    state.applying = true;
    var ok = false;
    try {
      ok = document.execCommand("insertText", false, text);
    } finally {
      var updated = collapsedCaretPrefix(editor);
      state.prefix = updated === null ? "" : updated;
      state.applying = false;
    }
    return ok;
  }

  function wordSlice(ghost) {
    var i = 0;
    while (i < ghost.length && (ghost[i] === " " || ghost[i] === "\n" || ghost[i] === "\t")) i += 1;
    if (i === ghost.length) return ghost;
    while (i < ghost.length && ghost[i] !== " " && ghost[i] !== "\n" && ghost[i] !== "\t") i += 1;
    if (i < ghost.length && ghost[i] === " ") i += 1;
    return ghost.slice(0, i);
  }

  async function accept(slice, outcome) {
    var editor = activeEditor();
    if (!canAccept(editor) || !slice) {
      clearSuggestion();
      return;
    }
    var suggestion = state.suggestion;
    if (!insertText(editor, slice)) {
      settle();
      return;
    }
    var remaining = state.ghost.slice(slice.length);
    if (!remaining) clearSuggestion();
    else {
      state.ghost = remaining;
      render();
    }
    await feedback(outcome, slice.length, suggestion);
    settle();
  }

  function acceptAll() {
    return accept(state.ghost, "accepted_all");
  }

  function acceptWord() {
    return accept(wordSlice(state.ghost), "accepted_word");
  }

  async function dismiss() {
    var editor = activeEditor();
    if (!canAccept(editor)) {
      clearSuggestion();
      return;
    }
    var prefix = collapsedCaretPrefix(editor);
    var suggestion = state.suggestion;
    state.seq += 1;
    state.suppress = {
      prefix: prefix,
      afterSpace: prefix.length === 0 || /\s$/.test(prefix),
    };
    clearSuggestion();
    await feedback("dismissed", 0, suggestion);
    settle();
  }

  function suppressed(prefix) {
    if (state.suppress === null) return false;
    if (!prefix.startsWith(state.suppress.prefix)) {
      state.suppress = null;
      return false;
    }
    var rest = prefix.slice(state.suppress.prefix.length);
    var still = state.suppress.afterSpace ? /^\s*$/.test(rest) : /^\S*\s*$/.test(rest);
    if (still) return true;
    state.suppress = null;
    return false;
  }

  async function complete(editor, prefix) {
    var my = ++state.seq;
    var body = null;
    try {
      body = await transport("complete", {
        session_id: state.sessionId,
        surface: "t3-code",
        prefix: prefix,
        seq: my,
      });
    } catch (error) {
      body = null;
    }
    if (my !== state.seq) {
      document.documentElement.dataset.openwizDropped = String(my);
      return;
    }
    var suggestion = body && body.suggestion;
    if (!body || body.schema !== "openwiz.ghost.v1" || body.seq !== my
        || !exactKeys(body, ["schema", "seq", "suggestion"])
        || (suggestion !== null && !validSuggestion(suggestion, prefix))) {
      clearSuggestion();
      settle();
      return;
    }
    if (!editor || !editor.isConnected || activeEditor() !== editor || collapsedCaretPrefix(editor) !== prefix) {
      clearSuggestion();
      settle();
      return;
    }
    if (suggestion === null) {
      clearSuggestion();
      settle();
      return;
    }
    state.editor = editor;
    state.prefix = prefix;
    state.suggestion = suggestion;
    state.ghost = suggestion.text;
    render();
    if (!state.shown[suggestion.id]) {
      state.shown[suggestion.id] = true;
      await feedback("shown", 0, suggestion);
    }
    settle();
  }

  async function handlePrefix(editor) {
    if (state.editor && state.editor !== editor) {
      clearSuggestion();
      state.suppress = null;
      state.prefix = "";
    }
    state.editor = editor;
    var next = collapsedCaretPrefix(editor);
    if (next === null) {
      clearSuggestion();
      settle();
      return;
    }
    var prev = state.prefix;
    if (next === prev) {
      settle();
      return;
    }
    state.prefix = next;
    var consumed = next.slice(prev.length);
    if (state.ghost && next.startsWith(prev) && consumed.length > 0 && state.ghost.startsWith(consumed)) {
      var suggestion = state.suggestion;
      var remaining = state.ghost.slice(consumed.length);
      if (!remaining) clearSuggestion();
      else {
        state.ghost = remaining;
        render();
      }
      await feedback("typed_through", consumed.length, suggestion);
      settle();
      return;
    }
    if (state.suggestion) {
      var prevSuggestion = state.suggestion;
      clearSuggestion();
      void feedback("typed_over", 0, prevSuggestion);
    }
    if (suppressed(next)) {
      render();
      settle();
      return;
    }
    await complete(editor, next);
  }

  function onInput(event) {
    if (state.applying || state.composing) return;
    var editor = composerFrom(event.target);
    if (!editor) return;
    void handlePrefix(editor);
  }

  function plainKey(event) {
    return !event.shiftKey && !event.altKey && !event.ctrlKey && !event.metaKey && !event.isComposing;
  }

  function onKeyDown(event) {
    if (event.isComposing || event.keyCode === 229) return;
    var editor = activeEditor();
    if (!editor) return;
    var inEditor = composerFrom(event.target) || document.activeElement === editor
      || (event.target && event.target.nodeType === 1 && editor.contains(event.target));
    if (!inEditor) return;
    if (event.key === "Tab" && plainKey(event)) {
      if (!canAccept(editor)) {
        if (state.ghost || state.suggestion) clearSuggestion();
        return;
      }
      event.preventDefault();
      event.stopPropagation();
      void acceptAll();
      return;
    }
    if (event.key === "Escape" && plainKey(event)) {
      if (!canAccept(editor)) {
        if (state.ghost || state.suggestion) clearSuggestion();
        return;
      }
      event.preventDefault();
      event.stopPropagation();
      void dismiss();
      return;
    }
    if (event.key === "ArrowRight" && !event.shiftKey && !event.metaKey && !event.isComposing) {
      var chord = event.ctrlKey || event.altKey;
      if (!canAccept(editor) || (!chord && !caretAtEnd(editor))) {
        if ((state.ghost || state.suggestion) && !canAccept(editor)) clearSuggestion();
        return;
      }
      event.preventDefault();
      event.stopPropagation();
      void acceptWord();
    }
  }

  function onPointerDown(event) {
    if (event.button !== 0 && event.pointerType === "mouse") return;
    event.preventDefault();
    var held = false;
    var span = event.currentTarget;
    var timer = setTimeout(function () {
      held = true;
      void acceptAll();
    }, longPressMs);
    function end(acceptWordNow) {
      clearTimeout(timer);
      span.removeEventListener("pointerup", up);
      span.removeEventListener("pointercancel", cancel);
      span.removeEventListener("pointerleave", cancel);
      if (acceptWordNow && !held) void acceptWord();
    }
    function up() { end(true); }
    function cancel() { end(false); }
    span.addEventListener("pointerup", up);
    span.addEventListener("pointercancel", cancel);
    span.addEventListener("pointerleave", cancel);
  }

  function onSelectionChange() {
    if (state.applying) return;
    var editor = activeEditor();
    if (state.suggestion || state.ghost) {
      if (!canAccept(editor)) clearSuggestion();
      else render();
    }
    if (editor !== state.editor) {
      state.editor = editor;
      state.prefix = "";
      state.suppress = null;
    } else if (editor && collapsedCaretPrefix(editor) === null) {
      state.prefix = "";
    }
  }

  document.addEventListener("keydown", onKeyDown, true);
  document.addEventListener("input", onInput, true);
  document.addEventListener("compositionstart", function () { state.composing = true; }, true);
  document.addEventListener("compositionend", function (event) {
    state.composing = false;
    var editor = composerFrom(event.target) || activeEditor();
    if (editor) void handlePrefix(editor);
  }, true);
  document.addEventListener("selectionchange", onSelectionChange, true);
  document.addEventListener("focusin", onSelectionChange, true);
  document.addEventListener("blur", function (event) {
    if (!state.applying && composerFrom(event.target) === state.editor) {
      clearSuggestion();
    }
  }, true);
  window.addEventListener("scroll", render, true);
  window.addEventListener("resize", render, true);
  render();
})();
