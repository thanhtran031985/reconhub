/**
 * ReconHub - Tabulator Controller cho Màn hình Xem báo cáo (/reports/<id>)
 * Hỗ trợ: cột động theo báo cáo/template, kéo-thả & resize cột, lọc header,
 * dòng tổng cộng cuối bảng, và lưu View / Template cá nhân vào localStorage.
 */

(function() {
    var S = window.ReconTabulatorShared;

    var ctrl = {
        table: null,
        modalTable: null,
        storageKey: "reconhub_viewer_views_default",
        colPickerPrefix: "viewer",
        pickerBaseCols: [],
        allCoreColumnDefs: null,
        baseColumnDefs: null,
        activeViewId: "default",
        resizeObserver: null,
        modalResizeObserver: null,
        _building: false,
        _lastSortSig: "",

        _visStorageKey: function() {
            return "viewer:" + String(this.storageKey || "reconhub_viewer_views_default");
        },

        _escapeHtml: function(value) {
            return S.escapeHtml(value);
        },

        _sortSig: function(sorts) {
            if (!Array.isArray(sorts) || sorts.length === 0) return "";
            return sorts.map(function(s) {
                return String(s.field || "").toUpperCase() + ":" + String(s.direction || "").toUpperCase();
            }).join(",");
        },

        getDefaultLayout: function() {
            var base = (this.pickerBaseCols || []).map(function(c) {
                return { field: c.field, width: c.width || null };
            });
            return this._mergeLayout(base);
        },

        _mergeLayout: function(rawLayout) {
            return window.ReconTabulatorDFF
                ? window.ReconTabulatorDFF.mergeControllerLayout(
                    this._visStorageKey(),
                    rawLayout,
                    this.pickerBaseCols,
                    [],
                    { actionsPosition: "none", hasDff: false }
                )
                : rawLayout;
        },

        _syncBaseColumnDefs: function() {
            var allDefs = Array.isArray(this.allCoreColumnDefs) ? this.allCoreColumnDefs : [];
            this.baseColumnDefs = window.ReconTabulatorDFF
                ? window.ReconTabulatorDFF.buildVisibleColumnDefs(
                    this._visStorageKey(),
                    allDefs,
                    this.pickerBaseCols,
                    [],
                    { hasDff: false }
                )
                : allDefs.slice();
        },

        syncPickerColumnsBeforeApply: function() {
            this._syncBaseColumnDefs();
            if (window.ReconTabulatorDFF) {
                window.ReconTabulatorDFF.mountColumnPicker(this, "viewer", this.pickerBaseCols, [], {
                    storagePrefix: this._visStorageKey()
                });
            }
        },

        rebuildColumns: function() {
            if (!this.table || !this.allCoreColumnDefs) return;
            this._syncBaseColumnDefs();
            var currentLayout = this.getCurrentColumnLayout() || this.getDefaultLayout();
            this.applyLayoutDirectly(this._mergeLayout(currentLayout));
        },

        _defaultLayoutFromBase: function() {
            return this.getDefaultLayout();
        },

        _safeRedrawTable: function(tbl) {
            if (!tbl || !tbl.element || !tbl.element.isConnected) return;
            if (tbl.element.offsetParent === null) return;
            try {
                tbl.redraw(true);
            } catch (e) {}
        },

        _safeRedraw: function() {
            this._safeRedrawTable(this.table);
        },

        _buildColDefs: function(colsSpec, totals) {
            var self = this;
            var fewColumns = colsSpec.length > 0 && colsSpec.length <= 7;

            return colsSpec.map(function(c) {
                var field = String(c.field || "");
                var rawTitle = String(c.title || field);
                var dtype = String(c.data_type || "STRING").toUpperCase();
                var isNum = dtype === "NUMBER" || dtype === "INTEGER" || dtype === "MONEY";
                var isDate = dtype === "DATE" || dtype === "DATETIME";
                var align = c.align || (isNum ? "right" : (isDate ? "center" : "left"));

                var colDef = {
                    title: self._escapeHtml(rawTitle),
                    field: field,
                    minWidth: fewColumns ? 80 : 105,
                    hozAlign: align,
                    headerHozAlign: "center",
                    headerSort: true,
                    headerFilter: S.createHeaderInputFilter("Lọc..."),
                    formatter: function(cell) {
                        var val = cell.getValue();
                        if (val === null || val === undefined || val === "") return "";
                        var safe = self._escapeHtml(val);
                        if (isNum) {
                            return '<span class="tab-cell-num" title="' + safe + '">' + safe + "</span>";
                        }
                        return '<span title="' + safe + '">' + safe + "</span>";
                    }
                };

                if (align === "right") colDef.cssClass = "tab-cell-right";
                if (fewColumns) colDef.widthGrow = 1;
                if (totals && Object.prototype.hasOwnProperty.call(totals, field)) {
                    var totalVal = totals[field];
                    colDef.bottomCalc = function() { return totalVal; };
                    colDef.bottomCalcFormatter = function(cell) {
                        var safe = self._escapeHtml(cell.getValue());
                        return isNum ? '<span class="tab-cell-num tab-cell-total">' + safe + "</span>" : safe;
                    };
                }
                return colDef;
            });
        },

        init: function(containerId, payload) {
            var container = document.getElementById(containerId);
            if (!container || !container.isConnected || !payload || typeof Tabulator === "undefined") return;

            var self = this;
            var colsSpec = Array.isArray(payload.columns) ? payload.columns : [];
            var rows = Array.isArray(payload.rows) ? payload.rows : [];
            var totals = (payload.totals && typeof payload.totals === "object") ? payload.totals : null;
            var incomingSorts = Array.isArray(payload.sorts) ? payload.sorts : [];
            var skipToolbar = !!payload.skip_toolbar || containerId !== "viewer-tabulator-table";
            var colDefs = this._buildColDefs(colsSpec, totals);
            var fewColumns = colsSpec.length > 0 && colsSpec.length <= 7;

            if (skipToolbar) {
                if (this.modalTable) {
                    try { this.modalTable.destroy(); } catch (e) {}
                    this.modalTable = null;
                }
                container.innerHTML = "";
                var modalTbl = new Tabulator("#" + containerId, {
                    data: rows,
                    columns: colDefs,
                    layout: fewColumns ? "fitColumns" : "fitDataStretch",
                    height: "100%",
                    autoResize: false,
                    movableColumns: true,
                    resizableColumnFit: fewColumns,
                    resizableColumnGuide: true,
                    headerFilterLiveFilter: true,
                    placeholder: "Không có dữ liệu phù hợp",
                    pagination: false,
                    persistence: false
                });
                this.modalTable = modalTbl;
                modalTbl.on("tableBuilt", function() {
                    if (window.ResizeObserver) {
                        if (self.modalResizeObserver) self.modalResizeObserver.disconnect();
                        self.modalResizeObserver = new ResizeObserver(function() {
                            if (!container || !container.isConnected) {
                                if (self.modalResizeObserver) self.modalResizeObserver.disconnect();
                                return;
                            }
                            self._safeRedrawTable(self.modalTable);
                        });
                        self.modalResizeObserver.observe(container);
                    }
                    setTimeout(function() { self._safeRedrawTable(modalTbl); }, 100);
                });
                return;
            }

            this.storageKey = payload.storage_key || "reconhub_viewer_views_default";
            this.colPickerPrefix = this._visStorageKey();
            this._lastSortSig = this._sortSig(incomingSorts);
            this._building = true;
            this.allCoreColumnDefs = colDefs;
            this.pickerBaseCols = colsSpec
                .filter(function(c) { return c && c.field; })
                .map(function(c) {
                    var f = String(c.field);
                    return { field: f, label: String(c.title || f), width: null };
                });
            this._syncBaseColumnDefs();

            if (this.table) {
                try { this.table.destroy(); } catch (e) {}
                this.table = null;
            }
            container.innerHTML = "";

            var initialSort = incomingSorts
                .filter(function(s) { return s && s.field && s.direction; })
                .map(function(s) {
                    return { column: String(s.field), dir: String(s.direction).toLowerCase() === "desc" ? "desc" : "asc" };
                });

            this.table = new Tabulator("#" + containerId, {
                data: rows,
                columns: this.baseColumnDefs.slice(),
                layout: fewColumns ? "fitColumns" : "fitDataStretch",
                height: "100%",
                autoResize: false,
                movableColumns: true,
                resizableColumnFit: fewColumns,
                resizableColumnGuide: true,
                headerFilterLiveFilter: true,
                placeholder: "Không có dữ liệu phù hợp",
                pagination: false,
                persistence: false,
                initialSort: initialSort
            });

            this.table.on("tableBuilt", function() {
                try {
                    if (window.ReconTabulatorDFF) {
                        window.ReconTabulatorDFF.mountColumnPicker(self, "viewer", self.pickerBaseCols, [], {
                            storagePrefix: self._visStorageKey()
                        });
                    }
                    var views = self.getViews();
                    var defaultView = views.find(function(v) { return v.isDefault; }) || views[0];
                    if (defaultView) {
                        self.activeViewId = defaultView.id;
                        if (defaultView.id !== "default" && Array.isArray(defaultView.layout) && defaultView.layout.length > 0) {
                            self.applyLayoutDirectly(defaultView.layout);
                        }
                    }
                    self.refreshToolbarUI(self.activeViewId);

                    S.bindResizeAndSidebarRedraw(self, container, "_rh_viewer_tab_bound", function() {
                        self._safeRedraw();
                    });
                    setTimeout(function() {
                        self._safeRedraw();
                        self._building = false;
                    }, 120);
                } catch (err) {
                    self._building = false;
                    console.warn("[viewerTabulator] Lỗi tableBuilt:", err);
                }
            });

            this.table.on("dataSorting", function(sorters) {
                if (self._building || payload.client_sort_only) return;
                try {
                    var mapped = (sorters || []).slice(0, 1).map(function(s) {
                        return {
                            field: String(s.field || "").toUpperCase(),
                            direction: String(s.dir || "asc").toUpperCase()
                        };
                    }).filter(function(s) {
                        return !!s.field && (s.direction === "ASC" || s.direction === "DESC");
                    });
                    var sig = self._sortSig(mapped);
                    if (sig !== self._lastSortSig) {
                        self._lastSortSig = sig;
                        if (window.dash_clientside && typeof window.dash_clientside.set_props === "function") {
                            window.dash_clientside.set_props("viewer-tabulator-sort-trigger", {
                                data: { sorts: mapped, ts: Date.now() }
                            });
                        }
                    }
                } catch (err) {
                    console.warn("[viewerTabulator] Lỗi dataSorting:", err);
                }
            });

            S.bindColumnMoveResizeNotify(this, null);
        },

        getCurrentColumnLayout: function() {
            return S.getCurrentColumnLayout(this.table);
        },

        applyLayoutDirectly: function(layout) {
            if (!this.table || !layout || !this.baseColumnDefs) return;
            var self = this;
            try {
                var items = S.normalizeLayoutItems(layout);
                items = self._mergeLayout(items);
                if (!items.length) return;
                var reordered = S.reconcileColumns(this.baseColumnDefs, items, {
                    growField: null,
                    canRestoreWidth: function() { return true; }
                });
                this.table.setColumns(reordered);
                setTimeout(function() { self._safeRedraw(); }, 50);
                setTimeout(function() { self._safeRedraw(); }, 150);
            } catch (err) {
                console.warn("[viewerTabulator] Layout setColumns error:", err);
            }
        },

        resetToDefault: function() {
            if (this.table && this.allCoreColumnDefs) {
                if (window.ReconTabulatorDFF) {
                    window.ReconTabulatorDFF.clearVisibilityOverrides(this._visStorageKey());
                    window.ReconTabulatorDFF.mountColumnPicker(this, "viewer", this.pickerBaseCols, [], {
                        storagePrefix: this._visStorageKey()
                    });
                }
                this._syncBaseColumnDefs();
                this.applyLayoutDirectly(this.getDefaultLayout());
                this.showStatusNotification("Đã khôi phục vị trí cột mặc định.");
            }
        }
    };

    Object.assign(ctrl, S.createSavedViewMethods({
        selectId: "viewer-view-select",
        notifyId: "viewer-grid-notification",
        fallbackViewName: "Template cá nhân",
        setDefaultMsg: "Đã đặt View làm mặc định khi mở báo cáo.",
        onResetAfterDelete: function(instance) {
            instance.resetToDefault();
        }
    }));

    window.viewerTabulator = ctrl;
})();
