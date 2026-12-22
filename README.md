# logistics-weather-pipeline

Pipeline ETL cuaca, klasifikasi risiko keterlambatan pengiriman, dan dashboard operasional untuk koridor distribusi Jawa Tengah dan DIY (Semarang, Boyolali, Surakarta, Yogyakarta).

Proyek ini berfokus pada reliabilitas ingesti data, pemisahan konfigurasi dari logika utama, pencegahan duplikasi pada SQLite, pencatatan log terstruktur, serta tampilan dashboard yang padat dan mudah dipindai.

## Arsitektur Alur Data

```mermaid
flowchart LR
  A["Open-Meteo API"] --> B["Extract (src/pipeline.py)"]
  B --> C["Transform & Risk Score (Pandas)"]
  C --> D["Load SQLite (data/logistics_weather.db)"]
  E["Synthetic Bootstrap Data"] --> F["Train RandomForest (src/train_model.py)"]
  F --> G["Model Artifact (models/delay_model.pkl)"]
  D --> H["Predict & Export (src/predict.py)"]
  G --> H
  H --> I["SQLite predictions & dashboard/data.json"]
  I --> J["Dashboard (dashboard/index.html)"]
```

## Struktur Direktori

```text
logistics-weather-pipeline/
├── .github/
│   └── workflows/
│       └── pipeline.yml        # Jadwal cron harian & trigger manual (workflow_dispatch)
├── dashboard/
│   ├── index.html              # Antarmuka operasional (HTML semantik)
│   ├── styles.css              # Desain utilitarian responsif + tema terang/gelap
│   ├── app.js                  # Filter, pengurutan, grafik SVG, ekspor JSON
│   └── data.json               # Hasil ekspor ringkasan prediksi & riwayat per jam
├── data/
│   └── logistics_weather.db    # Database SQLite (weather_logs, predictions, pipeline_runs)
├── logs/
│   └── pipeline.log            # Log terstruktur format JSON lines
├── models/
│   ├── delay_model.pkl         # Artefak RandomForestClassifier (joblib)
│   └── delay_model_meta.json   # Metadata, fitur, dan metrik evaluasi holdout
├── src/
│   ├── __init__.py
│   ├── config.py               # Koordinat kota, threshold risiko, path file, konstanta model
│   ├── logging_utils.py        # Formatter JSON lines untuk file dan teks untuk stdout
│   ├── pipeline.py             # ETL: retry/backoff per kota, validasi skema, deduplikasi
│   ├── train_model.py          # Pembuatan dataset sintetis bootstrap dan pelatihan model
│   └── predict.py              # Inferensi data terbaru dan ekspor dashboard/data.json
├── .gitignore
├── requirements.txt
└── README.md
```

## Sumber Data dan Keterbatasan Model

- Data cuaca (suhu, kelembapan relatif, curah hujan, hujan, kecepatan angin, kode cuaca WMO) ditarik langsung dari Open-Meteo Forecast API tanpa API key untuk empat titik koordinat nyata di koridor Jawa Tengah dan DIY.
- Label keterlambatan pengiriman (`Tepat Waktu` vs `Berisiko Terlambat`) pada `src/train_model.py` adalah **data sintetis bootstrap** (`dataset_source: synthetic_bootstrap`). Proyek ini belum terhubung ke log historis pengiriman armada aktual, sehingga skor probabilitas keterlambatan berfungsi sebagai simulasi terstruktur sampai dataset operasional nyata tersedia untuk pelatihan ulang.
- Indeks risiko cuaca (`weather_risk_score`, rentang 0 sampai 100) dihitung secara deterministik dari curah hujan dan kecepatan angin: bobot 65 poin untuk curah hujan (jenuh di 15 mm/j) dan 35 poin untuk kecepatan angin (jenuh di 45 km/j). Ambang status: `Rendah` (`< 30`), `Sedang` (`30` sampai `59.9`), `Tinggi` (`>= 60`).

## Hasil Verifikasi Awal

Hasil eksekusi nyata yang dijalankan di lingkungan lokal:

