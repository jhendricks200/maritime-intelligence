import { describe, expect, it } from "vitest";
import snapshot from "./__fixtures__/synthetic-api.json";
import type { FleetTanker, LeadData, OpeningData } from "./store.svelte";
import {
  buildVesselCaseLookup,
  extractVesselFacts,
  parseIdentityTitle,
  verifyIdentityLeadForVessel,
  vesselKey,
  type LeadSummary,
} from "./vesselLookup";

// Synthetic public-API responses produced by backend ship_tracker.demo_fixture.
// Every name starts with SYN; IMOs are 10001xx test numbers. No real vessel data.
const api = snapshot as unknown as Record<string, unknown>;
const opening = () => structuredClone(api["/api/opening?area=hormuz"]) as OpeningData;
const leads = () => (structuredClone(api["/api/leads"]) as { leads: LeadSummary[] }).leads;
const lead = (id: string) => structuredClone(api[`/api/leads/${id}`]) as LeadData;

describe("buildVesselCaseLookup", () => {
  it("maps every fleet vessel to its own case by stable case id", () => {
    const o = opening();
    const map = buildVesselCaseLookup(o, leads());
    const caseIds = new Set<string>();
    for (const v of o.fleet) {
      const m = map.get(vesselKey(v));
      expect(m?.ok, v.listed_name).toBe(true);
      if (m?.ok) {
        expect(m.method).toBe("case_id");
        caseIds.add(m.caseId);
      }
    }
    expect(caseIds.size).toBe(o.fleet.length);
    expect(o.fleet.length).toBe(16);
  });

  it("keeps vessels that broadcast the same AIS name apart", () => {
    const o = opening();
    const twins = o.fleet.filter((v) => v.broadcast_name === "SYN CEDAR");
    expect(twins.length).toBe(2);
    const map = buildVesselCaseLookup(o, leads());
    const [a, b] = twins.map((v) => map.get(vesselKey(v)));
    expect(a?.ok && b?.ok).toBe(true);
    if (a?.ok && b?.ok) expect(a.caseId).not.toBe(b.caseId);
  });

  it("refuses to guess when two vessels share a listed name and no id is available", () => {
    const o = opening();
    const strip = (v: FleetTanker): FleetTanker => ({ ...v, case_id: undefined, imo: null, focus: false });
    const first = strip(o.fleet[3]);
    const second = { ...strip(o.fleet[4]), listed_name: first.listed_name };
    o.fleet = [first, second];
    const map = buildVesselCaseLookup(o, leads());
    for (const v of o.fleet) {
      const m = map.get(vesselKey(v));
      expect(m?.ok).toBe(false);
      if (m && !m.ok) expect(m.reason).toBe("ambiguous");
    }
  });

  it("reports a missing case instead of substituting another (partial data)", () => {
    const o = opening();
    const target = o.fleet.find((v) => !v.focus)!;
    const remaining = leads().filter((l) => l.id !== target.case_id);
    const m = buildVesselCaseLookup(o, remaining).get(vesselKey(target));
    expect(m?.ok).toBe(false);
    if (m && !m.ok) expect(m.reason).toBe("not_found");
  });

  it("falls back to a unique IMO when case ids are absent", () => {
    const o = opening();
    const v = { ...o.fleet.find((x) => !x.focus)!, case_id: undefined };
    o.fleet = [v];
    const m = buildVesselCaseLookup(o, leads()).get(vesselKey(v));
    expect(m?.ok).toBe(true);
    if (m?.ok) expect(m.method).toBe("imo");
  });
});

describe("case files", () => {
  it("verify against their fleet vessel", () => {
    const o = opening();
    for (const v of o.fleet) {
      const result = verifyIdentityLeadForVessel(v, lead(v.case_id!), o);
      expect(result, v.listed_name).toEqual({ ok: true });
    }
  });

  it("never use the wording the audit flagged", () => {
    const banned = [
      /\bh of \d/i,
      /most of its day/i,
      /holding position/i,
      /\b(aframax|suezmax|vlcc|panamax|lr2|mr tanker)\b/i,
      /\bAI-generated\b/i,
    ];
    for (const l of leads()) {
      const text = JSON.stringify(lead(l.id));
      for (const re of banned) expect(text, `${l.id} ${re}`).not.toMatch(re);
    }
  });

  it("label names as OFAC listing and AIS name, with no rename order implied", () => {
    for (const l of leads()) {
      const full = lead(l.id);
      const rows = full.sentences.flatMap((s) => s.source.rows ?? []).map(([k]) => k);
      expect(rows).toContain("OFAC listing");
      expect(rows).toContain("AIS name");
      const note = full.comparison?.note ?? "";
      if (full.comparison?.name_differs) {
        expect(note).toMatch(/does not show when, or in what order/);
      } else {
        expect(note).toMatch(/matches the OFAC listing/);
      }
    }
  });
});

describe("extractVesselFacts", () => {
  it("separates first-to-last span from recording windows", () => {
    const o = opening();
    const focus = o.fleet.find((v) => v.focus)!;
    const facts = extractVesselFacts(focus, lead(focus.case_id!), o, false);
    expect(facts.spanHours).not.toBeNull();
    expect(facts.recordingWindows).toMatch(/94\.4 h total across 2 windows/);
    // The span may exceed feed uptime when it crosses the break; it is never clamped.
    expect(parseFloat(String(facts.spanHours))).toBeGreaterThan(94.4);
    expect(JSON.stringify(facts)).not.toMatch(/\bh of \d/);
  });

  it("gives a single fix a count and no duration", () => {
    const o = opening();
    const single = o.fleet.find((v) => v.listed_name === "SYN OPAL")!;
    const facts = extractVesselFacts(single, lead(single.case_id!), o, false);
    expect(facts.spanHours ?? null).toBeNull();
  });

  it("does not infer a vessel class from length", () => {
    const o = opening();
    for (const v of o.fleet) {
      const facts = extractVesselFacts(v, lead(v.case_id!), o, false) as Record<string, unknown>;
      expect("sizeClass" in facts || "tankerClass" in facts).toBe(false);
    }
  });
});

describe("parseIdentityTitle", () => {
  it("understands matching-name titles", () => {
    const parsed = parseIdentityTitle("SYN UMBER, listed under the same name");
    expect(parsed?.listedName).toBe("SYN UMBER");
  });
});
