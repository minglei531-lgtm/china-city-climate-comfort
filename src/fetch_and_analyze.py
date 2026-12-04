"""获取ERA5/ERA5-Land连续逐小时资料并计算城市气候体感指标。"""

from __future__ import annotations

import argparse
import csv
from email.utils import parsedate_to_datetime
import json
import math
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import requests

ROOT = Path(__file__).resolve().parents[1]
CITY_FILE = ROOT / "data" / "cities.csv"
METRICS_FILE = ROOT / "data" / "city_metrics_2016_2025.csv"
POINT_FILE = ROOT / "data" / "grid_sample_metrics.csv"
PARTIAL_METRICS_FILE = ROOT / "data" / "city_metrics_partial.csv"
PARTIAL_POINT_FILE = ROOT / "data" / "grid_sample_metrics_partial.csv"
MANIFEST_FILE = ROOT / "data" / "download_manifest.json"
ERROR_FILE = ROOT / "data" / "download_errors.csv"
STATUS_FILE = ROOT / "data" / "city_download_status.csv"
API = "https://archive-api.open-meteo.com/v1/archive"
START_DATE = "2015-12-01"
END_DATE = "2025-12-31"
YEARS = range(2016, 2026)
HOURLY_FIELDS = [
    "temperature_2m", "relative_humidity_2m", "dew_point_2m",
    "wind_speed_10m", "wind_direction_10m", "precipitation", "shortwave_radiation", "sunshine_duration",
]
NONNEGATIVE_METRICS = {
    "summer_hi32_hours", "summer_muggy_nights", "summer_longest_heat_spell_days",
    "winter_windchill_le0_hours", "winter_wet_cold_days", "winter_longest_cold_spell_days",
}


def heat_index_c(temp_c: np.ndarray, rh: np.ndarray) -> np.ndarray:
    """按美国国家气象局口径计算阴凉、轻风条件下的热指数。"""
    tf = temp_c * 9.0 / 5.0 + 32.0
    hi_simple = 0.5 * (tf + 61.0 + (tf - 68.0) * 1.2 + rh * 0.094)
    hi_simple = (hi_simple + tf) / 2.0
    t2 = tf * tf
    r2 = rh * rh
    hi = (
        -42.379 + 2.04901523 * tf + 10.14333127 * rh - 0.22475541 * tf * rh
        - 0.00683783 * t2 - 0.05481717 * r2 + 0.00122874 * t2 * rh
        + 0.00085282 * tf * r2 - 0.00000199 * t2 * r2
    )
    low_humidity = (rh < 13) & (tf >= 80) & (tf <= 112)
    hi -= np.where(low_humidity, ((13 - rh) / 4) * np.sqrt(np.maximum(0, (17 - np.abs(tf - 95)) / 17)), 0)
    high_humidity = (rh > 85) & (tf >= 80) & (tf <= 87)
    hi += np.where(high_humidity, ((rh - 85) / 10) * ((87 - tf) / 5), 0)
    out_f = np.where(hi_simple >= 80, hi, hi_simple)
    return (out_f - 32.0) * 5.0 / 9.0


def wind_chill_c(temp_c: np.ndarray, wind_ms: np.ndarray) -> np.ndarray:
    """先将10米风速按1/7幂律折算到约1.5米，再按NWS口径计算风寒。"""
    tf = temp_c * 9.0 / 5.0 + 32.0
    wind_5ft_ms = wind_ms * ((1.524 / 10.0) ** (1.0 / 7.0))
    mph = wind_5ft_ms * 2.2369362921
    formula = 35.74 + 0.6215 * tf - 35.75 * np.power(np.maximum(mph, 0), 0.16) + 0.4275 * tf * np.power(np.maximum(mph, 0), 0.16)
    valid = (tf <= 50) & (mph > 3)
    wc_f = np.where(valid, formula, tf)
    return (wc_f - 32.0) * 5.0 / 9.0


def longest_run(values: list[bool]) -> int:
    best = run = 0
    for value in values:
        if value:
            run += 1
            best = max(best, run)
        else:
            run = 0
    return best


def mean(values: list[float]) -> float:
    good = []
    for value in values:
        if value is None:
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if np.isfinite(number):
            good.append(number)
    return float(np.mean(good)) if good else float("nan")


