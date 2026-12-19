import { getCurrentLanguage } from "./i18n.js?v=1";
import { liveModelChoices } from "./settings.js?v=3";

// Gemini capabilities, tools modal and the Live audio session.
export function installGeminiLive({ $, t }) {
// Gemini feature state: the capability report drives the Settings card, and the
// live session state drives the Live API panel.
const geminiSettings = { liveModel: "", agent: "", decisionModel: "" };
let geminiCapabilityReport = null;
let geminiCapabilityRequest = 0;
const liveState = {
  ws: null,
  mic: null,
  micCtx: null,
  node: null,
  outCtx: null,
  playAt: 0,
  inputLine: null,
  outputLine: null,
  // The reserved attempt covers the token request and the permission prompt,
  // so Stop can cancel a session that does not own a socket yet.
  attempt: null,
  // Translated phase (starting/listening/idle) kept apart from the socket.
  phase: "idle",
  sources: [],
};
  function applyMeta(s) {
    geminiSettings.liveModel = s.gemini_live_model || "";
    geminiSettings.agent = s.gemini_agent || "";
    geminiSettings.decisionModel = s.gemini_decision_model || "";
    $("gemini-agent").value = geminiSettings.agent;
    $("gemini-agent-id").value =
      geminiSettings.agent || "antigravity-preview-09-2026";
    $("gemini-decision-model").value = geminiSettings.decisionModel;
    renderGeminiLiveModels([]);
    if ((s.provider ?? "openai") === "gemini") loadGeminiCapabilities();
    else renderGeminiCapabilities(geminiCapabilityReport);
  }
function renderGeminiLiveModels(models = [], defaultModel = "") {
  const select = $("gemini-live-model");
  if (!select) return;
  const current = select.value || geminiSettings.liveModel || "";
  select.innerHTML = "";
  const automatic = document.createElement("option");
  automatic.value = "";
  automatic.textContent = t("gemini.defaultModel");
  select.appendChild(automatic);
  const names = liveModelChoices(models, defaultModel, current);
  for (const name of names) {
    if (!name) continue;
    const option = document.createElement("option");
    option.value = name;
    option.textContent = name;
    select.appendChild(option);
  }
  // A blank saved model keeps Automatic selected; the server resolves the
  // discovered default when a session starts instead of reusing a stale saved
  // model.
  select.value = current && names.includes(current) ? current : "";
}
function renderGeminiCapabilities(report = geminiCapabilityReport) {
  const host = $("gemini-capabilities");
  if (!host) return;
  host.innerHTML = "";
  const message = document.createElement("p");
  message.className = "hint";
  if (!report) {
    message.textContent = t("gemini.notChecked");
    host.appendChild(message);
    return;
  }
  if (report.error) {
    message.textContent = report.error;
    host.appendChild(message);
    return;
  }
  for (const groupKey of [
    "multimodal",
    "live",
    "decisions",
    "agents",
    "other",
  ]) {
    const group = report.groups?.[groupKey];
    if (!group) continue;
    const row = document.createElement("div");
    row.className = "gemini-group";
    const label = document.createElement("span");
    label.className = "gemini-group-label";
    label.textContent = t(`gemini.group.${groupKey}`);
    const state = document.createElement("span");
    // Preset agent ids are suggestions until discovery proves the key can
    // reach them, so they are not shown as available on their own. A group
    // whose calls were rate limited or timed out is "unverified", not missing.
    const unverified = groupKey === "agents" && !group.verified;
    const pending = (group.unverified_count || 0) > 0;
    state.className = `gemini-status ${
      unverified || (!group.ready && pending)
        ? "unknown"
        : group.ready
          ? "ready"
          : "missing"
    }`;
    state.textContent =
      unverified || (!group.ready && pending)
        ? t("gemini.unverified")
        : group.ready
          ? t("gemini.ready")
          : t("gemini.unavailable");
    const detail = document.createElement("small");
    const listed = (group.models || []).slice(0, 4);
    detail.textContent = (
      listed.length ? listed : (group.unverified || []).slice(0, 4)
    ).join(", ");
    row.append(label, state, detail);
    host.appendChild(row);
  }
  renderGeminiLiveModels(
    report.groups?.live?.models || [],
    report.live_default || "",
  );
}
async function loadGeminiCapabilities(force = false) {
  // A newer request supersedes a pending one, so a probe started for the
  // previous key can never render its result against the saved settings.
  const request = ++geminiCapabilityRequest;
  const host = $("gemini-capabilities");
  if (host) {
    host.innerHTML = "";
    const message = document.createElement("p");
    message.className = "hint";
    message.textContent = t("gemini.checking");
    host.appendChild(message);
  }
  try {
    const response = await fetch(
      `/api/gemini/capabilities?lang=${getCurrentLanguage()}${force ? "&refresh=1" : ""}`,
    );
    const report = await response.json();
    if (request !== geminiCapabilityRequest) return;
    geminiCapabilityReport = report;
  } catch (error) {
    if (request !== geminiCapabilityRequest) return;
    geminiCapabilityReport = { error: t("gemini.loadFailed") };
  } finally {
    if (request === geminiCapabilityRequest) {
      renderGeminiCapabilities(geminiCapabilityReport);
    }
  }
}
let geminiToolsReturnFocus = null;
function geminiToolsFocusable() {
  const modal = $("gemini-modal");
  return Array.from(
    modal.querySelectorAll(
      'button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
    ),
  ).filter((element) => element.offsetParent !== null);
}
function trapGeminiToolsFocus(event) {
  const modal = $("gemini-modal");
  if (!modal.classList.contains("open")) return;
  if (event.key === "Escape") {
    event.preventDefault();
    closeGeminiTools();
    return;
  }
  if (event.key !== "Tab") return;
  const items = geminiToolsFocusable();
  if (!items.length) return;
  const first = items[0];
  const last = items[items.length - 1];
  if (!modal.contains(document.activeElement)) {
    event.preventDefault();
    (event.shiftKey ? last : first).focus();
  } else if (event.shiftKey && document.activeElement === first) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault();
    first.focus();
  }
}
function openGeminiTools() {
  const modal = $("gemini-modal");
  geminiToolsReturnFocus =
    document.activeElement instanceof HTMLElement
      ? document.activeElement
      : $("gemini-tools-button");
  modal.classList.add("open");
  document.addEventListener("keydown", trapGeminiToolsFocus);
  const title = $("gemini-modal-title");
  if (title) {
    title.tabIndex = -1;
    title.focus();
  }
  if (!$("gemini-agent-id").value) {
    $("gemini-agent-id").value = "antigravity-preview-09-2026";
  }
  if (!$("gemini-decision-questions").value) {
    $("gemini-decision-questions").value = JSON.stringify(
      {
        route: {
          type: "choice",
          instructions: "Route the request to the most appropriate team.",
          criteria: {
            billing: "Payments, charges, refunds, or plan changes.",
            technical: "Bugs, errors, or product functionality.",
            other: "None of these teams.",
          },
        },
        urgent: {
          type: "noul",
          instructions: "Determine whether this needs immediate attention.",
        },
      },
      null,
      2,
    );
  }
  if (!geminiCapabilityReport) loadGeminiCapabilities();
}
function closeGeminiTools() {
  const modal = $("gemini-modal");
  if (!modal.classList.contains("open")) return;
  // The dialog holds the only Stop control, so closing it must not leave the
  // microphone capturing audio.
  stopGeminiLive(true);
  liveSetStatus("");
  modal.classList.remove("open");
  document.removeEventListener("keydown", trapGeminiToolsFocus);
  const target = geminiToolsReturnFocus || $("gemini-tools-button");
  geminiToolsReturnFocus = null;
  if (target && typeof target.focus === "function") target.focus();
}
async function runGeminiDecisions() {
  const button = $("gemini-decision-run");
  const output = $("gemini-decision-result");
  let questions;
  try {
    questions = JSON.parse($("gemini-decision-questions").value);
  } catch (error) {
    output.hidden = false;
    output.textContent = t("gemini.badQuestions");
    return;
  }
  button.disabled = true;
  output.hidden = false;
  output.textContent = t("gemini.running");
  try {
    const response = await fetch("/api/gemini/decisions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        input: $("gemini-decision-input").value,
        questions,
        lang: getCurrentLanguage(),
      }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || t("gemini.loadFailed"));
    output.textContent = JSON.stringify(data.answers ?? data, null, 2);
  } catch (error) {
    output.textContent = error.message || t("gemini.loadFailed");
  } finally {
    button.disabled = false;
  }
}
async function runGeminiAgent() {
  const button = $("gemini-agent-run");
  const output = $("gemini-agent-result");
  button.disabled = true;
  output.hidden = false;
  output.textContent = t("gemini.running");
  try {
    const response = await fetch("/api/gemini/agents", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        agent: $("gemini-agent-id").value,
        input: $("gemini-agent-prompt").value,
        lang: getCurrentLanguage(),
      }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || t("gemini.loadFailed"));
    const meta = t("gemini.agentIds", {
      interaction: data.interaction_id || "-",
      environment: data.environment_id || "-",
    });
    output.textContent = `${data.answer || t("gemini.noResult")}\n\n${meta}`;
  } catch (error) {
    output.textContent = error.message || t("gemini.loadFailed");
  } finally {
    button.disabled = false;
  }
}
function base64FromBytes(bytes) {
  let binary = "";
  const chunkSize = 0x8000;
  for (let index = 0; index < bytes.length; index += chunkSize) {
    binary += String.fromCharCode.apply(
      null,
      bytes.subarray(index, index + chunkSize),
    );
  }
  return btoa(binary);
}
function liveSetStatus(text) {
  const status = $("gemini-live-status");
  if (status) status.textContent = text;
}
function liveSetPhase(phase) {
  // Keep the phase itself translatable so a language switch never shows
  // Listening while the microphone permission is still pending.
  liveState.phase = phase;
  const toggle = $("gemini-live-toggle");
  const status = $("gemini-live-status");
  if (phase === "listening") {
    if (toggle) toggle.textContent = t("gemini.liveStop");
    if (status) status.textContent = t("gemini.liveListening");
  } else if (phase === "starting") {
    if (toggle) toggle.textContent = t("gemini.liveStarting");
    if (status) status.textContent = t("gemini.liveStarting");
  } else if (toggle) {
    toggle.textContent = t("gemini.liveStart");
  }
}
function liveAttemptActive(attempt) {
  return Boolean(attempt) && liveState.attempt === attempt && !attempt.cancelled;
}
function stopLivePlayback() {
  for (const source of liveState.sources.splice(0)) {
    try {
      source.stop();
    } catch (error) {
      /* already stopped */
    }
  }
  liveState.playAt = 0;
}
function liveTranscriptLine(which) {
  const box = $("gemini-live-transcript");
  box.hidden = false;
  const key = which === "input" ? "inputLine" : "outputLine";
  if (!liveState[key]) {
    const line = document.createElement("p");
    const label = document.createElement("strong");
    label.textContent = `${
      which === "input" ? t("gemini.liveYou") : t("gemini.liveAgent")
    }: `;
    const text = document.createElement("span");
    line.append(label, text);
    box.appendChild(line);
    liveState[key] = text;
  }
  return liveState[key];
}
function playLiveAudio(encoded, mimeType) {
  try {
    const match = /rate=(\d+)/.exec(mimeType || "");
    const rate = match ? Number(match[1]) : 24000;
    const bytes = Uint8Array.from(atob(encoded), (char) =>
      char.charCodeAt(0),
    );
    const samples = new Int16Array(bytes.buffer);
    const AudioCtor = window.AudioContext || window.webkitAudioContext;
    if (!AudioCtor) return;
    if (!liveState.outCtx) liveState.outCtx = new AudioCtor();
    const context = liveState.outCtx;
    if (context.state === "suspended") {
      // Playback starts after the click that opened the dialog, so the context
      // can still be suspended; resume it rather than dropping the audio.
      context.resume().catch(() => {});
    }
    const buffer = context.createBuffer(1, samples.length, rate || 24000);
    const channel = buffer.getChannelData(0);
    for (let index = 0; index < samples.length; index += 1) {
      channel[index] = samples[index] / 32768;
    }
    const source = context.createBufferSource();
    source.buffer = buffer;
    source.connect(context.destination);
    source.onended = () => {
      const index = liveState.sources.indexOf(source);
      if (index !== -1) liveState.sources.splice(index, 1);
    };
    const startAt = Math.max(context.currentTime + 0.02, liveState.playAt);
    source.start(startAt);
    liveState.sources.push(source);
    liveState.playAt = startAt + buffer.duration;
  } catch (error) {
    console.warn("live audio", error);
  }
}
function waitForLiveSetup(attempt) {
  // The Live protocol requires waiting for setupComplete before any input.
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      reject(new Error(t("gemini.liveError")));
    }, 15000);
    attempt.resolveSetup = () => {
      clearTimeout(timer);
      resolve();
    };
    attempt.rejectSetup = (error) => {
      clearTimeout(timer);
      reject(error);
    };
  });
}
function handleLiveMessage(data, attempt) {
  if (data?.setupComplete) {
    attempt.setupComplete = true;
    attempt.resolveSetup?.();
  }
  const content = data?.serverContent;
  if (!content) return;
  if (content.interrupted) {
    // The user interrupted the reply, so queued audio must not keep playing
    // behind the new turn.
    stopLivePlayback();
  }
  if (content.inputTranscription?.text) {
    liveTranscriptLine("input").textContent += content.inputTranscription.text;
  }
  if (content.outputTranscription?.text) {
    liveTranscriptLine("output").textContent +=
      content.outputTranscription.text;
  }
  for (const part of content.modelTurn?.parts || []) {
    if (part.inlineData?.data) {
      playLiveAudio(part.inlineData.data, part.inlineData.mimeType);
    }
    if (part.text) liveTranscriptLine("output").textContent += part.text;
  }
  if (content.turnComplete) {
    liveState.inputLine = null;
    liveState.outputLine = null;
  }
}
// A backlog this large means the link cannot keep up with live audio, so new
// frames are dropped instead of queueing stale speech.
const LIVE_MAX_BUFFERED_BYTES = 1024 * 1024;
const LIVE_OPEN_TIMEOUT_MS = 15000;
async function startLiveMicrophone(attempt) {
  const mic = await navigator.mediaDevices.getUserMedia({
    audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
  });
  if (!liveAttemptActive(attempt)) {
    // Stop was pressed while the permission prompt was open, so this stream
    // belongs to a finished session and must not hold the microphone open.
    mic.getTracks().forEach((track) => track.stop());
    return;
  }
  attempt.mic = mic;
  liveState.mic = mic;
  const AudioCtor = window.AudioContext || window.webkitAudioContext;
  let context;
  try {
    context = new AudioCtor({ sampleRate: 16000 });
  } catch (error) {
    context = new AudioCtor();
  }
  attempt.micCtx = context;
  liveState.micCtx = context;
  if (context.state === "suspended") {
    // The context is created after the click and after the permission prompt,
    // so it can start suspended and would deliver no microphone audio.
    try {
      await context.resume();
    } catch (error) {
      /* the active check below still reports the session */
    }
  }
  const socket = attempt.ws;
  if (!liveAttemptActive(attempt) || !socket) {
    mic.getTracks().forEach((track) => track.stop());
    return;
  }
  const source = context.createMediaStreamSource(mic);
  const node = context.createScriptProcessor(4096, 1, 1);
  const rate = Math.round(context.sampleRate || 16000);
  node.onaudioprocess = (event) => {
    if (!liveAttemptActive(attempt) || !attempt.setupComplete) return;
    if (socket.readyState !== WebSocket.OPEN) return;
    if (socket.bufferedAmount > LIVE_MAX_BUFFERED_BYTES) return;
    const input = event.inputBuffer.getChannelData(0);
    const pcm = new Int16Array(input.length);
    for (let index = 0; index < input.length; index += 1) {
      const value = Math.max(-1, Math.min(1, input[index]));
      pcm[index] = value < 0 ? value * 0x8000 : value * 0x7fff;
    }
    socket.send(
      JSON.stringify({
        realtimeInput: {
          audio: {
            data: base64FromBytes(new Uint8Array(pcm.buffer)),
            mimeType: `audio/pcm;rate=${rate}`,
          },
        },
      }),
    );
  };
  source.connect(node);
  node.connect(context.destination);
  attempt.node = node;
  liveState.node = node;
}
function stopGeminiLive(silent = false) {
  const attempt = liveState.attempt;
  liveState.attempt = null;
  if (attempt) {
    attempt.cancelled = true;
    // Settle a pending setup wait so the start flow unwinds instead of
    // leaving a half-open session behind.
    attempt.rejectSetup?.(new Error("stopped"));
    // Settle a socket that is still CONNECTING too; teardown clears its
    // handlers, so the open wait needs its own cancellation.
    attempt.rejectOpen?.(new Error("stopped"));
  }
  const ws = liveState.ws;
  liveState.ws = null;
  if (ws) {
    ws.onclose = null;
    ws.onmessage = null;
    ws.onerror = null;
    try {
      ws.close();
    } catch (error) {
      /* already closed */
    }
  }
  liveState.node?.disconnect();
  liveState.node = null;
  liveState.mic?.getTracks().forEach((track) => track.stop());
  liveState.mic = null;
  liveState.micCtx?.close();
  liveState.micCtx = null;
  stopLivePlayback();
  liveState.outCtx?.close();
  liveState.outCtx = null;
  liveState.inputLine = null;
  liveState.outputLine = null;
  liveState.phase = "idle";
  const toggle = $("gemini-live-toggle");
  if (toggle) toggle.textContent = t("gemini.liveStart");
  if (!silent) liveSetStatus(t("gemini.liveStopped"));
}
async function openLiveSocket(token, attempt) {
  const ws = new WebSocket(
    `${token.ws_url}?access_token=${encodeURIComponent(token.token)}`,
  );
  attempt.ws = ws;
  liveState.ws = ws;
  await new Promise((resolve, reject) => {
    // Stop can run while the socket is CONNECTING and clears the handlers, so
    // this wait owns a cancellation callback and a deadline of its own.
    let timer = null;
    const finish = (error) => {
      if (timer === null) return; // already settled
      clearTimeout(timer);
      timer = null;
      attempt.rejectOpen = null;
      if (error) reject(error);
      else resolve();
    };
    timer = setTimeout(
      () => finish(new Error(t("gemini.liveError"))),
      LIVE_OPEN_TIMEOUT_MS,
    );
    attempt.rejectOpen = (error) => finish(error);
    ws.onopen = () => finish();
    ws.onerror = () => finish(new Error(t("gemini.liveError")));
  });
  if (!liveAttemptActive(attempt)) {
    try {
      ws.close();
    } catch (error) {
      /* already closed */
    }
    return;
  }
  // Attach the handlers before sending setup so an early server message or a
  // close during setup still reaches the transcript and stops the microphone.
  ws.onmessage = async (event) => {
    const text =
      typeof event.data === "string" ? event.data : await event.data.text();
    let data;
    try {
      data = JSON.parse(text);
    } catch (error) {
      return; // ignore non-JSON frames
    }
    // Stop may have run while a binary frame was being decoded, so drop any
    // transcript or audio this stopped attempt would still produce.
    if (!liveAttemptActive(attempt)) return;
    handleLiveMessage(data, attempt);
  };
  ws.onclose = () => {
    if (liveAttemptActive(attempt)) stopGeminiLive();
  };
  ws.onerror = () => {
    if (!liveAttemptActive(attempt)) return;
    liveSetStatus(t("gemini.liveError"));
    stopGeminiLive(true);
  };
  const ready = waitForLiveSetup(attempt);
  ws.send(
    JSON.stringify({
      setup: {
        model: `models/${token.model}`,
        responseModalities: ["AUDIO"],
        inputAudioTranscription: {},
        outputAudioTranscription: {},
        systemInstruction: {
          parts: [
            {
              text:
                $("system_prompt").value || "You are a helpful assistant.",
            },
          ],
        },
      },
    }),
  );
  // Audio must not start before Gemini acknowledges the setup message.
  await ready;
  if (!liveAttemptActive(attempt)) return;
  await startLiveMicrophone(attempt);
  if (!liveAttemptActive(attempt)) return;
  liveSetPhase("listening");
}
async function startGeminiLive() {
  if (liveState.attempt) {
    stopGeminiLive();
    return;
  }
  if (!navigator.mediaDevices?.getUserMedia || typeof WebSocket === "undefined") {
    liveSetStatus(t("gemini.liveUnsupported"));
    return;
  }
  // Reserve the attempt before the first await: a second click during the
  // token request would otherwise open a second socket, and Stop would have
  // nothing to cancel while the permission prompt is open.
  const attempt = { cancelled: false, ws: null, setupComplete: false };
  liveState.attempt = attempt;
  liveSetPhase("starting");
  try {
    const response = await fetch("/api/gemini/live-token", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        lang: getCurrentLanguage(),
        model: $("gemini-live-model").value,
      }),
    });
    const token = await response.json();
    if (!liveAttemptActive(attempt)) return;
    if (!response.ok) throw new Error(token.error || t("gemini.liveError"));
    await openLiveSocket(token, attempt);
  } catch (error) {
    if (!liveAttemptActive(attempt)) return;
    liveSetStatus(error.message || t("gemini.liveError"));
    stopGeminiLive(true);
  }
}
$("gemini-refresh").addEventListener("click", () =>
  loadGeminiCapabilities(true),
);
$("gemini-open-tools").addEventListener("click", openGeminiTools);
$("gemini-tools-button").addEventListener("click", openGeminiTools);
$("gemini-modal-close").addEventListener("click", closeGeminiTools);
$("gemini-modal").addEventListener("click", (event) => {
  if (event.target === $("gemini-modal")) closeGeminiTools();
});
$("gemini-live-toggle").addEventListener("click", startGeminiLive);
$("gemini-decision-run").addEventListener("click", runGeminiDecisions);
$("gemini-agent-run").addEventListener("click", runGeminiAgent);
$("gemini-live-model").addEventListener("change", () => {
  geminiSettings.liveModel = $("gemini-live-model").value;
});
  return {
    applyMeta,
    renderCapabilities() {
      renderGeminiCapabilities(geminiCapabilityReport);
    },
    refreshLivePhase() {
      if (liveState.phase === "starting" || liveState.phase === "listening") {
        liveSetPhase(liveState.phase);
      }
    },
  };
}
