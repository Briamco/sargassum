"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { AlertTriangle, Waves } from "lucide-react";
import { ControlPanel } from "@/components/ControlPanel";
import { MapSelector } from "@/components/MapSelector";
import { MobileBottomDock } from "@/components/MobileBottomDock";
import { MobileBottomSheet } from "@/components/MobileBottomSheet";
import { ResultsDrawer } from "@/components/ResultsDrawer";
import { useIsMobile } from "@/hooks/useIsMobile";
import { ApiError, createPrediction, getPrediction } from "@/lib/api";
import type {
  DateRange,
  GeoPoint,
  PredictionResponse,
  ViewportBBox,
} from "@/types/prediction";

const POLL_INTERVAL_MS = 2000;

export default function HomePage() {
  const isMobile = useIsMobile();

  const [pointA, setPointA] = useState<GeoPoint | null>(null);
  const [pointB, setPointB] = useState<GeoPoint | null>(null);
  const [viewportBBox, setViewportBBox] = useState<ViewportBBox | null>(null);
  const [showAllViewportRafts, setShowAllViewportRafts] = useState(false);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [prediction, setPrediction] = useState<PredictionResponse | null>(null);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);

  // Mobile bottom sheet & shared optional date-range state
  const [sheetOpen, setSheetOpen] = useState(false);
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");
  const [dateError, setDateError] = useState<string | null>(null);

  const pollTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const mountedRef = useRef(true);

  const clearPollTimer = useCallback(() => {
    if (pollTimerRef.current !== null) {
      clearTimeout(pollTimerRef.current);
      pollTimerRef.current = null;
    }
  }, []);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      clearPollTimer();
    };
  }, [clearPollTimer]);

  const pollJob = useCallback(
    async (jobId: string) => {
      try {
        const result = await getPrediction(jobId);
        if (!mountedRef.current) return;
        setPrediction(result);

        if (result.status === "failed") {
          setErrorMessage(result.error || "El cálculo de predicción falló.");
          if (isMobile) setSheetOpen(true);
          return;
        }
        if (result.status === "completed") {
          if (isMobile) setSheetOpen(true);
          return;
        }
        pollTimerRef.current = setTimeout(() => {
          void pollJob(jobId);
        }, POLL_INTERVAL_MS);
      } catch (err) {
        if (!mountedRef.current) return;
        const msg = err instanceof Error ? err.message : "Error consultando el estado del trabajo.";
        setErrorMessage(msg);
        if (isMobile) setSheetOpen(true);
      }
    },
    [isMobile]
  );

  const handleSelectPoint = useCallback((pt: GeoPoint) => {
    setErrorMessage(null);
    setPointA((prevA) => {
      if (!prevA) return pt;
      setPointB((prevB) => (prevB ? prevB : pt));
      return prevA;
    });
  }, []);

  const handleClearPoints = useCallback(() => {
    clearPollTimer();
    setPointA(null);
    setPointB(null);
    setPrediction(null);
    setErrorMessage(null);
    setShowAllViewportRafts(false);
    setSheetOpen(false);
  }, [clearPollTimer]);

  const handleToggleShowAll = useCallback(() => {
    setShowAllViewportRafts((prev) => !prev);
  }, []);

  const handleSubmit = useCallback(
    async (dateRange: DateRange | null) => {
      if (!pointA || !pointB) return;
      clearPollTimer();
      setErrorMessage(null);
      setIsSubmitting(true);
      setPrediction(null);
      setShowAllViewportRafts(false);

      try {
        const payload = {
          point_a: pointA,
          point_b: pointB,
          ...(viewportBBox ? { viewport_bbox: viewportBBox } : {}),
          ...(dateRange ? { date_range: dateRange } : {}),
        };
        const created = await createPrediction(payload);
        if (!mountedRef.current) return;
        setPrediction({
          job_id: created.job_id,
          status: created.status,
          stage: "queued",
          created_at: created.created_at,
        });
        await pollJob(created.job_id);
      } catch (err) {
        if (!mountedRef.current) return;
        if (err instanceof ApiError) {
          setErrorMessage(err.message);
        } else if (err instanceof Error) {
          setErrorMessage(err.message);
        } else {
          setErrorMessage("Error inesperado al iniciar la predicción.");
        }
        if (isMobile) setSheetOpen(true);
      } finally {
        if (mountedRef.current) setIsSubmitting(false);
      }
    },
    [pointA, pointB, viewportBBox, clearPollTimer, pollJob, isMobile]
  );

  const handleMobileSubmit = useCallback(() => {
    setDateError(null);
    if (!startDate && !endDate) {
      void handleSubmit(null);
      return;
    }
    if (!startDate || !endDate) {
      setDateError("Debes completar tanto la fecha inicio como la fecha fin.");
      setSheetOpen(true);
      return;
    }
    if (startDate > endDate) {
      setDateError("La fecha inicio debe ser anterior o igual a la fecha fin.");
      setSheetOpen(true);
      return;
    }
    void handleSubmit({ start_date: startDate, end_date: endDate });
  }, [startDate, endDate, handleSubmit]);

  const displayMode = prediction?.summary?.display_mode ?? null;
  const viewportRaftsCount = prediction?.summary?.viewport_rafts_count ?? 0;
  const threateningRaftsCount = prediction?.summary?.threatening_rafts ?? 0;

  if (isMobile) {
    return (
      <main className="relative h-[100dvh] w-full overflow-hidden bg-slate-950 text-slate-100">
        <MapSelector
          pointA={pointA}
          pointB={pointB}
          resultGeojson={prediction?.geojson ?? null}
          onSelectPoint={handleSelectPoint}
          onMovePointA={setPointA}
          onMovePointB={setPointB}
          onViewportChange={setViewportBBox}
          displayMode={displayMode}
          showAllViewportRafts={showAllViewportRafts}
          onToggleShowAll={handleToggleShowAll}
          viewportRaftsCount={viewportRaftsCount}
          threateningRaftsCount={threateningRaftsCount}
          isMobile
        />

        <MobileBottomDock
          pointA={pointA}
          pointB={pointB}
          onClearPoints={handleClearPoints}
          onOpenSheet={() => setSheetOpen(true)}
          onSubmit={handleMobileSubmit}
          isSubmitting={isSubmitting}
          jobStatus={prediction?.status ?? null}
          jobStage={prediction?.stage ?? null}
          alertLevel={prediction?.summary?.alert_level ?? null}
          hasCustomDateRange={Boolean(startDate && endDate)}
        />

        <MobileBottomSheet
          open={sheetOpen}
          onClose={() => setSheetOpen(false)}
          pointA={pointA}
          pointB={pointB}
          startDate={startDate}
          endDate={endDate}
          dateError={dateError}
          onStartDateChange={(val) => {
            setStartDate(val);
            setDateError(null);
          }}
          onEndDateChange={(val) => {
            setEndDate(val);
            setDateError(null);
          }}
          onClearDates={() => {
            setStartDate("");
            setEndDate("");
            setDateError(null);
          }}
          errorMessage={errorMessage}
          prediction={prediction}
          showAllViewportRafts={showAllViewportRafts}
          onToggleShowAll={handleToggleShowAll}
        />
      </main>
    );
  }

  return (
    <main className="flex h-screen flex-row overflow-hidden bg-slate-950 text-slate-100">
      {/* Desktop Sidebar */}
      <aside className="flex h-full w-[380px] shrink-0 flex-col border-r border-slate-800 bg-slate-950">
        <header className="flex items-center gap-3 border-b border-slate-800 px-4 py-3.5">
          <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-sky-500/20 text-sky-400 ring-1 ring-sky-500/40">
            <Waves className="h-5 w-5" />
          </div>
          <div>
            <h1 className="text-base font-bold tracking-tight text-white">
              Sargazo
            </h1>
            <p className="text-[11px] text-slate-400">
              Predictor Costero Global · Sentinel-2 + Deriva 2D
            </p>
          </div>
        </header>

        <div className="flex-1 space-y-4 overflow-y-auto p-4">
          <ControlPanel
            pointA={pointA}
            pointB={pointB}
            onClearPoints={handleClearPoints}
            onSubmit={handleSubmit}
            isSubmitting={isSubmitting}
            jobStatus={prediction?.status ?? null}
            jobStage={prediction?.stage ?? null}
          />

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
              onToggleShowAll={handleToggleShowAll}
            />
          )}
        </div>
      </aside>

      {/* Interactive Map */}
      <section className="relative flex-1 overflow-hidden">
        <MapSelector
          pointA={pointA}
          pointB={pointB}
          resultGeojson={prediction?.geojson ?? null}
          onSelectPoint={handleSelectPoint}
          onMovePointA={setPointA}
          onMovePointB={setPointB}
          onViewportChange={setViewportBBox}
          displayMode={displayMode}
          showAllViewportRafts={showAllViewportRafts}
          onToggleShowAll={handleToggleShowAll}
          viewportRaftsCount={viewportRaftsCount}
          threateningRaftsCount={threateningRaftsCount}
        />
      </section>
    </main>
  );
}
