// Every answer in PROTOCOL.md, from a click to the toolbar badge and the notice.

const test = require("node:test");
const assert = require("node:assert/strict");
const { fakeAddon } = require("./fakes.js");

const TEAL = "#0f766e";
const GREY = "#64748b";
const AMBER = "#d97706";
const RED = "#dc2626";

// state -> the notice's mark, heading and accent colour
const LOOK = {
  saved: ["✓", "Saved to scout", "#2dd4bf"],
  seen: ["=", "Already in scout", "#94a3b8"],
  error: ["!", "Couldn't save to scout", "#f87171"],
  refused: ["×", "Not saved: site isn't on scout's list", "#fbbf24"],
  rejected: ["×", "Saved, but not turned into a posting", "#fbbf24"],
  "parse-error": ["!", "Saved, but the parser failed", "#f87171"],
};

const FILE = "clips/inbox/x.json";
const saved = (posting) => ({ body: { status: "saved", file: FILE, posting } });
const PAGE_LINE = "Dev at Acme"; // the page's own title, when the answer has no better line
const UNKNOWN = "server sent an answer the add-on doesn't understand. Update scout and the add-on.";
const DOWN = "scout's server isn't reachable at localhost:8765. Start it (scout serve), or set its port in the add-on's settings.";

const failed = (name, server, detail) => ({
  name, server, state: "error", line: detail, ms: 9000,
  badge: ["!", RED, `scout: ${detail}`],
});

const CASES = [
  {
    name: "written",
    server: saved({ outcome: "written", path: "p/a/b.md", title: "Dev", company: "Acme", flags: [] }),
    state: "saved", line: "Dev · Acme", badge: ["✓", TEAL, "scout: saved to p/a/b.md"],
  },
  {
    name: "written, with flags",
    server: saved({ outcome: "written", path: "p/a/b.md", title: "Dev", company: "Acme", flags: ["german", "guard"] }),
    state: "saved", line: "Dev · Acme · flags: german, guard", badge: ["✓", TEAL, "scout: saved to p/a/b.md"],
  },
  {
    name: "written, without company or path",
    server: saved({ outcome: "written", title: "Dev" }),
    state: "saved", line: "Dev", badge: ["✓", TEAL, `scout: saved to ${FILE}`],
  },
  {
    name: "already",
    server: saved({ outcome: "already", path: "p/a/b.md" }),
    state: "seen", line: PAGE_LINE, badge: ["=", GREY, "scout: already in p/a/b.md"],
  },
  {
    name: "already, without path",
    server: saved({ outcome: "already" }),
    state: "seen", line: PAGE_LINE, badge: ["=", GREY, "scout: already in scout"],
  },
  {
    name: "rejected",
    server: saved({ outcome: "rejected", reason: "no company name" }),
    state: "rejected", line: "no company name",
    badge: ["×", AMBER, "scout: saved, but not turned into a posting: no company name"],
  },
  {
    name: "rejected, without reason",
    server: saved({ outcome: "rejected" }),
    state: "rejected", line: "the server gave no reason",
    badge: ["×", AMBER, "scout: saved, but not turned into a posting: the server gave no reason"],
  },
  {
    name: "parser error",
    server: saved({ outcome: "error", reason: "KeyError in parse.py" }),
    state: "parse-error", line: "KeyError in parse.py", ms: 9000,
    badge: ["!", RED, "scout: saved, but the parser failed: KeyError in parse.py"],
  },
  {
    name: "saved, posting null",
    server: saved(null),
    state: "saved", line: PAGE_LINE, badge: ["✓", TEAL, `scout: saved to ${FILE}`],
  },
  {
    name: "saved, unknown outcome",
    server: saved({ outcome: "something-new" }),
    state: "saved", line: PAGE_LINE, badge: ["✓", TEAL, `scout: saved to ${FILE}`],
  },
  {
    name: "duplicate",
    server: { body: { status: "duplicate", file: null, posting: null } },
    state: "seen", line: PAGE_LINE, badge: ["=", GREY, "scout: already saved earlier"],
  },
  {
    name: "not-listed",
    server: { body: { status: "not-listed", file: null, posting: null } },
    state: "refused",
    line: "jobs.example.com isn't listed, or is banned. scout's job-site list (sites/job-sites.txt) decides.",
    badge: ["×", GREY, "scout: this site isn't on scout's site list, or is banned"],
  },
  ...[400, 403, 413, 422, 500].map((status) =>
    failed(`error answer ${status}`, { status, body: { error: "why" } }, `server answered ${status}: why`),
  ),
  failed("error answer without JSON", { status: 500 }, "server answered 500: no reason given"),
  failed("200 without JSON", { status: 200 }, UNKNOWN),
  failed("200 with an unknown status", { body: { status: "new" } }, UNKNOWN),
  failed("server down", { down: true }, DOWN),
];

for (const c of CASES) {
  test(c.name, async () => {
    const addon = fakeAddon({ server: c.server });
    await addon.click();
    const [mark, head, accent] = LOOK[c.state];
    assert.deepEqual(addon.notice(), { mark, head, accent, line: c.line, ms: c.ms ?? 4500 });
    const [text, color, title] = c.badge;
    assert.deepEqual(addon.badge, { text, color, title });
  });
}

test("a page Firefox won't let scripts read", async () => {
  const addon = fakeAddon({ scriptError: "Missing host permission" });
  await addon.click();
  assert.deepEqual(addon.badge, { text: "!", color: RED, title: "scout: cannot read this page (Missing host permission)" });
  assert.equal(addon.sent.length, 0);
});

test("a click on a page that isn't http(s) does nothing", async () => {
  for (const url of ["about:addons", "file:///tmp/a.html", "not a url"]) {
    const addon = fakeAddon();
    await addon.click(url);
    assert.equal(addon.injected(), false, url);
    assert.equal(addon.sent.length, 0, url);
    assert.deepEqual(addon.badge, {}, url);
  }
});

test("page and server text is only ever shown as text", async () => {
  const evil = '<img src=x onerror="alert(1)">';
  for (const server of [
    saved(null),
    saved({ outcome: "written", title: evil, company: evil }),
    saved({ outcome: "rejected", reason: evil }),
    { status: 500, body: { error: evil } },
  ]) {
    const addon = fakeAddon({ page: { title: evil, text: evil }, server });
    await addon.click();
    assert.ok(addon.notice().line.includes(evil));
    assert.deepEqual(addon.html, []);
  }
});