def circular_mean_deg(values: list[float]) -> float:
    good = [math.radians(float(x)) for x in values if np.isfinite(x)]
    if not good:
        return float("nan")
    return float(math.degrees(math.atan2(sum(math.sin(x) for x in good), sum(math.cos(x) for x in good))) % 360)


def vector_mean_wind_direction(direction_deg: np.ndarray, speed_ms: np.ndarray) -> float:
    """计算按风速加权的气象来向圆均值。"""
    valid = np.isfinite(direction_deg) & np.isfinite(speed_ms) & (speed_ms >= 0)
    if not np.any(valid):
        return float("nan")
    rad = np.deg2rad(direction_deg[valid])
    s = float(np.sum(speed_ms[valid] * np.sin(rad)))
    c = float(np.sum(speed_ms[valid] * np.cos(rad)))
    if math.hypot(s, c) < 1e-9:
        return float("nan")
    return float(math.degrees(math.atan2(s, c)) % 360)


def period_mask(years: np.ndarray, months: np.ndarray, year: int, season: str) -> np.ndarray:
    if season == "annual":
        return years == year
    if season == "summer":
        return (years == year) & np.isin(months, [6, 7, 8])
    return ((years == year) & np.isin(months, [1, 2])) | ((years == year - 1) & (months == 12))


def daily_groups(times: list[datetime]) -> dict[str, np.ndarray]:
    grouped: dict[str, list[int]] = {}
    for i, stamp in enumerate(times):
        grouped.setdefault(stamp.date().isoformat(), []).append(i)
    return {key: np.asarray(value, dtype=int) for key, value in grouped.items()}


def night_groups(times: list[datetime]) -> dict[str, np.ndarray]:
    """按20时至次日07时的完整夜段分组，夜段归属其开始日期。"""
    grouped: dict[str, list[int]] = {}
    for i, stamp in enumerate(times):
        if stamp.hour >= 20:
            night_date = stamp.date()
        elif stamp.hour <= 7:
            night_date = stamp.date() - timedelta(days=1)
        else:
            continue
        grouped.setdefault(night_date.isoformat(), []).append(i)
    return {key: np.asarray(value, dtype=int) for key, value in grouped.items()}


def get_period_days(
    mask: np.ndarray,
    days: dict[str, np.ndarray],
    months: np.ndarray,
    years: np.ndarray,
    year: int,
    season: str,
) -> list[tuple[str, np.ndarray]]:
    selected = []
    for date_key, inds in days.items():
        stamp = datetime.fromisoformat(date_key)
        if season == "annual":
            keep = stamp.year == year
        elif season == "summer":
            keep = stamp.year == year and stamp.month in (6, 7, 8)
        else:
            keep = (stamp.year == year and stamp.month in (1, 2)) or (stamp.year == year - 1 and stamp.month == 12)
        if keep:
            valid_inds = inds[mask[inds]]
            if len(valid_inds):
                selected.append((date_key, valid_inds))
    selected.sort(key=lambda x: x[0])
    return selected


