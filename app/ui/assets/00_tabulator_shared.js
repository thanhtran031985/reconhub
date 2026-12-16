/**
 * ReconHub - Shared Tabulator & Saved Views Runtime (Task 118)
 * Đặt tên 00_tabulator_shared.js để Dash luôn nạp trước các controller bảng
 * (batches, templates, report_models, report_studio, viewer, report_runs_views).
 */

window.ReconTabulatorShared = {
    escapeHtml: function(str) {
        return String(str == null ? "" : str)
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;")
            .replace(/'/g, "&#39;");
    },

    createHeaderInputFilter: function(placeholder) {
        return function(cell, onRendered, success) {
            var input = document.createElement("input");
            input.type = "text";
            input.placeholder = placeholder || "Tìm...";
            input.className = "tab-fluent-filter-input";
            input.addEventListener("mousedown", function(e) { e.stopPropagation(); });
            input.addEventListener("click", function(e) { e.stopPropagation(); });
            input.addEventListener("keydown", function(e) { e.stopPropagation(); });
            input.addEventListener("input", function() {
                success(input.value);
            });
            return input;
        };
    },

    createSelectHeaderFilter: function(options, allLabel) {
        var self = this;
        return function(cell, onRendered, success) {
            var select = document.createElement("select");
            select.className = "tab-fluent-filter-select";
            var optsHtml = '<option value="">' + self.escapeHtml(allLabel || "Tất cả") + "</option>";
            var list = typeof options === "function" ? (options() || []) : (options || []);
            list.forEach(function(o) {
                optsHtml += '<option value="' + self.escapeHtml(o.value) + '">' +
                    self.escapeHtml(o.label) + "</option>";
            });
            select.innerHTML = optsHtml;
            select.addEventListener("mousedown", function(e) { e.stopPropagation(); });
            select.addEventListener("click", function(e) { e.stopPropagation(); });
            select.addEventListener("change", function() {
                success(select.value);
            });
            return select;
        };
    },

    caseInsensitiveFilterFunc: function(headerValue, rowValue) {
        if (!headerValue) return true;
        return String(rowValue).toUpperCase() === String(headerValue).toUpperCase();
    },

    positionFloatingMenu: function(menuEl, anchorEl) {
        if (!menuEl || !anchorEl) return;
        var rect = anchorEl.getBoundingClientRect();
        var menuRect = menuEl.getBoundingClientRect();
        var floatingBar = anchorEl.closest ? anchorEl.closest(".rh-sv-floating-bar") : null;
        var top;
        var left;
        if (floatingBar) {
            var barRect = floatingBar.getBoundingClientRect();
            left = Math.max(8, barRect.left - menuRect.width - 8);
            top = rect.top + (rect.height / 2) - (menuRect.height / 2);
            if (top + menuRect.height > window.innerHeight - 8) {
                top = window.innerHeight - menuRect.height - 8;
            }
            if (top < 8) {
                top = 8;
            }
        } else {
            top = rect.bottom + 4;
            left = rect.left;
            if (top + menuRect.height > window.innerHeight - 8) {
                top = Math.max(8, rect.top - menuRect.height - 4);
            }
            if (left + menuRect.width > window.innerWidth - 8) {
                left = Math.max(8, window.innerWidth - menuRect.width - 8);
            }
        }
        menuEl.style.top = top + "px";
        menuEl.style.left = left + "px";
    },

    closeFloatingMenu: function(menuId) {
        var existing = document.getElementById(menuId);
        if (existing && existing.parentNode) {
            existing.parentNode.removeChild(existing);
        }
    },

    openFloatingMenu: function(menuId, btnEl, rowId, items, onSelect) {
        var self = this;
        var existing = document.getElementById(menuId);
        if (existing && existing.getAttribute("data-row-id") === String(rowId)) {
            this.closeFloatingMenu(menuId);
            return;
        }
        this.closeFloatingMenu(menuId);

        var menu = document.createElement("div");
        menu.id = menuId;
        menu.className = "tab-floating-menu";
        menu.setAttribute("data-row-id", String(rowId));

        (items || []).forEach(function(item) {
            if (!item) return;
            if (item.divider) {
                var div = document.createElement("div");
                div.className = "tab-floating-menu-divider";
                menu.appendChild(div);
                return;
            }
            var btn = document.createElement("button");
            btn.type = "button";
            btn.className = "tab-floating-menu-item" + (item.tone ? " is-" + item.tone : "");
            btn.innerHTML = (item.icon || "") + "<span>" + self.escapeHtml(item.label) + "</span>";
            btn.addEventListener("click", function(e) {
                e.stopPropagation();
                if (typeof onSelect === "function") {
                    onSelect(item.action, rowId);
                }
            });
            menu.appendChild(btn);
        });

        document.body.appendChild(menu);
        this.positionFloatingMenu(menu, btnEl);
    },

    bindFloatingMenuDismiss: function(ctrl, menuId, btnSelector) {
        if (ctrl._docClickBound) return;
        ctrl._docClickBound = true;
        var self = this;
        document.addEventListener("click", function(e) {
            var menu = document.getElementById(menuId);
            if (!menu) return;
            if (menu.contains(e.target)) return;
            if (btnSelector && e.target && e.target.closest && e.target.closest(btnSelector)) return;
            self.closeFloatingMenu(menuId);
        });
        document.addEventListener("keydown", function(e) {
            if (e.key === "Escape") {
                self.closeFloatingMenu(menuId);
            }
        });
    },

    triggerRowAction: function(storeId, menuId, action, rowId) {
        if (menuId) {
            this.closeFloatingMenu(menuId);
        }
        if (!action || rowId === undefined || rowId === null || rowId === "") return;
        if (window.dash_clientside && typeof window.dash_clientside.set_props === "function") {
            try {
                window.dash_clientside.set_props(storeId, {
                    data: {
                        action: String(action),
                        id: rowId,
                        ts: Date.now()
                    }
                });
            } catch (err) {
                console.warn("[ReconTabulatorShared] Lỗi triggerRowAction:", err);
            }
        }
    },

    getCurrentColumnLayout: function(table) {
        if (!table) return null;
        try {
            return table.getColumns().map(function(c) {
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

    normalizeLayoutItems: function(layout) {
        if (!Array.isArray(layout)) return [];
        return layout.map(function(item) {
            return typeof item === "string" ? { field: item, width: null } : item;
        }).filter(function(it) {
            return it && it.field;
        });
    },

    reconcileColumns: function(baseColumnDefs, items, opts) {
        var options = opts || {};
        var growField = options.growField !== undefined ? options.growField : "name";
        var canRestoreWidth = typeof options.canRestoreWidth === "function"
            ? options.canRestoreWidth
            : function(f) { return f !== "actions" && f !== "dff_open"; };

        var colMap = {};
        (baseColumnDefs || []).forEach(function(c) {
            if (c && c.field) {
                colMap[c.field] = Object.assign({}, c);
            }
        });

        var reordered = [];
        (items || []).forEach(function(it) {
            var f = it.field;
            if (colMap[f]) {
                var col = colMap[f];
                if (growField && f === growField) {
                    col.minWidth = 80;
                    delete col.width;
                    col.widthGrow = 3;
                } else if (canRestoreWidth(f)) {
                    if (it.width && it.width > 30) {
                        col.width = it.width;
                    }
                }
                reordered.push(col);
                delete colMap[f];
            }
        });

                for (var k in colMap) {
            if (Object.prototype.hasOwnProperty.call(colMap, k)) {
                var remCol = colMap[k];
                if (growField && k === growField) {
                    remCol.minWidth = 80;
                    delete remCol.width;
                    remCol.widthGrow = 3;
                }
                reordered.push(remCol);
            }
        }

        if (growField && !reordered.some(function(c) { return !!c.widthGrow; })) {
            for (var gi = 0; gi < reordered.length; gi++) {
                var cand = reordered[gi];
                if (cand && cand.field && cand.field !== "actions" && cand.field !== "dff_open" && canRestoreWidth(cand.field)) {
                    cand.minWidth = Math.max(cand.minWidth || 80, 80);
                    delete cand.width;
                    cand.widthGrow = 2;
                    break;
                }
            }
        }
        return reordered;
    },

    bindResizeAndSidebarRedraw: function(ctrl, container, toggleFlagProp, redrawFn) {
        var doRedraw = typeof redrawFn === "function"
            ? redrawFn
            : function() {
                if (ctrl.table && ctrl.table.element && ctrl.table.element.isConnected && ctrl.table.element.offsetParent !== null) {
                    try {
                        ctrl.table.redraw(true);
                    } catch (e) {}
                }
            };

        if (window.ResizeObserver) {
            if (ctrl.resizeObserver) {
                ctrl.resizeObserver.disconnect();
            }
            ctrl.resizeObserver = new ResizeObserver(function() {
                if (!container || !container.isConnected) {
                    if (ctrl.resizeObserver) ctrl.resizeObserver.disconnect();
                    return;
                }
                doRedraw();
            });
            ctrl.resizeObserver.observe(container);
        }

        var toggleBtn = document.getElementById("app-sidebar-toggle-btn");
        if (toggleBtn && toggleFlagProp && !toggleBtn[toggleFlagProp]) {
            toggleBtn[toggleFlagProp] = true;
            toggleBtn.addEventListener("click", function() {
                setTimeout(doRedraw, 50);
                setTimeout(doRedraw, 150);
                setTimeout(doRedraw, 350);
            });
        }
    },

    bindColumnMoveResizeNotify: function(ctrl, menuId) {
        if (!ctrl.table) return;
        var self = this;
        ctrl.table.on("columnMoved", function() {
            if (ctrl._building) return;
            if (menuId) self.closeFloatingMenu(menuId);
            ctrl.showStatusNotification("Đã đổi vị trí cột. Bấm 'Lưu vị trí cột' để cập nhật template.");
        });
        ctrl.table.on("columnResized", function() {
            if (ctrl._building) return;
            if (menuId) self.closeFloatingMenu(menuId);
            ctrl.showStatusNotification("Đã chỉnh độ rộng cột. Bấm 'Lưu vị trí cột' để lưu.");
        });
    },

    showStatusNotification: function(notifyId, msg) {
        var notifyEl = document.getElementById(notifyId);
        if (!notifyEl) return;
        notifyEl.textContent = msg;
        notifyEl.style.opacity = "1";
        if (notifyEl._rhNotifTimer) {
            clearTimeout(notifyEl._rhNotifTimer);
        }
        notifyEl._rhNotifTimer = setTimeout(function() {
            if (notifyEl) {
                notifyEl.style.opacity = "0";
            }
        }, 3000);
    },

    _savedViewControllers: {},
    _floatingSvBound: false,
    _VIEW_PICKER_MENU_ID: "rh-sv-view-picker-menu",

    closeViewPickerMenu: function() {
        this.closeFloatingMenu(this._VIEW_PICKER_MENU_ID);
    },

    openViewPickerMenu: function(btnEl, selectId, prefix) {
        var self = this;
        var existing = document.getElementById(this._VIEW_PICKER_MENU_ID);
        if (existing && existing.getAttribute("data-select-id") === String(selectId)) {
            this.closeViewPickerMenu();
            return;
        }
        this.closeViewPickerMenu();
        if (window.ReconTabulatorDFF && typeof window.ReconTabulatorDFF.closeExtColumnPicker === "function") {
            window.ReconTabulatorDFF.closeExtColumnPicker();
        }

        var ctrl = this._savedViewControllers[String(selectId)] || null;
        var views = (ctrl && typeof ctrl.getViews === "function")
            ? ctrl.getViews()
            : [{ id: "default", name: "Mặc định hệ thống", isDefault: true }];
        var activeId = (ctrl && ctrl.activeViewId) ? ctrl.activeViewId : "default";

        var menu = document.createElement("div");
        menu.id = this._VIEW_PICKER_MENU_ID;
        menu.className = "tab-floating-menu rh-sv-view-menu";
        menu.setAttribute("data-select-id", String(selectId));
        menu.setAttribute("data-prefix", String(prefix || ""));
        menu.setAttribute("role", "menu");
        menu.addEventListener("mousedown", function(ev) { ev.stopPropagation(); });
        menu.addEventListener("click", function(ev) { ev.stopPropagation(); });

        var hdr = document.createElement("div");
        hdr.className = "rh-sv-view-menu-header";
        hdr.textContent = "Chọn Template/View";
        menu.appendChild(hdr);

        var divEl = document.createElement("div");
        divEl.className = "tab-floating-menu-divider";
        menu.appendChild(divEl);

        var listBox = document.createElement("div");
        listBox.className = "rh-sv-view-menu-list";

        views.forEach(function(v) {
            var isActive = String(v.id) === String(activeId);
            var itemBtn = document.createElement("button");
            itemBtn.type = "button";
            itemBtn.setAttribute("role", "menuitemradio");
            itemBtn.setAttribute("aria-checked", isActive ? "true" : "false");
            itemBtn.setAttribute("data-sv-view-id", String(v.id));
            itemBtn.className = "tab-floating-menu-item rh-sv-view-menu-item" + (isActive ? " is-active" : "");

            var checkIcon = isActive
                ? '<span class="rh-sv-view-check"><svg xmlns="http://www.w3.org/2000/svg" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg></span>'
                : '<span class="rh-sv-view-check"></span>';
            var defaultBadge = v.isDefault
                ? '<span class="rh-sv-view-default-tag">Mặc định</span>'
                : "";
            itemBtn.innerHTML = checkIcon +
                '<span class="rh-sv-view-name">' + self.escapeHtml(v.name || v.id) + "</span>" +
                defaultBadge;

            itemBtn.addEventListener("click", function() {
                self.closeViewPickerMenu();
                if (ctrl && typeof ctrl.applyView === "function") {
                    ctrl.applyView(v.id);
                    if (typeof ctrl.refreshToolbarUI === "function") {
                        ctrl.refreshToolbarUI(v.id);
                    }
                }
            });
            listBox.appendChild(itemBtn);
        });

        menu.appendChild(listBox);
        document.body.appendChild(menu);
        this.positionFloatingMenu(menu, btnEl);
    },

    closeFloatingToolbar: function(dock) {
        if (!dock || !dock.classList.contains("is-open")) return;
        dock.classList.remove("is-open");
        var prefix = dock.getAttribute("data-sv-dock") || "";
        var fabBtn = prefix ? document.getElementById(prefix + "-sv-fab") : null;
        if (fabBtn) {
            fabBtn.setAttribute("aria-expanded", "false");
            var activeLabel = fabBtn.getAttribute("data-active-view") || "";
            var closedTip = activeLabel ? ("Template/View: " + activeLabel) : "Template/View";
            fabBtn.setAttribute("aria-label", closedTip);
            if (window.dash_clientside && typeof window.dash_clientside.set_props === "function") {
                try {
                    window.dash_clientside.set_props(prefix + "-sv-fab-tooltip", { label: closedTip });
                } catch (_err) {}
            }
        }
        this.closeViewPickerMenu();
        if (window.ReconTabulatorDFF && typeof window.ReconTabulatorDFF.closeExtColumnPicker === "function") {
            window.ReconTabulatorDFF.closeExtColumnPicker();
        }
    },

    ensureFloatingToolbarListeners: function() {
        if (this._floatingSvBound) return;
        this._floatingSvBound = true;
        var self = this;

        document.addEventListener("click", function(e) {
            var fabBtn = e.target && e.target.closest ? e.target.closest("[data-sv-fab-toggle]") : null;
            if (fabBtn) {
                e.stopPropagation();
                var prefix = fabBtn.getAttribute("data-sv-fab-toggle") || "";
                var dock = document.getElementById(prefix + "-sv-dock");
                if (!dock) return;
                if (dock.classList.contains("is-open")) {
                    self.closeFloatingToolbar(dock);
                } else {
                    dock.classList.add("is-open");
                    fabBtn.setAttribute("aria-expanded", "true");
                    fabBtn.setAttribute("aria-label", "Ẩn thanh Template/View");
                    if (window.dash_clientside && typeof window.dash_clientside.set_props === "function") {
                        try {
                            window.dash_clientside.set_props(prefix + "-sv-fab-tooltip", { label: "Ẩn thanh Template/View" });
                        } catch (_err) {}
                    }
                }
                return;
            }

            var pickerBtn = e.target && e.target.closest ? e.target.closest("[data-sv-view-picker]") : null;
            if (pickerBtn) {
                e.stopPropagation();
                var selectId = pickerBtn.getAttribute("data-sv-view-picker") || "";
                var pfx = pickerBtn.getAttribute("data-sv-prefix") || "";
                self.openViewPickerMenu(pickerBtn, selectId, pfx);
                return;
            }

            var viewMenu = document.getElementById(self._VIEW_PICKER_MENU_ID);
            if (viewMenu && !viewMenu.contains(e.target)) {
                self.closeViewPickerMenu();
            }

            var colMenu = document.getElementById("rh-dff-ext-col-picker-menu");
            var inPopupMenu = (viewMenu && viewMenu.contains(e.target)) || (colMenu && colMenu.contains(e.target));
            var inModal = !!(e.target && e.target.closest && e.target.closest(".mantine-Modal-content, .mantine-Modal-overlay"));
            if (!inPopupMenu && !inModal) {
                var openDocks = document.querySelectorAll(".rh-sv-floating-dock.is-open");
                for (var i = 0; i < openDocks.length; i++) {
                    if (!openDocks[i].contains(e.target)) {
                        self.closeFloatingToolbar(openDocks[i]);
                    }
                }
            }
        });

        document.addEventListener("keydown", function(e) {
            if (e.key === "Escape") {
                self.closeViewPickerMenu();
            }
        });
    },

    refreshToolbarSelect: function(selectId, views, selectValue) {
        var list = views || [];
        var pickerBtn = document.getElementById(String(selectId) + "-picker");
        if (pickerBtn) {
            var activeId = selectValue || "default";
            var activeView = list.find(function(v) { return String(v.id) === String(activeId); }) || list[0] || null;
            var activeName = activeView ? (activeView.name + (activeView.isDefault ? " (Mặc định)" : "")) : "Mặc định hệ thống";
            var pickerLabel = "Chọn Template/View: " + activeName;
            var prefix = pickerBtn.getAttribute("data-sv-prefix") || "";
            pickerBtn.setAttribute("aria-label", pickerLabel);
            pickerBtn.setAttribute("data-active-view", activeName);

            var fabBtn = prefix ? document.getElementById(prefix + "-sv-fab") : null;
            var dock = prefix ? document.getElementById(prefix + "-sv-dock") : null;
            var isOpen = !!(dock && dock.classList.contains("is-open"));
            if (fabBtn) {
                fabBtn.setAttribute("data-active-view", activeName);
                if (!isOpen) {
                    fabBtn.setAttribute("aria-label", "Template/View: " + activeName);
                }
            }

            if (window.dash_clientside && typeof window.dash_clientside.set_props === "function") {
                try {
                    if (selectValue) {
                        window.dash_clientside.set_props(selectId, { value: selectValue });
                    }
                    if (prefix) {
                        window.dash_clientside.set_props(prefix + "-view-picker-tooltip", { label: pickerLabel });
                        if (!isOpen) {
                            window.dash_clientside.set_props(prefix + "-sv-fab-tooltip", { label: "Template/View: " + activeName });
                        }
                    }
                } catch (e) {}
            }
            return;
        }

        var selectData = list.map(function(v) {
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
                window.dash_clientside.set_props(selectId, props);
            } catch (e) {}
        }
    },

    createSavedViewMethods: function(cfg) {
        var shared = this;
        var layoutProp = cfg.layoutProp || "layout";
        var fallbackName = cfg.fallbackViewName || "Template cá nhân";
        var setDefaultMsg = cfg.setDefaultMsg || "Đã đặt View làm mặc định khi mở trang.";
        var requireTable = cfg.requireTable !== false;

        return {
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

                var defEntry = {
                    id: "default",
                    name: "Mặc định hệ thống",
                    isDefault: true
                };
                defEntry[layoutProp] = typeof cfg.getInitialDefaultLayout === "function"
                    ? cfg.getInitialDefaultLayout(this)
                    : (typeof this.getDefaultLayout === "function" ? this.getDefaultLayout() : null);

                var initViews = [defEntry];
                this.saveViews(initViews);
                return initViews;
            },

            saveViews: function(views) {
                try {
                    localStorage.setItem(this.storageKey, JSON.stringify(views));
                } catch (e) {}
            },

            saveCurrentView: function() {
                if (requireTable && !this.table) return;
                var layout = this.getCurrentColumnLayout();
                if (!layout || layout.length === 0) return;

                var views = this.getViews();
                var activeId = this.activeViewId || "default";
                var target = views.find(function(v) { return v.id === activeId; });
                if (target) {
                    target[layoutProp] = layout;
                    if (this.colPickerPrefix && window.ReconTabulatorDFF) {
                        target.colVis = Object.assign({}, window.ReconTabulatorDFF.getVisibilityMap(this.colPickerPrefix));
                    }
                    this.saveViews(views);
                    this.showStatusNotification("Đã lưu vị trí và độ rộng cột vào View: '" + target.name + "'");
                } else {
                    this.saveNewView(fallbackName, true);
                }
            },

            saveNewView: function(viewName, setAsDefault) {
                if (requireTable && !this.table) return;
                var name = (viewName || "").trim();
                if (!name) return;

                var layout = this.getCurrentColumnLayout();
                if (!layout && typeof this.getDefaultLayout === "function") {
                    layout = this.getDefaultLayout();
                }
                var views = this.getViews();
                var newId = "view_" + Date.now();

                if (setAsDefault) {
                    views.forEach(function(v) { v.isDefault = false; });
                }

                var entry = {
                    id: newId,
                    name: name,
                    isDefault: !!setAsDefault
                };
                entry[layoutProp] = layout;
                if (this.colPickerPrefix && window.ReconTabulatorDFF) {
                    entry.colVis = Object.assign({}, window.ReconTabulatorDFF.getVisibilityMap(this.colPickerPrefix));
                }
                views.push(entry);

                this.saveViews(views);
                this.activeViewId = newId;
                this.refreshToolbarUI(newId);
                this.showStatusNotification("Đã tạo Template mới: '" + name + "'");
            },

            applyView: function(viewId) {
                if ((requireTable && !this.table) || !viewId) return;
                if (viewId === this.activeViewId) return;

                this.activeViewId = viewId;
                var views = this.getViews();
                var target = views.find(function(v) { return v.id === viewId; });

                if (target) {
                    if (this.colPickerPrefix && window.ReconTabulatorDFF) {
                        if (target.colVis && typeof target.colVis === "object") {
                            window.ReconTabulatorDFF.setVisibilityMap(this.colPickerPrefix, target.colVis);
                        } else if (viewId === "default" || layoutProp === "columnState") {
                            window.ReconTabulatorDFF.clearVisibilityOverrides(this.colPickerPrefix);
                        } else if (Array.isArray(target[layoutProp]) && Array.isArray(this.pickerBaseCols)) {
                            var inLegacy = {};
                            target[layoutProp].forEach(function(it) {
                                var fn = typeof it === "string" ? it : (it && it.field ? String(it.field) : "");
                                if (fn) inLegacy[fn] = true;
                            });
                            var inferredVis = {};
                            this.pickerBaseCols.forEach(function(bc) {
                                if (bc && bc.field) inferredVis[String(bc.field)] = !!inLegacy[String(bc.field)];
                            });
                            (this.allExtCols || []).forEach(function(ec) {
                                if (ec && ec.field) inferredVis[String(ec.field)] = !!inLegacy[String(ec.field)];
                            });
                            window.ReconTabulatorDFF.setVisibilityMap(this.colPickerPrefix, inferredVis);
                        }
                        if (typeof this.syncPickerColumnsBeforeApply === "function") {
                            this.syncPickerColumnsBeforeApply();
                        }
                    }
                    var targetLayout = target[layoutProp];
                    if (typeof cfg.prepareViewLayout === "function") {
                        targetLayout = cfg.prepareViewLayout(this, targetLayout, target);
                    }
                    if (layoutProp === "columnState") {
                        this.applyLayoutDirectly(targetLayout || null);
                        this.showStatusNotification("Đã chuyển sang View: '" + target.name + "'");
                    } else if (Array.isArray(targetLayout) && targetLayout.length > 0) {
                        this.applyLayoutDirectly(targetLayout);
                        this.showStatusNotification("Đã chuyển sang View: '" + target.name + "'");
                    } else if (viewId === "default" && typeof this.resetToDefault === "function") {
                        this.resetToDefault();
                    }
                }
            },

            setDefaultView: function(viewId) {
                var targetId = viewId || this.activeViewId || "default";
                var views = this.getViews();
                views.forEach(function(v) {
                    v.isDefault = (v.id === targetId);
                });
                this.saveViews(views);
                this.refreshToolbarUI(targetId);
                this.showStatusNotification(setDefaultMsg);
            },

            deleteView: function(viewId) {
                if (!viewId || viewId === "default") {
                    this.showStatusNotification("Không thể xóa View mặc định hệ thống.");
                    return;
                }

                var views = this.getViews().filter(function(v) { return v.id !== viewId; });
                if (views.length === 0) {
                    var fallbackEntry = { id: "default", name: "Mặc định hệ thống", isDefault: true };
                    fallbackEntry[layoutProp] = typeof cfg.getInitialDefaultLayout === "function"
                        ? cfg.getInitialDefaultLayout(this)
                        : null;
                    views = [fallbackEntry];
                }
                this.saveViews(views);

                var defaultView = views.find(function(v) { return v.id === "default"; }) || views[0];
                this.activeViewId = defaultView ? defaultView.id : "default";
                if (typeof cfg.onResetAfterDelete === "function") {
                    cfg.onResetAfterDelete(this, defaultView);
                } else if (defaultView && defaultView[layoutProp]) {
                    var defLayout = typeof cfg.prepareViewLayout === "function"
                        ? cfg.prepareViewLayout(this, defaultView[layoutProp], defaultView)
                        : defaultView[layoutProp];
                    this.applyLayoutDirectly(defLayout);
                } else if (layoutProp === "columnState") {
                    this.applyLayoutDirectly(null);
                }
                this.refreshToolbarUI(this.activeViewId);
                this.showStatusNotification("Đã xóa Template thành công.");
            },

            refreshToolbarUI: function(selectValue) {
                var sid = typeof cfg.selectId === "function" ? cfg.selectId(this) : (cfg.selectId || this.selectId);
                if (sid) {
                    shared._savedViewControllers[String(sid)] = this;
                }
                shared.ensureFloatingToolbarListeners();
                shared.refreshToolbarSelect(sid, this.getViews(), selectValue);
            },

            showStatusNotification: function(msg) {
                var nid = typeof cfg.notifyId === "function" ? cfg.notifyId(this) : (cfg.notifyId || this.notifyId);
                shared.showStatusNotification(nid, msg);
            }
        };
    }
};

window.ReconTabulatorShared.ensureFloatingToolbarListeners();
