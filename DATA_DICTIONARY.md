# 数据字段说明

全国主分析输出为 `data/nasa_power_city_metrics_2016_2025.csv`（150城单中心粗网格指标）和 `data/nasa_power_point_metrics_2016_2025.csv`；`data/nasa_power_hourly/`保存逐城逐小时NASA POWER源CSV。`data/city_metrics_2016_2025.csv`及`data/grid_sample_metrics.csv`是Open-Meteo ERA5-Seamless仅4城、每城5点的部分下载，不进入全国指数。NASA下载状态和调用参数见 `data/city_download_status_nasa_power.csv` 与 `data/nasa_power_download_manifest.json`。绝大多数逐年字段是2016—2025十年均值，列名以 `_10yr_mean` 结尾；季节中的“年”均值按每个夏季或DJF冬季计算。

各数据源的当前取得状态和未完成验证项见 `data/validation_status.csv`；本项目没有取得中国气象局历史站点逐小时原始资料。

中国格点抽样验证的逐3小时记录保存在 `data/tpdc_cmfd/cmfd_3hourly_seasonal_sample_2016_2020_2024.csv.gz`，下载月份、文件目录与数据单位见同目录的 `cmfd_validation_manifest.json`、`cmfd_3hr_product_catalog.json`。NASA与CMFD逐城偏差、RMSE和相关系数见 `cmfd_nasa_validation_by_city.csv`，季节汇总见 `cmfd_nasa_validation_summary.csv`。CMFD抽样不是完整十年产品，也不是站点观测。

## 地理与样本字段

|字段|含义|
|---|---|
|`city_cn`、`province`、`region`|城市、省级单位和七大区域|
|`city_role`、`terrain_tags`、`selection_reason`|城市层级、地形标签和样本代表性理由|
|`latitude`、`longitude`|WGS84城市中心点；NASA主序列以此定位单个源网格，CMFD验证取最近网格周边3×3有效网格平均|
|`coordinate_source`、`coordinate_status`|坐标地名来源和省份匹配状态|
|`geonames_id`、`osm_type`、`osm_id`|GeoNames或OSM对象标识，依实际坐标来源填写|
|`sample_grid_count`、`sample_grid_valid_count`|NASA主序列为1个粗源格点；Open-Meteo部分数据为中心及邻点。以具体数据来源和清单为准|
|`city_coverage_min`|该城市完整年度和冬夏季、全部十年的最低有效时段比例|

## CMFD 2.0抽样序列

`data/tpdc_cmfd/cmfd_3hourly_seasonal_sample_2016_2020_2024.csv.gz`一行表示一城在一个CMFD 3小时时刻的3×3邻近格平均值。仅含2016、2020、2024年冬夏季月份，用于对照NASA POWER相同北京时间的原始变量及派生HI/风寒，不是完整十年序列。

|字段|含义与单位|
|---|---|
|`city_id`、`city_cn`、`province`、`region`|城市序号、名称、省份和区域|
|`latitude`、`longitude`|城市中心WGS84坐标|
|`time_utc`、`time_beijing`|源产品UTC时刻与UTC+8北京时间|
|`period_year`、`season`|季节标签；12月归入次年DJF冬季|
|`temperature_2m_c`|CMFD温度格点均值，由K换算为°C|
|`relative_humidity_2m_pct`|相对湿度，百分比|
|`wind_speed_10m_ms`|10米风速，m/s|
|`precipitation_source_value`、`precipitation_source_unit`|原始降水通量及单位；当前单位kg m⁻² s⁻¹，交叉比较时乘3600换算为mm/h|
|`shortwave_radiation_source_value`、`shortwave_source_unit`|原始向下短波辐射及单位；当前单位W m⁻²|

## 城市气象指标

计数是按指定季节/日历年累计后再求十年均值；日均能量字段是季节或年度总量除以相应天数。

### 夏季与全年热暴露

|列名中的指标|单位|口径|
|---|---|---|
|`hi32_hours`、`hi35_hours`|小时/年或小时/夏|热指数达到32°C、35°C的小时数；同时保留日历年和夏季字段|
|`hi32_days`、`hi35_days`|天/年或天/夏|当天至少一小时达到相应HI阈值|
|`humid_hot_hours`|小时/夏|HI≥32°C且露点≥20°C同时出现|
|`muggy_nights`|晚/夏|20:00—次日07:59之间至少4小时HI≥26.7°C且露点≥20°C|
|`tmin22_nights`、`tmin25_nights`|晚/夏|日最低气温≥22°C、≥25°C|
|`longest_heat_spell_days`|天/夏|日最高HI≥32°C的最长连续日数|
|`rh_mean_pct`、`dewpoint_mean_c`|% / °C|季节平均相对湿度和露点温度|

