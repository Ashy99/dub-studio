import { icon } from "./icons.js";
import { OverlapLayout } from "./overlap.js";
import { bindTrackHeights, heightHandle, sizeTrack } from "./track-heights.js";
export const colors = [
  "#c2acff",
  "#86d2c7",
  "#eab58d",
  "#9eb9f0",
  "#e39cc2",
  "#d4ce8d",
  "#93bd99",
  "#d99d9b",
];
export const esc = (value) =>
  String(value ?? "").replace(
    /[&<>"']/g,
    (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[
        c
      ],
  );
export const timeLabel = (sec, precise = true) => {
  const t = Math.round(Math.max(0, sec || 0) * 100);
  return (
    String(Math.floor(t / 6000)).padStart(2, "0") +
    ":" +
    String(Math.floor((t % 6000) / 100)).padStart(2, "0") +
    (precise ? "." + String(t % 100).padStart(2, "0") : "")
  );
};
export const clamp = (v, min, max) => Math.max(min, Math.min(max, v));
export const round = (n) => Math.round(n * 1000) / 1000;
const trackTitle = name => name + " · Click the name to rename or the swatch to select";

function startPan(scroller) {
  const page = document.scrollingElement;
  const left = scroller.scrollLeft, top = scroller.scrollTop;
  const pageTop = page.scrollTop;
  return (dx, dy) => {
    scroller.scrollTo(left - dx, top - dy);
    // When the whole track list fits, the page can still extend below the window.
    page.scrollTop = pageTop + top - dy - scroller.scrollTop;
  };
}

export function wave(data, color) {
  if (!data?.length) return "";
  const values =
    data.length > 1600
      ? Array.from(
          { length: 1600 },
          (_, i) => data[Math.floor((i * data.length) / 1600)],
        )
      : data;
  const max = Math.max(0.0001, ...values.map(Math.abs));
  const amp = (v) => Math.min(0.99, Math.abs(v) / max) * 0.48;
  const top = values
      .map((v, i) => i + "," + (0.5 - amp(v)).toFixed(3))
      .join(" "),
    bottom = values
      .map((_, i) => {
        const n = values.length - 1 - i;
        return n + "," + (0.5 + amp(values[n])).toFixed(3);
      })
      .join(" ");
  return (
    '<svg class="wave" aria-hidden="true" preserveAspectRatio="none" viewBox="0 0 ' +
    Math.max(1, values.length - 1) +
    ' 1"><polygon fill="' +
    color +
    '" points="' +
    top +
    " " +
    bottom +
    '"/></svg>'
  );
}
class CueMarquee {
  constructor(root, start, additive) {
    this.root = root;
    this.scroller = root.parentElement;
    this.start = start;
    this.hits = new Set();
    this.box = document.createElement("div");
    this.box.className = "cue-marquee";
    this.box.setAttribute("aria-hidden", "true");
    root.append(this.box);
    this.scroller.classList.add("selecting-cues");
    this.scroller.classList.toggle("marquee-additive", additive);
    this.measure();
  }
  measure() {
    const frame = this.scroller.getBoundingClientRect();
    const ruler = this.root.querySelector(".ruler");
    this.origin = this.root.getBoundingClientRect();
    this.bounds = {
      left: Math.max(0, ruler.querySelector(".track-head").getBoundingClientRect().right),
      top: Math.max(0, ruler.getBoundingClientRect().bottom),
      right: Math.min(document.documentElement.clientWidth, frame.left + this.scroller.clientLeft + this.scroller.clientWidth),
      bottom: Math.min(document.documentElement.clientHeight, frame.top + this.scroller.clientTop + this.scroller.clientHeight),
    };
    this.candidates = [];
    for (const rail of this.root.querySelectorAll(".rail[data-role]")) {
      const lane = rail.getBoundingClientRect();
      const top = Math.max(lane.top, this.bounds.top), bottom = Math.min(lane.bottom, this.bounds.bottom);
      if (top >= bottom) continue;
      for (const el of rail.querySelectorAll("[data-cue]")) {
        const rect = el.getBoundingClientRect();
        const visible = {
          left: Math.max(rect.left, this.bounds.left), right: Math.min(rect.right, this.bounds.right),
          top: Math.max(rect.top, top), bottom: Math.min(rect.bottom, bottom),
        };
        if (visible.left < visible.right && visible.top < visible.bottom) this.candidates.push({el, ...visible});
      }
    }
  }
  update(point) {
    const bounds = this.bounds, origin = this.origin;
    // Keep the press anchored in timeline coordinates when either axis scrolls.
    const x1 = clamp(this.start.x + origin.left, bounds.left, bounds.right);
    const y1 = clamp(this.start.y + origin.top, bounds.top, bounds.bottom);
    const x2 = clamp(point.clientX, bounds.left, bounds.right);
    const y2 = clamp(point.clientY, bounds.top, bounds.bottom);
    const left = Math.min(x1, x2), right = Math.max(x1, x2);
    const top = Math.min(y1, y2), bottom = Math.max(y1, y2);
    Object.assign(this.box.style, {
      left: (left - origin.left) + "px", top: (top - origin.top) + "px",
      width: Math.max(1, right - left) + "px", height: Math.max(1, bottom - top) + "px",
    });
    const hits = new Set();
    for (const c of this.candidates) {
      if (left <= c.right && right >= c.left && top <= c.bottom && bottom >= c.top) {
        hits.add(c.el);
        if (!this.hits.has(c.el)) c.el.classList.add("marquee-hit");
      }
    }
    for (const el of this.hits) if (!hits.has(el)) el.classList.remove("marquee-hit");
    this.hits = hits;
  }
  remove() {
    for (const el of this.hits) el.classList.remove("marquee-hit");
    this.box.remove();
    this.scroller.classList.remove("selecting-cues", "marquee-additive");
  }
}
export class Timeline {
  constructor(root, host) {
    this.root = root;
    this.host = host;
    this.zoom = 1;
    this.overlaps = new OverlapLayout();
    this.rails = new Map();
    this.displayRows = new Map();
    bindTrackHeights(this);
    this.bind();
  }
  dropSlot(cue, role, start, end) {
    return this.overlaps.dropSlot(cue, role, start, end);
  }
  dropSlots(cues, role, delta, copy = false) {
    return this.overlaps.dropSlots(cues, role, delta, copy);
  }
  revealSlot(role, slot) {
    const rail = this.rails.get(role);
    const cue = rail?.querySelector('[data-slot="' + Number(slot) + '"]');
    if (!cue) return;
    const scroller = this.root.parentElement, rect = cue.getBoundingClientRect();
    const top = this.root.querySelector(".ruler").getBoundingClientRect().bottom + 3;
    const bottom = scroller.getBoundingClientRect().top + scroller.clientHeight - 3;
    if (rect.top < top || rect.height > bottom - top) scroller.scrollTop += rect.top - top;
    else if (rect.bottom > bottom) scroller.scrollTop += rect.bottom - bottom;
  }
  updateTrackName(id, previousName, name) {
    const rail = this.rails.get(id);
    if (!rail || previousName === name) return;
    const head = rail.previousElementSibling, button = head.querySelector("[data-track-select]");
    head.setAttribute("aria-label", name + " track controls");
    button.querySelector(".name").textContent = name;
    button.title = trackTitle(name);
    button.setAttribute("aria-label", "Select " + name + " track");
    rail.setAttribute("aria-label", name);
    for (const control of head.querySelectorAll("[data-mix]"))
      control.title = (control.dataset.mix === "mute" ? "Mute " : "Solo ") + name;
    head.querySelector("[data-resize-track]").setAttribute("aria-label", "Resize " + name + " track");
    // Leave every cue element in place so a pointerdown arriving on blur keeps its target.
    const prefix = previousName + " · ";
    for (const cue of rail.querySelectorAll("[data-cue]"))
      if (cue.title.startsWith(prefix)) cue.title = name + cue.title.slice(previousName.length);
  }
  railPercent(e, rail) {
    const b = rail.getBoundingClientRect();
    return clamp((e.clientX - b.left) / b.width, 0, 1);
  }
  sizeRails() {
    const scroller = this.root.parentElement, viewport = scroller.clientWidth;
    const track = parseFloat(getComputedStyle(this.root).getPropertyValue("--track")) || 157;
    const visibleWidth = Math.max(1, viewport - track);
    const width = visibleWidth * this.zoom;
    // Keep the time scale on the media rail. Empty workspace on either side
    // lets the hand tool move even when the whole clip fits the window.
    const room = Math.min(320, Math.round(visibleWidth / 3));
    const left = scroller.scrollLeft;
    this.root.style.setProperty("--pan-room", room + "px");
    this.root.style.width = width + track + 2 * room + "px";
    if (this.panRoom != null && this.panRoom !== room) scroller.scrollLeft = left + room - this.panRoom;
    this.panRoom = room;
    return [0.25, 0.5, 1, 2, 5, 10, 15, 30, 60].find(
      step => this.host.project.duration / step <= width / 90,
    ) || 60;
  }
  resize() {
    if (!this.host.project) return;
    const gap = this.sizeRails();
    if (gap !== this.tickGap && !this.root.parentElement.classList.contains("panning") &&
        !this.root.classList.contains("resizing-track") &&
        !this.root.querySelector("#timeline-track-name")) this.render();
    else this.updatePin();
  }
  bindZoom(slider, fit) {
    const scroller = this.root.parentElement;
    let wheelZoom = 1, lastWheel = -Infinity, anchorX, frame = 0, wheelProject;
    const apply = (value, x) => {
      if (!this.host.project || this.host.recording || this.cancelGesture) return;
      slider.value = String(value);
      const next = slider.valueAsNumber;
      if (next === this.zoom) return;
      const rail = this.root.querySelector(".ruler .rail");
      const before = rail.getBoundingClientRect();
      // The left column stays pinned above the moving rails.
      const anchor = x == null ? null : clamp(
        Math.max(x, rail.previousElementSibling.getBoundingClientRect().right), before.left, before.right,
      );
      const fraction = anchor == null ? 0 : clamp((anchor - before.left) / before.width, 0, 1);
      this.zoom = next;
      if (this.sizeRails() !== this.tickGap) this.render();
      else this.updatePin();
      if (anchor != null) {
        const after = this.root.querySelector(".ruler .rail").getBoundingClientRect();
        scroller.scrollLeft += after.left + fraction * after.width - anchor;
      }
    };
    const fromControl = value => {
      cancelAnimationFrame(frame);
      frame = 0;
      lastWheel = -Infinity;
      apply(value);
    };
    slider.oninput = () => fromControl(slider.valueAsNumber);
    slider.addEventListener("keydown", event => {
      const steps = {ArrowLeft: -.25, ArrowDown: -.25, ArrowRight: .25, ArrowUp: .25};
      if (!Object.hasOwn(steps, event.key)) return;
      event.preventDefault();
      fromControl(slider.valueAsNumber + steps[event.key]);
    });
    fit.onclick = () => {
      fromControl(slider.min);
      if (this.host.project) scroller.scrollLeft = this.panRoom;
    };
    scroller.addEventListener("wheel", event => {
      if (!event.ctrlKey || !this.host.project) return;
      event.preventDefault();
      if (!event.deltaY || this.host.recording || this.cancelGesture) return;
      if (wheelProject !== this.host.project || event.timeStamp - lastWheel > 300) wheelZoom = this.zoom;
      wheelProject = this.host.project;
      lastWheel = event.timeStamp;
      const unit = event.deltaMode === WheelEvent.DOM_DELTA_LINE ? 16 :
        event.deltaMode === WheelEvent.DOM_DELTA_PAGE ? scroller.clientHeight : 1;
      wheelZoom = clamp(wheelZoom * Math.exp(-event.deltaY * unit / 360), +slider.min, +slider.max);
      anchorX = event.clientX;
      if (!frame) frame = requestAnimationFrame(() => {
        frame = 0;
        if (this.host.project === wheelProject) apply(wheelZoom, anchorX);
      });
    }, {passive: false});
  }
  render() {
    this.cancelGesture?.();
    const active = document.activeElement;
    const editingTrack = this.root.contains(active) && active.matches(".track-head input")
      ? active.parentElement.querySelector("[data-track-select]")?.dataset.trackSelect : null;
    // Relaying blur before DOM replacement lets the editor save even when wheel zoom redraws the ruler.
    if (editingTrack) active.blur();
    const p = this.host.project;
    this.displayRows.clear();
    if (!p) {
      this.rails.clear();
      this.root.innerHTML =
        '<div class="track-head" style="padding:20px">No clip open</div>';
      return;
    }
    const gap = this.tickGap = this.sizeRails();
    let labels = "",
      grid = "";
    for (let s = 0; s < p.duration - 0.001; s += gap) {
      const l = 'style="left:' + (100 * s) / p.duration + '%"';
      grid += '<i class="tick" ' + l + "></i>";
      labels +=
        '<span class="tick" ' + l + ">" + timeLabel(s, gap < 1) + "</span>";
    }
    const focusedTrack = this.overlaps.projectId === p.id
      ? editingTrack || (this.root.contains(active) && active.dataset.trackSelect) : null;
    const focusedHandle = this.overlaps.projectId === p.id && this.root.contains(active) && active.dataset.resizeTrack;
    this.overlaps.update(p);
    const lane = (name, body, head, kind = "") =>
      '<div class="lane ' +
      kind +
      '"><div class="track-head">' +
      head +
      '</div><div class="rail ' +
      (kind === "media" ? "stem" : "") +
      '" aria-label="' +
      esc(name) +
      '">' +
      body +
      "</div></div>";
    let html = lane("Time ruler", labels, "Timecode", "ruler");
    const stem = (name, peaks, key, color) =>
      lane(
        name,
        grid + wave(peaks, color),
        '<div class="track-controls">' + icon("audio") +
          '<span class="name">' +
          name +
          '</span><button class="mini ' +
          (p[key] === 0 ? "on" : "") +
          '" data-stem="' +
          key +
          '" title="Mute ' +
          name +
          '" aria-pressed="' +
          (p[key] === 0) +
          '">M</button></div>' + heightHandle("stem:" + key, esc(name)),
        "media",
      );
    if (p.separated)
      html += stem("Backing", p.peaks?.backing, "backing", "#6893bd");
    html += stem(
      p.separated ? "Guide vocals" : "Source mix",
      p.peaks?.guide,
      "guide",
      "#78b2ac",
    );
    p.roles.forEach((r, ri) => {
      const color = colors[ri % colors.length], cues = p.cues.filter(c => c.role === r.id);
      // Keep stable saved slot numbers while omitting rows emptied by past edits.
      const slots = [...new Set(cues.map(c => c.timelineSlot))].sort((a, b) => a - b);
      const rows = new Map(slots.map((slot, i) => [slot, i]));
      this.displayRows.set(r.id, rows);
      const blocks = cues.map((c) => {
        const take = c.takes.find((t) => t.file === c.active),
          a = (100 * c.start) / p.duration,
          b = (100 * (c.end - c.start)) / p.duration;
        const selected = this.host.selectedIds?.has(c.id) ?? (this.host.selected === c.id);
        return (
          '<button class="cue ' +
          (selected ? "selected " : "") + (c.review ? "needs-review" : "") +
          '" ' + (c.review ? 'aria-label="' + esc((c.text || "Untitled line") + " · Needs review") + '" ' : "") +
          'aria-pressed="' + selected + '" data-slot="' + c.timelineSlot + '" data-cue="' +
          esc(c.id) +
          '" style="--role:' +
          color +
          ";left:" +
          a +
          "%;width:" +
          b +
          "%;--slot:" + rows.get(c.timelineSlot) +
          '" title="' +
          esc(
            r.name +
              " · " +
              timeLabel(c.start) +
              " – " +
              timeLabel(c.end) +
              " · " +
              c.text + (c.review ? " · Needs review" : ""),
          ) +
          '"><span class="handle left" data-edge="left"></span><span class="cue-text">' +
          esc(c.text || "Untitled line") +
          "</span>" +
          wave(take?.peaks, color) +
          '<span class="handle right" data-edge="right"></span></button>'
        );
      });
      const attribute = (k, label) =>
        '<button class="mini ' +
        (r[k] ? "on" : "") +
        '" aria-pressed="' +
        !!r[k] +
        '" data-mix="' +
        k +
        '" data-id="' +
        esc(r.id) +
        '" title="' +
        label +
        " " +
        esc(r.name) +
        '">' +
        label[0] +
        "</button>";
      const trackSelected = this.host.selectedTrackIds.has(r.id);
      html +=
        '<div class="lane character-lane' + (trackSelected ? " track-selected" : "") + '" data-rows="' + Math.max(1, rows.size) + '" style="--role:' +
        color +
        '"><div class="track-head" role="group" aria-label="' + esc(r.name) + ' track controls"><div class="track-controls"><button type="button" class="track-select" data-track-select="' +
        esc(r.id) + '" aria-pressed="' + trackSelected + '" aria-label="Select ' + esc(r.name) +
        ' track" title="' + esc(trackTitle(r.name)) + '"><i class="swatch"></i><span class="name">' +
        esc(r.name) + "</span></button>" +
        attribute("mute", "Mute") +
        attribute("solo", "Solo") + "</div>" +
        heightHandle(esc("role:" + r.id), esc(r.name)) +
        '</div><div class="rail" data-role="' +
        esc(r.id) +
        '" aria-label="' + esc(r.name) + '">' +
        grid +
        blocks.join("") +
        "</div></div>";
    });
    this.root.innerHTML =
      html +
      '<button class="track-add" data-add-role>' +
      icon("plus") +
      'Character track</button><div class="pin"></div>';
    this.rails.clear();
    for (const rail of this.root.querySelectorAll(".rail[data-role]")) this.rails.set(rail.dataset.role, rail);
    for (const handle of this.root.querySelectorAll("[data-resize-track]"))
      sizeTrack(handle.closest(".lane"), p.trackHeights?.[handle.dataset.resizeTrack]);
    this.updatePin();
    if (focusedTrack)
      this.root.querySelector(`[data-track-select="${CSS.escape(focusedTrack)}"]`)?.focus({preventScroll: true});
    else if (focusedHandle)
      this.root.querySelector(`[data-resize-track="${CSS.escape(focusedHandle)}"]`)?.focus({preventScroll: true});
  }
  updatePin() {
    const rail = this.root.querySelector(".rail"),
      pin = this.root.querySelector(".pin"),
      p = this.host.project;
    if (rail && pin && p)
      pin.style.left =
        rail.offsetLeft +
        (rail.offsetWidth * this.host.audio.time) / p.duration +
        "px";
  }
  showRange(range) {
    this.root.classList.toggle("has-range", !!range);
    if (!range || !this.host.project) return;
    const duration = this.host.project.duration;
    this.root.style.setProperty("--mark-in", 100 * range.start / duration + "%");
    this.root.style.setProperty("--mark-width", 100 * (range.end - range.start) / duration + "%");
  }
  markRange(down, rail, project) {
    const root = this.root, pointer = down.pointerId;
    const time = event => round(this.railPercent(event, rail) * project.duration);
    const anchor = time(down);
    const interval = event => ({start: Math.min(anchor, time(event)), end: Math.max(anchor, time(event))});
    const events = new AbortController(), listen = {signal: events.signal};
    const endGesture = () => {
      events.abort();
      this.cancelGesture = null;
      if (root.hasPointerCapture(pointer)) root.releasePointerCapture(pointer);
      this.showRange(this.host.range);
    };
    this.cancelGesture = endGesture;
    root.parentElement.focus({preventScroll:true});
    root.setPointerCapture(pointer);
    root.addEventListener("pointermove", e => {
      if (e.pointerId === pointer) this.showRange(interval(e));
    }, listen);
    root.addEventListener("pointerup", e => {
      if (e.pointerId !== pointer) return;
      const range = interval(e);
      endGesture();
      if (range.end - range.start >= .1) this.host.setRange(range);
      else this.host.seek(anchor);
    }, listen);
    root.addEventListener("lostpointercapture", endGesture, listen);
    root.addEventListener("pointercancel", endGesture, listen);
    window.addEventListener("blur", endGesture, listen);
    window.addEventListener("keydown", e => {
      if (e.key === "Escape") { e.preventDefault(); endGesture(); }
    }, {...listen, capture:true});
  }
  bind() {
    const scroller = this.root.parentElement;
    let suppressClick = false, handleRightPress = false;
    // On Windows, the native event can arrive after pointerup, targeted at
    // the menu we just placed under the pointer (outside the scroller).
    document.addEventListener("contextmenu", e => {
      if (handleRightPress && e.button === 2) {
        e.preventDefault();
        e.stopImmediatePropagation();
      }
    }, true);
    const resetRightPress = () => { handleRightPress = false; };
    document.addEventListener("pointerdown", resetRightPress, true);
    document.addEventListener("keydown", resetRightPress, true);
    window.addEventListener("blur", resetRightPress);
    this.root.addEventListener("pointermove", e => {
      if (this.host.tool !== "razor") return;
      const rail = e.target.closest(".rail");
      if (rail) rail.style.setProperty("--blade", 100 * this.railPercent(e, rail) + "%");
    });
    this.root.addEventListener("click", e => {
      if (!suppressClick || !e.detail) return;
      e.preventDefault();
      e.stopImmediatePropagation();
    }, true);
    this.root.onclick = (e) => {
      if (this.host.recording) return;
      const mix = e.target.closest("[data-mix]"),
        stem = e.target.closest("[data-stem]"),
        track = e.target.closest("[data-track-select]") ||
          (e.target.matches(".character-lane .track-head, .character-lane .track-controls") && e.target.querySelector("[data-track-select]"));
      if (mix)
        this.host.change((p) => {
          const r = p.roles.find((r) => r.id === mix.dataset.id);
          r[mix.dataset.mix] = !r[mix.dataset.mix];
        });
      else if (stem)
        this.host.change((p) => {
          p[stem.dataset.stem] = p[stem.dataset.stem] > 0 ? 0 : 1;
        });
      else if (e.target.closest("[data-add-role]")) this.host.newRole();
      else if (track) {
        const nameClick = e.detail === 1 && e.button === 0 && e.target.closest(".track-select .name");
        if (nameClick && !e.ctrlKey && !e.metaKey && !e.shiftKey && !e.altKey)
          this.host.renameTrack(track.dataset.trackSelect);
        else this.host.selectTrack(track.dataset.trackSelect, e);
      }
      else if (e.detail === 0 && e.target.closest("[data-cue]"))
        this.host.gestureSelection(e.target.closest("[data-cue]").dataset.cue, e);
    };
    scroller.addEventListener("pointerdown", (e) => {
      const rail = e.target.closest(".rail"),
        p = this.host.project;
      if (!p || !e.isPrimary || this.host.recording || this.cancelGesture) return;
      suppressClick = false;
      if (e.target.closest(".track-head input")) return;
      if (e.target === scroller) {
        const bounds = scroller.getBoundingClientRect();
        if (e.clientX >= bounds.left + scroller.clientLeft + scroller.clientWidth ||
            e.clientY >= bounds.top + scroller.clientTop + scroller.clientHeight) return;
      }
      const pan = e.pointerType !== "touch" && (e.button === 1 || e.button === 2 || (e.button === 0 && e.shiftKey));
      if (pan) {
        e.preventDefault();
        handleRightPress = e.button === 2;
        suppressClick = true;
        this.surfaceGesture(e, rail, p, true);
        return;
      }
      if (e.button !== 0) return;
      const el = e.target.closest("[data-cue]");
      if (rail && this.host.tool === "range") {
        e.preventDefault();
        suppressClick = true;
        this.markRange(e, rail, p);
      } else if (el && rail && this.host.tool === "razor") {
        e.preventDefault();
        suppressClick = true;
        this.host.razor(el.dataset.cue, this.railPercent(e, rail) * p.duration);
        this.root.parentElement.focus({preventScroll:true});
      } else if (el && rail) this.startGesture(e, el, rail, p);
      else if (rail) {
        suppressClick = true;
        this.surfaceGesture(e, rail, p, false);
      }
    });
  }

  surfaceGesture(down, rail, project, pan) {
    const root = this.root, scroller = root.parentElement, pointer = down.pointerId;
    const panBy = pan && startPan(scroller);
    const origin = root.getBoundingClientRect();
    const start = {x: down.clientX - origin.left, y: down.clientY - origin.top};
    const events = new AbortController(), listen = {signal: events.signal};
    let dragging = false, box, point = down;
    if (pan) scroller.classList.add("panning");
    const move = event => {
      if (event.pointerId !== pointer) return;
      point = event;
      const dx = point.clientX - down.clientX, dy = point.clientY - down.clientY;
      if (!dragging && Math.hypot(dx, dy) < 4) return;
      dragging = true;
      if (panBy) {
        panBy(dx, dy);
      } else if (down.pointerType !== "touch") {
        if (!box) box = new CueMarquee(root, start, down.ctrlKey || down.metaKey);
        box.update(point);
      }
    };
    const finish = () => {
      events.abort();
      this.cancelGesture = null;
      box?.remove();
      scroller.classList.remove("panning");
      if (root.hasPointerCapture(pointer)) root.releasePointerCapture(pointer);
      // Changing the ruler density can rebuild its DOM. Finish the pan before doing that.
      if (pan) requestAnimationFrame(() => this.resize());
    };
    this.cancelGesture = finish;
    scroller.focus({preventScroll: true});
    root.setPointerCapture(pointer);
    root.addEventListener("pointermove", move, listen);
    root.addEventListener("pointerup", event => {
      if (event.pointerId !== pointer) return;
      box?.measure();
      move(event);
      const ids = box && [...box.hits].map(el => el.dataset.cue);
      const time = !pan && !dragging ? this.railPercent(down, rail) * project.duration : null;
      finish();
      if (this.host.project !== project || this.host.recording) return;
      if (pan && !dragging && down.button === 2) this.host.openContextMenu(down);
      else if (ids) this.host.boxSelect(ids, down);
      else if (time != null) {
        if (!down.ctrlKey && !down.metaKey) this.host.boxSelect([], {});
        this.host.seek(time);
        scroller.focus({preventScroll: true});
      }
    }, listen);
    const cancel = event => { if (event.pointerId === pointer) finish(); };
    root.addEventListener("pointercancel", cancel, listen);
    root.addEventListener("lostpointercapture", cancel, listen);
    window.addEventListener("scroll", () => {
      if (box) { box.measure(); box.update(point); }
    }, {...listen, capture: true});
    window.addEventListener("blur", finish, listen);
    window.addEventListener("keydown", event => {
      if (event.key !== "Escape") return;
      event.preventDefault();
      event.stopPropagation();
      finish();
    }, {...listen, capture: true});
  }

  startGesture(down, el, rail, project) {
    const cue = project.cues.find(c => c.id === el.dataset.cue);
    if (!cue) return;
    this.host.pause();
    el.focus({ preventScroll: true });
    if (!el.isConnected) return;

    const root = this.root, scroller = root.parentElement;
    const pointer = down.pointerId, copy = down.altKey && down.pointerType !== "touch";
    const edge = !copy && down.target.closest("[data-edge]")?.dataset.edge;
    const selected = this.host.selectedIds;
    const group = !edge && selected.has(cue.id)
      ? project.cues.filter(c => selected.has(c.id)) : [cue];
    const ids = group.map(c => c.id);
    const firstStart = Math.min(...group.map(c => c.start)), lastEnd = Math.max(...group.map(c => c.end));
    const box = el.getBoundingClientRect();
    const grabX = down.clientX - box.left, grabY = down.clientY - box.top;
    const timeAt = x => ((x - rail.getBoundingClientRect().left) / rail.clientWidth) * project.duration;
    const anchor = timeAt(down.clientX);
    const { start, end } = cue, duration = end - start;
    const minStart = cue.takes.length
      ? Math.max(0, start - Math.min(...cue.takes.map(t => t.offset || 0))) : 0;
    const events = new AbortController(), listen = { signal: events.signal };
    let point = down, dragging = false, frame = 0, target = null, slots;
    let delta = 0, nextStart = start, nextEnd = end, lift, label;
    const markers = [], sources = [];

    const startFeedback = () => {
      dragging = true;
      scroller.classList.add(edge ? "trimming-cue" : copy ? "copying-cue" : "moving-cue");
      for (const member of group) {
        const marker = document.createElement("div");
        marker.className = "cue-drop-marker";
        marker.dataset.forCue = member.id;
        marker.setAttribute("aria-hidden", "true");
        markers.push(marker);
        if (!edge && !copy) {
          const source = root.querySelector(`[data-cue="${CSS.escape(member.id)}"]`);
          source.classList.add("cue-drag-source");
          sources.push(source);
        }
      }
      label = document.createElement("div");
      label.className = "cue-drag-label";
      label.setAttribute("aria-hidden", "true");
      document.body.append(label);
      if (!edge) {
        lift = el.cloneNode(true);
        lift.className = "cue cue-lift";
        lift.removeAttribute("data-cue");
        lift.removeAttribute("title");
        lift.tabIndex = -1;
        lift.inert = true;
        lift.setAttribute("aria-hidden", "true");
        Object.assign(lift.style, { left: "0", top: "0", width: box.width + "px", height: box.height + "px" });
        document.body.append(lift);
      }
    };
    const preview = () => {
      const x = point.clientX, y = point.clientY;
      delta = timeAt(x) - anchor;
      if (point.shiftKey) delta = Math.round(delta * 10) / 10;
      if (!edge) delta = round(clamp(delta, -firstStart, project.duration - lastEnd));
      const hit = document.elementFromPoint(x, y)?.closest(".rail[data-role]");
      const unchanged = copy && hit && !delta && group.every(c => c.role === hit.dataset.role);
      const dest = edge ? rail : hit && !unchanged && root.contains(hit) ? hit : null;
      if (dest !== target) {
        target?.parentElement.classList.remove("cue-drop-target");
        for (const marker of markers) marker.remove();
        target = dest;
        if (target) {
          target.parentElement.classList.add("cue-drop-target");
          target.append(...markers);
        }
      }
      if (edge === "left") nextStart = round(clamp(start + delta, minStart, end - 0.03));
      else if (edge === "right") nextEnd = round(clamp(end + delta, start + 0.03, project.duration));
      else {
        nextStart = round(start + delta);
        nextEnd = round(end + delta);
        lift.style.transform = `translate3d(${x - grabX}px, ${y - grabY - 4}px, 0)`;
        lift.classList.toggle("outside-track", !target);
      }
      const pct = sec => (sec * 100 / project.duration) + "%";
      if (edge) Object.assign(el.style, { left: pct(nextStart), width: pct(nextEnd - nextStart) });
      let caption = unchanged ? "Drag to a new time or voice" : "Release to cancel";
      if (target) {
        const roleId = target.dataset.role;
        slots = edge ? new Map([[cue.id, this.dropSlot(cue, roleId, nextStart, nextEnd)]])
                     : this.dropSlots(group, roleId, delta, copy);
        let rows = this.displayRows.get(roleId);
        let rowStep = parseFloat(target.parentElement.style.getPropertyValue("--row-step"));
        if (!rows.size) {
          const incoming = [...new Set(slots.values())].sort((a, b) => a - b);
          rows = new Map(incoming.map((slot, i) => [slot, i]));
          rowStep /= rows.size;
        }
        let addsRow = false;
        group.forEach((member, i) => {
          const slot = slots.get(member.id);
          let row = rows.get(slot);
          const newRow = rows.size > 0 && row === undefined;
          if (row === undefined) row = [...rows.keys()].filter(s => s < slot).length;
          const left = pct(edge ? nextStart : member.start + delta);
          const width = pct(edge ? nextEnd - nextStart : member.end - member.start);
          const top = newRow ? clamp(1 + row * rowStep, 0, target.clientHeight - 4) : 3 + row * rowStep;
          Object.assign(markers[i].style, { left, width, top: top + "px", height: (newRow ? 4 : Math.max(1, rowStep - 3)) + "px" });
          markers[i].classList.toggle("new-overlap-row", newRow);
          if (newRow) addsRow = true;
        });
        const rowHint = addsRow ? " · New overlap row" : "";
        const roleName = project.roles.find(r => r.id === roleId).name;
        const prefix = copy ? (group.length === 1 ? "Copy clip" : "Copy " + group.length + " clips") + " · "
          : group.length > 1 ? group.length + " clips · " : "";
        caption = prefix + roleName + rowHint + " · " + timeLabel(edge === "right" ? nextEnd : nextStart);
      }
      if (label.textContent !== caption) label.textContent = caption;
      const labelX = clamp(x + 12, 5, window.innerWidth - label.offsetWidth - 5);
      const labelY = clamp(y - grabY - label.offsetHeight - 10, 4, window.innerHeight - label.offsetHeight - 4);
      label.style.transform = `translate3d(${labelX}px, ${labelY}px, 0)`;
    };
    const autoScroll = () => {
      frame = 0;
      if (!target) return;
      const rect = scroller.getBoundingClientRect();
      const header = target.parentElement.querySelector(".track-head").getBoundingClientRect();
      const ruler = root.querySelector(".ruler").getBoundingClientRect();
      const speed = (v, low, high) => v < low || v > high ? 0 :
        v < low + 16 ? -Math.ceil((low + 16 - v) / 2) :
        v > high - 16 ? Math.ceil((v - high + 16) / 2) : 0;
      const dx = speed(point.clientX, Math.max(rect.left, header.right), rect.left + scroller.clientWidth);
      const dy = edge ? 0 : speed(point.clientY, Math.max(rect.top, ruler.bottom), rect.top + scroller.clientHeight);
      if (!dx && !dy) return;
      const oldX = scroller.scrollLeft, oldY = scroller.scrollTop;
      scroller.scrollBy(dx, dy);
      if (oldX !== scroller.scrollLeft || oldY !== scroller.scrollTop) {
        preview();
        frame = requestAnimationFrame(autoScroll);
      }
    };
    const move = ev => {
      if (ev.pointerId !== pointer) return;
      point = ev;
      if (!dragging) {
        if (Math.hypot(ev.clientX - down.clientX, ev.clientY - down.clientY) < 4) return;
        if (copy && !this.host.canCopy(group.length)) { cleanup(); return; }
        startFeedback();
      }
      preview();
      if (!frame) frame = requestAnimationFrame(autoScroll);
    };
    const cleanup = () => {
      this.cancelGesture = null;
      events.abort();
      cancelAnimationFrame(frame);
      for (const marker of markers) marker.remove();
      for (const source of sources) source.classList.remove("cue-drag-source");
      label?.remove();
      lift?.remove();
      target?.parentElement.classList.remove("cue-drop-target");
      scroller.classList.remove("moving-cue", "trimming-cue", "copying-cue");
      if (edge && dragging) {
        el.style.left = (100 * start / project.duration) + "%";
        el.style.width = (100 * duration / project.duration) + "%";
      }
      if (root.hasPointerCapture(pointer)) root.releasePointerCapture(pointer);
    };
    const up = ev => {
      if (ev.pointerId !== pointer) return;
      move(ev);
      if (!this.cancelGesture) return;
      const role = target?.dataset.role;
      cleanup();
      if (project !== this.host.project || this.host.recording) return;
      if (!dragging) { this.host.gestureSelection(cue.id, down); return; }
      if (!role) return;
      if (edge) {
        this.host.selected = cue.id;
        this.host.change(() => {
          if (edge === "left")
            for (const take of cue.takes) take.offset = round((take.offset || 0) + nextStart - start);
          cue.start = nextStart;
          cue.end = nextEnd;
          cue.timelineSlot = slots.get(cue.id);
        });
      } else if (!this.host.commitMove(ids, {role, delta, slots, primary:cue.id, copy})) return;
      this.revealSlot(role, slots.get(cue.id));
      root.querySelector(`[data-cue="${CSS.escape(this.host.selected)}"]`)?.focus({preventScroll: true});
    };
    this.cancelGesture = cleanup;
    root.setPointerCapture(pointer);
    root.addEventListener("pointermove", move, listen);
    root.addEventListener("pointerup", up, listen);
    const cancelPointer = ev => { if (ev.pointerId === pointer) cleanup(); };
    root.addEventListener("pointercancel", cancelPointer, listen);
    root.addEventListener("lostpointercapture", cancelPointer, listen);
    window.addEventListener("blur", cleanup, listen);
    window.addEventListener("scroll", () => { if (dragging) preview(); }, { ...listen, capture: true });
    window.addEventListener("keydown", ev => {
      if (ev.key !== "Escape") return;
      ev.preventDefault();
      ev.stopPropagation();
      cleanup();
    }, { ...listen, capture: true });
  }
}
