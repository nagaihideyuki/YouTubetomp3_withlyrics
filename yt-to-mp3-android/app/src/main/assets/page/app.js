"use strict";

const $ = (selector, root = document) => root.querySelector(selector);

let state = null; // the last answer to "state"
const rows = new Map(); // track id → its <li>

// --- Talking to the app ------------------------------------------------------------
// `Android` is provided by MainActivity.kt. It passes actions on to the Python side.

const calls = new Map();
let lastCall = 0;

function app(action, data = {}) {
  return new Promise((resolve, reject) => {
    const id = ++lastCall;
    calls.set(id, { resolve, reject });
    Android.call(id, action, JSON.stringify(data));
  });
}

/** Called by MainActivity with the answer to one call. */
window.answer = (id, { result, error }) => {
  const { resolve, reject } = calls.get(id);
  calls.delete(id);
  if (error) reject(new Error(error));
  else resolve(result);
};

/** Do something, and show what went wrong if it fails. Returns whether it worked. */
async function act(action, data) {
  try {
    await app(action, data);
    return true;
  } catch (error) {
    toast(error.message);
    return false;
  } finally {
    stopPause();
  }
}

let stopPause = () => {};
const pause = (milliseconds) =>
  new Promise((resolve) => {
    stopPause = resolve;
    setTimeout(resolve, milliseconds);
  });

const untilVisible = () =>
  new Promise((resolve) => {
    if (!document.hidden) resolve();
    else document.addEventListener("visibilitychange", () => resolve(untilVisible()), { once: true });
  });

/** Keep the page up to date. "state" answers as soon as there is something new. */
async function follow() {
  for (;;) {
    try {
      const answer = await app("state", { since: state?.version || "" });
      if (answer.tracks) {
        state = answer;
        render();
      }
    } catch (error) {
      setText($("#headline"), "The app has a problem");
      setText($("#counts"), error.message);
      await pause(3000);
    }
    await pause(250);
    await untilVisible();
  }
}

// --- Drawing ----------------------------------------------------------------------

const isActive = (t) => t.status === "downloading" || t.status === "converting";
const isFinished = (t) => t.status === "ready" || t.status === "failed";
const songs = (count) => `${count} ${count === 1 ? "song" : "songs"}`;

function setText(element, text) {
  if (element.textContent !== text) element.textContent = text;
}

function render() {
  const { tracks, batch, settings } = state;
  const count = (status) => tracks.filter((t) => t.status === status).length;
  const ready = count("ready");
  const failed = count("failed");
  const waiting = tracks.filter((t) => t.status === "queued" && !t.approved).length;
  const works = !state.tools.some((tool) => tool.problem);

  setText($("#headline"), headline());
  setText($("#counts"), counts());
  $("#open-folder").hidden = !ready;
  $("#retry-all").hidden = !failed;
  $("#clear").hidden = !tracks.length;
  $("#offline").hidden = batch.online || !tracks.some((t) => !isFinished(t));
  $("#hint").hidden = !tracks.some((t) => t.has_names);

  $("#bar").hidden = !tracks.length;
  $("#overall").hidden = !batch.running;
  $("#overall").setAttribute("aria-valuenow", batch.percent);
  $("#overall").style.setProperty("--done", `${batch.percent}%`);
  const start = $("#start");
  start.hidden = !waiting;
  start.disabled = !works;
  setText(start, `Convert ${songs(waiting)}`);
  $("#running").hidden = !batch.running || waiting > 0;
  const done = `${batch.ready + batch.failed} of ${batch.total} done`;
  setText($("#running"), batch.total > 1 ? done : batch.online ? "Converting" : "Waiting");

  renderTools();
  renderSettings();
  renderTracks(tracks);
  if ($("#song-sheet").open) renderSong();
  if ($("#lyrics-sheet").open) renderLyrics();
  placeAddForm();

  function headline() {
    if (!tracks.length) return "Paste YouTube links";
    if (batch.running) return batch.online ? `Converting ${songs(batch.total)}` : "Waiting for the internet";
    if (waiting) return `${songs(tracks.length)} in the list`;
    if (!ready) return tracks.length === 1 ? "This song failed" : `All ${failed} songs failed`;
    if (failed) return `${ready} ready, ${failed} failed`;
    return ready === 1 ? "Your song is ready" : `All ${ready} songs are ready`;
  }

  function counts() {
    if (!tracks.length) {
      const parts = settings.lyrics ? "title, artist, cover art and lyrics" : "title, artist and cover art";
      return `Each one becomes an MP3 in ${settings.folder_shown}, with ${parts}.`;
    }
    if (!batch.running && !waiting) return ready ? `Saved in ${settings.folder_shown}` : "";
    return ["queued", "downloading", "converting", "ready", "failed"]
      .map((status) => [count(status), status])
      .filter(([number]) => number)
      .map(([number, status]) => `${number} ${status}`)
      .join(", ");
  }
}