def process_point(city: dict[str, str], point_no: int, lat: float, lon: float, hourly: dict[str, Any], location: dict[str, Any]) -> dict[str, Any]:
    stamps = [datetime.fromisoformat(x) for x in hourly["time"]]
    n = len(stamps)
    years = np.fromiter((x.year for x in stamps), dtype=int, count=n)
    months = np.fromiter((x.month for x in stamps), dtype=int, count=n)
    hours = np.fromiter((x.hour for x in stamps), dtype=int, count=n)
    temp = np.asarray(hourly["temperature_2m"], dtype=float)
    rh = np.asarray(hourly["relative_humidity_2m"], dtype=float)
    dew = np.asarray(hourly["dew_point_2m"], dtype=float)
    wind = np.asarray(hourly["wind_speed_10m"], dtype=float)
    wdir = np.asarray(hourly["wind_direction_10m"], dtype=float)
    precip = np.asarray(hourly["precipitation"], dtype=float)
    solar = np.asarray(hourly["shortwave_radiation"], dtype=float)
    sunshine_sec = np.asarray(hourly["sunshine_duration"], dtype=float)
    hi = heat_index_c(temp, rh)
    wc = wind_chill_c(temp, wind)
    valid = np.isfinite(temp) & np.isfinite(rh) & np.isfinite(dew) & np.isfinite(wind) & np.isfinite(precip) & np.isfinite(solar) & np.isfinite(sunshine_sec)
    days = daily_groups(stamps)
    nights = night_groups(stamps)
    result: dict[str, Any] = {
        "city_cn": city["city_cn"], "province": city["province"], "region": city["region"],
        "point_number": point_no, "sample_latitude": lat, "sample_longitude": lon,
        "api_selected_latitude": location.get("latitude", ""),
        "api_selected_longitude": location.get("longitude", ""),
        "api_selected_elevation_m": location.get("elevation", ""),
        "api_selected_timezone": location.get("timezone", ""),
    }
    annual_names = [
        "hi32_hours", "hi35_hours", "hi32_days", "hi35_days", "wind_mean_ms",
        "wind_gt5_hours", "wind_gt8_hours", "precip_mm", "solar_kwh_m2_day", "sunshine_hours_day",
        "low_sunshine_days_lt1h", "longest_low_sunshine_spell_days",
        "rh_mean_pct", "dewpoint_mean_c", "mean_wind_direction_deg",
    ]
    summer_names = [
        "hi32_hours", "hi35_hours", "hi32_days", "hi35_days", "humid_hot_hours",
        "muggy_nights", "tmin22_nights", "tmin25_nights", "longest_heat_spell_days",
        "wind_mean_ms", "wind_gt5_hours", "wind_gt8_hours", "wind_gt8_days", "precip_mm",
        "solar_kwh_m2_day", "sunshine_hours_day", "low_sunshine_days_lt1h", "longest_low_sunshine_spell_days",
        "low_solar_days_lt2kwh", "longest_low_solar_spell_days",
        "rh_mean_pct", "dewpoint_mean_c", "mean_wind_direction_deg",
    ]
    winter_names = [
        "t_lt0_hours", "t_lt5_hours", "t_lt10_hours", "t_lt0_days", "t_lt5_days", "t_lt10_days",
        "windchill_le0_hours", "windchill_le_minus10_hours", "windchill_below0_degree_hours",
        "mean_daily_min_windchill_c", "min_windchill_c", "wet_cold_days", "damp_windy_cold_hours",
        "longest_cold_spell_days", "wind_mean_ms", "wind_gt5_hours", "wind_gt8_hours", "wind_gt5_days", "wind_gt8_days",
        "precip_mm", "solar_kwh_m2_day", "low_solar_days_lt2kwh", "longest_low_solar_spell_days",
        "sunshine_hours_day", "low_sunshine_days_lt1h", "longest_low_sunshine_spell_days",
        "rh_mean_pct", "dewpoint_mean_c", "mean_wind_direction_deg",
    ]
    for name in annual_names:
        result[f"annual_{name}"] = float("nan")
        result[f"annual_{name}_years"] = [None] * len(YEARS)
    for name in summer_names:
        result[f"summer_{name}"] = float("nan")
        result[f"summer_{name}_years"] = [None] * len(YEARS)
    for name in winter_names:
        result[f"winter_{name}"] = float("nan")
        result[f"winter_{name}_years"] = [None] * len(YEARS)
    coverage: list[float] = []

    for year in YEARS:
        year_index = year - min(YEARS)
        annual = period_mask(years, months, year, "annual")
        summer = period_mask(years, months, year, "summer")
        winter = period_mask(years, months, year, "winter")
        for key, mask, names in (("annual", annual, annual_names), ("summer", summer, summer_names), ("winter", winter, winter_names)):
            denom = int(mask.sum())
            covered = float((valid & mask).sum() / denom) if denom else 0.0
            result[f"coverage_{key}_{year}"] = covered
            coverage.append(covered)
            if covered < 0.99:
                continue
            ix = np.where(mask & valid)[0]
            day_rows = get_period_days(mask, days, months, years, year, key)
            if not len(ix):
                continue
            if key == "annual":
                vals = {
                    "hi32_hours": float(np.sum(hi[ix] >= 32)),
                    "hi35_hours": float(np.sum(hi[ix] >= 35)),
                    "hi32_days": float(sum(np.nanmax(hi[d]) >= 32 for _, d in day_rows)),
                    "hi35_days": float(sum(np.nanmax(hi[d]) >= 35 for _, d in day_rows)),
                    "wind_mean_ms": float(np.nanmean(wind[ix])),
                    "wind_gt5_hours": float(np.sum(wind[ix] > 5)),
                    "wind_gt8_hours": float(np.sum(wind[ix] > 8)),
                    "precip_mm": float(np.nansum(precip[ix])),
                    "solar_kwh_m2_day": float(np.nansum(solar[ix]) / 1000.0 / max(1, len(day_rows))),
                    "sunshine_hours_day": float(np.nansum(sunshine_sec[ix]) / 3600.0 / max(1, len(day_rows))),
                    "low_sunshine_days_lt1h": float(sum(np.nansum(sunshine_sec[d]) / 3600.0 < 1.0 for _, d in day_rows)),
                    "longest_low_sunshine_spell_days": float(longest_run([np.nansum(sunshine_sec[d]) / 3600.0 < 1.0 for _, d in day_rows])),
                    "rh_mean_pct": float(np.nanmean(rh[ix])),
                    "dewpoint_mean_c": float(np.nanmean(dew[ix])),
                    "mean_wind_direction_deg": vector_mean_wind_direction(wdir[ix], wind[ix]),
                }
                for name, val in vals.items():
                    result[f"annual_{name}_years"][year_index] = val
            elif key == "summer":
                muggy = (hi >= 26.7) & (dew >= 20)
                wet_hot = (hi >= 32) & (dew >= 20)
                hot_days = [bool(np.nanmax(hi[d]) >= 32) for _, d in day_rows]
                muggy_nights = sum(
                    int(np.sum(muggy[indices]) >= 4)
                    for night_date, indices in nights.items()
                    if (night_start := datetime.fromisoformat(night_date)).year == year
                    and night_start.month in (6, 7, 8)
                )
                tmins = [float(np.nanmin(temp[d])) for _, d in day_rows]
                solar_daily = [float(np.nansum(solar[d]) / 1000.0) for _, d in day_rows]
                sunshine_daily = [float(np.nansum(sunshine_sec[d]) / 3600.0) for _, d in day_rows]
                low_solar = [x < 2.0 for x in solar_daily]
                low_sunshine = [x < 1.0 for x in sunshine_daily]
                vals = {
                    "hi32_hours": float(np.sum(hi[ix] >= 32)),
                    "hi35_hours": float(np.sum(hi[ix] >= 35)),
                    "hi32_days": float(sum(x >= 32 for x in [np.nanmax(hi[d]) for _, d in day_rows])),
                    "hi35_days": float(sum(x >= 35 for x in [np.nanmax(hi[d]) for _, d in day_rows])),
                    "humid_hot_hours": float(np.sum(wet_hot[ix])),
                    "muggy_nights": float(muggy_nights),
                    "tmin22_nights": float(sum(x >= 22 for x in tmins)),
                    "tmin25_nights": float(sum(x >= 25 for x in tmins)),
                    "longest_heat_spell_days": float(longest_run(hot_days)),
                    "wind_gt5_hours": float(np.sum(wind[ix] > 5)),
                    "wind_gt8_hours": float(np.sum(wind[ix] > 8)),
                    "wind_gt8_days": float(sum(np.any(wind[d] > 8) for _, d in day_rows)),
                    "wind_mean_ms": float(np.nanmean(wind[ix])),
                    "precip_mm": float(np.nansum(precip[ix])),
                    "solar_kwh_m2_day": float(np.mean(solar_daily)),
                    "sunshine_hours_day": float(np.mean(sunshine_daily)),
                    "low_sunshine_days_lt1h": float(sum(low_sunshine)),
                    "longest_low_sunshine_spell_days": float(longest_run(low_sunshine)),
                    "low_solar_days_lt2kwh": float(sum(low_solar)),
                    "longest_low_solar_spell_days": float(longest_run(low_solar)),
                    "rh_mean_pct": float(np.nanmean(rh[ix])),
                    "dewpoint_mean_c": float(np.nanmean(dew[ix])),
                    "mean_wind_direction_deg": vector_mean_wind_direction(wdir[ix], wind[ix]),
                }
                for name, val in vals.items():
                    result[f"summer_{name}_years"][year_index] = val
            else:
                cold0 = [np.nanmin(temp[d]) < 0 for _, d in day_rows]
                cold5 = [np.nanmin(temp[d]) < -5 for _, d in day_rows]
                cold10 = [np.nanmin(temp[d]) < -10 for _, d in day_rows]
                wet_cold_days = 0
                for _, d in day_rows:
                    wet_cold_hours = (temp[d] <= 8) & (precip[d] >= 0.1)
                    wet_cold_days += int(np.sum(wet_cold_hours) >= 6)
                solar_daily = [float(np.nansum(solar[d]) / 1000.0) for _, d in day_rows]
                sunshine_daily = [float(np.nansum(sunshine_sec[d]) / 3600.0) for _, d in day_rows]
                low_solar = [x < 2.0 for x in solar_daily]
                low_sunshine = [x < 1.0 for x in sunshine_daily]
                daily_wind_mins = [float(np.nanmin(wc[d])) for _, d in day_rows]
                damp = (temp[ix] <= 5) & (rh[ix] >= 80) & (wind[ix] >= 3)
                vals = {
                    "t_lt0_hours": float(np.sum(temp[ix] < 0)),
                    "t_lt5_hours": float(np.sum(temp[ix] < -5)),
                    "t_lt10_hours": float(np.sum(temp[ix] < -10)),
                    "t_lt0_days": float(sum(cold0)),
                    "t_lt5_days": float(sum(cold5)),
                    "t_lt10_days": float(sum(cold10)),
                    "windchill_le0_hours": float(np.sum(wc[ix] <= 0)),
                    "windchill_le_minus10_hours": float(np.sum(wc[ix] <= -10)),
                    "windchill_below0_degree_hours": float(np.nansum(np.maximum(0, -wc[ix]))),
                    "mean_daily_min_windchill_c": float(np.mean(daily_wind_mins)),
                    "min_windchill_c": float(np.min(daily_wind_mins)),
                    "wet_cold_days": float(wet_cold_days),
                    "damp_windy_cold_hours": float(np.sum(damp)),
                    "longest_cold_spell_days": float(longest_run(cold0)),
                    "wind_gt5_hours": float(np.sum(wind[ix] > 5)),
                    "wind_gt8_hours": float(np.sum(wind[ix] > 8)),
                    "wind_gt5_days": float(sum(np.any(wind[d] > 5) for _, d in day_rows)),
                    "wind_gt8_days": float(sum(np.any(wind[d] > 8) for _, d in day_rows)),
                    "wind_mean_ms": float(np.nanmean(wind[ix])),
                    "precip_mm": float(np.nansum(precip[ix])),
                    "solar_kwh_m2_day": float(np.mean(solar_daily)),
                    "sunshine_hours_day": float(np.mean(sunshine_daily)),
                    "low_sunshine_days_lt1h": float(sum(low_sunshine)),
                    "longest_low_sunshine_spell_days": float(longest_run(low_sunshine)),
                    "low_solar_days_lt2kwh": float(sum(low_solar)),
                    "longest_low_solar_spell_days": float(longest_run(low_solar)),
                    "rh_mean_pct": float(np.nanmean(rh[ix])),
                    "dewpoint_mean_c": float(np.nanmean(dew[ix])),
                    "mean_wind_direction_deg": vector_mean_wind_direction(wdir[ix], wind[ix]),
                }
                for name, val in vals.items():
                    result[f"winter_{name}_years"][year_index] = val

    for period, names in (("annual", annual_names), ("summer", summer_names), ("winter", winter_names)):
        for name in names:
            key = f"{period}_{name}_years"
            values = result.pop(key, [])
            result[f"{period}_{name}_10yr_mean"] = mean(values)
            result[f"{period}_{name}_valid_years"] = sum(x is not None and np.isfinite(float(x)) for x in values)
            result[f"{period}_{name}_annual_values"] = json.dumps(
                [round(float(x), 4) if x is not None and np.isfinite(float(x)) else None for x in values],
                ensure_ascii=False,
            )
    result["coverage_min_period_year"] = min(coverage) if coverage else 0.0
    result["coverage_mean_period_year"] = float(np.mean(coverage)) if coverage else 0.0
    return result


