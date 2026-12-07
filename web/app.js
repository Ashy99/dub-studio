import { mountIcons, icon } from "./icons.js";
import { Timeline, colors, esc, timeLabel, clamp, round } from "./timeline.js";
import { StudioAudio } from "./audio.js";
import { cropStep, cropTime, timeInput } from "./crop.js";
import { speakerMarkerStep } from "./speaker-markers.js";
import { bindTimelineMenu } from "./timeline-menu.js";
import { showHarmonies } from "./harmony.js";
import { showCaptionPreview } from "./range-captions.js";
import { flaggedLines, nextFlag, mountReviewBar, LineEditRecovery } from "./line-review.js";
import { bindPlaybackShortcut } from "./playback-shortcut.js";
import { showProjectTrim } from "./trim-project.js";
mountIcons();
const $ = (id) => document.getElementById(id),
  uid = () => crypto.randomUUID().replaceAll("-", "");
const content = $("dialog-content"),
  dialog = $("dialog");
let dialogType = "",
  followReviewJob = null,
  followTrimJob = null,
  trackPreview = null,
  view = "line",
  library = { projects: [], jobs: [] },
  selected = null,
  selectedIds = new Set(),
  selectedTrackIds = new Set(),
  selectionAnchor = null,
  p = null,
  loop = false,
  cc = true,
  rec = null,
  recordingBusy = false;
let editTool = "select", editRange = null;
let followCaptionJob = null;
let undo = [],
  redo = [],
  pending = 0,
  persisted = 0,
  saving = null,
  saveTimer = null,
  saveError = null,
  jobIds = new Set(),
  firstPoll = true,
  captionCache = "",
  loading = false,
  recordRequest = 0;
const audio = new StudioAudio($("video"));
const lineRecovery = new LineEditRecovery();
let reviewSubmitting = null, drawReviewBar;
const media = (id, file) =>
  "media/" + encodeURIComponent(id) + "/" + encodeURIComponent(file);
const status = (msg) => {
  $("status").textContent = msg;
};
const alertError = (e) => {
  const message = e?.message || String(e);
  status(message);
  if (dialog.open) {
    let el = content.querySelector(".help-error");
    if (!el) {
      el = document.createElement("p");
      el.className = "help-error";
      content.append(el);
    }
    el.textContent = message;
  }
};
const handle =
  (fn) =>
  (...args) => {
    try {
      return Promise.resolve(fn(...args)).catch(alertError);
    } catch (e) {
      alertError(e);
    }
  };
const active = () => p?.cues.find((c) => c.id === selected);
const roleColor = (id) =>
  colors[
    (p.roles.findIndex((r) => r.id === id) + colors.length) % colors.length
  ];
const roleOptions = (chosen) =>
  p.roles
    .map(
      (r) =>
        '<option value="' +
        esc(r.id) +
        '" ' +
        (r.id === chosen ? "selected" : "") +
        ">" +
        esc(r.name) +
        "</option>",
    )
    .join("");
