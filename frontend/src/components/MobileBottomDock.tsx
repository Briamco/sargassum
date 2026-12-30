"use client";

import { Loader2, Play, RotateCcw, SlidersHorizontal } from "lucide-react";
import {
  type AlertLevel,
  type GeoPoint,
  type JobStage,
  type JobStatus,
} from "@/types/prediction";

interface MobileBottomDockProps {
  pointA: GeoPoint | null;
  pointB: GeoPoint | null;
  onClearPoints: () => void;
  onOpenSheet: () => void;
  onSubmit: () => void;
  isSubmitting: boolean;
  jobStatus: JobStatus | null;
  jobStage: JobStage | null;
  alertLevel: AlertLevel | null;
  hasCustomDateRange: boolean;
}

const STAGE_SHORT_LABEL: Record<JobStage, string> = {
  queued: "En cola...",
  satellite: "Satélite...",
  detecting: "Detectando...",
  ocean_field: "Corrientes...",
  simulating: "Simulando...",
  completed: "Listo",
  failed: "Error",
};

const ALERT_PILL_STYLE: Record<AlertLevel, string> = {
  LIMPIO: "border-emerald-500/50 bg-emerald-500/20 text-emerald-300",
  BAJO: "border-lime-500/50 bg-lime-500/20 text-lime-300",
  MEDIO: "border-amber-500/50 bg-amber-500/20 text-amber-300",
  ALTO: "border-red-500/50 bg-red-500/20 text-red-300",
};

export function MobileBottomDock({
  pointA,
  pointB,
  onClearPoints,
  onOpenSheet,
  onSubmit,
  isSubmitting,
  jobStatus,
  jobStage,
  alertLevel,
  hasCustomDateRange,
}: MobileBottomDockProps) {
  const isRunning = isSubmitting || jobStatus === "queued" || jobStatus === "running";
  const canSubmit = Boolean(pointA && pointB && !isRunning);
  const showDot = hasCustomDateRange || jobStatus === "completed";
  const showTopRow = Boolean(pointA || pointB || (jobStatus === "completed" && alertLevel));

  return (
    <div className="pointer-events-none fixed inset-x-0 bottom-0 z-20 px-3 pb-[max(0.75rem,env(safe-area-inset-bottom))]">
      <div className="pointer-events-auto rounded-2xl border border-slate-700/80 bg-slate-950/92 p-2.5 shadow-2xl backdrop-blur-xl">
        {/* Compact status row shown only when points or completed alert exist */}
        {showTopRow && (
          <div className="mb-2 flex items-center gap-1.5 pb-0.5">
            {(pointA || pointB) && (
              <>
                <span className="truncate font-mono text-[11px] text-slate-300">
                  {pointA ? "A✓" : "A—"} · {pointB ? "B✓" : "B—"}
                </span>
                <button
                  type="button"
                  aria-label="Limpiar puntos"
                  onClick={onClearPoints}
                  className="flex shrink-0 items-center gap-1 rounded-full border border-slate-700 bg-slate-900 px-2.5 py-1 text-[11px] font-medium text-slate-400 transition active:scale-95 active:text-white"
                >
                  <RotateCcw className="h-3 w-3" />
                  Limpiar
                </button>
              </>
            )}

            {jobStatus === "completed" && alertLevel && (
              <button
                type="button"
                onClick={onOpenSheet}
                className={`ml-auto shrink-0 rounded-full border px-2.5 py-1 text-[11px] font-black tracking-wide ${ALERT_PILL_STYLE[alertLevel]}`}
              >
                {alertLevel}
              </button>
            )}
          </div>
        )}

        {/* Main action dock */}
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={onOpenSheet}
            aria-label="Opciones avanzadas"
            className="relative flex min-h-[48px] shrink-0 items-center justify-center gap-1.5 rounded-xl border border-slate-700 bg-slate-900 px-3.5 text-xs font-semibold text-slate-100 transition active:scale-[0.98] active:bg-slate-800"
          >
            <SlidersHorizontal className="h-4 w-4 text-sky-400" />
            <span>Opciones</span>
            {showDot && (
              <span className="absolute top-2 right-2 h-2 w-2 rounded-full bg-sky-400 ring-2 ring-slate-900" />
            )}
          </button>

          <button
            type="button"
            disabled={!canSubmit}
            onClick={onSubmit}
            className="flex min-h-[48px] flex-1 items-center justify-center gap-2 rounded-xl bg-emerald-500 px-4 text-sm font-bold text-slate-950 shadow-lg shadow-emerald-500/20 transition hover:bg-emerald-400 active:scale-[0.98] disabled:cursor-not-allowed disabled:bg-slate-800 disabled:text-slate-500 disabled:shadow-none"
          >
            {isRunning ? (
              <>
                <Loader2 className="h-4 w-4 animate-spin" />
                <span>{jobStage ? STAGE_SHORT_LABEL[jobStage] : "Procesando..."}</span>
              </>
            ) : (
              <>
                <Play className="h-4 w-4 fill-current" />
                <span>Ejecutar Predicción</span>
              </>
            )}
          </button>
        </div>
      </div>
    </div>
  );
}
