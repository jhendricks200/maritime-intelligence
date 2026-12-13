import { tick } from "svelte";
import {
  buildVesselCaseLookup,
  pickDemoSpotlightVessel,
  sortFleet,
  verifyIdentityLeadForVessel,
  vesselKey,
  type LeadSummary,
  type VesselMatchResult,
} from "./vesselLookup";

// Opening provides the primary story and the ID of the opening lead.
export type BeatId = "ship" | "fleet" | "cluster" | "case";
export type InvestigationView = "card" | "case";
export type RecordingRun = { from: string; to: string; hours: number };

export type Anchorage = {
  label: string;
  day: string | null;
  ships: number;
  span_km: number;
  /** Null when the public demo withholds positions. */
  center: [number, number] | null;
  note: string;
  /** Minutes between the earliest and latest last report of the group. */
  report_spread_min?: number | null;
  members: Array<{
    imo?: number | null;
    case_id?: string | null;
    t?: string | null;
    listed_name: string;
    broadcast_name: string | null;
    name_differs: boolean;
    lon: number | null;
    lat: number | null;
    nav_status: string[];
    destinations: string[];
  }>;
};

export type NameComparison = {
  listed_name: string;
  listed_aka?: string[];
  ais_names: string[];
  name_differs: boolean;
  static_reports?: number | null;
  static_reports_synthesized: boolean;
  note: string;
};

export type ReviewMode = "shared" | "practice";

export type DecisionValue = "escalate" | "needs_evidence" | "dismiss" | "undo";
export type CaseStatus = "Open lead" | "Escalated" | "Needs evidence" | "Dismissed";

export type FleetTanker = {
  listed_name: string;
  broadcast_name: string | null;
  name_differs: boolean;
  focus: boolean;
  in_cluster: boolean;
  broadcast_flag: string | null;
  broadcast_flag_landlocked?: boolean;
  lon: number | null;
  lat: number | null;
  imo?: number | null;
  case_id?: string | null;
};

export type OpeningData = {
  area?: string;
  case_id: string;
  t0?: string | null;
  /** True when the server is serving the labelled synthetic test fixture. */
  synthetic?: boolean;
  /** "withheld" in the public demo until AIS redistribution rights are confirmed. */
  positions?: "approved" | "withheld";
  positions_note?: string;
  review_mode?: ReviewMode;
  identity: {
    listed_name: string;
    listed_flag: string | null;
    broadcast_name: string;
    /** MMSI country code (first three digits of the MMSI); not a verified flag. */
    broadcast_flag: string | null;
    mmsi_country?: string | null;
    imo: number;
    name_differs?: boolean;
    comparison?: NameComparison;
    listed_mmsi?: number;
    mmsi?: number;
    ofac: {
      program: string | null;
      designated: string | null;
      linked_to: string | null;
      source: string | null;
      retrieved_at?: string | null;
      vessel_type?: string | null;
    };
  };
  track: {
    /** [lon, lat, rel_seconds] */
    points: [number, number, number][];
    /** [start_rel_seconds, end_rel_seconds] */
    gaps: [number, number][];
  };
  silence_s: number | null;
  coverage_edge_lon: number | null;
  label: string;
  stats: {
    recording_runs: RecordingRun[];
    /** Feed uptime: the recording windows added together. */
    hours: number;
    recording_hours?: number;
    ships_heard: number;
    listed_heard: number;
    listed_name_differs: number;
    fixes: number;
    /** Elapsed time between the opening ship's first and last fix (not time heard). */
    heard_hours: number;
    span_hours?: number;
    span_crosses_break?: boolean;
    speed_kn: number | null;
  };
  fleet: FleetTanker[];
  cluster: Anchorage | null;
  traffic?: [number, number][];
};

export type CaseSentence = {
  id: string;
  text: string;
  source: {
    kind: string;
    label: string;
    layer: string;
    detail: string;
    rows?: [string, string | string[]][];
  };
};

export type CheckerCut = {
  text: string;
  reason: string;
  restored?: boolean;
};

