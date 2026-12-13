import { afterEach, expect, it } from "vitest";
import { measurePadding } from "./mapPadding";

function panel(name: string, left: number, top: number, width: number, height: number) {
  const el = document.createElement("div");
  el.className = name;
  el.getBoundingClientRect = () => new DOMRect(left, top, width, height);
  document.body.append(el);
  return el;
}

afterEach(() => document.body.replaceChildren());

it("keeps Fleet between the phone credits and the recording strip above the sheet", () => {
  const map = panel("map", 0, 0, 390, 844);
  panel("credits", 12, 66, 366, 73);
  panel("recordings", 12, 316, 366, 49);
  panel("act-sheet", 12, 377, 366, 455);
  const pad = measurePadding(map, 24);
  expect(pad.top).toBe(139 + 24);
  expect(844 - pad.bottom).toBe(316 - 24);
});

it("keeps the desktop sheet on the right and recordings below the map", () => {
  const map = panel("map", 0, 0, 1280, 720);
  panel("act-sheet", 816, 20, 444, 680);
  panel("recordings", 20, 588, 770, 78);
  const pad = measurePadding(map, 24);
  expect(1280 - pad.right).toBe(816 - 24);
  expect(720 - pad.bottom).toBe(588 - 24);
});
