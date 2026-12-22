from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import (
    classification_report,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
    roc_auc_score,
)
from sklearn.model_selection import train_test_split

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.config import (
    CITIES,
    DELAY_PROBABILITY_THRESHOLD,
    FEATURE_COLUMNS,
    MODEL_META_PATH,
    MODEL_PATH,
    MODEL_VERSION,
    PEAK_HOURS_WIB,
    SYNTHETIC_RANDOM_SEED,
    SYNTHETIC_SAMPLE_COUNT,
    compute_weather_risk_score,
)
from src.logging_utils import get_logger

logger = get_logger("train_model")

# Delay labels are synthetically generated to bootstrap the classifier until
# real historical dispatch outcome logs are connected.
DATASET_SOURCE = "synthetic_bootstrap"


def generate_synthetic_history(
    n_samples: int = SYNTHETIC_SAMPLE_COUNT,
    seed: int = SYNTHETIC_RANDOM_SEED,
) -> pd.DataFrame:
    """Create realistic synthetic Central Java weather and delay records for bootstrapping."""
    rng = np.random.default_rng(seed)
    city_names = [city.name for city in CITIES]
    congestion_map = {city.name: city.congestion_factor for city in CITIES}

    chosen_cities = rng.choice(city_names, size=n_samples)
    hours = rng.integers(0, 24, size=n_samples)
    is_peak = np.isin(hours, list(PEAK_HOURS_WIB)).astype(int)

    # Afternoon convective rain is more frequent in Java inland corridors.
    afternoon_factor = np.where((hours >= 13) & (hours <= 19), 1.6, 0.8)
    rain_occurs = rng.random(n_samples) < np.clip(0.28 * afternoon_factor, 0.0, 0.75)

    precipitation = np.where(
        rain_occurs,
        rng.gamma(shape=1.6, scale=4.2, size=n_samples),
        0.0,
    )
    precipitation = np.round(np.clip(precipitation, 0.0, 45.0), 2)

    is_coastal = np.isin(chosen_cities, ["Semarang"])
    base_wind = np.where(is_coastal, 16.5, 10.5)
    wind_speed = base_wind + rng.normal(0.0, 5.5, size=n_samples) + (precipitation * 0.65)
    wind_speed = np.round(np.clip(wind_speed, 2.0, 62.0), 2)

    diurnal = np.sin((hours - 8) * np.pi / 12.0) * 4.2
    temp_base = np.where(chosen_cities == "Boyolali", 24.5, np.where(is_coastal, 29.8, 28.0))
    temperature = temp_base + diurnal - (precipitation * 0.14) + rng.normal(0.0, 1.3, size=n_samples)
    temperature = np.round(np.clip(temperature, 16.0, 38.0), 2)

    humidity = np.where(is_coastal, 74.0, 72.0) + (precipitation * 1.4) - (diurnal * 2.1) + rng.normal(0.0, 6.0, size=n_samples)
    humidity = np.round(np.clip(humidity, 42.0, 99.0), 2)

    risk_scores = np.array(
        [
            compute_weather_risk_score(float(p), float(w))
            for p, w in zip(precipitation, wind_speed)
        ]
    )

    congestion = np.array([congestion_map[name] for name in chosen_cities])
    logits = (
        -2.35
        + 0.068 * risk_scores
        + 0.11 * precipitation
        + 0.04 * wind_speed
        + 0.85 * is_peak * congestion
        + rng.normal(0.0, 0.55, size=n_samples)
    )
    probs = 1.0 / (1.0 + np.exp(-logits))
    is_delayed = (rng.random(n_samples) < probs).astype(int)

    return pd.DataFrame(
        {
            "city": chosen_cities,
            "temperature_2m": temperature,
            "relative_humidity_2m": humidity,
            "precipitation": precipitation,
            "wind_speed_10m": wind_speed,
            "weather_risk_score": risk_scores,
            "hour_of_day": hours,
            "is_peak_hour": is_peak,
            "is_delayed": is_delayed,
            "dataset_source": DATASET_SOURCE,
        }
    )


def train_and_evaluate(
    model_path: Path = MODEL_PATH,
    meta_path: Path = MODEL_META_PATH,
) -> dict[str, Any]:
    """Train RandomForestClassifier on synthetic bootstrap data and persist artifacts."""
    df = generate_synthetic_history()
    X = df[list(FEATURE_COLUMNS)]
    y = df["is_delayed"]

    X_train, X_test, y_train, y_test = train_test_split(
        X,
        y,
        test_size=0.20,
        random_state=SYNTHETIC_RANDOM_SEED,
        stratify=y,
    )

    model = RandomForestClassifier(
        n_estimators=200,
        max_depth=8,
        min_samples_leaf=5,
        class_weight="balanced",
        random_state=SYNTHETIC_RANDOM_SEED,
        n_jobs=-1,
    )
    model.fit(X_train, y_train)

    y_proba = model.predict_proba(X_test)[:, 1]
    y_pred = (y_proba >= DELAY_PROBABILITY_THRESHOLD).astype(int)

    precision = float(precision_score(y_test, y_pred, zero_division=0))
    recall = float(recall_score(y_test, y_pred, zero_division=0))
    f1 = float(f1_score(y_test, y_pred, zero_division=0))
    roc_auc = float(roc_auc_score(y_test, y_proba))
    cm = confusion_matrix(y_test, y_pred).tolist()

    importances = {
        feature: round(float(score), 4)
        for feature, score in sorted(
            zip(FEATURE_COLUMNS, model.feature_importances_),
            key=lambda item: item[1],
            reverse=True,
        )
    }

    model_path.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(model, model_path)

    metadata: dict[str, Any] = {
        "model_version": MODEL_VERSION,
        "algorithm": "RandomForestClassifier",
        "dataset_source": DATASET_SOURCE,
        "dataset_note": (
            "Label keterlambatan historis adalah data sintetis untuk bootstrap awal model "
            "hingga log pengiriman aktual tersedia."
        ),
        "trained_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "feature_columns": list(FEATURE_COLUMNS),
        "delay_threshold": DELAY_PROBABILITY_THRESHOLD,
        "n_samples_total": int(len(df)),
        "n_train": int(len(X_train)),
        "n_test": int(len(X_test)),
        "positive_rate": round(float(y.mean()), 4),
        "metrics": {
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1": round(f1, 4),
            "roc_auc": round(roc_auc, 4),
            "confusion_matrix": cm,
        },
        "feature_importances": importances,
    }
    meta_path.write_text(json.dumps(metadata, indent=2, ensure_ascii=False), encoding="utf-8")

    logger.info(
        "Model training completed",
        extra={
            "model_version": MODEL_VERSION,
            "dataset_source": DATASET_SOURCE,
            "n_train": len(X_train),
            "n_test": len(X_test),
            "precision": round(precision, 4),
            "recall": round(recall, 4),
            "f1": round(f1, 4),
            "roc_auc": round(roc_auc, 4),
            "model_path": str(model_path),
        },
    )

    print("Dataset source: SYNTHETIC BOOTSTRAP (bukan log pengiriman aktual)")
    print(f"Model saved: {model_path}")
    print(f"Metadata saved: {meta_path}")
    print(
        classification_report(
            y_test,
            y_pred,
            target_names=["Tepat Waktu", "Berisiko Terlambat"],
            digits=4,
        )
    )
    print(f"ROC-AUC: {roc_auc:.4f}")
    return metadata


if __name__ == "__main__":
    train_and_evaluate()
