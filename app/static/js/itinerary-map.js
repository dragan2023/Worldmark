(() => {
  const element = document.getElementById('itinerary-map');
  const dataElement = document.getElementById('itinerary-map-data');
  if (!element || !dataElement) return;

  const badgeElement = document.getElementById('itinerary-map-badge');
  const daysContainer = document.getElementById('itinerary-map-days');
  const attributionElement = document.getElementById('itinerary-map-attribution');

  const escapeHtml = (value) => String(value ?? '').replace(/[&<>'"]/g, (character) => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    "'": '&#39;',
    '"': '&quot;',
  })[character]);

  const parseJsonElement = (el) => {
    if (!el) return null;
    try {
      return JSON.parse(el.textContent);
    } catch (_) {
      return null;
    }
  };

  const payload = parseJsonElement(dataElement);
  if (!payload) return;
  const days = (payload.days || []).filter((day) => day.stops && day.stops.length);
  if (!days.length) return;

  const mapConfig = parseJsonElement(document.getElementById('map-runtime-config')) || {};
  const palette = ['#0b5c63', '#b4552d', '#2f6b9c', '#6b8e23', '#7f3f98', '#c05a2a', '#3b6d11'];

  const isChinaRegion = (code) => (
    window.WorldmarkAmap && typeof window.WorldmarkAmap.isChinaRegion === 'function'
      ? window.WorldmarkAmap.isChinaRegion(code)
      : ['CN', 'HK', 'TW', 'MO'].includes(String(code || '').trim().toUpperCase())
  );

  const setBadge = (text, modeClass) => {
    if (!badgeElement) return;
    badgeElement.textContent = text;
    badgeElement.className = `map-engine-badge ${modeClass || ''}`.trim();
  };

  const setAttribution = (text) => {
    if (attributionElement) attributionElement.textContent = text || '';
  };

  const getGcjCoord = (stop) => {
    const lng = Number(stop.gcj02_lng ?? stop.lng);
    const lat = Number(stop.gcj02_lat ?? stop.lat);
    return Number.isFinite(lng) && Number.isFinite(lat) ? [lng, lat] : null;
  };

  const getWgsCoord = (stop) => {
    const lat = Number(stop.lat);
    const lng = Number(stop.lng);
    return Number.isFinite(lat) && Number.isFinite(lng) ? [lat, lng] : null;
  };

  const buildNavUrl = (stop) => {
    if (stop.amap_nav_url) return stop.amap_nav_url;
    const coord = getGcjCoord(stop);
    if (!coord) return '';
    return `https://uri.amap.com/navigation?to=${coord[0]},${coord[1]},${encodeURIComponent(stop.name || '目的地')}&mode=car&policy=1&coordinate=gaode&src=worldmark&callnative=1`;
  };

  const buildStopPopupHtml = (stop, label, includeNav) => {
    const navUrl = includeNav ? buildNavUrl(stop) : '';
    const navHtml = navUrl
      ? `<a class="map-info-nav" href="${escapeHtml(navUrl)}" target="_blank" rel="noopener noreferrer">高德导航</a>`
      : '';
    return `
      <div class="map-info-card">
        <strong>${escapeHtml(stop.name)}</strong>
        <p class="map-info-work">${escapeHtml(label)}</p>
        <div class="map-info-actions">
          <a href="${escapeHtml(stop.detail_url || '#')}">查看详情</a>
          ${navHtml}
        </div>
      </div>`;
  };

  let selectedDayNumber = null; // null 表示全部天数
  let onDayChange = () => {};

  const renderDayButtons = () => {
    if (!daysContainer) return;
    daysContainer.innerHTML = '';

    const createButton = (label, dayNumber) => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = `map-tool-btn${selectedDayNumber === dayNumber ? ' is-active' : ''}`;
      btn.textContent = label;
      btn.addEventListener('click', () => {
        selectedDayNumber = dayNumber;
        Array.from(daysContainer.querySelectorAll('button')).forEach((b, idx) => {
          const targetDay = idx === 0 ? null : days[idx - 1].day_number;
          b.classList.toggle('is-active', targetDay === selectedDayNumber);
        });
        onDayChange(selectedDayNumber);
      });
      daysContainer.appendChild(btn);
    };

    createButton('全部天数', null);
    days.forEach((day) => {
      createButton(`第 ${day.day_number} 天`, day.day_number);
    });
  };

  const getActiveDays = (dayNumber) => (
    dayNumber === null ? days : days.filter((d) => d.day_number === dayNumber)
  );

  const initAmapItinerary = async () => {
    setBadge('高德地图 JS API 2.0（加载中…）', 'is-amap');
    const AMap = await window.WorldmarkAmap.load(mapConfig, ['AMap.Scale', 'AMap.ToolBar']);

    element.innerHTML = '';
    const map = new AMap.Map(element, {
      viewMode: '2D',
      zoom: 11,
      center: [104.1954, 35.8617],
      mapStyle: mapConfig.amap_custom_style || undefined,
      showOversea: Boolean(mapConfig.amap_enable_oversea),
    });
    map.addControl(new AMap.Scale());
    map.addControl(new AMap.ToolBar({ position: 'RB' }));

    setBadge('高德地图 JS API 2.0', 'is-amap');
    setAttribution('底图数据来源：高德地图（合规审图号与标识见地图左下角）');

    const infoWindow = new AMap.InfoWindow({
      offset: new AMap.Pixel(0, -18),
      closeWhenClickMap: true,
    });

    let overlays = [];

    const drawDays = (dayNumber) => {
      if (overlays.length) {
        map.remove(overlays);
        overlays = [];
      }
      infoWindow.close();

      const targetDays = getActiveDays(dayNumber);
      const fitTargets = [];

      targetDays.forEach((day) => {
        const dayIndex = days.findIndex((d) => d.day_number === day.day_number);
        const color = palette[(dayIndex >= 0 ? dayIndex : 0) % palette.length];
        const coveredEdges = new Set();

        // 1. 优先使用真实道路 segments[].polyline
        (day.segments || []).forEach((seg) => {
          if (!Array.isArray(seg.polyline) || seg.polyline.length < 2) return;
          const path = seg.polyline
            .map((pt) => (Array.isArray(pt) && pt.length >= 2 ? [Number(pt[0]), Number(pt[1])] : null))
            .filter((pt) => pt && Number.isFinite(pt[0]) && Number.isFinite(pt[1]));
          if (path.length < 2) return;

          coveredEdges.add(`${seg.from_order}->${seg.to_order}`);
          const line = new AMap.Polyline({
            path,
            strokeColor: color,
            strokeWeight: 5,
            strokeOpacity: 0.9,
            lineJoin: 'round',
            lineCap: 'round',
            showDir: true,
          });
          overlays.push(line);
        });

        // 2. 无真实道路折线的相邻站点，降级为站点连接虚线
        for (let i = 0; i < day.stops.length - 1; i += 1) {
          const fromStop = day.stops[i];
          const toStop = day.stops[i + 1];
          const edgeKey = `${fromStop.order}->${toStop.order}`;
          if (coveredEdges.has(edgeKey)) continue;
          const fromCoord = getGcjCoord(fromStop);
          const toCoord = getGcjCoord(toStop);
          if (!fromCoord || !toCoord) continue;

          const dashedLine = new AMap.Polyline({
            path: [fromCoord, toCoord],
            strokeColor: color,
            strokeWeight: 3,
            strokeOpacity: 0.72,
            strokeStyle: 'dashed',
            strokeDasharray: [8, 6],
          });
          overlays.push(dashedLine);
        }

        // 3. 标注 D1-1 站点序号气泡
        day.stops.forEach((stop) => {
          const coord = getGcjCoord(stop);
          if (!coord) return;
          const label = `D${day.day_number}-${stop.order}`;
          const badge = document.createElement('div');
          badge.className = 'itinerary-stop-badge';
          badge.style.borderColor = color;
          badge.style.color = color;
          badge.textContent = label;

          const marker = new AMap.Marker({
            position: coord,
            content: badge,
            offset: new AMap.Pixel(-20, -14),
            title: `${label} ${stop.name}`,
          });
          marker.on('click', () => {
            infoWindow.setContent(buildStopPopupHtml(stop, label, true));
            infoWindow.open(map, coord);
          });
          overlays.push(marker);
          fitTargets.push(marker);
        });
      });

      if (overlays.length) {
        map.add(overlays);
      }
      if (fitTargets.length === 1) {
        const pos = fitTargets[0].getPosition();
        map.setZoomAndCenter(13, pos);
      } else if (fitTargets.length > 1) {
        map.setFitView(overlays, false, [48, 48, 48, 48]);
      }
    };

    onDayChange = drawDays;
    drawDays(selectedDayNumber);
  };

  const initTiandituItinerary = () => {
    setBadge('国家天地图合规全球底图', 'is-tianditu');
    setAttribution(window.WorldmarkTianditu ? window.WorldmarkTianditu.OFFICIAL_ATTRIBUTION : '底图数据来源：国家地理信息公共服务平台「天地图」');

    const controller = window.WorldmarkTianditu
      ? window.WorldmarkTianditu.createMap(element, mapConfig.tianditu_tk, {
        mapOptions: { scrollWheelZoom: false },
        placeholderText: '当前行程包含境外站点，请在配置中填入自然资源部天地图密钥（TIANDITU_TK）以启用符合中国官方标准的全球底图。',
      })
      : { map: null };

    const map = controller.map;
    if (!map) return;

    const layerGroup = L.featureGroup().addTo(map);

    const drawDays = (dayNumber) => {
      layerGroup.clearLayers();
      const targetDays = getActiveDays(dayNumber);
      const bounds = [];

      targetDays.forEach((day) => {
        const dayIndex = days.findIndex((d) => d.day_number === day.day_number);
        const color = palette[(dayIndex >= 0 ? dayIndex : 0) % palette.length];
        const points = [];

        day.stops.forEach((stop) => {
          const coord = getWgsCoord(stop);
          if (!coord) return;
          points.push(coord);
          bounds.push(coord);
          const label = `D${day.day_number}-${stop.order}`;
          L.circleMarker(coord, {
            radius: 8,
            color,
            weight: 2,
            fillColor: '#ffffff',
            fillOpacity: 1,
          })
            .bindTooltip(label, { permanent: true, direction: 'top', offset: [0, -10] })
            .bindPopup(buildStopPopupHtml(stop, label, false))
            .addTo(layerGroup);
        });

        if (points.length > 1) {
          L.polyline(points, { color, weight: 3, opacity: 0.85 }).addTo(layerGroup);
        }
      });

      if (bounds.length === 1) {
        map.setView(bounds[0], 12);
      } else if (bounds.length > 1) {
        map.fitBounds(L.latLngBounds(bounds).pad(0.2));
      }
    };

    onDayChange = drawDays;
    drawDays(selectedDayNumber);
  };

  renderDayButtons();

  const allStops = days.flatMap((day) => day.stops || []);
  const hasOversea = allStops.some((stop) => !isChinaRegion(stop.country_code));
  const canUseAmap = Boolean(mapConfig.has_amap && mapConfig.amap_js_key)
    && (!hasOversea || Boolean(mapConfig.amap_enable_oversea));

  if (canUseAmap) {
    initAmapItinerary().catch(() => {
      initTiandituItinerary();
    });
  } else {
    initTiandituItinerary();
  }
})();
