/**
 * Tool rows of an agent answer.
 *
 * The live status card and the saved transcript draw the same row, so the
 * builders live here and the page only wires events. The pure helpers stay free
 * of the DOM so `node --test` can cover them.
 */

// A turn that calls dozens of tools must not grow the saved record without a
// bound, and one huge output must not either.
export const MAX_STEPS = 50;
export const MAX_STEP_OUTPUT = 1200;

/** Tool times read like the turn footer ("1.42s"). */
export function formatAgentStepSeconds(milliseconds) {
  const seconds = Math.max(0, Number(milliseconds) || 0) / 1000;
  return `${seconds.toFixed(2)}s`;
}

/**
 * A call is keyed by its round and index, not by its id: a provider that sends
 * no ids makes every round start again at call_1, and the same id would then
 * pair a new call with an older row.
 */
export function agentStepKey(event) {
  return `${event?.round ?? 0}:${event?.index ?? 0}`;
}

/** The readable name of a tool, falling back to its id. */
export function toolLabel(name, t) {
  const key = `tool.name.${name}`;
  const label = t(key);
  if (label !== key) return label;
  return String(name || t("agent.toolUnknown"));
}

/** One short text from a tool result, for the expandable output. */
export function stepOutputText(result) {
  if (!result || typeof result !== "object") return "";
  const parts = [];
  for (const key of ["stdout", "stderr", "content", "error", "message"]) {
    const value = result[key];
    if (typeof value === "string" && value.trim()) parts.push(value.trim());
  }
  const text = parts.join("\n");
  return text.length > MAX_STEP_OUTPUT
    ? `${text.slice(0, MAX_STEP_OUTPUT)}…`
    : text;
}

/** Keep only the fields a saved row needs, and cap the list. */
export function stepsFromPayload(raw) {
  if (!Array.isArray(raw)) return null;
  const steps = [];
  for (const item of raw) {
    if (!item || typeof item !== "object") continue;
    const duration = Number(item.duration_ms);
    if (!Number.isFinite(duration) || duration < 0) continue;
    steps.push({
      tool: String(item.tool || ""),
      detail: String(item.detail || "").slice(0, 200),
      duration_ms: Math.round(duration),
      ok: item.ok !== false,
      ...(item.error ? { error: String(item.error).slice(0, 300) } : {}),
      ...(item.output
        ? { output: String(item.output).slice(0, MAX_STEP_OUTPUT) }
        : {}),
    });
    if (steps.length >= MAX_STEPS) break;
  }
  return steps.length ? steps : null;
}

/** The rows a finished turn keeps, read from the live card. */
export function stepsFromProgress(progress) {
  if (!progress?.steps?.size) return null;
  const steps = [];
  progress.steps.forEach((step) => {
    if (step.record.duration_ms == null) return;
    steps.push({ ...step.record });
  });
  return stepsFromPayload(steps);
}

/** One row for the live card or a saved answer. */
export function agentStepRow({
  tool,
  detail,
  durationMs,
  failed = false,
  error = "",
}) {
  // A span, not a div: a saved row sits inside <summary>, which takes phrasing
  // content only. The class still lays it out as a flex line.
  const line = document.createElement("span");
  line.className = `agent-progress-line${failed ? " failed" : ""}`;
  const toolEl = document.createElement("span");
  toolEl.className = "agent-progress-tool";
  toolEl.textContent = tool;
  const detailEl = document.createElement("span");
  detailEl.className = "agent-progress-detail";
  detailEl.textContent = detail;
  // A tool with no argument to show keeps the row readable without an empty gap.
  if (!detail) detailEl.hidden = true;
  const time = document.createElement("span");
  time.className = "agent-progress-step-time";
  // The clock is visual only: the row is announced as the tool and its detail,
  // so a live region does not read a new number every tick.
  time.setAttribute("aria-hidden", "true");
  time.textContent = formatAgentStepSeconds(durationMs);
  // A long error would break the single line, so it lives in a tooltip.
  if (error) line.title = error;
  line.append(toolEl, detailEl, time);
  return { line, tool: toolEl, detail: detailEl, time };
}

/** The rows of a saved answer, each with its output when the tool returned text. */
export function renderMessageSteps(steps, t) {
  const list = document.createElement("div");
  list.className = "message-steps";
  steps.forEach((step) => {
    const row = agentStepRow({
      tool: toolLabel(step.tool, t),
      detail: String(step.detail || ""),
      durationMs: step.duration_ms,
      failed: step.ok === false,
      error: String(step.error || ""),
    });
    if (!step.output) {
      list.appendChild(row.line);
      return;
    }
    // A saved row keeps the tool output behind a click, so the answer stays
    // short and the evidence is still one tap away.
    const details = document.createElement("details");
    details.className = "message-step";
    const summary = document.createElement("summary");
    summary.appendChild(row.line);
    const output = document.createElement("pre");
    output.className = "message-step-output";
    output.textContent = step.output;
    details.append(summary, output);
    list.appendChild(details);
  });
  return list;
}

/** The answer's tool rows as plain text, for the copy button. */
export function stepsCopyText(steps, t) {
  if (!Array.isArray(steps) || !steps.length) return "";
  return steps
    .map((step) => {
      const name = toolLabel(step.tool, t);
      const detail = String(step.detail || "").trim();
      const time = formatAgentStepSeconds(step.duration_ms);
      return `- ${name}${detail ? `: ${detail}` : ""} (${time})`;
    })
    .join("\n");
}