export type LeadData = {
  id: string;
  kind?: "identity" | string;
  imo?: number | null;
  record: boolean;
  synthetic?: boolean;
  t0: string | null;
  title?: string;
  comparison?: NameComparison;
  listing?: {
    name: string;
    program: string | null;
    vessel_type: string | null;
    flag: string | null;
    source: string | null;
    retrieved_at: string | null;
  };
  review_mode?: ReviewMode;
  review_note?: string;
  ships: {
    A: {
      label: string;
      listed: boolean;
      listed_name: string | null;
      mmsi: number | number[] | null;
      imo: number | null;
      flag: string | null;
      ship_type: string | null;
      length_m: number | null;
      speed_kn_median: number | null;
      nav_status: string | null;
    };
    B?: {
      label: string;
      listed: boolean;
      listed_name: string | null;
      mmsi: number | number[] | null;
      imo: number | null;
      flag: string | null;
      ship_type: string | null;
      length_m: number | null;
      speed_kn_median: number | null;
      nav_status: string | null;
    };
  };
  contrary: string[];
  author: "ai" | "template";
  sentences: CaseSentence[];
  checker_cuts: CheckerCut[];
  decision: string | null;
};

export type VesselTrackData = {
  points: [number, number, number][];
  gaps: [number, number][];
  broadcastName: string;
  imo: number | null;
  t0: string | null;
};

export type CameraSnapshot = {
  center: [number, number];
  zoom: number;
  bearing: number;
  pitch: number;
};

export type CameraIntent =
  | { kind: "beat"; seq: number }
  | { kind: "vessel"; vessel: FleetTanker; seq: number }
  | { kind: "restore"; camera: CameraSnapshot | null; seq: number };

const params = new URLSearchParams(window.location.search);

function initialBeat(): BeatId {
  const b = params.get("beat");
  if (b === "cluster" || b === "fleet" || b === "case" || b === "ship") return b;
  if (params.has("lead") && !params.has("opening")) return "case";
  return "ship";
}

export const demo = $state({
  record: params.get("record") === "1",
  beat: initialBeat(),
  opening: null as OpeningData | null,
  openingCaseId: "",
  openingLead: null as LeadData | null,
  identityLeads: [] as LeadSummary[],
  vesselMatchMap: new Map<string, VesselMatchResult>(),
  loading: true,
  error: null as string | null,
  errorDetail: null as string | null,

  // Active vessel investigation (strictly separated from opening ship)
  selectedVessel: null as FleetTanker | null,
  selectedCaseId: null as string | null,
  selectedLead: null as LeadData | null,
  investigationView: null as InvestigationView | null,
  previousView: null as { beat: BeatId; camera: CameraSnapshot | null } | null,
  vesselCache: new Map<string, LeadData>(),
  vesselTrackCache: new Map<string, VesselTrackData>(),
  vesselLoading: false,
  vesselError: null as string | null,

  // Map camera intent
  cameraIntent: { kind: "beat", seq: 0 } as CameraIntent,

  // Playback and interaction
  playhead: 0,
  playing: false,
  autoDemo: false,
  shipReplay: 0,
  autoStepLabel: "",
  hoveredFleetName: null as string | null,
  selectedSentenceId: null as string | null,

  // Public-demo modes reported by the server
  synthetic: false,
  positionsWithheld: false,
  positionsNote: "",
  reviewMode: "shared" as ReviewMode,

  // Reviewer decision
  decisionBusy: false,
  decisionError: null as string | null,
  undoCaseId: null as string | null,
  undoUntil: 0,
});

export function statusFromDecision(d: string | null): CaseStatus {
  if (d === "escalate") return "Escalated";
  if (d === "needs_evidence") return "Needs evidence";
  if (d === "dismiss") return "Dismissed";
  return "Open lead";
}

let selectionRequestSeq = 0;
let cameraSeq = 0;
let cameraCaptureFn: (() => CameraSnapshot | null) | null = null;

export function registerCameraCapture(fn: (() => CameraSnapshot | null) | null) {
  cameraCaptureFn = fn;
}

function captureCamera(): CameraSnapshot | null {
  try {
    return cameraCaptureFn ? cameraCaptureFn() : null;
  } catch {
    return null;
  }
}

function bumpCameraIntent(intent: CameraIntent) {
  demo.cameraIntent = intent;
}

export function nextCameraSeq(): number {
  return ++cameraSeq;
}

export function sortedFleet(): FleetTanker[] {
  return demo.opening ? sortFleet(demo.opening.fleet) : [];
}

export function selectedVesselIndex(): number {
  if (!demo.selectedVessel) return -1;
  const key = vesselKey(demo.selectedVessel);
  return sortedFleet().findIndex((v) => vesselKey(v) === key);
}

