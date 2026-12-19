/** Look up a page element by its id. */
export const $ = (id) => document.getElementById(id);

/** Escape text before placing it in an HTML string. */
export function escapeHtml(value) {
  return String(value).replace(
    /[&<>\'"]/g,
    (character) =>
      ({
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        "'": "&#39;",
        '\"': "&quot;",
      })[character],
  );
}
