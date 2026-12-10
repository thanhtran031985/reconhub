"""Realtime Event Bus trừu tượng cho Chat nội bộ & SSE Stream (Task 131).

Thiết kế giao diện ``ChatRealtimeBus`` độc lập để:
- Mặc định dùng ``InMemoryChatBus`` (thread-safe ``queue.Queue`` theo ``user_id``),
  phù hợp hoàn hảo cho Waitress (Windows) và Gunicorn đa luồng mà không cần cài Redis/SocketIO.
- Hàng đợi từng subscriber có giới hạn sức chứa (``max_queue_size``) — nếu client đứng/chậm,
  tự bỏ sự kiện cũ nhất để KHÔNG BAO GIỜ block người gửi hay rò rỉ RAM.
- Sẵn sàng thay bằng Redis/DB PubSub ở kiến trúc đa tiến trình mà không sửa API hay UI.
"""

from __future__ import annotations

import itertools
import queue
import threading
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class ChatRealtimeEvent:
    """Một sự kiện realtime phát tới trình duyệt qua SSE."""

    event_id: str
    event_type: str
    payload: dict[str, Any]


class ChatRealtimeBus(Protocol):
    """Giao diện chuẩn cho Realtime Bus (InMemory / Redis / DB)."""

    def subscribe(self, user_id: int) -> queue.Queue[ChatRealtimeEvent]: ...

    def unsubscribe(self, user_id: int, sub_queue: queue.Queue[ChatRealtimeEvent]) -> None: ...

    def publish(self, user_ids: Iterable[int], event_type: str, payload: dict[str, Any]) -> int: ...


class InMemoryChatBus:
    """Realtime Pub/Sub nội bộ theo ``user_id`` (hỗ trợ nhiều tab/trình duyệt mỗi user)."""

    def __init__(self, *, max_queue_size: int = 128) -> None:
        self._max_queue_size = max(8, int(max_queue_size))
        self._lock = threading.Lock()
        self._subs: dict[int, set[queue.Queue[ChatRealtimeEvent]]] = {}
        self._seq = itertools.count(1)

    def subscribe(self, user_id: int) -> queue.Queue[ChatRealtimeEvent]:
        uid = int(user_id)
        q: queue.Queue[ChatRealtimeEvent] = queue.Queue(maxsize=self._max_queue_size)
        with self._lock:
            self._subs.setdefault(uid, set()).add(q)
        return q

    def unsubscribe(self, user_id: int, sub_queue: queue.Queue[ChatRealtimeEvent]) -> None:
        uid = int(user_id)
        with self._lock:
            bucket = self._subs.get(uid)
            if not bucket:
                return
            bucket.discard(sub_queue)
            if not bucket:
                self._subs.pop(uid, None)

    def publish(self, user_ids: Iterable[int], event_type: str, payload: dict[str, Any]) -> int:
        unique_uids = {int(u) for u in user_ids if int(u) >= 1}
        if not unique_uids:
            return 0
        event = ChatRealtimeEvent(
            event_id=str(next(self._seq)),
            event_type=str(event_type),
            payload=dict(payload),
        )
        with self._lock:
            targets: list[queue.Queue[ChatRealtimeEvent]] = []
            for uid in unique_uids:
                bucket = self._subs.get(uid)
                if bucket:
                    targets.extend(bucket)

        delivered = 0
        for q in targets:
            try:
                q.put_nowait(event)
                delivered += 1
            except queue.Full:
                # Đẩy sự kiện cũ nhất ra rồi chèn sự kiện mới — chống treo publisher & chống tràn RAM
                try:
                    q.get_nowait()
                except queue.Empty:
                    pass
                try:
                    q.put_nowait(event)
                    delivered += 1
                except queue.Full:
                    pass
        return delivered

    def subscriber_count(self, user_id: int | None = None) -> int:
        with self._lock:
            if user_id is not None:
                return len(self._subs.get(int(user_id), ()))
            return sum(len(b) for b in self._subs.values())


_BUS_LOCK = threading.Lock()
_DEFAULT_BUS: InMemoryChatBus | None = None


def get_chat_bus() -> InMemoryChatBus:
    """Singleton trả về ChatRealtimeBus đang hoạt động."""
    global _DEFAULT_BUS
    if _DEFAULT_BUS is None:
        with _BUS_LOCK:
            if _DEFAULT_BUS is None:
                _DEFAULT_BUS = InMemoryChatBus()
    return _DEFAULT_BUS


def reset_chat_bus() -> None:
    """Đặt lại singleton bus (chỉ dùng trong kiểm thử)."""
    global _DEFAULT_BUS
    with _BUS_LOCK:
        _DEFAULT_BUS = InMemoryChatBus()
