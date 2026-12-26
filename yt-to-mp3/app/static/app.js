"use strict";

const $ = (selector, root = document) => root.querySelector(selector);

let state = null; // the last answer from /api/state
const rows = new Map(); // track id → its <li>

// --- Talking to the app ------------------------------------------------------------

async function send(method, path, body) {
  const options = { method };
  if (body !== undefined) {
    options.headers = { "Content-Type": "application/json" };
    options.body = JSON.stringify(body);
  }
  try {
    return await fetch(path, options);
  } catch {
    throw new Error("The app isn’t responding.");
  }
}

async function api(method, path, body) {
  const response = await send(method, path, body);
  if (response.status === 204) return null;
  const answer = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(answer.error || `The app answered with error ${response.status}.`);
  return answer;
}

/** Do something, show what went wrong if it fails, then bring the page up to date. */
async function act(action) {
  try {
    await action();
  } catch (error) {
    toast(error.message);
  }
  await refresh();
}

let timer;
async function refresh() {
  clearTimeout(timer);
  try {
    const answer = await api("GET", `/api/state${state ? `?since=${state.version}` : ""}`);
    if (answer) {
      state = answer;
      render();
    }
    $("#offline").hidden = true;
  } catch {
    $("#offline").hidden = false;
  }
  clearTimeout(timer);
  timer = setTimeout(refresh, state?.tracks.some(isBusy) ? 250 : 1500);
}

const isActive = (t) => t.status === "downloading" || t.status === "converting";
const isFinished = (t) => t.status === "ready" || t.status === "failed";
const isBusy = (t) => isActive(t) || (t.status === "queued" && (t.approved || !t.has_names));

// --- Drawing ----------------------------------------------------------------------

const plural = (count, word) => `${count} ${word}${count === 1 ? "" : "s"}`;

function setText(element, text) {
  if (element.textContent !== text) element.textContent = text;
}

function render() {
  const { tracks, settings, tools } = state;
  const count = (status) => tracks.filter((t) => t.status === status).length;
  const ready = count("ready");
  const failed = count("failed");
  const waiting = tracks.filter((t) => t.status === "queued" && !t.approved).length;
  const activeIndex = tracks.findIndex(isActive);
  const batch = tracks.filter((t) => t.approved);
  const running = tools.ready && !batch.every(isFinished);

  renderHeadline();
  renderSettings(settings, running);
  renderTools(tools);
  renderTracks(tracks);

  function renderHeadline() {
    let headline;
    if (!tracks.length) headline = "Nothing queued yet";
    else if (activeIndex >= 0) headline = `Converting track ${activeIndex + 1} of ${tracks.length}`;
    else if (running) headline = "Reading titles";
    else if (waiting) headline = `${plural(tracks.length, "track")} in the queue`;
    else if (!ready) headline = tracks.length === 1 ? "This track failed" : `All ${failed} tracks failed`;
    else if (failed) headline = `${ready} ready, ${failed} failed`;
    else headline = ready === 1 ? "Your track is ready" : `All ${ready} tracks are ready`;
    setText($("#headline"), headline);
    document.title = running ? `${batch.filter((t) => t.status === "ready").length}/${batch.length} · YouTube to MP3` : "YouTube to MP3";

    const parts = ["queued", "downloading", "converting", "ready", "failed"]
      .map((status) => [count(status), status])
      .filter(([number]) => number)
      .map(([number, status]) => `${number} ${status}`);
    setText($("#counts"), tracks.length ? parts.join(", ") : "Paste YouTube links and they show up here, numbered in order.");
    $("#counts").hidden = tracks.length > 0 && tracks.every(isFinished); // the headline already says it

    const share = (t) => (isFinished(t) ? 100 : t.status === "converting" ? 90 : (t.percent || 0) * 0.9);
    const done = batch.length ? Math.round(batch.reduce((sum, t) => sum + share(t), 0) / batch.length) : 0;
    const bar = $("#overall");
    bar.hidden = !running;
    bar.setAttribute("aria-valuenow", done);
    bar.style.setProperty("--done", `${done}%`);

    const start = $("#start");
    setText(start, waiting ? `Convert ${plural(waiting, "track")}` : running ? "Converting…" : "Convert");
    start.disabled = !waiting || !tools.ready;
    if (!downloadingAll) $("#download-all").disabled = !ready;
    $("#retry-all").disabled = !failed;
    $("#clear").disabled = !tracks.length;

    const hint = $("#queue-hint");
    hint.hidden = !tracks.length;
    setText(
      hint,
      ready
        ? `Finished tracks are already in ${settings.output_dir_short}. The download buttons save another copy through your browser.`
        : "Click a title or artist to change it, before or after converting.",
    );
    $("#blank").hidden = tracks.length > 0;
  }
}