function renderTools() {
  const problems = state.tools.filter((tool) => tool.problem);
  $("#broken").hidden = !problems.length;
  const text = problems.map((tool) => `${tool.name}: ${tool.problem}`);
  const list = $("#broken ul");
  if (list.dataset.shown === text.join()) return;
  list.dataset.shown = text.join();
  list.replaceChildren(...text.map((line) => Object.assign(document.createElement("li"), { textContent: line })));
}

const SWITCHES = ["lyrics", "auto_captions", "clean_titles", "square_covers"];

function renderSettings() {
  const { settings, tools, ytdlp, batch } = state;
  const choices = $("#bitrates .choices");
  if (!choices.children.length) {
    for (const kbps of settings.bitrates) {
      const label = document.createElement("label");
      const input = Object.assign(document.createElement("input"), { type: "radio", name: "kbps", value: kbps });
      label.append(input, Object.assign(document.createElement("span"), { textContent: kbps }));
      choices.append(label);
    }
  }
  for (const input of choices.querySelectorAll("input")) input.checked = Number(input.value) === settings.kbps;
  for (const name of SWITCHES) $(`#${name}`).checked = settings[name];
  const folder = $("#folder");
  if (document.activeElement !== folder && $("#folder-problem").hidden) folder.value = settings.folder;
  $("#settings-note").hidden = !batch.running;

  setText($("#ytdlp-version"), `yt-dlp ${ytdlp.version}`);
  setText($("#ytdlp-message"), ytdlp.checking ? "Looking for a newer version…" : ytdlp.message);
  $("#update-ytdlp").disabled = ytdlp.checking;
  const others = tools.filter((tool) => tool.version && tool.name !== "ffprobe");
  setText($("#versions"), `With ${others.map((tool) => `${tool.name} ${tool.version}`).join(" and ")}`);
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
    row.dataset.status = track.status;
    row.style.setProperty("--done", track.status === "downloading" ? `${track.percent || 0}%` : "0%");
    setText($(".number", row), String(index + 1));
    setText($(".title", row), track.has_names ? track.title : track.url.replace("https://www.", ""));
    setText($(".artist", row), track.artist);
    setText($(".state", row), track.status === "failed" ? track.error : `${stateText(track)}${factsText(track)}`);
    renderCover($(".cover", row), track);
    renderAction($(".action", row), track);
    row.classList.toggle("has-badge", track.has_names && (track.status !== "failed" || track.lyrics !== null));
    renderBadge($(".badge", row), lyricsKind(track));
  });
}

function renderCover(cover, track) {
  const image = $("img", cover);
  const source = track.has_cover ? `covers/${track.id}.jpg` : "";
  image.hidden = !source;
  if (source && image.getAttribute("src") !== source) image.src = source;
}

const ICONS = {
  ready: "M8 5.5v13l10.5-6.5z",
  failed: "M19 12a7 7 0 1 1-2.05-4.95L19 9m0-4.5V9h-4.5",
};

/** The one button a song has: play it once it's ready, retry it if it failed. */
function renderAction(button, track) {
  button.hidden = !isFinished(track);
  if (button.dataset.shows === track.status) return;
  button.dataset.shows = track.status;
  if (button.hidden) return;
  const label = track.status === "ready" ? "Play" : "Retry";
  button.innerHTML = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${ICONS[track.status]}"/></svg><span>${label}</span>`;
}

