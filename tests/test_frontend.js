"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const source = fs.readFileSync(path.join(__dirname, "../resources/app.js"), "utf8");
const html = fs.readFileSync(path.join(__dirname, "../resources/index.html"), "utf8");
const flush = () => new Promise(setImmediate);

function deferred() {
  let resolve;
  let reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}

function state(overrides = {}) {
  return {
    paths: { weather_file: "weather.txt", config_file: "config.json" },
    config: { providers: { openweathermap: { api_key: "test-secret" } }, latitude: 0, longitude: 0, update_interval: 5 },
    remote: { url: "", auth_header: "" },
    first_run: false,
    remote_enabled: false,
    last_error: "",
    weather_text: "Initial weather",
    ...overrides,
  };
}

// A small DOM double exercises the shipped script and its actual HTML IDs.
// It intentionally does not attempt to emulate browser layout.
function harness(api, { bridgeReady = true } = {}) {
  const elements = new Map();
  const timers = new Map();
  let nextTimer = 0;
  let document;
  function target(initial = {}) {
    const listeners = new Map();
    const classes = new Set(initial.classes || []);
    let value = initial.value || "";
    return {
      hidden: false, disabled: false, isConnected: true, tabIndex: 0, open: false,
      dataset: {}, textContent: "", attributes: {}, ...initial,
      get value() { return value; },
      set value(next) { value = String(next); },
      classList: {
        contains: (name) => classes.has(name),
        add: (name) => classes.add(name),
        remove: (name) => classes.delete(name),
        toggle(name, active) { active ? classes.add(name) : classes.delete(name); },
      },
      addEventListener(name, callback) {
        if (!listeners.has(name)) listeners.set(name, []);
        listeners.get(name).push(callback);
      },
      fire(name, extra = {}) {
        const event = { target: this, preventDefault() {}, ...extra };
        for (const callback of listeners.get(name) || []) callback(event);
      },
      focus() { document.activeElement = this; },
      setAttribute(name, next) { this.attributes[name] = next; },
      closest(selector) {
        if (selector === "details:not([open])") {
          const insideAdvanced = ["advancedSummary", "configPreview", "btnUpdateConfig", "btnOpenConfig", "btnOpenLogs", "btnOpenSettings"].includes(this.id);
          return insideAdvanced && !elements.get("advancedSettings").open ? elements.get("advancedSettings") : null;
        }
        assert.equal(selector, "[hidden]");
        if (this.hidden || elements.get("modal").hidden) return this;
        if (["owmKey", "owmLat", "owmLon", "owmInterval", "btnSaveSkip"].includes(this.id)) {
          return elements.get("tabSkip").hidden ? elements.get("tabSkip") : null;
        }
        if (["remoteUrl", "remoteAuth", "btnSaveRemote"].includes(this.id)) {
          return elements.get("tabRemote").hidden ? elements.get("tabRemote") : null;
        }
        return null;
      },
    };
  }
  for (const match of html.matchAll(/<(\w+)\b([^>]*\bid="([^"]+)"[^>]*)>/g)) {
    const [, tag, attrs, id] = match;
    const element = target({
      id, tag, apiButton: attrs.includes("data-api"),
      hidden: /\bhidden\b/.test(attrs),
      classes: (attrs.match(/\bclass="([^"]*)"/)?.[1] || "").split(" "),
      value: attrs.match(/\bvalue="([^"]*)"/)?.[1] || "",
      dataset: { tab: attrs.match(/\bdata-tab="([^"]*)"/)?.[1] },
      tabIndex: Number(attrs.match(/\btabindex="([^"]*)"/)?.[1] || 0),
    });
    elements.set(id, element);
  }
  const all = [...elements.values()];
  document = target({
    hidden: false,
    getElementById: (id) => {
      assert.ok(elements.has(id), "Missing HTML element: " + id);
      return elements.get(id);
    },
    querySelectorAll(selector) {
      if (selector === ".tab") return all.filter((item) => item.classList.contains("tab"));
      if (selector === "[data-api]") return all.filter((item) => item.apiButton);
      if (selector === ".modal input, .tab, #btnCloseSettings") {
        return all.filter((item) => item.tag === "input" || item.classList.contains("tab") || item.id === "btnCloseSettings");
      }
      throw new Error("Unexpected selector: " + selector);
    },
    body: target(),
  });
  document.activeElement = document.body;
  const modalIndex = all.indexOf(elements.get("modal"));
  elements.get("modal").querySelectorAll = () => all.slice(modalIndex + 1)
    .filter((item) => ["button", "input", "summary", "pre"].includes(item.tag) && !item.disabled);
  elements.get("advancedSettings").querySelector = (selector) => {
    assert.equal(selector, "summary");
    return elements.get("advancedSummary");
  };
  const window = target(bridgeReady ? { pywebview: { api } } : {});
  vm.runInNewContext(source, {
    window, document, URL, Date, Error,
    setTimeout(callback) { const id = ++nextTimer; timers.set(id, callback); return id; },
    clearTimeout(id) { timers.delete(id); },
  }, { filename: "resources/app.js" });
  return {
    el: (id) => elements.get(id), window, document, timers,
    ready() { window.pywebview = { api }; window.fire("pywebviewready"); },
    tick() {
      assert.equal(timers.size, 1, "Exactly one refresh must be scheduled");
      const [id, callback] = timers.entries().next().value;
      timers.delete(id);
      return callback();
    },
  };
}

