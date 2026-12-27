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
let mcSettingsFor = "";
let mcBackupWas = false;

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
  mcSettingsFor = "";
  mcBackupWas = false;
  mcSetUrlServer(id);
  mcMessage("");
  mcSetText("file-message", "");
  mcSetText("settings-message", "");
  mcSetText("backup-message", "");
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
  for (const id of ["mc-players", "mc-uptime", "mc-ram", "mc-cpu"]) mc$(id).textContent = "–";
  mc$("mc-player-names").textContent = "\u00a0";
  mc$("mc-since").textContent = agentOff ? "Agent not answering" : "\u00a0";
  mc$("mc-ram-sub").textContent = "\u00a0";
  mc$("mc-cpu-sub").textContent = "\u00a0";
  mc$("mc-about").textContent = "\u00a0";
  mc$("mc-file").textContent = "\u00a0";
  if (agentOff) mcMessage(data.message || "The agent on the PC is not answering.");
  mcButtons("no-server", null);
  const fileBlock = mc$("mc-file-block");
  if (fileBlock) fileBlock.hidden = true;
  const backupBlock = mc$("backup-block");
  if (backupBlock) backupBlock.hidden = true;
  const settingsFold = mc$("settings-fold");
  if (settingsFold) settingsFold.closest("section").hidden = true;
}

/* ---------- live stats, settings, files, backups (admin parts) ---------- */

function mcRenderStats(server) {
  const stats = server.stats || null;
  if (!stats) {
    mc$("mc-ram").textContent = "–";
    mc$("mc-ram-sub").textContent = "\u00a0";
    mc$("mc-cpu").textContent = "–";
    mc$("mc-cpu-sub").textContent = "\u00a0";
    return;
  }
  const ram = stats.ram_mb >= 1024 ? `${(stats.ram_mb / 1024).toFixed(2)} GB` : `${Math.round(stats.ram_mb)} MB`;
  mc$("mc-ram").textContent = ram;
  mc$("mc-ram-sub").textContent = `${stats.processes || 1} ${stats.processes === 1 ? "process" : "processes"}`;
  const cpu = stats.cpu_pct;
  mc$("mc-cpu").textContent = cpu === null || cpu === undefined ? "–" : `${cpu}%`;
  mc$("mc-cpu-sub").textContent = cpu === null || cpu === undefined ? "waiting for a sample" : "of the PC";
}

function mcFillSettings(server) {
  if (!server || !mc$("settings-form")) return;
  mc$("set-name").value = server.name || "";
  mc$("set-memory").value = server.memory_gb ?? 2;
  mc$("set-port").value = server.port ?? "";
  mc$("set-command").value = server.custom_command || "";
  mc$("set-autostart").checked = !!server.autostart;
  mc$("set-autorestart").checked = !!server.auto_restart;
  const select = mc$("set-file");
  select.innerHTML = "";
  const files = (server.files || []).map((f) => f.name);
  if (server.file && !files.includes(server.file)) files.unshift(server.file);
  if (!server.file) {
    const none = document.createElement("option");
    none.value = "";
    none.textContent = "(no start file)";
    select.append(none);
  }
  for (const name of files) {
    const opt = document.createElement("option");
    opt.value = name;
    opt.textContent = name + (name === server.file ? " (start file)" : "");
    select.append(opt);
  }
  select.value = server.file || "";
  mcSettingsFor = server.id;
}

function mcRenderFiles(server) {
  const list = mc$("file-list");
  if (!list) return;
  list.innerHTML = "";
  const files = server.files || [];
  if (!files.length) {
    const li = document.createElement("li");
    const span = document.createElement("span");
    span.className = "file-name file-empty";
    span.textContent = "No .jar or .bat files in the folder yet.";
    li.append(span);
    list.append(li);
    return;
  }
  for (const f of files) {
    const li = document.createElement("li");
    const span = document.createElement("span");
    span.className = "file-name";
    span.textContent = f.name;
    const meta = document.createElement("span");
    meta.className = "file-meta";
    meta.textContent = `${f.size_mb} MB${f.name === server.file ? " · start file" : ""}`;
    span.append(meta);
    li.append(span);
    const del = document.createElement("button");
    del.type = "button";
    del.className = "btn btn-sm";
    del.textContent = "Delete";
    del.disabled = f.name === server.file;
    if (f.name === server.file) del.title = "This is the start file. Pick a different start file first.";
    del.addEventListener("click", () => mcDeleteFile(server.id, f.name));
    li.append(del);
    list.append(li);
  }
}