const LYRICS = {
  unknown: "Lyrics",
  lrclib: "Synced (LRCLIB)",
  youtube: "Synced (YouTube)",
  netease_synced: "Synced (NetEase)",
  kugou_synced: "Synced (KuGou)",
  plain: "Plain (LRCLIB)",
  netease: "Plain (NetEase)",
  kugou: "Plain (KuGou)",
  ovh: "Plain (lyrics.ovh)",
  none: "No Lyrics",
  manual: "Manual",
};

/** Before a song is converted, nobody knows yet which lyrics it gets. */
const lyricsKind = (track) => track.lyrics || (track.status === "ready" ? "none" : "unknown");

function renderBadge(badge, kind) {
  badge.dataset.kind = kind;
  setText($("b", badge), LYRICS[kind]);
}

function stateText(track) {
  switch (track.status) {
    case "queued":
      return track.has_names || !state.batch.online ? "Queued" : "Reading title";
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
  } else if (track.status !== "failed") {
    if (track.seconds) facts.push(clock(track.seconds));
    if (track.status === "ready") facts.push(fileSize(track.size));
  }
  return facts.map((fact) => `, ${fact}`).join("");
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
  // An open sheet covers everything that isn't inside it.
  ($("dialog[open]") || document.body).append(element);
  element.textContent = message;
  element.classList.add("shown");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => element.classList.remove("shown"), 5000);
}

// --- Sheets --------------------------------------------------------------------------

function openSheet(id) {
  const sheet = $(id);
  if (sheet.open) return;
  sheet.showModal();
  sheet.scrollTop = 0;
  Android.sheetOpened(true); // so that Android's Back closes it
}

/** Also called by MainActivity when the user goes back. */
window.closeSheet = () => $("dialog[open]")?.close();

const hasUnsavedText = (id) => (id === "song-sheet" && namesChanged()) || (id === "lyrics-sheet" && lyricsChanged());

for (const sheet of document.querySelectorAll("dialog")) {
  sheet.addEventListener("close", () => {
    document.body.append($("#toast"));
    Android.sheetOpened(false);
    document.body.classList.add("touch");
  });
  for (const button of sheet.querySelectorAll(".close")) button.addEventListener("click", () => sheet.close());
  // A tap beside the sheet closes it, unless that would throw away typed text.
  sheet.addEventListener("click", (event) => {
    if (event.target === sheet && !hasUnsavedText(sheet.id)) sheet.close();
  });
}

// After typing in a sheet, browsers put a frame around the button that gets the focus back, as if it were selected.
// It's only useful to someone who goes on with a real keyboard, so wait for their next key.
addEventListener("keydown", () => document.body.classList.remove("touch"));

// --- Adding links --------------------------------------------------------------------

function placeAddForm() {
  const form = $("#add-form");
  const slot = $(state.tracks.length ? "#add-sheet .slot" : "#empty .slot");
  if (form.parentElement !== slot) slot.append(form);
  $("#empty").hidden = state.tracks.length > 0;
  if (!state.tracks.length && $("#add-sheet").open) $("#add-sheet").close();
}

let unusable = ""; // the lines left in the box because they couldn't be used

$("#add-sheet").addEventListener("close", () => {
  if ($("#links").value === unusable) $("#links").value = "";
  $("#add-report").replaceChildren();
});

async function addLinks() {
  const box = $("#links");
  if (!box.value.trim()) {
    box.focus();
    return;
  }
  let answer;
  try {
    answer = await app("add", { text: box.value });
  } catch (error) {
    toast(error.message);
    return;
  }
  const { added, duplicates, rejected } = answer;
  stopPause();
  const summary = [];
  if (added) summary.push(`Added ${songs(added)}.`);
  if (duplicates) summary.push(`Skipped ${duplicates} already in the list.`);

  // Lines that couldn't be used stay in the box, ready to be corrected.
  box.value = unusable = rejected.map((r) => r.text).join("\n");
  if (rejected.length) {
    summary.push(rejected.length === 1 ? "One line can’t be used:" : `${rejected.length} lines can’t be used:`);
    if (added) openSheet("#add-sheet");
  } else {
    box.blur();
    if ($("#add-sheet").open) $("#add-sheet").close();
    toast(summary.join(" "));
    summary.length = 0;
  }
  const lines = rejected.slice(0, 5).map(({ text, reason }) => {
    const item = document.createElement("li");
    item.append(reason, Object.assign(document.createElement("span"), { textContent: text.slice(0, 80) }));
    return item;
  });
  if (rejected.length > 5) {
    lines.push(Object.assign(document.createElement("li"), { textContent: `And ${rejected.length - 5} more` }));
  }
  const paragraph = Object.assign(document.createElement("p"), { textContent: summary.join(" ") });
  const list = document.createElement("ul");
  list.append(...lines);
  $("#add-report").replaceChildren(...(rejected.length ? [paragraph, list] : []));
}

