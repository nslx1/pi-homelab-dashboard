const POLL_MS = 3000;

const $ = (id) => document.getElementById(id);

function setPill(el, state, label) {
  el.textContent = label;
  el.classList.remove("is-ok", "is-bad", "is-warn", "pill-muted");
  if (state === "ok") el.classList.add("is-ok");
  else if (state === "warn") el.classList.add("is-warn");
  else if (state === "bad") el.classList.add("is-bad");
  else el.classList.add("pill-muted");
}

function setValue(el, text, state) {
  el.textContent = text;
  el.classList.remove("is-ok", "is-bad", "is-warn");
  if (state) el.classList.add(`is-${state}`);
}

function percentState(pct, warn = 80, bad = 90) {
  if (pct >= bad) return "bad";
  if (pct >= warn) return "warn";
  return null;
}

function tempState(temp) {
  if (temp === null || temp === undefined) return null;
  if (temp >= 80) return "bad";
  if (temp >= 70) return "warn";
  return null;
}

function renderServices(services) {
  for (const service of services) {
    const el = document.querySelector(`[data-unit="${service.unit}"]`);
    if (!el) continue;
    const state = service.state;
    if (state === "not-installed") setPill(el, "muted", "Not installed");
    else if (state === "active" || state === "activating") setPill(el, "ok", "Online");
    else if (state === "unknown") setPill(el, "muted", "Unknown");
    else if (state === "failed") setPill(el, "bad", "Failed");
    else setPill(el, "bad", "Offline");
  }
}

const MC_DASH_STATES = {
  offline: ["bad", "Offline"],
  starting: ["warn", "Starting"],
  online: ["ok", "Online"],
  stopping: ["warn", "Stopping"],
  "agent-offline": ["muted", "PC unreachable"],
  "not-configured": ["muted", "Not set up"],
  empty: ["muted", "No servers"],
};

function mcDashRow(name, note, cls, label, href) {
  const li = document.createElement("li");
  li.className = "row";
  const nameEl = document.createElement("span");
  nameEl.className = "row-name";
  nameEl.textContent = name;
  if (note) {
    const noteEl = document.createElement("span");
    noteEl.className = "row-note";
    noteEl.textContent = note;
    nameEl.append(noteEl);
  }
  const pill = document.createElement(href ? "a" : "span");
  pill.className = "pill pill-muted";
  if (href) pill.href = href;
  setPill(pill, cls, label);
  li.append(nameEl, pill);
  return li;
}

function renderMinecraft(mc) {
  const list = $("mc-dash-rows");
  if (!list) return;
  list.innerHTML = "";
  if (!mc || !mc.configured) {
    list.append(mcDashRow("Minecraft", "Add MINECRAFT to config.py", "muted", "Not set up", null));
    return;
  }
  if (mc.state === "agent-offline") {
    list.append(mcDashRow(mc.name || "Main PC", "Agent not answering", "muted", "PC unreachable", null));
    return;
  }
  const servers = mc.servers || [];
  if (!servers.length) {
    list.append(mcDashRow(mc.name || "Main PC", "No servers yet", "muted", "No servers", "/minecraft"));
    return;
  }
  for (const server of servers) {
    const state = server.state in MC_DASH_STATES ? server.state : "agent-offline";
    const [cls, label] = MC_DASH_STATES[state];
    let note = "";
    if (state === "online") {
      const count = `${server.player_count ?? 0}${server.max_players ? ` / ${server.max_players}` : ""} players`;
      note = server.players && server.players.length ? `${count} · ${server.players.join(", ")}` : count;
    } else if (state === "offline" && server.last_error) {
      note = "Last start failed";
    }
    list.append(mcDashRow(server.name || "Server", note, cls, label, `/minecraft?server=${encodeURIComponent(server.id)}`));
  }
}

function renderAlerts(alerts) {
  const list = $("alerts");
  list.innerHTML = "";
  if (!alerts || alerts.length === 0) {
    const li = document.createElement("li");
    li.className = "alert alert-dim";
    li.textContent = "No alerts. Everything looks good.";
    list.append(li);
    return;
  }
  for (const alert of alerts) {
    const li = document.createElement("li");
    li.className = `alert alert-${alert.level}`;
    const time = document.createElement("span");
    time.className = "alert-time";
    time.textContent = alert.time;
    const msg = document.createElement("span");
    msg.className = "alert-msg";
    msg.textContent = alert.message;
    li.append(time, msg);
    list.append(li);
  }
}

async function refresh() {
  try {
    const res = await fetch("/api/stats", { cache: "no-store" });
    if (res.status === 401 || res.status === 403) {
      window.location.href = res.status === 401 ? "/login" : "/minecraft";
      return;
    }
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();

    $("host").textContent = data.host;
    $("clock").textContent = data.time;

    const overall = data.overall;
    if (overall === "online") setPill($("overall"), "ok", "Online");
    else if (overall === "degraded") setPill($("overall"), "warn", "Degraded");
    else setPill($("overall"), "bad", "Offline");

    setValue($("cpu"), `${data.cpu.pct}%`, percentState(data.cpu.pct, 80, 90));
    $("cpu-sub").textContent = `${data.cpu.cores} cores${data.cpu.load !== null ? ` · load ${data.cpu.load}` : ""}`;

    setValue($("ram"), `${data.mem.pct}%`, percentState(data.mem.pct, 85, 92));
    $("ram-sub").textContent = `${data.mem.used_gb} of ${data.mem.total_gb} GB`;

    setValue($("disk"), `${data.disk.pct}%`, percentState(data.disk.pct, 80, 90));
    $("disk-sub").textContent = `${data.disk.free_gb} GB free of ${data.disk.total_gb} GB`;

    setValue($("temp"), data.temp === null ? "n/a" : `${data.temp.toFixed(1)}°C`, tempState(data.temp));
    $("temp-sub").textContent = data.throttled ? `Power ${data.throttled}` : "No power data";

    setValue($("uptime"), data.uptime, null);
    $("uptime-sub").textContent = "Since last boot";

    setValue($("net"), data.net.online ? "Connected" : "Offline", data.net.online ? "ok" : "bad");
    $("net-sub").textContent = data.net.online
      ? `${data.net.ip ?? "no IP"} · ${data.net.ms} ms`
      : "No answer from 1.1.1.1";

    renderServices(data.services);
    renderMinecraft(data.minecraft);
    renderAlerts(data.alerts);
  } catch (err) {
    setPill($("overall"), "bad", "No data");
    $("net").textContent = "Offline";
  }
}

refresh();
setInterval(refresh, POLL_MS);
