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

  /* Cuộn mượt xuống cuối khung chat chỉ khi luồng live / lịch sử thay đổi kích thước */
  function bindAutoScroll() {
    var pane = document.getElementById("ai-analyst-messages-pane");
    if (!pane || pane.__aiScrollBound) return;
    pane.__aiScrollBound = true;
    var rafPending = false;
    var obs = new MutationObserver(function () {
      if (rafPending) return;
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
    bindAutoScroll();
    var nodes = document.querySelectorAll("[data-live-start]");
    if (!nodes || !nodes.length) return;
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
