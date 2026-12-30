import { useEffect } from "react";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ViewportBBox } from "@/types/prediction";

const MOCK_VIEWPORT: ViewportBBox = {
  min_lon: -87.05,
  min_lat: 20.9,
  max_lon: -86.55,
  max_lat: 21.3,
};

vi.mock("@/components/MapSelector", () => ({
  MapSelector: ({
    onSelectPoint,
    onViewportChange,
    displayMode,
    showAllViewportRafts,
    onToggleShowAll,
    viewportRaftsCount = 0,
    threateningRaftsCount = 0,
  }: {
    onSelectPoint: (pt: { lat: number; lon: number }) => void;
    onViewportChange?: (bbox: ViewportBBox) => void;
    displayMode?: string | null;
    showAllViewportRafts?: boolean;
    onToggleShowAll?: () => void;
    viewportRaftsCount?: number;
    threateningRaftsCount?: number;
  }) => {
    useEffect(() => {
      onViewportChange?.(MOCK_VIEWPORT);
    }, [onViewportChange]);

    return (
      <div data-testid="mock-map">
        <button
          type="button"
          onClick={() => onSelectPoint({ lat: 21.08, lon: -86.77 })}
        >
          Pick A
        </button>
        <button
          type="button"
          onClick={() => onSelectPoint({ lat: 21.13, lon: -86.75 })}
        >
          Pick B
        </button>
        {displayMode === "corridor_impact" &&
          viewportRaftsCount > threateningRaftsCount &&
          onToggleShowAll && (
            <button type="button" onClick={onToggleShowAll}>
              {showAllViewportRafts
                ? "Solo impacto en tramo"
                : `Ver toda la pantalla (${viewportRaftsCount})`}
            </button>
          )}
      </div>
    );
  },
}));

const mockCreatePrediction = vi.fn();
const mockGetPrediction = vi.fn();

vi.mock("@/lib/api", () => ({
  ApiError: class ApiError extends Error {
    status: number;
    constructor(message: string, status: number) {
      super(message);
      this.status = status;
    }
  },
  createPrediction: (...args: unknown[]) => mockCreatePrediction(...args),
  getPrediction: (...args: unknown[]) => mockGetPrediction(...args),
}));

import HomePage from "@/app/page";

describe("PredictionFlow", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("sends viewport_bbox (without forecast_hours), renders corridor_impact bulletin and show-all toggle", async () => {
    const user = userEvent.setup();
    mockCreatePrediction.mockResolvedValue({
      job_id: "pred_20260718_abc123",
      status: "queued",
      created_at: "2026-07-18T15:30:00Z",
    });

    mockGetPrediction.mockResolvedValue({
      job_id: "pred_20260718_abc123",
      status: "completed",
      stage: "completed",
      created_at: "2026-07-18T15:30:00Z",
      metadata: {
        scene_date_utc: "2026-07-18T15:17:50Z",
        tiles_used: ["S2B_19QEA_20260718_0_L2A"],
        forecast_hours: 120,
        physics_source: "Malla 2D Open-Meteo (Corriente + Viento + Stokes)",
      },
      summary: {
        alert_level: "MEDIO",
        threatening_rafts: 3,
        expected_area_m2: 14890.0,
        expected_tons: 29.8,
        earliest_eta_hours: 5.25,
        earliest_eta_ast: "2026-07-18 04:32 PM AST",
        earliest_eta_utc: "2026-07-18T20:32:00Z",
        median_eta_hours: 8.5,
        median_eta_ast: "2026-07-18 07:47 PM AST",
        median_eta_utc: "2026-07-18T23:47:00Z",
        segment_length_km: 4.4,
        display_mode: "corridor_impact",
        viewport_rafts_count: 18,
        viewport_total_area_m2: 65000.0,
        viewport_total_tons: 130.0,
        nearest_raft_id: "balsa_01",
        nearest_raft_distance_km: 2.3,
        nearest_raft_impacts_corridor: true,
      },
      geojson: { type: "FeatureCollection", features: [] },
    });

    render(<HomePage />);

    await user.click(screen.getByRole("button", { name: "Pick A" }));
    await user.click(screen.getByRole("button", { name: "Pick B" }));
    await user.click(screen.getByRole("button", { name: /ejecutar predicción/i }));

    await waitFor(() => {
      expect(mockCreatePrediction).toHaveBeenCalledWith({
        point_a: { lat: 21.08, lon: -86.77 },
        point_b: { lat: 21.13, lon: -86.75 },
        viewport_bbox: MOCK_VIEWPORT,
      });
    });

    await waitFor(
      () => {
        expect(screen.getByText("MEDIO")).toBeInTheDocument();
      },
      { timeout: 4000 }
    );

    expect(screen.getByText(/29\.8/)).toBeInTheDocument();
    expect(screen.getAllByText(/18\/07\/2026/).length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText(/2\.3 km/)).toBeInTheDocument();
    expect(screen.getAllByRole("button", { name: /ver toda la pantalla \(18\)/i }).length).toBeGreaterThanOrEqual(1);
    expect(screen.getByRole("button", { name: /descargar geojson/i })).toBeInTheDocument();
  });

  it("renders viewport_drift summary showing all screen rafts and nearest distance when no impact", async () => {
    const user = userEvent.setup();
    mockCreatePrediction.mockResolvedValue({
      job_id: "pred_drift_01",
      status: "queued",
      created_at: "2026-07-18T15:30:00Z",
    });
    mockGetPrediction.mockResolvedValue({
      job_id: "pred_drift_01",
      status: "completed",
      stage: "completed",
      created_at: "2026-07-18T15:30:00Z",
      summary: {
        alert_level: "LIMPIO",
        threatening_rafts: 0,
        expected_area_m2: 0,
        expected_tons: 0,
        earliest_eta_hours: null,
        earliest_eta_ast: null,
        median_eta_hours: null,
        median_eta_ast: null,
        segment_length_km: 6.1,
        display_mode: "viewport_drift",
        viewport_rafts_count: 14,
        viewport_total_area_m2: 42000.0,
        viewport_total_tons: 84.0,
        nearest_raft_id: "balsa_04",
        nearest_raft_distance_km: 7.4,
        nearest_raft_impacts_corridor: false,
      },
      geojson: { type: "FeatureCollection", features: [] },
    });

    render(<HomePage />);
    await user.click(screen.getByRole("button", { name: "Pick A" }));
    await user.click(screen.getByRole("button", { name: "Pick B" }));
    await user.click(screen.getByRole("button", { name: /ejecutar predicción/i }));

    await waitFor(() => {
      expect(screen.getByText(/deriva en pantalla/i)).toBeInTheDocument();
    });
    expect(screen.getByText("LIMPIO")).toBeInTheDocument();
    expect(screen.getByText("14")).toBeInTheDocument();
    expect(screen.getByText("7.4 km")).toBeInTheDocument();
    expect(screen.getByText("84.0 t")).toBeInTheDocument();
  });

  it("displays backend 422 validation error clearly", async () => {
    const user = userEvent.setup();
    const { ApiError } = await import("@/lib/api");
    mockCreatePrediction.mockRejectedValue(
      new ApiError("Point A is 18.20 km from coastline (max 5.0 km)", 422)
    );

    render(<HomePage />);
    await user.click(screen.getByRole("button", { name: "Pick A" }));
    await user.click(screen.getByRole("button", { name: "Pick B" }));
    await user.click(screen.getByRole("button", { name: /ejecutar predicción/i }));

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(/18\.20 km from coastline/i);
    });
  });
});