export function activeCaseLead(): LeadData | null {
  if (demo.selectedVessel !== null) {
    if (
      demo.selectedLead &&
      demo.selectedCaseId &&
      demo.selectedLead.id === demo.selectedCaseId
    ) {
      return demo.selectedLead;
    }
    return null;
  }
  if (demo.beat === "case") {
    return demo.openingLead;
  }
  return null;
}

export function activeTrack(): VesselTrackData | null {
  if (demo.selectedVessel !== null) {
    if (demo.selectedVessel.focus && demo.opening?.track?.points.length) {
      return {
        points: demo.opening.track.points,
        gaps: demo.opening.track.gaps,
        broadcastName: demo.opening.identity.broadcast_name,
        imo: demo.opening.identity.imo,
        t0: demo.opening.t0 ?? null,
      };
    }
    if (demo.selectedCaseId) {
      return demo.vesselTrackCache.get(demo.selectedCaseId) ?? null;
    }
    return null;
  }
  if ((demo.beat === "ship" || demo.beat === "case") && demo.opening?.track?.points.length) {
    return {
      points: demo.opening.track.points,
      gaps: demo.opening.track.gaps,
      broadcastName: demo.opening.identity.broadcast_name,
      imo: demo.opening.identity.imo,
      t0: demo.opening.t0 ?? null,
    };
  }
  return null;
}

export function trackBounds(): [number, number] {
  const pts = activeTrack()?.points ?? demo.opening?.track.points ?? [];
  if (!pts.length) return [0, 1];
  return [pts[0][2], pts[pts.length - 1][2]];
}

export function isInsideGap(t: number): boolean {
  const gaps = activeTrack()?.gaps ?? [];
  return gaps.some(([a, b]) => t > a && t < b);
}

export function fmtTime(seconds: number): string {
  const tr = activeTrack();
  const t0 = tr?.t0 ?? demo.opening?.t0 ?? demo.openingLead?.t0 ?? null;
  if (demo.record || !t0) {
    const h = seconds / 3600;
    return `T${h >= 0 ? "+" : "-"}${Math.abs(h).toFixed(1)} h`;
  }
  const d = new Date(new Date(t0).getTime() + seconds * 1000);
  if (Number.isNaN(d.getTime())) {
    const h = seconds / 3600;
    return `T${h >= 0 ? "+" : "-"}${Math.abs(h).toFixed(1)} h`;
  }
  return d.toISOString().slice(11, 16) + " UTC";
}

// ---------------------------------------------------------------------------
// API Loaders and Decision Endpoint (live API only — never invents data)
// ---------------------------------------------------------------------------
async function fetchJson<T>(url: string): Promise<T> {
  let res: Response;
  try {
    res = await fetch(url);
  } catch (err) {
    const reason = err instanceof Error ? err.message : "Network error";
    throw new Error(`${url} failed (${reason})`);
  }
  if (!res.ok) {
    const statusText = res.statusText ? ` ${res.statusText}` : "";
    throw new Error(`${url} returned HTTP ${res.status}${statusText}`);
  }
  try {
    return (await res.json()) as T;
  } catch {
    throw new Error(`${url} returned invalid JSON`);
  }
}

function cacheLead(lead: LeadData) {
  const next = new Map(demo.vesselCache);
  next.set(lead.id, lead);
  demo.vesselCache = next;
}

function recordSuffix(): string {
  return demo.record ? "?record=1" : "";
}

async function fetchIdentityLeads(): Promise<LeadSummary[]> {
  const body = await fetchJson<{ leads?: LeadSummary[] }>(`/api/leads${recordSuffix()}`);
  if (!Array.isArray(body?.leads)) {
    throw new Error("/api/leads returned an incomplete payload.");
  }
  return body.leads.filter((lead) => lead.kind === "identity");
}

function resetInvestigationState() {
  demo.selectedVessel = null;
  demo.selectedCaseId = null;
  demo.selectedLead = null;
  demo.investigationView = null;
  demo.previousView = null;
  demo.vesselLoading = false;
  demo.vesselError = null;
  demo.selectedSentenceId = null;
  demo.decisionError = null;
  demo.undoCaseId = null;
  demo.undoUntil = 0;
}