test("bridge initialization is idempotent whether readiness fires early or late", async () => {
  for (const bridgeReady of [true, false]) {
    let reads = 0;
    const app = harness({ get_state: async () => { reads++; return state(); } }, { bridgeReady });
    if (!bridgeReady) {
      assert.equal(reads, 0);
      assert.equal(app.el("btnUpdateWeather").disabled, true);
    }
    app.ready();
    app.ready();
    await flush();
    assert.equal(reads, 1);
    assert.equal(app.timers.size, 1);
    assert.equal(app.el("btnUpdateWeather").disabled, false);
    assert.equal(app.el("btnUpdateConfig").disabled, true);
    assert.ok(!app.el("configPreview").textContent.includes("test-secret"));
  }
});

test("slow polling and repeated clicks cannot duplicate or overwrite an update", async () => {
  const read = deferred();
  const update = deferred();
  let reads = 0;
  let updates = 0;
  const app = harness({
    get_state: () => ++reads === 1 ? Promise.resolve(state()) : read.promise,
    update_weather: () => { updates++; return update.promise; },
  });
  await flush();
  const polling = app.tick();
  app.document.fire("visibilitychange");
  app.el("btnUpdateWeather").fire("click");
  app.el("btnUpdateWeather").fire("click");
  assert.equal(reads, 2);
  assert.equal(updates, 0);
  read.resolve(state({ weather_text: "Old state" }));
  await polling;
  await flush();
  assert.equal(updates, 1);
  assert.equal(app.timers.size, 0);
  assert.equal(app.el("btnUpdateWeather").disabled, true);
  update.resolve(state({ weather_text: "Updated weather" }));
  await flush();
  assert.equal(app.el("weatherText").textContent, "Updated weather");
  assert.equal(reads, 2, "The mutation response is already a complete state");
  assert.equal(app.timers.size, 1);
});

test("bridge failures are visible and survive successful background reads", async () => {
  const app = harness({
    get_state: async () => state(),
    open: async () => { throw new Error("The file is unavailable."); },
  });
  await flush();
  app.el("btnOpenConfig").fire("click");
  await flush();
  assert.equal(app.el("alertBox").textContent, "The file is unavailable.");
  assert.equal(app.el("btnOpenConfig").disabled, false);
  await app.tick();
  assert.equal(app.el("alertBox").textContent, "The file is unavailable.");
});

test("opening files renders backend errors immediately", async () => {
  const app = harness({
    get_state: async () => state(),
    open: async () => state({ last_error: "The overlay file hasn't been created yet." }),
  });
  await flush();
  app.el("btnOpenWeather").fire("click");
  await flush();
  assert.equal(app.el("alertBox").textContent, "The overlay file hasn't been created yet.");
});

