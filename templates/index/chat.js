const CODE_ATTACHMENT_EXTENSIONS = new Set([
  "c",
  "cc",
  "cpp",
  "cs",
  "css",
  "go",
  "h",
  "html",
  "java",
  "js",
  "jsx",
  "json",
  "kt",
  "lua",
  "php",
  "pl",
  "py",
  "rb",
  "rs",
  "sh",
  "sql",
  "swift",
  "toml",
  "ts",
  "tsx",
  "xml",
  "yaml",
  "yml",
]);

export function attachmentKind(attachment) {
  if (attachment?.metadata_only) return "file";
  const mime = String(attachment?.mime_type || "").toLowerCase();
  if (mime.startsWith("image/")) return "image";
  if (mime.startsWith("audio/")) return "audio";
  if (mime.startsWith("video/")) return "video";
  if (mime === "application/pdf") return "pdf";
  if (typeof attachment?.content === "string")
    return CODE_ATTACHMENT_EXTENSIONS.has(attachmentExtension(attachment.name))
      ? "code"
      : "text";
  return "file";
}

export function attachmentExtension(name) {
  const base = String(name || "")
    .split(/[\\/]/)
    .pop();
  const dot = base.lastIndexOf(".");
  return dot > 0 ? base.slice(dot + 1).toLowerCase().slice(0, 12) : "";
}

export function attachmentSize(attachment) {
  const size = Number(attachment?.size);
  if (Number.isFinite(size) && size > 0) return size;
  if (typeof attachment?.content === "string")
    return new TextEncoder().encode(attachment.content).length;
  if (typeof attachment?.data === "string")
    return Math.floor((attachment.data.length * 3) / 4);
  return 0;
}
