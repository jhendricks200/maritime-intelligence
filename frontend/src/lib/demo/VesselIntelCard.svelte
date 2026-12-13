<script lang="ts">
  import VesselSymbol from "./VesselSymbol.svelte";
  import {
    closeInvestigation,
    demo,
    openSelectedCaseFile,
    retrySelectedVessel,
    selectedVesselIndex,
    sortedFleet,
    statusFromDecision,
    stepVessel,
  } from "./store.svelte";
  import { extractVesselFacts } from "./vesselLookup";

  const opening = $derived(demo.opening);
  const vessel = $derived(demo.selectedVessel);
  const lead = $derived(
    demo.selectedLead && demo.selectedCaseId && demo.selectedLead.id === demo.selectedCaseId
      ? demo.selectedLead
      : null,
  );
  const fleet = $derived(sortedFleet());
  const index = $derived(selectedVesselIndex());
  const total = $derived(fleet.length);
  const facts = $derived(
    vessel && opening ? extractVesselFacts(vessel, lead, opening, demo.record) : null,
  );
  const isAnchored = $derived(
    facts?.navStatus?.toLowerCase() === "at anchor" ||
      Boolean(vessel?.in_cluster && !facts?.navStatus),
  );
  const statusSummary = $derived.by(() => {
    const nav = facts?.navStatus?.trim() ?? "";
    const speed = facts?.medianSpeedKn;
    if (nav.toLowerCase() === "at anchor") return "At anchor";
    if (nav) {
      const cleanNav = nav.toLowerCase().startsWith("under way")
        ? "Under way"
        : nav.charAt(0).toUpperCase() + nav.slice(1);
      return speed != null ? `${cleanNav} · ${speed.toFixed(1)} kn` : cleanNav;
    }
    if (speed != null) return `${speed.toFixed(1)} kn`;
    if (vessel?.in_cluster) return "At anchor off Sharjah";
    return null;
  });
  // The vessel type OFAC supplies. No class is inferred from length.
  const headerLabel = $derived(facts?.vesselType ?? "Vessel type not listed");
  const rulerPct = $derived(
    facts?.lengthM != null && Number.isFinite(facts.lengthM) && facts.lengthM > 0
      ? Math.min(100, Math.max(20, (facts.lengthM / 340) * 100))
      : null,
  );
  const returnToAnchorage = $derived(demo.previousView?.beat === "cluster");
  const decisionStatus = $derived(lead ? statusFromDecision(lead.decision) : null);

  let bodyEl: HTMLDivElement | null = $state(null);

  $effect(() => {
    void vessel?.listed_name;
    if (bodyEl) bodyEl.scrollTop = 0;
  });

  function returnAction() {
    if (returnToAnchorage) closeInvestigation();
    else closeInvestigation("fleet");
  }
</script>

