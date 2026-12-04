"""从国家青藏高原科学数据中心获取CMFD 2.0季节抽样数据并生成城市格点序列。"""

from __future__ import annotations

import argparse
import csv
import gzip
import json
import os
import re
import shutil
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
DATA_DIR = ROOT / "data" / "tpdc_cmfd"
STAGING_DIR = DATA_DIR / "staging"
OUTPUT_FILE = DATA_DIR / "cmfd_3hourly_seasonal_sample_2016_2020_2024.csv.gz"
STATE_FILE = DATA_DIR / "cmfd_validation_manifest.json"
CATALOG_FILE = DATA_DIR / "cmfd_3hr_product_catalog.json"
DATASET_ID = "e60dfd96-5fd8-493f-beae-e8e5d24dece4"
DATASET_URL = f"https://data.tpdc.ac.cn/zh-hans/data/{DATASET_ID}"
API_ROOT = "https://data.tpdc.ac.cn/file/file"
DOWNLOAD_API = "https://data.tpdc.ac.cn/file/file/batchDownloadByFileId"
VARIABLE_DIRS = ("Temp", "RHum", "Wind", "Prec", "SRad")
VARIABLE_COLUMNS = {
    "Temp": "temperature_2m_c",
    "RHum": "relative_humidity_2m_pct",
    "Wind": "wind_speed_10m_ms",
    "Prec": "precipitation_source_value",
    "SRad": "shortwave_radiation_source_value",
}
CSV_COLUMNS = [
    "city_id", "city_cn", "province", "region", "latitude", "longitude",
    "time_utc", "time_beijing", "period_year", "season",
    "temperature_2m_c", "relative_humidity_2m_pct", "wind_speed_10m_ms",
    "precipitation_source_value", "precipitation_source_unit",
    "shortwave_radiation_source_value", "shortwave_source_unit",
]


def api_get(path: str, timeout: int = 90) -> dict[str, Any]:
    response = requests.get(f"{API_ROOT}/{path.lstrip('/')}", timeout=timeout)
    response.raise_for_status()
    payload = response.json()
    if str(payload.get("code")) != "200":
        raise RuntimeError(f"TPDC目录接口失败：{payload.get('message', payload)}")
    return payload


def load_cities() -> list[dict[str, str]]:
    with CITY_FILE.open(encoding="utf-8-sig", newline="") as source:
        cities = list(csv.DictReader(source))
    for index, city in enumerate(cities, start=1):
        city["_city_id"] = city.get("city_id") or f"{index:03d}"
    return cities


def sample_months(years: list[int]) -> list[str]:
    months: set[str] = set()
    for year in years:
        months.update((f"{year}-06", f"{year}-07", f"{year}-08"))
        for month_year, month in ((year - 1, 12), (year, 1), (year, 2)):
            months.add(f"{month_year}-{month:02d}")
    return sorted(months)


def find_product_files(months: list[str]) -> dict[str, dict[str, dict[str, Any]]]:
    if CATALOG_FILE.exists():
        try:
            catalog = json.loads(CATALOG_FILE.read_text(encoding="utf-8"))
            if all(month in catalog.get(variable, {}) for variable in VARIABLE_DIRS for month in months):
                return {variable: {month: catalog[variable][month] for month in months} for variable in VARIABLE_DIRS}
        except (OSError, json.JSONDecodeError):
            pass
    root = api_get(f"getRootFileDataList?metadataId={DATASET_ID}").get("data", [])
    forcing = next((item for item in root if item.get("name") == "Data_forcing_03hr_010deg"), None)
    if not forcing:
        raise RuntimeError("CMFD目录中找不到逐3小时0.1度强迫数据")
    children = api_get(f"getFileDataList?parentId={forcing['id']}").get("data", [])
    folders = {item.get("name"): item for item in children}
    directory_ids = {}
    for variable in VARIABLE_DIRS:
        folder = folders.get(variable)
        if not folder:
            raise RuntimeError(f"CMFD逐3小时目录缺少变量目录：{variable}")
        directory_ids[variable] = folder["id"]
    products: dict[str, dict[str, dict[str, Any]]] = {}
    with ThreadPoolExecutor(max_workers=len(VARIABLE_DIRS)) as pool:
        futures = {
            pool.submit(api_get, f"getFileDataList?parentId={directory_ids[variable]}"): variable
            for variable in VARIABLE_DIRS
        }
        file_lists = {}
        for future in as_completed(futures):
            variable = futures[future]
            file_lists[variable] = future.result().get("data", [])
            print(f"已读取CMFD {variable}月文件目录", flush=True)
    for variable in VARIABLE_DIRS:
        files = file_lists[variable]
        by_month = {}
        for item in files:
            match = re.search(r"_(\d{6})\.nc$", item.get("name", ""))
            if match:
                by_month[f"{match.group(1)[:4]}-{match.group(1)[4:6]}"] = item
        missing = [month for month in months if month not in by_month]
        if missing:
            raise RuntimeError(f"CMFD {variable}缺少月份：{', '.join(missing)}")
        products[variable] = {month: by_month[month] for month in months}
    CATALOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    CATALOG_FILE.write_text(json.dumps(products, ensure_ascii=False, indent=2), encoding="utf-8")
    return products


