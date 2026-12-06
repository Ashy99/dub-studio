export function trackLimits(rows) {
  const natural = rows ? Math.max(54, rows * 31 + 7) : 44;
  return { min: rows ? Math.max(38, rows * 22 + 7) : 32, natural, max: Math.max(480, natural + 160) };
}

export function heightHandle(escapedKey, escapedName) {
  return '<div class="track-resizer" role="separator" tabindex="0" data-resize-track="' + escapedKey +
    '" aria-orientation="horizontal" aria-label="Resize ' + escapedName +
    ' track" title="Drag to resize · Arrow keys to adjust · Double-click or Home to reset"></div>';
}

export function sizeTrack(lane, preferred) {
  const rows = Number(lane.dataset.rows) || 0;
  const { min, natural, max } = trackLimits(rows);
  const height = Math.max(min, Math.min(max, Number.isFinite(preferred) ? Math.round(preferred) : natural));
  lane.style.setProperty("--lane-height", height + "px");
  if (rows) lane.style.setProperty("--row-step", (height - 7) / rows + "px");
  const handle = lane.querySelector("[data-resize-track]");
  handle.setAttribute("aria-valuemin", min);
  handle.setAttribute("aria-valuemax", max);
  handle.setAttribute("aria-valuenow", height);
  handle.setAttribute("aria-valuetext", height + " pixels");
  return height;
}

export function bindTrackHeights(timeline) {
  const { root, host } = timeline;
  timeline.heightWrites = Promise.resolve();
  const save = (project, handle, height) => {
    const key = handle.dataset.resizeTrack;
    project.trackHeights ??= {};
    if (height == null) delete project.trackHeights[key];
    else project.trackHeights[key] = height;
    timeline.heightWrites = timeline.heightWrites.then(() => host.saveTrackHeight(project.id, key, height));
  };
  const reset = handle => {
    const project = host.project;
    if (!project || host.recording || timeline.cancelGesture) return;
    const key = handle.dataset.resizeTrack;
    sizeTrack(handle.closest(".lane"), null);
    if (Object.hasOwn(project.trackHeights || {}, key)) save(project, handle, null);
  };
  root.addEventListener("dblclick", e => {
    const handle = e.target.closest("[data-resize-track]");
    if (handle && e.button === 0) { e.preventDefault(); reset(handle); }
  });
  root.addEventListener("keydown", e => {
    const handle = e.target.closest("[data-resize-track]");
    if (!handle || !["ArrowUp", "ArrowDown", "Home"].includes(e.key)) return;
    e.preventDefault();
    e.stopPropagation();
    if (e.key === "Home") { reset(handle); return; }
    if (!host.project || host.recording || timeline.cancelGesture) return;
    const height = Number(handle.getAttribute("aria-valuenow"));
    const delta = (e.key === "ArrowDown" ? 1 : -1) * (e.shiftKey ? 24 : 8);
    const next = sizeTrack(handle.closest(".lane"), height + delta);
    if (height !== next) save(host.project, handle, next);
  });
  root.addEventListener("pointerdown", e => {
    const handle = e.target.closest("[data-resize-track]");
    if (!handle || e.button !== 0 || e.shiftKey || !e.isPrimary || timeline.cancelGesture || !host.project || host.recording) return;
    e.preventDefault();
    e.stopPropagation();
    handle.focus({preventScroll:true});
    const project = host.project, lane = handle.closest(".lane");
    const height = Number(handle.getAttribute("aria-valuenow"));
    const events = new AbortController(), opts = {signal:events.signal};
    const start = e.clientY, pointer = e.pointerId;
    let next = height;
    const end = commit => {
      events.abort();
      timeline.cancelGesture = null;
      root.classList.remove("resizing-track");
      handle.classList.remove("active");
      if (handle.hasPointerCapture(pointer)) handle.releasePointerCapture(pointer);
      if (commit && project === host.project) {
        if (next !== height) save(project, handle, next);
      } else sizeTrack(lane, height);
      requestAnimationFrame(() => timeline.resize());
    };
    const cancel = () => end(false);
    const update = event => {
      if (event.pointerId === pointer) next = sizeTrack(lane, height + event.clientY - start);
    };
    timeline.cancelGesture = cancel;
    root.classList.add("resizing-track");
    handle.classList.add("active");
    handle.setPointerCapture(pointer);
    handle.addEventListener("pointermove", update, opts);
    handle.addEventListener("pointerup", event => {
      if (event.pointerId === pointer) { update(event); end(true); }
    }, opts);
    handle.addEventListener("lostpointercapture", cancel, opts);
    handle.addEventListener("pointercancel", cancel, opts);
    window.addEventListener("blur", cancel, opts);
    window.addEventListener("keydown", event => {
      if (event.key !== "Escape") return;
      event.preventDefault();
      event.stopPropagation();
      cancel();
    }, {...opts, capture:true});
  });
}