async function api(path, data, raw = false) {
  const r = await fetch(
    "api/" + path,
    data === undefined
      ? {}
      : {
          method: "POST",
          keepalive: path === "track-height",
          headers: {
            "Content-Type": raw
              ? data.type || "application/octet-stream"
              : "application/json",
          },
          body: raw ? data : JSON.stringify(data),
        },
  );
  let json = {};
  try {
    json = await r.json();
  } catch {
    if (!r.ok) throw Error("Local studio returned " + r.status);
  }
  if (!r.ok || json.error)
    throw Error(json.error || "Local studio returned " + r.status);
  return json;
}
function modal(type, title, html) {
  stopTrackPreview();
  if (type !== "jobs") followCaptionJob = null;
  if (type !== "jobs") followTrimJob = null;
  if (type !== "jobs") followReviewJob = null;
  dialogType = type;
  $("dialog-title").textContent = title;
  content.innerHTML = html;
  if (!dialog.open) dialog.showModal();
}
function closeModal() {
  dialog.close();
  dialogType = "";
}
$("close-dialog").onclick = closeModal;
dialog.addEventListener("close", () => {
  if (dialog.open) return;
  followCaptionJob = null;
  followTrimJob = null;
  stopTrackPreview();
  followReviewJob = null;
  dialogType = "";
});
dialog.onclick = (e) => {
  if (e.target === dialog) {
    const b = dialog.getBoundingClientRect();
    if (
      e.clientX < b.left ||
      e.clientX > b.right ||
      e.clientY < b.top ||
      e.clientY > b.bottom
    )
      closeModal();
  }
};
function markChanged() {
  pending++;
  saveError = null;
  $("save-status").textContent = "Saving…";
  clearTimeout(saveTimer);
  saveTimer = setTimeout(() => flush().catch(alertError), 350);
}
async function flush() {
  clearTimeout(saveTimer);
  if (!p || pending === persisted) return;
  if (saving) {
    await saving;
    return flush();
  }
  const target = p,
    version = pending;
  saving = api("save", { project: p, writeId: lineRecovery.beginWrite(p) })
    .then((result) => {
      if (target === p) {
        if (result.revision !== undefined) p.revision = result.revision;
        persisted = version;
        if (pending === persisted) lineRecovery.clear(target);
        else lineRecovery.acknowledge();
        $("save-status").textContent =
          version === pending ? "Saved locally" : "Saving…";
      }
    })
    .catch((e) => {
      saveError = e;
      $("save-status").textContent = "Save failed";
      throw e;
    })
    .finally(() => {
      saving = null;
    });
  await saving;
  if (pending !== persisted) return flush();
}
function snapshot() {
  return JSON.stringify({
    cues: p.cues,
    roles: p.roles,
    backing: p.backing,
    guide: p.guide,
    selected,
    selectedIds: [...selectedIds],
    selectedTracks: [...selectedTrackIds],
    selectionAnchor,
  });
}
function rememberUndo(before) {
  undo.push(before);
  if (undo.length > 60) undo.shift();
  redo = [];
}
function change(fn) {
  if (!p || recordingBusy) return;
  const before = snapshot();
  fn(p);
  if (snapshot() !== before) {
    rememberUndo(before);
    markChanged();
  }
  audio.project = p;
  render();
  if (audio.playing) audio.schedule();
}
function restore(from, to) {
  if (!p || recordingBusy || !from.length) return;
  const timelineFocused = $("timeline-scroll").contains(document.activeElement);
  to.push(snapshot());
  const state = JSON.parse(from.pop());
  const { selected: primary, selectedIds: ids, selectionAnchor: anchor, selectedTracks, ...project } = state;
  Object.assign(p, project);
  setSelection(ids, primary, anchor, selectedTracks);
  markChanged();
  render();
  if (timelineFocused) focusSelection();
  if (audio.playing) audio.schedule();
}
function pause() {
  audio.pause();
  $("play").innerHTML = icon("play");
  updateReviewBar();
}
function seek(t) {
  if (recordingBusy) return;
  audio.seek(t);
  position();
}
function setSelection(ids, primary, anchor = primary, tracks = []) {
  if (audio.guideOnly && primary !== selected) pause();
  selectedIds = new Set(ids);
  selectedTrackIds = new Set(tracks);
  selected = selectedIds.has(primary) ? primary : selectedIds.values().next().value ?? null;
  selectionAnchor = selectedIds.has(anchor) ? anchor : selected;
  if (!selected && loop) {
    loop = false;
    audio.limit = null;
  }
}
function selectOnly(id) {
  setSelection(id ? [id] : [], id);
}
function pruneSelection() {
  setSelection(p.cues.filter(c => selectedIds.has(c.id)).map(c => c.id), selected, selectionAnchor,
    p.roles.filter(r => selectedTrackIds.has(r.id)).map(r => r.id));
}
function focusSelection() {
  if (selected) return focusCue(selected);
  const track = selectedTrackIds.values().next().value;
  const head = track && $("sequence").querySelector('[data-track-select="' + CSS.escape(track) + '"]');
  (head || $("timeline-scroll")).focus({preventScroll: true});
}
function selectTrack(id, event) {
  const ids = event.ctrlKey || event.metaKey ? new Set(selectedTrackIds) : new Set();
  if (ids.has(id)) ids.delete(id);
  else ids.add(id);
  setSelection([], null, null, ids);
  view = "line";
  render();
  $("sequence").querySelector('[data-track-select="' + CSS.escape(id) + '"]')?.focus({preventScroll: true});
}
function renameTrack(id) {
  const project = p, role = project?.roles.find(r => r.id === id);
  if (!role || recordingBusy) return;
  selectTrack(id, {});
  const button = $("sequence").querySelector('[data-track-select="' + CSS.escape(id) + '"]');
  const input = document.createElement("input");
  input.id = "timeline-track-name";
  input.className = "text";
  input.type = "text";
  input.autocomplete = "off";
  input.value = role.name;
  input.setAttribute("aria-label", "Track name");
  input.title = "Enter to save, Escape to cancel";
  button.before(input);
  button.hidden = true;
  input.focus({preventScroll:true});
  input.select();

  let finished = false;
  function finish(save, returnFocus) {
    if (finished) return;
    const name = input.value.trim().replace(/\s+/gu, " ");
    const changed = save && p === project && input.value !== role.name && name !== role.name;
    let error = "";
    if (changed && (!name || [...name].length > 80)) error = "Enter a track name of 1 to 80 characters.";
    else if (changed && p.roles.some(r => r.id !== id && castSpelling(r.name) === castSpelling(name)))
      error = "Another track already uses that name.";
    if (error && returnFocus) {
      input.setCustomValidity(error);
      input.reportValidity();
      return;
    }
    finished = true;
    button.hidden = false;
    input.remove();
    if (changed && !error) {
      const before = snapshot(), previous = role.name;
      role.name = name;
      delete role.detectedName;
      rememberUndo(before);
      markChanged();
      // Keep the next pointer target and any in-progress gesture in the DOM on blur.
      timeline.updateTrackName(id, previous, name);
      if (view === "line" && selectedTrackIds.size === 1 && selectedTrackIds.has(id))
        $("inspect-body").querySelector("h3").textContent = name;
      $("undo").disabled = false;
      $("redo").disabled = true;
      captionCache = "";
      position();
    } else if (error) status(error + " Kept the previous name.");
    if (returnFocus && button.isConnected) button.focus({preventScroll:true});
  }
  input.oninput = () => input.setCustomValidity("");
  input.onblur = () => finish(true, false);
  input.onkeydown = event => {
    if (event.isComposing || !["Escape", "Enter"].includes(event.key)) return;
    event.preventDefault();
    event.stopPropagation();
    finish(event.key === "Enter", true);
  };
}
function boxSelect(ids, event = {}) {
  const additive = event.ctrlKey || event.metaKey;
  if (additive && !ids.length) return;
  setSelection(additive ? [...selectedIds, ...ids] : ids, additive ? selected : ids[0]);
  view = "line";
  render();
  $("timeline-scroll").focus({preventScroll: true});
}
function gestureSelection(id, modifiers = {}) {
  const toggle = modifiers.ctrlKey || modifiers.metaKey;
  if (modifiers.shiftKey && selectionAnchor) {
    const ordered = [...p.cues].sort((a, b) => a.start - b.start).map(c => c.id);
    const a = ordered.indexOf(selectionAnchor), b = ordered.indexOf(id);
    const range = ordered.slice(Math.min(a, b), Math.max(a, b) + 1);
    setSelection(toggle ? [...selectedIds, ...range] : range, id, selectionAnchor);
  } else if (toggle) {
    const ids = new Set(selectedIds);
    if (ids.has(id)) ids.delete(id);
    else ids.add(id);
    setSelection(ids, ids.has(id) ? id : selected);
  } else {
    selectOnly(id);
  }
  view = "line";
  const c = active();
  if (c && !audio.playing && !toggle && !modifiers.shiftKey) seek(c.start);
  render();
  focusCue(id);
}
function focusCue(id) {
  if (id) $("sequence").querySelector('[data-cue="' + CSS.escape(id) + '"]')?.focus({preventScroll: true});
}
function canCopy(count) {
  if (p.cues.length + count <= 2000) return true;
  status("Copy would exceed the project limit of 2,000 clips.");
  return false;
}
function commitMove(ids, {role, delta = 0, slots, primary = selected, copy = false}) {
  if (!p || recordingBusy || !p.roles.some(r => r.id === role)) return;
  const wanted = new Set(ids);
  const cues = p.cues.filter(c => wanted.has(c.id));
  if (!cues.length || (copy && !canCopy(cues.length))) return;
  const shift = round(clamp(delta, -Math.min(...cues.map(c => c.start)), p.duration - Math.max(...cues.map(c => c.end))));
  if (!shift && cues.every(c => c.role === role) && (copy || !slots)) return;
  const placement = slots ?? timeline.dropSlots(cues, role, shift, copy);
  change(() => {
    const placed = [];
    let focus = primary;
    for (const source of cues) {
      const cue = copy ? structuredClone(source) : source;
      if (copy) {
        cue.id = uid();
        if (source.id === primary) focus = cue.id;
        p.cues.push(cue);
      }
      cue.start = round(source.start + shift);
      cue.end = round(source.end + shift);
      cue.role = role;
      cue.timelineSlot = placement.get(source.id);
      placed.push(cue.id);
    }
    setSelection(placed, focus);
    view = "line";
  });
  if (copy) status(cues.length === 1 ? "Copied one clip." : "Copied " + cues.length + " clips.");
  focusCue(selected);
  return true;
}
function createRole(name) {
  return {
    id: uid(),
    name: name.trim().slice(0, 80),
    gain: 1,
    mute: false,
    solo: false,
  };
}
function newRole(assignIds = []) {
  if (!p || recordingBusy) return;
  if (p.roles.length >= 64) return status("This project already has 64 voice tracks.");
  const count = assignIds.length;
  modal(
    "role",
    "Add voice track",
    '<form id="role-form"><label class="field">Character name<input maxlength="80" id="role-name" required autocomplete="off" placeholder="e.g. Harmony"></label>' +
    (count ? '<label class="assign-new-track"><input id="assign-new-voice" type="checkbox" checked>Assign ' + (count === 1 ? "the selected clip" : count + " selected clips") + ' to this voice</label>' : '') +
    '<div class="dialog-actions"><button class="primary">Add track</button></div></form>',
  );
  $("role-form").onsubmit = (e) => {
    e.preventDefault();
    const name = $("role-name").value.trim();
    if (!name) return;
    const assign = count > 0 && $("assign-new-voice").checked;
    const role = createRole(name);
    change(() => {
      p.roles.push(role);
      if (assign) {
        const ids = new Set(assignIds);
        for (const cue of p.cues) {
          if (!ids.has(cue.id)) continue;
          cue.role = role.id;
          delete cue.timelineSlot;
        }
      }
    });
    closeModal();
    view = assign ? "line" : "mix";
    inspector();
  };
  $("role-name").focus();
}
function deleteSelectedClips() {
  if (!p || recordingBusy || !selectedIds.size) return;
  const count = selectedIds.size;
  change(() => {
    p.cues = p.cues.filter(c => !selectedIds.has(c.id));
    selectOnly(null);
  });
  status(count === 1 ? "Deleted 1 voice clip. Undo to restore it." : "Deleted " + count + " voice clips. Undo to restore them.");
  $("timeline-scroll").focus({preventScroll: true});
}
function deleteVoiceTracks(ids) {
  const tracks = p?.roles.filter(r => ids.has(r.id));
  if (!tracks?.length || recordingBusy) return;
  const lines = p.cues.filter(c => ids.has(c.role));
  const single = tracks.length === 1;
  const label = single ? tracks[0].name : tracks.length + " voice tracks";
  const inMixer = view === "mix";
  function remove() {
    change(() => {
      p.roles = p.roles.filter(r => !ids.has(r.id));
      p.cues = p.cues.filter(c => !ids.has(c.role));
      pruneSelection();
    });
    status(single ? "Deleted " + label + " voice track. Undo to restore it." : "Deleted " + label + ". Undo to restore them.");
    (inMixer ? $("mix-add") : $("timeline-scroll")).focus({preventScroll: true});
  }
  if (!lines.length) return remove();
  modal("delete-track", "Delete " + label + "?",
    '<p class="hint">Remove ' + (single ? 'this voice track and its ' : 'these voice tracks and their ') +
    (lines.length === 1 ? "1 line" : lines.length + " lines") +
    ' from the timeline? Undo restores the ' + (single ? 'track' : 'tracks') + ', lines and takes.</p>' +
    '<div class="dialog-actions"><button id="cancel-delete-track" class="subtle">Cancel</button>' +
    '<button id="confirm-delete-track" class="primary">Delete voice ' + (single ? 'track' : 'tracks') + '</button></div>');
  $("cancel-delete-track").onclick = closeModal;
  $("confirm-delete-track").onclick = () => { closeModal(); remove(); };
  $("cancel-delete-track").focus();
}
function addLine() {
  if (!p || recordingBusy) return;
  const old = active(),
    start = round(Math.min(audio.time, Math.max(0, p.duration - 0.1))),
    end = round(Math.min(p.duration, start + 2));
  const c = {
    id: uid(),
    role: old?.role || selectedTrackIds.values().next().value || p.roles[0]?.id,
    text: "",
    start,
    end,
    review: false,
    takes: [],
    active: null,
  };
  change((p) => {
    if (!c.role) {
      const role = createRole("Voice 1");
      p.roles.push(role);
      c.role = role.id;
    }
    p.cues.push(c);
    selectOnly(c.id);
    view = "line";
  });
  $("cue-text")?.focus();
}
function splitAt(lines, time) {
  const t = round(time);
  const targets = lines.filter(c => t > c.start + 0.03 && t < c.end - 0.03);
  if (!targets.length) {
    status("Place the cut inside a voice clip.");
    return;
  }
  change((p) => {
    const added = [];
    for (const c of targets) {
      const words = c.text.trim().split(/\s+/);
      const cut = clamp(Math.round(words.length * (t - c.start) / (c.end - c.start)), 1, words.length);
      const right = structuredClone(c);
      right.id = uid();
      right.start = t;
      right.text = words.slice(cut).join(" ");
      for (const take of right.takes) take.offset = round((take.offset || 0) + t - c.start);
      c.text = words.slice(0, cut).join(" ");
      c.end = t;
      p.cues.push(right);
      added.push(right.id);
    }
    setSelection(added, added[0]);
  });
}
function setEditTool(tool) {
  editTool = tool;
  $("sequence").dataset.tool = tool;
  $("split").setAttribute("aria-pressed", tool === "razor");
  $("range-tool").setAttribute("aria-pressed", tool === "range");
}
function setEditRange(range) {
  editRange = range;
  timeline.showRange(range);
  $("caption-range").hidden = !range;
  if (range) $("caption-range").title = "Generate captions from " + cropTime(range.start) + " to " + cropTime(range.end);
}
const timeline = new Timeline($("sequence"), {
  get project() {
    return p;
  },
  get selected() {
    return selected;
  },
  set selected(v) {
    selectOnly(v);
  },
  get selectedIds() {
    return selectedIds;
  },
  get selectedTrackIds() {
    return selectedTrackIds;
  },
  get recording() {
    return recordingBusy;
  },
  get tool() { return editTool; },
  get range() { return editRange; },
  setRange: setEditRange,
  saveTrackHeight: (project, track, height) => api("track-height", {project, track, height}).catch(alertError),
  razor: (id, time) => splitAt(p.cues.filter(c => c.id === id), time),
  openContextMenu: event => openTimelineMenu(event),
  audio,
  change,
  pause,
  select: gestureSelection,
  gestureSelection,
  boxSelect,
  selectTrack,
  renameTrack,
  canCopy,
  commitMove,
  seek,
  newRole,
});
const openTimelineMenu = bindTimelineMenu($("timeline-scroll"), (cueId, laneId) => {
  if (!p || recordingBusy || dialog.open) return null;
  const harmonyTracks = new Set(selectedTrackIds);
  if (cueId && !selectedIds.has(cueId)) {
    selectOnly(cueId);
    view = "line";
    render();
  }
  const ids = cueId ? [...selectedIds] : [];
  const roles = new Set(p.cues.filter(c => cueId && selectedIds.has(c.id)).map(c => c.role));
  return {
    count: ids.length,
    roles: p.roles.map(r => ({...r, color: roleColor(r.id)})),
    common: roles.size === 1 ? roles.values().next().value : null,
    assign: role => commitMove(ids, {role}),
    harmonise: cueId ? () => {
      const source = p.cues.find(c => c.id === cueId);
      if (source) showHarmonies(source, p, harmonyTracks, {modal, closeModal, change, setSelection, uid});
    } : null,
    add: () => newRole(ids),
    deleteTrack: laneId && !cueId ? () => deleteVoiceTracks(new Set([laneId])) : null,
    focus: () => cueId ? focusCue(cueId) : $("timeline-scroll").focus({preventScroll:true}),
  };
});
function render() {
  $("line-tab").setAttribute("aria-pressed", view === "line");
  $("mix-tab").setAttribute("aria-pressed", view === "mix");
  const c = active();
  $("project-title").textContent = p?.title || "Dubbing studio";
  $("project-meta").textContent = p
    ? timeLabel(p.duration, false) +
      "   ·   " +
      p.roles.length +
      " character " +
      (p.roles.length === 1 ? "track" : "tracks") +
      "   ·   " +
      p.cues.length +
      " lines"
    : "Open a clip to start editing.";
  $("length").textContent = " / " + timeLabel(p?.duration || 0);
  for (const id of [
    "play",
    "loop",
    "rewind",
    "export",
    "new-line",
    "trim-project",
    "zoom",
    "fit",
    "fullscreen",
    "cc",
  ])
    $(id).disabled = !p || recordingBusy;
  $("add").disabled = recordingBusy;
  $("library").disabled = recordingBusy;
  $("jobs").disabled = recordingBusy;
  $("loop").disabled = !c || recordingBusy;
  $("split").disabled = $("range-tool").disabled = $("caption-range").disabled = !p || recordingBusy;
  $("undo").disabled = !undo.length || recordingBusy;
  $("redo").disabled = !redo.length || recordingBusy;
  $("line-tab").disabled = $("mix-tab").disabled = recordingBusy;
  $("empty-monitor").hidden = !!p;
  $("video").hidden = !p;
  $("loop").setAttribute("aria-pressed", loop);
  $("cc").setAttribute("aria-pressed", cc);
  inspector();
  timeline.render();
  updateReviewBar();
  captionCache = "";
  position();
}
function inspector() {
  $("line-tab").textContent = selectedTrackIds.size ? "Track inspector" : "Line inspector";
  $("line-tab").setAttribute("aria-pressed", view === "line");
  $("mix-tab").setAttribute("aria-pressed", view === "mix");
  const body = $("inspect-body"),
    c = active();
  if (!p) {
    body.innerHTML =
      '<p class="hint">Your characters and takes will appear here.</p>';
    return;
  }
  if (view === "mix") {
    renderMixer(body);
    return;
  }
  if (selectedTrackIds.size) {
    const tracks = p.roles.filter(r => selectedTrackIds.has(r.id));
    const heading = tracks.length === 1 ? tracks[0].name : tracks.length + " voice tracks selected";
    const clips = p.cues.filter(cue => selectedTrackIds.has(cue.role)).length;
    const mixButton = (key, label) => {
      const state = tracks.every(r => r[key]) ? "true" : tracks.some(r => r[key]) ? "mixed" : "false";
      return '<button id="track-' + key + '" aria-pressed="' + state + '">' + label + '</button>';
    };
    body.innerHTML = '<div class="group-head"><h3>' + esc(heading) + '</h3>' +
      '<button class="icon" id="delete-selected-tracks" title="Delete selected tracks (Delete)" aria-label="Delete selected voice tracks">' + icon("trash") + '</button></div>' +
      '<p class="hint">' + clips + (clips === 1 ? ' voice clip' : ' voice clips') + '</p>' +
      '<div class="buttons track-mix-actions">' + mixButton("mute", "Mute (M)") + mixButton("solo", "Solo (S)") + '</div>';
    $("delete-selected-tracks").onclick = () => deleteVoiceTracks(selectedTrackIds);
    $("track-mute").onclick = () => toggleTrackMix("mute");
    $("track-solo").onclick = () => toggleTrackMix("solo");
    return;
  }
  if (selectedIds.size > 1) {
    const roles = new Set(p.cues.filter(c => selectedIds.has(c.id)).map(c => c.role));
    const common = roles.size === 1 ? roles.values().next().value : null;
    body.innerHTML = '<div class="group-head"><h3>' + selectedIds.size + ' clips selected</h3>' +
      '<button id="delete-clips" class="icon" title="Delete selected clips (Delete)" aria-label="Delete selected clips">' + icon("trash") + '</button></div><label class="field">Voice track<select id="selection-role">' +
      (common ? '' : '<option value="" disabled selected>Multiple voices</option>') + roleOptions(common) + '</select></label>';
    $("delete-clips").onclick = deleteSelectedClips;
    $("selection-role").onchange = e => commitMove(selectedIds, {role: e.target.value});
    return;
  }
  if (!c) {
    body.innerHTML =
      '<h3>Choose a line</h3><p class="hint">Select a colored line in the timeline to change its timing, edit the words, or record a take.</p><button id="inspect-add">' +
      icon("plus") +
      "Add line at playhead</button>";
    $("inspect-add").onclick = addLine;
    return;
  }
  const role = p.roles.find((r) => r.id === c.role);
  body.innerHTML =
    '<div class="line-title"><h3><i class="swatch" style="--role:' +
    roleColor(c.role) +
    '"></i>' +
    esc(role.name) +
    "</h3>" +
    (c.review
      ? '<button id="review" class="review-btn" title="Mark this line as reviewed">Needs review</button>'
      : '<button id="review" class="subtle mini-review" title="Flag this line for review">' +
        icon("check") +
        " Reviewed</button>") +
    "</div>" +
    (c.review && c.reviewReason ? '<p class="hint review-reason">' + esc(c.reviewReason) + '</p>' : '') +
    '<label class="field">Line text<textarea id="cue-text" rows="2" maxlength="4000">' +
    esc(c.text) +
    "</textarea></label>" +
    '<div class="field-triplet"><label class="field">Character<select id="cue-role">' +
    roleOptions(c.role) +
    "</select></label>" +
    '<label class="field">In (sec)<input type="number" id="cue-start" min="0" max="' +
    p.duration +
    '" step=".001" value="' +
    c.start +
    '"></label>' +
    '<label class="field">Out (sec)<input type="number" id="cue-end" min="0" max="' +
    p.duration +
    '" step=".001" value="' +
    c.end +
    '"></label></div>' +
    '<div class="takes"><div class="group-head"><h3>Takes</h3><button id="delete-line" title="Delete line (Undo available)" aria-label="Delete line" class="icon">' +
    icon("trash") +
    "</button></div>" +
    '<div class="take-actions"><select id="take-select" aria-label="Active take"><option value="">No take</option>' +
    c.takes
      .map(
        (t, i) =>
          '<option value="' +
          esc(t.file) +
          '" ' +
          (t.file === c.active ? "selected" : "") +
          ">" +
          esc(t.label || "Take " + (i + 1)) +
          "</option>",
      )
      .join("") +
    "</select>" +
    '<button id="record" class="rec ' +
    (recordingBusy ? "live" : "") +
    '">' +
    icon(recordingBusy ? "stop" : "record") +
    (recordingBusy ? "Stop" : "Record") +
    "</button>" +
    '<button id="import-take" class="icon" title="Import a take" aria-label="Import a take">' +
    icon("import") +
    "</button></div></div>";
  // Keep the focused textarea in place. Replacing it on blur can swallow the
  // click that moved focus to Record or to another timeline clip.
  let textEntryStarted = false;
  $("cue-text").oninput = (e) => {
    if (!textEntryStarted) {
      rememberUndo(snapshot());
      textEntryStarted = true;
    }
    lineRecovery.remember(c, "text");
    c.text = e.target.value;
    markChanged();
    timeline.render();
    captionCache = "";
    position();
    $("undo").disabled = false;
    $("redo").disabled = true;
  };
  $("cue-text").onblur = () => {
    textEntryStarted = false;
    flush().catch(alertError);
  };
  $("cue-role").onchange = (e) => {
    const id = e.target.value;
    if (!p.roles.some(r => r.id === id) || c.role === id) return;
    lineRecovery.remember(c, "role");
    change(() => { c.role = id; delete c.timelineSlot; });
    flush().catch(alertError);
  };
  for (const [field, key] of [
    ["cue-start", "start"],
    ["cue-end", "end"],
  ])
    $(field).onchange = (e) => {
      const n = Number(e.target.value);
      if (!e.target.value || !Number.isFinite(n)) {
        inspector();
        return;
      }
      if (key === "start") {
        const lower = c.takes.length
            ? Math.max(
                0,
                c.start - Math.min(...c.takes.map((t) => t.offset || 0)),
              )
            : 0,
          next = round(clamp(n, lower, c.end - 0.015));
        change(() => {
          for (const t of c.takes)
            t.offset = round((t.offset || 0) + next - c.start);
          c.start = next;
        });
      } else
        change(() => (c.end = round(clamp(n, c.start + 0.015, p.duration))));
    };
  $("review").onclick = () => {
    lineRecovery.remember(c, "review");
    change(() => {
      c.review = !c.review;
      if (!c.review) delete c.reviewReason;
    });
    flush().catch(alertError);
  };
  $("delete-line").onclick = deleteSelectedClips;
  $("take-select").onchange = (e) => {
    const v = e.target.value;
    change(() => (c.active = v || null));
  };
  $("record").onclick = handle(() =>
    recordingBusy ? finishRecording() : startRecording(),
  );
  $("import-take").onclick = () => $("take-input").click();
  if (recordingBusy)
    for (const el of body.querySelectorAll(
      "input,textarea,select,button:not(#record)",
    ))
      el.disabled = true;
}
function renderMixer(body) {
  const flagged = p.cues.filter(c => c.review).length;
  const volume = (value, key, id = "") =>
    '<input type="range" aria-label="' +
    esc(key) +
    ' volume" data-volume="' +
    esc(key) +
    '" data-role="' +
    esc(id) +
    '" min="0" max="' +
    (id ? 2 : 1) +
    '" step=".01" value="' +
    value +
    '"><output>' +
    Math.round(value * 100) +
    "%</output>";
  let html =
    (p.separated
      ? '<div class="mix-row"><label>Backing</label><div class="buttons">' +
        volume(p.backing, "backing") +
        "</div></div>"
      : "") +
    '<div class="mix-row"><label>' +
    (p.separated ? "Guide vocals" : "Source mix") +
    '</label><div class="buttons">' +
    volume(p.guide, "guide") +
    "</div></div>";
  for (const r of p.roles)
    html +=
      '<div class="mix-row"><input class="text" maxlength="80" data-rename="' +
      esc(r.id) +
      '" aria-label="Character name" value="' +
      esc(r.name) +
      '"><div class="buttons">' +
      volume(r.gain, "gain", r.id) +
      '<button class="icon" type="button" data-delete-role="' + esc(r.id) +
      '" title="Delete voice track" aria-label="Delete voice track: ' + esc(r.name) + '">' + icon("trash") + '</button>' +
      "</div></div>";
  body.innerHTML =
    html +
    '<div class="buttons"><button id="mix-add">' +
    icon("plus") +
    'Track</button>' + (p.roles.some((r) => r.detectedName === r.name && p.cues.some((c) => c.role === r.id && c.text.trim()))
      ? '<button id="assign-voices">Assign voices…</button>' : '') + '</div>' +
    (flagged ? '<button id="mix-review-lines">Review uncertain lines (' + flagged + ')</button>' : '') +
    '<details id="mixer-advanced"><summary>Advanced tools</summary><button id="cast">' +
    icon("spark") + 'Suggest cast with Codex</button></details>' +
    (p.notes || []).map((n) => '<p class="hint">' + esc(n) + "</p>").join("");
  body.querySelectorAll("[data-volume]").forEach((el) => {
    el.oninput = () =>
      (el.nextElementSibling.textContent = Math.round(el.value * 100) + "%");
    el.onchange = () =>
      change(() => {
        if (el.dataset.role)
          p.roles.find((r) => r.id === el.dataset.role).gain = +el.value;
        else p[el.dataset.volume] = +el.value;
      });
  });
  body.querySelectorAll("[data-rename]").forEach(
    (el) =>
      (el.onchange = () => {
        const n = el.value.trim();
        if (n)
          change(
            () => (p.roles.find((r) => r.id === el.dataset.rename).name = n),
          );
        else inspector();
      }),
  );
  body.querySelectorAll("[data-delete-role]").forEach(el => {
    el.onclick = () => deleteVoiceTracks(new Set([el.dataset.deleteRole]));
  });
  $("mix-add").onclick = () => newRole();
  if ($("assign-voices")) $("assign-voices").onclick = handle(() => reviewTrackNames(p.id, true));
  if (flagged) $("mix-review-lines").onclick = handle(() => reviewUncertainLines(p.id, true));
  $("cast").onclick = castDialog;
}
function position() {
  $("clock").textContent = timeLabel(audio.time);
  timeline.updatePin();
  if (!p) return;
  const now = audio.time,
    lines = cc ? p.cues.filter((c) => now >= c.start && now < c.end) : [],
    key = JSON.stringify(lines.map((c) => [c.id, c.text, c.role]));
  if (key !== captionCache) {
    captionCache = key;
    $("captions").innerHTML = lines
      .filter((c) => c.text)
      .map(
        (c) =>
          '<div class="caption" style="--role:' +
          roleColor(c.role) +
          '"><b>' +
          esc(p.roles.find((r) => r.id === c.role)?.name) +
          "</b>" +
          esc(c.text) +
          "</div>",
      )
      .join("");
  }
}
async function play() {
  if (!p || recordingBusy) return;
  if (audio.playing) {
    pause();
    return;
  }
  const c = active();
  if (loop && c && (audio.time < c.start || audio.time >= c.end - 0.02))
    seek(c.start);
  else if (audio.time >= p.duration - 0.04) seek(0);
  if (await audio.play(loop && c ? c.end : null))
    $("play").innerHTML = icon("pause");
}
let atLimit = false;
audio.onLimit = handle(async () => {
  if (atLimit) return;
  atLimit = true;
  try {
    if (recordingBusy) {
      finishRecording();
      return;
    }
    const wasLinePreview = audio.guideOnly;
    pause();
    if (!wasLinePreview && loop && active()) {
      seek(active().start);
      await play();
    }
  } finally {
    atLimit = false;
  }
});
audio.onError = alertError;
function frame() {
  if (
    audio.playing &&
    audio.limit !== null &&
    audio.time >= audio.limit - 0.006
  )
    audio.onLimit();
  if (audio.playing) position();
  requestAnimationFrame(frame);
}
requestAnimationFrame(frame);
$("video").addEventListener("timeupdate", () => {
  position();
  if (audio.playing && audio.limit !== null && audio.time >= audio.limit)
    audio.onLimit();
});
$("video").addEventListener(
  "pause",
  () => ($("play").innerHTML = icon("play")),
);
$("video").addEventListener("loadedmetadata", position);
let pendingPlay = null;
function pauseMainForPreview() {
  if (audio.playing || pendingPlay) {
    pendingPlay = null;
    pause();
  }
}
dialog.addEventListener("play", (event) => {
  if (event.target.id === "marker-video") pauseMainForPreview();
}, true);
async function toggleMainPlayback() {
  if (pendingPlay) {
    pendingPlay = null;
    pause();
    return;
  }
  if (!p || recordingBusy || audio.playing) return play();
  const request = play();
  pendingPlay = request;
  try { await request; }
  catch (err) { if (pendingPlay === request || err.name !== "AbortError") throw err; }
  finally { if (pendingPlay === request) pendingPlay = null; }
}
$("play").onclick = handle(toggleMainPlayback);
bindPlaybackShortcut(handle((target) => {
  if (recordingBusy) return finishRecording();
  if (dialog.open) {
    if (dialogType === "trim-project") {
      if (!$("trim-form").inert) $("trim-play").click();
      return;
    }
    const marker = $("speaker-marker-review");
    if (marker) {
      if (!marker.inert && !$("marker-editor").hidden) $("marker-play").click();
      return;
    }
    if (dialogType === "track-names") {
      const row = target.closest?.(".track-name-row");
      const button = trackPreview && !trackPreview.sample.paused ? trackPreview.button :
        row?.querySelector("[data-track-preview]") ?? trackPreview?.button ?? content.querySelector("[data-track-preview]");
      if (button && !button.closest("[inert]")) button.click();
      return;
    }
  }
  return toggleMainPlayback();
}), () => !$("model-download").open && Boolean(p || recordingBusy || (dialog.open &&
  ($("speaker-marker-review") || dialogType === "track-names"))));