function renderSettings(settings, running) {
  const choices = $("#bitrates .choices");
  if (!choices.children.length) {
    for (const kbps of settings.bitrates) {
      const label = document.createElement("label");
      const input = Object.assign(document.createElement("input"), { type: "radio", name: "kbps", value: kbps });
      const text = document.createElement("span");
      text.textContent = kbps;
      label.append(input, text);
      choices.append(label);
    }
  }
  for (const input of choices.querySelectorAll("input")) input.checked = Number(input.value) === settings.kbps;
  $("#clean_titles").checked = settings.clean_titles;
  $("#square_covers").checked = settings.square_covers;
  setText($("#folder"), settings.output_dir_short);
  $("#folder").title = settings.output_dir;
  $("#settings-note").hidden = !running;
}

function renderTools(tools) {
  setText(
    $("#versions"),
    [...tools.checks.filter((c) => c.ok && c.name !== "ffprobe").map((c) => (c.name === "ffmpeg" ? `ffmpeg ${c.version}` : c.version)), `yt-dlp ${tools.ytdlp_version}`].join(", "),
  );
  const old = $("#ytdlp-old");
  old.hidden = !tools.ytdlp_old_days;
  if (tools.ytdlp_old_days) {
    setText($("p", old), `yt-dlp is ${tools.ytdlp_old_days} days old. If downloads fail, update it and restart the app:`);
    setText($("code", old), tools.ytdlp_update);
  }

  const setup = $("#setup");
  const missing = tools.checks.filter((check) => !check.ok);
  setup.hidden = !missing.length;
  const signature = JSON.stringify(missing);
  if (setup.dataset.shown === signature) return;
  setup.dataset.shown = signature;
  $("#missing").replaceChildren(
    ...missing.map((check) => {
      const item = $("#missing-tool").content.cloneNode(true);
      $("h3", item).textContent = check.name;
      $("p", item).textContent = check.problem;
      $(".fixes", item).append(...check.fixes.map(fixLine));
      return item;
    }),
  );
}

/** A command gets a Copy button. Plain advice stays plain text. */
function fixLine(text) {
  if (/^(Or|Install) /.test(text)) {
    const advice = document.createElement("p");
    advice.className = "hint";
    advice.textContent = text;
    return advice;
  }
  const command = $("#ytdlp-old .command").cloneNode(true);
  $("code", command).textContent = text;
  return command;
}

function renderTracks(tracks) {
  const list = $("#tracks");
  const current = new Set(tracks.map((t) => t.id));
  for (const [id, row] of rows) {
    if (!current.has(id)) {
      row.remove();
      rows.delete(id);
    }
  }
  tracks.forEach((track, index) => {
    let row = rows.get(track.id);
    if (!row) {
      row = $("#track-row").content.firstElementChild.cloneNode(true);
      row.dataset.id = track.id;
      rows.set(track.id, row);
      list.append(row);
    }
    renderTrack(row, track, index + 1);
  });
}

