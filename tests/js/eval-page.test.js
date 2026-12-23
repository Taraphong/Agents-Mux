import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

import {
  evalComparisonSummary,
  evalRunCounts,
  evalRunDetailHtml,
  evalStatusClass,
  evalStatusLabel,
} from "../../templates/index/modules/eval-page.js";
import { escapeHtml } from "../../templates/index/modules/dom.js";
import { I18N } from "../../templates/index/modules/i18n-dictionary.js";

const t = (key, vars = {}) =>
  `${key}${Object.keys(vars).length ? `:${JSON.stringify(vars)}` : ""}`;

const translator = (language) => (key, vars = {}) =>
  String(I18N[language][key] ?? key).replace(/\{(\w+)\}/g, (match, name) =>
    vars[name] === undefined || vars[name] === null
      ? match
      : String(vars[name]),
  );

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

test("eval run detail renders passed and failed cases with checks, judge and comparison", () => {
  const run = {
    run_id: "run-new",
    suite_name: "basic",
    created_at: "2026-12-23T10:00:04+07:00",
    status: "failed",
    provider: "nvidia",
    model: "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning",
    passed: 1,
    failed: 1,
    errored: 0,
    duration_ms: 1234,
    comparison: {
      previous_run_id: "run-prev",
      regressions: [{ id: "r1" }],
      improvements: [{ id: "i1" }],
      new_cases: [{ id: "n1" }],
      missing_cases: [],
    },
    results: [
      {
        id: "answers-short-question",
        status: "passed",
        answer: "OK",
        latency_ms: 321,
        checks: [
          { type: "contains", passed: true, detail: "answer contains 'OK'" },
          {
            type: "max_chars",
            passed: true,
            detail: "answer has at most 20 characters",
          },
        ],
      },
      {
        id: "judge-and-failed-check",
        status: "failed",
        answer: "HELLO <script>alert(1)</script>",
        latency_ms: 456,
        checks: [
          {
            type: "contains",
            passed: false,
            detail: "answer contains 'GOODBYE'",
          },
        ],
        judge: { score: 5, reason: 'Reply is "HELLO" & <ok>' },
      },
    ],
  };
  const expected = {
    en: {
      comparisonTitle: "Compared with the previous run",
      comparison:
        "Previous run: run-prev · 1 regressions · 1 improvements · 1 new cases · 0 missing cases",
      passed: "Passed",
      failed: "Failed",
      checks: "Checks",
      judge: "Judge",
      score: "Score 5/5",
      answer: "Answer",
      duration: "Duration",
    },
    th: {
      comparisonTitle: "เทียบกับ run ก่อนหน้า",
      comparison:
        "run ก่อนหน้า: run-prev · regression 1 · ดีขึ้น 1 · case ใหม่ 1 · case หายไป 0",
      passed: "ผ่าน",
      failed: "ไม่ผ่าน",
      checks: "Checks",
      judge: "Judge",
      score: "คะแนน 5/5",
      answer: "คำตอบ",
      duration: "ใช้เวลา",
    },
  };

  for (const language of ["en", "th"]) {
    const labels = expected[language];
    const html = evalRunDetailHtml(run, translator(language), escapeHtml);

    assert.ok(html.includes('<h3>basic</h3>'), `${language} shows the suite name`);
    assert.ok(
      html.includes(`<span class="eval-badge failed">${labels.failed}</span>`),
      `${language} marks the run as failed`,
    );
    assert.ok(
      html.includes("nvidia · nvidia/nemotron-3-nano-omni-30b-a3b-reasoning"),
      `${language} shows provider and model`,
    );
    assert.ok(
      html.includes(`<strong>${labels.passed}</strong> 1`) &&
        html.includes(`<strong>${labels.failed}</strong> 1`),
      `${language} shows passed and failed stats`,
    );
    assert.ok(
      html.includes(`<strong>${labels.duration}</strong> 1234 ms`),
      `${language} shows the run duration`,
    );
    assert.ok(
      html.includes(
        `<p class="hint eval-comparison"><strong>${labels.comparisonTitle}</strong> ${labels.comparison}</p>`,
      ),
      `${language} shows the comparison with the previous run`,
    );
    assert.ok(
      html.includes('<details class="eval-case">') &&
        html.includes('<details class="eval-case" open>'),
      `${language} opens failed cases and keeps passed cases collapsed`,
    );
    assert.ok(
      html.includes(
        `<span class="eval-badge passed">${labels.passed}</span>`,
      ) &&
        html.includes(
          `<span class="eval-badge failed">${labels.failed}</span>`,
        ),
      `${language} shows the case status badges`,
    );
    assert.ok(
      html.includes(`<strong>${labels.checks}</strong>`),
      `${language} labels checks`,
    );
    assert.ok(
      html.includes('class="eval-check passed"') &&
        html.includes('class="eval-check failed"') &&
        html.includes(
          `<span class="eval-badge failed">${labels.failed}</span>`,
        ) &&
        html.includes("answer contains &#39;GOODBYE&#39;"),
      `${language} shows passed and failed check details`,
    );
    assert.ok(
      html.includes(
        `<div class="eval-judge"><strong>${labels.judge}</strong><span>${labels.score} · Reply is &quot;HELLO&quot; &amp; &lt;ok&gt;</span></div>`,
      ),
      `${language} shows the judge score and reason`,
    );
    assert.ok(
      html.includes(`<strong>${labels.answer}</strong>`),
      `${language} labels the answer`,
    );
    assert.ok(
      html.includes("<pre>HELLO &lt;script&gt;alert(1)&lt;/script&gt;</pre>") &&
        !html.includes("<script>alert(1)</script>"),
      `${language} escapes the case answer`,
    );
  }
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

test("eval styles follow the active theme tokens", async () => {
  const css = await readFile(
    new URL("../../templates/index/styles/eval.css", import.meta.url),
    "utf8",
  );
  assert.ok(!/#[0-9a-f]{3,8}\b/i.test(css), "uses no fixed hex colours");
  assert.ok(!/rgba?\(/i.test(css), "uses no fixed rgb colours");
  assert.ok(!css.includes("--panel-soft"), "does not use the stale panel token");
  assert.ok(css.includes("background: var(--panel-hi)"));
  assert.ok(
    css.includes("background: var(--hover-bg, var(--panel-hi))"),
    "hover background falls back to a theme token",
  );
  assert.ok(
    css.includes("background: var(--active-bg, var(--panel-hi))"),
    "active background falls back to a theme token",
  );
  assert.ok(
    css.includes("background: var(--field-bg, var(--panel))"),
    "field background falls back to a theme token",
  );
  for (const token of ["var(--text)", "var(--muted)", "var(--line)"]) {
    assert.ok(css.includes(token), `uses ${token}`);
  }
});
