<script lang="ts">
  import {
    DEMO_TIMING,
    demo,
    fleetRowsSeen,
    fleetVesselFor,
    selectVessel,
    setBeat,
    stopAutoDemo,
  } from "./store.svelte";
  import { sortFleet, vesselKey } from "./vesselLookup";

  const o = $derived(demo.opening!);
  const stats = $derived(o.stats);
  const group = $derived(demo.beat === "cluster" ? o.cluster : null);
  const fleet = $derived(sortFleet(o.fleet));
  const rows = $derived(group ? group.members : fleet);
  const date = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", timeZone: "UTC" });
  const formatDay = (day: string) => date.format(new Date(day));
  let ledger: HTMLUListElement;
  let manual = $state(false);

  // Stable key for a fleet row or a group member: case id, then IMO, never the name alone.
  const rowKey = (ship: { case_id?: string | null; imo?: number | null; listed_name: string }) =>
    ship.case_id ?? (ship.imo != null ? `imo:${ship.imo}` : ship.listed_name);

  // Hold the first rows, pan to the end on the guided demo's clock, then hold the last rows.
  // Only pans if the rendered ledger overflows.
  $effect(() => {
    if (manual || (!demo.autoDemo && !demo.record)) return;
    const start =
      performance.now() + (group ? DEMO_TIMING.clusterScrollDelay : DEMO_TIMING.fleetScrollDelay);
    const duration = group ? DEMO_TIMING.clusterScroll : DEMO_TIMING.fleetScroll;
    let frame: number;
    function pan(now: number) {
      if (!ledger) return;
      const progress = Math.max(0, Math.min(1, (now - start) / duration));
      ledger.scrollTop = (ledger.scrollHeight - ledger.clientHeight) * progress;
      if (progress < 1) frame = requestAnimationFrame(pan);
    }
    frame = requestAnimationFrame(pan);
    return () => cancelAnimationFrame(frame);
  });

  function next() {
    stopAutoDemo();
    setBeat(!group && o.cluster ? "cluster" : "case");
  }

  // QA check: record every fleet row that is fully visible at least once.
  $effect(() => {
    if (group || !ledger || typeof IntersectionObserver === "undefined") return;
    const io = new IntersectionObserver(
      (entries) => {
        for (const e of entries) {
          const key = (e.target as HTMLElement).dataset.rowKey;
          if (key && e.intersectionRatio >= 0.98) fleetRowsSeen.add(key);
        }
      },
      { root: ledger, threshold: [0.98, 1] },
    );
    for (const li of ledger.querySelectorAll("li[data-row-key]")) io.observe(li);
    return () => io.disconnect();
  });

  function inspectRow(ship: { case_id?: string | null; imo?: number | null; listed_name: string }) {
    manual = true;
    stopAutoDemo();
    const vessel = fleetVesselFor(ship);
    if (vessel) void selectVessel(vessel);
  }
</script>

