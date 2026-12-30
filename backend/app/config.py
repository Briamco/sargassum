"""Centralized configuration and immutable scientific constants for SargazoRD."""

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# --- Scientific Constants (DO NOT MODIFY without scientific regression tests) ---
# Definitive Sentinel-2 L2A spectral detection & hysteresis thresholds (validated in Copernicus Browser)
UMBRAL_FAI_REL: float = 0.030
UMBRAL_FAI_08_REL: float = 0.024
MAX_FAI_PARALLAX_DIFF: float = 0.025
MIN_NIR_PARALLAX_RATIO: float = 0.70
MIN_REDEDGE_JUMP: float = 0.008
MAX_SWIR22_EXCESS: float = 0.008
MIN_NIR_SWIR16_DIFF: float = 0.015
MIN_NIR_RED_REL: float = 0.012
MIN_NIR_GREEN_RATIO: float = 0.85
MIN_CLUSTER_PIXELS: int = 4
MIN_FAI_PICO_BALSA: float = 0.065
MIN_FAI_08_PICO_BALSA: float = 0.055
MIN_NIR_RED_PICO_BALSA: float = 0.050

# Additional calibrated spectral/cloud/coastal filters
MAX_BLUE_REFL: float = 0.085
MAX_SWIR_REFL: float = 0.085
MAX_SWIR22_REFL: float = 0.055
DILATACION_NUBES_PX: int = 10  # 200 m at 20 m/px
BUFFER_COSTA_M: float = 600.0
MAX_BALSAS_SIMULAR: int = 100

# Sentinel-2 L2A nominal wavelengths (nm)
LAMBDA_RED_NM: float = 665.0
LAMBDA_NIR08_NM: float = 842.0
LAMBDA_NIR_NM: float = 865.0
LAMBDA_SWIR_NM: float = 1610.0

# Lagrangian physics & drift parameters
ALPHA_VIENTO: float = 0.015
K_DIFUSION: float = 12.0  # m²/s
DT_SECONDS: float = 1800.0  # 30 minutes
MAX_STOKES_SPEED_MS: float = 0.35  # m/s
MIN_WAVE_PERIOD_S: float = 1.5  # s
MAX_OCEAN_SPEED_MS: float = 2.5  # m/s
GRAVITY_MS2: float = 9.80665

# Operational impact & biomass conversion (14,890 m² -> 29.8 ton in docs/sdd.md)
BIOMASS_KG_PER_M2: float = 2.0
MIN_THREAT_PROB_PCT: float = 5.0

# Calibrated alert thresholds (expected tonnage, from validated Colab notebook)
ALERT_MEDIUM_MIN_TONS: float = 12.0
ALERT_HIGH_MIN_TONS: float = 40.0
ALERT_LOW_MAX_AREA_M2: float = 6_000.0
ALERT_MEDIUM_MAX_AREA_M2: float = 20_000.0

# --- Geospatial & Corridor Constants ---
CRS_WGS84: str = "EPSG:4326"
CRS_UTM19N: str = "EPSG:32619"
LOCAL_TIMEZONE: str = "America/Santo_Domingo"

MAX_COAST_DISTANCE_M: float = 5_000.0
MIN_SEGMENT_LENGTH_M: float = 500.0
MAX_SEGMENT_LENGTH_M: float = 60_000.0
CORRIDOR_BUFFER_M: float = 800.0
LAND_INWARD_TOLERANCE_M: float = 150.0
AOI_MAX_EAST_LON: float = -67.98  # Excludes Isla de Mona & Isla Monito
AOI_MIN_SCAN_KM: float = 20.0
AOI_MAX_SCAN_KM: float = 85.0
AOI_MAX_SPEED_KMH: float = 1.8

# Regional viewport clamp bounds (legacy DR defaults) & global operation constants
REGIONAL_MIN_LON: float = -69.15
REGIONAL_MIN_LAT: float = 18.00
REGIONAL_MAX_LON: float = AOI_MAX_EAST_LON
REGIONAL_MAX_LAT: float = 19.15
DEFAULT_GENERAL_FORECAST_HOURS: int = 120
NEAREST_RAFTS_PRIORITY_COUNT: int = 40

COASTLINE_CACHE_CELL_DEG: float = 0.5
COASTLINE_CACHE_TTL_DAYS: int = 30
MAX_VIEWPORT_SCAN_KM: float = 85.0
MAX_POINT_SEPARATION_KM: float = 70.0
GLOBAL_MIN_LON: float = -179.95
GLOBAL_MAX_LON: float = 179.95
GLOBAL_MIN_LAT: float = -80.0
GLOBAL_MAX_LAT: float = 80.0

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables, backend/.env, or defaults."""

    model_config = SettingsConfigDict(
        env_prefix="SARGAZO_",
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "SargazoRD Coastline Predictor API"
    api_prefix: str = "/api/v1"

    coastline_geojson_path: Path = BASE_DIR / "app" / "data" / "costa_este_rd.geojson"
    coastline_cache_db_path: Path = BASE_DIR / "data" / "coastline_cache.db"
    natural_earth_land_path: Path = BASE_DIR / "app" / "data" / "ne_10m_land.geojson"
    natural_earth_land_url: str = (
        "https://raw.githubusercontent.com/nvkelso/natural-earth-vector/master/geojson/ne_10m_land.geojson"
    )
    overpass_urls: list[str] = [
        "https://overpass-api.de/api/interpreter",
        "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
        "https://overpass.kumi.systems/api/interpreter",
        "https://overpass.private.coffee/api/interpreter",
    ]
    overpass_timeout_s: float = 20.0
    jobs_db_path: Path = BASE_DIR / "data" / "jobs.db"
    geojson_dir: Path = BASE_DIR / "data" / "geojson"

    # STAC catalogs
    stac_earth_search_url: str = "https://earth-search.aws.element84.com/v1"
    stac_planetary_computer_url: str = "https://planetarycomputer.microsoft.com/api/stac/v1"
    stac_collection: str = "sentinel-2-l2a"
    max_cloud_cover_pct: float = 35.0
    default_realtime_days: int = 7

    # Open-Meteo endpoints
    open_meteo_marine_url: str = "https://marine-api.open-meteo.com/v1/marine"
    open_meteo_forecast_url: str = "https://api.open-meteo.com/v1/forecast"
    open_meteo_archive_url: str = "https://archive-api.open-meteo.com/v1/archive"

    # Optional CMEMS credentials
    cmems_username: str | None = None
    cmems_password: str | None = None

    cors_origins: list[str] = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ]


settings = Settings()
