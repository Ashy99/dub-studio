import {esc, timeLabel} from "./timeline.js";

export function showHarmonies(source, project, selectedTracks, {modal, closeModal, change, setSelection, uid}) {
  const rows = project.roles.map(role => {
    const checked = selectedTracks.size ? selectedTracks.has(role.id) : role.id === source.role;
    return '<div class="harmony-row"><label class="check"><input type="checkbox" value="' + esc(role.id) +
      '"' + (checked ? ' checked' : '') + '>' + esc(role.name) + '</label>' +
      '<input type="number" min="1" max="2000" value="1" aria-label="Additional parts on ' +
      esc(role.name) + '"' + (checked ? '' : ' disabled') + '></div>';
  }).join("");
  modal("harmony", "Harmonise caption",
    '<form id="harmony-form"><p>' + esc(source.text || "Untitled line") + '</p><p class="hint">' +
    timeLabel(source.start) + ' – ' + timeLabel(source.end) +
    ' · Choose how many extra parts to add on each voice. Each part can record its own take.</p><div>' +
    rows + '</div><p class="hint" id="harmony-count" role="status"></p><div class="dialog-actions">' +
    '<button type="button" class="subtle" id="harmony-cancel">Cancel</button><button class="primary">Add parts</button></div></form>');
  const form = document.getElementById("harmony-form");
  const inputs = [...form.querySelectorAll(".harmony-row")].map(row => [...row.querySelectorAll("input")]);
  function update() {
    let count = 0;
    for (const [track, parts] of inputs) {
      parts.disabled = !track.checked;
      if (track.checked) count += parts.valueAsNumber;
    }
    const over = count + project.cues.length > 2000;
    form.querySelector(".primary").disabled = !(count > 0) || over || !form.checkValidity();
    form.querySelector("#harmony-count").textContent = over ? "This would exceed the 2,000-line project limit." :
      (Number.isFinite(count) ? count : 0) + (count === 1 ? " additional part" : " additional parts");
  }
  form.oninput = update;
  form.querySelector("#harmony-cancel").onclick = closeModal;
  form.onsubmit = e => {
    e.preventDefault();
    update();
    if (form.querySelector(".primary").disabled) return;
    change(p => {
      const added = [];
      for (const [track, parts] of inputs) if (track.checked) {
        for (let i = 0; i < parts.valueAsNumber; i++) {
          const copy = {id:uid(), role:track.value, start:source.start, end:source.end, text:source.text,
            takes:[], active:null, review:false};
          p.cues.push(copy);
          added.push(copy.id);
        }
      }
      setSelection(added, added[0]);
    });
    closeModal();
  };
  update();
}
