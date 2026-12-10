/* 相册工作区（可复用组件）：上传 / AI 找图 / 灯箱放大查看原图与编辑说明 / 提交审核。
 *
 * 用法：
 *   var workspace = AlbumWorkspace.create(rootElement, { landmarkId: 12 });
 *   workspace.load();
 *   workspace.submit().then(function (data) { ... });
 *
 * 约定：容器内需要 [data-album-grid]、[data-album-upload]、[data-album-ai]，
 * 可选 [data-album-status]、[data-album-error]。灯箱由组件自行注入。
 */
(function () {
  "use strict";

  var KIND_LABELS = { published: "已发布", upload: "待提交", ai: "AI 下载" };
  var MAX_FILES = 12;

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  function request(method, url, body) {
    var options = { method: method };
    if (body instanceof FormData) {
      options.body = body;
    } else if (body !== undefined) {
      options.headers = { "Content-Type": "application/json" };
      options.body = JSON.stringify(body);
    }
    return fetch(url, options).then(function (response) {
      return response.json().then(function (data) {
        if (!response.ok) {
          var detail = data && data.detail ? data.detail : null;
          var text = (window.apiErrors && window.apiErrors.parse)
            ? window.apiErrors.parse(data, "请求失败（" + response.status + "）")
            : (typeof detail === "string" ? detail : "请求失败（" + response.status + "）");
          var error = new Error(text);
          error.status = response.status;
          throw error;
        }
        return data;
      });
    });
  }

  function buildLightbox(root) {
    var dialog = el("dialog", "album-lightbox");
    var body = el("div", "lightbox-body");
    var stage = el("div", "lightbox-stage");
    var image = el("img", "lightbox-image");
    image.alt = "";
    stage.appendChild(image);
    var nav = el("div", "lightbox-nav");
    var prev = el("button", "album-button", "←");
    prev.type = "button";
    prev.setAttribute("aria-label", "上一张图片");
    var counter = el("span", "lightbox-counter", "");
    var next = el("button", "album-button", "→");
    next.type = "button";
    next.setAttribute("aria-label", "下一张图片");
    nav.appendChild(prev);
    nav.appendChild(counter);
    nav.appendChild(next);
    stage.appendChild(nav);
    body.appendChild(stage);

    var form = el("form", "lightbox-form");
    form.appendChild(el("h3", null, "图片信息"));
    var fields = [
      { id: "alt", label: "图片说明（必填）", tag: "textarea", max: 300, rows: 2, required: true },
      { id: "caption", label: "图注（选填）", tag: "input", max: 500 },
      { id: "credit", label: "署名（选填）", tag: "input", max: 200, placeholder: "摄影师 / 机构" },
      { id: "license", label: "版权（选填）", tag: "input", max: 200, placeholder: "如 CC BY-SA 4.0 / 自有版权" },
      { id: "source_url", label: "来源链接（选填）", tag: "input", max: 1000, placeholder: "https://" }
    ];
    var inputs = {};
    fields.forEach(function (field) {
      var label = el("label", null, field.label);
      var input = field.tag === "textarea" ? el("textarea") : el("input");
      input.id = "album-field-" + field.id;
      input.maxLength = field.max;
      if (field.rows) input.rows = field.rows;
      if (field.placeholder) input.placeholder = field.placeholder;
      if (field.required) input.required = true;
      label.appendChild(input);
      form.appendChild(label);
      inputs[field.id] = input;
    });
    var actions = el("div", "lightbox-actions");
    var save = el("button", "primary-button", "保存");
    save.type = "submit";
    var close = el("button", "ghost-button", "关闭");
    close.type = "button";
    actions.appendChild(save);
    actions.appendChild(close);
    form.appendChild(actions);
    body.appendChild(form);
    dialog.appendChild(body);
    root.appendChild(dialog);
    return {
      dialog: dialog, image: image, form: form, inputs: inputs,
      prev: prev, next: next, counter: counter, close: close, save: save
    };
  }

  function create(root, options) {
    options = options || {};
    var statusEl = root.querySelector("[data-album-status]");
    var errorEl = root.querySelector("[data-album-error]");
    var uploadInput = root.querySelector("[data-album-upload]");
    var aiButton = root.querySelector("[data-album-ai]");
    var grid = root.querySelector("[data-album-grid]");
    var landmarkId = String(options.landmarkId || root.dataset.landmarkId || "");
    var lightbox = buildLightbox(root);

    var state = { items: [], revision: null, pending: null, busy: false, editing: -1 };

    function setStatus(text) {
      if (statusEl) statusEl.textContent = text || "";
      if (options.onStatus) options.onStatus(text || "");
    }
    function setError(text) {
      if (errorEl) errorEl.textContent = text || "";
      if (options.onError) options.onError(text || "");
    }
    function setBusy(flag) {
      state.busy = flag;
      if (uploadInput) uploadInput.disabled = flag;
      if (aiButton) aiButton.disabled = flag;
    }

    function baseUrl() { return "/api/v1/landmarks/" + landmarkId; }
    function activeItems() { return state.items.filter(function (item) { return !item.removed; }); }

    function render() {
      grid.textContent = "";
      if (!state.items.length) {
        grid.appendChild(el("p", "editor-loading",
          "相册还是空的：上传图片，或点「AI 找图」让 AI 检索候选图片。"));
        return;
      }
      state.items.forEach(function (item, index) {
        grid.appendChild(renderTile(item, index));
      });
    }

    function renderTile(item, index) {
      var tile = el("figure", "album-tile" + (item.removed ? " is-removed" : ""));
      tile.dataset.index = String(index);

      var image = el("img", "album-thumb");
      image.src = item.url;
      image.alt = item.alt || item.file;
      image.loading = "lazy";
      tile.appendChild(image);

      tile.appendChild(el("span", "album-tile-badge kind-" + item.kind, KIND_LABELS[item.kind] || item.kind));

      if (item.removed) {
        var undo = el("button", "album-tile-undo", "撤销删除");
        undo.type = "button";
        undo.addEventListener("click", function (event) {
          event.stopPropagation();
          item.removed = false;
          render();
        });
        tile.appendChild(undo);
        tile.appendChild(el("span", "album-tile-removed-tip", "提交后将从相册移除"));
        return tile;
      }

      var remove = el("button", "album-tile-remove", "×");
      remove.type = "button";
      remove.title = item.kind === "published" ? "从相册移除" : "取消这张图片";
      remove.setAttribute("aria-label", "移除图片");
      remove.addEventListener("click", function (event) {
        event.stopPropagation();
        removeItem(item, index);
      });
      tile.appendChild(remove);

      tile.addEventListener("click", function () { openLightbox(index); });
      return tile;
    }

    function removeItem(item, index) {
      setError("");
      if (item.kind === "published") {
        item.removed = true;
        render();
        return;
      }
      setBusy(true);
      setStatus("正在移除暂存图片……");
      request("DELETE", baseUrl() + "/album/editor/staged/" + encodeURIComponent(item.file))
        .then(function () {
          state.items.splice(index, 1);
          setStatus("已移除。");
          render();
        })
        .catch(function (error) { setError(error.message); })
        .finally(function () { setBusy(false); });
    }

    /* ---------- 灯箱：放大查看原图 + 编辑元数据 ---------- */

    function openLightbox(index) {
      var item = state.items[index];
      if (!item) return;
      state.editing = index;
      showLightboxItem(index);
      lightbox.dialog.showModal();
    }

    function showLightboxItem(index) {
      var item = state.items[index];
      if (!item) return;
      state.editing = index;
      lightbox.image.src = item.url;
      lightbox.image.alt = item.alt || item.file;
      lightbox.inputs.alt.value = item.alt || "";
      lightbox.inputs.caption.value = item.caption || "";
      lightbox.inputs.credit.value = item.credit || "";
      lightbox.inputs.license.value = item.license || "";
      lightbox.inputs.source_url.value = item.source_url || "";
      lightbox.counter.textContent = (index + 1) + " / " + state.items.length;
      var single = state.items.length < 2;
      lightbox.prev.style.visibility = single ? "hidden" : "";
      lightbox.next.style.visibility = single ? "hidden" : "";
    }

    function step(delta) {
      var next = state.editing + delta;
      if (next < 0 || next >= state.items.length) return;
      showLightboxItem(next);
    }

    lightbox.prev.addEventListener("click", function () { step(-1); });
    lightbox.next.addEventListener("click", function () { step(1); });
    lightbox.close.addEventListener("click", function () { lightbox.dialog.close(); });
    lightbox.form.addEventListener("submit", function (event) {
      event.preventDefault();
      if (state.editing < 0) return;
      var alt = lightbox.inputs.alt.value.trim();
      if (!alt) {
        setError("图片说明（alt）不能为空。");
        return;
      }
      var item = state.items[state.editing];
      item.alt = alt;
      item.caption = lightbox.inputs.caption.value.trim() || null;
      item.credit = lightbox.inputs.credit.value.trim() || null;
      item.license = lightbox.inputs.license.value.trim();
      item.source_url = lightbox.inputs.source_url.value.trim() || null;
      lightbox.dialog.close();
      render();
      setStatus("已保存图片信息（提交审核前不会对外展示）。");
    });

    /* ---------- 上传 / AI 找图 ---------- */

    if (uploadInput) {
      uploadInput.addEventListener("change", function () {
        if (!uploadInput.files || !uploadInput.files.length) return;
        setError("");
        var form = new FormData();
        Array.prototype.forEach.call(uploadInput.files, function (file) { form.append("files", file); });
        setBusy(true);
        setStatus("正在上传 " + uploadInput.files.length + " 张图片……");
        request("POST", baseUrl() + "/album/editor/uploads", form)
          .then(function (data) {
            data.saved.forEach(function (photo) { state.items.push(photo); });
            setStatus("已上传 " + data.saved.length + " 张。" + (data.errors.length ? "有 " + data.errors.length + " 张失败。" : ""));
            if (data.errors.length) {
              setError(data.errors.map(function (item) { return item.file + "：" + item.reason; }).join("；"));
            }
            render();
          })
          .catch(function (error) { setError(error.message); })
          .finally(function () {
            setBusy(false);
            uploadInput.value = "";
          });
      });
    }

    if (aiButton) {
      aiButton.addEventListener("click", function () {
        setError("");
        setBusy(true);
        setStatus("AI 正在生成检索词、搜索并下载图片……约需 10-40 秒。");
        request("POST", baseUrl() + "/album/editor/ai-download")
          .then(function (data) {
            data.saved.forEach(function (photo) { state.items.push(photo); });
            var lines = [];
            if (data.saved.length) lines.push("AI 已下载 " + data.saved.length + " 张候选图片，请检查内容与版权信息，不满意的直接 × 掉。");
            if (data.failures.length) lines.push(data.failures.length + " 张下载失败。");
            (data.notices || []).forEach(function (notice) { lines.push(notice); });
            setStatus(lines.join(" ") + (data.queries.length ? " 检索词：" + data.queries.join(" / ") : ""));
            if (data.failures.length) {
              setError(data.failures.slice(0, 3).map(function (item) { return item.reason; }).join("；"));
            }
            render();
          })
          .catch(function (error) { setError(error.message); })
          .finally(function () { setBusy(false); });
      });
    }

    /* ---------- 加载与提交 ---------- */

    function load() {
      return request("GET", baseUrl() + "/album/editor")
        .then(function (data) {
          state.revision = data.revision || null;
          state.pending = data.pending || null;
          var pendingFiles = state.pending ? state.pending.files || [] : null;
          var published = (data.published || []).map(function (item) {
            var copy = Object.assign({}, item);
            // 已提交审核但这次提案里被剔除的旧图，直接标记为待移除
            copy.removed = pendingFiles ? pendingFiles.indexOf(item.file) === -1 : false;
            return copy;
          });
          state.items = published.concat(data.staged || []);
          render();
          if (state.pending) {
            var when = state.pending.submitted_at ? state.pending.submitted_at.slice(0, 16).replace("T", " ") : "";
            setStatus("相册已于 " + when + " 提交审核（" + state.pending.count + " 张），管理员审核通过后才会对外展示。如需调整，修改后重新提交即可。");
          }
          return data;
        })
        .catch(function (error) {
          grid.textContent = "";
          grid.appendChild(el("p", "editor-loading", "相册加载失败：" + error.message));
          setError(error.message);
          throw error;
        });
    }

    function submit() {
      setError("");
      var payload = activeItems().map(function (item) {
        return {
          kind: item.kind,
          file: item.file,
          alt: (item.alt || "").trim(),
          caption: item.caption,
          credit: item.credit,
          license: item.license,
          source_url: item.source_url
        };
      });
      if (!payload.length) {
        setError("相册为空：请至少保留或上传一张图片。");
        return Promise.reject(new Error("empty"));
      }
      var missingAlt = payload.filter(function (item) { return !item.alt; });
      if (missingAlt.length) {
        setError("有 " + missingAlt.length + " 张图片缺少说明，点击小图补填后再提交。");
        return Promise.reject(new Error("missing-alt"));
      }
      setBusy(true);
      setStatus("正在提交相册审核……");
      return request("POST", baseUrl() + "/album/submit", {
        photos: payload,
        expected_revision: state.revision
      })
        .then(function (data) {
          return load().then(function () { return data; });
        })
        .catch(function (error) {
          setError(error.message);
          if (error.status === 409) {
            setStatus("相册已在其他窗口更新，已重新载入最新版本，请重新确认你的改动。");
            return load().then(function () { throw error; });
          }
          throw error;
        })
        .finally(function () { setBusy(false); });
    }

    return {
      load: load,
      submit: submit,
      setStatus: setStatus,
      setError: setError,
      count: function () { return activeItems().length; },
      isEmpty: function () { return activeItems().length === 0; },
      elements: { grid: grid, upload: uploadInput, ai: aiButton }
    };
  }

  window.AlbumWorkspace = { create: create, MAX_FILES: MAX_FILES };
})();
