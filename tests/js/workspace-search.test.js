import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

test("Files tab has a project file search wired to the workspace API", async () => {
  const html = await readFile(
    new URL("../../templates/index/partials/workspace.html", import.meta.url),
    "utf8",
  );
  const js = await readFile(
    new URL(
      "../../templates/index/modules/workspace-panel.js",
      import.meta.url,
    ),
    "utf8",
  );
  const css = await readFile(
    new URL("../../templates/index/styles/workspace.css", import.meta.url),
    "utf8",
  );

  assert.ok(html.includes('id="workspace-search"'));
  assert.ok(html.includes('data-i18n-placeholder="workspace.searchPlaceholder"'));
  assert.ok(css.includes(".workspace-search-input"));
  assert.ok(js.includes("/api/workspace/search?q="));
  assert.ok(js.includes("function renderSearchResults"));
  assert.ok(js.includes("function runSearch"));
  assert.ok(js.includes("searchInput.addEventListener(\"input\""));
});
