<script lang="ts">
  let { anchor = false }: { anchor?: boolean } = $props();
</script>

<svg viewBox="0 0 24 24" width="100%" height="100%" fill="none"
  stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
  {#if anchor}
    <circle cx="12" cy="5" r="2.6"/>
    <path d="M12 8v13M8 10h8M2 14q1 6 10 7 9-1 10-7M2 17v-3h3m14 0h3v3"/>
  {:else}
    <path d="M6 11V6h12v5M10 6V3h4v3"/>
    <path fill="currentColor" stroke-width="1" d="M2 13l10-3 10 3-3 6q-3 1-7-1-4 2-7 1Z"/>
    <path d="M12 12.5v4" stroke="var(--paper-solid)" stroke-width="1.4"/>
    <path d="M4 22q4 1 8-1 4 2 8 1" stroke-width="1.4"/>
  {/if}
</svg>