export async function loadDemoData() {
  stopAutoDemo();
  stopPlayback();
  selectionRequestSeq++;
  demo.loading = true;
  demo.opening = null;
  demo.openingCaseId = "";
  demo.openingLead = null;
  demo.identityLeads = [];
  demo.vesselMatchMap = new Map();
  demo.vesselCache = new Map();
  demo.vesselTrackCache = new Map();
  resetInvestigationState();
  demo.error = null;
  demo.errorDetail = null;
  demo.hoveredFleetName = null;
  demo.playhead = 0;

  const q = recordSuffix();
  const openingUrl = `/api/opening${demo.record ? "?area=hormuz&record=1" : "?area=hormuz"}`;

  try {
    const [opening, leadsResult] = await Promise.all([
      fetchJson<OpeningData>(openingUrl),
      fetchIdentityLeads().catch(() => null),
    ]);

    if (
      !opening?.identity ||
      !opening.track ||
      !opening.case_id ||
      !Array.isArray(opening.fleet) ||
      !Array.isArray(opening.stats?.recording_runs) ||
      !opening.stats.recording_runs.length ||
      opening.stats.recording_runs.some(
        (run) =>
          !Number.isFinite(run.hours) ||
          !Number.isFinite(Date.parse(run.from)) ||
          !Number.isFinite(Date.parse(run.to)),
      ) ||
      !Number.isFinite(opening.stats.hours) ||
      !Number.isFinite(opening.stats.ships_heard) ||
      opening.stats.listed_heard !== opening.fleet.length ||
      opening.stats.listed_name_differs !== opening.fleet.filter((s) => s.name_differs).length
    ) {
      throw new Error("The opening response is missing fleet or recording data.");
    }

    const group = opening.cluster;
    if (
      group &&
      (!group.note?.trim() ||
        !group.label ||
        !group.members?.length ||
        group.members.length !== group.ships ||
        !Number.isFinite(group.span_km) ||
        (opening.positions !== "withheld" &&
          group.members.some((m) => !Number.isFinite(m.lon) || !Number.isFinite(m.lat))))
    ) {
      throw new Error("The anchorage response is incomplete.");
    }

    const paramLead = params.get("lead");
    const openingLead = await fetchJson<LeadData>(
      `/api/leads/${encodeURIComponent(opening.case_id)}${q}`,
    );
    if (!Array.isArray(openingLead?.sentences)) {
      throw new Error("The opening case file is incomplete.");
    }

    const identityLeads = leadsResult ?? [];
    const matchMap =
      identityLeads.length > 0 ? buildVesselCaseLookup(opening, identityLeads) : new Map();

    demo.synthetic = Boolean(opening.synthetic || openingLead.synthetic);
    demo.positionsWithheld = opening.positions === "withheld";
    demo.positionsNote = opening.positions_note ?? "";
    demo.reviewMode =
      opening.review_mode === "practice" ||
      openingLead.review_mode === "practice" ||
      import.meta.env.VITE_REVIEW_MODE === "practice"
        ? "practice"
        : "shared";
    if (demo.reviewMode === "practice") {
      openingLead.decision = practiceDecision(openingLead.id);
      for (const lead of identityLeads) lead.decision = practiceDecision(lead.id);
    }

    demo.opening = opening;
    demo.openingCaseId = opening.case_id;
    demo.openingLead = openingLead;
    demo.identityLeads = identityLeads;
    demo.vesselMatchMap = matchMap;

    const initialCache = new Map<string, LeadData>();
    if (openingLead.kind === "identity") {
      initialCache.set(openingLead.id, openingLead);
    }
    demo.vesselCache = initialCache;

    if (demo.beat === "cluster" && !group) {
      demo.beat = "fleet";
    }

    if (paramLead && paramLead !== opening.case_id) {
      const targetVessel = opening.fleet.find((v) => {
        const m = matchMap.get(vesselKey(v));
        return m?.ok && m.caseId === paramLead;
      });
      if (targetVessel) {
        await selectVessel(targetVessel, { view: "case", fromAutoDemo: true });
      } else {
        const customLead = await fetchJson<LeadData>(
          `/api/leads/${encodeURIComponent(paramLead)}${q}`,
        );
        if (!Array.isArray(customLead?.sentences)) {
          throw new Error("The requested case file is incomplete.");
        }
        demo.openingCaseId = paramLead;
        demo.openingLead = customLead;
      }
    }

    if (!demo.selectedVessel) {
      bumpCameraIntent({ kind: "beat", seq: ++cameraSeq });
    }
  } catch (err) {
    demo.error = "Can't load the ship data";
    demo.errorDetail = err instanceof Error ? err.message : "Request failed.";
    demo.loading = false;
    return;
  }

  const [, end] = trackBounds();
  demo.playhead = end;
  demo.loading = false;
}

