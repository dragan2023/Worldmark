# 高德 Map CLI 与 AI Skill 研发质检指南

> **适用对象**：IP 地标旅游应用（Worldmark）后端、前端、移动端研发工程师及数据运营质检人员。  
> **核心目标**：规范使用高德开放平台 CLI（`@amap-lbs/amap-gui`）进行地标坐标与行程路线抽检，并结合高德 Skill Zone 提升 AI 辅助编程的准确性与安全性。

---

## 一、安全红线（必读）

1. **严禁明文入库**：`AMAP_KEY`、`AMAP_SECURITY_KEY`（即 `AMAP_JS_SECURITY_CODE`）、`AMAP_WEB_SERVICE_API_KEY` 等密钥**严禁**写入代码、模板、前端 JS、测试夹具或提交至 Git 仓库。
2. **安全代理优先**：Web 端高德 JS API 2.0 必须通过后端 `/_AMapService` 代理注入 `jscode`，前端仅配置 `serviceHost`，绝不在浏览器端暴露安全密钥。
3. **环境变量隔离**：本地运行 CLI 时仅在当前终端会话中注入临时环境变量，不在脚本或文档中保存真实密钥值。

---

## 二、高德开放平台 CLI（`@amap-lbs/amap-gui`）安装与配置

### 1. 前置条件

- Node.js >= 18.0（可通过 `node -v` 检查）
- 已申请高德开放平台「Web端（JS API）」Key 与对应安全密钥（Security Key）

### 2. 全局安装

```bash
npm install -g @amap-lbs/amap-gui
```

安装完成后可通过以下命令确认可用性：

```bash
amap-gui --help
```

### 3. 配置环境变量

在启动 CLI 抽检前，在当前终端会话设置 `AMAP_KEY` 与 `AMAP_SECURITY_KEY`（请替换为实际申请的密钥，勿留存到项目文件）：

**Windows PowerShell（`pwsh`）：**

```powershell
$env:AMAP_KEY = "<你的高德Web端JS_Key>"
$env:AMAP_SECURITY_KEY = "<你的高德安全密钥>"
```

**macOS / Linux（`bash` / `zsh`）：**

```bash
export AMAP_KEY="<你的高德Web端JS_Key>"
export AMAP_SECURITY_KEY="<你的高德安全密钥>"
```

---

## 三、地标与行程质量抽检实战

### 1. `mapState`：核验地图状态与底图渲染

用于验证当前 Key、安全密钥及中心点/缩放级别在标准高德底图上的状态是否正常：

```bash
amap-gui mapState --center "116.397428,39.90923" --zoom 14
```

**质检要点**：
- 确认返回状态正常，无 `INVALID_USER_KEY` 或 `INVALID_USER_SCODE` 报错。
- 抽检境内地标时，对比本项目 `locations` 表中的 `gcj02_longitude, gcj02_latitude`，确认落点与高德底图建筑/街区吻合，无 100~700 米的 WGS-84/GCJ-02 混用偏移。

### 2. `searchPOI`：抽检新入库地标坐标与行政区编码

当批量导入或 AI 投稿新入库地标后，使用 `searchPOI` 抽检库内 `gcj02_latitude / gcj02_longitude`、`adcode` 与 `amap_poi_id` 的准确性：

```bash
# 按关键词与城市抽检 POI
amap-gui searchPOI --keywords "故宫博物院" --city "北京"

# 抽检特定区域（如取景地周边餐饮/地铁）
amap-gui searchPOI --keywords "东直门地铁站" --city "北京"
```

**质检要点**：
- 核对返回的 `id`（对应 `locations.amap_poi_id`）、`adcode`（对应 `locations.adcode`）与 GCJ-02 经纬度。
- 若库内 `country_code` 属于 `CN/HK/TW/MO` 但缺少 `gcj02_*`，应先执行幂等回填脚本：
  ```bash
  python -m app.scripts.backfill_gcj02_coordinates
  ```
- 若发现库内地址与高德 POI 偏差较大，检查 `app/services/geocoding.py` 的 `geocode_with_gcj02()` 返回结果。

### 3. `route`：抽检多日行程动线与道路折线

在排查行程页面（`/itineraries/{id}`）路网折线或导航耗时异常时，使用 `route` 抽检同日相邻站点的实际路径：

```bash
# 步行路线抽检（origin/destination 为 GCJ-02 坐标：经度,纬度）
amap-gui route --mode walking --origin "116.397428,39.90923" --destination "116.403963,39.915119"

# 驾车路线抽检
amap-gui route --mode driving --origin "116.397428,39.90923" --destination "116.481488,39.990464"
```