def download_one(item: dict[str, Any], output_path: Path, attempts: int = 3) -> int:
    if output_path.exists() and output_path.stat().st_size > 1024 * 1024:
        with output_path.open("rb") as existing:
            if existing.read(8) == b"\x89HDF\r\n\x1a\n":
                return output_path.stat().st_size
    output_path.parent.mkdir(parents=True, exist_ok=True)
    partial = output_path.with_suffix(output_path.suffix + ".part")
    last_error = ""
    for attempt in range(attempts):
        try:
            with requests.post(
                f"{DOWNLOAD_API}?fileId={item['id']}",
                json={"noToken": True},
                stream=True,
                timeout=(45, 240),
            ) as response:
                if response.status_code != 200:
                    message = response.raw.read(500).decode("utf-8", errors="replace")
                    raise RuntimeError(f"HTTP {response.status_code}: {message}")
                content_iterator = response.iter_content(1024 * 1024)
                first = next(content_iterator, b"")
                if not first.startswith(b"\x89HDF\r\n\x1a\n"):
                    raise RuntimeError(f"下载响应不是NetCDF4/HDF5文件：{first[:120]!r}")
                total = len(first)
                with partial.open("wb") as target:
                    target.write(first)
                    for block in content_iterator:
                        if block:
                            target.write(block)
                            total += len(block)
            partial.replace(output_path)
            return total
        except Exception as exc:
            last_error = f"{type(exc).__name__}: {exc}"
            partial.unlink(missing_ok=True)
            if attempt + 1 < attempts:
                time.sleep(min(30, 3 * (2**attempt)))
    raise RuntimeError(last_error)


def import_netcdf() -> Any:
    try:
        from netCDF4 import Dataset, num2date
    except ImportError:
        external_packages = Path(r"E:\codex工具软件下载和安装目录\安装目录\python-packages")
        if external_packages.exists():
            sys.path.insert(0, str(external_packages))
        from netCDF4 import Dataset, num2date
    return Dataset, num2date


