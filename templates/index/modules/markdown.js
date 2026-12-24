// Safe Markdown detection and rendering for chat messages and text files.
// The renderer emits only tags it builds itself and escapes every source
// character, so model or user content can never inject HTML.

const MARKDOWN_DISPLAY_KEY = "ai-control-center-markdown-display";
const MARKDOWN_EXTENSIONS = new Set(["md", "markdown", "mdown", "mkd", "mkdn"]);
const INLINE_SPECIAL = new Set(["`", "*", "_", "~", "[", "<", "\\"]);

/**
 * Keep a saved display choice inside the two supported view modes.
 * @param {unknown} value
 * @param {"rendered"|"plain"} [fallback]
 * @returns {"rendered"|"plain"}
 */
export function normalizeMarkdownView(value, fallback = "rendered") {
  if (value === "plain" || value === "rendered") return value;
  return fallback === "plain" ? "plain" : "rendered";
}

/**
 * Read the browser's preferred Markdown view. Storage failures fall back to
 * rendered Markdown instead of breaking page startup.
 * @param {{getItem?: (key: string) => string|null}|null} [storage]
 * @returns {"rendered"|"plain"}
 */
export function loadMarkdownDisplay(storage = globalThis.localStorage) {
  try {
    return normalizeMarkdownView(
      storage?.getItem?.(MARKDOWN_DISPLAY_KEY),
      "rendered",
    );
  } catch (error) {
    return "rendered";
  }
}

/**
 * Save the browser's preferred Markdown view and return the normalized value.
 * @param {unknown} value
 * @param {{setItem?: (key: string, value: string) => void}|null} [storage]
 * @returns {"rendered"|"plain"}
 */
export function saveMarkdownDisplay(value, storage = globalThis.localStorage) {
  const normalized = normalizeMarkdownView(value, "rendered");
  try {
    storage?.setItem?.(MARKDOWN_DISPLAY_KEY, normalized);
  } catch (error) {
    /* Private mode can refuse storage; the in-memory choice still applies. */
  }
  return normalized;
}

/**
 * Tell whether text carries enough Markdown syntax to offer a formatted view.
 * Plain prose, arithmetic and snake_case identifiers are left alone.
 * @param {unknown} value
 * @returns {boolean}
 */