### 冬季寒冷与湿冷

|列名中的指标|单位|口径|
|---|---|---|
|`t_lt0_hours`、`t_lt5_hours`、`t_lt10_hours`|小时/冬|气温分别低于0°C、−5°C、−10°C|
|`t_lt0_days`、`t_lt5_days`、`t_lt10_days`|天/冬|当天至少一小时低于相应气温阈值|
|`windchill_le0_hours`、`windchill_le_minus10_hours`|小时/冬|风寒温度≤0°C、≤−10°C|
|`windchill_below0_degree_hours`|°C·小时/冬|每小时 `max(0, −风寒温度)` 的和|
|`mean_daily_min_windchill_c`|°C/冬|冬季每天最低风寒温度的季节平均|
|`min_windchill_c`|°C/冬|该冬季最低逐小时风寒温度；城市表取十个冬季逐年极小值的平均|
|`wet_cold_days`|天/冬|一天至少6小时气温≤8°C且小时降水≥0.1mm|
|`damp_windy_cold_hours`|小时/冬|气温≤5°C、相对湿度≥80%、风速≥3m/s同时成立|
|`longest_cold_spell_days`|天/冬|日最低气温<0°C的最长连续日数|

### 风、降水与日照

|列名中的指标|单位|口径|
|---|---|---|
|`wind_mean_ms`|m/s|指定日历年/季节的10米风速平均值|
|`wind_gt5_hours`、`wind_gt8_hours`|小时/年或季|10米风速>5m/s、>8m/s小时数|
|`wind_gt5_days`、`wind_gt8_days`|天/冬；夏季另有>8m/s天数|当天至少一小时超过相应风速阈值|
|`mean_wind_direction_deg`|°|按风速加权的圆均值气象来向，0°北、90°东|
|`precip_mm`|mm/年或季|API逐小时降水量累计，含雨和雪的水当量|
|`solar_kwh_m2_day`|kWh/m²/日|由逐小时平均短波辐射积分得到的日均能量|
|`sunshine_hours_day`|小时/日|短波亮时代理：每小时全天空地表向下短波辐射≥120Wh/m²计1小时；不是气象站日照实测，也不是直射日照阈值|
|`low_sunshine_days_lt1h`|天/年或季|短波亮时代理<1小时/日；阈值为本研究设定|
|`longest_low_sunshine_spell_days`|天|连续低日照日的最长日数|
|`low_solar_days_lt2kwh`|天/季|每日短波辐射总量<2kWh/m²；太阳能量代理阈值|
|`longest_low_solar_spell_days`|天|连续低辐射代理日的最长日数|

指标名前缀 `annual_`、`summer_`、`winter_`分别表示日历年、6—8月、DJF冬季。冬季编号按1—2月所在年份，冬季2016包含2015年12月。方向、比例与缺测规则见 `METHODOLOGY.md`。

## 逐年值、完整性和综合指数

- NASA POWER逐城点表和城市表中的 `annual_*_annual_values`、`summer_*_annual_values`、`winter_*_annual_values` 为JSON数组，固定对应2016—2025；某年未达到99%有效小时则该位置为 `null`。
- 城市表的 `*_grid_mean_annual_values` 按相同年份对齐汇总源点序列；NASA POWER每城只有一个中心源点，所以该数组等于中心点值。仅早期Open-Meteo部分数据包含五邻点，不能把该口径套用到NASA主序列。
- `coverage_annual_2016`、`coverage_summer_2016`、`coverage_winter_2016`等字段给出逐年、逐季有效小时占比；NASA主序列的城市表取单中心点覆盖率。
- 城市指数表的六个 `*_percentile` 字段为单项样本内百分位，`summer_discomfort_index`与`winter_discomfort_index`为各自三域等权均值；值越高表示相对不适越突出。
- `weight_sensitivity.csv`列出等权与两个替代权重场景下的指数和排名区间。

CSV采用UTF-8 with BOM，便于中文表格软件打开。数值单位以指标字典为准，缺值保持空白；逐年JSON中缺值为`null`。