$("rewind").onclick = () => seek(0);
$("trim-project").onclick = handle(async () => {
  if (!p || recordingBusy || dialog.open) return;
  const project = p;
  pauseMainForPreview();
  await flush();
  if (p !== project || recordingBusy || dialog.open) return;
  showProjectTrim(project, editRange, audio.time, {
    modal, media,
    submit: async (start, end) => {
      const form = $("trim-form");
      const {job} = await api("trim-project", {id: project.id, revision: project.revision, start, end});
      if (form.isConnected && dialog.open && dialogType === "trim-project") {
        jobsDialog();
        followTrimJob = job;
      }
      await poll();
    },
  });
});
$("new-line").onclick = addLine;
$("split").onclick = () => setEditTool(editTool === "razor" ? "select" : "razor");
$("range-tool").onclick = () => setEditTool(editTool === "range" ? "select" : "range");
$("caption-range").onclick = handle(async () => {
  if (!p || !editRange || recordingBusy) return;
  const project = p, range = {...editRange};
  const button = $("caption-range");
  button.disabled = true;
  try {
    await flush();
    let mode = project.transcriptionMode || "fast", allowMediumDownload = false;
    if (mode === "accurate" && !(await api("transcription-model")).cached) {
      const decision = await confirmMediumDownload();
      if (decision === "fast") mode = "fast";
      else if (decision === "download") allowMediumDownload = true;
      else return;
    }
    if (p !== project || recordingBusy) return;
    const result = await api("generate-range-captions", {id:project.id, ...range,
      transcriptionMode:mode, allowMediumDownload});
    jobsDialog();
    followCaptionJob = result.job;
    await poll();
  } finally { button.disabled = !p || recordingBusy; }
});
async function reviewRangeCaptions(job) {
  const draft = await api("range-caption-preview", {job});
  if (!dialog.open || dialogType !== "jobs") return;
  if (p?.id !== draft.project) await openProject(draft.project);
  if (p?.id !== draft.project || recordingBusy) return;
  pause();
  showCaptionPreview(draft, p, {modal, closeModal, change, setSelection, uid, handle, flush,
    check:() => api("range-caption-preview", {job}),
    done:async () => { await api("dismiss-range-captions", {job}); await poll(); }});
}
$("undo").onclick = () => restore(undo, redo);
$("redo").onclick = () => restore(redo, undo);
$("loop").onclick = handle(async () => {
  loop = !loop;
  $("loop").setAttribute("aria-pressed", loop);
  if (audio.playing) {
    pause();
    await play();
  }
});
$("cc").onclick = () => {
  cc = !cc;
  $("cc").setAttribute("aria-pressed", cc);
  position();
};
$("fullscreen").onclick = handle(async () => {
  if (document.fullscreenElement) await document.exitFullscreen();
  else await $("monitor").requestFullscreen();
});
$("line-tab").onclick = () => {
  view = "line";
  inspector();
};
$("mix-tab").onclick = () => {
  view = "mix";
  inspector();
};
timeline.bindZoom($("zoom"), $("fit"));
new ResizeObserver(() => timeline.resize()).observe($("timeline-scroll"));
function toggleTrackMix(key) {
  const tracks = p.roles.filter(r => selectedTrackIds.has(r.id));
  if (!tracks.length) return;
  const focusId = document.activeElement.id;
  const enabled = !tracks.every(r => r[key]);
  change(() => { for (const r of tracks) r[key] = enabled; });
  if (focusId === "track-" + key) $(focusId)?.focus({preventScroll:true});
  else focusSelection();
}
document.addEventListener("keydown", (e) => {
  if (
    e.defaultPrevented || e.isComposing || e.altKey || timeline.cancelGesture ||
    e.target.closest("input,textarea,select,[contenteditable]") ||
    dialog.open ||
    recordingBusy ||
    !p
  )
    return;
  const k = e.key.toLowerCase(), command = e.ctrlKey || e.metaKey;
  const onTimeline = $("timeline-scroll").contains(e.target);
  if (command && (k === "z" || k === "y")) {
    e.preventDefault();
    if (e.shiftKey || k === "y") restore(redo, undo);
    else restore(undo, redo);
  } else if (command && k === "a" && onTimeline) {
    e.preventDefault();
    if (selectedTrackIds.size) {
      setSelection([], null, null, p.roles.map(r => r.id));
      render();
      focusSelection();
    } else boxSelect(p.cues.map(c => c.id));
  } else if (command && k === "k") {
    e.preventDefault();
    if (!e.repeat) {
      const tracks = e.shiftKey ? [] : [...selectedTrackIds];
      const selectedHere = p.cues.filter(c => selectedIds.has(c.id) && c.start < audio.time && audio.time < c.end);
      const scope = tracks.length ? p.cues.filter(c => tracks.includes(c.role)) :
        !e.shiftKey && selectedHere.length ? selectedHere : p.cues;
      splitAt(scope, audio.time);
    }
  } else if (command) return;
  else if (!e.shiftKey && (k === "c" || k === "v")) setEditTool(k === "c" ? "razor" : "select");
  else if (!e.shiftKey && (k === "i" || k === "o")) {
    const t = round(audio.time);
    const start = k === "i" ? t : editRange && editRange.start < t ? editRange.start : 0;
    const end = k === "o" ? t : editRange && editRange.end > t ? editRange.end : p.duration;
    if (end - start >= .1) setEditRange({start, end});
  }
  else if (onTimeline && (k === "delete" || k === "backspace")) {
    e.preventDefault();
    if (e.repeat) return;
    if (selectedTrackIds.size) deleteVoiceTracks(selectedTrackIds);
    else deleteSelectedClips();
  } else if (onTimeline && k === "escape") {
    setEditTool("select");
    setEditRange(null);
    boxSelect([]);
  } else if (onTimeline && k === "f2" && (e.target.closest("[data-track-select]") || selectedTrackIds.size === 1)) {
    e.preventDefault();
    renameTrack(e.target.closest("[data-track-select]")?.dataset.trackSelect || selectedTrackIds.values().next().value);
  } else if (onTimeline && selectedTrackIds.size && (k === "m" || k === "s")) {
    e.preventDefault();
    if (!e.repeat) toggleTrackMix(k === "m" ? "mute" : "solo");
  } else if (k === "s" && !selectedTrackIds.size && selectedIds.size <= 1 && !e.repeat)
    splitAt(active() ? [active()] : [], audio.time);
  else if (k === "l" && !e.repeat) $("loop").click();
  else if (k === "home") {
    e.preventDefault();
    seek(0);
  } else if (k === "arrowleft" || k === "arrowright") {
    e.preventDefault();
    seek(audio.time + (k === "arrowleft" ? -1 : 1) * (e.shiftKey ? 1 : 1 / 30));
  }
});
window.addEventListener("beforeunload", (e) => {
  if (pending !== persisted || recordingBusy) {
    lineRecovery.checkpoint(p);
    e.preventDefault();
    e.returnValue = "";
  }
});
async function openProject(id, focusFlag = false) {
  if (recordingBusy || loading) return;
  loading = true;
  try {
    try {
      await flush();
    } catch (e) {
      if (
        !window.confirm(
          "Local changes could not be saved. Discard them and open the selected project?",
        )
      )
        throw e;
      lineRecovery.clear(p);
    }
    await timeline.heightWrites;
    const stored = lineRecovery.stored(id);
    if (stored) await api("recover-line-edits", stored);
    const next = await api("project?id=" + encodeURIComponent(id));
    lineRecovery.clear(next);
    pause();
    p = next;
    setEditTool("select");
    setEditRange(null);
    p.revision ??= 0;
    pending = persisted = 0;
    saveError = null;
    undo = [];
    redo = [];
    loop = false;
    view = "line";
    const flag = (focusFlag || p.importReview?.step === "lines") && flaggedLines(p)[0];
    selectOnly((flag || [...p.cues].sort((a, b) => a.start - b.start)[0])?.id);
    const zoom = $("zoom");
    zoom.value = String(clamp(p.duration / 30, 1.5, Number(zoom.max)));
    timeline.zoom = zoom.valueAsNumber;
    audio.setProject(p, (file) => media(id, file));
    $("save-status").textContent = "Saved locally";
    localStorage.setItem("dubstudio.last", id);
    closeModal();
    render();
    $("timeline-scroll").scrollTo(timeline.panRoom, 0);
    if (flag) {
      seek(flag.start);
      revealCue(flag);
    }
    status(p.notes?.[0] || "Ready to rehearse.");
  } finally {
    loading = false;
  }
}
async function openDemo() {
  if (recordingBusy) return;
  status("Opening the demo…");
  const result = await api("demo", {});
  await openProject(result.id);
  await poll();
}
$("empty-demo").onclick = handle(openDemo);
async function uploadTake(blob, id, cid, label) {
  if (!blob.size)
    throw Error(
      "The recording is empty. Check your microphone and record again.",
    );
  status("Preparing take…");
  const t = await api("take?id=" + encodeURIComponent(id), blob, true);
  if (p?.id !== id)
    throw Error("The project changed before the take was attached.");
  const c = p.cues.find((c) => c.id === cid);
  if (!c) throw Error("The line was removed before the take was attached.");
  if (label) t.label = label.slice(0, 60);
  change(() => {
    c.takes.push(t);
    c.active = t.file;
  });
  await flush();
  status("Take saved and selected.");
}
$("take-input").onchange = handle(async (e) => {
  const file = e.target.files[0],
    c = active();
  e.target.value = "";
  if (file && c) {
    pause();
    await uploadTake(file, p.id, c.id, file.name);
  }
});
async function startRecording() {
  const c = active();
  if (!c || recordingBusy) return;
  if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder)
    throw Error(
      "Open Dub Studio in a current Edge or Chrome browser to record.",
    );
  pause();
  recordingBusy = true;
  const request = ++recordRequest;
  let stream = null,
    recorder = null;
  render();
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        echoCancellation: false,
        noiseSuppression: false,
        autoGainControl: false,
      },
    });
    if (request !== recordRequest) {
      stream.getTracks().forEach((t) => t.stop());
      return;
    }
    const mime = ["audio/webm;codecs=opus", "audio/mp4", "audio/webm"].find(
      (type) => MediaRecorder.isTypeSupported(type),
    );
    recorder = new MediaRecorder(stream, mime ? { mimeType: mime } : {});
    const chunks = [],
      id = p.id,
      cid = c.id;
    rec = { recorder, stream, cancel: false, start: c.start, id: cid };
    recorder.ondataavailable = (e) => {
      if (e.data.size) chunks.push(e.data);
    };
    recorder.onerror = (e) => {
      status("Microphone error: " + (e.error?.message || "recording stopped"));
      if (rec) rec.cancel = true;
      finishRecording();
    };
    recorder.onstop = handle(async () => {
      const cancel = rec?.cancel;
      stream.getTracks().forEach((t) => t.stop());
      rec = null;
      audio.exclude = null;
      recordingBusy = false;
      pause();
      seek(c.start);
      render();
      if (!cancel)
        await uploadTake(
          new Blob(chunks, { type: recorder.mimeType || "audio/webm" }),
          id,
          cid,
          "Take " + (c.takes.length + 1),
        );
    });
    audio.exclude = c.id;
    audio.seek(c.start);
    await audio.prime();
    if (request !== recordRequest) return;
    if ((await audio.play(c.end)) && request === recordRequest) {
      recorder.start(100);
      status(
        "Recording " +
          p.roles.find((r) => r.id === c.role).name +
          " — headphones recommended.",
      );
    }
  } catch (e) {
    if (recorder?.state === "recording") {
      rec.cancel = true;
      recorder.stop();
    } else {
      stream?.getTracks().forEach((t) => t.stop());
      rec = null;
      recordingBusy = false;
      audio.exclude = null;
      render();
    }
    throw e;
  }
}
function finishRecording() {
  if (rec?.recorder?.state === "recording") {
    rec.recorder.stop();
    pause();
    return;
  }
  recordRequest++;
  rec?.stream.getTracks().forEach((t) => t.stop());
  rec = null;
  audio.exclude = null;
  recordingBusy = false;
  pause();
  render();
}
function castDialog() {
  if (!p || recordingBusy) return;
  const id = p.id;
  modal(
    "cast",
    "Suggest character assignments",
    '<form id="cast-form"><label class="field">Character names, if known<input id="cast-list" maxlength="2000" placeholder="Lead vocalist, Harmony, Announcer"></label><p class="hint">Send the timed transcript and character names to your signed-in Codex CLI. Video and recordings stay on this PC.</p><div class="dialog-actions"><button class="primary" id="cast-send">Get suggestions</button></div></form>',
  );
  $("cast-form").onsubmit = handle(async (e) => {
    e.preventDefault();
    await flush();
    $("cast-send").disabled = true;
    $("cast-send").textContent = "Asking Codex…";
    let response;
    try {
      response = await api("cast", { id, cast: $("cast-list").value });
    } finally {
      if ($("cast-send")) {
        $("cast-send").disabled = false;
        $("cast-send").textContent = "Get suggestions";
      }
    }
    if (dialogType !== "cast" || p?.id !== id) return;
    const suggestions = response.assignments.filter(
      (a) => p.cues.some((c) => c.id === a.cue) && String(a.name || "").trim(),
    );
    const items = suggestions
      .map((a) => {
        const c = p.cues.find((c) => c.id === a.cue);
        return (
          '<label class="check"><input type="checkbox" checked data-suggestion="' +
          esc(c.id) +
          '"><span><strong>' +
          esc(a.name) +
          "</strong> · " +
          timeLabel(c.start) +
          "<br>" +
          esc(c.text) +
          "</span></label>"
        );
      })
      .join("");
    content.innerHTML =
      items +
      '<div class="dialog-actions"><button id="apply-cast" class="primary">Apply selected</button></div>';
    $("apply-cast").onclick = () => {
      const ids = new Set(
        [...content.querySelectorAll("input:checked")].map(
          (e) => e.dataset.suggestion,
        ),
      );
      change(() => {
        for (const a of suggestions) {
          if (!ids.has(a.cue)) continue;
          const name = a.name.trim().slice(0, 80);
          let r = p.roles.find(
            (r) => r.name.toLowerCase() === name.toLowerCase(),
          );
          if (!r && p.roles.length < 64) {
            r = createRole(name);
            p.roles.push(r);
          }
          if (r) p.cues.find((c) => c.id === a.cue).role = r.id;
        }
      });
      closeModal();
    };
  });
}
function linkStart(u) {
  if (!u) return 0;
  const s = u.searchParams.get("t") || u.searchParams.get("start") || new URLSearchParams(u.hash.slice(1)).get("t") || "";
  if (/^\d+$/.test(s)) return +s;
  const m = /^(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?$/.exec(s);
  return m && s ? +(m[1] || 0) * 3600 + +(m[2] || 0) * 60 + +(m[3] || 0) : 0;
}
function helpButton(label, help, hint) {
  return '<button type="button" class="option-help" aria-label="Help for ' + esc(label) + '" title="' +
    esc(help) + '" aria-expanded="false" aria-controls="' + hint + '"><span aria-hidden="true">?</span></button>';
}
function importOption(id, label, help, checked = false) {
  const hint = id + "-help";
  return '<div class="import-option"><div class="import-option-heading">' +
    '<label class="check" title="' + esc(help) + '"><input type="checkbox" id="' + id +
    '" aria-describedby="' + hint + '"' + (checked ? ' checked' : '') + '>' + esc(label) + '</label>' +
    helpButton(label, help, hint) + '</div><p class="hint option-explanation" id="' + hint + '" hidden>' + esc(help) + '</p></div>';
}
function confirmMediumDownload() {
  const prompt = $("model-download");
  prompt.returnValue = "cancel"; // Escape must also cancel after a previous approval.
  return new Promise(resolve => {
    prompt.addEventListener("close", () => resolve(prompt.returnValue), { once: true });
    prompt.showModal();
  });
}
function addDialog(previous = null) {
  let markedRange = previous;
  const modeHelp = "When Studio transcribes audio on this PC, Fast considers fewer possible wordings to save time. More accurate uses Whisper Medium (about 1.5 GB on first download) and checks word timing at speaker changes when speaker detection is on.";
  modal(
    "add",
    previous ? "Edit import settings" : "Add a clip",
    '<form id="prep-form"><label class="field">YouTube link or local video<div class="row"><input class="text" id="source" placeholder="Paste a link or choose a file" required autocomplete="off"><button type="button" id="browse" aria-label="Choose local video">' +
      icon("folder") +
      "Browse</button></div></label>" +
      '<div class="field-pair"><label class="field">Start time<input id="start" placeholder="0:00"></label><label class="field">Clip length (up to 2:30)<input id="clip-length" value="2:30" required></label></div>' +
      '<div class="field-pair transcription-fields"><label class="field">Spoken language<select id="language"><option value="en">English</option><option value="auto">Detect automatically</option></select></label>' +
      '<div class="field"><div class="import-option-heading"><label for="transcription-mode">Transcription mode</label>' +
      helpButton("transcription mode", modeHelp, "transcription-mode-help") + '</div>' +
      '<select id="transcription-mode" aria-describedby="transcription-mode-help"><option value="fast">Fast</option><option value="accurate">More accurate (slower)</option></select></div></div>' +
      '<p class="hint" id="transcription-mode-help" hidden>' + esc(modeHelp) + '</p>' +
      '<div class="import-options">' +
      importOption("youtube-captions", "Use YouTube captions", "Use the video's caption text and timing. Studio tries creator captions first, then automatic captions. If your clip has no usable captions, Studio transcribes it locally in the selected mode. More accurate falls back to Fast if Whisper Medium hasn't been downloaded.") +
      importOption("separate", "Separate guide vocals from backing", "Keep the music and effects playing when the original voices are muted for dubbing. Separation takes extra processing time.", true) +
      importOption("identify", "Detect speakers and overlapping voices", "Use the audio on this PC to group lines by voice and find places where people speak together. Names in subtitle files supplied with local videos carry over.", true) +
      '<div id="speaker-settings"><label class="field speaker-count">Number of speakers<input id="speaker-count" type="number" min="1" max="8" step="1" placeholder="Auto" aria-describedby="speaker-count-hint"></label>' +
      '<p id="speaker-count-hint" class="hint">Enter 1–8 to limit how many voice tracks Studio creates, or leave blank for Auto.</p></div>' +
      importOption("mark-speakers", "Mark speakers on video", "Give each character a name and mark two short examples where they speak alone. Studio compares how they sound with later lines and flags uncertain matches.") +
      importOption("review-track-names", "Name unidentified tracks", "Before finishing, listen to an example from each unidentified voice. Pick its character from the cast or add a character once and reuse it.") +
      importOption("review-uncertain-lines", "Review uncertain lines", "Pause before finishing if a speaker or line needs checking. Listen, correct the words or character, or continue with the line flagged.") +
      '</div><details id="import-advanced"><summary>Advanced tools</summary><div class="advanced-options">' +
      importOption("name-voices", "Suggest character names with Codex", "For playable maps, Codex uses the transcript and your cast hints to suggest names. If you enter a speaker count, it names the detected tracks. The audio stays on this PC.") +
      '<div id="cast-context" hidden><label class="field">Cast or scene description<input id="cast-hint" maxlength="2000" placeholder="Optional, e.g. Mara calls Kit on the radio"></label>' +
      '<p class="hint">Uses your signed-in Codex plan and shares the timed transcript and your cast hints.</p></div></div></details>' +
      '<p class="hint" id="source-check" role="status" hidden></p><div class="dialog-actions"><button type="submit" class="primary" id="prepare">' +
      icon("plus") +
      'Create playable map</button><button type="submit" id="studio-only" class="subtle">Prepare for Studio only</button></div></form>',
  );
  const mode = $("transcription-mode"), reviewLines = $("review-uncertain-lines");
  mode.value = (previous ? previous.transcriptionMode : library.transcriptionMode) || "fast";
  reviewLines.checked = previous?.reviewUncertainLines ?? (mode.value === "accurate");
  let customReviewChoice = previous?.reviewUncertainLines !== undefined;
  reviewLines.onchange = () => { customReviewChoice = true; };
  mode.onchange = () => {
    if (!customReviewChoice) reviewLines.checked = mode.value === "accurate";
  };
  const captions = $("youtube-captions"), source = $("source");
  source.oninput = () => {
    const url = URL.canParse(source.value) ? new URL(source.value) : null;
    const youtube = url && ["http:", "https:"].includes(url.protocol) && !url.username && !url.password &&
      ["youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"].includes(url.hostname);
    $("start").placeholder = timeLabel(linkStart(url), false);
    captions.closest(".import-option").hidden = captions.disabled = !youtube;
  };
  source.value = previous?.source || "";
  source.oninput();
  captions.checked = previous?.useYoutubeCaptions === true;
  $("name-voices").onchange = () => {
    $("cast-context").hidden = !$("name-voices").checked;
  };
  $("identify").onchange = () => {
    $("speaker-count").disabled = !$("identify").checked;
    $("speaker-settings").hidden = !$("identify").checked;
  };
  if (previous) {
    $("start").value = previous.start == null ? "" : cropTime(previous.start);
    $("clip-length").value = cropTime(previous.length ?? 150);
    $("language").value = previous.language ?? "en";
    $("separate").checked = previous.separate ?? true;
    $("identify").checked = previous.identify ?? true;
    $("identify").onchange();
    $("speaker-count").value = previous.speakerCount ?? "";
    $("review-track-names").checked = !!previous.reviewTrackNames;
    $("mark-speakers").checked = !!(previous.markSpeakers || previous.speakerHints?.length);
    $("name-voices").checked = !!previous.nameVoices;
    $("name-voices").onchange();
    $("cast-hint").value = previous.cast ?? "";
    $("import-advanced").open = !!previous.nameVoices;
    if (previous.install) {
      $("prepare").textContent = "Restart map import";
    } else {
      const studio = $("studio-only"), map = $("prepare");
      studio.textContent = "Restart Studio import";
      studio.className = "primary";
      map.className = "subtle";
      studio.parentElement.prepend(studio);
    }
  }
  for (const button of $("prep-form").querySelectorAll(".option-help")) {
    button.onclick = () => {
      const hint = $(button.getAttribute("aria-controls"));
      hint.hidden = !hint.hidden;
      button.setAttribute("aria-expanded", String(!hint.hidden));
    };
  }
  $("browse").onclick = handle(async () => {
    const result = await api("pick", {});
    if (result.path && dialogType === "add") {
      $("source").value = result.path;
      $("source").oninput();
    }
  });
  $("prep-form").onsubmit = handle(async (e) => {
    e.preventDefault();
    const form = e.currentTarget;
    if (form.inert) return;
    const start = $("start").value.trim() ? timeInput($("start").value) : null,
      length = timeInput($("clip-length").value);
    if (
      (start !== null && (!Number.isFinite(start) || start < 0)) ||
      !Number.isFinite(length) ||
      length < 0.1 ||
      length > 150
    )
      throw Error(
        "Enter a valid start and a clip length between 0.1 seconds and 2:30.",
      );
    const install = e.submitter ? e.submitter.id === "prepare" : (previous ? !!previous.install : true);
    const payload = {
      source: source.value.trim(),
      useYoutubeCaptions: !captions.disabled && captions.checked,
      start,
      length,
      separate: $("separate").checked,
      identify: $("identify").checked,
      speakerCount: $("identify").checked && $("speaker-count").value ? Number($("speaker-count").value) : null,
      language: $("language").value,
      transcriptionMode: mode.value,
      install,
      reviewTrackNames: $("review-track-names").checked,
      reviewUncertainLines: $("review-uncertain-lines").checked,
      nameVoices: install && $("name-voices").checked,
      cast: install && $("name-voices").checked ? $("cast-hint").value.trim() : "",
    };
    const submit = async (options) => {
      const result = await api("prepare", options);
      if ((options.allowMediumDownload || options.reviewTrackNames || options.reviewUncertainLines) && form.isConnected && dialog.open) {
        jobsDialog();
        followReviewJob = result.job;
      } else if (form.isConnected && dialog.open) closeModal();
      status(install ? "Creating your playable map in the background." : "Preparing the next clip in the background.");
      await poll();
    };
    const nextStep = (options, currentForm = form) => {
      if (!$("mark-speakers").checked) return submit(options);
      const matches = markedRange && markedRange.source === options.source &&
        (markedRange.start ?? null) === (options.start ?? null) && markedRange.length === options.length;
      speakerMarkerStep(currentForm, options, matches ? markedRange.speakerHints || [] : [], {
        api, submit, remember: speakerHints => { markedRange = { ...options, speakerHints }; },
      });
    };
    const feedback = $("source-check"), confirm = $("prepare"), studioOnly = $("studio-only");
    form.inert = true;
    confirm.disabled = studioOnly.disabled = true;
    const sameRange = previous && previous.source === payload.source &&
      (previous.start ?? null) === start && (previous.length ?? 150) === length;
    feedback.hidden = false;
    let returnToMode = false;
    try {
      if (mode.value === "accurate" && !payload.useYoutubeCaptions) {
        feedback.textContent = "Checking for Whisper Medium on this PC…";
        const model = await api("transcription-model");
        if (!form.isConnected || !dialog.open) return;
        if (!model.cached) {
          feedback.hidden = true;
          const choice = await confirmMediumDownload();
          if (!form.isConnected || !dialog.open) return;
          if (choice === "download") payload.allowMediumDownload = true;
          else if (choice === "fast") {
            mode.value = "fast";
            mode.onchange();
            payload.transcriptionMode = mode.value;
            payload.reviewUncertainLines = reviewLines.checked;
          } else {
            returnToMode = true;
            return;
          }
        }
      }
      feedback.textContent = sameRange ? "Restarting import…" : "Reading video duration…";
      feedback.hidden = false;
      if (sameRange) {
        if (previous.sourceTitle) payload.sourceTitle = previous.sourceTitle;
        await nextStep(payload);
        return;
      }
      const details = await api("probe-source", { source: payload.source });
      if (!form.isConnected || !dialog.open) return;
      payload.sourceTitle = details.title;
      feedback.hidden = true;
      if (details.duration > 150) cropStep(form, details, payload, nextStep, $("mark-speakers").checked);
      else await nextStep(payload);
    } catch (err) {
      feedback.textContent = err.message;
      feedback.hidden = false;
    } finally {
      form.inert = false;
      confirm.disabled = studioOnly.disabled = false;
      if (returnToMode) mode.focus();
    }
  });
  if (previous && $("identify").checked) {
    $("speaker-count").focus();
    $("speaker-count").select();
  } else $("source").focus();
}
$("add").onclick = () => addDialog();
$("empty-add").onclick = () => addDialog();
const statusNames = {
  ready: "Ready",
  queued: "Waiting",
  working: "Preparing",
  cancelling: "Stopping",
  cancelled: "Cancelled",
  failed: "Failed",
  attention: "Needs review",
};
const importRequests = new Set();
function jobActions(job) {
  const id = esc(job.id), project = esc(job.project || "");
  const disabled = importRequests.has(job.id) ? " disabled" : "";
  const action = (attribute, label, subtle = false) =>
    '<button' + (subtle ? ' class="subtle"' : "") + " " + attribute + disabled + ">" + label + "</button>";
  const buttons = [];
  if (job.status === "attention" && job.captionProject)
    buttons.push(action('data-range-preview="' + id + '"', "Review captions"));
  else if (job.status === "attention" && (job.nameTracks || job.reviewLines))
    buttons.push(action((job.nameTracks ? "data-name-tracks" : "data-review-lines") + '="' + id + '"',
      job.nameTracks ? "Name tracks" : "Review lines"));
  else if (job.mapCast || job.retryInstall)
    buttons.push(action('data-install="' + project + '" data-install-job="' + id + '"', job.mapCast ? "Choose cast" : "Retry install"));
  if (job.canCancel) buttons.push(action('data-import-action="cancel" data-job="' + id + '"', "Cancel", !!buttons.length));
  if (job.canEdit) buttons.push(action('data-import-action="edit" data-job="' + id + '"',
    job.canCancel && ["queued", "working"].includes(job.status) ? "Cancel and edit" : "Edit settings", !!buttons.length));
  if (job.project && (job.mapCast || job.retryInstall || job.status === "cancelled"))
    buttons.push(action('data-open="' + project + '"', "Open draft", true));
  if (buttons.length) return '<div class="job-actions">' + buttons.join("") + '</div>';
  if (job.project && (job.status === "ready" || job.status === "attention"))
    return action('data-open="' + project + '"', "Open in Studio");
  if (job.exported) return '<button data-reveal="' + esc(job.exported) + '" title="' + esc(job.path || "Open export folder") + '">Show folder</button>';
  return "";
}
function jobsHTML() {
  return library.jobs.slice().reverse().map(job => {
    const state = job.installed ? "Map installed" : statusNames[job.status] || job.status;
    const label = job.sourceLabel || (job.exported && library.projects.find(pr => pr.id === job.exported)?.title) || job.title || state;
    const speakers = job.speakerCount === null ? "Speakers: Auto"
      : Number.isInteger(job.speakerCount) ? job.speakerCount + (job.speakerCount === 1 ? " speaker" : " speakers") : "";
    const detail = job.exported ? "Export complete" : job.status === "cancelled" ? "" : job.message;
    const message = [label !== state ? state : "", speakers, detail]
      .filter(Boolean).join(" · ");
    return '<div class="job-row"><div><strong title="' + esc(label) + '">' + esc(label) + '</strong>' +
      '<small>' + esc(message || "") + '</small>' +
      (job.warnings || []).map(msg => '<small>' + esc(msg) + '</small>').join("") + '</div>' +
      jobActions(job) + '</div>';
  }).join("") || '<p class="hint">Your queue is empty.</p>';
}
async function cancelImport(button) {
  const { job, importAction } = button.dataset, list = button.closest(".list");
  if (importRequests.has(job)) return;
  importRequests.add(job);
  const rowButtons = button.closest(".job-row").querySelectorAll("button");
  rowButtons.forEach(b => { b.disabled = true; });
  if (followReviewJob === job) followReviewJob = null;
  if (followCaptionJob === job) followCaptionJob = null;
  try {
    const { options, status: jobStatus } = await api("cancel-import", { job, edit: importAction === "edit" });
    if (importAction === "edit" && list.isConnected && dialog.open) addDialog(options);
    else if (importAction === "cancel") {
      const message = jobStatus === "cancelling" ? "Stopping this job…" : "Cancelled.";
      status(message);
      if (list.isConnected && dialog.open) {
        const feedback = $("activity-result");
        feedback.hidden = false;
        feedback.textContent = message;
      }
    }
  } finally {
    importRequests.delete(job);
    rowButtons.forEach(b => { b.disabled = false; });
    await poll();
  }
}
function bindOpen() {
  for (const button of content.querySelectorAll("[data-range-preview]"))
    button.onclick = handle(() => reviewRangeCaptions(button.dataset.rangePreview));
  content.querySelectorAll("[data-import-action]").forEach(button => {
    button.onclick = handle(() => cancelImport(button));
  });
  content
    .querySelectorAll("[data-name-tracks]")
    .forEach((el) => (el.onclick = handle(() => reviewTrackNames(el.dataset.nameTracks))));
  content.querySelectorAll("[data-review-lines]")
    .forEach(el => { el.onclick = handle(() => reviewUncertainLines(el.dataset.reviewLines)); });
  content
    .querySelectorAll("[data-install]")
    .forEach((el) => (el.onclick = handle(() => installDraft(el.dataset.install, false, el.dataset.installJob))));
  content
    .querySelectorAll("[data-open]")
    .forEach((el) => (el.onclick = handle(() => openProject(el.dataset.open))));
  content
    .querySelectorAll("[data-reveal]")
    .forEach(
      (el) =>
        (el.onclick = handle(() => api("reveal", { id: el.dataset.reveal }))),
    );
}
let lastJobsHTML = "";
let clearingCompleted = false;
function updateClearCompleted() {
  $("clear-completed").disabled = clearingCompleted || !library.jobs.some(job => job.status === "ready");
}
async function clearCompleted() {
  if (clearingCompleted) return;
  const button = $("clear-completed");
  const wasFocused = document.activeElement === button;
  clearingCompleted = true;
  updateClearCompleted();
  try {
    const { cleared } = await api("clear-completed", {});
    await poll();
    if (button.isConnected && dialog.open) {
      const result = $("activity-result");
      result.hidden = false;
      result.textContent = cleared === 1 ? "Cleared 1 completed item." : "Cleared " + cleared + " completed items.";
    }
  } finally {
    clearingCompleted = false;
    if (dialog.open && dialogType === "jobs") {
      updateClearCompleted();
      if (wasFocused && button.isConnected && !content.contains(document.activeElement))
        (button.disabled ? $("activity-library") : button).focus();
    }
  }
}
function jobsDialog() {
  lastJobsHTML = jobsHTML();
  modal(
    "jobs",
    "Activity",
    '<div class="activity-tools"><button type="button" id="activity-library">' + icon("library") +
      'Open library</button><button type="button" class="subtle" id="clear-completed" title="Clear successful imports and exports from Activity. Your dubs stay in the library.">Clear completed</button></div>' +
      '<p class="hint" id="activity-result" role="status" hidden></p><div class="list">' + lastJobsHTML + "</div>",
  );
  $("activity-library").onclick = handle(openLibrary);
  $("clear-completed").onclick = handle(clearCompleted);
  updateClearCompleted();
  bindOpen();
}
$("jobs").onclick = jobsDialog;
let nextPoll = 0, appliedPoll = 0;
async function poll() {
  const request = ++nextPoll;
  const inventory = await api("library");
  if (request < appliedPoll) return library;
  appliedPoll = request;
  library = inventory;
  if (p?.importReview?.step === "lines" && library.jobs.some(
    job => job.id === p.id && ["ready", "cancelled"].includes(job.status))) delete p.importReview;
  updateReviewBar();
  const live = library.jobs.filter(
      (j) => ["working", "queued", "cancelling"].includes(j.status),
    ),
    ready = library.jobs.filter(
      (j) => ["ready", "failed", "attention"].includes(j.status),
    );
  const reviews = ready.filter(j => j.status === "attention" && (j.nameTracks || j.reviewLines || j.captionProject || j.mapCast));
  const active = live.length + reviews.length;
  $("jobs-name").textContent = active ? "Activity · " + active : "Activity";
  $("jobs").title = [live.length && (live.length + " in progress"), reviews.length && (reviews.length + " to review")]
    .filter(Boolean).join(" · ") || "Activity";
  if (!firstPoll)
    for (const job of ready)
      if (!jobIds.has(job.id))
        status(job.status === "ready" ? job.message : statusNames[job.status] + " · " + job.message);
  jobIds = new Set(ready.map((j) => j.id));
  firstPoll = false;
  if (dialog.open && dialogType === "jobs") {
    if (followCaptionJob) {
      const task = library.jobs.find(item => item.id === followCaptionJob);
      if (task && !["queued","working"].includes(task.status)) {
        followCaptionJob = null;
        if (task.status === "attention") { await reviewRangeCaptions(task.id); return library; }
      }
    }
    updateClearCompleted();
    if (followTrimJob) {
      const trim = ready.find(j => j.id === followTrimJob);
      if (trim) {
        followTrimJob = null;
        if (trim.status === "ready" && trim.project) {
          await openProject(trim.project);
          return library;
        }
      }
    }
    const html = jobsHTML();
    if (html !== lastJobsHTML) {
      const list = content.querySelector(".list");
      const focused = list.contains(document.activeElement) ? document.activeElement.dataset : null;
      list.innerHTML = html;
      lastJobsHTML = html;
      bindOpen();
      if (focused) {
        const buttons = Array.from(list.querySelectorAll("button"));
        const next = buttons.find(b => Object.keys(focused).every(key => b.dataset[key] === focused[key]))
          || buttons.find(b => focused.job && b.dataset.job === focused.job);
        next?.focus({ preventScroll: true });
      }
    }
    if (followReviewJob && ready.some(j => j.id === followReviewJob)) {
      const review = reviews.find(j => j.id === followReviewJob);
      followReviewJob = null;
      if (review?.nameTracks) await reviewTrackNames(review.id);
      else if (review?.reviewLines) await reviewUncertainLines(review.id);
    }
  }
  if (dialog.open && dialogType === "library") refreshLibraryProjects();
  return library;
}
function previewPlaying(button, playing) {
  button.innerHTML = icon(playing ? "pause" : "play");
  button.setAttribute("aria-pressed", String(playing));
}
function stopTrackPreview() {
  if (!trackPreview) return;
  const { sample, button, timer } = trackPreview;
  trackPreview = null;
  clearTimeout(timer);
  sample.pause();
  previewPlaying(button, false);
}
async function playTrackPreview(project, track, button) {
  if (recordingBusy) throw Error("Finish recording before previewing a voice.");
  pauseMainForPreview();
  if (trackPreview?.button !== button) {
    stopTrackPreview();
    const sample = new Audio(media(project, "guide.wav") + "#t=" + track.start + "," + track.end);
    const preview = { sample, button, timer: 0 };
    trackPreview = preview;
    sample.onloadedmetadata = () => { sample.currentTime = track.start; };
    const finish = () => { if (trackPreview === preview) stopTrackPreview(); };
    // Media timeupdate events can be over 200 ms apart. Stop at the cue boundary.
    function limitPlayback() {
      clearTimeout(preview.timer);
      if (trackPreview !== preview || sample.paused) return;
      const remaining = track.end - sample.currentTime;
      if (remaining <= 0.002) finish();
      else preview.timer = setTimeout(limitPlayback, remaining * 1000);
    }
    sample.onplaying = sample.onseeked = limitPlayback;
    sample.onended = finish;
    sample.ontimeupdate = () => { if (sample.currentTime >= track.end) finish(); };
    sample.onpause = () => {
      if (trackPreview !== preview || !sample.paused) return;
      clearTimeout(preview.timer);
      if (sample.ended || sample.currentTime >= track.end - 0.002) finish();
      else previewPlaying(button, false);
    };
  }
  const preview = trackPreview;
  if (!preview.sample.paused) {
    preview.sample.pause();
    clearTimeout(preview.timer);
    previewPlaying(button, false);
    return;
  }
  previewPlaying(button, true);
  try { await preview.sample.play(); }
  catch (err) {
    if (trackPreview !== preview || err.name === "AbortError") return;
    stopTrackPreview();
    throw err;
  }
}
function castSpelling(name) {
  return name.normalize("NFKC").trim().replace(/\s+/g, " ").toLowerCase();
}
function similarSpelling(a, b) {
  if (Math.min(a.length, b.length) < 3 || Math.abs(a.length - b.length) > 1) return false;
  if (a.length > b.length) return similarSpelling(b, a);
  let i = 0;
  while (i < a.length && a[i] === b[i]) i++;
  if (a.length !== b.length) return a.slice(i) === b.slice(i + 1);
  return a.slice(i + 1) === b.slice(i + 1) ||
    (a[i] === b[i + 1] && a[i + 1] === b[i] && a.slice(i + 2) === b.slice(i + 2));
}

async function reviewTrackNames(job, fromEditor = false) {
  if (recordingBusy || importRequests.has(job)) return;
  await flush();
  const review = await api("track-names", fromEditor ? { project: job } : { job });
  if (importRequests.has(job)) return;
  if (fromEditor ? p?.id !== job || dialog.open : !dialog.open || dialogType !== "jobs") return;
  const cast = new Map(review.cast.map((r) => [r.id, r]));
  const picks = new Map();
  const rows = review.tracks.map((track) =>
    '<div class="track-name-row"><label class="field"><strong>' + esc(track.name) +
    '</strong><select data-track-cast="' + esc(track.id) + '"></select></label>' +
    '<div class="track-sample"><button type="button" class="sample-play" aria-pressed="false" data-track-preview="' +
    esc(track.id) + '" aria-label="Preview ' + esc(track.name) + ' at ' + timeLabel(track.start, false) +
    '">' + icon("play") + '</button><div><time>' + timeLabel(track.start, false) +
    '</time><span>' + esc(track.text) + '</span></div></div></div>'
  ).join("");
  modal("track-names", "Assign voices to characters",
    '<form id="track-names-form"><p class="hint track-names-intro"><strong>' + esc(review.title) +
    '</strong>Preview a line, then choose who speaks. Several voices can share a character.</p><div class="track-name-rows">' + rows +
    '</div><div class="dialog-actions">' +
    (review.canEditImport && review.pendingReview ? '<button type="button" id="edit-track-import">Edit import settings</button>' : '') +
    '<button type="button" class="subtle" id="skip-track-names">' +
    (review.pendingReview ? 'Skip naming' : 'Cancel') + '</button>' +
    '<button class="primary" type="submit" id="confirm-track-names">' +
    (review.pendingReview ? 'Save and continue' : 'Save cast') + '</button></div></form>');
  const form = $("track-names-form");
  const tracks = new Map(review.tracks.map((t) => [t.id, t]));
  const selects = [...form.querySelectorAll("[data-track-cast]")];
  const saveButton = $("confirm-track-names");
  function refreshChoices() {
    for (const select of selects) {
      const pick = picks.get(select.dataset.trackCast);
      select.replaceChildren(new Option("Keep voice label", ""));
      for (const r of cast.values()) select.add(new Option(r.name, r.id));
      select.add(new Option("+ New character…", "+"));
      if (cast.get(pick)?.fresh) select.add(new Option("Rename this character…", "~"));
      select.value = pick || "";
    }
  }
  function editCharacter(select, editing) {
    const source = select.dataset.trackCast;
    const old = editing ? cast.get(picks.get(source)) : null;
    refreshChoices();
    const editor = document.createElement("div");
    editor.className = "cast-name-editor";
    editor.innerHTML = '<label class="field">' + (old ? 'Rename character' : 'New character') +
      '<input type="text" maxlength="80" autocomplete="off"></label><small aria-live="polite"></small>' +
      '<div class="buttons"><button type="button" data-use></button>' +
      '<button type="button" data-separate class="subtle"></button><button type="button" data-cancel class="subtle">Cancel</button></div>';
    select.closest(".field").after(editor);
    for (const field of selects) field.disabled = true;
    saveButton.disabled = true;
    const input = editor.querySelector("input"), note = editor.querySelector("small");
    const accept = editor.querySelector("[data-use]"), separate = editor.querySelector("[data-separate]");
    const cancel = editor.querySelector("[data-cancel]");
    input.value = old?.name || "";
    let match;
    function update() {
      const value = castSpelling(input.value);
      const others = [...cast.values()].filter((r) => r !== old);
      const exact = value && others.find((r) => castSpelling(r.name) === value);
      match = exact || (value && others.find((r) => similarSpelling(castSpelling(r.name), value)));
      note.textContent = match ? (exact ? "Already in the cast." : "Similar spelling in the cast.") : "";
      note.hidden = !match;
      accept.disabled = !value;
      accept.textContent = match ? "Use “" + match.name + "”" : old ? "Save name" : "Add character";
      separate.textContent = old ? "Keep separate" : "Create separately";
      separate.hidden = !match || Boolean(exact);
    }
    function finish(chosen) {
      if (chosen) {
        if (old && old.id !== chosen.id) {
          for (const [id, target] of picks) if (target === old.id) picks.set(id, chosen.id);
          cast.delete(old.id);
        }
        picks.set(source, chosen.id);
      }
      editor.remove();
      for (const field of selects) field.disabled = false;
      saveButton.disabled = false;
      refreshChoices();
      select.focus();
    }
    function useName() {
      const r = old || { id: uid(), fresh: true };
      r.name = input.value.trim().replace(/\s+/g, " ");
      cast.set(r.id, r);
      finish(r);
    }
    input.oninput = update;
    input.onkeydown = (e) => {
      if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); accept.click(); }
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); cancel.click(); }
    };
    accept.onclick = () => match ? finish(match) : useName();
    separate.onclick = useName;
    cancel.onclick = () => finish(null);
    update();
    input.focus();
    input.select();
  }
  refreshChoices();
  for (const select of selects) select.onchange = () => {
    if (select.value === "+" || select.value === "~") return editCharacter(select, select.value === "~");
    if (select.value) picks.set(select.dataset.trackCast, select.value);
    else picks.delete(select.dataset.trackCast);
    refreshChoices();
  };
  form.querySelectorAll("[data-track-preview]").forEach((button) => {
    button.onclick = handle(() => playTrackPreview(review.project, tracks.get(button.dataset.trackPreview), button));
  });
  const confirm = async (skip) => {
    if (form.inert) return;
    const assignments = {};
    if (!skip) {
      for (const [id, choice] of picks) {
        const r = cast.get(choice);
        assignments[id] = r.fresh ? { name: r.name } : { role: r.id };
      }
    }
    stopTrackPreview();
    form.inert = true;
    try {
      const result = await api("confirm-track-names", { ...(review.pendingReview ? {job} : {project: job}), revision: review.revision, assignments });
      if (p?.id === review.project) await openProject(review.project);
      await poll();
      if (dialogType === "track-names" || !dialog.open) {
        if (review.pendingReview) {
          jobsDialog();
          if (result.reviewLines) await reviewUncertainLines(job);
        }
        else closeModal();
      }
    } finally {
      form.inert = false;
    }
  };
  form.onsubmit = handle((e) => { e.preventDefault(); return confirm(false); });
  $("skip-track-names").onclick = handle(() => review.pendingReview ? confirm(true) : closeModal());
  const edit = $("edit-track-import");
  if (edit) edit.onclick = handle(async () => {
    if (form.inert) return;
    form.inert = true;
    stopTrackPreview();
    try {
      const { options } = await api("cancel-import", { job });
      if (form.isConnected && dialog.open) addDialog(options);
    } finally {
      form.inert = false;
      await poll();
    }
  });
  selects[0]?.focus();
}
function pendingLineImport() {
  if (!p || p.importReview?.step !== "lines") return null;
  const job = library.jobs.find(j => j.id === p.id);
  if (job && ["ready", "cancelled", "working", "queued", "cancelling"].includes(job.status)) return null;
  return p.importReview;
}
function updateReviewBar() {
  if (!drawReviewBar) return;
  drawReviewBar({lines: flaggedLines(p), current: selectedIds.size === 1 ? active() : null,
    pendingImport: pendingLineImport(), busy: recordingBusy, playing: !!audio.guideOnly,
    submitting: !!p && reviewSubmitting === p.id});
}
function inspectFlag(cue) {
  if (!cue || recordingBusy) return;
  setEditTool("select");
  pause();
  selectOnly(cue.id);
  view = "line";
  seek(cue.start);
  render();
  revealCue(cue);
}
function revealCue(cue) {
  timeline.revealSlot(cue.role, cue.timelineSlot);
  const scroller = $("timeline-scroll");
  const el = $("sequence").querySelector('[data-cue="' + CSS.escape(cue.id) + '"]');
  if (!el) return;
  const b = el.getBoundingClientRect(), viewport = scroller.getBoundingClientRect();
  const ruler = $("sequence").querySelector(".ruler");
  const left = ruler.querySelector(".track-head").getBoundingClientRect().right + 4;
  const top = ruler.getBoundingClientRect().bottom + 3;
  const right = viewport.left + scroller.clientWidth - 4;
  const bottom = viewport.top + scroller.clientHeight - 3;
  if (b.left < left || b.width >= right-left) scroller.scrollLeft += b.left - left;
  else if (b.right > right) scroller.scrollLeft += b.right - right;
  if (b.top < top) scroller.scrollTop += b.top - top;
  else if (b.bottom > bottom) scroller.scrollTop += b.bottom - bottom;
}
async function finishLineImport() {
  const project = p;
  if (!pendingLineImport() || reviewSubmitting === project.id || recordingBusy) return;
  reviewSubmitting = project.id;
  updateReviewBar();
  try {
    await flush();
    if (p !== project) return;
    await api("confirm-uncertain-lines", {job: project.id, revision: project.revision || 0, edits: {}});
    if (p === project) jobsDialog();
    await poll();
  } finally {
    reviewSubmitting = null;
    updateReviewBar();
  }
}
drawReviewBar = mountReviewBar($("timeline-scroll"), {
  navigate(step) {
    if (p) inspectFlag(nextFlag(flaggedLines(p), active(), audio.time, step));
  },
  preview: handle(async () => {
    if (audio.guideOnly) { pause(); return; }
    const c = active();
    if (!c || selectedIds.size !== 1 || recordingBusy) return;
    pause();
    seek(c.start);
    const playing = audio.play(c.end, true);
    updateReviewBar();
    try { if (await playing) $("play").innerHTML = icon("pause"); }
    catch (error) { if (audio.guideOnly) pause(); throw error; }
    finally { updateReviewBar(); }
  }),
  finish: handle(finishLineImport),
});
async function reviewUncertainLines(job, fromEditor = false) {
  if (recordingBusy || importRequests.has(job)) return;
  if (fromEditor) {
    if (p?.id !== job) return;
  } else {
    await flush();
    await api("uncertain-lines", {job});
    if (dialogType !== "jobs" || !dialog.open || importRequests.has(job)) return;
    await openProject(job, true);
  }
  if (p?.id !== job) return;
  const first = flaggedLines(p)[0];
  if (first) {
    inspectFlag(first);
    $("review-preview").focus({preventScroll: true});
  } else {
    updateReviewBar();
    $("review-finish")?.focus({preventScroll: true});
  }
}
let lastLibraryHTML = "";
function refreshLibraryProjects() {
  const html = library.projects.map(pr =>
    '<div class="saved-dub"><button class="library-row" data-open="' + esc(pr.id) + '"><span><strong>' +
    esc(pr.title) + '</strong><small>' + timeLabel(pr.duration) + ' · ' +
    pr.characters + (pr.characters === 1 ? ' character' : ' characters') + ' · ' +
    pr.lines + (pr.lines === 1 ? ' line' : ' lines') + '</small></span>' + icon("arrow") +
    '</button><button type="button" class="subtle icon" data-reveal="' + esc(pr.id) +
    '" title="Open files" aria-label="Open files for ' + esc(pr.title) + '">' + icon("folder") + '</button></div>'
  ).join("") || '<p class="hint">Add a clip to create your first dub.</p>';
  if (html === lastLibraryHTML) return;
  const list = $("library-projects");
  const focused = list.contains(document.activeElement) ? document.activeElement.dataset : null;
  list.innerHTML = lastLibraryHTML = html;
  bindOpen();
  if (focused) [...list.querySelectorAll("button")].find(b =>
    (focused.open && b.dataset.open === focused.open) || (focused.reveal && b.dataset.reveal === focused.reveal)
  )?.focus({preventScroll: true});
}
function libraryDialog() {
  lastLibraryHTML = "";
  modal(
    "library",
    "Dub library",
    '<div class="list" id="library-projects"></div>' +
      '<div class="buttons"><button id="lib-demo">Open demo</button><button id="lib-add">' +
      icon("plus") +
      "Add clip</button></div>" +
      '<div class="library-folder"><p class="hint dialog-content-wrap">' +
      esc(library.folder) +
      '</p><div class="buttons"><button id="folder" class="subtle">Change folder</button><button id="quit" class="subtle">Quit studio</button></div></div>',
  );
  refreshLibraryProjects();
  $("lib-add").onclick = () => addDialog();
  $("lib-demo").onclick = handle(openDemo);
  $("folder").onclick = handle(async () => {
    await flush();
    const f = await api("folder", {});
    if (!f.folder || f.folder === library.folder) return;
    await poll();
    if (!library.projects.some((pr) => pr.id === p?.id)) {
      pause();
      audio.video.removeAttribute("src");
      audio.video.load();
      audio.project = p = null;
      selectOnly(null);
      pending = persisted = 0;
      undo = [];
      redo = [];
      render();
    }
    libraryDialog();
  });
  $("quit").onclick = handle(async () => {
    await flush();
    pause();
    await api("quit", {});
    document.body.innerHTML =
      "<main><h1>Studio closed</h1><p>You can close this window.</p></main>";
    window.close();
  });
}
async function openLibrary() {
  await poll();
  libraryDialog();
}
$("library").onclick = handle(openLibrary);
async function submitInstall(id, revision, castMapping, job) {
  if (p?.id === id) await flush();
  await api("install", { id, revision, castMapping, job });
  await poll();
  jobsDialog();
}

