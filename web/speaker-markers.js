import { clamp, colors, esc, round } from "./timeline.js";
import { cropTime, timeInput } from "./crop.js";
import { icon } from "./icons.js";

const coordNames = ["Left", "Top", "Width", "Height"];
const nameKey = name => name.normalize("NFKC").trim().replace(/\s+/g, " ").toLowerCase();

export function speakerMarkerStep(sourceForm, options, previous, { api, submit, remember }) {
  const dialog = sourceForm.closest("dialog"), title = dialog.querySelector("#dialog-title");
  const oldTitle = title.textContent, panel = document.createElement("section");
  panel.id = "speaker-marker-review";
  panel.innerHTML = `
    <p id="marker-status" class="hint" role="status">Preparing the selected video on this PC…</p>
    <div id="marker-editor" hidden>
      <p class="hint marker-instructions">Box the character and mark 1–4 seconds when they speak alone. Choose a second line for the same character to help Studio recognize their voice later.</p>
      <div class="marker-stage">
        <video id="marker-video" playsinline preload="auto" aria-label="Selected clip"></video>
        <div id="marker-overlay" aria-label="Draw a speaker box on the video"></div>
      </div>
      <div class="marker-transport">
        <button type="button" id="marker-play">Play</button>
        <input type="range" id="marker-seek" min="0" step="0.01" value="0" aria-label="Preview playhead">
        <output id="marker-time">0:00</output>
      </div>
      <form id="marker-form">
        <div class="marker-fields">
          <label class="field">Character<select id="marker-character"></select></label>
          <label class="field" id="marker-name-field">New character name<input id="marker-new-name" maxlength="80" autocomplete="off"></label>
        </div>
        <div class="marker-times">${["start","end"].map(end =>
          `<label class="field">${end === "start" ? "Start" : "End"}<span class="marker-time-field"><input id="marker-${end}" autocomplete="off" aria-label="Example ${end} time"><button type="button" data-set-time="${end}" title="Use current playhead for ${end}" aria-label="Set ${end} to playhead">Set here</button></span></label>`
        ).join("")}</div>
        <details class="marker-coordinates"><summary>Box coordinates (%)</summary><div class="marker-coords">${coordNames.map((name, i) =>
          `<label class="field">${name}<input type="number" min="0" max="100" step="any" data-coord="${i}"></label>`).join("")}</div></details>
        <div class="marker-edit-actions"><button type="submit" id="marker-save">Save example</button><button type="button" id="marker-reset" class="subtle" hidden>Discard changes</button></div>
      </form>
    </div>
    <div id="marker-samples" hidden><h3>Saved voice examples</h3><div id="marker-list"></div></div>
    <p class="help-error" id="marker-error" role="alert" hidden></p>
    <div class="dialog-actions marker-actions">
      <button type="button" class="subtle" id="marker-back">Back</button>
      <button type="button" class="subtle" id="marker-skip">Continue without marks</button>
      <button type="button" class="primary" id="marker-continue" disabled>${options.install ? "Create playable map" : "Prepare for Studio"}</button>
    </div>`;
  sourceForm.hidden = true;
  sourceForm.after(panel);
  title.textContent = "Mark speakers on video";
  dialog.classList.add("marking-speakers");
  const get = id => panel.querySelector("#marker-" + id);
  const video = get("video"), overlay = get("overlay"), character = get("character");
  const from = get("start"), to = get("end"), nameInput = get("new-name");
  const coords = [...panel.querySelectorAll("[data-coord]")];
  const examples = previous.map(item => ({ ...item, box: [...item.box] }));
  const names = [...new Set(examples.map(item => item.name))];
  let editing = -1, box = null, dirty = false, timesSet = false, duration = 0;
  let preview = null, ready = false, closed = false, submitting = false, timer = 0;
  let audition = null, auditionTimer = 0;

  const showError = msg => { get("error").textContent = msg; get("error").hidden = !msg; };
  const castName = () => character.value || nameInput.value.trim().replace(/\s+/g, " ");
  const color = name => colors[(names.indexOf(name) < 0 ? names.length : names.indexOf(name)) % colors.length];
  const fillCast = (value = "") => {
    character.replaceChildren(...names.map(name => {
      const count = examples.filter(item => item.name === name).length;
      return new Option(name + " · " + count + (count === 1 ? " example" : " examples"), name);
    }), new Option("New character…", ""));
    character.value = value;
    get("name-field").hidden = !!character.value;
  };
  const validBox = b => b && b.every(Number.isFinite) && b[0] >= 0 && b[1] >= 0 &&
    b[2] > 0 && b[3] > 0 && b[0] + b[2] <= 1.00000001 && b[1] + b[3] <= 1.00000001;
  function refreshActions() {
    get("continue").disabled = !ready || !examples.length || dirty || submitting;
    get("reset").hidden = !dirty && editing < 0;
    get("save").textContent = editing < 0 ? "Save example" : "Save changes";
    get("skip").textContent = examples.length || dirty ? "Continue without any marks" : "Continue without marks";
    panel.querySelectorAll("[data-edit-example], [data-delete-example]").forEach(b => { b.disabled = dirty || !ready; });
  }
  function drawBox(b, name, draft) {
    const el = document.createElement("div"), tag = document.createElement("span");
    el.className = "speaker-mark" + (draft ? " pending" : "");
    const [x,y,w,h] = b;
    Object.assign(el.style, { left: x*100 + "%", top: y*100 + "%", width: w*100 + "%", height: h*100 + "%" });
    el.style.setProperty("--mark-color", color(name));
    tag.textContent = name || "Speaker";
    el.append(tag);
    return el;
  }
  function drawOverlay() {
    const time = video.currentTime;
    const marks = examples.flatMap((item, i) =>
      i !== editing && item.start <= time && time < item.end ? [drawBox(item.box, item.name, false)] : []);
    if (validBox(box)) marks.push(drawBox(box, castName(), true));
    overlay.replaceChildren(...marks);
  }
  function frameRect() {
    if (!video.videoWidth || !video.videoHeight) return;
    const scale = Math.min(video.clientWidth / video.videoWidth, video.clientHeight / video.videoHeight);
    const w = video.videoWidth * scale, h = video.videoHeight * scale;
    Object.assign(overlay.style, { left: (video.clientWidth-w)/2 + "px", top: (video.clientHeight-h)/2 + "px", width: w+"px", height: h+"px" });
  }
  function writeCoords() {
    coords.forEach((field, i) => { field.value = box ? +(box[i] * 100).toFixed(4) : ""; });
  }
  function listExamples() {
    get("samples").hidden = !examples.length;
    get("list").innerHTML = examples.map((item,i) =>
      `<div class="marker-item"><span class="marker-item-name" style="--mark-color:${color(item.name)}">${esc(item.name)}</span><button type="button" class="subtle marker-range" data-listen-example="${i}" aria-label="Listen to example ${i+1} for ${esc(item.name)}" aria-pressed="false"><span>${icon("play")}</span>${cropTime(item.start)} – ${cropTime(item.end)}</button><button type="button" data-edit-example="${i}" aria-label="Edit example ${i+1} for ${esc(item.name)}">Edit</button><button type="button" class="subtle" data-delete-example="${i}" aria-label="Delete example ${i+1} for ${esc(item.name)}">Delete</button></div>`
    ).join("");
    showAudition();
    refreshActions();
  }
  function showAudition() {
    for (const button of panel.querySelectorAll("[data-listen-example]")) {
      const playing = audition === examples[+button.dataset.listenExample] && !video.paused;
      const state = String(playing);
      if (button.getAttribute("aria-pressed") !== state) {
        button.setAttribute("aria-pressed", state);
        button.firstElementChild.innerHTML = icon(playing ? "pause" : "play");
      }
    }
  }
  function defaultTimes() {
    const start = Math.min(round(video.currentTime), Math.max(0, round(duration - 0.1)));
    from.value = cropTime(start);
    to.value = cropTime(Math.min(duration, round(start + 1)));
  }
  function reset(name = character.value) {
    editing = -1; dirty = false; box = null; timesSet = false;
    fillCast(name); nameInput.value = ""; defaultTimes(); writeCoords();
    showError(""); refreshActions(); drawOverlay();
  }
  function revise() {
    dirty = true; showError(""); refreshActions(); drawOverlay();
  }
  character.onchange = () => { get("name-field").hidden = !!character.value; revise(); };
  nameInput.oninput = revise;
  from.oninput = to.oninput = () => { timesSet = true; revise(); };
  for (const button of panel.querySelectorAll("[data-set-time]")) button.onclick = () => {
    video.pause();
    get(button.dataset.setTime).value = cropTime(Math.min(duration, video.currentTime));
    timesSet = true; revise();
  };
  for (const field of coords) field.oninput = () => {
    box = coords.map(c => c.value === "" ? NaN : Number(c.value) / 100);
    if (!timesSet && editing < 0) { defaultTimes(); timesSet = true; }
    revise();
  };
  let drag = null;
  const point = event => {
    const rect = overlay.getBoundingClientRect();
    return [clamp((event.clientX-rect.left)/rect.width, 0, 1), clamp((event.clientY-rect.top)/rect.height, 0, 1)];
  };
  overlay.onpointerdown = e => {
    if (e.button !== 0 || !e.isPrimary || !ready || drag) return;
    video.pause();
    drag = { id: e.pointerId, at: point(e), previous: box };
    overlay.setPointerCapture(e.pointerId);
  };
  function updateBox(e) {
    const [x,y] = point(e), [a,b] = drag.at;
    box = [Math.min(x,a),Math.min(y,b),Math.abs(x-a),Math.abs(y-b)].map(v => +v.toFixed(6));
    box[2] = Math.min(box[2], 1-box[0]); box[3] = Math.min(box[3], 1-box[1]);
    writeCoords(); drawOverlay();
  }
  overlay.onpointermove = e => { if (drag?.id === e.pointerId) updateBox(e); };
  overlay.onpointerup = e => {
    if (drag?.id !== e.pointerId) return;
    updateBox(e);
    if (!validBox(box) || box[2]*overlay.clientWidth < 3 || box[3]*overlay.clientHeight < 3) {
      box = drag.previous; writeCoords(); drawOverlay();
    } else {
      if (!timesSet && editing < 0) { defaultTimes(); timesSet = true; }
      revise();
    }
    drag = null;
  };
  overlay.onlostpointercapture = () => {
    if (drag) { box = drag.previous; drag = null; writeCoords(); drawOverlay(); }
  };
  get("reset").onclick = () => reset();
  get("form").onsubmit = event => {
    event.preventDefault();
    let name = castName();
    const start = round(timeInput(from.value)), end = round(timeInput(to.value));
    if (!name) { showError("Enter or select a character name."); nameInput.focus(); return; }
    if (!validBox(box)) { showError("Draw a box on the picture, or enter its coordinates."); return; }
    if (!(start >= 0 && end <= duration + .000001 && round(end-start) >= .1)) {
      showError("Choose at least 0.1 seconds inside this clip."); return;
    }
    if (editing < 0 && examples.length >= 64) { showError("This clip has 64 examples. Edit or remove an existing one."); return; }
    name = names.find(n => nameKey(n) === nameKey(name)) || name;
    if (examples.some((e, i) => i !== editing && e.name === name && e.start === start && e.end === end)) {
      showError("This character already has that example. Mark a different line to add another."); return;
    }
    if (!names.includes(name)) names.push(name);
    const item = { name, start, end, box: [...box] };
    if (editing < 0) examples.push(item); else examples[editing] = item;
    reset(name); listExamples(); remember(examples.map(e => ({ ...e, box: [...e.box] })));
  };
  get("list").onclick = e => {
    const button = e.target.closest("button");
    if (!button || !ready) return;
    if (button.hasAttribute("data-listen-example")) {
      const sample = examples[+button.dataset.listenExample];
      if (audition === sample && !video.paused) { video.pause(); return; }
      if (audition !== sample) video.currentTime = sample.start;
      audition = sample;
      video.play().catch(err => showError(err.message));
      showAudition();
      limitAudition();
      return;
    }
    if (dirty) return;
    if (audition) video.pause();
    audition = null;
    clearTimeout(auditionTimer);
    if (button.hasAttribute("data-delete-example")) {
      examples.splice(+button.dataset.deleteExample, 1);
      reset(); listExamples(); remember(examples.map(e => ({ ...e, box: [...e.box] }))); return;
    }
    editing = +button.dataset.editExample;
    const item = examples[editing];
    video.pause(); video.currentTime = item.start;
    fillCast(item.name); box = [...item.box]; timesSet = true;
    from.value = cropTime(item.start); to.value = cropTime(item.end); writeCoords(); drawOverlay(); refreshActions();
    get("form").scrollIntoView({ block: "nearest" });
  };

  const observer = new ResizeObserver(frameRect);
  observer.observe(video);
  function limitAudition() {
    clearTimeout(auditionTimer);
    if (!audition || video.paused) return;
    const remaining = audition.end - video.currentTime;
    if (remaining <= 0.005) {
      const end = audition.end;
      audition = null; video.pause(); video.currentTime = end;
    } else auditionTimer = setTimeout(limitAudition, remaining * 1000);
  }
  const updateTime = () => {
    get("seek").value = video.currentTime; get("time").textContent = cropTime(video.currentTime);
    drawOverlay();
  };
  get("play").onclick = () => video.paused ? video.play().catch(e => showError(e.message)) : video.pause();
  video.onplay = () => { get("play").textContent = "Pause"; showAudition(); };
  video.onpause = () => { clearTimeout(auditionTimer); get("play").textContent = "Play"; showAudition(); };
  video.ontimeupdate = updateTime;
  video.onplaying = limitAudition;
  video.onseeked = () => { updateTime(); limitAudition(); };
  get("seek").oninput = () => { audition = null; video.pause(); video.currentTime = +get("seek").value; updateTime(); };
  video.onloadedmetadata = () => {
    if (closed) return;
    duration = Math.min(duration, round(video.duration));
    get("seek").max = duration; get("seek").setAttribute("aria-label", "Preview playhead, "+cropTime(duration)+" total");
    ready = true; get("status").hidden = true; get("editor").hidden = false;
    defaultTimes(); frameRect(); listExamples(); drawOverlay();
  };
  video.onerror = () => {
    if (closed) return;
    ready = false; get("editor").hidden = true; refreshActions();
    get("status").textContent = "The selected video could not play in this preview."; get("status").hidden = false;
  };

  const discard = id => { if (id) api("discard-speaker-preview", { preview: id }).catch(() => {}); };
  function close() {
    if (closed) return;
    audition = null; clearTimeout(auditionTimer);
    closed = true; clearTimeout(timer); observer.disconnect(); removal.disconnect();
    dialog.removeEventListener("close", onDialogClose);
    video.onerror = null; video.pause(); video.removeAttribute("src"); video.load();
    dialog.classList.remove("marking-speakers");
    if (!submitting) discard(preview);
  }
  const onDialogClose = () => { if (!dialog.open) close(); };
  dialog.addEventListener("close", onDialogClose);
  const removal = new MutationObserver(() => { if (!panel.isConnected) close(); });
  removal.observe(panel.parentElement, {childList:true});
  get("back").onclick = () => {
    close(); panel.remove(); sourceForm.hidden = false; title.textContent = oldTitle;
    sourceForm.querySelector("#crop-continue, #prepare")?.focus();
  };
  async function finish(skip) {
    if (submitting || closed) return;
    const reuse = ready && preview;
    if (!skip && (!reuse || !examples.length || dirty)) return;
    submitting = true; panel.inert = true; video.pause(); showError("");
    // The server takes ownership when prepare succeeds. A skipped preview
    // that is still downloading has no assets to hand off.
    if (!reuse && preview) { discard(preview); preview = null; }
    try {
      await submit({ ...options, markSpeakers: true, speakerHints: skip ? [] : examples,
        ...(reuse ? {speakerPreview: preview} : {}) });
      if (!closed) close();
    } catch (e) {
      submitting = false;
      if (closed) discard(preview);
      else { panel.inert = false; showError(e.message); refreshActions(); }
    }
  }
  get("continue").onclick = () => finish(false);
  get("skip").onclick = () => finish(true);
  fillCast(); listExamples(); get("back").focus();
  async function poll() {
    try {
      const state = await api("speaker-preview?id="+encodeURIComponent(preview));
      if (closed || submitting) return;
      if (state.status === "failed") throw Error(state.message || "The video preview could not be prepared.");
      if (state.status === "ready") {
        duration = round(state.duration || options.length);
        get("status").textContent = "Opening the video…";
        video.src = "speaker-preview/"+preview+"/video.mp4";
      } else {
        get("status").textContent = state.message || "Preparing the selected video on this PC…";
        timer = setTimeout(poll, 400);
      }
    } catch (e) { if (!closed) get("status").textContent = e.message; }
  }
  api("speaker-preview", { source: options.source, start: options.start, length: options.length, language: options.language })
    .then(result => {
      if (!/^[0-9a-f]{32}$/.test(result.preview)) throw Error("Studio returned an invalid preview.");
      if (closed || submitting) { discard(result.preview); return; }
      preview = result.preview; poll();
    }).catch(e => { if (!closed) get("status").textContent = e.message; });
}
