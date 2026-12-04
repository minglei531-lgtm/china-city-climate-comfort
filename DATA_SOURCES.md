# 数据来源与取舍

## 主分析：NASA POWER Hourly，2016—2025

主序列使用 [NASA POWER Hourly API](https://power.larc.nasa.gov/docs/services/api/temporal/hourly/) 的逐小时UTC数据，字段包括2米气温、相对湿度、露点、10米风速/风向、校正降水和全天空地表向下短波辐射。API文档说明逐小时值为小时平均，UTC数据从2001年开始，降水单位为mm/hour；本项目将时间统一加8小时转为北京时间。

POWER保留源产品空间分辨率：气象变量为MERRA-2约0.5°×0.625°，辐射变量为CERES/POWER太阳参数约1°。API返回的是源格点代表值，不是建成区平均。每城使用 `data/cities.csv` 城市中心坐标请求单点，避免把一个粗格点伪装成多个独立邻点；这使本研究适合比较大尺度气候差异，但不能解析城市热岛、局地风道、海陆风或城市内部地形差异。

POWER没有与Open-Meteo `sunshine_duration`完全对应的实测日照时数。本项目将每小时 `ALLSKY_SFC_SW_DWN` ≥120Wh/m²计为1小时“短波亮时代理”，用于颜色展示和辅助低辐射指标；它是全球短波辐射代理，既不是气象站日照仪实测，也不等同WMO直射日照阈值。

原先尝试的Open-Meteo ERA5-Seamless主分析接口返回HTTP 429、小时额度为0，只有4城五点序列成功。该部分保留在 `data/city_metrics_2016_2025.csv` 和 `data/grid_sample_metrics.csv`，用于复现接口限额与部分样本；全国150城结果改以已下载的NASA POWER完整序列为主，Open-Meteo四城数据不混入主指数。

NASA POWER逐城小时CSV保存在 `data/nasa_power_hourly/`；派生结果、原始点指标、缺测/失败状态和参数保存在 `data/nasa_power_*`。重新获取可运行 `python .\\src\\fetch_nasa_power.py --resume`。

## 中国资料源核查

| 数据源 | 官方目录记录 | 本研究用途与限制 |
|---|---|---|
| 中国气象局全球大气再分析 CMA-RA V1.5 | 10公里、逐小时，目录记录1979-01-01至2024-12-31；变量说明含温度、比湿、相对湿度、风分量、地面气压；普通注册用户可访问。 | 适合2016—2024重叠期做中国区域独立对照；目录没有2025年，且公开说明中未确认本研究所需全部近地面降水和短波辐射字段，因此不与主序列拼接。 |
| 中国气象局 CLDAS-V2.0 实时/近实时产品 | 0.0625°、逐小时，覆盖亚洲，目录起始2017-01-19；含2米气温、比湿、10米风、降水、短波辐射等；普通注册用户可访问。 | 是很有价值的国内高分辨率格点对照，能覆盖2017年以后，但缺2016年。产品描述给出基于国家级自动站的评估误差；需先取得历史归档文件并核对变量、版本、时区和可用性。 |
| 中国区域地面气象要素驱动数据集 CMFD 2.0 | [国家青藏高原科学数据中心数据页](https://data.tpdc.ac.cn/zh-hans/data/e60dfd96-5fd8-493f-beae-e8e5d24dece4)开放逐3小时、0.1°、1951—2024文件；变量包括温度、比湿/相对湿度、风、降水及辐射。 | 已确认可通过数据页提供的公开免登录文件下载接口获取，已取得2016、2020、2024年冬夏18/18个代表月份；逐城对照结果见 `data/tpdc_cmfd/cmfd_nasa_validation_by_city.csv`。下载清单见 `data/tpdc_cmfd/cmfd_validation_manifest.json`。每城取中心最近格点的3×3有效值均值，最终会与NASA相同北京时间样本比较温度、湿度、风、降水、短波及派生热指数/风寒。它不是完整2016—2024逐小时验证，且产品融合ERA5与站点观测，并非完全独立观测。 |
| 中国气象局地面站观测 | 站点资料提供温度、湿度、风、降水等；历史资料检索和下载需遵守中国气象数据网账户及数据产品权限。 | 推荐按各区域抽样站开展观测验证，同时记录站点迁移、缺测、周边环境和站址代表性。当前没有把需要实名注册或授权的数据称为已下载，也不据此声称已完成站点验证。 |

## 城市坐标

`data/cities.csv`的中心坐标优先使用Open-Meteo Geocoding API返回的GeoNames聚居地坐标；少数该接口未命中的城市使用OpenStreetMap Nominatim补充。表内记录地名服务、查询词、GeoNames ID或OSM对象ID及匹配状态。坐标用于定位城市中心邻域，不表示建成区边界或行政区几何中心；若数据源只提供行政边界质心，需结合坐标来源字段解读。

### 资料链接

- [中国气象局 CMA-RA V1.5 产品目录](https://k.data.cma.cn/mekb/?dataCode=F.0049.0008.R001&r=data%2Fdetail)
- [中国气象局 CLDAS-V2.0 实时产品目录](https://k.data.cma.cn/mekb/?dataCode=NAFP_CLDAS2.0_RT&r=data%2Fdetail)
- [中国气象局地面气象观测数据目录](https://k.data.cma.cn/mekb/?dataCode=A.0012.0001.S011&r=data%2Fdetail)
- [国家青藏高原科学数据中心 CMFD 2.0 数据页](https://data.tpdc.ac.cn/zh-hans/data/e60dfd96-5fd8-493f-beae-e8e5d24dece4)
- [清华大学 CMFD 2.0 发布说明](https://www.dess.tsinghua.edu.cn/en/info/1226/2766.htm)
- [NASA POWER Hourly API 文档](https://power.larc.nasa.gov/docs/services/api/temporal/hourly/)
- [NASA POWER 数据服务空间分辨率说明](https://power.larc.nasa.gov/docs/services/)
- [美国国家气象局风寒指数公式与适用范围](https://www.weather.gov/safety/cold-faqs)
- [美国国家气象局风寒指数的人体高度风速说明](https://www.weather.gov/ffc/wci)
- [Open-Meteo历史天气API](https://open-meteo.com/en/docs/historical-weather-api)
- [Open-Meteo API价格与调用规则](https://open-meteo.com/en/pricing)
- [CMFD 2.0 数据 DOI](https://doi.org/10.11888/Atmos.tpdc.302088)
- [Open-Meteo Geocoding API](https://open-meteo.com/en/docs/geocoding-api)
- [OpenStreetMap Nominatim 使用与署名说明](https://operations.osmfoundation.org/policies/nominatim/)
- [OpenStreetMap 版权与署名](https://www.openstreetmap.org/copyright)

## 抽样验证状态

CMFD 2.0验证抽样的原始3小时序列、下载目录清单、来源单位及逐城对照结果保存在 `data/tpdc_cmfd/`；18/18个月下载成功。抽样年份是2016、2020和2024，每年包含完整夏季6—8月及对应冬季12—2月月份。每城CMFD值为中心附近3×3格平均，NASA POWER仍是单格点粗分辨率源；比较对象按源产品UTC月份和三小时刻点匹配，两个产品的时空分辨率和时间平均定义仍有差异。中国气象局站点历史数据未取得，本项目不声称已完成站点观测验证。658,800条共同记录的汇总显示：夏季CMFD−NASA气温偏差+0.55°C、RMSE 2.59°C、r=0.91；冬季+0.85°C、RMSE 3.31°C、r=0.95。风速差异更大且同步相关较弱：夏季偏差−1.03m/s、RMSE 1.92m/s、r=0.49；冬季偏差−1.46m/s、RMSE 2.29m/s、r=0.57。这些是两种格点产品的差异，不是站点精度结论。
