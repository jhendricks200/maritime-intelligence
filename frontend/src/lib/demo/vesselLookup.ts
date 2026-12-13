import type { FleetTanker, LeadData, OpeningData } from "./store.svelte";

export type LeadSummary = {
  id: string;
  title: string;
  kind?: string;
  decision: string | null;
  imo?: number | null;
  listed_name?: string | null;
  broadcast_name?: string | null;
};

export type VesselMatchResult =
  | {
      ok: true;
      caseId: string;
      method: "case_id" | "focus" | "imo" | "listed_name";
    }
  | {
      ok: false;
      reason: "ambiguous" | "not_found" | "mismatch";
      detail: string;
    };

export type VesselFacts = {
  listedName: string;
  broadcastName: string | null;
  broadcastNames: string[];
  nameDiffers: boolean;
  imo: number | null;
  imoCheckNote: string | null;
  mmsi: string | null;
  listedFlag: string | null;
  broadcastCountryCode: string | null;
  broadcastLandlocked: boolean;
  flagDiffers: boolean;
  vesselType: string | null;
  lengthM: number | null;
  sanctionsProgram: string | null;
  ofacDesignated: string | null;
  ofacLinkedTo: string | null;
  medianSpeedKn: number | null;
  navStatus: string | null;
  destinations: string[];
  coordinates: string | null;
  positionCount: number | null;
  /** Elapsed time between first and last fix, e.g. "102.6 h". Null for a single fix. */
  spanHours: string | null;
  /** Total feed uptime across recording windows, e.g. "94.4 h total across 2 windows". */
  recordingWindows: string | null;
  /** OFAC list URL and the date it was read. */
  ofacSource: string | null;
  ofacListRead: string | null;
  /** Limitation shown beside the name comparison (synthesized static reports). */
  comparisonNote: string | null;
  staticReportsSynthesized: boolean;
  anchorageLabel: string | null;
  anchorageNote: string | null;
  observedSentences: string[];
  listingSentences: string[];
  hasListingDiscrepancy: boolean;
  limitSentences: string[];
  author: "ai" | "template" | null;
};

export function normalizeName(s: string | null | undefined): string {
  return (s ?? "").trim().replace(/\s+/g, " ").toUpperCase();
}

export function vesselKey(v: Pick<FleetTanker, "listed_name" | "imo" | "case_id">): string {
  if (v.case_id) return v.case_id;
  if (v.imo != null) return `imo:${v.imo}`;
  return normalizeName(v.listed_name);
}

export function sortFleet(fleet: FleetTanker[]): FleetTanker[] {
  return [...fleet].sort(
    (a, b) =>
      Number(b.focus) - Number(a.focus) ||
      Number(b.name_differs) - Number(a.name_differs) ||
      a.listed_name.localeCompare(b.listed_name),
  );
}

function parsePythonStringList(raw: string): string[] | null {
  const trimmed = raw.trim();
  if (!trimmed.startsWith("[") || !trimmed.endsWith("]")) return null;
  const inner = trimmed.slice(1, -1).trim();
  if (!inner) return [];
  const items: string[] = [];
  let i = 0;
  while (i < inner.length) {
    while (i < inner.length && (inner[i] === " " || inner[i] === ",")) i++;
    if (i >= inner.length) break;
    const quote = inner[i];
    if (quote !== "'" && quote !== '"') {
      return inner
        .split(",")
        .map((part) => part.trim())
        .filter(Boolean);
    }
    i++;
    let buf = "";
    while (i < inner.length && inner[i] !== quote) {
      if (inner[i] === "\\" && i + 1 < inner.length) {
        buf += inner[i + 1];
        i += 2;
      } else {
        buf += inner[i];
        i++;
      }
    }
    if (inner[i] === quote) i++;
    const cleaned = buf.trim();
    if (cleaned) items.push(cleaned);
  }
  return items;
}