function renderTrack(row, track, number) {
  row.dataset.status = track.status;
  row.style.setProperty("--done", track.status === "downloading" ? `${track.percent || 0}%` : "0%");
  setText($(".number", row), String(number));

  const link = $(".cover", row);
  if (link.href !== track.url) link.href = track.url;
  const image = $("img", link);
  if (track.has_cover && image.hidden) {
    image.src = `/api/tracks/${track.id}/cover`;
    image.hidden = false;
  }

  for (const field of ["title", "artist"]) {
    const input = $(`.${field}`, row);
    // Never pull text away from under someone who is typing.
    if (document.activeElement !== input && input.value !== track[field]) input.value = track[field];
    input.title = track[field];
  }
  $(".title", row).hidden = $(".second-line", row).hidden = !track.has_names;
  const unnamed = $(".unnamed", row);
  unnamed.hidden = track.has_names;
  setText(unnamed, track.url.replace("https://www.", ""));

  const alternative = otherNames(track);
  const swap = $(".swap", row);
  swap.hidden = !alternative;
  if (alternative) {
    setText(swap, alternative === track.original ? "Use YouTube title" : "Clean up title");
    swap.title = `${alternative.title} (${alternative.artist})`;
  }

  const problem = $(".problem", row);
  problem.hidden = !track.error && !track.note;
  setText(problem, track.error || track.note);
  const details = $("details", row);
  details.hidden = !track.detail || track.detail === track.error;
  setText($("p", details), track.detail || "");

  setText($(".state", row), stateText(track));
  setText($(".facts", row), factsText(track));
  $(".download", row).hidden = track.status !== "ready";
  $(".retry", row).hidden = track.status !== "failed";
}

/** The names the swap button would put in: YouTube's own, or the cleaned-up ones. */
function otherNames(track) {
  const same = (a, b) => a && b && a.title === b.title && a.artist === b.artist;
  if (!track.original || !track.has_names) return null;
  if (!same(track, track.original)) return track.original;
  return same(track.original, track.cleaned) ? null : track.cleaned;
}

function stateText(track) {
  switch (track.status) {
    case "queued":
      return track.has_names || !state.tools.ready ? "Queued" : "Queued, reading title";
    case "downloading":
      return track.percent === null ? "Downloading" : `Downloading ${Math.floor(track.percent)}%`;
    case "converting":
      return "Converting";
    case "ready":
      return "Ready";
    default:
      return "Failed";
  }
}

function factsText(track) {
  const facts = [];
  if (track.status === "downloading") {
    if (track.speed) facts.push(`${fileSize(track.speed)}/s`);
    if (track.eta) facts.push(`${clock(track.eta)} left`);
  } else if (track.status !== "failed") {
    if (track.seconds) facts.push(clock(track.seconds));
    if (track.status === "ready") facts.push(`${track.kbps}\u00a0kbps`, fileSize(track.size));
  }
  return facts.join(", ");
}

function fileSize(bytes) {
  return bytes < 1e6 ? `${Math.round(bytes / 1e3)}\u00a0KB` : `${(bytes / 1e6).toFixed(1)}\u00a0MB`;
}

function clock(seconds) {
  const s = Math.round(seconds);
  const parts = [Math.floor(s / 60) % 60, s % 60].map((n) => String(n).padStart(2, "0"));
  const hours = Math.floor(s / 3600);
  return hours ? `${hours}:${parts.join(":")}` : `${Number(parts[0])}:${parts[1]}`;
}

let toastTimer;
function toast(message) {
  const element = $("#toast");
  element.textContent = message;
  element.classList.add("shown");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => element.classList.remove("shown"), 6000);
}

// --- Adding links --------------------------------------------------------------------

async function addLinks() {
  const box = $("#links");
  if (!box.value.trim()) {
    box.focus();
    return;
  }
  await act(async () => {
    const { added, duplicates, rejected } = await api("POST", "/api/tracks", { text: box.value });
    // Lines that couldn't be used stay in the box, ready to be corrected.
    box.value = rejected.map((r) => r.text).join("\n");
    showReport(added, duplicates, rejected);
  });
}

