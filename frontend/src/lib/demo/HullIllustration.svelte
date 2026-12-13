<script lang="ts">
  let {
    caption,
    blueprintSrc = "/assets/demo/vlcc_hull_blueprint.jpg",
    xraySrc = "/assets/demo/vlcc_hull_xray.jpg",
    vesselKey = "",
    classLabel = null,
    lengthM = null,
    compact = false,
    animateIntro = true,
  }: {
    caption: string;
    blueprintSrc?: string;
    xraySrc?: string;
    vesselKey?: string;
    classLabel?: string | null;
    lengthM?: number | null;
    compact?: boolean;
    animateIntro?: boolean;
  } = $props();

  // Interactive exterior blueprint <-> vermilion structural cutaway position (0..100%)
  let scanPct = $state(58);
  let dragging = $state(false);
  let parallaxX = $state(0);
  let parallaxY = $state(0);
  let stageEl: HTMLDivElement | null = $state(null);

  const gaugePct = $derived(
    lengthM != null && Number.isFinite(lengthM) && lengthM > 0
      ? Math.min(100, Math.max(28, (lengthM / 340) * 100))
      : null,
  );

  $effect(() => {
    void vesselKey;
    void blueprintSrc;
    const shouldAnimate = animateIntro;
    const reduced =
      typeof window !== "undefined" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    if (reduced || !shouldAnimate) {
      scanPct = 58;
      return;
    }

    let raf = 0;
    let cancelled = false;
    dragging = false;
    scanPct = 14;
    const start = performance.now() + 90;
    const duration = 900;

    const animate = (now: number) => {
      if (cancelled || dragging) return;
      const t = Math.max(0, Math.min(1, (now - start) / duration));
      const eased = 1 - Math.pow(1 - t, 3);
      scanPct = 14 + eased * (58 - 14);
      if (t < 1) {
        raf = requestAnimationFrame(animate);
      }
    };

    raf = requestAnimationFrame(animate);
    return () => {
      cancelled = true;
      cancelAnimationFrame(raf);
    };
  });

  function setFromPointer(clientX: number, clientY: number) {
    if (!stageEl) return;
    const rect = stageEl.getBoundingClientRect();
    const nx = Math.max(0, Math.min(1, (clientX - rect.left) / rect.width));
    const ny = Math.max(0, Math.min(1, (clientY - rect.top) / rect.height));
    scanPct = Math.max(4, Math.min(96, nx * 100));
    parallaxX = (nx - 0.5) * -4;
    parallaxY = (ny - 0.5) * -3;
  }

  function resetParallax() {
    parallaxX = 0;
    parallaxY = 0;
  }

  function onSliderKeydown(e: KeyboardEvent) {
    if (e.key === "ArrowLeft") {
      e.preventDefault();
      e.stopPropagation();
      scanPct = Math.max(4, scanPct - 6);
    } else if (e.key === "ArrowRight") {
      e.preventDefault();
      e.stopPropagation();
      scanPct = Math.min(96, scanPct + 6);
    }
  }
</script>