{#if !group}
  <section class="recordings paper-sheet num" aria-label="AIS recording windows">
    <div class="total">
      <strong class="display">{stats.ships_heard.toLocaleString("en-US")} ships heard</strong>
      <span>Replay of {stats.hours} recorded hours in {stats.recording_runs.length} windows</span>
    </div>
    {#each stats.recording_runs as run}
      <div class="run">
        <strong>{formatDay(run.from)} – {formatDay(run.to)}</strong>
        <span>{run.hours} h</span>
      </div>
    {/each}
  </section>
{/if}

<section
  class="act-sheet paper-sheet"
  class:anchorage={group}
  aria-label={group ? group.label : "Sanctioned tanker fleet"}
>
  {#if group}
    <header class="group-head">
      {#if group.day}<time datetime={group.day}>{formatDay(group.day)}, {group.day.slice(0, 4)}</time>{/if}
      <h1 class="display">{group.label}</h1>
      <p class="num"><strong>{group.ships}</strong> sanctioned tankers across <strong>{group.span_km} km</strong></p>
    </header>
    <p class="note">{group.note}</p>
  {:else}
    <header class="ratio-head">
      <h1 class="display num"><em>{stats.listed_name_differs}</em> of {stats.listed_heard}</h1>
      <p>sanctioned tankers broadcast a name different from their OFAC listing. Select any vessel to inspect.</p>
    </header>
    <div class="pictogram" aria-hidden="true">
      {#each fleet as ship}
        <svg
          viewBox="0 0 20 54"
          class:differs={ship.name_differs}
          class:highlight={demo.hoveredFleetName === vesselKey(ship)}
        >
          <path fill="currentColor" d="M10 1Q18 5 18 14V48Q18 53 10 53T2 48V14Q2 5 10 1Z" />
          <g stroke="var(--paper-solid)" fill="none">
            <path d="M5 13H15V38H5ZM10 9V39M5 19H15M5 25H15M5 31H15" />
            <path d="M3 42H17M6 46H14" stroke-width="2.5" />
          </g>
        </svg>
      {/each}
    </div>
    <div class="key num">
      <span><i class="differs"></i>{stats.listed_name_differs} different names</span>
      <span><i></i>{stats.listed_heard - stats.listed_name_differs} matching names</span>
    </div>
  {/if}

  <div class="ledger-head">
    <span>OFAC listing{#if group}<small>AIS status</small>{/if}</span>
    <span>AIS name{#if group}<small>AIS destination</small>{/if}</span>
  </div>
  <ul
    class="fleet-list"
    bind:this={ledger}
    onwheel={() => (manual = true)}
    onpointerdown={() => (manual = true)}
  >
    {#each rows as ship (rowKey(ship))}
      {@const isHovered = demo.hoveredFleetName === rowKey(ship)}
      {@const isSelected =
        demo.selectedVessel !== null && vesselKey(demo.selectedVessel) === rowKey(ship)}
      {@const isFocus = "focus" in ship && ship.focus}
      <li
        class:focus={isFocus}
        class:hovered={isHovered}
        class:selected={isSelected}
        data-row-key={rowKey(ship)}
      >
        <button
          type="button"
          class="row-btn"
          data-vessel-key={rowKey(ship)}
          aria-label={`Inspect ${ship.broadcast_name ?? ship.listed_name}: OFAC listing ${ship.listed_name}, AIS name ${ship.broadcast_name ?? "not sent"}`}
          onmouseenter={() => (demo.hoveredFleetName = rowKey(ship))}
          onmouseleave={() => {
            if (demo.hoveredFleetName === rowKey(ship)) demo.hoveredFleetName = null;
          }}
          onfocus={() => (demo.hoveredFleetName = rowKey(ship))}
          onblur={() => {
            if (demo.hoveredFleetName === rowKey(ship)) demo.hoveredFleetName = null;
          }}
          onclick={() => inspectRow(ship)}
        >
          <span class="listed">
            {ship.listed_name}
            {#if o.cluster && "in_cluster" in ship && ship.in_cluster}
              <svg
                class="anchor"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="2"
                stroke-linecap="round"
                stroke-linejoin="round"
                role="img"
              >
                <title>{o.cluster.label}</title>
                <circle cx="12" cy="5" r="3" />
                <path d="M12 8V22M8 11H16M2 14Q3 20 12 22Q21 20 22 14M2 18V14H6M18 14H22V18" />
              </svg>
            {/if}
          </span>
          <span class="broadcast-wrap">
            <span class="broadcast" class:differs={ship.name_differs}>
              {ship.broadcast_name ?? "—"}
            </span>
            <span class="row-chev" aria-hidden="true">›</span>
          </span>
          {#if "destinations" in ship}
            <span class="status">{ship.nav_status.join(", ")}</span>
            <span class="destination">{ship.destinations.join(", ")}</span>
          {/if}
        </button>
      </li>
    {/each}
  </ul>
  <button type="button" class="next-cta" onclick={next}>
    {#if !group && o.cluster}
      <span>View anchorage · {o.cluster.ships} tankers</span>
    {:else}
      <span>Open {o.identity.broadcast_name} case file</span>
    {/if}
    <svg
      width="17"
      height="17"
      viewBox="0 0 20 20"
      fill="none"
      stroke="currentColor"
      stroke-width="2"
      aria-hidden="true"
    >
      <path d="M7 4L13 10L7 16" />
    </svg>
  </button>
</section>

<style>
  .act-sheet {
    position: absolute;
    inset: 20px 20px 20px auto;
    width: 444px;
    z-index: 30;
    border-radius: var(--radius-lg);
    padding: 20px 22px;
    display: flex;
    flex-direction: column;
    animation: sheetIn 240ms var(--ease-out);
  }
  @keyframes sheetIn {
    from {
      opacity: 0;
      transform: translateX(14px);
    }
    to {
      opacity: 1;
      transform: none;
    }
  }
  h1,
  p {
    margin: 0;
  }
  header {
    flex: none;
  }
  .ratio-head {
    display: flex;
    align-items: center;
    gap: 14px;
  }
  .ratio-head h1 {
    font-size: 40px;
    white-space: nowrap;
    line-height: 1;
  }
  em,
  .differs {
    color: var(--signal);
    font-style: normal;
  }
  .ratio-head p,
  .note {
    color: var(--ink-2);
    font-size: var(--text-sm);
    line-height: 1.45;
  }
  .pictogram {
    display: flex;
    justify-content: space-between;
    gap: 5px;
    height: clamp(32px, 6vh, 54px);
    flex: none;
    margin-top: 14px;
    color: var(--slate);
  }
  .pictogram svg {
    min-width: 0;
    max-height: 100%;
    transition: transform 160ms var(--ease-out);
  }
  .highlight {
    transform: translateY(-4px);
  }
  .key,
  .ledger-head,
  button.next-cta,
  .recordings {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex: none;
    font-size: var(--text-sm);
  }
  .key {
    margin: 8px 0 15px;
    color: var(--ink-2);
  }
  .key span,
  .listed {
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }
  i {
    width: 9px;
    height: 9px;
    background: currentColor;
    border-radius: 2px;
    color: var(--slate);
  }
  .ledger-head {
    color: var(--ink-muted);
    font-weight: 600;
    padding: 7px 6px;
    border-block: 1px solid var(--border);
  }
  .fleet-list {
    list-style: none;
    margin: 0;
    padding: 0;
    flex: 1;
    min-height: 0;
    overflow-y: auto;
    display: flex;
    flex-direction: column;
  }
  li {
    flex: 1 0 auto;
    border-bottom: 1px solid var(--border);
    display: flex;
  }
  button.row-btn {
    width: 100%;
    border: none;
    border-radius: 4px;
    padding: 5px 6px;
    text-align: left;
    display: grid;
    grid-template-columns: 42% 1fr;
    align-items: center;
    column-gap: 8px;
    font-size: var(--text-sm);
    line-height: 1.35;
    overflow-wrap: anywhere;
    color: var(--ink-2);
    background: transparent;
  }
  button.row-btn:hover {
    background-color: var(--signal-soft);
    color: var(--ink);
  }
  button.row-btn:active {
    transform: scale(0.99);
  }
  li.hovered .row-btn,
  li.focus .row-btn,
  li.selected .row-btn {
    background: var(--signal-soft);
  }
  .broadcast-wrap {
    display: inline-flex;
    align-items: center;
    justify-content: flex-end;
    gap: 6px;
    min-width: 0;
  }
  .broadcast {
    text-align: right;
    font-weight: 700;
  }
  .row-chev {
    color: var(--ink-muted);
    font-size: 14px;
    line-height: 1;
    flex: none;
    transition: transform 150ms var(--ease-out), color 150ms var(--ease-out);
  }
  button.row-btn:hover .row-chev,
  li.hovered .row-chev {
    color: var(--signal);
    transform: translateX(2px);
  }
  .anchor {
    width: 14px;
    height: 14px;
    color: var(--slate);
    flex: none;
  }
  .group-head h1 {
    font-size: 29px;
    line-height: 1.2;
    margin-bottom: 6px;
  }
  time,
  .status,
  .destination {
    font-size: 12px;
    color: var(--ink-muted);
  }
  time {
    display: block;
    margin-bottom: 5px;
  }
  .group-head strong {
    color: var(--signal);
  }
  .note {
    border-left: 3px solid var(--slate);
    background: var(--paper-tint);
    margin: 16px 0;
    padding: 10px 12px;
  }
  .ledger-head span:last-child {
    text-align: right;
  }
  small {
    display: block;
    font-size: 11px;
    font-weight: 500;
  }
  .anchorage button.row-btn {
    padding-block: 6px;
    align-content: center;
    row-gap: 3px;
  }
  .status::first-letter {
    text-transform: uppercase;
  }
  .destination {
    text-align: right;
    padding-right: 12px;
  }
  button.next-cta {
    margin-top: 14px;
    padding: 12px 16px;
    border-radius: var(--radius);
    background-color: var(--signal);
    border-color: var(--signal);
    color: var(--paper-solid);
    font-size: var(--text-body);
    font-weight: 600;
  }
  button.next-cta:hover {
    background-color: var(--signal-hover);
    border-color: var(--signal-hover);
  }
  button.next-cta:active {
    transform: scale(0.985);
  }
  .recordings {
    position: absolute;
    bottom: 54px;
    left: 20px;
    right: 488px;
    z-index: 25;
    border-radius: var(--radius);
    padding: 14px 18px;
    color: var(--ink-muted);
    gap: 8px;
    flex-wrap: wrap;
  }
  .recordings strong {
    display: block;
    color: var(--ink);
  }
  .total strong {
    font-size: 19px;
  }
  .run {
    padding-left: 4%;
    border-left: 1px solid var(--border-strong);
  }
  @media (max-height: 760px), (max-width: 960px) {
    .act-sheet {
      padding: 14px 18px;
    }
    .note {
      margin: 10px 0;
      padding: 7px 10px;
    }
    .pictogram {
      height: 32px;
      margin-top: 8px;
    }
    .key {
      margin: 5px 0 8px;
    }
    .ledger-head {
      padding-block: 5px;
    }
    button.row-btn {
      padding-block: 4px;
    }
    button.next-cta {
      margin-top: 10px;
      padding-block: 10px;
    }
  }
  @media (max-width: 1100px) {
    .recordings {
      padding: 9px 12px;
      font-size: 12px;
    }
    .run {
      padding-left: 2%;
    }
  }
  @media (max-width: 960px) {
    .act-sheet {
      inset: auto 12px 12px;
      width: auto;
      height: 54vh;
    }
    .recordings {
      bottom: calc(54vh + 22px);
      left: 12px;
      right: 12px;
    }
    .total strong {
      font-size: 15px;
    }
    .ratio-head h1 {
      font-size: 30px;
    }
    .pictogram {
      display: none;
    }
    .group-head h1 {
      font-size: 22px;
    }
    .note {
      margin: 8px 0;
      padding: 6px 9px;
    }
    .anchorage button.row-btn {
      padding-block: 4px;
    }
    .ledger-head small {
      font-size: 10px;
    }
  }
  @media (max-width: 560px) {
    .recordings {
      gap: 2px 8px;
      padding: 6px 9px;
      font-size: 11px;
    }
    .total {
      width: 100%;
    }
    .total strong {
      display: inline;
      font-size: 12px;
      margin-right: 6px;
    }
    .run {
      padding: 0;
      border: none;
    }
    .run strong {
      display: inline;
      margin-right: 3px;
    }
    .key,
    button.row-btn,
    .ledger-head,
    .ratio-head p,
    .note {
      font-size: 12px;
    }
    .act-sheet {
      padding: 12px;
    }
    .ratio-head {
      gap: 9px;
    }
    .ratio-head h1 {
      font-size: 27px;
    }
    .ratio-head p {
      line-height: 1.3;
    }
  }
  @media (max-height: 660px) {
    .pictogram {
      display: none;
    }
    .group-head h1 {
      font-size: 20px;
    }
    .note {
      margin: 6px 0;
      padding: 4px 8px;
    }
    .act-sheet {
      overflow-y: auto;
    }
    .fleet-list {
      min-height: 68px;
    }
  }
</style>
