"use client";

import { useState } from "react";
import {
  Calendar,
  ChevronDown,
  ChevronUp,
  Loader2,
  MapPin,
  Play,
  Radar,
  RotateCcw,
} from "lucide-react";
import {
  type DateRange,
  type GeoPoint,
  type JobStage,
  type JobStatus,
} from "@/types/prediction";

interface ControlPanelProps {
  pointA: GeoPoint | null;
  pointB: GeoPoint | null;
  onClearPoints: () => void;
  onSubmit: (dateRange: DateRange | null) => void;
  isSubmitting: boolean;
  jobStatus: JobStatus | null;
  jobStage: JobStage | null;
}

const STAGES: { key: JobStage; label: string }[] = [
  { key: "satellite", label: "Consultando satélite" },
  { key: "detecting", label: "Detectando balsas" },
  { key: "ocean_field", label: "Corrientes 2D" },
  { key: "simulating", label: "Simulando deriva RK2" },
  { key: "completed", label: "Listo" },
];

function stageIndex(stage: JobStage | null): number {
  if (!stage || stage === "queued") return -1;
  if (stage === "failed") return -1;
  return STAGES.findIndex((s) => s.key === stage);
}

export function ControlPanel({
  pointA,
  pointB,
  onClearPoints,
  onSubmit,
  isSubmitting,
  jobStatus,
  jobStage,
}: ControlPanelProps) {
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");
  const [dateError, setDateError] = useState<string | null>(null);

  const isRunning = isSubmitting || jobStatus === "queued" || jobStatus === "running";
  const canSubmit = Boolean(pointA && pointB && !isRunning);
  const activeStageIdx = stageIndex(jobStage);

  const handleSubmit = () => {
    setDateError(null);
    if (!advancedOpen || (!startDate && !endDate)) {
      onSubmit(null);
      return;
    }
    if (!startDate || !endDate) {
      setDateError("Debes completar tanto la fecha inicio como la fecha fin.");
      return;
    }
    if (startDate > endDate) {
      setDateError("La fecha inicio debe ser anterior o igual a la fecha fin.");
      return;
    }
    onSubmit({ start_date: startDate, end_date: endDate });
  };

  return (
    <div className="space-y-4">
      {/* Coastal segment coordinates */}
      <section className="rounded-xl border border-slate-800 bg-slate-900/70 p-3.5">
        <div className="mb-2.5 flex items-center justify-between">
          <div className="flex items-center gap-2 text-xs font-semibold tracking-wide text-slate-300 uppercase">
            <MapPin className="h-3.5 w-3.5 text-sky-400" />
            Tramo Costero (A → B)
          </div>
          {(pointA || pointB) && (
            <button
              type="button"
              onClick={onClearPoints}
              className="flex items-center gap-1 rounded px-2 py-0.5 text-[11px] font-medium text-slate-400 transition hover:bg-slate-800 hover:text-slate-200"
            >
              <RotateCcw className="h-3 w-3" />
              Limpiar
            </button>
          )}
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

        <p className="mt-2.5 text-[11px] leading-relaxed text-slate-400">
          Navega a cualquier costa del mundo y haz clic en el mapa para fijar A y B.
        </p>
      </section>

      {/* General automatic 5-day prediction notice */}
      <div className="flex items-start gap-2.5 rounded-xl border border-sky-900/60 bg-sky-950/30 px-3 py-2.5 text-[11px] text-sky-200">
        <Radar className="mt-0.5 h-4 w-4 shrink-0 text-sky-400" />
        <p className="leading-relaxed">
          Predicción general automática (<b className="text-white">5 días</b>) sobre las manchas visibles en el mapa: prioriza la más cercana al tramo A–B o traza todas las de la pantalla si no hay impacto.
        </p>
      </div>

      {/* Optional date range accordion */}
      <section className="rounded-xl border border-slate-800 bg-slate-900/70">
        <button
          type="button"
          onClick={() => {
            setAdvancedOpen((prev) => !prev);
            setDateError(null);
          }}
          aria-expanded={advancedOpen}
          className="flex w-full items-center justify-between px-3.5 py-2.5 text-left text-xs font-semibold text-slate-300 transition hover:text-white"
        >
          <span className="flex items-center gap-2">
            <Calendar className="h-3.5 w-3.5 text-sky-400" />
            Opciones Avanzadas (Rango de fechas)
          </span>
          {advancedOpen ? (
            <ChevronUp className="h-4 w-4 text-slate-400" />
          ) : (
            <ChevronDown className="h-4 w-4 text-slate-400" />
          )}
        </button>

        {advancedOpen && (
          <div className="border-t border-slate-800 px-3.5 py-3 text-xs">
            <p className="mb-2.5 text-[11px] text-slate-400">
              Opcional. Si se omite, el sistema busca automáticamente la pasada Sentinel-2 más reciente (últimos 7 días UTC).
            </p>
            <div className="grid grid-cols-2 gap-2">
              <div>
                <label htmlFor="date-start" className="mb-1 block text-[11px] font-medium text-slate-300">
                  Fecha inicio
                </label>
                <input
                  id="date-start"
                  type="date"
                  value={startDate}
                  onChange={(e) => {
                    setStartDate(e.target.value);
                    setDateError(null);
                  }}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5 text-xs text-slate-100 focus:border-sky-500 focus:outline-none"
                />
              </div>
              <div>
                <label htmlFor="date-end" className="mb-1 block text-[11px] font-medium text-slate-300">
                  Fecha fin
                </label>
                <input
                  id="date-end"
                  type="date"
                  value={endDate}
                  onChange={(e) => {
                    setEndDate(e.target.value);
                    setDateError(null);
                  }}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-2 py-1.5 text-xs text-slate-100 focus:border-sky-500 focus:outline-none"
                />
              </div>
            </div>
            {dateError && (
              <div
                role="alert"
                className="mt-2 rounded-lg border border-red-800/80 bg-red-950/60 px-2.5 py-1.5 text-[11px] text-red-200"
              >
                {dateError}
              </div>
            )}
          </div>
        )}
      </section>

      {/* Primary execute CTA */}
      <button
        type="button"
        disabled={!canSubmit}
        onClick={handleSubmit}
        className="flex w-full items-center justify-center gap-2 rounded-xl bg-emerald-500 px-4 py-3 text-sm font-bold text-slate-950 shadow-lg shadow-emerald-500/20 transition hover:bg-emerald-400 disabled:cursor-not-allowed disabled:bg-slate-800 disabled:text-slate-500 disabled:shadow-none"
      >
        {isRunning ? (
          <>
            <Loader2 className="h-4 w-4 animate-spin" />
            Procesando predicción...
          </>
        ) : (
          <>
            <Play className="h-4 w-4 fill-current" />
            Ejecutar Predicción
          </>
        )}
      </button>

      {/* Pipeline progress stepper */}
      {jobStatus && jobStatus !== "failed" && (
        <div className="rounded-xl border border-slate-800 bg-slate-900/70 p-3">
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
        </div>
      )}
    </div>
  );
}
