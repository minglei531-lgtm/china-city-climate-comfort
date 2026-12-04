"""解析城市样本坐标，并保存坐标来源与匹配状态。"""

from __future__ import annotations

import argparse
import csv
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
SEED = ROOT / "data" / "cities_seed.csv"
OUTPUT = ROOT / "data" / "cities.csv"
ERRORS = ROOT / "data" / "geocode_errors.csv"
API = "https://geocoding-api.open-meteo.com/v1/search"
OSM_API = "https://nominatim.openstreetmap.org/search"
_last_osm_request = 0.0
PINYIN_ALIASES = {
    "长春": "Changchun", "吉林市": "Jilin", "延吉市": "Yanji", "通化市": "Tonghua",
    "大连": "Dalian", "丹东市": "Dandong", "鞍山市": "Anshan", "锦州市": "Jinzhou",
    "通辽市": "Tongliao", "锡林浩特市": "Xilinhot", "唐山市": "Tangshan", "承德市": "Chengde",
    "廊坊市": "Langfang", "大同市": "Datong", "长治市": "Changzhi", "运城市": "Yuncheng",
    "扬州市": "Yangzhou", "温州市": "Wenzhou", "绍兴市": "Shaoxing", "安庆市": "Anqing",
    "厦门市": "Xiamen", "泉州市": "Quanzhou", "青岛市": "Qingdao", "烟台市": "Yantai",
    "洛阳市": "Luoyang", "开封市": "Kaifeng", "保定市": "Baoding", "宜昌市": "Yichang",
    "荆州市": "Jingzhou", "长沙市": "Changsha", "衡阳市": "Hengyang", "怀化市": "Huaihua",
    "珠海市": "Zhuhai", "汕头市": "Shantou", "湛江市": "Zhanjiang", "韶关市": "Shaoguan",
    "桂林市": "Guilin", "北海市": "Beihai", "梧州市": "Wuzhou", "贺州市": "Hezhou",
    "海口市": "Haikou", "琼海市": "Qionghai", "乐山市": "Leshan", "绵阳市": "Mianyang",
    "康定市": "Kangding", "西昌市": "Xichang", "雅安市": "Ya'an", "遵义市": "Zunyi",
    "安顺市": "Anshun", "凯里市": "Kaili", "丽江市": "Lijiang", "大理市": "Dali",
    "海拉尔区": "Hailar", "景洪市": "Jinghong", "香格里拉市": "Shangri-La", "腾冲市": "Tengchong", "玉溪市": "Yuxi",
    "敦煌市": "Dunhuang", "玉树市": "Yushu", "哈密市": "Hami", "石嘴山市": "Shizuishan",
}


def clean_admin(value: str) -> str:
    return re.sub(r"省|市|自治区|壮族|回族|维吾尔|特别行政区", "", value or "")


def lookup(row: dict[str, str]) -> tuple[dict[str, str], str]:
    # 地名服务对带“市/区/县”的完整中文行政名称可能返回空值，检索时先去掉末级行政后缀。
    query_name = re.sub(r"(市|区|县)$", "", row["city_cn"])
    expected = clean_admin(row["province"])
    queries = [query_name]
    alias = PINYIN_ALIASES.get(row["city_cn"])
    if alias:
        queries.append(alias)
    exact: list[tuple[dict[str, Any], str]] = []
    for current_query in queries:
        response = requests.get(
            API,
            params={"name": current_query, "count": 100, "language": "zh", "countryCode": "CN"},
            timeout=40,
        )
        response.raise_for_status()
        results = response.json().get("results", [])
        exact.extend(
            (x, current_query) for x in results
            if x.get("country_code") == "CN"
            and clean_admin(x.get("admin1", "")) == expected
            and x.get("feature_code", "").startswith("PPL")
        )
    if not exact:
        return row, "未匹配到省份一致的GeoNames聚居地坐标"
    feature_order = {"PPLC": 0, "PPLA": 1, "PPLA2": 2, "PPLA3": 3, "PPL": 4, "PPLX": 5}
    normalized_query = clean_admin(query_name)
    exact.sort(
        key=lambda pair: (
            0 if pair[0].get("admin2") and clean_admin(pair[0].get("admin2", "")) == normalized_query else 1,
            0 if clean_admin(pair[0].get("name", "")) == normalized_query else 1,
            feature_order.get(pair[0].get("feature_code", ""), 9),
            -int(pair[0].get("population") or 0),
        )
    )
    selected, selected_query = exact[0]
    out = dict(row)
    out.update(
        {
            "latitude": f"{float(selected['latitude']):.6f}",
            "longitude": f"{float(selected['longitude']):.6f}",
            "elevation_m": "" if selected.get("elevation") is None else f"{float(selected['elevation']):.1f}",
            "geonames_id": str(selected.get("id", "")),
            "geocoder_name": str(selected.get("name", "")),
            "geocoder_admin1": str(selected.get("admin1", "")),
            "geocoder_admin2": str(selected.get("admin2", "")),
            "geocoder_feature_code": str(selected.get("feature_code", "")),
            "geocoder_population": str(selected.get("population", "")),
            "geocoder_query": selected_query,
            "coordinate_source": "Open-Meteo Geocoding API / GeoNames；城市聚居地坐标",
            "coordinate_status": "省份匹配",
        }
    )
    return out, ""