export function extractBroadcastNames(raw: unknown): string[] {
  if (raw == null) return [];
  if (Array.isArray(raw)) {
    return raw.map((item) => String(item).trim()).filter(Boolean);
  }
  if (typeof raw !== "string") return [];
  const trimmed = raw.trim();
  if (!trimmed || trimmed === "None") return [];
  const parsedList = parsePythonStringList(trimmed);
  if (parsedList !== null) return parsedList;
  return [trimmed];
}

export function formatRowValue(val: string | string[]): string {
  if (Array.isArray(val)) return val.map((item) => String(item)).join(", ");
  const parsedList = parsePythonStringList(val);
  if (parsedList !== null) return parsedList.length > 0 ? parsedList.join(", ") : "none";
  return val;
}

export function parseIdentityTitle(
  title: string | null | undefined,
): { broadcastNames: string[]; listedName: string } | null {
  if (!title) return null;
  const same = ", listed under the same name";
  if (title.endsWith(same)) {
    const names = extractBroadcastNames(title.slice(0, -same.length).trim());
    return names.length ? { broadcastNames: names, listedName: names[0] } : null;
  }
  const marker = ", listed as ";
  const idx = title.lastIndexOf(marker);
  if (idx < 0) return null;
  const rawBroadcast = title.slice(0, idx).trim();
  const listedName = title.slice(idx + marker.length).trim();
  if (!listedName) return null;
  return {
    broadcastNames: extractBroadcastNames(rawBroadcast),
    listedName,
  };
}

export function parseIdentityLabel(
  label: string | null | undefined,
): { broadcastNames: string[]; listedName: string } | null {
  if (!label) return null;
  const marker = " (listed as ";
  const idx = label.lastIndexOf(marker);
  if (idx < 0 || !label.endsWith(")")) return null;
  const rawBroadcast = label.slice(0, idx).trim();
  const listedName = label.slice(idx + marker.length, -1).trim();
  if (!listedName) return null;
  return {
    broadcastNames: extractBroadcastNames(rawBroadcast),
    listedName,
  };
}

export function formatCaseTitle(lead: LeadData): string {
  const parsedTitle = parseIdentityTitle(lead.title);
  if (parsedTitle) {
    return parsedTitle.broadcastNames.length > 0
      ? `${parsedTitle.broadcastNames.join(" / ")}, listed as ${parsedTitle.listedName}`
      : `Listed as ${parsedTitle.listedName}`;
  }
  const parsedLabel = parseIdentityLabel(lead.ships?.A?.label);
  if (parsedLabel) {
    return parsedLabel.broadcastNames.length > 0
      ? `${parsedLabel.broadcastNames.join(" / ")}, listed as ${parsedLabel.listedName}`
      : `Listed as ${parsedLabel.listedName}`;
  }
  return lead.title ?? lead.ships?.A?.label ?? lead.id;
}

function broadcastMatches(vesselBroadcast: string | null | undefined, candidateNames: string[]): boolean {
  const normVessel = normalizeName(vesselBroadcast);
  if (!normVessel) {
    return candidateNames.length === 0;
  }
  return candidateNames.some((name) => normalizeName(name) === normVessel);
}

