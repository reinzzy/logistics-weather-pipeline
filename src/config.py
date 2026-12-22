from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
MODELS_DIR = BASE_DIR / "models"
LOGS_DIR = BASE_DIR / "logs"
DASHBOARD_DIR = BASE_DIR / "dashboard"

DB_PATH = DATA_DIR / "logistics_weather.db"
MODEL_PATH = MODELS_DIR / "delay_model.pkl"
MODEL_META_PATH = MODELS_DIR / "delay_model_meta.json"
LOG_PATH = LOGS_DIR / "pipeline.log"
DASHBOARD_DATA_PATH = DASHBOARD_DIR / "data.json"

OPEN_METEO_URL = "https://api.open-meteo.com/v1/forecast"
API_TIMEOUT_SECONDS = 10
MAX_RETRIES = 3
RETRY_BACKOFF_SECONDS = 1.5
TIMEZONE = "Asia/Jakarta"
HOURLY_VARIABLES = (
    "temperature_2m",
    "relative_humidity_2m",
    "precipitation",
    "rain",
    "wind_speed_10m",
    "weather_code",
)

HISTORY_PAST_DAYS = 1
HISTORY_POINTS_PER_CITY = 24


@dataclass(frozen=True)
class CityConfig:
    name: str
    latitude: float
    longitude: float
    corridor: str
    route_order: int
    congestion_factor: float


CITIES: tuple[CityConfig, ...] = (
    CityConfig(
        name="Semarang",
        latitude=-6.9667,
        longitude=110.4167,
        corridor="Pantura dan Pelabuhan Tanjung Emas",
        route_order=1,
        congestion_factor=1.18,
    ),
    CityConfig(
        name="Boyolali",
        latitude=-7.5333,
        longitude=110.6000,
        corridor="Koridor Tol Trans-Jawa (Lereng Merapi-Merbabu)",
        route_order=2,
        congestion_factor=0.92,
    ),
    CityConfig(
        name="Surakarta",
        latitude=-7.5755,
        longitude=110.8243,
        corridor="Solo Raya dan Simpul Distribusi Timur",
        route_order=3,
        congestion_factor=1.12,
    ),
    CityConfig(
        name="Yogyakarta",
        latitude=-7.7956,
        longitude=110.3695,
        corridor="Koridor Selatan DIY",
        route_order=4,
        congestion_factor=1.15,
    ),
)

CITY_MAP: dict[str, CityConfig] = {city.name: city for city in CITIES}

RISK_PRECIP_SATURATION_MM = 15.0
RISK_WIND_SATURATION_KMH = 45.0
RISK_PRECIP_WEIGHT = 65.0
RISK_WIND_WEIGHT = 35.0

RISK_LEVEL_MEDIUM_MIN = 30.0
RISK_LEVEL_HIGH_MIN = 60.0

VALIDATION_BOUNDS: dict[str, tuple[float, float]] = {
    "temperature_2m": (-10.0, 55.0),
    "relative_humidity_2m": (0.0, 100.0),
    "precipitation": (0.0, 300.0),
    "rain": (0.0, 300.0),
    "wind_speed_10m": (0.0, 200.0),
}

REQUIRED_WEATHER_COLUMNS: tuple[str, ...] = (
    "city",
    "observed_at",
    "temperature_2m",
    "relative_humidity_2m",
    "precipitation",
    "rain",
    "wind_speed_10m",
    "weather_code",
)

FEATURE_COLUMNS: tuple[str, ...] = (
    "temperature_2m",
    "relative_humidity_2m",
    "precipitation",
    "wind_speed_10m",
    "weather_risk_score",
    "hour_of_day",
    "is_peak_hour",
)

PEAK_HOURS_WIB: frozenset[int] = frozenset({7, 8, 9, 16, 17, 18, 19})
DELAY_PROBABILITY_THRESHOLD = 0.50
LABEL_ON_TIME = "Tepat Waktu"
LABEL_DELAY_RISK = "Berisiko Terlambat"

SYNTHETIC_SAMPLE_COUNT = 2400
SYNTHETIC_RANDOM_SEED = 42
MODEL_VERSION = "rf-v1-synthetic-bootstrap"

WMO_WEATHER_LABELS: dict[int, str] = {
    0: "Cerah",
    1: "Sebagian cerah",
    2: "Berawan sebagian",
    3: "Mendung",
    45: "Kabut",
    48: "Kabut tebal",
    51: "Gerimis ringan",
    53: "Gerimis sedang",
    55: "Gerimis lebat",
    56: "Gerimis dingin ringan",
    57: "Gerimis dingin lebat",
    61: "Hujan ringan",
    63: "Hujan sedang",
    65: "Hujan lebat",
    66: "Hujan dingin ringan",
    67: "Hujan dingin lebat",
    71: "Presipitasi ringan",
    73: "Presipitasi sedang",
    75: "Presipitasi lebat",
    80: "Hujan lokal ringan",
    81: "Hujan lokal sedang",
    82: "Hujan lokal lebat",
    95: "Badai petir",
    96: "Badai petir dengan es ringan",
    99: "Badai petir dengan es lebat",
}


def compute_weather_risk_score(precipitation_mm: float, wind_speed_kmh: float) -> float:
    """Compute a bounded 0-100 risk index from rainfall (mm/h) and wind speed (km/h)."""
    precip_ratio = min(max(precipitation_mm, 0.0) / RISK_PRECIP_SATURATION_MM, 1.0)
    wind_ratio = min(max(wind_speed_kmh, 0.0) / RISK_WIND_SATURATION_KMH, 1.0)
    score = (precip_ratio * RISK_PRECIP_WEIGHT) + (wind_ratio * RISK_WIND_WEIGHT)
    return round(min(max(score, 0.0), 100.0), 1)


def classify_risk_level(risk_score: float) -> str:
    """Map a numeric risk score into Rendah, Sedang, or Tinggi."""
    if risk_score >= RISK_LEVEL_HIGH_MIN:
        return "Tinggi"
    if risk_score >= RISK_LEVEL_MEDIUM_MIN:
        return "Sedang"
    return "Rendah"


def describe_weather_code(code: int | float | None) -> str:
    if code is None:
        return "Tidak diketahui"
    return WMO_WEATHER_LABELS.get(int(code), f"Kode cuaca {int(code)}")
