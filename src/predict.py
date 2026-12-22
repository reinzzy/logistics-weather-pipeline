from __future__ import annotations

import json
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib
import pandas as pd

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.config import (
    CITY_MAP,
    DASHBOARD_DATA_PATH,
    DB_PATH,
    DELAY_PROBABILITY_THRESHOLD,
    FEATURE_COLUMNS,
    HISTORY_POINTS_PER_CITY,
    LABEL_DELAY_RISK,
    LABEL_ON_TIME,
    MODEL_META_PATH,
    MODEL_PATH,
    MODEL_VERSION,
    RISK_LEVEL_HIGH_MIN,
    RISK_LEVEL_MEDIUM_MIN,
    describe_weather_code,
)
from src.logging_utils import get_logger
from src.pipeline import init_db

logger = get_logger("predict")


def determine_primary_factor(row: pd.Series) -> str:
    """Summarize the dominant operational risk driver from measured weather features."""
    reasons: list[str] = []
    precip = float(row["precipitation"])
    wind = float(row["wind_speed_10m"])
    is_peak = int(row["is_peak_hour"]) == 1

    if precip >= 10.0:
        reasons.append(f"Hujan lebat ({precip:.2f} mm/j)")
    elif precip >= 2.5:
        reasons.append(f"Hujan sedang ({precip:.2f} mm/j)")
    elif precip > 0.0:
        reasons.append(f"Gerimis ({precip:.2f} mm/j)")

    if wind >= 35.0:
        reasons.append(f"Angin kencang ({wind:.1f} km/j)")
    elif wind >= 22.0:
        reasons.append(f"Angin cukup kencang ({wind:.1f} km/j)")

    if is_peak:
        reasons.append("Jam sibuk koridor")

    if not reasons:
        return "Cuaca stabil dan di luar jam sibuk"
    return ", ".join(reasons)


def load_latest_weather(conn: sqlite3.Connection) -> pd.DataFrame:
    query = """
        SELECT w.*
        FROM weather_logs w
        INNER JOIN (
            SELECT city, MAX(observed_at) AS max_observed_at
            FROM weather_logs
            GROUP BY city
        ) latest
            ON w.city = latest.city
           AND w.observed_at = latest.max_observed_at
        ORDER BY w.city
    """
    return pd.read_sql_query(query, conn)


def load_city_history(conn: sqlite3.Connection, limit_per_city: int = HISTORY_POINTS_PER_CITY) -> dict[str, list[dict[str, Any]]]:
    query = """
        SELECT
            city, observed_at, temperature_2m, relative_humidity_2m,
            precipitation, wind_speed_10m, weather_code,
            weather_risk_score, risk_level
        FROM weather_logs
        ORDER BY observed_at DESC
    """
    df = pd.read_sql_query(query, conn)
    history: dict[str, list[dict[str, Any]]] = {}
    if df.empty:
        return history

    for city_name, group in df.groupby("city"):
        subset = group.head(limit_per_city).sort_values("observed_at")
        history[str(city_name)] = [
            {
                "observed_at": str(r.observed_at),
                "temperature_2m": round(float(r.temperature_2m), 1),
                "relative_humidity_2m": round(float(r.relative_humidity_2m), 1),
                "precipitation": round(float(r.precipitation), 2),
                "wind_speed_10m": round(float(r.wind_speed_10m), 1),
                "weather_code": int(r.weather_code),
                "weather_label": describe_weather_code(r.weather_code),
                "weather_risk_score": round(float(r.weather_risk_score), 1),
                "risk_level": str(r.risk_level),
            }
            for r in subset.itertuples(index=False)
        ]
    return history


def load_pipeline_runs(conn: sqlite3.Connection, limit: int = 8) -> list[dict[str, Any]]:
    query = """
        SELECT
            id, started_at, finished_at, status,
            cities_succeeded, cities_failed,
            rows_extracted, rows_transformed, rows_inserted, rows_skipped,
            failed_cities, error_summary
        FROM pipeline_runs
        ORDER BY id DESC
        LIMIT ?
    """
    df = pd.read_sql_query(query, conn, params=(limit,))
    if df.empty:
        return []
    runs: list[dict[str, Any]] = []
    for r in df.itertuples(index=False):
        try:
            failed_list = json.loads(r.failed_cities) if r.failed_cities else []
        except json.JSONDecodeError:
            failed_list = []
        runs.append(
            {
                "id": int(r.id),
                "started_at": str(r.started_at),
                "finished_at": str(r.finished_at),
                "status": str(r.status),
                "cities_succeeded": int(r.cities_succeeded),
                "cities_failed": int(r.cities_failed),
                "rows_extracted": int(r.rows_extracted),
                "rows_transformed": int(r.rows_transformed),
                "rows_inserted": int(r.rows_inserted),
                "rows_skipped": int(r.rows_skipped),
                "failed_cities": failed_list,
                "error_summary": str(r.error_summary),
            }
        )
    return runs