export async function selectVessel(
  vessel: FleetTanker,
  opts?: { fromAutoDemo?: boolean; view?: InvestigationView },
) {
  if (!demo.opening) return;
  if (!opts?.fromAutoDemo) stopAutoDemo();

  const targetView: InvestigationView = opts?.view ?? "card";
  const sameVessel =
    demo.selectedVessel !== null && vesselKey(demo.selectedVessel) === vesselKey(vessel);

  // If the same vessel is already loaded cleanly, just focus its camera and switch view.
  if (sameVessel && demo.selectedLead && !demo.vesselError && !demo.vesselLoading) {
    demo.investigationView = targetView;
    demo.hoveredFleetName = null;
    demo.selectedSentenceId = null;
    bumpCameraIntent({ kind: "vessel", vessel, seq: ++cameraSeq });
    return;
  }

  const reqId = ++selectionRequestSeq;
  if (demo.selectedVessel === null) {
    demo.previousView = { beat: demo.beat, camera: captureCamera() };
  }

  demo.selectedVessel = vessel;
  demo.investigationView = targetView;
  demo.selectedCaseId = null;
  demo.selectedLead = null;
  demo.vesselError = null;
  demo.vesselLoading = true;
  demo.selectedSentenceId = null;
  demo.decisionError = null;
  demo.undoCaseId = null;
  demo.undoUntil = 0;
  demo.hoveredFleetName = null;

  if (!vessel.focus) {
    stopPlayback();
  } else {
    const [, end] = trackBounds();
    demo.playhead = end;
  }

  bumpCameraIntent({ kind: "vessel", vessel, seq: ++cameraSeq });

  try {
    if (demo.identityLeads.length === 0) {
      const leads = await fetchIdentityLeads();
      if (reqId !== selectionRequestSeq || !demo.opening) return;
      demo.identityLeads = leads;
      demo.vesselMatchMap = buildVesselCaseLookup(demo.opening, leads);
    }

    const match = demo.vesselMatchMap.get(vesselKey(vessel));
    if (!match) {
      if (reqId !== selectionRequestSeq) return;
      demo.vesselLoading = false;
      demo.vesselError = `No verified case mapping exists for ${vessel.listed_name}.`;
      return;
    }

    if (!match.ok) {
      if (reqId !== selectionRequestSeq) return;
      demo.vesselLoading = false;
      demo.vesselError = match.detail;
      return;
    }

    demo.selectedCaseId = match.caseId;

    const cached = demo.vesselCache.get(match.caseId);
    if (cached) {
      const check = verifyIdentityLeadForVessel(vessel, cached, demo.opening);
      if (check.ok) {
        if (reqId !== selectionRequestSeq) return;
        demo.selectedLead = cached;
        demo.vesselLoading = false;
        return;
      }
    }

    const fetched = await fetchJson<LeadData>(
      `/api/leads/${encodeURIComponent(match.caseId)}${recordSuffix()}`,
    );
    if (reqId !== selectionRequestSeq || !demo.opening) return;

    if (demo.reviewMode === "practice") fetched.decision = practiceDecision(fetched.id);
    const verified = verifyIdentityLeadForVessel(vessel, fetched, demo.opening);
    if (!verified.ok) {
      demo.selectedLead = null;
      demo.vesselLoading = false;
      demo.vesselError = verified.reason;
      return;
    }

    cacheLead(fetched);
    demo.selectedLead = fetched;
    demo.vesselLoading = false;
  } catch (err) {
    if (reqId !== selectionRequestSeq) return;
    demo.selectedLead = null;
    demo.vesselLoading = false;
    demo.vesselError =
      err instanceof Error ? err.message : "Could not load this vessel's case file.";
  }
}

export async function selectVesselByKey(
  key: string,
  opts?: { fromAutoDemo?: boolean; view?: InvestigationView },
) {
  if (!demo.opening) return;
  const match = demo.opening.fleet.find((v) => vesselKey(v) === key);
  if (match) await selectVessel(match, opts);
}

/** Cluster members carry the same stable ids as fleet entries. */
export function fleetVesselFor(member: {
  case_id?: string | null;
  imo?: number | null;
  listed_name: string;
}): FleetTanker | null {
  const fleet = demo.opening?.fleet ?? [];
  if (member.case_id) return fleet.find((v) => v.case_id === member.case_id) ?? null;
  if (member.imo != null) return fleet.find((v) => v.imo === member.imo) ?? null;
  const byName = fleet.filter(
    (v) => v.listed_name.toUpperCase() === member.listed_name.trim().toUpperCase(),
  );
  return byName.length === 1 ? byName[0] : null;
}