def read_field(path: Path, cities: list[dict[str, str]], variable: str) -> tuple[list[datetime], np.ndarray, str]:
    Dataset, num2date = import_netcdf()
    with Dataset(path.relative_to(ROOT).as_posix()) as dataset:
        data_variables = [
            name for name, item in dataset.variables.items()
            if item.ndim == 3 and set(item.dimensions) >= {"time", "lat", "lon"}
        ]
        if len(data_variables) != 1:
            raise RuntimeError(f"{path.name}无法唯一识别气象变量：{data_variables}")
        source_name = data_variables[0]
        source = dataset.variables[source_name]
        units = str(getattr(source, "units", "未标注"))
        time_axis = dataset.variables["time"]
        calendar = str(getattr(time_axis, "calendar", "standard"))
        stamps_utc = list(num2date(
            time_axis[:], units=str(time_axis.units), calendar=calendar,
            only_use_cftime_datetimes=False,
        ))
        lats = np.asarray(dataset.variables["lat"][:], dtype=float)
        lons = np.asarray(dataset.variables["lon"][:], dtype=float)
        data = np.ma.asarray(source[:]).filled(np.nan).astype(np.float32, copy=False)

        samples = np.full((len(cities), len(stamps_utc)), np.nan, dtype=np.float32)
        for city_index, city in enumerate(cities):
            center_i = int(np.abs(lats - float(city["latitude"])).argmin())
            center_j = int(np.abs(lons - float(city["longitude"])).argmin())
            i0, i1 = max(0, center_i - 1), min(len(lats), center_i + 2)
            j0, j1 = max(0, center_j - 1), min(len(lons), center_j + 2)
            block = data[:, i0:i1, j0:j1]
            count = np.isfinite(block).sum(axis=(1, 2))
            total = np.nansum(block, axis=(1, 2))
            samples[city_index] = np.divide(
                total, count, out=np.full_like(total, np.nan), where=count > 0,
            )

    if variable == "Temp" and units.strip().lower() in {"k", "kelvin"}:
        samples -= np.float32(273.15)
    elif variable == "RHum" and np.nanmedian(samples) <= 1.5:
        samples *= np.float32(100.0)
    elif variable == "Wind" and "km" in units.lower():
        samples /= np.float32(3.6)

    local_stamps = []
    for stamp in stamps_utc:
        naive = datetime(stamp.year, stamp.month, stamp.day, stamp.hour, stamp.minute, stamp.second)
        local_stamps.append(naive + timedelta(hours=8))
    return local_stamps, samples, units


def period_for(month: str) -> tuple[int, str]:
    year, month_number = (int(value) for value in month.split("-"))
    if month_number in (6, 7, 8):
        return year, "summer"
    return (year + 1 if month_number == 12 else year), "winter"


