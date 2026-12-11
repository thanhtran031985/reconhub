/* Hỗ trợ Enter gửi / Shift+Enter xuống dòng & đếm giây realtime cho /ai-analyst. */
(function () {
  if (window.__aiAnalystKeyBound) return;
  window.__aiAnalystKeyBound = true;

  document.addEventListener(
    "keydown",
    function (e) {
      var target = e.target;
      if (!target || target.id !== "ai-analyst-question-input") return;
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
        e.preventDefault();
        var btn = document.getElementById("ai-analyst-btn-send");
        if (btn && !btn.disabled) {
          btn.click();
        }
      }
    },
    true
  );

  /* Cập nhật đồng hồ đếm giây trực tiếp cho các bước đang RUNNING */
  window.setInterval(function () {
    var nodes = document.querySelectorAll("[data-live-start]");
    if (!nodes || !nodes.length) return;
    var now = Date.now();
    for (var i = 0; i < nodes.length; i++) {
      var el = nodes[i];
      var startMs = Number(el.getAttribute("data-live-start") || 0);
      if (startMs > 0) {
        var sec = Math.max(0, (now - startMs) / 1000);
        el.textContent = sec.toFixed(1) + "s";
      }
    }
  }, 200);
})();
