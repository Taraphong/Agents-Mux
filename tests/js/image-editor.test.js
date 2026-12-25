import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";
import {
  imageEditFormatZoom,
  imageEditNextZoom,
  imageEditNormalizeZoom,
} from "../../templates/index/modules/image-editor-logic.js";

function read(relativePath) {
  return readFile(new URL(relativePath, import.meta.url), "utf8");
}

test("image zoom steps stay relative to the fitted picture and keep its center", async () => {
  const source = await read("../../templates/index/modules/image-editor.js");
  // 2x and 4x apply to the size the CSS fits on screen, not to the hidden
  // pixel size of the canvas.
  assert.ok(source.includes("baseWidth * imageEdit.zoom"));
  assert.ok(source.includes("baseHeight * imageEdit.zoom"));
  assert.ok(!source.includes("canvas.width * imageEdit.zoom"));
  // The point at the viewport center stays in place through a zoom change.
  assert.ok(source.includes("function imageEditZoomAnchor()"));
  assert.ok(source.includes("point.x * width - viewport.clientWidth / 2"));
  assert.ok(source.includes("point.y * height - viewport.clientHeight / 2"));
  // Zoomed pictures align to the start so the top-left edge can be scrolled
  // into view, and two fingers pan instead of drawing with both.
  assert.ok(source.includes("viewport.classList.add(\"is-zoomed\")"));
  assert.ok(source.includes("imageEditTouch"));
  assert.ok(source.includes("imageEdit.pan"));
});

test("image editor dialog has labeled actions and a compact two-row toolbar", async () => {
  const html = await read("../../templates/index/index.html");
  const css = await read("../../templates/index/styles/image-editor.css");
  const dictionary = await read("../../templates/index/modules/i18n-dictionary.js");
  const modal = html.slice(
    html.indexOf('id="image-edit-modal"'),
    html.indexOf('id="message-modal"'),
  );
  // Cancel and apply carry visible words now, not only icons.
  const actions = modal.slice(modal.indexOf("image-edit-actions"));
  assert.ok(actions.includes('id="image-edit-cancel"'));
  assert.ok(actions.includes('data-i18n="imageEdit.cancel"'));
  assert.ok(actions.includes('id="image-edit-apply"'));
  assert.ok(actions.includes('data-i18n="imageEdit.apply"'));
  assert.ok(!actions.includes("<svg"));
  // The toolbar splits into drawing tools and history/view controls.
  assert.equal((modal.match(/class="image-edit-tools"/g) || []).length, 2);
  assert.ok(modal.includes('data-i18n-aria-label="imageEdit.viewGroup"'));
  assert.ok(dictionary.includes('"imageEdit.viewGroup"'));
  assert.ok(css.includes(".image-edit-viewport.is-zoomed"));
  assert.ok(css.includes("flex-direction: column"));
  assert.ok(css.includes("@media (max-width: 700px)"));
});

test("the zoom level can be typed as a number", async () => {
  const source = await read("../../templates/index/modules/image-editor.js");
  const html = await read("../../templates/index/index.html");
  const css = await read("../../templates/index/styles/image-editor.css");
  const dictionary = await read("../../templates/index/modules/i18n-dictionary.js");
  assert.ok(html.includes('id="image-edit-zoom"'));
  assert.ok(html.includes('type="number"'));
  assert.ok(html.includes('min="1"'));
  assert.ok(html.includes('max="8"'));
  assert.ok(html.includes('step="0.1"'));
  assert.ok(html.includes('inputmode="decimal"'));
  assert.ok(html.includes('data-i18n-aria-label="imageEdit.zoomLevel"'));
  assert.ok(dictionary.includes('"imageEdit.zoomLevel"'));
  // The typed value is clamped, rounded to one decimal, and anchored in place.
  assert.ok(source.includes('image-editor-logic.js?v=1'));
  assert.ok(source.includes("function imageEditSetZoom(value)"));
  assert.ok(source.includes("function imageEditCommitZoomInput()"));
  assert.ok(source.includes('addEventListener("change", imageEditCommitZoomInput)'));
  assert.ok(source.includes('addEventListener("blur", imageEditCommitZoomInput)'));
  // The input stays inside the compact toolbar on every screen.
  assert.ok(css.includes(".image-edit-modal .image-edit-zoom-field input"));
  assert.ok(css.includes("appearance: textfield"));
});

