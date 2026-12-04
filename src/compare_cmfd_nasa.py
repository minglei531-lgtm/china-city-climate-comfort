"""在共同北京时间样本上比较CMFD 2.0与NASA POWER气象字段及体感指数。"""

from __future__ import annotations

import csv
import gzip
import itertools
import json
import math
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np

from fetch_and_analyze import heat_index_c, wind_chill_c, write_csv
from fetch_nasa_power import raw_path

ROOT = Path(__file__).resolve().parents[1]
CITY_FILE = ROOT / "data" / "cities.csv"
STATE_FILE = ROOT / "data" / "tpdc_cmfd" / "cmfd_validation_manifest.json"
SAMPLE_FILE = ROOT / "data" / "tpdc_cmfd" / "cmfd_3hourly_seasonal_sample_2016_2020_2024.csv.gz"
CITY_OUTPUT = ROOT / "data" / "tpdc_cmfd" / "cmfd_nasa_validation_by_city.csv"
SUMMARY_OUTPUT = ROOT / "data" / "tpdc_cmfd" / "cmfd_nasa_validation_summary.csv"

VARIABLES = {
    "temperature_2m_c": ("temperature_2m_c", "temperature_2m", "°C"),
    "relative_humidity_2m_pct": ("relative_humidity_2m_pct", "relative_humidity_2m", "%"),
    "wind_speed_10m_ms": ("wind_speed_10m_ms", "wind_speed_10m", "m/s"),
    "precipitation_mm_per_hour": ("precipitation_source_value", "precipitation", "mm/h"),
    "shortwave_radiation_wm2": ("shortwave_radiation_source_value", "shortwave_radiation", "W/m²"),
}


def read_cities() -> list[dict[str, str]]:
    with CITY_FILE.open(encoding="utf-8-sig", newline="") as source:
        cities = list(csv.DictReader(source))
    for index, city in enumerate(cities, start=1):
        city["_city_id"] = city.get("city_id") or f"{index:03d}"
    return cities


def to_float(value: Any) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return float("nan")
    return result if math.isfinite(result) else float("nan")


def read_nasa_samples(path: Path, city_id: str, sampled_months: set[str]) -> dict[tuple[str, str], dict[str, float]]:
    """流式读取NASA原始CSV，只解析与CMFD月份及3小时刻点重合的记录。"""
    with path.open(encoding="utf-8-sig", newline="") as source:
        header = next((line for line in source if line.strip().startswith("YEAR,MO,DY,HR,")), None)
        if header is None:
            raise ValueError(f"NASA POWER原始CSV缺少小时表头：{path.name}")
        samples: dict[tuple[str, str], dict[str, float]] = {}
        reader = csv.DictReader(itertools.chain([header], source))
        for row in reader:
            stamp_utc = datetime(int(row["YEAR"]), int(row["MO"]), int(row["DY"]), int(row["HR"]))
            month = stamp_utc.strftime("%Y-%m")
            if month not in sampled_months or stamp_utc.hour % 3 != 0:
                continue
            stamp_local = (stamp_utc + timedelta(hours=8)).isoformat(timespec="minutes")
            values = {
                "temperature_2m": to_float(row.get("T2M")),
                "relative_humidity_2m": to_float(row.get("RH2M")),
                "wind_speed_10m": to_float(row.get("WS10M")),
                "precipitation": to_float(row.get("PRECTOTCORR")),
                "shortwave_radiation": to_float(row.get("ALLSKY_SFC_SW_DWN")),
            }
            for key, value in values.items():
                if value <= -900:
                    values[key] = float("nan")
            samples[(city_id, stamp_local)] = values
    return samples


def new_counter() -> list[float]:
    return [0.0] * 8


def add_pair(counter: list[float], cmfd: float, nasa: float) -> None:
    if not (math.isfinite(cmfd) and math.isfinite(nasa)):
        return
    difference = cmfd - nasa
    counter[0] += 1
    counter[1] += cmfd
    counter[2] += nasa
    counter[3] += cmfd * cmfd
    counter[4] += nasa * nasa
    counter[5] += cmfd * nasa
    counter[6] += difference
    counter[7] += difference * difference


def metric_row(counter: list[float], city: dict[str, str], season: str, variable: str, unit: str) -> dict[str, Any]:
    n = int(counter[0])
    if not n:
        return {
            "city_cn": city.get("city_cn", ""), "province": city.get("province", ""),
            "region": city.get("region", ""), "season": season, "variable": variable,
            "unit": unit, "n_common_3h_samples": 0, "cmfd_mean": None, "nasa_mean": None,
            "bias_cmfd_minus_nasa": None, "rmse": None, "pearson_r": None,
        }
    cmfd_mean = counter[1] / n
    nasa_mean = counter[2] / n
    cov = counter[5] / n - cmfd_mean * nasa_mean
    var_cmfd = max(0.0, counter[3] / n - cmfd_mean**2)
    var_nasa = max(0.0, counter[4] / n - nasa_mean**2)
    denominator = math.sqrt(var_cmfd * var_nasa)
    correlation = cov / denominator if denominator else None
    return {
        "city_cn": city.get("city_cn", ""), "province": city.get("province", ""),
        "region": city.get("region", ""), "season": season, "variable": variable,
        "unit": unit, "n_common_3h_samples": n, "cmfd_mean": cmfd_mean,
        "nasa_mean": nasa_mean, "bias_cmfd_minus_nasa": counter[6] / n,
        "rmse": math.sqrt(counter[7] / n), "pearson_r": correlation,
    }


