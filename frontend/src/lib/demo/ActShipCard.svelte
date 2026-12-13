<script lang="ts">
  import HullIllustration from "./HullIllustration.svelte";
  import { demo, setBeat, stopAutoDemo } from "./store.svelte";

  const o = $derived(demo.opening);
  const id = $derived(o?.identity);
  const stats = $derived(o?.stats);
  const lead = $derived(demo.openingLead);
  const focusLengthM = $derived(lead?.ships?.A?.length_m ?? null);
  // The vessel type OFAC lists, not a class guessed from length.
  const vesselType = $derived(lead?.listing?.vessel_type ?? id?.ofac?.vessel_type ?? null);
  const comparison = $derived(lead?.comparison ?? id?.comparison ?? null);
  const differs = $derived(comparison?.name_differs ?? id?.name_differs ?? true);
  const mmsiCountry = $derived(id?.mmsi_country ?? id?.broadcast_flag ?? null);
  const span = $derived(stats?.span_hours ?? stats?.heard_hours ?? null);

  const day = new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", timeZone: "UTC" });
  const replayDates = $derived.by(() => {
    const runs = stats?.recording_runs ?? [];
    if (!runs.length) return null;
    const from = new Date(runs[0].from);
    const to = new Date(runs[runs.length - 1].to);
    if (Number.isNaN(from.getTime()) || Number.isNaN(to.getTime())) return null;
    return `${day.format(from)} – ${day.format(to)}, ${to.getUTCFullYear()}`;
  });

  function goFleet() {
    if (demo.autoDemo) stopAutoDemo();
    setBeat("fleet");
  }
</script>