export function looksLikeMarkdown(value) {
  const text = String(value ?? "").replace(/\r\n?/g, "\n");
  if (!text.trim()) return false;
  if (/^ {0,3}(?:`{3,}|~{3,})/m.test(text)) return true;
  if (/^ {0,3}#{1,6}[ \t]+\S/m.test(text)) return true;
  if (/^ {0,3}>[ \t]?\S/m.test(text)) return true;
  if (/^ {0,3}(?:(?:\*[ \t]*){3,}|(?:-[ \t]*){3,}|(?:_[ \t]*){3,})$/m.test(text)) {
    return true;
  }
  if (/!?\[[^\]\n]+\]\([^)\s]+(?:\s+"[^"]*")?\)/.test(text)) return true;
  if (
    /^\s*\|?[^\n|]+\|[^\n]*$/m.test(text) &&
    /\|\s*:?-{3,}:?\s*(?:\|\s*:?-{3,}:?\s*)+\|?/.test(text)
  ) {
    return true;
  }
  if (/^ {0,3}(?:[-+*]|\d+[.)])[ \t]+\S/m.test(text)) return true;
  if (/\*\*[^*\n]+\*\*|__[^_\n]+__/.test(text)) return true;
  if (/~~[^~\n]+~~/.test(text)) return true;
  if (/`[^`\n]+`/.test(text)) return true;
  if (/(^|[^\w*])\*[^*\s][^*\n]*\*(?=$|[^\w*])/m.test(text)) return true;
  if (/(^|[^\w_])_[^_\s][^_\n]*_(?=$|[^\w_])/m.test(text)) return true;
  return false;
}

/**
 * Detect a Markdown file, or a text file whose content is Markdown.
 * @param {{name?: unknown, mime_type?: unknown, content?: unknown}|null|undefined} attachment
 * @returns {boolean}
 */
export function isMarkdownAttachment(attachment) {
  if (!attachment || typeof attachment.content !== "string") return false;
  const rawName = String(attachment.name || "").split(/[\\/]/).pop() || "";
  const dot = rawName.lastIndexOf(".");
  const extension = dot > 0 ? rawName.slice(dot + 1).toLowerCase() : "";
  const mime = String(attachment.mime_type || "")
    .toLowerCase()
    .split(";")[0]
    .trim();
  if (MARKDOWN_EXTENSIONS.has(extension)) return true;
  if (mime === "text/markdown" || mime === "text/x-markdown") return true;
  if (mime && !mime.startsWith("text/")) return false;
  return looksLikeMarkdown(attachment.content);
}

/**
 * @param {unknown} value
 * @returns {string}
 */
function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

/**
 * Allow only explicit web and mail links; everything else stays literal text.
 * @param {unknown} raw
 * @returns {string}
 */
function safeUrl(raw) {
  const url = String(raw ?? "").trim();
  if (!url || /[\u0000-\u001f\u007f\s]/.test(url)) return "";
  if (!/^(?:https?:\/\/|mailto:)/i.test(url)) return "";
  return url;
}

/**
 * @param {string} raw
 * @param {number} [depth]
 * @returns {string}
 */
function renderInline(raw, depth = 0) {
  const text = String(raw ?? "");
  if (depth > 6) return escapeHtml(text);
  let out = "";
  let i = 0;
  while (i < text.length) {
    const ch = text[i];
    if (ch === "\\") {
      const next = text[i + 1] || "";
      if (next && "\\`*_{}[]()#+-.!|~>".includes(next)) {
        out += escapeHtml(next);
        i += 2;
        continue;
      }
    }
    if (ch === "`") {
      let tickCount = 1;
      while (text[i + tickCount] === "`") tickCount += 1;
      const marker = "`".repeat(tickCount);
      const end = text.indexOf(marker, i + tickCount);
      if (end > i + tickCount) {
        let code = text.slice(i + tickCount, end);
        if (code.startsWith(" ") && code.endsWith(" ") && code.trim()) {
          code = code.slice(1, -1);
        }
        out += `<code>${escapeHtml(code)}</code>`;
        i = end + tickCount;
        continue;
      }
    }
    if (ch === "<") {
      const auto = /^<((?:https?:\/\/|mailto:)[^\s<>]+)>/.exec(
        text.slice(i),
      );
      if (auto) {
        const url = safeUrl(auto[1]);
        if (url) {
          out += `<a href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(auto[1])}</a>`;
          i += auto[0].length;
          continue;
        }
      }
    }
    if (ch === "[") {
      const link = /^\[([^\]\n]+)\]\(([^)\s]+)(?:\s+"([^"]*)")?\)/.exec(
        text.slice(i),
      );
      if (link) {
        const url = safeUrl(link[2]);
        if (url) {
          const title = link[3] ? ` title="${escapeHtml(link[3])}"` : "";
          out += `<a href="${escapeHtml(url)}"${title} target="_blank" rel="noopener noreferrer">${renderInline(link[1], depth + 1)}</a>`;
        } else {
          out += escapeHtml(link[0]);
        }
        i += link[0].length;
        continue;
      }
    }
    if (ch === "*" || ch === "_" || ch === "~") {
      const doubleMarker = ch + ch;
      if (ch !== "~" || text.startsWith("~~", i)) {
        if (text.startsWith(doubleMarker, i)) {
          const markerAllowed =
            ch !== "_" ||
            !(i > 0 && /[\p{L}\p{N}_]/u.test(text[i - 1]));
          const end = text.indexOf(doubleMarker, i + 2);
          if (markerAllowed && end > i + 2) {
            const inner = text.slice(i + 2, end);
            if (!inner.startsWith(" ") && !inner.endsWith(" ")) {
              const tag = ch === "~" ? "del" : "strong";
              out += `<${tag}>${renderInline(inner, depth + 1)}</${tag}>`;
              i = end + 2;
              continue;
            }
          }
        }
      }
      if (ch === "*" || ch === "_") {
        const before = i > 0 ? text[i - 1] : "";
        const after = i + 1 < text.length ? text[i + 1] : "";
        const canOpen =
          Boolean(after) &&
          !/\s/.test(after) &&
          !(ch === "_" && /[\p{L}\p{N}_]/u.test(before));
        if (canOpen) {
          const end = text.indexOf(ch, i + 1);
          if (end > i + 1) {
            const inner = text.slice(i + 1, end);
            const next = text[end + 1] || "";
            const canClose =
              Boolean(inner) &&
              !/\s/.test(inner[inner.length - 1]) &&
              !(ch === "_" && /[\p{L}\p{N}_]/u.test(next));
            if (canClose) {
              out += `<em>${renderInline(inner, depth + 1)}</em>`;
              i = end + 1;
              continue;
            }
          }
        }
      }
    }
    let end = i + 1;
    while (end < text.length && !INLINE_SPECIAL.has(text[end])) end += 1;
    out += escapeHtml(text.slice(i, end));
    i = end;
  }
  return out;
}

