import test from "node:test";
import assert from "node:assert/strict";

import {
  MAX_STEPS,
  agentStepKey,
  formatAgentStepSeconds,
  stepOutputText,
  stepsCopyText,
  stepsFromPayload,
  stepsFromProgress,
  toolLabel,
} from "../../templates/index/modules/agent-steps.js";

const translations = {
  "tool.name.run_command": "Run command",
  "agent.toolUnknown": "tool",
};
const t = (key) => translations[key] ?? key;

test("formatAgentStepSeconds keeps two decimals and never goes negative", () => {
  assert.equal(formatAgentStepSeconds(11), "0.01s");
  assert.equal(formatAgentStepSeconds(1420), "1.42s");
  assert.equal(formatAgentStepSeconds(-5), "0.00s");
  assert.equal(formatAgentStepSeconds(null), "0.00s");
});

test("agentStepKey pairs a call by its round and index, not its id", () => {
  assert.equal(agentStepKey({ round: 2, index: 3, call_id: "call_1" }), "2:3");
  assert.equal(agentStepKey({ call_id: "call_1" }), "0:0");
  assert.equal(agentStepKey(null), "0:0");
});

test("toolLabel translates a known tool and falls back to its id", () => {
  assert.equal(toolLabel("run_command", t), "Run command");
  assert.equal(toolLabel("unknown_tool", t), "unknown_tool");
  assert.equal(toolLabel("", t), "tool");
});

test("stepOutputText joins the text parts of a result and caps the size", () => {
  assert.equal(stepOutputText({ stdout: "a", stderr: "b" }), "a\nb");
  assert.equal(stepOutputText({ error: "boom" }), "boom");
  assert.equal(stepOutputText(null), "");
  const long = stepOutputText({ stdout: "x".repeat(5000) });
  assert.equal(long.length, 1201);
  assert.ok(long.endsWith("…"));
});

test("stepsFromPayload keeps valid rows, drops bad ones and caps the list", () => {
  const steps = stepsFromPayload([
    { tool: "run_command", detail: "git status", duration_ms: 11, ok: true },
    { tool: "read_file", duration_ms: "nope" },
    { tool: "read_file", detail: "a.md", duration_ms: 4.6, ok: false, error: "x" },
  ]);
  assert.deepEqual(steps, [
    { tool: "run_command", detail: "git status", duration_ms: 11, ok: true },
    { tool: "read_file", detail: "a.md", duration_ms: 5, ok: false, error: "x" },
  ]);
  assert.equal(stepsFromPayload([]), null);
  assert.equal(stepsFromPayload("nope"), null);

  const many = Array.from({ length: MAX_STEPS + 5 }, (_, index) => ({
    tool: "run_command",
    duration_ms: index,
  }));
  assert.equal(stepsFromPayload(many).length, MAX_STEPS);
});

test("stepsFromProgress reads the card and skips a call with no result", () => {
  const progress = {
    steps: new Map([
      ["1:1", { record: { tool: "run_command", detail: "git status", duration_ms: 11, ok: true } }],
      ["1:2", { record: { tool: "read_file", detail: "a.md", duration_ms: null, ok: true } }],
    ]),
  };
  assert.deepEqual(stepsFromProgress(progress), [
    { tool: "run_command", detail: "git status", duration_ms: 11, ok: true },
  ]);
  assert.equal(stepsFromProgress(null), null);
});

test("stepsCopyText writes one line per tool row", () => {
  const text = stepsCopyText(
    [
      { tool: "run_command", detail: "git status", duration_ms: 11 },
      { tool: "read_file", detail: "", duration_ms: 4 },
    ],
    t,
  );
  assert.equal(text, "- Run command: git status (0.01s)\n- read_file (0.00s)");
  assert.equal(stepsCopyText([], t), "");
});
