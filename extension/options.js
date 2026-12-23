// The add-on's one setting: the port of scout's server on localhost, kept in
// storage.local. background.js reads it on every click, so no reload is needed.

const DEFAULT_PORT = 8765;
const form = document.getElementById("form");
const input = document.getElementById("port");
const statusLine = document.getElementById("status");

function say(kind, text) {
  statusLine.className = kind;
  statusLine.textContent = text;
  input.setAttribute("aria-invalid", kind === "bad" ? "true" : "false");
}

function valid(port) {
  return Number.isInteger(port) && port >= 1024 && port <= 65535;
}

async function show() {
  try {
    const { port } = await browser.storage.local.get("port");
    input.value = valid(port) ? port : DEFAULT_PORT;
  } catch (e) {
    input.value = DEFAULT_PORT;
    say("bad", `Couldn't read the saved port: ${e.message}`);
  }
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const text = input.value.trim();
  const port = /^[0-9]+$/.test(text) ? Number(text) : NaN;
  if (!valid(port)) {
    say("bad", `Not saved: "${text}" isn't a port. Enter a whole number from 1024 to 65535.`);
    return;
  }
  try {
    await browser.storage.local.set({ port });
    input.value = port;
    say("ok", `Saved: port ${port}.`);
  } catch (e) {
    say("bad", `Not saved: ${e.message}`);
  }
});

input.addEventListener("input", () => say("", ""));

show();
