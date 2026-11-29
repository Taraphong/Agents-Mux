/*
 * Behaviour checks for the Gemini Live model picker.
 *
 * The real functions are read out of templates/index/index.js and run against a
 * tiny DOM stub. A saved Live model that the verified catalog no longer lists
 * must not stay selectable, because the browser would open the Live socket with
 * it and the session would fail.
 *
 * Run by tests/test_gemini_live_models.py; prints one JSON summary line.
 */

const fs = require("fs");
const path = require("path");

const SOURCE = path.join(__dirname, "..", "templates", "index", "index.js");
const src = fs.readFileSync(SOURCE, "utf8");

function extract(name) {
  const marker = `function ${name}(`;
  const at = src.indexOf(marker);
  if (at < 0) throw new Error(`function ${name} not found in index.js`);
  // Keep the async keyword, and skip the parameter list (a default such as
  // `options = {}` would otherwise be mistaken for the body).
  const start = src.slice(at - 6, at) === "async " ? at - 6 : at;
  let depth = 0;
  let cursor = at + marker.length - 1;
  for (; cursor < src.length; cursor += 1) {
    if (src[cursor] === "(") depth += 1;
    else if (src[cursor] === ")") {
      depth -= 1;
      if (depth === 0) {
        cursor += 1;
        break;
      }
    }
  }
  const bodyStart = src.indexOf("{", cursor);
  depth = 0;
  for (let i = bodyStart; i < src.length; i += 1) {
    if (src[i] === "{") depth += 1;
    else if (src[i] === "}") {
      depth -= 1;
      if (depth === 0) return src.slice(start, i + 1);
    }
  }
  throw new Error(`function ${name} is not closed`);
}

function assert(condition, message) {
  if (!condition) throw new Error(message);
}

function equal(actual, expected, message) {
  assert(
    JSON.stringify(actual) === JSON.stringify(expected),
    `${message}: expected ${JSON.stringify(expected)}, got ${JSON.stringify(actual)}`,
  );
}

/* ---- stubs for the browser the page normally runs in ---- */

const select = {
  value: "",
  children: [],
  set innerHTML(value) {
    if (value === "") this.children = [];
  },
  appendChild(option) {
    this.children.push(option);
  },
};

const documentStub = {
  createElement: () => ({ value: "", textContent: "" }),
};

function $(id) {
  return id === "gemini-live-model" ? select : null;
}

function t(key) {
  return key;
}

const body = `
const geminiSettings = { liveModel: "" };
${extract("isConversationalLiveModel")}
${extract("renderGeminiLiveModels")}
return { renderGeminiLiveModels, geminiSettings };
`;

const api = new Function("$", "document", "t", body)($, documentStub, t);

function reset(saved) {
  select.value = "";
  select.children = [];
  api.geminiSettings.liveModel = saved;
}

function optionValues() {
  return select.children.map((option) => option.value);
}

try {
  // 1. The saved model is gone from the verified catalog: it is not offered.
  reset("gemini-2.5-flash");
  api.renderGeminiLiveModels(["gemini-2.5-flash-live"], "gemini-2.5-flash-live");
  equal(select.value, "", "a model the catalog no longer lists is not selected");
  equal(
    optionValues(),
    ["", "gemini-2.5-flash-live"],
    "the stale model is left out of the picker",
  );

  // 2. A saved model that is still in the catalog stays selected.
  reset("gemini-2.5-flash-live");
  api.renderGeminiLiveModels(["gemini-2.5-flash-live"], "gemini-2.5-flash-live");
  equal(select.value, "gemini-2.5-flash-live", "a catalogued model stays selected");

  // 3. Before the capability report arrives the saved model is kept.
  reset("gemini-2.0-flash-live");
  api.renderGeminiLiveModels([], "gemini-2.5-flash-live");
  equal(
    select.value,
    "gemini-2.0-flash-live",
    "an unknown catalog keeps the saved model",
  );

  // 4. A transcription model is never offered for a voice chat.
  reset("gemini-2.5-flash-live-transcribe");
  api.renderGeminiLiveModels(
    ["gemini-2.5-flash-live-transcribe"],
    "gemini-2.5-flash-live-transcribe",
  );
  equal(select.value, "", "a transcription model is not selected");
  equal(optionValues(), [""], "a transcription model is left out of the picker");

  console.log(JSON.stringify({ ok: true, cases: 4 }));
} catch (error) {
  console.log(JSON.stringify({ ok: false, error: error.message }));
  process.exitCode = 1;
}
