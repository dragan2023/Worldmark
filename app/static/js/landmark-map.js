(() => {
  const element = document.getElementById('landmark-map');
  if (!element) return;

  const statusElement = document.getElementById('map-status');
  const attributionElement = document.getElementById('map-attribution');
  const engineBadgeElement = document.getElementById('map-engine-badge');
  const toggle3dButton = document.getElementById('map-toggle-3d');
  const vectorButton = document.getElementById('map-layer-vector');
  const satelliteButton = document.getElementById('map-layer-satellite');
  const searchInput = document.getElementById('map-locate-search');
  const resetButton = document.getElementById('map-locate-reset');
  const listElement = document.getElementById('map-locate-list');
  const countElement = document.getElementById('map-locate-count');

  const setStatus = (text) => {
    if (statusElement) statusElement.textContent = text || '';
  };

  const setAttribution = (text) => {
    if (attributionElement) attributionElement.textContent = text || '';
  };

  const setEngineBadge = (text, modeClass) => {
    if (!engineBadgeElement) return;
    engineBadgeElement.textContent = text;
    engineBadgeElement.className = `map-engine-badge ${modeClass || ''}`.trim();
  };

  const parseRuntimeConfig = () => {
    const configEl = document.getElementById('map-runtime-config');
    if (!configEl) return {};
    try {
      return JSON.parse(configEl.textContent) || {};
    } catch (_) {
      return {};
    }
  };

  const escapeHtml = (value) => String(value ?? '').replace(/[&<>'"]/g, (character) => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    "'": '&#39;',
    '"': '&quot;',
  })[character]);

  const colorByType = { literature: '#0b5c63', game: '#b4552d', screen: '#2f6b9c' };
  const typeLabel = { literature: '文学', game: '游戏', screen: '影视' };
  const CHINA_CENTER_WGS84 = [35.8617, 104.1954];
  const CHINA_CENTER_GCJ02 = [104.1954, 35.8617];

  const mapConfig = parseRuntimeConfig();
  const isChinaRegion = (code) => (
    window.WorldmarkAmap && typeof window.WorldmarkAmap.isChinaRegion === 'function'
      ? window.WorldmarkAmap.isChinaRegion(code)
      : ['CN', 'HK', 'TW', 'MO'].includes(String(code || '').trim().toUpperCase())
  );

  const getGcjCoord = (item) => {
    const lng = Number(item.gcj02_longitude ?? item.longitude);
    const lat = Number(item.gcj02_latitude ?? item.latitude);
    return Number.isFinite(lng) && Number.isFinite(lat) ? [lng, lat] : null;
  };

  const getWgsCoord = (item) => {
    const lat = Number(item.latitude);
    const lng = Number(item.longitude);
    return Number.isFinite(lat) && Number.isFinite(lng) ? [lat, lng] : null;
  };

  const buildPinSvg = (color) => (
    `<svg viewBox="0 0 24 24" width="30" height="30" aria-hidden="true"><path d="M12 2C7.58 2 4 5.58 4 10c0 5.25 8 12 8 12s8-6.75 8-12c0-4.42-3.58-8-8-8z" fill="${color}" stroke="#ffffff" stroke-width="1.5"/><circle cx="12" cy="10" r="3" fill="#ffffff"/></svg>`
  );

  const buildAmapNavUrl = (item) => {
    const coord = getGcjCoord(item);
    if (!coord) return '';
    return `https://uri.amap.com/navigation?to=${coord[0]},${coord[1]},${encodeURIComponent(item.name || '目的地')}&mode=car&policy=1&coordinate=gaode&src=worldmark&callnative=1`;
  };

  const buildInfoHtml = (item, includeNav) => {
    const navUrl = includeNav ? buildAmapNavUrl(item) : '';
    const navHtml = navUrl
      ? `<a class="map-info-nav" href="${escapeHtml(navUrl)}" target="_blank" rel="noopener noreferrer">高德导航</a>`
      : '';
    return `
      <div class="map-info-card">
        <strong>${escapeHtml(item.name)}</strong>
        <p class="map-info-work">${escapeHtml(item.work_title || '')}</p>
        <div class="map-info-actions">
          <a href="${escapeHtml(item.detail_url || '#')}">查看详情</a>
          ${navHtml}
        </div>
      </div>`;
  };

  const itemEntries = new Map(); // id -> { item, listItem, marker }
  const groups = [];
  let truncationNotice = '';
  let activeItemId = null;
  let activeController = null;

  const showEmptyList = (message) => {
    if (!listElement) return;
    listElement.innerHTML = '';
    const item = document.createElement('li');
    item.className = 'map-locate-empty';
    item.textContent = message;
    listElement.appendChild(item);
  };

  const updateCount = (visibleMarkers, visibleGroups) => {
    if (!countElement) return;
    const total = itemEntries.size;
    countElement.textContent = visibleMarkers === total
      ? `共 ${total} 个地标点`
      : `筛选出 ${visibleMarkers} / ${total} 个地标点（${visibleGroups} 个作品）`;
  };

  const setActiveLayerButtons = (mode) => {
    if (vectorButton) vectorButton.classList.toggle('is-active', mode !== 'satellite');
    if (satelliteButton) satelliteButton.classList.toggle('is-active', mode === 'satellite');
  };

  const getFilteredItems = () => {
    const query = (searchInput ? searchInput.value : '').trim().toLowerCase();
    const matchedItems = [];
    let visibleMarkers = 0;
    let visibleGroups = 0;

    groups.forEach((group) => {
      const groupMatched = !query || group.workTitle.toLowerCase().includes(query);
      let visibleInGroup = 0;
      group.itemIds.forEach((id) => {
        const entry = itemEntries.get(id);
        if (!entry) return;
        const matched = groupMatched
          || String(entry.item.name || '').toLowerCase().includes(query)
          || (typeLabel[entry.item.ip_type] || '').toLowerCase().includes(query);
        if (entry.listItem) entry.listItem.hidden = !matched;
        if (matched) {
          visibleInGroup += 1;
          matchedItems.push(entry.item);
        }
      });
      if (group.groupEl) group.groupEl.hidden = visibleInGroup === 0;
      visibleMarkers += visibleInGroup;
      if (visibleInGroup) visibleGroups += 1;
    });

    return { query, matchedItems, visibleMarkers, visibleGroups };
  };

  const applyFilter = () => {
    const { query, matchedItems, visibleMarkers, visibleGroups } = getFilteredItems();
    updateCount(visibleMarkers, visibleGroups);
    if (activeController && typeof activeController.applyFilter === 'function') {
      activeController.applyFilter(matchedItems);
    }
    if (!visibleMarkers) {
      setStatus(query ? `没有匹配「${searchInput.value.trim()}」的地标，试试其他关键词或重置。` : '当前筛选下暂无地标点位。');
    } else {
      setStatus(truncationNotice);
    }
  };

  const resetView = () => {
    if (searchInput) searchInput.value = '';
    activeItemId = null;
    itemEntries.forEach(({ listItem }) => listItem && listItem.classList.remove('is-active'));
    applyFilter();
    if (activeController && typeof activeController.fitAll === 'function') {
      activeController.fitAll();
    }
  };

  const buildSidebarList = (items) => {
    if (!items.length) {
      showEmptyList('当前筛选下暂无地标点位。');
      updateCount(0, 0);
      return;
    }

    const byKey = new Map();
    items.forEach((item) => {
      const id = String(item.id);
      const color = colorByType[item.ip_type] || '#0b5c63';
      itemEntries.set(id, { item, listItem: null, marker: null });
      const key = `${item.ip_type}:${item.work_title}`;
      if (!byKey.has(key)) {
        byKey.set(key, { key, workTitle: item.work_title, ipType: item.ip_type, color, itemIds: [] });
      }
      byKey.get(key).itemIds.push(id);
    });

    if (!listElement) return;
    listElement.innerHTML = '';

    byKey.forEach((group) => {
      const groupEl = document.createElement('li');
      groupEl.className = 'map-group';

      const head = document.createElement('button');
      head.type = 'button';
      head.className = 'map-group-head';
      head.dataset.groupKey = group.key;
      head.setAttribute('aria-expanded', 'true');
      head.innerHTML = `
        <span class="map-group-dot" style="background:${group.color}" aria-hidden="true"></span>
        <span class="map-group-title">${escapeHtml(group.workTitle)}</span>
        <span class="map-group-meta">${escapeHtml(typeLabel[group.ipType] || '')} · ${group.itemIds.length}</span>`;

      const itemsEl = document.createElement('ul');
      itemsEl.className = 'map-group-items';
      group.itemIds.forEach((id) => {
        const entry = itemEntries.get(id);
        const li = document.createElement('li');
        li.className = 'map-locate-item';
        li.dataset.id = id;
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'map-locate-button';
        button.textContent = entry.item.name;
        li.appendChild(button);
        itemsEl.appendChild(li);
        entry.listItem = li;
      });

      groupEl.append(head, itemsEl);
      listElement.appendChild(groupEl);
      group.groupEl = groupEl;
      groups.push(group);
    });

    updateCount(itemEntries.size, groups.length);
  };

  const initAmapEngine = async (items) => {
    setEngineBadge('高德地图 JS API 2.0（加载中…）', 'is-amap');
    const AMap = await window.WorldmarkAmap.load(mapConfig, [
      'AMap.MarkerCluster',
      'AMap.Scale',
      'AMap.ToolBar',
    ]);

    element.innerHTML = '';
    const map = new AMap.Map(element, {
      viewMode: '3D',
      pitch: 0,
      rotation: 0,
      zoom: 5,
      center: CHINA_CENTER_GCJ02,
      mapStyle: mapConfig.amap_custom_style || undefined,
      showOversea: Boolean(mapConfig.amap_enable_oversea),
    });

    map.addControl(new AMap.Scale());
    map.addControl(new AMap.ToolBar({ position: 'RB' }));

    const satelliteLayer = new AMap.TileLayer.Satellite();
    const roadNetLayer = new AMap.TileLayer.RoadNet();
    let satelliteAdded = false;
    let is3D = false;

    if (toggle3dButton) {
      toggle3dButton.disabled = false;
      toggle3dButton.title = '切换 2D 平面 / 3D 倾斜视图';
      toggle3dButton.textContent = '切换 3D 视图';
    }
    if (vectorButton) vectorButton.disabled = false;
    if (satelliteButton) satelliteButton.disabled = false;

    setEngineBadge('高德地图 JS API 2.0', 'is-amap');
    setAttribution('底图数据来源：高德地图（合规审图号与标识见地图左下角）');

    const infoWindow = new AMap.InfoWindow({
      offset: new AMap.Pixel(0, -28),
      closeWhenClickMap: true,
    });

    const toClusterPoints = (sourceItems) => sourceItems
      .map((item) => {
        const coord = getGcjCoord(item);
        if (!coord) return null;
        return { lnglat: coord, item };
      })
      .filter(Boolean);

    const openItemInfo = (item, lnglat) => {
      infoWindow.setContent(buildInfoHtml(item, true));
      infoWindow.open(map, lnglat);
    };

    const markerNodesById = new Map();
    const syncFocusedMarkerDom = () => {
      markerNodesById.forEach((node, id) => {
        if (node) node.classList.toggle('is-focused', id === activeItemId);
      });
    };

    let cluster = null;
    if (items.length) {
      cluster = new AMap.MarkerCluster(map, toClusterPoints(items), {
        gridSize: 60,
        renderClusterMarker: (context) => {
          const count = context.count || 0;
          const div = document.createElement('div');
          div.className = 'amap-cluster-badge';
          div.textContent = String(count);
          context.marker.setContent(div);
          context.marker.setOffset(new AMap.Pixel(-18, -18));
        },
        renderMarker: (context) => {
          const dataItem = context.data && context.data[0];
          const item = dataItem && dataItem.item;
          if (!item) return;
          const id = String(item.id);
          const color = colorByType[item.ip_type] || '#0b5c63';
          const pin = document.createElement('div');
          pin.className = `map-pin${activeItemId === id ? ' is-focused' : ''}`;
          pin.title = item.name || '';
          pin.innerHTML = buildPinSvg(color);
          markerNodesById.set(id, pin);

          context.marker.setContent(pin);
          context.marker.setOffset(new AMap.Pixel(-15, -30));
          context.marker.on('click', () => {
            activeItemId = id;
            syncFocusedMarkerDom();
            const coord = getGcjCoord(item);
            if (coord) openItemInfo(item, coord);
          });
        },
      });
    }

    const fitPoints = (targetItems) => {
      const coords = targetItems.map(getGcjCoord).filter(Boolean);
      if (!coords.length) {
        map.setZoomAndCenter(4, CHINA_CENTER_GCJ02);
        return;
      }
      if (coords.length === 1) {
        map.setZoomAndCenter(12, coords[0]);
        return;
      }
      const lngs = coords.map((c) => c[0]);
      const lats = coords.map((c) => c[1]);
      const bounds = new AMap.Bounds(
        [Math.min(...lngs), Math.min(...lats)],
        [Math.max(...lngs), Math.max(...lats)]
      );
      map.setBounds(bounds, false, [48, 48, 48, 48]);
    };

    fitPoints(items);

    return {
      applyFilter: (matchedItems) => {
        infoWindow.close();
        if (cluster) {
          cluster.setData(toClusterPoints(matchedItems));
        }
      },
      fitAll: () => {
        infoWindow.close();
        syncFocusedMarkerDom();
        fitPoints(items);
      },
      focusGroup: (group) => {
        const groupItems = group.itemIds.map((id) => itemEntries.get(id)?.item).filter(Boolean);
        fitPoints(groupItems);
      },
      focusItem: (entry) => {
        const coord = getGcjCoord(entry.item);
        if (!coord) return;
        activeItemId = String(entry.item.id);
        syncFocusedMarkerDom();
        const targetZoom = Math.max(map.getZoom() || 10, 15);
        map.setZoomAndCenter(targetZoom, coord, false, 500);
        window.setTimeout(() => {
          syncFocusedMarkerDom();
          openItemInfo(entry.item, coord);
        }, 260);
      },
      toggle3D: () => {
        is3D = !is3D;
        map.setPitch(is3D ? 45 : 0);
        map.setRotation(is3D ? -12 : 0);
        if (toggle3dButton) {
          toggle3dButton.classList.toggle('is-active', is3D);
          toggle3dButton.textContent = is3D ? '切换 2D 视图' : '切换 3D 视图';
        }
      },
      setLayerMode: (mode) => {
        const isSat = mode === 'satellite';
        if (isSat && !satelliteAdded) {
          map.add([satelliteLayer, roadNetLayer]);
          satelliteAdded = true;
        } else if (!isSat && satelliteAdded) {
          map.remove([satelliteLayer, roadNetLayer]);
          satelliteAdded = false;
        }
        map.setMapStyle(isSat ? 'amap://styles/normal' : (mapConfig.amap_custom_style || 'amap://styles/normal'));
        setActiveLayerButtons(mode);
      },
    };
  };

  const initTiandituEngine = (items) => {
    setEngineBadge('国家天地图合规全球底图', 'is-tianditu');
    setAttribution(window.WorldmarkTianditu ? window.WorldmarkTianditu.OFFICIAL_ATTRIBUTION : '底图数据来源：国家地理信息公共服务平台「天地图」');

    if (toggle3dButton) {
      toggle3dButton.disabled = true;
      toggle3dButton.classList.remove('is-active');
      toggle3dButton.title = '2D/3D 视图切换仅在高德地图引擎下可用';
    }

    const controller = window.WorldmarkTianditu
      ? window.WorldmarkTianditu.createMap(element, mapConfig.tianditu_tk, {
        onTileError: () => setStatus('天地图瓦片加载失败，可能是网络或密钥配额受限；右侧地标列表仍可正常使用。'),
        onLayerChange: (mode) => setActiveLayerButtons(mode),
      })
      : { map: null, hasTk: false, setLayerMode: () => {} };

    const map = controller.map;
    if (!map) {
      if (vectorButton) vectorButton.disabled = true;
      if (satelliteButton) satelliteButton.disabled = true;
      return {
        applyFilter: () => {},
        fitAll: () => {},
        focusGroup: () => {},
        focusItem: (entry) => setStatus(`已定位列表项：${entry.item.name}（配置天地图密钥后即可在底图联动定位）。`),
        toggle3D: () => {},
        setLayerMode: () => {},
      };
    }

    if (vectorButton) vectorButton.disabled = false;
    if (satelliteButton) satelliteButton.disabled = false;

    const pinIcon = (color) => L.divIcon({
      className: 'map-pin',
      html: buildPinSvg(color),
      iconSize: [30, 30],
      iconAnchor: [15, 30],
      popupAnchor: [0, -28],
    });

    const markerGroup = L.featureGroup();
    items.forEach((item) => {
      const coord = getWgsCoord(item);
      if (!coord) return;
      const color = colorByType[item.ip_type] || '#0b5c63';
      const marker = L.marker(coord, { icon: pinIcon(color), title: item.name })
        .bindPopup(buildInfoHtml(item, false))
        .addTo(markerGroup);
      const entry = itemEntries.get(String(item.id));
      if (entry) entry.marker = marker;
    });
    markerGroup.addTo(map);

    const fitItems = (targetItems) => {
      const latlngs = targetItems.map(getWgsCoord).filter(Boolean);
      if (latlngs.length === 1) {
        map.setView(latlngs[0], 12);
        return;
      }
      if (latlngs.length) {
        map.fitBounds(L.latLngBounds(latlngs).pad(0.16));
      } else {
        map.setView(CHINA_CENTER_WGS84, 4);
      }
    };

    fitItems(items);

    const syncLeafletFocus = (targetId) => {
      itemEntries.forEach(({ marker }, id) => {
        const pin = marker && marker.getElement();
        if (pin) pin.classList.toggle('is-focused', id === targetId);
      });
    };

    return {
      applyFilter: (matchedItems) => {
        const matchedIds = new Set(matchedItems.map((it) => String(it.id)));
        itemEntries.forEach(({ marker }, id) => {
          if (!marker) return;
          if (matchedIds.has(id)) markerGroup.addLayer(marker);
          else markerGroup.removeLayer(marker);
        });
      },
      fitAll: () => {
        syncLeafletFocus(null);
        fitItems(items);
      },
      focusGroup: (group) => {
        const latlngs = group.itemIds
          .map((id) => itemEntries.get(id)?.item)
          .filter(Boolean)
          .map(getWgsCoord)
          .filter(Boolean);
        if (latlngs.length === 1) map.flyTo(latlngs[0], 12, { duration: 0.6 });
        else if (latlngs.length) map.flyToBounds(L.latLngBounds(latlngs).pad(0.3), { duration: 0.8 });
      },
      focusItem: (entry) => {
        const coord = getWgsCoord(entry.item);
        if (!coord || !entry.marker) return;
        activeItemId = String(entry.item.id);
        syncLeafletFocus(activeItemId);
        map.flyTo(coord, Math.max(map.getZoom(), 14), { duration: 0.8 });
        map.once('moveend', () => entry.marker.openPopup());
      },
      toggle3D: () => {},
      setLayerMode: (mode) => {
        controller.setLayerMode(mode);
        setActiveLayerButtons(mode);
      },
    };
  };

  fetch(element.dataset.apiUrl, { credentials: 'same-origin' })
    .then((response) => (response.ok ? response.json() : Promise.reject(new Error('地图数据暂不可用，请稍后重试。'))))
    .then(async ({ items = [], truncated, limit }) => {
      if (truncated) {
        truncationNotice = `点位较多，只显示前 ${limit || items.length} 个；请用筛选条件缩小范围。`;
        setStatus(truncationNotice);
      }
      if (!items.length) {
        setStatus('当前筛选下暂无地标点位。');
      }

      buildSidebarList(items);

      const hasOversea = items.some((item) => !isChinaRegion(item.country_code));
      const canUseAmap = Boolean(mapConfig.has_amap && mapConfig.amap_js_key)
        && (!hasOversea || Boolean(mapConfig.amap_enable_oversea));

      if (canUseAmap) {
        try {
          activeController = await initAmapEngine(items);
          return;
        } catch (error) {
          setStatus(`${error.message} 正在切换至合规天地图底图…`);
        }
      }

      activeController = initTiandituEngine(items);
    })
    .catch((error) => {
      setStatus(error.message);
      setEngineBadge('地图数据加载失败', 'is-error');
      showEmptyList(error.message);
    });

  if (toggle3dButton) {
    toggle3dButton.addEventListener('click', () => {
      if (activeController && typeof activeController.toggle3D === 'function') {
        activeController.toggle3D();
      }
    });
  }

  [vectorButton, satelliteButton].forEach((button) => {
    if (!button) return;
    button.addEventListener('click', () => {
      if (activeController && typeof activeController.setLayerMode === 'function') {
        activeController.setLayerMode(button.dataset.layerMode);
      }
    });
  });

  if (searchInput) {
    searchInput.addEventListener('input', applyFilter);
    searchInput.addEventListener('keydown', (event) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        resetView();
      }
    });
  }

  if (listElement) {
    listElement.addEventListener('click', (event) => {
      const head = event.target.closest('.map-group-head');
      if (head) {
        const group = groups.find((candidate) => candidate.key === head.dataset.groupKey);
        if (group && activeController && typeof activeController.focusGroup === 'function') {
          activeController.focusGroup(group);
        }
        return;
      }

      const listItem = event.target.closest('.map-locate-item');
      if (!listItem) return;
      const entry = itemEntries.get(listItem.dataset.id);
      if (!entry) return;

      itemEntries.forEach(({ listItem: other }) => other && other.classList.remove('is-active'));
      listItem.classList.add('is-active');

      if (activeController && typeof activeController.focusItem === 'function') {
        activeController.focusItem(entry);
      }
    });
  }

  if (resetButton) resetButton.addEventListener('click', resetView);
})();
