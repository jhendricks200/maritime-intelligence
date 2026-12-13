// Ambient type declarations for the ship-tracker frontend.

interface ImportMetaEnv {
  /** "practice" keeps review choices in sessionStorage and never POSTs them. */
  readonly VITE_REVIEW_MODE?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
