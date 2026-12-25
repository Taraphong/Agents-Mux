export const IMAGE_EDIT_ZOOM_MIN = 1;
export const IMAGE_EDIT_ZOOM_MAX = 8;
export const IMAGE_EDIT_ZOOMS = [1, 2, 4, 8];

/** @param {string|number|null|undefined} value @returns {number|null} */
export function imageEditNormalizeZoom(value) {
  if (value === null || value === undefined || value === "") return null;
  const number = Number(value);
  if (!Number.isFinite(number)) return null;
  return Math.min(
    IMAGE_EDIT_ZOOM_MAX,
    Math.max(IMAGE_EDIT_ZOOM_MIN, Math.round(number * 10) / 10),
  );
}

/** @param {number} zoom @returns {string} */
export function imageEditFormatZoom(zoom) {
  return String(Math.round(zoom * 10) / 10);
}

/** @param {number} current @param {number} direction @returns {number|null} */
export function imageEditNextZoom(current, direction) {
  return direction > 0
    ? IMAGE_EDIT_ZOOMS.find((level) => level > current + 0.001) ?? null
    : [...IMAGE_EDIT_ZOOMS]
        .reverse()
        .find((level) => level < current - 0.001) ?? null;
}
