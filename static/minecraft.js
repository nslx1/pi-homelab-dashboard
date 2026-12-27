const MC_POLL_MS = 2500;

const mc$ = (id) => document.getElementById(id);

const MC_STATES = {
  offline: ["bad", "Offline"],
  starting: ["warn", "Starting"],
  online: ["ok", "Online"],
  stopping: ["warn", "Stopping"],
  "agent-offline": ["muted", "PC unreachable"],
  "not-configured": ["muted", "Not set up"],
};

function mcPill(el, cls, label) {
  el.textContent = label;
  el.classList.remove("is-ok", "is-bad", "is-warn", "pill-muted");
  if (cls === "ok") el.classList.add("is-ok");
  else if (cls === "warn") el.classList.add("is-warn");
  else if (cls === "bad") el.classList.add("is-bad");
  else el.classList.add("pill-muted");
}

function mcMessage(text) {
  const el = mc$("mc-message");
  if (el) el.textContent = text || "";
}

function mcUptime(seconds) {
  const total = Math.max(0, Math.floor(seconds));
  const days = Math.floor(total / 86400);
  const hours = Math.floor((total % 86400) / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  if (days) return `${days}d ${hours}h`;
  if (hours) return `${hours}h ${minutes}m`;
  return `${minutes}m`;
}

function mcButtons(state) {
  const running = state === "online" || state === "starting";
  mc$("btn-start").disabled = state !== "offline";
  mc$("btn-restart").disabled = !running;

  const canUseAdmin = MC_ROLE === "admin";
  const stop = mc$("btn-stop");
  if (stop) stop.disabled = !running;
  const commandReady = canUseAdmin && state === "online";
  const input = mc$("cmd-input");
  const send = mc$("btn-send");
  if (input) input.disabled = !commandReady;
  if (send) send.disabled = !commandReady;
  document.querySelectorAll("[data-cmd]").forEach((btn) => {
    btn.disabled = !commandReady;
  });
}

async function refreshMcStatus() {
  try {
    const res = await fetch("/minecraft/api/status", { cache: "no-store" });
    if (res.status === 401) {
      window.location.href = "/login";
      return;
    }
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    const state = data.state in MC_STATES ? data.state : "agent-offline";
    const [cls, label] = MC_STATES[state];
    mcPill(mc$("mc-state"), cls, label);
    mc$("mc-name").textContent = data.name || "Main PC";
    mc$("mc-setup").hidden = state !== "not-configured";

    const online = state === "online";
    const max = data.max_players;
    if (online && max) {
      mc$("mc-players").textContent = `${data.player_count ?? 0} / ${max}`;
    } else {
      mc$("mc-players").textContent = online ? String(data.player_count ?? 0) : "–";
    }
    mc$("mc-player-names").textContent = online
      ? (data.players && data.players.length ? data.players.join(", ") : "No players online")
      : "\u00a0";

    if ((online || state === "starting") && data.since) {
      mc$("mc-uptime").textContent = mcUptime(Date.now() / 1000 - data.since);
      mc$("mc-since").textContent = `Since ${new Date(data.since * 1000).toLocaleTimeString()}`;
    } else {
      mc$("mc-uptime").textContent = "–";
      mc$("mc-since").textContent = state === "agent-offline" ? "Agent not answering" : "\u00a0";
    }

    const about = [];
    if (data.motd) about.push(`MOTD: ${data.motd}`);
    if (data.port) about.push(`Port ${data.port}`);
    if (data.level_name) about.push(`World “${data.level_name}”`);
    mc$("mc-about").textContent = about.length ? about.join(" · ") : "\u00a0";

    if (state === "agent-offline" && data.message) mcMessage(data.message);
    else if (state === "offline" && data.last_error) mcMessage(`Last error: ${data.last_error}`);
    mcButtons(state);
  } catch (err) {
    mcPill(mc$("mc-state"), "muted", "No data");
    mcButtons("agent-offline");
  }
}

async function refreshMcLogs() {
  try {
    const res = await fetch("/minecraft/api/logs", { cache: "no-store" });
    if (!res.ok) return;
    const data = await res.json();
    const box = mc$("mc-console");
    const atBottom = box.scrollTop + box.clientHeight >= box.scrollHeight - 30;
    const lines = data.lines || [];
    box.textContent = lines.length ? lines.join("\n") : "No output yet.";
    if (atBottom) box.scrollTop = box.scrollHeight;
  } catch (err) {
    /* keep the last console text */
  }
}

async function mcAction(action, body) {
  try {
    const headers = { "X-Requested-With": "minecraft-panel" };
    if (body) headers["Content-Type"] = "application/json";
    const res = await fetch(`/minecraft/api/${action}`, {
      method: "POST",
      headers,
      body: body ? JSON.stringify(body) : undefined,
    });
    if (res.status === 401) {
      window.location.href = "/login";
      return;
    }
    const data = await res.json();
    if (data.ok) mcMessage(data.message || "");
    else mcMessage(`Error: ${data.message || `HTTP ${res.status}`}`);
  } catch (err) {
    mcMessage("Error: cannot reach the dashboard.");
  }
  refreshMcStatus();
  refreshMcLogs();
}

mc$("btn-start").addEventListener("click", () => mcAction("start"));
mc$("btn-restart").addEventListener("click", () => {
  if (confirm("Restart the Minecraft server?")) mcAction("restart");
});
const stopBtn = mc$("btn-stop");
if (stopBtn) {
  stopBtn.addEventListener("click", () => {
    if (confirm("Stop the Minecraft server?")) mcAction("stop");
  });
}

document.querySelectorAll("[data-cmd]").forEach((btn) => {
  btn.addEventListener("click", () => mcAction("command", { command: btn.dataset.cmd }));
});

const cmdForm = mc$("cmd-form");
if (cmdForm) {
  cmdForm.addEventListener("submit", (event) => {
    event.preventDefault();
    const input = mc$("cmd-input");
    const command = input.value.trim();
    if (!command) return;
    input.value = "";
    mcAction("command", { command });
  });
}

refreshMcStatus();
refreshMcLogs();
setInterval(refreshMcStatus, MC_POLL_MS);
setInterval(refreshMcLogs, MC_POLL_MS);
