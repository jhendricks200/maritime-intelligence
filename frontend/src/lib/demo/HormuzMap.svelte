<script lang="ts">
  import { onMount, onDestroy, untrack } from "svelte";
  import maplibregl from "maplibre-gl";
  import type { FeatureCollection, LineString, Point } from "geojson";
  import type { GeoJSONSource } from "maplibre-gl";
  import "maplibre-gl/dist/maplibre-gl.css";
  import { measurePadding } from "./mapPadding";
  import VesselMarkers from "./VesselMarkers.svelte";
  import {
    activeCaseLead,
    activeTrack,
    demo,
    isInsideGap,
    registerCameraCapture,
    trackBounds,
    type FleetTanker,
  } from "./store.svelte";
  import { normalizeName } from "./vesselLookup";

  let container: HTMLDivElement | null = $state(null);
  let map = $state.raw<maplibregl.Map | null>(null);
  let loaded = $state(false);

  const GLYPHS = "https://tiles.openfreemap.org/fonts/{fontstack}/{range}.pbf";
  const FONT = ["Noto Sans Regular"];

  function buildHormuzStyle(): object {
    const region = new Intl.DisplayNames("en", { type: "region" });
    const nameField = ["coalesce", ["get", "name:en"], ["get", "name"]];
    return {
      version: 8,
      name: "Hormuz Daylight Hydrographic Atlas",
      glyphs: GLYPHS,
      sources: {
        ofm: {
          type: "vector",
          url: "https://tiles.openfreemap.org/planet",
          attribution:
            '<a href="https://openfreemap.org" target="_blank" rel="noopener">OpenFreeMap</a> ' +
            '<a href="https://www.openmaptiles.org/" target="_blank" rel="noopener">&copy; OpenMapTiles</a> ' +
            'Data from <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap</a>',
        },
      },
      layers: [
        { id: "bg", type: "background", paint: { "background-color": "#f2efe8" } },
        {
          id: "landcover",
          type: "fill",
          source: "ofm",
          "source-layer": "landcover",
          paint: { "fill-color": "#e8e3d8", "fill-opacity": 0.6 },
        },
        {
          id: "water-fill",
          type: "fill",
          source: "ofm",
          "source-layer": "water",
          paint: { "fill-color": "#d8e4ee" },
        },
        {
          id: "water-shelf",
          type: "line",
          source: "ofm",
          "source-layer": "water",
          paint: {
            "line-color": "rgba(130, 165, 194, 0.36)",
            "line-width": 7,
            "line-blur": 5,
          },
        },
        {
          id: "water-edge",
          type: "line",
          source: "ofm",
          "source-layer": "water",
          paint: {
            "line-color": "#8c9aa6",
            "line-width": ["interpolate", ["linear"], ["zoom"], 4, 0.75, 10, 1.3],
          },
        },
        {
          id: "boundary-country",
          type: "line",
          source: "ofm",
          "source-layer": "boundary",
          filter: ["==", ["get", "admin_level"], 2],
          paint: {
            "line-color": "rgba(54, 66, 79, 0.28)",
            "line-width": 0.9,
            "line-dasharray": [4, 4],
          },
        },
        {
          id: "water-name",
          type: "symbol",
          source: "ofm",
          "source-layer": "water_name",
          layout: {
            "text-field": nameField,
            "text-font": FONT,
            "text-size": 12.5,
            "text-letter-spacing": 0.12,
            "symbol-placement": "line",
          },
          paint: {
            "text-color": "#4b677e",
            "text-halo-color": "#d8e4ee",
            "text-halo-width": 1.8,
          },
        },
        {
          id: "ports",
          type: "symbol",
          source: "ofm",
          "source-layer": "place",
          filter: ["in", "name:en", "Dubai", "Sharjah", "Bandar Abbas", "Fujairah"],
          layout: {
            "text-field": nameField,
            "text-font": FONT,
            "text-size": 12,
            "text-variable-anchor": ["left", "right", "top", "bottom"],
            "text-radial-offset": 0.45,
            "text-padding": 2,
          },
          paint: {
            "text-color": "#394854",
            "text-halo-color": "#f2efe8",
            "text-halo-width": 2,
          },
        },
        {
          id: "port-points",
          type: "circle",
          source: "ofm",
          "source-layer": "place",
          filter: ["in", "name:en", "Dubai", "Sharjah", "Bandar Abbas", "Fujairah"],
          paint: {
            "circle-radius": 2.5,
            "circle-color": "#465563",
            "circle-stroke-width": 1,
            "circle-stroke-color": "#fff",
          },
        },
        ...[
          ["Bandar Abbas", region.of("IR"), -9, 0],
          ["Khasab", region.of("OM"), 0, 1.5],
          ["Sharjah", region.of("AE")?.split(" ").map((word) => word[0]).join(""), 7.5, 0.45],
        ].map(([place, label, x, y]) => ({
          id: "region-" + place,
          type: "symbol",
          source: "ofm",
          "source-layer": "place",
          filter: ["==", "name:en", place],
          minzoom: 6,
          maxzoom: 9.3,
          layout: {
            "text-field": label,
            "text-transform": "uppercase",
            "text-font": FONT,
            "text-size": 12,
            "text-letter-spacing": 0.2,
            "text-offset": [x, y],
          },
          paint: {
            "text-color": "#65707a",
            "text-halo-color": "#f2efe8",
            "text-halo-width": 2,
          },
        })),
        {
          id: "strait",
          type: "symbol",
          source: "ofm",
          "source-layer": "place",
          filter: ["==", "name:en", "Khasab"],
          minzoom: 6.5,
          maxzoom: 9.3,
          layout: {
            "text-field": "Strait of Hormuz",
            "text-font": FONT,
            "text-size": 12,
            "text-letter-spacing": 0.09,
            "text-offset": [0, -6],
            "text-rotate": -12,
            "text-max-width": 14,
          },
          paint: {
            "text-color": "#3c607b",
            "text-halo-color": "#d8e4ee",
            "text-halo-width": 2,
          },
        },
      ],
    };
  }

  function bearingDeg(lon1: number, lat1: number, lon2: number, lat2: number): number {
    const rad = Math.PI / 180;
    const dLon = (lon2 - lon1) * rad;
    const y = Math.sin(dLon) * Math.cos(lat2 * rad);
    const x =
      Math.cos(lat1 * rad) * Math.sin(lat2 * rad) -
      Math.sin(lat1 * rad) * Math.cos(lat2 * rad) * Math.cos(dLon);
    return ((Math.atan2(y, x) * 180) / Math.PI + 360) % 360;
  }

  const EMPTY_FC: FeatureCollection = { type: "FeatureCollection", features: [] };

  function displayedTrack() {
    if (demo.selectedVessel !== null) return activeTrack();
    if (demo.beat === "cluster") return null;
    if (demo.opening?.track?.points.length) {
      return {
        points: demo.opening.track.points,
        gaps: demo.opening.track.gaps,
      };
    }
    return null;
  }

  /**
   * Build strictly disjoint heard track segments up to playhead.
   * NEVER draws a line across any gap in [a, b].
   */
  function buildTrackSegments(upTo: number): FeatureCollection<LineString> {
    const tr = displayedTrack();
    if (!tr) return { type: "FeatureCollection", features: [] };
    const { points, gaps } = tr;
    const segs: [number, number][][] = [];
    let cur: [number, number][] = [];
    let prevT: number | null = null;

    for (const [lon, lat, t] of points) {
      if (t > upTo) break;
      const isGapBreak = prevT !== null && gaps.some(([a, b]) => a === prevT && b === t);
      if (isGapBreak) {
        if (cur.length > 1) segs.push(cur);
        cur = [];
      }
      cur.push([lon, lat]);
      prevT = t;
    }
    if (cur.length > 1) segs.push(cur);

    return {
      type: "FeatureCollection",
      features: segs.map((coords) => ({
        type: "Feature",
        properties: {},
        geometry: { type: "LineString", coordinates: coords },
      })),
    };
  }

  /**
   * Open-ring fix markers marking ONLY real fixes before and after a gap (never bridged).
   */
  function buildGapEndpoints(upTo: number): FeatureCollection<Point> {
    const tr = displayedTrack();
    if (!tr) return { type: "FeatureCollection", features: [] };
    const byT = new Map(tr.points.map((p) => [p[2], p]));
    const features: FeatureCollection<Point>["features"] = [];
    for (const [a, b] of tr.gaps) {
      const pA = byT.get(a);
      const pB = byT.get(b);
      if (pA && a <= upTo) {
        features.push({
          type: "Feature",
          properties: { kind: "lost" },
          geometry: { type: "Point", coordinates: [pA[0], pA[1]] },
        });
      }
      if (pB && b <= upTo) {
        features.push({
          type: "Feature",
          properties: { kind: "resumed" },
          geometry: { type: "Point", coordinates: [pB[0], pB[1]] },
        });
      }
    }
    return { type: "FeatureCollection", features };
  }

  function buildHeardFixes(upTo: number): FeatureCollection<Point> {
    const tr = displayedTrack();
    if (!tr) return { type: "FeatureCollection", features: [] };
    return {
      type: "FeatureCollection",
      features: tr.points
        .filter(([, , t]) => t <= upTo)
        .map(([lon, lat, t]) => ({
          type: "Feature",
          properties: { t },
          geometry: { type: "Point", coordinates: [lon, lat] },
        })),
    };
  }

  function activeShip(upTo: number) {
    const o = demo.opening;
    if (!o || !o.track.points.length) return null;
    const isFocusReplay =
      demo.selectedVessel === null || demo.selectedVessel.focus;
    const effectiveUpTo = isFocusReplay ? upTo : o.track.points[o.track.points.length - 1][2];
    if (isFocusReplay && isInsideGap(effectiveUpTo)) return null;

    let prev: [number, number, number] | null = null;
    let cur: [number, number, number] | null = null;
    for (const pt of o.track.points) {
      if (pt[2] > effectiveUpTo) break;
      prev = cur;
      cur = pt;
    }
    if (!cur) return null;

    const heading =
      prev &&
      (prev[0] !== cur[0] || prev[1] !== cur[1]) &&
      !o.track.gaps.some(([a, b]) => a === prev![2] && b === cur![2])
        ? bearingDeg(prev[0], prev[1], cur[0], cur[1])
        : null;

    return { lon: cur[0], lat: cur[1], heading };
  }

  function buildTrafficPoints(): FeatureCollection<Point> {
    const pts = demo.opening?.traffic ?? [];
    return {
      type: "FeatureCollection",
      features: pts.map(([lon, lat]) => ({
        type: "Feature",
        properties: {},
        geometry: { type: "Point", coordinates: [lon, lat] },
      })),
    };
  }

  function initSourcesAndLayers(m: maplibregl.Map) {
    const ensureSrc = (id: string) => {
      if (!m.getSource(id)) m.addSource(id, { type: "geojson", data: EMPTY_FC });
    };
    for (const id of ["src-traffic", "src-track", "src-fixes", "src-gap-ends"]) {
      ensureSrc(id);
    }

    if (!m.getLayer("lyr-traffic")) {
      m.addLayer({
        id: "lyr-traffic",
        type: "circle",
        source: "src-traffic",
        paint: {
          "circle-radius": 2,
          "circle-color": "#6c8094",
          "circle-opacity": 0.42,
        },
      });
    }

    if (!m.getLayer("lyr-track-casing")) {
      m.addLayer({
        id: "lyr-track-casing",
        type: "line",
        source: "src-track",
        layout: { "line-cap": "round", "line-join": "round" },
        paint: {
          "line-color": "#fbfaf7",
          "line-width": 5.8,
          "line-opacity": 0.88,
        },
      });
    }
    if (!m.getLayer("lyr-track-line")) {
      m.addLayer({
        id: "lyr-track-line",
        type: "line",
        source: "src-track",
        layout: { "line-cap": "round", "line-join": "round" },
        paint: {
          "line-color": "#d6301d",
          "line-width": 3,
          "line-opacity": 0.98,
        },
      });
    }

    if (!m.getLayer("lyr-fixes")) {
      m.addLayer({
        id: "lyr-fixes",
        type: "circle",
        source: "src-fixes",
        paint: {
          "circle-radius": 3.2,
          "circle-color": "#d6301d",
          "circle-stroke-color": "#fbfaf7",
          "circle-stroke-width": 1.3,
          "circle-opacity": 0.85,
        },
      });
    }
    if (!m.getLayer("lyr-gap-ends")) {
      m.addLayer({
        id: "lyr-gap-ends",
        type: "circle",
        source: "src-gap-ends",
        paint: {
          "circle-radius": 6,
          "circle-color": "#fbfaf7",
          "circle-stroke-color": "#d6301d",
          "circle-stroke-width": 2.2,
          "circle-opacity": 1,
        },
      });
    }
  }

  function syncData() {
    if (!loaded || !map || !demo.opening) return;
    const [, end] = trackBounds();
    const upTo = demo.selectedVessel === null && demo.beat === "fleet" ? end : demo.playhead;
    (map.getSource("src-track") as GeoJSONSource | undefined)?.setData(buildTrackSegments(upTo));
    (map.getSource("src-fixes") as GeoJSONSource | undefined)?.setData(buildHeardFixes(upTo));
    (map.getSource("src-gap-ends") as GeoJSONSource | undefined)?.setData(buildGapEndpoints(upTo));
  }

  function syncBeatEmphasis() {
    if (!loaded || !map) return;
    const investigating = demo.selectedVessel !== null;
    const showTrack = investigating
      ? activeTrack() !== null
      : demo.beat !== "cluster";
    const showTraffic = investigating || demo.beat !== "cluster";

    if (map.getLayer("lyr-traffic")) {
      map.setLayoutProperty("lyr-traffic", "visibility", showTraffic ? "visible" : "none");
    }
    for (const layer of ["lyr-track-casing", "lyr-track-line", "lyr-fixes", "lyr-gap-ends"]) {
      if (map.getLayer(layer)) {
        map.setLayoutProperty(layer, "visibility", showTrack ? "visible" : "none");
      }
    }

    const isFleet = !investigating && demo.beat === "fleet";
    const isCase = investigating ? demo.investigationView === "case" : demo.beat === "case";
    const selSentence = activeCaseLead()?.sentences.find(
      (s) => s.id === demo.selectedSentenceId,
    );
    const highlightTrack = isCase && selSentence?.source.kind === "track";

    const setOp = (layer: string, prop: string, val: number) => {
      if (map?.getLayer(layer)) {
        map.setPaintProperty(layer, prop as never, val);
      }
    };

    setOp("lyr-track-line", "line-opacity", isFleet ? 0.55 : 0.98);
    setOp("lyr-track-casing", "line-opacity", highlightTrack ? 1 : isFleet ? 0.55 : 0.88);
    setOp("lyr-fixes", "circle-opacity", highlightTrack ? 1 : isCase ? 0.9 : 0.72);
  }

  /** Hormuz study box (24.5–27.0 N, 55.5–58.5 E), same as backend config.HORMUZ_BBOX. */
  const HORMUZ_BOUNDS: [[number, number], [number, number]] = [
    [55.5, 24.5],
    [58.5, 27.0],
  ];

  /**
   * MapLibre adds any persistent transform padding (set by an earlier easeTo with
   * `padding`) to every later fitBounds. This component never relies on persistent
   * padding, so clear it before each new scene.
   */
  function clearPersistentPadding() {
    if (!map) return;
    const p = map.getPadding();
    if (p.top || p.right || p.bottom || p.left) {
      map.setPadding({ top: 0, right: 0, bottom: 0, left: 0 });
    }
  }

  function motion(duration: number): number {
    return window.matchMedia("(prefers-reduced-motion: reduce)").matches ? 0 : duration;
  }

  function frameCamera(wide = false, duration = 1100) {
    if (!map || !demo.opening) return;
    clearPersistentPadding();
    const { track, fleet, cluster } = demo.opening;
    const anchorage = demo.beat === "cluster" && cluster;
    const overview = demo.beat === "fleet";
    const coords: [number, number][] = [];
    if (anchorage) {
      for (const m of cluster.members) {
        if (m.lon != null && m.lat != null) coords.push([m.lon, m.lat]);
      }
    } else {
      for (const [lon, lat] of track.points) coords.push([lon, lat]);
    }
    if (overview || demo.beat === "ship") {
      for (const ship of fleet) {
        if (ship.lon != null && ship.lat != null) coords.push([ship.lon, ship.lat]);
      }
    }
    const bounds = new maplibregl.LngLatBounds();
    if (coords.length) for (const coord of coords) bounds.extend(coord);
    else for (const corner of HORMUZ_BOUNDS) bounds.extend(corner);
    if (wide && coords.length) {
      const dx = (bounds.getEast() - bounds.getWest()) * 0.27;
      const dy = (bounds.getNorth() - bounds.getSouth()) * 0.27;
      bounds.extend([bounds.getWest() - dx, bounds.getNorth() + dy]);
      bounds.extend([bounds.getEast() + dx, bounds.getSouth() - dy]);
    }
    map.fitBounds(bounds, {
      padding: measurePadding(container, anchorage ? 40 : 24),
      duration: motion(duration),
      linear: true,
      maxZoom: !coords.length ? 8 : anchorage ? 11.5 : overview ? 8.2 : 8.5,
    });
  }

  function focusOnVessel(vessel: FleetTanker, duration = 750) {
    if (!map || !demo.opening) return;
    clearPersistentPadding();
    const animMs = motion(duration);

    if (vessel.focus && demo.opening.track.points.length) {
      const bounds = new maplibregl.LngLatBounds();
      for (const [lon, lat] of demo.opening.track.points) bounds.extend([lon, lat]);
      for (const ship of demo.opening.fleet) {
        if (ship.lon != null && ship.lat != null) bounds.extend([ship.lon, ship.lat]);
      }
      map.fitBounds(bounds, {
        padding: measurePadding(container, 24),
        duration: animMs,
        linear: true,
        maxZoom: 8.5,
      });
      return;
    }

    const member = vessel.in_cluster ? clusterMemberFor(vessel) : null;
    const lon = member?.lon ?? vessel.lon;
    const lat = member?.lat ?? vessel.lat;
    if (lon == null || lat == null) {
      frameCamera(false, duration);
      return;
    }

    const currentZoom = map.getZoom();
    const targetZoom = vessel.in_cluster
      ? Math.min(11.1, Math.max(currentZoom, 10.3))
      : Math.min(9.0, Math.max(currentZoom, 8.2));

    // Centre the vessel in the usable rectangle with a one-off offset, so no
    // padding persists into the next scene.
    const pad = measurePadding(container, 24);
    map.easeTo({
      center: [lon, lat],
      zoom: targetZoom,
      offset: [(pad.left - pad.right) / 2, (pad.top - pad.bottom) / 2],
      duration: animMs,
      easing: (t) => 1 - Math.pow(1 - t, 3),
    });
  }

  /** Cluster member for a fleet vessel, by case id, then IMO, then exact listed name. */
  function clusterMemberFor(vessel: FleetTanker) {
    const members = demo.opening?.cluster?.members ?? [];
    return (
      (vessel.case_id ? members.find((m) => m.case_id === vessel.case_id) : undefined) ??
      (vessel.imo != null ? members.find((m) => m.imo === vessel.imo) : undefined) ??
      members.find((m) => normalizeName(m.listed_name) === normalizeName(vessel.listed_name)) ??
      null
    );
  }

  onMount(() => {
    if (!container || !demo.opening) return;
    const m = new maplibregl.Map({
      container,
      style: buildHormuzStyle() as maplibregl.StyleSpecification,
      center:
        (demo.opening.track.points[0]?.slice(0, 2) as [number, number] | undefined) ?? [57.0, 25.75],
      zoom: 7.7,
      attributionControl: false,
    });
    map = m;

    registerCameraCapture(() => {
      const c = m.getCenter();
      return {
        center: [c.lng, c.lat],
        zoom: m.getZoom(),
        bearing: m.getBearing(),
        pitch: m.getPitch(),
      };
    });

    if (demo.selectedVessel) {
      focusOnVessel(demo.selectedVessel, 0);
    } else {
      frameCamera(
        demo.beat === "ship" && !window.matchMedia("(prefers-reduced-motion: reduce)").matches,
        0,
      );
    }
    // Basemap attribution is shown in CreditsBar (always visible, never covered by panels).

    m.on("resize", () => {
      if (demo.selectedVessel) focusOnVessel(demo.selectedVessel, 0);
      else frameCamera(false, 0);
    });
    m.on("load", () => {
      if (!map) return;
      initSourcesAndLayers(map);
      (map.getSource("src-traffic") as GeoJSONSource).setData(buildTrafficPoints());
      loaded = true;
    });
  });

  onDestroy(() => {
    registerCameraCapture(null);
    if (map) {
      map.remove();
      map = null;
    }
  });

  $effect(() => {
    syncData();
  });

  $effect(() => {
    syncBeatEmphasis();
  });

  $effect(() => {
    if (!loaded || !map) return;
    const intent = demo.cameraIntent;
    void demo.shipReplay;

    return untrack(() => {
      const m = map!;
      const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      let cleanup: (() => void) | undefined;

      // Wait one frame so panels mounted by this state change are in the layout
      // before measurePadding(container) measures them.
      const raf = requestAnimationFrame(() => {
        cleanup = runScene();
      });
      return () => {
        cancelAnimationFrame(raf);
        cleanup?.();
      };

      function runScene(): (() => void) | undefined {
        if (intent.kind === "vessel") {
          focusOnVessel(intent.vessel, 750);
          return;
        }

        if (intent.kind === "restore") {
          if (intent.camera) {
            clearPersistentPadding();
            m.easeTo({
              center: intent.camera.center,
              zoom: intent.camera.zoom,
              bearing: intent.camera.bearing,
              pitch: intent.camera.pitch,
              duration: reduced ? 0 : 700,
              easing: (t) => 1 - Math.pow(1 - t, 3),
            });
          } else {
            frameCamera(false, 700);
          }
          return;
        }

        if (demo.beat !== "ship" || reduced) {
          frameCamera(false, 950);
          return;
        }

        frameCamera(true, demo.shipReplay ? 800 : 0);
        const timer = window.setTimeout(() => frameCamera(false, 2100), 1650);
        const cancelIntro = () => window.clearTimeout(timer);
        m.on("dragstart", cancelIntro);
        m.on("wheel", cancelIntro);
        m.on("touchstart", cancelIntro);
        return () => {
          cancelIntro();
          m.off("dragstart", cancelIntro);
          m.off("wheel", cancelIntro);
          m.off("touchstart", cancelIntro);
        };
      }
    });
  });
</script>

<div class="hormuz-map" bind:this={container}></div>

{#if loaded && map && demo.opening}
  {#key demo.beat}
    <VesselMarkers {map} active={activeShip(demo.playhead)} />
  {/key}
{/if}

<style>
  .hormuz-map {
    position: absolute;
    inset: 0;
    width: 100%;
    height: 100%;
    background: var(--sea);
  }
  @media (max-width: 960px) {
    .hormuz-map :global(.maplibregl-ctrl-bottom-right) {
      bottom: auto !important;
      top: 95px;
      right: auto !important;
      left: 12px;
    }
    .hormuz-map :global(.maplibregl-ctrl-attrib) {
      font-size: 10px !important;
      padding-block: 2px !important;
    }
  }
</style>