/**
 * @param {string} line
 * @returns {number}
 */
function leadingSpaces(line) {
  const match = /^[ \t]*/.exec(line);
  return match ? match[0].replace(/\t/g, "  ").length : 0;
}

/**
 * @param {string} line
 * @returns {string[]}
 */
function splitTableRow(line) {
  let trimmed = line.trim();
  if (trimmed.startsWith("|")) trimmed = trimmed.slice(1);
  if (trimmed.endsWith("|")) trimmed = trimmed.slice(0, -1);
  return trimmed.split("|").map((cell) => cell.trim().replace(/\\\|/g, "|"));
}

/**
 * @param {string} line
 * @returns {boolean}
 */
function isTableSeparator(line) {
  if (!line.includes("|")) return false;
  const cells = splitTableRow(line);
  return (
    cells.length > 0 && cells.every((cell) => /^:?-{3,}:?$/.test(cell))
  );
}

/**
 * @param {string} line
 * @param {number} columns
 * @returns {string[]}
 */
function parseTableAlignments(line, columns) {
  const cells = splitTableRow(line);
  return Array.from({ length: columns }, (_, index) => {
    const spec = cells[index] || "";
    const left = spec.startsWith(":");
    const right = spec.endsWith(":");
    if (left && right) return "center";
    if (right) return "right";
    if (left) return "left";
    return "";
  });
}

/**
 * @param {string[]} lines
 * @param {number} index
 * @returns {boolean}
 */