{#if o && id}
  <section class="act-sheet paper-sheet" aria-label="The ship">
    <p class="replay num">
      <span class="replay-tag">Replay</span>
      {#if replayDates}<span>{replayDates}</span>{/if}
      {#if stats}<span>· {stats.recording_runs.length} recording windows, {stats.hours} h</span>{/if}
    </p>

    <!-- The finding first: the two names side by side, then the permanent hull number. -->
    <header class="identity-head">
      <dl class="names">
        <div>
          <dt>OFAC listing</dt>
          <dd class="display listed-name">{id.listed_name}</dd>
        </div>
        <div>
          <dt>AIS name</dt>
          <dd class="display broadcast-name" class:differs>{id.broadcast_name}</dd>
        </div>
      </dl>
      <p class="imo num"><strong>IMO {id.imo}</strong> · permanent hull number, the same in both</p>
      {#if comparison?.note}
        <p class="comparison-note">{comparison.note}</p>
      {/if}
      <p class="identity-meta num">
        {#if id.ofac?.program}Sanctions program: {id.ofac.program}{/if}{#if id.listed_flag} · OFAC listed flag: {id.listed_flag}{/if}{#if mmsiCountry} · MMSI country code: {mmsiCountry}{/if}
      </p>
    </header>

    <dl class="metrics-row">
      <div class="metric">
        <dt>Positions heard</dt>
        <dd class="num">{stats?.fixes ?? o.track.points.length}</dd>
      </div>
      <div class="metric">
        <dt>First to last fix</dt>
        <dd class="num">{span != null && (stats?.fixes ?? 0) > 1 ? `${span.toFixed(1)} h` : "n/a"}</dd>
      </div>
      <div class="metric">
        <dt>Median reported speed</dt>
        <dd class="num">{stats?.speed_kn != null ? `${stats.speed_kn.toFixed(1)} kn` : "n/a"}</dd>
      </div>
    </dl>

    <p class="honest-copy">
      A ship near the Strait of Hormuz sent IMO <span class="num">{id.imo}</span>, which OFAC lists as
      <strong>{id.listed_name}</strong>, with the AIS name <strong>{id.broadcast_name}</strong>.
      {#if differs}
        A name that differs from the OFAC listing is not proof of wrongdoing by itself.
      {:else}
        The names match; the case rests on the listed IMO number being heard here.
      {/if}
    </p>

    <HullIllustration
      animateIntro={true}
      vesselKey={id.listed_name}
      classLabel={vesselType}
      lengthM={focusLengthM}
      caption="Illustration, not this vessel. Names can change; the IMO stays with the hull."
    />

    <div class="cta-dock">
      <button type="button" class="next-cta" onclick={goFleet}>
        <span>See all {o.stats.listed_heard} listed tankers</span>
        <span aria-hidden="true">→</span>
      </button>
    </div>
  </section>
{/if}

<style>
  .act-sheet {
    position: absolute;
    top: 20px;
    right: 20px;
    width: 444px;
    max-width: calc(100vw - 24px);
    max-height: calc(100vh - 40px);
    overflow-y: auto;
    z-index: 30;
    border-radius: var(--radius-lg);
    padding: 16px 22px 0;
    display: flex;
    flex-direction: column;
    gap: 14px;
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

  .replay {
    margin: 0;
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px;
    font-size: var(--text-sm);
    color: var(--ink-muted);
  }

  .replay-tag {
    font-weight: 700;
    letter-spacing: 0.04em;
    text-transform: uppercase;
    font-size: 11px;
    color: var(--paper-solid);
    background: var(--slate);
    border-radius: 3px;
    padding: 2px 6px;
  }

  .identity-head {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }

  .names {
    margin: 0;
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 12px;
  }

  .names dt {
    font-size: var(--text-sm);
    color: var(--ink-muted);
    font-weight: 600;
  }

  .names dd {
    margin: 2px 0 0;
    font-size: clamp(21px, 5.2vw, 28px);
    font-weight: 700;
    line-height: 1.1;
    overflow-wrap: anywhere;
  }

  .listed-name {
    color: var(--ink);
  }

  .broadcast-name.differs {
    color: var(--signal);
  }

  .imo {
    margin: 0;
    font-size: var(--text-body);
    color: var(--ink-2);
  }

  .imo strong {
    color: var(--ink);
  }

  .comparison-note {
    margin: 0;
    font-size: var(--text-sm);
    line-height: 1.45;
    color: var(--ink-2);
    border-left: 3px solid var(--slate);
    background: var(--paper-tint);
    padding: 7px 10px;
  }

  .identity-meta {
    margin: 0;
    font-size: var(--text-sm);
    color: var(--ink-2);
    line-height: 1.45;
  }

  .metrics-row {
    margin: 0;
    padding: 10px 0;
    border-top: 1px solid var(--border);
    border-bottom: 1px solid var(--border);
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 12px;
  }

  .metric {
    display: flex;
    flex-direction: column-reverse;
    gap: 2px;
  }

  .metric dt {
    font-size: var(--text-sm);
    color: var(--ink-muted);
  }

  .metric dd {
    margin: 0;
    font-size: var(--text-sub);
    font-weight: 700;
    color: var(--ink);
  }

  .honest-copy {
    margin: 0;
    font-size: var(--text-body);
    line-height: 1.55;
    color: var(--ink-2);
  }

  .honest-copy strong {
    color: var(--ink);
    font-weight: 600;
  }

  /* The action stays reachable however far the sheet scrolls. */
  .cta-dock {
    position: sticky;
    bottom: 0;
    margin: 0 -22px;
    padding: 10px 22px 16px;
    background: linear-gradient(to bottom, transparent, var(--paper-solid) 30%);
  }

  button.next-cta {
    width: 100%;
    padding: 12px 16px;
    border-radius: var(--radius);
    background-color: var(--signal);
    border-color: var(--signal);
    color: var(--paper-solid);
    font-size: var(--text-body);
    font-weight: 600;
    display: flex;
    align-items: center;
    justify-content: space-between;
  }

  button.next-cta:hover {
    background-color: var(--signal-hover);
    border-color: var(--signal-hover);
    color: var(--paper-solid);
    transform: translateY(-1px);
  }

  button.next-cta:active:not(:disabled) {
    transform: scale(0.985);
  }

  @media (max-width: 960px) {
    .act-sheet {
      top: auto;
      right: 12px;
      left: 12px;
      bottom: 12px;
      width: auto;
      max-height: 54vh;
      padding: 12px 16px 0;
      gap: 10px;
    }
    .cta-dock {
      margin: 0 -16px;
      padding: 8px 16px 12px;
    }
  }
  @media (max-width: 960px) and (max-height: 720px) {
    .act-sheet {
      max-height: 45vh;
    }
    .names dd {
      font-size: 22px;
    }
  }
</style>
