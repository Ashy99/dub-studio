import assert from "node:assert/strict";
import test from "node:test";
import { flaggedLines, nextFlag, LineEditRecovery } from "../web/line-review.js";

function project() {
  return {
    id: "dialogue", roles: [{id:"a", name:"Alice"}, {id:"b", name:"Bea"}],
    cues: [
      {id:"late", start:5, end:6, role:"a", text:"Later.", review:true},
      {id:"clear", start:3, end:4, role:"b", text:"Okay.", review:false},
      {id:"early", start:1, end:2, role:"a", text:"Hey.", timelineSlot:2,
       review:true, reviewReason:"Check voice.", takes:[{file:"take.wav", offset:.15}]},
    ],
  };
}

test("flag navigation follows time, wraps and skips confirmed lines", () => {
  const p = project(), flags = flaggedLines(p);
  assert.deepEqual(flags.map(c => c.id), ["early", "late"]);
  assert.equal(nextFlag(flags, p.cues[1], 0, 1).id, "late");
  assert.equal(nextFlag(flags, p.cues[1], 0, -1).id, "early");
  assert.equal(nextFlag(flags, p.cues[0], 0, 1).id, "early");
  assert.equal(nextFlag(flags, null, 0, -1).id, "late");
  assert.equal(nextFlag([], null, 0, 1), null);
  assert.deepEqual(p.cues.map(c => c.id), ["late","clear","early"]);
});

test("close records only changed cue fields, including an in-flight correction", t => {
  const cache = new Map();
  Object.defineProperty(globalThis, "sessionStorage", {configurable:true, value:{
    setItem: (k,v) => cache.set(k,v), getItem: k => cache.get(k), removeItem: k => cache.delete(k),
  }});
  t.after(() => delete globalThis.sessionStorage);
  const draft = project(), changed = draft.cues[2], recovery = new LineEditRecovery();
  recovery.remember(changed, "role");
  changed.role = "b";
  recovery.remember(changed, "text");
  changed.text = "Hello.";
  const writeId = recovery.beginWrite(draft);
  changed.text = "Hello, again.";
  recovery.checkpoint(draft);
  assert.deepEqual(new LineEditRecovery().stored(draft.id), {
    project: draft.id, writeId, edits:[
      ["early","role","a","b","b"], ["early","text","Hey.","Hello, again.","Hello."],
    ],
  });
  recovery.acknowledge();
  assert.deepEqual(recovery.checkpoint(draft).edits, [["early","text","Hello.","Hello, again."]]);
  recovery.clear(draft);
  assert.equal(recovery.stored(draft.id), null);
});
