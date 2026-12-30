"use client";

import { useRef } from "react";
import { AlertTriangle, Calendar, MapPin, X } from "lucide-react";
import { ResultsDrawer } from "@/components/ResultsDrawer";
import type { GeoPoint, JobStage, PredictionResponse } from "@/types/prediction";

interface MobileBottomSheetProps {
  open: boolean;
  onClose: () => void;
  pointA: GeoPoint | null;
  pointB: GeoPoint | null;
  startDate: string;
  endDate: string;
  dateError: string | null;
  onStartDateChange: (val: string) => void;
  onEndDateChange: (val: string) => void;
  onClearDates: () => void;
  errorMessage: string | null;
  prediction: PredictionResponse | null;
  showAllViewportRafts?: boolean;
  onToggleShowAll?: () => void;
}

const STAGES: { key: JobStage; label: string }[] = [
  { key: "satellite", label: "Consultando satélite" },
  { key: "detecting", label: "Detectando balsas" },
  { key: "ocean_field", label: "Corrientes 2D" },
  { key: "simulating", label: "Simulando deriva RK2" },
  { key: "completed", label: "Listo" },
];

function stageIndex(stage: JobStage | null): number {
  if (!stage || stage === "queued" || stage === "failed") return -1;
  return STAGES.findIndex((s) => s.key === stage);
}

