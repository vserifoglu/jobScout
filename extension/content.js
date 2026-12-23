// Injected when you click the toolbar button, on any http(s) page. It hands the
// page to background.js as a protocol v1 clip (extension/PROTOCOL.md), which
// sends it to scout's server on localhost, and shows a small notice with the
// result. It never clicks, types or submits anything on the page.

(() => {
  // The cuts PROTOCOL.md asks the add-on to make; the server refuses anything longer.
  const MAX_TEXT = 1_500_000;
  const MAX_TITLE = 2_000;
  const MAX_REFERRER = 4_000;
  const MAX_POSTINGS = 20;
  const TOAST_MS = 4_500;

  function jobPostings() {
    const found = [];
    const visit = (node) => {
      if (Array.isArray(node)) return node.forEach(visit);
      if (!node || typeof node !== "object") return;
      const type = node["@type"];
      if (type === "JobPosting" || (Array.isArray(type) && type.includes("JobPosting"))) {
        found.push(node);
      }
      if (node["@graph"]) visit(node["@graph"]);
    };
    for (const s of document.querySelectorAll('script[type="application/ld+json"]')) {
      try {
        visit(JSON.parse(s.textContent));
      } catch (e) {
        // broken JSON-LD on the page; ignore it
      }
    }
    return found;
  }

  // Cut to at most n UTF-16 units without splitting a surrogate pair (an emoji
  // cut in half would make the JSON invalid for the server).
  function cut(s, n) {
    const t = s.slice(0, n);
    return /[\uD800-\uDBFF]$/.test(t) ? t.slice(0, -1) : t;
  }

  function pageText() {
    return cut(document.body ? document.body.innerText : "", MAX_TEXT);
  }

  // Job title and company for the notice. Page data is untrusted: it is only
  // ever shown as plain text (textContent), never as HTML.
  function label(postings) {
    const p = postings[0] || {};
    const org = p.hiringOrganization;
    const company = typeof org === "string" ? org : org && typeof org.name === "string" ? org.name : "";
    const title = typeof p.title === "string" && p.title ? p.title : document.title;
    return company ? `${title} · ${company}` : title;
  }

  async function clip() {
    const postings = jobPostings();
    let res;
    try {
      res = await browser.runtime.sendMessage({
        type: "clip",
        payload: {
          protocol: 1,
          url: location.href,
          page_title: cut(document.title, MAX_TITLE),
          referrer: cut(document.referrer, MAX_REFERRER),
          trigger: "button",
          captured_at: new Date().toISOString(),
          job_postings: postings.slice(0, MAX_POSTINGS),
          page_text: pageText(),
        },
      });
    } catch (e) {
      res = { state: "error", detail: e.message };
    }
    toast(res || { state: "error", detail: "no answer from the add-on" }, label(postings));
  }

  // ---- notice -------------------------------------------------------------
  // Bottom-right card in a closed shadow root, so the page's CSS can't change
  // it. If the tab is in the background, it waits until you switch to it.

  const STYLE = `
    :host { all: initial; }
    .card {
      position: fixed; right: 20px; bottom: 20px; z-index: 2147483647;
      display: flex; gap: 12px; align-items: flex-start;
      width: min(360px, calc(100vw - 40px)); box-sizing: border-box;
      padding: 14px 14px 14px 16px; border-radius: 12px;
      background: #111816; color: #e8efed;
      border: 1px solid #24312e; border-left: 4px solid var(--accent);
      box-shadow: 0 10px 30px rgba(0,0,0,.28), 0 2px 6px rgba(0,0,0,.18);
      font: 13px/1.4 system-ui, -apple-system, "Segoe UI", sans-serif;
      cursor: pointer; opacity: 0; transform: translateY(12px);
      transition: opacity .2s ease, transform .2s ease;
    }
    .card.in { opacity: 1; transform: none; }
    .mark {
      flex: none; width: 24px; height: 24px; border-radius: 50%;
      display: grid; place-items: center;
      background: var(--accent); color: #0b1110; font-weight: 700; font-size: 14px;
    }
    .body { min-width: 0; }
    .head { font-weight: 600; font-size: 13.5px; color: #fff; }
    .line {
      margin-top: 2px; color: #a9b8b4; overflow: hidden;
      display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 3;
    }
    @media (prefers-reduced-motion: reduce) { .card { transition: none; transform: none; } }
  `;

  const LOOK = {
    saved: { accent: "#2dd4bf", mark: "✓", head: "Saved to scout" },
    seen: { accent: "#94a3b8", mark: "=", head: "Already in scout" },
    error: { accent: "#f87171", mark: "!", head: "Couldn't save to scout" },
    refused: { accent: "#fbbf24", mark: "×", head: "Not saved: site isn't on scout's list" },
    // Saved, then parsed by the server (PROTOCOL.md, "`posting`").
    rejected: { accent: "#fbbf24", mark: "×", head: "Saved, but not turned into a posting" },
    "parse-error": { accent: "#f87171", mark: "!", head: "Saved, but the parser failed" },
  };

  // Line and how long it stays. A saved clip's line comes from the server's parse
  // (background.js): `res.line` is "title · company" (· flags) for a written posting,
  // `res.detail` the reason otherwise. Everything is shown as plain text.
  function words(res, text) {
    switch (res.state) {
      case "error":
        return { line: res.detail || "unknown error", ms: TOAST_MS * 2 };
      case "parse-error":
        return { line: res.detail || "the server gave no reason", ms: TOAST_MS * 2 };
      case "rejected":
        return { line: res.detail || "the server gave no reason" };
      case "refused":
        return { line: `${location.hostname} isn't listed, or is banned. scout's job-site list (sites/job-sites.txt) decides.` };
      default:
        return { line: typeof res.line === "string" && res.line ? res.line : text };
    }
  }

  function toast(res, text) {
    const look = LOOK[res.state] || LOOK.error;
    const said = words(LOOK[res.state] ? res : { state: "error", detail: res.detail }, text);
    const line = said.line;
    const shownMs = said.ms || TOAST_MS;
    const show = () => {
      // One notice at a time, also across injections of this script (the toolbar
      // button injects it again): the content-script window is shared, the page's isn't.
      if (window.__scoutToast) window.__scoutToast.remove();
      const host = document.createElement("div");
      const root = host.attachShadow({ mode: "closed" });
      const style = document.createElement("style");
      style.textContent = STYLE;
      const card = document.createElement("div");
      card.className = "card";
      card.style.setProperty("--accent", look.accent);
      card.setAttribute("role", "status");
      const mark = document.createElement("div");
      mark.className = "mark";
      mark.textContent = look.mark;
      const body = document.createElement("div");
      body.className = "body";
      const head = document.createElement("div");
      head.className = "head";
      head.textContent = look.head;
      const sub = document.createElement("div");
      sub.className = "line";
      sub.textContent = line;
      sub.title = line;
      body.append(head, sub);
      card.append(mark, body);
      root.append(style, card);
      document.documentElement.append(host);
      window.__scoutToast = host;
      requestAnimationFrame(() => requestAnimationFrame(() => card.classList.add("in")));
      const close = () => {
        card.classList.remove("in");
        setTimeout(() => host.remove(), 250);
        if (window.__scoutToast === host) window.__scoutToast = null;
      };
      card.addEventListener("click", close);
      setTimeout(close, shownMs);
    };
    if (document.hidden) {
      document.addEventListener("visibilitychange", function once() {
        if (document.hidden) return;
        document.removeEventListener("visibilitychange", once);
        show();
      });
    } else {
      show();
    }
  }

  clip();
})();
