import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { ControlPanel } from "@/components/ControlPanel";

const DEFAULT_PROPS = {
  pointA: { lat: 21.08, lon: -86.77 },
  pointB: { lat: 21.13, lon: -86.75 },
  onClearPoints: vi.fn(),
  onSubmit: vi.fn(),
  isSubmitting: false,
  jobStatus: null,
  jobStage: null,
};

describe("ControlPanel", () => {
  it("disables submit button until both Point A and Point B are selected", () => {
    render(<ControlPanel {...DEFAULT_PROPS} pointB={null} />);
    expect(screen.getByRole("button", { name: /ejecutar predicción/i })).toBeDisabled();
  });

  it("omits date_range when optional advanced section is collapsed", async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn();
    render(<ControlPanel {...DEFAULT_PROPS} onSubmit={onSubmit} />);

    await user.click(screen.getByRole("button", { name: /ejecutar predicción/i }));
    expect(onSubmit).toHaveBeenCalledTimes(1);
    expect(onSubmit).toHaveBeenCalledWith(null);
  });

  it("runs general automatic 5-day prediction without manual horizon or DR preset buttons", () => {
    render(<ControlPanel {...DEFAULT_PROPS} />);
    expect(screen.queryByRole("button", { name: "24h" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "120h" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Cap Cana" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Bávaro" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Isla Saona" })).not.toBeInTheDocument();
    expect(screen.getByText(/cualquier costa del mundo/i)).toBeInTheDocument();
    expect(screen.getByText(/predicción general automática/i)).toBeInTheDocument();
  });

  it("validates start_date <= end_date when optional date range is expanded", async () => {
    const user = userEvent.setup();
    const onSubmit = vi.fn();
    render(<ControlPanel {...DEFAULT_PROPS} onSubmit={onSubmit} />);

    await user.click(screen.getByRole("button", { name: /opciones avanzadas/i }));

    const startInput = screen.getByLabelText(/fecha inicio/i);
    const endInput = screen.getByLabelText(/fecha fin/i);

    await user.type(startInput, "2026-07-25");
    await user.type(endInput, "2026-07-17");

    await user.click(screen.getByRole("button", { name: /ejecutar predicción/i }));
    expect(screen.getByRole("alert")).toHaveTextContent(/anterior o igual/i);
    expect(onSubmit).not.toHaveBeenCalled();

    await user.clear(startInput);
    await user.type(startInput, "2026-07-17");
    await user.clear(endInput);
    await user.type(endInput, "2026-07-20");

    await user.click(screen.getByRole("button", { name: /ejecutar predicción/i }));
    expect(onSubmit).toHaveBeenCalledWith({
      start_date: "2026-07-17",
      end_date: "2026-07-20",
    });
  });
});