$("#add-form").addEventListener("submit", (event) => {
  event.preventDefault();
  addLinks();
});
// Pasting is enough. Nothing is converted until the Convert button is pressed.
$("#links").addEventListener("paste", () => setTimeout(addLinks));
$("#paste").addEventListener("click", () => {
  const text = Android.clipboard();
  if (!text.trim()) {
    toast("Nothing to paste. Copy one or more links first.");
    return;
  }
  const box = $("#links");
  box.value = box.value.trim() ? `${box.value.trimEnd()}\n${text}` : text;
  addLinks();
});
$("#open-add").addEventListener("click", () => openSheet("#add-sheet"));

// --- The list ------------------------------------------------------------------------

$("#start").addEventListener("click", () => act("start"));
$("#retry-all").addEventListener("click", () => act("retry"));
$("#open-folder").addEventListener("click", () => Android.openFolder(state.settings.folder_shown));
$("#check-again").addEventListener("click", () => act("check_tools"));

$("#clear").addEventListener("click", () => {
  const unfinished = state.tracks.filter((t) => !isFinished(t)).length;
  if (!unfinished) {
    clearList();
    return;
  }
  $("#clear-text").textContent =
    `${unfinished === 1 ? "One song hasn’t" : `${unfinished} songs haven’t`} been converted yet. ` +
    `Finished MP3s stay in ${state.settings.folder_shown}.`;
  openSheet("#clear-sheet");
});
$("#clear-sheet form").addEventListener("submit", clearList);

async function clearList() {
  const kept = state.tracks.some((t) => t.status === "ready");
  if ((await act("clear")) && kept) toast(`List cleared. Your MP3s stay in ${state.settings.folder_shown}.`);
}

$("#tracks").addEventListener("click", (event) => {
  const button = event.target.closest("button");
  const track = button && state.tracks.find((t) => t.id === button.closest(".track").dataset.id);
  if (!track) return;
  if (button.matches(".action")) runAction(track);
  else if (button.matches(".lyrics")) openLyrics(track);
  else openSong(track);
});

function runAction(track) {
  if (track.status === "ready") Android.play(track.path);
  else act("retry", { track_id: track.id });
}

// --- One song --------------------------------------------------------------------------

let song = null; // the track in the open sheet

function openSong(track) {
  song = track;
  fillNames(track);
  $("#song-sheet details").open = false;
  renderSong();
  openSheet("#song-sheet");
}

function fillNames({ title, artist }) {
  $("#song-title").value = title;
  $("#song-artist").value = artist;
}

const namesChanged = () =>
  song.has_names && ($("#song-title").value !== song.title || $("#song-artist").value !== song.artist);

function renderSong() {
  const track = state.tracks.find((t) => t.id === song.id);
  if (!track) {
    $("#song-sheet").close();
    return;
  }
  // Follow new names, but never pull text away from under someone who is typing.
  if (!namesChanged()) fillNames(track);
  song = track;

  const sheet = $("#song-sheet");
  sheet.dataset.status = track.status;
  setText($("h2", sheet), `Song ${state.tracks.indexOf(track) + 1}`);
  renderCover($(".cover", sheet), track);
  renderAction($(".action", sheet), track);
  setText($(".state", sheet), track.status === "failed" ? track.error : `${stateText(track)}${factsText(track)}`);
  setText($(".file", sheet), track.note || (track.file ? `${track.file}, ${track.kbps}\u00a0kbps` : ""));
  const details = $("details", sheet);
  details.hidden = !track.detail || track.detail === track.error;
  setText($("p", details), track.detail || "");

  $(".fields", sheet).hidden = $("#save-names").hidden = !track.has_names;
  $("#on-youtube").href = track.url;
  const other = otherNames(track);
  $("#swap").hidden = !other;
  if (other) setText($("#swap"), other === track.original ? "Use YouTube’s own title" : "Clean up the title");
}

