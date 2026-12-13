<script lang="ts">
  import { demo } from "./store.svelte";
</script>

<!-- Required source credits: always visible on screen, never closable. Links open in a new tab.
     This bar also carries the basemap credit (OpenFreeMap, OpenMapTiles, OpenStreetMap), so the
     map's own attribution control is not shown separately and cannot be covered. -->
<div class="overlay-stack">
  {#if demo.positionsWithheld}
    <p class="map-notice" role="note">
      {demo.positionsNote ||
        "Vessel positions are withheld in this public demo until redistribution rights are confirmed."}
    </p>
  {/if}
  <div class="credits" aria-label="Data source credits">
    {#if demo.synthetic}
      <strong class="synthetic">SYNTHETIC test data</strong>
      <span class="sep" aria-hidden="true">·</span>
    {/if}
    <span>
      Data:
      <a href="https://www.aishub.net" target="_blank" rel="noopener noreferrer">AISHub contributors</a>,
      <a href="https://openwaters.io" target="_blank" rel="noopener noreferrer">Open Waters AIS</a>
    </span>
    <span class="sep" aria-hidden="true">·</span>
    <span>
      Sanctions:
      <a href="https://sanctionslist.ofac.treas.gov/Home/SdnList" target="_blank" rel="noopener noreferrer"
        >OFAC SDN</a
      >
    </span>
    <span class="sep" aria-hidden="true">·</span>
    <span>
      Map:
      <a href="https://openfreemap.org" target="_blank" rel="noopener noreferrer">OpenFreeMap</a>
      <a href="https://www.openmaptiles.org/" target="_blank" rel="noopener noreferrer">© OpenMapTiles</a>
      <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener noreferrer"
        >© OpenStreetMap contributors</a
      >
    </span>
  </div>
</div>

<style>
  /* Desktop: children position themselves. Phone: one stacked column, so they never overlap. */
  .overlay-stack {
    display: contents;
  }

  .map-notice {
    position: absolute;
    top: 80px;
    left: 20px;
    z-index: 26;
    max-width: min(420px, calc(100vw - 520px));
    margin: 0;
    padding: 8px 12px;
    border-radius: 8px;
    background: rgba(251, 250, 247, 0.94);
    border: 1px solid var(--border);
    border-left: 3px solid var(--signal);
    font-size: var(--text-sm);
    line-height: 1.4;
    color: var(--ink-2);
  }

  .credits {
    position: absolute;
    left: 20px;
    bottom: 14px;
    z-index: 40;
    display: inline-flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 2px 8px;
    padding: 5px 12px;
    border-radius: 7px;
    background: rgba(251, 250, 247, 0.92);
    border: 1px solid var(--border);
    font-size: var(--text-sm);
    color: var(--ink-2);
    max-width: calc(100vw - 520px);
  }

  .credits a {
    color: var(--ink);
    text-decoration: underline;
    text-decoration-color: var(--border-strong);
    text-underline-offset: 2px;
  }

  .credits a:hover,
  .credits a:focus-visible {
    color: var(--signal);
    text-decoration-color: currentColor;
  }

  .synthetic {
    color: var(--signal);
    font-weight: 700;
    letter-spacing: 0.02em;
  }

  .sep {
    color: var(--ink-muted);
  }

  @media (max-width: 960px) {
    .overlay-stack {
      position: absolute;
      top: 66px;
      left: 12px;
      right: 12px;
      z-index: 40;
      display: flex;
      flex-direction: column-reverse;
      gap: 6px;
    }
    .map-notice {
      position: static;
      max-width: none;
      font-size: 12px;
      padding: 6px 10px;
    }
    .credits {
      position: static;
      max-width: none;
      font-size: 11px;
      padding: 3px 8px;
      gap: 0 6px;
    }
  }
  @media (min-width: 961px) and (max-width: 1100px) {
    .credits {
      font-size: 10px;
      padding-inline: 6px;
      gap: 0 4px;
    }
  }
</style>