**质检要点**：
- 核对距离（米）与耗时（秒）是否与前端 `itinerary-map.js` 展示一致。
- 确认同日相邻站点在 `app/web/itineraries.py` 中生成的 `segments[].polyline` 遵循 GCJ-02 坐标系且方向正确；若跨海或超远距离无法规划，确认前端是否优雅降级为连接线而非报错中断。

---

## 四、AI 编程结合高德 Skill Zone 提效指南

在结合 AI 编程助手（如 Antigravity / Cursor / Claude Code）开发高德地图相关功能时，建议引入高德官方 Skill Zone 中的三类能力，减少过时 API 幻觉与合规风险：

### 1. `amap-jsapi-skill`（Web 前端与 Loca 2.0 可视化）

- **核心价值**：约束 AI 严格生成 **JS API 2.0** 与 **Loca 2.0** 规范代码，避免混用已废弃的 1.4.x 写法（如旧版 `AMap.MarkerClusterer` 与新版 `AMap.MarkerCluster` 插件差异）。
- **本项目落地规范**：
  - 加载器统一走 `app/static/js/amap-loader.js`（注入 `window._AMapSecurityConfig.serviceHost = origin + '/_AMapService'`）。
  - 作品跨城巡礼可视化使用 `Loca.PulseLinkLayer` + `Loca.ScatterLayer`（见 `app/static/js/work-loca-map.js`），并保留普通 `AMap.Polyline` 降级分支。
  - **合规审图红线**：严禁隐藏 `.amap-logo` 与 `.amap-copyright`；境外地标严禁回退 OSM，统一切换至 `app/static/js/tianditu-layer.js`（自然资源部天地图 WMTS）。

### 2. `amap-lbs-skill`（Web 服务 API、缓存守卫与空间计算）

- **核心价值**：提供高德 `v3` / `v5` REST 接口精确字段结构（如 `v5/direction/*`、`v3/distance`、`v3/staticmap`、`v3/weather/weatherInfo`、`v3/assistant/inputtips`、`v3/geocode/regeo`、`v5/place/around`），避免 AI 编造响应字段名。
- **本项目落地规范**：
  - 所有高频外部调用必须经过 `AmapCacheStore`（`app/services/amap_cache.py`）落库 `amap_api_cache` 表，保护个人认证开发者配额（如周边 POI 7 天、天气 3 小时、路径/测距 30 天、行政区 30 天）。
  - 静态路线图通过 `StaticMapService` 按内容哈希落盘 `uploads/static_maps/{hash}.png` 复用，避免重复消耗 `v3/staticmap` 配额。

### 3. 个人地图 Skill 与 AI 空间工具链（MCP / Function Calling）

- **核心价值**：打通「大模型行程规划 → 真实空间校验 → 手机高德 App 一键导航」链路。
- **本项目落地规范**：
  - `app/services/amap_agent_tools.py` 暴露标准 `AMAP_OPENAI_TOOLS`（`amap_geocode`、`amap_regeo`、`amap_search_poi`、`amap_search_around`、`amap_route_distance`、`amap_weather`、`amap_district`）及 `AmapAgentToolkit`，供大模型实时核验地点真实性与距离，降低地理幻觉。
  - 通过 `/api/v1/lbs/itineraries/{id}/share-qr` 生成高德多点导航链接与 SVG 二维码，让用户在 Web 端扫码直接唤起手机高德 App 逐站巡礼。

---

## 五、日常研发与上线前自检清单

1. **缓存命中核验**：连续请求两次 `/api/v1/lbs/weather?city=北京` 或 `/api/v1/lbs/inputtips?keywords=故宫`，确认第二次命中 `amap_api_cache` 表且不触发外部 HTTP 请求。
2. **密钥泄露扫描**：确认页面 HTML（`/maps/*`、`/itineraries/*`、`/works/*`）中 `#map-runtime-config` 仅含 `amap_js_key`，**绝不包含** `amap_js_security_code`。
3. **底图合规扫描**：确认页面 HTML 与 JS 中不包含默认 OpenStreetMap 瓦片域名或 `OpenStreetMap contributors` 硬编码版权字样。
4. **语法与类型门禁**：
   - JS 语法检查：`node --check app/static/js/*.js`
   - 移动端类型检查：`cd mobile && npm run typecheck`
   - 后端自动化测试：`python -m pytest tests/test_amap_tianditu_phase1.py tests/test_amap_phase2_to_phase4.py -v`