export function buildVesselCaseLookup(
  opening: OpeningData,
  leads: LeadSummary[],
): Map<string, VesselMatchResult> {
  const result = new Map<string, VesselMatchResult>();
  const identityLeads = leads.filter((lead) => lead.kind === "identity");
  const leadsById = new Map(identityLeads.map((lead) => [lead.id, lead]));

  const fleetListedCounts = new Map<string, number>();
  for (const vessel of opening.fleet) {
    const norm = normalizeName(vessel.listed_name);
    fleetListedCounts.set(norm, (fleetListedCounts.get(norm) ?? 0) + 1);
  }

  for (const vessel of opening.fleet) {
    const key = vesselKey(vessel);

    // 1. Direct stable case_id if exposed by fleet entry
    if (vessel.case_id) {
      if (leadsById.has(vessel.case_id)) {
        result.set(key, { ok: true, caseId: vessel.case_id, method: "case_id" });
      } else {
        result.set(key, {
          ok: false,
          reason: "not_found",
          detail: `Case file ${vessel.case_id} for ${vessel.listed_name} was not returned by /api/leads.`,
        });
      }
      continue;
    }

    // 2. Focus ship maps directly to opening.case_id
    if (vessel.focus) {
      if (identityLeads.length === 0 || leadsById.has(opening.case_id)) {
        result.set(key, { ok: true, caseId: opening.case_id, method: "focus" });
      } else {
        result.set(key, {
          ok: false,
          reason: "not_found",
          detail: `Opening case ${opening.case_id} was not found among identity leads.`,
        });
      }
      continue;
    }

    // 3. Explicit IMO if present on fleet entry
    if (vessel.imo != null) {
      const imoMatches = identityLeads.filter((lead) => lead.imo === vessel.imo);
      if (imoMatches.length === 1) {
        result.set(key, { ok: true, caseId: imoMatches[0].id, method: "imo" });
        continue;
      }
      if (imoMatches.length > 1) {
        result.set(key, {
          ok: false,
          reason: "ambiguous",
          detail: `Multiple identity leads matched IMO ${vessel.imo} for ${vessel.listed_name}.`,
        });
        continue;
      }
    }

    // 4. Exact, unique listed name match + broadcast identity cross-check
    const normListed = normalizeName(vessel.listed_name);
    if ((fleetListedCounts.get(normListed) ?? 0) > 1) {
      result.set(key, {
        ok: false,
        reason: "ambiguous",
        detail: `Multiple vessels in the opening fleet share listed name ${vessel.listed_name}; cannot match uniquely without IMO or case ID.`,
      });
      continue;
    }

    const candidates = identityLeads.filter((lead) => {
      if (lead.listed_name) {
        return normalizeName(lead.listed_name) === normListed;
      }
      const parsed = parseIdentityTitle(lead.title);
      return parsed !== null && normalizeName(parsed.listedName) === normListed;
    });

    if (candidates.length === 0) {
      result.set(key, {
        ok: false,
        reason: "not_found",
        detail: `No identity case file found for ${vessel.listed_name}.`,
      });
      continue;
    }

    if (candidates.length > 1) {
      result.set(key, {
        ok: false,
        reason: "ambiguous",
        detail: `Ambiguous match: ${candidates.length} identity leads share listed name ${vessel.listed_name}.`,
      });
      continue;
    }

    const matched = candidates[0];
    const parsed = parseIdentityTitle(matched.title);
    const candidateBroadcasts = matched.broadcast_name
      ? extractBroadcastNames(matched.broadcast_name)
      : parsed?.broadcastNames ?? [];

    if (!broadcastMatches(vessel.broadcast_name, candidateBroadcasts)) {
      result.set(key, {
        ok: false,
        reason: "mismatch",
        detail: `Broadcast name mismatch for ${vessel.listed_name}: fleet reports "${vessel.broadcast_name ?? "none"}", case lead reports "${candidateBroadcasts.join(", ") || "none"}".`,
      });
      continue;
    }

    result.set(key, { ok: true, caseId: matched.id, method: "listed_name" });
  }

  return result;
}

function findSentenceRowRaw(lead: LeadData | null, keyLabel: string): string | string[] | null {
  if (!lead) return null;
  const target = keyLabel.trim().toLowerCase();
  for (const s of lead.sentences) {
    if (!s.source.rows) continue;
    for (const [k, v] of s.source.rows) {
      if (k.trim().toLowerCase() === target) {
        return v;
      }
    }
  }
  return null;
}

function findSentenceRow(lead: LeadData | null, keyLabel: string): string | null {
  const raw = findSentenceRowRaw(lead, keyLabel);
  if (raw == null) return null;
  const formatted = formatRowValue(raw).trim();
  return formatted || null;
}

