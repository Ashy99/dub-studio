import assert from "node:assert/strict";
import test from "node:test";
import { Timeline } from "../web/timeline.js";

test("Fit leaves horizontal pan room on both sides and recentres an already fitted clip", t => {
  const scroller = Object.assign(new EventTarget(), {clientWidth: 900, scrollLeft: 0});
  const style = {setProperty(name, value) { this[name] = value; }};
  const timeline = Object.assign(Object.create(Timeline.prototype), {
    root: {parentElement: scroller, style}, host: {project: {duration: 14}}, zoom: 1,
  });
  globalThis.getComputedStyle = () => ({getPropertyValue: () => "150px"});
  globalThis.cancelAnimationFrame = () => {};
  t.after(() => {
    delete globalThis.getComputedStyle;
    delete globalThis.cancelAnimationFrame;
  });
  const fit = {};
  const slider = Object.assign(new EventTarget(), {min: "1", valueAsNumber: 1});
  timeline.sizeRails();
  timeline.bindZoom(slider, fit);

  const room = parseFloat(style["--pan-room"]);
  assert.ok(room > 0 && room < 750);
  assert.equal(parseFloat(style.width), scroller.clientWidth + room * 2);
  for (const panned of [0, room * 2]) {
    scroller.scrollLeft = panned;
    fit.onclick();
    assert.equal(scroller.scrollLeft, room);
    assert.equal(timeline.zoom, 1);
  }
});
