// What the add-on sends: the request, the clip against its schema, and the cuts.

const test = require("node:test");
const assert = require("node:assert/strict");
const { SCHEMA, checkClip, fakeAddon } = require("./fakes.js");

const ANSWER = { body: { status: "duplicate" } };

async function clicked(options) {
  const addon = fakeAddon({ server: ANSWER, ...options });
  await addon.click();
  return addon;
}

test("the request and the clip", async () => {
  const posting = { "@type": "JobPosting", title: "Dev", hiringOrganization: { name: "Acme" } };
  const page = { title: "Dev", referrer: "https://www.google.com/", text: "text", jsonLd: [JSON.stringify(posting)] };
  const addon = await clicked({ page });

  const [request] = addon.sent;
  assert.equal(request.method, "POST");
  assert.deepEqual({ ...request.headers }, { "Content-Type": "application/json", "X-Scout": "clip" });
  const clip = addon.clip();
  checkClip(clip);
  assert.deepEqual(
    { ...clip, captured_at: null },
    {
      protocol: 1,
      url: "https://jobs.example.com/acme/1",
      page_title: "Dev",
      referrer: "https://www.google.com/",
      trigger: "button",
      captured_at: null,
      job_postings: [posting],
      page_text: "text",
    },
  );
  assert.equal(addon.notice().line, "Dev · Acme");
});

test("JSON-LD: @graph, lists, type lists and broken blocks", async () => {
  const jsonLd = [
    "{broken",
    JSON.stringify([{ "@type": "Organization" }, { "@type": "JobPosting", title: "one" }]),
    JSON.stringify({ "@graph": [{ "@type": ["Thing", "JobPosting"], title: "two" }] }),
  ];
  const addon = await clicked({ page: { jsonLd } });
  assert.deepEqual(addon.clip().job_postings.map((p) => p.title), ["one", "two"]);
});

test("at most the schema's number of job postings", async () => {
  const max = SCHEMA.properties.job_postings.maxItems;
  const many = Array.from({ length: max + 5 }, () => ({ "@type": "JobPosting" }));
  const addon = await clicked({ page: { jsonLd: [JSON.stringify(many)] } });
  checkClip(addon.clip());
  assert.equal(addon.clip().job_postings.length, max);
});

// page field -> clip field; the limit is the schema's.
const CUTS = [
  ["title", "page_title"],
  ["referrer", "referrer"],
  ["text", "page_text"],
];

for (const [from, field] of CUTS) {
  const max = SCHEMA.properties[field].maxLength;
  // An emoji is two UTF-16 units: one that ends at the limit stays, one that crosses it goes.
  for (const [name, input, expected] of [
    ["too long", "a".repeat(max + 10), "a".repeat(max)],
    ["emoji across the limit", "a".repeat(max - 1) + "😀z", "a".repeat(max - 1)],
    ["emoji just inside", "a".repeat(max - 2) + "😀z", "a".repeat(max - 2) + "😀"],
  ]) {
    test(`${field} cut: ${name}`, async () => {
      const addon = await clicked({ page: { [from]: input } });
      const sent = addon.clip()[field];
      assert.equal(sent.length, expected.length);
      assert.ok(sent === expected); // not assert.equal: its diff of 1.5 MB strings takes minutes
      checkClip(addon.clip());
    });
  }
}

for (const [name, storage, port] of [
  ["nothing saved", {}, 8765],
  ["the saved port", { port: 9000 }, 9000],
  ["lowest", { port: 1024 }, 1024],
  ["highest", { port: 65535 }, 65535],
  ["too low", { port: 1023 }, 8765],
  ["too high", { port: 65536 }, 8765],
  ["a string", { port: "9000" }, 8765],
  ["a fraction", { port: 9000.5 }, 8765],
  ["storage fails", new Error("no storage"), 8765],
]) {
  test(`port: ${name}`, async () => {
    const addon = await clicked({ storage });
    assert.equal(addon.sent[0].url, `http://localhost:${port}/clip`);
  });
}

test("server down names the saved port", async () => {
  const addon = await clicked({ storage: { port: 9000 }, server: { down: true } });
  assert.match(addon.notice().line, /isn't reachable at localhost:9000\./);
});
