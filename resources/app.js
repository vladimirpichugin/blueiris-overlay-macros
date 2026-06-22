const el = (id) => document.getElementById(id);

let apiReady = false;

function pretty(obj){
  try { return JSON.stringify(obj, null, 2); } catch { return "{}"; }
}

function setAlert(text){
  const a = el("alertBox");
  if(!text){
    a.style.display = "none";
    a.textContent = "";
    return;
  }
  a.style.display = "block";
  a.textContent = text;
}

function showModal(show){
  el("modal").style.display = show ? "flex" : "none";
}

function setTab(name){
  const tabs = document.querySelectorAll(".tab");
  tabs.forEach(t => t.classList.toggle("active", t.dataset.tab === name));
  el("tabRemote").style.display = (name === "remote") ? "block" : "none";
  el("tabSkip").style.display = (name === "skip") ? "block" : "none";
}

async function callApi(fn){
  if (!apiReady) {
    setAlert("API ещё не готово (подожди секунду)");
    throw new Error("pywebview api not ready");
  }
  return await fn();
}

async function refresh(){
  if (!apiReady) return;

  try {
    const s = await window.pywebview.api.get_state();

    el("pillRemote").textContent = `Remote: ${s.remote_enabled ? "ON" : "OFF"}`;
    el("pillVersion").textContent = `Version: ${s.config_version || "—"}`;

    el("weatherText").textContent = s.weather_text || "—";

    el("pathWeather").textContent = s.paths.weather_file;
    el("pathConfig").textContent = s.paths.config_file;

    el("configPreview").textContent = pretty(s.config);

    setAlert(s.last_error || "");
    showModal(!!s.first_run);

    // (необязательно) можно предзаполнять поля remote мастера текущими значениями
    if (s.remote) {
      if (el("remoteUrl") && !el("remoteUrl").value) el("remoteUrl").value = s.remote.url || "";
      if (el("remoteAuth") && !el("remoteAuth").value) el("remoteAuth").value = s.remote.auth_header || "";
    }
  } catch (e) {
    setAlert(String(e));
  }
}

document.addEventListener("click", (e) => {
  const t = e.target;
  if(t.classList.contains("tab")){
    setTab(t.dataset.tab);
  }
});

el("btnUpdateWeather").addEventListener("click", async () => {
  try {
    const s = await callApi(() => window.pywebview.api.update_weather());
    setAlert(s.last_error || "");
    await refresh();
  } catch {}
});

el("btnUpdateConfig").addEventListener("click", async () => {
  try {
    const s = await callApi(() => window.pywebview.api.update_config());
    setAlert(s.last_error || "");
    await refresh();
  } catch {}
});

el("btnOpenConfig").addEventListener("click", async () => {
  try { await callApi(() => window.pywebview.api.open("config")); } catch {}
});
el("btnOpenLogs").addEventListener("click", async () => {
  try { await callApi(() => window.pywebview.api.open("logs")); } catch {}
});
el("btnOpenWeather").addEventListener("click", async () => {
  try { await callApi(() => window.pywebview.api.open("weather")); } catch {}
});

el("btnSaveRemote").addEventListener("click", async () => {
  try {
    const url = el("remoteUrl").value || "";
    const auth = el("remoteAuth").value || "";
    const s = await callApi(() => window.pywebview.api.save_remote(url, auth));
    setAlert(s.last_error || "");
    await refresh();
  } catch {}
});

el("btnSaveSkip").addEventListener("click", async () => {
  try {
    const key = el("owmKey").value || "";
    const lat = parseFloat(el("owmLat").value || "0");
    const lon = parseFloat(el("owmLon").value || "0");
    const interval = parseInt(el("owmInterval").value || "5", 10);

    const s = await callApi(() => window.pywebview.api.skip_remote_and_save_owm(key, lat, lon, interval));
    setAlert(s.last_error || "");
    await refresh();
  } catch {}
});

// ждём, пока pywebview поднимет bridge
window.addEventListener("pywebviewready", async () => {
  apiReady = true;
  setTab("remote");
  await refresh();
  setInterval(() => refresh().catch(()=>{}), 2000);
});