async function installDraft(id, chooseCast = false, job) {
  if (p?.id === id) await flush();
  const fit = await api("game-cast", { id });
  if (!fit.sources.length) {
    modal("game-cast", "Add a line to this map",
      '<p class="hint">The clip needs at least one timed line with words before it can be played.</p><button id="edit-empty-map" class="primary">Open Studio draft</button>');
    $("edit-empty-map").onclick = handle(() => openProject(id));
    return;
  }
  if (fit.fits && !chooseCast) return submitInstall(id, fit.revision, undefined, job);
  const choices = new Map(fit.sources.map(source => [
    source.id, [...(fit.mapping[source.id] ?? [source.id])],
  ]));
  modal("game-cast", "Assign game characters",
    '<p class="hint">' + esc(fit.title) + ' · Choose up to eight characters. Assign a shared line to each character who speaks it. Players pick their parts in the lobby.</p>' +
    '<div id="map-rows" class="cast-map-rows"></div><div class="dialog-actions"><span id="map-count" aria-live="polite"></span><button id="map-install" class="primary">Install playable map</button></div>'
  );
  function count() {
    const total = new Set([...choices.values()].flat().filter(Boolean)).size;
    $("map-count").textContent = total + " of " + fit.limit + " characters";
    $("map-count").classList.toggle("over-limit", total > fit.limit);
    $("map-install").disabled = total === 0 || total > fit.limit;
  }
  function renderRows(focusSource, focusSlot) {
    const rows = $("map-rows");
    rows.replaceChildren();
    let focusField;
    for (const source of fit.sources) {
      const row = document.createElement("div");
      row.className = "cast-map-row";
      const title = document.createElement("strong");
      title.textContent = source.name;
      const detail = document.createElement("small");
      detail.textContent = source.lines + (source.lines === 1 ? " line" : " lines");
      const heading = document.createElement("div");
      heading.append(title, detail);
      const targets = document.createElement("div");
      targets.className = "cast-map-targets";
      const slots = choices.get(source.id);
      if (!slots.length) slots.push("");
      for (let index = 0; index < slots.length; index++) {
        const field = document.createElement("div");
        field.className = "row";
        const select = document.createElement("select");
        select.setAttribute("aria-label", "Game character for " + source.name);
        select.add(new Option(slots.length > 1 ? "Choose character" : "Skip this track", ""));
        for (const r of fit.targets)
          select.add(new Option(r.name, r.id));
        select.value = slots[index];
        if (source.id === focusSource && index === focusSlot) focusField = select;
        select.onchange = () => {
          slots[index] = select.value;
          also.disabled = slots.includes("") || slots.length >= fit.limit;
          count();
        };
        field.append(select);
        if (slots.length > 1) {
          const remove = document.createElement("button");
          remove.textContent = "Remove";
          remove.className = "subtle";
          remove.onclick = () => {
            slots.splice(index, 1);
            renderRows(source.id, Math.min(index, slots.length - 1));
          };
          field.append(remove);
        }
        targets.append(field);
      }
      const also = document.createElement("button");
      also.textContent = "Also assign to…";
      also.className = "subtle";
      also.disabled = slots.includes("") || slots.length >= fit.limit;
      also.onclick = () => {
        slots.push("");
        renderRows(source.id, slots.length - 1);
      };
      targets.append(also);
      row.append(heading, targets);
      rows.append(row);
    }
    count();
    focusField?.focus();
  }
  renderRows();
  $("map-install").onclick = handle(async () => {
    $("map-install").disabled = true;
    const mapping = Object.fromEntries([...choices].map(([id, slots]) =>
      [id, [...new Set(slots.filter(Boolean))]]));
    try { await submitInstall(id, fit.revision, mapping, job); }
    finally { if (dialogType === "game-cast") count(); }
  });
}

