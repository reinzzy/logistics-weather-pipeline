from __future__ import annotations

import json
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pandas as pd
import requests

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.config import (
    API_TIMEOUT_SECONDS,
    CITIES,
    DB_PATH,
    HISTORY_PAST_DAYS,
    HOURLY_VARIABLES,
    MAX_RETRIES,
    OPEN_METEO_URL,
    PEAK_HOURS_WIB,
    REQUIRED_WEATHER_COLUMNS,
    RETRY_BACKOFF_SECONDS,
    TIMEZONE,
    VALIDATION_BOUNDS,
    CityConfig,
    classify_risk_level,
    compute_weather_risk_score,
)
from src.logging_utils import get_logger

logger = get_logger("pipeline")
RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})


def init_db(conn: sqlite3.Connection) -> None:
    """Create SQLite tables for weather observations, predictions, and run logs."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS weather_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            city TEXT NOT NULL,
            corridor TEXT NOT NULL,
            observed_at TEXT NOT NULL,
            temperature_2m REAL NOT NULL,
            relative_humidity_2m REAL NOT NULL,
            precipitation REAL NOT NULL,
            rain REAL NOT NULL,
            wind_speed_10m REAL NOT NULL,
            weather_code INTEGER NOT NULL,
            weather_risk_score REAL NOT NULL,
            risk_level TEXT NOT NULL,
            hour_of_day INTEGER NOT NULL,
            is_peak_hour INTEGER NOT NULL,
            had_missing_values INTEGER NOT NULL DEFAULT 0,
            ingested_at TEXT NOT NULL,
            UNIQUE(city, observed_at)
        )
        """
    )
    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_weather_logs_city_time
        ON weather_logs (city, observed_at DESC)
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS predictions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            city TEXT NOT NULL,
            observed_at TEXT NOT NULL,
            model_version TEXT NOT NULL,
            delay_probability REAL NOT NULL,
            prediction_label TEXT NOT NULL,
            weather_risk_score REAL NOT NULL,
            risk_level TEXT NOT NULL,
            primary_factor TEXT NOT NULL,
            predicted_at TEXT NOT NULL,
            UNIQUE(city, observed_at, model_version)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS pipeline_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            started_at TEXT NOT NULL,
            finished_at TEXT NOT NULL,
            status TEXT NOT NULL,
            cities_succeeded INTEGER NOT NULL,
            cities_failed INTEGER NOT NULL,
            rows_extracted INTEGER NOT NULL,
            rows_transformed INTEGER NOT NULL,
            rows_inserted INTEGER NOT NULL,
            rows_skipped INTEGER NOT NULL,
            failed_cities TEXT NOT NULL,
            error_summary TEXT NOT NULL
        )
        """
    )
    conn.commit()


def fetch_city_weather(city: CityConfig, session: requests.Session) -> dict[str, Any]:
    """Fetch recent hourly weather records up to the current hour from Open-Meteo."""
    params = {
        "latitude": city.latitude,
        "longitude": city.longitude,
        "hourly": ",".join(HOURLY_VARIABLES),
        "current": ",".join(HOURLY_VARIABLES),
        "past_days": HISTORY_PAST_DAYS,
        "forecast_days": 1,
        "timezone": TIMEZONE,
    }
    last_error: Exception | None = None

    for attempt in range(1, MAX_RETRIES + 1):
        try:
            response = session.get(
                OPEN_METEO_URL,
                params=params,
                timeout=API_TIMEOUT_SECONDS,
            )
            if response.status_code in RETRYABLE_STATUS_CODES:
                raise requests.HTTPError(
                    f"HTTP {response.status_code} from Open-Meteo",
                    response=response,
                )
            response.raise_for_status()
            payload = response.json()
            if not isinstance(payload, dict) or "hourly" not in payload:
                raise ValueError("Response payload missing 'hourly' object")
            return payload
        except (requests.RequestException, ValueError) as exc:
            last_error = exc
            is_retryable = not isinstance(exc, requests.HTTPError) or (
                exc.response is not None and exc.response.status_code in RETRYABLE_STATUS_CODES
            )
            if attempt < MAX_RETRIES and is_retryable:
                wait_seconds = RETRY_BACKOFF_SECONDS * (2 ** (attempt - 1))
                logger.warning(
                    "Fetch attempt failed, retrying",
                    extra={
                        "city": city.name,
                        "attempt": attempt,
                        "max_retries": MAX_RETRIES,
                        "wait_seconds": wait_seconds,
                        "error": str(exc),
                    },
                )
                time.sleep(wait_seconds)
            else:
                break

    raise RuntimeError(f"Failed fetching {city.name} after {MAX_RETRIES} attempts: {last_error}") from last_error


def payload_to_rows(city: CityConfig, payload: dict[str, Any]) -> list[dict[str, Any]]:
    hourly = payload["hourly"]
    timestamps = hourly.get("time")
    if not isinstance(timestamps, list) or not timestamps:
        raise ValueError(f"Empty hourly timestamps for {city.name}")

    current = payload.get("current") or {}
    current_time_str = current.get("time")
    cutoff = (
        datetime.fromisoformat(current_time_str)
        if isinstance(current_time_str, str)
        else datetime.now(ZoneInfo(TIMEZONE)).replace(tzinfo=None)
    )

    rows: list[dict[str, Any]] = []
    for idx, ts_str in enumerate(timestamps):
        observed_dt = datetime.fromisoformat(ts_str)
        if observed_dt > cutoff:
            continue
        row: dict[str, Any] = {
            "city": city.name,
            "corridor": city.corridor,
            "observed_at": observed_dt.isoformat(timespec="minutes"),
        }
        for col in HOURLY_VARIABLES:
            values = hourly.get(col)
            row[col] = values[idx] if isinstance(values, list) and idx < len(values) else None
        rows.append(row)

    if current_time_str and current:
        current_dt = datetime.fromisoformat(current_time_str)
        # Keep the latest current reading aligned to minute precision.
        rows.append(
            {
                "city": city.name,
                "corridor": city.corridor,
                "observed_at": current_dt.isoformat(timespec="minutes"),
                **{col: current.get(col) for col in HOURLY_VARIABLES},
            }
        )
    return rows


def extract_all_cities() -> tuple[pd.DataFrame, list[dict[str, str]]]:
    """Extract weather data per city so a single failure does not abort the batch."""
    all_rows: list[dict[str, Any]] = []
    failures: list[dict[str, str]] = []

    with requests.Session() as session:
        session.headers.update({"User-Agent": "logistics-weather-pipeline/1.0"})
        for city in CITIES:
            try:
                payload = fetch_city_weather(city, session)
                city_rows = payload_to_rows(city, payload)
                all_rows.extend(city_rows)
                logger.info(
                    "Extracted city weather",
                    extra={"city": city.name, "rows": len(city_rows)},
                )
            except (RuntimeError, ValueError, KeyError, TypeError) as exc:
                logger.error(
                    "City extraction failed",
                    extra={"city": city.name, "error": str(exc)},
                )
                failures.append({"city": city.name, "error": str(exc)})

    return pd.DataFrame(all_rows), failures


def transform_weather_data(raw_df: pd.DataFrame) -> pd.DataFrame:
    """Validate schema, impute missing values, drop invalid rows, and engineer risk features."""
    if raw_df.empty:
        return pd.DataFrame()

    missing_cols = [col for col in REQUIRED_WEATHER_COLUMNS if col not in raw_df.columns]
    if missing_cols:
        raise ValueError(f"Missing required columns in extracted data: {missing_cols}")

    df = raw_df.copy()
    df["observed_dt"] = pd.to_datetime(df["observed_at"], errors="coerce")
    df = df.dropna(subset=["city", "observed_dt"])
    df["observed_at"] = df["observed_dt"].dt.strftime("%Y-%m-%dT%H:%M")

    # Prefer the latest observation if current and hourly share the same timestamp.
    df = df.drop_duplicates(subset=["city", "observed_at"], keep="last").reset_index(drop=True)

    numeric_cols = (
        "temperature_2m",
        "relative_humidity_2m",
        "precipitation",
        "rain",
        "wind_speed_10m",
        "weather_code",
    )
    for col in numeric_cols:
        df[col] = pd.to_numeric(df[col], errors="coerce")

    df["had_missing_values"] = df[list(numeric_cols)].isna().any(axis=1).astype(int)

    # Drop out-of-range readings before computing imputation medians so outliers
    # cannot skew replacement values for legitimately missing rows.
    valid_mask = pd.Series(True, index=df.index)
    for col, (low, high) in VALIDATION_BOUNDS.items():
        non_null_invalid = df[col].notna() & (~df[col].between(low, high))
        dropped = int(non_null_invalid.sum())
        if dropped > 0:
            logger.warning(
                "Dropped out-of-range measurements",
                extra={"column": col, "dropped_rows": dropped, "bounds": [low, high]},
            )
        valid_mask &= ~non_null_invalid

    df = df.loc[valid_mask].copy()
    if df.empty:
        return df

    for zero_col in ("precipitation", "rain"):
        df[zero_col] = df[zero_col].fillna(0.0)

    df["weather_code"] = df["weather_code"].fillna(0).astype(int)

    for col in ("temperature_2m", "relative_humidity_2m", "wind_speed_10m"):
        city_medians = df.groupby("city")[col].transform("median")
        global_median = df[col].median()
        fallback = float(global_median) if pd.notna(global_median) else 0.0
        df[col] = df[col].fillna(city_medians).fillna(fallback)

    df["weather_risk_score"] = [
        compute_weather_risk_score(precip, wind)
        for precip, wind in zip(df["precipitation"], df["wind_speed_10m"])
    ]
    df["risk_level"] = df["weather_risk_score"].map(classify_risk_level)
    df["hour_of_day"] = df["observed_dt"].dt.hour.astype(int)
    df["is_peak_hour"] = df["hour_of_day"].isin(PEAK_HOURS_WIB).astype(int)
    df["ingested_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")

    ordered_cols = [
        "city",
        "corridor",
        "observed_at",
        "temperature_2m",
        "relative_humidity_2m",
        "precipitation",
        "rain",
        "wind_speed_10m",
        "weather_code",
        "weather_risk_score",
        "risk_level",
        "hour_of_day",
        "is_peak_hour",
        "had_missing_values",
        "ingested_at",
    ]
    return df[ordered_cols].sort_values(["city", "observed_at"]).reset_index(drop=True)


def load_weather_logs(conn: sqlite3.Connection, df: pd.DataFrame) -> tuple[int, int]:
    """Insert transformed weather rows while ignoring duplicate (city, observed_at) keys."""
    if df.empty:
        return 0, 0

    before_changes = conn.total_changes
    rows = [
        (
            str(r.city),
            str(r.corridor),
            str(r.observed_at),
            round(float(r.temperature_2m), 2),
            round(float(r.relative_humidity_2m), 2),
            round(float(r.precipitation), 2),
            round(float(r.rain), 2),
            round(float(r.wind_speed_10m), 2),
            int(r.weather_code),
            float(r.weather_risk_score),
            str(r.risk_level),
            int(r.hour_of_day),
            int(r.is_peak_hour),
            int(r.had_missing_values),
            str(r.ingested_at),
        )
        for r in df.itertuples(index=False)
    ]
    conn.executemany(
        """
        INSERT OR IGNORE INTO weather_logs (
            city, corridor, observed_at,
            temperature_2m, relative_humidity_2m, precipitation, rain, wind_speed_10m,
            weather_code, weather_risk_score, risk_level,
            hour_of_day, is_peak_hour, had_missing_values, ingested_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )
    conn.commit()
    inserted = conn.total_changes - before_changes
    skipped = len(rows) - inserted
    return inserted, skipped


