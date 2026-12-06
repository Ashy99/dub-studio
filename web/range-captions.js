import {esc, timeLabel} from "./timeline.js";

function shared(a, b, start, end) {
  return Math.max(0, Math.min(b, end) - Math.max(a, start));
}

// Only replace an unrecorded line wholly inside the marks, on the same voice,
// when the selected transcription actually covers it.
export function replaceableLines(existing, proposals, start, end) {
  return existing.filter(c => c.start >= start && c.end <= end && !c.takes.length &&
    proposals.some(row => row.role === c.role && shared(row.heardStart, row.heardEnd, c.start, c.end) > 0));
}

export function showCaptionPreview(draft, project, {modal, closeModal, change, setSelection, uid, handle, flush, check, done}) {
  const roles = project.roles.length ? project.roles : [{id:uid(), name:"Voice 1", gain:1, mute:false, solo:false}];
  const proposals = draft.rows.map(row => {
    const roleMatch = roles.find(r => r.id === row.speakerRole);
    const prior = project.cues.filter(c => shared(row.heardStart, row.heardEnd, c.start, c.end) > 0);
    const lanes = new Set(prior.map(c => c.role));
    const role = roleMatch?.id ?? (lanes.size === 1 ? prior[0].role : roles[0].id);
    return {...row, role, review: !!row.reviewReason || (!roleMatch && roles.length > 1)};
  });
  const body = proposals.map((row, i) => '<div class="caption-proposal"><label class="check">' +
    '<input type="checkbox" data-include="' + i + '" checked><span><small>' + timeLabel(row.start) +
    ' – ' + timeLabel(row.end) + '</small>' + esc(row.text) + '</span></label>' +
    '<select aria-label="Voice for caption ' + (i + 1) + '" data-role-index="' + i + '">' +
    roles.map(r => '<option value="' + esc(r.id) + '"' + (r.id === row.role ? ' selected' : '') + '>' +
      esc(r.name) + '</option>').join("") + '</select></div>').join("");
  modal("range-preview", "Captions for marked range", '<form id="range-preview-form"><div>' + body +
    '</div><label class="check"><input type="checkbox" id="replace-range">Replace matching unrecorded captions inside the range</label>' +
    '<p class="hint" id="caption-summary" role="status"></p><div class="dialog-actions">' +
    '<button type="button" class="subtle" id="discard-captions">Discard preview</button><button class="primary">Apply captions</button></div></form>');
  const form = document.getElementById("range-preview-form");
  const apply = form.querySelector(".primary"), replace = form.querySelector("#replace-range");
  const included = () => [...form.querySelectorAll("[data-include]:checked")].map(el => proposals[+el.dataset.include]);
  function plan() {
    const lines = included().filter(row => !project.cues.some(c => c.id === row.id));
    const remove = replace.checked ? replaceableLines(project.cues, lines, draft.start, draft.end) : [];
    return {lines, remove};
  }
  function update() {
    const {lines, remove} = plan();
    apply.disabled = !lines.length || project.cues.length + lines.length - remove.length > 2000;
    form.querySelector("#caption-summary").textContent = lines.length + " to add · " + remove.length + " to replace" +
      (lines.length && apply.disabled ? " · Project limit is 2,000 lines." : "");
  }
  form.onchange = e => {
    if (e.target.matches("[data-role-index]")) {
      const row = proposals[+e.target.dataset.roleIndex];
      row.role = e.target.value;
      row.review = false;
    }
    update();
  };
  form.querySelector("#discard-captions").onclick = handle(async () => { await done(); closeModal(); });
  form.onsubmit = handle(async e => {
    e.preventDefault();
    if (form.inert || apply.disabled) return;
    form.inert = true;
    try {
      await flush();
      await check();
      if (!form.isConnected || !form.closest("dialog")?.open) return;
      const {lines, remove} = plan(), removals = new Set(remove.map(c => c.id));
      change(p => {
        if (p !== project) throw Error("Reopen the caption preview for this project.");
        if (!p.roles.length) p.roles.push(roles[0]);
        p.cues = p.cues.filter(c => !removals.has(c.id));
        for (const row of lines) {
          const {id, role, text, start, end, review} = row;
          const cue = {id, role, text, start, end, review, takes:[], active:null};
          if (review) cue.reviewReason = row.reviewReason || "Check the voice for this regenerated caption.";
          p.cues.push(cue);
        }
        if (lines.length) setSelection(lines.map(row => row.id), lines[0].id);
      });
      await flush();
      await done();
      closeModal();
    } finally { form.inert = false; }
  });
  update();
}