def make_points(lat: float, lon: float) -> list[tuple[float, float]]:
    delta_lat = 0.08
    delta_lon = delta_lat / max(0.2, math.cos(math.radians(lat)))
    return [
        (lat, lon), (lat + delta_lat, lon), (lat - delta_lat, lon),
        (lat, lon + delta_lon), (lat, lon - delta_lon),
    ]


def retry_delay(response: requests.Response | None, attempt: int) -> float:
    """解析服务端退避时间；缺少Retry-After时对限流使用渐进等待。"""
    if response is not None and response.status_code == 429:
        value = response.headers.get("Retry-After", "").strip()
        if value:
            try:
                return max(1.0, float(value))
            except ValueError:
                try:
                    return max(1.0, (parsedate_to_datetime(value) - datetime.now(parsedate_to_datetime(value).tzinfo)).total_seconds())
                except (TypeError, ValueError, OverflowError):
                    pass
        return min(900.0, 120.0 * (2 ** attempt))
    return min(60.0, 5.0 * (2 ** attempt))


def request_city(city: dict[str, str], timeout: int, attempts: int) -> tuple[dict[str, str], list[dict[str, Any]], str]:
    base_lat = float(city["latitude"])
    base_lon = float(city["longitude"])
    points = make_points(base_lat, base_lon)
    params = {
        "latitude": ",".join(f"{lat:.6f}" for lat, _ in points),
        "longitude": ",".join(f"{lon:.6f}" for _, lon in points),
        "start_date": START_DATE,
        "end_date": END_DATE,
        "hourly": ",".join(HOURLY_FIELDS),
        "timezone": "Asia/Shanghai",
        "wind_speed_unit": "ms",
        "precipitation_unit": "mm",
        "models": "era5_seamless",
        "cell_selection": "land",
    }
    error = ""
    for attempt in range(attempts):
        response = None
        try:
            response = requests.get(API, params=params, timeout=timeout)
            response.raise_for_status()
            payload = response.json()
            locations = payload if isinstance(payload, list) else [payload]
            if len(locations) != len(points):
                raise ValueError(f"API返回点数{len(locations)}与请求点数{len(points)}不一致")
            out = []
            for i, loc in enumerate(locations):
                if "hourly" not in loc:
                    raise ValueError(f"API未返回逐小时字段：{loc}")
                out.append(process_point(city, i + 1, *points[i], loc["hourly"], loc))
            return city, out, ""
        except Exception as exc:
            status = response.status_code if response is not None else ""
            if status == 429:
                try:
                    reason = response.json().get("reason", "Too Many Requests")
                except (ValueError, AttributeError):
                    reason = "Too Many Requests"
                delay = retry_delay(response, attempt)
                error = f"HTTP 429: {reason}; Retry-After={delay:.0f}s"
                print(f"服务端已限流 [{city['city_cn']}]；建议至少等待{delay:.0f}秒后再续跑，不继续请求其他城市。", flush=True)
                break
            error = f"{type(exc).__name__} (HTTP {status}): {exc}" if status else f"{type(exc).__name__}: {exc}"
            if attempt + 1 < attempts:
                delay = retry_delay(response, attempt)
                print(f"请求暂缓 [{attempt + 1}/{attempts}] {city['city_cn']}；HTTP {status or '网络错误'}，{delay:.0f}秒后重试", flush=True)
                time.sleep(delay)
    return city, [], error


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        path.write_text("", encoding="utf-8-sig")
        return
    fields: list[str] = []
    for row in rows:
        for key in row:
            if key not in fields:
                fields.append(key)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            normalized = {k: ("" if isinstance(v, float) and not np.isfinite(v) else v) for k, v in row.items()}
            writer.writerow(normalized)


