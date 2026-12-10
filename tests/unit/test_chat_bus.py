"""Unit tests cho app/engine/chat_bus.py (Task 131 Bước 2)."""

from __future__ import annotations

from app.engine.chat_bus import InMemoryChatBus


def test_in_memory_chat_bus_routes_by_user_and_multi_tab() -> None:
    bus = InMemoryChatBus(max_queue_size=16)
    q1_a = bus.subscribe(1)
    q1_b = bus.subscribe(1)
    q2 = bus.subscribe(2)
    assert bus.subscriber_count(1) == 2
    assert bus.subscriber_count() == 3

    delivered = bus.publish([1, 3], "message.created", {"room_id": 9, "body": "Hello"})
    assert delivered == 2
    assert q1_a.get_nowait().payload["room_id"] == 9
    assert q1_b.get_nowait().payload["body"] == "Hello"
    assert q2.empty()

    bus.unsubscribe(1, q1_a)
    bus.unsubscribe(1, q1_b)
    assert bus.subscriber_count(1) == 0


def test_in_memory_chat_bus_drops_oldest_when_full_without_blocking() -> None:
    bus = InMemoryChatBus(max_queue_size=8)
    q = bus.subscribe(5)
    for i in range(15):
        bus.publish([5], "ping", {"seq": i})
    items = []
    while not q.empty():
        items.append(q.get_nowait().payload["seq"])
    assert len(items) == 8
    assert items[-1] == 14
