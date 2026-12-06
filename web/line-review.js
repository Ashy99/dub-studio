import { icon } from "./icons.js";
import { esc, timeLabel } from "./timeline.js";

export function showLineReview(review, { modal, play, stop, submit, handle }) {
  const { lines, cast, pendingReview, install } = review;
  const edits = new Map();
  const trackNames = new Map();
  let editingOption = null;
  let index = 0;
  modal("line-review", "Review uncertain lines",
    '<form id="review-line-form"><p class="review-project">' + esc(review.title) + '</p>' +
    (lines.length ? '<div class="review-navigation"><span id="review-position" role="status"></span>' +
      '<button type="button" id="review-previous" aria-label="Previous flagged line" title="Previous flagged line">' + icon("arrow") + '</button>' +
      '<button type="button" id="review-next" aria-label="Next flagged line" title="Next flagged line">' + icon("arrow") + '</button></div>' +
      '<div class="review-audio"><button type="button" id="review-preview" class="sample-play" aria-label="Play this line" aria-pressed="false">' + icon("play") +
      '</button><span id="review-time"></span></div><p class="hint" id="review-reason"></p>' +
      '<div class="field"><label for="line-review-role">Character</label><div class="review-role-row">' +
      '<select id="line-review-role"></select><button type="button" id="rename-review-track" aria-expanded="false" aria-controls="review-track-editor">Rename track</button></div></div>' +
      '<div class="field" id="review-track-editor" hidden><label for="review-track-name">Track name</label>' +
      '<input id="review-track-name" type="text" autocomplete="off" aria-describedby="review-track-scope" disabled>' +
      '<small id="review-track-scope">Applies to every line on this track.</small></div>' +
      '<label class="field">Words<textarea id="line-review-text" rows="2" maxlength="4000" placeholder="Enter the words you hear"></textarea></label>' +
      '<label class="check"><input id="line-reviewed" type="checkbox">Mark as reviewed</label>' +
      (pendingReview ? '<p class="hint">You can continue now. Unchecked lines stay flagged in Studio.</p>' : '') :
      '<p class="hint">No lines are flagged for review.</p>') +
    '<div class="dialog-actions"><button type="submit" class="primary" id="save-line-review"></button></div></form>');

  const form = document.getElementById("review-line-form");
  const field = id => form.querySelector("#" + id);
  const save = field("save-line-review");
  const role = field("line-review-role"), words = field("line-review-text"), checked = field("line-reviewed");
  const rename = field("rename-review-track"), nameInput = field("review-track-name");
  const enteredName = () => nameInput.value.trim().replace(/\s+/gu, " ");
  function updateButton() {
    const changed = edits.size || trackNames.size || (editingOption && enteredName() !== editingOption.text);
    if (!pendingReview) save.textContent = changed ? "Save review" : "Done";
    else if (install) save.textContent = changed ? "Save & install" : "Continue to install";
    else save.textContent = changed ? "Save & continue" : "Continue";
  }
  function toggleRename(option) {
    editingOption = option;
    field("review-track-editor").hidden = !option;
    nameInput.disabled = !option;
    nameInput.setCustomValidity("");
    rename.setAttribute("aria-expanded", String(Boolean(option)));
    rename.textContent = option ? "Cancel rename" : "Rename track";
    if (option) {
      nameInput.value = option.text;
      nameInput.select();
      nameInput.focus();
    }
    updateButton();
  }
  function finishRename() {
    if (!editingOption) return true;
    if (nameInput.value === editingOption.text) {
      toggleRename(null);
      return true;
    }
    const name = enteredName();
    const key = value => value.normalize("NFKC").toLowerCase().trim().replace(/\s+/gu, " ");
    const duplicate = name !== editingOption.text && [...role.options].some(
      option => option !== editingOption && key(option.text) === key(name)
    );
    if (!name || [...name].length > 80 || duplicate) {
      nameInput.setCustomValidity(duplicate ? "A track already uses that name. Choose it under Character to move this line." : "Enter a track name of 1 to 80 characters.");
      nameInput.reportValidity();
      return false;
    }
    const id = editingOption.value;
    if (name === cast.find(item => item.id === id).name) trackNames.delete(id);
    else trackNames.set(id, name);
    editingOption.text = name;
    toggleRename(null);
    return true;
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
    rename.onclick = () => toggleRename(editingOption ? null : role.selectedOptions[0]);
    nameInput.oninput = () => { nameInput.setCustomValidity(""); updateButton(); };
    nameInput.onkeydown = event => {
      if (event.isComposing || !["Escape", "Enter"].includes(event.key)) return;
      event.preventDefault();
      event.stopPropagation();
      if (event.key === "Escape") toggleRename(null);
      else if (!finishRename()) return;
      rename.focus();
    };
    role.onchange = () => {
      if (!finishRename()) { role.value = editingOption.value; return; }
      remember();
    };
    words.oninput = checked.onchange = remember;
    field("review-preview").onclick = handle(() => play(review.project, lines[index], field("review-preview")));
    field("review-previous").onclick = () => { if (finishRename()) show(index - 1); };
    field("review-next").onclick = () => { if (finishRename()) show(index + 1); };
    show(0);
    field("review-preview").focus();
  }
  updateButton();
  form.onsubmit = handle(async event => {
    event.preventDefault();
    if (form.inert || !finishRename()) return;
    stop();
    form.inert = true;
    try { await submit(Object.fromEntries(edits), Object.fromEntries(trackNames)); }
    finally { form.inert = false; }
  });
}