export async function selectVesselByListedName(
  listedName: string,
  opts?: { fromAutoDemo?: boolean; view?: InvestigationView },
) {
  if (!demo.opening) return;
  // Names are not unique identifiers: refuse to guess when two vessels share one.
  const matches = demo.opening.fleet.filter(
    (v) => v.listed_name.toUpperCase() === listedName.trim().toUpperCase(),
  );
  if (matches.length === 1) {
    await selectVessel(matches[0], opts);
  }
}

export async function retrySelectedVessel() {
  if (!demo.selectedVessel) return;
  const vessel = demo.selectedVessel;
  const view = demo.investigationView ?? "card";
  if (demo.selectedCaseId && demo.vesselCache.has(demo.selectedCaseId)) {
    const next = new Map(demo.vesselCache);
    next.delete(demo.selectedCaseId);
    demo.vesselCache = next;
  }
  demo.vesselError = null;
  await selectVessel(vessel, { view });
}

export function stepVessel(delta: -1 | 1) {
  const list = sortedFleet();
  if (!list.length) return;
  stopAutoDemo();
  const idx = selectedVesselIndex();
  if (idx < 0) return;
  const nextIdx = Math.max(0, Math.min(list.length - 1, idx + delta));
  if (nextIdx === idx) return;
  void selectVessel(list[nextIdx], { view: "card" });
}

export function openSelectedCaseFile() {
  if (
    !demo.selectedVessel ||
    !demo.selectedLead ||
    !demo.selectedCaseId ||
    demo.selectedLead.id !== demo.selectedCaseId ||
    demo.vesselLoading ||
    demo.vesselError
  ) {
    return;
  }
  stopAutoDemo();
  demo.selectedSentenceId = null;
  demo.decisionError = null;
  demo.investigationView = "case";
}

export function backToVesselCard() {
  if (!demo.selectedVessel) return;
  stopAutoDemo();
  demo.selectedSentenceId = null;
  demo.decisionError = null;
  demo.investigationView = "card";
}

/** Return keyboard focus to the row or marker that opened a card, once it is back in the DOM. */
export function restoreFocusTo(key: string | null) {
  if (!key || typeof document === "undefined") return;
  void tick().then(() => {
    window.setTimeout(() => {
      const sel = `[data-vessel-key="${CSS.escape(key)}"]`;
      const el =
        document.querySelector<HTMLElement>(`.fleet-list ${sel}`) ??
        document.querySelector<HTMLElement>(sel);
      el?.focus({ preventScroll: false });
    }, 30);
  });
}

export function closeInvestigation(targetBeat?: BeatId) {
  stopAutoDemo();
  selectionRequestSeq++;
  const invoker = demo.selectedVessel ? vesselKey(demo.selectedVessel) : null;
  const prev = demo.previousView;
  let nextBeat = targetBeat ?? prev?.beat ?? demo.beat;
  if (nextBeat === "cluster" && !demo.opening?.cluster) {
    nextBeat = "fleet";
  }

  resetInvestigationState();
  demo.hoveredFleetName = null;
  demo.beat = nextBeat;

  const restoringCamera = Boolean(prev && nextBeat === prev.beat && prev.camera);
  const [start, end] = trackBounds();
  if (nextBeat === "ship") {
    if (!restoringCamera) demo.shipReplay++;
    demo.playhead = start;
    startPlayback(9);
  } else {
    stopPlayback();
    demo.playhead = end;
  }

  if (restoringCamera && prev) {
    bumpCameraIntent({ kind: "restore", camera: prev.camera, seq: ++cameraSeq });
  } else {
    bumpCameraIntent({ kind: "beat", seq: ++cameraSeq });
  }
  restoreFocusTo(invoker);
}

function applyDecisionToCase(caseId: string, decision: string | null) {
  const cached = demo.vesselCache.get(caseId);
  if (cached) {
    const nextCache = new Map(demo.vesselCache);
    nextCache.set(caseId, { ...cached, decision });
    demo.vesselCache = nextCache;
  }
  if (demo.selectedLead?.id === caseId) {
    demo.selectedLead = { ...demo.selectedLead, decision };
  }
  if (demo.openingLead?.id === caseId) {
    demo.openingLead = { ...demo.openingLead, decision };
  }
  demo.identityLeads = demo.identityLeads.map((lead) =>
    lead.id === caseId ? { ...lead, decision } : lead,
  );
}

