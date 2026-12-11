/* 「参与共创」页交互：
 *   1) 输入作品+地标 → AI 生成候选条目；
 *   2) 同页完善文字 + 相册（上传 / AI 找图 / 点小图看原图并填写说明）；
 *   3) 一次性提交管理员审核。
 * 支持 ?landmark_id=NN 直接进入第 2 步（编辑既有条目）。
 */
(function () {
  "use strict";

  var STEP_LABELS = {
    parse: "解析输入",
    research: "联网核实",
    compose: "生成条目",
    ground: "解析坐标",
    persist: "入库"
  };
  var STEP_STATUS_LABELS = { ok: "完成", skipped: "跳过", failed: "失败" };

  var startSection = document.getElementById("intake-start");
  var form = document.getElementById("intake-form");
  var input = document.getElementById("intake-input");
  var submitBtn = document.getElementById("intake-submit");
  var statusEl = document.getElementById("intake-status");
  var errorEl = document.getElementById("intake-error");
  var resultEl = document.getElementById("intake-result");

  var panel = document.getElementById("review-panel");
  var reviewTitle = document.getElementById("review-title");
  var reviewMeta = document.getElementById("review-meta");
  var reviewForm = document.getElementById("review-form");
  var nameInput = document.getElementById("review-name");
  var addressPickerInput = document.getElementById("review-address-picker");
  var addressHintEl = document.getElementById("review-address-hint");
  var ipTypeSelect = document.getElementById("review-ip-type");
  var descInput = document.getElementById("review-description");
  var transitInput = document.getElementById("review-transit");
  var kindInput = document.getElementById("review-kind");
  var skipPhotos = document.getElementById("review-skip-photos");
  var reviewSubmit = document.getElementById("review-submit");
  var reviewAnother = document.getElementById("review-another");
  var reviewStatus = document.getElementById("review-status");
  var reviewError = document.getElementById("review-error");
  var workspaceRoot = document.querySelector("[data-album-workspace]");
  var dupHintEl = document.getElementById("intake-duplicate-hint");
  var quotaHintEl = document.getElementById("intake-quota-hint");

  var selectedIpType = "";
  var dupTimer = null;

  var landmarkId = null;
  var workspace = null;
  var submitting = false;
  var done = false;

  function el(tag, className, text) {
    var node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = text;
    return node;
  }

  function request(method, url, body) {
    var options = { method: method };
    if (body !== undefined) {
      options.headers = { "Content-Type": "application/json" };
      options.body = JSON.stringify(body);
    }
    return fetch(url, options).then(function (response) {
      return response.json().then(function (data) {
        if (!response.ok) {
          var detail = data && data.detail ? data.detail : "请求失败（" + response.status + "）";
          if (response.status === 401) {
            window.location.href = "/login?next=" + encodeURIComponent(window.location.pathname + window.location.search);
          }
          var error = new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
          error.status = response.status;
          throw error;
        }
        return data;
      });
    });
  }

  /* ---------------- 第一步：门类选择、防重预检、额度展示与 AI 生成 ---------------- */

  function refreshQuotaHint() {
    if (!quotaHintEl) return;
    fetch("/api/v1/agent/landmarks/intake/quota", { credentials: "same-origin" })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (q) {
        if (!q) return;
        quotaHintEl.textContent = q.unlimited
          ? "管理员不限每日共创次数"
          : "今日免费 AI 共创剩余 " + q.remaining + "/" + q.limit + " 次";
      })
      .catch(function () {});
  }
  refreshQuotaHint();

  document.querySelectorAll(".type-chip").forEach(function (chip) {
    chip.addEventListener("click", function () {
      selectedIpType = chip.dataset.ipType || "";
      document.querySelectorAll(".type-chip").forEach(function (other) {
        other.classList.toggle("is-active", other === chip);
      });
    });
  });

  document.querySelectorAll(".example-chip").forEach(function (chip) {
    chip.addEventListener("click", function () {
      input.value = chip.textContent.trim();
      var exampleType = chip.dataset.ipType || "";
      if (exampleType) {
        selectedIpType = exampleType;
        document.querySelectorAll(".type-chip").forEach(function (t) {
          t.classList.toggle("is-active", (t.dataset.ipType || "") === exampleType);
        });
      }
      input.focus();
      scheduleDuplicateCheck(input.value);
    });
  });

  function scheduleDuplicateCheck(raw) {
    if (!dupHintEl) return;
    if (dupTimer) clearTimeout(dupTimer);
    var q = (raw || "").trim();
    if (q.length < 2) {
      dupHintEl.classList.add("hidden");
      dupHintEl.textContent = "";
      return;
    }
    dupTimer = setTimeout(function () {
      fetch("/api/v1/landmarks?query=" + encodeURIComponent(q) + "&page_size=3")
        .then(function (r) { return r.ok ? r.json() : null; })
        .then(function (data) {
          var items = (data && data.items) || [];
          if (!items.length) {
            dupHintEl.classList.add("hidden");
            dupHintEl.textContent = "";
            return;
          }
          dupHintEl.classList.remove("hidden");
          dupHintEl.textContent = "库内已有相似地标（请核对避免重复提交）：";
          items.forEach(function (item) {
            var a = el("a", null, "《" + item.work_title + "》" + item.name);
            a.href = "/landmarks/" + item.id;
            a.target = "_blank";
            a.rel = "noopener";
            dupHintEl.appendChild(a);
          });
        })
        .catch(function () {});
    }, 450);
  }

  if (input) {
    input.addEventListener("input", function () { scheduleDuplicateCheck(input.value); });
  }

  function consumeIntakeStream(text, ipType, onStep) {
    var payloadBody = { input: text };
    if (ipType) payloadBody.ip_type = ipType;
    return fetch("/api/v1/agent/landmarks/intake/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json", Accept: "text/event-stream" },
      body: JSON.stringify(payloadBody)
    }).then(function (response) {
      if (!response.ok) {
        return response.json().catch(function () { return {}; }).then(function (data) {
          var detail = data && data.detail ? data.detail : "请求失败（" + response.status + "）";
          if (response.status === 401) {
            window.location.href = "/login?next=" + encodeURIComponent(window.location.pathname + window.location.search);
          }
          var error = new Error(typeof detail === "string" ? detail : JSON.stringify(detail));
          error.status = response.status;
          throw error;
        });
      }
      if (!response.body || !response.body.getReader) {
        return request("POST", "/api/v1/agent/landmarks/intake", payloadBody);
      }
      var reader = response.body.getReader();
      var decoder = new TextDecoder("utf-8");
      var buffer = "";
      var finalResult = null;

      function processBlock(block) {
        var eventName = "message";
        var dataLines = [];
        block.split(/\r?\n/).forEach(function (line) {
          if (line.indexOf("event:") === 0) {
            eventName = line.slice(6).trim();
          } else if (line.indexOf("data:") === 0) {
            dataLines.push(line.slice(5).trim());
          }
        });
        if (!dataLines.length) return;
        var payload = JSON.parse(dataLines.join("\n"));
        if (eventName === "step" && onStep) {
          onStep(payload);
        } else if (eventName === "result") {
          finalResult = payload;
        } else if (eventName === "error") {
          var err = new Error(payload.detail || "一键入库失败");
          err.status = payload.status_code || 500;
          throw err;
        }
      }

      function pump() {
        return reader.read().then(function (chunk) {
          if (chunk.done) {
            if (buffer.trim()) processBlock(buffer);
            if (!finalResult) throw new Error("未收到入库结果，请重试。");
            return finalResult;
          }
          buffer += decoder.decode(chunk.value, { stream: true });
          var parts = buffer.split(/\r?\n\r?\n/);
          buffer = parts.pop() || "";
          parts.forEach(function (part) {
            if (part.trim()) processBlock(part);
          });
          return pump();
        });
      }
      return pump();
    });
  }

  if (form) {
    form.addEventListener("submit", function (event) {
      event.preventDefault();
      var text = input.value.trim();
      if (!text) {
        errorEl.textContent = "请先输入作品名与地标名。";
        return;
      }
      submitBtn.disabled = true;
      errorEl.textContent = "";
      resultEl.classList.add("hidden");
      resultEl.textContent = "";
      statusEl.textContent = "AI 正在解析输入…";
      statusEl.classList.add("is-busy");
      var finishedSteps = [];

      consumeIntakeStream(text, selectedIpType, function (step) {
        var label = STEP_LABELS[step.name] || step.name;
        var state = STEP_STATUS_LABELS[step.status] || step.status;
        finishedSteps.push(label + "（" + state + "）");
        statusEl.textContent = "处理进度：" + finishedSteps.join(" → ") + " …";
      })
        .then(function (data) {
          statusEl.textContent = "";
          statusEl.classList.remove("is-busy");
          refreshQuotaHint();
          renderResult(data);
          openReview(data.landmark_id, {
            title: data.landmark_name,
            meta: "《" + data.work_title + "》 · " + ipTypeLabel(data.ip_type) + (data.address ? " · " + data.address : ""),
            name: data.landmark_name,
            address: data.address || "",
            ip_type: data.ip_type,
            description: data.description,
            transit: "",
            kind: ""
          });
        })
        .catch(function (error) {
          statusEl.textContent = "";
          statusEl.classList.remove("is-busy");
          if (error.status === 503) {
            errorEl.textContent = "平台 AI 共创服务暂时繁忙或暂未就绪，请稍后重试。";
          } else {
            errorEl.textContent = error.message;
          }
        })
        .finally(function () {
          submitBtn.disabled = false;
          statusEl.classList.remove("is-busy");
        });
    });
  }

  function renderResult(data) {
    resultEl.classList.remove("hidden");
    resultEl.textContent = "";

    var head = el("div", "result-head");
    var titleBox = el("div", "result-title");
    titleBox.appendChild(el("h2", null, data.landmark_name));
    titleBox.appendChild(el("p", "result-subtitle", "《" + data.work_title + "》 · " + ipTypeLabel(data.ip_type)));
    head.appendChild(titleBox);
    head.appendChild(el("span", "badge result-badge seal-stamp", "AI 已生成 · 待提交审核"));
    resultEl.appendChild(head);

    var facts = el("dl", "result-facts");
    addFact(facts, "现实地址", data.address);
    addFact(
      facts,
      "坐标",
      data.latitude !== null && data.latitude !== undefined
        ? data.latitude.toFixed(6) + ", " + data.longitude.toFixed(6) + "（WGS-84）"
        : "未能解析（已留空待人工补全）"
    );
    addFact(facts, "来源", "");
    resultEl.appendChild(facts);

    if (data.source_url) {
      var sourceLink = el("a", "result-source", data.source_url);
      sourceLink.href = data.source_url;
      sourceLink.target = "_blank";
      sourceLink.rel = "noopener";
      resultEl.querySelector(".result-facts").appendChild(sourceLink);
    }

    var descBox = el("div", "result-description");
    descBox.appendChild(el("h3", null, "AI 生成的三段式简介（可在下方修改）"));
    String(data.description || "").split("\n").forEach(function (paragraph) {
      if (paragraph.trim()) descBox.appendChild(el("p", null, paragraph.trim()));
    });
    resultEl.appendChild(descBox);

    if (data.warnings && data.warnings.length) {
      var warnBox = el("div", "result-warnings");
      warnBox.appendChild(el("h3", null, "⚠️ 需要注意"));
      data.warnings.forEach(function (warning) { warnBox.appendChild(el("p", null, warning)); });
      resultEl.appendChild(warnBox);
    }

    var stepsBox = el("details", "result-steps");
    stepsBox.appendChild(el("summary", null, "查看 AI 执行过程"));
    var stepsList = el("ul");
    (data.steps || []).forEach(function (step) {
      stepsList.appendChild(el("li", null,
        (STEP_LABELS[step.name] || step.name) + "：" +
        (STEP_STATUS_LABELS[step.status] || step.status) +
        (step.detail ? "（" + step.detail + "）" : "")));
    });
    stepsBox.appendChild(stepsList);
    resultEl.appendChild(stepsBox);
  }

  function addFact(dl, label, value) {
    dl.appendChild(el("dt", null, label));
    dl.appendChild(el("dd", null, value));
  }

  function ipTypeLabel(value) {
    return {
      literature: "文学",
      game: "游戏",
      screen: "影视",
      anime: "动漫",
      history: "史韵",
      music: "音律",
      folklore: "非遗"
    }[value] || value;
  }

  /* ---------------- 第二步：完善文字 + 相册，提交审核 ---------------- */

  function openReview(id, preset) {
    landmarkId = id;
    if (startSection) startSection.classList.add("hidden");
    panel.classList.remove("hidden");
    reviewTitle.textContent = "完善并提交审核";
    reviewMeta.textContent = preset.meta || "";
    nameInput.value = preset.name || "";
    if (addressPickerInput) addressPickerInput.value = preset.address || "";
    if (addressHintEl) addressHintEl.textContent = "";
    if (ipTypeSelect && preset.ip_type) ipTypeSelect.value = preset.ip_type;
    descInput.value = preset.description || "";
    transitInput.value = preset.transit || "";
    kindInput.value = preset.kind || "";
    if (workspaceRoot) workspaceRoot.dataset.landmarkId = String(id);
    workspace = window.AlbumWorkspace.create(workspaceRoot, { landmarkId: id });
    workspace.load().catch(function () { /* 错误已在工作区内展示 */ });
    scrollToPanel();
  }

  /** 滚动到审核区，并让开高度不定的固定页头。 */
  function scrollToPanel() {
    var header = document.querySelector(".site-header");
    var offset = (header ? header.getBoundingClientRect().height : 0) + 16;
    var top = panel.getBoundingClientRect().top + window.scrollY - offset;
    window.scrollTo({ top: Math.max(top, 0), behavior: "smooth" });
  }

  function enterEditMode(id) {
    return request("GET", "/api/v1/landmarks/" + id + "/content")
      .then(function (data) {
        openReview(id, {
          title: data.name,
          meta: data.published
            ? "当前状态：已发布 · 修改后需重新审核"
            : data.verification_status === "rejected"
              ? "当前状态：已驳回 · 修改后可重新提交"
              : "当前状态：待审核 · 可继续完善后重新提交",
          name: data.name,
          ip_type: data.ip_type,
          description: data.description,
          transit: data.transit_text,
          kind: data.landmark_kind
        });
      })
      .catch(function (error) {
        if (startSection) {
          startSection.classList.remove("hidden");
          errorEl.textContent = "无法编辑该条目：" + error.message;
        }
      });
  }

  function saveContent() {
    var payload = {
      name: nameInput.value.trim(),
      description: descInput.value.trim(),
      transit_text: transitInput.value.trim(),
      landmark_kind: kindInput.value.trim()
    };
    if (ipTypeSelect && ipTypeSelect.value) {
      payload.ip_type = ipTypeSelect.value;
    }
    return request("PATCH", "/api/v1/landmarks/" + landmarkId + "/content", payload).catch(function (error) {
      // 内容未改动时后端返回 422「没有需要修改的内容」，不算失败
      if (error.status === 422 && error.message.indexOf("没有需要修改") !== -1) return null;
      throw error;
    });
  }

  if (reviewSubmit) {
    reviewSubmit.addEventListener("click", function () {
      if (submitting || done) return;
      reviewError.textContent = "";
      reviewStatus.textContent = "";
      if (!nameInput.value.trim()) {
        reviewError.textContent = "地标名称不能为空。";
        return;
      }
      if (!descInput.value.trim()) {
        reviewError.textContent = "简介不能为空。";
        return;
      }
      var wantPhotos = !(skipPhotos && skipPhotos.checked);
      if (wantPhotos && workspace && workspace.isEmpty()) {
        reviewError.textContent = "相册还没有图片：请上传或点「AI 找图」；若确实没有可用图片，可勾选下方「仅提交文字内容」。";
        return;
      }
      var count = workspace ? workspace.count() : 0;
      var message = wantPhotos
        ? "确认提交审核？文字内容与相册（" + count + " 张）将一起送审，审核通过后才会公开。"
        : "确认仅提交文字内容？相册暂不提交。";
      if (!window.confirm(message)) return;

      submitting = true;
      reviewSubmit.disabled = true;
      reviewStatus.textContent = "正在保存文字内容……";
      saveContent()
        .then(function () {
          if (!wantPhotos || !workspace) return null;
          reviewStatus.textContent = "正在提交相册审核……";
          return workspace.submit();
        })
        .then(function (albumResult) {
          submitting = false;
          done = true;
          var lines = ["✓ 已提交审核。"];
          if (albumResult && albumResult.pending_count) {
            lines.push("相册 " + albumResult.pending_count + " 张待管理员审核；");
          }
          lines.push("审核通过并上架后，1 张「山河行帖」（1 天 Pro + 30 积分）将自动发放至你的卡包！");
          reviewStatus.textContent = lines.join("");
          reviewSubmit.textContent = "已提交审核";
          if (reviewAnother) reviewAnother.classList.remove("hidden");
          if (skipPhotos) skipPhotos.disabled = true;
          if (ipTypeSelect) ipTypeSelect.disabled = true;
          nameInput.readOnly = true;
          descInput.readOnly = true;
          transitInput.readOnly = true;
          kindInput.readOnly = true;
        })
        .catch(function (error) {
          submitting = false;
          reviewSubmit.disabled = false;
          reviewStatus.textContent = "";
          reviewError.textContent = "提交失败：" + error.message;
        });
    });
  }

  if (reviewForm) {
    reviewForm.addEventListener("submit", function (event) { event.preventDefault(); });
  }

  function formatPickerHint(item, regeo) {
    if (regeo && regeo.formatted_address) {
      var region = [regeo.province, regeo.city, regeo.district].filter(Boolean).join(" / ");
      return "已核对标准地址：" + regeo.formatted_address + (region ? "（" + region + "）" : "");
    }
    if (item && (item.district || item.address)) {
      return "已选地点：" + [item.district, item.address || item.name].filter(Boolean).join(" · ");
    }
    return "";
  }

  if (window.WorldmarkAmapPicker) {
    if (addressPickerInput) {
      window.WorldmarkAmapPicker.bindInputTips(addressPickerInput, {
        debounceMs: 400,
        fillMode: "address",
        onSelect: function (item, regeo) {
          if (addressHintEl) {
            addressHintEl.textContent = formatPickerHint(item, regeo);
          }
          if (nameInput && !nameInput.value.trim() && item && item.name) {
            nameInput.value = item.name;
          }
        }
      });
    }
    if (nameInput) {
      window.WorldmarkAmapPicker.bindInputTips(nameInput, {
        debounceMs: 400,
        fillMode: "name",
        onSelect: function (item, regeo) {
          if (addressPickerInput) {
            var stdAddr = (regeo && regeo.formatted_address) ||
              [item && item.district, (item && (item.address || item.name))].filter(Boolean).join(" ");
            if (stdAddr) addressPickerInput.value = stdAddr;
          }
          if (addressHintEl) {
            addressHintEl.textContent = formatPickerHint(item, regeo);
          }
        }
      });
    }
  }

  /* ---------------- 启动 ---------------- */
  var editId = document.body.dataset.editLandmarkId;
  if (editId) {
    enterEditMode(editId);
  }
})();