<div class="hull-block" class:compact>
  <div
    class="hull-stage"
    bind:this={stageEl}
    role="slider"
    tabindex="0"
    aria-label="Representative tanker illustration comparing exterior hull and internal structure"
    aria-valuemin={0}
    aria-valuemax={100}
    aria-valuenow={Math.round(scanPct)}
    onkeydown={onSliderKeydown}
    onpointerdown={(e) => {
      dragging = true;
      (e.currentTarget as HTMLElement).setPointerCapture(e.pointerId);
      setFromPointer(e.clientX, e.clientY);
    }}
    onpointermove={(e) => {
      if (dragging) setFromPointer(e.clientX, e.clientY);
    }}
    onpointerup={() => (dragging = false)}
    onpointercancel={() => (dragging = false)}
    onpointerleave={() => {
      if (!dragging) resetParallax();
    }}
  >
    <img
      src={blueprintSrc}
      alt="Representative oil tanker exterior elevation illustration"
      class="hull-img"
      style:transform="translate3d({parallaxX}px, {parallaxY}px, 0)"
      draggable="false"
    />
    <div class="hull-xray-clip" style:clip-path="inset(0 {100 - scanPct}% 0 0)">
      <img
        src={xraySrc}
        alt="Representative oil tanker internal hull structure illustration"
        class="hull-img"
        style:transform="translate3d({parallaxX * 1.25}px, {parallaxY * 1.25}px, 0)"
        draggable="false"
      />
    </div>

    <div class="scan-line" style:left="{scanPct}%">
      <div class="scan-handle" aria-hidden="true">◂▸</div>
    </div>
  </div>

  {#if classLabel || lengthM != null}
    <div class="hull-scale-bar">
      <span class="scale-class">{classLabel ?? "Vessel type not listed"}</span>
      {#if lengthM != null && gaugePct != null}
        <div class="scale-right">
          <div class="scale-rail" aria-hidden="true">
            <span class="scale-fill" style:width="{gaugePct.toFixed(1)}%"></span>
          </div>
          <span class="scale-loa num">{lengthM} m length sent in AIS</span>
        </div>
      {/if}
    </div>
  {/if}

  <p class="plate-caption">{caption}</p>
</div>

<style>
  .hull-block {
    margin: 0 -22px;
    border-bottom: 1px solid var(--border);
    background: #faf9f5;
    flex-shrink: 0;
  }

  .hull-stage {
    position: relative;
    width: 100%;
    aspect-ratio: 16 / 9;
    overflow: hidden;
    background: #faf9f5;
    cursor: ew-resize;
    user-select: none;
    touch-action: none;
  }

  .hull-stage:focus-visible {
    outline: 2px solid var(--signal);
    outline-offset: -2px;
  }

  .compact .hull-stage {
    aspect-ratio: 16 / 8.2;
    max-height: 158px;
  }

  .hull-img {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    object-fit: contain;
    object-position: center;
    pointer-events: none;
    transition: transform 200ms var(--ease-out);
  }

  .hull-xray-clip {
    position: absolute;
    inset: 0;
    pointer-events: none;
  }

  .scan-line {
    position: absolute;
    top: 0;
    bottom: 0;
    width: 1.5px;
    background: var(--signal);
    transform: translateX(-50%);
    pointer-events: none;
  }

  .scan-handle {
    position: absolute;
    top: 50%;
    left: 50%;
    transform: translate(-50%, -50%);
    width: 28px;
    height: 28px;
    border-radius: 50%;
    background: var(--paper-solid);
    border: 1.5px solid var(--signal);
    color: var(--signal);
    font-size: 11px;
    display: grid;
    place-items: center;
    box-shadow: 0 2px 8px rgba(17, 22, 29, 0.14);
  }

  .hull-scale-bar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 6px 22px;
    background: var(--paper-tint);
    border-top: 1px solid var(--border);
    font-size: 12px;
    line-height: 1.25;
  }

  .scale-class {
    font-weight: 600;
    color: var(--ink-2);
    white-space: nowrap;
  }

  .scale-right {
    display: flex;
    align-items: center;
    gap: 8px;
    min-width: 0;
  }

  .scale-rail {
    position: relative;
    width: 82px;
    height: 4px;
    border-radius: 99px;
    background: rgba(17, 22, 29, 0.12);
    overflow: hidden;
    flex-shrink: 0;
  }

  .scale-fill {
    position: absolute;
    left: 0;
    top: 0;
    bottom: 0;
    border-radius: 99px;
    background: var(--signal);
  }

  .scale-loa {
    color: var(--ink-muted);
    font-weight: 500;
    white-space: nowrap;
  }

  .plate-caption {
    margin: 0;
    padding: 8px 22px 10px;
    font-size: var(--text-sm);
    color: var(--ink-muted);
    border-top: 1px solid var(--border);
    background: var(--paper-solid);
    line-height: 1.4;
  }

  .compact .plate-caption {
    padding: 7px 22px 9px;
    font-size: 12px;
  }

  @media (max-width: 960px) {
    .hull-stage {
      max-height: 23vh;
    }
    .compact .hull-stage {
      max-height: 18vh;
    }
    .scale-rail {
      width: 62px;
    }
  }

  @media (max-width: 960px) and (max-height: 720px) {
    .hull-stage {
      max-height: 20vh;
    }
    .compact .hull-stage {
      max-height: 15vh;
    }
    .hull-scale-bar {
      padding-block: 5px;
    }
    .plate-caption {
      font-size: 12px;
      padding-block: 6px;
    }
  }
</style>
