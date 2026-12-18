/* Hỗ trợ Enter/Click gửi (chống gửi trùng, phản hồi tức thì), cuộn mượt vùng live & đếm giây nhẹ cho /ai-analyst. */
(function () {
  if (window.__aiAnalystKeyBound) return;
  window.__aiAnalystKeyBound = true;

  function markSendInFlight(btn) {
    btn.dataset.inFlight = "1";
    btn.classList.add("is-sending");
    window.setTimeout(function () {
      if (btn) {
        btn.dataset.inFlight = "0";
        btn.classList.remove("is-sending");
      }
    }, 1500);
  }

  document.addEventListener(
    "keydown",
    function (e) {
      var target = e.target;
      if (!target || target.id !== "ai-analyst-question-input") return;
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
        e.preventDefault();
        var btn = document.getElementById("ai-analyst-btn-send");
        if (!btn || btn.disabled || btn.dataset.inFlight === "1") return;
        if (!String(target.value || "").trim()) return;
        btn.click();
      }
    },
    true
  );

  document.addEventListener(
    "click",
    function (e) {
      var target = e.target;
      var btn = target && target.closest ? target.closest("#ai-analyst-btn-send") : null;
      if (!btn) return;
      if (btn.disabled || btn.dataset.inFlight === "1") {
        e.preventDefault();
        e.stopImmediatePropagation();
        return;
      }
      var input = document.getElementById("ai-analyst-question-input");
      if (!input || !String(input.value || "").trim()) return;
      window.setTimeout(function () {
        markSendInFlight(btn);
      }, 0);
    },
    true
  );

  /* Đóng/mở tức thì Sidebar & Slider Kiểm chứng SQL (0ms, không qua server, bền vững khi toolbar re-render) */
  function setDashClass(id, nextClass) {
    var el = document.getElementById(id);
    if (!el) return;
    if (window.dash_clientside && typeof window.dash_clientside.set_props === "function") {
      window.dash_clientside.set_props(id, { className: nextClass });
    } else {
      el.className = nextClass;
    }
  }

  document.addEventListener("click", function (e) {
    var target = e.target;
    if (!target || !target.closest) return;
    if (target.closest("#ai-analyst-btn-toggle-sidebar")) {
      var sb = document.getElementById("ai-analyst-sidebar");
      if (sb) {
        var isClosed = sb.classList.contains("ai-analyst-sidebar-closed");
        setDashClass(
          "ai-analyst-sidebar",
          isClosed ? "ai-analyst-sidebar" : "ai-analyst-sidebar ai-analyst-sidebar-closed"
        );
      }
      return;
    }
    if (target.closest("#ai-analyst-btn-toggle-sql-slider")) {
      var sl = document.getElementById("ai-analyst-sql-slider");
      if (sl) {
        var isClosedSl = sl.classList.contains("ai-analyst-slider-closed");
        setDashClass(
          "ai-analyst-sql-slider",
          isClosedSl ? "ai-analyst-sql-slider" : "ai-analyst-sql-slider ai-analyst-slider-closed"
        );
      }
      return;
    }
    if (target.closest("#ai-analyst-btn-close-sql-slider")) {
      setDashClass("ai-analyst-sql-slider", "ai-analyst-sql-slider ai-analyst-slider-closed");
    }
  });

  /* Cuộn mượt xuống cuối khung chat khi luồng live đổi và người dùng đang ở gần đáy (tránh giật scroll khi đọc lịch sử) */
  function bindAutoScroll() {
    var pane = document.getElementById("ai-analyst-messages-pane");
    if (!pane || pane.__aiScrollBound) return;
    pane.__aiScrollBound = true;
    var rafPending = false;
    var obs = new MutationObserver(function () {
      if (rafPending) return;
      var distFromBottom = pane.scrollHeight - pane.scrollTop - pane.clientHeight;
      if (distFromBottom > 180) return;
      rafPending = true;
      window.requestAnimationFrame(function () {
        rafPending = false;
        pane.scrollTop = pane.scrollHeight;
      });
    });
    var liveHost = document.getElementById("ai-analyst-live-progress-host");
    if (liveHost) {
      obs.observe(liveHost, { childList: true });
    }
  }

  /* Cập nhật đồng hồ đếm giây trực tiếp (250ms, chỉ ghi DOM khi chuỗi thực sự đổi) */
  window.setInterval(function () {
    var nodes = document.querySelectorAll("[data-live-start]");
    if (!nodes || !nodes.length) return;
    bindAutoScroll();
    var now = Date.now();
    for (var i = 0; i < nodes.length; i++) {
      var el = nodes[i];
      var startMs = Number(el.getAttribute("data-live-start") || 0);
      if (startMs > 0) {
        var nextTxt = Math.max(0, (now - startMs) / 1000).toFixed(1) + "s";
        if (el.textContent !== nextTxt) {
          el.textContent = nextTxt;
        }
      }
    }
  }, 250);
})();
