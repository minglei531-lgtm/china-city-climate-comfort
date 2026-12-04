"""标准化指数、权重敏感性、交互散点图和15城比较说明。"""

from __future__ import annotations

import csv
import argparse
import html
import json
import math
import sys
from pathlib import Path
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
from matplotlib.font_manager import FontProperties
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
METRICS = ROOT / "data" / "city_metrics_2016_2025.csv"
INDEX_FILE = ROOT / "data" / "city_indices_2016_2025.csv"
SENSITIVITY_FILE = ROOT / "data" / "weight_sensitivity.csv"
HTML_FILE = ROOT / "outputs" / "scatter_interactive.html"
PNG_FILE = ROOT / "outputs" / "scatter_static.png"
CITY_REPORT = ROOT / "outputs" / "representative_15_cities.md"
CITY_CATALOG = ROOT / "data" / "cities.csv"
SOURCE_NOTE = "ERA5-Seamless：温湿度约0.1°，风雨辐射约0.25°；每城中心及邻近5点平均。"
PERIOD_LABEL = "2016—2025"
SUNSHINE_LABEL = "模型日照时数"

SUMMER_COMPONENTS = {
    "heat": "summer_hi32_hours_10yr_mean",
    "humid_nights": "summer_muggy_nights_10yr_mean",
    "persistence": "summer_longest_heat_spell_days_10yr_mean",
}
WINTER_COMPONENTS = {
    "windchill": "winter_windchill_le0_hours_10yr_mean",
    "wet_cold": "winter_wet_cold_days_10yr_mean",
    "persistence": "winter_longest_cold_spell_days_10yr_mean",
}
FOCUS_CITIES = {
    "北京市", "上海市", "广州市", "深圳市", "杭州市", "青岛市", "昆明市", "大理市",
    "贵阳市", "成都市", "重庆市", "海口市", "哈尔滨", "乌鲁木齐市", "拉萨市",
}
FOCUS_TEXT_POSITIONS = {
    "海口市": "bottom left", "深圳市": "top right", "广州市": "bottom right",
    "上海市": "top left", "杭州市": "bottom right", "青岛市": "bottom right",
    "北京市": "top right", "重庆市": "top left", "成都市": "bottom right",
    "哈尔滨": "top right", "乌鲁木齐市": "bottom right", "昆明市": "top right",
    "大理市": "bottom left", "贵阳市": "top left", "拉萨市": "top right",
}
FOCUS_OFFSETS = {
    "海口市": (-5, -25), "深圳市": (16, 12), "广州市": (12, -18),
    "上海市": (-42, 16), "杭州市": (10, -17), "青岛市": (10, -16),
    "北京市": (9, 12), "重庆市": (-42, 10), "成都市": (10, -17),
    "哈尔滨": (10, 6), "乌鲁木齐市": (10, -16), "昆明市": (10, 17),
    "大理市": (-42, -15), "贵阳市": (-42, 5), "拉萨市": (10, 10),
}
ALTERNATIVES = {
    "summer_heat_heavy": ("summer", (0.50, 0.30, 0.20)),
    "summer_humid_nights_heavy": ("summer", (0.30, 0.50, 0.20)),
    "winter_windchill_heavy": ("winter", (0.50, 0.30, 0.20)),
    "winter_wet_cold_heavy": ("winter", (0.30, 0.50, 0.20)),
}


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def number(row: dict[str, Any], key: str) -> float:
    try:
        value = float(row.get(key, ""))
        return value if np.isfinite(value) else float("nan")
    except (TypeError, ValueError):
        return float("nan")


def rank_percentiles(values: list[float]) -> list[float]:
    """將方向一致的指標轉為中秩百分位，並保留並列名次。"""
    n = len(values)
    if n == 1:
        return [50.0]
    order = sorted(range(n), key=lambda i: (values[i], i))
    result = [0.0] * n
    i = 0
    while i < n:
        j = i + 1
        while j < n and values[order[j]] == values[order[i]]:
            j += 1
        average_rank_zero_based = (i + j - 1) / 2
        pct = 100.0 * average_rank_zero_based / (n - 1)
        for k in range(i, j):
            result[order[k]] = pct
        i = j
    return result


def assign_ranks(values: list[float]) -> list[int]:
    order = sorted(range(len(values)), key=lambda i: values[i])
    result = [0] * len(values)
    for rank, idx in enumerate(order, start=1):
        result[idx] = rank
    return result


