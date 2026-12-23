// Fakes for the add-on's tests: just enough of `browser`, `fetch` and the DOM to
// run the real scripts, unchanged, with node:vm. Not a test file itself.

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const EXT = path.join(__dirname, "..");
const read = (name) => fs.readFileSync(path.join(EXT, name), "utf8");

function load(name, globals) {
  const context = vm.createContext(globals);
  vm.runInContext(read(name), context, { filename: path.join(EXT, name) });
  return context;
}

// Lets every pending promise run. Not a wait: all the fakes resolve at once.
const settle = () => new Promise((resolve) => setImmediate(resolve));

// An element keeps what the scripts do to it. `html` collects every attempt to
// set markup, which the add-on must never make.
function element(tag, html) {
  const e = {
    tag,
    children: [],
    listeners: {},
    attributes: {},
    vars: {},
    className: "",
    textContent: "",
    removed: false,
    classList: { add() {}, remove() {} },
    style: { setProperty: (k, v) => { e.vars[k] = v; } },
    setAttribute: (k, v) => { e.attributes[k] = v; },
    append: (...c) => { e.children.push(...c); },
    addEventListener: (type, fn) => { e.listeners[type] = fn; },
    remove: () => { e.removed = true; },
    attachShadow: () => (e.shadow = element("#shadow", html)),
  };
  for (const name of ["innerHTML", "outerHTML"]) {
    Object.defineProperty(e, name, { set: (v) => html.push(v) });
  }
  e.insertAdjacentHTML = (where, v) => html.push(v);
  return e;
}

// A tab with a page in it, ready for content.js. `send` is runtime.sendMessage.
function fakePage(page, send) {
  const html = [];
  const timers = [];
  const root = element("html", html);
  const url = new URL(page.url ?? "https://jobs.example.com/acme/1");
  const globals = {
    window: {},
    location: { href: url.href, hostname: url.hostname },
    document: {
      title: page.title ?? "Dev at Acme",
      referrer: page.referrer ?? "",
      hidden: false,
      body: { innerText: page.text ?? "We are hiring." },
      documentElement: root,
      createElement: (tag) => element(tag, html),
      querySelectorAll: () => (page.jsonLd ?? []).map((textContent) => ({ textContent })),
    },
    browser: { runtime: { sendMessage: send } },
    requestAnimationFrame: (fn) => fn(),
    setTimeout: (fn, ms) => timers.push({ fn, ms }),
  };

  // The notice on the page, as words: null if there is none.
  function notice() {
    const host = root.children.at(-1);
    if (!host) return null;
    const card = host.shadow.children[1];
    const [mark, body] = card.children;
    const [head, line] = body.children;
    return {
      mark: mark.textContent,
      head: head.textContent,
      line: line.textContent,
      accent: card.vars["--accent"],
      ms: timers.at(-1).ms,
    };
  }
  return { globals, html, notice, timers, root };
}

// The whole add-on: background.js and, injected by a click, content.js, joined
// through runtime.sendMessage.
//   server: { status, body } (body undefined: not JSON), or { down: true }
//   storage: what storage.local holds, or an Error it throws
function fakeAddon({ page = {}, server = {}, storage = {}, scriptError } = {}) {
  const sent = [];
  const badge = {};
  let onMessage;
  let onClicked;
  let content;

  const tab = fakePage(page, (message) =>
    onMessage(structuredClone(message), { tab: { id: 1 } }),
  );

  const background = load("background.js", {
    URL,
    fetch: async (url, options) => {
      sent.push({ url, ...options });
      if (server.down) throw vm.runInContext("new TypeError('NetworkError')", background);
      const status = server.status ?? 200;
      return {
        ok: status >= 200 && status < 300,
        status,
        json: async () => {
          if (server.body === undefined) throw new SyntaxError("not JSON");
          return server.body;
        },
      };
    },
    browser: {
      storage: {
        local: {
          get: async () => {
            if (storage instanceof Error) throw storage;
            return { ...storage };
          },
        },
      },
      runtime: { onMessage: { addListener: (fn) => { onMessage = fn; } } },
      browserAction: {
        setBadgeText: (a) => { badge.text = a.text; },
        setBadgeBackgroundColor: (a) => { badge.color = a.color; },
        setTitle: (a) => { badge.title = a.title; },
        onClicked: { addListener: (fn) => { onClicked = fn; } },
      },
      tabs: {
        executeScript: async (id, { file }) => {
          if (scriptError) throw new Error(scriptError);
          content = load(file, tab.globals);
        },
      },
    },
  });

  async function click(url = tab.globals.location.href) {
    await onClicked({ id: 1, url });
    await settle();
  }

  return {
    ...tab,
    click,
    sent,
    badge,
    injected: () => content !== undefined,
    // The clip as the server would read it.
    clip: () => JSON.parse(sent.at(-1).body),
  };
}

// options.html's three elements and storage.local, with options.js loaded.
async function fakeOptions(stored = {}) {
  const html = [];
  const elements = Object.fromEntries(
    ["form", "port", "status"].map((id) => [id, element(id, html)]),
  );
  const saved = [];
  load("options.js", {
    document: { getElementById: (id) => elements[id] },
    browser: {
      storage: {
        local: {
          get: async () => ({ ...stored }),
          set: async (values) => { saved.push({ ...values }); },
        },
      },
    },
  });
  await settle();

  async function save(text) {
    elements.port.value = text;
    await elements.form.listeners.submit({ preventDefault() {} });
  }
  return { input: elements.port, status: elements.status, saved, save };
}

// extension/protocol/clip.schema.json, checked without a schema library: the
// keywords that schema uses, and no others.
const SCHEMA = JSON.parse(read("protocol/clip.schema.json"));

function checkClip(clip) {
  assert.equal(SCHEMA.additionalProperties, false);
  assert.deepEqual(Object.keys(clip).sort(), [...SCHEMA.required].sort());
  for (const [name, rule] of Object.entries(SCHEMA.properties)) {
    const value = clip[name];
    const { title, type, maxLength, maxItems, pattern, format, items, enum: allowed, const: exact, ...rest } = rule;
    assert.deepEqual(rest, {}, `${name}: a schema keyword this check doesn't know`);
    const actual = Array.isArray(value) ? "array" : Number.isInteger(value) ? "integer" : typeof value;
    assert.equal(actual, type, `${name}: type`);
    if (maxLength !== undefined) assert.ok([...value].length <= maxLength, `${name}: too long`);
    if (maxItems !== undefined) assert.ok(value.length <= maxItems, `${name}: too many`);
    if (pattern !== undefined) assert.match(value, new RegExp(pattern, "u"), name);
    if (format === "date-time") assert.match(value, /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?(Z|[+-]\d\d:\d\d)$/, name);
    if (items !== undefined) for (const item of value) assert.equal(typeof item, items.type, name);
    if (allowed !== undefined) assert.ok(allowed.includes(value), `${name}: ${value}`);
    if (exact !== undefined) assert.equal(value, exact, name);
  }
}

module.exports = { SCHEMA, checkClip, fakeAddon, fakeOptions };