function mcRenderBackups(server) {
  const list = mc$("backup-list");
  const btn = mc$("btn-backup");
  if (!list || !btn) return;
  const running = !!server.backup_running;
  btn.disabled = running;
  btn.textContent = running ? "Backing up…" : "Back up world now";
  if (running) {
    mcSetText("backup-message", "Backup in progress. You can keep using the panel.");
  } else if (mcBackupWas) {
    if (server.backup_error) mcSetText("backup-message", `Error: last backup failed: ${server.backup_error}`);
    else if ((server.backups || []).length) mcSetText("backup-message", `Backup saved: ${server.backups[0].name}`);
  }
  if (!running && server.backup_error) mcSetText("backup-message", `Error: last backup failed: ${server.backup_error}`);
  mcBackupWas = running;
  list.innerHTML = "";
  const backups = server.backups || [];
  if (!backups.length) {
    const li = document.createElement("li");
    const span = document.createElement("span");
    span.className = "file-name file-empty";
    span.textContent = "No backups yet.";
    li.append(span);
    list.append(li);
    return;
  }
  for (const b of backups) {
    const li = document.createElement("li");
    const name = document.createElement("span");
    name.className = "file-name";
    name.textContent = b.name;
    const meta = document.createElement("span");
    meta.className = "file-meta";
    meta.textContent = `${b.size_mb} MB · ${new Date(b.time * 1000).toLocaleString()}`;
    name.append(meta);
    li.append(name);
    list.append(li);
  }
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
    const fileBlock = mc$("mc-file-block");
    if (fileBlock) fileBlock.hidden = false;
    const backupBlock = mc$("backup-block");
    if (backupBlock) backupBlock.hidden = false;
    const settingsFold = mc$("settings-fold");
    if (settingsFold) settingsFold.closest("section").hidden = false;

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
    mcRenderStats(server);

    const about = [];
    if (server.motd) about.push(`MOTD: ${server.motd}`);
    if (server.port) about.push(`Port ${server.port}`);
    if (server.level_name) about.push(`World “${server.level_name}”`);
    mc$("mc-about").textContent = about.length ? about.join(" · ") : "\u00a0";
    mc$("mc-file").textContent = server.can_start
      ? `Start: ${server.command}`
      : "No start file yet. Upload a .jar or .bat file below.";

    if (MC_ROLE === "admin") {
      mcSetText("mc-file-name", server.name);
      const busy = state === "online" || state === "starting" || state === "stopping";
      mc$("btn-remove").disabled = busy;
      mcRenderFiles(server);
      mcRenderBackups(server);
      const fold = mc$("settings-fold");
      if (fold && !fold.open && mcSettingsFor !== server.id) mcFillSettings(server);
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

async function mcPost(url, payload) {
  const headers = { "X-Requested-With": "minecraft-panel" };
  if (payload !== undefined) headers["Content-Type"] = "application/json";
  const res = await fetch(url, {
    method: "POST",
    headers,
    body: payload !== undefined ? JSON.stringify(payload) : undefined,
  });
  if (res.status === 401) {
    window.location.href = "/login";
    return { status: 401, data: {} };
  }
  const data = await res.json().catch(() => ({}));
  return { status: res.status, data };
}

async function mcAction(action, body) {
  if (!mcCurrent) return;
  let result;
  try {
    result = await mcPost(`/minecraft/api/servers/${encodeURIComponent(mcCurrent)}/${action}`, body);
  } catch (err) {
    mcMessage("Error: cannot reach the dashboard.");
    return;
  }
  const data = result.data || {};
  if (data.ok) mcMessage(data.message || "");
  else mcMessage(`Error: ${data.message || `HTTP ${result.status}`}`);
  refreshMcStatus();
  refreshMcLogs();
}

function mcProgress(id, percent) {
  const bar = mc$(id);
  if (!bar) return;
  const fill = bar.querySelector(".bar-fill");
  if (percent === null) {
    bar.hidden = true;
    if (fill) fill.style.width = "0%";
    return;
  }
  bar.hidden = false;
  if (fill) fill.style.width = `${Math.max(0, Math.min(100, percent))}%`;
}

function mcUpload(url, formData, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", url);
    xhr.setRequestHeader("X-Requested-With", "minecraft-panel");
    xhr.upload.addEventListener("progress", (event) => {
      if (event.lengthComputable && onProgress) onProgress(Math.round((event.loaded / event.total) * 100));
    });
    xhr.addEventListener("load", () => {
      let data = {};
      try {
        data = JSON.parse(xhr.responseText);
      } catch (err) {
        data = {};
      }
      resolve({ status: xhr.status, data });
    });
    xhr.addEventListener("error", () => reject(new Error("network")));
    xhr.send(formData);
  });
}

