// Evaluation page: list local suites, run one suite and inspect recent saved
// runs. All data comes from the existing /api/evals/* endpoints.

/**
 * @param {unknown} status
 * @param {(key: string, vars?: Record<string, unknown>) => string} t
 */
export function evalStatusLabel(status, t) {
  const value = String(status || "").toLowerCase();
  if (value === "passed") return t("eval.statusPassed");
  if (value === "failed") return t("eval.statusFailed");
  if (value === "error") return t("eval.statusError");
  return String(status || "");
}

/** @param {unknown} status */
export function evalStatusClass(status) {
  const value = String(status || "").toLowerCase();
  return value === "passed" || value === "failed" || value === "error"
    ? value
    : "unknown";
}

/**
 * @param {Record<string, any> | null | undefined} run
 * @param {(key: string, vars?: Record<string, unknown>) => string} t
 */
export function evalRunCounts(run, t) {
  const record = run && typeof run === "object" ? run : {};
  return t("eval.summaryCounts", {
    passed: Number(record.passed) || 0,
    failed: Number(record.failed) || 0,
    error: Number(record.errored) || 0,
  });
}

/**
 * @param {Record<string, any> | null | undefined} comparison
 * @param {(key: string, vars?: Record<string, unknown>) => string} t
 */
export function evalComparisonSummary(comparison, t) {
  if (!comparison || typeof comparison !== "object") return "";
  const previous = String(comparison.previous_run_id || "").trim();
  if (!previous) return "";
  /** @param {unknown} value */
  const count = (value) => (Array.isArray(value) ? value.length : 0);
  const summary = t("eval.comparisonSummary", {
    regressions: count(comparison.regressions),
    improvements: count(comparison.improvements),
    newCases: count(comparison.new_cases),
    missingCases: count(comparison.missing_cases),
  });
  return `${t("eval.comparisonPrevious", { run: previous })} · ${summary}`;
}

/**
 * Render one saved run: summary stats, comparison with the previous run and
 * one details block per case with its checks, judge verdict and answer.
 *
 * @param {Record<string, any>} run
 * @param {(key: string, vars?: Record<string, unknown>) => string} t
 * @param {(value: unknown) => string} escapeHtml
 */
