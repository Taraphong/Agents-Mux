// Context-window meter, briefing compactions and the context slash command.
export function installContext({
  $,
  t,
  showNotice,
  addCommandResult,
  renderMessages,
  updateHistory,
  getMessages,
  getConversationId,
  isTemporaryChat,
  getChatSessionToken,
  getLanguage,
  getConnectionProvider,
}) {
  let contextReport = { limit: 0, used: 0, remaining: 0, percent: 0, windows: 0 };
  let contextCompaction = null;
  let compactionCount = 0;
  let contextRequestGeneration = 0;
const CONTEXT_AUTO_COMPACT_PERCENT = 90;
const CONTEXT_KEEP_RECENT = 6;
// The briefing replaces older turns on the wire only; the page still shows the
// full transcript. Fixed English wording keeps the provider prompt stable when
// the interface language changes mid-conversation.
const CONTEXT_SUMMARY_PREFIX =
  "Briefing of the earlier conversation, compressed to save context. Continue from it and do not repeat it:";
const CONTEXT_SUMMARY_ACK =
  "Understood. I will continue from that briefing.";
function formatTokenCount(value) {
  const number = Number(value) || 0;
  if (number >= 1_000_000) return `${(number / 1_000_000).toFixed(1)}M`;
  if (number >= 100_000) return `${Math.round(number / 1000)}k`;
  if (number >= 1000) return `${(number / 1000).toFixed(1)}k`;
  return String(Math.round(number));
}
function activeContextMessages() {
  const boundary = Number(contextCompaction?.through);
  const through =
    Number.isInteger(boundary) && boundary > 0
      ? Math.min(boundary, getMessages().length)
      : 0;
  const turns = !contextCompaction?.summary || !through
    ? getMessages()
    : [
        {
          role: "user",
          content: `${CONTEXT_SUMMARY_PREFIX}\n\n${contextCompaction.summary}`,
        },
        { role: "assistant", content: CONTEXT_SUMMARY_ACK },
        ...getMessages().slice(through),
      ];
  // Transcript dividers are page furniture; a provider never sees them.
  return turns.filter((message) => message.role !== "divider");
}
function contextMeterProvider() {
  return getConnectionProvider() || $("provider")?.value || "openai";
}
function contextPercent() {
  const limit = Number(contextReport.limit) || 0;
  const used = Number(contextReport.used) || 0;
  return limit ? Math.min(100, (used / limit) * 100) : 0;
}
function contextWindows() {
  const limit = Number(contextReport.limit) || 0;
  const used = Number(contextReport.used) || 0;
  return limit ? used / limit : 0;
}
function renderContextMeter() {
  const meter = $("context-meter");
  if (!meter) return;
  const limit = Number(contextReport.limit) || 0;
  const used = Number(contextReport.used) || 0;
  const percent = contextPercent();
  const windows = contextWindows();
  const title = limit
    ? t("context.meterTitle", {
        used: formatTokenCount(used),
        limit: formatTokenCount(limit),
        percent: percent.toFixed(1),
        windows: windows.toFixed(2),
      })
    : t("context.empty");
  // A stopped-turn divider is page text, not the start of a conversation.
  const hasMessages = getMessages().some(
    (message) => message.role !== "divider",
  );
  meter.hidden = !limit || !hasMessages;
  meter.title = title;
  meter.setAttribute("aria-label", title);
  meter.classList.toggle(
    "warn",
    percent >= 75 && percent < CONTEXT_AUTO_COMPACT_PERCENT,
  );
  meter.classList.toggle("danger", percent >= CONTEXT_AUTO_COMPACT_PERCENT);
  $("context-meter-value").textContent = limit
    ? `${Math.round(percent)}%`
    : "0%";
  $("context-meter-windows").textContent = `${windows.toFixed(
    windows >= 10 ? 0 : 1,
  )}×`;
  $("context-meter-fill").style.width = `${
    limit ? Math.max(percent, used ? 2 : 0) : 0
  }%`;
}
function contextDetailsText() {
  const limit = Number(contextReport.limit) || 0;
  const used = Number(contextReport.used) || 0;
  const percent = contextPercent();
  const lines = [t("context.detailTitle")];
  if (!limit) {
    lines.push(t("context.empty"));
    return lines.join("\n");
  }
  lines.push(
    t("context.detailUsed", {
      used: formatTokenCount(used),
      limit: formatTokenCount(limit),
      percent: percent.toFixed(1),
    }),
  );
  lines.push(
    t("context.detailRemaining", {
      remaining: formatTokenCount(Math.max(limit - used, 0)),
    }),
  );
  lines.push(
    t("context.detailWindows", { windows: contextWindows().toFixed(2) }),
  );
  lines.push(
    t("context.detailThreshold", { percent: CONTEXT_AUTO_COMPACT_PERCENT }),
  );
  if (compactionCount) {
    lines.push(t("context.detailCompactions", { count: compactionCount }));
  }
  if (contextCompaction) {
    lines.push(
      t("context.detailSummarized", { count: contextCompaction.through }),
    );
  }
  return lines.join("\n");
}
function compactionCard(compaction) {
  const card = document.createElement("div");
  card.className = "context-compaction";
  const details = document.createElement("details");
  const summary = document.createElement("summary");
  summary.textContent = t("context.compactedCard", {
    count: compaction.through,
  });
  const hint = document.createElement("span");
  hint.className = "context-compaction-hint";
  hint.textContent = t("context.compactedCardHint");
  summary.appendChild(hint);
  const body = document.createElement("div");
  body.className = "context-compaction-text";
  body.textContent = compaction.summary;
  details.append(summary, body);
  card.appendChild(details);
  return card;
}
async function refreshContextReport() {
  const generation = ++contextRequestGeneration;
  const context = activeContextMessages();
  try {
    const response = await fetch("/api/context", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        messages: context.map((message) => ({
          role: message.role,
          content: message.content,
          attachment: message.attachment
            ? {
                name: message.attachment.name,
                mime_type: message.attachment.mime_type,
              }
            : undefined,
        })),
        provider: contextMeterProvider(),
        model: $("chat-model-select")?.value || "",
        lang: getLanguage(),
      }),
    });
    const data = await response.json();
    if (generation !== contextRequestGeneration) return;
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    contextReport = data;
  } catch (error) {
    // The meter is an indicator: a failed refresh keeps the last reading
    // instead of interrupting the conversation.
    console.warn(error);
  }
  renderContextMeter();
}
async function persistCompaction() {
  if (!getConversationId() || isTemporaryChat()) return;
  try {
    await updateHistory(getConversationId(), {
      compaction: contextCompaction,
      compaction_count: compactionCount,
    });
  } catch (error) {
    console.warn(t("chat.saveWarning"), error);
    showNotice(t("chat.saveWarning"), true);
  }
}
async function compactContext({ automatic = false, turnId = null, signal = null } = {}) {
  if (!getMessages().length) {
    if (!automatic) addCommandResult(t("context.empty"), true);
    return false;
  }
  const start = Number(contextCompaction?.through) || 0;
  const targetConversationId = getConversationId();
  const targetCompactionCount = compactionCount;
  const requestSession = getChatSessionToken();
  const pending = getMessages().slice(start);
  if (pending.length <= CONTEXT_KEEP_RECENT) {
    if (!automatic) addCommandResult(t("context.nothingToCompact"), true);
    return false;
  }
  const beforeTokens = Number(contextReport.used) || 0;
  if (!automatic) addCommandResult(t("context.compacting"));
  try {
    const response = await fetch("/api/chat/compact", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        messages: pending.map((message) => ({
          role: message.role,
          content: message.content,
          attachment: message.attachment
            ? {
                name: message.attachment.name,
                mime_type: message.attachment.mime_type,
              }
            : undefined,
        })),
        previous_summary: contextCompaction?.summary || "",
        keep_recent: CONTEXT_KEEP_RECENT,
        model: $("chat-model-select")?.value || "",
        lang: getLanguage(),
        turn_id: turnId || undefined,
      }),
      signal: signal || undefined,
    });
    const data = await response.json();
    if (response.status === 409 && data.cancelled) {
      // The turn was stopped while this request was in flight: end the send the
      // way an aborted request does, so its catch draws the divider instead of
      // reporting that the compaction broke.
      const stopped = new Error("cancelled");
      stopped.name = "AbortError";
      throw stopped;
    }
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    if (!data.covered) {
      if (!automatic) addCommandResult(t("context.nothingToCompact"), true);
      return false;
    }
    const compaction = {
      summary: data.summary,
      through: start + data.covered,
      covered: data.covered,
      before: beforeTokens,
      at: new Date().toISOString(),
    };
    if (getConversationId() !== targetConversationId || getChatSessionToken() !== requestSession) {
      if (targetConversationId) {
        await updateHistory(targetConversationId, {
          compaction,
          compaction_count: targetCompactionCount + 1,
        });
      }
      return true;
    }
    contextCompaction = compaction;
    compactionCount += 1;
    await persistCompaction();
    await refreshContextReport();
    const summaryVars = {
      covered: data.covered,
      before: formatTokenCount(beforeTokens),
      after: formatTokenCount(contextReport.used),
    };
    renderMessages(true);
    if (automatic) {
      showNotice(t("context.compacted", summaryVars));
    } else {
      addCommandResult(t("context.compacted", summaryVars));
    }
    return true;
  } catch (error) {
    // Stop aborted the request: the send's own catch draws the divider, and a
    // failure notice here would say the compaction broke.
    if (error.name === "AbortError") throw error;
    if (automatic) {
      showNotice(t("context.compactFailed", { error: error.message }), true);
    } else {
      addCommandResult(
        t("context.compactFailed", { error: error.message }),
        true,
      );
    }
    return false;
  }
}
async function maybeAutoCompactContext({ turnId = null, signal = null } = {}) {
  if (contextPercent() < CONTEXT_AUTO_COMPACT_PERCENT) return false;
  showNotice(t("context.autoCompacting"));
  return compactContext({ automatic: true, turnId, signal });
}
  return {
    get compaction() {
      return contextCompaction;
    },
    set compaction(value) {
      contextCompaction = value;
    },
    get compactionCount() {
      return compactionCount;
    },
    set compactionCount(value) {
      compactionCount = value;
    },
    reset() {
      contextCompaction = null;
      compactionCount = 0;
    },
    invalidateReport() {
      contextRequestGeneration += 1;
    },
    activeMessages: activeContextMessages,
    renderMeter: renderContextMeter,
    detailsText: contextDetailsText,
    compactionCard,
    refresh: refreshContextReport,
    compact: compactContext,
    maybeAutoCompact: maybeAutoCompactContext,
  };
}
