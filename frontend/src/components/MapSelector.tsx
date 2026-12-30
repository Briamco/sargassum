"use client";

import { useEffect, useRef, useState } from "react";
import { Eye, Layers } from "lucide-react";
import type { DisplayMode, GeoPoint, ViewportBBox } from "@/types/prediction";

interface MapSelectorProps {
  pointA: GeoPoint | null;
  pointB: GeoPoint | null;
  resultGeojson: GeoJSON.FeatureCollection | null;
  onSelectPoint: (pt: GeoPoint) => void;
  onMovePointA: (pt: GeoPoint) => void;
  onMovePointB: (pt: GeoPoint) => void;
  onViewportChange?: (bbox: ViewportBBox) => void;
  displayMode?: DisplayMode | null;
  showAllViewportRafts?: boolean;
  onToggleShowAll?: () => void;
  viewportRaftsCount?: number;
  threateningRaftsCount?: number;
  isMobile?: boolean;
  topRightSlot?: React.ReactNode;
}

function formatPopupEta(utcIso: unknown, astFallback: unknown): string {
  if (typeof utcIso === "string" && utcIso) {
    const dt = new Date(utcIso);
    if (!Number.isNaN(dt.getTime())) {
      return new Intl.DateTimeFormat("es", {
        year: "numeric",
        month: "2-digit",
        day: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
        timeZoneName: "short",
      }).format(dt);
    }
  }
  if (typeof astFallback === "string" && astFallback) return astFallback;
  return "Sin impacto en tramo";
}

type BasemapMode = "light" | "satellite";

const EMPTY_FC: GeoJSON.FeatureCollection = { type: "FeatureCollection", features: [] };

const BASEMAP_STYLES: Record<BasemapMode, GeoJSON.FeatureCollection | Record<string, unknown>> = {
  light: {
    version: 8,
    sources: {
      esriTopo: {
        type: "raster",
        tiles: [
          "https://server.arcgisonline.com/ArcGIS/rest/services/World_Topo_Map/MapServer/tile/{z}/{y}/{x}",
        ],
        tileSize: 256,
        attribution: "Tiles &copy; Esri",
      },
    },
    layers: [{ id: "esri-topo-layer", type: "raster", source: "esriTopo" }],
  },
  satellite: {
    version: 8,
    sources: {
      esri: {
        type: "raster",
        tiles: [
          "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
        ],
        tileSize: 256,
        attribution: "Tiles &copy; Esri &mdash; Source: Esri, Maxar, Earthstar Geographics",
      },
    },
    layers: [{ id: "esri-layer", type: "raster", source: "esri" }],
  },
};

function createMarkerElement(label: string, colorClass: string): HTMLDivElement {
  const el = document.createElement("div");
  el.className = `flex h-8 w-8 cursor-grab items-center justify-center rounded-full border-2 border-white text-xs font-bold text-white shadow-lg transition-transform hover:scale-110 active:cursor-grabbing ${colorClass}`;
  el.textContent = label;
  el.title = `Punto ${label} (arrastra para ajustar)`;
  el.setAttribute("role", "button");
  el.setAttribute("aria-label", `Marcador Punto ${label}`);
  return el;
}

function buildRoleFilter(
  role: string,
  focusOnly: boolean
): import("maplibre-gl").FilterSpecification {
  if (focusOnly) {
    return ["all", ["==", ["get", "role"], role], ["==", ["get", "impacts_corridor"], true]];
  }
  return ["==", ["get", "role"], role];
}

function collectBounds(
  fc: GeoJSON.FeatureCollection,
  focusOnly = false
): [[number, number], [number, number]] | null {
  let minLon = Infinity;
  let minLat = Infinity;
  let maxLon = -Infinity;
  let maxLat = -Infinity;

  const visit = (coords: unknown) => {
    if (!Array.isArray(coords) || coords.length === 0) return;
    if (typeof coords[0] === "number" && typeof coords[1] === "number") {
      const lon = coords[0];
      const lat = coords[1];
      if (Number.isFinite(lon) && Number.isFinite(lat)) {
        minLon = Math.min(minLon, lon);
        minLat = Math.min(minLat, lat);
        maxLon = Math.max(maxLon, lon);
        maxLat = Math.max(maxLat, lat);
      }
      return;
    }
    for (const child of coords) visit(child);
  };

  for (const feat of fc.features) {
    if (focusOnly) {
      const props = (feat.properties ?? {}) as Record<string, unknown>;
      const role = props.role;
      const keep =
        role === "corridor" || role === "segment" || props.impacts_corridor === true;
      if (!keep) continue;
    }
    if (feat.geometry && "coordinates" in feat.geometry) {
      visit(feat.geometry.coordinates);
    }
  }

  if (!Number.isFinite(minLon)) return null;
  return [
    [minLon, minLat],
    [maxLon, maxLat],
  ];
}