export function verifyIdentityLeadForVessel(
  vessel: FleetTanker,
  lead: LeadData,
  opening: OpeningData,
): { ok: true } | { ok: false; reason: string } {
  if (lead.kind !== "identity" || !lead.ships?.A || !Array.isArray(lead.sentences)) {
    return { ok: false, reason: `Lead ${lead.id} is not a valid identity case file.` };
  }

  if (vessel.imo != null && lead.ships.A.imo !== vessel.imo) {
    return {
      ok: false,
      reason: `IMO mismatch: expected ${vessel.imo}, received ${lead.ships.A.imo ?? "none"}.`,
    };
  }

  if (vessel.focus) {
    if (lead.id !== opening.case_id || lead.ships.A.imo !== opening.identity.imo) {
      return {
        ok: false,
        reason: `Focus vessel case mismatch: expected ${opening.case_id} (IMO ${opening.identity.imo}).`,
      };
    }
  }

  const leadListedName = lead.ships.A.listed_name ?? parseIdentityTitle(lead.title)?.listedName ?? null;
  if (normalizeName(leadListedName) !== normalizeName(vessel.listed_name)) {
    return {
      ok: false,
      reason: `Case file listed name "${leadListedName ?? "none"}" does not match "${vessel.listed_name}".`,
    };
  }

  const rowBroadcast =
    findSentenceRowRaw(lead, "AIS name") ?? findSentenceRowRaw(lead, "broadcast name");
  const labelBroadcast = parseIdentityLabel(lead.ships.A.label)?.broadcastNames;
  const titleBroadcast = parseIdentityTitle(lead.title)?.broadcastNames;
  const leadBroadcasts =
    rowBroadcast != null
      ? extractBroadcastNames(rowBroadcast)
      : labelBroadcast ?? titleBroadcast ?? [];

  if (!broadcastMatches(vessel.broadcast_name, leadBroadcasts)) {
    return {
      ok: false,
      reason: `Case file broadcast name "${leadBroadcasts.join(", ") || "none"}" does not match "${vessel.broadcast_name ?? "none"}".`,
    };
  }

  if (vessel.broadcast_flag && lead.ships.A.flag) {
    if (normalizeName(vessel.broadcast_flag) !== normalizeName(lead.ships.A.flag)) {
      return {
        ok: false,
        reason: `Case file broadcast country "${lead.ships.A.flag}" does not match "${vessel.broadcast_flag}".`,
      };
    }
  }

  return { ok: true };
}

function formatCoordinate(lon: number, lat: number): string {
  const latDir = lat >= 0 ? "N" : "S";
  const lonDir = lon >= 0 ? "E" : "W";
  return `${Math.abs(lat).toFixed(4)}° ${latDir}, ${Math.abs(lon).toFixed(4)}° ${lonDir}`;
}

function formatMmsiValue(mmsi: number | number[] | null | undefined): string | null {
  if (mmsi == null) return null;
  if (Array.isArray(mmsi)) {
    const clean = mmsi.filter((n) => Number.isFinite(n));
    return clean.length > 0 ? clean.join(", ") : null;
  }
  return Number.isFinite(mmsi) ? String(mmsi) : null;
}

function extractDestinations(lead: LeadData | null): string[] {
  if (!lead) return [];
  const out = new Set<string>();
  for (const s of lead.sentences) {
    if (s.source.kind !== "static" || !s.source.rows) continue;
    for (const [, rawVal] of s.source.rows) {
      const text = formatRowValue(rawVal).trim();
      if (!text) continue;
      const lastComma = text.lastIndexOf(",");
      const destPart = (lastComma >= 0 ? text.slice(0, lastComma) : text).trim();
      if (destPart && destPart.toLowerCase() !== "no destination") {
        out.add(destPart);
      }
    }
  }
  return [...out];
}