function showReport(added, duplicates, rejected) {
  const parts = [];
  if (added) parts.push(`Added ${plural(added, "link")}.`);
  if (duplicates) parts.push(`Skipped ${plural(duplicates, "duplicate")}.`);
  if (rejected.length) parts.push(`${rejected.length === 1 ? "One line" : `${rejected.length} lines`} can’t be used:`);
  const summary = document.createElement("p");
  summary.textContent = parts.join(" ");

  const list = document.createElement("ul");
  for (const { text, reason } of rejected.slice(0, 5)) {
    const item = document.createElement("li");
    const line = document.createElement("span");
    line.textContent = text.length > 80 ? `${text.slice(0, 80)}…` : text;
    item.append(reason, line);
    list.append(item);
  }
  if (rejected.length > 5) {
    const item = document.createElement("li");
    item.textContent = `And ${rejected.length - 5} more`;
    list.append(item);
  }
  $("#add-report").replaceChildren(summary, ...(rejected.length ? [list] : []));
}

$("#add-form").addEventListener("submit", (event) => {
  event.preventDefault();
  addLinks();
});
// Pasting is enough. Nothing is converted until the Convert button is pressed.
$("#links").addEventListener("paste", () => setTimeout(addLinks));
$("#links").addEventListener("keydown", (event) => {
  if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) addLinks();
});

// --- Queue buttons ---------------------------------------------------------------------

$("#start").addEventListener("click", () => act(() => api("POST", "/api/queue/start", {})));
$("#retry-all").addEventListener("click", () => act(() => api("POST", "/api/queue/retry", {})));

$("#clear").addEventListener("click", () => {
  const unfinished = state.tracks.filter((t) => !isFinished(t)).length;
  if (!unfinished) {
    clearQueue();
    return;
  }
  $("#clear-text").textContent =
    `${unfinished === 1 ? "One track hasn’t" : `${unfinished} tracks haven’t`} been converted yet. MP3s that are finished stay in your folder.`;
  $("#clear-dialog").showModal();
});
$("#clear-dialog form").addEventListener("submit", clearQueue);

function clearQueue() {
  $("#add-report").replaceChildren();
  act(() => api("POST", "/api/queue/clear", {}));
}

let downloadingAll = false;
$("#download-all").addEventListener("click", async () => {
  const button = $("#download-all");
  const finished = state.tracks.filter((t) => t.status === "ready");
  const missing = [];
  downloadingAll = button.disabled = true;
  await act(async () => {
    for (const [index, track] of finished.entries()) {
      button.textContent = `Saving ${index + 1} of ${finished.length}…`;
      if (!(await saveThroughBrowser(track))) missing.push(track.file);
      // Browsers drop downloads that start at the same instant.
      await new Promise((resolve) => setTimeout(resolve, 350));
    }
    if (missing.length) toast(`No longer in the output folder: ${missing.join(", ")}`);
    else if (finished.length > 1) toast("If only one file arrived, allow this page to download multiple files when your browser asks.");
  });
  downloadingAll = button.disabled = false;
  button.textContent = "Download All MP3s";
});

/** Hand one MP3 to the browser. Returns false if the file is no longer in the output folder. */
async function saveThroughBrowser(track) {
  const url = `/api/tracks/${track.id}/file`;
  const { ok } = await send("HEAD", url);
  if (ok) Object.assign(document.createElement("a"), { href: url, download: track.file }).click();
  return ok;
}

// --- Track rows ------------------------------------------------------------------------

const trackOf = (element) => state.tracks.find((t) => t.id === element.closest(".track")?.dataset.id);

$("#tracks").addEventListener("click", (event) => {
  const button = event.target.closest("button");
  const track = button && trackOf(button);
  if (!track) return;
  if (button.classList.contains("remove")) {
    act(() => api("DELETE", `/api/tracks/${track.id}`));
  } else if (button.classList.contains("retry")) {
    act(() => api("POST", `/api/tracks/${track.id}/retry`, {}));
  } else if (button.classList.contains("swap")) {
    saveNames(track, otherNames(track));
  } else if (button.classList.contains("download")) {
    act(async () => {
      if (!(await saveThroughBrowser(track))) toast(`${track.file} is no longer in the output folder.`);
    });
  }
});

