# 中国城市气候体感研究（2016—2025）

本项目比较中国大陆150个代表城市的室外气候体感压力，覆盖东北、华北、华东、华中、华南、西南和西北，以及沿海、盆地、高原、寒地、干旱区和不同海拔。它是气候比较工具，不是经济发展、综合竞争力或官方宜居城市排名。

## 数据方案

- 全国完整十年主序列：NASA POWER Hourly API，获取2016—2025逐小时温度、相对湿度、露点、10米风、降水和短波辐射。气象变量来自MERRA-2约0.5°×0.625°源网格，太阳辐射来自CERES/POWER约1°源网格；150城各取城市中心单点，不能代表建成区平均。
- 中国数据交叉核对：国家青藏高原科学数据中心的CMFD 2.0，0.1°、3小时、数据截至2024年。比较2016、2020、2024年夏季和冬季月份，覆盖150城；样本序列、下载清单和逐城误差统计保存在 `data/tpdc_cmfd/`。CMFD融合ERA5背景场与站点观测，因此不是完全独立的站点验证。
- NASA与CMFD完成658,800条共同3小时记录配对。气温相关较高但存在约+0.55°C（夏季）、+0.85°C（冬季）的CMFD偏差；风速相关较弱，约为0.49和0.57。逐城误差见验证表，产品间差异不能解释成站点精度。
- 原先尝试的Open-Meteo ERA5-Seamless只取得4城五点部分序列，保留在 `data/city_metrics_2016_2025.csv` 和 `data/grid_sample_metrics.csv`，不并入全国主分析。

NASA POWER逐小时序列以UTC下载后固定加8小时转为北京时间。NASA POWER没有站点日照时数；图中颜色使用“短波亮时代理”：小时全球短波辐射≥120Wh/m²时记作1小时。它不是日照仪实测，也不等同WMO直射日照指标。

## 主要结果文件

- `data/cities_seed.csv`：150城样本、区域、地形标签和选择理由。
- `data/cities.csv`：城市坐标、坐标来源、匹配状态和海拔信息。
- `data/nasa_power_hourly/`：150城逐小时NASA POWER原始CSV。
- `data/nasa_power_city_metrics_2016_2025.csv`：城市十年及季节平均原始气候指标。
- `data/nasa_power_point_metrics_2016_2025.csv`：每城中心源格点指标。
- `data/city_indices_2016_2025.csv`：夏季、冬季不适指数和各分项百分位。
- `data/weight_sensitivity.csv`：替代权重下的指数和排名变化区间。
- `data/city_download_status_nasa_power.csv`、`data/nasa_power_download_manifest.json`：逐城覆盖、下载状态、来源和参数。
- `data/validation_status.csv`：主数据、国内格点、候选CMA产品和站点资料的取得状态与代表性限制。
- `data/tpdc_cmfd/cmfd_3hourly_seasonal_sample_2016_2020_2024.csv.gz`：CMFD 2.0城市3小时抽样原始值。
- `data/tpdc_cmfd/cmfd_nasa_validation_by_city.csv`、`cmfd_nasa_validation_summary.csv`：NASA与CMFD共同时间点的偏差、RMSE和相关系数。
- `outputs/scatter_interactive.html`：可筛选区域、搜索城市、悬停看指标的交互散点图。
- `outputs/scatter_static.png`：高清静态散点图。
- `outputs/representative_15_cities.md`：北京、上海、广州、深圳、杭州、青岛、昆明、大理、贵阳、成都、重庆、海口、哈尔滨、乌鲁木齐和拉萨对比。

## 综合指数

各项指标先在150城样本中转为0—100中秩百分位，再计算两个等权平均指数：

- 夏季不适指数：HI≥32°C小时暴露、闷热夜数、最长热浪持续日数的百分位均值。
- 冬季不适指数：风寒≤0°C小时、低温降水日数、最长寒冷持续日数的百分位均值。

指数越高表示该城市在本样本中相对不适更突出，不是绝对人体舒适度标准。其他温度阈值、湿冷、大风、降水和辐射指标保留在原始表与悬停内容中，不重复叠加到综合指数。

## 复现

需要Python 3.10+。安装 `requirements.txt` 中的依赖后，可运行：

```powershell
python .\src\fetch_nasa_power.py --resume --delay-seconds 1.5
python .\src\recompute_nasa_power_metrics.py
python .\src\fetch_tpdc_cmfd_validation.py --years 2016 2020 2024 --workers 3 --resume
python .\src\compare_cmfd_nasa.py
python .\src\build_visuals.py --metrics-file .\data\nasa_power_city_metrics_2016_2025.csv --source-note "NASA POWER：气象变量MERRA-2约0.5°×0.625°；辐射CERES约1°；每城中心单点。" --sunshine-label "短波亮时代理"
```

`recompute_nasa_power_metrics.py`只读本地原始小时文件，不发起网络请求。交互图通过Plotly CDN加载绘图库，首次打开需要网络；PNG可离线查看。

## 研究限制

NASA POWER分辨率不足以解析城市内部微气候，单中心点不能替代建成区多网格平均。CMFD仅用于2016、2020、2024年冬夏月份抽样，不覆盖2025年，也只有3小时频率。NASA短波亮时是日照代理。10米风按1/7幂律换算到约1.5米后计算风寒，城市粗糙度和街谷效应未知。室内供暖、建筑保温、空调、绿荫、直射太阳、衣着和个体差异不从气象数据推断。详细指标、权重、来源和处理口径见 `METHODOLOGY.md`、`DATA_SOURCES.md` 与 `DATA_DICTIONARY.md`。
