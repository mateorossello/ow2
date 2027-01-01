let ws = null;
let reconnectTimer = null;

const el = {
  panelBadge: document.getElementById("panelBadge"),
  alertBanner: document.getElementById("alertBanner"),
  alertText: document.getElementById("alertText"),
  statusCard: document.getElementById("statusCard"),
  modeLabel: document.getElementById("modeLabel"),
  lastUpdate: document.getElementById("lastUpdate"),
  liveList: document.getElementById("liveList"),
  panelList: document.getElementById("panelList"),
};

const modeButtons = document.querySelectorAll("[data-mode]");
const tabButtons = document.querySelectorAll("[data-tab]");

function beepAlert() {
  try {
    const ctx = new AudioContext();
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = "square";
    osc.frequency.value = 880;
    gain.gain.value = 0.15;
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start();
    setTimeout(() => {
      osc.stop();
      ctx.close();
    }, 600);
  } catch {}
}

async function api(path, method = "GET", body = null) {
  const res = await fetch(path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : null,
  });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}

async function sendMode(mode) {
  try {
    await api("/api/mode", "POST", { mode });
  } catch (e) {
    console.error(e);
  }
}

function renderList(ul, items, emptyText, mapRow) {
  ul.innerHTML = "";
  if (!items || items.length === 0) {
    const li = document.createElement("li");
    li.className = "sub";
    li.textContent = emptyText;
    ul.appendChild(li);
    return;
  }

  items.forEach((item) => {
    const { left, right } = mapRow(item);
    const li = document.createElement("li");

    const leftSpan = document.createElement("span");
    leftSpan.textContent = left;

    const rightSpan = document.createElement("span");
    rightSpan.className = "sub";
    rightSpan.textContent = right;

    li.append(leftSpan, rightSpan);
    ul.appendChild(li);
  });
}

function setControlsEnabled(enabled) {
  modeButtons.forEach((btn) => {
    btn.disabled = !enabled;
  });
}

function setOffline() {
  el.panelBadge.textContent = "Offline";
  el.panelBadge.className = "badge error";
  setControlsEnabled(false);
}

function render(state) {
  el.panelBadge.textContent = state.connected ? "Online" : "Offline";
  el.panelBadge.className = "badge " + (state.connected ? "ok" : "error");
  setControlsEnabled(Boolean(state.connected));

  el.statusCard.className = "card status-box " + state.mode;
  el.modeLabel.textContent = state.mode_label;
  el.lastUpdate.textContent = state.last_update
    ? "Última actualización - " + state.last_update
    : "Cargando";

  if (state.alarm_triggered) {
    el.alertBanner.classList.add("active");
    el.alertText.textContent = `${state.triggered_zone_name} - ${state.triggered_at}`;
  } else {
    el.alertBanner.classList.remove("active");
  }

  renderList(el.liveList, state.live_events, "Sin eventos recientes", (ev) => ({
    left: ev.detail,
    right: ev.time.slice(11),
  }));

  renderList(el.panelList, state.panel_history, "Sin historial", (ev) => ({
    left: ev.zone_name,
    right: ev.time,
  }));
}

function showTab(tab) {
  tabButtons.forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tab === tab);
  });
  el.liveList.classList.toggle("hidden", tab !== "live");
  el.panelList.classList.toggle("hidden", tab !== "panel");
}

function connectWS() {
  if (
    ws &&
    (ws.readyState === WebSocket.OPEN || ws.readyState === WebSocket.CONNECTING)
  ) {
    return;
  }

  clearTimeout(reconnectTimer);
  const proto = location.protocol === "https:" ? "wss" : "ws";
  const socket = new WebSocket(`${proto}://${location.host}/ws`);
  ws = socket;

  socket.onmessage = (e) => {
    try {
      const msg = JSON.parse(e.data);
      render(msg.data);
      if (msg.type === "alarm") beepAlert();
    } catch (err) {
      console.error(err);
    }
  };

  socket.onclose = () => {
    if (ws !== socket) return;
    ws = null;
    setOffline();
    reconnectTimer = setTimeout(connectWS, 2500);
  };
}

// Eventos

modeButtons.forEach((btn) => {
  btn.addEventListener("click", () => sendMode(btn.dataset.mode));
});

tabButtons.forEach((btn) => {
  btn.addEventListener("click", () => showTab(btn.dataset.tab));
});

document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible") connectWS();
});

setControlsEnabled(false);
connectWS();