def save_state(state: dict[str, Any]) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> int:
    os.chdir(ROOT)
    parser = argparse.ArgumentParser(description="下载TPDC CMFD 2.0的季节抽样并导出城市3小时序列")
    parser.add_argument("--years", nargs="+", type=int, default=[2016, 2020, 2024], help="抽样冬夏季的年份")
    parser.add_argument("--workers", type=int, default=3, help="并行下载文件数")
    parser.add_argument("--resume", action="store_true", help="按清单续跑已完成月份")
    parser.add_argument("--keep-raw", action="store_true", help="处理后保留原始NetCDF月文件")
    args = parser.parse_args()

    cities = load_cities()
    months = sample_months(args.years)
    STAGING_DIR.mkdir(parents=True, exist_ok=True)
    state = {}
    if args.resume and STATE_FILE.exists():
        try:
            state = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            state = {}
    completed = set(state.get("completed_months", [])) if args.resume else set()
    failed: dict[str, str] = state.get("failed_months", {}) if args.resume else {}
    products = find_product_files(months)
    month_logs: list[dict[str, Any]] = state.get("file_downloads", []) if args.resume else []
    units_by_variable: dict[str, str] = state.get("variable_units", {}) if args.resume else {}
    write_header = not (args.resume and OUTPUT_FILE.exists() and completed)
    if write_header and OUTPUT_FILE.exists():
        OUTPUT_FILE.unlink()

    manifest = {
        "source": "国家青藏高原科学数据中心 CMFD 2.0",
        "dataset_url": DATASET_URL,
        "dataset_id": DATASET_ID,
        "product": "Data_forcing_03hr_010deg",
        "download_method": "TPDC公开的batchDownloadByFileId接口，POST noToken=true；不使用账户登录或未公开接口",
        "source_resolution": "0.1°，3小时；近地面气象强迫，1951—2024",
        "output_timezone": "Asia/Shanghai（将数据集UTC坐标固定加8小时）",
        "requested_years": args.years,
        "sampled_months": months,
        "variables": list(VARIABLE_DIRS),
        "variable_units": units_by_variable,
        "city_count": len(cities),
        "city_grid_rule": "每城中心最近格点周边3×3格有效值平均；不是建成区边界平均",
        "output_file": str(OUTPUT_FILE.relative_to(ROOT)),
        "status": "partial",
        "completed_months": sorted(completed),
        "failed_months": failed,
        "note": "这只是对2016、2020、2024冬夏季月份的国内数据抽样校验，不是2016—2025完整主序列；2025年不在CMFD 2.0当前时段内。",
    }
    save_state({**manifest, "file_downloads": month_logs})

    for month_index, month in enumerate(months, start=1):
        if month in completed:
            print(f"跳过已完成月份 [{month_index}/{len(months)}] {month}", flush=True)
            continue
        month_files = {variable: products[variable][month] for variable in VARIABLE_DIRS}
        paths = {
            variable: STAGING_DIR / f"{variable}_{month.replace('-', '')}.nc"
            for variable in VARIABLE_DIRS
        }
        print(f"获取CMFD月份 [{month_index}/{len(months)}] {month}", flush=True)
        try:
            with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
                futures = {
                    pool.submit(download_one, month_files[variable], paths[variable]): variable
                    for variable in VARIABLE_DIRS
                }
                for future in as_completed(futures):
                    variable = futures[future]
                    size = future.result()
                    month_logs.append({
                        "month": month, "variable": variable,
                        "file_name": month_files[variable].get("name"),
                        "file_id": month_files[variable].get("id"),
                        "bytes_downloaded": size,
                    })
                    print(f"  已取回{variable} {size / 1024**2:.1f} MiB", flush=True)

            by_variable: dict[str, tuple[list[datetime], np.ndarray, str]] = {}
            for variable in VARIABLE_DIRS:
                if not paths[variable].is_file():
                    current_files = sorted(item.name for item in STAGING_DIR.glob("*"))
                    raise FileNotFoundError(
                        f"CMFD {variable}月文件未落盘：{paths[variable]}；暂存目录={current_files}"
                    )
                print(f"读取CMFD变量 {variable}，文件存在={paths[variable].is_file()}", flush=True)
                by_variable[variable] = read_field(paths[variable], cities, variable)
                units_by_variable.setdefault(variable, by_variable[variable][2])
            reference_times = by_variable["Temp"][0]
            if any(values[0] != reference_times for values in by_variable.values()):
                raise RuntimeError(f"CMFD变量时间轴不一致：{month}")

            period_year, season = period_for(month)
            with gzip.open(OUTPUT_FILE, "at", encoding="utf-8", newline="") as target:
                writer = csv.writer(target)
                if write_header:
                    writer.writerow(CSV_COLUMNS)
                    write_header = False
                for city_index, city in enumerate(cities):
                    for time_index, stamp_local in enumerate(reference_times):
                        values = {
                            variable: by_variable[variable][1][city_index, time_index]
                            for variable in VARIABLE_DIRS
                        }
                        writer.writerow([
                            city["_city_id"], city.get("city_cn", ""), city.get("province", ""),
                            city.get("region", ""), city.get("latitude", ""), city.get("longitude", ""),
                            (stamp_local - timedelta(hours=8)).isoformat(timespec="minutes"),
                            stamp_local.isoformat(timespec="minutes"), period_year, season,
                            values["Temp"], values["RHum"], values["Wind"], values["Prec"],
                            by_variable["Prec"][2], values["SRad"], by_variable["SRad"][2],
                        ])
            completed.add(month)
            failed.pop(month, None)
        except Exception as exc:
            failed[month] = f"{type(exc).__name__}: {exc}"
            print(f"月份失败 {month}: {failed[month]}", flush=True)
        finally:
            if not args.keep_raw and month in completed:
                for path in paths.values():
                    path.unlink(missing_ok=True)

        manifest.update({
            "variable_units": units_by_variable,
            "status": "complete" if len(completed) == len(months) else "partial",
            "completed_months": sorted(completed),
            "failed_months": failed,
            "city_count": len(cities),
            "file_downloads": month_logs,
        })
        save_state(manifest)

    print(f"已完成月份 {len(completed)}/{len(months)}；失败 {len(failed)}；输出 {OUTPUT_FILE}", flush=True)
    return 0 if len(completed) == len(months) else 1


if __name__ == "__main__":
    raise SystemExit(main())