- Ingesti pertama `src/pipeline.py`: 4 dari 4 kota berhasil, 196 baris diekstrak, 196 baris baru dimasukkan ke `weather_logs`, 0 duplikat dilewati.
- Ingesti kedua `src/pipeline.py` (uji idempotensi): 196 baris diekstrak, 0 baris baru dimasukkan, 196 duplikat dilewati berdasarkan constraint `UNIQUE(city, observed_at)`.
- Uji ketahanan gagal jaringan (DNS tidak tersedia di sandbox): mekanisme retry 3x dengan exponential backoff (1.5s, 3.0s) mencatat error per kota di `logs/pipeline.log` dan status `failed` di tabel `pipeline_runs` tanpa exception tersembunyi.
- Evaluasi model holdout (`n_train=1920`, `n_test=480`, `rf-v1-synthetic-bootstrap`): precision `0.7609`, recall `0.5097`, F1 `0.6105`, ROC-AUC `0.7636`.

## Setup Lokal di Windows (PowerShell)

1. Masuk ke folder proyek dan buat virtual environment:

```powershell
cd d:\PROJECT\logistics-weather-pipeline
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

2. Pasang dependensi:

```powershell
pip install -r requirements.txt
```

3. Latih model bootstrap awal:

```powershell
python src/train_model.py
```

4. Jalankan pipeline ETL cuaca dan prediksi:

```powershell
python src/pipeline.py
python src/predict.py
```

5. Buka dashboard melalui server HTTP lokal (diperlukan agar `fetch("data.json")` tidak terblokir kebijakan CORS `file://`):

```powershell
python -m http.server 8000 --directory dashboard
```

Lalu buka `http://localhost:8000` di browser.

## Skema Database SQLite

- `weather_logs`: observasi per jam dan kondisi terkini per kota dengan constraint `UNIQUE(city, observed_at)` serta kolom `had_missing_values` untuk audit imputasi.
- `predictions`: hasil inferensi per `(city, observed_at, model_version)` beserta `delay_probability`, `prediction_label`, dan `primary_factor`.
- `pipeline_runs`: catatan riwayat setiap eksekusi ETL (`status`, jumlah kota berhasil/gagal, baris masuk, duplikat dilewati, dan ringkasan error).

## Otomatisasi GitHub Actions

Workflow `.github/workflows/pipeline.yml` berjalan setiap hari pada `00:00 UTC` (07:00 WIB) dan mendukung eksekusi manual melalui `workflow_dispatch`. Workflow memastikan `models/delay_model.pkl` tersedia, menjalankan `src/pipeline.py` dan `src/predict.py`, lalu melakukan commit hanya jika terdapat perubahan pada `dashboard/data.json`, `data/logistics_weather.db`, atau artefak model.

## Desain Dashboard

Dashboard dibangun dengan HTML, CSS, dan JavaScript tanpa framework eksternal atau skrip pihak ketiga yang menghambat render. Fitur yang benar-benar terhubung ke data:

- Ringkasan titik risiko tertinggi beserta rekapitulasi jumlah kota dan eksekusi ETL terakhir.
- Skema koridor empat kota yang dapat dipilih untuk memusatkan grafik tren per jam.
- Filter tingkat risiko (`Semua`, `Rendah`, `Sedang`, `Tinggi`), pencarian kota/koridor, dan pengurutan multi-kriteria.
- Tampilan tabel di layar lebar yang beralih menjadi daftar kartu terstruktur di layar sempit.
- Grafik SVG interaktif (`Skor Risiko`, `Curah Hujan`, `Kecepatan Angin`, `Suhu`) yang dapat diakses lewat mouse, sentuhan, maupun keyboard (`Tab` + `Focus`).
- Unduh `data.json` lokal melalui Blob API, tombol muat ulang data, dan pengalih tema terang/gelap.
- State lengkap untuk kondisi memuat (`loading`), gagal membaca file (`error` disertai perintah perbaikan), dan data/filter kosong (`empty`).