test("keyboard navigation selects tabs and keeps focus inside the dialog", async () => {
  const app = harness({ get_state: async () => state() });
  await flush();
  app.el("btnSettings").focus();
  app.el("btnSettings").fire("click");
  app.el("localTab").fire("keydown", { key: "ArrowLeft" });
  assert.equal(app.el("tabRemote").hidden, false);
  assert.equal(app.el("remoteTab").attributes["aria-selected"], "true");
  assert.equal(app.document.activeElement, app.el("remoteTab"));
  app.el("remoteTab").fire("keydown", { key: "Home" });
  assert.equal(app.document.activeElement, app.el("localTab"));
  app.el("localTab").fire("keydown", { key: "End" });
  assert.equal(app.document.activeElement, app.el("remoteTab"));
  app.el("advancedSummary").focus();
  app.el("modal").fire("keydown", { key: "Tab" });
  assert.equal(app.document.activeElement, app.el("btnCloseSettings"));
  app.el("modal").fire("keydown", { key: "Tab", shiftKey: true });
  assert.equal(app.document.activeElement, app.el("advancedSummary"));
  app.el("advancedSettings").open = true;
  app.el("btnCloseSettings").focus();
  app.el("modal").fire("keydown", { key: "Tab", shiftKey: true });
  assert.equal(app.document.activeElement, app.el("btnOpenSettings"));
  app.el("modal").fire("keydown", { key: "Tab" });
  assert.equal(app.document.activeElement, app.el("btnCloseSettings"));
  app.el("modal").fire("keydown", { key: "Escape" });
  assert.equal(app.document.activeElement, app.el("btnSettings"));
});

test("settings remain editable during polling and can be reopened after first run", async () => {
  const app = harness({ get_state: async () => state({ first_run: true }) });
  await flush();
  assert.equal(app.el("modal").hidden, false);
  assert.equal(app.el("settingsTitle").textContent, "Set up your overlay");
  assert.equal(app.el("tabSkip").hidden, false, "First run should start with OpenWeatherMap");
  assert.equal(app.el("advancedSettings").open, false);
  app.el("owmLat").value = "42,5";
  await app.tick();
  assert.equal(app.el("owmLat").value, "42,5");
  app.el("btnCloseSettings").fire("click");
  await app.tick();
  assert.equal(app.el("modal").hidden, true, "Polling must not reopen a dismissed dialog");
  app.el("btnSettings").fire("click");
  assert.equal(app.el("modal").hidden, false);
  assert.equal(app.el("appContent").inert, true);
  app.el("modal").fire("keydown", { key: "Escape" });
  assert.equal(app.el("appContent").inert, false);
});

test("local settings reject blank, malformed, out-of-range and fractional inputs", async () => {
  const saved = [];
  const app = harness({
    get_state: async () => state(),
    skip_remote_and_save_owm: async (...args) => { saved.push(args); return state(); },
  });
  await flush();
  app.el("btnSettings").fire("click");
  for (const [id, value] of [
    ["owmLat", ""], ["owmLat", "91"], ["owmLat", "12abc"], ["owmLat", "Infinity"],
    ["owmLon", "-181"], ["owmLon", ""], ["owmInterval", "1.5"], ["owmInterval", "0"],
    ["owmInterval", ""], ["owmKey", " "],
  ]) {
    app.el("owmKey").value = "test-key";
    app.el("owmLat").value = "0";
    app.el("owmLon").value = "0";
    app.el("owmInterval").value = "5";
    app.el(id).value = value;
    app.el("localForm").fire("submit");
    await flush();
    assert.equal(saved.length, 0, id + " must reject " + JSON.stringify(value));
    assert.equal(app.el("modalAlert").hidden, false);
    assert.equal(app.document.activeElement, app.el(id));
  }
  app.el("owmKey").value = " test-key ";
  app.el("owmLat").value = "0";
  app.el("owmLon").value = "-42,5";
  app.el("owmInterval").value = "5";
  app.el("localForm").fire("submit");
  await flush();
  assert.deepEqual(saved, [["test-key", 0, -42.5, 5]]);
  assert.equal(app.el("modal").hidden, true);
});

test("remote settings validate URL and credentials before calling the bridge", async () => {
  const saved = [];
  const app = harness({
    get_state: async () => state(),
    save_remote: async (...args) => { saved.push(args); return state(); },
  });
  await flush();
  app.el("btnSettings").fire("click");
  app.el("remoteAuth").value = "token";
  for (const url of ["", "example.com", "file:///config", "https://user:pass@example.com/config"]) {
    app.el("remoteUrl").value = url;
    app.el("remoteForm").fire("submit");
    await flush();
    assert.equal(saved.length, 0);
  }
  app.el("remoteUrl").value = "https://example.com/config";
  app.el("remoteAuth").value = "";
  app.el("remoteForm").fire("submit");
  assert.equal(saved.length, 0);
  app.el("remoteAuth").value = " token ";
  app.el("remoteForm").fire("submit");
  await flush();
  assert.deepEqual(saved, [["https://example.com/config", "token"]]);
});