async function mcDeleteFile(serverId, name) {
  if (!confirm(`Delete ${name} from the server folder on the PC?`)) return;
  try {
    const result = await mcPost(`/minecraft/api/servers/${encodeURIComponent(serverId)}/delete_file`, { name });
    const data = result.data || {};
    mcSetText("file-message", data.ok ? data.message || "Deleted." : `Error: ${data.message || `HTTP ${result.status}`}`);
  } catch (err) {
    mcSetText("file-message", "Error: cannot reach the dashboard.");
  }
  refreshMcStatus();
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

const settingsFold = mc$("settings-fold");
if (settingsFold) {
  settingsFold.addEventListener("toggle", () => {
    if (settingsFold.open) mcFillSettings(mcSelected());
  });
}

const setFile = mc$("set-file");
if (setFile) {
  setFile.addEventListener("change", () => {
    if (setFile.value) mc$("set-command").value = "";
  });
}

const settingsForm = mc$("settings-form");
if (settingsForm) {
  settingsForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const server = mcSelected();
    if (!server) return;
    const payload = {
      name: mc$("set-name").value.trim(),
      command: mc$("set-command").value.trim(),
      autostart: mc$("set-autostart").checked,
      auto_restart: mc$("set-autorestart").checked,
    };
    const memory = Number(mc$("set-memory").value);
    if (Number.isFinite(memory)) payload.memory_gb = memory;
    const port = mc$("set-port").value.trim();
    if (port) payload.port = Number(port);
    const file = mc$("set-file").value;
    if (file) payload.file = file;
    const btn = mc$("btn-settings");
    btn.disabled = true;
    mcSetText("settings-message", "Saving…");
    try {
      const result = await mcPost(`/minecraft/api/servers/${encodeURIComponent(server.id)}/settings`, payload);
      const data = result.data || {};
      if (data.ok) {
        mcSetText("settings-message", data.message || "Saved.");
        mcSettingsFor = "";
      } else {
        mcSetText("settings-message", `Error: ${data.message || `HTTP ${result.status}`}`);
      }
    } catch (err) {
      mcSetText("settings-message", "Error: cannot reach the dashboard.");
    }
    btn.disabled = false;
    refreshMcStatus();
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
    mcProgress("file-progress", 0);
    try {
      const result = await mcUpload(
        `/minecraft/api/servers/${encodeURIComponent(mcCurrent)}/file`,
        form,
        (pct) => {
          mcProgress("file-progress", pct);
          mcSetText("file-message", `Uploading… ${pct}%`);
        }
      );
      if (result.status === 401) {
        window.location.href = "/login";
        return;
      }
      const data = result.data || {};
      if (data.ok) {
        mcSetText("file-message", data.message || "File saved.");
        input.value = "";
        mcSettingsFor = "";
      } else {
        mcSetText("file-message", `Error: ${data.message || `HTTP ${result.status}`}`);
      }
    } catch (err) {
      mcSetText("file-message", "Error: cannot reach the dashboard.");
    }
    mcProgress("file-progress", null);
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
    const hasFile = !!(fileInput.files && fileInput.files.length);
    if (!hasFile) form.delete("file");
    const btn = mc$("btn-add");
    btn.disabled = true;
    mcSetText("add-message", hasFile ? "Adding the server and sending the file…" : "Adding the server…");
    mcProgress("add-progress", hasFile ? 0 : null);
    try {
      const result = await mcUpload("/minecraft/api/servers", form, (pct) => {
        if (hasFile) {
          mcProgress("add-progress", pct);
          mcSetText("add-message", `Sending the file… ${pct}%`);
        }
      });
      if (result.status === 401) {
        window.location.href = "/login";
        return;
      }
      const data = result.data || {};
      if (data.ok) {
        mcSetText("add-message", data.message || "Server added.");
        addForm.reset();
        mcMessage("");
        if (data.id) {
          mcCurrent = data.id;
          mcSettingsFor = "";
          mcSetUrlServer(data.id);
          mc$("mc-console").textContent = "No output yet.";
        }
      } else {
        mcSetText("add-message", `Error: ${data.message || `HTTP ${result.status}`}`);
        if (data.id) {
          mcCurrent = data.id;
          mcSettingsFor = "";
          mcSetUrlServer(data.id);
        }
      }
    } catch (err) {
      mcSetText("add-message", "Error: cannot reach the dashboard.");
    }
    mcProgress("add-progress", null);
    btn.disabled = false;
    refreshMcStatus();
    refreshMcLogs();
  });
}

const backupBtn = mc$("btn-backup");
if (backupBtn) {
  backupBtn.addEventListener("click", async () => {
    const server = mcSelected();
    if (!server) return;
    backupBtn.disabled = true;
    mcSetText("backup-message", "Starting the backup…");
    try {
      const result = await mcPost(`/minecraft/api/servers/${encodeURIComponent(server.id)}/backup`, {});
      const data = result.data || {};
      if (!data.ok) mcSetText("backup-message", `Error: ${data.message || `HTTP ${result.status}`}`);
      else mcSetText("backup-message", data.message || "Backup started.");
    } catch (err) {
      mcSetText("backup-message", "Error: cannot reach the dashboard.");
    }
    refreshMcStatus();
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
      const result = await mcPost(`/minecraft/api/servers/${encodeURIComponent(server.id)}/remove`, {});
      const data = result.data || {};
      if (data.ok) {
        mcCurrent = "";
        mcSettingsFor = "";
        mcSetUrlServer("");
        mcMessage(data.message || "Server removed.");
        mcSetText("file-message", "");
      } else {
        mcSetText("file-message", `Error: ${data.message || `HTTP ${result.status}`}`);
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