test("zoom helpers clamp, round, restore invalid input and step through presets", () => {
  assert.equal(imageEditNormalizeZoom("2.55"), 2.6);
  assert.equal(imageEditNormalizeZoom("99"), 8);
  assert.equal(imageEditNormalizeZoom("0"), 1);
  assert.equal(imageEditNormalizeZoom("bad"), null);
  assert.equal(imageEditNormalizeZoom(""), null);
  assert.equal(imageEditFormatZoom(2.6), "2.6");
  assert.equal(imageEditNextZoom(1, 1), 2);
  assert.equal(imageEditNextZoom(2.5, 1), 4);
  assert.equal(imageEditNextZoom(8, 1), null);
  assert.equal(imageEditNextZoom(1, -1), null);
  assert.equal(imageEditNextZoom(4, -1), 2);
});

test("the image editor fits small, short and large screens and refits on resize", async () => {
  const source = await read("../../templates/index/modules/image-editor.js");
  const css = await read("../../templates/index/styles/image-editor.css");
  // The dialog grows on large screens and compacts on short landscape ones.
  assert.ok(css.includes("width: min(1080px, 100%)"));
  assert.ok(css.includes("@media (max-height: 420px)"));
  assert.ok(css.includes("env(safe-area-inset-top)"));
  // Mobile toolbars wrap instead of scrolling controls off the screen.
  assert.ok(!css.includes("flex-wrap: nowrap"));
  assert.ok(!css.includes("overflow-x: auto"));
  assert.ok(css.includes("--ie-control: clamp(32px, 9.2vw, 36px)"));
  assert.ok(css.includes("width: var(--ie-control)"));
  assert.ok(css.includes("min-height: 48px"));
  assert.ok(css.includes("width: 100%;\n  min-width: 0;"));
  // The viewport observer measures the picture again; older browsers fall back
  // to the window resize event instead of running both listeners.
  assert.ok(source.includes("function imageEditRefit()"));
  assert.ok(source.includes("new ResizeObserver(imageEditRefit).observe("));
  assert.ok(
    source.includes(
      '} else {\n  window.addEventListener("resize", imageEditRefit);\n}',
    ),
  );
});

test("the pan tool drags the zoomed picture with the mouse", async () => {
  const source = await read("../../templates/index/modules/image-editor.js");
  const html = await read("../../templates/index/index.html");
  const css = await read("../../templates/index/styles/image-editor.css");
  const dictionary = await read("../../templates/index/modules/i18n-dictionary.js");
  assert.ok(html.includes('data-image-tool="pan"'));
  assert.ok(html.includes('data-i18n-aria-label="imageEdit.pan"'));
  assert.ok(dictionary.includes('"imageEdit.pan"'));
  // A pointer drag updates the scroll offsets and the button drag works too.
  assert.ok(source.includes("imageEditStartPan("));
  assert.ok(source.includes('imageEdit.pan?.mode === "pointer"'));
  assert.ok(source.includes("event.button === 1"));
  assert.ok(css.includes('#image-edit-canvas[data-tool="pan"]'));
  assert.ok(css.includes("#image-edit-canvas.is-panning"));
});

test("a sent picture can be reopened in the image editor from its viewer", async () => {
  const source = await read(
    "../../templates/index/modules/message-rendering-page.js",
  );
  assert.ok(source.includes("openImageEditor(attachment, \"composer\")"));
  assert.ok(source.includes('t("imageEdit.editSent")'));
  assert.ok(source.includes("attachment-viewer-actions"));
});
