import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

test("workspace file and diff requests ignore stale responses", async () => {
  const js = await readFile(
    new URL(
      "../../templates/index/modules/workspace-panel.js",
      import.meta.url,
    ),
    "utf8",
  );

  assert.ok(js.includes("filesToken: 0"));
  assert.ok(js.includes("diffToken: 0"));
  assert.ok(js.includes("const token = ++state.filesToken;"));
  assert.ok(js.includes("const token = ++state.diffToken;"));
  assert.ok(js.includes("if (token !== state.filesToken) return;"));
  assert.ok(js.includes("token !== state.diffToken"));
  assert.ok(js.includes("token === state.filesToken"));
  assert.ok(js.includes("token === state.diffToken"));
  assert.ok(js.includes("} else if (!path && state.selectedPath) {"));
  assert.ok(
    js.includes("void loadDiff(state.selectedPath, state.selectedStaged);"),
  );
});
