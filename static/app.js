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

function mcDashCard(name, notes, cls, label, href) {
  const card = document.createElement(href ? "a" : "div");
  if (href) card.href = href;
  card.className = "mc-card" + (href ? "" : " is-static");
  const top = document.createElement("span");
  top.className = "mc-card-top";
  const nameEl = document.createElement("span");
  nameEl.className = "mc-card-name";
  nameEl.textContent = name;
  const pill = document.createElement("span");
  pill.className = "pill pill-sm";
  setPill(pill, cls, label);
  top.append(nameEl, pill);
  card.append(top);
  for (const text of notes) {
    if (!text) continue;
    const meta = document.createElement("span");
    meta.className = "mc-card-meta";
    meta.textContent = text;
    card.append(meta);
  }
  return card;
}

function renderMinecraft(mc) {
  const list = $("mc-dash-rows");
  if (!list) return;
  list.innerHTML = "";
  if (!mc || !mc.configured) {
    list.append(mcDashCard("Minecraft", ["Add MINECRAFT to config.py"], "muted", "Not set up", null));
    return;
  }
  if (mc.state === "agent-offline") {
    list.append(mcDashCard(mc.name || "Main PC", ["Agent not answering"], "muted", "PC unreachable", null));
    return;
  }
  const servers = mc.servers || [];
  if (!servers.length) {
    list.append(mcDashCard(mc.name || "Main PC", ["No servers yet"], "muted", "No servers", "/minecraft"));
    return;
  }
  for (const server of servers) {
    const state = server.state in MC_DASH_STATES ? server.state : "agent-offline";
    const [cls, label] = MC_DASH_STATES[state];
    const notes = [];
    if (state === "online") {
      const max = server.max_players;
      notes.push(max ? `${server.player_count ?? 0} / ${max} players` : `${server.player_count ?? 0} players`);
      if (server.players && server.players.length) notes.push(server.players.join(", "));
    } else if (state === "starting" || state === "stopping") {
      notes.push("Please wait…");
    } else if (state === "offline") {
      notes.push(server.last_error ? "No players · last start failed" : "No players");
    }
    list.append(mcDashCard(server.name || "Server", notes, cls, label, `/minecraft?server=${encodeURIComponent(server.id)}`));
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
    renderPihole(data.pihole);
    renderAlerts(data.alerts);
  } catch (err) {
    setPill($("overall"), "bad", "No data");
    $("net").textContent = "Offline";
  }
}

function piholeRow(name, value) {
  const li = document.createElement("li");
  li.className = "row";
  const label = document.createElement("span");
  label.className = "row-name";
  label.textContent = name;
  const val = document.createElement("span");
  val.className = "row-value";
  val.textContent = value;
  li.append(label, val);
  return li;
}

function renderPihole(pihole) {
  const list = $("pihole-rows");
  if (!list) return;
  list.innerHTML = "";
  if (!pihole || !pihole.ok) {
    list.append(piholeRow("Stats", pihole && pihole.message ? pihole.message : "No data"));
    return;
  }
  const fmt = (n) => Number(n ?? 0).toLocaleString();
  list.append(piholeRow("Queries (24 h)", fmt(pihole.total)));
  list.append(piholeRow("Blocked", `${fmt(pihole.blocked)} (${Number(pihole.percent_blocked ?? 0).toFixed(1)}%)`));
  if (pihole.clients !== null && pihole.clients !== undefined) {
    list.append(piholeRow("Active clients", fmt(pihole.clients)));
  }
}

document.querySelectorAll(".svc-restart").forEach((btn) => {
  btn.addEventListener("click", async () => {
    const label = btn.dataset.label;
    if (!confirm(`Restart ${label}?`)) return;
    const msg = $("svc-message");
    btn.disabled = true;
    if (msg) msg.textContent = `Restarting ${label}…`;
    try {
      const res = await fetch(`/api/services/${encodeURIComponent(btn.dataset.restart)}/restart`, {
        method: "POST",
        headers: { "X-Requested-With": "homelab-panel" },
      });
      if (res.status === 401) {
        window.location.href = "/login";
        return;
      }
      const data = await res.json().catch(() => ({}));
      if (msg) {
        msg.textContent = data.ok ? data.message || `Restarted ${label}.` : `Error: ${data.message || `HTTP ${res.status}`}`;
      }
    } catch (err) {
      if (msg) msg.textContent = "Error: cannot reach the dashboard.";
    }
    btn.disabled = false;
    refresh();
  });
});

refresh();
setInterval(refresh, POLL_MS);