export function evalRunDetailHtml(run, t, escapeHtml) {
  const results = Array.isArray(run.results) ? run.results : [];
  const provider = String(run.provider || "");
  const model = String(run.model || "");
  const meta = [String(run.run_id || ""), String(run.created_at || "")];
  if (provider || model) {
    meta.push(
      t("eval.providerModel", {
        provider: provider || "-",
        model: model || "-",
      }),
    );
  }
  const stats = [
    { label: t("eval.statPassed"), value: String(Number(run.passed) || 0) },
    { label: t("eval.statFailed"), value: String(Number(run.failed) || 0) },
    { label: t("eval.statErrors"), value: String(Number(run.errored) || 0) },
    {
      label: t("eval.statDuration"),
      value: t("eval.durationValue", { ms: Number(run.duration_ms) || 0 }),
    },
  ];
  const comparison = evalComparisonSummary(run.comparison, t);
  const casesHtml = results
    .map((/** @type {any} */ item) => {
      const status = String((item && item.status) || "");
      const open = status !== "passed" ? " open" : "";
      const checks = Array.isArray(item && item.checks) ? item.checks : [];
      const checksHtml = checks.length
        ? `<div class="eval-checks"><strong>${escapeHtml(t("eval.caseChecks"))}</strong>${checks
            .map((/** @type {any} */ check) => {
              const passed = Boolean(check && check.passed);
              const type = String((check && check.type) || "");
              const detail = String((check && check.detail) || "");
              return `<div class="eval-check ${passed ? "passed" : "failed"}">
                  <span class="eval-badge ${passed ? "passed" : "failed"}">${escapeHtml(
                    passed ? t("eval.checkPassed") : t("eval.checkFailed"),
                  )}</span>
                  <code>${escapeHtml(type)}</code>
                  <span>${escapeHtml(detail)}</span>
                </div>`;
            })
            .join("")}</div>`
        : "";
      const judge =
        item && item.judge && typeof item.judge === "object"
          ? item.judge
          : null;
      let judgeHtml = "";
      if (judge) {
        const parts = [];
        if (typeof judge.score === "number") {
          parts.push(t("eval.judgeScore", { score: judge.score }));
        }
        if (judge.reason) parts.push(String(judge.reason));
        if (judge.error) {
          parts.push(t("eval.judgeError", { error: String(judge.error) }));
        }
        if (judge.detail && !judge.reason) parts.push(String(judge.detail));
        judgeHtml = `<div class="eval-judge"><strong>${escapeHtml(t("eval.caseJudge"))}</strong><span>${escapeHtml(parts.join(" · "))}</span></div>`;
      }
      const answer = String((item && item.answer) || "");
      const error = String((item && item.error) || "");
      return `<details class="eval-case"${open}>
          <summary>
            <span class="eval-case-id">${escapeHtml(String((item && item.id) || ""))}</span>
            <span class="eval-badge ${evalStatusClass(status)}">${escapeHtml(evalStatusLabel(status, t))}</span>
            <small>${escapeHtml(t("eval.caseLatency", { ms: Number(item && item.latency_ms) || 0 }))}</small>
          </summary>
          <div class="eval-case-body">
            ${error ? `<p class="eval-case-error"><strong>${escapeHtml(t("eval.caseError"))}</strong> ${escapeHtml(error)}</p>` : ""}
            ${checksHtml}
            ${judgeHtml}
            <div class="eval-answer">
              <strong>${escapeHtml(t("eval.caseAnswer"))}</strong>
              ${answer ? `<pre>${escapeHtml(answer)}</pre>` : `<p class="hint">${escapeHtml(t("eval.noAnswer"))}</p>`}
            </div>
          </div>
        </details>`;
    })
    .join("");
  return `
      <div class="eval-detail-head">
        <h3>${escapeHtml(String(run.suite_name || run.suite_id || t("eval.detailTitle")))}</h3>
        <span class="eval-badge ${evalStatusClass(run.status)}">${escapeHtml(evalStatusLabel(run.status, t))}</span>
      </div>
      <p class="hint eval-detail-meta">${escapeHtml(meta.filter(Boolean).join(" · "))}</p>
      <div class="eval-stats">${stats
        .map(
          (stat) =>
            `<span><strong>${escapeHtml(stat.label)}</strong> ${escapeHtml(stat.value)}</span>`,
        )
        .join("")}</div>
      ${comparison ? `<p class="hint eval-comparison"><strong>${escapeHtml(t("eval.comparisonTitle"))}</strong> ${escapeHtml(comparison)}</p>` : ""}
      <div class="eval-cases">${casesHtml || `<p class="hint">${escapeHtml(t("eval.noCases"))}</p>`}</div>
    `;
}

/**
 * @param {{ $: (id: string) => HTMLElement | null, t: (key: string, vars?: Record<string, unknown>) => string, escapeHtml: (value: unknown) => string, showNotice: (text: string, error?: boolean) => void }} dependencies
 */
