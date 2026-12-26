import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

test("Git tab lists branches and switches them through the API", async () => {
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

  assert.match(
    html,
    /<select[\s\S]*?id="workspace-git-branch"[\s\S]*?data-i18n-aria-label="workspace.branchSelectAria"/,
  );
  assert.ok(css.includes(".workspace-branch-select"));
  assert.ok(js.includes("/api/workspace/git/branches"));
  assert.ok(js.includes("/api/workspace/git/checkout"));
  assert.ok(js.includes("function loadGitBranches"));
  assert.ok(js.includes("function renderBranchSelect"));
  assert.ok(js.includes("async function switchBranch"));
  assert.ok(js.includes('$("workspace-git-branch").addEventListener("change"'));
  assert.ok(js.includes('if (state.tab === "git") void loadGitBranches();'));
});
