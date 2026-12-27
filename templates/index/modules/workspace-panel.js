// @ts-nocheck
// Right sidebar: project file browser and git changed-file controls.
export function installWorkspacePanel({ $, t, escapeHtml, showNotice }) {
  const appRoot = document.querySelector(".app");
  const storageKey = "ai-control-center-workspace-panel-open";
  const widthStorageKey = "ai-control-center-workspace-panel-width";
  const gitFolderStorageKey = "ai-control-center-workspace-git-folder";
  const PANEL_MIN_WIDTH = 240;
  const PANEL_MAX_WIDTH = 560;
  const PANEL_DEFAULT_WIDTH = 310;
  const DEFAULT_PATH = "workspace";
  const storedOpen = localStorage.getItem(storageKey);
  const state = {
    open:
      storedOpen === null
        ? window.matchMedia("(min-width: 1101px)").matches
        : storedOpen !== "0",
    tab: "files",
    path: DEFAULT_PATH,
    parent: "",
    entries: null,
    filesLoading: false,
    filesError: "",
    filesToken: 0,
    searchQuery: "",
    searchEntries: null,
    searchTruncated: false,
    searchLoading: false,
    searchError: "",
    searchToken: 0,
    filePath: "",
    fileContent: "",
    fileBinary: false,
    fileTruncated: false,
    fileLoading: false,
    fileError: "",
    gitFolder: localStorage.getItem(gitFolderStorageKey) || "",
    gitRepos: [],
    gitFolders: [],
    gitReposToken: 0,
    gitReposLoading: false,
    gitReposError: "",
    git: null,
    gitLoading: false,
    gitError: "",
    gitToken: 0,
    branches: null,
    branchesLoading: false,
    branchesError: "",
    branchesToken: 0,
    branchSwitchBusy: false,
    selectedPath: "",
    selectedStaged: false,
    diff: "",
    diffPath: "",
    diffToken: 0,
    diffLoading: false,
    diffError: "",
    busy: false,
  };

  function formatSize(bytes) {
    const value = Number(bytes);
    if (!Number.isFinite(value) || value < 0) return "";
    if (value < 1024) return `${value} B`;
    if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
    return `${(value / (1024 * 1024)).toFixed(1)} MB`;
  }

  async function apiJson(url, options) {
    let response;
    try {
      response = await fetch(url, options);
    } catch (error) {
      throw new Error(t("workspace.requestError"));
    }
    let data = {};
    try {
      data = await response.json();
    } catch (error) {
      data = {};
    }
    if (!response.ok) {
      const error = new Error(data.error || t("workspace.requestError"));
      error.status = response.status;
      throw error;
    }
    return data;
  }

  function applyOpen(open, { persist = true } = {}) {
    state.open = Boolean(open);
    appRoot.classList.toggle("workspace-panel-open", state.open);
    if (persist) {
      localStorage.setItem(storageKey, state.open ? "1" : "0");
    }
    $("workspace-open").hidden = state.open;
    const backdrop = $("workspace-backdrop");
    if (backdrop) backdrop.hidden = !state.open;
    if (state.open) {
      refreshActiveTab();
      if (state.tab === "files") void loadGitStatus();
    }
  }

  const workspaceResizer = $("workspace-resizer");
  let panelWidth = PANEL_DEFAULT_WIDTH;
  function panelMaxWidth() {
    return Math.max(
      PANEL_MIN_WIDTH,
      Math.min(PANEL_MAX_WIDTH, window.innerWidth - 480),
    );
  }
  function clampPanelWidth(width) {
    const value = Number(width);
    if (!Number.isFinite(value)) return PANEL_DEFAULT_WIDTH;
    return Math.round(
      Math.min(Math.max(value, PANEL_MIN_WIDTH), panelMaxWidth()),
    );
  }
  function applyPanelWidth(width, persist = false) {
    panelWidth = clampPanelWidth(width);
    appRoot.style.setProperty("--workspace-panel-width", `${panelWidth}px`);
    if (workspaceResizer) {
      workspaceResizer.setAttribute("aria-valuenow", String(panelWidth));
      workspaceResizer.setAttribute("aria-valuemax", String(panelMaxWidth()));
    }
    if (persist) {
      localStorage.setItem(widthStorageKey, String(panelWidth));
    }
    return panelWidth;
  }
  applyPanelWidth(
    localStorage.getItem(widthStorageKey) ?? PANEL_DEFAULT_WIDTH,
  );
  if (workspaceResizer) {
    let panelDrag = null;
    workspaceResizer.addEventListener("pointerdown", (event) => {
      if (event.button !== 0 || !state.open) return;
      panelDrag = {
        pointerId: event.pointerId,
        startX: event.clientX,
        startWidth: panelWidth,
      };
      appRoot.classList.add("workspace-resizing");
      document.body.classList.add("workspace-resizing");
      try {
        workspaceResizer.setPointerCapture(event.pointerId);
      } catch {
        // Synthetic pointers and older engines cannot capture.
      }
      event.preventDefault();
    });
    workspaceResizer.addEventListener("pointermove", (event) => {
      if (!panelDrag || event.pointerId !== panelDrag.pointerId) return;
      applyPanelWidth(panelDrag.startWidth + (panelDrag.startX - event.clientX));
    });
    function finishPanelDrag(event) {
      if (!panelDrag || event.pointerId !== panelDrag.pointerId) return;
      panelDrag = null;
      appRoot.classList.remove("workspace-resizing");
      document.body.classList.remove("workspace-resizing");
      if (workspaceResizer.hasPointerCapture?.(event.pointerId)) {
        workspaceResizer.releasePointerCapture(event.pointerId);
      }
      applyPanelWidth(panelWidth, true);
    }
    workspaceResizer.addEventListener("pointerup", finishPanelDrag);
    workspaceResizer.addEventListener("pointercancel", finishPanelDrag);
    workspaceResizer.addEventListener("dblclick", () => {
      applyPanelWidth(PANEL_DEFAULT_WIDTH, true);
    });
    workspaceResizer.addEventListener("keydown", (event) => {
      const step = event.shiftKey ? 48 : 16;
      if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
        event.preventDefault();
        applyPanelWidth(
          panelWidth + (event.key === "ArrowLeft" ? step : -step),
          true,
        );
      } else if (event.key === "Home") {
        event.preventDefault();
        applyPanelWidth(PANEL_DEFAULT_WIDTH, true);
      } else if (event.key === "End") {
        event.preventDefault();
        applyPanelWidth(panelMaxWidth(), true);
      }
    });
  }
  function installPaneListResizer({
    list,
    resizer,
    pane,
    tab,
    heightKey,
    minHeight,
    maxHeightLimit,
    defaultHeight,
    compactDefaultHeight,
    reserve,
    compactReserve,
    resizingClass,
  }) {
    function defaultForViewport() {
      return window.innerWidth <= 700 && compactDefaultHeight
        ? compactDefaultHeight
        : defaultHeight;
    }
    function reserveForViewport() {
      return window.innerWidth <= 700 && compactReserve
        ? compactReserve
        : reserve;
    }
    let height = defaultForViewport();
    function maxHeight() {
      const paneHeight = pane ? pane.getBoundingClientRect().height : 0;
      if (!paneHeight) return maxHeightLimit;
      return Math.max(
        minHeight,
        Math.min(maxHeightLimit, paneHeight - reserveForViewport()),
      );
    }
    function apply(nextHeight, persist = false) {
      const value = Number(nextHeight);
      const base = Number.isFinite(value) ? value : defaultForViewport();
      height = Math.round(Math.min(Math.max(base, minHeight), maxHeight()));
      if (list) list.style.height = `${height}px`;
      if (resizer) {
        resizer.setAttribute("aria-valuemin", String(minHeight));
        resizer.setAttribute("aria-valuenow", String(height));
        resizer.setAttribute("aria-valuemax", String(maxHeight()));
      }
      if (persist) {
        localStorage.setItem(heightKey, String(height));
      }
      return height;
    }
    apply(localStorage.getItem(heightKey) ?? defaultForViewport());
    if (resizer && list) {
      let drag = null;
      resizer.addEventListener("pointerdown", (event) => {
        if (event.button !== 0 || state.tab !== tab) return;
        drag = {
          pointerId: event.pointerId,
          startY: event.clientY,
          startHeight: height,
        };
        appRoot.classList.add(resizingClass);
        document.body.classList.add(resizingClass);
        try {
          resizer.setPointerCapture(event.pointerId);
        } catch {
          // Synthetic pointers and older engines cannot capture.
        }
        event.preventDefault();
      });
      resizer.addEventListener("pointermove", (event) => {
        if (!drag || event.pointerId !== drag.pointerId) return;
        apply(drag.startHeight + (event.clientY - drag.startY));
      });
      function finishDrag(event) {
        if (!drag || event.pointerId !== drag.pointerId) return;
        drag = null;
        appRoot.classList.remove(resizingClass);
        document.body.classList.remove(resizingClass);
        if (resizer.hasPointerCapture?.(event.pointerId)) {
          resizer.releasePointerCapture(event.pointerId);
        }
        apply(height, true);
      }
      resizer.addEventListener("pointerup", finishDrag);
      resizer.addEventListener("pointercancel", finishDrag);
      resizer.addEventListener("dblclick", () => {
        apply(defaultForViewport(), true);
      });
      resizer.addEventListener("keydown", (event) => {
        if (state.tab !== tab) return;
        const step = event.shiftKey ? 48 : 16;
        if (event.key === "ArrowDown" || event.key === "ArrowUp") {
          event.preventDefault();
          apply(height + (event.key === "ArrowDown" ? step : -step), true);
        } else if (event.key === "Home") {
          event.preventDefault();
          apply(defaultForViewport(), true);
        } else if (event.key === "End") {
          event.preventDefault();
          apply(maxHeight(), true);
        }
      });
    }
    return { apply, getHeight: () => height };
  }

  const gitListState = installPaneListResizer({
    list: $("workspace-git-list"),
    resizer: $("workspace-git-resizer"),
    pane: $("workspace-git-pane"),
    tab: "git",
    heightKey: "ai-control-center-workspace-git-list-height",
    minHeight: 80,
    maxHeightLimit: 560,
    defaultHeight: 200,
    compactDefaultHeight: 360,
    reserve: 240,
    compactReserve: 300,
    resizingClass: "git-list-resizing",
  });
  function applyGitListHeight(height, persist = false) {
    return gitListState.apply(height, persist);
  }

  const changesListState = installPaneListResizer({
    list: $("workspace-changes-list"),
    resizer: $("workspace-changes-resizer"),
    pane: $("workspace-changes-pane"),
    tab: "changes",
    heightKey: "ai-control-center-workspace-changes-list-height",
    minHeight: 80,
    maxHeightLimit: 560,
    defaultHeight: 180,
    compactDefaultHeight: 220,
    reserve: 120,
    compactReserve: 140,
    resizingClass: "changes-list-resizing",
  });
  function applyChangesListHeight(height, persist = false) {
    return changesListState.apply(height, persist);
  }

  window.addEventListener("resize", () => {
    if (window.innerWidth > 1100) applyPanelWidth(panelWidth);
    if (state.tab === "git") applyGitListHeight(gitListState.getHeight());
    if (state.tab === "changes") {
      applyChangesListHeight(changesListState.getHeight());
    }
  });

  function applyTabState() {
    document.querySelectorAll("[data-workspace-tab]").forEach((button) => {
      const active = button.dataset.workspaceTab === state.tab;
      button.classList.toggle("active", active);
      button.setAttribute("aria-selected", String(active));
    });
    const filesPane = $("workspace-files-pane");
    const changesPane = $("workspace-changes-pane");
    const gitPane = $("workspace-git-pane");
    filesPane.hidden = state.tab !== "files";
    changesPane.hidden = state.tab !== "changes";
    gitPane.hidden = state.tab !== "git";
    filesPane.classList.toggle("active", state.tab === "files");
    changesPane.classList.toggle("active", state.tab === "changes");
    gitPane.classList.toggle("active", state.tab === "git");
    if (state.tab === "git") applyGitListHeight(gitListState.getHeight());
    if (state.tab === "changes") {
      applyChangesListHeight(changesListState.getHeight());
    }
    renderGitFolderBar();
  }

  function setTab(tab) {
    state.tab = tab === "git" ? "git" : tab === "changes" ? "changes" : "files";
    const gitLoading = state.gitLoading && !state.git;
    if (
      state.tab === "git" &&
      !(state.git && state.git.is_repo) &&
      !gitLoading
    ) {
      state.tab = "files";
    }
    applyTabState();
    refreshActiveTab();
  }

  function syncFilesView() {
    const viewing = Boolean(state.filePath);
    $("workspace-pathbar").hidden = viewing;
    $("workspace-searchbar").hidden = viewing;
    $("workspace-files-list").hidden = viewing;
    $("workspace-file-view").hidden = !viewing;
  }

  let searchTimer = null;
  function clearSearch() {
    state.searchQuery = "";
    state.searchEntries = null;
    state.searchTruncated = false;
    state.searchLoading = false;
    state.searchError = "";
    state.searchToken += 1;
    window.clearTimeout(searchTimer);
    searchTimer = null;
    const input = $("workspace-search");
    if (input) input.value = "";
  }

  function renderFileContent() {
    const pathEl = $("workspace-file-path");
    const contentEl = $("workspace-file-content");
    const label = `/${state.filePath}`;
    pathEl.textContent = label;
    pathEl.title = label;
    if (state.fileLoading) {
      contentEl.textContent = t("workspace.loading");
    } else if (state.fileError) {
      contentEl.textContent = state.fileError;
    } else if (state.fileBinary) {
      contentEl.textContent = t("workspace.binaryFile");
    } else {
      contentEl.textContent =
        state.fileContent +
        (state.fileTruncated ? `\n… ${t("workspace.fileTruncated")}` : "");
    }
    syncFilesView();
  }

  function renderSearchResults() {
    const list = $("workspace-files-list");
    if (state.searchError) {
      list.innerHTML = `<p class="workspace-hint workspace-error">${escapeHtml(state.searchError)}</p>`;
      return;
    }
    if (state.searchLoading) {
      list.innerHTML = `<p class="workspace-hint">${escapeHtml(t("workspace.loading"))}</p>`;
      return;
    }
    if (!Array.isArray(state.searchEntries)) {
      list.innerHTML = `<p class="workspace-hint">${escapeHtml(t("workspace.loading"))}</p>`;
      return;
    }
    if (!state.searchEntries.length) {
      list.innerHTML = `<p class="workspace-hint">${escapeHtml(t("workspace.searchEmpty"))}</p>`;
      return;
    }
    const rows = state.searchEntries
      .map((entry) => {
        if (entry.kind === "directory") {
          return `<button type="button" class="workspace-row workspace-dir" data-workspace-dir="${escapeHtml(entry.path)}" title="${escapeHtml(entry.path)}">
            <span class="workspace-row-icon" aria-hidden="true">▸</span>
            <span class="workspace-row-name">${escapeHtml(entry.path)}/</span>
          </button>`;
        }
        const viewLabel = t("workspace.viewFile", { name: entry.path });
        return `<button type="button" class="workspace-row workspace-file" data-workspace-file="${escapeHtml(entry.path)}" title="${escapeHtml(viewLabel)}" aria-label="${escapeHtml(viewLabel)}">
          <span class="workspace-row-icon" aria-hidden="true">·</span>
          <span class="workspace-row-name">${escapeHtml(entry.path)}</span>
          <span class="workspace-row-meta">${escapeHtml(formatSize(entry.size))}</span>
        </button>`;
      })
      .join("");
    const more = state.searchTruncated
      ? `<p class="workspace-hint">${escapeHtml(t("workspace.searchTruncated"))}</p>`
      : "";
    list.innerHTML = rows + more;
  }

  function renderFiles() {
    const list = $("workspace-files-list");
    const pathEl = $("workspace-path");
    pathEl.textContent = state.path ? `/${state.path}` : t("workspace.root");
    pathEl.title = state.path ? `/${state.path}` : t("workspace.root");
    const up = $("workspace-up");
    up.disabled = !state.path || Boolean(state.busy);
    if (state.searchQuery.trim()) {
      renderSearchResults();
      return;
    }
    if (state.filesError) {
      list.innerHTML = `<p class="workspace-hint workspace-error">${escapeHtml(state.filesError)}</p>`;
      return;
    }
    if (state.filesLoading) {
      list.innerHTML = `<p class="workspace-hint">${escapeHtml(t("workspace.loading"))}</p>`;
      return;
    }
    if (!Array.isArray(state.entries)) {
      list.innerHTML = `<p class="workspace-hint">${escapeHtml(t("workspace.loading"))}</p>`;
      return;
    }
    if (!state.entries.length) {
      list.innerHTML = `<p class="workspace-hint">${escapeHtml(t("workspace.empty"))}</p>`;
      return;
    }
    list.innerHTML = state.entries
      .map((entry) => {
        if (entry.kind === "directory") {
          return `<button type="button" class="workspace-row workspace-dir" data-workspace-dir="${escapeHtml(entry.path)}">
            <span class="workspace-row-icon" aria-hidden="true">▸</span>
            <span class="workspace-row-name">${escapeHtml(entry.name)}/</span>
          </button>`;
        }
        const viewLabel = t("workspace.viewFile", { name: entry.name });
        return `<button type="button" class="workspace-row workspace-file" data-workspace-file="${escapeHtml(entry.path)}" title="${escapeHtml(viewLabel)}" aria-label="${escapeHtml(viewLabel)}">
          <span class="workspace-row-icon" aria-hidden="true">·</span>
          <span class="workspace-row-name">${escapeHtml(entry.name)}</span>
          <span class="workspace-row-meta">${escapeHtml(formatSize(entry.size))}</span>
        </button>`;
      })
      .join("");
  }

  function renderDiffMarkup(text, truncated) {
    const lines = text.split("\n");
    if (lines.length && lines[lines.length - 1] === "") lines.pop();
    let inHunk = false;
    const html = lines
      .map((line) => {
        let cls = "workspace-diff-line";
        if (line.startsWith("@@")) {
          inHunk = true;
          cls += " workspace-diff-meta";
        } else if (!inHunk) {
          if (
            line.startsWith("+++ ") ||
            line.startsWith("--- ") ||
            line.startsWith("diff ") ||
            line.startsWith("index ") ||
            line.startsWith("new file") ||
            line.startsWith("deleted file") ||
            line.startsWith("old mode") ||
            line.startsWith("new mode") ||
            line.startsWith("similarity") ||
            line.startsWith("rename ")
          ) {
            cls += " workspace-diff-meta";
          } else if (line.startsWith("+")) {
            cls += " workspace-diff-add";
          } else if (line.startsWith("-")) {
            cls += " workspace-diff-remove";
          }
        } else if (line.startsWith("+")) {
          cls += " workspace-diff-add";
        } else if (line.startsWith("-")) {
          cls += " workspace-diff-remove";
        }
        return `<span class="${cls}">${escapeHtml(line || " ")}</span>`;
      })
      .join("");
    const tail = truncated
      ? `<span class="workspace-diff-line workspace-diff-meta">… ${escapeHtml(t("workspace.diffTruncated"))}</span>`
      : "";
    return html + tail;
  }

  function renderGitDiff(diffEl) {
    if (state.diffLoading) {
      diffEl.hidden = false;
      diffEl.textContent = t("workspace.loading");
    } else if (state.diffError) {
      diffEl.hidden = false;
      diffEl.textContent = state.diffError;
    } else if (state.selectedPath && state.diff) {
      diffEl.hidden = false;
      diffEl.innerHTML = renderDiffMarkup(state.diff, state.diffTruncated);
    } else if (state.selectedPath) {
      diffEl.hidden = false;
      diffEl.textContent = t("workspace.diffEmpty");
    } else {
      diffEl.hidden = true;
    }
  }

  function gitListMarkup(files, withActions) {
    const stageIcon = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 5v14" /><path d="M5 12h14" /></svg>`;
    const unstageIcon = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12h14" /></svg>`;
    function rowMarkup(file, sectionStaged) {
      const selected =
        file.path === state.selectedPath &&
        (!withActions || sectionStaged === state.selectedStaged);
      const actionLabel = sectionStaged
        ? t("workspace.unstageFile", { name: file.path })
        : t("workspace.stageFile", { name: file.path });
      const action = !withActions
        ? ""
        : `<button type="button" class="workspace-mini-button workspace-stage-action" data-git-action="${sectionStaged ? "unstage" : "stage"}" data-git-path="${escapeHtml(file.path)}" title="${escapeHtml(actionLabel)}" aria-label="${escapeHtml(actionLabel)}">${sectionStaged ? unstageIcon : stageIcon}</button>`;
      const label = file.old_path
        ? `${file.old_path} → ${file.path}`
        : file.path;
      let badge = file.code || "M";
      if (sectionStaged && file.index && file.index.trim()) {
        badge = file.index;
      } else if (!sectionStaged && file.worktree && file.worktree.trim()) {
        badge = file.worktree === "?" ? file.code || "?" : file.worktree;
      }
      return `<div class="workspace-git-row${selected ? " active" : ""}">
        <button type="button" class="workspace-git-open" data-git-file="${escapeHtml(file.path)}" data-git-staged="${sectionStaged ? "1" : "0"}" title="${escapeHtml(label)}">
          <span class="workspace-badge">${escapeHtml(badge)}</span>
          <span class="workspace-row-name">${escapeHtml(label)}</span>
        </button>
        ${action}
      </div>`;
    }
    function sectionMarkup(titleKey, emptyKey, items, sectionStaged) {
      const rows = items.length
        ? items.map((file) => rowMarkup(file, sectionStaged)).join("")
        : `<p class="workspace-hint workspace-git-section-empty">${escapeHtml(t(emptyKey))}</p>`;
      return `<section class="workspace-git-section ${sectionStaged ? "is-staged" : "is-unstaged"}" aria-label="${escapeHtml(t(titleKey))}">
        <div class="workspace-git-section-head">
          <h4 class="workspace-git-section-title">${escapeHtml(t(titleKey))}</h4>
          <span class="workspace-git-section-count">${items.length}</span>
        </div>
        <div class="workspace-git-section-list">${rows}</div>
      </section>`;
    }
    const stagedFiles = files.filter((file) => file.staged);
    const unstagedFiles = files.filter((file) => file.unstaged);
    return (
      sectionMarkup(
        "workspace.stagedSection",
        "workspace.stagedEmpty",
        stagedFiles,
        true,
      ) +
      sectionMarkup(
        "workspace.unstagedSection",
        "workspace.unstagedEmpty",
        unstagedFiles,
        false,
      )
    );
  }

  function renderChangesPane() {
    const list = $("workspace-changes-list");
    const diffEl = $("workspace-changes-diff");
    if (state.gitError) {
      list.innerHTML = `<p class="workspace-hint workspace-error">${escapeHtml(state.gitError)}</p>`;
      diffEl.hidden = true;
      return;
    }
    if (state.gitLoading && !state.git) {
      list.innerHTML = `<p class="workspace-hint">${escapeHtml(t("workspace.loading"))}</p>`;
      diffEl.hidden = true;
      return;
    }
    if (!state.git || !state.git.is_repo) {
      list.innerHTML = `<p class="workspace-hint">${escapeHtml(t("workspace.gitNotRepo"))}</p>`;
      diffEl.hidden = true;
      return;
    }
    const files = Array.isArray(state.git.files) ? state.git.files : [];
    list.innerHTML = files.length
      ? gitListMarkup(files, false)
      : `<p class="workspace-hint">${escapeHtml(t("workspace.gitEmpty"))}</p>`;
    renderGitDiff(diffEl);
  }

  function setBranchPlaceholder(labelKey) {
    const select = $("workspace-git-branch");
    select.innerHTML = `<option value="">${escapeHtml(t(labelKey))}</option>`;
    select.disabled = true;
  }

  function renderBranchSelect() {
    const select = $("workspace-git-branch");
    const current = state.git && state.git.branch ? state.git.branch : "HEAD";
    const names = (Array.isArray(state.branches) ? state.branches : [])
      .map((item) => item && item.name)
      .filter(Boolean);
    if (current && !names.includes(current)) names.unshift(current);
    const unique = [...new Set(names)];
    if (!unique.length) {
      setBranchPlaceholder(
        state.branchesError ? "workspace.branchLoadError" : "workspace.branchNone",
      );
      return;
    }
    select.innerHTML = unique
      .map(
        (name) =>
          `<option value="${escapeHtml(name)}"${name === current ? " selected" : ""}>${escapeHtml(name)}</option>`,
      )
      .join("");
    select.disabled = Boolean(
      state.busy ||
        state.branchSwitchBusy ||
        state.branchesLoading ||
        state.branchesError,
    );
    select.title = state.branchesError || t("workspace.branchSelectAria");
  }

  function renderGitFolderBar() {
    const bar = $("workspace-git-folderbar");
    const select = $("workspace-git-folder");
    if (!bar || !select) return;
    const show = state.tab === "changes" || state.tab === "git";
    const repos = (Array.isArray(state.gitRepos) ? state.gitRepos : []).map(
      (repo) => (repo && typeof repo.path === "string" ? repo.path : ""),
    );
    const folders = (Array.isArray(state.gitFolders)
      ? state.gitFolders
      : []
    ).map((folder) =>
      folder && typeof folder.path === "string" ? folder.path : "",
    );
    const paths = [...repos];
    if (!paths.includes("")) paths.unshift("");
    folders.forEach((path) => {
      if (!paths.includes(path)) paths.push(path);
    });
    if (state.gitFolder && !paths.includes(state.gitFolder)) {
      paths.unshift(state.gitFolder);
    }
    bar.hidden = !(show && paths.length > 1);
    if (!show) return;
    select.innerHTML = paths
      .map((path) => {
        const label = path ? `/${path}` : t("workspace.root");
        return `<option value="${escapeHtml(path)}"${path === state.gitFolder ? " selected" : ""}>${escapeHtml(label)}</option>`;
      })
      .join("");
    select.disabled = state.gitLoading || Boolean(state.busy);
    select.title = state.gitReposError || t("workspace.gitFolderAria");
  }

  function renderGitPane() {
    const list = $("workspace-git-list");
    const diffEl = $("workspace-git-diff");
    const stageAll = $("workspace-stage-all");
    const unstageAll = $("workspace-unstage-all");
    const commitButton = $("workspace-commit");
    if (state.gitError) {
      setBranchPlaceholder("workspace.branchNone");
      list.innerHTML = `<p class="workspace-hint workspace-error">${escapeHtml(state.gitError)}</p>`;
      diffEl.hidden = true;
      stageAll.disabled = true;
      unstageAll.disabled = true;
      commitButton.disabled = true;
      return;
    }
    if (state.gitLoading && !state.git) {
      setBranchPlaceholder("workspace.loading");
      list.innerHTML = `<p class="workspace-hint">${escapeHtml(t("workspace.loading"))}</p>`;
      stageAll.disabled = true;
      unstageAll.disabled = true;
      commitButton.disabled = true;
      return;
    }
    if (!state.git || !state.git.is_repo) {
      setBranchPlaceholder("workspace.branchNone");
      list.innerHTML = `<p class="workspace-hint">${escapeHtml(t("workspace.gitNotRepo"))}</p>`;
      diffEl.hidden = true;
      stageAll.disabled = true;
      unstageAll.disabled = true;
      commitButton.disabled = true;
      return;
    }
    renderBranchSelect();
    const files = Array.isArray(state.git.files) ? state.git.files : [];
    stageAll.disabled = Boolean(state.busy) || !files.some((file) => file.unstaged);
    unstageAll.disabled = Boolean(state.busy) || !files.some((file) => file.staged);
    commitButton.disabled = Boolean(state.busy) || !files.some((file) => file.staged);
    list.innerHTML = files.length
      ? gitListMarkup(files, true)
      : `<p class="workspace-hint">${escapeHtml(t("workspace.gitEmpty"))}</p>`;
    renderGitDiff(diffEl);
  }

  function updateGitTabVisibility() {
    const loading = state.gitLoading && !state.git;
    const isRepo = Boolean(state.git && state.git.is_repo);
    $("workspace-tab-git").hidden = !isRepo && !(loading && state.tab === "git");
    if (!isRepo && !loading && state.tab === "git") {
      state.tab = "files";
      applyTabState();
      if (state.open) void loadFiles(state.path);
    }
  }

  function renderGit() {
    renderChangesPane();
    renderGitPane();
    updateGitTabVisibility();
    renderGitFolderBar();
  }

  async function loadFiles(path = state.path) {
    const requested = path || "";
    const token = ++state.filesToken;
    clearSearch();
    state.path = requested;
    state.filePath = "";
    state.fileLoading = false;
    state.fileError = "";
    state.filesLoading = true;
    state.filesError = "";
    renderFiles();
    syncFilesView();
    try {
      const data = await apiJson(
        `/api/workspace/files?path=${encodeURIComponent(state.path)}`,
      );
      if (token !== state.filesToken) return;
      state.path = data.path || "";
      state.parent = typeof data.parent === "string" ? data.parent : "";
      state.entries = Array.isArray(data.entries) ? data.entries : [];
    } catch (error) {
      if (token !== state.filesToken) return;
      if (requested === DEFAULT_PATH && error.status === 404) {
        state.filesLoading = false;
        return await loadFiles("");
      }
      state.entries = [];
      state.filesError = error.message || t("workspace.loadError");
    } finally {
      if (token === state.filesToken) {
        state.filesLoading = false;
        renderFiles();
      }
    }
  }

  async function loadFileContent(path) {
    state.filePath = path;
    state.fileContent = "";
    state.fileBinary = false;
    state.fileTruncated = false;
    state.fileError = "";
    state.fileLoading = true;
    renderFileContent();
    try {
      const data = await apiJson(
        `/api/workspace/file?path=${encodeURIComponent(path)}`,
        { cache: "no-store" },
      );
      if (state.filePath !== path) return;
      state.fileContent = typeof data.content === "string" ? data.content : "";
      state.fileBinary = Boolean(data.binary);
      state.fileTruncated = Boolean(data.truncated);
    } catch (error) {
      if (state.filePath !== path) return;
      state.fileError = error.message || t("workspace.loadError");
    } finally {
      if (state.filePath === path) {
        state.fileLoading = false;
        renderFileContent();
      }
    }
  }

  function closeFileViewer() {
    state.filePath = "";
    state.fileLoading = false;
    state.fileError = "";
    renderFiles();
    syncFilesView();
  }

  async function runSearch() {
    const input = $("workspace-search");
    const query = (input ? input.value : state.searchQuery).trim();
    state.searchQuery = query;
    if (!query) {
      clearSearch();
      renderFiles();
      return;
    }
    const token = ++state.searchToken;
    state.searchLoading = true;
    state.searchError = "";
    state.searchEntries = null;
    renderFiles();
    try {
      const data = await apiJson(
        `/api/workspace/search?q=${encodeURIComponent(query)}`,
        { cache: "no-store" },
      );
      if (token !== state.searchToken || state.searchQuery !== query) return;
      state.searchEntries = Array.isArray(data.entries) ? data.entries : [];
      state.searchTruncated = Boolean(data.truncated);
    } catch (error) {
      if (token !== state.searchToken) return;
      state.searchEntries = [];
      state.searchError = error.message || t("workspace.loadError");
    } finally {
      if (token === state.searchToken) {
        state.searchLoading = false;
        renderFiles();
      }
    }
  }

  async function loadGitRepos() {
    const token = ++state.gitReposToken;
    state.gitReposLoading = true;
    state.gitReposError = "";
    renderGitFolderBar();
    try {
      const data = await apiJson("/api/workspace/git/repos", {
        cache: "no-store",
      });
      if (token !== state.gitReposToken) return;
      state.gitRepos = Array.isArray(data.repos) ? data.repos : [];
      state.gitFolders = Array.isArray(data.folders) ? data.folders : [];
      const paths = new Set([""]);
      state.gitRepos.forEach((repo) => {
        if (repo && typeof repo.path === "string") paths.add(repo.path);
      });
      state.gitFolders.forEach((folder) => {
        if (folder && typeof folder.path === "string") paths.add(folder.path);
      });
      if (!paths.has(state.gitFolder)) {
        state.gitFolder = "";
        localStorage.setItem(gitFolderStorageKey, state.gitFolder);
        resetGitSelection();
        state.git = null;
        state.branches = null;
        if (
          state.open &&
          (state.tab === "changes" || state.tab === "git")
        ) {
          void loadGitStatus();
          if (state.tab === "git") void loadGitBranches();
        }
      }
    } catch (error) {
      if (token !== state.gitReposToken) return;
      state.gitRepos = [];
      state.gitFolders = [];
      state.gitReposError = error.message || t("workspace.loadError");
    } finally {
      if (token === state.gitReposToken) {
        state.gitReposLoading = false;
        renderGitFolderBar();
      }
    }
  }

  function resetGitSelection() {
    state.selectedPath = "";
    state.selectedStaged = false;
    state.diff = "";
    state.diffTruncated = false;
    state.diffLoading = false;
    state.diffError = "";
    state.diffToken += 1;
  }

  async function loadGitBranches() {
    const token = ++state.branchesToken;
    state.branchesLoading = true;
    state.branchesError = "";
    renderGit();
    try {
      const data = await apiJson(
        `/api/workspace/git/branches?folder=${encodeURIComponent(state.gitFolder)}`,
        { cache: "no-store" },
      );
      if (token !== state.branchesToken) return;
      state.branches = Array.isArray(data.branches) ? data.branches : [];
    } catch (error) {
      if (token !== state.branchesToken) return;
      state.branches = [];
      state.branchesError = error.message || t("workspace.loadError");
    } finally {
      if (token === state.branchesToken) {
        state.branchesLoading = false;
        renderGit();
      }
    }
  }

  async function loadGitStatus() {
    const token = ++state.gitToken;
    state.gitLoading = true;
    state.gitError = "";
    renderGit();
    try {
      const data = await apiJson(
        `/api/workspace/git/status?folder=${encodeURIComponent(state.gitFolder)}`,
        { cache: "no-store" },
      );
      if (token !== state.gitToken) return;
      state.git = data;
      const files = state.git.files || [];
      const selected = state.selectedPath
        ? files.find((file) => file.path === state.selectedPath)
        : null;
      if (state.selectedPath && !selected) {
        resetGitSelection();
      } else if (selected) {
        if (state.selectedStaged && !selected.staged) {
          state.selectedStaged = false;
        } else if (
          !state.selectedStaged &&
          !selected.unstaged &&
          selected.staged
        ) {
          state.selectedStaged = true;
        }
      }
    } catch (error) {
      if (token !== state.gitToken) return;
      state.git = null;
      state.gitError = error.message || t("workspace.loadError");
    } finally {
      if (token === state.gitToken) {
        state.gitLoading = false;
        renderGit();
      }
    }
  }

  function selectGitFolder(folder) {
    const next = typeof folder === "string" ? folder : "";
    if (next === state.gitFolder) return;
    state.gitFolder = next;
    localStorage.setItem(gitFolderStorageKey, state.gitFolder);
    resetGitSelection();
    state.git = null;
    state.branches = null;
    if (state.open && (state.tab === "changes" || state.tab === "git")) {
      void loadGitStatus();
      if (state.tab === "git") void loadGitBranches();
    } else {
      renderGit();
    }
  }

  async function loadDiff(path, staged) {
    const stagedFlag = Boolean(staged);
    const token = ++state.diffToken;
    state.selectedPath = path;
    state.selectedStaged = stagedFlag;
    state.diffPath = path;
    state.diffLoading = true;
    state.diffError = "";
    renderGit();
    try {
      const data = await apiJson(
        `/api/workspace/git/diff?path=${encodeURIComponent(path)}&staged=${stagedFlag ? "1" : "0"}&folder=${encodeURIComponent(state.gitFolder)}`,
        { cache: "no-store" },
      );
      if (
        token !== state.diffToken ||
        state.selectedPath !== path ||
        state.selectedStaged !== stagedFlag
      ) {
        return;
      }
      state.diff = data.diff || "";
      state.diffTruncated = Boolean(data.truncated);
    } catch (error) {
      if (
        token !== state.diffToken ||
        state.selectedPath !== path ||
        state.selectedStaged !== stagedFlag
      ) {
        return;
      }
      state.diff = "";
      state.diffError = error.message || t("workspace.loadError");
    } finally {
      if (token === state.diffToken) {
        state.diffLoading = false;
        renderGit();
      }
    }
  }

  function refreshActiveTab() {
    if (!state.open) return;
    if (state.tab === "changes" || state.tab === "git") {
      void loadGitRepos();
      void loadGitStatus();
      if (state.tab === "git") void loadGitBranches();
    } else if (state.filePath) void loadFileContent(state.filePath);
    else if (state.searchQuery.trim()) void runSearch();
    else void loadFiles(state.path);
  }

  async function switchBranch(branch) {
    if (!branch || state.branchSwitchBusy) return;
    if (state.git && branch === state.git.branch) return;
    state.branchSwitchBusy = true;
    renderGit();
    try {
      const data = await apiJson("/api/workspace/git/checkout", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ branch, folder: state.gitFolder }),
      });
      resetGitSelection();
      await loadGitStatus();
      await loadGitBranches();
      showNotice(t("workspace.branchSwitched", { branch: data.branch || branch }));
    } catch (error) {
      showNotice(error.message || t("workspace.requestError"), true);
      await loadGitStatus();
      await loadGitBranches();
    } finally {
      state.branchSwitchBusy = false;
      renderGit();
    }
  }

  async function gitAction(action, path) {
    if (state.busy) return;
    state.busy = true;
    renderGit();
    try {
      await apiJson(`/api/workspace/git/${action}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(
          path ? { path, folder: state.gitFolder } : { folder: state.gitFolder },
        ),
      });
      await loadGitStatus();
      if (state.selectedPath === path && path) {
        const file = (state.git?.files || []).find((item) => item.path === path);
        const keptSelection = state.selectedStaged
          ? Boolean(file?.staged)
          : Boolean(file?.unstaged);
        if (keptSelection) await loadDiff(path, state.selectedStaged);
        else if (file && file.unstaged) await loadDiff(path, false);
        else if (file && file.staged) await loadDiff(path, true);
      } else if (!path && state.selectedPath) {
        void loadDiff(state.selectedPath, state.selectedStaged);
      }
    } catch (error) {
      showNotice(error.message || t("workspace.requestError"), true);
    } finally {
      state.busy = false;
      renderGit();
    }
  }

  async function commit() {
    const input = $("workspace-commit-message");
    const message = input.value.trim();
    if (!message) {
      showNotice(t("workspace.commitPlaceholder"), true);
      input.focus();
      return;
    }
    if (state.busy) return;
    state.busy = true;
    renderGit();
    try {
      const data = await apiJson("/api/workspace/git/commit", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message, folder: state.gitFolder }),
      });
      input.value = "";
      resetGitSelection();
      await loadGitStatus();
      showNotice(t("workspace.committed", { commit: data.commit || "" }));
    } catch (error) {
      showNotice(error.message || t("workspace.requestError"), true);
    } finally {
      state.busy = false;
      renderGit();
    }
  }

  $("workspace-open").addEventListener("click", () => applyOpen(true));
  $("workspace-close").addEventListener("click", () => applyOpen(false));
  const workspaceBackdrop = $("workspace-backdrop");
  if (workspaceBackdrop) {
    workspaceBackdrop.addEventListener("click", () => applyOpen(false));
  }
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && state.open && window.innerWidth <= 1100) {
      applyOpen(false);
    }
  });
  $("workspace-refresh").addEventListener("click", () => refreshActiveTab());
  document.querySelectorAll("[data-workspace-tab]").forEach((button) => {
    button.addEventListener("click", () => setTab(button.dataset.workspaceTab));
  });
  $("workspace-up").addEventListener("click", () => {
    if (state.path) void loadFiles(state.parent);
  });
  const searchInput = $("workspace-search");
  searchInput.addEventListener("input", () => {
    const query = searchInput.value.trim();
    if (!query) {
      clearSearch();
      renderFiles();
      return;
    }
    state.searchQuery = query;
    state.searchLoading = true;
    state.searchError = "";
    state.searchEntries = null;
    renderFiles();
    window.clearTimeout(searchTimer);
    searchTimer = window.setTimeout(() => void runSearch(), 250);
  });
  searchInput.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      event.preventDefault();
      clearSearch();
      renderFiles();
    }
  });
  $("workspace-files-list").addEventListener("click", (event) => {
    const dir = event.target.closest("[data-workspace-dir]");
    if (dir) {
      void loadFiles(dir.dataset.workspaceDir);
      return;
    }
    const file = event.target.closest("[data-workspace-file]");
    if (file) void loadFileContent(file.dataset.workspaceFile);
  });
  $("workspace-file-back").addEventListener("click", closeFileViewer);
  $("workspace-changes-list").addEventListener("click", (event) => {
    const open = event.target.closest("[data-git-file]");
    if (open) {
      void loadDiff(open.dataset.gitFile, open.dataset.gitStaged === "1");
    }
  });
  $("workspace-git-list").addEventListener("click", (event) => {
    const action = event.target.closest("[data-git-action]");
    if (action) {
      event.stopPropagation();
      void gitAction(action.dataset.gitAction, action.dataset.gitPath);
      return;
    }
    const open = event.target.closest("[data-git-file]");
    if (open) {
      void loadDiff(open.dataset.gitFile, open.dataset.gitStaged === "1");
    }
  });
  $("workspace-git-branch").addEventListener("change", (event) => {
    void switchBranch(event.target.value);
  });
  $("workspace-git-folder").addEventListener("change", (event) => {
    selectGitFolder(event.target.value);
  });
  $("workspace-stage-all").addEventListener("click", () => void gitAction("stage", ""));
  $("workspace-unstage-all").addEventListener("click", () => void gitAction("unstage", ""));
  $("workspace-commit").addEventListener("click", () => void commit());
  $("workspace-commit-message").addEventListener("keydown", (event) => {
    if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) {
      event.preventDefault();
      void commit();
    }
  });

  const chatView = $("chat-view");
  function syncChatVisibility() {
    appRoot.classList.toggle(
      "workspace-chat-active",
      Boolean(chatView && chatView.classList.contains("active")),
    );
  }
  syncChatVisibility();
  if (chatView && "MutationObserver" in window) {
    const observer = new MutationObserver(syncChatVisibility);
    observer.observe(chatView, {
      attributes: true,
      attributeFilter: ["class"],
    });
  }

  applyOpen(state.open, { persist: false });
  if (!state.open) renderGit();
  return { refresh: refreshActiveTab, setTab };
}