const PRACTICE_KEY = "shiptracker.practice.";

/** Practice review: kept in this tab's sessionStorage only, never sent to a server. */
export function practiceDecision(caseId: string): string | null {
  try {
    return window.sessionStorage.getItem(PRACTICE_KEY + caseId);
  } catch {
    return null;
  }
}

function savePracticeDecision(caseId: string, decision: string | null) {
  try {
    if (decision) window.sessionStorage.setItem(PRACTICE_KEY + caseId, decision);
    else window.sessionStorage.removeItem(PRACTICE_KEY + caseId);
  } catch {
    // Storage blocked: the choice still shows for this page view.
  }
}

export async function submitDecision(caseId: string, decision: DecisionValue) {
  const current = activeCaseLead();
  if (!current || current.id !== caseId) return;
  if (demo.selectedVessel !== null && demo.selectedCaseId !== caseId) return;

  const beforeDecision = current.decision;
  const optimistic = decision === "undo" ? null : decision;

  demo.decisionError = null;
  applyDecisionToCase(caseId, optimistic);
  demo.undoCaseId = decision === "undo" ? null : caseId;
  demo.undoUntil = decision === "undo" ? 0 : Date.now() + 6000;

  if (demo.reviewMode === "practice") {
    savePracticeDecision(caseId, optimistic);
    return;
  }

  demo.decisionBusy = true;
  try {
    const res = await fetch(`/api/leads/${encodeURIComponent(caseId)}/decision`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ decision }),
    });
    if (!res.ok) {
      throw new Error(`HTTP ${res.status}`);
    }
    const body = (await res.json()) as { ok?: boolean; decision?: string | null };
    if ("decision" in body) {
      applyDecisionToCase(caseId, body.decision ?? null);
    }
  } catch (err) {
    applyDecisionToCase(caseId, beforeDecision);
    if (activeCaseLead()?.id === caseId) {
      demo.undoCaseId = null;
      demo.undoUntil = 0;
      const msg = err instanceof Error ? err.message : "request failed";
      demo.decisionError = `Decision could not be saved (${msg}).`;
    }
  } finally {
    demo.decisionBusy = false;
  }
}

// ---------------------------------------------------------------------------
// Playback and 60-Second Choreographed Demo Engine
// ---------------------------------------------------------------------------
let playRaf = 0;
let autoTimers: number[] = [];

export function stopPlayback() {
  demo.playing = false;
  if (playRaf) cancelAnimationFrame(playRaf);
  playRaf = 0;
}

export function startPlayback(durationSeconds = 9) {
  const tr = activeTrack();
  if (!tr || !tr.points.length) return;
  stopPlayback();
  const [start, end] = trackBounds();
  const span = Math.max(1, end - start);
  if (demo.playhead >= end - 1) demo.playhead = start;
  demo.playing = true;
  let last = performance.now();

  const step = (now: number) => {
    if (!demo.playing) return;
    const dt = (now - last) / 1000;
    last = now;
    demo.playhead = Math.min(end, demo.playhead + (span / durationSeconds) * dt);
    if (demo.playhead >= end) {
      demo.playing = false;
      playRaf = 0;
      return;
    }
    playRaf = requestAnimationFrame(step);
  };
  playRaf = requestAnimationFrame(step);
}

export function togglePlayback() {
  const tr = activeTrack();
  if (!tr || !tr.points.length) return;
  if (demo.playing) stopPlayback();
  else startPlayback(9);
}

export function storySteps(): BeatId[] {
  return demo.opening?.cluster ? ["ship", "fleet", "cluster", "case"] : ["ship", "fleet", "case"];
}

export function setBeat(beat: BeatId, opts?: { fromAutoDemo?: boolean }) {
  if (!demo.opening || !demo.openingLead) return;
  if (!opts?.fromAutoDemo) stopAutoDemo();
  selectionRequestSeq++;
  resetInvestigationState();

  let nextBeat = beat;
  if (nextBeat === "cluster" && !demo.opening.cluster) {
    nextBeat = "fleet";
  }

  demo.beat = nextBeat;
  demo.hoveredFleetName = null;
  demo.selectedSentenceId = null;

  const [start, end] = trackBounds();
  if (nextBeat === "ship") {
    demo.shipReplay++;
    demo.playhead = start;
    startPlayback(9);
  } else {
    stopPlayback();
    demo.playhead = end;
  }

  bumpCameraIntent({ kind: "beat", seq: ++cameraSeq });
}