$("#tracks").addEventListener("change", (event) => {
  const row = event.target.closest(".track");
  const track = trackOf(row);
  if (track) saveNames(track, { title: $(".title", row).value, artist: $(".artist", row).value });
});

$("#tracks").addEventListener("keydown", (event) => {
  const input = event.target;
  if (!input.matches(".names input")) return;
  if (event.key === "Escape") input.value = trackOf(input)[input.className];
  if (event.key === "Enter" || event.key === "Escape") input.blur();
});

function saveNames(track, names) {
  act(async () => {
    try {
      await api("PATCH", `/api/tracks/${track.id}`, { title: names.title, artist: names.artist });
      if (track.status === "ready") toast("Updated the MP3’s tags and filename.");
    } finally {
      state.version = ""; // redraw even if nothing changed, so a refused edit is undone
    }
  });
}

// --- Settings ----------------------------------------------------------------------------

const changeSettings = (changes) => act(() => api("PATCH", "/api/settings", changes));

$("#bitrates").addEventListener("change", (event) => changeSettings({ kbps: Number(event.target.value) }));
for (const name of ["clean_titles", "square_covers"]) {
  $(`#${name}`).addEventListener("change", (event) => changeSettings({ [name]: event.target.checked }));
}
$("#open-folder").addEventListener("click", () => act(() => api("POST", "/api/folder/open", {})));
$("#check-again").addEventListener("click", async (event) => {
  const button = event.target;
  button.disabled = true;
  await act(() => api("POST", "/api/tools/check", {}));
  button.disabled = false;
  if (!state.tools.ready) toast("Still missing something.");
});

document.addEventListener("click", async (event) => {
  if (!event.target.matches(".copy")) return;
  await navigator.clipboard.writeText($("code", event.target.parentElement).textContent);
  event.target.textContent = "Copied";
  setTimeout(() => (event.target.textContent = "Copy"), 1500);
});

// --- Folder picker -----------------------------------------------------------------------

const folderDialog = $("#folder-dialog");

async function browse(path) {
  try {
    const { path: here, parent, folders } = await api("GET", `/api/folders?path=${encodeURIComponent(path)}`);
    $("#folder-path").value = here;
    const items = folders.map((folder) => folderButton(folder.name, folder.path));
    if (parent !== null) items.unshift(folderButton("Up one level", parent, "up"));
    if (!folders.length) {
      items.push(Object.assign(document.createElement("li"), { className: "none", textContent: "No folders in here" }));
    }
    $("#folder-list").replaceChildren(...items);
    $("#folder-list").scrollTop = 0;
    showFolderProblem("");
  } catch (error) {
    showFolderProblem(error.message);
  }
}

function folderButton(text, path, className = "") {
  const item = document.createElement("li");
  const button = Object.assign(document.createElement("button"), { type: "button", textContent: text, className });
  button.addEventListener("click", () => browse(path));
  item.append(button);
  return item;
}

function showFolderProblem(message) {
  $("#folder-problem").textContent = message;
  $("#folder-problem").hidden = !message;
}

$("#change-folder").addEventListener("click", () => {
  browse(state.settings.output_dir);
  folderDialog.showModal();
});
$("form", folderDialog).addEventListener("submit", async (event) => {
  event.preventDefault();
  try {
    await api("PATCH", "/api/settings", { output_dir: $("#folder-path").value });
    folderDialog.close();
    refresh();
  } catch (error) {
    showFolderProblem(error.message);
  }
});
for (const button of document.querySelectorAll("dialog .cancel")) {
  button.addEventListener("click", () => button.closest("dialog").close());
}

refresh();
