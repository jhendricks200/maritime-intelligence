<script lang="ts">
  import { onMount, untrack } from "svelte";
  import type { Map as GLMap } from "maplibre-gl";
  import {
    demo,
    selectVessel,
    setBeat,
    stopAutoDemo,
    type FleetTanker,
  } from "./store.svelte";
  import { normalizeName, vesselKey } from "./vesselLookup";
  import { measurePadding } from "./mapPadding";
  import VesselSymbol from "./VesselSymbol.svelte";

  let {
    map,
    active,
  }: {
    map: GLMap;
    active: { lon: number; lat: number; heading: number | null } | null;
  } = $props();

  type Pin = {
    key: string;
    vessel: FleetTanker | null;
    x: number;
    y: number;
    dx: number;
    dy: number;
    anchored: boolean;
  };

  const opening = $derived(demo.opening!);
  const group = $derived(opening.cluster);
  const selectedVessel = $derived(demo.selectedVessel);
  // Stable keys (case id, then IMO), never listed names: two vessels can share a name.
  const selectedKey = $derived(selectedVessel ? vesselKey(selectedVessel) : null);
  const memberOf = (vessel: FleetTanker) =>
    group?.members.find((m) =>
      m.case_id && vessel.case_id
        ? m.case_id === vessel.case_id
        : m.imo != null && vessel.imo != null
          ? m.imo === vessel.imo
          : normalizeName(m.listed_name) === normalizeName(vessel.listed_name),
    );
  const memberKey = (m: { case_id?: string | null; imo?: number | null; listed_name: string }) =>
    m.case_id ?? (m.imo != null ? `imo:${m.imo}` : normalizeName(m.listed_name));
  const clusterOnly = $derived(
    demo.beat === "cluster" && (!selectedVessel || selectedVessel.in_cluster),
  );

  let verticalLimits = $state({ top: 0, bottom: Infinity });
  let revision = $state(0);
  let inspecting = $state<string | null>(null);
  let overlay: HTMLDivElement;

  function inspect(key: string | null) {
    inspecting = key;
    demo.hoveredFleetName = key;
  }

  function clear() {
    inspect(null);
  }

  onMount(() => {
    const update = () => untrack(() => { revision++; });
    const outside = (e: PointerEvent) => {
      if (!overlay.contains(e.target as Node)) clear();
    };
    // Measure once per camera move, not once per marker or animation frame.
    const measure = () => {
      const container = map.getContainer();
      const pad = measurePadding(container, 18);
      verticalLimits = { top: pad.top, bottom: container.clientHeight - pad.bottom };
    };
    measure();
    map.on("movestart", measure);
    map.on("resize", measure);
    map.on("move", update);
    map.on("movestart", clear);
    document.addEventListener("pointerdown", outside);
    return () => {
      map.off("movestart", measure);
      map.off("resize", measure);
      map.off("move", update);
      map.off("movestart", clear);
      document.removeEventListener("pointerdown", outside);
    };
  });

  function isVesselAnchored(vessel: FleetTanker): boolean {
    const member = memberOf(vessel);
    if (member?.nav_status.some((s) => s.toLowerCase() === "at anchor")) {
      return true;
    }
    const match = demo.vesselMatchMap.get(vesselKey(vessel));
    const cached = match?.ok ? demo.vesselCache.get(match.caseId) : undefined;
    if (cached?.ships.A.nav_status?.toLowerCase() === "at anchor") {
      return true;
    }
    return false;
  }

  // Only the vessel with supported track data follows replay. Other markers are
  // recorded observations, and the group marker denotes the API's reported center.
  const focusPin = $derived.by(() => {
    void revision;
    if (!active || clusterOnly) return null;
    const vessel = opening.fleet.find((s) => s.focus);
    if (!vessel) return null;
    const { x, y } = map.project([active.lon, active.lat]);
    return { key: vesselKey(vessel), vessel, x, y, dx: 0, dy: 0, anchored: false };
  });

  const pins = $derived.by(() => {
    void revision;
    const result: Pin[] = [];
    const grouped =
      Boolean(group) &&
      !clusterOnly &&
      !selectedVessel?.in_cluster &&
      map.getZoom() < 9.4;

    for (const vessel of opening.fleet) {
      const member = memberOf(vessel);
      if (clusterOnly ? !member : vessel.focus || (grouped && vessel.in_cluster)) continue;
      const position = (clusterOnly || vessel.in_cluster) && member ? member : vessel;
      if (position.lon == null || position.lat == null) continue;
      const { x, y } = map.project([position.lon, position.lat]);
      const anchored = isVesselAnchored(vessel);
      result.push({ key: vesselKey(vessel), vessel, x, y, dx: 0, dy: 0, anchored });
    }

    if (grouped && group && group.center) {
      const { x, y } = map.project(group.center);
      result.push({ key: group.label, vessel: null, x, y, dx: 0, dy: 0, anchored: true });
    }

    // Place the selected vessel first so it never gets displaced from its recorded coordinate.
    result.sort((a, b) => Number(b.key === selectedKey) - Number(a.key === selectedKey));

    const showRoute =
      !clusterOnly && (selectedVessel === null || selectedVessel.focus);
    const route = showRoute
      ? opening.track.points.map(([lon, lat]) => map.project([lon, lat]))
      : [];
    const placed: Pin[] = [];
    const mobile = window.innerWidth <= 960;

    for (const pin of result) {
      if (pin.key === selectedKey) {
        placed.push(pin);
        continue;
      }
      const collides = () => {
        const x = pin.x + pin.dx;
        const y = pin.y + pin.dy;
        return (
          (mobile && pin.y >= verticalLimits.top && y < verticalLimits.top) ||
          (mobile && pin.y <= verticalLimits.bottom && y > verticalLimits.bottom) ||
          route.some((p) => Math.hypot(x - p.x, y - p.y) < (pin.vessel ? 34 : 50)) ||
          placed.some(
            (other) =>
              Math.hypot(x - other.x - other.dx, y - other.y - other.dy) <
              (pin.vessel && other.vessel ? 25 : 43),
          )
        );
      };
      const nearTrack = route.some((p) => Math.hypot(pin.x - p.x, pin.y - p.y) < 34);
      for (let i = 0; i < 24 && collides(); i++) {
        const radius = (pin.vessel ? 29 : 48) + 22 * Math.floor(i / 8);
        const angle = ((i + (nearTrack ? 6 : 4)) * Math.PI) / 4;
        pin.dx = Math.cos(angle) * radius;
        pin.dy = Math.sin(angle) * radius;
      }
      placed.push(pin);
    }
    return result;
  });

  const markers = $derived(focusPin ? [...pins, focusPin] : pins);

  // Label surrounding fleet symbols on Fleet/Anchorage views; selected marker shows its own label.
  const labels = $derived.by(() => {
    void revision;
    const mobile = window.innerWidth <= 960;
    if (!clusterOnly && (demo.beat !== "fleet" || mobile)) return [];
    const right = window.innerWidth - (mobile ? 6 : 482);
    const occupied = markers.map((pin) => ({
      x: pin.x + pin.dx,
      y: pin.y + pin.dy,
      w: !pin.vessel || pin.vessel.focus || pin.key === selectedKey ? 34 : 15,
      h: pin.vessel?.focus || pin.key === selectedKey ? 36 : 15,
    }));
    return pins.flatMap((pin) => {
      if (pin.key === selectedKey) return [];
      const name = pin.vessel?.broadcast_name;
      if (!name) return [];
      const x = pin.x + pin.dx;
      const y = pin.y + pin.dy;
      const w = name.length * (mobile ? 3.7 : 4.2);
      const candidates = [
        [x, y - 25],
        [x, y + 25],
        [x + w + 16, y],
        [x - w - 16, y],
        [x + w * 0.8, y - 25],
        [x - w * 0.8, y - 25],
        [x + w * 0.8, y + 25],
        [x - w * 0.8, y + 25],
      ];
      const spot = candidates.find(
        ([cx, cy]) =>
          cx - w > 3 &&
          cx + w < right &&
          cy > (mobile ? 122 : 80) &&
          !occupied.some(
            (r) => Math.abs(cx - r.x) < w + r.w && Math.abs(cy - r.y) < 9 + r.h,
          ),
      );
      if (!spot) return [];
      occupied.push({ x: spot[0], y: spot[1], w, h: 9 });
      return [
        { key: pin.key, name, x: spot[0], y: spot[1], differs: pin.vessel?.name_differs },
      ];
    });
  });

  const hoveredPin = $derived(markers.find((p) => p.key === inspecting));

  function choose(pin: Pin) {
    clear();
    stopAutoDemo();
    if (!pin.vessel) {
      setBeat("cluster");
      return;
    }
    void selectVessel(pin.vessel);
  }

  function tooltip(pin: Pin) {
    const mobile = window.innerWidth <= 960;
    const right = window.innerWidth - (mobile ? 8 : 484);
    const top = mobile ? 116 : 76;
    const compactShip = demo.beat === "ship" && window.innerHeight <= 720;
    const bottom = mobile
      ? window.innerHeight * (compactShip ? 0.55 : 0.46) - 18
      : window.innerHeight - 60;
    const x = Math.min(right - 114, Math.max(122, pin.x + pin.dx));
    const y = pin.y + pin.dy;
    const above = y - top > 152 || (y + 152 > bottom && y - top > bottom - y);
    return `left:${x}px; top:${above ? Math.max(top + 132, y - 28) : y + 28}px; transform:translate(-50%,${above ? "-100%" : "0"})`;
  }
