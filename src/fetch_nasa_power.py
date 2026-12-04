"""串行获取NASA POWER逐小时数据并计算150城气候体感指标。"""

from __future__ import annotations

import argparse
import csv
import io
import json
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import requests

from fetch_and_analyze import aggregate_city, process_point, write_csv

ROOT = Path(__file__).resolve().parents[1]
CITY_FILE = ROOT / "data" / "cities.csv"
RAW_DIR = ROOT / "data" / "nasa_power_hourly"
METRICS_FILE = ROOT / "data" / "nasa_power_city_metrics_2016_2025.csv"
POINT_FILE = ROOT / "data" / "nasa_power_point_metrics_2016_2025.csv"
PARTIAL_METRICS_FILE = ROOT / "data" / "nasa_power_city_metrics_partial.csv"
PARTIAL_POINT_FILE = ROOT / "data" / "nasa_power_point_metrics_partial.csv"
MANIFEST_FILE = ROOT / "data" / "nasa_power_download_manifest.json"
ERROR_FILE = ROOT / "data" / "nasa_power_download_errors.csv"
STATUS_FILE = ROOT / "data" / "city_download_status_nasa_power.csv"
API = "https://power.larc.nasa.gov/api/temporal/hourly/point"
START_UTC = "20151130"
END_UTC = "20251231"
FIELDS = ["T2M", "RH2M", "T2MDEW", "WS10M", "WD10M", "PRECTOTCORR", "ALLSKY_SFC_SW_DWN"]
FIELD_MAP = {
    "T2M": "temperature_2m",
    "RH2M": "relative_humidity_2m",
    "T2MDEW": "dew_point_2m",
    "WS10M": "wind_speed_10m",
    "WD10M": "wind_direction_10m",
    "PRECTOTCORR": "precipitation",
    "ALLSKY_SFC_SW_DWN": "shortwave_radiation",
}
SOURCE = "NASA POWER Hourly API"


def parse_power_csv(content: str) -> tuple[list[datetime], dict[str, list[float]]]:
    """读取POWER CSV头部说明和UTC小时序列，转为北京时间。"""
    lines = content.lstrip("\ufeff").splitlines()
    header_index = next((i for i, line in enumerate(lines) if line.strip().startswith("YEAR,MO,DY,HR,")), None)
    if header_index is None:
        raise ValueError("NASA POWER响应中找不到小时CSV表头")
    rows = csv.DictReader(io.StringIO("\n".join(lines[header_index:])))
    times: list[datetime] = []
    fields: dict[str, list[float]] = {value: [] for value in FIELD_MAP.values()}
    for row in rows:
        try:
            stamp_utc = datetime(int(row["YEAR"]), int(row["MO"]), int(row["DY"]), int(row["HR"]))
        except (TypeError, ValueError) as exc:
            raise ValueError(f"NASA POWER时间字段无效：{row}") from exc
        times.append(stamp_utc + timedelta(hours=8))
        for source_field, target_field in FIELD_MAP.items():
            raw = row.get(source_field, "")
            try:
                value = float(raw)
            except (TypeError, ValueError):
                value = float("nan")
            if not np.isfinite(value) or value <= -900:
                value = float("nan")
            fields[target_field].append(value)
    if not times:
        raise ValueError("NASA POWER响应没有小时数据")
    return times, fields


def make_hourly(times: list[datetime], fields: dict[str, list[float]]) -> dict[str, Any]:
    """把POWER辐射构造成明确标记的亮时代理，并格式化逐小时输入。"""
    solar = np.asarray(fields["shortwave_radiation"], dtype=float)
    bright_proxy = np.where(np.isfinite(solar), np.where(solar >= 120.0, 3600.0, 0.0), np.nan)
    result: dict[str, Any] = {"time": [x.isoformat(timespec="minutes") for x in times]}
    result.update(fields)
    result["sunshine_duration"] = bright_proxy.tolist()
    return result


def raw_path(index: int, city: dict[str, str]) -> Path:
    name = city.get("city_cn", "city").replace("/", "_").replace("\\", "_").replace(":", "_")
    return RAW_DIR / f"{index:03d}_{name}.csv"