function isBlockStart(lines, index) {
  const line = lines[index];
  if (!line || line.trim() === "") return true;
  if (/^ {0,3}(?:`{3,}|~{3,})/.test(line)) return true;
  if (/^ {0,3}#{1,6}[ \t]+\S/.test(line)) return true;
  if (
    /^ {0,3}(?:(?:\*[ \t]*){3,}|(?:-[ \t]*){3,}|(?:_[ \t]*){3,})$/.test(
      line,
    )
  ) {
    return true;
  }
  if (/^ {0,3}>/.test(line)) return true;
  if (/^([ \t]*)([-+*]|\d+[.)])[ \t]+/.test(line)) return true;
  if (
    line.includes("|") &&
    index + 1 < lines.length &&
    isTableSeparator(lines[index + 1]) &&
    splitTableRow(line).length === splitTableRow(lines[index + 1]).length
  ) {
    return true;
  }
  return false;
}

/**
 * @param {string[]} lines
 * @param {number} start
 * @param {number} indent
 * @param {boolean} ordered
 * @returns {{html: string, next: number}}
 */
function renderList(lines, start, indent, ordered) {
  let html = ordered ? "<ol>" : "<ul>";
  let i = start;
  const itemPattern = /^([ \t]*)([-+*]|\d+[.)])[ \t]+(.*)$/;
  while (i < lines.length) {
    const match = itemPattern.exec(lines[i]);
    if (!match) break;
    if (leadingSpaces(lines[i]) !== indent) break;
    if (/\d/.test(match[2]) !== ordered) break;
    let content = match[3];
    let task = null;
    const taskMatch = /^\[([ xX])\][ \t]+(.*)$/.exec(content);
    if (taskMatch) {
      task = taskMatch[1].toLowerCase() === "x";
      content = taskMatch[2];
    }
    i += 1;
    const continuation = [];
    while (i < lines.length) {
      const raw = lines[i];
      if (raw.trim() === "") {
        let next = i + 1;
        while (next < lines.length && lines[next].trim() === "") next += 1;
        if (next < lines.length && leadingSpaces(lines[next]) > indent) {
          continuation.push("");
          i += 1;
          continue;
        }
        break;
      }
      if (leadingSpaces(raw) > indent) {
        continuation.push(raw);
        i += 1;
        continue;
      }
      break;
    }
    let itemBody = renderInline(content);
    if (continuation.length) {
      const nonBlank = continuation.filter((line) => line.trim() !== "");
      const minIndent = nonBlank.length
        ? Math.min(...nonBlank.map(leadingSpaces))
        : 0;
      const dedented = continuation.map((line) => {
        if (line.trim() === "") return "";
        const cut = Math.min(minIndent, line.length);
        return line.slice(cut);
      });
      itemBody += renderBlocks(dedented);
    }
    const checkbox =
      task === null
        ? ""
        : `<input type="checkbox" disabled${task ? " checked" : ""}> `;
    html += `<li${task === null ? "" : ' class="task-list-item"'}>${checkbox}${itemBody}</li>`;
    if (i < lines.length && lines[i].trim() === "") {
      let next = i + 1;
      while (next < lines.length && lines[next].trim() === "") next += 1;
      if (next < lines.length) {
        const nextMatch = itemPattern.exec(lines[next]);
        if (
          nextMatch &&
          leadingSpaces(lines[next]) === indent &&
          /\d/.test(nextMatch[2]) === ordered
        ) {
          i = next;
          continue;
        }
      }
    }
  }
  html += ordered ? "</ol>" : "</ul>";
  return { html, next: i };
}

/**
 * @param {string[]} lines
 * @returns {string}
 */
function renderBlocks(lines) {
  const out = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (line.trim() === "") {
      i += 1;
      continue;
    }
    const fence = /^ {0,3}(`{3,}|~{3,})[ \t]*([A-Za-z0-9_+.-]*)[ \t]*$/.exec(
      line,
    );
    if (fence) {
      const marker = fence[1][0];
      const length = fence[1].length;
      const closePattern =
        marker === "`"
          ? new RegExp(`^ {0,3}\`{${length},}[ \\t]*$`)
          : new RegExp(`^ {0,3}~{${length},}[ \\t]*$`);
      const codeLines = [];
      i += 1;
      while (i < lines.length && !closePattern.test(lines[i])) {
        codeLines.push(lines[i]);
        i += 1;
      }
      if (i < lines.length) i += 1;
      const lang = String(fence[2] || "").replace(/[^A-Za-z0-9_+.-]/g, "");
      const cls = lang ? ` class="language-${lang}"` : "";
      out.push(
        `<pre><code${cls}>${escapeHtml(codeLines.join("\n"))}</code></pre>`,
      );
      continue;
    }
    const heading = /^ {0,3}(#{1,6})[ \t]+(.*?)[ \t]*#*[ \t]*$/.exec(line);
    if (heading) {
      const level = heading[1].length;
      out.push(`<h${level}>${renderInline(heading[2])}</h${level}>`);
      i += 1;
      continue;
    }
    if (
      /^ {0,3}(?:(?:\*[ \t]*){3,}|(?:-[ \t]*){3,}|(?:_[ \t]*){3,})$/.test(
        line,
      )
    ) {
      out.push("<hr>");
      i += 1;
      continue;
    }
    if (
      line.includes("|") &&
      i + 1 < lines.length &&
      isTableSeparator(lines[i + 1]) &&
      splitTableRow(line).length === splitTableRow(lines[i + 1]).length
    ) {
      const header = splitTableRow(line);
      const aligns = parseTableAlignments(lines[i + 1], header.length);
      i += 2;
      const rows = [];
      while (
        i < lines.length &&
        lines[i].trim() !== "" &&
        lines[i].includes("|") &&
        !isBlockStart(lines, i)
      ) {
        rows.push(splitTableRow(lines[i]));
        i += 1;
      }
      /** @param {number} index */
      const alignAttr = (index) =>
        aligns[index] ? ` style="text-align:${aligns[index]}"` : "";
      let table = "<table><thead><tr>";
      table += header
        .map(
          (cell, index) =>
            `<th${alignAttr(index)}>${renderInline(cell)}</th>`,
        )
        .join("");
      table += "</tr></thead>";
      if (rows.length) {
        table += "<tbody>";
        for (const row of rows) {
          table += "<tr>";
          table += header
            .map(
              (_, index) =>
                `<td${alignAttr(index)}>${renderInline(row[index] || "")}</td>`,
            )
            .join("");
          table += "</tr>";
        }
        table += "</tbody>";
      }
      table += "</table>";
      out.push(table);
      continue;
    }
    if (/^ {0,3}>/.test(line)) {
      const quoted = [];
      while (
        i < lines.length &&
        (/^ {0,3}>/.test(lines[i]) || lines[i].trim() === "")
      ) {
        if (/^ {0,3}>/.test(lines[i])) {
          quoted.push(lines[i].replace(/^ {0,3}>[ \t]?/, ""));
          i += 1;
        } else {
          let next = i + 1;
          while (next < lines.length && lines[next].trim() === "") next += 1;
          if (next < lines.length && /^ {0,3}>/.test(lines[next])) {
            quoted.push("");
            i += 1;
          } else {
            break;
          }
        }
      }
      out.push(`<blockquote>${renderBlocks(quoted)}</blockquote>`);
      continue;
    }
    const listMatch = /^([ \t]*)([-+*]|\d+[.)])[ \t]+/.exec(line);
    if (listMatch) {
      const indent = leadingSpaces(line);
      const ordered = /\d/.test(listMatch[2]);
      const result = renderList(lines, i, indent, ordered);
      out.push(result.html);
      i = result.next;
      continue;
    }
    const paragraph = [];
    while (
      i < lines.length &&
      lines[i].trim() !== "" &&
      !isBlockStart(lines, i)
    ) {
      paragraph.push(lines[i].trim());
      i += 1;
    }
    if (!paragraph.length) {
      paragraph.push(lines[i].trim());
      i += 1;
    }
    out.push(
      `<p>${paragraph.map((part) => renderInline(part)).join("<br>")}</p>`,
    );
  }
  return out.join("");
}

