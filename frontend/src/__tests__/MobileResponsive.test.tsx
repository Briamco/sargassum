import { useEffect } from "react";
import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ViewportBBox } from "@/types/prediction";

const MOCK_VIEWPORT: ViewportBBox = {
  min_lon: -68.6,
  min_lat: 18.35,
  max_lon: -68.1,
  max_lat: 18.7,
};

vi.mock("@/components/MapSelector", () => ({
  MapSelector: ({
    onSelectPoint,
    onViewportChange,
  }: {
    onSelectPoint: (pt: { lat: number; lon: number }) => void;
    onViewportChange?: (bbox: ViewportBBox) => void;
  }) => {
    useEffect(() => {
      onViewportChange?.(MOCK_VIEWPORT);
    }, [onViewportChange]);
    return (
      <div data-testid="mock-map">
        <button
          type="button"
          onClick={() => onSelectPoint({ lat: 36.71, lon: -4.41 })}
        >
          Pick A
        </button>
        <button
          type="button"
          onClick={() => onSelectPoint({ lat: 36.72, lon: -4.35 })}
        >
          Pick B
        </button>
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

function mockMobileViewport() {
  Object.defineProperty(window, "matchMedia", {
    writable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches: query.includes("max-width: 767px"),
      media: query,
      onchange: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  });
}

describe("Mobile Responsive Layout", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mockMobileViewport();
  });

  it("removes horizon menu button, sends viewport_bbox from bottom dock, and auto-opens results sheet", async () => {
    const user = userEvent.setup();
    mockCreatePrediction.mockResolvedValue({
      job_id: "pred_mobile_01",
      status: "queued",
      created_at: "2026-12-30T14:00:00Z",
    });
    mockGetPrediction.mockResolvedValue({
      job_id: "pred_mobile_01",
      status: "completed",
      stage: "completed",
      created_at: "2026-12-30T14:00:00Z",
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
        viewport_rafts_count: 5,
        viewport_total_area_m2: 12000,
        viewport_total_tons: 24,
        nearest_raft_id: "balsa_01",
        nearest_raft_distance_km: 4.8,
        nearest_raft_impacts_corridor: false,
      },
      geojson: { type: "FeatureCollection", features: [] },
    });

    render(<HomePage />);

    // Horizon button and DR presets removed in global automatic mode
    expect(screen.queryByRole("button", { name: /cambiar horas de predicción/i })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Cap Cana" })).not.toBeInTheDocument();

    // Pick coastal points directly on map and execute prediction from bottom dock
    await user.click(screen.getByRole("button", { name: "Pick A" }));
    await user.click(screen.getByRole("button", { name: "Pick B" }));
    await user.click(screen.getByRole("button", { name: /ejecutar predicción/i }));

    await waitFor(() => {
      expect(mockCreatePrediction).toHaveBeenCalledWith({
        point_a: { lat: 36.71, lon: -4.41 },
        point_b: { lat: 36.72, lon: -4.35 },
        viewport_bbox: MOCK_VIEWPORT,
      });
    });

    // Bottom sheet auto-opens with completed viewport_drift summary
    const dialog = await screen.findByRole("dialog", { name: /opciones y resultados/i });
    expect(within(dialog).getByText("LIMPIO")).toBeInTheDocument();
    expect(within(dialog).getByText("4.8 km")).toBeInTheDocument();
  });

  it("opens bottom sheet for optional date range and validates inverted dates", async () => {
    const user = userEvent.setup();
    render(<HomePage />);

    await user.click(screen.getByRole("button", { name: "Pick A" }));
    await user.click(screen.getByRole("button", { name: "Pick B" }));
    await user.click(screen.getByRole("button", { name: /opciones avanzadas/i }));

    const dialog = screen.getByRole("dialog", { name: /opciones y resultados/i });
    expect(dialog).toBeInTheDocument();

    const startInput = screen.getByLabelText(/fecha inicio/i);
    const endInput = screen.getByLabelText(/fecha fin/i);

    await user.type(startInput, "2026-07-25");
    await user.type(endInput, "2026-07-17");

    await user.click(screen.getByRole("button", { name: /cerrar panel/i }));
    await user.click(screen.getByRole("button", { name: /ejecutar predicción/i }));

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(/anterior o igual/i);
    });
    expect(mockCreatePrediction).not.toHaveBeenCalled();

    mockCreatePrediction.mockResolvedValue({
      job_id: "pred_mobile_hist",
      status: "queued",
      created_at: "2026-12-30T14:00:00Z",
    });
    mockGetPrediction.mockResolvedValue({
      job_id: "pred_mobile_hist",
      status: "completed",
      stage: "completed",
      created_at: "2026-12-30T14:00:00Z",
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
        viewport_rafts_count: 0,
        viewport_total_area_m2: 0,
        viewport_total_tons: 0,
      },
      geojson: { type: "FeatureCollection", features: [] },
    });

    await user.clear(screen.getByLabelText(/fecha inicio/i));
    await user.type(screen.getByLabelText(/fecha inicio/i), "2026-07-17");
    await user.clear(screen.getByLabelText(/fecha fin/i));
    await user.type(screen.getByLabelText(/fecha fin/i), "2026-07-20");
    await user.click(screen.getByRole("button", { name: /cerrar panel/i }));
    await user.click(screen.getByRole("button", { name: /ejecutar predicción/i }));

    await waitFor(() => {
      expect(mockCreatePrediction).toHaveBeenCalledWith({
        point_a: { lat: 36.71, lon: -4.41 },
        point_b: { lat: 36.72, lon: -4.35 },
        viewport_bbox: MOCK_VIEWPORT,
        date_range: { start_date: "2026-07-17", end_date: "2026-07-20" },
      });
    });
  });
});
