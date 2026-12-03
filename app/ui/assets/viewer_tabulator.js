/**
 * ReconHub - Tabulator Controller cho Màn hình Xem báo cáo (/reports/<id>)
 * Hỗ trợ: cột động theo báo cáo/template, kéo-thả & resize cột, lọc header,
 * dòng tổng cộng cuối bảng, và lưu View / Template cá nhân vào localStorage.
 */

window.viewerTabulator = {
    table: null,
    modalTable: null,
    storageKey: "reconhub_viewer_views_default",
    baseColumnDefs: null,
    activeViewId: "default",
    resizeObserver: null,
    modalResizeObserver: null,
    _building: false,
    _lastSortSig: "",

    _escapeHtml: function(value) {
        if (value === null || value === undefined) return "";
        return String(value)
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;")
            .replace(/'/g, "&#39;");
    },

    _sortSig: function(sorts) {
        if (!Array.isArray(sorts) || sorts.length === 0) return "";
        return sorts.map(function(s) {
            return String(s.field || "").toUpperCase() + ":" + String(s.direction || "").toUpperCase();
        }).join(",");
    },

    _defaultLayoutFromBase: function() {
        if (!Array.isArray(this.baseColumnDefs)) return [];
        return this.baseColumnDefs.map(function(c) {
            return { field: c.field, width: c.width || null };
        }).filter(function(item) {
            return !!item.field;
        });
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
        function createHeaderInputFilter(placeholder) {
            return function(cell, onRendered, success) {
                var input = document.createElement("input");
                input.type = "text";
                input.placeholder = placeholder || "Lọc...";
                input.className = "tab-fluent-filter-input";

                input.addEventListener("mousedown", function(e) { e.stopPropagation(); });
                input.addEventListener("click", function(e) { e.stopPropagation(); });
                input.addEventListener("keydown", function(e) { e.stopPropagation(); });

                input.addEventListener("input", function() {
                    success(input.value);
                });
                return input;
            };
        }

        var fewColumns = colsSpec.length > 0 && colsSpec.length <= 7;

        return colsSpec.map(function(c) {
            var field = String(c.field || "");
            var title = String(c.title || field);
            var dtype = String(c.data_type || "STRING").toUpperCase();
            var isNum = dtype === "NUMBER" || dtype === "INTEGER" || dtype === "MONEY";
            var isDate = dtype === "DATE" || dtype === "DATETIME";
            var align = c.align || (isNum ? "right" : (isDate ? "center" : "left"));

            var colDef = {
                title: title,
                field: field,
                minWidth: fewColumns ? 80 : 105,
                hozAlign: align,
                headerHozAlign: "center",
                headerSort: true,
                headerFilter: createHeaderInputFilter("Lọc..."),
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

            if (align === "right") {
                colDef.cssClass = "tab-cell-right";
            }
            if (fewColumns) {
                colDef.widthGrow = 1;
            }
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
        if (!container || !container.isConnected || !payload) return;

        if (typeof Tabulator === "undefined") {
            console.error("[viewerTabulator] Thư viện Tabulator chưa sẵn sàng.");
            return;
        }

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
                    if (self.modalResizeObserver) {
                        self.modalResizeObserver.disconnect();
                    }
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
        this._lastSortSig = this._sortSig(incomingSorts);
        this._building = true;
        this.baseColumnDefs = colDefs;

        if (this.table) {
            try {
                this.table.destroy();
            } catch (e) {}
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
                var views = self.getViews();
                var defaultView = views.find(function(v) { return v.isDefault; }) || views[0];
                if (defaultView) {
                    self.activeViewId = defaultView.id;
                    if (defaultView.id !== "default" && Array.isArray(defaultView.layout) && defaultView.layout.length > 0) {
                        self.applyLayoutDirectly(defaultView.layout);
                    }
                }
                self.refreshToolbarUI(self.activeViewId);

                if (window.ResizeObserver) {
                    if (self.resizeObserver) {
                        self.resizeObserver.disconnect();
                    }
                    self.resizeObserver = new ResizeObserver(function() {
                        if (!container || !container.isConnected) {
                            if (self.resizeObserver) self.resizeObserver.disconnect();
                            return;
                        }
                        self._safeRedraw();
                    });
                    self.resizeObserver.observe(container);
                }

                var toggleBtn = document.getElementById("app-sidebar-toggle-btn");
                if (toggleBtn && !toggleBtn._rh_viewer_tab_bound) {
                    toggleBtn._rh_viewer_tab_bound = true;
                    toggleBtn.addEventListener("click", function() {
                        setTimeout(function() { self._safeRedraw(); }, 50);
                        setTimeout(function() { self._safeRedraw(); }, 150);
                        setTimeout(function() { self._safeRedraw(); }, 350);
                    });
                }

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

        this.table.on("columnMoved", function() {
            if (self._building) return;
            self.showStatusNotification("Đã đổi vị trí cột. Bấm 'Lưu vị trí cột' để cập nhật template.");
        });

        this.table.on("columnResized", function() {
            if (self._building) return;
            self.showStatusNotification("Đã chỉnh độ rộng cột. Bấm 'Lưu vị trí cột' để lưu.");
        });
    },

    getCurrentColumnLayout: function() {
        if (!this.table) return null;
        try {
            return this.table.getColumns().map(function(c) {
                return {
                    field: c.getField(),
                    width: Math.round(c.getWidth())
                };
            }).filter(function(item) {
                return !!item.field;
            });
        } catch (err) {
            return null;
        }
    },

    applyLayoutDirectly: function(layout) {
        if (!this.table || !layout || !this.baseColumnDefs) return;
        var self = this;
        try {
            var items = Array.isArray(layout) ? layout.map(function(item) {
                if (typeof item === "string") return { field: item, width: null };
                return item;
            }).filter(function(it) { return it && it.field; }) : [];

            if (items.length === 0) return;

            var colMap = {};
            this.baseColumnDefs.forEach(function(c) {
                if (c.field) colMap[c.field] = Object.assign({}, c);
            });

            var reordered = [];
            items.forEach(function(it) {
                var f = it.field;
                if (colMap[f]) {
                    var col = colMap[f];
                    if (it.width && it.width > 30) {
                        col.width = it.width;
                    }
                    reordered.push(col);
                    delete colMap[f];
                }
            });

            for (var k in colMap) {
                if (Object.prototype.hasOwnProperty.call(colMap, k)) {
                    reordered.push(colMap[k]);
                }
            }

            this.table.setColumns(reordered);
            setTimeout(function() { self._safeRedraw(); }, 50);
            setTimeout(function() { self._safeRedraw(); }, 150);
        } catch (err) {
            console.warn("[viewerTabulator] Layout setColumns error:", err);
        }
    },

    getViews: function() {
        try {
            var raw = localStorage.getItem(this.storageKey);
            if (raw) {
                var parsed = JSON.parse(raw);
                if (Array.isArray(parsed) && parsed.length > 0) {
                    return parsed;
                }
            }
        } catch (e) {}

        var initViews = [
            {
                id: "default",
                name: "Mặc định hệ thống",
                isDefault: true,
                layout: this._defaultLayoutFromBase()
            }
        ];
        this.saveViews(initViews);
        return initViews;
    },

    saveViews: function(views) {
        try {
            localStorage.setItem(this.storageKey, JSON.stringify(views));
        } catch (e) {}
    },

    saveCurrentView: function() {
        if (!this.table) return;
        var layout = this.getCurrentColumnLayout();
        if (!layout || layout.length === 0) return;

        var views = this.getViews();
        var activeId = this.activeViewId;
        var target = views.find(function(v) { return v.id === activeId; });
        if (target) {
            target.layout = layout;
            this.saveViews(views);
            this.showStatusNotification("Đã lưu vị trí và độ rộng cột vào View: '" + target.name + "'");
        } else {
            this.saveNewView("Template cá nhân", true);
        }
    },

    saveNewView: function(viewName, setAsDefault) {
        if (!this.table) return;
        var name = (viewName || "").trim();
        if (!name) return;

        var layout = this.getCurrentColumnLayout() || this._defaultLayoutFromBase();
        var views = this.getViews();
        var newId = "view_" + Date.now();

        if (setAsDefault) {
            views.forEach(function(v) { v.isDefault = false; });
        }

        views.push({
            id: newId,
            name: name,
            isDefault: !!setAsDefault,
            layout: layout
        });

        this.saveViews(views);
        this.activeViewId = newId;
        this.refreshToolbarUI(newId);
        this.showStatusNotification("Đã tạo Template mới: '" + name + "'");
    },

    applyView: function(viewId) {
        if (!this.table || !viewId) return;
        if (viewId === this.activeViewId) return;

        this.activeViewId = viewId;
        var views = this.getViews();
        var target = views.find(function(v) { return v.id === viewId; });

        if (target && Array.isArray(target.layout) && target.layout.length > 0) {
            this.applyLayoutDirectly(target.layout);
            this.showStatusNotification("Đã chuyển sang View: '" + target.name + "'");
        } else if (viewId === "default") {
            this.resetToDefault();
        }
    },

    setDefaultView: function(viewId) {
        var views = this.getViews();
        views.forEach(function(v) {
            v.isDefault = (v.id === viewId);
        });
        this.saveViews(views);
        this.refreshToolbarUI(viewId);
        this.showStatusNotification("Đã đặt View làm mặc định khi mở báo cáo.");
    },

    deleteView: function(viewId) {
        if (!viewId || viewId === "default") {
            this.showStatusNotification("Không thể xóa View mặc định hệ thống.");
            return;
        }

        var views = this.getViews().filter(function(v) { return v.id !== viewId; });
        this.saveViews(views);
        this.activeViewId = "default";
        this.resetToDefault();
        this.refreshToolbarUI("default");
        this.showStatusNotification("Đã xóa Template thành công.");
    },

    resetToDefault: function() {
        if (this.table && this.baseColumnDefs) {
            this.applyLayoutDirectly(this._defaultLayoutFromBase());
            this.showStatusNotification("Đã khôi phục vị trí cột mặc định.");
        }
    },

    refreshToolbarUI: function(selectValue) {
        var views = this.getViews();
        var selectData = views.map(function(v) {
            return {
                label: v.name + (v.isDefault ? " (Mặc định)" : ""),
                value: v.id
            };
        });

        if (window.dash_clientside && typeof window.dash_clientside.set_props === "function") {
            try {
                var props = { data: selectData };
                if (selectValue) {
                    props.value = selectValue;
                }
                window.dash_clientside.set_props("viewer-view-select", props);
            } catch (e) {}
        }
    },

    showStatusNotification: function(msg) {
        var notifyEl = document.getElementById("viewer-grid-notification");
        if (!notifyEl) return;
        notifyEl.textContent = msg;
        notifyEl.style.opacity = "1";
        setTimeout(function() {
            if (notifyEl) {
                notifyEl.style.opacity = "0";
            }
        }, 3000);
    }
};
