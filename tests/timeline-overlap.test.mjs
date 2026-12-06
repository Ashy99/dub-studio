import assert from "node:assert/strict";
import test from "node:test";
import { OverlapLayout } from "../web/overlap.js";

const line = (id, role, start, end) => ({ id, role, start, end });
const slots = project => Object.fromEntries(project.cues.map(cue => [cue.id, cue.timelineSlot]));

test("a moved or trimmed line makes room around the other lines", () => {
  const layout = new OverlapLayout();
  const a = line("a", "mara", 2, 4), b = line("b", "mara", 3, 6), c = line("c", "mara", 7, 9);
  const project = { id: "scene", cues: [c, b, a] };
  layout.update(project);
  assert.deepEqual(slots(project), { a: 0, b: 1, c: 0 });
  const original = structuredClone(project);
  assert.equal(layout.dropSlot(c, "mara", 1, 5), 2);
  Object.assign(c, { start: 1, end: 5 });
  layout.update(project);
  assert.deepEqual(slots(project), { a: 0, b: 1, c: 2 });
  c.end = 2;
  layout.update(project);
  assert.deepEqual(slots(project), { a: 0, b: 1, c: 2 });
  // A saved project, or an undo snapshot with fresh cue objects, restores its positions.
  const reopened = structuredClone(project);
  new OverlapLayout().update(reopened);
  assert.deepEqual(slots(reopened), slots(project));
  layout.update(original);
  assert.deepEqual(slots(original), { a: 0, b: 1, c: 0 });
  layout.update(reopened);
  assert.deepEqual(slots(reopened), { a: 0, b: 1, c: 2 });
});

test("group preview and commit agree with both resident and moving overlaps", () => {
  const layout = new OverlapLayout();
  const a = line("a", "kit", 2, 7), b = line("b", "kit", 3, 8);
  const c = line("c", "mara", 2, 6), d = line("d", "kit", 3, 6);
  const project = { id: "scene", cues: [d, c, b, a] };
  layout.update(project);
  const initial = slots(project);
  for (const delta of [0, 0.75]) {
    const moved = [d, c];
    const predicted = layout.dropSlots(moved, "kit", delta);
    for (const cue of moved)
      Object.assign(cue, { role: "kit", start: cue.start + delta, end: cue.end + delta, timelineSlot: predicted.get(cue.id) });
    layout.update(project);
    for (const cue of moved) assert.equal(cue.timelineSlot, predicted.get(cue.id));
    assert.equal(a.timelineSlot, initial.a);
    assert.equal(b.timelineSlot, initial.b);
    assert.equal(layout.levels("kit"), 4);
  }
});

test("dense overlaps, adjacency, and legacy files with conflicting slot hints", () => {
  const layout = new OverlapLayout();
  const cues = Array.from({ length: 20 }, (_, n) => line(String(n), "mara", 1, 4));
  const after = line("after", "mara", 4, 5);
  const project = { id: "scene", cues: [after, ...cues] };
  cues[1].timelineSlot = cues[2].timelineSlot = 0;
  cues[3].timelineSlot = 800000;
  layout.update(project);
  assert.equal(layout.levels("mara"), 20);
  assert.equal(new Set(cues.map(c => c.timelineSlot)).size, 20);
  assert.equal(after.timelineSlot, 0);
  assert.equal(layout.dropSlot(after, "mara", 3.999, 5), 20);
});

test("copy previews reserve originals, multi-clip overlaps and unrelated residents", () => {
  const layout = new OverlapLayout();
  const a = line("a", "mara", 1, 4), b = line("b", "mara", 2, 5), c = line("c", "kit", 1, 7);
  const p = {id:"duet", cues:[a,b,c]};
  layout.update(p);
  const before = structuredClone(p.cues);
  assert.deepEqual([...layout.dropSlots([a,b], "mara", .5, true).values()], [2, 3]);
  assert.deepEqual([...layout.dropSlots([a,b], "mara", .5).values()], [0, 1]);
  assert.deepEqual([...layout.dropSlots([a], "mara", 4, true).values()], [0]);
  const projected = layout.dropSlots([a,b], "kit", 1, true);
  p.cues.push(...[a,b].map(c => ({...c, id:"copy-" + c.id, role:"kit", start:c.start + 1, end:c.end + 1,
    timelineSlot:projected.get(c.id)})));
  layout.update(p);
  assert.deepEqual(p.cues.slice(0,3), before);
  assert.deepEqual(p.cues.slice(3).map(c => c.timelineSlot), [1, 2]);
});
