import { agentStepKey, agentStepRow, formatAgentStepSeconds, stepOutputText, toolLabel } from "./agent-steps.js?v=1";

// Live agent progress card: elapsed clock, tool rows and cleanup when a turn ends.
export function installAgentProgress({ $, t, removeTypingIndicator }) {
// The card ticks a wall clock instead of counting its own frames: a reload
// resumes the same turn and shows the time it has already spent working.
function formatAgentElapsed(totalSeconds) {
  const seconds = Math.max(0, Math.floor(Number(totalSeconds) || 0));
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor((seconds % 3600) / 60);
  const rest = String(seconds % 60).padStart(2, "0");
  return hours > 0
    ? `${hours}:${String(minutes).padStart(2, "0")}:${rest}`
    : `${minutes}:${rest}`;
}

function stopAgentProgressClock(progress) {
  if (progress?.ticker) {
    clearInterval(progress.ticker);
    progress.ticker = null;
  }
  if (progress?.elapsed) {
    const started = Number(progress.started) || Date.now();
    progress.elapsed.textContent = formatAgentElapsed(
      (Date.now() - started) / 1000,
    );
  }
}

function createAgentProgressCard(startedAt = null) {
  // Tool results arrive while the turn runs; this card is the live record the
  // page keeps while the answer is still being built.
  removeTypingIndicator();
  const card = document.createElement("div");
  card.className = "message assistant agent-progress";
  card.setAttribute("role", "status");
  card.setAttribute("aria-live", "polite");
  const head = document.createElement("div");
  head.className = "agent-progress-head";
  const spinner = document.createElement("span");
  spinner.className = "agent-progress-spinner";
  spinner.setAttribute("aria-hidden", "true");
  const title = document.createElement("span");
  title.className = "agent-progress-title";
  title.textContent = t("agent.running");
  // The elapsed clock is visual only: aria-live would otherwise announce a new
  // number every second. The title already says the agent is working.
  const elapsed = document.createElement("span");
  elapsed.className = "agent-progress-elapsed";
  elapsed.setAttribute("aria-hidden", "true");
  // One row per tool call: the tool name, what it works on and its time, so the
  // user can follow the work instead of a bare spinner.
  const list = document.createElement("div");
  list.className = "agent-progress-list";
  head.append(spinner, title, elapsed);
  card.append(head, list);
  $("messages").appendChild(card);
  $("messages").scrollTop = $("messages").scrollHeight;

  // Wall-clock time, not performance.now(): the stored start survives a reload.
  const started = Number(startedAt) || Date.now();
  card.dataset.startedAt = String(started);
  const progress = {
    card,
    title,
    elapsed,
    list,
    steps: new Map(),
    started,
    ticker: null,
  };
  const update = () => {
    elapsed.textContent = formatAgentElapsed((Date.now() - started) / 1000);
    progress.steps.forEach((step) => {
      if (step.running) {
        step.row.time.textContent = formatAgentStepSeconds(
          Date.now() - step.started,
        );
      }
    });
  };
  update();
  progress.ticker = setInterval(update, 1000);
  return progress;
}

function appendAgentToolStart(progress, event) {
  if (!progress || !event) return null;
  const key = agentStepKey(event);
  const existing = progress.steps.get(key);
  if (existing) return existing;
  // The record keeps the raw tool id: the label is translated when it is drawn.
  const toolName = String(event.tool || "");
  const detailText = String(event.detail || "").trim();
  const row = agentStepRow({
    tool: toolLabel(toolName, t),
    detail: detailText,
    durationMs: 0,
  });
  progress.list.appendChild(row.line);
  // The record holds the plain values: it is what the answer keeps once the
  // card is gone.
  const step = {
    row,
    started: Date.now(),
    running: true,
    record: { tool: toolName, detail: detailText, duration_ms: null, ok: true },
  };
  progress.steps.set(key, step);
  $("messages").scrollTop = $("messages").scrollHeight;
  return step;
}

// The model's own time is a row too, so a slow turn shows whether the wait is
// the model or a tool. It is live only: the answer keeps the tool rows.
function appendAgentThinking(progress, event) {
  if (!progress || !event) return;
  const row = agentStepRow({
    tool: t("agent.thinking"),
    detail: "",
    durationMs: event.duration_ms,
  });
  progress.list.appendChild(row.line);
  $("messages").scrollTop = $("messages").scrollHeight;
}

function appendAgentToolResult(progress, event) {
  if (!progress || !event) return;
  // A resumed page can receive a result whose start it never stored, so the
  // result can create its own row.
  const step = appendAgentToolStart(progress, event);
  if (!step) return;
  step.running = false;
  step.record.duration_ms = Math.max(0, Math.round(Number(event.duration_ms) || 0));
  step.record.ok = Boolean(event.ok);
  step.record.output = stepOutputText(event.result);
  step.row.time.textContent = formatAgentStepSeconds(step.record.duration_ms);
  const detail = String(event.detail || "").trim();
  if (detail && !step.row.detail.textContent) {
    step.row.detail.textContent = detail;
    step.row.detail.hidden = false;
    step.record.detail = detail;
  }
  if (!event.ok) {
    step.row.line.classList.add("failed");
    const reason = String(event.result?.error || "").trim();
    if (reason) {
      step.row.line.title = reason;
      step.record.error = reason.slice(0, 300);
    }
  }
  $("messages").scrollTop = $("messages").scrollHeight;
}



// The progress card is a live status line, not part of the transcript: once the
// turn ends the answer carries the result, so the card fades out and is gone.
function finishAgentProgress(progress, status) {
  if (!progress || progress.done) return;
  progress.done = true;
  stopAgentProgressClock(progress);
  // A stopped turn leaves no card at all: the stop divider already says what
  // happened, and a card left behind read like the agent was still working.
  if (!(status >= 200 && status < 300)) {
    progress.card.remove();
    return;
  }
  progress.title.textContent = t("agent.finished");
  progress.card.classList.add("finished", "leaving");
  setTimeout(() => progress.card.remove(), 200);
}
// A failed request must not leave the working card behind either; the error
// message below it already explains what happened.
function discardAgentProgress(progress) {
  if (!progress || progress.done) return;
  progress.done = true;
  stopAgentProgressClock(progress);
  progress.card.remove();
}
  return {
    createCard: createAgentProgressCard,
    toolStart: appendAgentToolStart,
    thinking: appendAgentThinking,
    toolResult: appendAgentToolResult,
    finish: finishAgentProgress,
    discard: discardAgentProgress,
  };
}