def lookup_osm(row: dict[str, str]) -> tuple[dict[str, str], str]:
    """只在GeoNames未命中时用Nominatim补齐，并遵守每秒不超过一次请求。"""
    global _last_osm_request
    elapsed = time.monotonic() - _last_osm_request
    if elapsed < 1.05:
        time.sleep(1.05 - elapsed)
    alias = PINYIN_ALIASES.get(row["city_cn"], re.sub(r"(市|区|县)$", "", row["city_cn"]))
    response = requests.get(
        OSM_API,
        params={"q": f"{alias}, {row['province']}, China", "format": "jsonv2", "limit": 10,
                "addressdetails": 1, "countrycodes": "cn"},
        headers={"User-Agent": "CodexDesktop ClimateComfortStudy/1.0"},
        timeout=40,
    )
    _last_osm_request = time.monotonic()
    response.raise_for_status()
    expected = clean_admin(row["province"])
    results = [
        x for x in response.json()
        if x.get("address", {}).get("country_code", "").lower() == "cn"
        and clean_admin(x.get("address", {}).get("state", "")) == expected
    ]
    if not results:
        return row, "OpenStreetMap地名服务未返回省份匹配的城市坐标"
    results.sort(key=lambda x: (
        0 if x.get("category") == "place" and x.get("type") in ("city", "town") else 1,
        0 if x.get("addresstype") == "city" else 1,
        -float(x.get("importance", 0)),
    ))
    selected = results[0]
    out = dict(row)
    address = selected.get("address", {})
    out.update({
        "latitude": f"{float(selected['lat']):.6f}",
        "longitude": f"{float(selected['lon']):.6f}",
        "elevation_m": "",
        "geonames_id": "",
        "geocoder_name": str(selected.get("name", row["city_cn"])),
        "geocoder_admin1": str(address.get("state", "")),
        "geocoder_admin2": str(address.get("city", address.get("county", ""))),
        "geocoder_feature_code": f"OSM:{selected.get('category','')}/{selected.get('type','')}",
        "geocoder_population": "",
        "geocoder_query": alias,
        "osm_type": str(selected.get("osm_type", "")),
        "osm_id": str(selected.get("osm_id", "")),
        "coordinate_source": "OpenStreetMap Nominatim；城市聚居地或行政地名中心",
        "coordinate_status": "省份匹配；OSM补充",
    })
    return out, ""


def write_csv(path: Path, rows: list[dict[str, str]], fields: list[str]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description="解析150城代表点坐标")
    parser.add_argument("--workers", type=int, default=4, help="地名服务并发数")
    parser.add_argument("--missing-only", action="store_true", help="仅补齐cities.csv中缺失坐标的城市")
    parser.add_argument("--force-city", action="append", default=[], help="重新解析指定城市并替换旧坐标；可重复传入")
    args = parser.parse_args()

    with SEED.open(encoding="utf-8-sig", newline="") as f:
        seeds = list(csv.DictReader(f))
    if len(seeds) < 100 or len(seeds) > 200:
        raise ValueError(f"城市样本必须为100—200个，当前为{len(seeds)}个")
    total_seed_count = len(seeds)
    names = [x["city_cn"] for x in seeds]
    if len(names) != len(set(names)):
        raise ValueError("样本城市名称存在重复，请先修订 cities_seed.csv")

    completed: list[dict[str, str]] = []
    if (args.missing_only or args.force_city) and OUTPUT.exists():
        with OUTPUT.open(encoding="utf-8-sig", newline="") as f:
            completed = list(csv.DictReader(f))
        forced = set(args.force_city)
        seed_names = {x["city_cn"] for x in seeds}
        unknown = forced - seed_names
        if unknown:
            raise ValueError(f"强制重解析的城市不在样本表中：{sorted(unknown)}")
        completed = [x for x in completed if x.get("city_cn") not in forced]
        known = {x.get("city_cn") for x in completed}
        seeds = [x for x in seeds if x["city_cn"] not in known and (not forced or x["city_cn"] in forced)]
    failures: list[dict[str, str]] = []
    with ThreadPoolExecutor(max_workers=max(1, min(args.workers, 6))) as pool:
        futures = {pool.submit(lookup, row): row for row in seeds}
        done = 0
        for future in as_completed(futures):
            source = futures[future]
            done += 1
            try:
                out, error = future.result()
            except Exception as exc:
                out, error = source, f"地名服务请求失败：{exc}"
            if error:
                try:
                    out, error = lookup_osm(source)
                except Exception as exc:
                    error = f"{error}; OSM补充失败：{exc}"
            if error:
                failures.append({**source, "error": error})
            else:
                completed.append(out)
                print(f"坐标已解析：{source['city_cn']} ({done}/{len(seeds)})")

    completed.sort(key=lambda x: (x["region"], x["province"], x["city_cn"]))
    fields = list(seeds[0].keys()) + [
        "latitude", "longitude", "elevation_m", "geonames_id", "geocoder_name",
        "geocoder_admin1", "geocoder_admin2", "geocoder_feature_code",
        "geocoder_population", "geocoder_query", "osm_type", "osm_id", "coordinate_source", "coordinate_status",
    ]
    write_csv(OUTPUT, completed, fields)
    write_csv(ERRORS, failures, list(seeds[0].keys()) + ["error"])
    print(f"样本城市：{total_seed_count}；本次查询：{len(seeds)}；坐标累计匹配：{len(completed)}；未匹配：{len(failures)}")
    print(f"坐标表：{OUTPUT}")
    if failures:
        print(f"请先人工核对未匹配项：{ERRORS}")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
