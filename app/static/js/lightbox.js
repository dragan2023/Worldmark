/* 全站图片放大查看：给任意 <img>/<a> 加 data-lightbox 即可点击查看原图。
 *
 * - data-lightbox            ：参与放大查看
 * - data-lightbox-group="x"  ：同一组内可用左右键/按钮切换
 * - data-lightbox-src        ：原图地址（默认取 img.src 或 a.href）
 * - data-lightbox-caption    ：图注
 */
(function () {
  "use strict";

  var overlay = null;
  var image = null;
  var captionEl = null;
  var counterEl = null;
  var items = [];
  var index = 0;
  var lastFocus = null;

  function build() {
    overlay = document.createElement("div");
    overlay.className = "image-lightbox";
    overlay.setAttribute("role", "dialog");
    overlay.setAttribute("aria-modal", "true");
    overlay.setAttribute("aria-label", "图片大图预览");

    var stage = document.createElement("div");
    stage.className = "image-lightbox-stage";

    var prev = document.createElement("button");
    prev.type = "button";
    prev.className = "image-lightbox-nav is-previous";
    prev.setAttribute("aria-label", "上一张图片");
    prev.textContent = "←";

    image = document.createElement("img");
    image.className = "image-lightbox-image";
    image.alt = "";

    var next = document.createElement("button");
    next.type = "button";
    next.className = "image-lightbox-nav is-next";
    next.setAttribute("aria-label", "下一张图片");
    next.textContent = "→";

    stage.appendChild(prev);
    stage.appendChild(image);
    stage.appendChild(next);
    overlay.appendChild(stage);

    var bar = document.createElement("div");
    bar.className = "image-lightbox-bar";
    captionEl = document.createElement("p");
    captionEl.className = "image-lightbox-caption";
    counterEl = document.createElement("span");
    counterEl.className = "image-lightbox-counter";
    var close = document.createElement("button");
    close.type = "button";
    close.className = "image-lightbox-close";
    close.setAttribute("aria-label", "关闭大图");
    close.textContent = "×";
    bar.appendChild(captionEl);
    bar.appendChild(counterEl);
    bar.appendChild(close);
    overlay.appendChild(bar);

    prev.addEventListener("click", function (event) { event.stopPropagation(); step(-1); });
    next.addEventListener("click", function (event) { event.stopPropagation(); step(1); });
    close.addEventListener("click", hide);
    overlay.addEventListener("click", function (event) {
      if (event.target === overlay || event.target === stage) hide();
    });
    document.body.appendChild(overlay);
  }

  function srcOf(node) {
    return node.dataset.lightboxSrc || node.getAttribute("src") || node.getAttribute("href") || "";
  }

  function render() {
    var node = items[index];
    if (!node) return;
    image.src = srcOf(node);
    image.alt = node.dataset.lightboxCaption || node.getAttribute("alt") || "";
    var caption = node.dataset.lightboxCaption || "";
    captionEl.textContent = caption;
    captionEl.style.display = caption ? "" : "none";
    counterEl.textContent = items.length > 1 ? (index + 1) + " / " + items.length : "";
    overlay.querySelector(".is-previous").style.visibility = items.length > 1 ? "" : "hidden";
    overlay.querySelector(".is-next").style.visibility = items.length > 1 ? "" : "hidden";
  }

  function step(delta) {
    if (items.length < 2) return;
    index = (index + delta + items.length) % items.length;
    render();
  }

  function show(node) {
    if (!overlay) build();
    var group = node.dataset.lightboxGroup;
    var selector = group
      ? '[data-lightbox][data-lightbox-group="' + group + '"]'
      : "[data-lightbox]";
    items = Array.prototype.slice.call(document.querySelectorAll(selector));
    if (!items.length) items = [node];
    index = Math.max(items.indexOf(node), 0);
    lastFocus = document.activeElement;
    render();
    overlay.classList.add("is-open");
    document.body.classList.add("lightbox-open");
    overlay.querySelector(".image-lightbox-close").focus();
  }

  function hide() {
    if (!overlay) return;
    overlay.classList.remove("is-open");
    document.body.classList.remove("lightbox-open");
    image.removeAttribute("src");
    if (lastFocus && typeof lastFocus.focus === "function") lastFocus.focus();
  }

  document.addEventListener("click", function (event) {
    var target = event.target.closest("[data-lightbox]");
    if (!target) return;
    // 普通链接仍保持跳转语义，需要放大时用 data-lightbox
    event.preventDefault();
    show(target);
  });

  document.addEventListener("keydown", function (event) {
    if (!overlay || !overlay.classList.contains("is-open")) return;
    if (event.key === "Escape") hide();
    else if (event.key === "ArrowLeft") step(-1);
    else if (event.key === "ArrowRight") step(1);
  });
})();
