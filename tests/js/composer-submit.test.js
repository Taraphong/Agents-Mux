import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

test("a submitted composer clears before the history save can delay the turn", async () => {
  const source = await readFile(
    new URL("../../templates/index/modules/chat-send.js", import.meta.url),
    "utf8",
  );
  const clearIndex = source.indexOf('$("input").value = "";');
  const saveIndex = source.indexOf("const savedConversation = await saveConversation");

  assert.ok(clearIndex >= 0);
  assert.ok(saveIndex >= 0);
  assert.ok(clearIndex < saveIndex);
  assert.ok(source.includes("submittedComposerText"));
  assert.ok(source.includes("submittedComposerAttachment"));
});
