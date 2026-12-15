"use strict";

function siteURL(value) {
  if (typeof value !== "string") return null;
  try {
    var url = new URL(value);
    if ((url.protocol === "http:" || url.protocol === "https:") && !url.username && !url.password) {
      return url;
    }
  } catch (_) {
    return null;
  }
  return null;
}

function pageOrigin(value) {
  var url = siteURL(value);
  return url && url.origin;
}

function ghostSite(value) {
  var url = siteURL(value);
  if (!url || /[*%]/.test(url.hostname) || url.href !== url.origin + "/") return null;
  var port = url.port || (url.protocol === "https:" ? "443" : "80");
  return { origin: url.origin, match: url.protocol + "//" + url.hostname + ":" + port + "/*" };
}