export function stopAutoDemo() {
  demo.autoDemo = false;
  demo.autoStepLabel = "";
  for (const id of autoTimers) window.clearTimeout(id);
  autoTimers = [];
  stopPlayback();
}

/**
 * One timing source for the guided demo. The fleet list's scroll reads the same
 * numbers, so the spotlight never interrupts it: every row gets shown, then the
 * list holds still before the next scene.
 */
export const DEMO_TIMING = {
  fleetAt: 11000,
  fleetScrollDelay: 1500,
  fleetScroll: 8000,
  fleetHold: 1500,
  spotlightFor: 7000,
  clusterScrollDelay: 1500,
  clusterScroll: 5000,
  clusterFor: 8500,
  sentenceStep: 6000,
  total: 60000,
} as const;

export function demoSchedule() {
  const t = DEMO_TIMING;
  const spotlightAt = t.fleetAt + t.fleetScrollDelay + t.fleetScroll + t.fleetHold;
  const clusterAt = spotlightAt + t.spotlightFor;
  const caseAt = clusterAt + t.clusterFor;
  return {
    fleetAt: t.fleetAt,
    spotlightAt,
    clusterAt,
    caseAt,
    sentenceAt: [caseAt + 3000, caseAt + 3000 + t.sentenceStep, caseAt + 3000 + 2 * t.sentenceStep],
    endAt: t.total,
  };
}

// Rows of the fleet list that have been fully visible at least once (QA check).
export const fleetRowsSeen = new Set<string>();

/**
 * 60-second choreographed demonstration keeping the opening ship as the primary
 * narrative while demonstrating interactive fleet investigation.
 */
export function startAutoDemo() {
  if (!demo.opening || !demo.openingLead) return;
  stopAutoDemo();
  demo.autoDemo = true;
  fleetRowsSeen.clear();
  const at = demoSchedule();
  const schedule = (ms: number, fn: () => void) => {
    autoTimers.push(
      window.setTimeout(() => {
        if (!demo.autoDemo) return;
        fn();
      }, ms),
    );
  };

  demo.autoStepLabel = "The ship";
  setBeat("ship", { fromAutoDemo: true });

  schedule(at.fleetAt, () => {
    demo.autoStepLabel = "Fleet";
    setBeat("fleet", { fromAutoDemo: true });
  });

  schedule(at.spotlightAt, () => {
    if (!demo.opening) return;
    const total = demo.opening.fleet.length;
    if (fleetRowsSeen.size < total) {
      console.warn(`[demo] only ${fleetRowsSeen.size} of ${total} fleet rows were fully visible`);
    }
    const candidate = pickDemoSpotlightVessel(demo.opening, demo.vesselMatchMap);
    if (candidate) {
      demo.autoStepLabel = candidate.broadcast_name ?? candidate.listed_name;
      void selectVessel(candidate, { fromAutoDemo: true, view: "card" });
    }
  });

  schedule(at.clusterAt, () => {
    if (demo.opening?.cluster) {
      demo.autoStepLabel = "Anchorage";
      setBeat("cluster", { fromAutoDemo: true });
    } else {
      demo.autoStepLabel = "Fleet";
      setBeat("fleet", { fromAutoDemo: true });
    }
  });

  schedule(at.caseAt, () => {
    demo.autoStepLabel = "Case file";
    setBeat("case", { fromAutoDemo: true });
  });
  const pickers = [
    () => demo.openingLead?.sentences[0],
    () =>
      demo.openingLead?.sentences.find((s) => s.source.kind === "track") ??
      demo.openingLead?.sentences[2],
    () => demo.openingLead?.sentences.at(-1),
  ];
  at.sentenceAt.forEach((ms, i) =>
    schedule(ms, () => {
      if (demo.selectedVessel !== null) return;
      const s = pickers[i]();
      if (s) demo.selectedSentenceId = s.id;
    }),
  );
  schedule(at.endAt, () => {
    demo.autoDemo = false;
    demo.autoStepLabel = "";
  });
}

if (typeof window !== "undefined") {
  (window as unknown as { __shipTrackerQA?: unknown }).__shipTrackerQA = {
    fleetRowsSeen: () => [...fleetRowsSeen],
    schedule: demoSchedule,
  };
}