/** The names the swap button puts in: YouTube's own, or the cleaned-up ones. */
function otherNames(track) {
  const same = (a, b) => a && b && a.title === b.title && a.artist === b.artist;
  if (!track.original) return null;
  if (!same({ title: $("#song-title").value, artist: $("#song-artist").value }, track.original)) return track.original;
  return same(track.original, track.cleaned) ? null : track.cleaned;
}

$("#swap").addEventListener("click", () => {
  fillNames(otherNames(song));
  renderSong();
});
$("#song-sheet .fields").addEventListener("input", renderSong);
$("#song-sheet .action").addEventListener("click", () => runAction(song));
$("#remove").addEventListener("click", () => {
  act("remove", { track_id: song.id });
  $("#song-sheet").close();
});
$("#song-sheet form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const changed = namesChanged();
  const names = { title: $("#song-title").value, artist: $("#song-artist").value };
  if (changed && !(await act("edit", { track_id: song.id, ...names }))) return;
  $("#song-sheet").close();
  if (changed && song.status === "ready") toast("Updated the MP3’s tags and file name.");
});

// --- Its lyrics ------------------------------------------------------------------------

let lyrics = null; // what the open sheet is about: the track, the text it has, and what a search found

async function openLyrics(track) {
  let text;
  try {
    text = await app("lyrics", { track_id: track.id });
  } catch (error) {
    toast(error.message);
    return;
  }
  if ($("dialog[open]")) return; // meanwhile the user has opened something else
  lyrics = { track, text, found: null, searching: false };
  putLyrics(text);
  openSheet("#lyrics-sheet");
}

/** The app has found or saved lyrics while the sheet is open. Never replace what the user has typed, though. */
async function reloadLyrics() {
  const mine = lyrics;
  const text = await app("lyrics", { track_id: mine.track.id }).catch(() => mine.text);
  if (mine !== lyrics || lyricsChanged()) return;
  mine.text = text;
  putLyrics(text);
}

/** Fill the box. Nothing is changed until the user saves it. */
function putLyrics(text) {
  $("#lyrics-text").value = text;
  $("#lyrics-text").scrollTop = 0;
  renderLyrics();
}

const lyricsChanged = () => $("#lyrics-text").value !== lyrics.text;

function renderLyrics() {
  const track = state.tracks.find((t) => t.id === lyrics.track.id);
  if (!track) {
    $("#lyrics-sheet").close();
    return;
  }
  const isNew = track.lyrics !== lyrics.track.lyrics || track.lyrics_note !== lyrics.track.lyrics_note;
  lyrics.track = track;
  if (isNew) reloadLyrics();

  const sheet = $("#lyrics-sheet");
  const { value } = $("#lyrics-text");
  let kind = lyricsKind(track);
  let note = track.lyrics_note || untouchedNote(track);
  if (lyricsChanged()) {
    kind = value.trim() ? "manual" : "none";
    note = "Not saved yet.";
    if (value === lyrics.found?.text) {
      kind = lyrics.found.kind;
      note = `${lyrics.found.note} ${note}`;
    }
  }
  setText($(".song-name", sheet), track.artist ? `${track.title}, ${track.artist}` : track.title);
  renderBadge($(".badge", sheet), kind);
  setText($(".note", sheet), note);
  setText($("output", sheet), timesText(value));

  const search = $("#search-lyrics");
  search.disabled = $("#lyrics-text").readOnly = lyrics.searching;
  setText(search, lyrics.searching ? "Searching…" : "Search");
  $("#no-lyrics").hidden = lyricsKind(track) === "none";
  setText($("#no-lyrics"), track.status === "ready" ? "Remove lyrics" : "Skip lyrics");
}

/** What to say about a song that nobody has looked up yet. */
function untouchedNote(track) {
  if (track.status === "ready") return "The app hasn’t looked for lyrics of this song. Tap Search.";
  if (!state.settings.lyrics) return "Automatic lyrics are switched off. You can add your own.";
  return "The app looks for them while it converts the song. You can also add your own now.";
}

