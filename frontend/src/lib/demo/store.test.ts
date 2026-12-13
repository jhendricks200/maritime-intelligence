import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import snapshot from "./__fixtures__/synthetic-api.json";
import {
  DEMO_TIMING,
  demo,
  demoSchedule,
  loadDemoData,
  practiceDecision,
  selectVessel,
  setBeat,
  stopAutoDemo,
  submitDecision,
} from "./store.svelte";

// Synthetic public-API responses (backend ship_tracker.demo_fixture). No real vessel data.
const api = snapshot as unknown as Record<string, unknown>;

type Route = (url: string, init?: RequestInit) => Promise<Response> | Response;

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const fromSnapshot: Route = (url) => {
  const body = api[url];
  return body === undefined ? json({ detail: "not found" }, 404) : json(structuredClone(body));
};

let route: Route = fromSnapshot;
const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) =>
  Promise.resolve(route(String(input), init)),
);

beforeEach(() => {
  route = fromSnapshot;
  fetchMock.mockClear();
  vi.stubGlobal("fetch", fetchMock);
  window.sessionStorage.clear();
});

afterEach(() => {
  stopAutoDemo();
  vi.unstubAllGlobals();
});

describe("loading", () => {
  it("loads the synthetic opening and marks it as synthetic practice data", async () => {
    await loadDemoData();
    expect(demo.error).toBeNull();
    expect(demo.opening?.fleet.length).toBe(16);
    expect(demo.synthetic).toBe(true);
    expect(demo.reviewMode).toBe("practice");
  });

  it("shows a clear error, and no ships, when the API is unavailable", async () => {
    route = (url) =>
      url.startsWith("/api/opening")
        ? json({ detail: "Case data is not available" }, 503)
        : fromSnapshot(url);
    await loadDemoData();
    expect(demo.error).toBe("Can't load the ship data");
    expect(demo.errorDetail).toMatch(/503/);
    expect(demo.opening).toBeNull();
  });

  it("treats a network failure the same way", async () => {
    route = () => {
      throw new TypeError("Failed to fetch");
    };
    await loadDemoData();
    expect(demo.error).toBe("Can't load the ship data");
    expect(demo.opening).toBeNull();
  });
});

describe("vessel selection", () => {
  it("keeps only the last of several rapid selections", async () => {
    await loadDemoData();
    const fleet = demo.opening!.fleet.filter((v) => !v.focus);
    const [slow, fast] = [fleet[0], fleet[1]];

    let releaseSlow: () => void = () => {};
    const slowGate = new Promise<void>((r) => (releaseSlow = r));
    route = async (url) => {
      if (url === `/api/leads/${slow.case_id}`) await slowGate;
      return fromSnapshot(url);
    };

    const first = selectVessel(slow);
    const second = selectVessel(fast);
    await second;
    releaseSlow();
    await first;

    expect(demo.selectedVessel?.case_id).toBe(fast.case_id);
    expect(demo.selectedLead?.id).toBe(fast.case_id);
    expect(demo.vesselError).toBeNull();
  });

  it("reports an unavailable case file without showing another vessel's data", async () => {
    await loadDemoData();
    const target = demo.opening!.fleet.find((v) => !v.focus)!;
    route = (url) =>
      url === `/api/leads/${target.case_id}` ? json({ detail: "unavailable" }, 503) : fromSnapshot(url);
    await selectVessel(target);
    expect(demo.selectedLead).toBeNull();
    expect(demo.vesselError).toMatch(/503/);
  });
});

describe("practice review", () => {
  it("never sends a decision to the server and keeps it in this tab", async () => {
    await loadDemoData();
    setBeat("case");
    const caseId = demo.openingLead!.id;
    fetchMock.mockClear();

    await submitDecision(caseId, "escalate");

    const posts = fetchMock.mock.calls.filter(([, init]) => init?.method && init.method !== "GET");
    expect(posts).toHaveLength(0);
    expect(practiceDecision(caseId)).toBe("escalate");
    expect(demo.openingLead?.decision).toBe("escalate");

    await submitDecision(caseId, "undo");
    expect(practiceDecision(caseId)).toBeNull();
  });

  it("starts clean in a fresh tab (separate sessionStorage)", async () => {
    window.sessionStorage.setItem(`shiptracker.practice.${(api["/api/opening?area=hormuz"] as { case_id: string }).case_id}`, "dismiss");
    window.sessionStorage.clear(); // a second browser or tab has its own storage
    await loadDemoData();
    expect(demo.openingLead?.decision).toBeNull();
  });
});

describe("guided demo timing", () => {
  it("lets the fleet list finish and hold before the spotlight", () => {
    const at = demoSchedule();
    const listDone = at.fleetAt + DEMO_TIMING.fleetScrollDelay + DEMO_TIMING.fleetScroll;
    expect(at.spotlightAt).toBeGreaterThanOrEqual(listDone + 1000);
    expect(at.clusterAt).toBeGreaterThan(at.spotlightAt);
    expect(at.caseAt).toBeGreaterThan(at.clusterAt);
    expect(Math.max(...at.sentenceAt)).toBeLessThan(at.endAt);
  });
});
