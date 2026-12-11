(() => {
  const OFFICIAL_ATTRIBUTION = '底图数据来源：国家地理信息公共服务平台「天地图」';
  const SUBDOMAINS = ['0', '1', '2', '3', '4', '5', '6', '7'];
  const DEFAULT_PLACEHOLDER = '当前视图包含境外地标，请在配置中填入自然资源部天地图密钥（TIANDITU_TK）以启用符合中国官方标准的全球底图；右侧地标列表仍可正常使用。';

  const buildWmtsUrl = (layer, tk) => (
    `https://t{s}.tianditu.gov.cn/${layer}_w/wmts?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0&LAYER=${layer}&STYLE=default&TILEMATRIXSET=w&FORMAT=tiles&TILEMATRIX={z}&TILEROW={y}&TILECOL={x}&tk=${encodeURIComponent(tk)}`
  );

  const renderPlaceholder = (container, message) => {
    container.innerHTML = '';
    const card = document.createElement('div');
    card.className = 'map-compliance-placeholder';
    card.setAttribute('role', 'status');

    const title = document.createElement('p');
    title.className = 'map-compliance-title';
    title.textContent = '国家天地图合规全球底图未启用';

    const desc = document.createElement('p');
    desc.className = 'map-compliance-desc';
    desc.textContent = message || DEFAULT_PLACEHOLDER;

    const source = document.createElement('p');
    source.className = 'map-compliance-source';
    source.textContent = OFFICIAL_ATTRIBUTION;

    card.append(title, desc, source);
    container.appendChild(card);
  };

  const createTileLayer = (layer, tk, onTileError) => {
    const tileLayer = L.tileLayer(buildWmtsUrl(layer, tk), {
      subdomains: SUBDOMAINS,
      minZoom: 1,
      maxZoom: 18,
      attribution: OFFICIAL_ATTRIBUTION,
    });
    if (typeof onTileError === 'function') {
      tileLayer.on('tileerror', onTileError);
    }
    return tileLayer;
  };

  const createMap = (container, tk, options = {}) => {
    const target = typeof container === 'string' ? document.getElementById(container) : container;
    if (!target) {
      return { map: null, hasTk: false, setLayerMode: () => {} };
    }

    const token = (tk || '').trim();
    if (!token) {
      renderPlaceholder(target, options.placeholderText || DEFAULT_PLACEHOLDER);
      return {
        map: null,
        hasTk: false,
        attribution: OFFICIAL_ATTRIBUTION,
        setLayerMode: () => {},
      };
    }

    if (!window.L) {
      renderPlaceholder(target, '本地 Leaflet 地图承载组件未能加载，列表与筛选仍可使用。');
      return {
        map: null,
        hasTk: true,
        attribution: OFFICIAL_ATTRIBUTION,
        setLayerMode: () => {},
      };
    }

    target.innerHTML = '';
    const mapOptions = Object.assign(
      {
        scrollWheelZoom: true,
        wheelPxPerZoomLevel: 120,
        minZoom: 1,
        maxZoom: 18,
      },
      options.mapOptions || {}
    );

    const map = L.map(target, mapOptions);
    if (map.attributionControl && typeof map.attributionControl.setPrefix === 'function') {
      map.attributionControl.setPrefix(false);
    }

    const vecBase = createTileLayer('vec', token, options.onTileError);
    const vecLabel = createTileLayer('cva', token, options.onTileError);
    const vectorGroup = L.layerGroup([vecBase, vecLabel]);

    const imgBase = createTileLayer('img', token, options.onTileError);
    const imgLabel = createTileLayer('cia', token, options.onTileError);
    const satelliteGroup = L.layerGroup([imgBase, imgLabel]);

    let currentMode = options.defaultLayer === 'satellite' ? 'satellite' : 'vector';
    if (currentMode === 'satellite') {
      satelliteGroup.addTo(map);
    } else {
      vectorGroup.addTo(map);
    }

    const layerControl = L.control.layers(
      {
        '标准地图': vectorGroup,
        '卫星影像': satelliteGroup,
      },
      null,
      { position: 'topright' }
    ).addTo(map);

    if (typeof options.onLayerChange === 'function') {
      map.on('baselayerchange', (event) => {
        const nextMode = event.name === '卫星影像' ? 'satellite' : 'vector';
        currentMode = nextMode;
        options.onLayerChange(nextMode);
      });
    }

    const setLayerMode = (mode) => {
      const next = mode === 'satellite' ? 'satellite' : 'vector';
      if (next === currentMode) return;
      if (next === 'satellite') {
        if (map.hasLayer(vectorGroup)) map.removeLayer(vectorGroup);
        if (!map.hasLayer(satelliteGroup)) satelliteGroup.addTo(map);
      } else {
        if (map.hasLayer(satelliteGroup)) map.removeLayer(satelliteGroup);
        if (!map.hasLayer(vectorGroup)) vectorGroup.addTo(map);
      }
      currentMode = next;
    };

    return {
      map,
      hasTk: true,
      attribution: OFFICIAL_ATTRIBUTION,
      vectorGroup,
      satelliteGroup,
      layerControl,
      setLayerMode,
    };
  };

  window.WorldmarkTianditu = {
    OFFICIAL_ATTRIBUTION,
    createMap,
  };
})();
