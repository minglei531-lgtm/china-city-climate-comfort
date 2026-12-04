"""只用本地NASA POWER小时CSV重算指标，不重复请求网络数据。"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from fetch_and_analyze import aggregate_city, process_point, write_csv
from fetch_nasa_power import (
    ERROR_FILE,
    MANIFEST_FILE,
    METRICS_FILE,
    PARTIAL_METRICS_FILE,
    PARTIAL_POINT_FILE,
    POINT_FILE,
    RAW_DIR,
    SOURCE,
    STATUS_FILE,
    load_cities,
    make_hourly,
    make_status_rows,
    parse_power_csv,
    raw_path,
)

ROOT = Path(__file__).resolve().parents[1]


def process_local_file(index: int, city: dict[str, str]) -> tuple[dict[str, Any], dict[str, Any]]:
    path = raw_path(index, city)
    if not path.exists():
        raise FileNotFoundError(f"缺少本地小时源文件：{path.name}")
    content = path.read_text(encoding="utf-8-sig")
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
    return city_result, point


def main() -> int:
    cities = load_cities()
    metrics: list[dict[str, Any]] = []
    points: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    for index, city in enumerate(cities, start=1):
        try:
            city_result, point = process_local_file(index, city)
            metrics.append(city_result)
            points.append(point)
            print(f"已重算本地数据 [{index}/{len(cities)}] {city['city_cn']}", flush=True)
        except Exception as exc:
            errors.append({"city_cn": city["city_cn"], "error": f"{type(exc).__name__}: {exc}"})
            print(f"重算失败 [{index}/{len(cities)}] {city['city_cn']}：{exc}", flush=True)

    metrics.sort(key=lambda row: (row.get("region", ""), row.get("province", ""), row.get("city_cn", "")))
    points.sort(key=lambda row: (row.get("region", ""), row.get("province", ""), row.get("city_cn", "")))
    write_csv(PARTIAL_METRICS_FILE, metrics)
    write_csv(PARTIAL_POINT_FILE, points)
    write_csv(METRICS_FILE, metrics)
    write_csv(POINT_FILE, points)
    write_csv(ERROR_FILE, errors)
    write_csv(STATUS_FILE, make_status_rows(cities, metrics, errors))

    manifest = {}
    if MANIFEST_FILE.exists():
        try:
            manifest = json.loads(MANIFEST_FILE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            manifest = {}
    manifest.update({
        "source": SOURCE,
        "city_count_requested": len(cities),
        "city_count_downloaded": len(metrics),
        "city_count_not_downloaded": max(0, len(cities) - len(metrics)),
        "city_count_failed": len(errors),
        "status": "complete" if len(metrics) == len(cities) and not errors else "partial",
        "grid_points_per_city": 1,
        "wind_chill_height_conversion": "NASA/CMFD 10m wind converted to 1.524m with a 1/7 power law before the NWS wind-chill formula; approximate urban exposure height",
        "metrics_recomputed_from_local_raw_files": True,
        "metrics_recomputed_at_local": datetime.now().astimezone().isoformat(timespec="seconds"),
        "raw_data_dir": str(RAW_DIR.relative_to(ROOT)),
        "metrics_file": str(METRICS_FILE.relative_to(ROOT)),
        "point_metrics_file": str(POINT_FILE.relative_to(ROOT)),
        "status_file": str(STATUS_FILE.relative_to(ROOT)),
        "errors_file": str(ERROR_FILE.relative_to(ROOT)),
    })
    MANIFEST_FILE.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"本地重算完成：{len(metrics)}/{len(cities)}城；失败{len(errors)}城；源数据目录：{RAW_DIR}", flush=True)
    return 0 if len(metrics) == len(cities) and not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