def run_predictions(
    db_path: Path = DB_PATH,
    model_path: Path = MODEL_PATH,
    meta_path: Path = MODEL_META_PATH,
    output_path: Path = DASHBOARD_DATA_PATH,
) -> dict[str, Any]:
    """Load model and latest SQLite weather observations, save predictions, export dashboard JSON."""
    if not model_path.exists():
        raise FileNotFoundError(
            f"Model artifact not found at {model_path}. Run src/train_model.py first."
        )
    if not db_path.exists():
        raise FileNotFoundError(
            f"Database not found at {db_path}. Run src/pipeline.py first."
        )

    model = joblib.load(model_path)
    model_meta: dict[str, Any] = {}
    if meta_path.exists():
        model_meta = json.loads(meta_path.read_text(encoding="utf-8"))

    model_version = str(model_meta.get("model_version", MODEL_VERSION))
    threshold = float(model_meta.get("delay_threshold", DELAY_PROBABILITY_THRESHOLD))
    predicted_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

    with sqlite3.connect(db_path) as conn:
        init_db(conn)
        latest_df = load_latest_weather(conn)
        if latest_df.empty:
            raise ValueError("weather_logs table is empty. Run src/pipeline.py first.")

        X = latest_df[list(FEATURE_COLUMNS)]
        probabilities = model.predict_proba(X)[:, 1]

        prediction_rows: list[tuple[Any, ...]] = []
        city_entries: list[dict[str, Any]] = []

        for idx, row in latest_df.iterrows():
            prob = round(float(probabilities[idx]), 4)
            label = LABEL_DELAY_RISK if prob >= threshold else LABEL_ON_TIME
            primary_factor = determine_primary_factor(row)
            city_name = str(row["city"])
            city_cfg = CITY_MAP.get(city_name)

            prediction_rows.append(
                (
                    city_name,
                    str(row["observed_at"]),
                    model_version,
                    prob,
                    label,
                    float(row["weather_risk_score"]),
                    str(row["risk_level"]),
                    primary_factor,
                    predicted_at,
                )
            )
            city_entries.append(
                {
                    "city": city_name,
                    "corridor": str(row["corridor"]),
                    "route_order": city_cfg.route_order if city_cfg else 99,
                    "latitude": city_cfg.latitude if city_cfg else None,
                    "longitude": city_cfg.longitude if city_cfg else None,
                    "observed_at": str(row["observed_at"]),
                    "temperature_2m": round(float(row["temperature_2m"]), 1),
                    "relative_humidity_2m": round(float(row["relative_humidity_2m"]), 1),
                    "precipitation": round(float(row["precipitation"]), 2),
                    "rain": round(float(row["rain"]), 2),
                    "wind_speed_10m": round(float(row["wind_speed_10m"]), 1),
                    "weather_code": int(row["weather_code"]),
                    "weather_label": describe_weather_code(row["weather_code"]),
                    "weather_risk_score": round(float(row["weather_risk_score"]), 1),
                    "risk_level": str(row["risk_level"]),
                    "hour_of_day": int(row["hour_of_day"]),
                    "is_peak_hour": bool(row["is_peak_hour"]),
                    "delay_probability": prob,
                    "delay_probability_pct": round(prob * 100.0, 1),
                    "prediction_label": label,
                    "primary_factor": primary_factor,
                }
            )

        conn.executemany(
            """
            INSERT OR REPLACE INTO predictions (
                city, observed_at, model_version,
                delay_probability, prediction_label,
                weather_risk_score, risk_level,
                primary_factor, predicted_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            prediction_rows,
        )
        conn.commit()

        history = load_city_history(conn)
        pipeline_runs = load_pipeline_runs(conn)

    city_entries.sort(key=lambda item: item["route_order"])
    highest_risk = max(city_entries, key=lambda item: (item["delay_probability"], item["weather_risk_score"]))

    payload: dict[str, Any] = {
        "generated_at": predicted_at,
        "timezone": "Asia/Jakarta",
        "data_source": {
            "weather": "Open-Meteo Forecast API (observasi per jam dan kondisi terkini)",
            "delay_labels": model_meta.get("dataset_source", "synthetic_bootstrap"),
            "notice": (
                "Data cuaca diambil dari Open-Meteo API. Probabilitas keterlambatan dihasilkan oleh "
                "model RandomForest yang dilatih pada data sintetis bootstrap karena log historis "
                "pengiriman aktual belum terhubung."
            ),
        },
        "thresholds": {
            "risk_medium_min": RISK_LEVEL_MEDIUM_MIN,
            "risk_high_min": RISK_LEVEL_HIGH_MIN,
            "delay_probability": threshold,
        },
        "summary": {
            "total_cities": len(city_entries),
            "high_risk_count": sum(1 for c in city_entries if c["risk_level"] == "Tinggi"),
            "medium_risk_count": sum(1 for c in city_entries if c["risk_level"] == "Sedang"),
            "low_risk_count": sum(1 for c in city_entries if c["risk_level"] == "Rendah"),
            "delay_risk_count": sum(1 for c in city_entries if c["prediction_label"] == LABEL_DELAY_RISK),
            "avg_risk_score": round(
                sum(c["weather_risk_score"] for c in city_entries) / len(city_entries), 1
            ),
            "max_risk_city": highest_risk["city"],
            "latest_observed_at": max(c["observed_at"] for c in city_entries),
        },
        "cities": city_entries,
        "history": history,
        "model": model_meta,
        "pipeline_runs": pipeline_runs,
    }

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

    logger.info(
        "Predictions generated and exported",
        extra={
            "cities_predicted": len(city_entries),
            "delay_risk_count": payload["summary"]["delay_risk_count"],
            "output_path": str(output_path),
            "model_version": model_version,
        },
    )
    print(f"Predicted {len(city_entries)} cities -> {output_path}")
    return payload


if __name__ == "__main__":
    run_predictions()