</script>

<div class="overlay" bind:this={overlay}>
  <svg class="leaders" width="100%" height="100%" aria-hidden="true">
    {#each pins as pin (pin.key)}
      {#if pin.dx || pin.dy}
        {@const dimmed = selectedKey !== null && pin.key !== selectedKey}
        <line
          x1={pin.x}
          y1={pin.y}
          x2={pin.x + pin.dx}
          y2={pin.y + pin.dy}
          stroke="#30465a"
          opacity={dimmed ? 0.45 : 1}
        />
        <circle
          cx={pin.x}
          cy={pin.y}
          r="3"
          stroke="white"
          fill="#21374b"
          opacity={dimmed ? 0.45 : 1}
        />
      {/if}
    {/each}
  </svg>

  {#each labels as label (label.key)}
    <span
      class="name"
      class:differs={label.differs}
      class:dimmed={selectedKey !== null}
      aria-hidden="true"
      style:left={label.x + "px"}
      style:top={label.y + "px"}
    >
      {label.name}
    </span>
  {/each}

  {#each markers as pin (pin.key)}
    {@const main = Boolean(pin.vessel?.focus)}
    {@const isSelected = selectedKey === pin.key}
    {@const isDimmed = selectedKey !== null && !isSelected}
    {@const hit =
      demo.hoveredFleetName === pin.key ||
      (!pin.vessel && group?.members.some((m) => memberKey(m) === demo.hoveredFleetName))}
    <button
      type="button"
      class="pin"
      class:main
      class:selected={isSelected}
      class:dimmed={isDimmed}
      class:hit
      class:badge={!pin.vessel}
      data-vessel-key={pin.vessel ? pin.key : undefined}
      style:left={pin.x + pin.dx + "px"}
      style:top={pin.y + pin.dy + "px"}
      aria-label={pin.vessel
        ? "Inspect " + (pin.vessel.broadcast_name || pin.vessel.listed_name)
        : group?.label}
      aria-pressed={pin.vessel ? isSelected : undefined}
      onpointerenter={(e) => {
        if (e.pointerType === "mouse") inspect(pin.key);
      }}
      onpointerleave={() => {
        if (inspecting === pin.key) inspect(null);
      }}
      onfocus={(e) => {
        if (e.currentTarget.matches(":focus-visible")) inspect(pin.key);
      }}
      onblur={() => {
        if (inspecting === pin.key) clear();
      }}
      onclick={() => choose(pin)}
    >
      {#if main && active}
        {#if active.heading != null}
          <svg
            width="28"
            height="28"
            viewBox="0 0 28 28"
            style:transform={"rotate(" + active.heading + "deg)"}
            aria-hidden="true"
          >
            <path
              d="M14 2L22 24L14 20L6 24Z"
              fill="var(--signal)"
              stroke="white"
              stroke-width="1.5"
              stroke-linejoin="round"
            />
            <path d="M14 7V19" stroke="white" stroke-width="1" />
          </svg>
        {:else}
          <span class="fix"></span>
        {/if}
        <span class="label">{pin.vessel?.broadcast_name}</span>
      {:else}
        <span class="symbol"><VesselSymbol anchor={pin.anchored} /></span>
        {#if !pin.vessel}<span>{group?.ships}</span>{/if}
        {#if isSelected && pin.vessel}
          <span class="selected-name-tag" class:differs={pin.vessel.name_differs}>
            {pin.vessel.broadcast_name ?? pin.vessel.listed_name}
          </span>
        {/if}
      {/if}
    </button>
  {/each}

  {#if hoveredPin}
    {@const vessel = hoveredPin.vessel}
    {@const member = vessel ? memberOf(vessel) : undefined}
    <div class="info paper-sheet" style={tooltip(hoveredPin)} role="status">
      {#if vessel}
        <div><span>AIS name</span><strong>{vessel.broadcast_name ?? "—"}</strong></div>
        <div><span>OFAC listing</span><b>{vessel.listed_name}</b></div>
        {#if vessel.broadcast_flag}<div><span>MMSI country code</span><b>{vessel.broadcast_flag}</b></div>{/if}
        {#if vessel.focus}<div><span>IMO</span><b>{opening.identity.imo}</b></div>{/if}
        {#if member?.nav_status.length}<div><span>AIS status</span><b>{member.nav_status.join(", ")}</b></div>{/if}
        {#if member?.destinations.length}<div><span>Destination</span><b>{member.destinations.join(", ")}</b></div>{/if}
      {:else if group}
        <strong>{group.label}</strong>
        <p>{group.note}</p>
        <b>View {group.ships} tankers</b>
      {/if}
    </div>
  {/if}
</div>

<style>
  .overlay,
  .leaders {
    position: absolute;
    inset: 0;
    pointer-events: none;
  }
  .overlay {
    overflow: hidden;
  }
  .overlay:has(.info) {
    z-index: 26;
  }
  button.pin {
    position: absolute;
    transform: translate(-50%, -50%);
    display: flex;
    align-items: center;
    justify-content: center;
    padding: 0;
    width: 24px;
    height: 24px;
    pointer-events: auto;
    border: 1.5px solid var(--signal);
    color: #142f47;
    background: var(--paper-solid);
    border-radius: 50%;
    box-shadow: 0 0 0 1.5px #fff9, 0 2px 4px #10294033;
    transition:
      box-shadow 180ms var(--ease-out),
      opacity 180ms var(--ease-out),
      transform 160ms var(--ease-out);
  }
  button.pin.dimmed {
    opacity: 0.56;
  }
  button.pin.dimmed:hover,
  button.pin.dimmed:focus-visible {
    opacity: 1;
  }
  button.pin:active {
    transform: translate(-50%, -50%) scale(0.95);
  }
  .symbol {
    width: 17px;
    height: 17px;
    display: block;
  }
  button.badge {
    background: #162f45;
    color: white;
    border-radius: 18px;
    width: 52px;
    height: 28px;
    font-weight: 700;
    font-size: 14px;
    gap: 4px;
  }
  button.main {
    width: 38px;
    height: 38px;
    background: rgba(214, 48, 29, 0.1);
    box-shadow: 0 0 0 1px #fffc;
    z-index: 2;
  }
  .main::before {
    content: "";
    position: absolute;
    inset: 0;
    border-radius: 50%;
    border: 1.5px solid var(--signal);
    animation: pulse 2.6s ease-out infinite;
  }
  button.pin.selected {
    z-index: 6;
    width: 32px;
    height: 32px;
    border-width: 2px;
    border-color: var(--signal);
    box-shadow:
      0 0 0 3px #fff,
      0 0 0 6px var(--signal),
      0 4px 12px rgba(214, 48, 29, 0.25);
  }
  button.pin.main.selected {
    width: 38px;
    height: 38px;
  }
  button.pin.selected:not(.main)::after {
    content: "";
    position: absolute;
    inset: -6px;
    border-radius: 50%;
    border: 1.5px solid var(--signal);
    animation: pulse 2.4s ease-out infinite;
    pointer-events: none;
  }
  @keyframes pulse {
    from {
      transform: scale(1);
      opacity: 0.55;
    }
    80%,
    to {
      transform: scale(1.65);
      opacity: 0;
    }
  }
  .fix {
    background: var(--signal);
    border-radius: 50%;
    width: 12px;
    height: 12px;
    border: 2px solid white;
  }
  .name {
    position: absolute;
    transform: translate(-50%, -50%);
    font-size: 11px;
    font-weight: 600;
    color: var(--ink-2);
    text-shadow: 0 0 2px white, 0 0 3px white, 0 0 5px white;
    white-space: nowrap;
    transition: opacity 180ms var(--ease-out);
  }
  .name.dimmed {
    opacity: 0.52;
  }
  .differs {
    color: #902419;
  }
  @media (max-width: 960px) {
    .name {
      font-size: 10px;
    }
  }
  .label,
  .selected-name-tag {
    position: absolute;
    top: 40px;
    font-size: 12px;
    font-weight: 700;
    letter-spacing: 0.04em;
    white-space: nowrap;
    color: var(--ink);
    text-shadow: 0 0 3px white, 0 0 4px white, 0 0 5px white;
    pointer-events: none;
  }
  button.pin.main.selected .label {
    top: 46px;
  }
  .selected-name-tag {
    top: 38px;
    padding: 1px 6px;
    border-radius: 4px;
    background: rgba(251, 250, 247, 0.9);
    border: 1px solid var(--border);
  }
  .selected-name-tag.differs {
    color: var(--signal);
    border-color: var(--signal-line);
  }
  button.pin.hit,
  button.pin:hover,
  button.pin:focus-visible {
    z-index: 7;
    box-shadow: 0 0 0 3px #fff, 0 0 0 6px #152f4780;
  }
  button.pin.selected.hit,
  button.pin.selected:hover,
  button.pin.selected:focus-visible {
    box-shadow:
      0 0 0 3px #fff,
      0 0 0 6px var(--signal),
      0 4px 12px rgba(214, 48, 29, 0.25);
  }
  button.badge:hover {
    background: #152f47;
    color: white;
  }
  .info {
    pointer-events: none;
    position: absolute;
    z-index: 8;
    width: 228px;
    padding: 10px 12px;
    border-radius: 10px;
    font-size: 12px;
    line-height: 1.45;
    background: var(--paper-solid);
  }
  .info div {
    display: flex;
    justify-content: space-between;
    gap: 6px;
    padding-block: 2px;
  }
  .info span {
    color: var(--ink-muted);
    white-space: nowrap;
  }
  .info b,
  .info strong {
    text-align: right;
    overflow-wrap: anywhere;
  }
  .info strong {
    color: var(--signal);
  }
  .info p {
    margin: 5px 0;
  }
  @media (max-width: 960px) {
    .info {
      padding: 6px 10px;
      font-size: 11px;
    }
    .info div {
      padding-block: 1px;
    }
  }
  @media (max-width: 960px) {
    button.main {
      width: 32px;
      height: 32px;
    }
    .label {
      top: 33px;
      font-size: 11px;
    }
    button.pin.main.selected .label {
      top: 40px;
    }
  }
  @media (prefers-reduced-motion: reduce) {
    .main::before,
    button.pin.selected:not(.main)::after {
      animation: none;
    }
  }
</style>
