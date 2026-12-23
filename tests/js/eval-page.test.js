import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

import {
  evalComparisonSummary,
  evalRunCounts,
  evalStatusClass,
  evalStatusLabel,
} from "../../templates/index/modules/eval-page.js";

const t = (key, vars = {}) =>
  `${key}${Object.keys(vars).length ? `:${JSON.stringify(vars)}` : ""}`;

test("eval status labels map to translation keys and safe classes", () => {
  assert.equal(evalStatusLabel("passed", t), "eval.statusPassed");
  assert.equal(evalStatusLabel("failed", t), "eval.statusFailed");
  assert.equal(evalStatusLabel("error", t), "eval.statusError");
  assert.equal(evalStatusLabel("other", t), "other");
  assert.equal(evalStatusClass("passed"), "passed");
  assert.equal(evalStatusClass("error"), "error");
  assert.equal(evalStatusClass("nope"), "unknown");
});

test("eval run counts and comparison summaries use translation variables", () => {
  assert.equal(
    evalRunCounts({ passed: 2, failed: 1, errored: 3 }, t),
    'eval.summaryCounts:{"passed":2,"failed":1,"error":3}',
  );
  assert.equal(evalComparisonSummary(null, t), "");
  assert.equal(evalComparisonSummary({ previous_run_id: null }, t), "");
  assert.equal(
    evalComparisonSummary(
      {
        previous_run_id: "run-1",
        regressions: [{ id: "a" }],
        improvements: [],
        new_cases: [{}, {}],
        missing_cases: [],
      },
      t,
    ),
    'eval.comparisonPrevious:{"run":"run-1"} · eval.comparisonSummary:{"regressions":1,"improvements":0,"newCases":2,"missingCases":0}',
  );
});

test("eval page wires the view, markup and existing eval API endpoints", async () => {
  const moduleSource = await readFile(
    new URL("../../templates/index/modules/eval-page.js", import.meta.url),
    "utf8",
  );
  for (const endpoint of [
    "/api/evals/suites",
    "/api/evals/run",
    "/api/evals/runs",
  ]) {
    assert.ok(moduleSource.includes(endpoint), `uses ${endpoint}`);
  }
  const partial = await readFile(
    new URL("../../templates/index/partials/eval.html", import.meta.url),
    "utf8",
  );
  for (const id of [
    'id="eval-view"',
    'id="eval-suites"',
    'id="eval-runs"',
    'id="eval-run-detail"',
    'data-i18n="eval.title"',
  ]) {
    assert.ok(partial.includes(id), `partial has ${id}`);
  }
  const sidebar = await readFile(
    new URL("../../templates/index/partials/sidebar.html", import.meta.url),
    "utf8",
  );
  assert.ok(sidebar.includes('data-view="eval"'));
});