function exportDialog() {
  if (!p) return;
  modal(
    "export",
    "Export project",
    '<button id="game-install" class="library-row"><span><strong>Install playable map</strong><small>Add this clip, its audio and assigned characters to Dub Night Live.</small></span>' +
      icon("plus") + '</button><button id="game-cast" class="subtle">Choose game cast…</button>' +
      '<button id="render-mp4" class="library-row"><span><strong>Finished dub · MP4</strong><small>Picture with the stereo mix for any video player.</small></span>' +
      icon("export") +
      "</button>" +
      '<button id="game-pack" class="library-row"><span><strong>Dub Night editor files</strong><small>Video, timed subtitles and character cue sheet for import.</small></span>' +
      icon("export") +
      '</button><div><button id="reveal" class="subtle">' +
      icon("folder") +
      "Open project folder</button></div>",
  );
  $("game-install").onclick = handle(() => installDraft(p.id));
  $("game-cast").onclick = handle(() => installDraft(p.id, true));
  for (const [el, format] of [
    ["render-mp4", "mp4"],
    ["game-pack", "game"],
  ])
    $(el).onclick = handle(async () => {
      await flush();
      await api("export", { id: p.id, format });
      await poll();
      jobsDialog();
    });
  $("reveal").onclick = handle(() => api("reveal", { id: p.id }));
}
$("export").onclick = exportDialog;
async function boot() {
  render();
  await poll();
  const preferred = localStorage.getItem("dubstudio.last");
  if (library.projects.length)
    await openProject(
      library.projects.find((x) => x.id === preferred)?.id ||
        library.projects[0].id,
    );
  else await openDemo();
}
// Opening a saved project closes the current dialog. Finish restoring the
// timeline before the user can start entering a new link.
document.body.inert = true;
boot().catch(alertError).finally(() => { document.body.inert = false; });
setInterval(() => {
  if (
    !document.hidden ||
    library.jobs.some((j) => ["working", "queued", "cancelling"].includes(j.status))
  )
    poll().catch(() => {});
}, 1900);
// Closing the final editor lets the worker finish queued media before exiting.
const windowId = crypto.randomUUID();
window.addEventListener("pageshow", () => {
  fetch("api/window-open", {method:"POST", body:JSON.stringify({window:windowId})}).catch(() => {});
});
window.addEventListener("pagehide", () => {
  if (pending !== persisted) {
    const edits = lineRecovery.checkpoint(p);
    if (edits) navigator.sendBeacon("api/recover-line-edits", JSON.stringify(edits));
  }
  navigator.sendBeacon("api/window-close", JSON.stringify({window:windowId}));
});
