// Sends clips from content.js to scout's server (protocol v1, extension/PROTOCOL.md).
// The server saves the clip, then parses it in the same request. The result goes
// back to content.js (which shows the notice) and onto the toolbar button:
// ✓ saved (and written as a posting), = already in scout, × site not on the list
// or (amber) saved but not turned into a posting, ! couldn't save or the parser failed.

const DEFAULT_PORT = 8765;

// The port set on the options page, read on every click. Missing, broken or
// unreadable means the default: reading it never breaks a click.
async function serverPort() {
  try {
    const { port } = await browser.storage.local.get("port");
    if (Number.isInteger(port) && port >= 1024 && port <= 65535) return port;
  } catch (e) {
    // fall through to the default
  }
  return DEFAULT_PORT;
}

function badge(tabId, text, color, title) {
  browser.browserAction.setBadgeText({ tabId, text });
  browser.browserAction.setBadgeBackgroundColor({ tabId, color });
  browser.browserAction.setTitle({ tabId, title });
}

// A string from the server's answer, or "". Title and company come from the page:
// content.js shows them as plain text only (textContent).
function str(v) {
  return typeof v === "string" ? v : "";
}

// A saved clip: what the parser made of it (PROTOCOL.md, "`posting`"). `posting: null`
// (a server that doesn't parse) and an outcome this add-on doesn't know read as a plain save.
function parsed(tabId, res) {
  const p = res.posting && typeof res.posting === "object" ? res.posting : null;
  const outcome = p ? p.outcome : null;
  if (outcome === "written") {
    const title = str(p.title);
    const company = str(p.company);
    const flags = Array.isArray(p.flags) ? p.flags.filter((f) => typeof f === "string" && f) : [];
    let line = title && company ? `${title} · ${company}` : title || company;
    if (flags.length) line += ` · flags: ${flags.join(", ")}`;
    badge(tabId, "✓", "#0f766e", `scout: saved to ${str(p.path) || res.file}`);
    return { state: "saved", file: res.file, line };
  }
  if (outcome === "already") {
    badge(tabId, "=", "#64748b", str(p.path) ? `scout: already in ${p.path}` : "scout: already in scout");
    return { state: "seen" };
  }
  if (outcome === "rejected") {
    const reason = str(p.reason) || "the server gave no reason";
    badge(tabId, "×", "#d97706", `scout: saved, but not turned into a posting: ${reason}`);
    return { state: "rejected", detail: reason };
  }
  if (outcome === "error") {
    const reason = str(p.reason) || "the server gave no reason";
    badge(tabId, "!", "#dc2626", `scout: saved, but the parser failed: ${reason}`);
    return { state: "parse-error", detail: reason };
  }
  badge(tabId, "✓", "#0f766e", `scout: saved to ${res.file}`);
  return { state: "saved", file: res.file };
}

async function send(payload, tabId) {
  const port = await serverPort();
  try {
    const r = await fetch(`http://localhost:${port}/clip`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Scout": "clip" },
      body: JSON.stringify(payload),
    });
    // Every answer is JSON: a ClipResult on 200, a ClipError ({"error": "…"}) otherwise.
    let res = null;
    try {
      res = await r.json();
    } catch (e) {
      res = null;
    }
    if (!r.ok) {
      const why = res && typeof res.error === "string" && res.error ? res.error : "no reason given";
      throw new Error(`server answered ${r.status}: ${why}`);
    }
    const status = res && res.status;
    if (status === "saved") return parsed(tabId, res);
    if (status === "duplicate") {
      badge(tabId, "=", "#64748b", "scout: already saved earlier");
      return { state: "seen" };
    }
    if (status === "not-listed") {
      badge(tabId, "×", "#64748b", "scout: this site isn't on scout's site list, or is banned");
      return { state: "refused" };
    }
    throw new Error("server sent an answer the add-on doesn't understand. Update scout and the add-on.");
  } catch (e) {
    const detail =
      e instanceof TypeError
        ? `scout's server isn't reachable at localhost:${port}. Start it (scout serve), or set its port in the add-on's settings.`
        : e.message;
    badge(tabId, "!", "#dc2626", `scout: ${detail}`);
    return { state: "error", detail };
  }
}

browser.runtime.onMessage.addListener((msg, sender) => {
  if (msg && msg.type === "clip" && sender.tab) return send(msg.payload, sender.tab.id);
});

// ---- toolbar button --------------------------------------------------------
// A click on any http(s) page: content.js collects the page and sends it as a clip.
// The server decides whether the site is on the list.

async function saveNow(tabId) {
  try {
    await browser.tabs.executeScript(tabId, { file: "content.js" });
  } catch (e) {
    // Firefox's own pages (about:, add-ons store) can't be scripted at all.
    badge(tabId, "!", "#dc2626", `scout: cannot read this page (${e.message})`);
  }
}

browser.browserAction.onClicked.addListener(async (tab) => {
  let u;
  try {
    u = new URL(tab.url);
  } catch (e) {
    return;
  }
  // Firefox's own pages (about:, the add-ons store) and other schemes: do nothing.
  if (u.protocol !== "https:" && u.protocol !== "http:") return;
  return saveNow(tab.id);
});
