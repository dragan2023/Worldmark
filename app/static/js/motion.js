/* 山河印迹 · 动效层脚本
   05 卷轴展开 / 06 墨滴加载 / 08 数字滚动
   页面级动效（01 钤印、02 水墨、03 卡片、04 朱笔、07 脉冲）纯 CSS，见 site.css 与各页样式。

   渐进增强原则：本脚本未执行时页面保持完全静态，且所有内容可见、数字显示真实值。 */
(function () {
  "use strict";

  var root = document.documentElement;
  var reduceMotion = !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);

  /* ============================================================
     05 卷轴展开
     只有观察器建好之后才给 <html> 加 has-reveal，避免 JS 失败导致内容被永久隐藏。
     动画结束后移除 data-reveal：clip-path 会裁掉 box-shadow，不能长期挂着。
     ============================================================ */
  var REVEAL_SELECTORS = [
    ".section-heading",
    ".catalog-toolbar",
    ".catalog-filters",
    ".module-grid > article",
    ".landmark-grid > .landmark-card",
    ".contribution-records > .contribution-record",
  ];

  function setupReveal() {
    if (reduceMotion) return;

    var targets = [];
    var viewportBottom = window.innerHeight;
    REVEAL_SELECTORS.forEach(function (selector) {
      Array.prototype.forEach.call(document.querySelectorAll(selector), function (node) {
        if (node.hasAttribute("data-reveal")) return;
        /* 首屏内已经可见的内容不做展开动画：否则首屏会白近 1 秒 */
        if (node.getBoundingClientRect().top < viewportBottom) return;
        targets.push(node);
      });
    });
    if (!targets.length) return;

    targets.forEach(function (node, index) {
      node.setAttribute("data-reveal", "");
      node.style.setProperty("--reveal-i", String(index % 6));
    });
    root.classList.add("has-reveal");

    function settle(node) {
      node.removeAttribute("data-reveal");
      node.classList.remove("is-in");
      node.style.removeProperty("--reveal-i");
    }

    function reveal(node) {
      if (!node.hasAttribute("data-reveal") || node.classList.contains("is-in")) return;
      node.classList.add("is-in");
      node.addEventListener("transitionend", function onEnd(event) {
        if (event.target !== node || event.propertyName !== "clip-path") return;
        node.removeEventListener("transitionend", onEnd);
        settle(node);
      });
      window.setTimeout(function () { settle(node); }, 1400);
    }

    /* 用几何位置判定，而不是 IntersectionObserver：
       clip-path 把元素自身裁成零面积，IntersectionObserver 会一直判定「不相交」，
       导致元素永远不展开（实测：11 张卡片只有首屏 3 张能显示）。 */
    var ticking = false;
    function check() {
      ticking = false;
      var height = window.innerHeight;
      for (var i = targets.length - 1; i >= 0; i -= 1) {
        var node = targets[i];
        if (!node.hasAttribute("data-reveal")) { targets.splice(i, 1); continue; }
        var rect = node.getBoundingClientRect();
        if (rect.top < height * 0.94 && rect.bottom > 0) {
          reveal(node);
          targets.splice(i, 1);
        }
      }
      if (!targets.length) {
        window.removeEventListener("scroll", onScroll);
        window.removeEventListener("resize", onScroll);
      }
    }
    function onScroll() {
      if (ticking) return;
      ticking = true;
      window.requestAnimationFrame(check);
    }

    window.addEventListener("scroll", onScroll, { passive: true });
    window.addEventListener("resize", onScroll, { passive: true });
    check();

    /* 键盘用户：焦点进入尚未展开的块时立即展开，不让内容挡在隐藏态 */
    document.addEventListener("focusin", function (event) {
      targets.forEach(function (node) {
        if (node.contains(event.target)) reveal(node);
      });
    });

    /* 兜底：6 秒后仍在视口内却没展开的块，直接放出来 */
    window.setTimeout(function () {
      targets.forEach(function (node) {
        if (!node.hasAttribute("data-reveal")) return;
        var rect = node.getBoundingClientRect();
        if (rect.top < window.innerHeight && rect.bottom > 0) reveal(node);
      });
    }, 6000);
  }

  /* ============================================================
     06 墨滴加载
     给既有的「正在加载…」占位与 .is-busy 状态前置三滴墨。
     占位节点常被页面脚本新增/重写，所以用 MutationObserver 跟随。
     ============================================================ */
  var LOADING_SELECTOR = ".keys-loading, .editor-loading, .config-loading";

  function makeInkDots() {
    var wrap = document.createElement("span");
    wrap.className = "ink-dots";
    wrap.setAttribute("aria-hidden", "true");
    for (var i = 0; i < 3; i += 1) wrap.appendChild(document.createElement("i"));
    return wrap;
  }

  function decorateLoading(node) {
    if (!node || node.nodeType !== 1 || !node.classList) return;
    var wants = node.matches(LOADING_SELECTOR) || node.classList.contains("is-busy");
    var dots = node.querySelector(":scope > .ink-dots");
    if (wants && !dots) node.insertBefore(makeInkDots(), node.firstChild);
    else if (!wants && dots) dots.remove();
  }

  function scanLoading(node) {
    if (!node || node.nodeType !== 1) return;
    decorateLoading(node);
    var found = node.querySelectorAll(LOADING_SELECTOR + ", .is-busy");
    Array.prototype.forEach.call(found, decorateLoading);
  }

  function setupLoading() {
    scanLoading(document.body);
    if (!("MutationObserver" in window)) return;

    var queue = [];
    var scheduled = false;
    var observer = new MutationObserver(function (records) {
      Array.prototype.push.apply(queue, records);
      if (scheduled) return;
      scheduled = true;
      window.requestAnimationFrame(function () {
        var batch = queue.splice(0, queue.length);
        scheduled = false;
        batch.forEach(function (record) {
          if (record.type === "attributes") {
            decorateLoading(record.target);
            return;
          }
          Array.prototype.forEach.call(record.addedNodes, scanLoading);
        });
      });
    });
    observer.observe(document.body, {
      childList: true,
      subtree: true,
      attributes: true,
      attributeFilter: ["class"],
    });
  }

  /* ============================================================
     08 数字滚动
     数值由服务端渲染在 textContent 里，本函数只在动效可用时从 0 滚到真实值；
     不改变数字格式（服务端写 1286，这里也写 1286，不加千分位）。
     ============================================================ */
  function setupCounters() {
    var nodes = document.querySelectorAll("[data-count]");
    if (!nodes.length || reduceMotion || !("IntersectionObserver" in window)) return;

    function run(node) {
      var raw = node.getAttribute("data-count");
      var target = parseInt(raw, 10);
      if (!isFinite(target)) return;
      var duration = 950;
      var start = null;
      node.textContent = "0";
      function step(now) {
        if (start === null) start = now;
        var progress = Math.min((now - start) / duration, 1);
        var eased = 1 - Math.pow(1 - progress, 3);
        node.textContent = String(Math.round(target * eased));
        if (progress < 1) window.requestAnimationFrame(step);
        else node.textContent = raw;
      }
      window.requestAnimationFrame(step);
    }

    var observer = new IntersectionObserver(function (entries) {
      entries.forEach(function (entry) {
        if (!entry.isIntersecting) return;
        observer.unobserve(entry.target);
        run(entry.target);
      });
    }, { threshold: 0.5 });
    Array.prototype.forEach.call(nodes, function (node) { observer.observe(node); });
  }

  function boot() {
    setupReveal();
    setupLoading();
    setupCounters();
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", boot);
  else boot();
})();