test("polling pauses when hidden, resumes once, and stops on unload", async () => {
  const app = harness({ get_state: async () => state() });
  await flush();
  app.document.hidden = true;
  app.document.fire("visibilitychange");
  assert.equal(app.timers.size, 0);
  app.document.hidden = false;
  app.document.fire("visibilitychange");
  app.document.fire("visibilitychange");
  await flush();
  assert.equal(app.timers.size, 1);
  app.window.fire("beforeunload");
  assert.equal(app.timers.size, 0);
  app.ready();
  app.document.fire("visibilitychange");
  await flush();
  assert.equal(app.timers.size, 0);
});

test("closing the window cancels an action waiting for an older read", async () => {
  const read = deferred();
  let reads = 0;
  let updates = 0;
  const app = harness({
    get_state: () => ++reads === 1 ? Promise.resolve(state()) : read.promise,
    update_weather: async () => { updates++; return state(); },
  });
  await flush();
  const polling = app.tick();
  app.el("btnUpdateWeather").fire("click");
  app.window.fire("beforeunload");
  read.resolve(state());
  await polling;
  await flush();
  assert.equal(updates, 0);
  assert.equal(app.timers.size, 0);
});

test("About uses app metadata, copies the contact and dispatches fixed targets", async () => {
  const calls = [];
  const info = {
    version: "1.1.0", author: "Vladimir Pichugin", email: "vladimir@pichug.in",
    repository: "https://github.com/vladimirpichugin/blueiris-overlay-macros",
  };
  const get_state = async () => state({app: info, config_version: "local"});
  const app = harness({ get_state, open: async (target) => { calls.push(target); return get_state(); } });
  app.window.navigator = { clipboard: { writeText: async (text) => calls.push(text) } };
  await flush();
  assert.equal(app.el("appVersion").textContent, "Version " + info.version);
  assert.ok(app.el("aboutAuthor").textContent.includes(info.author));
  app.el("btnAbout").fire("click");
  assert.equal(app.el("aboutPanel").hidden, false);
  for (const id of ["btnCopyEmail", "btnEmail", "btnRepository"]) {
    app.el(id).fire("click");
    await flush();
  }
  assert.deepEqual(calls, [info.email, "email", "repository"]);
  app.document.fire("keydown", {key: "Escape"});
  assert.equal(app.el("aboutPanel").hidden, true);
  assert.equal(app.document.activeElement, app.el("btnAbout"));
});

test("frontend sends a type and location without rejected values or field content", async () => {
  const reports = [];
  const app = harness({
    get_state: async () => state(),
    report_error: async (...args) => reports.push(args),
  });
  await flush();
  app.window.fire("error", { error: new TypeError("secret"), lineno: 23, colno: 17 });
  app.window.fire("unhandledrejection", { reason: "secret" });
  assert.deepEqual(reports, [["TypeError", 23, 17], ["Promise", 0, 0]]);
});

test("copy keeps the last full error even when the search hides it", async () => {
  const full = "Disk write failed\nTraceback (most recent call last):\nPermissionError";
  const copied = [];
  const opened = [];
  const app = harness({
    get_state: async () => state({last_error: "Disk write failed"}),
    get_log: async () => ({
      revision: 1, debug: false, last_error: full, path: "logs/app.log",
      entries: [{level: "ERROR", text: full}, {level: "INFO", text: "Closed"}],
    }),
    open: async (target) => { opened.push(target); return state(); },
  });
  app.window.navigator = { clipboard: { writeText: async (text) => copied.push(text) } };
  const log = app.el("logEntries");
  log.children = [];
  log.append = (row) => log.children.push(row);
  app.document.createElement = () => ({});
  await flush();
  assert.equal(app.el("btnErrorLog").hidden, false);
  app.el("btnErrorLog").fire("click");
  await flush();
  assert.equal(app.el("diagnostics").hidden, false);
  assert.deepEqual(log.children.map(row => row.textContent), [full, "Closed"]);
  app.el("logSearch").value = "unrelated search";
  app.el("logSearch").fire("input");
  assert.equal(log.textContent, "No matching entries.");
  app.el("btnCopyError").fire("click");
  await flush();
  assert.deepEqual(copied, [full]);
  for (const id of ["btnLogFile", "btnLogFolder"]) {
    app.el(id).fire("click");
    await flush();
  }
  assert.deepEqual(opened, ["log", "logs"]);
  app.el("btnOverview").fire("click");
  assert.equal(app.el("diagnostics").hidden, true);
  assert.equal(app.timers.size, 1, "The log must stop polling on the overview page");
});
