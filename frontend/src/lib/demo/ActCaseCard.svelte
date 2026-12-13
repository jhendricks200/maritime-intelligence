<script lang="ts">
  import {
    activeCaseLead,
    backToVesselCard,
    closeInvestigation,
    demo,
    selectedVesselIndex,
    sortedFleet,
    statusFromDecision,
    stopAutoDemo,
    submitDecision,
    type CaseSentence,
  } from "./store.svelte";
  import { formatCaseTitle, formatRowValue } from "./vesselLookup";

  const d = $derived(activeCaseLead());
  const o = $derived(demo.opening);
  const vessel = $derived(demo.selectedVessel);
  const fleetTotal = $derived(sortedFleet().length);
  const vesselIdx = $derived(selectedVesselIndex());
  const status = $derived(statusFromDecision(d?.decision ?? null));
  const anchorageCaveat = $derived(
    vessel?.in_cluster && o?.cluster?.note ? o.cluster.note : null,
  );
  const hasLimitsSentence = $derived(
    d?.sentences.some((s) => s.source.kind === "note") ?? false,
  );

  let restoredCuts = $state<Set<number>>(new Set());
  let now = $state(Date.now());

  $effect(() => {
    void d?.id;
    restoredCuts = new Set();
  });

  function followEvidence(panel: HTMLElement) {
    if (!demo.autoDemo) return;
    const frame = requestAnimationFrame(() => {
      panel.closest("li")?.scrollIntoView({
        block: "start",
        behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches
          ? "instant"
          : "smooth",
      });
    });
    return { destroy: () => cancelAnimationFrame(frame) };
  }

  $effect(() => {
    const id = setInterval(() => (now = Date.now()), 250);
    return () => clearInterval(id);
  });

  function toggleSentence(id: string) {
    if (demo.autoDemo) stopAutoDemo();
    demo.selectedSentenceId = demo.selectedSentenceId === id ? null : id;
  }

  function evidenceRows(s: CaseSentence): [string, string][] {
    if (s.source.rows && s.source.rows.length > 0) {
      return s.source.rows.map(([k, v]) => [k, formatRowValue(v)]);
    }
    if (s.source.kind === "note" && d?.contrary?.length) {
      return d.contrary.map((c, idx) => [`Limit ${idx + 1}`, c]);
    }
    return [];
  }

  function toggleCutRestore(idx: number) {
    const next = new Set(restoredCuts);
    if (next.has(idx)) next.delete(idx);
    else next.add(idx);
    restoredCuts = next;
  }

  const showUndoToast = $derived(
    d !== null &&
      demo.undoCaseId === d.id &&
      demo.undoUntil > now &&
      status !== "Open lead",
  );

  const practice = $derived(demo.reviewMode === "practice");
  const comparisonNote = $derived(d?.comparison?.note ?? null);

  // Review controls wait until the reader asks for them, so the evidence gets the room.
  let reviewOpen = $state(false);
  $effect(() => {
    void d?.id;
    reviewOpen = false;
  });
  const showReview = $derived(reviewOpen || status !== "Open lead");

  function isUrl(v: string): boolean {
    return /^https?:\/\/\S+$/.test(v.trim());
  }
</script>

