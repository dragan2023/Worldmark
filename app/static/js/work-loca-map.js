/* 作品专题页跨城巡礼地图：
 * - 全境内地标且已配置高德 JS Key：高德 JS API 2.0 + Loca 2.0 脉冲飞线（PulseLinkLayer）+ 呼吸散点（ScatterLayer）
 * - Loca 2.0 加载或初始化失败时：优雅降级为高德普通折线（AMap.Polyline）
 * - 含境外地标或未启用高德时：走国家天地图合规底图（绝不使用 OSM 瓦片）
 */
(function () {
  "use strict";

  var CHINA_REGION_CODES = new Set(["CN", "HK", "TW", "MO"]);
  var locaLoadPromise = null;

  function readJsonScript(id) {
    var el = document.getElementById(id);
    if (!el) return null;
    try {
      return JSON.parse(el.textContent || "null");
    } catch (_) {
      return null;
    }
  }

  function isChinaPoint(pt) {
    if (!pt || !pt.country_code) return false;
    return CHINA_REGION_CODES.has(String(pt.country_code).trim().toUpperCase());
  }

  function getGcjCoord(pt) {
    var lng = pt.gcj02_lng !== null && pt.gcj02_lng !== undefined ? pt.gcj02_lng : pt.lng;
    var lat = pt.gcj02_lat !== null && pt.gcj02_lat !== undefined ? pt.gcj02_lat : pt.lat;
    if (typeof lng !== "number" || typeof lat !== "number") return null;
    return [lng, lat];
  }

  function loadLocaScript(jsKey) {
    if (window.Loca) return Promise.resolve(window.Loca);
    if (locaLoadPromise) return locaLoadPromise;

    locaLoadPromise = new Promise(function (resolve, reject) {
      var script = document.createElement("script");
      var settled = false;
      var timer = window.setTimeout(function () {
        if (settled) return;
        settled = true;
        script.remove();
        locaLoadPromise = null;
        reject(new Error("Loca 2.0 脚本加载超时"));
      }, 15000);

      script.src = "https://webapi.amap.com/loca?v=2.0.0&key=" + encodeURIComponent(jsKey);
      script.async = true;
      script.defer = true;
      script.onload = function () {
        if (settled) return;
        settled = true;
        window.clearTimeout(timer);
        if (window.Loca) {
          resolve(window.Loca);
        } else {
          locaLoadPromise = null;
          reject(new Error("window.Loca 不可用"));
        }
      };
      script.onerror = function () {
        if (settled) return;
        settled = true;
        window.clearTimeout(timer);
        script.remove();
        locaLoadPromise = null;
        reject(new Error("Loca 2.0 脚本加载失败"));
      };
      document.head.appendChild(script);
    });

    return locaLoadPromise;
  }

  function buildGeoJsonData(points) {
    var scatterFeatures = [];
    var linkFeatures = [];
    var coords = [];

    points.forEach(function (pt) {
      var c = getGcjCoord(pt);
      if (!c) return;
      coords.push({ pt: pt, coord: c });
      scatterFeatures.push({
        type: "Feature",
        properties: {
          name: pt.name,
          city: pt.city_name || "",
          detail_url: pt.detail_url
        },
        geometry: {
          type: "Point",
          coordinates: c
        }
      });
    });

    for (var i = 0; i < coords.length - 1; i++) {
      var from = coords[i];
      var to = coords[i + 1];
      if (from.coord[0] === to.coord[0] && from.coord[1] === to.coord[1]) continue;
      linkFeatures.push({
        type: "Feature",
        properties: {
          from: from.pt.name,
          to: to.pt.name
        },
        geometry: {
          type: "LineString",
          coordinates: [from.coord, to.coord]
        }
      });
    }

    return {
      coords: coords,
      scatter: { type: "FeatureCollection", features: scatterFeatures },
      links: { type: "FeatureCollection", features: linkFeatures }
    };
  }

  function addAmapMarkers(AMap, map, coordPairs) {
    var markers = [];
    coordPairs.forEach(function (entry, idx) {
      var pt = entry.pt;
      var marker = new AMap.Marker({
        position: entry.coord,
        title: pt.name,
        label: {
          content: "<div class=\"work-map-pin-label\">" + (idx + 1) + ". " + escapeHtml(pt.name) + "</div>",
          offset: new AMap.Pixel(0, -8),
          direction: "top"
        }
      });
      marker.on("click", function () {
        if (pt.detail_url) {
          window.location.href = pt.detail_url;
        }
      });
      markers.push(marker);
    });
    if (markers.length) {
      map.add(markers);
      map.setFitView(markers, false, [48, 48, 48, 48]);
    }
  }

  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function renderAmapLoca(container, badgeEl, attrEl, config, points) {
    return window.WorldmarkAmap.load(config).then(function (AMap) {
      var geo = buildGeoJsonData(points);
      if (geo.coords.length < 2) return;

      var mapOpts = {
        zoom: 5,
        center: geo.coords[0].coord,
        viewMode: "3D",
        pitch: 36
      };
      if (config.amap_custom_style) {
        mapOpts.mapStyle = "amap://styles/" + config.amap_custom_style;
      }

      container.innerHTML = "";
      var map = new AMap.Map(container, mapOpts);
      addAmapMarkers(AMap, map, geo.coords);
      if (attrEl) attrEl.textContent = "地图审图与底图服务：高德地图开放平台（GCJ-02）";

      return loadLocaScript(config.amap_js_key)
        .then(function (Loca) {
          var loca = new Loca.Container({ map: map });

          if (geo.links.features.length && typeof Loca.PulseLinkLayer === "function") {
            var linkSource = new Loca.GeoJSONSource({ data: geo.links });
            var pulseLink = new Loca.PulseLinkLayer({
              zIndex: 110,
              opacity: 0.95,
              visible: true,
              depth: true
            });
            pulseLink.setSource(linkSource);
            pulseLink.setStyle({
              unit: "meter",
              dash: [4000, 0, 4000, 0],
              lineWidth: function () { return [4, 2]; },
              height: function (index, feat) {
                var p = feat && feat.coordinates ? feat.coordinates : [];
                if (p.length >= 2) {
                  var dx = p[0][0] - p[1][0];
                  var dy = p[0][1] - p[1][1];
                  return Math.min(Math.max(Math.sqrt(dx * dx + dy * dy) * 35000, 40000), 600000);
                }
                return 120000;
              },
              smoothSteps: 50,
              speed: function () { return 0.6; },
              flowLength: 80000,
              lineColors: function () {
                return ["rgba(181,56,42,0.85)", "rgba(218,165,32,0.95)"];
              },
              maxHeightScale: 0.4,
              headColor: "rgba(255, 224, 130, 1)",
              trailColor: "rgba(181, 56, 42, 0.45)"
            });
            loca.add(pulseLink);
          }

          if (geo.scatter.features.length && typeof Loca.ScatterLayer === "function") {
            var scatterSource = new Loca.GeoJSONSource({ data: geo.scatter });
            var scatter = new Loca.ScatterLayer({
              zIndex: 120,
              opacity: 1,
              visible: true
            });
            scatter.setSource(scatterSource);
            scatter.setStyle({
              unit: "px",
              size: [26, 26],
              borderWidth: 0,
              color: "rgba(181, 56, 42, 0.85)",
              duration: 1400,
              animate: true
            });
            loca.add(scatter);
          }

          if (loca.animate && typeof loca.animate.start === "function") {
            loca.animate.start();
          }
          if (badgeEl) badgeEl.textContent = "高德 Loca 2.0 · 跨城巡礼脉冲飞线";
        })
        .catch(function () {
          // Loca 2.0 加载或初始化失败，优雅降级为高德普通折线
          var path = geo.coords.map(function (c) { return c.coord; });
          if (path.length >= 2) {
            var polyline = new AMap.Polyline({
              path: path,
              strokeColor: "#b5382a",
              strokeWeight: 4,
              strokeOpacity: 0.88,
              strokeStyle: "dashed",
              lineJoin: "round"
            });
            map.add(polyline);
          }
          if (badgeEl) badgeEl.textContent = "高德地图 2.0 · 跨城巡礼路线";
        });
    });
  }

  function renderTiandituFallback(container, badgeEl, attrEl, config, points) {
    if (!window.WorldmarkTianditu) return;
    var result = window.WorldmarkTianditu.createMap(container, config.tianditu_tk || "", {
      placeholderText: "当前作品包含境外地标或未启用高德引擎，请在配置中填入天地图密钥（TIANDITU_TK）以启用符合中国官方标准的全球底图。"
    });
    if (attrEl) attrEl.textContent = result.attribution || "";
    if (!result.map || !window.L) {
      if (badgeEl) badgeEl.textContent = "天地图合规占位";
      return;
    }

    var latlngs = [];
    points.forEach(function (pt, idx) {
      if (typeof pt.lat !== "number" || typeof pt.lng !== "number") return;
      var ll = [pt.lat, pt.lng];
      latlngs.push(ll);
      var marker = window.L.circleMarker(ll, {
        radius: 7,
        color: "#b5382a",
        fillColor: "#daa520",
        fillOpacity: 0.9,
        weight: 2
      }).addTo(result.map);
      var popupHtml = "<strong>" + (idx + 1) + ". " + escapeHtml(pt.name) + "</strong>" +
        (pt.city_name ? "<br>" + escapeHtml(pt.city_name) : "") +
        (pt.detail_url ? "<br><a href=\"" + escapeHtml(pt.detail_url) + "\">查看地标详情 →</a>" : "");
      marker.bindPopup(popupHtml);
    });

    if (latlngs.length >= 2) {
      window.L.polyline(latlngs, {
        color: "#b5382a",
        weight: 3,
        opacity: 0.85,
        dashArray: "6 6"
      }).addTo(result.map);
      result.map.fitBounds(window.L.latLngBounds(latlngs), { padding: [32, 32] });
    }
    if (badgeEl) badgeEl.textContent = "国家天地图 · 全球跨城巡礼航线";
  }

  function init() {
    var container = document.getElementById("work-loca-map");
    if (!container) return;

    var config = readJsonScript("map-runtime-config") || {};
    var points = readJsonScript("work-map-points") || [];
    if (!Array.isArray(points) || points.length < 2) return;

    var badgeEl = document.getElementById("work-map-badge");
    var attrEl = document.getElementById("work-map-attribution");
    var allChina = points.every(isChinaPoint);

    if (allChina && config.has_amap && config.amap_js_key && window.WorldmarkAmap) {
      renderAmapLoca(container, badgeEl, attrEl, config, points).catch(function () {
        renderTiandituFallback(container, badgeEl, attrEl, config, points);
      });
    } else {
      renderTiandituFallback(container, badgeEl, attrEl, config, points);
    }
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
