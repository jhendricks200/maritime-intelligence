type Pad = { top: number; right: number; bottom: number; left: number };

/** Panels drawn over the map. Their measured boxes decide the usable map area. */
const OBSTRUCTIONS = [
  ".topbar",
  ".act-sheet",
  ".intel-sheet",
  ".case-sheet",
  ".recordings",
  ".timeline-bar",
  ".credits",
  ".map-notice",
];

/**
 * Usable map rectangle as padding, measured from the panels actually on screen.
 * Each panel removes a band from whichever edge costs the least area, so a right-hand
 * desktop sheet trims the right side and a phone bottom sheet trims the bottom.
 * The result is clamped so at least `minFree` pixels remain in each direction,
 * which keeps MapLibre from rejecting the fit.
 */
export function measurePadding(container: HTMLElement | null, margin = 18, minFree = 96): Pad {
  const pad: Pad = { top: margin, right: margin, bottom: margin, left: margin };
  if (!container) return pad;
  const box = container.getBoundingClientRect();
  const W = box.width;
  const H = box.height;
  if (W <= 0 || H <= 0) return pad;
  for (const sel of OBSTRUCTIONS) {
    for (const el of document.querySelectorAll<HTMLElement>(sel)) {
      const r = el.getBoundingClientRect();
      if (r.width < 2 || r.height < 2) continue;
      const left = Math.max(r.left, box.left);
      const right = Math.min(r.right, box.right);
      const top = Math.max(r.top, box.top);
      const bottom = Math.min(r.bottom, box.bottom);
      if (right <= left || bottom <= top) continue;
      const cx = (left + right) / 2 - box.left;
      const cy = (top + bottom) / 2 - box.top;
      const lossX = cx > W / 2 ? box.right - left : right - box.left;
      const lossY = cy > H / 2 ? box.bottom - top : bottom - box.top;
      // The recording strip belongs to the bottom sheet even on tall phones
      // where its midpoint is above the viewport midpoint.
      if (sel === ".recordings") {
        pad.bottom = Math.max(pad.bottom, box.bottom - top + margin);
      } else if (lossX / W <= lossY / H) {
        if (cx > W / 2) pad.right = Math.max(pad.right, lossX + margin);
        else pad.left = Math.max(pad.left, lossX + margin);
      } else if (cy > H / 2) {
        pad.bottom = Math.max(pad.bottom, lossY + margin);
      } else {
        pad.top = Math.max(pad.top, lossY + margin);
      }
    }
  }
  const fit = (a: number, b: number, size: number): [number, number] => {
    const room = size - minFree;
    if (a + b <= room) return [a, b];
    if (room <= 0) return [0, 0];
    const k = room / (a + b);
    return [Math.floor(a * k), Math.floor(b * k)];
  };
  [pad.left, pad.right] = fit(pad.left, pad.right, W);
  [pad.top, pad.bottom] = fit(pad.top, pad.bottom, H);
  return pad;
}