def aggregate_city(city: dict[str, str], points: list[dict[str, Any]]) -> dict[str, Any]:
    base = dict(city)
    numeric = [k for k in points[0] if k.endswith("_10yr_mean") or k.endswith("_valid_years") or k.startswith("coverage_") or k in ("coverage_min_period_year", "coverage_mean_period_year")]
    for key in numeric:
        values = [float(p[key]) for p in points if p.get(key) not in (None, "") and np.isfinite(float(p[key]))]
        if key.endswith("_valid_years"):
            base[key] = float(min(values)) if values else float("nan")
        else:
            base[key] = float(np.mean(values)) if values else float("nan")
    base["sample_grid_count"] = len(points)
    base["sample_grid_valid_count"] = sum(p.get("coverage_min_period_year", 0) >= 0.99 for p in points)
    # 指标年序列逐格先算后平均，避免把不同网格的时间序列拼成虚构的单点观测。
    for period in ("annual", "summer", "winter"):
        for pfx in ("annual_", "summer_", "winter_"):
            if pfx != f"{period}_":
                continue
            for key in points[0]:
                if key.startswith(pfx) and key.endswith("_annual_values"):
                    metric = key[:-len("_annual_values")]
                    seqs = [json.loads(p[key]) for p in points]
                    count = min((len(x) for x in seqs), default=0)
                    if count:
                        by_year = []
                        for i in range(count):
                            value = mean([sequence[i] for sequence in seqs])
                            by_year.append(round(value, 4) if np.isfinite(value) else None)
                        base[f"{metric}_grid_mean_annual_values"] = json.dumps(by_year, ensure_ascii=False)
    # 风向为角度数据，城市多点方向使用圆均值。
    for period in ("annual", "summer", "winter"):
        key = f"{period}_mean_wind_direction_deg_10yr_mean"
        if key in base:
            pairs = [
                (float(p[key]), float(p.get(f"{period}_wind_mean_ms_10yr_mean", 0) or 0))
                for p in points
                if p.get(key) not in (None, "") and np.isfinite(float(p[key]))
            ]
            if pairs:
                s = sum(speed * math.sin(math.radians(direction)) for direction, speed in pairs)
                c = sum(speed * math.cos(math.radians(direction)) for direction, speed in pairs)
                base[key] = float(math.degrees(math.atan2(s, c)) % 360) if math.hypot(s, c) >= 1e-9 else float("nan")
    base["city_coverage_min"] = min((float(p.get("coverage_min_period_year", 0)) for p in points), default=0.0)
    return base


