import { installImageEditor } from "./image-editor.js?v=5";

export function installAttachmentHandlers({
  $,
  attachmentKind,
  attachmentKindLabel,
  t,
  clearPendingSkill,
  showNotice,
  getPendingAttachment,
  setPendingAttachment,
  attachmentMaxBytes,
  attachmentMaxMb,
}) {
  let requestTokenState = 0;
  let preparing = false;
  let noticeKey = "";
  let noticeParams = null;
  let imageThumbnail;

function updateAttachmentChip() {
  const chip = $("attachment-chip");
  const thumb = $("attachment-thumb");
  const kind = $("attachment-kind");
  const isImage =
    Boolean(getPendingAttachment()) && attachmentKind(getPendingAttachment()) === "image";
  // A thumbnail that could not be generated (HEIC and other formats the
  // browser cannot decode) has no preview; keep the type badge and file name
  // so the chip never becomes an empty box.
  const preview = getPendingAttachment()?.thumbnail || "";
  const showImagePreview = isImage && Boolean(preview);
  chip.classList.toggle("is-image", showImagePreview);
  if (showImagePreview) {
    thumb.src = preview;
    thumb.alt = getPendingAttachment().name || "";
    thumb.hidden = false;
  } else {
    thumb.removeAttribute("src");
    thumb.alt = "";
    thumb.hidden = true;
  }
  if (getPendingAttachment()) {
    kind.textContent = attachmentKindLabel(attachmentKind(getPendingAttachment()));
    kind.hidden = showImagePreview;
    $("attachment-name").textContent = showImagePreview
      ? ""
      : getPendingAttachment().name +
        (getPendingAttachment().truncated
          ? ` · ${t("attachment.truncatedShort")}`
          : "");
    chip.title = getPendingAttachment().metadata_only
      ? t("attachment.metadataOnly")
      : getPendingAttachment().truncated
        ? t("attachment.truncatedChip")
        : "";
    chip.hidden = false;
    return;
  }
  kind.hidden = true;
  chip.title = "";
  $("attachment-name").textContent = noticeKey
    ? t(noticeKey, noticeParams || {})
    : "";
  chip.hidden = !noticeKey;
}
function clearAttachment() {
  // Invalidate any file read still in flight so its result cannot restore a
  // cleared attachment.
  requestTokenState += 1;
  preparing = false;
  setPendingAttachment(null);
  noticeKey = "";
  noticeParams = null;
  $("file-input").value = "";
  updateAttachmentChip();
}
function attachmentNotice(key, params = null) {
  setPendingAttachment(null);
  noticeKey = key;
  noticeParams = params;
  updateAttachmentChip();
}
$("attachment-cancel").addEventListener("click", clearAttachment);
$("skill-chip").addEventListener("click", () => clearPendingSkill());
$("attach-button").addEventListener("click", () => $("file-input").click());
function readFileAsDataUrl(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || ""));
    reader.onerror = () => reject(reader.error || new Error("read failed"));
    reader.readAsDataURL(file);
  });
}
// Browsers do not always report a MIME type, so a known extension supplies one
// and an unknown type is rejected instead of being decoded as text.
const BINARY_EXTENSION_TYPES = {
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".jpeg": "image/jpeg",
  ".gif": "image/gif",
  ".webp": "image/webp",
  ".heic": "image/heic",
  ".mp3": "audio/mpeg",
  ".m4a": "audio/mp4",
  ".wav": "audio/wav",
  ".ogg": "audio/ogg",
  ".mp4": "video/mp4",
  ".webm": "video/webm",
  ".mov": "video/quicktime",
  ".pdf": "application/pdf",
};
const TEXT_EXTENSION_TYPES = {
  ".txt": "text/plain",
  ".md": "text/plain",
  ".markdown": "text/plain",
  ".log": "text/plain",
  ".json": "application/json",
  ".csv": "text/plain",
  ".yaml": "text/plain",
  ".yml": "text/plain",
  ".xml": "text/plain",
  ".html": "text/plain",
  ".css": "text/plain",
  ".js": "text/plain",
  ".py": "text/plain",
  ".ts": "text/plain",
};
function fileMimeType(file) {
  const reported = (file.type || "").toLowerCase();
  if (reported) return reported;
  const name = String(file.name || "").toLowerCase();
  const dot = name.lastIndexOf(".");
  if (dot === -1) return "";
  const extension = name.slice(dot);
  return BINARY_EXTENSION_TYPES[extension] || TEXT_EXTENSION_TYPES[extension] || "";
}
// One limit for every file, matching the browser and the server.
// Text is embedded in the prompt, so only a context-sized slice is sent. The
// full file stays on the machine and the user is told what was trimmed.
const TEXT_ATTACHMENT_MAX_CHARS = 20000;
// Text detection: valid UTF-8 without NUL bytes. Anything else is binary.
async function readFileText(file) {
  const bytes = new Uint8Array(await file.arrayBuffer());
  if (bytes.includes(0)) return null;
  try {
    return new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  } catch (error) {
    return null;
  }
}
function trimTextAttachment(text) {
  if (text.length <= TEXT_ATTACHMENT_MAX_CHARS) {
    return { content: text, truncated: false };
  }
  const shown = TEXT_ATTACHMENT_MAX_CHARS;
  return {
    content: `${text.slice(0, shown)}\n\n[Content truncated: showing ${shown} of ${text.length} characters.]`,
    truncated: true,
    shown_chars: shown,
    total_chars: text.length,
  };
}
function binaryMetaNote(file, type) {
  // No provider accepts arbitrary binary inline, so the model still learns
  // that a file was attached and what it is.
  return [
    `[Attached file: ${file.name} — ${type || "unknown type"}, ${file.size} bytes]`,
    "This format is not sent to the model; only the file name, type and size are available.",
  ].join("\n");
}
async function attachFile(file) {
  if (!file) return;
  requestTokenState += 1;
  const requestToken = requestTokenState;
  const type = fileMimeType(file);
  // Images, audio, video and PDFs travel inline as multimodal parts; every
  // other file is read as text when it is text and kept as metadata otherwise.
  const isBinary =
    type.startsWith("image/") ||
    type.startsWith("audio/") ||
    type.startsWith("video/") ||
    type === "application/pdf";
  if (file.size > attachmentMaxBytes) {
    attachmentNotice("attachment.tooLarge", { size: attachmentMaxMb });
    return;
  }
  preparing = true;
  try {
    if (isBinary) {
      const dataUrl = await readFileAsDataUrl(file);
      if (requestToken !== requestTokenState) return;
      const thumbnail = type.startsWith("image/")
        ? await imageThumbnail(dataUrl)
        : "";
      if (requestToken !== requestTokenState) return;
      setPendingAttachment({
        name: file.name,
        mime_type: type,
        data: dataUrl.split(",")[1] || "",
        size: file.size,
      });
      if (thumbnail) getPendingAttachment().thumbnail = thumbnail;
    } else {
      const text = await readFileText(file);
      if (requestToken !== requestTokenState) return;
      setPendingAttachment(
        text === null
          ? {
              name: file.name,
              mime_type: type || "application/octet-stream",
              content: binaryMetaNote(file, type),
              metadata_only: true,
              size: file.size,
            }
          : {
              name: file.name,
              mime_type: type || "text/plain",
              ...trimTextAttachment(text),
              size: file.size,
            },
      );
    }
    noticeKey = "";
    noticeParams = null;
    preparing = false;
    updateAttachmentChip();
  } catch (error) {
    if (requestToken !== requestTokenState) return;
    attachmentNotice("attachment.readFailed");
    preparing = false;
  }
}
$("file-input").addEventListener("change", (event) => {
  const file = event.target.files?.[0];
  // Clear the input so picking the same file again fires a new change event.
  event.target.value = "";
  attachFile(file);
});
// Files can also arrive by dragging them anywhere onto the chat or by pasting
// an image, so both feed the same attachFile path as the picker.
const chatView = $("chat-view");
function setDropActive(active) {
  $("chat-form").classList.toggle("drop-active", active);
}
function droppedFiles(event) {
  return Array.from(event.dataTransfer?.files || []);
}
function isChatViewActive() {
  return chatView.classList.contains("active");
}
["dragenter", "dragover"].forEach((type) => {
  chatView.addEventListener(type, (event) => {
    if (!isChatViewActive()) return;
    const types = Array.from(event.dataTransfer?.types || []);
    if (!types.includes("Files")) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = "copy";
    setDropActive(true);
  });
});
chatView.addEventListener("dragleave", (event) => {
  if (!chatView.contains(event.relatedTarget)) setDropActive(false);
});
document.addEventListener("drop", (event) => {
  const files = droppedFiles(event);
  setDropActive(false);
  if (!files.length) return;
  // Never let a dropped file navigate the page away from the app; outside the
  // chat it is simply ignored.
  event.preventDefault();
  if (!isChatViewActive()) return;
  attachFile(files[0]);
});
document.addEventListener("paste", (event) => {
  if (!isChatViewActive()) return;
  const items = Array.from(event.clipboardData?.items || []);
  const imageItem = items.find(
    (item) => item.kind === "file" && item.type.startsWith("image/"),
  );
  const file = imageItem?.getAsFile();
  if (!file) return;
  // Do not paste the same picture again as text or a file name.
  event.preventDefault();
  attachFile(file);
});
  const imageEditor = installImageEditor({
    $,
    attachmentKind,
    t,
    getPendingAttachment,
    setPendingAttachment,
    setAttachmentNotice: (key, params) => {
      noticeKey = key;
      noticeParams = params;
    },
    showNotice,
    updateAttachmentChip,
    attachmentMaxBytes,
    attachmentMaxMb,
  });
  imageThumbnail = imageEditor.imageThumbnail;
  return {
    updateAttachmentChip,
    clearAttachment,
    attachmentNotice,
    attachFile,
    openImageEditor: (...args) => imageEditor.openImageEditor(...args),
    isPreparing: () => preparing,
  };
}
