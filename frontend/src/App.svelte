<script lang="ts">
  import { onMount } from "svelte";
  import HormuzMap from "./lib/demo/HormuzMap.svelte";
  import TopStepper from "./lib/demo/TopStepper.svelte";
  import ActShipCard from "./lib/demo/ActShipCard.svelte";
  import ActFleetCard from "./lib/demo/ActFleetCard.svelte";
  import ActCaseCard from "./lib/demo/ActCaseCard.svelte";
  import VesselIntelCard from "./lib/demo/VesselIntelCard.svelte";
  import SignalTimeline from "./lib/demo/SignalTimeline.svelte";
  import CreditsBar from "./lib/demo/CreditsBar.svelte";
  import {
    activeCaseLead,
    activeTrack,
    closeInvestigation,
    demo,
    loadDemoData,
    setBeat,
    stepVessel,
    storySteps,
    startAutoDemo,
    stopAutoDemo,
    togglePlayback,
  } from "./lib/demo/store.svelte";

  const ready = $derived(
    !demo.loading && !demo.error && demo.opening !== null && demo.openingLead !== null,
  );
  const currentTrack = $derived(activeTrack());
  const currentCase = $derived(activeCaseLead());

  /** True when the key belongs to a focused widget rather than to the story shortcuts. */
  function ownsKeys(target: EventTarget | null): boolean {
    if (!(target instanceof Element)) return false;
    if (target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement) return true;
    if (target instanceof HTMLSelectElement) return true;
    if (target instanceof HTMLElement && target.isContentEditable) return true;
    return target.closest('[role="slider"], [role="listbox"], [role="menu"]') !== null;
  }

  function onKeydown(e: KeyboardEvent) {
    if (!ready) return;
    if (e.defaultPrevented) return;
    if (e.metaKey || e.ctrlKey || e.altKey) return;
    if (ownsKeys(e.target) && e.key !== "Escape") return;

    if (e.key === "Escape" && demo.selectedVessel !== null) {
      e.preventDefault();
      stopAutoDemo();
      closeInvestigation();
      return;
    }

    if (demo.selectedVessel !== null) {
      if (e.key === "ArrowRight") {
        e.preventDefault();
        stepVessel(1);
        return;
      }
      if (e.key === "ArrowLeft") {
        e.preventDefault();
        stepVessel(-1);
        return;
      }
    }

    const steps = storySteps();
    const current = steps.indexOf(demo.beat);
    const index =
      e.key === "ArrowRight"
        ? current + 1
        : e.key === "ArrowLeft"
          ? current - 1
          : Number(e.key) - 1;

    if (steps[index]) {
      stopAutoDemo();
      setBeat(steps[index]);
    } else if (e.key === " " && !(e.target instanceof HTMLButtonElement)) {
      if (currentTrack !== null) {
        e.preventDefault();
        togglePlayback();
      }
    } else if (e.key.toLowerCase() === "a") {
      if (demo.autoDemo) stopAutoDemo();
      else startAutoDemo();
    }
  }

  onMount(() => {
    loadDemoData();
    window.addEventListener("keydown", onKeydown);
    return () => {
      stopAutoDemo();
      window.removeEventListener("keydown", onKeydown);
    };
  });
</script>

<main class="stage">
  {#if ready}
    <HormuzMap />
    <TopStepper />

    {#if demo.selectedVessel !== null}
      {#if demo.investigationView === "case" && currentCase}
        <ActCaseCard />
      {:else}
        <VesselIntelCard />
      {/if}
    {:else if demo.beat === "ship"}
      <ActShipCard />
    {:else if demo.beat === "fleet" || demo.beat === "cluster"}
      {#key demo.beat}
        <ActFleetCard />
      {/key}
    {:else}
      <ActCaseCard />
    {/if}

    {#if currentTrack !== null && (demo.selectedVessel !== null || demo.beat === "ship" || demo.beat === "case")}
      <SignalTimeline />
    {/if}
  {:else if demo.error}
    <section class="state-screen" role="alert" aria-live="assertive">
      <div class="state-card paper-sheet">
        <h1 class="state-title display">{demo.error}</h1>
        {#if demo.errorDetail}
          <p class="state-detail num">{demo.errorDetail}</p>
        {/if}
        <p class="state-note">
          No ship names, numbers, tracks, or case sentences are shown without live API responses.
        </p>
        <button type="button" class="retry-btn" onclick={() => loadDemoData()}>
          Retry connection
        </button>
      </div>
    </section>
  {:else}
    <section class="state-screen" aria-busy="true">
      <div class="state-card paper-sheet">
        <h1 class="state-title display">Loading ship data</h1>
        <p class="state-note">Waiting for live API responses.</p>
      </div>
    </section>
  {/if}

  <CreditsBar />
</main>

<style>
  .stage {
    position: relative;
    width: 100vw;
    height: 100vh;
    overflow: hidden;
    background: var(--sea);
  }

  .state-screen {
    position: absolute;
    inset: 0;
    z-index: 30;
    display: grid;
    place-items: center;
    padding: 24px;
    background: var(--sea);
  }

  .state-card {
    width: 100%;
    max-width: 480px;
    padding: 28px 30px;
    border-radius: var(--radius-lg);
    display: flex;
    flex-direction: column;
    gap: 14px;
  }

  .state-title {
    margin: 0;
    font-size: 28px;
    font-weight: 700;
    line-height: 1.12;
    color: var(--ink);
  }

  .state-detail {
    margin: 0;
    padding: 10px 12px;
    border-radius: 8px;
    background: var(--signal-soft);
    border: 1px solid var(--signal-line);
    color: var(--signal);
    font-size: var(--text-sm);
    font-weight: 600;
    word-break: break-word;
  }

  .state-note {
    margin: 0;
    font-size: var(--text-body);
    color: var(--ink-2);
    line-height: 1.5;
  }

  button.retry-btn {
    align-self: flex-start;
    padding: 10px 18px;
    border-radius: var(--radius);
    background-color: var(--ink);
    border-color: var(--ink);
    color: var(--paper-solid);
    font-size: var(--text-body);
    font-weight: 600;
  }

  button.retry-btn:hover {
    background-color: var(--signal);
    border-color: var(--signal);
    color: var(--paper-solid);
  }
</style>
