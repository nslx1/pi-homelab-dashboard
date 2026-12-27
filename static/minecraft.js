const MC_POLL_MS = 2500;

const mc$ = (id) => document.getElementById(id);

const MC_STATES = {
  offline: ["bad", "Offline"],
  starting: ["warn", "Starting"],
  online: ["ok", "Online"],
  stopping: ["warn", "Stopping"],
  "agent-offline": ["muted", "PC unreachable"],
  "not-configured": ["muted", "Not set up"],
  empty: ["muted", "No servers"],
};

let mcServers = [];
let mcCurrent = "";

function mcPill(el, cls, label) {
  el.textContent = label;
  el.classList.remove("is-ok", "is-bad", "is-warn", "pill-muted");
  if (cls === "ok") el.classList.add("is-ok");
  else if (cls === "warn") el.classList.add("is-warn");
  else if (cls === "bad") el.classList.add("is-bad");
  else el.classList.add("pill-muted");
}

function mcSetText(id, text) {
  const el = mc$(id);
  if (el) el.textContent = text || "";
}

function mcMessage(text) {
  mcSetText("mc-message", text);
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

function mcSelected() {
  return mcServers.find((server) => server.id === mcCurrent) || null;
}

function mcSetUrlServer(id) {
  const url = new URL(window.location.href);
  if (id) url.searchParams.set("server", id);
  else url.searchParams.delete("server");
  window.history.replaceState(null, "", url);
}

function mcSelect(id) {
  if (id === mcCurrent) return;
  mcCurrent = id;
  mcSetUrlServer(id);
  mcMessage("");
  mcSetText("file-message", "");
  mc$("mc-console").textContent = "Loading console…";
  refreshMcStatus();
  refreshMcLogs();
}

function mcRenderTabs() {
  const box = mc$("mc-tabs");
  const block = mc$("mc-tabs-block");
  box.innerHTML = "";
  if (mcServers.length < 2) {
    block.hidden = true;
    return;
  }
  block.hidden = false;
  for (const server of mcServers) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "mc-tab" + (server.id === mcCurrent ? " is-active" : "");
    btn.textContent = server.name;
    btn.setAttribute("role", "tab");
    btn.setAttribute("aria-selected", server.id === mcCurrent ? "true" : "false");
    btn.addEventListener("click", () => mcSelect(server.id));
    box.append(btn);
  }
}

function mcButtons(state, server) {
  const known = !!server;
  const running = known && (state === "online" || state === "starting");
  mc$("btn-start").disabled = !(known && state === "offline" && server.can_start);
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

function mcShowEmpty(data, configured, agentOff) {
  const [cls, label] = !configured
    ? MC_STATES["not-configured"]
    : agentOff
      ? MC_STATES["agent-offline"]
      : MC_STATES.empty;
  mcPill(mc$("mc-state"), cls, label);
  mc$("mc-players").textContent = "–";
  mc$("mc-player-names").textContent = "\u00a0";
  mc$("mc-uptime").textContent = "–";
  mc$("mc-since").textContent = agentOff ? "Agent not answering" : "\u00a0";
  mc$("mc-about").textContent = "\u00a0";
  mc$("mc-file").textContent = "\u00a0";
  if (agentOff) mcMessage(data.message || "The agent on the PC is not answering.");
  mcButtons("no-server", null);
  const fileBlock = mc$("mc-file-block");
  if (fileBlock) fileBlock.hidden = true;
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
    mc$("mc-name").textContent = data.name || "Main PC";
    const configured = data.configured !== false;
    const agentOff = configured && data.state === "agent-offline";
    mcServers = configured && !agentOff ? data.servers || [] : [];

    const wanted = new URLSearchParams(window.location.search).get("server") || mcCurrent;
    mcCurrent = mcServers.some((s) => s.id === wanted) ? wanted : mcServers.length ? mcServers[0].id : "";
    mcRenderTabs();

    mc$("mc-setup").hidden = configured;
    mc$("mc-empty").hidden = !(configured && !agentOff && mcServers.length === 0);

    const server = mcSelected();
    if (!server) {
      mcShowEmpty(data, configured, agentOff);
      return;
    }

    const state = server.state in MC_STATES ? server.state : "agent-offline";
    const [cls, label] = MC_STATES[state];
    mcPill(mc$("mc-state"), cls, label);

    const online = state === "online";
    const max = server.max_players;
    if (online && max) {
      mc$("mc-players").textContent = `${server.player_count ?? 0} / ${max}`;
    } else {
      mc$("mc-players").textContent = online ? String(server.player_count ?? 0) : "–";
    }
    mc$("mc-player-names").textContent = online
      ? server.players && server.players.length
        ? server.players.join(", ")
        : "No players online"
      : "\u00a0";

    if ((online || state === "starting") && server.since) {
      mc$("mc-uptime").textContent = mcUptime(Date.now() / 1000 - server.since);
      mc$("mc-since").textContent = `Since ${new Date(server.since * 1000).toLocaleTimeString()}`;
    } else {
      mc$("mc-uptime").textContent = "–";
      mc$("mc-since").textContent = "\u00a0";
    }

    const about = [];
    if (server.motd) about.push(`MOTD: ${server.motd}`);
    if (server.port) about.push(`Port ${server.port}`);
    if (server.level_name) about.push(`World “${server.level_name}”`);
    mc$("mc-about").textContent = about.length ? about.join(" · ") : "\u00a0";
    mc$("mc-file").textContent = server.can_start
      ? `Start: ${server.command}`
      : "No start file yet. Upload a .jar or .bat file below.";

    const fileBlock = mc$("mc-file-block");
    if (fileBlock) {
      fileBlock.hidden = false;
      mcSetText("mc-file-name", server.name);
      const busy = state === "online" || state === "starting" || state === "stopping";
      mc$("btn-remove").disabled = busy;
    }
    if (state === "offline" && server.last_error) mcMessage(`Last error: ${server.last_error}`);
    mcButtons(state, server);
  } catch (err) {
    mcPill(mc$("mc-state"), "muted", "No data");
    mcButtons("no-server", null);
  }
}

