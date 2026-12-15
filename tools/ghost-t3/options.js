"use strict";

(function () {
  var form = document.querySelector("form");
  var saveButton = form.querySelector("button");
  var originInput = form.querySelector("#origin");
  var tokenInput = form.querySelector("#token");
  var portInput = form.querySelector("#port");
  var statusEl = form.querySelector("#status");
  var scriptId = "t3-composer";

  chrome.storage.local.get({ token: "", port: 17417, origin: "" }).then(function (stored) {
    originInput.value = typeof stored.origin === "string" ? stored.origin : "";
    tokenInput.value = typeof stored.token === "string" ? stored.token : "";
    portInput.value = String(stored.port);
    saveButton.disabled = false;
  }, function () {
    statusEl.textContent = "Could not read settings. Reload this page to retry.";
  });

  async function save(site, token, port) {
    if (!await chrome.permissions.request({ origins: [site.match] })) {
      statusEl.textContent = "T3 Code site permission was not granted.";
      return;
    }

    await navigator.locks.request("openwiz-ghost-options", async function () {
      var previous = (await chrome.scripting.getRegisteredContentScripts({ ids: [scriptId] }))[0];
      var scripts = [{ id: scriptId, matches: [site.match], js: ["extension.js", "sidecar.js"] }];
      if (previous) await chrome.scripting.updateContentScripts(scripts);
      else await chrome.scripting.registerContentScripts(scripts);

      try {
        await chrome.storage.local.set({ origin: site.origin, token: token, port: port });
      } catch (error) {
        if (previous) await chrome.scripting.updateContentScripts([previous]);
        else await chrome.scripting.unregisterContentScripts({ ids: [scriptId] });
        throw error;
      }
    });
    statusEl.textContent = "Saved on this browser. Reload T3 Code.";
  }

  form.addEventListener("submit", async function (event) {
    event.preventDefault();
    if (saveButton.disabled) return;
    var nextPort = Number(portInput.value);
    if (!Number.isInteger(nextPort) || nextPort < 1 || nextPort > 65535) {
      statusEl.textContent = "Port must be from 1 to 65535.";
      return;
    }
    var token = tokenInput.value;
    if (token.length === 0) {
      statusEl.textContent = "A pairing token is required.";
      return;
    }
    var site = ghostSite(originInput.value.trim());
    if (!site) {
      statusEl.textContent = "Enter the T3 Code origin, including its port if needed.";
      return;
    }
    saveButton.disabled = true;
    statusEl.textContent = "";
    try {
      await save(site, token, nextPort);
    } catch (_) {
      statusEl.textContent = "Could not save settings. Try again.";
    } finally {
      saveButton.disabled = false;
    }
  });
})();
