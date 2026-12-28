import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

test("Git tab lets the user choose the repository folder", async () => {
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

  assert.ok(html.includes('id="workspace-git-folderbar"'));
  assert.match(
    html,
    /<select[\s\S]*?id="workspace-git-folder"[\s\S]*?data-i18n-aria-label="workspace.gitFolderAria"/,
  );
  assert.ok(css.includes(".workspace-git-folderbar {"));
  assert.ok(css.includes(".workspace-folder-label {"));
  assert.ok(css.includes(".workspace-folder-select {"));
  assert.ok(js.includes("/api/workspace/git/repos"));
  assert.ok(js.includes("ai-control-center-workspace-git-folder"));
  assert.ok(js.includes("gitFolders: []"));
  assert.ok(js.includes("state.gitFolders = Array.isArray(data.folders)"));
  assert.ok(js.includes('if (!paths.includes("")) paths.unshift("");'));
  assert.ok(js.includes("folders.forEach((path) => {"));
  assert.ok(js.includes("function loadGitRepos"));
  assert.ok(js.includes("function renderGitFolderBar"));
  assert.ok(js.includes("bar.hidden = !(show && paths.length > 1);"));
  const folderBarStart = js.indexOf("function renderGitFolderBar");
  const folderBarBlock = js.slice(
    folderBarStart,
    js.indexOf("function renderGitPane", folderBarStart),
  );
  assert.ok(
    folderBarBlock.indexOf("const paths = [...repos];") <
      folderBarBlock.indexOf("bar.hidden = !(show && paths.length > 1);"),
  );
  assert.ok(!folderBarBlock.includes("bar.hidden = !show;"));
  assert.ok(js.includes("function selectGitFolder"));
  assert.ok(js.includes("function resetGitSelection"));
  assert.ok(js.includes("?folder=${encodeURIComponent(state.gitFolder)}"));
  assert.ok(js.includes("folder: state.gitFolder"));
  assert.ok(
    js.includes('$("workspace-git-folder").addEventListener("change"'),
  );
});
