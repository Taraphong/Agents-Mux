import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

test("tool activity table labels every cell for the mobile card layout", async () => {
  const source = await readFile(
    new URL("../../templates/index/modules/usage.js", import.meta.url),
    "utf8",
  );
  const start = source.indexOf("function renderUsageTools");
  assert.ok(start >= 0, "renderUsageTools is present");
  const end = source.indexOf("\nfunction renderUsage", start);
  assert.ok(end > start);
  const block = source.slice(start, end);
  for (const key of [
    "usage.tool",
    "usage.toolCalls",
    "usage.toolFailures",
    "usage.toolAvg",
    "usage.toolMax",
  ]) {
    assert.ok(block.includes(`t("${key}")`), `${key} labels its column`);
  }
  assert.ok(!block.includes('document.createElement("td")'));
  assert.ok(block.includes("usageTableCell("));

  const css = await readFile(
    new URL("../../templates/index/index.css", import.meta.url),
    "utf8",
  );
  assert.ok(css.includes("content: attr(data-label);"));
});