def make_index_rows(rows: list[dict[str, str]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    valid = []
    for row in rows:
        required = [*SUMMER_COMPONENTS.values(), *WINTER_COMPONENTS.values()]
        if number(row, "city_coverage_min") < 0.99:
            continue
        if not all(np.isfinite(number(row, key)) for key in required):
            continue
        valid.append(row)
    if not valid:
        raise ValueError("没有覆盖完整的城市指标；请检查逐小时数据和完整性阈值")
    if len(valid) < 10:
        print(f"警告：仅{len(valid)}座城市有完整数据，下面生成的图表只用于流程预览，不代表全国比较。", file=sys.stderr)

    component_pct: dict[str, list[float]] = {}
    for name, field in SUMMER_COMPONENTS.items():
        values = [max(0.0, number(row, field)) for row in valid]
        component_pct[f"summer_{name}"] = rank_percentiles(values)
    for name, field in WINTER_COMPONENTS.items():
        values = [max(0.0, number(row, field)) for row in valid]
        component_pct[f"winter_{name}"] = rank_percentiles(values)

    out: list[dict[str, Any]] = []
    for i, row in enumerate(valid):
        item: dict[str, Any] = dict(row)
        for name, field in SUMMER_COMPONENTS.items():
            item[f"summer_{name}_percentile"] = component_pct[f"summer_{name}"][i]
        for name, field in WINTER_COMPONENTS.items():
            item[f"winter_{name}_percentile"] = component_pct[f"winter_{name}"][i]
        item["summer_discomfort_index"] = float(np.mean([item[f"summer_{x}_percentile"] for x in SUMMER_COMPONENTS]))
        item["winter_discomfort_index"] = float(np.mean([item[f"winter_{x}_percentile"] for x in WINTER_COMPONENTS]))
        out.append(item)

    summer_base = [x["summer_discomfort_index"] for x in out]
    winter_base = [x["winter_discomfort_index"] for x in out]
    summer_alts: dict[str, list[float]] = {}
    winter_alts: dict[str, list[float]] = {}
    for label, (season, weights) in ALTERNATIVES.items():
        if season == "summer":
            values = [sum(weights[k] * out[i][f"summer_{name}_percentile"] for k, name in enumerate(SUMMER_COMPONENTS)) for i in range(len(out))]
            summer_alts[label] = values
        else:
            values = [sum(weights[k] * out[i][f"winter_{name}_percentile"] for k, name in enumerate(WINTER_COMPONENTS)) for i in range(len(out))]
            winter_alts[label] = values

    sensitivity: list[dict[str, Any]] = []
    summer_scenarios = {"summer_equal": summer_base, **summer_alts}
    winter_scenarios = {"winter_equal": winter_base, **winter_alts}
    summer_ranks = {key: assign_ranks(value) for key, value in summer_scenarios.items()}
    winter_ranks = {key: assign_ranks(value) for key, value in winter_scenarios.items()}
    for i, item in enumerate(out):
        result: dict[str, Any] = {
            "city_cn": item["city_cn"],
            "province": item["province"],
            "region": item["region"],
            "summer_equal_index": summer_base[i],
            "summer_equal_rank": summer_ranks["summer_equal"][i],
            "winter_equal_index": winter_base[i],
            "winter_equal_rank": winter_ranks["winter_equal"][i],
        }
        for key, values in summer_scenarios.items():
            result[f"{key}_index"] = values[i]
            result[f"{key}_rank"] = summer_ranks[key][i]
        for key, values in winter_scenarios.items():
            result[f"{key}_index"] = values[i]
            result[f"{key}_rank"] = winter_ranks[key][i]
        result["summer_rank_min"] = min(summer_ranks[k][i] for k in summer_scenarios)
        result["summer_rank_max"] = max(summer_ranks[k][i] for k in summer_scenarios)
        result["winter_rank_min"] = min(winter_ranks[k][i] for k in winter_scenarios)
        result["winter_rank_max"] = max(winter_ranks[k][i] for k in winter_scenarios)
        sensitivity.append(result)
    return out, sensitivity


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
        writer.writerows(rows)


def make_hover(row: dict[str, Any]) -> str:
    def v(key: str, unit: str = "") -> str:
        value = number(row, key)
        return "缺测" if not np.isfinite(value) else f"{value:.1f}{unit}"

    lines = [
        f"<b>{html.escape(row.get('city_cn', ''))}</b>　{html.escape(row.get('province', ''))} · {html.escape(row.get('region', ''))}",
        f"坐标：{v('latitude')}°N，{v('longitude')}°E；综合指数：冬季 {v('winter_discomfort_index')} / 夏季 {v('summer_discomfort_index')}（0—100相对百分位）",
        f"夏季：HI≥32°C {v('summer_hi32_hours_10yr_mean')}小时/季；HI≥35°C {v('summer_hi35_hours_10yr_mean')}小时/季；闷热夜 {v('summer_muggy_nights_10yr_mean')}晚/季；最长热浪 {v('summer_longest_heat_spell_days_10yr_mean')}天/季",
        f"冬季：风寒≤0°C {v('winter_windchill_le0_hours_10yr_mean')}小时/季；风寒≤−10°C {v('winter_windchill_le_minus10_hours_10yr_mean')}小时/季；低温降水日 {v('winter_wet_cold_days_10yr_mean')}天/季；最长冷期 {v('winter_longest_cold_spell_days_10yr_mean')}天/季",
        f"风雨与辐射：年均风速 {v('annual_wind_mean_ms_10yr_mean')}m/s；年降水 {v('annual_precip_mm_10yr_mean')}mm；冬季短波辐射 {v('winter_solar_kwh_m2_day_10yr_mean')}kWh/m²/日",
        f"冬季辅助：{SUNSHINE_LABEL} {v('winter_sunshine_hours_day_10yr_mean')}小时/日；低辐射日(<2kWh/m²) {v('winter_low_solar_days_lt2kwh_10yr_mean')}天/季；>8m/s大风 {v('winter_wind_gt8_days_10yr_mean')}天/季",
    ]
    return "<br>".join(lines)


def build_html(rows: list[dict[str, Any]]) -> None:
    data = []
    for row in rows:
        item = dict(row)
        item["winter_discomfort_index"] = number(row, "winter_discomfort_index")
        item["summer_discomfort_index"] = number(row, "summer_discomfort_index")
        item["winter_sunshine"] = number(row, "winter_sunshine_hours_day_10yr_mean")
        item["winter_gale_days"] = number(row, "winter_wind_gt8_days_10yr_mean")
        item["hover"] = make_hover(row)
        data.append(item)
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    html_doc = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>中国城市气候体感散点图（{PERIOD_LABEL}）</title>
<script src="https://cdn.plot.ly/plotly-2.35.2.min.js"></script>
<style>
body{{font-family:Arial,'Microsoft YaHei',sans-serif;margin:0;background:#f5f7fa;color:#17212b}}header{{padding:20px 24px 8px}}h1{{font-size:23px;margin:0 0 8px}}p{{margin:5px 0;color:#465563}}.controls{{display:flex;gap:12px;align-items:center;flex-wrap:wrap;padding:10px 24px}}select,input{{font-size:15px;padding:8px 10px;border:1px solid #b9c4ce;border-radius:6px;background:white}}#chart{{height:calc(100vh - 220px);min-height:600px}}.note{{padding:4px 24px 18px;font-size:13px;line-height:1.65;color:#43515c}}.tag{{display:inline-block;border:1px solid #cad3da;border-radius:4px;padding:3px 7px;margin-right:6px;background:white}}
</style></head><body>
<header><h1>中国城市气候体感：夏季与冬季不适比较</h1>
<p>{PERIOD_LABEL}十年平均；横轴越左冬季相对压力越低，纵轴越下夏季相对压力越低。指数为已完成样本内0—100百分位。</p>
{f'<p style="padding:10px 12px;border-left:4px solid #c34732;background:#fff1ed;color:#8c2f22"><b>数据不完整：当前{len(data)}/{len(read_csv(CITY_CATALOG))}座城市。百分位仅在当前样本内计算，不能作为全国结论或城市排名。</b></p>' if len(data) < len(read_csv(CITY_CATALOG)) else ''}</header>
<div class="controls"><label>区域 <select id="region"><option value="全部">全部区域</option></select></label>
<label>搜索城市/省份 <input id="search" type="search" placeholder="例如：成都、云南"></label>
<span id="count"></span></div><div id="chart"></div>
<div class="note"><span class="tag">颜色</span>冬季{SUNSHINE_LABEL}（小时/日），越偏绿表示辐射条件越充足；不是气象站实测日照。<span class="tag">点径</span>冬季风速&gt;8m/s日数。<span class="tag">虚线</span>全样本中位数。<span class="tag">四象限</span>左下两季相对压力低；左上冬轻夏重；右下夏轻冬重；右上两季相对压力高。<br>
夏季不适含高温暴露、闷热夜和热浪持续；冬季不适含风寒暴露、低温降水和寒冷持续。悬停显示城市原始指标和辅助变量。室内供暖、建筑、绿荫、直射日照及个人差异未纳入。<br>主序列资料：{html.escape(SOURCE_NOTE)}</div>
<script>
const allData = {payload};
const focus = new Set({json.dumps(sorted(FOCUS_CITIES), ensure_ascii=False)});
const focusPositions = {json.dumps(FOCUS_TEXT_POSITIONS, ensure_ascii=False)};
const medX = {float(np.median([x['winter_discomfort_index'] for x in data])):.4f};
const medY = {float(np.median([x['summer_discomfort_index'] for x in data])):.4f};
const regions = [...new Set(allData.map(x=>x.region))].sort();
for (const region of regions) {{ const o=document.createElement('option');o.value=region;o.textContent=region;document.getElementById('region').appendChild(o); }}
function draw() {{
 const selected=document.getElementById('region').value;
 const query=document.getElementById('search').value.trim().toLowerCase();
 const filtered=allData.filter(x=>(selected==='全部'||x.region===selected) && (!query || (x.city_cn+x.province).toLowerCase().includes(query)));
 document.getElementById('count').textContent=`显示 ${{filtered.length}} / ${{allData.length}} 城`;
 const trace={{type:'scatter',mode:'markers+text',x:filtered.map(x=>x.winter_discomfort_index),y:filtered.map(x=>x.summer_discomfort_index),
  text:filtered.map(x=>focus.has(x.city_cn)?x.city_cn:''),textposition:filtered.map(x=>focusPositions[x.city_cn]||'top center'),textfont:{{size:11,color:'#22313b'}},
  customdata:filtered.map(x=>[x.hover]),hovertemplate:'%{{customdata[0]}}<extra></extra>',
  marker:{{size:filtered.map(x=>7+2*Math.sqrt(Math.max(0,x.winter_gale_days))),color:filtered.map(x=>x.winter_sunshine),
   colorscale:'RdYlGn',cmin:Math.min(...allData.map(x=>x.winter_sunshine)),cmax:Math.max(...allData.map(x=>x.winter_sunshine)),
  colorbar:{{title:'冬季{html.escape(SUNSHINE_LABEL)}<br>小时/日'}},opacity:.82,line:{{color:'#20313d',width:.5}},showscale:true}}}};
 const layout={{paper_bgcolor:'#f5f7fa',plot_bgcolor:'#ffffff',margin:{{l:72,r:38,t:24,b:70}},
  xaxis:{{title:'冬季不适指数（相对百分位，越右压力越大）',range:[-3,103],zeroline:false,gridcolor:'#e5e9ed'}},
  yaxis:{{title:'夏季不适指数（相对百分位，越上压力越大）',range:[-3,103],zeroline:false,gridcolor:'#e5e9ed'}},
  shapes:[{{type:'line',x0:medX,x1:medX,y0:0,y1:100,line:{{dash:'dash',color:'#677782',width:1}}}},{{type:'line',x0:0,x1:100,y0:medY,y1:medY,line:{{dash:'dash',color:'#677782',width:1}}}}]}};
 Plotly.react('chart',[trace],layout,{{responsive:true,displaylogo:false}});
}}
document.getElementById('region').addEventListener('change',draw);document.getElementById('search').addEventListener('input',draw);draw();
</script></body></html>"""
    HTML_FILE.write_text(html_doc, encoding="utf-8")


def find_chinese_font() -> FontProperties | None:
    candidates = [
        Path("C:/Windows/Fonts/msyh.ttc"), Path("C:/Windows/Fonts/msyh.ttf"),
        Path("C:/Windows/Fonts/simhei.ttf"), Path("C:/Windows/Fonts/simsun.ttc"),
    ]
    for path in candidates:
        if path.exists():
            return FontProperties(fname=str(path))
    return None


def build_png(rows: list[dict[str, Any]]) -> None:
    font = find_chinese_font()
    plt.rcParams["axes.unicode_minus"] = False
    fig, ax = plt.subplots(figsize=(15.5, 11), constrained_layout=True)
    fig.patch.set_facecolor("#f5f7fa")
    ax.set_facecolor("white")
    x = [number(row, "winter_discomfort_index") for row in rows]
    y = [number(row, "summer_discomfort_index") for row in rows]
    colors = [number(row, "winter_sunshine_hours_day_10yr_mean") for row in rows]
    gale = [max(0, number(row, "winter_wind_gt8_days_10yr_mean")) for row in rows]
    sizes = [35 + 6 * math.sqrt(v) for v in gale]
    sc = ax.scatter(x, y, c=colors, s=sizes, cmap="RdYlGn", alpha=0.82, edgecolors="#293b46", linewidths=0.5, zorder=3)
    med_x, med_y = float(np.median(x)), float(np.median(y))
    ax.axvline(med_x, color="#677782", linestyle="--", linewidth=1.1)
    ax.axhline(med_y, color="#677782", linestyle="--", linewidth=1.1)
    labels = [r for r in rows if r.get("city_cn") in FOCUS_CITIES] if len(rows) >= 10 else rows
    for row in labels:
        dx, dy = FOCUS_OFFSETS.get(row.get("city_cn", ""), (8, 8))
        ax.annotate(row["city_cn"], (number(row, "winter_discomfort_index"), number(row, "summer_discomfort_index")),
                    xytext=(dx, dy), textcoords="offset points", fontsize=8.5, fontproperties=font,
                    arrowprops={"arrowstyle": "-", "color": "#78858d", "lw": 0.5}, zorder=5)
    ax.set_xlim(-3, 103)
    ax.set_ylim(-3, 103)
    ax.set_xlabel("冬季不适指数（相对百分位；越右压力越大）", fontsize=12, fontproperties=font, labelpad=10)
    ax.set_ylabel("夏季不适指数（相对百分位；越上压力越大）", fontsize=12, fontproperties=font, labelpad=10)
    ax.grid(color="#e5e9ed", linewidth=0.7, zorder=0)
    for spine in ax.spines.values():
        spine.set_color("#c9d1d8")
    expected = len(read_csv(CITY_CATALOG)) if CITY_CATALOG.exists() else len(rows)
    title = f"中国城市气候体感压力：夏季与冬季比较（{len(rows)}/{expected}城）"
    subtitle = f"{PERIOD_LABEL}十年均值｜颜色=冬季{SUNSHINE_LABEL}（小时/日）｜点径=冬季>8m/s日数"
    fig.suptitle(title, fontsize=19, fontweight="bold", y=1.02, fontproperties=font)
    ax.set_title(subtitle, fontsize=10, color="#52616b", pad=15, fontproperties=font)
    cbar = fig.colorbar(sc, ax=ax, pad=0.025, shrink=0.87)
    cbar.set_label(f"冬季{SUNSHINE_LABEL}（小时/日；非站点实测）", fontproperties=font)
    legend_vals = [0, 10, 30]
    handles = [Line2D([0], [0], marker="o", linestyle="", color="#52616b",
                      markersize=math.sqrt(35 + 6 * math.sqrt(v)), markerfacecolor="#c5cbd0",
                      markeredgecolor="#52616b", label=f"{v}日") for v in legend_vals]
    ax.legend(handles=handles, title="冬季>8m/s大风日数", loc="upper right", frameon=True, prop=font, title_fontproperties=font)
    caveat = f"当前仅{len(rows)}/{expected}城；指数百分位只在已下载城市中计算，不代表全国比较。" if len(rows) < expected else "全样本覆盖。"
    quadrants = "四象限按样本中位数：左下两季压力相对低；左上冬轻夏重；右下夏轻冬重；右上两季压力相对高。"
    fig.text(0.01, -0.015, f"{quadrants}\n{caveat} {SOURCE_NOTE} 颜色变量为{SUNSHINE_LABEL}，不是站点日照实测。", fontsize=8.5, color="#53616b", fontproperties=font)
    fig.savefig(PNG_FILE, dpi=300, bbox_inches="tight", facecolor=fig.get_facecolor())
    plt.close(fig)


def build_report(rows: list[dict[str, Any]]) -> None:
    by_name = {row.get("city_cn"): row for row in rows}
    selected = [by_name[name] for name in sorted(FOCUS_CITIES) if name in by_name]
    def fmt(row: dict[str, Any], key: str) -> str:
        value = number(row, key)
        return "缺测" if not np.isfinite(value) else f"{value:.1f}"

    expected = len(read_csv(CITY_CATALOG)) if CITY_CATALOG.exists() else len(rows)
    lines = [
        "# 15座代表城市的气候体感对比",
        "",
        f"当前覆盖{len(rows)}/{expected}座城市。以下数值仅为已经取得完整数据的样本；未下载城市标为待获取。只要覆盖不足150城，综合指数百分位仅表示当前已下载城市间的相对位置，不能据此作全国城市排名。",
        "",
        f"以下为{PERIOD_LABEL}十年均值或十年季节均值。{SOURCE_NOTE}城市气象值不代表全市建成区实测。",
        "",
        "## 指标对照",
        "",
        f"|城市|区域|夏季指数|HI≥32小时/夏|闷热夜/夏|最长热浪天数|冬季指数|风寒≤0小时/冬|低温降水日/冬|T<0°C日/冬|湿冷大风小时/冬|最长冷期天数|冬季{SUNSHINE_LABEL}小时/日|冬季>8m/s大风日|",
        "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name in sorted(FOCUS_CITIES):
        row = by_name.get(name)
        if row is None:
            lines.append(f"|{name}|—|待下载|待下载|待下载|待下载|待下载|待下载|待下载|待下载|待下载|待下载|待下载|待下载|")
            continue
        lines.append(
            f"|{row['city_cn']}|{row.get('region','')}|{fmt(row,'summer_discomfort_index')}|"
            f"{fmt(row,'summer_hi32_hours_10yr_mean')}|{fmt(row,'summer_muggy_nights_10yr_mean')}|"
            f"{fmt(row,'summer_longest_heat_spell_days_10yr_mean')}|{fmt(row,'winter_discomfort_index')}|"
            f"{fmt(row,'winter_windchill_le0_hours_10yr_mean')}|{fmt(row,'winter_wet_cold_days_10yr_mean')}|"
            f"{fmt(row,'winter_t_lt0_days_10yr_mean')}|{fmt(row,'winter_damp_windy_cold_hours_10yr_mean')}|"
            f"{fmt(row,'winter_longest_cold_spell_days_10yr_mean')}|{fmt(row,'winter_sunshine_hours_day_10yr_mean')}|"
            f"{fmt(row,'winter_wind_gt8_days_10yr_mean')}|"
        )
    beijing = by_name.get("北京市")
    guiyang = by_name.get("贵阳市")
    chongqing = by_name.get("重庆市")
    guangzhou = by_name.get("广州市")
    lines += ["", "## 极端温度之外的实际差异", ""]
    if beijing and guiyang:
        lines.append(
            f"- 干冷与湿冷不能只按冰点日数比较：北京冬季日最低温低于0°C约{fmt(beijing,'winter_t_lt0_days_10yr_mean')}天，"
            f"风寒≤0°C约{fmt(beijing,'winter_windchill_le0_hours_10yr_mean')}小时，但低温降水约{fmt(beijing,'winter_wet_cold_days_10yr_mean')}天、"
            f"湿冷大风约{fmt(beijing,'winter_damp_windy_cold_hours_10yr_mean')}小时；贵阳低于0°C约{fmt(guiyang,'winter_t_lt0_days_10yr_mean')}天，"
            f"低温降水约{fmt(guiyang,'winter_wet_cold_days_10yr_mean')}天、湿冷大风约{fmt(guiyang,'winter_damp_windy_cold_hours_10yr_mean')}小时，"
            f"冬季{SUNSHINE_LABEL}约{fmt(guiyang,'winter_sunshine_hours_day_10yr_mean')}小时/日。北京的主要暴露是长时间冷和风寒，贵阳则更突出冷雨、潮湿大风与较弱辐射。"
        )
    if chongqing:
        lines.append(
            f"- 重庆冬季低于0°C约{fmt(chongqing,'winter_t_lt0_days_10yr_mean')}天，但低温降水约{fmt(chongqing,'winter_wet_cold_days_10yr_mean')}天，"
            f"冬季{SUNSHINE_LABEL}约{fmt(chongqing,'winter_sunshine_hours_day_10yr_mean')}小时/日；仅看冰点日会漏掉阴湿、低辐射的冷感。"
        )
    if beijing and guangzhou:
        lines.append(
            f"- 湿热也会让温度极值日数低估压力：广州HI≥32°C约{fmt(guangzhou,'summer_hi32_hours_10yr_mean')}小时/夏、"
            f"闷热夜约{fmt(guangzhou,'summer_muggy_nights_10yr_mean')}晚/夏；北京分别约{fmt(beijing,'summer_hi32_hours_10yr_mean')}小时和"
            f"{fmt(beijing,'summer_muggy_nights_10yr_mean')}晚。夜间高露点使身体散热时间减少，单看日最高气温无法显示这类差异。"
        )
    lines += ["", "## 体验差异如何读", ""]
    lines += [
        "- 单看最高气温会漏掉高湿的蒸发受限效应。比较HI≥32°C小时、露点≥20°C的湿热小时和闷热夜，可以区分短时高温与夜间仍难散热的城市。",
        "- 单看最低气温会漏掉大风造成的风寒，以及低温时降水造成的潮湿暴露。风寒指标同时含温度和风速；低温降水日要求冷空气与小时降水同时出现，湿冷大风小时还要求低温、高湿、大风共同出现。",
        f"- 个别城市的极端温度时数不高，但湿热夜、{SUNSHINE_LABEL}偏少或连续冷湿过程仍可能偏多；应对照上表原始指标，而不只看综合指数。{SUNSHINE_LABEL}不是站点日照仪实测。",
        "- 指数权重改变后的城市排序范围见 `data/weight_sensitivity.csv`。若某城的区间较宽，表示其相对位置对权重设定更敏感。",
        "",
        "## 每城观察摘要",
        "",
    ]
    if not selected:
        lines += ["当前已下载样本中没有15座关注城市的数据；待完成全国气象数据获取后再生成逐城解释。", ""]
    for row in selected:
        lines.append(f"### {row['city_cn']}")
        lines.append("")
        lines.append(
            f"夏季指数 {fmt(row,'summer_discomfort_index')}，HI≥32°C约{fmt(row,'summer_hi32_hours_10yr_mean')}小时/季，"
            f"闷热夜约{fmt(row,'summer_muggy_nights_10yr_mean')}晚/季，最长热浪约{fmt(row,'summer_longest_heat_spell_days_10yr_mean')}天；"
            f"冬季指数 {fmt(row,'winter_discomfort_index')}，风寒≤0°C约{fmt(row,'winter_windchill_le0_hours_10yr_mean')}小时/季，"
            f"低温降水日约{fmt(row,'winter_wet_cold_days_10yr_mean')}天/季，冬季{SUNSHINE_LABEL}约{fmt(row,'winter_sunshine_hours_day_10yr_mean')}小时/日。"
        )
        lines.append("")
    CITY_REPORT.write_text("\n".join(lines), encoding="utf-8")


def main() -> int:
    global SOURCE_NOTE, PERIOD_LABEL, SUNSHINE_LABEL
    parser = argparse.ArgumentParser(description="生成夏冬体感不适指数散点图和代表城市说明")
    parser.add_argument("--metrics-file", type=Path, default=METRICS, help="原始城市气象指标CSV")
    parser.add_argument("--period-label", default="2016—2025", help="图表和报告显示的统计周期")
    parser.add_argument("--source-note", default=SOURCE_NOTE, help="图表和报告中的数据源及空间口径说明")
    parser.add_argument("--sunshine-label", default="模型日照时数", help="颜色编码变量名称")
    args = parser.parse_args()
    metrics_file = args.metrics_file if args.metrics_file.is_absolute() else ROOT / args.metrics_file
    SOURCE_NOTE = args.source_note
    PERIOD_LABEL = args.period_label
    SUNSHINE_LABEL = args.sunshine_label
    if not metrics_file.exists():
        print(f"找不到城市指标表：{metrics_file}", file=sys.stderr)
        return 2
    rows = read_csv(metrics_file)
    indexed, sensitivity = make_index_rows(rows)
    write_csv(INDEX_FILE, indexed)
    write_csv(SENSITIVITY_FILE, sensitivity)
    build_html(indexed)
    build_png(indexed)
    build_report(indexed)
    expected = len(read_csv(CITY_CATALOG)) if CITY_CATALOG.exists() else len(indexed)
    print(f"有效城市：{len(indexed)}/{expected}；交互预览：{HTML_FILE}；静态图：{PNG_FILE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