{#if d}
  <aside class="case-sheet paper-sheet" aria-label="Case file">
    {#if vessel}
      <nav class="case-nav" aria-label="Vessel case navigation">
        <button type="button" class="nav-back" onclick={backToVesselCard}>
          ← Vessel card
        </button>
        <span class="nav-index num">
          {vesselIdx >= 0 ? `${vesselIdx + 1} of ${fleetTotal}` : d.id}
        </span>
        <button
          type="button"
          class="nav-close"
          onclick={() => closeInvestigation()}
          aria-label="Close case file"
          title="Close (Esc)"
        >
          ×
        </button>
      </nav>
    {/if}

    <!-- Subtle vermilion cutaway keel strip blended into paper (hidden on phones) -->
    <div class="keel-strip" aria-hidden="true">
      <img src="/assets/demo/vlcc_hull_xray.jpg" alt="" class="keel-img" />
    </div>

    <header class="case-head">
      <h1 class="case-title display">
        {formatCaseTitle(d)}
      </h1>
      <p class="case-sub">
        <span class="author-tag">
          {d.author === "ai" ? "AI-generated case file" : "Template-generated case file"}
        </span>
        {#if d.synthetic}<span class="synthetic-tag"> · SYNTHETIC test data</span>{/if}
        <span class="case-hint"> · Select a sentence to see its source record.</span>
      </p>
    </header>

    <div class="sentences-scroll">
      {#if comparisonNote}
        <p class="comparison-note">{comparisonNote}</p>
      {/if}
      {#if anchorageCaveat}
        <p class="anchorage-caveat">{anchorageCaveat}</p>
      {/if}

      <ol class="sentences">
        {#each d.sentences as s (s.id)}
          {@const isOpen = demo.selectedSentenceId === s.id}
          {@const isLimits = s.source.kind === "note"}
          {@const rows = evidenceRows(s)}
          <li class="claim-item" class:open={isOpen} class:limits={isLimits}>
            <button
              type="button"
              class="claim-btn"
              aria-expanded={isOpen}
              onclick={() => toggleSentence(s.id)}
            >
              <span class="claim-text">{s.text}</span>
              <span class="claim-meta">
                <span class="source-name" class:muted={isLimits}>{s.source.label}</span>
                <span class="toggle-word">{isOpen ? "Hide source details" : "Source details"}</span>
              </span>
            </button>

            {#if isOpen}
              <div class="evidence-panel" use:followEvidence>
                <dl class="ev-list">
                  {#each rows as [k, v]}
                    <div class="ev-row">
                      <dt>{k}</dt>
                      <dd class="num">
                        {#if isUrl(v)}
                          <a href={v.trim()} target="_blank" rel="noopener noreferrer">{v}</a>
                        {:else}
                          {v}
                        {/if}
                      </dd>
                    </div>
                  {/each}
                  <div class="ev-row basis">
                    <dt>Basis</dt>
                    <dd>{s.source.detail}</dd>
                  </div>
                </dl>
              </div>
            {/if}
          </li>
        {/each}
      </ol>

      {#if !hasLimitsSentence && d.contrary && d.contrary.length > 0}
        <section class="contrary-section" aria-label="Contrary evidence and limits">
          <h2 class="contrary-title">Contrary evidence &amp; limits</h2>
          <ul class="contrary-list">
            {#each d.contrary as note}
              <li>{note}</li>
            {/each}
          </ul>
        </section>
      {/if}

      {#if d.checker_cuts && d.checker_cuts.length > 0}
        <section class="checker-section" aria-label="Removed unsupported claims">
          <h2 class="checker-title">
            Removed unsupported claims ({d.checker_cuts.filter((_, idx) => !restoredCuts.has(idx)).length})
          </h2>
          {#each d.checker_cuts as cut, idx (cut.text)}
            <div class="cut-item">
              <p class="cut-text" class:restored={restoredCuts.has(idx)}>{cut.text}</p>
              <div class="cut-foot">
                <span class="cut-why">{cut.reason}</span>
                <button type="button" class="cut-btn" onclick={() => toggleCutRestore(idx)}>
                  {restoredCuts.has(idx) ? "Remove" : "Restore"}
                </button>
              </div>
            </div>
          {/each}
        </section>
      {/if}
    </div>

    <footer class="decision-bar" class:folded={!showReview}>
      {#if demo.decisionError}
        <p class="dec-error" role="alert">{demo.decisionError}</p>
      {/if}
      {#if !showReview}
        <button
          type="button"
          class="btn-review"
          aria-expanded="false"
          onclick={() => (reviewOpen = true)}
        >
          {practice ? "Practice review" : "Review this case"}
        </button>
      {:else}
        <div class="dec-head">
          <span>{practice ? "Practice review" : "Reviewer decision"}</span>
          <strong class:accent={status === "Escalated"}>{status}</strong>
        </div>
        {#if practice}
          <p class="dec-note">
            {d.review_note ?? "Choices stay in this browser tab. Nothing is sent or shared."}
          </p>
        {/if}

        <button
          type="button"
          class="btn-escalate"
          class:chosen={status === "Escalated"}
          disabled={demo.decisionBusy}
          onclick={() => submitDecision(d.id, "escalate")}
        >
          {status === "Escalated" ? "Escalated ✓" : "Escalate case"}
        </button>

        <div class="dec-secondary">
          <button
            type="button"
            class="btn-sec"
            class:chosen={status === "Needs evidence"}
            disabled={demo.decisionBusy}
            onclick={() => submitDecision(d.id, "needs_evidence")}
          >
            Ask for more evidence
          </button>
          <button
            type="button"
            class="btn-sec"
            class:chosen={status === "Dismissed"}
            disabled={demo.decisionBusy}
            onclick={() => submitDecision(d.id, "dismiss")}
          >
            Dismiss
          </button>
        </div>
      {/if}
    </footer>
  </aside>

  {#if showUndoToast}
    <div class="undo-toast paper-sheet" role="status">
      <span>{practice ? "Saved in this tab" : "Saved"}: <strong>{status}</strong></span>
      <button type="button" class="undo-btn" onclick={() => submitDecision(d.id, "undo")}>
        Undo
      </button>
    </div>
  {/if}
{/if}

<style>
  .case-sheet {
    position: absolute;
    top: 20px;
    right: 20px;
    bottom: 20px;
    width: 456px;
    max-width: calc(100vw - 24px);
    z-index: 30;
    border-radius: var(--radius-lg);
    overflow: hidden;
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

  .case-nav {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    padding: 9px 14px 9px 16px;
    background: var(--paper-solid);
    border-bottom: 1px solid var(--border);
    flex-shrink: 0;
  }

  .nav-back {
    padding: 5px 10px;
    font-size: var(--text-sm);
    font-weight: 600;
    color: var(--ink);
    background: var(--paper-tint);
    border-color: var(--border);
    border-radius: 7px;
  }

  .nav-back:hover {
    background: var(--paper-hover);
    border-color: var(--border-strong);
  }

  .nav-back:active,
  .nav-close:active,
  .btn-escalate:active:not(:disabled),
  .btn-sec:active:not(:disabled) {
    transform: scale(0.97);
  }

  .nav-index {
    font-size: var(--text-sm);
    font-weight: 600;
    color: var(--ink-2);
  }

  .nav-close {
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

  .nav-close:hover {
    background: var(--paper-hover);
    border-color: var(--border);
    color: var(--ink);
  }

  .keel-strip {
    height: 48px;
    width: 100%;
    overflow: hidden;
    background: var(--paper-solid);
    border-bottom: 1px solid var(--border);
    flex-shrink: 0;
  }

  .keel-img {
    width: 100%;
    height: 100%;
    object-fit: cover;
    object-position: center 54%;
    opacity: 0.72;
    display: block;
  }

  .case-head {
    padding: 14px 22px 12px;
    border-bottom: 1px solid var(--border);
    flex-shrink: 0;
  }

  .case-title {
    margin: 0;
    font-size: 24px;
    font-weight: 700;
    line-height: 1.14;
    color: var(--ink);
    overflow-wrap: anywhere;
  }

  .case-sub {
    margin: 6px 0 0;
    font-size: var(--text-sm);
    color: var(--ink-muted);
    line-height: 1.4;
  }

  .author-tag {
    color: var(--ink-2);
    font-weight: 600;
  }

  .anchorage-caveat {
    margin: 12px 0 4px;
    border-left: 3px solid var(--slate);
    background: var(--paper-tint);
    padding: 8px 12px;
    font-size: var(--text-sm);
    line-height: 1.45;
    color: var(--ink-2);
  }

  .sentences-scroll {
    flex: 1;
    min-height: 0;
    overflow-y: auto;
    padding: 4px 22px 16px;
  }

  .sentences {
    list-style: none;
    margin: 0;
    padding: 0;
  }

  .claim-item {
    border-bottom: 1px solid var(--border);
    transition: background-color 160ms var(--ease-out);
  }

  .claim-item:last-child {
    border-bottom: none;
  }

  .claim-item.limits {
    padding-left: 12px;
    border-left: 2px solid var(--slate);
    margin-top: 8px;
  }

  .claim-btn {
    width: 100%;
    border: none;
    border-radius: 0;
    padding: 14px 0;
    text-align: left;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }

  button.claim-btn:hover {
    background-color: transparent;
  }

  .claim-text {
    font-size: var(--text-body);
    line-height: 1.54;
    color: var(--ink);
  }

  .claim-meta {
    display: flex;
    align-items: center;
    justify-content: space-between;
    font-size: var(--text-sm);
  }

  .source-name {
    font-weight: 600;
    color: var(--signal);
  }

  .source-name.muted {
    color: var(--ink-muted);
  }

  .toggle-word {
    color: var(--ink-muted);
    font-weight: 500;
  }

  .claim-item.open .toggle-word,
  .claim-btn:hover .toggle-word {
    color: var(--ink);
  }

  .evidence-panel {
    margin: 0 0 14px;
    padding: 12px 14px;
    border-radius: 8px;
    background: var(--paper-tint);
    border: 1px solid var(--border);
  }

  .ev-list {
    margin: 0;
    display: flex;
    flex-direction: column;
    gap: 7px;
  }

  .ev-row {
    display: grid;
    grid-template-columns: 128px 1fr;
    gap: 10px;
    font-size: var(--text-sm);
    line-height: 1.42;
  }

  .ev-row dt {
    color: var(--ink-muted);
    font-weight: 500;
  }

  .ev-row dd {
    margin: 0;
    color: var(--ink);
    font-weight: 500;
    overflow-wrap: anywhere;
  }

  .ev-row.basis {
    margin-top: 4px;
    padding-top: 8px;
    border-top: 1px solid var(--border);
  }

  .ev-row.basis dd {
    color: var(--ink-2);
    font-weight: 400;
  }

  .contrary-section {
    margin-top: 12px;
    padding-left: 12px;
    border-left: 2px solid var(--slate);
    display: flex;
    flex-direction: column;
    gap: 6px;
  }

  .contrary-title {
    margin: 0;
    font-size: var(--text-sm);
    font-weight: 700;
    color: var(--ink);
  }

  .contrary-list {
    margin: 0;
    padding-left: 16px;
    font-size: var(--text-sm);
    color: var(--ink-2);
    line-height: 1.45;
    display: flex;
    flex-direction: column;
    gap: 4px;
  }

  .checker-section {
    margin-top: 14px;
    padding-top: 12px;
    border-top: 1px solid var(--signal-line);
    display: flex;
    flex-direction: column;
    gap: 10px;
  }

  .checker-title {
    margin: 0;
    font-size: var(--text-sm);
    font-weight: 600;
    color: var(--signal);
  }

  .cut-item {
    display: flex;
    flex-direction: column;
    gap: 6px;
  }

  .cut-text {
    margin: 0;
    font-size: var(--text-body);
    color: var(--ink-muted);
    text-decoration: line-through;
  }

  .cut-text.restored {
    text-decoration: none;
    color: var(--ink);
  }

  .cut-foot {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    font-size: var(--text-sm);
  }

  .cut-why {
    color: var(--ink-muted);
  }

  .cut-btn {
    padding: 4px 10px;
    font-size: var(--text-sm);
    color: var(--ink-2);
  }

  .decision-bar {
    padding: 14px 22px 18px;
    border-top: 1px solid var(--border);
    background: var(--paper-solid);
    display: flex;
    flex-direction: column;
    gap: 10px;
    flex-shrink: 0;
  }

  .dec-error {
    margin: 0;
    font-size: var(--text-sm);
    color: var(--signal);
    font-weight: 500;
  }

  .dec-head {
    display: flex;
    justify-content: space-between;
    align-items: center;
    font-size: var(--text-sm);
    color: var(--ink-muted);
  }

  .dec-head strong {
    color: var(--ink);
    font-weight: 600;
  }

  .dec-head strong.accent {
    color: var(--signal);
  }

  button.btn-escalate {
    width: 100%;
    height: 44px;
    border-radius: var(--radius);
    background-color: var(--signal);
    border-color: var(--signal);
    color: var(--paper-solid);
    font-size: var(--text-body);
    font-weight: 600;
  }

  button.btn-escalate:hover:not(:disabled) {
    background-color: var(--signal-hover);
    border-color: var(--signal-hover);
    color: var(--paper-solid);
    transform: translateY(-1px);
  }

  button.btn-escalate.chosen {
    box-shadow: 0 0 0 3px var(--signal-soft);
  }

  .dec-secondary {
    display: grid;
    grid-template-columns: 1.35fr 0.65fr;
    gap: 8px;
  }

  button.btn-sec {
    height: 40px;
    border-radius: 8px;
    background-color: var(--paper-tint);
    border-color: var(--border-strong);
    color: var(--ink);
    font-size: var(--text-sm);
    font-weight: 500;
  }

  button.btn-sec:hover:not(:disabled) {
    background-color: var(--paper-hover);
    border-color: var(--ink);
  }

  button.btn-sec.chosen {
    border-color: var(--signal);
    color: var(--signal);
    background-color: var(--signal-soft);
    font-weight: 600;
  }

  .undo-toast {
    position: absolute;
    right: 492px;
    bottom: 188px;
    z-index: 35;
    padding: 10px 14px;
    border-radius: var(--radius);
    display: inline-flex;
    align-items: center;
    gap: 14px;
    font-size: var(--text-sm);
    color: var(--ink);
  }

  button.undo-btn {
    padding: 4px 10px;
    font-size: var(--text-sm);
    font-weight: 600;
    color: var(--signal);
    border-color: var(--signal-line);
    background-color: var(--signal-soft);
  }

  button.undo-btn:hover {
    background-color: var(--signal);
    color: var(--paper-solid);
  }

  .synthetic-tag {
    color: var(--signal);
    font-weight: 700;
  }

  .comparison-note {
    margin: 12px 0 4px;
    border-left: 3px solid var(--signal-line);
    background: var(--paper-tint);
    padding: 8px 12px;
    font-size: var(--text-sm);
    line-height: 1.45;
    color: var(--ink-2);
  }

  .ev-row dd a {
    color: var(--signal);
    text-decoration: underline;
    text-underline-offset: 2px;
  }

  .dec-note {
    margin: 0;
    font-size: var(--text-sm);
    color: var(--ink-muted);
    line-height: 1.4;
  }

  .decision-bar.folded {
    padding: 10px 22px 12px;
  }

  button.btn-review {
    width: 100%;
    height: 40px;
    border-radius: var(--radius);
    background-color: var(--paper-tint);
    border-color: var(--border-strong);
    color: var(--ink);
    font-size: var(--text-sm);
    font-weight: 600;
  }

  button.btn-review:hover {
    background-color: var(--paper-hover);
    border-color: var(--ink);
  }

  @media (max-width: 960px) {
    .case-sheet {
      top: auto;
      right: 12px;
      left: 12px;
      bottom: 12px;
      width: auto;
      height: 58vh;
    }
    .undo-toast {
      right: 12px;
      bottom: calc(58vh + 20px);
    }
    /* Give the evidence the room: no decorative strip, tighter header. */
    .keel-strip,
    .case-hint {
      display: none;
    }
    .case-head {
      padding: 10px 16px 8px;
    }
    .case-title {
      font-size: 19px;
    }
    .case-sub {
      margin-top: 3px;
    }
    .sentences-scroll {
      padding: 2px 16px 12px;
    }
    .decision-bar {
      padding: 10px 16px 12px;
      gap: 8px;
    }
    .decision-bar.folded {
      padding: 8px 16px 10px;
    }
  }
</style>