export function extractVesselFacts(
  vessel: FleetTanker,
  lead: LeadData | null,
  opening: OpeningData,
  record: boolean,
): VesselFacts {
  const shipA = lead?.ships?.A ?? null;
  const anchorageMember =
    opening.cluster?.members.find((m) =>
      m.case_id && vessel.case_id
        ? m.case_id === vessel.case_id
        : m.imo != null && vessel.imo != null
          ? m.imo === vessel.imo
          : normalizeName(m.listed_name) === normalizeName(vessel.listed_name),
    ) ?? null;

  const rowBroadcastRaw =
    lead?.comparison?.ais_names ??
    findSentenceRowRaw(lead, "AIS name") ??
    findSentenceRowRaw(lead, "broadcast name");
  const titleBroadcasts = parseIdentityTitle(lead?.title)?.broadcastNames ?? [];
  const labelBroadcasts = parseIdentityLabel(shipA?.label)?.broadcastNames ?? [];
  const broadcastNames =
    rowBroadcastRaw != null
      ? extractBroadcastNames(rowBroadcastRaw)
      : titleBroadcasts.length > 0
        ? titleBroadcasts
        : labelBroadcasts.length > 0
          ? labelBroadcasts
          : extractBroadcastNames(vessel.broadcast_name);

  const imo = shipA?.imo ?? (vessel.focus ? opening.identity.imo : vessel.imo ?? null);
  const imoBothRaw = findSentenceRow(lead, "IMO, both");
  let imoCheckNote: string | null = null;
  if (imoBothRaw) {
    const paren = imoBothRaw.match(/\(([^)]+)\)/);
    if (paren) imoCheckNote = paren[1];
  }

  const mmsi =
    formatMmsiValue(shipA?.mmsi) ??
    (vessel.focus && !record && opening.identity.mmsi != null
      ? String(opening.identity.mmsi)
      : null);

  // CRITICAL: lead.ships.A.flag is b["mmsi_country"] (broadcast MMSI code), NOT OFAC listed flag.
  const listedFlag = vessel.focus
    ? opening.identity.listed_flag
    : findSentenceRow(lead, "OFAC flag");

  const broadcastCountryCode = shipA?.flag ?? vessel.broadcast_flag ?? null;
  const flagDiffers = Boolean(
    listedFlag &&
      broadcastCountryCode &&
      normalizeName(listedFlag) !== normalizeName(broadcastCountryCode),
  );

  const sanctionsProgram =
    findSentenceRow(lead, "OFAC program") ??
    (vessel.focus ? opening.identity.ofac?.program ?? null : null);

  const posRow = findSentenceRow(lead, "positions");
  let positionCount: number | null = null;
  if (posRow && /^\d+$/.test(posRow)) {
    positionCount = Number(posRow);
  } else if (vessel.focus && Number.isFinite(opening.stats.fixes)) {
    positionCount = opening.stats.fixes;
  }

  // Elapsed span and feed uptime are different quantities: never combine them
  // into "X h of Y h", and never clamp the span to the recording total.
  let spanHours = findSentenceRow(lead, "span, first to last fix");
  if (!spanHours && !lead && vessel.focus && (opening.stats.fixes ?? 0) > 1) {
    const span = opening.stats.span_hours ?? opening.stats.heard_hours;
    if (Number.isFinite(span)) spanHours = `${span.toFixed(1)} h`;
  }
  let recordingWindows = findSentenceRow(lead, "recording windows");
  if (!recordingWindows && Number.isFinite(opening.stats.hours)) {
    const n = opening.stats.recording_runs.length;
    recordingWindows = `${opening.stats.hours.toFixed(1)} h total across ${n} window${n === 1 ? "" : "s"}`;
  }

  const medianSpeedKn =
    shipA?.speed_kn_median ?? (vessel.focus ? opening.stats.speed_kn : null);

  const statusSentRow = findSentenceRow(lead, "status sent");
  const navStatus =
    (statusSentRow && statusSentRow.toLowerCase() !== "none" ? statusSentRow : null) ??
    (anchorageMember?.nav_status.length ? anchorageMember.nav_status.join(", ") : null) ??
    shipA?.nav_status ??
    null;

  const destinations = anchorageMember?.destinations.length
    ? anchorageMember.destinations
    : extractDestinations(lead);

  const coordSource = anchorageMember ?? vessel;
  const coordinates =
    !record &&
    coordSource.lon != null &&
    coordSource.lat != null &&
    Number.isFinite(coordSource.lon) &&
    Number.isFinite(coordSource.lat)
      ? formatCoordinate(coordSource.lon, coordSource.lat)
      : null;

  const anchorageLabel =
    vessel.in_cluster && opening.cluster ? opening.cluster.label : null;
  const anchorageNote =
    vessel.in_cluster && opening.cluster ? opening.cluster.note : null;

  const sentences = lead?.sentences ?? [];
  const listingSentences = sentences
    .filter((s) => s.source.kind === "match")
    .map((s) => s.text);
  const observedFromLead = sentences
    .filter((s) => s.source.kind !== "match" && s.source.kind !== "note")
    .map((s) => s.text);
  const observedSentences =
    observedFromLead.length > 0
      ? observedFromLead
      : (lead?.contrary ?? []).filter((c) => /positions? spanning|one position/i.test(c));

  const limitsFromLead = sentences
    .filter((s) => s.source.kind === "note")
    .map((s) => s.text);
  const limitSentences =
    limitsFromLead.length > 0
      ? limitsFromLead
      : (lead?.contrary ?? []).filter((c) => /^Nothing here shows/i.test(c));

  return {
    listedName: vessel.listed_name,
    broadcastName: vessel.broadcast_name ?? (broadcastNames[0] ?? null),
    broadcastNames,
    nameDiffers: lead?.comparison ? lead.comparison.name_differs : vessel.name_differs,
    imo,
    imoCheckNote,
    mmsi,
    listedFlag,
    broadcastCountryCode,
    broadcastLandlocked: Boolean(vessel.broadcast_flag_landlocked),
    flagDiffers,
    vesselType: shipA?.ship_type ?? null,
    lengthM: shipA?.length_m ?? null,
    sanctionsProgram,
    ofacDesignated: vessel.focus ? opening.identity.ofac?.designated ?? null : null,
    ofacLinkedTo: vessel.focus ? opening.identity.ofac?.linked_to ?? null : null,
    medianSpeedKn,
    navStatus,
    destinations,
    coordinates,
    positionCount,
    spanHours,
    recordingWindows,
    ofacSource:
      lead?.listing?.source ??
      findSentenceRow(lead, "OFAC source") ??
      (vessel.focus ? opening.identity.ofac?.source ?? null : null),
    ofacListRead:
      lead?.listing?.retrieved_at ??
      findSentenceRow(lead, "list read") ??
      (vessel.focus ? opening.identity.ofac?.retrieved_at ?? null : null),
    comparisonNote: lead?.comparison?.note ?? null,
    staticReportsSynthesized: Boolean(lead?.comparison?.static_reports_synthesized),
    anchorageLabel,
    anchorageNote,
    observedSentences,
    listingSentences,
    hasListingDiscrepancy: vessel.name_differs || listingSentences.length > 1 || flagDiffers,
    limitSentences,
    author: lead?.author ?? null,
  };
}

export function pickDemoSpotlightVessel(
  opening: OpeningData,
  matchMap: Map<string, VesselMatchResult>,
): FleetTanker | null {
  // Positions are withheld for every vessel in the public demo; then no vessel needs them.
  const positionsWithheld = opening.fleet.every((v) => v.lon == null || v.lat == null);
  const ordered = sortFleet(opening.fleet).filter((vessel) => {
    if (vessel.focus) return false;
    if (!positionsWithheld && (vessel.lon == null || vessel.lat == null)) return false;
    const match = matchMap.get(vesselKey(vessel));
    return Boolean(match?.ok);
  });

  return (
    ordered.find((v) => v.name_differs && !v.in_cluster) ??
    ordered.find((v) => v.name_differs) ??
    ordered.find((v) => !v.in_cluster) ??
    ordered[0] ??
    null
  );
}
