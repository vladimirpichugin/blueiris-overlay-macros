(() => {
  "use strict";

  const el = (id) => document.getElementById(id);
  const POLL_INTERVAL = 2000;
  const ui = {
    ready: false,
    stopped: false,
    busy: false,
    pendingRefresh: null,
    timer: null,
    snapshot: null,
    operationError: "",
    pollError: "",
    settingsOpen: false,
    firstRunPrompted: false,
    returnFocus: null,
    progress: "",
  };

  function errorMessage(error) {
    return typeof error?.message === "string" ? error.message : String(error);
  }

  function maskedConfig(config) {
    return JSON.stringify(config || {}, (key, value) => {
      if (/^(api_key|api_url|auth_header|password|token|secret)$/i.test(key) && value) {
        return "[hidden]";
      }
      return value;
    }, 2);
  }

  function renderMessages() {
    const message = ui.operationError || ui.pollError || ui.snapshot?.last_error || "";
    for (const id of ["alertBox", "modalAlert"]) {
      el(id).textContent = message;
      el(id).hidden = !message;
    }
    el("btnErrorLog").hidden = !message || el("overview").hidden;
    el("operationStatus").textContent = ui.busy
      ? ui.progress
      : !ui.ready
        ? "Starting up…"
        : message
          ? ""
          : !ui.snapshot
            ? "Loading your settings…"
            : ui.snapshot.first_run
            ? "Open Settings to connect your weather source."
            : ui.snapshot?.weather_updating
              ? "Getting the latest weather…"
              : ui.snapshot?.config_updating
                ? "Syncing managed settings…"
                : "";
    el("modalProgress").textContent = ui.busy ? ui.progress : "";
  }

  function updateControls() {
    const unavailable = !ui.ready || !ui.snapshot || ui.busy;
    document.querySelectorAll("[data-api]").forEach((button) => {
      button.disabled = unavailable;
    });
    el("btnUpdateWeather").disabled = unavailable || !!ui.snapshot?.weather_updating || !!ui.snapshot?.first_run;
    el("btnUpdateConfig").disabled = unavailable || !!ui.snapshot?.config_updating || !ui.snapshot?.remote_enabled;
    el("btnUpdateConfig").hidden = !ui.snapshot?.remote_enabled;
    document.querySelectorAll(".modal input, .tab, #btnCloseSettings").forEach((control) => {
      control.disabled = ui.busy;
    });
    el("appContent").setAttribute("aria-busy", String(ui.busy));
    el("modal").setAttribute("aria-busy", String(ui.busy));
    if (ui.settingsOpen && ui.busy) el("modal").focus();
    else if (ui.settingsOpen && document.activeElement === el("modal")) el("btnCloseSettings").focus();
    renderMessages();
  }

  function setTab(name, focus = false) {
    document.querySelectorAll(".tab").forEach((tab) => {
      const selected = tab.dataset.tab === name;
      tab.classList.toggle("active", selected);
      tab.setAttribute("aria-selected", String(selected));
      tab.tabIndex = selected ? 0 : -1;
      if (selected && focus) tab.focus();
    });
    el("tabRemote").hidden = name !== "remote";
    el("tabSkip").hidden = name !== "skip";
  }

  function showSettings() {
    if (!ui.snapshot || ui.settingsOpen) return;
    const state = ui.snapshot;
    const config = state.config || {};
    ui.returnFocus = document.activeElement;
    ui.settingsOpen = true;
    ui.firstRunPrompted = true;
    el("settingsTitle").textContent = state.first_run ? "Set up your overlay" : "Settings";
    el("remoteUrl").value = state.remote?.url || "";
    el("remoteAuth").value = state.remote?.auth_header || "";
    el("owmKey").value = config.providers?.openweathermap?.api_key || "";
    el("owmLat").value = config.latitude ?? "";
    el("owmLon").value = config.longitude ?? "";
    el("owmInterval").value = config.update_interval ?? 5;
    el("localSwitchHint").hidden = !state.remote_enabled;
    el("advancedSettings").open = false;
    setTab(state.remote_enabled ? "remote" : "skip");
    el("modal").hidden = false;
    el("appContent").inert = true;
    document.body.classList.add("modal-open");
    el("btnCloseSettings").focus();
    renderMessages();
  }

  function closeSettings() {
    if (ui.busy || !ui.settingsOpen) return;
    ui.settingsOpen = false;
    el("modal").hidden = true;
    el("appContent").inert = false;
    document.body.classList.remove("modal-open");
    (ui.returnFocus?.isConnected && ui.returnFocus !== document.body ? ui.returnFocus : el("btnSettings")).focus();
  }

  function renderState(state) {
    if (!state || typeof state !== "object" || !state.paths) {
      throw new Error("We couldn't load the app's status. Please try restarting it.");
    }
    ui.snapshot = state;
    if (state.app) {
      el("appVersion").textContent = el("aboutVersion").textContent = "Version " + state.app.version;
      el("aboutAuthor").textContent = "Author: " + state.app.author;
      el("btnEmail").textContent = "Contact: " + state.app.email;
      el("btnRepository").textContent = "GitHub: " + state.app.repository.replace("https://github.com/", "");
    }
    el("fileName").textContent = state.paths.weather_file?.split(/[\\/]/).pop() || "Not set";
    el("sourceSummary").textContent = state.first_run
      ? "Not configured"
      : state.remote_enabled ? "Managed setup" : "OpenWeatherMap";
    const interval = Number(state.config?.update_interval);
    el("updateSchedule").textContent = !state.first_run && Number.isFinite(interval) && interval > 0
      ? "Every " + interval + (interval === 1 ? " minute" : " minutes")
      : "Not scheduled";
    el("configVersion").textContent = state.config_version ? "Config " + state.config_version : "";
    el("weatherText").textContent = state.weather_text || "No overlay yet";
    el("pathWeather").textContent = state.paths.weather_file || "Not set";
    el("configPreview").textContent = maskedConfig(state.config);
    const updated = state.last_updated ? new Date(state.last_updated) : null;
    el("lastUpdated").textContent = updated && !Number.isNaN(updated.getTime())
      ? updated.toLocaleString("en", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })
      : "No update this session";
    updateControls();
    if (state.first_run && !ui.firstRunPrompted) showSettings();
  }

  function cancelPoll() {
    clearTimeout(ui.timer);
    ui.timer = null;
  }

  function schedulePoll() {
    cancelPoll();
    if (!ui.stopped && !ui.busy && !document.hidden) {
      ui.timer = setTimeout(refresh, POLL_INTERVAL);
    }
  }

  function refresh() {
    if (!ui.ready || ui.stopped || ui.busy) return Promise.resolve();
    if (ui.pendingRefresh) return ui.pendingRefresh;
    cancelPoll();
    ui.pendingRefresh = (async () => {
      try {
        const state = await window.pywebview.api.get_state();
        if (ui.stopped) return;
        ui.pollError = "";
        renderState(state);
      } catch (error) {
        if (ui.stopped) return;
        if (!ui.pollError && !errorMessage(error).includes("Check Diagnostics")) reportIssue("Bridge");
        ui.pollError = errorMessage(error);
        renderMessages();
      }
    })().finally(() => {
      ui.pendingRefresh = null;
      schedulePoll();
    });
    return ui.pendingRefresh;
  }

  async function runAction(progress, action, { closesSettings = false } = {}) {
    if (!ui.ready || ui.busy || ui.stopped) return;
    ui.busy = true;
    ui.progress = progress;
    ui.operationError = "";
    cancelPoll();
    updateControls();
    let succeeded = false;
    try {
      // Complete an older read before applying the newer action result.
      if (ui.pendingRefresh) await ui.pendingRefresh;
      if (ui.stopped) return;
      const result = await action(window.pywebview.api);
      if (ui.stopped) return;
      ui.pollError = "";
      renderState(result);
      succeeded = !ui.snapshot?.last_error && !ui.snapshot?.first_run;
    } catch (error) {
      if (!errorMessage(error).includes("Check Diagnostics")) reportIssue("Bridge");
      ui.operationError = errorMessage(error);
    } finally {
      ui.busy = false;
      ui.progress = "";
      if (!ui.stopped) {
        updateControls();
        if (closesSettings && succeeded) closeSettings();
        schedulePoll();
      }
    }
  }

  function invalidInput(id, message) {
    el(id).focus();
    throw new Error(message);
  }

  function coordinate(id, label, limit) {
    const raw = el(id).value.trim();
    if (!/^[+-]?(?:\d+(?:[.,]\d*)?|[.,]\d+)$/.test(raw)) {
      invalidInput(id, "Enter a " + label.toLowerCase() + " between −" + limit + " and " + limit + ".");
    }
    const value = Number(raw.replace(",", "."));
    if (!Number.isFinite(value) || Math.abs(value) > limit) {
      invalidInput(id, label + " must be between −" + limit + " and " + limit + ".");
    }
    return value;
  }

  function localSettings() {
    const key = el("owmKey").value.trim();
    if (!key) invalidInput("owmKey", "Enter your OpenWeatherMap API key.");
    const lat = coordinate("owmLat", "Latitude", 90);
    const lon = coordinate("owmLon", "Longitude", 180);
    const rawInterval = el("owmInterval").value.trim();
    const interval = Number(rawInterval);
    if (!/^\d+$/.test(rawInterval) || !Number.isSafeInteger(interval) || interval < 1) {
      invalidInput("owmInterval", "Choose a whole number of minutes, starting from 1.");
    }
    return [key, lat, lon, interval];
  }

  function remoteSettings() {
    const url = el("remoteUrl").value.trim();
    let parsed;
    try { parsed = new URL(url); } catch { /* A field-specific error follows below. */ }
    if (!parsed || !["https:", "http:"].includes(parsed.protocol) || !parsed.hostname || parsed.username || parsed.password) {
      invalidInput("remoteUrl", "Enter a server address starting with https:// or http://, without a username or password.");
    }
    const auth = el("remoteAuth").value.trim();
    if (!auth || /[\r\n]/.test(auth)) invalidInput("remoteAuth", "Enter your access token on a single line.");
    return [url, auth];
  }

  function saveForm(event, readValues, method, progress) {
    event.preventDefault();
    if (!ui.ready || ui.busy) return;
    try {
      const values = readValues();
      void runAction(progress, (api) => api[method](...values), { closesSettings: true });
    } catch (error) {
      ui.operationError = errorMessage(error);
      renderMessages();
    }
  }

  function reportIssue(kind, line = 0, column = 0) {
    // Rejected values can contain form input. Only send the failure type and position.
    const api = window.pywebview?.api;
    if (api?.report_error) {
      void api.report_error(kind, line, column).catch(() => {});
    }
  }

  window.addEventListener("error", (e) => reportIssue(e.error?.name || "Error", e.lineno, e.colno));
  window.addEventListener("unhandledrejection", () => reportIssue("Promise"));

  async function copyText(text, feedback) {
    try {
      if (window.navigator?.clipboard?.writeText) {
        await window.navigator.clipboard.writeText(text);
      } else {
        const previous = document.activeElement;
        const field = document.createElement("textarea");
        field.value = text;
        field.style.position = "fixed";
        field.style.opacity = "0";
        el(feedback).parentElement.append(field);
        try {
          field.select();
          if (!document.execCommand("copy")) throw new Error();
        } finally {
          field.remove();
          previous?.focus();
        }
      }
      el(feedback).textContent = "Copied to clipboard.";
    } catch {
      el(feedback).textContent = "Copy failed. Select the text and press Ctrl+C.";
    }
  }

  function showAbout(visible) {
    el("btnAbout").setAttribute("aria-expanded", String(visible));
    el("aboutPanel").hidden = !visible;
    el("aboutFeedback").textContent = "";
  }

  el("btnAbout").addEventListener("click", () => showAbout(el("aboutPanel").hidden));
  document.addEventListener("click", (event) => {
    if (!el("aboutPanel").hidden && !el("about").contains(event.target)) showAbout(false);
  });
  document.addEventListener("keydown", (event) => {
    if (!el("aboutPanel").hidden && event.key === "Escape") {
      showAbout(false);
      el("btnAbout").focus();
    }
  });
  el("about").addEventListener("focusout", (event) => {
    if (event.relatedTarget && !el("about").contains(event.relatedTarget)) showAbout(false);
  });
  el("btnCopyEmail").addEventListener("click", () => {
    if (ui.snapshot?.app) void copyText(ui.snapshot.app.email, "aboutFeedback");
  });

  let journal = { revision: -1, entries: [], last_error: "" };
  let logTimer;
  let readingLog = false;
  let changingDebug = false;
  const isError = (entry) => ["ERROR", "CRITICAL"].includes(entry.level);

  function filterLog(reset = true) {
    const query = el("logSearch").value.trim().toLowerCase();
    const list = el("logEntries");
    const selection = window.getSelection?.();
    const reading = selection && !selection.isCollapsed && list.contains(selection.anchorNode);
    const follow = reset || (!reading && list.scrollTop + list.clientHeight >= list.scrollHeight - 4);
    const entries = journal.entries.filter((entry) =>
      (!el("errorsOnly").checked || isError(entry)) && entry.text.toLowerCase().includes(query)
    );
    // Reuse live rows so polling never breaks a selection or scrolls the reader away.
    const first = entries[0]?.text;
    while (list.firstElementChild && list.firstElementChild.textContent !== first) {
      list.firstElementChild.remove();
    }
    if (entries.length === 0) {
      list.textContent = journal.entries.length ? "No matching entries." : "No log entries yet.";
      return;
    }
    if (!list.firstElementChild) list.textContent = "";
    for (let i = 0; i < entries.length; i++) {
      const entry = entries[i];
      if (list.children[i]?.textContent === entry.text) continue;
      const row = document.createElement("div");
      row.className = isError(entry) ? "error" : entry.level === "WARNING" ? "warn"
        : entry.level === "DEBUG" ? "debug" : "";
      row.textContent = entry.text;
      if (list.children[i]) list.children[i].replaceWith(row);
      else list.append(row);
    }
    while (list.children.length > entries.length) list.lastElementChild.remove();
    if (follow) list.scrollTop = list.scrollHeight;
  }

  function renderLog(data) {
    if (!data.entries || data.revision < journal.revision) return;
    const initial = journal.revision === -1;
    journal = data;
    el("logPath").textContent = data.path || "Log available in memory only";
    el("btnLogFile").disabled = el("btnLogFolder").disabled = !data.path;
    el("btnCopyError").disabled = !data.last_error;
    if (!changingDebug) el("debugMode").checked = data.debug;
    el("debugMode").disabled = changingDebug;
    filterLog(initial);
  }

  async function refreshLog(requested = false) {
    clearTimeout(logTimer);
    if (readingLog || !ui.ready || ui.stopped || (!requested && document.hidden) || el("diagnostics").hidden) return;
    readingLog = true;
    try {
      const data = await window.pywebview.api.get_log(journal.revision);
      if (!ui.stopped) {
        renderLog(data);
        if (el("logFeedback").textContent === "Cannot read the log.") el("logFeedback").textContent = "";
      }
    } catch {
      el("logFeedback").textContent = "Cannot read the log.";
    } finally {
      readingLog = false;
      if (!ui.stopped && !document.hidden && !el("diagnostics").hidden) {
        logTimer = setTimeout(refreshLog, 1000);
      }
    }
  }

  function showLog(visible) {
    el("overview").hidden = visible;
    el("diagnostics").hidden = !visible;
    el("btnOverview").setAttribute("aria-current", visible ? "false" : "page");
    el("btnDiagnostics").setAttribute("aria-current", visible ? "page" : "false");
    el("logFeedback").textContent = "";
    renderMessages();
    clearTimeout(logTimer);
    if (visible) void refreshLog(true);
  }

  el("btnOverview").addEventListener("click", () => showLog(false));
  el("btnDiagnostics").addEventListener("click", () => showLog(true));
  el("btnErrorLog").addEventListener("click", () => showLog(true));
  el("logSearch").addEventListener("input", () => filterLog());
  el("errorsOnly").addEventListener("change", () => filterLog());
  el("btnCopyError").addEventListener("click", () => {
    if (journal.last_error) void copyText(journal.last_error, "logFeedback");
  });
  el("debugMode").addEventListener("change", async () => {
    const toggle = el("debugMode");
    changingDebug = toggle.disabled = true;
    try {
      renderLog(await window.pywebview.api.set_debug(toggle.checked));
      el("logFeedback").textContent = journal.debug ? "Verbose logging is on until exit." : "Verbose logging is off.";
    } catch {
      el("logFeedback").textContent = "Cannot change the logging level.";
    } finally {
      changingDebug = toggle.disabled = false;
      toggle.checked = journal.debug;
    }
  });

  el("btnUpdateWeather").addEventListener("click", () => {
    void runAction("Getting the latest weather…", (api) => api.update_weather());
  });
  el("btnUpdateConfig").addEventListener("click", () => {
    void runAction("Syncing managed settings…", (api) => api.update_config());
  });
  for (const [id, target] of Object.entries({
    btnOpenConfig: "config", btnOpenLogs: "logs", btnOpenWeather: "weather", btnOpenSettings: "settings",
    btnEmail: "email", btnRepository: "repository", btnLogFile: "log", btnLogFolder: "logs",
  })) {
    el(id).addEventListener("click", () => {
      void runAction("Opening…", (api) => api.open(target));
    });
  }
  el("btnSettings").addEventListener("click", showSettings);
  el("btnCloseSettings").addEventListener("click", closeSettings);
  el("remoteForm").addEventListener("submit", (event) => {
    saveForm(event, remoteSettings, "save_remote", "Connecting and saving your settings…");
  });
  el("localForm").addEventListener("submit", (event) => {
    saveForm(event, localSettings, "skip_remote_and_save_owm", "Saving your settings and getting the weather…");
  });
  document.querySelectorAll(".tab").forEach((tab) => {
    tab.addEventListener("click", () => setTab(tab.dataset.tab));
    tab.addEventListener("keydown", (event) => {
      if (["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) {
        event.preventDefault();
        const name = event.key === "Home" ? "skip" : event.key === "End" ? "remote" : tab.dataset.tab === "remote" ? "skip" : "remote";
        setTab(name, true);
      }
    });
  });
  el("modal").addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      event.preventDefault();
      closeSettings();
    } else if (event.key === "Tab") {
      const controls = [...el("modal").querySelectorAll("button:not([disabled]), input:not([disabled]), summary, [tabindex]")]
        .filter((control) => {
          if (control.tabIndex === -1 || control.closest("[hidden]")) return false;
          const collapsed = control.closest("details:not([open])");
          return !collapsed || control === collapsed.querySelector("summary");
        });
      if (!controls.length) {
        event.preventDefault();
        return;
      }
      const first = controls[0];
      const last = controls[controls.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }
  });

  function initialize() {
    if (ui.ready || ui.stopped || typeof window.pywebview?.api?.get_state !== "function") return;
    ui.ready = true;
    void refreshLog();
    updateControls();
    void refresh();
  }

  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      cancelPoll();
      clearTimeout(logTimer);
    } else {
      void refresh();
      void refreshLog();
    }
  });
  window.addEventListener("pywebviewready", initialize);
  window.addEventListener("beforeunload", () => {
    ui.stopped = true;
    clearTimeout(logTimer);
    cancelPoll();
  });
  updateControls();
  initialize();
})();
