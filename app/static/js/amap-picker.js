/* 高德输入联想（inputtips 防抖 400ms）与逆地理（regeo）自动回填组件。
 * 接口不可用或未配置 Key 时静默降级为普通文本输入，不阻塞页面原有流程。
 */
(function () {
  "use strict";

  var STYLE_ID = "worldmark-amap-picker-style";

  function injectStyles() {
    if (document.getElementById(STYLE_ID)) return;
    var style = document.createElement("style");
    style.id = STYLE_ID;
    style.textContent = [
      ".amap-picker-wrap{position:relative;display:block;width:100%;}",
      ".amap-picker-dropdown{position:absolute;left:0;right:0;top:calc(100% + 4px);z-index:1200;",
      "background:var(--paper3,#fffdf8);border:1.5px solid var(--line2,#cfc4ad);border-radius:10px;",
      "box-shadow:0 10px 28px rgba(42,35,26,.14);max-height:260px;overflow-y:auto;padding:4px 0;list-style:none;margin:0;}",
      ".amap-picker-dropdown.hidden{display:none;}",
      ".amap-picker-item{padding:9px 14px;cursor:pointer;display:flex;flex-direction:column;gap:2px;",
      "border-bottom:1px dashed rgba(160,145,120,.25);transition:background .12s ease;}",
      ".amap-picker-item:last-child{border-bottom:none;}",
      ".amap-picker-item:hover,.amap-picker-item.is-active{background:rgba(181,56,42,.08);}",
      ".amap-picker-name{font-size:14px;font-weight:700;color:var(--ink,#221d17);}",
      ".amap-picker-meta{font-size:12px;color:var(--muted,#6b6150);}",
      ".amap-picker-hint{margin:4px 0 0;font-size:12.5px;color:var(--indigo,#33565b);}"
    ].join("");
    document.head.appendChild(style);
  }

  function reverseGeocode(lng, lat, coordType) {
    var ct = coordType || "gcj02";
    var url =
      "/api/v1/lbs/regeo?lng=" +
      encodeURIComponent(String(lng)) +
      "&lat=" +
      encodeURIComponent(String(lat)) +
      "&coord_type=" +
      encodeURIComponent(ct);
    return fetch(url, { credentials: "same-origin" })
      .then(function (resp) {
        if (!resp.ok) return null;
        return resp.json();
      })
      .catch(function () {
        return null;
      });
  }

  function fetchInputTips(keywords, city) {
    var url = "/api/v1/lbs/inputtips?keywords=" + encodeURIComponent(keywords);
    if (city) {
      url += "&city=" + encodeURIComponent(city);
    }
    return fetch(url, { credentials: "same-origin" })
      .then(function (resp) {
        if (!resp.ok) return [];
        return resp.json().then(function (data) {
          return Array.isArray(data && data.items) ? data.items : [];
        });
      })
      .catch(function () {
        return [];
      });
  }

  function parseLocation(locationStr) {
    if (!locationStr || typeof locationStr !== "string") return null;
    var parts = locationStr.split(",");
    if (parts.length !== 2) return null;
    var lng = parseFloat(parts[0]);
    var lat = parseFloat(parts[1]);
    if (!Number.isFinite(lng) || !Number.isFinite(lat)) return null;
    return { lng: lng, lat: lat };
  }

  function bindInputTips(inputEl, options) {
    if (!inputEl) return null;
    injectStyles();

    var opts = options || {};
    var debounceMs = typeof opts.debounceMs === "number" ? opts.debounceMs : 400;
    var minLength = typeof opts.minLength === "number" ? opts.minLength : 2;
    var autoRegeo = opts.autoRegeo !== false;
    var fillMode = opts.fillMode || "address"; // "address" | "name" | "none"

    var parent = inputEl.parentElement;
    if (parent && window.getComputedStyle(parent).position === "static") {
      parent.classList.add("amap-picker-wrap");
    }

    var dropdown = document.createElement("ul");
    dropdown.className = "amap-picker-dropdown hidden";
    dropdown.setAttribute("role", "listbox");
    if (parent) {
      parent.appendChild(dropdown);
    } else {
      inputEl.insertAdjacentElement("afterend", dropdown);
    }

    var timer = null;
    var reqSeq = 0;
    var currentItems = [];
    var activeIndex = -1;
    var suppressNextInput = false;

    function closeDropdown() {
      dropdown.classList.add("hidden");
      dropdown.innerHTML = "";
      currentItems = [];
      activeIndex = -1;
    }

    function updateActive() {
      var children = dropdown.querySelectorAll(".amap-picker-item");
      children.forEach(function (node, idx) {
        node.classList.toggle("is-active", idx === activeIndex);
      });
    }

    function selectItem(item) {
      if (!item) return;
      closeDropdown();

      var coords = parseLocation(item.location);
      var applyFill = function (regeo) {
        if (fillMode !== "none") {
          var nextVal = "";
          if (fillMode === "name") {
            nextVal = item.name || (regeo && regeo.formatted_address) || "";
          } else {
            nextVal =
              (regeo && regeo.formatted_address) ||
              [item.district, item.address || item.name].filter(Boolean).join(" ") ||
              item.name ||
              "";
          }
          if (nextVal) {
            suppressNextInput = true;
            inputEl.value = nextVal;
          }
        }
        if (typeof opts.onSelect === "function") {
          opts.onSelect(item, regeo);
        }
      };

      if (autoRegeo && coords) {
        reverseGeocode(coords.lng, coords.lat, "gcj02").then(applyFill);
      } else {
        applyFill(null);
      }
    }

    function renderItems(items) {
      currentItems = items || [];
      activeIndex = -1;
      dropdown.innerHTML = "";
      if (!currentItems.length) {
        dropdown.classList.add("hidden");
        return;
      }
      currentItems.forEach(function (item, idx) {
        var li = document.createElement("li");
        li.className = "amap-picker-item";
        li.setAttribute("role", "option");

        var nameEl = document.createElement("span");
        nameEl.className = "amap-picker-name";
        nameEl.textContent = item.name || item.address || "未命名地点";

        var metaParts = [item.district, item.address].filter(function (v) {
          return v && typeof v === "string";
        });
        var metaEl = document.createElement("span");
        metaEl.className = "amap-picker-meta";
        metaEl.textContent = metaParts.join(" · ") || "点击选中并自动回填";

        li.appendChild(nameEl);
        li.appendChild(metaEl);

        li.addEventListener("mousedown", function (e) {
          e.preventDefault();
          selectItem(currentItems[idx]);
        });
        dropdown.appendChild(li);
      });
      dropdown.classList.remove("hidden");
    }

    function getCity() {
      if (typeof opts.city === "function") return opts.city();
      if (opts.cityInput && opts.cityInput.value) return opts.cityInput.value.trim();
      return (opts.city || "").trim();
    }

    inputEl.addEventListener("input", function () {
      if (suppressNextInput) {
        suppressNextInput = false;
        return;
      }
      if (timer) window.clearTimeout(timer);
      var kw = (inputEl.value || "").trim();
      if (kw.length < minLength) {
        closeDropdown();
        return;
      }
      var mySeq = ++reqSeq;
      timer = window.setTimeout(function () {
        fetchInputTips(kw, getCity()).then(function (items) {
          if (mySeq !== reqSeq) return;
          renderItems(items);
        });
      }, debounceMs);
    });

    inputEl.addEventListener("keydown", function (e) {
      if (dropdown.classList.contains("hidden") || !currentItems.length) return;
      if (e.key === "ArrowDown") {
        e.preventDefault();
        activeIndex = (activeIndex + 1) % currentItems.length;
        updateActive();
      } else if (e.key === "ArrowUp") {
        e.preventDefault();
        activeIndex = activeIndex <= 0 ? currentItems.length - 1 : activeIndex - 1;
        updateActive();
      } else if (e.key === "Enter" && activeIndex >= 0) {
        e.preventDefault();
        selectItem(currentItems[activeIndex]);
      } else if (e.key === "Escape") {
        closeDropdown();
      }
    });

    inputEl.addEventListener("blur", function () {
      window.setTimeout(closeDropdown, 180);
    });

    return {
      close: closeDropdown,
      destroy: function () {
        if (timer) window.clearTimeout(timer);
        if (dropdown.parentElement) dropdown.parentElement.removeChild(dropdown);
      }
    };
  }

  window.WorldmarkAmapPicker = {
    bindInputTips: bindInputTips,
    reverseGeocode: reverseGeocode
  };
})();