def main() -> int:
    if not (STATE_FILE.exists() and SAMPLE_FILE.exists()):
        raise FileNotFoundError("尚无CMFD抽样序列或下载清单，请先运行fetch_tpdc_cmfd_validation.py")
    manifest = json.loads(STATE_FILE.read_text(encoding="utf-8"))
    if manifest.get("status") != "complete":
        raise RuntimeError("CMFD抽样月份尚未全部完成，不能生成完整验证汇总")
    cities = read_cities()
    sampled_months = set(manifest.get("sampled_months", []))

    nasa_by_city_time: dict[tuple[str, str], dict[str, float]] = {}
    for index, city in enumerate(cities, start=1):
        raw = raw_path(index, city)
        if not raw.exists():
            raise FileNotFoundError(f"缺少NASA POWER逐小时原始文件：{raw.name}")
        nasa_by_city_time.update(read_nasa_samples(raw, city["_city_id"], sampled_months))
        if index % 25 == 0:
            print(f"已索引NASA POWER城市 {index}/{len(cities)}", flush=True)

    city_lookup = {city["_city_id"]: city for city in cities}
    city_counters: dict[tuple[str, str, str], list[float]] = defaultdict(new_counter)
    summary_counters: dict[tuple[str, str], list[float]] = defaultdict(new_counter)
    matched_rows = 0
    with gzip.open(SAMPLE_FILE, "rt", encoding="utf-8", newline="") as source:
        for row in csv.DictReader(source):
            nasa = nasa_by_city_time.get((row["city_id"], row["time_beijing"]))
            if not nasa:
                continue
            matched_rows += 1
            season = row["season"]
            city = city_lookup[row["city_id"]]
            for variable, (cmfd_column, nasa_column, unit) in VARIABLES.items():
                cmfd_value = to_float(row.get(cmfd_column))
                nasa_value = to_float(nasa.get(nasa_column))
                if variable == "precipitation_mm_per_hour":
                    cmfd_value *= 3600.0
                add_pair(city_counters[(row["city_id"], season, variable)], cmfd_value, nasa_value)
                add_pair(summary_counters[(season, variable)], cmfd_value, nasa_value)

            cmfd_temp = to_float(row.get("temperature_2m_c"))
            cmfd_rh = to_float(row.get("relative_humidity_2m_pct"))
            cmfd_wind = to_float(row.get("wind_speed_10m_ms"))
            nasa_temp = to_float(nasa.get("temperature_2m"))
            nasa_rh = to_float(nasa.get("relative_humidity_2m"))
            nasa_wind = to_float(nasa.get("wind_speed_10m"))
            if math.isfinite(cmfd_temp) and math.isfinite(cmfd_rh) and math.isfinite(nasa_temp) and math.isfinite(nasa_rh):
                cmfd_hi = float(heat_index_c(np.asarray([cmfd_temp]), np.asarray([cmfd_rh]))[0])
                nasa_hi = float(heat_index_c(np.asarray([nasa_temp]), np.asarray([nasa_rh]))[0])
                add_pair(city_counters[(row["city_id"], season, "heat_index_c")], cmfd_hi, nasa_hi)
                add_pair(summary_counters[(season, "heat_index_c")], cmfd_hi, nasa_hi)
            if math.isfinite(cmfd_temp) and math.isfinite(cmfd_wind) and math.isfinite(nasa_temp) and math.isfinite(nasa_wind):
                cmfd_wc = float(wind_chill_c(np.asarray([cmfd_temp]), np.asarray([cmfd_wind]))[0])
                nasa_wc = float(wind_chill_c(np.asarray([nasa_temp]), np.asarray([nasa_wind]))[0])
                add_pair(city_counters[(row["city_id"], season, "wind_chill_c")], cmfd_wc, nasa_wc)
                add_pair(summary_counters[(season, "wind_chill_c")], cmfd_wc, nasa_wc)

    output_rows = []
    for (city_id, season, variable), counter in sorted(city_counters.items()):
        unit = "°C" if variable in {"temperature_2m_c", "heat_index_c", "wind_chill_c"} else (
            "%" if variable == "relative_humidity_2m_pct" else (
                "m/s" if variable == "wind_speed_10m_ms" else (
                    "mm/h" if variable == "precipitation_mm_per_hour" else "W/m²"
                )
            )
        )
        row = metric_row(counter, city_lookup[city_id], season, variable, unit)
        row["validation_period"] = "2016、2020、2024冬夏季月份抽样"
        output_rows.append(row)
    write_csv(CITY_OUTPUT, output_rows)

    summary_rows = []
    for (season, variable), counter in sorted(summary_counters.items()):
        unit = "°C" if variable in {"temperature_2m_c", "heat_index_c", "wind_chill_c"} else (
            "%" if variable == "relative_humidity_2m_pct" else (
                "m/s" if variable == "wind_speed_10m_ms" else (
                    "mm/h" if variable == "precipitation_mm_per_hour" else "W/m²"
                )
            )
        )
        row = metric_row(counter, {"city_cn": "150城汇总"}, season, variable, unit)
        row["validation_period"] = "2016、2020、2024冬夏季月份抽样"
        summary_rows.append(row)
    write_csv(SUMMARY_OUTPUT, summary_rows)
    print(f"共同匹配的CMFD/NASA 3小时样本行：{matched_rows}", flush=True)
    print(f"城市指标：{CITY_OUTPUT}", flush=True)
    print(f"汇总指标：{SUMMARY_OUTPUT}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