/**
 * Render Markdown to safe HTML using a compact supported subset: headings,
 * paragraphs, emphasis, code spans, fenced code, lists, quotes, rules, tables
 * and links. Raw HTML is always escaped and unsafe link schemes stay text.
 * @param {unknown} value
 * @returns {string}
 */
export function renderMarkdownToHtml(value) {
  const source = String(value ?? "").replace(/\r\n?/g, "\n");
  return renderBlocks(source.split("\n"));
}

/**
 * Build a two-state Rendered / Plain control for one detected piece of text.
 * @param {{view?: unknown, t: (key: string, vars?: Record<string, unknown>) => string, onChange?: ((view: "rendered"|"plain") => void)|null}} options
 * @returns {{element: HTMLDivElement, setActive: (view: unknown) => void, view: () => "rendered"|"plain"}}
 */
export function createMarkdownSwitch({ view = "rendered", t, onChange = null }) {
  const root = document.createElement("div");
  root.className = "markdown-switch";
  root.setAttribute("role", "group");
  root.setAttribute("aria-label", t("markdown.viewLabel"));
  /** @type {Record<string, HTMLButtonElement>} */
  const buttons = {};
  let current = normalizeMarkdownView(view, "rendered");
  /**
   * @param {unknown} value
   */
  function setActive(value) {
    current = normalizeMarkdownView(value, "rendered");
    for (const [choice, button] of Object.entries(buttons)) {
      const active = choice === current;
      button.setAttribute("aria-pressed", String(active));
      button.classList.toggle("active", active);
    }
  }
  for (const [value, key] of [
    ["rendered", "markdown.rendered"],
    ["plain", "markdown.plain"],
  ]) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "markdown-switch-button";
    button.textContent = t(key);
    button.addEventListener("click", () => {
      const next = normalizeMarkdownView(value, "rendered");
      if (next === current) return;
      setActive(next);
      onChange?.(next);
    });
    buttons[value] = button;
    root.appendChild(button);
  }
  setActive(current);
  return { element: root, setActive, view: () => current };
}

/**
 * Draw one piece of text as rendered Markdown or its original source.
 * @param {HTMLElement} element
 * @param {unknown} text
 * @param {unknown} [view]
 * @returns {"rendered"|"plain"}
 */
export function renderMarkdownInto(element, text, view = "rendered") {
  const normalized = normalizeMarkdownView(view, "rendered");
  const source = String(text ?? "");
  element.classList.toggle("markdown-body", normalized === "rendered");
  element.classList.toggle("markdown-source", normalized === "plain");
  if (normalized === "rendered") {
    element.innerHTML = renderMarkdownToHtml(source);
  } else {
    element.textContent = source;
  }
  return normalized;
}

/**
 * Build a Markdown attachment preview with its own view switch.
 * @param {{text: unknown, view?: unknown, t: (key: string, vars?: Record<string, unknown>) => string, className?: string}} options
 * @returns {HTMLDivElement}
 */
export function createMarkdownViewElement({
  text,
  view = loadMarkdownDisplay(),
  t,
  className = "",
}) {
  const root = document.createElement("div");
  root.className = ["markdown-view", className].filter(Boolean).join(" ");
  const content = document.createElement("div");
  content.className = "markdown-view-content";
  const control = createMarkdownSwitch({
    view,
    t,
    onChange: (next) => {
      renderMarkdownInto(content, text, saveMarkdownDisplay(next));
    },
  });
  renderMarkdownInto(content, text, view);
  root.append(control.element, content);
  return root;
}
