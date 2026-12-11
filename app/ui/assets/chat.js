/* Clientside Controller cho Chat nội bộ GĐ1 (/chat) — Phong cách MS Teams + Telegram Desktop.
 *
 * Nguyên tắc an toàn & hiệu năng:
 * - 100% document.createElement + textContent (tuyệt đối không gán HTML thô vào DOM).
 * - Toàn bộ input/textarea/select dựng dạng phần tử DOM thuần (uncontrolled) trong host container.
 * - SSE (/api/v1/chat/stream) realtime gồm message.*, room.*, room.seen (trạng thái ✓ / ✓✓),
 *   auto-reconnect + fallback polling 5s khi mất kết nối.
 * - Bảng Thông tin & Thành viên dạng Slide-Over Drawer bên phải kiểu Telegram / MS Teams.
 */

(function () {
  "use strict";

  const ROOT_ID = "chat-page-root";
  const FALLBACK_POLL_MS = 5000;
  const GROUP_WINDOW_MS = 5 * 60 * 1000;
  const AVATAR_TONES = 6;
  let activeController = null;

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined && text !== null) node.textContent = String(text);
    return node;
  }

  const SAFE_LINK_RE = /(https?:\/\/[^\s<>"']+)|((?:^|[\s(\[])(\/(?!\/)[A-Za-z0-9_\-./?=&%#]+))/g;
  const TRAILING_PUNCT_RE = /[.,;)\]!?]+$/;

  function isSafeHref(url) {
    if (!url || typeof url !== "string") return false;
    if (url.startsWith("/")) {
      return url.length > 1 && !url.startsWith("//");
    }
    if (/^https?:\/\//i.test(url)) {
      const rest = url.slice(url.indexOf("://") + 3);
      return rest.length > 0 && !rest.startsWith("/");
    }
    return false;
  }

  function appendTextWithSafeLinks(container, text) {
    if (!container || text === undefined || text === null) return;
    const str = String(text);
    if (!str) return;

    SAFE_LINK_RE.lastIndex = 0;
    let lastIndex = 0;
    let match;

    while ((match = SAFE_LINK_RE.exec(str)) !== null) {
      const externalRaw = match[1];
      const internalFull = match[2];
      const internalRaw = match[3];

      let prefix = "";
      let rawUrl = "";
      if (externalRaw) {
        rawUrl = externalRaw;
      } else {
        rawUrl = internalRaw;
        prefix = internalFull.slice(0, internalFull.length - internalRaw.length);
      }

      const plainBefore = str.slice(lastIndex, match.index) + prefix;
      if (plainBefore) {
        container.appendChild(document.createTextNode(plainBefore));
      }

      const punctMatch = TRAILING_PUNCT_RE.exec(rawUrl);
      const trailing = punctMatch ? punctMatch[0] : "";
      const cleanUrl = trailing ? rawUrl.slice(0, -trailing.length) : rawUrl;

      if (isSafeHref(cleanUrl)) {
        const a = document.createElement("a");
        a.className = "chat-msg-link";
        a.href = cleanUrl;
        a.textContent = cleanUrl;
        if (/^https?:\/\//i.test(cleanUrl)) {
          a.target = "_blank";
          a.rel = "noopener noreferrer";
        }
        container.appendChild(a);
        if (trailing) {
          container.appendChild(document.createTextNode(trailing));
        }
      } else {
        container.appendChild(document.createTextNode(rawUrl));
      }

      lastIndex = match.index + match[0].length;
    }

    if (lastIndex < str.length) {
      container.appendChild(document.createTextNode(str.slice(lastIndex)));
    }
  }

  function createLucideSvg(kind) {
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("width", "15");
    svg.setAttribute("height", "15");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("fill", "none");
    svg.setAttribute("stroke", "currentColor");
    svg.setAttribute("stroke-width", "2");
    svg.setAttribute("stroke-linecap", "round");
    svg.setAttribute("stroke-linejoin", "round");
    svg.setAttribute("aria-hidden", "true");

    const add = (tag, attrs) => {
      const n = document.createElementNS(ns, tag);
      Object.keys(attrs).forEach((k) => n.setAttribute(k, attrs[k]));
      svg.appendChild(n);
    };

    if (kind === "log-out") {
      add("path", { d: "M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4" });
      add("polyline", { points: "16 17 21 12 16 7" });
      add("line", { x1: "21", y1: "12", x2: "9", y2: "12" });
    } else if (kind === "user-minus") {
      add("path", { d: "M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2" });
      add("circle", { cx: "9", cy: "7", r: "4" });
      add("line", { x1: "22", y1: "11", x2: "16", y2: "11" });
    }
    return svg;
  }

  function clearNode(node) {
    if (!node) return;
    while (node.firstChild) {
      node.removeChild(node.firstChild);
    }
  }

  function mountNativeControl(hostId, id, tagName, props) {
    let existing = document.getElementById(id);
    if (existing) return existing;
    const host = document.getElementById(hostId);
    if (!host) return null;
    const ctrl = document.createElement(tagName);
    ctrl.id = id;
    Object.keys(props || {}).forEach((k) => {
      if (k === "className") ctrl.className = props[k];
      else if (k === "disabled") ctrl.disabled = Boolean(props[k]);
      else ctrl.setAttribute(k, String(props[k]));
    });
    host.appendChild(ctrl);
    return ctrl;
  }

  function avatarToneClass(seed) {
    const str = String(seed || "0");
    let hash = 0;
    for (let i = 0; i < str.length; i += 1) {
      hash = (hash * 31 + str.charCodeAt(i)) % 997;
    }
    return "chat-av-" + (Math.abs(hash) % AVATAR_TONES);
  }

  function parseUtcIso(isoStr) {
    if (!isoStr) return null;
    const normalized = /[Zz]|[+-]\d{2}:\d{2}$/.test(isoStr) ? isoStr : isoStr + "Z";
    const dt = new Date(normalized);
    return Number.isNaN(dt.getTime()) ? null : dt;
  }

  function formatTimeOnly(isoStr) {
    const dt = parseUtcIso(isoStr);
    if (!dt) return String(isoStr || "").slice(11, 16);
    const hh = String(dt.getHours()).padStart(2, "0");
    const mm = String(dt.getMinutes()).padStart(2, "0");
    return hh + ":" + mm;
  }

  function formatTimeShort(isoStr) {
    const dt = parseUtcIso(isoStr);
    if (!dt) return String(isoStr || "").slice(0, 16);
    const hh = String(dt.getHours()).padStart(2, "0");
    const mm = String(dt.getMinutes()).padStart(2, "0");
    const dd = String(dt.getDate()).padStart(2, "0");
    const mo = String(dt.getMonth() + 1).padStart(2, "0");
    const now = new Date();
    if (
      dt.getFullYear() === now.getFullYear() &&
      dt.getMonth() === now.getMonth() &&
      dt.getDate() === now.getDate()
    ) {
      return hh + ":" + mm;
    }
    return dd + "/" + mo;
  }

  function formatDateDivider(isoStr) {
    const dt = parseUtcIso(isoStr);
    if (!dt) return "";
    const now = new Date();
    const todayKey = now.getFullYear() + "-" + now.getMonth() + "-" + now.getDate();
    const yest = new Date(now.getTime() - 86400000);
    const yestKey = yest.getFullYear() + "-" + yest.getMonth() + "-" + yest.getDate();
    const dtKey = dt.getFullYear() + "-" + dt.getMonth() + "-" + dt.getDate();
    if (dtKey === todayKey) return "Hôm nay";
    if (dtKey === yestKey) return "Hôm qua";
    const dd = String(dt.getDate()).padStart(2, "0");
    const mo = String(dt.getMonth() + 1).padStart(2, "0");
    return dd + "/" + mo + "/" + dt.getFullYear();
  }

  function dateDayKey(isoStr) {
    const dt = parseUtcIso(isoStr);
    if (!dt) return "";
    return dt.getFullYear() + "-" + dt.getMonth() + "-" + dt.getDate();
  }

  function formatBytes(bytes) {
    const n = Number(bytes || 0);
    if (n < 1024) return n + " B";
    if (n < 1024 * 1024) return (n / 1024).toFixed(1) + " KB";
    return (n / (1024 * 1024)).toFixed(2) + " MB";
  }

  function initialsOf(name) {
    const clean = String(name || "?").trim();
    if (!clean) return "?";
    const parts = clean.split(/\s+/);
    if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
    return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
  }

  function shortExtLabel(ext, fileName) {
    const clean = String(ext || "").replace(/^\./, "").toUpperCase();
    if (clean) return clean.slice(0, 4);
    const parts = String(fileName || "").split(".");
    return parts.length > 1 ? parts[parts.length - 1].toUpperCase().slice(0, 4) : "FILE";
  }

  function updateTopbarBadge(unreadCount) {
    const count = Math.max(0, Number(unreadCount || 0));
    const indRoot = document.getElementById("app-chat-indicator");
    if (!indRoot) return;
    const badge = indRoot.querySelector(".mantine-Indicator-indicator");
    if (badge) {
      badge.textContent = count > 0 ? String(count) : "";
      badge.style.display = count > 0 ? "" : "none";
    }
  }

  async function apiJson(url, options) {
    const opts = Object.assign({ credentials: "same-origin", headers: {} }, options || {});
    if (opts.body && typeof opts.body === "string" && !opts.headers["Content-Type"]) {
      opts.headers["Content-Type"] = "application/json";
    }
    const resp = await fetch(url, opts);
    let data = null;
    try {
      data = await resp.json();
    } catch (_e) {
      data = { ok: false, message: "Phản hồi không hợp lệ từ máy chủ." };
    }
    if (!resp.ok || !data || data.ok === false) {
      const msg = (data && data.message) || "Không thể xử lý yêu cầu (" + resp.status + ").";
      const err = new Error(msg);
      err.status = resp.status;
      err.code = data && data.code;
      throw err;
    }
    return data;
  }

  function createChatController(root) {
    const state = {
      userId: Number(root.dataset.userId || 0),
      username: root.dataset.username || "",
      fullName: root.dataset.fullName || "",
      isAdmin: root.dataset.isAdmin === "true",
      maxMb: Number(root.dataset.maxMb || 20),
      rooms: [],
      users: [],
      activeRoomId: null,
      messages: [],
      hasMoreOlder: false,
      oldestId: null,
      newestId: null,
      roomFilter: "all",
      roomSearch: "",
      includeArchived: false,
      msgSearch: "",
      replyTo: null,
      editingMsg: null,
      pendingFiles: [],
      sending: false,
      es: null,
      pollTimer: null,
      destroyed: false,
      searchDebounce: null,
      newRoomMode: "direct",
      selectedGroupUserIds: new Set(),
      roomsReqSeq: 0,
    };

    const roomSearchNode = mountNativeControl("chat-room-search-host", "chat-room-search", "input", {
      type: "text",
      className: "chat-input-plain",
      placeholder: "Tìm cuộc trò chuyện...",
      autocomplete: "off",
    });
    const msgSearchNode = mountNativeControl("chat-msg-search-host", "chat-msg-search", "input", {
      type: "text",
      className: "chat-input-plain",
      placeholder: "Tìm tin nhắn...",
      autocomplete: "off",
    });
    const inputBoxNode = mountNativeControl("chat-input-box-host", "chat-input-box", "textarea", {
      className: "chat-textarea",
      rows: "1",
      placeholder: "Nhập tin nhắn... (Enter gửi · Shift+Enter xuống dòng)",
      disabled: true,
    });
    const fileInputNode = mountNativeControl("chat-file-input-host", "chat-file-input", "input", {
      type: "file",
      multiple: "multiple",
      className: "chat-hidden",
    });
    const userPickerSearchNode = mountNativeControl(
      "chat-user-picker-search-host",
      "chat-user-picker-search",
      "input",
      {
        type: "text",
        className: "chat-input-plain",
        placeholder: "Tìm theo tên hoặc tài khoản...",
        autocomplete: "off",
      }
    );
    const groupNameNode = mountNativeControl("chat-group-name-host", "chat-group-name-input", "input", {
      type: "text",
      className: "chat-field-input",
      placeholder: "Ví dụ: Nhóm đối soát hóa đơn DTP",
      maxlength: "120",
    });
    const groupDescNode = mountNativeControl("chat-group-desc-host", "chat-group-desc-input", "input", {
      type: "text",
      className: "chat-field-input",
      placeholder: "Mô tả ngắn mục đích nhóm...",
      maxlength: "500",
    });
    const editGroupNameNode = mountNativeControl("chat-edit-group-name-host", "chat-edit-group-name", "input", {
      type: "text",
      className: "chat-field-input",
      maxlength: "120",
    });
    const editGroupDescNode = mountNativeControl("chat-edit-group-desc-host", "chat-edit-group-desc", "input", {
      type: "text",
      className: "chat-field-input",
      maxlength: "500",
    });
    const addMemberSelectNode = mountNativeControl(
      "chat-add-member-select-host",
      "chat-add-member-select",
      "select",
      {
        className: "chat-field-input",
      }
    );

    const dom = {
      roomSearch: roomSearchNode,
      roomFilter: document.getElementById("chat-room-filter"),
      btnNewRoom: document.getElementById("chat-btn-new-room"),
      roomList: document.getElementById("chat-room-list"),
      detailIdentity: document.getElementById("chat-detail-identity"),
      roomAvatar: document.getElementById("chat-room-avatar"),
      roomTitle: document.getElementById("chat-room-title"),
      roomMeta: document.getElementById("chat-room-meta"),
      msgSearch: msgSearchNode,
      msgSearchClear: document.getElementById("chat-msg-search-clear"),
      connBadge: document.getElementById("chat-conn-badge"),
      connLabel: document.getElementById("chat-conn-label"),
      btnMute: document.getElementById("chat-btn-mute"),
      iconBellOn: document.getElementById("chat-icon-bell-on"),
      iconBellOff: document.getElementById("chat-icon-bell-off"),
      btnMembers: document.getElementById("chat-btn-members"),
      btnRefresh: document.getElementById("chat-btn-refresh"),
      messagesPane: document.getElementById("chat-messages-pane"),
      btnLoadOlder: document.getElementById("chat-btn-load-older"),
      messagesStream: document.getElementById("chat-messages-stream"),
      replyBanner: document.getElementById("chat-reply-banner"),
      replyBannerText: document.getElementById("chat-reply-banner-text"),
      replyCancel: document.getElementById("chat-reply-cancel"),
      editBanner: document.getElementById("chat-edit-banner"),
      editCancel: document.getElementById("chat-edit-cancel"),
      uploadProgress: document.getElementById("chat-upload-progress"),
      uploadProgressFill: document.getElementById("chat-upload-progress-fill"),
      uploadProgressText: document.getElementById("chat-upload-progress-text"),
      attachPreview: document.getElementById("chat-attach-preview"),
      composerError: document.getElementById("chat-composer-error"),
      fileInput: fileInputNode,
      btnAttach: document.getElementById("chat-btn-attach"),
      inputBox: inputBoxNode,
      btnSend: document.getElementById("chat-btn-send"),
      newRoomModal: document.getElementById("chat-new-room-modal"),
      newRoomClose: document.getElementById("chat-new-room-close"),
      tabDirect: document.getElementById("chat-tab-direct"),
      tabGroup: document.getElementById("chat-tab-group"),
      newRoomError: document.getElementById("chat-new-room-error"),
      userPickerSearch: userPickerSearchNode,
      directPanel: document.getElementById("chat-direct-panel"),
      directUserList: document.getElementById("chat-direct-user-list"),
      groupPanel: document.getElementById("chat-group-panel"),
      groupNameInput: groupNameNode,
      groupDescInput: groupDescNode,
      groupMemberList: document.getElementById("chat-group-member-list"),
      btnCreateGroup: document.getElementById("chat-btn-create-group"),
      membersDrawer: document.getElementById("chat-members-modal"),
      membersClose: document.getElementById("chat-members-close"),
      membersError: document.getElementById("chat-members-error"),
      infoAvatar: document.getElementById("chat-info-avatar"),
      infoName: document.getElementById("chat-info-name"),
      infoSub: document.getElementById("chat-info-sub"),
      membersCountPill: document.getElementById("chat-members-count-pill"),
      groupSettingsSection: document.getElementById("chat-group-settings-section"),
      editGroupName: editGroupNameNode,
      editGroupDesc: editGroupDescNode,
      btnSaveGroup: document.getElementById("chat-btn-save-group"),
      btnArchiveGroup: document.getElementById("chat-btn-archive-group"),
      iconArchive: document.getElementById("chat-icon-archive"),
      iconUnarchive: document.getElementById("chat-icon-unarchive"),
      addMemberSelect: addMemberSelectNode,
      btnAddMember: document.getElementById("chat-btn-add-member"),
      membersList: document.getElementById("chat-members-list"),
    };

    function setAvatarElement(node, label, seed, sizeClass) {
      if (!node) return;
      node.className = "chat-avatar " + sizeClass + " " + avatarToneClass(seed);
      node.textContent = label;
    }

    function autoResizeComposer() {
      if (!dom.inputBox) return;
      dom.inputBox.style.height = "auto";
      const nextH = Math.min(128, Math.max(36, dom.inputBox.scrollHeight));
      dom.inputBox.style.height = nextH + "px";
    }

    function resetComposerInput() {
      if (!dom.inputBox) return;
      dom.inputBox.value = "";
      dom.inputBox.style.height = "36px";
    }

    function getActiveRoom() {
      return state.rooms.find((r) => r.id === state.activeRoomId) || null;
    }

    function isMessageSeenByPeer(msg, room) {
      if (!room || !Array.isArray(room.members)) return false;
      const mid = Number(msg.id || 0);
      if (mid <= 0) return false;
      return room.members.some(
        (m) => Number(m.user_id) !== state.userId && Number(m.last_read_msg_id || 0) >= mid
      );
    }

    function showBannerError(node, msg) {
      if (!node) return;
      if (!msg) {
        node.textContent = "";
        node.classList.add("chat-hidden");
      } else {
        node.textContent = String(msg);
        node.classList.remove("chat-hidden");
      }
    }

    function setConnectionStatus(status) {
      if (!dom.connBadge || !dom.connLabel) return;
      dom.connBadge.classList.remove("chat-conn-online", "chat-conn-connecting", "chat-conn-offline");
      if (status === "online") {
        dom.connBadge.classList.add("chat-conn-online");
        dom.connLabel.textContent = "Trực tuyến";
      } else if (status === "offline") {
        dom.connBadge.classList.add("chat-conn-offline");
        dom.connLabel.textContent = "Mất kết nối";
      } else {
        dom.connBadge.classList.add("chat-conn-connecting");
        dom.connLabel.textContent = "Đang kết nối...";
      }
    }

    function updateMuteButtonVisual(muted, disabled) {
      if (!dom.btnMute) return;
      const isMuted = Boolean(muted);
      dom.btnMute.disabled = Boolean(disabled);
      dom.btnMute.dataset.muted = isMuted ? "true" : "false";
      dom.btnMute.setAttribute("aria-pressed", isMuted ? "true" : "false");
      dom.btnMute.classList.toggle("chat-icon-btn-muted", isMuted);
      const label = isMuted ? "Bật lại thông báo phòng" : "Tắt thông báo phòng";
      dom.btnMute.title = label;
      dom.btnMute.setAttribute("aria-label", label);
      if (dom.iconBellOn) dom.iconBellOn.classList.toggle("chat-hidden", isMuted);
      if (dom.iconBellOff) dom.iconBellOff.classList.toggle("chat-hidden", !isMuted);
    }

    function computeTotalUnread() {
      return state.rooms.reduce((acc, r) => {
        if (r.muted || r.is_archived) return acc;
        return acc + Number(r.unread_count || 0);
      }, 0);
    }

    function renderRoomList() {
      clearNode(dom.roomList);
      const q = state.roomSearch.trim().toLowerCase();
      const filtered = state.rooms.filter((r) => {
        if (state.roomFilter === "archived") {
          if (!r.is_archived) return false;
        } else {
          if (r.is_archived) return false;
          if (state.roomFilter === "unread" && Number(r.unread_count || 0) <= 0) return false;
          if (state.roomFilter === "group" && r.room_type !== "GROUP") return false;
        }
        if (q) {
          const hay = [
            r.display_name || "",
            r.last_message_preview || "",
            ...(r.members || []).map((m) => (m.full_name || "") + " " + (m.username || "")),
          ]
            .join(" ")
            .toLowerCase();
          if (!hay.includes(q)) return false;
        }
        return true;
      });

      if (filtered.length === 0) {
        const empty = el("div", "chat-state-box");
        empty.appendChild(
          el(
            "div",
            "",
            state.roomFilter === "archived"
              ? "Chưa có phòng nhóm nào đang lưu trữ."
              : state.rooms.length === 0
                ? "Chưa có cuộc trò chuyện nào."
                : "Không tìm thấy cuộc trò chuyện phù hợp."
          )
        );
        if (state.rooms.length === 0 && state.roomFilter !== "archived") {
          const cta = el("button", "chat-btn chat-btn-primary", "Bắt đầu trò chuyện");
          cta.type = "button";
          cta.addEventListener("click", openNewRoomModal);
          empty.appendChild(cta);
        }
        dom.roomList.appendChild(empty);
        return;
      }

      const frag = document.createDocumentFragment();
      filtered.forEach((room) => {
        const isSelected = room.id === state.activeRoomId;
        const unread = Number(room.unread_count || 0);
        const card = el("button", "chat-room-item" + (isSelected ? " chat-room-selected" : ""));
        card.type = "button";
        card.dataset.roomId = String(room.id);

        const avSeed = room.room_type === "GROUP" ? "group-" + room.id : (room.peer && room.peer.username) || room.display_name;
        const avLabel = room.room_type === "GROUP" ? initialsOf(room.display_name) : initialsOf(room.display_name);
        const avWrap = el("div", "chat-avatar-wrap");
        avWrap.appendChild(el("div", "chat-avatar chat-avatar-list " + avatarToneClass(avSeed), avLabel));
        if (room.room_type === "GROUP") {
          avWrap.appendChild(el("span", "chat-avatar-subtag", "N"));
        }
        card.appendChild(avWrap);

        const info = el("div", "chat-room-info");
        const topRow = el("div", "chat-room-top");
        topRow.appendChild(
          el("span", "chat-room-name" + (unread > 0 ? " chat-room-name-unread" : ""), room.display_name)
        );
        topRow.appendChild(el("span", "chat-room-time", formatTimeShort(room.last_message_at || room.created_at)));
        info.appendChild(topRow);

        const botRow = el("div", "chat-room-bottom");
        let previewText = room.last_message_preview || (room.room_type === "GROUP" ? room.member_count + " thành viên" : "Chưa có tin nhắn");
        if (room.last_message_preview && room.last_sender_id) {
          if (Number(room.last_sender_id) === state.userId) {
            previewText = "Bạn: " + room.last_message_preview;
          } else if (room.room_type === "GROUP" && room.last_sender_name) {
            previewText = room.last_sender_name + ": " + room.last_message_preview;
          }
        }
        botRow.appendChild(
          el("span", "chat-room-preview" + (unread > 0 ? " chat-room-preview-unread" : ""), previewText)
        );

        const badges = el("span", "chat-room-badges");
        if (room.is_archived) badges.appendChild(el("span", "chat-pill-muted", "Lưu trữ"));
        if (room.muted) badges.appendChild(el("span", "chat-pill-muted", "Tắt TB"));
        if (unread > 0) {
          badges.appendChild(
            el("span", "chat-unread-pill" + (room.muted ? " chat-unread-muted" : ""), String(unread))
          );
        }
        botRow.appendChild(badges);
        info.appendChild(botRow);
        card.appendChild(info);

        card.addEventListener("click", () => selectRoom(room.id));
        frag.appendChild(card);
      });
      dom.roomList.appendChild(frag);
    }

    function updateDetailHeader() {
      const room = getActiveRoom();
      if (!room) {
        if (dom.roomAvatar) dom.roomAvatar.classList.add("chat-hidden");
        dom.roomTitle.textContent = "Chọn một cuộc trò chuyện";
        dom.roomMeta.textContent = "Bắt đầu nhắn 1–1 hoặc tạo nhóm trao đổi nội bộ.";
        updateMuteButtonVisual(false, true);
        dom.btnMembers.disabled = true;
        dom.btnMembers.classList.remove("chat-icon-btn-active");
        dom.membersDrawer.classList.add("chat-hidden");
        dom.btnAttach.disabled = true;
        dom.inputBox.disabled = true;
        dom.btnSend.disabled = true;
        return;
      }
      const avSeed = room.room_type === "GROUP" ? "group-" + room.id : (room.peer && room.peer.username) || room.display_name;
      setAvatarElement(dom.roomAvatar, initialsOf(room.display_name), avSeed, "chat-avatar-md");
      dom.roomTitle.textContent = room.display_name + (room.is_archived ? " (Đã lưu trữ)" : "");
      if (room.room_type === "GROUP") {
        const desc = room.description ? " · " + room.description : "";
        dom.roomMeta.textContent = room.member_count + " thành viên" + desc;
      } else {
        const peerName = room.peer ? "@" + room.peer.username : "Trò chuyện trực tiếp";
        dom.roomMeta.textContent = "Trò chuyện trực tiếp · " + peerName;
      }
      updateMuteButtonVisual(Boolean(room.muted), false);
      dom.btnMembers.disabled = false;
      dom.btnMembers.classList.toggle("chat-icon-btn-active", !dom.membersDrawer.classList.contains("chat-hidden"));

      const canWrite = !room.is_archived;
      dom.btnAttach.disabled = !canWrite;
      dom.inputBox.disabled = !canWrite;
      dom.btnSend.disabled = !canWrite;
      dom.inputBox.placeholder = canWrite
        ? "Nhập tin nhắn... (Enter gửi · Shift+Enter xuống dòng)"
        : "Phòng nhóm đã lưu trữ — chỉ xem lịch sử tin nhắn";
    }

    function renderAttachPreview() {
      clearNode(dom.attachPreview);
      if (state.pendingFiles.length === 0) {
        dom.attachPreview.classList.add("chat-hidden");
        return;
      }
      dom.attachPreview.classList.remove("chat-hidden");
      state.pendingFiles.forEach((file, idx) => {
        const chip = el("div", "chat-attach-chip");
        chip.appendChild(el("span", "chat-attach-chip-name", file.name + " (" + formatBytes(file.size) + ")"));
        const rm = el("button", "chat-attach-chip-rm", "x");
        rm.type = "button";
        rm.title = "Gỡ tệp";
        rm.addEventListener("click", () => {
          state.pendingFiles.splice(idx, 1);
          renderAttachPreview();
        });
        chip.appendChild(rm);
        dom.attachPreview.appendChild(chip);
      });
    }

    function clearReplyAndEdit() {
      state.replyTo = null;
      state.editingMsg = null;
      dom.replyBanner.classList.add("chat-hidden");
      dom.editBanner.classList.add("chat-hidden");
    }

    function startReply(msg) {
      state.editingMsg = null;
      dom.editBanner.classList.add("chat-hidden");
      state.replyTo = msg;
      const snippet = (msg.body_text || "[Tệp đính kèm]").slice(0, 80);
      dom.replyBannerText.textContent = "Đang trả lời " + msg.sender_name + ": " + snippet;
      dom.replyBanner.classList.remove("chat-hidden");
      dom.inputBox.focus();
    }

    function startEdit(msg) {
      state.replyTo = null;
      dom.replyBanner.classList.add("chat-hidden");
      state.editingMsg = msg;
      dom.editBanner.classList.remove("chat-hidden");
      dom.inputBox.value = msg.body_text || "";
      autoResizeComposer();
      dom.inputBox.focus();
    }

    function scrollToMessage(msgId) {
      const target = dom.messagesStream.querySelector('.chat-msg-row[data-msg-id="' + msgId + '"]');
      if (!target) return;
      target.scrollIntoView({ behavior: "smooth", block: "center" });
      target.classList.add("chat-msg-highlight");
      setTimeout(() => target.classList.remove("chat-msg-highlight"), 1400);
    }

    function buildMessageNode(msg, activeRoom, isCompactGroup) {
      const isMine = Number(msg.sender_id) === state.userId;
      const canManageRoom = activeRoom && (activeRoom.member_role === "OWNER" || state.isAdmin);
      const wrap = el(
        "div",
        "chat-msg-row" +
          (isMine ? " chat-msg-mine" : " chat-msg-other") +
          (isCompactGroup ? " chat-msg-grouped" : "")
      );
      wrap.dataset.msgId = String(msg.id);

      if (!isMine) {
        if (isCompactGroup) {
          wrap.appendChild(el("div", "chat-msg-avatar-spacer"));
        } else {
          wrap.appendChild(
            el(
              "div",
              "chat-avatar chat-avatar-sm chat-msg-avatar " + avatarToneClass(msg.sender_username || msg.sender_name),
              initialsOf(msg.sender_name)
            )
          );
        }
      }

      const col = el("div", "chat-msg-col");
      const bubbleWrap = el("div", "chat-bubble-wrap");

      // MS Teams Floating Hover Action Pill
      if (!msg.is_deleted && activeRoom && !activeRoom.is_archived) {
        const actions = el("div", "chat-msg-actions");
        const replyBtn = el("button", "chat-msg-action-btn", "Trả lời");
        replyBtn.type = "button";
        replyBtn.addEventListener("click", () => startReply(msg));
        actions.appendChild(replyBtn);

        if (isMine) {
          const editBtn = el("button", "chat-msg-action-btn", "Sửa");
          editBtn.type = "button";
          editBtn.addEventListener("click", () => startEdit(msg));
          actions.appendChild(editBtn);
        }
        if (isMine || canManageRoom) {
          const delBtn = el("button", "chat-msg-action-btn chat-msg-action-danger", "Thu hồi");
          delBtn.type = "button";
          delBtn.addEventListener("click", async () => {
            try {
              const res = await apiJson("/api/v1/chat/messages/" + msg.id, { method: "DELETE" });
              upsertMessageInState(res.data.message);
              renderMessages(false);
            } catch (err) {
              showBannerError(dom.composerError, err.message);
            }
          });
          actions.appendChild(delBtn);
        }
        bubbleWrap.appendChild(actions);
      }

      const bubble = el("div", "chat-msg-bubble" + (msg.is_deleted ? " chat-msg-recalled" : ""));

      // Tên người gửi hiển thị đầu bong bóng đến khi bắt đầu nhóm mới
      if (!isMine && !isCompactGroup && !msg.is_deleted) {
        bubble.appendChild(el("div", "chat-msg-sender", msg.sender_name));
      }

      if (msg.reply_preview && !msg.is_deleted) {
        const quote = el("button", "chat-reply-quote");
        quote.type = "button";
        quote.addEventListener("click", () => scrollToMessage(msg.reply_preview.id));
        quote.appendChild(el("div", "chat-reply-quote-author", msg.reply_preview.sender_name || "Trả lời"));
        quote.appendChild(el("div", "chat-reply-quote-body", msg.reply_preview.body_text || ""));
        bubble.appendChild(quote);
      }

      if (msg.is_deleted) {
        bubble.appendChild(el("div", "chat-msg-body chat-msg-deleted-text", "Tin nhắn đã được thu hồi"));
      } else {
        if (msg.body_text) {
          const bodyEl = el("div", "chat-msg-body");
          appendTextWithSafeLinks(bodyEl, msg.body_text);
          bubble.appendChild(bodyEl);
        }
        if (Array.isArray(msg.attachments) && msg.attachments.length > 0) {
          const attWrap = el("div", "chat-msg-attachments");
          msg.attachments.forEach((att) => {
            const card = el("div", "chat-att-card");
            card.dataset.attId = String(att.id);
            if (att.is_purged) {
              card.appendChild(
                el(
                  "span",
                  "chat-att-purged",
                  "Tệp " + att.file_name + " đã xóa theo yêu cầu" + (att.purged_by ? " bởi " + att.purged_by : "")
                )
              );
            } else {
              card.appendChild(el("span", "chat-att-ext", shortExtLabel(att.file_ext, att.file_name)));
              const attMeta = el("div", "chat-att-meta");
              const link = el("a", "chat-att-link", att.file_name);
              link.href = att.download_url || "/download/chat-attachment/" + att.id;
              link.target = "_blank";
              link.rel = "noopener";
              attMeta.appendChild(link);
              attMeta.appendChild(el("span", "chat-att-size", formatBytes(att.file_size_bytes)));
              card.appendChild(attMeta);

              const canPurge = att.created_by === state.username || canManageRoom;
              if (canPurge) {
                const purgeBtn = el("button", "chat-att-purge-btn", "Xóa tệp");
                purgeBtn.type = "button";
                purgeBtn.title = "Xóa tệp đính kèm khỏi máy chủ";
                purgeBtn.addEventListener("click", async () => {
                  if (purgeBtn.dataset.confirming !== "1") {
                    purgeBtn.dataset.confirming = "1";
                    purgeBtn.textContent = "Xác nhận xóa";
                    return;
                  }
                  purgeBtn.disabled = true;
                  try {
                    await apiJson("/api/v1/chat/attachments/" + att.id + "/purge", { method: "POST" });
                    att.is_purged = true;
                    att.purged_by = state.username;
                    renderMessages(false);
                  } catch (err) {
                    showBannerError(dom.composerError, err.message);
                    purgeBtn.disabled = false;
                    purgeBtn.dataset.confirming = "0";
                    purgeBtn.textContent = "Xóa tệp";
                  }
                });
                card.appendChild(purgeBtn);
              }
            }
            attWrap.appendChild(card);
          });
          bubble.appendChild(attWrap);
        }
      }

      // Telegram-style inline bottom-right footer: Đã chỉnh sửa · HH:MM · ✓ / ✓✓
      const foot = el("div", "chat-msg-foot");
      if (msg.is_edited && !msg.is_deleted) {
        foot.appendChild(el("span", "chat-msg-edited-tag", "Đã chỉnh sửa"));
      }
      foot.appendChild(el("span", "chat-msg-time", formatTimeOnly(msg.created_at)));
      if (isMine && !msg.is_deleted) {
        const seen = isMessageSeenByPeer(msg, activeRoom);
        const tick = el("span", "chat-msg-ticks" + (seen ? " chat-msg-ticks-seen" : ""), seen ? "✓✓" : "✓");
        tick.title = seen ? "Đã xem" : "Đã gửi";
        foot.appendChild(tick);
      }
      bubble.appendChild(foot);

      bubbleWrap.appendChild(bubble);
      col.appendChild(bubbleWrap);
      wrap.appendChild(col);
      return wrap;
    }

    function renderMessages(scrollToBottom) {
      const activeRoom = getActiveRoom();
      clearNode(dom.messagesStream);
      dom.btnLoadOlder.classList.toggle("chat-hidden", !state.hasMoreOlder);

      if (!activeRoom) {
        dom.messagesStream.appendChild(
          el("div", "chat-state-box", "Chọn một phòng ở cột trái hoặc bấm biểu tượng soạn tin để bắt đầu.")
        );
        return;
      }
      if (state.messages.length === 0) {
        const emptyText = state.msgSearch.trim()
          ? "Không tìm thấy tin nhắn nào khớp từ khóa."
          : "Chưa có tin nhắn trong phòng này. Nhập tin nhắn đầu tiên bên dưới.";
        dom.messagesStream.appendChild(el("div", "chat-state-box", emptyText));
        return;
      }

      const frag = document.createDocumentFragment();
      let prevDay = "";
      let prevMsg = null;

      state.messages.forEach((m) => {
        const dayKey = dateDayKey(m.created_at);
        if (dayKey && dayKey !== prevDay) {
          const divRow = el("div", "chat-date-divider");
          divRow.appendChild(el("span", "chat-date-pill", formatDateDivider(m.created_at)));
          frag.appendChild(divRow);
          prevDay = dayKey;
          prevMsg = null;
        }
        let isCompact = false;
        if (prevMsg && Number(prevMsg.sender_id) === Number(m.sender_id) && !m.reply_preview) {
          const tPrev = parseUtcIso(prevMsg.created_at);
          const tCur = parseUtcIso(m.created_at);
          if (tPrev && tCur && tCur.getTime() - tPrev.getTime() <= GROUP_WINDOW_MS) {
            isCompact = true;
          }
        }
        frag.appendChild(buildMessageNode(m, activeRoom, isCompact));
        prevMsg = m;
      });
      dom.messagesStream.appendChild(frag);

      if (scrollToBottom && dom.messagesPane) {
        dom.messagesPane.scrollTop = dom.messagesPane.scrollHeight;
      }
    }

    function upsertMessageInState(msg) {
      if (!msg || Number(msg.room_id) !== Number(state.activeRoomId)) return false;
      const idx = state.messages.findIndex((m) => Number(m.id) === Number(msg.id));
      if (idx >= 0) {
        state.messages[idx] = msg;
      } else {
        state.messages.push(msg);
        state.messages.sort((a, b) => Number(a.id) - Number(b.id));
      }
      if (state.messages.length > 0) {
        state.oldestId = state.messages[0].id;
        state.newestId = state.messages[state.messages.length - 1].id;
      }
      return true;
    }

    async function markRoomRead(roomId, msgId) {
      if (!roomId) return;
      try {
        const res = await apiJson("/api/v1/chat/rooms/" + roomId + "/read", {
          method: "POST",
          body: JSON.stringify({ last_read_msg_id: msgId || null }),
        });
        const r = state.rooms.find((x) => x.id === roomId);
        if (r) r.unread_count = 0;
        renderRoomList();
        if (res.data && typeof res.data.total_unread === "number") {
          updateTopbarBadge(res.data.total_unread);
        } else {
          updateTopbarBadge(computeTotalUnread());
        }
      } catch (_e) {
        // Bỏ qua lỗi đọc mạng tạm thời
      }
    }

    async function loadRooms(keepSelection) {
      const reqSeq = ++state.roomsReqSeq;
      const qs = state.includeArchived ? "?include_archived=1" : "";
      try {
        const res = await apiJson("/api/v1/chat/rooms" + qs);
        if (reqSeq !== state.roomsReqSeq) return;
        state.rooms = (res.data && res.data.rooms) || [];
        updateTopbarBadge(res.data ? res.data.total_unread : computeTotalUnread());

        if (keepSelection && state.activeRoomId) {
          const stillExists = state.rooms.some((r) => r.id === state.activeRoomId);
          if (!stillExists) {
            state.activeRoomId = state.rooms.length > 0 ? state.rooms[0].id : null;
          }
        } else if (!state.activeRoomId && state.rooms.length > 0) {
          state.activeRoomId = state.rooms[0].id;
        }

        renderRoomList();
        updateDetailHeader();

        if (!keepSelection && state.activeRoomId) {
          await loadMessages(state.activeRoomId, { scrollToBottom: true });
        } else if (!state.activeRoomId) {
          state.messages = [];
          state.hasMoreOlder = false;
          renderMessages(false);
        }
      } catch (err) {
        clearNode(dom.roomList);
        const box = el("div", "chat-state-box chat-state-error");
        box.appendChild(el("div", "", err.message));
        const retry = el("button", "chat-btn chat-btn-subtle", "Thử lại");
        retry.type = "button";
        retry.addEventListener("click", () => loadRooms(keepSelection));
        box.appendChild(retry);
        dom.roomList.appendChild(box);
      }
    }

    async function loadMessages(roomId, opts) {
      if (!roomId) return;
      const options = opts || {};
      const params = new URLSearchParams();
      params.set("limit", "50");
      if (options.beforeId) params.set("before_id", String(options.beforeId));
      if (options.afterId) params.set("after_id", String(options.afterId));
      if (state.msgSearch.trim()) params.set("search", state.msgSearch.trim());

      try {
        const res = await apiJson("/api/v1/chat/rooms/" + roomId + "/messages?" + params.toString());
        if (state.activeRoomId !== roomId) return;
        const page = res.data || {};
        const fetched = page.messages || [];

        if (options.beforeId) {
          const prevHeight = dom.messagesPane.scrollHeight;
          const existingIds = new Set(state.messages.map((m) => m.id));
          const older = fetched.filter((m) => !existingIds.has(m.id));
          state.messages = older.concat(state.messages);
          state.hasMoreOlder = Boolean(page.has_more);
          state.oldestId = state.messages.length ? state.messages[0].id : null;
          renderMessages(false);
          dom.messagesPane.scrollTop = dom.messagesPane.scrollHeight - prevHeight;
        } else if (options.afterId) {
          if (fetched.length > 0) {
            fetched.forEach((m) => upsertMessageInState(m));
            renderMessages(true);
            if (!document.hidden) {
              await markRoomRead(roomId, state.newestId);
            }
          }
        } else {
          state.messages = fetched;
          state.hasMoreOlder = Boolean(page.has_more);
          state.oldestId = page.oldest_id || null;
          state.newestId = page.newest_id || null;
          renderMessages(Boolean(options.scrollToBottom));
          if (state.newestId && !state.msgSearch.trim() && !document.hidden) {
            await markRoomRead(roomId, state.newestId);
          }
        }
      } catch (err) {
        clearNode(dom.messagesStream);
        const box = el("div", "chat-state-box chat-state-error");
        box.appendChild(el("div", "", err.message));
        const retry = el("button", "chat-btn chat-btn-subtle", "Thử lại");
        retry.type = "button";
        retry.addEventListener("click", () => loadMessages(roomId, options));
        box.appendChild(retry);
        dom.messagesStream.appendChild(box);
      }
    }

    async function selectRoom(roomId) {
      if (state.activeRoomId === roomId && state.messages.length > 0 && !state.msgSearch) {
        return;
      }
      state.activeRoomId = roomId;
      state.msgSearch = "";
      dom.msgSearch.value = "";
      dom.msgSearchClear.classList.add("chat-hidden");
      clearReplyAndEdit();
      showBannerError(dom.composerError, "");
      renderRoomList();
      updateDetailHeader();
      if (!dom.membersDrawer.classList.contains("chat-hidden")) {
        renderMembersDrawer();
      }
      clearNode(dom.messagesStream);
      dom.messagesStream.appendChild(el("div", "chat-state-box", "Đang tải tin nhắn..."));
      await loadMessages(roomId, { scrollToBottom: true });
    }

    function sendMultipartWithProgress(roomId, formData) {
      return new Promise((resolve, reject) => {
        const xhr = new XMLHttpRequest();
        xhr.open("POST", "/api/v1/chat/rooms/" + roomId + "/messages", true);
        xhr.withCredentials = true;

        dom.uploadProgress.classList.remove("chat-hidden");
        dom.uploadProgressFill.style.width = "10%";
        dom.uploadProgressText.textContent = "Đang tải tệp đính kèm...";

        xhr.upload.onprogress = function (ev) {
          if (ev.lengthComputable && ev.total > 0) {
            const pct = Math.min(100, Math.round((ev.loaded / ev.total) * 100));
            dom.uploadProgressFill.style.width = pct + "%";
            dom.uploadProgressText.textContent = "Đang tải tệp đính kèm (" + pct + "%)...";
          }
        };

        function finishHide() {
          dom.uploadProgress.classList.add("chat-hidden");
          dom.uploadProgressFill.style.width = "0%";
        }

        xhr.onload = function () {
          finishHide();
          let data = null;
          try {
            data = JSON.parse(xhr.responseText || "{}");
          } catch (_e) {
            data = { ok: false, message: "Phản hồi tải tệp không hợp lệ." };
          }
          if (xhr.status >= 200 && xhr.status < 300 && data && data.ok !== false) {
            resolve(data);
          } else {
            reject(new Error((data && data.message) || "Không thể gửi tệp đính kèm."));
          }
        };

        xhr.onerror = function () {
          finishHide();
          reject(new Error("Lỗi kết nối khi tải tệp đính kèm."));
        };

        xhr.onabort = function () {
          finishHide();
          reject(new Error("Đã hủy tải tệp đính kèm."));
        };

        xhr.send(formData);
      });
    }

    async function handleSend() {
      if (state.sending || !state.activeRoomId) return;
      const room = getActiveRoom();
      if (!room || room.is_archived) return;

      const text = dom.inputBox.value.trim();
      showBannerError(dom.composerError, "");

      if (state.editingMsg) {
        if (!text) {
          showBannerError(dom.composerError, "Nội dung tin nhắn không được để trống.");
          return;
        }
        state.sending = true;
        dom.btnSend.disabled = true;
        const editTarget = state.editingMsg;
        resetComposerInput();
        clearReplyAndEdit();
        try {
          const res = await apiJson("/api/v1/chat/messages/" + editTarget.id, {
            method: "PATCH",
            body: JSON.stringify({ body_text: text }),
          });
          upsertMessageInState(res.data.message);
          renderMessages(false);
        } catch (err) {
          startEdit(editTarget);
          dom.inputBox.value = text;
          autoResizeComposer();
          showBannerError(dom.composerError, err.message);
        } finally {
          state.sending = false;
          dom.btnSend.disabled = false;
          dom.inputBox.focus();
        }
        return;
      }

      if (!text && state.pendingFiles.length === 0) {
        return;
      }

      state.sending = true;
      dom.btnSend.disabled = true;
      const filesToSend = state.pendingFiles.slice();
      const replyTarget = state.replyTo;
      resetComposerInput();
      state.pendingFiles = [];
      dom.fileInput.value = "";
      renderAttachPreview();
      clearReplyAndEdit();

      try {
        let res;
        if (filesToSend.length > 0) {
          const fd = new FormData();
          fd.append("body_text", text);
          if (replyTarget) fd.append("reply_to_msg_id", String(replyTarget.id));
          filesToSend.forEach((f) => fd.append("files", f, f.name));
          res = await sendMultipartWithProgress(room.id, fd);
        } else {
          res = await apiJson("/api/v1/chat/rooms/" + room.id + "/messages", {
            method: "POST",
            body: JSON.stringify({
              body_text: text,
              reply_to_msg_id: replyTarget ? replyTarget.id : null,
            }),
          });
        }

        if (res.data && res.data.message) {
          upsertMessageInState(res.data.message);
          room.last_message_id = res.data.message.id;
          room.last_message_at = res.data.message.created_at;
          room.last_message_preview = res.data.message.body_text || "[Tệp đính kèm]";
          room.last_sender_id = state.userId;
          room.last_sender_name = state.fullName;
          state.rooms.sort((a, b) =>
            String(b.last_message_at || b.created_at || "").localeCompare(
              String(a.last_message_at || a.created_at || "")
            )
          );
          renderRoomList();
          renderMessages(true);
        }
      } catch (err) {
        if (!dom.inputBox.value && text) {
          dom.inputBox.value = text;
          autoResizeComposer();
        }
        if (filesToSend.length > 0 && state.pendingFiles.length === 0) {
          state.pendingFiles = filesToSend;
          renderAttachPreview();
        }
        if (replyTarget && !state.replyTo) {
          startReply(replyTarget);
        }
        showBannerError(dom.composerError, err.message);
      } finally {
        state.sending = false;
        dom.btnSend.disabled = room.is_archived;
        dom.inputBox.focus();
      }
    }

    // --- Modal 1: Tạo cuộc trò chuyện 1-1 / Nhóm ---
    async function loadUsersDirectory() {
      const res = await apiJson("/api/v1/chat/users");
      state.users = (res.data && res.data.users) || [];
    }

    function renderUserPickers() {
      const q = (dom.userPickerSearch.value || "").trim().toLowerCase();
      const others = state.users.filter((u) => {
        if (u.id === state.userId) return false;
        if (!q) return true;
        return (
          (u.full_name || "").toLowerCase().includes(q) ||
          (u.username || "").toLowerCase().includes(q)
        );
      });

      clearNode(dom.directUserList);
      if (others.length === 0) {
        dom.directUserList.appendChild(el("div", "chat-state-box", "Không tìm thấy người dùng phù hợp."));
      } else {
        others.forEach((u) => {
          const btn = el("button", "chat-user-row");
          btn.type = "button";
          btn.dataset.userId = String(u.id);
          btn.appendChild(
            el("span", "chat-avatar chat-avatar-md " + avatarToneClass(u.username), initialsOf(u.full_name))
          );
          const txt = el("span", "chat-user-row-info");
          txt.appendChild(el("span", "chat-user-row-name", u.full_name));
          txt.appendChild(el("span", "chat-user-row-sub", "@" + u.username));
          btn.appendChild(txt);
          btn.appendChild(el("span", "chat-user-row-cta", "Nhắn tin"));
          btn.addEventListener("click", async () => {
            showBannerError(dom.newRoomError, "");
            try {
              const res = await apiJson("/api/v1/chat/rooms/direct", {
                method: "POST",
                body: JSON.stringify({ target_user_id: u.id }),
              });
              dom.newRoomModal.classList.add("chat-hidden");
              await loadRooms(true);
              if (res.data && res.data.room) {
                await selectRoom(res.data.room.id);
              }
            } catch (err) {
              showBannerError(dom.newRoomError, err.message);
            }
          });
          dom.directUserList.appendChild(btn);
        });
      }

      clearNode(dom.groupMemberList);
      others.forEach((u) => {
        const lbl = el("label", "chat-user-check-row");
        const left = el("span", "chat-member-left");
        const cb = el("input");
        cb.type = "checkbox";
        cb.value = String(u.id);
        cb.checked = state.selectedGroupUserIds.has(u.id);
        cb.addEventListener("change", () => {
          if (cb.checked) state.selectedGroupUserIds.add(u.id);
          else state.selectedGroupUserIds.delete(u.id);
        });
        left.appendChild(cb);
        left.appendChild(
          el("span", "chat-avatar chat-avatar-sm " + avatarToneClass(u.username), initialsOf(u.full_name))
        );
        const info = el("span", "chat-user-row-info");
        info.appendChild(el("span", "chat-user-row-name", u.full_name));
        info.appendChild(el("span", "chat-user-row-sub", "@" + u.username));
        left.appendChild(info);
        lbl.appendChild(left);
        dom.groupMemberList.appendChild(lbl);
      });
    }

    function setNewRoomMode(mode) {
      state.newRoomMode = mode;
      dom.tabDirect.classList.toggle("chat-tab-active", mode === "direct");
      dom.tabGroup.classList.toggle("chat-tab-active", mode === "group");
      dom.directPanel.classList.toggle("chat-hidden", mode !== "direct");
      dom.groupPanel.classList.toggle("chat-hidden", mode !== "group");
      showBannerError(dom.newRoomError, "");
    }

    async function openNewRoomModal() {
      showBannerError(dom.newRoomError, "");
      dom.userPickerSearch.value = "";
      dom.groupNameInput.value = "";
      dom.groupDescInput.value = "";
      state.selectedGroupUserIds = new Set();
      setNewRoomMode("direct");
      dom.newRoomModal.classList.remove("chat-hidden");
      try {
        await loadUsersDirectory();
        renderUserPickers();
        dom.userPickerSearch.focus();
      } catch (err) {
        showBannerError(dom.newRoomError, err.message);
      }
    }

    // --- Bảng Thông tin & Thành viên bên phải (Slide-Over Drawer kiểu Telegram / MS Teams) ---
    async function renderMembersDrawer() {
      const room = getActiveRoom();
      if (!room) return;
      showBannerError(dom.membersError, "");

      const avSeed = room.room_type === "GROUP" ? "group-" + room.id : (room.peer && room.peer.username) || room.display_name;
      setAvatarElement(dom.infoAvatar, initialsOf(room.display_name), avSeed, "chat-avatar-lg");
      if (dom.infoName) dom.infoName.textContent = room.display_name;
      if (dom.infoSub) {
        if (room.room_type === "GROUP") {
          dom.infoSub.textContent = room.description || "Nhóm trò chuyện nội bộ";
        } else {
          dom.infoSub.textContent = room.peer ? "@" + room.peer.username : "Trò chuyện 1–1";
        }
      }
      if (dom.membersCountPill) {
        dom.membersCountPill.textContent = String((room.members || []).length);
      }

      const isGroup = room.room_type === "GROUP";
      const canManage = isGroup && (room.member_role === "OWNER" || state.isAdmin);

      dom.groupSettingsSection.classList.toggle("chat-hidden", !canManage);
      if (canManage) {
        if (document.activeElement !== dom.editGroupName) {
          dom.editGroupName.value = room.name || room.display_name || "";
        }
        if (document.activeElement !== dom.editGroupDesc) {
          dom.editGroupDesc.value = room.description || "";
        }
        const archLabel = room.is_archived ? "Mở lại nhóm" : "Lưu trữ nhóm";
        dom.btnArchiveGroup.title = archLabel;
        dom.btnArchiveGroup.setAttribute("aria-label", archLabel);
        dom.btnArchiveGroup.dataset.tooltip = archLabel;
        if (dom.iconArchive) dom.iconArchive.classList.toggle("chat-hidden", Boolean(room.is_archived));
        if (dom.iconUnarchive) dom.iconUnarchive.classList.toggle("chat-hidden", !room.is_archived);

        if (state.users.length === 0) {
          try {
            await loadUsersDirectory();
          } catch (_e) {
            // Bỏ qua
          }
        }
        const prevSelectedVal = dom.addMemberSelect.value;
        const memberSet = new Set((room.members || []).map((m) => Number(m.user_id)));
        const candidates = state.users.filter((u) => !memberSet.has(u.id));
        clearNode(dom.addMemberSelect);
        const placeholderOpt = el("option", "", "Chọn thành viên cần thêm...");
        placeholderOpt.value = "";
        dom.addMemberSelect.appendChild(placeholderOpt);
        candidates.forEach((u) => {
          const opt = el("option", "", u.full_name + " (@" + u.username + ")");
          opt.value = String(u.id);
          dom.addMemberSelect.appendChild(opt);
        });
        if (prevSelectedVal && candidates.some((u) => String(u.id) === prevSelectedVal)) {
          dom.addMemberSelect.value = prevSelectedVal;
        }
      }

      clearNode(dom.membersList);
      (room.members || []).forEach((m) => {
        const row = el("div", "chat-member-row");
        const left = el("div", "chat-member-left");
        left.appendChild(
          el("span", "chat-avatar chat-avatar-sm " + avatarToneClass(m.username), initialsOf(m.full_name))
        );
        const info = el("div", "chat-user-row-info");
        info.appendChild(el("span", "chat-user-row-name", m.full_name));
        info.appendChild(el("span", "chat-user-row-sub", "@" + m.username));
        left.appendChild(info);
        row.appendChild(left);

        const right = el("div", "chat-member-right");
        if (isGroup || m.member_role === "OWNER") {
          right.appendChild(
            el("span", "chat-role-badge", m.member_role === "OWNER" ? "Trưởng nhóm" : "Thành viên")
          );
        }
        if (isGroup) {
          const isSelf = Number(m.user_id) === state.userId;
          if (isSelf || canManage) {
            const actionLabel = isSelf ? "Rời nhóm" : "Gỡ thành viên khỏi nhóm";
            const rmBtn = el("button", "chat-icon-action-btn chat-icon-action-sm chat-icon-action-danger chat-tip");
            rmBtn.type = "button";
            rmBtn.title = actionLabel;
            rmBtn.setAttribute("aria-label", actionLabel);
            rmBtn.dataset.tooltip = isSelf ? "Rời nhóm" : "Gỡ khỏi nhóm";
            rmBtn.appendChild(createLucideSvg(isSelf ? "log-out" : "user-minus"));
            rmBtn.addEventListener("click", async () => {
              showBannerError(dom.membersError, "");
              try {
                await apiJson("/api/v1/chat/rooms/" + room.id + "/members/" + m.user_id, {
                  method: "DELETE",
                });
                await loadRooms(true);
                if (isSelf) {
                  closeMembersDrawer();
                } else {
                  await renderMembersDrawer();
                }
              } catch (err) {
                showBannerError(dom.membersError, err.message);
              }
            });
            right.appendChild(rmBtn);
          }
        }
        row.appendChild(right);
        dom.membersList.appendChild(row);
      });
    }

    async function toggleMembersDrawer(forceOpen) {
      if (!state.activeRoomId) return;
      const isHidden = dom.membersDrawer.classList.contains("chat-hidden");
      const shouldOpen = typeof forceOpen === "boolean" ? forceOpen : isHidden;
      dom.membersDrawer.classList.toggle("chat-hidden", !shouldOpen);
      dom.btnMembers.classList.toggle("chat-icon-btn-active", shouldOpen);
      if (shouldOpen) {
        await renderMembersDrawer();
      }
    }

    function closeMembersDrawer() {
      dom.membersDrawer.classList.add("chat-hidden");
      dom.btnMembers.classList.remove("chat-icon-btn-active");
    }

    // --- SSE Realtime & Fallback Polling ---
    function stopFallbackPoll() {
      if (state.pollTimer) {
        clearInterval(state.pollTimer);
        state.pollTimer = null;
      }
    }

    function startFallbackPoll() {
      if (state.pollTimer || state.destroyed) return;
      state.pollTimer = setInterval(async () => {
        if (state.destroyed) return;
        await loadRooms(true);
        if (state.activeRoomId && !state.msgSearch.trim()) {
          await loadMessages(state.activeRoomId, { afterId: state.newestId });
        }
      }, FALLBACK_POLL_MS);
    }

    function connectSSE() {
      if (state.destroyed) return;
      if (state.es) {
        state.es.close();
        state.es = null;
      }
      setConnectionStatus("connecting");
      const es = new EventSource("/api/v1/chat/stream");
      state.es = es;

      es.addEventListener("connected", (ev) => {
        if (state.destroyed) return;
        setConnectionStatus("online");
        stopFallbackPoll();
        try {
          const data = JSON.parse(ev.data || "{}");
          if (typeof data.unread_count === "number") {
            updateTopbarBadge(data.unread_count);
          }
        } catch (_e) {
          // Bỏ qua
        }
      });

      es.addEventListener("message.created", (ev) => {
        if (state.destroyed) return;
        try {
          const data = JSON.parse(ev.data || "{}");
          const msg = data.message;
          const rid = Number(data.room_id || (msg && msg.room_id));
          if (!msg || !rid) return;

          const room = state.rooms.find((r) => r.id === rid);
          if (!room) {
            loadRooms(true);
            return;
          }
          room.last_message_id = msg.id;
          room.last_message_at = msg.created_at;
          room.last_message_preview = msg.body_text || "[Tệp đính kèm]";
          room.last_sender_id = msg.sender_id;
          room.last_sender_name = msg.sender_name;

          if (rid === state.activeRoomId && !state.msgSearch.trim()) {
            const existed = state.messages.some((m) => Number(m.id) === Number(msg.id));
            if (!existed) {
              upsertMessageInState(msg);
              renderMessages(true);
              if (Number(msg.sender_id) !== state.userId) {
                if (!document.hidden) {
                  markRoomRead(rid, msg.id);
                } else {
                  room.unread_count = Number(room.unread_count || 0) + 1;
                  updateTopbarBadge(computeTotalUnread());
                }
              }
            }
          } else if (Number(msg.sender_id) !== state.userId) {
            room.unread_count = Number(room.unread_count || 0) + 1;
            updateTopbarBadge(computeTotalUnread());
          }

          state.rooms.sort((a, b) =>
            String(b.last_message_at || b.created_at || "").localeCompare(
              String(a.last_message_at || a.created_at || "")
            )
          );
          renderRoomList();
        } catch (_e) {
          // Bỏ qua JSON lỗi
        }
      });

      es.addEventListener("message.updated", (ev) => {
        if (state.destroyed) return;
        try {
          const data = JSON.parse(ev.data || "{}");
          if (data.message && upsertMessageInState(data.message)) {
            renderMessages(false);
          }
          loadRooms(true);
        } catch (_e) {
          // Bỏ qua
        }
      });

      es.addEventListener("message.deleted", (ev) => {
        if (state.destroyed) return;
        try {
          const data = JSON.parse(ev.data || "{}");
          if (data.message && upsertMessageInState(data.message)) {
            renderMessages(false);
          }
          loadRooms(true);
        } catch (_e) {
          // Bỏ qua
        }
      });

      es.addEventListener("attachment.purged", (ev) => {
        if (state.destroyed) return;
        try {
          const data = JSON.parse(ev.data || "{}");
          if (Number(data.room_id) === state.activeRoomId) {
            const targetMsg = state.messages.find((m) => Number(m.id) === Number(data.message_id));
            if (targetMsg && Array.isArray(targetMsg.attachments)) {
              const targetAtt = targetMsg.attachments.find((a) => Number(a.id) === Number(data.attachment_id));
              if (targetAtt) {
                targetAtt.is_purged = true;
                targetAtt.purged_by = data.purged_by || null;
                targetAtt.download_url = null;
                renderMessages(false);
              }
            }
          }
        } catch (_e) {
          // Bỏ qua
        }
      });

      es.addEventListener("room.seen", (ev) => {
        if (state.destroyed) return;
        try {
          const data = JSON.parse(ev.data || "{}");
          const room = state.rooms.find((r) => r.id === Number(data.room_id));
          if (room && Array.isArray(room.members)) {
            const mem = room.members.find((m) => Number(m.user_id) === Number(data.user_id));
            if (mem) {
              const prev = Number(mem.last_read_msg_id || 0);
              const next = Number(data.last_read_msg_id || 0);
              if (next > prev) {
                mem.last_read_msg_id = next;
                if (room.id === state.activeRoomId) {
                  renderMessages(false);
                }
              }
            }
          }
        } catch (_e) {
          // Bỏ qua
        }
      });

      ["room.created", "room.updated", "room.members_updated"].forEach((evtName) => {
        es.addEventListener(evtName, (ev) => {
          if (state.destroyed) return;
          if (evtName === "room.updated") {
            try {
              const data = JSON.parse(ev.data || "{}");
              if (typeof data.muted === "boolean" && data.room_id) {
                const target = state.rooms.find((r) => r.id === Number(data.room_id));
                if (target) {
                  target.muted = data.muted;
                  renderRoomList();
                  if (target.id === state.activeRoomId) updateDetailHeader();
                }
                if (typeof data.total_unread === "number") {
                  updateTopbarBadge(data.total_unread);
                }
                return;
              }
            } catch (_e) {
              // Rơi về tải lại danh sách phòng
            }
          }
          loadRooms(true).then(() => {
            if (!dom.membersDrawer.classList.contains("chat-hidden")) {
              renderMembersDrawer();
            }
          });
        });
      });

      es.addEventListener("room.read", (ev) => {
        if (state.destroyed) return;
        try {
          const data = JSON.parse(ev.data || "{}");
          const r = state.rooms.find((x) => x.id === Number(data.room_id));
          if (r) r.unread_count = 0;
          renderRoomList();
          if (typeof data.total_unread === "number") {
            updateTopbarBadge(data.total_unread);
          }
        } catch (_e) {
          // Bỏ qua
        }
      });

      es.onerror = function () {
        if (state.destroyed) return;
        setConnectionStatus("connecting");
        startFallbackPoll();
      };
    }

    function onVisibilityOrFocus() {
      if (state.destroyed || document.hidden) return;
      const room = getActiveRoom();
      if (room && Number(room.unread_count || 0) > 0 && state.newestId) {
        markRoomRead(room.id, state.newestId);
      }
    }

    function onGlobalKeyDown(ev) {
      if (ev.key === "Escape") {
        if (!dom.newRoomModal.classList.contains("chat-hidden")) {
          dom.newRoomModal.classList.add("chat-hidden");
        } else if (!dom.membersDrawer.classList.contains("chat-hidden")) {
          closeMembersDrawer();
        }
      }
    }

    document.addEventListener("visibilitychange", onVisibilityOrFocus);
    window.addEventListener("focus", onVisibilityOrFocus);
    document.addEventListener("keydown", onGlobalKeyDown);

    // --- Event bindings ---
    dom.roomSearch.addEventListener("input", () => {
      state.roomSearch = dom.roomSearch.value;
      renderRoomList();
    });

    function setRoomFilter(nextFilter, reloadIfNeeded) {
      const target = nextFilter || "all";
      const prevArchived = state.includeArchived;
      state.roomFilter = target;
      state.includeArchived = target === "archived";
      dom.roomFilter.querySelectorAll("[data-filter]").forEach((b) => {
        b.classList.toggle("chat-filter-active", b.dataset.filter === target);
      });
      if (reloadIfNeeded && state.includeArchived !== prevArchived) {
        loadRooms(true);
      } else {
        renderRoomList();
      }
    }

    dom.roomFilter.querySelectorAll("[data-filter]").forEach((btn) => {
      btn.addEventListener("click", () => {
        setRoomFilter(btn.dataset.filter || "all", true);
      });
    });

    dom.btnNewRoom.addEventListener("click", openNewRoomModal);
    dom.newRoomClose.addEventListener("click", () => dom.newRoomModal.classList.add("chat-hidden"));
    dom.newRoomModal.addEventListener("click", (ev) => {
      if (ev.target === dom.newRoomModal) dom.newRoomModal.classList.add("chat-hidden");
    });
    dom.tabDirect.addEventListener("click", () => setNewRoomMode("direct"));
    dom.tabGroup.addEventListener("click", () => setNewRoomMode("group"));
    dom.userPickerSearch.addEventListener("input", renderUserPickers);

    dom.btnCreateGroup.addEventListener("click", async () => {
      showBannerError(dom.newRoomError, "");
      const name = dom.groupNameInput.value.trim();
      if (!name) {
        showBannerError(dom.newRoomError, "Vui lòng nhập tên nhóm.");
        return;
      }
      dom.btnCreateGroup.disabled = true;
      try {
        const res = await apiJson("/api/v1/chat/rooms/group", {
          method: "POST",
          body: JSON.stringify({
            name: name,
            description: dom.groupDescInput.value.trim() || null,
            member_user_ids: Array.from(state.selectedGroupUserIds),
          }),
        });
        dom.newRoomModal.classList.add("chat-hidden");
        await loadRooms(true);
        if (res.data && res.data.room) {
          await selectRoom(res.data.room.id);
        }
      } catch (err) {
        showBannerError(dom.newRoomError, err.message);
      } finally {
        dom.btnCreateGroup.disabled = false;
      }
    });

    dom.msgSearch.addEventListener("input", () => {
      state.msgSearch = dom.msgSearch.value;
      dom.msgSearchClear.classList.toggle("chat-hidden", !state.msgSearch.trim());
      if (state.searchDebounce) clearTimeout(state.searchDebounce);
      state.searchDebounce = setTimeout(() => {
        if (state.activeRoomId) {
          loadMessages(state.activeRoomId, { scrollToBottom: true });
        }
      }, 250);
    });

    dom.msgSearchClear.addEventListener("click", () => {
      state.msgSearch = "";
      dom.msgSearch.value = "";
      dom.msgSearchClear.classList.add("chat-hidden");
      if (state.activeRoomId) loadMessages(state.activeRoomId, { scrollToBottom: true });
    });

    dom.btnMute.addEventListener("click", async () => {
      const room = getActiveRoom();
      if (!room) return;
      const nextMuted = !room.muted;
      state.roomsReqSeq += 1;
      updateMuteButtonVisual(nextMuted, true);
      try {
        const res = await apiJson("/api/v1/chat/rooms/" + room.id + "/mute", {
          method: "POST",
          body: JSON.stringify({ muted: nextMuted }),
        });
        room.muted = Boolean(res.data && res.data.muted);
        updateDetailHeader();
        renderRoomList();
        if (res.data && typeof res.data.total_unread === "number") {
          updateTopbarBadge(res.data.total_unread);
        }
      } catch (err) {
        updateMuteButtonVisual(Boolean(room.muted), false);
        showBannerError(dom.composerError, err.message);
      }
    });

    dom.btnMembers.addEventListener("click", () => toggleMembersDrawer());
    if (dom.detailIdentity) {
      dom.detailIdentity.addEventListener("click", () => toggleMembersDrawer());
    }
    dom.membersClose.addEventListener("click", closeMembersDrawer);

    dom.btnSaveGroup.addEventListener("click", async () => {
      const room = getActiveRoom();
      if (!room) return;
      showBannerError(dom.membersError, "");
      try {
        await apiJson("/api/v1/chat/rooms/" + room.id, {
          method: "PATCH",
          body: JSON.stringify({
            name: dom.editGroupName.value.trim(),
            description: dom.editGroupDesc.value.trim(),
            row_version: room.row_version,
          }),
        });
        await loadRooms(true);
        await renderMembersDrawer();
      } catch (err) {
        showBannerError(dom.membersError, err.message);
      }
    });

    dom.btnAddMember.addEventListener("click", async () => {
      const room = getActiveRoom();
      const uid = Number(dom.addMemberSelect.value || 0);
      if (!room || !uid) return;
      showBannerError(dom.membersError, "");
      try {
        await apiJson("/api/v1/chat/rooms/" + room.id + "/members", {
          method: "POST",
          body: JSON.stringify({ user_ids: [uid] }),
        });
        await loadRooms(true);
        await renderMembersDrawer();
      } catch (err) {
        showBannerError(dom.membersError, err.message);
      }
    });

    dom.btnArchiveGroup.addEventListener("click", async () => {
      const room = getActiveRoom();
      if (!room) return;
      showBannerError(dom.membersError, "");
      const prevFilter = state.roomFilter;
      const nextArchived = !room.is_archived;
      if (nextArchived) {
        setRoomFilter("archived", false);
      }
      try {
        await apiJson("/api/v1/chat/rooms/" + room.id + "/archive", {
          method: "POST",
          body: JSON.stringify({ archived: nextArchived }),
        });
        if (!nextArchived) {
          setRoomFilter("all", false);
        }
        await loadRooms(true);
        await renderMembersDrawer();
      } catch (err) {
        setRoomFilter(prevFilter, false);
        showBannerError(dom.membersError, err.message);
      }
    });

    dom.btnRefresh.addEventListener("click", async () => {
      await loadRooms(true);
      if (state.activeRoomId) {
        await loadMessages(state.activeRoomId, { scrollToBottom: true });
      }
    });

    dom.btnLoadOlder.addEventListener("click", () => {
      if (state.activeRoomId && state.oldestId) {
        loadMessages(state.activeRoomId, { beforeId: state.oldestId });
      }
    });

    dom.replyCancel.addEventListener("click", clearReplyAndEdit);
    dom.editCancel.addEventListener("click", () => {
      resetComposerInput();
      clearReplyAndEdit();
    });

    dom.btnAttach.addEventListener("click", () => {
      if (!dom.btnAttach.disabled) dom.fileInput.click();
    });

    dom.fileInput.addEventListener("change", () => {
      const files = Array.from(dom.fileInput.files || []);
      if (files.length === 0) return;
      showBannerError(dom.composerError, "");
      const maxBytes = state.maxMb * 1024 * 1024;
      for (const f of files) {
        if (f.size > maxBytes) {
          showBannerError(dom.composerError, "Tệp '" + f.name + "' vượt quá giới hạn " + state.maxMb + " MB.");
          continue;
        }
        state.pendingFiles.push(f);
      }
      dom.fileInput.value = "";
      renderAttachPreview();
    });

    dom.btnSend.addEventListener("click", handleSend);
    dom.inputBox.addEventListener("input", autoResizeComposer);
    dom.inputBox.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" && !ev.shiftKey) {
        ev.preventDefault();
        handleSend();
      }
    });

    loadRooms(false);
    connectSSE();

    return {
      root: root,
      destroy: function () {
        state.destroyed = true;
        stopFallbackPoll();
        document.removeEventListener("visibilitychange", onVisibilityOrFocus);
        window.removeEventListener("focus", onVisibilityOrFocus);
        document.removeEventListener("keydown", onGlobalKeyDown);
        if (state.searchDebounce) clearTimeout(state.searchDebounce);
        if (state.es) {
          state.es.close();
          state.es = null;
        }
      },
    };
  }

  function syncMount() {
    const root = document.getElementById(ROOT_ID);
    const controlsAlive = Boolean(document.getElementById("chat-input-box"));
    if (root && (!activeController || activeController.root !== root || !controlsAlive)) {
      if (activeController) activeController.destroy();
      activeController = createChatController(root);
    } else if (!root && activeController) {
      activeController.destroy();
      activeController = null;
    }
  }

  const observer = new MutationObserver(syncMount);
  if (document.body) {
    observer.observe(document.body, { childList: true, subtree: true });
    syncMount();
  } else {
    document.addEventListener("DOMContentLoaded", () => {
      observer.observe(document.body, { childList: true, subtree: true });
      syncMount();
    });
  }

  window.addEventListener("beforeunload", () => {
    if (activeController) activeController.destroy();
  });

  if (typeof module !== "undefined" && module.exports) {
    module.exports = { appendTextWithSafeLinks: appendTextWithSafeLinks };
  }
})();