def record_pipeline_run(
    conn: sqlite3.Connection,
    started_at: str,
    status: str,
    cities_succeeded: int,
    failures: list[dict[str, str]],
    rows_extracted: int,
    rows_transformed: int,
    rows_inserted: int,
    rows_skipped: int,
) -> None:
    finished_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    failed_cities = json.dumps([item["city"] for item in failures], ensure_ascii=False)
    error_summary = "; ".join(f"{item['city']}: {item['error']}" for item in failures)
    conn.execute(
        """
        INSERT INTO pipeline_runs (
            started_at, finished_at, status,
            cities_succeeded, cities_failed,
            rows_extracted, rows_transformed, rows_inserted, rows_skipped,
            failed_cities, error_summary
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            started_at,
            finished_at,
            status,
            cities_succeeded,
            len(failures),
            rows_extracted,
            rows_transformed,
            rows_inserted,
            rows_skipped,
            failed_cities,
            error_summary,
        ),
    )
    conn.commit()


def run_pipeline(db_path: Path = DB_PATH) -> int:
    """Execute the Extract-Transform-Load pipeline and return process exit code."""
    started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    db_path.parent.mkdir(parents=True, exist_ok=True)
    logger.info("Pipeline execution started", extra={"cities_count": len(CITIES)})

    raw_df, failures = extract_all_cities()
    rows_extracted = len(raw_df)
    cities_succeeded = len(CITIES) - len(failures)

    transformed_df = pd.DataFrame()
    rows_inserted = 0
    rows_skipped = 0
    status = "failed" if cities_succeeded == 0 else ("partial" if failures else "success")

    with sqlite3.connect(db_path) as conn:
        init_db(conn)
        if not raw_df.empty:
            transformed_df = transform_weather_data(raw_df)
            rows_inserted, rows_skipped = load_weather_logs(conn, transformed_df)
        record_pipeline_run(
            conn=conn,
            started_at=started_at,
            status=status,
            cities_succeeded=cities_succeeded,
            failures=failures,
            rows_extracted=rows_extracted,
            rows_transformed=len(transformed_df),
            rows_inserted=rows_inserted,
            rows_skipped=rows_skipped,
        )

    logger.info(
        "Pipeline execution finished",
        extra={
            "status": status,
            "cities_succeeded": cities_succeeded,
            "cities_failed": len(failures),
            "rows_extracted": rows_extracted,
            "rows_transformed": len(transformed_df),
            "rows_inserted": rows_inserted,
            "rows_skipped": rows_skipped,
            "db_path": str(db_path),
        },
    )
    return 0 if cities_succeeded > 0 else 1


if __name__ == "__main__":
    raise SystemExit(run_pipeline())