def get_response(city: dict[str, str], timeout: int, attempts: int) -> tuple[str | None, str]:
    params = {
        "parameters": ",".join(FIELDS),
        "community": "RE",
        "longitude": f"{float(city['longitude']):.6f}",
        "latitude": f"{float(city['latitude']):.6f}",
        "start": START_UTC,
        "end": END_UTC,
        "format": "CSV",
        "time-standard": "UTC",
    }
    error = ""
    for attempt in range(attempts):
        response = None
        try:
            response = requests.get(API, params=params, timeout=timeout)
            if response.status_code == 429:
                retry_after = response.headers.get("Retry-After", "未提供")
                try:
                    reason = response.json().get("messages", response.json().get("message", "Too Many Requests"))
                except ValueError:
                    reason = response.text[:300]
                return None, f"HTTP 429：{reason}; Retry-After={retry_after}"
            response.raise_for_status()
            if "YEAR,MO,DY,HR," not in response.text:
                raise ValueError(f"响应不是预期的NASA POWER小时CSV：{response.text[:300]}")
            return response.text, ""
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            if attempt + 1 < attempts:
                delay = min(60.0, 5.0 * (2 ** attempt))
                print(f"请求失败 [{city['city_cn']}]，{delay:.0f}秒后重试：{error}", flush=True)
                time.sleep(delay)
    return None, error


