import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

test("tablet widths stack the settings rail above its panel", async () => {
  const css = await readFile(
    new URL("../../templates/index/index.css", import.meta.url),
    "utf8",
  );
  const marker = "@media (max-width: 1024px) {";
  const start = css.indexOf(marker);
  assert.ok(start >= 0, "tablet media query is present");
  // The settings layout block is the one carrying the single-column shell.
  const blockEnd = css.indexOf("\n}\n", start);
  const block = css.slice(start, blockEnd);
  assert.ok(block.includes(".settings-shell"));
  assert.ok(block.includes("grid-template-columns: minmax(0, 1fr);"));
  assert.ok(block.includes(".settings-rail"));
  assert.ok(block.includes("grid-template-columns: repeat(auto-fit"));
  assert.ok(block.includes(".settings-footer"));
  assert.ok(block.includes("position: static;"));
  // A 863px tablet viewport is above the old 820px breakpoint, so the rail
  // must no longer be laid out as the sticky vertical column there.
  assert.ok(!css.includes("@media (max-width: 820px) {"));
});
