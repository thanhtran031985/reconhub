/**
 * ops_reporter.js — Bắt lỗi JS toàn cục (throttled) + Thu thập ngữ cảnh & Dán ảnh Ctrl+V cho Global Bug Modal (Task 1004).
 */
(function () {
    "use strict";

    var MAX_ERRORS_PER_MIN = 3;
    var MAX_PASTED_IMAGES = 5;
    var _sentTimestamps = [];
    var _lastErrorKey = "";
    var _lastRequestId = null;

    function _captureRequestIdFromText(text) {
        if (!text || typeof text !== "string") return null;
        var m = text.match(/mã tham chiếu:\s*([0-9a-zA-Z_-]{6,32})/i);
        if (m && m[1]) {
            _lastRequestId = m[1];
            _syncLastReqIdStore();
            return m[1];
        }
        return null;
    }

    function _syncLastReqIdStore() {
        if (!_lastRequestId) return;
        if (window.dash_clientside && typeof window.dash_clientside.set_props === "function") {
            try {
                window.dash_clientside.set_props("global-bug-last-request-id-store", { data: _lastRequestId });
            } catch (_err) {}
        }
    }

    function _snapshotContext() {
        var path = (window.location && window.location.pathname) ? window.location.pathname : "/";
        var viewport = (window.innerWidth || 0) + "x" + (window.innerHeight || 0);
        var ua = (navigator && navigator.userAgent) ? String(navigator.userAgent).slice(0, 180) : "";
        // Quét nhanh banner lỗi đang hiện trên màn hình xem có mã tham chiếu mới không
        try {
            var alerts = document.querySelectorAll(".mantine-Alert-root, .mantine-Notification-root");
            for (var i = 0; i < alerts.length; i++) {
                _captureRequestIdFromText(alerts[i].textContent || "");
            }
        } catch (_err) {}
        return {
            page_path: path,
            browser_info: viewport + " | " + ua,
            request_id: _lastRequestId
        };
    }

    function _syncContextStore() {
        if (window.dash_clientside && typeof window.dash_clientside.set_props === "function") {
            try {
                window.dash_clientside.set_props("global-bug-context-store", { data: _snapshotContext() });
            } catch (_err) {}
        }
    }

    function _sendClientError(message, stack) {
        var msg = String(message || "").trim();
        if (!msg || msg.indexOf("ResizeObserver loop") !== -1) return;
        var now = Date.now();
        _sentTimestamps = _sentTimestamps.filter(function (ts) { return now - ts < 60000; });
        var sig = msg.slice(0, 120);
        if (_sentTimestamps.length >= MAX_ERRORS_PER_MIN && _lastErrorKey === sig) {
            return;
        }
        if (_sentTimestamps.length >= MAX_ERRORS_PER_MIN * 2) {
            return;
        }
        _sentTimestamps.push(now);
        _lastErrorKey = sig;
        var ctx = _snapshotContext();
        try {
            fetch("/api/ops-client-error", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                credentials: "same-origin",
                body: JSON.stringify({
                    message: msg.slice(0, 500),
                    stack: stack ? String(stack).slice(0, 8000) : null,
                    page_path: ctx.page_path,
                    browser_info: ctx.browser_info
                })
            })
                .then(function (r) { return r.ok ? r.json() : null; })
                .then(function (data) {
                    if (data && data.request_id) {
                        _lastRequestId = data.request_id;
                        _syncLastReqIdStore();
                    }
                })
                .catch(function () {});
        } catch (_err) {}
    }

    window.addEventListener("error", function (ev) {
        var msg = (ev && ev.message) ? ev.message : "Window script error";
        var stack = (ev && ev.error && ev.error.stack) ? ev.error.stack : (ev && ev.filename ? (ev.filename + ":" + ev.lineno) : "");
        _sendClientError(msg, stack);
    });

    window.addEventListener("unhandledrejection", function (ev) {
        var reason = ev ? ev.reason : null;
        var msg = (reason && reason.message) ? reason.message : String(reason || "Unhandled Promise Rejection");
        var stack = (reason && reason.stack) ? reason.stack : "";
        _sendClientError(msg, stack);
    });

    // Bắt click vào nút Báo lỗi để ghi nhận ngữ cảnh URL + viewport + request_id tức thì
    document.addEventListener("click", function (ev) {
        var target = ev && ev.target ? ev.target.closest("#global-btn-open-bug-report") : null;
        if (target) {
            _syncContextStore();
        }
    }, true);

    // Hỗ trợ dán ảnh Ctrl+V khi Modal Báo lỗi đang mở
    document.addEventListener("paste", function (ev) {
        var modalEl = document.getElementById("global-bug-modal-content-anchor");
        if (!modalEl || modalEl.offsetParent === null) return;
        var cd = ev.clipboardData || (ev.originalEvent && ev.originalEvent.clipboardData);
        if (!cd || !cd.items) return;

        var imgFiles = [];
        for (var i = 0; i < cd.items.length; i++) {
            var item = cd.items[i];
            if (item && item.kind === "file" && item.type && item.type.indexOf("image/") === 0) {
                var file = item.getAsFile();
                if (file) imgFiles.push(file);
            }
        }
        if (!imgFiles.length) return;
        ev.preventDefault();

        var existingList = Array.isArray(window.__reconOpsModalAttachments)
            ? window.__reconOpsModalAttachments.slice()
            : [];

        imgFiles.slice(0, Math.max(0, MAX_PASTED_IMAGES - existingList.length)).forEach(function (f, idx) {
            var reader = new FileReader();
            reader.onload = function () {
                existingList.push({
                    file_name: f.name || ("clipboard_" + Date.now() + "_" + idx + ".png"),
                    content_base64: String(reader.result || "")
                });
                existingList = existingList.slice(0, MAX_PASTED_IMAGES);
                window.__reconOpsModalAttachments = existingList;
                if (window.dash_clientside && typeof window.dash_clientside.set_props === "function") {
                    try {
                        window.dash_clientside.set_props("global-bug-attachments-store", { data: existingList });
                    } catch (_err) {}
                }
            };
            reader.readAsDataURL(f);
        });
    });

    window.__reconOpsReporter = {
        snapshotContext: _snapshotContext,
        captureRequestIdFromText: _captureRequestIdFromText
    };
})();
