<script lang="ts">
  import VesselSymbol from "./VesselSymbol.svelte";
  import {
    activeTrack,
    demo,
    fmtTime,
    isInsideGap,
    stopPlayback,
    togglePlayback,
    trackBounds,
  } from "./store.svelte";

  const o = $derived(demo.opening);
  const track = $derived(activeTrack());
  const range = $derived(trackBounds());
  const span = $derived(Math.max(1, range[1] - range[0]));
  const pct = (t: number) => Math.max(0, Math.min(100, ((t - range[0]) / span) * 100));

  /**
   * Build strictly disjoint heard intervals between signal gaps so the timeline
   * mirrors the map: heard segments in vermilion, gaps strictly empty/hatched.
   */
  const heardSegments = $derived.by(() => {
    const pts = track?.points ?? [];
    const gaps = track?.gaps ?? [];
    if (!pts.length) return [];
    const segs: [number, number][] = [];
    let segStart = pts[0][2];
    let prev = pts[0][2];
    for (let i = 1; i < pts.length; i++) {
      const t = pts[i][2];
      if (gaps.some(([a, b]) => a === prev && b === t)) {
        segs.push([segStart, prev]);
        segStart = t;
      }
      prev = t;
    }
    segs.push([segStart, prev]);
    return segs;
  });

  const gaps = $derived(track?.gaps ?? []);
  const otherListedCount = $derived((o?.fleet ?? []).filter((s) => !s.focus && !s.in_cluster).length);
  const inGap = $derived(isInsideGap(demo.playhead));

  function seekFromEvent(e: MouseEvent) {
    stopPlayback();
    const rect = (e.currentTarget as HTMLElement).getBoundingClientRect();
    const frac = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    demo.playhead = range[0] + frac * span;
  }

  /**
   * Native slider keys. Arrows move to the previous or next recorded fix, PageUp and
   * PageDown move a tenth of the replay, Home and End jump to the ends. The event is
   * consumed here so the app's story shortcuts (arrows, digits, Space) do not also run.
   */
  function onSliderKey(e: KeyboardEvent) {
    const times = (track?.points ?? []).map((p) => p[2]);
    const now = demo.playhead;
    let next: number | null = null;
    switch (e.key) {
      case "ArrowRight":
      case "ArrowUp":
        next = times.find((t) => t > now + 1e-6) ?? range[1];
        break;
      case "ArrowLeft":
      case "ArrowDown": {
        const earlier = times.filter((t) => t < now - 1e-6);
        next = earlier.length ? earlier[earlier.length - 1] : range[0];
        break;
      }
      case "PageUp":
        next = now + span / 10;
        break;
      case "PageDown":
        next = now - span / 10;
        break;
      case "Home":
        next = range[0];
        break;
      case "End":
        next = range[1];
        break;
      default:
        return;
    }
    e.preventDefault();
    e.stopPropagation();
    stopPlayback();
    demo.playhead = Math.max(range[0], Math.min(range[1], next));
  }
</script>

