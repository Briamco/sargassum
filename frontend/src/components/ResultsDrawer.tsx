"use client";

import { Clock, Download, Eye, FileJson, Radar, Ruler, Satellite, Waves } from "lucide-react";
import type { AlertLevel, PredictionResponse } from "@/types/prediction";

interface ResultsDrawerProps {
  prediction: PredictionResponse;
  showAllViewportRafts?: boolean;
  onToggleShowAll?: () => void;
}

const ALERT_BADGE_STYLES: Record<AlertLevel, { bg: string; text: string; desc: string }> = {
  LIMPIO: {
    bg: "bg-emerald-500/15 border-emerald-500/50",
    text: "text-emerald-300",
    desc: "Sin amenaza proyectada sobre el tramo seleccionado.",
  },
  BAJO: {
    bg: "bg-lime-500/15 border-lime-500/50",
    text: "text-lime-300",
    desc: "Arribazón leve esperada. Monitoreo rutinario.",
  },
  MEDIO: {
    bg: "bg-amber-500/15 border-amber-500/50",
    text: "text-amber-300",
    desc: "Arribazón moderada. Preparar cuadrillas de limpieza.",
  },
  ALTO: {
    bg: "bg-red-500/15 border-red-500/50",
    text: "text-red-300",
    desc: "Arribazón severa proyectada. Activar protocolo operativo.",
  },
};

function triggerDownload(filename: string, content: unknown) {
  const blob = new Blob([JSON.stringify(content, null, 2)], {
    type: "application/json;charset=utf-8",
  });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}