{#if vessel && opening && facts}
  <section class="intel-sheet paper-sheet" aria-label="Vessel intelligence card">
    <nav class="card-nav" aria-label="Fleet vessel navigation">
      <div class="pager">
        <button
          type="button"
          class="nav-btn"
          disabled={index <= 0}
          onclick={() => stepVessel(-1)}
          aria-label="Previous sanctioned tanker"
        >
          ← Prev
        </button>
        <span class="counter num" aria-live="polite">
          {index >= 0 ? `${index + 1} of ${total}` : `— of ${total}`}
        </span>
        <button
          type="button"
          class="nav-btn"
          disabled={index < 0 || index >= total - 1}
          onclick={() => stepVessel(1)}
          aria-label="Next sanctioned tanker"
        >
          Next →
        </button>
      </div>

      <button
        type="button"
        class="close-btn"
        onclick={() => closeInvestigation()}
        aria-label="Close vessel intelligence card"
        title="Close (Esc)"
      >
        ×
      </button>
    </nav>

    <div class="card-body" bind:this={bodyEl}>
      <!-- A. Compact API-driven vessel class & true-to-scale length strip -->
      <div class="compact-head">
        <div class="compact-head-top">
          <div class="compact-class">
            <span class="compact-icon" aria-hidden="true">
              <VesselSymbol anchor={isAnchored} />
            </span>
            <span class="compact-class-name">{headerLabel}</span>
            {#if statusSummary}
              <span class="compact-sep" aria-hidden="true">·</span>
              <span class="compact-status num">{statusSummary}</span>
            {/if}
          </div>
          {#if facts.lengthM != null}
            <span class="compact-loa num">
              <strong>{facts.lengthM} m</strong> sent in AIS
            </span>
          {/if}
        </div>

        {#if rulerPct != null}
          <div class="compact-ruler">
            <div class="compact-ruler-rail" aria-hidden="true">
              <span
                class="compact-ruler-fill"
                class:discrepant={facts.nameDiffers}
                style:width="{rulerPct.toFixed(1)}%"
              ></span>
            </div>
            <div class="compact-ticks num" aria-hidden="true">
              <span>0 m</span>
              <span>100 m</span>
              <span>200 m</span>
              <span>300 m</span>
              <span>340 m</span>
            </div>
          </div>
        {/if}
      </div>

      <!-- B. Identity Comparison -->
      <header class="identity-head">
        <h1 class="vessel-title display" class:discrepant={facts.nameDiffers}>
          <span class="name-col">
            <span class="name-label">OFAC listing</span>
            <span class="listed-name neutral">{facts.listedName}</span>
          </span>
          <span class="name-col">
            <span class="name-label">AIS name</span>
            <span class="broadcast-name" class:differs={facts.nameDiffers} class:neutral={!facts.nameDiffers}>
              {facts.broadcastNames.length > 0 ? facts.broadcastNames.join(" · ") : "No AIS name"}
            </span>
          </span>
        </h1>

        <p class="identity-note">
          {#if facts.comparisonNote}
            {facts.comparisonNote}
          {:else if facts.nameDiffers}
            The AIS name differs from the OFAC listing. This does not show when any change happened.
          {:else}
            The AIS name matches the OFAC listing.
          {/if}
        </p>

        {#if !demo.vesselLoading && !demo.vesselError}
          <dl class="spec-grid">
            {#if facts.imo != null}
              <div class="spec-row">
                <dt>IMO</dt>
                <dd class="num">
                  {facts.imo}
                  {#if facts.imoCheckNote}
                    <small>{facts.imoCheckNote}</small>
                  {/if}
                </dd>
              </div>
            {/if}
            {#if facts.mmsi}
              <div class="spec-row">
                <dt>MMSI</dt>
                <dd class="num">{facts.mmsi}</dd>
              </div>
            {/if}
            {#if facts.listedFlag}
              <div class="spec-row">
                <dt>OFAC listed flag</dt>
                <dd>{facts.listedFlag}</dd>
              </div>
            {/if}
            {#if facts.broadcastCountryCode}
              <div class="spec-row">
                <dt>MMSI country code</dt>
                <dd class:warn={facts.flagDiffers || facts.broadcastLandlocked}>
                  {facts.broadcastCountryCode}
                  <small>First three digits of the MMSI; not a verified flag</small>
                </dd>
              </div>
            {/if}
            {#if facts.vesselType}
              <div class="spec-row">
                <dt>Vessel type (OFAC)</dt>
                <dd>{facts.vesselType}</dd>
              </div>
            {/if}
            {#if facts.lengthM != null}
              <div class="spec-row">
                <dt>Length sent in AIS</dt>
                <dd class="num">{facts.lengthM} m</dd>
              </div>
            {/if}
            {#if facts.sanctionsProgram}
              <div class="spec-row">
                <dt>Sanctions program</dt>
                <dd class="num">{facts.sanctionsProgram}</dd>
              </div>
            {/if}
          </dl>
        {/if}
      </header>

      {#if facts.anchorageNote}
        <p class="anchorage-caveat">{facts.anchorageNote}</p>
      {/if}

      {#if demo.vesselLoading}
        <section class="status-box" aria-busy="true" aria-live="polite">
          <p class="status-title">Loading verified case record</p>
          <p class="status-copy">Fetching individual AIS identity and operational evidence.</p>
        </section>
      {:else if demo.vesselError}
        <section class="status-box error" role="alert">
          <p class="status-title">Case record unavailable</p>
          <p class="status-copy">{demo.vesselError}</p>
          <button type="button" class="retry-btn" onclick={retrySelectedVessel}>
            Retry request
          </button>
        </section>
      {:else if lead}
        <!-- C. Operational Information -->
        {@const hasOps =
          facts.medianSpeedKn != null ||
          facts.navStatus !== null ||
          facts.destinations.length > 0 ||
          facts.coordinates !== null ||
          facts.positionCount != null ||
          facts.spanHours !== null ||
          facts.recordingWindows !== null ||
          facts.anchorageLabel !== null}
        {#if hasOps}
          <section class="ops-section" aria-label="Operational observations">
            <h2 class="section-label">Operational observations</h2>
            <dl class="metrics-grid">
              {#if facts.medianSpeedKn != null}
                <div class="metric">
                  <dt>Median reported speed</dt>
                  <dd class="num">{facts.medianSpeedKn.toFixed(1)} kn</dd>
                </div>
              {/if}
              {#if facts.positionCount != null}
                <div class="metric">
                  <dt>AIS positions</dt>
                  <dd class="num">{facts.positionCount}</dd>
                </div>
              {/if}
              {#if facts.spanHours}
                <div class="metric">
                  <dt>First to last fix</dt>
                  <dd class="num">{facts.spanHours}</dd>
                </div>
              {/if}
              {#if facts.recordingWindows}
                <div class="metric wide">
                  <dt>Recording windows (feed uptime)</dt>
                  <dd class="num">{facts.recordingWindows}</dd>
                </div>
              {/if}
              {#if facts.navStatus}
                <div class="metric wide">
                  <dt>Reported navigation status</dt>
                  <dd class="cap">{facts.navStatus}</dd>
                </div>
              {/if}
              {#if facts.destinations.length > 0}
                <div class="metric wide">
                  <dt>Reported destination</dt>
                  <dd>{facts.destinations.join(", ")}</dd>
                </div>
              {/if}
              {#if facts.coordinates}
                <div class="metric wide">
                  <dt>Recorded position</dt>
                  <dd class="num">{facts.coordinates}</dd>
                </div>
              {/if}
              {#if facts.anchorageLabel}
                <div class="metric wide">
                  <dt>Anchorage group</dt>
                  <dd>{facts.anchorageLabel}</dd>
                </div>
              {/if}
            </dl>
          </section>
        {/if}

        <!-- D. Evidence Summary -->
        <section class="evidence-section" aria-label="Evidence summary">
          <div class="ev-head">
            <h2 class="section-label">Evidence summary</h2>
            <span class="author-note">
              {facts.author === "ai" ? "AI-generated case file" : "Template-generated case file"}
            </span>
          </div>

          {#if facts.observedSentences.length > 0}
            <div class="ev-group">
              <h3>What was observed</h3>
              {#each facts.observedSentences as text}
                <p>{text}</p>
              {/each}
            </div>
          {/if}

          {#if facts.listingSentences.length > 0}
            <div class="ev-group">
              <h3>
                {facts.hasListingDiscrepancy
                  ? "What differs from the sanctions listing"
                  : "Sanctions listing comparison"}
              </h3>
              {#each facts.listingSentences as text}
                <p>{text}</p>
              {/each}
            </div>
          {/if}

          {#if facts.limitSentences.length > 0}
            <div class="ev-group limits">
              <h3>What this evidence cannot establish</h3>
              {#each facts.limitSentences as text}
                <p>{text}</p>
              {/each}
            </div>
          {/if}

          {#if decisionStatus && decisionStatus !== "Open lead"}
            <p class="decision-note">
              {demo.reviewMode === "practice" ? "Practice review status" : "Current review status"}:
              <strong>{decisionStatus}</strong>
            </p>
          {/if}
        </section>
      {/if}
    </div>

    <!-- E. Actions -->
    <footer class="card-actions">
      <button
        type="button"
        class="primary-cta"
        disabled={demo.vesselLoading || Boolean(demo.vesselError) || !lead}
        onclick={openSelectedCaseFile}
      >
        <span>Open case file</span>
        <span aria-hidden="true">→</span>
      </button>

      <button type="button" class="secondary-cta" onclick={returnAction}>
        {returnToAnchorage ? "Return to anchorage" : "Return to fleet"}
      </button>
    </footer>
  </section>
{/if}

<style>
  .intel-sheet {
    position: absolute;
    top: 20px;
    right: 20px;
    bottom: 20px;
    width: 444px;
    max-width: calc(100vw - 24px);
    z-index: 30;
    border-radius: var(--radius-lg);
    overflow: hidden;
    display: flex;
    flex-direction: column;
    animation: sheetIn 220ms var(--ease-out);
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

  .card-nav {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    padding: 10px 14px 10px 16px;
    background: var(--paper-solid);
    border-bottom: 1px solid var(--border);
    flex-shrink: 0;
  }

  .pager {
    display: inline-flex;
    align-items: center;
    gap: 8px;
  }

  .nav-btn {
    padding: 5px 10px;
    font-size: var(--text-sm);
    font-weight: 600;
    color: var(--ink);
    background: var(--paper-tint);
    border-color: var(--border);
    border-radius: 7px;
  }

  .nav-btn:hover:not(:disabled) {
    background: var(--paper-hover);
    border-color: var(--border-strong);
  }

  .nav-btn:active:not(:disabled),
  .close-btn:active:not(:disabled),
  .primary-cta:active:not(:disabled),
  .secondary-cta:active:not(:disabled),
  .retry-btn:active:not(:disabled) {
    transform: scale(0.97);
  }

  .counter {
    font-size: var(--text-sm);
    font-weight: 600;
    color: var(--ink-2);
    min-width: 58px;
    text-align: center;
  }

  .close-btn {
    width: 30px;
    height: 30px;
    border-radius: 7px;
    font-size: 18px;
    line-height: 1;
    display: grid;
    place-items: center;
    color: var(--ink-2);
    border-color: transparent;
  }

  .close-btn:hover {
    background: var(--paper-hover);
    border-color: var(--border);
    color: var(--ink);
  }

  .card-body {
    flex: 1;
    min-height: 0;
    overflow-y: auto;
    padding: 0 22px 16px;
    display: flex;
    flex-direction: column;
    gap: 13px;
  }

  .compact-head {
    margin: 0 -22px;
    padding: 13px 22px 11px;
    background: #f6f4ee;
    border-bottom: 1px solid var(--border);
    flex-shrink: 0;
    display: flex;
    flex-direction: column;
    gap: 9px;
  }

  .compact-head-top {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    flex-wrap: wrap;
  }

  .compact-class {
    display: inline-flex;
    align-items: center;
    gap: 7px;
    font-size: var(--text-sm);
    color: var(--ink-2);
    min-width: 0;
  }

  .compact-icon {
    width: 16px;
    height: 16px;
    display: inline-flex;
    color: #162f45;
    flex-shrink: 0;
  }

  .compact-class-name {
    font-weight: 700;
    color: var(--ink);
  }

  .compact-sep {
    color: var(--ink-muted);
  }

  .compact-status {
    color: var(--ink-2);
  }

  .compact-loa {
    font-size: 12px;
    color: var(--ink-muted);
    white-space: nowrap;
  }

  .compact-loa strong {
    font-size: 14px;
    font-weight: 700;
    color: var(--ink);
  }

  .compact-ruler {
    display: flex;
    flex-direction: column;
    gap: 4px;
  }

  .compact-ruler-rail {
    position: relative;
    height: 8px;
    border-radius: 99px;
    background: rgba(17, 22, 29, 0.09);
    overflow: hidden;
  }

  .compact-ruler-fill {
    position: absolute;
    left: 0;
    top: 0;
    bottom: 0;
    border-radius: 99px;
    background: #162f45;
    transition: width 260ms var(--ease-out);
  }

  .compact-ruler-fill.discrepant {
    background: var(--signal);
  }

  .compact-ticks {
    display: flex;
    justify-content: space-between;
    font-size: 10.5px;
    color: var(--ink-muted);
    line-height: 1.1;
  }

  .identity-head {
    display: flex;
    flex-direction: column;
    gap: 6px;
  }

  .vessel-title {
    margin: 0;
    font-size: clamp(20px, 4.2vw, 25px);
    font-weight: 700;
    line-height: 1.12;
    display: grid;
    grid-template-columns: 1fr 1fr;
    gap: 6px 12px;
    overflow-wrap: anywhere;
  }

  .name-col {
    display: flex;
    flex-direction: column;
    gap: 3px;
    min-width: 0;
  }

  .name-label {
    font-family: var(--font-ui, inherit);
    font-size: 12px;
    font-weight: 600;
    color: var(--ink-muted);
    letter-spacing: 0.02em;
  }

  .broadcast-name.differs {
    color: var(--signal);
  }

  .listed-name.neutral,
  .broadcast-name.neutral {
    color: var(--ink);
  }

  .identity-note {
    margin: 0;
    font-size: var(--text-sm);
    color: var(--ink-2);
  }

  .spec-grid {
    margin: 6px 0 0;
    border-top: 1px solid var(--border);
    display: flex;
    flex-direction: column;
  }

  .spec-row {
    display: grid;
    grid-template-columns: 148px 1fr;
    gap: 10px;
    padding: 5.5px 0;
    border-bottom: 1px solid var(--border);
    font-size: var(--text-sm);
    line-height: 1.38;
  }

  .spec-row dt {
    color: var(--ink-muted);
    font-weight: 500;
  }

  .spec-row dd {
    margin: 0;
    color: var(--ink);
    font-weight: 600;
    overflow-wrap: anywhere;
  }

  .spec-row dd.warn {
    color: var(--signal);
  }

  .spec-row dd small {
    display: block;
    font-weight: 400;
    font-size: 11.5px;
    color: var(--ink-muted);
    margin-top: 1px;
  }

  .status-box {
    padding: 14px 16px;
    border-radius: var(--radius);
    background: var(--paper-tint);
    border: 1px solid var(--border);
    display: flex;
    flex-direction: column;
    gap: 6px;
  }

  .status-box.error {
    background: var(--signal-soft);
    border-color: var(--signal-line);
  }

  .status-title {
    margin: 0;
    font-size: var(--text-sm);
    font-weight: 700;
    color: var(--ink);
  }

  .status-box.error .status-title {
    color: var(--signal);
  }

  .status-copy {
    margin: 0;
    font-size: var(--text-sm);
    color: var(--ink-2);
    line-height: 1.45;
  }

  .retry-btn {
    align-self: flex-start;
    margin-top: 4px;
    padding: 6px 12px;
    font-size: var(--text-sm);
    font-weight: 600;
    background: var(--paper-solid);
    border-color: var(--signal-line);
    color: var(--signal);
  }

  .section-label {
    margin: 0;
    font-size: 12px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.05em;
    color: var(--ink-muted);
  }

  .ops-section {
    display: flex;
    flex-direction: column;
    gap: 8px;
  }

  .metrics-grid {
    margin: 0;
    padding: 10px 0;
    border-top: 1px solid var(--border);
    border-bottom: 1px solid var(--border);
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 10px 14px;
  }

  .metric {
    display: flex;
    flex-direction: column-reverse;
    gap: 2px;
    min-width: 0;
  }

  .metric.wide {
    grid-column: span 2;
  }

  .metric dt {
    font-size: 12px;
    color: var(--ink-muted);
  }

  .metric dd {
    margin: 0;
    font-size: 15px;
    font-weight: 700;
    color: var(--ink);
    overflow-wrap: anywhere;
  }

  .metric dd.cap::first-letter {
    text-transform: uppercase;
  }

  .anchorage-caveat {
    margin: 0;
    border-left: 3px solid var(--slate);
    background: var(--paper-tint);
    padding: 9px 12px;
    font-size: var(--text-sm);
    line-height: 1.45;
    color: var(--ink-2);
  }

  .evidence-section {
    display: flex;
    flex-direction: column;
    gap: 12px;
  }

  .ev-head {
    display: flex;
    align-items: baseline;
    justify-content: space-between;
    gap: 8px;
    flex-wrap: wrap;
  }

  .author-note {
    font-size: 12px;
    color: var(--ink-muted);
  }

  .ev-group {
    display: flex;
    flex-direction: column;
    gap: 5px;
  }

  .ev-group h3 {
    margin: 0;
    font-size: var(--text-sm);
    font-weight: 700;
    color: var(--ink);
  }

  .ev-group p {
    margin: 0;
    font-size: var(--text-sm);
    line-height: 1.5;
    color: var(--ink-2);
  }

  .ev-group.limits {
    padding-left: 11px;
    border-left: 2px solid var(--slate);
  }

  .decision-note {
    margin: 0;
    font-size: var(--text-sm);
    color: var(--ink-2);
  }

  .card-actions {
    padding: 12px 18px 16px;
    border-top: 1px solid var(--border);
    background: var(--paper-solid);
    display: grid;
    grid-template-columns: 1fr auto;
    gap: 8px;
    flex-shrink: 0;
  }

  .primary-cta {
    padding: 11px 16px;
    border-radius: var(--radius);
    background-color: var(--signal);
    border-color: var(--signal);
    color: var(--paper-solid);
    font-size: var(--text-body);
    font-weight: 600;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
  }

  .primary-cta:hover:not(:disabled) {
    background-color: var(--signal-hover);
    border-color: var(--signal-hover);
    color: var(--paper-solid);
  }

  .secondary-cta {
    padding: 11px 14px;
    border-radius: var(--radius);
    background-color: var(--paper-tint);
    border-color: var(--border-strong);
    color: var(--ink);
    font-size: var(--text-sm);
    font-weight: 600;
    white-space: nowrap;
  }

  .secondary-cta:hover:not(:disabled) {
    background-color: var(--paper-hover);
    border-color: var(--ink);
  }

  @media (max-width: 960px) {
    .intel-sheet {
      top: auto;
      right: 12px;
      left: 12px;
      bottom: 12px;
      width: auto;
      height: 60vh;
    }

    .card-body {
      padding: 0 16px 14px;
      gap: 12px;
    }

    .spec-row {
      grid-template-columns: 128px 1fr;
    }

    .card-actions {
      padding: 9px 14px 11px;
      grid-template-columns: 1fr auto;
    }

    .primary-cta,
    .secondary-cta {
      padding: 9px 12px;
    }
  }

  @media (max-width: 520px) {
    .intel-sheet {
      height: 62vh;
    }

    .nav-btn {
      padding: 5px 8px;
      font-size: 12px;
    }
  }

  @media (max-width: 370px) {
    .card-actions {
      grid-template-columns: 1fr;
    }
  }
</style>
