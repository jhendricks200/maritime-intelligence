<script lang="ts">
  import {
    demo,
    openSelectedCaseFile,
    setBeat,
    storySteps,
    startAutoDemo,
    stopAutoDemo,
    type BeatId,
  } from "./store.svelte";

  const labels: Record<BeatId, string> = {
    ship: "The ship",
    fleet: "Fleet",
    cluster: "Anchorage",
    case: "Case file",
  };

  const activeStep = $derived<BeatId>(
    demo.selectedVessel !== null
      ? demo.investigationView === "case"
        ? "case"
        : (demo.previousView?.beat ?? demo.beat)
      : demo.beat,
  );

  function pick(id: BeatId) {
    if (demo.autoDemo) stopAutoDemo();
    if (demo.selectedVessel !== null && id === "case") {
      openSelectedCaseFile();
      return;
    }
    setBeat(id);
  }
</script>

<header class="topbar paper-sheet">
  <div class="wordmark display">Strait of Hormuz</div>

  <nav class="segmented" aria-label="Story acts">
    {#each storySteps() as step (step)}
      <button
        type="button"
        aria-current={activeStep === step ? "step" : undefined}
        class="seg-btn"
        class:active={activeStep === step}
        onclick={() => pick(step)}
      >
        {labels[step]}
      </button>
    {/each}
  </nav>

  {#if !demo.record}
    <button
      type="button"
      class="demo-btn"
      class:running={demo.autoDemo}
      onclick={() => (demo.autoDemo ? stopAutoDemo() : startAutoDemo())}
      title="Play the 60-second sequence (shortcut A)"
    >
      <span class="wide">{demo.autoDemo ? "Stop demo" : "Play 60s demo"}</span>
      <span class="compact">{demo.autoDemo ? "Stop" : "Play"}</span>
    </button>
  {/if}
</header>

<style>
  .topbar {
    position: absolute;
    top: 20px;
    left: 20px;
    z-index: 30;
    height: 48px;
    padding: 0 12px 0 16px;
    border-radius: var(--radius);
    display: inline-flex;
    align-items: center;
    gap: 14px;
    max-width: calc(100vw - 492px);
  }

  .wordmark {
    font-size: 15px;
    font-weight: 700;
    color: var(--ink);
    white-space: nowrap;
    flex-shrink: 0;
  }

  .segmented {
    display: inline-flex;
    align-items: center;
    padding: 3px;
    border-radius: 8px;
    background: var(--paper-tint);
    border: 1px solid var(--border);
    gap: 2px;
  }

  .seg-btn {
    border: none;
    border-radius: 6px;
    padding: 5px 12px;
    font-size: var(--text-sm);
    font-weight: 500;
    color: var(--ink-2);
    white-space: nowrap;
    background: transparent;
  }

  button.seg-btn:hover:not(.active) {
    background-color: rgba(17, 22, 29, 0.06);
    color: var(--ink);
  }

  button.seg-btn.active {
    background-color: var(--ink);
    color: var(--paper-solid);
    font-weight: 600;
  }

  button.seg-btn.active:hover {
    background-color: var(--ink);
    color: var(--paper-solid);
  }

  .demo-btn {
    padding: 6px 12px;
    border-radius: 7px;
    font-size: var(--text-sm);
    font-weight: 600;
    color: var(--signal);
    background-color: var(--signal-soft);
    border-color: var(--signal-line);
    white-space: nowrap;
  }

  button.demo-btn:hover {
    background-color: var(--signal);
    border-color: var(--signal);
    color: var(--paper-solid);
  }

  button.demo-btn.running {
    background-color: var(--ink);
    border-color: var(--ink);
    color: var(--paper-solid);
  }

  .compact { display: none; }
  @media (max-width: 1120px) {
    .wordmark { display: none; }
  }
  @media (max-width: 960px) {
    .topbar {
      left: 12px;
      top: 12px;
      max-width: calc(100vw - 24px);
      gap: 8px;
      padding: 0 8px 0 12px;
    }
  }
  @media (max-width: 520px) {
    .wide { display: none; }
    .compact { display: inline; }
    .topbar { padding: 0 5px; gap: 4px; }
    .seg-btn, .demo-btn { padding: 7px clamp(3px, 1.6vw, 8px); font-size: 12px; }
  }
  @media (max-width: 360px) {
    .seg-btn, .demo-btn { padding-inline: 3px; font-size: 11px; }
  }
</style>
