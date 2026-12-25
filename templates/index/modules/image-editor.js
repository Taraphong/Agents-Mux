import {
  IMAGE_EDIT_ZOOM_MAX,
  IMAGE_EDIT_ZOOM_MIN,
  IMAGE_EDIT_ZOOMS,
  imageEditFormatZoom,
  imageEditNextZoom,
  imageEditNormalizeZoom,
} from "./image-editor-logic.js?v=1";

export function installImageEditor({
  $,
  attachmentKind,
  t,
  getPendingAttachment,
  setPendingAttachment,
  setAttachmentNotice,
  showNotice,
  updateAttachmentChip,
  attachmentMaxBytes,
  attachmentMaxMb,
}) {
const imageEdit = {
  open: false,
  tool: "pen",
  color: "#f43f5e",
  width: 4,
  shapes: [],
  // Shapes removed by undo wait here, so redo can put them back in order.
  undone: [],
  // A crop replaces the base picture, so the stack keeps the previous base.
  crops: [],
  draft: null,
  move: null,
  selected: -1,
  image: null,
  baseUrl: "",
  zoom: 1,
  pan: null,
  touchAction: null,
  opener: null,
  session: 0,
  showOriginal: false,
  // "pending" edits the attachment in the composer, "composer" copies a sent
  // picture back into the composer as a new attachment.
  source: "pending",
  attachment: null,
};
const IMAGE_EDIT_MAX_SIDE = 1600;
const imageEditTouch = new Map();
// Browsers that cannot blur a canvas region get a blocky pixelate instead.
const IMAGE_EDIT_FILTER = (() => {
  const context = document.createElement("canvas").getContext("2d");
  return Boolean(context) && typeof context.filter === "string";
})();
function imageEditCanvas() {
  return $("image-edit-canvas");
}
function imageEditSourceUrl(attachment) {
  if (!attachment?.data) return "";
  const mime = attachment.mime_type || "image/png";
  return `data:${mime};base64,${attachment.data}`;
}
// Strokes and text keep their visual weight on a small picture and on a large
// one, because the canvas holds the picture's own pixels.
function imageEditScale(context) {
  const longest = Math.max(context.canvas.width, context.canvas.height);
  return Math.min(3, Math.max(0.6, longest / 700));
}
function imageEditPaint(context, shape) {
  const x = Math.min(shape.x0, shape.x1);
  const y = Math.min(shape.y0, shape.y1);
  const width = Math.abs(shape.x1 - shape.x0);
  const height = Math.abs(shape.y1 - shape.y0);
  const scale = imageEditScale(context);
  const lineWidth = Math.max(2, shape.width * scale);
  context.save();
  context.lineCap = "round";
  context.lineJoin = "round";
  context.strokeStyle = shape.color;
  context.fillStyle = shape.color;
  context.lineWidth = lineWidth;
  if (shape.tool === "highlight") {
    // A see-through band keeps the text under it readable, the same way a
    // marker works on paper.
    context.fillStyle = imageEditHexToRgba(shape.color, 0.34);
    context.fillRect(x, y, width, height);
  } else if (shape.tool === "circle") {
    context.beginPath();
    context.ellipse(
      x + width / 2,
      y + height / 2,
      Math.max(width / 2, lineWidth / 2),
      Math.max(height / 2, lineWidth / 2),
      0,
      0,
      Math.PI * 2,
    );
    context.stroke();
  } else if (shape.tool === "rect") {
    context.strokeRect(x, y, width, height);
  } else if (shape.tool === "arrow") {
    imageEditArrow(context, shape, lineWidth);
  } else if (shape.tool === "pen") {
    const points = shape.points || [];
    if (points.length < 2) {
      // The first dot of a stroke, drawn before the pointer has moved.
      const first = points[0] || { x, y };
      context.beginPath();
      context.arc(first.x, first.y, lineWidth / 2, 0, Math.PI * 2);
      context.fill();
    } else {
      context.beginPath();
      points.forEach((point, index) => {
        if (index) context.lineTo(point.x, point.y);
        else context.moveTo(point.x, point.y);
      });
      context.stroke();
    }
  } else if (shape.tool === "text") {
    context.font = `600 ${Math.round(16 * scale + shape.width * 4)}px system-ui, sans-serif`;
    context.textBaseline = "top";
    context.fillText(shape.text, shape.x0, shape.y0);
  } else if (shape.tool === "blur") {
    imageEditBlur(context, x, y, width, height);
  } else if (shape.tool === "number") {
    imageEditNumber(context, shape);
  }
  context.restore();
}
function imageEditHexToRgba(hex, alpha) {
  const value = hex.replace("#", "");
  const red = parseInt(value.slice(0, 2), 16) || 0;
  const green = parseInt(value.slice(2, 4), 16) || 0;
  const blue = parseInt(value.slice(4, 6), 16) || 0;
  return `rgba(${red}, ${green}, ${blue}, ${alpha})`;
}
function imageEditArrow(context, shape, lineWidth) {
  const angle = Math.atan2(shape.y1 - shape.y0, shape.x1 - shape.x0);
  const head = Math.max(10, lineWidth * 3.4);
  context.beginPath();
  context.moveTo(shape.x0, shape.y0);
  context.lineTo(shape.x1, shape.y1);
  context.stroke();
  context.beginPath();
  context.moveTo(shape.x1, shape.y1);
  context.lineTo(
    shape.x1 - head * Math.cos(angle - Math.PI / 7),
    shape.y1 - head * Math.sin(angle - Math.PI / 7),
  );
  context.lineTo(
    shape.x1 - head * Math.cos(angle + Math.PI / 7),
    shape.y1 - head * Math.sin(angle + Math.PI / 7),
  );
  context.closePath();
  context.fill();
}
function imageEditLoad(dataUrl) {
  return new Promise((resolve) => {
    const image = new Image();
    image.onload = () => resolve(image);
    image.onerror = () => resolve(null);
    image.src = dataUrl;
  });
}
function imageEditBlur(context, x, y, width, height) {
  // A blurred block hides a name, a phone number or a key before the picture
  // leaves the device.
  const base = imageEdit.image;
  if (!base || width < 2 || height < 2) return;
  context.save();
  context.beginPath();
  context.rect(x, y, width, height);
  context.clip();
  if (IMAGE_EDIT_FILTER) {
    context.filter = `blur(${Math.max(4, Math.round(width / 18))}px)`;
    context.drawImage(base, x, y, width, height, x, y, width, height);
    context.filter = "none";
  } else {
    const cell = Math.max(6, Math.round(Math.min(width, height) / 10));
    const small = document.createElement("canvas");
    small.width = Math.max(1, Math.round(width / cell));
    small.height = Math.max(1, Math.round(height / cell));
    small
      .getContext("2d")
      .drawImage(base, x, y, width, height, 0, 0, small.width, small.height);
    context.imageSmoothingEnabled = false;
    context.drawImage(small, 0, 0, small.width, small.height, x, y, width, height);
    context.imageSmoothingEnabled = true;
  }
  context.restore();
}
function imageEditNumber(context, shape) {
  const radius = shape.radius || 16;
  context.save();
  context.fillStyle = shape.color;
  context.beginPath();
  context.arc(shape.x0, shape.y0, radius, 0, Math.PI * 2);
  context.fill();
  context.fillStyle = "#ffffff";
  context.textAlign = "center";
  context.textBaseline = "middle";
  context.font = `700 ${Math.round(radius * 1.15)}px system-ui, sans-serif`;
  context.fillText(String(shape.n), shape.x0, shape.y0 + 1);
  context.restore();
}
function imageEditBounds(shape) {
  if (shape.tool === "pen") {
    const points = shape.points && shape.points.length ? shape.points : [{ x: shape.x0, y: shape.y0 }];
    const xs = points.map((point) => point.x);
    const ys = points.map((point) => point.y);
    const minX = Math.min(...xs);
    const minY = Math.min(...ys);
    return { x: minX, y: minY, w: Math.max(1, Math.max(...xs) - minX), h: Math.max(1, Math.max(...ys) - minY) };
  }
  if (shape.tool === "number") {
    const radius = shape.radius || 16;
    return { x: shape.x0 - radius, y: shape.y0 - radius, w: radius * 2, h: radius * 2 };
  }
  return {
    x: Math.min(shape.x0, shape.x1),
    y: Math.min(shape.y0, shape.y1),
    w: Math.max(1, Math.abs(shape.x1 - shape.x0)),
    h: Math.max(1, Math.abs(shape.y1 - shape.y0)),
  };
}
function imageEditOutline(context, shape) {
  if (!shape) return;
  const bounds = imageEditBounds(shape);
  context.save();
  context.strokeStyle = "#a5b4fc";
  context.lineWidth = Math.max(1, imageEditScale(context) * 1.5);
  context.setLineDash([6, 4]);
  context.strokeRect(bounds.x - 3, bounds.y - 3, bounds.w + 6, bounds.h + 6);
  context.restore();
}
function imageEditHitTest(point) {
  // The newest mark wins when marks overlap.
  for (let index = imageEdit.shapes.length - 1; index >= 0; index -= 1) {
    const bounds = imageEditBounds(imageEdit.shapes[index]);
    const pad = 4;
    if (
      point.x >= bounds.x - pad &&
      point.x <= bounds.x + bounds.w + pad &&
      point.y >= bounds.y - pad &&
      point.y <= bounds.y + bounds.h + pad
    ) {
      return index;
    }
  }
  return -1;
}
function imageEditMoveShape(shape, dx, dy) {
  shape.x0 += dx;
  shape.y0 += dy;
  shape.x1 += dx;
  shape.y1 += dy;
  if (shape.points) {
    shape.points = shape.points.map((point) => ({ x: point.x + dx, y: point.y + dy }));
  }
}
function imageEditDeleteSelected() {
  if (imageEdit.selected < 0) return;
  imageEdit.shapes.splice(imageEdit.selected, 1);
  imageEdit.selected = -1;
  imageEdit.undone = [];
  imageEditRedraw();
  imageEditAnnounce("imageEdit.announceDelete");
}
function imageEditAnnounce(key) {
  $("image-edit-live").textContent = t(key);
}
function imageEditUpdateSize() {
  const canvas = imageEditCanvas();
  $("image-edit-size").textContent = `${canvas.width} × ${canvas.height} px`;
}
function imageEditZoomAnchor() {
  const canvas = imageEditCanvas();
  const viewport = $("image-edit-viewport");
  if (imageEdit.zoom <= IMAGE_EDIT_ZOOM_MIN) return null;
  const canvasRect = canvas.getBoundingClientRect();
  if (!canvasRect.width || !canvasRect.height) return null;
  const viewRect = viewport.getBoundingClientRect();
  const centerX = viewRect.left + viewport.clientWidth / 2;
  const centerY = viewRect.top + viewport.clientHeight / 2;
  return {
    x: Math.min(1, Math.max(0, (centerX - canvasRect.left) / canvasRect.width)),
    y: Math.min(1, Math.max(0, (centerY - canvasRect.top) / canvasRect.height)),
  };
}
function imageEditApplyZoom(anchor = null) {
  const canvas = imageEditCanvas();
  const viewport = $("image-edit-viewport");
  // Measure the picture as the CSS fits it at 1× so every zoom level stays
  // relative to the visible picture, not to its hidden pixel size.
  canvas.style.width = "";
  canvas.style.height = "";
  canvas.style.maxWidth = "";
  canvas.style.maxHeight = "";
  viewport.classList.remove("is-zoomed");
  imageEditSyncZoomInput();
  if (imageEdit.zoom <= IMAGE_EDIT_ZOOM_MIN) {
    viewport.scrollTop = 0;
    viewport.scrollLeft = 0;
    return;
  }
  const baseRect = canvas.getBoundingClientRect();
  const baseWidth = baseRect.width || canvas.width || 1;
  const baseHeight = baseRect.height || canvas.height || 1;
  const width = Math.round(baseWidth * imageEdit.zoom);
  const height = Math.round(baseHeight * imageEdit.zoom);
  canvas.style.width = `${width}px`;
  canvas.style.height = `${height}px`;
  canvas.style.maxWidth = "none";
  canvas.style.maxHeight = "none";
  viewport.classList.add("is-zoomed");
  // Put the same point of the picture back at the center of the viewport.
  const point = anchor || { x: 0.5, y: 0.5 };
  void viewport.scrollWidth;
  viewport.scrollLeft = Math.max(
    0,
    Math.round(point.x * width - viewport.clientWidth / 2),
  );
  viewport.scrollTop = Math.max(
    0,
    Math.round(point.y * height - viewport.clientHeight / 2),
  );
}
function imageEditSyncZoomInput() {
  const input = $("image-edit-zoom");
  if (input) input.value = imageEditFormatZoom(imageEdit.zoom);
}
function imageEditSetZoom(value) {
  const zoom = imageEditNormalizeZoom(value);
  if (zoom === null || zoom === imageEdit.zoom) {
    imageEditSyncZoomInput();
    return;
  }
  const anchor = imageEditZoomAnchor();
  imageEdit.zoom = zoom;
  imageEditApplyZoom(anchor);
  imageEditRedraw();
}
function imageEditStepZoom(direction) {
  const next = imageEditNextZoom(imageEdit.zoom, direction);
  if (next == null) return;
  imageEditSetZoom(next);
}
function imageEditCommitZoomInput() {
  if (!imageEdit.open) return;
  const input = $("image-edit-zoom");
  const raw = input.value.trim();
  if (!raw) {
    imageEditSyncZoomInput();
    return;
  }
  imageEditSetZoom(imageEditNormalizeZoom(raw));
}
async function imageEditCrop(shape) {
  const canvas = imageEditCanvas();
  const x = Math.max(0, Math.round(Math.min(shape.x0, shape.x1)));
  const y = Math.max(0, Math.round(Math.min(shape.y0, shape.y1)));
  const width = Math.min(canvas.width - x, Math.round(Math.abs(shape.x1 - shape.x0)));
  const height = Math.min(canvas.height - y, Math.round(Math.abs(shape.y1 - shape.y0)));
  if (width < 16 || height < 16) return;
  // The crop keeps the marks that were drawn so far, so undo restores the base
  // picture and its marks instead of a second copy of them.
  const full = document.createElement("canvas");
  full.width = canvas.width;
  full.height = canvas.height;
  full.getContext("2d").drawImage(canvas, 0, 0);
  const cropped = document.createElement("canvas");
  cropped.width = width;
  cropped.height = height;
  cropped.getContext("2d").drawImage(full, x, y, width, height, 0, 0, width, height);
  const dataUrl = cropped.toDataURL("image/png");
  const image = await imageEditLoad(dataUrl);
  if (!image) return;
  imageEdit.crops.push({
    baseUrl: imageEdit.baseUrl,
    shapes: imageEdit.shapes,
    width: canvas.width,
    height: canvas.height,
  });
  imageEdit.image = image;
  imageEdit.baseUrl = dataUrl;
  imageEdit.shapes = [];
  imageEdit.undone = [];
  imageEdit.selected = -1;
  imageEdit.zoom = 1;
  canvas.width = width;
  canvas.height = height;
  imageEditApplyZoom();
  imageEditUpdateSize();
  imageEditRedraw();
  imageEditAnnounce("imageEdit.announceCrop");
}
async function imageEditUndoCrop() {
  const entry = imageEdit.crops.pop();
  if (!entry) return;
  const image = await imageEditLoad(entry.baseUrl);
  if (!image) return;
  imageEdit.image = image;
  imageEdit.baseUrl = entry.baseUrl;
  imageEdit.shapes = entry.shapes;
  imageEdit.undone = [];
  imageEdit.selected = -1;
  imageEdit.zoom = 1;
  const canvas = imageEditCanvas();
  canvas.width = entry.width;
  canvas.height = entry.height;
  imageEditApplyZoom();
  imageEditUpdateSize();
  imageEditRedraw();
}
function imageEditDownload() {
  const name = String(imageEdit.attachment?.name || "image").replace(/\.[^.]+$/, "");
  const link = document.createElement("a");
  link.href = imageEditCanvas().toDataURL("image/png");
  link.download = `${name}-edited.png`;
  document.body.appendChild(link);
  link.click();
  link.remove();
}
function imageEditRedraw() {
  const canvas = imageEditCanvas();
  const context = canvas.getContext("2d");
  if (!context) return;
  context.clearRect(0, 0, canvas.width, canvas.height);
  if (imageEdit.image) {
    context.drawImage(imageEdit.image, 0, 0, canvas.width, canvas.height);
  }
  if (!imageEdit.showOriginal) {
    for (const shape of imageEdit.shapes) imageEditPaint(context, shape);
    if (imageEdit.draft) imageEditPaint(context, imageEdit.draft);
    if (imageEdit.selected >= 0) {
      imageEditOutline(context, imageEdit.shapes[imageEdit.selected]);
    }
  }
  $("image-edit-undo").disabled = !imageEdit.shapes.length && !imageEdit.crops.length;
  $("image-edit-redo").disabled = !imageEdit.undone.length;
  $("image-edit-clear").disabled = !imageEdit.shapes.length;
  $("image-edit-zoom-out").disabled = imageEdit.zoom <= IMAGE_EDIT_ZOOM_MIN;
  $("image-edit-zoom-in").disabled = imageEdit.zoom >= IMAGE_EDIT_ZOOM_MAX;
}
function imageEditPoint(event) {
  const canvas = imageEditCanvas();
  const rect = canvas.getBoundingClientRect();
  // The canvas keeps the picture's own pixel size; CSS only scales it down, so
  // the pointer has to be mapped back to that size before drawing.
  const scaleX = canvas.width / (rect.width || canvas.width || 1);
  const scaleY = canvas.height / (rect.height || canvas.height || 1);
  return {
    x: Math.min(canvas.width, Math.max(0, (event.clientX - rect.left) * scaleX)),
    y: Math.min(canvas.height, Math.max(0, (event.clientY - rect.top) * scaleY)),
  };
}
function setImageEditPressed(selector, dataKey, value) {
  document.querySelectorAll(selector).forEach((button) => {
    button.setAttribute(
      "aria-pressed",
      String(button.dataset[dataKey] === String(value)),
    );
  });
}
function imageEditStartPan(clientX, clientY, pointerId, mode) {
  const viewport = $("image-edit-viewport");
  imageEdit.draft = null;
  imageEdit.move = null;
  imageEdit.touchAction = null;
  imageEdit.pan = {
    mode,
    pointerId,
    x: clientX,
    y: clientY,
    left: viewport.scrollLeft,
    top: viewport.scrollTop,
  };
  if (mode === "pointer") imageEditCanvas().classList.add("is-panning");
}
function imageEditEndPan() {
  imageEdit.pan = null;
  imageEditCanvas().classList.remove("is-panning");
}
function setImageEditTool(tool) {
  imageEdit.tool = tool;
  imageEdit.move = null;
  if (tool !== "select") imageEdit.selected = -1;
  imageEditCanvas().dataset.tool = imageEdit.tool;
  setImageEditPressed("[data-image-tool]", "imageTool", imageEdit.tool);
  $("image-edit-text-row").hidden = imageEdit.tool !== "text";
  if (imageEdit.tool === "text") $("image-edit-text").focus();
  if (imageEdit.open) {
    imageEditAnnounce(`imageEdit.${imageEdit.tool}`);
    imageEditRedraw();
  }
}
function undoImageEdit() {
  const shape = imageEdit.shapes.pop();
  if (shape) {
    imageEdit.undone.push(shape);
    imageEdit.selected = -1;
    imageEditRedraw();
    return;
  }
  void imageEditUndoCrop();
}
function redoImageEdit() {
  const shape = imageEdit.undone.pop();
  if (!shape) return;
  imageEdit.shapes.push(shape);
  imageEditRedraw();
}
function setImageEditColor(color) {
  imageEdit.color = color;
  setImageEditPressed("[data-image-color]", "imageColor", imageEdit.color);
}
function setImageEditWidth(width) {
  imageEdit.width = width;
  setImageEditPressed("[data-image-width]", "imageWidth", imageEdit.width);
}
function closeImageEditor() {
  imageEdit.session += 1;
  imageEdit.open = false;
  imageEdit.draft = null;
  imageEdit.move = null;
  imageEdit.touchAction = null;
  imageEditEndPan();
  imageEdit.image = null;
  imageEdit.attachment = null;
  imageEditTouch.clear();
  $("image-edit-modal").classList.remove("open");
  const opener = imageEdit.opener;
  imageEdit.opener = null;
  if (opener && opener.isConnected && typeof opener.focus === "function") {
    opener.focus();
  }
}
async function openImageEditor(
  attachment = getPendingAttachment(),
  source = "pending",
) {
  if (!attachment || attachmentKind(attachment) !== "image") return;
  const session = ++imageEdit.session;
  const opener = document.activeElement;
  const dataUrl = imageEditSourceUrl(attachment);
  const image = dataUrl ? await imageEditLoad(dataUrl) : null;
  if (!image || session !== imageEdit.session) return;
  imageEdit.opener = opener;
  imageEdit.image = image;
  imageEdit.attachment = attachment;
  imageEdit.source = source;
  imageEdit.baseUrl = dataUrl;
  imageEdit.shapes = [];
  imageEdit.undone = [];
  imageEdit.crops = [];
  imageEdit.draft = null;
  imageEdit.move = null;
  imageEdit.touchAction = null;
  imageEditEndPan();
  imageEditTouch.clear();
  imageEdit.selected = -1;
  imageEdit.zoom = 1;
  imageEdit.showOriginal = false;
  $("image-edit-compare").setAttribute("aria-pressed", "false");
  const canvas = imageEditCanvas();
  const naturalWidth = image.naturalWidth || 1;
  const naturalHeight = image.naturalHeight || 1;
  // A very large photo is scaled once on open, so drawing stays responsive and
  // the edited copy still fits the attachment size limit.
  const scale = Math.min(
    1,
    IMAGE_EDIT_MAX_SIDE / Math.max(naturalWidth, naturalHeight),
  );
  canvas.width = Math.max(1, Math.round(naturalWidth * scale));
  canvas.height = Math.max(1, Math.round(naturalHeight * scale));
  $("image-edit-text").value = "";
  $("image-edit-caption").value = "";
  // Show the modal first so the zoom code can measure the fitted picture.
  $("image-edit-modal").classList.add("open");
  imageEdit.open = true;
  imageEditApplyZoom();
  imageEditUpdateSize();
  setImageEditTool(imageEdit.tool);
  imageEditRedraw();
  $("image-edit-modal").querySelector("[data-image-tool]").focus();
}
// PNG keeps text crisp; JPEG keeps a large screenshot under the size limit.
function imageEditExport(canvas, asPng) {
  const dataUrl = asPng
    ? canvas.toDataURL("image/png")
    : canvas.toDataURL("image/jpeg", 0.92);
  const encoded = dataUrl.split(",")[1] || "";
  return { dataUrl, encoded, size: Math.round((encoded.length * 3) / 4) };
}
async function applyImageEdit() {
  const session = imageEdit.session;
  const attachment = imageEdit.attachment;
  const source = imageEdit.source;
  if (!attachment || (source === "pending" && attachment !== getPendingAttachment())) {
    closeImageEditor();
    return;
  }
  const canvas = imageEditCanvas();
  const hasImageChanges = Boolean(imageEdit.shapes.length || imageEdit.crops.length);
  let edited;
  if (!hasImageChanges && attachment.data) {
    // Opening the editor and applying without drawing or cropping must not
    // silently recompress the user's file. Keep the exact original bytes.
    const thumbnail =
      attachment.thumbnail ||
      (await imageThumbnail(imageEditSourceUrl(attachment)));
    if (
      !imageEdit.open ||
      imageEdit.session !== session ||
      (source === "pending" && attachment !== getPendingAttachment())
    ) {
      return;
    }
    edited = {
      name: attachment.name,
      mime_type: attachment.mime_type,
      data: attachment.data,
      size: attachment.size,
      thumbnail,
    };
  } else {
    const preferPng = /png/i.test(attachment.mime_type || "");
    let output = imageEditExport(canvas, preferPng);
    if (preferPng && output.size > attachmentMaxBytes) {
      output = imageEditExport(canvas, false);
    }
    if (!output.encoded || output.size > attachmentMaxBytes) {
      showNotice(t("attachment.tooLarge", { size: attachmentMaxMb }), true);
      return;
    }
    edited = {
      name: attachment.name,
      mime_type: output.dataUrl.startsWith("data:image/png")
        ? "image/png"
        : "image/jpeg",
      data: output.encoded,
      size: output.size,
      thumbnail: await imageThumbnail(output.dataUrl),
    };
  }
  if (
    !imageEdit.open ||
    imageEdit.session !== session ||
    (source === "pending" && attachment !== getPendingAttachment())
  ) {
    return;
  }
  const caption = $("image-edit-caption").value.trim();
  if (source === "pending") {
    attachment.data = edited.data;
    attachment.size = edited.size;
    attachment.mime_type = edited.mime_type;
    if (edited.thumbnail) attachment.thumbnail = edited.thumbnail;
  } else {
    // A picture that was already sent comes back as a new attachment, so the
    // saved conversation keeps the version the model answered.
    setPendingAttachment(edited);
    setAttachmentNotice("", null);
  }
  closeImageEditor();
  updateAttachmentChip();
  if (caption) {
    const input = $("input");
    const text = input.value.trim();
    input.value = text ? `${text} ${caption}` : caption;
    input.dispatchEvent(new Event("input", { bubbles: true }));
  }
  $("input").focus();
}
$("attachment-thumb").addEventListener("click", () => void openImageEditor());
$("attachment-thumb").addEventListener("keydown", (event) => {
  if (event.key !== "Enter" && event.key !== " ") return;
  event.preventDefault();
  void openImageEditor();
});
function imageEditAddText(x, y) {
  const input = $("image-edit-text");
  const text = input.value.trim();
  // With an empty box a click on the picture only asks for the words.
  if (!text) {
    input.focus();
    return;
  }
  imageEdit.shapes.push({
    tool: "text",
    color: imageEdit.color,
    width: imageEdit.width,
    x0: x,
    y0: y,
    text,
  });
  imageEdit.undone = [];
  imageEditRedraw();
}
function imageEditStartMove(index, point) {
  const shape = imageEdit.shapes[index];
  imageEdit.move = {
    index,
    from: point,
    x0: shape.x0,
    y0: shape.y0,
    x1: shape.x1,
    y1: shape.y1,
    points: shape.points ? shape.points.map((item) => ({ ...item })) : null,
  };
}
function imageEditDragMove(point) {
  const move = imageEdit.move;
  const shape = imageEdit.shapes[move.index];
  const dx = point.x - move.from.x;
  const dy = point.y - move.from.y;
  shape.x0 = move.x0 + dx;
  shape.y0 = move.y0 + dy;
  shape.x1 = move.x1 + dx;
  shape.y1 = move.y1 + dy;
  if (shape.points && move.points) {
    shape.points = move.points.map((item) => ({
      x: item.x + dx,
      y: item.y + dy,
    }));
  }
  imageEditRedraw();
}
function imageEditAddNumber(point) {
  const context = imageEditCanvas().getContext("2d");
  const scale = context ? imageEditScale(context) : 1;
  const n =
    imageEdit.shapes.reduce(
      (max, shape) => (shape.tool === "number" ? Math.max(max, shape.n) : max),
      0,
    ) + 1;
  imageEdit.shapes.push({
    tool: "number",
    color: imageEdit.color,
    width: imageEdit.width,
    n,
    radius: Math.max(12, Math.round(14 * scale)),
    x0: point.x,
    y0: point.y,
    x1: point.x,
    y1: point.y,
  });
  imageEdit.undone = [];
  imageEditRedraw();
}
function imageEditRebaseTouchPan() {
  if (imageEdit.pan?.mode !== "touch" || imageEditTouch.size < 2) return;
  const points = [...imageEditTouch.values()];
  const viewport = $("image-edit-viewport");
  imageEdit.pan.x = (points[0].x + points[1].x) / 2;
  imageEdit.pan.y = (points[0].y + points[1].y) / 2;
  imageEdit.pan.left = viewport.scrollLeft;
  imageEdit.pan.top = viewport.scrollTop;
}
imageEditCanvas().addEventListener("pointerdown", (event) => {
  if (!imageEdit.open || !imageEdit.image || imageEdit.showOriginal) return;
  event.preventDefault();
  if (event.pointerType === "touch") {
    imageEditTouch.set(event.pointerId, { x: event.clientX, y: event.clientY });
    if (imageEditTouch.size >= 2 && imageEdit.zoom > IMAGE_EDIT_ZOOMS[0]) {
      // Two fingers pan the zoomed picture instead of drawing with both.
      const [first, second] = [...imageEditTouch.values()];
      imageEditStartPan(
        (first.x + second.x) / 2,
        (first.y + second.y) / 2,
        null,
        "touch",
      );
      imageEditTouch.forEach((_, id) =>
        imageEditCanvas().setPointerCapture?.(id),
      );
      imageEditRedraw();
      return;
    }
    if (
      imageEditTouch.size === 1 &&
      (imageEdit.tool === "text" || imageEdit.tool === "number")
    ) {
      imageEdit.touchAction = {
        pointerId: event.pointerId,
        tool: imageEdit.tool,
        point: imageEditPoint(event),
      };
      return;
    }
  }
  // The hand tool pans with the main button, and the middle mouse button pans
  // from any drawing tool so the pointer does not have to switch tools.
  if (imageEdit.tool === "pan" || event.button === 1) {
    if (event.button === 0 || event.button === 1) {
      imageEditStartPan(event.clientX, event.clientY, event.pointerId, "pointer");
      imageEditCanvas().setPointerCapture?.(event.pointerId);
    }
    return;
  }
  const point = imageEditPoint(event);
  if (imageEdit.tool === "select") {
    const index = imageEditHitTest(point);
    imageEdit.selected = index;
    imageEdit.move = null;
    if (index >= 0) imageEditStartMove(index, point);
    imageEditCanvas().setPointerCapture?.(event.pointerId);
    imageEditRedraw();
    return;
  }
  if (imageEdit.tool === "text") {
    imageEditAddText(point.x, point.y);
    return;
  }
  if (imageEdit.tool === "number") {
    imageEditAddNumber(point);
    return;
  }
  imageEdit.draft = {
    tool: imageEdit.tool,
    color: imageEdit.color,
    width: imageEdit.width,
    x0: point.x,
    y0: point.y,
    x1: point.x,
    y1: point.y,
    points: [point],
  };
  imageEditCanvas().setPointerCapture?.(event.pointerId);
  imageEditRedraw();
});
imageEditCanvas().addEventListener("pointermove", (event) => {
  if (event.pointerType === "touch" && imageEditTouch.has(event.pointerId)) {
    imageEditTouch.set(event.pointerId, { x: event.clientX, y: event.clientY });
    if (imageEdit.pan?.mode === "touch") {
      const points = [...imageEditTouch.values()];
      if (points.length >= 2) {
        const viewport = $("image-edit-viewport");
        const centerX = (points[0].x + points[1].x) / 2;
        const centerY = (points[0].y + points[1].y) / 2;
        viewport.scrollLeft = imageEdit.pan.left - (centerX - imageEdit.pan.x);
        viewport.scrollTop = imageEdit.pan.top - (centerY - imageEdit.pan.y);
      }
      return;
    }
    if (imageEditTouch.size >= 2) return;
  }
  if (imageEdit.pan?.mode === "pointer") {
    if (event.pointerId !== imageEdit.pan.pointerId) return;
    const viewport = $("image-edit-viewport");
    viewport.scrollLeft = imageEdit.pan.left - (event.clientX - imageEdit.pan.x);
    viewport.scrollTop = imageEdit.pan.top - (event.clientY - imageEdit.pan.y);
    return;
  }
  const point = imageEditPoint(event);
  if (imageEdit.move) {
    imageEditDragMove(point);
    return;
  }
  if (!imageEdit.draft) return;
  imageEdit.draft.x1 = point.x;
  imageEdit.draft.y1 = point.y;
  imageEdit.draft.points.push(point);
  imageEditRedraw();
});
function finishImageEditStroke(event) {
  if (event.pointerType === "touch") {
    imageEditTouch.delete(event.pointerId);
  }
  if (imageEditCanvas().hasPointerCapture?.(event.pointerId)) {
    imageEditCanvas().releasePointerCapture(event.pointerId);
  }
  if (imageEdit.pan) {
    if (imageEdit.pan.mode === "touch") {
      if (imageEditTouch.size < 2) imageEditEndPan();
      else imageEditRebaseTouchPan();
    } else if (imageEdit.pan.pointerId === event.pointerId) {
      imageEditEndPan();
    }
    return;
  }
  const touchAction = imageEdit.touchAction;
  imageEdit.touchAction = null;
  if (
    event.pointerType === "touch" &&
    event.type === "pointerup" &&
    touchAction?.pointerId === event.pointerId
  ) {
    if (touchAction.tool === "text") imageEditAddText(touchAction.point.x, touchAction.point.y);
    else if (touchAction.tool === "number") imageEditAddNumber(touchAction.point);
    return;
  }
  if (imageEdit.move) {
    imageEdit.move = null;
    return;
  }
  const shape = imageEdit.draft;
  if (!shape) return;
  imageEdit.draft = null;
  // A tap that never moved is not a mark; a pen stroke needs a few points.
  const moved =
    Math.abs(shape.x1 - shape.x0) >= 4 || Math.abs(shape.y1 - shape.y0) >= 4;
  if (shape.tool === "crop") {
    if (moved) void imageEditCrop(shape);
    else imageEditRedraw();
    return;
  }
  const drew = shape.tool === "pen" ? shape.points.length > 2 : moved;
  if (drew) imageEdit.shapes.push(shape);
  imageEdit.undone = [];
  imageEditRedraw();
}
imageEditCanvas().addEventListener("pointerup", finishImageEditStroke);
imageEditCanvas().addEventListener("pointercancel", finishImageEditStroke);
document.querySelectorAll("[data-image-tool]").forEach((button) => {
  button.addEventListener("click", () =>
    setImageEditTool(button.dataset.imageTool),
  );
});
document.querySelectorAll("[data-image-color]").forEach((button) => {
  button.addEventListener("click", () =>
    setImageEditColor(button.dataset.imageColor),
  );
});
document.querySelectorAll("[data-image-width]").forEach((button) => {
  button.addEventListener("click", () =>
    setImageEditWidth(Number(button.dataset.imageWidth)),
  );
});
$("image-edit-undo").addEventListener("click", undoImageEdit);
$("image-edit-redo").addEventListener("click", redoImageEdit);
$("image-edit-clear").addEventListener("click", () => {
  imageEdit.shapes = [];
  imageEdit.undone = [];
  imageEdit.selected = -1;
  imageEditRedraw();
});
$("image-edit-zoom-out").addEventListener("click", () => imageEditStepZoom(-1));
$("image-edit-zoom-in").addEventListener("click", () => imageEditStepZoom(1));
$("image-edit-zoom").addEventListener("change", imageEditCommitZoomInput);
$("image-edit-zoom").addEventListener("blur", imageEditCommitZoomInput);
$("image-edit-zoom").addEventListener("keydown", (event) => {
  if (event.key !== "Enter") return;
  event.preventDefault();
  imageEditCommitZoomInput();
  event.currentTarget.blur();
});
// Refit the picture when its space changes size, such as on screen rotation.
let imageEditResizeFrame = 0;
function imageEditRefit() {
  if (!imageEdit.open || !imageEdit.image || imageEditResizeFrame) return;
  imageEditResizeFrame = requestAnimationFrame(() => {
    imageEditResizeFrame = 0;
    if (!imageEdit.open || !imageEdit.image) return;
    imageEditApplyZoom(
      imageEdit.zoom > IMAGE_EDIT_ZOOM_MIN ? imageEditZoomAnchor() : null,
    );
  });
}
if (typeof ResizeObserver === "function") {
  new ResizeObserver(imageEditRefit).observe($("image-edit-viewport"));
} else {
  window.addEventListener("resize", imageEditRefit);
}
// Ctrl+wheel is a trackpad pinch on most browsers.
$("image-edit-viewport").addEventListener(
  "wheel",
  (event) => {
    if (!imageEdit.open || !event.ctrlKey) return;
    event.preventDefault();
    imageEditStepZoom(event.deltaY < 0 ? 1 : -1);
  },
  { passive: false },
);
$("image-edit-compare").addEventListener("click", () => {
  imageEdit.showOriginal = !imageEdit.showOriginal;
  $("image-edit-compare").setAttribute(
    "aria-pressed",
    String(imageEdit.showOriginal),
  );
  imageEditRedraw();
});
$("image-edit-download").addEventListener("click", imageEditDownload);
$("image-edit-apply").addEventListener("click", () => void applyImageEdit());
$("image-edit-cancel").addEventListener("click", closeImageEditor);
$("image-edit-modal").addEventListener("click", (event) => {
  if (event.target === $("image-edit-modal")) closeImageEditor();
});
// Icon-only controls show the same name on hover as their accessible label.
document
  .querySelectorAll("#image-edit-modal button[data-i18n-aria-label]")
  .forEach((button) => {
    if (!button.dataset.i18nTitle) {
      button.dataset.i18nTitle = button.dataset.i18nAriaLabel;
    }
    if (!button.title) {
      button.title = button.getAttribute("aria-label") || "";
    }
  });
// Shortcut keys act only while the editor is open, and never while the user
// types in the text or caption box.
document.addEventListener("keydown", (event) => {
  if (!imageEdit.open) return;
  const target = event.target;
  if (target && (target.tagName === "INPUT" || target.tagName === "TEXTAREA")) {
    return;
  }
  const key = event.key.toLowerCase();
  const tools = {
    v: "select",
    p: "pen",
    c: "circle",
    r: "rect",
    a: "arrow",
    h: "highlight",
    t: "text",
    n: "number",
    b: "blur",
    x: "crop",
    m: "pan",
  };
  if (!event.ctrlKey && !event.metaKey && tools[key]) {
    event.preventDefault();
    setImageEditTool(tools[key]);
    return;
  }
  if ((event.ctrlKey || event.metaKey) && key === "z") {
    event.preventDefault();
    if (event.shiftKey) redoImageEdit();
    else undoImageEdit();
    return;
  }
  if ((event.ctrlKey || event.metaKey) && key === "y") {
    event.preventDefault();
    redoImageEdit();
    return;
  }
  if ((event.key === "Delete" || event.key === "Backspace") && imageEdit.selected >= 0) {
    event.preventDefault();
    imageEditDeleteSelected();
    return;
  }
  if (event.key.startsWith("Arrow") && imageEdit.selected >= 0) {
    event.preventDefault();
    const step = event.shiftKey ? 10 : 1;
    const dx =
      event.key === "ArrowLeft" ? -step : event.key === "ArrowRight" ? step : 0;
    const dy =
      event.key === "ArrowUp" ? -step : event.key === "ArrowDown" ? step : 0;
    imageEditMoveShape(imageEdit.shapes[imageEdit.selected], dx, dy);
    imageEditRedraw();
  }
});
// Escape closes the editor before any page-level shortcut sees the key.
document.addEventListener(
  "keydown",
  (event) => {
    if (event.key !== "Escape" || !imageEdit.open) return;
    event.preventDefault();
    event.stopPropagation();
    closeImageEditor();
  },
  true,
);
function imageThumbnail(dataUrl, maxSide = 320) {
  // A small JPEG keeps the chat light and fits in the conversation history,
  // unlike the full base64 image which is never written to disk.
  return new Promise((resolve) => {
    const image = new Image();
    image.onload = () => {
      try {
        const width = image.naturalWidth || 1;
        const height = image.naturalHeight || 1;
        const scale = Math.min(1, maxSide / Math.max(width, height));
        const canvas = document.createElement("canvas");
        canvas.width = Math.max(1, Math.round(width * scale));
        canvas.height = Math.max(1, Math.round(height * scale));
        const context = canvas.getContext("2d");
        if (!context) return resolve("");
        context.drawImage(image, 0, 0, canvas.width, canvas.height);
        resolve(canvas.toDataURL("image/jpeg", 0.72));
      } catch (error) {
        resolve("");
      }
    };
    image.onerror = () => resolve("");
    image.src = dataUrl;
  });
}
  return { imageThumbnail, openImageEditor };
}
