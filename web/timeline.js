import { icon } from "./icons.js";
import { OverlapLayout, SLOT_STEP, slotTop } from "./overlap.js";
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
export class Timeline {
  constructor(root, host) {
    this.root = root;
    this.host = host;
    this.zoom = 1;
    this.overlaps = new OverlapLayout();
    this.rails = new Map();
    this.bind();
  }
  dropSlot(cue, role, start, end) {
    return this.overlaps.dropSlot(cue, role, start, end);
  }
  dropSlots(cues, role, delta) {
    return this.overlaps.dropSlots(cues, role, delta);
  }
  revealSlot(role, slot) {
    const rail = this.rails.get(role);
    if (!rail) return;
    const top = slot * SLOT_STEP;
    if (top < rail.scrollTop) rail.scrollTop = top;
    else if (top + SLOT_STEP > rail.scrollTop + rail.clientHeight)
      rail.scrollTop = top - SLOT_STEP;
  }
  railPercent(e, rail) {
    const b = rail.getBoundingClientRect();
    return clamp((e.clientX - b.left) / b.width, 0, 1);
  }
  sizeRails() {
    const viewport = this.root.parentElement.clientWidth;
    const track = parseFloat(getComputedStyle(this.root).getPropertyValue("--track")) || 157;
    const width = Math.max(1, (viewport - track) * this.zoom);
    this.root.style.width = width + track + "px";
    return [0.25, 0.5, 1, 2, 5, 10, 15, 30, 60].find(
      step => this.host.project.duration / step <= width / 90,
    ) || 60;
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
      const anchor = x == null ? null : Math.max(x, rail.previousElementSibling.getBoundingClientRect().right);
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
    fit.onclick = () => fromControl(slider.min);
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
    const p = this.host.project;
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
    const scroll = new Map();
    if (this.overlaps.projectId === p.id)
      for (const [role, rail] of this.rails) scroll.set(role, rail.scrollTop);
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
        icon("audio") +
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
          '">M</button>',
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
      const color = colors[ri % colors.length],
        cues = p.cues.filter((c) => c.role === r.id),
        levels = this.overlaps.levels(r.id);
      const blocks = cues.map((c) => {
        const take = c.takes.find((t) => t.file === c.active),
          a = (100 * c.start) / p.duration,
          b = (100 * (c.end - c.start)) / p.duration;
        const selected = this.host.selectedIds?.has(c.id) ?? (this.host.selected === c.id);
        return (
          '<button class="cue ' +
          (selected ? "selected" : "") +
          '" aria-pressed="' + selected + '" data-slot="' + c.timelineSlot + '" data-cue="' +
          esc(c.id) +
          '" style="--role:' +
          color +
          ";left:" +
          a +
          "%;width:" +
          b +
          "%;top:" +
          slotTop(c.timelineSlot) +
          'px" title="' +
          esc(
            r.name +
              " · " +
              timeLabel(c.start) +
              " – " +
              timeLabel(c.end) +
              " · " +
              c.text,
          ) +
          '"><span class="handle left" data-edge="left"></span><span class="cue-text">' +
          (c.review ? "• " : "") +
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
      html +=
        '<div class="lane character-lane" style="--role:' +
        color +
        '"><div class="track-head"><i class="swatch"></i><span class="name" title="' +
        esc(r.name) +
        '">' +
        esc(r.name) +
        "</span>" +
        attribute("mute", "Mute") +
        attribute("solo", "Solo") +
        (levels > 2 ? '<div class="slot-nav"><button data-slot-step="-1" title="Show earlier overlap rows" aria-label="Show earlier overlap rows for ' +
          esc(r.name) + '">' + icon("arrow") + '</button><span></span><button data-slot-step="1" title="Show later overlap rows" aria-label="Show later overlap rows for ' +
          esc(r.name) + '">' + icon("arrow") + '</button></div>' : "") +
        '</div><div class="rail" data-role="' +
        esc(r.id) +
        '" aria-label="' + esc(r.name) + '"><div aria-hidden="true" class="slot-depth" style="height:' +
        (Math.max(2, levels) * SLOT_STEP + 4) + 'px"></div>' +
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
    for (const rail of this.root.querySelectorAll(".rail[data-role]")) {
      const role = rail.dataset.role;
      this.rails.set(role, rail);
      rail.scrollTop = scroll.get(role) || 0;
      const nav = rail.parentElement.querySelector(".slot-nav");
      if (!nav) continue;
      const [up, down] = nav.querySelectorAll("button");
      const count = nav.querySelector("span"), levels = this.overlaps.levels(role);
      const sync = () => {
        const first = Math.round(rail.scrollTop / SLOT_STEP) + 1;
        count.textContent = first + "–" + (first + 1) + "/" + levels;
        up.disabled = rail.scrollTop < 1;
        down.disabled = rail.scrollTop >= rail.scrollHeight - rail.clientHeight - 1;
      };
      nav.onclick = e => {
        const button = e.target.closest("[data-slot-step]");
        if (button) rail.scrollTop = (Math.round(rail.scrollTop / SLOT_STEP) + Number(button.dataset.slotStep)) * SLOT_STEP;
      };
      rail.onscroll = sync;
      sync();
    }
    this.updatePin();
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
  bind() {
    this.root.onclick = (e) => {
      if (this.host.recording) return;
      const mix = e.target.closest("[data-mix]"),
        stem = e.target.closest("[data-stem]");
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
      else if (e.detail === 0 && e.target.closest("[data-cue]"))
        this.host.gestureSelection(e.target.closest("[data-cue]").dataset.cue, e);
    };
    this.root.addEventListener("pointerdown", (e) => {
      const rail = e.target.closest(".rail"),
        p = this.host.project;
      if (!p || !e.isPrimary || e.button !== 0 || this.host.recording || this.cancelGesture) return;
      const el = e.target.closest("[data-cue]");
      if (el && rail) this.startGesture(e, el, rail, p);
      else if ((rail || e.target.closest(".track-head")) && !e.target.closest("button"))
        this.pan(e, rail, p);
    });
  }

  pan(down, rail, project) {
    const root = this.root, scroller = root.parentElement, pointer = down.pointerId;
    const left = scroller.scrollLeft, top = scroller.scrollTop;
    const events = new AbortController(), listen = {signal: events.signal};
    let dragging = false;
    const move = event => {
      if (event.pointerId !== pointer) return;
      const dx = event.clientX - down.clientX, dy = event.clientY - down.clientY;
      if (!dragging && Math.hypot(dx, dy) < 4) return;
      dragging = true;
      if (down.pointerType !== "touch") {
        scroller.classList.add("panning");
        scroller.scrollTo(left - dx, top - dy);
      }
    };
    const finish = () => {
      events.abort();
      this.cancelGesture = null;
      scroller.classList.remove("panning");
      if (root.hasPointerCapture(pointer)) root.releasePointerCapture(pointer);
    };
    this.cancelGesture = finish;
    scroller.focus({preventScroll: true});
    root.setPointerCapture(pointer);
    root.addEventListener("pointermove", move, listen);
    root.addEventListener("pointerup", event => {
      if (event.pointerId !== pointer) return;
      move(event);
      finish();
      if (!dragging && rail && this.host.project === project && !this.host.recording)
        this.host.seek(this.railPercent(down, rail) * project.duration);
    }, listen);
    const cancel = event => { if (event.pointerId === pointer) finish(); };
    root.addEventListener("pointercancel", cancel, listen);
    root.addEventListener("lostpointercapture", cancel, listen);
    window.addEventListener("blur", finish, listen);
    window.addEventListener("keydown", event => {
      if (event.key === "Escape") finish();
    }, listen);
  }

  startGesture(down, el, rail, project) {
    const cue = project.cues.find(c => c.id === el.dataset.cue);
    if (!cue) return;
    this.host.pause();
    el.focus({ preventScroll: true });
    if (!el.isConnected) return;

    const root = this.root, scroller = root.parentElement;
    const pointer = down.pointerId, edge = down.target.closest("[data-edge]")?.dataset.edge;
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
      scroller.classList.add(edge ? "trimming-cue" : "moving-cue");
      for (const member of group) {
        const marker = document.createElement("div");
        marker.className = "cue-drop-marker";
        marker.dataset.forCue = member.id;
        marker.setAttribute("aria-hidden", "true");
        markers.push(marker);
        if (!edge) {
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
      const hit = document.elementFromPoint(x, y)?.closest(".rail[data-role]");
      const dest = edge ? rail : hit && root.contains(hit) ? hit : null;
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
        delta = round(clamp(delta, -firstStart, project.duration - lastEnd));
        nextStart = round(start + delta);
        nextEnd = round(end + delta);
        lift.style.transform = `translate3d(${x - grabX}px, ${y - grabY - 4}px, 0)`;
        lift.classList.toggle("outside-track", !target);
      }
      const pct = sec => (sec * 100 / project.duration) + "%";
      if (edge) Object.assign(el.style, { left: pct(nextStart), width: pct(nextEnd - nextStart) });
      let caption = "Release to cancel";
      if (target) {
        const roleId = target.dataset.role;
        slots = edge ? new Map([[cue.id, this.dropSlot(cue, roleId, nextStart, nextEnd)]])
                     : this.dropSlots(group, roleId, delta);
        const first = target.scrollTop, bottom = first + target.clientHeight;
        let hiddenRow = false;
        group.forEach((member, i) => {
          const slot = slots.get(member.id), top = slotTop(slot);
          const outside = top < first || top + box.height > bottom + 1;
          const left = pct(edge ? nextStart : member.start + delta);
          const width = pct(edge ? nextEnd - nextStart : member.end - member.start);
          // A mark at the visible edge locates the interval of a folded-away row.
          const markerTop = outside ? clamp(top, first, bottom - 4) : top;
          Object.assign(markers[i].style, { left, width, top: markerTop + "px", height: (outside ? 4 : box.height) + "px" });
          markers[i].classList.toggle("offscreen-slot", outside);
          if (outside) hiddenRow = true;
        });
        let rowHint = "";
        if (hiddenRow) {
          const low = Math.min(...slots.values()) + 1, high = Math.max(...slots.values()) + 1;
          rowHint = low === high ? " · Row " + low : " · Rows " + low + "–" + high;
        }
        const roleName = project.roles.find(r => r.id === roleId).name;
        caption = (group.length > 1 ? group.length + " clips · " : "") + roleName + rowHint + " · " + timeLabel(edge === "right" ? nextEnd : nextStart);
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
      scroller.classList.remove("moving-cue", "trimming-cue");
      if (edge && dragging) {
        el.style.left = (100 * start / project.duration) + "%";
        el.style.width = (100 * duration / project.duration) + "%";
      }
      if (root.hasPointerCapture(pointer)) root.releasePointerCapture(pointer);
    };
    const up = ev => {
      if (ev.pointerId !== pointer) return;
      move(ev);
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
      } else this.host.commitMove(ids, { role, delta, slots, primary: cue.id });
      this.revealSlot(role, slots.get(cue.id));
      root.querySelector(`[data-cue="${CSS.escape(cue.id)}"]`)?.focus({preventScroll: true});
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
