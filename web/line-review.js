import { icon } from "./icons.js";
import { esc, timeLabel } from "./timeline.js";

export function showLineReview(review, { modal, play, stop, submit, handle }) {
  const { lines, cast, pendingReview, install } = review;
  const edits = new Map();
  let index = 0;
  modal("line-review", "Review uncertain lines",
    '<form id="review-line-form"><p class="review-project">' + esc(review.title) + '</p>' +
    (lines.length ? '<div class="review-navigation"><span id="review-position" role="status"></span>' +
      '<button type="button" id="review-previous" aria-label="Previous flagged line" title="Previous flagged line">' + icon("arrow") + '</button>' +
      '<button type="button" id="review-next" aria-label="Next flagged line" title="Next flagged line">' + icon("arrow") + '</button></div>' +
      '<div class="review-audio"><button type="button" id="review-preview" class="sample-play" aria-label="Play this line" aria-pressed="false">' + icon("play") +
      '</button><span id="review-time"></span></div><p class="hint" id="review-reason"></p>' +
      '<label class="field">Character<select id="line-review-role"></select></label>' +
      '<label class="field">Words<textarea id="line-review-text" rows="2" maxlength="4000" placeholder="Enter the words you hear"></textarea></label>' +
      '<label class="check"><input id="line-reviewed" type="checkbox">Mark as reviewed</label>' +
      (pendingReview ? '<p class="hint">You can continue now. Unchecked lines stay flagged in Studio.</p>' : '') :
      '<p class="hint">No lines are flagged for review.</p>') +
    '<div class="dialog-actions"><button type="submit" class="primary" id="save-line-review"></button></div></form>');

  const form = document.getElementById("review-line-form");
  const field = id => form.querySelector("#" + id);
  const save = field("save-line-review");
  const role = field("line-review-role"), words = field("line-review-text"), checked = field("line-reviewed");
  function updateButton() {
    if (!pendingReview) save.textContent = edits.size ? "Save review" : "Done";
    else if (install) save.textContent = edits.size ? "Save & install" : "Continue to install";
    else save.textContent = edits.size ? "Save & continue" : "Continue";
  }
  function remember() {
    const line = lines[index], patch = {};
    if (role.value !== line.role) patch.role = role.value;
    if (words.value !== line.text) patch.text = words.value;
    if (checked.checked) patch.review = false;
    if (Object.keys(patch).length) edits.set(line.id, patch);
    else edits.delete(line.id);
    updateButton();
  }
  function show(at) {
    stop();
    index = at;
    const line = lines[index], patch = edits.get(line.id) || {};
    role.value = patch.role ?? line.role;
    words.value = patch.text ?? line.text;
    checked.checked = patch.review === false;
    field("review-position").textContent = "Flagged line " + (index + 1) + " of " + lines.length;
    field("review-time").textContent = timeLabel(line.start) + " – " + timeLabel(line.end);
    field("review-reason").textContent = line.reviewReason || "Marked for review.";
    const focused = document.activeElement;
    field("review-previous").disabled = index === 0;
    field("review-next").disabled = index === lines.length - 1;
    if (focused?.disabled) field("review-preview").focus();
  }
  if (lines.length) {
    for (const r of cast) role.add(new Option(r.name, r.id));
    role.onchange = words.oninput = checked.onchange = remember;
    field("review-preview").onclick = handle(() => play(review.project, lines[index], field("review-preview")));
    field("review-previous").onclick = () => show(index - 1);
    field("review-next").onclick = () => show(index + 1);
    show(0);
    field("review-preview").focus();
  }
  updateButton();
  form.onsubmit = handle(async event => {
    event.preventDefault();
    if (form.inert) return;
    stop();
    form.inert = true;
    try { await submit(Object.fromEntries(edits)); }
    finally { form.inert = false; }
  });
}