async function refreshMcLogs() {
  if (!mcCurrent) {
    mc$("mc-console").textContent = "No output yet.";
    return;
  }
  try {
    const res = await fetch(`/minecraft/api/servers/${encodeURIComponent(mcCurrent)}/logs`, { cache: "no-store" });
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
  if (!mcCurrent) return;
  try {
    const headers = { "X-Requested-With": "minecraft-panel" };
    if (body) headers["Content-Type"] = "application/json";
    const res = await fetch(`/minecraft/api/servers/${encodeURIComponent(mcCurrent)}/${action}`, {
      method: "POST",
      headers,
      body: body ? JSON.stringify(body) : undefined,
    });
    if (res.status === 401) {
      window.location.href = "/login";
      return;
    }
    const data = await res.json().catch(() => ({}));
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

const fileForm = mc$("file-form");
if (fileForm) {
  fileForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!mcCurrent) return;
    const input = mc$("file-input");
    if (!input.files || !input.files.length) {
      mcSetText("file-message", "Choose a .jar or .bat file first.");
      return;
    }
    const form = new FormData();
    form.append("file", input.files[0]);
    const btn = mc$("btn-upload");
    btn.disabled = true;
    mcSetText("file-message", "Uploading…");
    try {
      const res = await fetch(`/minecraft/api/servers/${encodeURIComponent(mcCurrent)}/file`, {
        method: "POST",
        headers: { "X-Requested-With": "minecraft-panel" },
        body: form,
      });
      if (res.status === 401) {
        window.location.href = "/login";
        return;
      }
      const data = await res.json().catch(() => ({}));
      if (data.ok) {
        mcSetText("file-message", data.message || "File saved.");
        input.value = "";
      } else {
        mcSetText("file-message", `Error: ${data.message || `HTTP ${res.status}`}`);
      }
    } catch (err) {
      mcSetText("file-message", "Error: cannot reach the dashboard.");
    }
    btn.disabled = false;
    refreshMcStatus();
  });
}

const addForm = mc$("add-form");
if (addForm) {
  addForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const name = mc$("add-name").value.trim();
    if (!name) {
      mcSetText("add-message", "Type a name for the server.");
      return;
    }
    const form = new FormData(addForm);
    for (const key of ["folder", "command", "memory"]) {
      if (!String(form.get(key) || "").trim()) form.delete(key);
    }
    const fileInput = mc$("add-file");
    if (!fileInput.files || !fileInput.files.length) form.delete("file");
    const btn = mc$("btn-add");
    btn.disabled = true;
    mcSetText("add-message", "Adding the server…");
    try {
      const res = await fetch("/minecraft/api/servers", {
        method: "POST",
        headers: { "X-Requested-With": "minecraft-panel" },
        body: form,
      });
      if (res.status === 401) {
        window.location.href = "/login";
        return;
      }
      const data = await res.json().catch(() => ({}));
      if (data.ok) {
        mcSetText("add-message", data.message || "Server added.");
        addForm.reset();
        mcMessage("");
        if (data.id) {
          mcCurrent = data.id;
          mcSetUrlServer(data.id);
          mc$("mc-console").textContent = "No output yet.";
        }
      } else {
        mcSetText("add-message", `Error: ${data.message || `HTTP ${res.status}`}`);
        if (data.id) {
          mcCurrent = data.id;
          mcSetUrlServer(data.id);
        }
      }
    } catch (err) {
      mcSetText("add-message", "Error: cannot reach the dashboard.");
    }
    btn.disabled = false;
    refreshMcStatus();
    refreshMcLogs();
  });
}

const removeBtn = mc$("btn-remove");
if (removeBtn) {
  removeBtn.addEventListener("click", async () => {
    const server = mcSelected();
    if (!server) return;
    if (!confirm(`Remove ${server.name} from the panel? Its files on the PC stay.`)) return;
    removeBtn.disabled = true;
    try {
      const res = await fetch(`/minecraft/api/servers/${encodeURIComponent(server.id)}/remove`, {
        method: "POST",
        headers: { "X-Requested-With": "minecraft-panel" },
      });
      if (res.status === 401) {
        window.location.href = "/login";
        return;
      }
      const data = await res.json().catch(() => ({}));
      if (data.ok) {
        mcCurrent = "";
        mcSetUrlServer("");
        mcMessage(data.message || "Server removed.");
        mcSetText("file-message", "");
      } else {
        mcSetText("file-message", `Error: ${data.message || `HTTP ${res.status}`}`);
      }
    } catch (err) {
      mcSetText("file-message", "Error: cannot reach the dashboard.");
    }
    removeBtn.disabled = false;
    refreshMcStatus();
    refreshMcLogs();
  });
}

refreshMcStatus();
refreshMcLogs();
setInterval(refreshMcStatus, MC_POLL_MS);
setInterval(refreshMcLogs, MC_POLL_MS);
