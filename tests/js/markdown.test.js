import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

import {
  isMarkdownAttachment,
  loadMarkdownDisplay,
  looksLikeMarkdown,
  normalizeMarkdownView,
  renderMarkdownInto,
  renderMarkdownToHtml,
  saveMarkdownDisplay,
} from "../../templates/index/modules/markdown.js";

test("markdown detection recognises common syntax and ignores plain text", () => {
  for (const sample of [
    "# Heading",
    "Text\n\n- first\n- second",
    "1. one\n2. two",
    "```js\nconst value = 1;\n```",
    "> quoted line",
    "Use **bold** and `code`.",
    "[docs](https://example.com)",
    "| A | B |\n| --- | --- |\n| 1 | 2 |",
    "~~removed~~",
  ]) {
    assert.equal(looksLikeMarkdown(sample), true, sample);
  }
  for (const sample of [
    "",
    "   ",
    "A plain sentence with no formatting.",
    "2 * 3 = 6",
    "snake_case_name and another_identifier",
    "visit https://example.com today",
    "C:\\Users\\test\\file.txt",
  ]) {
    assert.equal(looksLikeMarkdown(sample), false, sample);
  }
});

test("markdown attachments include markdown files and markdown-like text", () => {
  assert.equal(
    isMarkdownAttachment({
      name: "README.md",
      mime_type: "text/plain",
      content: "plain words",
    }),
    true,
  );
  assert.equal(
    isMarkdownAttachment({
      name: "notes.txt",
      mime_type: "text/plain",
      content: "# Plan\n\n- item",
    }),
    true,
  );
  assert.equal(
    isMarkdownAttachment({
      name: "notes",
      mime_type: "text/markdown",
      content: "plain words",
    }),
    true,
  );
  assert.equal(
    isMarkdownAttachment({
      name: "notes.txt",
      mime_type: "text/plain",
      content: "just a plain sentence",
    }),
    false,
  );
  assert.equal(
    isMarkdownAttachment({
      name: "photo.png",
      mime_type: "image/png",
      content: "# not text",
    }),
    false,
  );
  assert.equal(isMarkdownAttachment({ name: "empty.md" }), false);
});

test("markdown rendering escapes HTML and unsafe links", () => {
  const html = renderMarkdownToHtml(
    "# Title\n\n<script>alert(1)</script>\n\n[bad](javascript:alert(1)) [good](https://example.com)\n\n**bold** and *em* and ~~del~~ and `a < b`\n\n```js\nconst x = 1 < 2;\n```",
  );
  assert.ok(html.includes("<h1>Title</h1>"));
  assert.ok(html.includes("&lt;script&gt;alert(1)&lt;/script&gt;"));
  assert.ok(!html.includes("<script>"));
  assert.ok(!html.includes('href="javascript:'));
  assert.ok(html.includes("[bad](javascript:alert(1))"));
  assert.ok(html.includes('href="https://example.com"'));
  assert.ok(html.includes("<strong>bold</strong>"));
  assert.ok(html.includes("<em>em</em>"));
  assert.ok(html.includes("<del>del</del>"));
  assert.ok(html.includes("<code>a &lt; b</code>"));
  assert.ok(html.includes("const x = 1 &lt; 2;"));
  assert.ok(html.includes('class="language-js"'));
});

test("markdown blocks render lists, quotes, rules, tables and tasks", () => {
  const html = renderMarkdownToHtml(
    "> quoted\n\n---\n\n- [x] done\n- [ ] todo\n\n1. first\n2. second\n\n| Name | Value |\n| :--- | ---: |\n| A | 1 |",
  );
  assert.ok(html.includes("<blockquote><p>quoted</p></blockquote>"));
  assert.ok(html.includes("<hr>"));
  assert.ok(html.includes('class="task-list-item"'));
  assert.ok(html.includes('type="checkbox" disabled checked'));
  assert.ok(html.includes("<ol><li>first</li><li>second</li></ol>"));
  assert.ok(html.includes("<table>"));
  assert.ok(html.includes('style="text-align:right"'));
  assert.ok(html.includes("<td style=\"text-align:right\">1</td>"));
});

test("display preference is normalized and storage failures fall back safely", () => {
  assert.equal(normalizeMarkdownView("plain"), "plain");
  assert.equal(normalizeMarkdownView("rendered"), "rendered");
  assert.equal(normalizeMarkdownView("other"), "rendered");
  assert.equal(normalizeMarkdownView("other", "plain"), "plain");

  const store = new Map();
  const storage = {
    getItem: (key) => store.get(key) ?? null,
    setItem: (key, value) => store.set(key, value),
  };
  assert.equal(loadMarkdownDisplay(storage), "rendered");
  assert.equal(saveMarkdownDisplay("plain", storage), "plain");
  assert.equal(loadMarkdownDisplay(storage), "plain");

  const broken = {
    getItem: () => {
      throw new Error("blocked");
    },
    setItem: () => {
      throw new Error("blocked");
    },
  };
  assert.equal(loadMarkdownDisplay(broken), "rendered");
  assert.equal(saveMarkdownDisplay("plain", broken), "plain");
});

test("renderMarkdownInto switches between rendered HTML and plain source", () => {
  const classes = new Set();
  const element = {
    innerHTML: "",
    textContent: "",
    classList: {
      toggle(name, active) {
        if (active) classes.add(name);
        else classes.delete(name);
      },
    },
  };
  renderMarkdownInto(element, "# Title", "rendered");
  assert.ok(element.innerHTML.includes("<h1>Title</h1>"));
  assert.ok(classes.has("markdown-body"));
  assert.ok(!classes.has("markdown-source"));

  renderMarkdownInto(element, "# Title", "plain");
  assert.equal(element.textContent, "# Title");
  assert.ok(classes.has("markdown-source"));
  assert.ok(!classes.has("markdown-body"));
});

test("chat messages and attachments wire Markdown detection to view switches", async () => {
  const chatCore = await readFile(
    new URL("../../templates/index/modules/chat-core.js", import.meta.url),
    "utf8",
  );
  const rendering = await readFile(
    new URL(
      "../../templates/index/modules/message-rendering-page.js",
      import.meta.url,
    ),
    "utf8",
  );
  const dictionary = await readFile(
    new URL("../../templates/index/modules/i18n-dictionary.js", import.meta.url),
    "utf8",
  );
  const css = await readFile(
    new URL("../../templates/index/styles/chat.css", import.meta.url),
    "utf8",
  );
  assert.ok(chatCore.includes("looksLikeMarkdown(displayText)"));
  assert.ok(chatCore.includes("createMarkdownSwitch"));
  assert.ok(chatCore.includes("renderMarkdownInto"));
  assert.ok(rendering.includes("isMarkdownAttachment(attachment)"));
  assert.ok(rendering.includes("createMarkdownViewElement"));
  for (const key of [
    "markdown.viewLabel",
    "markdown.rendered",
    "markdown.plain",
  ]) {
    assert.equal(dictionary.split(`"${key}"`).length, 3, `${key} parity`);
  }
  assert.ok(css.includes(".markdown-switch"));
  assert.ok(css.includes(".markdown-body"));
  assert.ok(css.includes(".markdown-switch-button:hover:not(:disabled)"));
  assert.ok(css.includes("background: var(--hover-bg)"));
  assert.ok(css.includes("background: var(--active-bg)"));
});
