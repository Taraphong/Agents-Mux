import fs from "node:fs";
import path from "node:path";
import vm from "node:vm";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../..");
const failures = [];

function pageMarkup(page) {
  const pageRoot = path.join(root, "templates", page);
  const files = [path.join(pageRoot, `${page}.html`)];
  const partialRoot = path.join(pageRoot, "partials");
  if (fs.existsSync(partialRoot)) {
    files.push(
      ...fs.readdirSync(partialRoot)
        .filter((file) => file.endsWith(".html"))
        .sort()
        .map((file) => path.join(partialRoot, file)),
    );
  }
  return files.map((file) => fs.readFileSync(file, "utf8")).join("\n");
}

function dictionaryFrom(source, name) {
  const marker = `const ${name} = {`;
  const start = source.indexOf(marker);
  if (start < 0) throw new Error(`Could not find ${name}`);
  const objectStart = source.indexOf("{", start);
  const objectEnd = source.indexOf("\n};", objectStart);
  if (objectEnd < 0) throw new Error(`Could not find the end of ${name}`);
  return vm.runInNewContext(`(${source.slice(objectStart, objectEnd + 2)})`);
}

function checkPage(page, dictionaryFile, dictionaryName, scriptFiles) {
  const dictionaryPath = path.join(root, dictionaryFile);
  const dictionary = dictionaryFrom(
    fs.readFileSync(dictionaryPath, "utf8"),
    dictionaryName,
  );
  const th = new Set(Object.keys(dictionary.th || {}));
  const en = new Set(Object.keys(dictionary.en || {}));
  for (const key of th) if (!en.has(key)) failures.push(`${page}: English is missing ${key}`);
  for (const key of en) if (!th.has(key)) failures.push(`${page}: Thai is missing ${key}`);

  const html = pageMarkup(page);
  const used = new Set();
  for (const match of html.matchAll(/data-i18n(?:-placeholder|-title|-aria-label)?="([^"]+)"/g)) {
    used.add(match[1]);
  }
  const sourceFiles = scriptFiles.map((file) => fs.readFileSync(path.join(root, file), "utf8"));
  for (const source of sourceFiles) {
    for (const match of source.matchAll(/\bt\(\s*["']([^"']+)["']/g)) used.add(match[1]);
    for (const match of source.matchAll(/descKey:\s*["']([^"']+)["']/g)) used.add(match[1]);
  }
  for (const key of used) {
    if (!th.has(key) || !en.has(key)) failures.push(`${page}: used key is missing in a dictionary: ${key}`);
  }

  if (page === "index") {
    // These are the dynamic key families used by view names, attachment types,
    // and the Gemini capability groups. Keep this list in sync with their enums.
    for (const key of [
      ...["usage", "settings", "schedule", "eval", "memory", "logs", "about"].map((view) => `page.${view}`),
      ...["image", "audio", "video", "pdf", "code", "text", "file"].map((kind) => `attachment.kind${kind[0].toUpperCase()}${kind.slice(1)}`),
      ...["multimodal", "live", "decisions", "agents", "other"].map((group) => `gemini.group.${group}`),
    ]) {
      if (!th.has(key) || !en.has(key)) failures.push(`${page}: dynamic key is missing in a dictionary: ${key}`);
    }
  }

  console.log(`${page}: ${th.size} Thai / ${en.size} English keys, ${used.size} static keys checked`);
}

checkPage("index", "templates/index/modules/i18n-dictionary.js", "I18N", [
  ...fs.readdirSync(path.join(root, "templates/index/modules"))
    .filter((file) => file.endsWith(".js"))
    .map((file) => `templates/index/modules/${file}`),
  "templates/index/index.js",
]);
checkPage("pair", "templates/pair/pair.js", "STRINGS", ["templates/pair/pair.js"]);

if (failures.length) {
  console.error(failures.map((failure) => `- ${failure}`).join("\n"));
  process.exitCode = 1;
} else {
  console.log("i18n keys are complete in both languages.");
}
