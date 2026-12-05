/**
 * ReconHub - Saved Views / Template Controller cho Màn hình Lịch sử báo cáo (/report-runs)
 * Sử dụng AG Grid Column State API (giữ nguyên dag.AgGrid và command_bar search DB).
 */

(function() {
    var S = window.ReconTabulatorShared;

    var ctrl = {
        gridId: "report-runs-grid",
        storageKey: "reconhub_report_runs_views",
        selectId: "rruns-view-select",
        notifyId: "rruns-grid-notification",
        activeViewId: null,
        _api: null,
        _suppressEvents: false,
        _initPromise: null,

        getGridApi: function() {
            var self = this;
            if (window.dash_ag_grid && typeof window.dash_ag_grid.getApiAsync === "function") {
                return window.dash_ag_grid.getApiAsync(this.gridId).then(function(api) {
                    self._api = api;
                    return api;
                });
            }
            return new Promise(function(resolve) {
                var attempts = 0;
                function check() {
                    attempts += 1;
                    if (window.dash_ag_grid && typeof window.dash_ag_grid.getApi === "function") {
                        try {
                            var api = window.dash_ag_grid.getApi(self.gridId);
                            if (api) {
                                self._api = api;
                                resolve(api);
                                return;
                            }
                        } catch (e) {}
                    }
                    if (attempts < 60) setTimeout(check, 100);
                    else resolve(null);
                }
                check();
            });
        },

        init: function() {
            var self = this;
            if (this._initPromise) return this._initPromise;
            this._initPromise = this.getGridApi().then(function(api) {
                self._initPromise = null;
                if (!api) return null;

                self.bindGridEvents(api);
                var views = self.getViews();
                var targetView = self.activeViewId
                    ? views.find(function(v) { return v.id === self.activeViewId; })
                    : null;
                if (!targetView) {
                    targetView = views.find(function(v) { return v.isDefault; }) || views[0];
                }
                if (targetView) {
                    self.activeViewId = targetView.id;
                    if (Array.isArray(targetView.columnState) && targetView.columnState.length > 0) {
                        self.applyLayoutDirectly(targetView.columnState);
                    }
                }
                self.refreshToolbarUI(self.activeViewId);
                return api;
            }).catch(function(err) {
                self._initPromise = null;
                console.warn("[reportRunsViews] Lỗi khởi tạo:", err);
                return null;
            });
            return this._initPromise;
        },

        bindGridEvents: function(api) {
            if (!api || api._rh_rruns_bound) return;
            api._rh_rruns_bound = true;
            var self = this;
            if (typeof api.addEventListener === "function") {
                api.addEventListener("columnMoved", function(e) {
                    if (self._suppressEvents || (e && e.finished === false)) return;
                    if (e && e.source && e.source !== "uiColumnMoved" && e.source !== "uiColumnDragged") return;
                    self.showStatusNotification("Đã đổi vị trí cột. Bấm 'Lưu vị trí cột' để cập nhật template.");
                });
                api.addEventListener("columnResized", function(e) {
                    if (self._suppressEvents) return;
                    if (e && e.finished && e.source === "uiColumnDragged") {
                        self.showStatusNotification("Đã chỉnh độ rộng cột. Bấm 'Lưu vị trí cột' để lưu.");
                    }
                });
            }
        },

        getCurrentColumnLayout: function() {
            var api = this._api;
            if (!api && window.dash_ag_grid && typeof window.dash_ag_grid.getApi === "function") {
                try { api = window.dash_ag_grid.getApi(this.gridId); } catch (e) {}
            }
            if (!api || typeof api.getColumnState !== "function") return null;

            try {
                return (api.getColumnState() || []).map(function(col) {
                    var entry = { colId: col.colId, hide: !!col.hide, pinned: col.pinned || null };
                    if (col.flex != null) entry.flex = col.flex;
                    if (col.width != null) entry.width = Math.round(col.width);
                    return entry;
                }).filter(function(item) { return !!item.colId; });
            } catch (err) {
                console.warn("[reportRunsViews] Lỗi đọc columnState:", err);
                return null;
            }
        },

        applyLayoutDirectly: function(columnState) {
            var self = this;
            return this.getGridApi().then(function(api) {
                if (!api) return;
                self._suppressEvents = true;
                try {
                    if (Array.isArray(columnState) && columnState.length > 0) {
                        api.applyColumnState({ state: columnState, applyOrder: true });
                    } else {
                        api.resetColumnState();
                    }
                } catch (err) {
                    console.warn("[reportRunsViews] Lỗi applyColumnState:", err);
                } finally {
                    setTimeout(function() { self._suppressEvents = false; }, 120);
                }
            });
        },

        resetToDefault: function() {
            var self = this;
            return this.getGridApi().then(function(api) {
                if (!api) return;
                self._suppressEvents = true;
                try {
                    api.resetColumnState();
                    self.showStatusNotification("Đã khôi phục vị trí cột mặc định.");
                } finally {
                    setTimeout(function() { self._suppressEvents = false; }, 120);
                }
            });
        }
    };

    Object.assign(ctrl, S.createSavedViewMethods({
        layoutProp: "columnState",
        requireTable: false,
        selectId: "rruns-view-select",
        notifyId: "rruns-grid-notification",
        fallbackViewName: "Template cá nhân",
        getInitialDefaultLayout: function() { return null; }
    }));

    window.reportRunsViews = ctrl;
})();