export function installEval({ $, t, escapeHtml, showNotice }) {
  const state = {
    suites: /** @type {any[]} */ ([]),
    suitesLoaded: false,
    suitesError: "",
    runs: /** @type {any[]} */ ([]),
    runsLoaded: false,
    runsError: "",
    selectedRunId: "",
    currentRun: /** @type {any} */ (null),
    detailError: "",
    detailLoading: false,
    runningSuite: "",
    statusText: "",
    loading: false,
  };

  /**
   * @param {string} url
   * @param {RequestInit} [options]
   * @returns {Promise<any>}
   */
  async function fetchJson(url, options) {
    const response = await fetch(url, options);
    let data = null;
    try {
      data = await response.json();
    } catch (_error) {
      data = null;
    }
    if (!response.ok) {
      const message =
        data &&
        typeof data === "object" &&
        typeof data.error === "string" &&
        data.error
          ? data.error
          : String(response.status);
      throw new Error(message);
    }
    if (data === null || typeof data !== "object") {
      throw new Error(t("eval.loadFailed"));
    }
    return data;
  }

  function renderStatus() {
    const node = $("eval-run-status");
    if (!node) return;
    node.textContent = state.statusText;
  }

  function renderSuites() {
    const list = $("eval-suites");
    if (!list) return;
    if (!state.suitesLoaded) {
      list.innerHTML = `<p class="hint">${escapeHtml(t("eval.loading"))}</p>`;
      return;
    }
    if (state.suitesError) {
      list.innerHTML = `<p class="hint eval-error" role="alert">${escapeHtml(state.suitesError)}</p>`;
      return;
    }
    if (!state.suites.length) {
      list.innerHTML = `<p class="hint">${escapeHtml(t("eval.noSuites"))}</p>`;
      return;
    }
    list.innerHTML = state.suites
      .map((suite) => {
        const id = String((suite && suite.id) || "");
        const name = String((suite && suite.name) || id);
        const description = String((suite && suite.description) || "");
        const hasError = Boolean(suite && suite.error);
        const cases = Number(suite && suite.cases) || 0;
        const running = state.runningSuite === id;
        const button = hasError
          ? ""
          : `<button type="button" data-eval-action="run" data-suite="${escapeHtml(id)}" aria-label="${escapeHtml(
              t("eval.runSuiteAria", { suite: name }),
            )}"${state.runningSuite ? " disabled" : ""}>${escapeHtml(
              running ? t("eval.runningShort") : t("eval.runSuite"),
            )}</button>`;
        return `<div class="eval-suite" data-suite-id="${escapeHtml(id)}">
          <div class="eval-suite-copy">
            <strong>${escapeHtml(name)}</strong>
            <div class="eval-suite-meta">
              <span class="eval-chip">${escapeHtml(t("eval.suiteCases", { count: cases }))}</span>
              ${suite && suite.judge_enabled ? `<span class="eval-chip">${escapeHtml(t("eval.judgeEnabled"))}</span>` : ""}
              ${id && id !== name ? `<span class="eval-suite-id">${escapeHtml(id)}</span>` : ""}
            </div>
            ${description ? `<p class="hint">${escapeHtml(description)}</p>` : ""}
            ${hasError ? `<p class="hint eval-error">${escapeHtml(t("eval.suiteInvalid"))}</p>` : ""}
          </div>
          ${button}
        </div>`;
      })
      .join("");
  }

  function renderRuns() {
    const list = $("eval-runs");
    if (!list) return;
    if (!state.runsLoaded) {
      list.innerHTML = `<p class="hint">${escapeHtml(t("eval.loading"))}</p>`;
      return;
    }
    if (state.runsError) {
      list.innerHTML = `<p class="hint eval-error" role="alert">${escapeHtml(state.runsError)}</p>`;
      return;
    }
    if (!state.runs.length) {
      list.innerHTML = `<p class="hint">${escapeHtml(t("eval.noRuns"))}</p>`;
      return;
    }
    list.innerHTML = state.runs
      .map((run) => {
        const runId = String((run && run.run_id) || "");
        const suite = String(
          (run && (run.suite_name || run.suite_id)) || runId,
        );
        const selected = runId === state.selectedRunId;
        const provider = String((run && run.provider) || "");
        const model = String((run && run.model) || "");
        const meta = [String((run && run.created_at) || "")];
        if (provider || model) {
          meta.push(
            t("eval.providerModel", {
              provider: provider || "-",
              model: model || "-",
            }),
          );
        }
        meta.push(evalRunCounts(run, t));
        return `<button type="button" class="eval-run-row${selected ? " selected" : ""}" data-eval-action="open-run" data-run-id="${escapeHtml(runId)}"${selected ? ' aria-current="true"' : ""}>
          <span class="eval-run-top">
            <strong>${escapeHtml(suite)}</strong>
            <span class="eval-badge ${evalStatusClass(run && run.status)}">${escapeHtml(evalStatusLabel(run && run.status, t))}</span>
          </span>
          <small>${escapeHtml(meta.filter(Boolean).join(" · "))}</small>
          <small class="eval-run-id">${escapeHtml(runId)}</small>
        </button>`;
      })
      .join("");
  }

  function renderRunDetail() {
    const container = $("eval-run-detail");
    if (!container) return;
    if (state.detailLoading) {
      container.innerHTML = `<p class="hint">${escapeHtml(t("eval.loading"))}</p>`;
      return;
    }
    if (state.detailError) {
      container.innerHTML = `<p class="hint eval-error" role="alert">${escapeHtml(state.detailError)}</p>`;
      return;
    }
    const run = state.currentRun;
    if (!run) {
      container.innerHTML = `<p class="hint">${escapeHtml(t("eval.noSelection"))}</p>`;
      return;
    }
    container.innerHTML = evalRunDetailHtml(run, t, escapeHtml);
  }

  async function loadSuites() {
    try {
      const data = await fetchJson("/api/evals/suites");
      state.suites = Array.isArray(data.items) ? data.items : [];
      state.suitesError = "";
    } catch (error) {
      state.suites = [];
      state.suitesError =
        error instanceof Error && error.message
          ? error.message
          : t("eval.loadFailed");
    }
    state.suitesLoaded = true;
    renderSuites();
  }

  async function loadRuns() {
    try {
      const data = await fetchJson("/api/evals/runs");
      state.runs = Array.isArray(data.items) ? data.items : [];
      state.runsError = "";
      const hasSelected = state.runs.some(
        (run) => String((run && run.run_id) || "") === state.selectedRunId,
      );
      if (!hasSelected) {
        state.selectedRunId = state.runs.length
          ? String((state.runs[0] && state.runs[0].run_id) || "")
          : "";
      }
    } catch (error) {
      state.runs = [];
      state.runsError =
        error instanceof Error && error.message
          ? error.message
          : t("eval.loadFailed");
      state.selectedRunId = "";
    }
    state.runsLoaded = true;
    renderRuns();
  }

  /** @param {string} runId */
  async function loadRun(runId) {
    if (!runId) {
      state.currentRun = null;
      state.detailError = "";
      state.detailLoading = false;
      renderRunDetail();
      return;
    }
    state.selectedRunId = runId;
    state.detailLoading = true;
    state.detailError = "";
    renderRuns();
    renderRunDetail();
    try {
      const data = await fetchJson(
        `/api/evals/runs/${encodeURIComponent(runId)}`,
      );
      if (state.selectedRunId !== runId) return;
      state.currentRun = data;
      state.detailError = "";
    } catch (error) {
      if (state.selectedRunId !== runId) return;
      state.currentRun = null;
      state.detailError =
        error instanceof Error && error.message
          ? error.message
          : t("eval.loadFailed");
    } finally {
      if (state.selectedRunId === runId) {
        state.detailLoading = false;
        renderRunDetail();
      }
    }
  }

  async function load() {
    if (state.loading) return;
    state.loading = true;
    const refreshButton = $("eval-refresh");
    if (refreshButton instanceof HTMLButtonElement) {
      refreshButton.disabled = true;
    }
    try {
      await Promise.all([loadSuites(), loadRuns()]);
      if (state.selectedRunId) {
        await loadRun(state.selectedRunId);
      } else {
        state.currentRun = null;
        state.detailError = "";
        state.detailLoading = false;
        renderRunDetail();
      }
    } finally {
      state.loading = false;
      if (refreshButton instanceof HTMLButtonElement) {
        refreshButton.disabled = false;
      }
    }
  }

  /** @param {string} suiteId */
  async function runSuite(suiteId) {
    if (state.runningSuite) return;
    state.runningSuite = suiteId;
    state.statusText = t("eval.runningSuite", { suite: suiteId });
    renderSuites();
    renderStatus();
    try {
      const data = await fetchJson("/api/evals/run", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ suite: suiteId }),
      });
      state.currentRun = data;
      state.selectedRunId = String(data.run_id || "");
      state.detailError = "";
      state.detailLoading = false;
      renderRunDetail();
      state.statusText = t("eval.runFinished", { suite: suiteId });
      renderStatus();
      showNotice(t("eval.runFinished", { suite: suiteId }));
      await loadRuns();
      renderRuns();
    } catch (error) {
      state.statusText = "";
      renderStatus();
      showNotice(
        error instanceof Error && error.message
          ? error.message
          : t("eval.runFailed"),
        true,
      );
    } finally {
      state.runningSuite = "";
      renderSuites();
    }
  }

  const suitesList = $("eval-suites");
  if (suitesList) {
    suitesList.addEventListener("click", (event) => {
      const target = event.target;
      if (!(target instanceof Element)) return;
      const button = target.closest("[data-eval-action='run']");
      if (!(button instanceof HTMLButtonElement) || button.disabled) return;
      const suiteId = button.dataset.suite || "";
      if (suiteId) void runSuite(suiteId);
    });
  }

  const runsList = $("eval-runs");
  if (runsList) {
    runsList.addEventListener("click", (event) => {
      const target = event.target;
      if (!(target instanceof Element)) return;
      const button = target.closest("[data-eval-action='open-run']");
      if (!(button instanceof HTMLButtonElement)) return;
      const runId = button.dataset.runId || "";
      if (!runId) return;
      void loadRun(runId);
    });
  }

  const refreshButton = $("eval-refresh");
  if (refreshButton) {
    refreshButton.addEventListener("click", () => {
      void load();
    });
  }

  return { load };
}
