import assert from "node:assert/strict";
import test from "node:test";
import { Timeline } from "../web/timeline.js";

test("a timeline right press claims delayed browser menus until the next pointer or keyboard action", t => {
  globalThis.window = new EventTarget();
  globalThis.document = new EventTarget();
  t.after(() => { delete globalThis.window; delete globalThis.document; });
  const scroller = Object.assign(new EventTarget(), {
    closest: () => null, getBoundingClientRect: () => ({left: 0, top: 0}),
    clientLeft: 0, clientTop: 0, clientWidth: 500, clientHeight: 300,
  });
  const timeline = Object.assign(Object.create(Timeline.prototype), {
    root: Object.assign(new EventTarget(), {parentElement: scroller}),
    host: {project: {}}, surfaceGesture() {},
  });
  timeline.bind();
  const mouseEvent = type => Object.assign(new Event(type, {cancelable: true}), {
    button: 2, isPrimary: true, pointerType: "mouse", clientX: 75, clientY: 25,
  });
  for (const nextAction of ["pointerdown", "keydown"]) {
    scroller.dispatchEvent(mouseEvent("pointerdown"));
    // The menu is appended to the document body after releasing the button.
    // Its native contextmenu never travels through the timeline scroller.
    assert.equal(document.dispatchEvent(mouseEvent("contextmenu")), false);
    document.dispatchEvent(new Event(nextAction));
    assert.equal(document.dispatchEvent(mouseEvent("contextmenu")), true);
  }
});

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
