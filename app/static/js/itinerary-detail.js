(() => {
  // 1. 后台细节补全状态轮询与重试
  const bar = document.querySelector('#detail-status');
  if (bar) {
    const itineraryId = bar.dataset.itineraryId;
    const status = bar.dataset.status;
    const retry = document.querySelector('#detail-retry');

    if (retry) {
      retry.addEventListener('click', async () => {
        retry.disabled = true;
        retry.textContent = '重试中…';
        try {
          await fetch(`/api/v1/itineraries/${itineraryId}/reprocess-meituan`, {
            method: 'POST',
            credentials: 'same-origin',
          });
        } catch (_) { /* 失败也刷新，页面会显示最新状态 */ }
        location.reload();
      });
    }

    if (status === 'pending') {
      const timer = window.setInterval(async () => {
        try {
          const response = await fetch(`/api/v1/itineraries/${itineraryId}/detail-status`, {
            credentials: 'same-origin',
          });
          if (!response.ok) return;
          const data = await response.json();
          if (data.detail_status === 'done' || data.detail_status === 'failed') {
            window.clearInterval(timer);
            location.reload();
          }
        } catch (_) { /* 网络抖动继续轮询 */ }
      }, 3000);
      window.setTimeout(() => window.clearInterval(timer), 180000);
    }
  }

  // 2. 目的地天气预报条（异步加载，无数据或不可用时隐藏不占空间）
  const weatherBar = document.getElementById('itinerary-weather-bar');
  if (weatherBar) {
    const city = (weatherBar.dataset.city || '').trim();
    if (city) {
      fetch(`/api/v1/lbs/weather?city=${encodeURIComponent(city)}`, { credentials: 'same-origin' })
        .then((resp) => (resp.ok ? resp.json() : null))
        .then((data) => {
          if (!data || (!data.live && !(data.casts && data.casts.length))) return;
          weatherBar.innerHTML = '';

          const title = document.createElement('div');
          title.className = 'weather-bar-live';
          const cityLabel = data.city || city;
          if (data.live && (data.live.weather || data.live.temperature !== undefined)) {
            const parts = [
              `${cityLabel} · 实时 ${data.live.weather || ''}`.trim(),
              data.live.temperature !== undefined && data.live.temperature !== null ? `${data.live.temperature}℃` : '',
              data.live.winddirection ? `${data.live.winddirection}风` : '',
              data.live.humidity ? `湿度 ${data.live.humidity}%` : '',
            ].filter(Boolean);
            title.textContent = parts.join(' · ');
          } else {
            title.textContent = `${cityLabel} · 近期天气预报`;
          }
          weatherBar.appendChild(title);

          if (Array.isArray(data.casts) && data.casts.length) {
            const castsWrap = document.createElement('div');
            castsWrap.className = 'weather-bar-casts';
            data.casts.slice(0, 3).forEach((cast) => {
              const chip = document.createElement('span');
              chip.className = 'weather-cast-chip';
              const dateText = cast.date ? String(cast.date).slice(5) : '';
              const cond = cast.dayweather || cast.nightweather || '';
              const tempRange =
                cast.nighttemp !== undefined && cast.daytemp !== undefined
                  ? `${cast.nighttemp}~${cast.daytemp}℃`
                  : '';
              chip.textContent = [dateText, cond, tempRange].filter(Boolean).join(' ');
              castsWrap.appendChild(chip);
            });
            weatherBar.appendChild(castsWrap);
          }

          weatherBar.classList.remove('hidden');
        })
        .catch(() => { /* 无 Key 或服务不可用时保持隐藏 */ });
    }
  }

  // 3. 手机高德扫码导航 Modal
  const qrBtn = document.getElementById('itinerary-share-qr-btn');
  const qrModal = document.getElementById('share-qr-modal');
  const qrBody = document.getElementById('share-qr-body');
  let qrLoaded = false;

  const closeQrModal = () => {
    if (!qrModal) return;
    qrModal.classList.add('hidden');
  };

  if (qrModal) {
    qrModal.querySelectorAll('[data-qr-close]').forEach((el) => {
      el.addEventListener('click', closeQrModal);
    });
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && !qrModal.classList.contains('hidden')) {
        closeQrModal();
      }
    });
  }

  const renderSafeSvg = (svgText) => {
    if (!svgText || typeof svgText !== 'string') return null;
    try {
      const doc = new DOMParser().parseFromString(svgText.trim(), 'image/svg+xml');
      const svg = doc.documentElement;
      if (!svg || svg.nodeName.toLowerCase() !== 'svg') return null;
      return document.importNode(svg, true);
    } catch (_) {
      return null;
    }
  };

  if (qrBtn && qrModal && qrBody) {
    qrBtn.addEventListener('click', async () => {
      qrModal.classList.remove('hidden');
      if (qrLoaded) return;

      const itineraryId = qrBtn.dataset.itineraryId;
      qrBody.innerHTML = '<p class="qr-loading">正在生成高德导航二维码…</p>';
      try {
        const resp = await fetch(`/api/v1/lbs/itineraries/${encodeURIComponent(itineraryId)}/share-qr`, {
          credentials: 'same-origin',
        });
        if (!resp.ok) {
          throw new Error(`服务暂不可用（${resp.status}）`);
        }
        const data = await resp.json();
        qrBody.innerHTML = '';

        const svgNode = renderSafeSvg(data.qr_svg);
        if (svgNode) {
          const qrBox = document.createElement('div');
          qrBox.className = 'qr-svg-box';
          qrBox.appendChild(svgNode);
          qrBody.appendChild(qrBox);
        }

        if (data.share_url) {
          const linkRow = document.createElement('div');
          linkRow.className = 'qr-share-url-row';
          const input = document.createElement('input');
          input.type = 'text';
          input.readOnly = true;
          input.value = data.share_url;
          input.className = 'qr-share-input';
          const copyBtn = document.createElement('button');
          copyBtn.type = 'button';
          copyBtn.className = 'secondary-button';
          copyBtn.textContent = '复制链接';
          copyBtn.addEventListener('click', async () => {
            try {
              await navigator.clipboard.writeText(data.share_url);
              copyBtn.textContent = '已复制';
              window.setTimeout(() => { copyBtn.textContent = '复制链接'; }, 1800);
            } catch (_) {
              input.select();
            }
          });
          linkRow.append(input, copyBtn);
          qrBody.appendChild(linkRow);
        }

        const stops = Array.isArray(data.stops) ? data.stops : [];
        if (stops.length) {
          const listTitle = document.createElement('h3');
          listTitle.className = 'qr-stops-title';
          listTitle.textContent = '逐站高德 App 导航直达';
          qrBody.appendChild(listTitle);

          const ol = document.createElement('ol');
          ol.className = 'qr-stops-list';
          stops.forEach((stop) => {
            const li = document.createElement('li');
            const label = document.createElement('span');
            label.textContent = `D${stop.day_number} · #${stop.order} ${stop.name}`;
            li.appendChild(label);
            if (stop.amap_nav_url) {
              const a = document.createElement('a');
              a.href = stop.amap_nav_url;
              a.target = '_blank';
              a.rel = 'noopener';
              a.textContent = '高德导航 →';
              li.appendChild(a);
            }
            ol.appendChild(li);
          });
          qrBody.appendChild(ol);
        } else if (!svgNode && !data.share_url) {
          const empty = document.createElement('p');
          empty.className = 'qr-empty';
          empty.textContent = '当前行程暂无可导航的坐标点位。';
          qrBody.appendChild(empty);
        }

        qrLoaded = true;
      } catch (err) {
        qrBody.innerHTML = '';
        const errEl = document.createElement('p');
        errEl.className = 'qr-error';
        errEl.textContent = `无法获取扫码导航信息：${err.message || '请稍后重试'}`;
        qrBody.appendChild(errEl);
      }
    });
  }

  // 4. 离线静态路线图折叠预览
  const staticDetails = document.getElementById('static-maps-details');
  const staticBody = document.getElementById('static-maps-body');
  let staticLoaded = false;

  if (staticDetails && staticBody) {
    staticDetails.addEventListener('toggle', async () => {
      if (!staticDetails.open || staticLoaded) return;
      const itineraryId = staticDetails.dataset.itineraryId;
      staticBody.innerHTML = '<p class="static-maps-hint">正在加载每日离线静态路线图…</p>';
      try {
        const resp = await fetch(`/api/v1/lbs/itineraries/${encodeURIComponent(itineraryId)}/static-maps`, {
          credentials: 'same-origin',
        });
        if (!resp.ok) {
          throw new Error(`接口暂不可用（${resp.status}）`);
        }
        const data = await resp.json();
        const days = Array.isArray(data && data.days) ? data.days.filter((d) => d && d.static_map_url) : [];
        staticBody.innerHTML = '';
        if (!days.length) {
          const empty = document.createElement('p');
          empty.className = 'static-maps-hint';
          empty.textContent = '暂无可用的静态路线图（可能未配置高德 Web 服务 Key 或缺少坐标）。';
          staticBody.appendChild(empty);
          staticLoaded = true;
          return;
        }

        const grid = document.createElement('div');
        grid.className = 'static-maps-grid';
        days.forEach((day) => {
          const card = document.createElement('figure');
          card.className = 'static-map-card';
          const cap = document.createElement('figcaption');
          cap.textContent = `第 ${day.day_number} 天离线静态路线图`;
          const img = document.createElement('img');
          img.src = day.static_map_url;
          img.alt = `第 ${day.day_number} 天离线静态路线图`;
          img.loading = 'lazy';
          card.append(cap, img);
          grid.appendChild(card);
        });
        staticBody.appendChild(grid);
        staticLoaded = true;
      } catch (err) {
        staticBody.innerHTML = '';
        const errEl = document.createElement('p');
        errEl.className = 'static-maps-hint';
        errEl.textContent = `静态路线图加载失败：${err.message || '请稍后重试'}`;
        staticBody.appendChild(errEl);
      }
    });
  }
})();
