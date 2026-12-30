export type JobStatus = "queued" | "running" | "completed" | "failed";
export type JobStage =
  | "queued"
  | "satellite"
  | "detecting"
  | "ocean_field"
  | "simulating"
  | "completed"
  | "failed";
export type AlertLevel = "LIMPIO" | "BAJO" | "MEDIO" | "ALTO";
export type DisplayMode = "corridor_impact" | "viewport_drift";

export interface GeoPoint {
  lat: number;
  lon: number;
}

export interface ViewportBBox {
  min_lon: number;
  min_lat: number;
  max_lon: number;
  max_lat: number;
}

export interface DateRange {
  start_date: string;
  end_date: string;
}

export interface PredictionRequest {
  point_a: GeoPoint;
  point_b: GeoPoint;
  forecast_hours?: number;
  date_range?: DateRange | null;
  viewport_bbox?: ViewportBBox | null;
}

export interface PredictionCreatedResponse {
  job_id: string;
  status: JobStatus;
  created_at: string;
}

export interface PredictionMetadata {
  scene_date_utc: string;
  tiles_used: string[];
  forecast_hours: number;
  physics_source: string;
  scan_bbox_wgs84?: number[] | null;
}

export interface PredictionSummary {
  alert_level: AlertLevel;
  threatening_rafts: number;
  expected_area_m2: number;
  expected_tons: number;
  earliest_eta_hours: number | null;
  earliest_eta_ast: string | null;
  earliest_eta_utc?: string | null;
  median_eta_hours: number | null;
  median_eta_ast: string | null;
  median_eta_utc?: string | null;
  segment_length_km: number;
  display_mode?: DisplayMode;
  viewport_rafts_count?: number;
  viewport_total_area_m2?: number;
  viewport_total_tons?: number;
  nearest_raft_id?: string | null;
  nearest_raft_distance_km?: number | null;
  nearest_raft_impacts_corridor?: boolean;
}

export interface PredictionResponse {
  job_id: string;
  status: JobStatus;
  stage: JobStage;
  created_at: string;
  date_window?: DateRange | null;
  metadata?: PredictionMetadata | null;
  summary?: PredictionSummary | null;
  geojson?: GeoJSON.FeatureCollection | null;
  error?: string | null;
}
