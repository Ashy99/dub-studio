import { StudioAudio } from "./audio.js";
import { cropTime, timeInput } from "./crop.js";
import { clamp, round } from "./timeline.js";

export function showProjectTrim(project, range, playhead, { modal, media, submit }) {
  modal("trim-project", "Trim project", `
    <form id="trim-form">
      <video id="trim-video" muted playsinline preload="metadata" aria-label="Trim preview"></video>
      <div class="marker-transport">
        <button type="button" id="trim-play" aria-pressed="false">Play range</button>
        <span class="crop-ruler"><input id="trim-seek" type="range" min="0" step="0.001" aria-label="Preview playhead"></span>
        <output id="trim-position" for="trim-seek"></output>
      </div>
      <div class="marker-times">
        <div class="field"><label for="trim-in">In</label><div class="marker-time-field">
          <input id="trim-in" type="text" autocomplete="off">
          <button id="trim-set-in" type="button" aria-label="Set In to playhead">Set here</button></div></div>
        <div class="field"><label for="trim-out">Out</label><div class="marker-time-field">
          <input id="trim-out" type="text" autocomplete="off">
          <button id="trim-set-out" type="button" aria-label="Set Out to playhead">Set here</button></div></div>
      </div>
      <p class="hint" id="trim-summary" role="status"></p>
      <p class="help-error" id="trim-error" role="alert" hidden></p>
      <div class="dialog-actions"><button type="submit" id="save-trim" class="primary">Save trimmed copy</button></div>
    </form>`);
  const form = document.getElementById("trim-form"), dialog = form.closest("dialog");
  const get = id => form.querySelector("#" + id);
  const video = get("trim-video"), scrub = get("trim-seek"), play = get("trim-play");
  const from = get("trim-in"), to = get("trim-out"), save = get("save-trim"), error = get("trim-error");
  const duration = round(project.duration), audio = new StudioAudio(video);
  from.value = cropTime(range?.start ?? 0);
  to.value = cropTime(range?.end ?? duration);
  scrub.max = String(duration);
  let cursor = clamp(range?.start ?? playhead, 0, duration), playing = false, frame = 0, closed = false;
  function position(time) {
    cursor = clamp(round(time), 0, duration);
    scrub.value = String(cursor);
    scrub.setAttribute("aria-valuetext", cropTime(cursor));
    get("trim-position").textContent = cropTime(cursor);
  }
  function stop() {
    playing = false;
    cancelAnimationFrame(frame);
    audio.pause();
    play.textContent = "Play range";
    play.setAttribute("aria-pressed", "false");
  }
  function draw() {
    if (!playing) return;
    const end = timeInput(to.value);
    if (audio.time >= end || video.ended) {
      stop();
      video.currentTime = end;
      position(end);
    } else {
      position(audio.time);
      frame = requestAnimationFrame(draw);
    }
  }
  function showError(err) {
    error.textContent = err.message;
    error.hidden = false;
  }
  function update() {
    const start = timeInput(from.value), end = timeInput(to.value);
    const valid = start >= 0 && end <= duration && round(end - start) >= .1;
    const full = round(start) === 0 && round(end) === duration;
    play.disabled = !valid;
    save.disabled = !valid || full;
    scrub.parentElement.style.setProperty("--crop-from", (valid ? start * 100 / duration : 0) + "%");
    scrub.parentElement.style.setProperty("--crop-to", (valid ? end * 100 / duration : 0) + "%");
    get("trim-summary").textContent = !valid ? "Choose at least 0.1 seconds within this project." :
      full ? "Move In or Out to select the part to keep." : cropTime(end - start) + " will be saved to your library.";
    error.hidden = true;
  }
  function close() {
    if (closed) return;
    closed = true;
    stop();
    video.removeAttribute("src");
    video.load();
    audio.context?.close().catch(() => {});
    dialog.removeEventListener("close", close);
  }
  dialog.addEventListener("close", close);
  video.onloadedmetadata = () => { if (!closed) video.currentTime = cursor; };
  audio.setProject(project, file => media(project.id, file));
  audio.onError = err => { if (!closed) { stop(); showError(err); } };
  audio.onLimit = draw;
  play.onclick = async () => {
    if (playing) return stop();
    const start = timeInput(from.value), end = timeInput(to.value);
    if (cursor < start || cursor >= end) position(start);
    video.currentTime = cursor;
    playing = true;
    play.textContent = "Pause";
    play.setAttribute("aria-pressed", "true");
    try {
      if (await audio.play(end) && playing) draw();
    } catch (err) { if (!closed && playing) { stop(); showError(err); } }
  };
  scrub.oninput = () => { stop(); position(Number(scrub.value)); video.currentTime = cursor; };
  from.oninput = to.oninput = () => { stop(); update(); };
  for (const [id, field] of [["in", from], ["out", to]]) {
    get("trim-set-" + id).onclick = () => {
      stop(); field.value = cropTime(cursor); update();
    };
  }
  form.onsubmit = async event => {
    event.preventDefault();
    if (form.inert || save.disabled) return;
    stop();
    form.inert = true;
    try {
      await submit(timeInput(from.value), timeInput(to.value));
      close();
    } catch (err) { showError(err); }
    finally { form.inert = false; }
  };
  position(cursor);
  update();
  from.focus();
}