def main() -> int:
    parser = argparse.ArgumentParser(description="下载并分析2016—2025年逐小时城市气象数据")
    parser.add_argument("--workers", type=int, default=1, help="并发城市数；默认串行请求以降低API限流风险")
    parser.add_argument("--timeout", type=int, default=240, help="单城API请求超时秒数")
    parser.add_argument("--attempts", type=int, default=4, help="单城请求尝试次数")
    parser.add_argument("--limit", type=int, default=0, help="仅调试前N座城市；0表示全部")
    parser.add_argument("--resume", action="store_true", help="从partial CSV续跑已完成城市")
    args = parser.parse_args()

    if not CITY_FILE.exists():
        print("找不到 data/cities.csv，请先运行 src/build_city_catalog.py", file=sys.stderr)
        return 2
    with CITY_FILE.open(encoding="utf-8-sig", newline="") as f:
        all_catalog_cities = list(csv.DictReader(f))
    all_points: list[dict[str, Any]] = []
    all_cities: list[dict[str, Any]] = []
    if args.resume:
        if PARTIAL_METRICS_FILE.exists():
            with PARTIAL_METRICS_FILE.open(encoding="utf-8-sig", newline="") as f:
                all_cities = list(csv.DictReader(f))
        if PARTIAL_POINT_FILE.exists():
            with PARTIAL_POINT_FILE.open(encoding="utf-8-sig", newline="") as f:
                all_points = list(csv.DictReader(f))
    done_names = {x.get("city_cn") for x in all_cities}
    cities = [x for x in all_catalog_cities if x["city_cn"] not in done_names]
    if args.limit:
        cities = cities[: args.limit]
    if not cities:
        if all_cities:
            print("没有待下载城市；保留partial结果并生成当前分析文件。")
        else:
            raise ValueError("坐标文件没有可用城市")
    errors: list[dict[str, str]] = []
    workers = max(1, min(args.workers, 1))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(request_city, city, args.timeout, args.attempts): city for city in cities}
        done = 0
        for future in as_completed(futures):
            city = futures[future]
            done += 1
            try:
                returned_city, points, error = future.result()
            except Exception as exc:
                returned_city, points, error = city, [], f"{type(exc).__name__}: {exc}"
            if error:
                errors.append({"city_cn": returned_city["city_cn"], "error": error})
                print(f"下载失败 [{done}/{len(cities)}] {returned_city['city_cn']}: {error}", flush=True)
                if "HTTP 429" in error:
                    for pending in futures:
                        if pending is not future:
                            pending.cancel()
                    break
            else:
                all_points.extend(points)
                city_result = aggregate_city(returned_city, points)
                all_cities.append(city_result)
                write_csv(PARTIAL_METRICS_FILE, all_cities)
                write_csv(PARTIAL_POINT_FILE, all_points)
                print(f"已完成 [{done}/{len(cities)}] {returned_city['city_cn']}（中心及4个邻点）", flush=True)

    all_cities.sort(key=lambda x: (x.get("region", ""), x.get("province", ""), x.get("city_cn", "")))
    all_points.sort(key=lambda x: (x.get("region", ""), x.get("province", ""), x.get("city_cn", ""), x.get("point_number", 0)))
    write_csv(METRICS_FILE, all_cities)
    write_csv(POINT_FILE, all_points)
    write_csv(ERROR_FILE, errors)
    metrics_by_city = {row.get("city_cn", ""): row for row in all_cities}
    errors_by_city = {row.get("city_cn", ""): row for row in errors}
    status_rows = []
    for city in all_catalog_cities:
        metric = metrics_by_city.get(city["city_cn"], {})
        failure = errors_by_city.get(city["city_cn"], {})
        error_text = failure.get("error", "")
        status_rows.append({
            "city_cn": city["city_cn"], "province": city["province"], "region": city["region"],
            "latitude": city["latitude"], "longitude": city["longitude"],
            "status": "completed" if metric else ("rate_limited" if "HTTP 429" in error_text else ("failed" if failure else "pending")),
            "grid_count": metric.get("sample_grid_count", 0),
            "coverage_min": metric.get("city_coverage_min", ""),
            "error": error_text,
        })
    write_csv(STATUS_FILE, status_rows)
    manifest = {
        "source": "Open-Meteo Historical Weather API",
        "endpoint": API,
        "model": "ERA5-Seamless",
        "requested_fields": HOURLY_FIELDS,
        "model_resolution_note": "温度/湿度使用ERA5-Land约0.1°；风、降水、短波辐射和模型日照时数使用ERA5约0.25°，按Open-Meteo数据说明拼接",
        "start_date": START_DATE,
        "end_date": END_DATE,
        "timezone": "Asia/Shanghai",
        "city_count_requested": len(all_catalog_cities),
        "city_count_downloaded": len(all_cities),
        "city_count_not_downloaded": max(0, len(all_catalog_cities) - len(all_cities)),
        "grid_points_per_city": 5,
        "grid_sample_rule": "中心点及北、南、东、西邻点；约8—9公里；每点先算指标再做城市平均",
        "city_count_failed": len(errors),
        "status": "complete" if len(all_cities) == len(all_catalog_cities) else "partial",
        "rate_limited": any("HTTP 429" in row.get("error", "") for row in errors),
        "missing_policy": "不插补；低于99%有效小时的年份不纳入该点该期指标，完整性写入逐点表",
        "metrics_file": str(METRICS_FILE.relative_to(ROOT)),
        "grid_metrics_file": str(POINT_FILE.relative_to(ROOT)),
        "errors_file": str(ERROR_FILE.relative_to(ROOT)),
        "city_status_file": str(STATUS_FILE.relative_to(ROOT)),
        "retrieved_at_local": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    MANIFEST_FILE.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"完成：城市{len(all_cities)}/{len(cities)}，失败{len(errors)}。清单：{MANIFEST_FILE}")
    return 0 if not errors else 1


if __name__ == "__main__":
    sys.exit(main())
