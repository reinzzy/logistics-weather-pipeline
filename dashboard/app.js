(() => {
  "use strict";

  const DATA_URL = "data.json";
  const THEME_STORAGE_KEY = "lwp-theme";

  const METRIC_CONFIG = {
    weather_risk_score: {
      label: "Skor Risiko Cuaca",
      unit: "poin",
      minZero: true,
      fixedMax: 100,
    },
    precipitation: {
      label: "Curah Hujan",
      unit: "mm/j",
      minZero: true,
      fixedMax: null,
    },
    wind_speed_10m: {
      label: "Kecepatan Angin",
      unit: "km/j",
      minZero: true,
      fixedMax: null,
    },
    temperature_2m: {
      label: "Suhu Udara",
      unit: "°C",
      minZero: false,
      fixedMax: null,
    },
  };

  const FEATURE_LABELS = {
    weather_risk_score: "Skor risiko cuaca",
    precipitation: "Curah hujan",
    wind_speed_10m: "Kecepatan angin",
    is_peak_hour: "Indikator jam sibuk",
    hour_of_day: "Jam observasi (WIB)",
    relative_humidity_2m: "Kelembapan relatif",
    temperature_2m: "Suhu udara",
  };

  const state = {
    payload: null,
    riskFilter: "all",
    searchQuery: "",
    sortBy: "delay_desc",
    selectedCity: "",
    activeMetric: "weather_risk_score",
  };

  const el = {
    stateLoading: document.getElementById("state-loading"),
    stateError: document.getElementById("state-error"),
    stateEmpty: document.getElementById("state-empty"),
    errorMessage: document.getElementById("error-message"),
    content: document.getElementById("dashboard-content"),
    headerUpdated: document.getElementById("header-updated"),
    reloadBtn: document.getElementById("reload-btn"),
    retryBtn: document.getElementById("retry-btn"),
    exportBtn: document.getElementById("export-btn"),
    themeToggle: document.getElementById("theme-toggle"),
    dataNoticeText: document.getElementById("data-notice-text"),
    focalCityName: document.getElementById("focal-city-name"),
    focalCityCorridor: document.getElementById("focal-city-corridor"),
    focalRiskChip: document.getElementById("focal-risk-chip"),
    focalProb: document.getElementById("focal-prob"),
    focalPredictionLabel: document.getElementById("focal-prediction-label"),
    focalRiskScore: document.getElementById("focal-risk-score"),
    focalPrecip: document.getElementById("focal-precip"),
    focalWind: document.getElementById("focal-wind"),
    focalTempRh: document.getElementById("focal-temp-rh"),
    focalTime: document.getElementById("focal-time"),
    focalFactor: document.getElementById("focal-factor"),
    summaryTotalCities: document.getElementById("summary-total-cities"),
    summaryDelayCount: document.getElementById("summary-delay-count"),
    summaryTierBreakdown: document.getElementById("summary-tier-breakdown"),
    summaryAvgRisk: document.getElementById("summary-avg-risk"),
    summaryLastRun: document.getElementById("summary-last-run"),
    thresholdNote: document.getElementById("threshold-note"),
    corridorTrack: document.getElementById("corridor-track"),
    corridorSelectedLabel: document.getElementById("corridor-selected-label"),
    filterBtns: Array.from(document.querySelectorAll(".filter-btn")),
    searchInput: document.getElementById("search-input"),
    sortSelect: document.getElementById("sort-select"),
    tableEmptyFilter: document.getElementById("table-empty-filter"),
    resetFilterBtn: document.getElementById("reset-filter-btn"),
    routeTableWrap: document.getElementById("route-table-wrap"),
    routeTableBody: document.getElementById("route-table-body"),
    mobileRouteList: document.getElementById("mobile-route-list"),
    trendCitySelect: document.getElementById("trend-city-select"),
    tabBtns: Array.from(document.querySelectorAll(".tab-btn")),
    chartReadout: document.getElementById("chart-readout"),
    chartSvgWrap: document.getElementById("chart-svg-wrap"),
    modelMetaLine: document.getElementById("model-meta-line"),
    modelMetricsList: document.getElementById("model-metrics-list"),
    importanceList: document.getElementById("importance-list"),
    runsEmpty: document.getElementById("runs-empty"),
    runsWrap: document.getElementById("runs-wrap"),
    runsTableBody: document.getElementById("runs-table-body"),
  };

  function riskClass(level) {
    if (level === "Tinggi") return "high";
    if (level === "Sedang") return "medium";
    if (level === "Rendah") return "low";
    return "neutral";
  }

  function formatUtcShort(isoString) {
    if (!isoString) return "-";
    const d = new Date(isoString);
    if (Number.isNaN(d.getTime())) return isoString;
    const pad = (n) => String(n).padStart(2, "0");
    return `${d.getUTCFullYear()}-${pad(d.getUTCMonth() + 1)}-${pad(d.getUTCDate())} ${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}`;
  }

  function formatLocalObserved(isoString) {
    if (!isoString) return "-";
    return isoString.replace("T", " ");
  }

  function clearChildren(node) {
    while (node.firstChild) {
      node.removeChild(node.firstChild);
    }
  }

  function createEl(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  function applyTheme(theme) {
    const resolved = theme === "dark" ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", resolved);
    el.themeToggle.setAttribute("aria-pressed", String(resolved === "dark"));
    el.themeToggle.textContent = resolved === "dark" ? "Tema terang" : "Tema gelap";
    try {
      window.localStorage.setItem(THEME_STORAGE_KEY, resolved);
    } catch (_err) {
      // Storage can be blocked in restricted browser contexts.
    }
  }

  function initTheme() {
    let saved = null;
    try {
      saved = window.localStorage.getItem(THEME_STORAGE_KEY);
    } catch (_err) {
      saved = null;
    }
    applyTheme(saved === "dark" ? "dark" : "light");
  }

  function showView(viewName, errorText) {
    el.stateLoading.hidden = viewName !== "loading";
    el.stateError.hidden = viewName !== "error";
    el.stateEmpty.hidden = viewName !== "empty";
    el.content.hidden = viewName !== "content";
    if (viewName === "error" && errorText) {
      el.errorMessage.textContent = errorText;
    }
  }

  function selectCity(cityName) {
    state.selectedCity = cityName;
    el.trendCitySelect.value = cityName;
    el.corridorSelectedLabel.textContent = `Kota aktif: ${cityName}`;
    renderCorridor();
    renderFilteredCities();
    renderTrendChart();
  }

  function renderOverview(payload) {
    const cities = payload.cities || [];
    const summary = payload.summary || {};
    const thresholds = payload.thresholds || {};

    el.headerUpdated.textContent = `Update terakhir: ${formatLocalObserved(summary.latest_observed_at)} WIB`;
    el.dataNoticeText.textContent = payload.data_source && payload.data_source.notice
      ? payload.data_source.notice
      : "Data cuaca bersumber dari Open-Meteo API.";

    const highest = [...cities].sort((a, b) => {
      if (b.delay_probability !== a.delay_probability) {
        return b.delay_probability - a.delay_probability;
      }
      return b.weather_risk_score - a.weather_risk_score;
    })[0];

    if (highest) {
      const cls = riskClass(highest.risk_level);
      el.focalCityName.textContent = highest.city;
      el.focalCityCorridor.textContent = highest.corridor;
      el.focalRiskChip.textContent = `Risiko ${highest.risk_level}`;
      el.focalRiskChip.className = `status-chip status-${cls}`;
      el.focalProb.textContent = `${highest.delay_probability_pct.toFixed(1)}%`;
      el.focalPredictionLabel.textContent = highest.prediction_label;
      el.focalRiskScore.textContent = `${highest.weather_risk_score.toFixed(1)}`;
      el.focalPrecip.textContent = `${highest.precipitation.toFixed(2)} mm/j`;
      el.focalWind.textContent = `${highest.wind_speed_10m.toFixed(1)} km/j`;
      el.focalTempRh.textContent = `${highest.temperature_2m.toFixed(1)}°C / ${highest.relative_humidity_2m.toFixed(0)}%`;
      el.focalTime.textContent = formatLocalObserved(highest.observed_at);
      el.focalFactor.textContent = highest.primary_factor;
    }

    el.summaryTotalCities.textContent = String(summary.total_cities ?? cities.length);
    el.summaryDelayCount.textContent = `${summary.delay_risk_count ?? 0} dari ${summary.total_cities ?? cities.length} kota`;
    el.summaryTierBreakdown.textContent = `R:${summary.low_risk_count ?? 0} S:${summary.medium_risk_count ?? 0} T:${summary.high_risk_count ?? 0}`;
    el.summaryAvgRisk.textContent = `${Number(summary.avg_risk_score ?? 0).toFixed(1)} / 100`;

    const lastRun = (payload.pipeline_runs || [])[0];
    if (lastRun) {
      el.summaryLastRun.textContent = `${lastRun.status} (+${lastRun.rows_inserted} / skip ${lastRun.rows_skipped})`;
    } else {
      el.summaryLastRun.textContent = "Belum ada log";
    }

    const medMin = thresholds.risk_medium_min ?? 30;
    const highMin = thresholds.risk_high_min ?? 60;
    const probThreshold = Math.round((thresholds.delay_probability ?? 0.5) * 100);
    el.thresholdNote.textContent =
      `Ambang skor cuaca: Rendah < ${medMin}, Sedang ${medMin} sampai ${highMin - 0.1}, Tinggi >= ${highMin}. ` +
      `Batas label keterlambatan: probabilitas >= ${probThreshold}%.`;
  }

  function renderCorridor() {
    const cities = [...(state.payload.cities || [])].sort((a, b) => a.route_order - b.route_order);
    clearChildren(el.corridorTrack);

    cities.forEach((city) => {
      const btn = createEl("button", "corridor-node");
      btn.type = "button";
      const isSelected = city.city === state.selectedCity;
      if (isSelected) btn.classList.add("is-selected");
      btn.setAttribute("aria-pressed", String(isSelected));
      btn.addEventListener("click", () => selectCity(city.city));

      const top = createEl("div", "corridor-node-top");
      top.appendChild(createEl("span", "corridor-order", `Titik ${city.route_order}`));
      const chip = createEl("span", `status-chip status-${riskClass(city.risk_level)}`, city.risk_level);
      top.appendChild(chip);

      const name = createEl("span", "corridor-name", city.city);
      const stats = createEl("div", "corridor-stats mono");
      stats.appendChild(createEl("span", "", `Risiko ${city.weather_risk_score.toFixed(1)}`));
      stats.appendChild(createEl("span", "", `Delay ${city.delay_probability_pct.toFixed(1)}%`));
      stats.appendChild(createEl("span", "", `${city.precipitation.toFixed(1)} mm/j`));

      btn.appendChild(top);
      btn.appendChild(name);
      btn.appendChild(stats);
      el.corridorTrack.appendChild(btn);
    });
  }

  function getFilteredAndSortedCities() {
    const cities = [...(state.payload.cities || [])];
    const query = state.searchQuery.trim().toLowerCase();

    const filtered = cities.filter((city) => {
      if (state.riskFilter !== "all" && city.risk_level !== state.riskFilter) {
        return false;
      }
      if (query) {
        const haystack = `${city.city} ${city.corridor} ${city.weather_label} ${city.primary_factor}`.toLowerCase();
        return haystack.includes(query);
      }
      return true;
    });

    filtered.sort((a, b) => {
      switch (state.sortBy) {
        case "risk_desc":
          return b.weather_risk_score - a.weather_risk_score;
        case "precip_desc":
          return b.precipitation - a.precipitation;
        case "wind_desc":
          return b.wind_speed_10m - a.wind_speed_10m;
        case "route_asc":
          return a.route_order - b.route_order;
        case "delay_desc":
        default:
          return b.delay_probability - a.delay_probability;
      }
    });

    return filtered;
  }

  function buildRiskMeter(city) {
    const wrap = createEl("div", "risk-meter");
    const head = createEl("div", "risk-meter-head");
    head.appendChild(createEl("span", "mono", city.weather_risk_score.toFixed(1)));
    head.appendChild(createEl("span", `status-chip status-${riskClass(city.risk_level)}`, city.risk_level));
    const track = createEl("div", "bar-track");
    const fill = createEl("div", `bar-fill bar-fill-${riskClass(city.risk_level)}`);
    fill.style.width = `${Math.min(Math.max(city.weather_risk_score, 0), 100)}%`;
    track.appendChild(fill);
    wrap.appendChild(head);
    wrap.appendChild(track);
    return wrap;
  }

  function renderFilteredCities() {
    const rows = getFilteredAndSortedCities();
    clearChildren(el.routeTableBody);
    clearChildren(el.mobileRouteList);

    const hasRows = rows.length > 0;
    el.tableEmptyFilter.hidden = hasRows;
    el.routeTableWrap.hidden = !hasRows;
    el.mobileRouteList.hidden = !hasRows;

    if (!hasRows) return;

    rows.forEach((city) => {
      const tr = document.createElement("tr");
      if (city.city === state.selectedCity) tr.classList.add("is-selected");

      const tdCity = document.createElement("td");
      const cityBtn = createEl("button", "city-select-link", city.city);
      cityBtn.type = "button";
      cityBtn.addEventListener("click", () => selectCity(city.city));
      tdCity.appendChild(cityBtn);
      tdCity.appendChild(createEl("span", "city-sub", city.corridor));

      const tdWeather = createEl("td", "", city.weather_label);
      const tdPrecip = createEl("td", "num mono", city.precipitation.toFixed(2));
      const tdWind = createEl("td", "num mono", city.wind_speed_10m.toFixed(1));
      const tdTempRh = createEl(
        "td",
        "num mono",
        `${city.temperature_2m.toFixed(1)}°C / ${city.relative_humidity_2m.toFixed(0)}%`
      );

      const tdRisk = document.createElement("td");
      tdRisk.appendChild(buildRiskMeter(city));

      const tdProb = createEl("td", "num mono", `${city.delay_probability_pct.toFixed(1)}%`);

      const tdPred = document.createElement("td");
      const predChip = createEl(
        "span",
        `status-chip ${city.prediction_label === "Berisiko Terlambat" ? "status-high" : "status-low"}`,
        city.prediction_label
      );
      tdPred.appendChild(predChip);

      const tdFactor = createEl("td", "", city.primary_factor);
      const tdTime = createEl("td", "mono", formatLocalObserved(city.observed_at));

      tr.append(tdCity, tdWeather, tdPrecip, tdWind, tdTempRh, tdRisk, tdProb, tdPred, tdFactor, tdTime);
      el.routeTableBody.appendChild(tr);

      const card = createEl("article", "mobile-route-item");
      if (city.city === state.selectedCity) card.classList.add("is-selected");

      const head = createEl("div", "mobile-item-head");
      const titleBox = document.createElement("div");
      const mCityBtn = createEl("button", "city-select-link", city.city);
      mCityBtn.type = "button";
      mCityBtn.addEventListener("click", () => selectCity(city.city));
      titleBox.appendChild(mCityBtn);
      titleBox.appendChild(createEl("span", "city-sub", city.corridor));

      head.appendChild(titleBox);
      head.appendChild(
        createEl("span", `status-chip status-${riskClass(city.risk_level)}`, `Risiko ${city.risk_level}`)
      );

      const dl = createEl("dl", "mobile-item-grid");
      const pairs = [
        ["Skor risiko", `${city.weather_risk_score.toFixed(1)} / 100`],
        ["Prob. terlambat", `${city.delay_probability_pct.toFixed(1)}%`],
        ["Prediksi", city.prediction_label],
        ["Curah hujan", `${city.precipitation.toFixed(2)} mm/j`],
        ["Angin", `${city.wind_speed_10m.toFixed(1)} km/j`],
        ["Suhu / RH", `${city.temperature_2m.toFixed(1)}°C / ${city.relative_humidity_2m.toFixed(0)}%`],
      ];
      pairs.forEach(([k, v]) => {
        const box = document.createElement("div");
        box.appendChild(createEl("dt", "", k));
        box.appendChild(createEl("dd", "mono", v));
        dl.appendChild(box);
      });

      const factor = createEl("p", "mobile-item-factor");
      factor.appendChild(createEl("strong", "", "Faktor: "));
      factor.appendChild(document.createTextNode(`${city.primary_factor} (${formatLocalObserved(city.observed_at)} WIB)`));

      card.append(head, dl, factor);
      el.mobileRouteList.appendChild(card);
    });
  }

  function populateTrendCitySelect(payload) {
    clearChildren(el.trendCitySelect);
    const cities = [...(payload.cities || [])].sort((a, b) => a.route_order - b.route_order);
    cities.forEach((city) => {
      const opt = createEl("option", "", city.city);
      opt.value = city.city;
      el.trendCitySelect.appendChild(opt);
    });
    if (state.selectedCity) {
      el.trendCitySelect.value = state.selectedCity;
    }
  }

  function createSvgEl(tag, attrs) {
    const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
    Object.entries(attrs).forEach(([k, v]) => node.setAttribute(k, String(v)));
    return node;
  }

  function renderTrendChart() {
    clearChildren(el.chartSvgWrap);
    const historyMap = state.payload.history || {};
    const series = historyMap[state.selectedCity] || [];
    const cfg = METRIC_CONFIG[state.activeMetric] || METRIC_CONFIG.weather_risk_score;

    if (!series.length) {
      el.chartReadout.textContent = `Belum ada riwayat per jam untuk ${state.selectedCity}.`;
      return;
    }

    const values = series.map((pt) => Number(pt[state.activeMetric] ?? 0));
    let yMin = cfg.minZero ? 0 : Math.floor(Math.min(...values) - 1);
    let yMax = cfg.fixedMax !== null ? cfg.fixedMax : Math.ceil(Math.max(...values, 1));
    if (yMax <= yMin) {
      yMax = yMin + 1;
    }

    const width = 760;
    const height = 250;
    const pad = { top: 20, right: 20, bottom: 38, left: 48 };
    const plotW = width - pad.left - pad.right;
    const plotH = height - pad.top - pad.bottom;

    const xOf = (idx) =>
      series.length === 1
        ? pad.left + plotW / 2
        : pad.left + (idx / (series.length - 1)) * plotW;
    const yOf = (val) => pad.top + plotH - ((val - yMin) / (yMax - yMin)) * plotH;

    const svg = createSvgEl("svg", {
      viewBox: `0 0 ${width} ${height}`,
      class: "trend-svg",
      role: "img",
      "aria-label": `Grafik ${cfg.label} per jam untuk ${state.selectedCity}`,
    });

    const ticks = 4;
    for (let i = 0; i <= ticks; i += 1) {
      const val = yMin + ((yMax - yMin) * i) / ticks;
      const y = yOf(val);
      svg.appendChild(
        createSvgEl("line", {
          x1: pad.left,
          y1: y,
          x2: width - pad.right,
          y2: y,
          stroke: "var(--chart-grid)",
          "stroke-width": 1,
        })
      );
      const label = createSvgEl("text", {
        x: pad.left - 8,
        y: y + 4,
        "text-anchor": "end",
        fill: "var(--text-muted)",
        "font-size": 11,
        "font-family": "var(--font-mono)",
      });
      label.textContent = Number.isInteger(val) ? String(val) : val.toFixed(1);
      svg.appendChild(label);
    }

    const points = series.map((pt, idx) => ({
      x: xOf(idx),
      y: yOf(Number(pt[state.activeMetric] ?? 0)),
      pt,
    }));

    const linePath = points
      .map((p, i) => `${i === 0 ? "M" : "L"} ${p.x.toFixed(1)} ${p.y.toFixed(1)}`)
      .join(" ");

    const areaPath =
      `${linePath} L ${points[points.length - 1].x.toFixed(1)} ${(pad.top + plotH).toFixed(1)} ` +
      `L ${points[0].x.toFixed(1)} ${(pad.top + plotH).toFixed(1)} Z`;

    svg.appendChild(
      createSvgEl("path", {
        d: areaPath,
        fill: "var(--chart-area)",
      })
    );
    svg.appendChild(
      createSvgEl("path", {
        d: linePath,
        fill: "none",
        stroke: "var(--chart-line)",
        "stroke-width": 2.2,
      })
    );

    const labelStep = Math.max(1, Math.floor(series.length / 6));
    points.forEach((p, idx) => {
      if (idx % labelStep === 0 || idx === points.length - 1) {
        const xLabel = createSvgEl("text", {
          x: p.x,
          y: height - 12,
          "text-anchor": idx === 0 ? "start" : idx === points.length - 1 ? "end" : "middle",
          fill: "var(--text-muted)",
          "font-size": 11,
          "font-family": "var(--font-mono)",
        });
        xLabel.textContent = p.pt.observed_at.slice(11, 16);
        svg.appendChild(xLabel);
      }
    });

    const latestPt = series[series.length - 1];
    const showPointReadout = (pt) => {
      const value = Number(pt[state.activeMetric] ?? 0);
      el.chartReadout.textContent =
        `${state.selectedCity} | ${formatLocalObserved(pt.observed_at)} WIB | ` +
        `${cfg.label}: ${value.toFixed(state.activeMetric === "precipitation" ? 2 : 1)} ${cfg.unit} | ${pt.weather_label}`;
    };
    showPointReadout(latestPt);

    points.forEach((p) => {
      const dot = createSvgEl("circle", {
        cx: p.x,
        cy: p.y,
        r: 3.5,
        fill: "var(--surface)",
        stroke: "var(--chart-line)",
        "stroke-width": 2,
      });
      const hit = createSvgEl("circle", {
        cx: p.x,
        cy: p.y,
        r: 12,
        fill: "transparent",
        class: "chart-point-hit",
        tabindex: "0",
        role: "button",
        "aria-label": `${formatLocalObserved(p.pt.observed_at)} WIB, ${cfg.label} ${p.pt[state.activeMetric]} ${cfg.unit}`,
      });

      const activate = () => showPointReadout(p.pt);
      hit.addEventListener("mouseenter", activate);
      hit.addEventListener("focus", activate);
      hit.addEventListener("click", activate);

      svg.appendChild(dot);
      svg.appendChild(hit);
    });

    el.chartSvgWrap.appendChild(svg);
  }

  function renderModelAndRuns(payload) {
    const model = payload.model || {};
    const metrics = model.metrics || {};

    el.modelMetaLine.textContent = model.model_version
      ? `${model.algorithm || "Model"} (${model.model_version}) | Sampel uji: ${model.n_test ?? "-"} baris | Sumber: ${model.dataset_source || "-"}`
      : "Metadata model belum tersedia.";

    clearChildren(el.modelMetricsList);
    const metricEntries = [
      ["Precision", metrics.precision],
      ["Recall", metrics.recall],
      ["F1-score", metrics.f1],
      ["ROC-AUC", metrics.roc_auc],
    ];
    metricEntries.forEach(([label, val]) => {
      const cell = createEl("div", "metric-cell");
      cell.appendChild(createEl("dt", "", label));
      cell.appendChild(
        createEl("dd", "mono", typeof val === "number" ? val.toFixed(4) : "-")
      );
      el.modelMetricsList.appendChild(cell);
    });

    clearChildren(el.importanceList);
    const importances = Object.entries(model.feature_importances || {});
    if (!importances.length) {
      el.importanceList.appendChild(createEl("li", "muted-line", "Bobot fitur belum tersedia."));
    } else {
      importances.forEach(([feature, weight]) => {
        const li = createEl("li", "importance-item");
        const row = createEl("div", "importance-row");
        row.appendChild(createEl("span", "", FEATURE_LABELS[feature] || feature));
        row.appendChild(createEl("span", "mono", `${(Number(weight) * 100).toFixed(1)}%`));
        const track = createEl("div", "bar-track");
        const fill = createEl("div", "bar-fill bar-fill-accent");
        fill.style.width = `${Math.min(Math.max(Number(weight) * 100, 0), 100)}%`;
        track.appendChild(fill);
        li.append(row, track);
        el.importanceList.appendChild(li);
      });
    }

    const runs = payload.pipeline_runs || [];
    clearChildren(el.runsTableBody);
    el.runsEmpty.hidden = runs.length > 0;
    el.runsWrap.hidden = runs.length === 0;

    runs.forEach((run) => {
      const tr = document.createElement("tr");
      const statusCls =
        run.status === "success"
          ? "status-low"
          : run.status === "partial"
            ? "status-medium"
            : "status-high";

      tr.appendChild(createEl("td", "mono", formatUtcShort(run.finished_at)));
      const tdStatus = document.createElement("td");
      tdStatus.appendChild(createEl("span", `status-chip ${statusCls}`, run.status));
      tr.appendChild(tdStatus);
      tr.appendChild(createEl("td", "num mono", `${run.cities_succeeded} / ${run.cities_failed}`));
      tr.appendChild(createEl("td", "num mono", String(run.rows_inserted)));
      tr.appendChild(createEl("td", "num mono", String(run.rows_skipped)));
      el.runsTableBody.appendChild(tr);
    });
  }

  function renderAll(payload) {
    state.payload = payload;
    el.exportBtn.disabled = false;

    const cities = payload.cities || [];
    if (!cities.length) {
      showView("empty");
      return;
    }

    if (!state.selectedCity || !cities.some((c) => c.city === state.selectedCity)) {
      state.selectedCity = payload.summary && payload.summary.max_risk_city
        ? payload.summary.max_risk_city
        : cities[0].city;
    }

    renderOverview(payload);
    populateTrendCitySelect(payload);
    el.corridorSelectedLabel.textContent = `Kota aktif: ${state.selectedCity}`;
    renderCorridor();
    renderFilteredCities();
    renderTrendChart();
    renderModelAndRuns(payload);
    showView("content");
  }

  async function loadData() {
    showView("loading");
    el.reloadBtn.disabled = true;
    el.exportBtn.disabled = true;
    try {
      const response = await fetch(`${DATA_URL}?t=${Date.now()}`, { cache: "no-store" });
      if (!response.ok) {
        throw new Error(`Server mengembalikan HTTP ${response.status} saat membaca ${DATA_URL}.`);
      }
      const data = await response.json();
      if (!data || !Array.isArray(data.cities)) {
        throw new Error("Format data.json tidak sesuai skema (field cities tidak ditemukan).");
      }
      renderAll(data);
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      showView("error", `Gagal membaca ${DATA_URL}: ${msg}`);
    } finally {
      el.reloadBtn.disabled = false;
    }
  }

  function exportJson() {
    if (!state.payload) return;
    const blob = new Blob([JSON.stringify(state.payload, null, 2)], {
      type: "application/json;charset=utf-8",
    });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "logistics-weather-data.json";
    document.body.appendChild(link);
    link.click();
    link.remove();
    URL.revokeObjectURL(url);
  }

  function resetFilters() {
    state.riskFilter = "all";
    state.searchQuery = "";
    state.sortBy = "delay_desc";
    el.searchInput.value = "";
    el.sortSelect.value = "delay_desc";
    el.filterBtns.forEach((btn) => {
      const active = btn.dataset.risk === "all";
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-pressed", String(active));
    });
    renderFilteredCities();
  }

  function bindEvents() {
    el.reloadBtn.addEventListener("click", loadData);
    el.retryBtn.addEventListener("click", loadData);
    el.exportBtn.addEventListener("click", exportJson);
    el.resetFilterBtn.addEventListener("click", resetFilters);

    el.themeToggle.addEventListener("click", () => {
      const current = document.documentElement.getAttribute("data-theme");
      applyTheme(current === "dark" ? "light" : "dark");
    });

    el.filterBtns.forEach((btn) => {
      btn.addEventListener("click", () => {
        state.riskFilter = btn.dataset.risk || "all";
        el.filterBtns.forEach((other) => {
          const active = other === btn;
          other.classList.toggle("active", active);
          other.setAttribute("aria-pressed", String(active));
        });
        renderFilteredCities();
      });
    });

    el.searchInput.addEventListener("input", () => {
      state.searchQuery = el.searchInput.value;
      renderFilteredCities();
    });

    el.sortSelect.addEventListener("change", () => {
      state.sortBy = el.sortSelect.value;
      renderFilteredCities();
    });

    el.trendCitySelect.addEventListener("change", () => {
      selectCity(el.trendCitySelect.value);
    });

    el.tabBtns.forEach((tab) => {
      tab.addEventListener("click", () => {
        state.activeMetric = tab.dataset.metric || "weather_risk_score";
        el.tabBtns.forEach((other) => {
          const active = other === tab;
          other.classList.toggle("active", active);
          other.setAttribute("aria-selected", String(active));
        });
        renderTrendChart();
      });
    });
  }

  initTheme();
  bindEvents();
  loadData();
})();
