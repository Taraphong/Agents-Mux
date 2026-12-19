import { getCurrentLanguage } from "./i18n.js?v=1";

// Usage dashboard: range picker, totals, chart and provider/model/tool tables.
export function installUsage({ $, t, showNotice, toolLabel, formatAgentStepSeconds }) {
const USAGE_RANGE_STORAGE_KEY = "ai-web-usage-days";
const USAGE_RANGES = [1, 7, 14, 30];
let usageDays = (() => {
  const saved = Number(localStorage.getItem(USAGE_RANGE_STORAGE_KEY));
  return USAGE_RANGES.includes(saved) ? saved : 7;
})();
let usageReport = null;
let usageLoaded = false;
let usageRequestId = 0;

function formatUsageTokenCount(value) {
  const count = Number(value) || 0;
  return count.toLocaleString(getCurrentLanguage() === "th" ? "th-TH" : "en-US");
}

function setUsageRangeButtons() {
  document.querySelectorAll("[data-usage-days]").forEach((button) => {
    const active = Number(button.dataset.usageDays) === usageDays;
    button.classList.toggle("active", active);
    button.setAttribute("aria-pressed", String(active));
  });
}

async function loadUsage() {
  const requestId = ++usageRequestId;
  try {
    const response = await fetch(`/api/usage?days=${usageDays}`);
    if (!response.ok) throw new Error(`${response.status}`);
    const data = await response.json();
    // A slower answer for an older range must not replace the range the user
    // picked afterwards.
    if (requestId !== usageRequestId) return;
    usageReport = data;
    usageLoaded = true;
    renderUsage();
  } catch (error) {
    if (requestId !== usageRequestId) return;
    usageLoaded = false;
    usageReport = null;
    renderUsage();
    showNotice(t("usage.loadFailed", { error: error.message }), true);
  }
}

function usageShortDate(date) {
  const parsed = new Date(`${date}T00:00:00`);
  if (Number.isNaN(parsed.getTime())) return date.slice(5);
  return parsed.toLocaleDateString(
    getCurrentLanguage() === "th" ? "th-TH" : "en-US",
    { month: "numeric", day: "numeric" },
  );
}

// The chart legend doubles as the tooltip key: one colour, one label.
const USAGE_LEGEND = [
  ["usage.input", "usage-swatch-input"],
  ["usage.output", "usage-swatch-output"],
  ["usage.reasoning", "usage-swatch-reasoning"],
];

function renderUsageLegend(includeOther = false) {
  const legend = $("usage-legend");
  if (!legend) return;
  legend.innerHTML = "";
  // The grey slice only exists when a provider counted tokens the three named
  // kinds do not explain, so the legend follows the data.
  const items = includeOther
    ? [...USAGE_LEGEND, ["usage.other", "usage-swatch-total"]]
    : USAGE_LEGEND;
  items.forEach(([key, swatch]) => {
    const item = document.createElement("span");
    item.className = "usage-legend-item";
    const dot = document.createElement("i");
    dot.className = `usage-swatch ${swatch}`;
    const label = document.createElement("span");
    label.textContent = t(key);
    item.append(dot, label);
    legend.appendChild(item);
  });
}

function usageSegmentValues(day) {
  const input = Math.max(0, Number(day.input_tokens) || 0);
  const output = Math.max(0, Number(day.output_tokens) || 0);
  const reasoning = Math.max(0, Number(day.reasoning_tokens) || 0);
  const total = Math.max(0, Number(day.total_tokens) || 0);
  // Some providers already count reasoning inside their output tokens, so the
  // violet part is carved out of the green one instead of being added again.
  const insideOutput = Math.min(
    Math.max(0, Number(day.reasoning_in_output_tokens) || 0),
    output,
  );
  const counted = input + output + reasoning - insideOutput;
  // The bar is as tall as the token count the provider reported: scale the
  // parts down when they add up to more, and leave the remainder grey when the
  // provider counted tokens the three fields do not explain.
  const scale = total > 0 && counted > total ? total / counted : 1;
  return {
    input: input * scale,
    output: (output - insideOutput) * scale,
    reasoning: reasoning * scale,
    other: total > counted ? total - counted : 0,
    base: total || counted,
  };
}

// One shared tooltip: the bars are a few pixels wide, and the chart scrolls, so
// a fixed layer above the page is the only place a bubble is not clipped.
let usageTooltipEl = null;

function usageTooltip() {
  if (usageTooltipEl && usageTooltipEl.isConnected) return usageTooltipEl;
  usageTooltipEl = document.createElement("div");
  usageTooltipEl.className = "usage-tooltip";
  usageTooltipEl.setAttribute("role", "tooltip");
  document.body.appendChild(usageTooltipEl);
  // A scroll would leave the bubble pointing at the wrong bar.
  document.addEventListener("scroll", hideUsageTooltip, true);
  return usageTooltipEl;
}

function hideUsageTooltip() {
  if (usageTooltipEl) usageTooltipEl.classList.remove("show");
}

function usageTooltipRow(name, value, swatch) {
  const row = document.createElement("div");
  row.className = "usage-tooltip-row";
  const label = document.createElement("span");
  if (swatch) {
    const dot = document.createElement("i");
    dot.className = `usage-swatch ${swatch}`;
    label.appendChild(dot);
  }
  label.appendChild(document.createTextNode(name));
  const amount = document.createElement("b");
  amount.textContent = formatUsageTokenCount(value);
  row.append(label, amount);
  return row;
}

function showUsageTooltip(day, anchor) {
  const tip = usageTooltip();
  tip.textContent = "";
  const title = document.createElement("strong");
  title.className = "usage-tooltip-title";
  title.textContent = t("usage.dayLabel", {
    date: day.label,
    tokens: formatUsageTokenCount(day.total_tokens),
  });
  tip.appendChild(title);
  tip.appendChild(
    usageTooltipRow(t("usage.input"), day.input_tokens, "usage-swatch-input"),
  );
  tip.appendChild(
    usageTooltipRow(
      t("usage.output"),
      day.output_tokens,
      "usage-swatch-output",
    ),
  );
  tip.appendChild(
    usageTooltipRow(
      t("usage.reasoning"),
      day.reasoning_tokens,
      "usage-swatch-reasoning",
    ),
  );
  tip.appendChild(usageTooltipRow(t("usage.requests"), day.requests));
  tip.classList.add("show");
  const rect = anchor.getBoundingClientRect();
  const width = tip.offsetWidth;
  const height = tip.offsetHeight;
  const left = Math.max(
    8,
    Math.min(rect.left + rect.width / 2 - width / 2, window.innerWidth - width - 8),
  );
  const above = rect.top - height - 10;
  const top = above < 8 ? rect.bottom + 10 : above;
  tip.style.left = `${Math.round(left)}px`;
  tip.style.top = `${Math.round(top)}px`;
}

function usageHourLabel(hour) {
  const start = String(hour).padStart(2, "0");
  const end = String(hour + 1).padStart(2, "0");
  return `${start}:00–${end}:00`;
}

// A one-day window is read hour by hour: one bar per day would collapse the
// whole window into a single column.
function usageChartBuckets(report) {
  const hours =
    report && Number(report.days) === 1 && Array.isArray(report.by_hour)
      ? report.by_hour
      : null;
  if (hours && hours.length) {
    return {
      hourly: true,
      rows: hours.map((row) => ({
        ...row,
        label: usageHourLabel(row.hour),
        tick: String(row.hour).padStart(2, "0"),
      })),
    };
  }
  const days = report && Array.isArray(report.by_day) ? report.by_day : [];
  return {
    hourly: false,
    rows: days.map((row) => ({
      ...row,
      label: usageShortDate(row.date),
      tick: usageShortDate(row.date),
    })),
  };
}

function renderUsageChart(report) {
  const chart = $("usage-chart");
  if (!chart) return;
  chart.innerHTML = "";
  hideUsageTooltip();
  renderUsageLegend();
  const { hourly, rows } = usageChartBuckets(report);
  if (!rows.length) return;
  chart.onscroll = hideUsageTooltip;
  const series = rows.map(usageSegmentValues);
  if (series.some((values) => values.other > 0)) renderUsageLegend(true);
  const max = Math.max(
    1,
    ...rows.map(
      (row, index) => series[index].base || Number(row.total_tokens) || 0,
    ),
  );
  // Hourly bars label every third hour so 24 columns stay readable.
  const showEvery = hourly ? 3 : rows.length <= 14 ? 1 : 5;
  rows.forEach((row, index) => {
    const values = series[index];
    const total = Number(row.total_tokens) || 0;
    const height = values.base || total;
    const column = document.createElement("div");
    column.className = "usage-bar";
    column.tabIndex = 0;
    column.setAttribute(
      "aria-label",
      t("usage.dayLabel", {
        date: row.label,
        tokens: formatUsageTokenCount(total),
      }),
    );
    const stack = document.createElement("div");
    stack.className = "usage-bar-stack";
    stack.style.height = height ? `${Math.max(3, (height / max) * 100)}%` : "0";
    const segments = values.base
      ? [
          ["usage-swatch-input", values.input],
          ["usage-swatch-output", values.output],
          ["usage-swatch-reasoning", values.reasoning],
          ["usage-swatch-total", values.other],
        ]
      : [["usage-swatch-total", 1]];
    for (const [swatch, value] of segments) {
      if (value <= 0) continue;
      const segment = document.createElement("i");
      segment.className = `usage-seg ${swatch}`;
      segment.style.flexGrow = String(value);
      stack.appendChild(segment);
    }
    const label = document.createElement("span");
    label.className = "usage-bar-date";
    label.textContent = row.tick;
    const showLabel = hourly
      ? index % showEvery === 0
      : showEvery === 1 ||
        index === 0 ||
        index === rows.length - 1 ||
        index % showEvery === 0;
    label.hidden = !showLabel;
    column.appendChild(stack);
    column.appendChild(label);
    column.addEventListener("pointerenter", () =>
      showUsageTooltip(row, column),
    );
    column.addEventListener("focus", () => showUsageTooltip(row, column));
    column.addEventListener("pointerleave", hideUsageTooltip);
    column.addEventListener("blur", hideUsageTooltip);
    chart.appendChild(column);
  });
}

function usageDetail(label, value) {
  const item = document.createElement("span");
  const name = document.createElement("b");
  name.textContent = label;
  item.appendChild(name);
  item.appendChild(document.createTextNode(` ${value}`));
  return item;
}

function renderUsageProviders(report) {
  const grid = $("usage-providers");
  if (!grid) return;
  grid.innerHTML = "";
  const rows =
    report && Array.isArray(report.by_provider) ? report.by_provider : [];
  rows.forEach((row) => {
    const card = document.createElement("div");
    card.className = "usage-provider-card";
    const head = document.createElement("div");
    head.className = "usage-provider-head";
    const name = document.createElement("span");
    name.className = "usage-provider-name";
    name.textContent = row.provider_label || t("usage.unknownProvider");
    const total = document.createElement("strong");
    total.className = "usage-provider-total";
    total.textContent = formatUsageTokenCount(row.total_tokens);
    head.append(name, total);
    const detail = document.createElement("div");
    detail.className = "usage-provider-detail";
    detail.append(
      usageDetail(t("usage.input"), formatUsageTokenCount(row.input_tokens)),
      usageDetail(t("usage.output"), formatUsageTokenCount(row.output_tokens)),
      usageDetail(
        t("usage.reasoning"),
        formatUsageTokenCount(row.reasoning_tokens),
      ),
      usageDetail(t("usage.requests"), formatUsageTokenCount(row.requests)),
    );
    card.append(head, detail);
    grid.appendChild(card);
  });
}

function usageTableCell(text, label, className = "") {
  const cell = document.createElement("td");
  cell.textContent = text;
  cell.dataset.label = label;
  if (className) cell.className = className;
  return cell;
}

function renderUsageModels(report) {
  const body = $("usage-models");
  if (!body) return;
  body.innerHTML = "";
  const rows =
    report && Array.isArray(report.by_model) ? report.by_model : [];
  rows.forEach((row) => {
    const tr = document.createElement("tr");
    tr.appendChild(
      usageTableCell(
        row.provider_label || t("usage.unknownProvider"),
        t("usage.provider"),
        "usage-provider-cell",
      ),
    );
    tr.appendChild(
      usageTableCell(
        row.model || t("usage.unknownModel"),
        t("usage.model"),
        "usage-model-cell",
      ),
    );
    tr.appendChild(
      usageTableCell(
        formatUsageTokenCount(row.input_tokens),
        t("usage.input"),
        "usage-number",
      ),
    );
    tr.appendChild(
      usageTableCell(
        formatUsageTokenCount(row.output_tokens),
        t("usage.output"),
        "usage-number",
      ),
    );
    tr.appendChild(
      usageTableCell(
        formatUsageTokenCount(row.reasoning_tokens),
        t("usage.reasoning"),
        "usage-number",
      ),
    );
    tr.appendChild(
      usageTableCell(
        formatUsageTokenCount(row.total_tokens),
        t("usage.totalColumn"),
        "usage-number usage-total-cell",
      ),
    );
    tr.appendChild(
      usageTableCell(
        formatUsageTokenCount(row.requests),
        t("usage.requests"),
        "usage-number",
      ),
    );
    body.appendChild(tr);
  });
}

// Tool activity comes from the log records the server already writes, so the
// dashboard shows which tools run, how often they fail and how slow they are.
function renderUsageTools(report) {
  const body = $("usage-tools");
  if (!body) return;
  body.innerHTML = "";
  const rows = report && Array.isArray(report.tools) ? report.tools : [];
  rows.forEach((row) => {
    const tr = document.createElement("tr");
    const name = document.createElement("td");
    name.textContent = toolLabel(row.tool, t);
    name.title = row.tool;
    const calls = document.createElement("td");
    calls.className = "usage-number";
    calls.textContent = formatUsageTokenCount(row.calls);
    const failures = document.createElement("td");
    failures.className = "usage-number";
    failures.textContent = formatUsageTokenCount(row.failures);
    const average = document.createElement("td");
    average.className = "usage-number";
    average.textContent = formatAgentStepSeconds(row.avg_ms);
    const slowest = document.createElement("td");
    slowest.className = "usage-number";
    slowest.textContent = formatAgentStepSeconds(row.max_ms);
    tr.append(name, calls, failures, average, slowest);
    body.appendChild(tr);
  });
  $("usage-tools-title").hidden = !rows.length;
  $("usage-tools-wrap").hidden = !rows.length;
}

function renderUsage() {
  const totals = (usageReport && usageReport.totals) || {};
  $("usage-total").textContent = usageReport
    ? formatUsageTokenCount(totals.total_tokens)
    : "–";
  $("usage-input").textContent = usageReport
    ? formatUsageTokenCount(totals.input_tokens)
    : "–";
  $("usage-output").textContent = usageReport
    ? formatUsageTokenCount(totals.output_tokens)
    : "–";
  $("usage-reasoning").textContent = usageReport
    ? formatUsageTokenCount(totals.reasoning_tokens)
    : "–";
  $("usage-requests").textContent = usageReport
    ? t("usage.requestSummary", {
        count: formatUsageTokenCount(totals.requests),
      })
    : "";
  renderUsageChart(usageReport);
  renderUsageProviders(usageReport);
  renderUsageModels(usageReport);
  renderUsageTools(usageReport);
  const hasRows = Boolean(
    usageReport &&
      Array.isArray(usageReport.by_model) &&
      usageReport.by_model.length,
  );
  $("usage-models-title").hidden = !hasRows;
  $("usage-models-wrap").hidden = !hasRows;
  $("usage-providers").hidden = !hasRows;
  $("usage-empty").hidden = hasRows;
}

document.querySelectorAll("[data-usage-days]").forEach((button) => {
  button.addEventListener("click", () => {
    const days = Number(button.dataset.usageDays);
    if (!USAGE_RANGES.includes(days) || days === usageDays) return;
    usageDays = days;
    localStorage.setItem(USAGE_RANGE_STORAGE_KEY, String(days));
    setUsageRangeButtons();
    loadUsage();
  });
});
setUsageRangeButtons();
  return {
    load: loadUsage,
    render() {
      if (usageLoaded) renderUsage();
    },
  };
}
