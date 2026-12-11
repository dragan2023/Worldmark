(() => {
  const CHINA_REGION_CODES = new Set(['CN', 'HK', 'TW', 'MO']);
  const DEFAULT_TIMEOUT_MS = 15000;

  let loadPromise = null;
  let loadedKey = '';

  const normalizeServiceHost = (serviceHost) => {
    const raw = (serviceHost || '/_AMapService').trim();
    if (/^https?:\/\//i.test(raw)) return raw;
    const path = raw.startsWith('/') ? raw : `/${raw}`;
    return `${window.location.origin}${path}`;
  };

  const isChinaRegion = (countryCode) => {
    if (!countryCode) return false;
    return CHINA_REGION_CODES.has(String(countryCode).trim().toUpperCase());
  };

  const loadPlugins = (AMap, plugins) => new Promise((resolve, reject) => {
    if (!plugins || !plugins.length) {
      resolve(AMap);
      return;
    }
    if (typeof AMap.plugin !== 'function') {
      resolve(AMap);
      return;
    }
    try {
      AMap.plugin(plugins, () => resolve(AMap));
    } catch (error) {
      reject(new Error(`高德地图插件加载失败：${error.message || error}`));
    }
  });

  const load = (config = {}, plugins = []) => {
    const jsKey = (config && config.amap_js_key ? String(config.amap_js_key) : '').trim();
    if (!jsKey) {
      return Promise.reject(new Error('未配置高德地图 JS API Key，无法加载高德地图。'));
    }

    const pluginList = Array.isArray(plugins)
      ? plugins.map((name) => String(name).trim()).filter(Boolean)
      : [];

    // 在插入高德脚本之前必须设置安全代理配置
    window._AMapSecurityConfig = {
      serviceHost: normalizeServiceHost(config.amap_service_host),
    };

    if (window.AMap && loadedKey === jsKey) {
      return loadPlugins(window.AMap, pluginList);
    }

    if (loadPromise && loadedKey === jsKey) {
      return loadPromise.then((AMap) => loadPlugins(AMap, pluginList));
    }

    loadedKey = jsKey;
    loadPromise = new Promise((resolve, reject) => {
      const callbackName = `__worldmarkAmapInit_${Date.now()}_${Math.random().toString(36).slice(2, 8)}`;
      const script = document.createElement('script');
      let settled = false;

      const cleanup = () => {
        if (window[callbackName]) {
          try {
            delete window[callbackName];
          } catch (_) {
            window[callbackName] = undefined;
          }
        }
      };

      const timer = window.setTimeout(() => {
        if (settled) return;
        settled = true;
        cleanup();
        script.remove();
        loadPromise = null;
        reject(new Error('高德地图 JS API 2.0 加载超时，请检查网络连接后重试。'));
      }, DEFAULT_TIMEOUT_MS);

      window[callbackName] = () => {
        if (settled) return;
        settled = true;
        window.clearTimeout(timer);
        cleanup();
        if (!window.AMap) {
          loadPromise = null;
          reject(new Error('高德地图 JS API 2.0 初始化失败，AMap 对象不可用。'));
          return;
        }
        resolve(window.AMap);
      };

      const query = [
        'v=2.0',
        `key=${encodeURIComponent(jsKey)}`,
        `callback=${encodeURIComponent(callbackName)}`,
      ];
      if (pluginList.length) {
        query.push(`plugin=${encodeURIComponent(pluginList.join(','))}`);
      }

      script.src = `https://webapi.amap.com/maps?${query.join('&')}`;
      script.async = true;
      script.defer = true;
      script.onerror = () => {
        if (settled) return;
        settled = true;
        window.clearTimeout(timer);
        cleanup();
        script.remove();
        loadPromise = null;
        reject(new Error('高德地图 JS API 2.0 脚本加载失败，可能是网络或 Key 配置异常。'));
      };

      document.head.appendChild(script);
    });

    return loadPromise;
  };

  window.WorldmarkAmap = {
    load,
    isChinaRegion,
  };
})();