function timesText(text) {
  const lines = text.split("\n").filter((line) => line.trim());
  const timed = lines.filter((line) => /^\s*\[\d{1,3}:\d{1,2}([.:]\d{1,3})?\]/.test(line)).length;
  if (!lines.length) return "";
  return timed ? `${timed} ${timed === 1 ? "line" : "lines"} with times` : "Without times";
}

$("#lyrics-text").addEventListener("input", renderLyrics);

$("#search-lyrics").addEventListener("click", async () => {
  const mine = lyrics;
  mine.searching = true;
  renderLyrics();
  let found;
  try {
    found = await app("find_lyrics", { track_id: mine.track.id });
  } catch (error) {
    found = { text: "", note: error.message };
  }
  mine.searching = false;
  if (mine !== lyrics || !$("#lyrics-sheet").open) return;
  if (found.text) {
    mine.found = found;
    putLyrics(found.text);
    if (!lyricsChanged()) toast(`Found the same lyrics again. ${found.note}`); // otherwise nothing would seem to happen
  } else {
    renderLyrics();
    toast(found.note);
  }
});

$("#paste-lyrics").addEventListener("click", () => {
  const text = Android.clipboard();
  if (text.trim()) putLyrics(text);
  else toast("Nothing to paste. Copy the lyrics first.");
});

$("#open-lyrics-file").addEventListener("click", () => $("#lyrics-file").click());
$("#lyrics-file").addEventListener("change", async (event) => {
  const [file] = event.target.files;
  event.target.value = ""; // so that the same file can be chosen again
  if (!file) return;
  if (file.size > 1e6) {
    toast("That file is too big for lyrics.");
    return;
  }
  try {
    const bytes = new Uint8Array(await file.arrayBuffer());
    const data = btoa(Array.from(bytes, (byte) => String.fromCharCode(byte)).join(""));
    putLyrics(await app("read_lyrics_file", { data }));
  } catch (error) {
    toast(error.message);
  }
});

async function saveLyrics(text) {
  const mine = lyrics;
  if (!(await act("save_lyrics", { track_id: mine.track.id, text }))) return;
  if (mine === lyrics) $("#lyrics-sheet").close();
  if (mine.track.status === "ready") {
    toast(text.trim() ? "Updated the lyrics in the MP3." : "Removed the lyrics from the MP3.");
  }
}
$("#no-lyrics").addEventListener("click", () => saveLyrics(""));
$("#lyrics-sheet form").addEventListener("submit", (event) => {
  event.preventDefault();
  if (lyricsChanged()) saveLyrics($("#lyrics-text").value);
  else $("#lyrics-sheet").close();
});

// --- Settings ----------------------------------------------------------------------------

$("#open-settings").addEventListener("click", () => {
  if (!state) return;
  $("#folder-problem").hidden = true;
  renderSettings();
  openSheet("#settings-sheet");
});
$("#bitrates").addEventListener("change", (event) => act("settings", { kbps: Number(event.target.value) }));
for (const name of SWITCHES) {
  $(`#${name}`).addEventListener("change", (event) => act("settings", { [name]: event.target.checked }));
}
$("#folder").addEventListener("change", async (event) => {
  const problem = $("#folder-problem");
  try {
    await app("settings", { folder: event.target.value });
    problem.hidden = true;
  } catch (error) {
    problem.textContent = error.message;
    problem.hidden = false;
  }
  stopPause();
});
$("#folder").addEventListener("keydown", (event) => {
  if (event.key === "Enter") event.target.blur();
});
$("#update-ytdlp").addEventListener("click", () => act("update_ytdlp"));

// --- Fit around the status bar, the gesture area and the keyboard ---------------------------

/** Also called by MainActivity when they change, for example when the phone is turned. */
window.setInsets = (insets) => {
  for (const [side, pixels] of Object.entries(insets)) {
    document.documentElement.style.setProperty(`--inset-${side}`, `${pixels}px`);
  }
};

/** The keyboard has made the page smaller: keep the field that is being typed in visible. */
addEventListener("resize", () => {
  const field = document.activeElement;
  if (field.matches("input, textarea")) field.scrollIntoView({ block: "nearest" });
});

setInsets(JSON.parse(Android.insets()));
follow();