{#if track && track.points.length > 0}
  <div class="timeline-shell">
    <div
      class="legend-strip paper-sheet"
      title="Only a vessel with supported track data replays. Other positions were recorded at different times."
    >
      <span class="num">
        <i class="dot signal"></i>{track.broadcastName}{#if track.imo != null} (IMO {track.imo}){/if}
      </span>
      {#if otherListedCount > 0}
        <span class="num"><i class="key"><VesselSymbol /></i>Other listed ({otherListedCount})</span>
      {/if}
      {#if o?.cluster}
        <span class="num"><i class="key"><VesselSymbol anchor /></i>Listed at anchor ({o.cluster.ships})</span>
      {/if}
      {#if gaps.length}
        <span><i class="ring-gap"></i>Signal gap</span>
      {/if}
    </div>

    <div class="timeline-bar paper-sheet">
      <button
        type="button"
        class="play-btn"
        onclick={togglePlayback}
        aria-label={demo.playing ? "Pause transit replay" : "Play transit replay"}
      >
        {demo.playing ? "⏸" : "▶"}
      </button>

      <div class="track-col">
        <div class="track-meta">
          <span class="ship-lbl">{track.broadcastName} AIS signal</span>
          {#if inGap}
            <span class="gap-status">No signal (gap)</span>
          {:else}
            <span class="now-lbl num">{fmtTime(demo.playhead)}</span>
          {/if}
        </div>

        <div
          class="track-rail"
          role="slider"
          tabindex="0"
          aria-label="AIS signal timeline"
          aria-valuemin={Math.round(range[0])}
          aria-valuemax={Math.round(range[1])}
          aria-valuenow={Math.round(demo.playhead)}
          aria-valuetext={inGap ? `${fmtTime(demo.playhead)}, no signal` : fmtTime(demo.playhead)}
          onclick={seekFromEvent}
          onkeydown={onSliderKey}
        >
          {#each gaps as [a, b]}
            <div
              class="gap-void"
              style:left="{pct(a)}%"
              style:width="{Math.max(1.5, pct(b) - pct(a))}%"
              title="Signal gap: no AIS fixes received, path never interpolated"
            ></div>
          {/each}

          {#each heardSegments as [a, b]}
            <div
              class="heard-seg"
              style:left="{pct(a)}%"
              style:width="{Math.max(1.2, pct(b) - pct(a))}%"
            ></div>
          {/each}

          <div class="playhead" class:in-gap={inGap} style:left="{pct(demo.playhead)}%"></div>
        </div>

        <div class="ticks num">
          <span>{fmtTime(range[0])}</span>
          <span>
            {gaps.length === 0
              ? "No gaps in this track"
              : `${gaps.length} signal gap${gaps.length === 1 ? "" : "s"} unbridged`}
          </span>
          <span>{fmtTime(range[1])}</span>
        </div>
      </div>
    </div>
  </div>
{/if}

<style>
  .timeline-shell {
    position: absolute;
    left: 20px;
    right: 488px;
    bottom: 70px;
    z-index: 25;
    display: flex;
    flex-direction: column;
    gap: 8px;
    pointer-events: none;
  }

  .legend-strip {
    align-self: flex-start;
    pointer-events: auto;
    display: inline-flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 16px;
    padding: 6px 14px;
    border-radius: 8px;
    font-size: var(--text-sm);
    color: var(--ink-2);
  }

  .legend-strip > span {
    display: inline-flex;
    align-items: center;
    gap: 7px;
  }

  .dot {
    width: 9px;
    height: 9px;
    border-radius: 50%;
    display: inline-block;
  }

  .dot.signal {
    background: var(--signal);
  }

  .key {
    width: 16px;
    height: 16px;
    color: #142f47;
  }

  .ring-gap {
    width: 10px;
    height: 10px;
    border-radius: 50%;
    border: 2px solid var(--signal);
    background: var(--paper-solid);
    display: inline-block;
  }

  .timeline-bar {
    pointer-events: auto;
    padding: 12px 16px;
    border-radius: var(--radius);
    display: flex;
    align-items: center;
    gap: 14px;
  }

  button.play-btn {
    width: 40px;
    height: 40px;
    border-radius: 50%;
    background-color: var(--ink);
    border-color: var(--ink);
    color: var(--paper-solid);
    font-size: 13px;
    font-weight: 700;
    flex-shrink: 0;
    display: grid;
    place-items: center;
  }

  button.play-btn:hover {
    background-color: var(--signal);
    border-color: var(--signal);
    color: var(--paper-solid);
  }

  .track-col {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 6px;
  }

  .track-meta {
    display: flex;
    justify-content: space-between;
    align-items: center;
    font-size: var(--text-sm);
  }

  .ship-lbl {
    color: var(--ink);
    font-weight: 600;
  }

  .now-lbl {
    color: var(--ink-2);
    font-weight: 600;
  }

  .gap-status {
    color: var(--signal);
    font-weight: 600;
  }

  .track-rail {
    position: relative;
    height: 14px;
    border-radius: 4px;
    background: var(--paper-tint);
    border: 1px solid var(--border);
    cursor: pointer;
  }

  .gap-void {
    position: absolute;
    top: 1px;
    bottom: 1px;
    background: var(--gap-hatch);
    border-left: 1px dashed rgba(214, 48, 29, 0.55);
    border-right: 1px dashed rgba(214, 48, 29, 0.55);
  }

  .heard-seg {
    position: absolute;
    top: 4px;
    height: 4px;
    border-radius: 2px;
    background: var(--signal);
  }

  .playhead {
    position: absolute;
    top: -4px;
    bottom: -4px;
    width: 2.5px;
    border-radius: 2px;
    background: var(--ink);
    transform: translateX(-50%);
    pointer-events: none;
  }

  .playhead.in-gap {
    background: var(--signal);
  }

  .ticks {
    display: flex;
    justify-content: space-between;
    font-size: var(--text-sm);
    color: var(--ink-muted);
  }

  @media (max-width: 960px) {
    .timeline-shell {
      display: none;
    }
  }
</style>
