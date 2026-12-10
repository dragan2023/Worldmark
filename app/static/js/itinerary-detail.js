(() => {
  const bar = document.querySelector('#detail-status');
  if (!bar) return;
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

  if (status !== 'pending') return;

  // 后台补全时轮询状态；完成或失败都刷新一次，拿到补全后的价格与行程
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
  // 兜底：3 分钟后停止，避免页面无限请求
  window.setTimeout(() => window.clearInterval(timer), 180000);
})();