export function MapSelector({
  pointA,
  pointB,
  resultGeojson,
  onSelectPoint,
  onMovePointA,
  onMovePointB,
  onViewportChange,
  displayMode = null,
  showAllViewportRafts = false,
  onToggleShowAll,
  viewportRaftsCount = 0,
  threateningRaftsCount = 0,
  isMobile = false,
  topRightSlot,
}: MapSelectorProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<import("maplibre-gl").Map | null>(null);
  const maplibreglRef = useRef<typeof import("maplibre-gl") | null>(null);
  const navControlRef = useRef<import("maplibre-gl").NavigationControl | null>(null);
  const markerARef = useRef<import("maplibre-gl").Marker | null>(null);
  const markerBRef = useRef<import("maplibre-gl").Marker | null>(null);
  const [mapReady, setMapReady] = useState(false);
  const [webglError, setWebglError] = useState(false);
  const [basemap, setBasemap] = useState<BasemapMode>("light");

  const focusOnly = displayMode === "corridor_impact" && !showAllViewportRafts;
  const hasExtraViewportRafts =
    displayMode === "corridor_impact" && viewportRaftsCount > threateningRaftsCount;

  const onSelectPointRef = useRef(onSelectPoint);
  const onMovePointARef = useRef(onMovePointA);
  const onMovePointBRef = useRef(onMovePointB);
  const onViewportChangeRef = useRef(onViewportChange);
  const resultRef = useRef(resultGeojson);
  const focusOnlyRef = useRef(focusOnly);

  onSelectPointRef.current = onSelectPoint;
  onMovePointARef.current = onMovePointA;
  onMovePointBRef.current = onMovePointB;
  onViewportChangeRef.current = onViewportChange;
  resultRef.current = resultGeojson;
  focusOnlyRef.current = focusOnly;

  const applyFilters = (map: import("maplibre-gl").Map, focused: boolean) => {
    const pairs: [string, string][] = [
      ["trajectory-line", "trajectory"],
      ["raft-fill", "raft"],
      ["raft-outline", "raft"],
      ["impact-points", "impact_point"],
    ];
    for (const [layerId, role] of pairs) {
      if (map.getLayer(layerId)) {
        map.setFilter(layerId, buildRoleFilter(role, focused));
      }
    }
  };

  const ensureLayers = (map: import("maplibre-gl").Map, ml: typeof import("maplibre-gl")) => {
    if (!map.getSource("prediction")) {
      map.addSource("prediction", {
        type: "geojson",
        data: resultRef.current ?? EMPTY_FC,
      });
      map.addLayer({
        id: "corridor-fill",
        type: "fill",
        source: "prediction",
        filter: ["==", ["get", "role"], "corridor"],
        paint: {
          "fill-color": "#0ea5e9",
          "fill-opacity": 0.22,
        },
      });
      map.addLayer({
        id: "corridor-outline",
        type: "line",
        source: "prediction",
        filter: ["==", ["get", "role"], "corridor"],
        paint: {
          "line-color": "#0369a1",
          "line-width": 2,
        },
      });
      map.addLayer({
        id: "segment-line",
        type: "line",
        source: "prediction",
        filter: ["==", ["get", "role"], "segment"],
        paint: {
          "line-color": "#10b981",
          "line-width": 4,
        },
      });
      map.addLayer({
        id: "trajectory-line",
        type: "line",
        source: "prediction",
        filter: buildRoleFilter("trajectory", focusOnlyRef.current),
        paint: {
          "line-color": [
            "step",
            ["coalesce", ["get", "prob_varamiento_pct"], 0],
            "#2563eb",
            30,
            "#f59e0b",
            70,
            "#ef4444",
          ],
          "line-width": 2.3,
          "line-dasharray": [1.5, 1.5],
          "line-opacity": 0.92,
        },
      });
      map.addLayer({
        id: "raft-fill",
        type: "fill",
        source: "prediction",
        filter: buildRoleFilter("raft", focusOnlyRef.current),
        paint: {
          "fill-color": "#b45309",
          "fill-opacity": 0.65,
        },
      });
      map.addLayer({
        id: "raft-outline",
        type: "line",
        source: "prediction",
        filter: buildRoleFilter("raft", focusOnlyRef.current),
        paint: {
          "line-color": [
            "case",
            ["==", ["get", "is_nearest"], true],
            "#facc15",
            "#78350f",
          ],
          "line-width": [
            "case",
            ["==", ["get", "is_nearest"], true],
            3,
            1.5,
          ],
        },
      });
      map.addLayer({
        id: "impact-points",
        type: "circle",
        source: "prediction",
        filter: buildRoleFilter("impact_point", focusOnlyRef.current),
        paint: {
          "circle-radius": 6,
          "circle-color": "#ef4444",
          "circle-stroke-width": 2,
          "circle-stroke-color": "#ffffff",
        },
      });

      map.on("click", "raft-fill", (e) => {
        const feature = e.features?.[0];
        if (!feature || !feature.properties) return;
        const p = feature.properties as Record<string, unknown>;
        const eta = formatPopupEta(p.eta_earliest_utc, p.eta_earliest_ast);
        const dist = p.distance_to_corridor_km !== undefined ? `${Number(p.distance_to_corridor_km).toFixed(1)} km` : "—";
        const nearestTag = p.is_nearest === true ? `<span style="display:inline-block;margin-left:4px;padding:1px 5px;border-radius:4px;background:#fef08a;color:#713f12;font-size:10px;font-weight:700">MÁS CERCANA</span>` : "";
        new ml.Popup({ closeButton: true, maxWidth: "270px" })
          .setLngLat(e.lngLat)
          .setHTML(
            `<div style="font-family:system-ui,sans-serif;font-size:12px;color:#0f172a;line-height:1.45">
              <strong style="display:block;margin-bottom:4px;color:#78350f">Balsa ${String(p.raft_id ?? "")}${nearestTag}</strong>
              <div>Distancia al tramo: <b>${dist}</b></div>
              <div>Área: <b>${Number(p.area_m2 ?? 0).toLocaleString("es-DO")} m²</b></div>
              <div>Biomasa est.: <b>${String(p.estimated_tons ?? 0)} t</b></div>
              <div>Prob. varamiento: <b>${String(p.prob_varamiento_pct ?? 0)}%</b></div>
              <div>FAI máx.: <b>${String(p.fai_max ?? "-")}</b></div>
              <div>ETA: <b>${eta}</b></div>
            </div>`
          )
          .addTo(map);
      });

      map.on("mouseenter", "raft-fill", () => {
        map.getCanvas().style.cursor = "pointer";
      });
      map.on("mouseleave", "raft-fill", () => {
        map.getCanvas().style.cursor = "crosshair";
      });
    }
  };

  useEffect(() => {
    let cancelled = false;
    if (!containerRef.current) return;

    (async () => {
      const probe = document.createElement("canvas");
      const hasWebgl = Boolean(
        probe.getContext("webgl2") || probe.getContext("webgl")
      );
      if (!hasWebgl) {
        if (!cancelled) setWebglError(true);
        return;
      }

      const ml = await import("maplibre-gl");
      if (cancelled || !containerRef.current) return;
      maplibreglRef.current = ml;

      let map: import("maplibre-gl").Map;
      try {
        map = new ml.Map({
          container: containerRef.current,
          style: BASEMAP_STYLES.light as import("maplibre-gl").StyleSpecification,
          center: [-65.0, 20.0],
          zoom: isMobile ? 2.8 : 3.6,
        });
      } catch {
        if (!cancelled) setWebglError(true);
        return;
      }

      if (!isMobile) {
        const nav = new ml.NavigationControl({ showCompass: true });
        map.addControl(nav, "top-right");
        navControlRef.current = nav;
      }
      map.getCanvas().style.cursor = "crosshair";

      const emitBounds = () => {
        const b = map.getBounds();
        onViewportChangeRef.current?.({
          min_lon: Number(b.getWest().toFixed(4)),
          min_lat: Number(b.getSouth().toFixed(4)),
          max_lon: Number(b.getEast().toFixed(4)),
          max_lat: Number(b.getNorth().toFixed(4)),
        });
      };

      map.on("load", () => {
        ensureLayers(map, ml);
        setMapReady(true);
        emitBounds();
      });

      map.on("moveend", emitBounds);

      map.on("click", (e) => {
        const hitRafts = map.getLayer("raft-fill")
          ? map.queryRenderedFeatures(e.point, { layers: ["raft-fill"] })
          : [];
        if (hitRafts.length > 0) return;
        onSelectPointRef.current({
          lat: Number(e.lngLat.lat.toFixed(5)),
          lon: Number(e.lngLat.lng.toFixed(5)),
        });
      });

      mapRef.current = map;
    })();

    return () => {
      cancelled = true;
      markerARef.current?.remove();
      markerBRef.current?.remove();
      mapRef.current?.remove();
      mapRef.current = null;
      setMapReady(false);
    };
  }, []);

  useEffect(() => {
    const map = mapRef.current;
    const ml = maplibreglRef.current;
    if (!map || !ml || !mapReady) return;
    if (isMobile && navControlRef.current) {
      map.removeControl(navControlRef.current);
      navControlRef.current = null;
    } else if (!isMobile && !navControlRef.current) {
      const nav = new ml.NavigationControl({ showCompass: true });
      map.addControl(nav, "top-right");
      navControlRef.current = nav;
    }
    map.resize();
  }, [isMobile, mapReady]);

  useEffect(() => {
    const map = mapRef.current;
    const ml = maplibreglRef.current;
    if (!map || !ml || !mapReady) return;
    map.once("style.load", () => {
      ensureLayers(map, ml);
    });
    map.setStyle(BASEMAP_STYLES[basemap] as import("maplibre-gl").StyleSpecification);
  }, [basemap, mapReady]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map || !mapReady) return;
    applyFilters(map, focusOnly);
    const src = map.getSource("prediction") as import("maplibre-gl").GeoJSONSource | undefined;
    if (src) {
      src.setData(resultGeojson ?? EMPTY_FC);
    }
    if (resultGeojson && resultGeojson.features.length > 0) {
      const bounds = collectBounds(resultGeojson, focusOnly);
      if (bounds) {
        map.fitBounds(bounds, { padding: 70, maxZoom: 13.5, duration: 700 });
      }
    }
  }, [resultGeojson, mapReady, focusOnly]);

  useEffect(() => {
    const map = mapRef.current;
    const ml = maplibreglRef.current;
    if (!map || !ml || !mapReady) return;

    if (pointA) {
      if (!markerARef.current) {
        const marker = new ml.Marker({
          element: createMarkerElement("A", "bg-emerald-600"),
          draggable: true,
        })
          .setLngLat([pointA.lon, pointA.lat])
          .addTo(map);
        marker.on("dragend", () => {
          const lngLat = marker.getLngLat();
          onMovePointARef.current({
            lat: Number(lngLat.lat.toFixed(5)),
            lon: Number(lngLat.lng.toFixed(5)),
          });
        });
        markerARef.current = marker;
      } else {
        markerARef.current.setLngLat([pointA.lon, pointA.lat]);
      }
    } else {
      markerARef.current?.remove();
      markerARef.current = null;
    }

    if (pointB) {
      if (!markerBRef.current) {
        const marker = new ml.Marker({
          element: createMarkerElement("B", "bg-amber-500"),
          draggable: true,
        })
          .setLngLat([pointB.lon, pointB.lat])
          .addTo(map);
        marker.on("dragend", () => {
          const lngLat = marker.getLngLat();
          onMovePointBRef.current({
            lat: Number(lngLat.lat.toFixed(5)),
            lon: Number(lngLat.lng.toFixed(5)),
          });
        });
        markerBRef.current = marker;
      } else {
        markerBRef.current.setLngLat([pointB.lon, pointB.lat]);
      }
    } else {
      markerBRef.current?.remove();
      markerBRef.current = null;
    }
  }, [pointA, pointB, mapReady]);

  return (
    <div className="relative h-full w-full min-h-0 bg-slate-900">
      {topRightSlot ? (
        <div className="absolute top-3 right-3 z-20">{topRightSlot}</div>
      ) : (
        hasExtraViewportRafts &&
        onToggleShowAll && (
          <button
            type="button"
            onClick={onToggleShowAll}
            className={`absolute top-3 z-20 flex min-h-[40px] items-center gap-1.5 rounded-xl border border-slate-700/80 bg-slate-900/92 px-3 py-2 text-xs font-semibold text-sky-200 shadow-xl backdrop-blur-md transition hover:border-sky-500 hover:bg-slate-800 ${
              isMobile ? "right-3" : "right-14"
            }`}
          >
            <Eye className="h-3.5 w-3.5 text-sky-400" />
            <span>
              {showAllViewportRafts
                ? "Solo impacto en tramo"
                : `Ver toda la pantalla (${viewportRaftsCount})`}
            </span>
          </button>
        )
      )}

      {webglError ? (
        <div className="flex h-full w-full items-center justify-center p-6">
          <div className="max-w-md rounded-xl border border-slate-700 bg-slate-950/90 p-5 text-center text-xs text-slate-300 shadow-xl">
            <div className="mb-2 text-sm font-semibold text-white">
              Mapa interactivo no disponible (sin soporte WebGL)
            </div>
            <p className="text-slate-400">
              Este navegador no pudo inicializar WebGL para MapLibre GL. Puedes
              revisar las coordenadas seleccionadas y los resultados descargables
              desde el panel lateral.
            </p>
            <div className="mt-4 grid grid-cols-2 gap-2 text-left">
              <div className="rounded-lg border border-emerald-900/60 bg-slate-900 px-3 py-2">
                <div className="font-semibold text-emerald-400">Punto A</div>
                <div className="font-mono text-[11px]">
                  {pointA ? `${pointA.lat.toFixed(4)}, ${pointA.lon.toFixed(4)}` : "Sin fijar"}
                </div>
              </div>
              <div className="rounded-lg border border-amber-900/60 bg-slate-900 px-3 py-2">
                <div className="font-semibold text-amber-400">Punto B</div>
                <div className="font-mono text-[11px]">
                  {pointB ? `${pointB.lat.toFixed(4)}, ${pointB.lon.toFixed(4)}` : "Sin fijar"}
                </div>
              </div>
            </div>
            {resultGeojson && (
              <div className="mt-3 rounded-lg bg-sky-950/60 px-3 py-2 text-[11px] text-sky-200">
                GeoJSON generado: <b>{resultGeojson.features.length}</b> geometrías listas para descargar.
              </div>
            )}
          </div>
        </div>
      ) : (
        <>
          <div ref={containerRef} className="h-full w-full" />

          <div className="absolute top-3 left-3 z-10 flex max-w-[calc(100%-132px)] items-center gap-2 rounded-xl border border-slate-700/70 bg-slate-900/90 px-3 py-2 text-xs text-slate-100 shadow-lg backdrop-blur-md md:max-w-none">
            <span className="inline-block h-2 w-2 shrink-0 rounded-full bg-emerald-400" />
            <span className="truncate">
              {!pointA
                ? isMobile
                  ? "Toca cualquier costa: Punto A"
                  : "Haz clic en cualquier costa para fijar el Punto A"
                : !pointB
                  ? isMobile
                    ? "Toca la costa: Punto B"
                    : "Ahora haz clic para fijar el Punto B"
                  : "Arrastra A o B para ajustar el tramo"}
            </span>
          </div>

          <button
            type="button"
            onClick={() => setBasemap((prev) => (prev === "light" ? "satellite" : "light"))}
            className={`absolute left-3 z-10 flex min-h-[40px] items-center gap-1.5 rounded-xl border border-slate-700/80 bg-slate-900/90 px-3 py-2 text-xs font-medium text-slate-100 shadow-lg backdrop-blur-md transition hover:bg-slate-800 ${
              isMobile ? "bottom-[138px]" : "bottom-6"
            }`}
          >
            <Layers className="h-3.5 w-3.5 text-sky-400" />
            {basemap === "light" ? "Vista Satélite" : "Vista Mapa"}
          </button>

          <div className="absolute right-3 bottom-6 z-10 hidden rounded-lg border border-slate-700 bg-slate-900/85 p-2.5 text-[11px] text-slate-200 shadow-lg backdrop-blur md:block">
            <div className="mb-1 font-semibold text-slate-100">Leyenda</div>
            <div className="flex items-center gap-2">
              <span className="inline-block h-2.5 w-3 rounded-sm bg-sky-500/50 ring-1 ring-sky-400" />
              Corredor A–B (800 m)
            </div>
            <div className="mt-1 flex items-center gap-2">
              <span className="inline-block h-2.5 w-3 rounded-sm bg-amber-700/80 ring-1 ring-amber-900" />
              Balsas Sentinel-2 (FAI)
            </div>
            <div className="mt-1 flex items-center gap-2">
              <span className="inline-block h-0.5 w-3 bg-gradient-to-r from-blue-500 via-amber-500 to-red-500" />
              Deriva RK2 (&lt;30 / 30–69 / ≥70%)
            </div>
            <div className="mt-1 flex items-center gap-2">
              <span className="inline-block h-2.5 w-2.5 rounded-full bg-red-500 ring-1 ring-white" />
              Impacto proyectado
            </div>
          </div>
        </>
      )}
    </div>
  );
}