def load_cities() -> list[dict[str, str]]:
    with CITY_FILE.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def load_rows(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def make_status_rows(cities: list[dict[str, str]], metrics: list[dict[str, Any]], errors: list[dict[str, str]]) -> list[dict[str, Any]]:
    metrics_by_city = {str(row.get("city_cn", "")): row for row in metrics}
    errors_by_city = {row.get("city_cn", ""): row for row in errors}
    result = []
    for city in cities:
        metric = metrics_by_city.get(city["city_cn"], {})
        failure = errors_by_city.get(city["city_cn"], {})
        message = failure.get("error", "")
        result.append({
            "city_cn": city["city_cn"], "province": city["province"], "region": city["region"],
            "latitude": city["latitude"], "longitude": city["longitude"],
            "status": "completed" if metric else ("rate_limited" if "HTTP 429" in message else ("failed" if failure else "pending")),
            "grid_count": metric.get("sample_grid_count", 0),
            "coverage_min": metric.get("city_coverage_min", ""),
            "error": message,
        })
    return result


def write_state(cities: list[dict[str, str]], metrics: list[dict[str, Any]], points: list[dict[str, Any]], errors: list[dict[str, str]]) -> None:
    write_csv(PARTIAL_METRICS_FILE, metrics)
    write_csv(PARTIAL_POINT_FILE, points)
    write_csv(ERROR_FILE, errors)
    write_csv(STATUS_FILE, make_status_rows(cities, metrics, errors))


def main() -> int:
    parser = argparse.ArgumentParser(description="获取NASA POWER 2016—2025小时序列并分析城市气候体感")
    parser.add_argument("--limit", type=int, default=0, help="仅处理前N座待下载城市；0表示全部")
    parser.add_argument("--resume", action="store_true", help="从NASA POWER partial指标和本地原始CSV续跑")
    parser.add_argument("--timeout", type=int, default=240, help="单城下载超时秒数")
    parser.add_argument("--attempts", type=int, default=3, help="普通网络错误重试次数；遇到429立即停止")
    parser.add_argument("--delay-seconds", type=float, default=1.5, help="城市请求之间的间隔，默认1.5秒")
    args = parser.parse_args()

    cities = load_cities()
    metrics = load_rows(PARTIAL_METRICS_FILE) if args.resume else []
    points = load_rows(PARTIAL_POINT_FILE) if args.resume else []
    completed = {str(row.get("city_cn", "")) for row in metrics}
    pending = [(i, city) for i, city in enumerate(cities, start=1) if city["city_cn"] not in completed]
    if args.limit:
        pending = pending[:args.limit]
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    errors: list[dict[str, str]] = []
    rate_limited = False

    for item_index, (catalog_index, city) in enumerate(pending, start=1):
        path = raw_path(catalog_index, city)
        if path.exists():
            content = path.read_text(encoding="utf-8-sig")
        else:
            if item_index > 1:
                time.sleep(max(0.0, args.delay_seconds))
            content, error = get_response(city, args.timeout, args.attempts)
            if error:
                errors.append({"city_cn": city["city_cn"], "error": error})
                rate_limited = "HTTP 429" in error
                print(f"停止下载 [{item_index}/{len(pending)}] {city['city_cn']}: {error}", flush=True)
                write_state(cities, metrics, points, errors)
                if rate_limited:
                    break
                continue
            assert content is not None
            tmp_path = path.with_suffix(path.suffix + ".tmp")
            tmp_path.write_text(content, encoding="utf-8-sig", newline="")
            tmp_path.replace(path)

        try:
            times, fields = parse_power_csv(content)
            hourly = make_hourly(times, fields)
            point = process_point(city, 1, float(city["latitude"]), float(city["longitude"]), hourly, {
                "latitude": city["latitude"], "longitude": city["longitude"],
                "elevation": "", "timezone": "UTC source shifted to Asia/Shanghai",
            })
            point["data_source"] = SOURCE
            point["radiation_source"] = "NASA POWER CERES SYN1deg ALLSKY_SFC_SW_DWN"
            point["sunshine_method"] = "每小时短波辐射≥120Wh/m²记为1个亮时代理小时；不等同直射日照实测"
            city_result = aggregate_city(city, [point])
            city_result["data_source"] = SOURCE
            city_result["radiation_source"] = "CERES SYN1deg; nominal 1-degree grid"
            city_result["sunshine_method"] = point["sunshine_method"]
            city_result["source_grid_rule"] = "city-center coordinate; NASA POWER native meteorology grid; no built-up polygon average"
            metrics = [row for row in metrics if row.get("city_cn") != city["city_cn"]]
            metrics.append(city_result)
            points = [row for row in points if row.get("city_cn") != city["city_cn"]]
            points.append(point)
            write_state(cities, metrics, points, errors)
            print(f"已完成NASA POWER [{item_index}/{len(pending)}] {city['city_cn']}；小时数={len(times)}；覆盖率={city_result.get('city_coverage_min', 0):.4f}", flush=True)
        except Exception as exc:
            errors.append({"city_cn": city["city_cn"], "error": f"处理失败：{type(exc).__name__}: {exc}"})
            print(f"处理失败 [{item_index}/{len(pending)}] {city['city_cn']}: {exc}", flush=True)
            write_state(cities, metrics, points, errors)

    metrics.sort(key=lambda row: (row.get("region", ""), row.get("province", ""), row.get("city_cn", "")))
    points.sort(key=lambda row: (row.get("region", ""), row.get("province", ""), row.get("city_cn", "")))
    write_csv(PARTIAL_METRICS_FILE, metrics)
    write_csv(PARTIAL_POINT_FILE, points)
    write_csv(METRICS_FILE, metrics)
    write_csv(POINT_FILE, points)
    write_csv(ERROR_FILE, errors)
    write_csv(STATUS_FILE, make_status_rows(cities, metrics, errors))
    manifest = {
        "source": SOURCE,
        "endpoint": API,
        "community": "RE",
        "requested_fields": FIELDS,
        "field_sources": {
            "temperature_humidity_dewpoint_wind_precipitation": "MERRA-2, nominal 0.5° latitude x 0.625° longitude",
            "shortwave_radiation": "CERES SYN1deg, nominal 1° grid; NASA POWER hourly Wh/m² values",
        },
        "start_utc": START_UTC,
        "end_utc": END_UTC,
        "output_timezone": "Asia/Shanghai (UTC+8 fixed offset)",
        "city_count_requested": len(cities),
        "city_count_downloaded": len(metrics),
        "city_count_not_downloaded": max(0, len(cities) - len(metrics)),
        "city_count_failed": len(errors),
        "status": "complete" if len(metrics) == len(cities) else "partial",
        "rate_limited": rate_limited or any("HTTP 429" in row.get("error", "") for row in errors),
        "grid_points_per_city": 1,
        "grid_sample_rule": "single city-center coordinate snapped to NASA POWER native model grid; the coarse source cell is not a built-up area mean",
        "wind_chill_height_conversion": "10m wind is converted to 1.524m using a 1/7 power law before the NWS wind-chill formula; approximate urban exposure height",
        "solar_proxy": "count hourly global shortwave radiation >=120 Wh/m² as one bright-hour proxy; not measured sunshine duration or direct-normal WMO sunshine duration",
        "missing_policy": "-999 and nonfinite source values become missing; no interpolation; periods with <99% valid core hours excluded from metric summaries",
        "raw_data_dir": str(RAW_DIR.relative_to(ROOT)),
        "metrics_file": str(METRICS_FILE.relative_to(ROOT)),
        "point_metrics_file": str(POINT_FILE.relative_to(ROOT)),
        "status_file": str(STATUS_FILE.relative_to(ROOT)),
        "errors_file": str(ERROR_FILE.relative_to(ROOT)),
        "retrieved_at_local": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    MANIFEST_FILE.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"NASA POWER完成：{len(metrics)}/{len(cities)}城；清单：{MANIFEST_FILE}")
    return 0 if len(metrics) == len(cities) else 1


if __name__ == "__main__":
    sys.exit(main())
