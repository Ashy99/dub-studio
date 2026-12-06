import assert from "node:assert/strict";
import test from "node:test";
import { replaceableLines } from "../web/range-captions.js";

test("range replacement spares recorded takes, boundary clips, other voices and unheard intervals", () => {
  const make = (id, start, end, role = "A", takes = []) => ({id, start, end, role, takes});
  const lines = [
    make("covered", 2, 3), make("recorded", 2, 3, "A", [{file:"take.wav"}]),
    make("left", 1, 2.5), make("right", 2.7, 4.1), make("duet", 2, 3, "B"), make("later", 3.5, 4),
  ];
  const proposals = [{role:"A", heardStart:2.1, heardEnd:2.9}];
  assert.deepEqual(replaceableLines(lines, proposals, 2, 4).map(c => c.id), ["covered"]);
});
