// The options page: the one setting, the server's port.

const test = require("node:test");
const assert = require("node:assert/strict");
const { fakeOptions } = require("./fakes.js");

for (const [name, stored, shown] of [
  ["nothing saved", {}, 8765],
  ["a saved port", { port: 9000 }, 9000],
  ["a broken saved value", { port: "9000" }, 8765],
]) {
  test(`shows: ${name}`, async () => {
    const page = await fakeOptions(stored);
    assert.equal(page.input.value, shown);
  });
}

for (const port of [1024, 65535]) {
  test(`saves ${port}`, async () => {
    const page = await fakeOptions();
    await page.save(String(port));
    assert.deepEqual(page.saved, [{ port }]);
    assert.equal(page.status.textContent, `Saved: port ${port}.`);
    assert.equal(page.status.className, "ok");
    assert.equal(page.input.attributes["aria-invalid"], "false");
  });
}

for (const text of ["0", "80", "1023", "65536", "abc", ""]) {
  test(`refuses "${text}"`, async () => {
    const page = await fakeOptions();
    await page.save(text);
    assert.deepEqual(page.saved, []);
    assert.equal(page.status.textContent, `Not saved: "${text}" isn't a port. Enter a whole number from 1024 to 65535.`);
    assert.equal(page.status.className, "bad");
    assert.equal(page.input.attributes["aria-invalid"], "true");
  });
}
