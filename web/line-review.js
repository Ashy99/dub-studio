import { icon } from "./icons.js";

export function flaggedLines(project) {
  return (project?.cues || []).filter(c => c.review)
    .sort((a, b) => a.start - b.start || a.end - b.end);
}

export function nextFlag(lines, current, time, step) {
  if (!lines.length) return null;
  const index = lines.findIndex(c => c.id === current?.id);
  if (index >= 0) return lines[(index + step + lines.length) % lines.length];
  const at = current?.start ?? time;
  return step > 0 ? lines.find(c => c.start >= at) || lines[0]
    : lines.findLast(c => c.start <= at) || lines.at(-1);
}

export function mountReviewBar(scroller, {navigate, preview, finish}) {
  const bar = document.createElement("div");
  bar.id = "timeline-review-bar";
  bar.setAttribute("role", "group");
  bar.setAttribute("aria-label", "Review flagged lines");
  bar.hidden = true;
  bar.innerHTML =
    '<div class="timeline-review-nav"><span id="timeline-review-count" role="status"></span>' +
    '<button type="button" class="icon" id="review-previous" aria-label="Previous flagged line" title="Previous flagged line">' + icon("arrow") + '</button>' +
    '<button type="button" class="icon" id="review-next" aria-label="Next flagged line" title="Next flagged line">' + icon("arrow") + '</button>' +
    '<button type="button" id="review-preview" title="Watch this line with its original voice" aria-pressed="false"></button></div>' +
    '<div class="timeline-review-actions"><small id="review-remaining"></small><button type="button" class="primary" id="review-finish"></button></div>';
  scroller.before(bar);
  const field = id => bar.querySelector("#" + id);
  field("review-previous").onclick = () => navigate(-1);
  field("review-next").onclick = () => navigate(1);
  field("review-preview").onclick = preview;
  field("review-finish").onclick = finish;
  return ({lines, current, pendingImport, busy, playing, submitting}) => {
    bar.hidden = !pendingImport && !lines.length;
    if (bar.hidden) return;
    const index = lines.findIndex(c => c.id === current?.id);
    field("timeline-review-count").textContent = index < 0
      ? lines.length + (lines.length === 1 ? " flagged line" : " flagged lines")
      : "Flagged line " + (index + 1) + " of " + lines.length;
    const noNavigation = !lines.length || (index >= 0 && lines.length === 1);
    field("review-previous").disabled = field("review-next").disabled = noNavigation || busy;
    const play = field("review-preview");
    play.disabled = !current || busy;
    play.textContent = playing ? "Stop preview" : "Preview line";
    play.setAttribute("aria-pressed", String(playing));
    const actions = bar.querySelector(".timeline-review-actions");
    actions.hidden = !pendingImport;
    if (pendingImport) {
      field("review-remaining").textContent = lines.length ? "Remaining flags stay in Studio." : "";
      field("review-finish").textContent = pendingImport.install ? "Finish & install" : "Finish import";
      field("review-finish").disabled = busy || submitting;
    }
  };
}

// Keep only review fields touched in this window. A close beacon and a
// refresh replay carry the same idempotent, field-conditional edits.
export class LineEditRecovery {
  originals = new Map();
  write = null;
  key(id) { return "dubstudio.line-edits." + id; }
  remember(cue, field) {
    if (!this.originals.has(cue.id)) this.originals.set(cue.id, {});
    const original = this.originals.get(cue.id);
    if (!Object.hasOwn(original, field)) original[field] = cue[field];
  }
  edits(project) {
    const edits = [];
    if (!this.originals.size) return edits;
    for (const cue of project.cues) {
      const fields = this.originals.get(cue.id);
      if (!fields) continue;
      for (const [field, before] of Object.entries(fields)) {
        const sent = this.write?.values.get(cue.id + "/" + field);
        const after = cue[field];
        if (after === before && (sent === undefined || sent === after)) continue;
        const change = [cue.id, field, before, after];
        if (sent !== undefined) change.push(sent);
        edits.push(change);
      }
    }
    return edits;
  }
  beginWrite(project) {
    const edits = this.edits(project);
    this.write = edits.length ? {
      id: crypto.randomUUID(),
      values: new Map(edits.map(([id, field, , value]) => [id + "/" + field, value])),
    } : null;
    return this.write?.id;
  }
  acknowledge() {
    if (!this.write) return;
    for (const [id, fields] of this.originals)
      for (const field of Object.keys(fields)) {
        const key = id + "/" + field;
        if (this.write.values.has(key)) fields[field] = this.write.values.get(key);
      }
    this.write = null;
  }
  checkpoint(project) {
    if (!project || !this.originals.size) return null;
    const edits = this.edits(project);
    const payload = {project:project.id, edits, writeId:this.write?.id};
    try { sessionStorage.setItem(this.key(project.id), JSON.stringify(payload)); } catch {}
    return edits.length ? payload : null;
  }
  stored(id) {
    try {
      const entry = JSON.parse(sessionStorage.getItem(this.key(id)) || "null");
      return entry?.project === id && Array.isArray(entry.edits) && entry.edits.length ? entry : null;
    } catch { return null; }
  }
  clear(project) {
    this.originals.clear();
    this.write = null;
    if (project) { try { sessionStorage.removeItem(this.key(project.id)); } catch {} }
  }
}
