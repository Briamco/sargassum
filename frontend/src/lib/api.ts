import type {
  PredictionCreatedResponse,
  PredictionRequest,
  PredictionResponse,
} from "@/types/prediction";

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export class ApiError extends Error {
  status: number;

  constructor(message: string, status: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

async function parseErrorMessage(response: Response): Promise<string> {
  try {
    const body = await response.json();
    const detail = body?.detail;
    if (typeof detail === "string") {
      return detail;
    }
    if (Array.isArray(detail) && detail.length > 0) {
      return detail
        .map((item) => {
          const msg = item?.msg ?? "Valor inválido";
          const loc = Array.isArray(item?.loc) ? item.loc.slice(1).join(".") : "";
          return loc ? `${loc}: ${msg}` : msg;
        })
        .join("; ");
    }
    return `Error HTTP ${response.status}`;
  } catch {
    return `Error HTTP ${response.status}`;
  }
}

export async function createPrediction(
  payload: PredictionRequest
): Promise<PredictionCreatedResponse> {
  const response = await fetch(`${API_BASE}/api/v1/predictions`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (!response.ok) {
    throw new ApiError(await parseErrorMessage(response), response.status);
  }
  return (await response.json()) as PredictionCreatedResponse;
}

export async function getPrediction(jobId: string): Promise<PredictionResponse> {
  const response = await fetch(`${API_BASE}/api/v1/predictions/${encodeURIComponent(jobId)}`);
  if (!response.ok) {
    throw new ApiError(await parseErrorMessage(response), response.status);
  }
  return (await response.json()) as PredictionResponse;
}