function formatLocalEta(
  utcIso?: string | null,
  astFallback?: string | null
): string | null {
  if (utcIso) {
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
  return astFallback ?? null;
}

export function ResultsDrawer({
  prediction,
  showAllViewportRafts = false,
  onToggleShowAll,
}: ResultsDrawerProps) {
  const { summary, metadata, geojson, job_id } = prediction;
  if (!summary) return null;

  const earliestEtaLabel = formatLocalEta(summary.earliest_eta_utc, summary.earliest_eta_ast);
  const medianEtaLabel = formatLocalEta(summary.median_eta_utc, summary.median_eta_ast);

  const badge = ALERT_BADGE_STYLES[summary.alert_level];
  const displayMode =
    summary.display_mode ?? (summary.threatening_rafts > 0 ? "corridor_impact" : "viewport_drift");
  const viewportCount = summary.viewport_rafts_count ?? 0;
  const viewportTons = summary.viewport_total_tons ?? 0;
  const nearestKm = summary.nearest_raft_distance_km;
  const hasExtraViewportRafts =
    displayMode === "corridor_impact" && viewportCount > summary.threatening_rafts;

  const bannerDesc =
    displayMode === "viewport_drift"
      ? viewportCount > 0
        ? "La mancha más cercana no pasa por el tramo seleccionado. Mostrando todas las manchas de la pantalla y su trazo."
        : "No se detectaron manchas de sargazo en el área visible del mapa."
      : badge.desc;

  return (
    <section className="space-y-3 rounded-xl border border-slate-700 bg-slate-900/90 p-3.5 shadow-xl">
      {/* Traffic light banner */}
      <div className={`rounded-lg border p-3 ${badge.bg}`}>
        <div className="flex items-center justify-between">
          <span className="text-[11px] font-semibold tracking-wider text-slate-300 uppercase">
            Nivel de Riesgo
          </span>
          <span className={`text-sm font-black tracking-wide ${badge.text}`}>
            {summary.alert_level}
          </span>
        </div>
        <p className="mt-1 text-[11px] text-slate-300">{bannerDesc}</p>
      </div>

      {/* Mode-specific operational summary */}
      {displayMode === "viewport_drift" && viewportCount > 0 ? (
        <div className="rounded-lg border border-sky-800/70 bg-sky-950/35 p-3 text-xs">
          <div className="mb-2 flex items-center gap-1.5 font-semibold text-sky-300">
            <Radar className="h-3.5 w-3.5" />
            Deriva en pantalla (5 días)
          </div>
          <div className="grid grid-cols-3 gap-2 text-center">
            <div className="rounded-md bg-slate-950/70 px-1.5 py-2">
              <div className="text-[10px] text-slate-400">Manchas en pantalla</div>
              <div className="mt-0.5 text-sm font-bold text-white">{viewportCount}</div>
            </div>
            <div className="rounded-md bg-slate-950/70 px-1.5 py-2">
              <div className="text-[10px] text-slate-400">Más cercana</div>
              <div className="mt-0.5 font-mono text-sm font-bold text-amber-300">
                {nearestKm !== null && nearestKm !== undefined ? `${nearestKm.toFixed(1)} km` : "—"}
              </div>
            </div>
            <div className="rounded-md bg-slate-950/70 px-1.5 py-2">
              <div className="text-[10px] text-slate-400">Biomasa visible</div>
              <div className="mt-0.5 font-mono text-sm font-bold text-sky-200">
                {viewportTons.toFixed(1)} t
              </div>
            </div>
          </div>
          <div className="mt-2 flex items-center justify-between text-[11px] text-slate-400">
            <span>Tramo A–B</span>
            <span className="font-mono text-slate-200">{summary.segment_length_km.toFixed(2)} km</span>
          </div>
        </div>
      ) : (
        <>
          {/* KPI Grid for corridor impact or completely clean ocean */}
          <div className="grid grid-cols-2 gap-2 text-xs">
            <div className="rounded-lg bg-slate-950/70 p-2.5">
              <div className="text-[11px] text-slate-400">Balsas amenazantes</div>
              <div className="mt-0.5 text-lg font-bold text-white">
                {summary.threatening_rafts}
              </div>
            </div>
            <div className="rounded-lg bg-slate-950/70 p-2.5">
              <div className="text-[11px] text-slate-400">Biomasa esperada</div>
              <div className="mt-0.5 text-lg font-bold text-amber-300">
                {summary.expected_tons.toFixed(1)} t
              </div>
            </div>
            <div className="rounded-lg bg-slate-950/70 p-2.5">
              <div className="text-[11px] text-slate-400">Área esperada</div>
              <div className="mt-0.5 font-mono text-sm font-semibold text-slate-100">
                {summary.expected_area_m2.toLocaleString("es-DO")} m²
              </div>
            </div>
            <div className="rounded-lg bg-slate-950/70 p-2.5">
              <div className="flex items-center gap-1 text-[11px] text-slate-400">
                <Ruler className="h-3 w-3" />
                Tramo A–B
              </div>
              <div className="mt-0.5 font-mono text-sm font-semibold text-slate-100">
                {summary.segment_length_km.toFixed(2)} km
              </div>
            </div>
          </div>

          {displayMode === "corridor_impact" && nearestKm !== null && nearestKm !== undefined && (
            <div className="flex items-center justify-between rounded-lg border border-amber-800/60 bg-amber-950/30 px-3 py-2 text-[11px]">
              <span className="text-amber-200">Mancha más cercana que impacta:</span>
              <span className="font-mono font-bold text-amber-300">{nearestKm.toFixed(1)} km</span>
            </div>
          )}

          {/* Switch to toggle all screen patches when impact mode focuses on corridor */}
          {hasExtraViewportRafts && onToggleShowAll && (
            <button
              type="button"
              onClick={onToggleShowAll}
              className="flex w-full items-center justify-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800/90 px-3 py-2 text-[11px] font-semibold text-sky-200 transition hover:border-sky-500 hover:bg-slate-800"
            >
              <Eye className="h-3.5 w-3.5 text-sky-400" />
              {showAllViewportRafts
                ? "Solo impacto en tramo"
                : `Ver toda la pantalla (${viewportCount})`}
            </button>
          )}
        </>
      )}

      {/* ETA window */}
      <div className="rounded-lg border border-slate-800 bg-slate-950/70 p-2.5 text-xs">
        <div className="mb-1.5 flex items-center gap-1.5 font-semibold text-sky-300">
          <Clock className="h-3.5 w-3.5" />
          Ventana de Llegada
        </div>
        {earliestEtaLabel ? (
          <div className="space-y-1 text-[11px] text-slate-200">
            <div className="flex justify-between gap-2">
              <span className="text-slate-400">Más temprana:</span>
              <span className="font-mono font-semibold">{earliestEtaLabel}</span>
            </div>
            {medianEtaLabel && (
              <div className="flex justify-between gap-2">
                <span className="text-slate-400">Mediana:</span>
                <span className="font-mono">{medianEtaLabel}</span>
              </div>
            )}
          </div>
        ) : (
          <div className="text-[11px] text-slate-400">
            No se proyectan impactos en el corredor en los próximos 5 días.
          </div>
        )}
      </div>

      {/* Metadata */}
      {metadata && (
        <div className="space-y-1 rounded-lg border border-slate-800 bg-slate-950/40 p-2.5 text-[11px] text-slate-400">
          <div className="flex items-center gap-1.5 text-slate-300">
            <Satellite className="h-3 w-3 text-sky-400" />
            <span>Escena UTC: {metadata.scene_date_utc}</span>
          </div>
          <div className="flex items-center gap-1.5">
            <Waves className="h-3 w-3 text-sky-400" />
            <span>{metadata.physics_source}</span>
          </div>
          {metadata.tiles_used.length > 0 && (
            <div className="truncate font-mono text-[10px] text-slate-500">
              Tiles: {metadata.tiles_used.join(", ")}
            </div>
          )}
        </div>
      )}

      {/* Downloads */}
      <div className="grid grid-cols-2 gap-2">
        <button
          type="button"
          onClick={() => geojson && triggerDownload(`${job_id}.geojson`, geojson)}
          disabled={!geojson}
          className="flex items-center justify-center gap-1.5 rounded-lg border border-sky-700 bg-sky-950/60 px-2.5 py-2 text-[11px] font-semibold text-sky-200 transition hover:bg-sky-900 disabled:opacity-40"
        >
          <Download className="h-3.5 w-3.5" />
          Descargar GeoJSON
        </button>
        <button
          type="button"
          onClick={() => triggerDownload(`${job_id}_boletin.json`, prediction)}
          className="flex items-center justify-center gap-1.5 rounded-lg border border-slate-700 bg-slate-800 px-2.5 py-2 text-[11px] font-semibold text-slate-200 transition hover:bg-slate-700"
        >
          <FileJson className="h-3.5 w-3.5" />
          Boletín JSON
        </button>
      </div>
    </section>
  );
}
