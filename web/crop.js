import { esc } from "./timeline.js";

export function timeInput(value) {
  const s = value.trim();
  if (!s || !/^\d+(?:[:]\d{1,2}){0,2}(?:\.\d+)?$/.test(s)) return NaN;
  const parts = s.split(":").map(Number);
  if (parts.slice(1).some(part => part >= 60)) return NaN;
  return parts.reduce((out, part) => out * 60 + part, 0);
}

export function cropTime(value) {
  const ms = Math.round(value * 1000);
  const whole = Math.floor(ms / 1000);
  const fraction = ms % 1000 ? "." + String(ms % 1000).padStart(3, "0").replace(/0+$/, "") : "";
  return Math.floor(whole / 60) + ":" + String(whole % 60).padStart(2, "0") + fraction;
}

export function cropStep(addForm, source, payload, submit, markSpeakers = false) {
  const duration = Math.floor(source.duration * 1000) / 1000;
  const length = Math.min(payload.length, 150, duration);
  const requested = payload.start ?? source.start;
  const initial = requested >= 0 && requested <= duration - 0.1 ? requested : Math.max(0, duration - length);
  const title = document.getElementById("dialog-title");
  const previousTitle = title.textContent;
  addForm.hidden = true;
  const form = document.createElement("form");
  form.className = "crop-form";
  form.innerHTML =
    '<p class="crop-source"><strong>' + esc(source.title) + '</strong><span>' + cropTime(duration) + ' total</span></p>' +
    '<p class="hint">Choose up to 2:30 to dub. Drag to move the selection or enter its start and end.</p>' +
    '<div class="crop-ruler"><input id="crop-position" type="range" min="0" step="0.1" aria-label="Move selected section">' +
    '<div aria-hidden="true"><span>0:00</span><span>' + cropTime(duration) + '</span></div></div>' +
    '<div class="field-pair"><label class="field">Start time<input id="crop-in" required autocomplete="off"></label>' +
    '<label class="field">End time<input id="crop-out" required autocomplete="off"></label></div>' +
    '<div class="crop-readout"><span id="crop-summary" aria-live="polite"></span>' +
    (source.youtubeId ? '<a id="crop-preview" target="_blank" rel="noopener noreferrer">Preview on YouTube ↗</a>' : "") +
    '</div><p class="hint" id="crop-error" role="alert" hidden></p>' +
    '<div class="dialog-actions"><button type="button" class="subtle" id="crop-back">Back</button>' +
    '<button type="submit" class="primary" id="crop-continue">' +
    (markSpeakers ? "Use selection and mark speakers" : payload.install ? "Use selection and create map" : "Prepare selected clip") + '</button></div>';
  addForm.after(form);
  title.textContent = "Crop the clip";
  const get = (id) => form.querySelector("#" + id);
  const from = get("crop-in"), to = get("crop-out"), position = get("crop-position");
  from.value = cropTime(initial);
  to.value = cropTime(Math.min(duration, initial + length));
  let selection;
  const render = () => {
    const a = timeInput(from.value), b = timeInput(to.value);
    const size = Math.round((b - a) * 1000) / 1000;
    const valid = Number.isFinite(size) && a >= 0 && b <= duration && size >= 0.1 && size <= 150;
    const summary = get("crop-summary");
    summary.textContent = valid ? cropTime(size) + " selected" : "Choose 0.1 seconds to 2:30 within the video.";
    summary.classList.toggle("invalid", !valid);
    get("crop-continue").disabled = !valid;
    position.disabled = !valid;
    if (!valid) return;
    selection = size;
    position.max = String(duration);
    position.value = String(a);
    position.setAttribute("aria-valuetext", cropTime(a) + " to " + cropTime(b));
    position.parentElement.style.setProperty("--crop-from", (a / duration * 100) + "%");
    position.parentElement.style.setProperty("--crop-to", (b / duration * 100) + "%");
    if (source.youtubeId) get("crop-preview").href = "https://www.youtube.com/watch?v=" + encodeURIComponent(source.youtubeId) + "&t=" + Math.floor(a) + "s";
  };
  from.oninput = to.oninput = render;
  position.oninput = () => {
    const a = Math.min(Number(position.value), duration - selection);
    from.value = cropTime(a);
    to.value = cropTime(Math.min(duration, a + selection));
    render();
  };
  get("crop-back").onclick = () => {
    form.remove();
    addForm.hidden = false;
    title.textContent = previousTitle;
    addForm.querySelector("#source").focus();
  };
  form.onsubmit = async (event) => {
    event.preventDefault();
    const button = get("crop-continue"), error = get("crop-error");
    if (form.inert || button.disabled) return;
    form.inert = button.disabled = true;
    error.hidden = true;
    try {
      await submit({ ...payload, start: timeInput(from.value), length: selection }, form);
    } catch (err) {
      error.textContent = err.message;
      error.hidden = false;
    } finally {
      form.inert = button.disabled = false;
    }
  };
  render();
  from.focus();
}