export function MobileBottomSheet({
  open,
  onClose,
  pointA,
  pointB,
  startDate,
  endDate,
  dateError,
  onStartDateChange,
  onEndDateChange,
  onClearDates,
  errorMessage,
  prediction,
  showAllViewportRafts = false,
  onToggleShowAll,
}: MobileBottomSheetProps) {
  const touchStartYRef = useRef<number | null>(null);

  if (!open) return null;

  const jobStatus = prediction?.status ?? null;
  const activeStageIdx = stageIndex(prediction?.stage ?? null);

  const handleTouchStart = (e: React.TouchEvent<HTMLDivElement>) => {
    touchStartYRef.current = e.touches[0]?.clientY ?? null;
  };

  const handleTouchEnd = (e: React.TouchEvent<HTMLDivElement>) => {
    const startY = touchStartYRef.current;
    const endY = e.changedTouches[0]?.clientY ?? null;
    touchStartYRef.current = null;
    if (startY !== null && endY !== null && endY - startY > 60) {
      onClose();
    }
  };

  return (
    <>
      {/* Backdrop scrim */}
      <div
        aria-hidden="true"
        onClick={onClose}
        className="fixed inset-0 z-20 bg-slate-950/55 backdrop-blur-[2px]"
      />

      {/* Slide-up bottom sheet */}
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Opciones y resultados"
        className="fixed inset-x-0 bottom-0 z-30 flex max-h-[82dvh] flex-col rounded-t-3xl border-t border-slate-700 bg-slate-950/98 shadow-2xl backdrop-blur-xl pb-[env(safe-area-inset-bottom)]"
      >
        {/* Drag handle & header */}
        <div
          onTouchStart={handleTouchStart}
          onTouchEnd={handleTouchEnd}
          className="shrink-0 touch-none px-4 pt-2.5 pb-2"
        >
          <div className="mx-auto mb-2.5 h-1.5 w-12 rounded-full bg-slate-700" />
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-bold text-white">
              Opciones y Resultados
            </h2>
            <button
              type="button"
              onClick={onClose}
              aria-label="Cerrar panel"
              className="flex h-11 w-11 items-center justify-center rounded-xl text-slate-400 transition hover:bg-slate-800 hover:text-white"
            >
              <X className="h-5 w-5" />
            </button>
          </div>
        </div>

        {/* Scrollable body */}
        <div className="flex-1 space-y-4 overflow-y-auto px-4 pb-6">
          {errorMessage && (
            <div
              role="alert"
              className="flex items-start gap-2 rounded-xl border border-red-800 bg-red-950/70 p-3 text-xs text-red-200"
            >
              <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-red-400" />
              <span>{errorMessage}</span>
            </div>
          )}

          {prediction?.status === "completed" && (
            <ResultsDrawer
              prediction={prediction}
              showAllViewportRafts={showAllViewportRafts}
              onToggleShowAll={onToggleShowAll}
            />
          )}

          {/* Coordinates summary */}
          <section className="rounded-xl border border-slate-800 bg-slate-900/70 p-3">
            <div className="mb-2 flex items-center gap-1.5 text-[11px] font-semibold tracking-wide text-slate-300 uppercase">
              <MapPin className="h-3.5 w-3.5 text-sky-400" />
              Tramo Costero (A → B)
            </div>
            <div className="grid grid-cols-2 gap-2 text-xs">
              <div className="rounded-lg border border-emerald-900/60 bg-slate-950/60 px-2.5 py-2">
                <div className="mb-0.5 font-semibold text-emerald-400">Punto A</div>
                <div className="font-mono text-[11px] text-slate-300">
                  {pointA ? `${pointA.lat.toFixed(4)}, ${pointA.lon.toFixed(4)}` : "Sin fijar"}
                </div>
              </div>
              <div className="rounded-lg border border-amber-900/60 bg-slate-950/60 px-2.5 py-2">
                <div className="mb-0.5 font-semibold text-amber-400">Punto B</div>
                <div className="font-mono text-[11px] text-slate-300">
                  {pointB ? `${pointB.lat.toFixed(4)}, ${pointB.lon.toFixed(4)}` : "Sin fijar"}
                </div>
              </div>
            </div>
          </section>

          {/* Advanced optional date range */}
          <section className="rounded-xl border border-slate-800 bg-slate-900/70 p-3.5 text-xs">
            <div className="mb-2 flex items-center justify-between">
              <div className="flex items-center gap-1.5 font-semibold text-slate-200">
                <Calendar className="h-3.5 w-3.5 text-sky-400" />
                Opciones Avanzadas (Rango de fechas)
              </div>
              {(startDate || endDate) && (
                <button
                  type="button"
                  onClick={onClearDates}
                  className="text-[11px] font-medium text-sky-400 hover:text-sky-300"
                >
                  Tiempo real
                </button>
              )}
            </div>
            <p className="mb-2.5 text-[11px] text-slate-400">
              Opcional. Si se omite, busca automáticamente la pasada Sentinel-2 más reciente (últimos 7 días UTC).
            </p>
            <div className="grid grid-cols-2 gap-2.5">
              <div>
                <label
                  htmlFor="mobile-date-start"
                  className="mb-1 block text-[11px] font-medium text-slate-300"
                >
                  Fecha inicio
                </label>
                <input
                  id="mobile-date-start"
                  type="date"
                  value={startDate}
                  onChange={(e) => onStartDateChange(e.target.value)}
                  className="min-h-[44px] w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 text-xs text-slate-100 focus:border-sky-500 focus:outline-none"
                />
              </div>
              <div>
                <label
                  htmlFor="mobile-date-end"
                  className="mb-1 block text-[11px] font-medium text-slate-300"
                >
                  Fecha fin
                </label>
                <input
                  id="mobile-date-end"
                  type="date"
                  value={endDate}
                  onChange={(e) => onEndDateChange(e.target.value)}
                  className="min-h-[44px] w-full rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-2 text-xs text-slate-100 focus:border-sky-500 focus:outline-none"
                />
              </div>
            </div>
            {dateError && (
              <div
                role="alert"
                className="mt-2.5 rounded-lg border border-red-800/80 bg-red-950/60 px-2.5 py-2 text-[11px] text-red-200"
              >
                {dateError}
              </div>
            )}
          </section>

          {/* Pipeline progress stepper */}
          {jobStatus && jobStatus !== "failed" && (
            <section className="rounded-xl border border-slate-800 bg-slate-900/70 p-3">
              <div className="mb-2 text-[11px] font-semibold tracking-wide text-slate-400 uppercase">
                Estado del Pipeline
              </div>
              <ol className="space-y-1.5">
                {STAGES.map((st, idx) => {
                  const done = jobStatus === "completed" || idx < activeStageIdx;
                  const current = jobStatus === "running" && idx === activeStageIdx;
                  return (
                    <li
                      key={st.key}
                      className={`flex items-center gap-2 text-xs ${
                        done
                          ? "text-emerald-400"
                          : current
                            ? "font-semibold text-sky-300"
                            : "text-slate-500"
                      }`}
                    >
                      <span
                        className={`h-2 w-2 rounded-full ${
                          done
                            ? "bg-emerald-400"
                            : current
                              ? "animate-pulse bg-sky-400"
                              : "bg-slate-700"
                        }`}
                      />
                      {st.label}
                    </li>
                  );
                })}
              </ol>
            </section>
          )}
        </div>
      </div>
    </>
  );
}
