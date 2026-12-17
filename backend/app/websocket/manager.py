"""WebSocket connection manager with topic-based broadcast.

Messages are typed, structured JSON:
    {"type": "capture_progress", "ts": 1717..., "data": {...}}

Worker threads (capture, decode) publish via `publish_threadsafe`; the manager
hops onto the asyncio loop. A dead/slow client never blocks others — sends
are isolated per client and failures disconnect that client only.
"""
from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from collections import defaultdict, deque
from typing import Dict, Optional, Set

from fastapi import WebSocket

log = logging.getLogger("msa.ws")
ACCELEROMETER_SEND_TIMEOUT_S = 0.01
# A binary waveform packet is currently one 32K-sample direct-FIFO quantum
# (~65 KB).  A stalled browser must be removed within the FPGA live FIFO's
# headroom; waiting 250 ms here lets the producer outrun that FIFO and turns
# the transport into a source overrun.  Healthy local/browser sockets queue
# the packet in the kernel immediately, while a genuinely blocked socket is
# isolated by this deadline.
BINARY_WAVEFORM_SEND_TIMEOUT_S = 0.01
# Status, capture, log and session topics: small messages, not latency
# critical, but sent to each client in turn. One stalled client (a phone that
# went to sleep with its TCP window full) used to hold the send, and so every
# other client, indefinitely. Give each send this long, then evict it.
BROADCAST_SEND_TIMEOUT_S = 0.5
# Open WebSockets across all topics. The app opens about eight per browser
# tab, so this allows several tabs and phones while bounding what one paired
# client can hold open.
MAX_WS_CLIENTS = 64
# Close code for a socket refused because MAX_WS_CLIENTS are already open. A
# private-use code, distinct from 1013 which eviction of a slow consumer uses,
# so the page can tell "too many windows" from "you were too slow".
WS_REFUSED_CLOSE_CODE = 4429
WS_REFUSED_REASON = "too many live connections"
# Longest page client id kept (ids are random strings the page makes up).
MAX_CLIENT_ID_LEN = 64


if hasattr(asyncio, "timeout"):
    async def _send_within(send, timeout_s: float) -> None:
        """Await one socket send under a deadline, in the caller's own task.

        asyncio.wait_for on Python 3.11 wraps the send in a new task, which
        costs about three event-loop iterations per packet. A drain that slow
        falls behind a publisher that yields once per packet, the pending
        queue reaches its limit and a HEALTHY client is evicted as if it were
        stalled. asyncio.timeout adds the deadline without a task switch.
        """
        async with asyncio.timeout(timeout_s):
            await send
else:  # pragma: no cover - Python 3.10 has no asyncio.timeout; keep the task-based deadline.
    async def _send_within(send, timeout_s: float) -> None:
        await asyncio.wait_for(send, timeout=timeout_s)
# The pose/status mailbox replaces stale values, so it must not attempt to
# serialize and send every decoded sensor frame.  At the direct tap rate that
# would make JSON/WebSocket work compete with the USB reader for the GIL and
# can cause the FPGA FIFO to overflow.  The raw waveform topic remains the
# ordered decoder source; this cadence only limits replaceable presentation
# targets.
POSE_SEND_INTERVAL_S = 1.0 / 60.0
# Raw waveform is an ordered live transport, but it must not become an
# unbounded second ring in the asyncio thread. If one browser cannot drain
# two chunks promptly, evict that client instead of dropping a packet for
# every subscriber. The sequence remains lossless for each healthy client.
MAX_WAVEFORM_PENDING_CHUNKS = 2


class ConnectionManager:
    def __init__(self) -> None:
        self._topics: Dict[str, Set[WebSocket]] = defaultdict(set)
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        # Handshakes past the cap check but not yet registered (see connect).
        self._connecting = 0
        # Which window each open socket belongs to: the page's client id, or
        # the socket itself when it sent none (so scripts count one each).
        self._window_of: Dict[WebSocket, object] = {}
        # High-rate sensor topics use one FIFO mailbox per topic. The capture
        # decoder has already validated each sample; replacing queued values
        # here would turn a healthy live stream into an accidental decimator.
        # Individual slow/dead sockets are still isolated by the bounded send
        # tasks in _broadcast_accelerometer.
        self._latest_lock = threading.Lock()
        self._latest_pending: dict[str, deque[tuple[str, dict]]] = {}
        self._latest_draining: set[str] = set()
        # A pose is a replaceable presentation target, not archival history.
        # Keep this mailbox independent from the lossless accelerometer FIFO:
        # a slow client can never make a new pose wait behind old samples.
        self._latest_value_pending: dict[str, tuple[str, dict]] = {}
        self._latest_value_draining: set[str] = set()
        # Binary waveform delivery is lossless for each healthy subscriber.
        # Queues are per client so one blocked browser cannot make the shared
        # topic drop packets for every other browser.  A queue reaching the
        # small bound means that client is no longer a live consumer; it is
        # removed instead of silently delivering a sequence gap.
        self._binary_pending: dict[str, dict[WebSocket, deque[bytes]]] = {}
        self._binary_draining: set[tuple[str, WebSocket]] = set()
        # The legacy JSON/base64 waveform endpoint has the same ordered
        # transport contract as the binary endpoint. Keep its queues per
        # client so a slow fallback browser cannot create gaps for others.
        self._text_waveform_pending: dict[
            str, dict[WebSocket, deque[tuple[str, dict]]]] = {}
        self._text_waveform_draining: set[tuple[str, WebSocket]] = set()

    def set_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    @property
    def client_count(self) -> int:
        return sum(len(s) for s in self._topics.values())

    @property
    def window_count(self) -> int:
        """Distinct windows among open sockets (sockets sharing a client id
        count once; sockets without one count each)."""
        return len({self._window_of.get(ws, ws)
                    for sockets in self._topics.values() for ws in sockets})

    def has_subscribers(self, topic: str) -> bool:
        """Return whether a topic currently has a live consumer."""
        return bool(self._topics.get(topic))

    async def connect(self, ws: WebSocket, topic: str,
                      client_id: Optional[str] = None) -> bool:
        """Accept and register a client; False once MAX_WS_CLIENTS are
        connected. The refused socket is accepted and then closed with
        WS_REFUSED_CLOSE_CODE (a close before accept reaches the browser as an
        anonymous failed handshake, 1006), and never enters a topic set. The
        token gates who may connect; this bounds how many sockets they can
        hold open. ``client_id`` names the page, for counting windows."""
        # Count handshakes still in accept() too: the check and the
        # registration are split by an await, so without the reservation two
        # handshakes racing at the limit could both pass. The check and the
        # increment run with no await between them (one event loop thread).
        if self.client_count + self._connecting >= MAX_WS_CLIENTS:
            log.warning("ws refused topic=%s: %d clients connected",
                        topic, self.client_count + self._connecting)
            try:
                await ws.accept()
                await ws.close(code=WS_REFUSED_CLOSE_CODE,
                               reason=WS_REFUSED_REASON)
            except Exception:
                pass  # the peer already went away
            return False
        self._connecting += 1
        try:
            await ws.accept()
        finally:
            self._connecting -= 1
        self._topics[topic].add(ws)
        if client_id:
            self._window_of[ws] = client_id[:MAX_CLIENT_ID_LEN]
        log.info("ws connect topic=%s clients=%d", topic, self.client_count)
        return True

    def disconnect(self, ws: WebSocket, topic: str) -> None:
        self._topics[topic].discard(ws)
        self._window_of.pop(ws, None)
        with self._latest_lock:
            self._remove_pending_client(topic, ws)
            if not self._binary_pending.get(topic):
                self._binary_pending.pop(topic, None)
            if not self._text_waveform_pending.get(topic):
                self._text_waveform_pending.pop(topic, None)

    def _remove_pending_client(self, topic: str, ws: WebSocket) -> None:
        """Remove a client from every ordered mailbox (caller holds the lock)."""
        self._topics[topic].discard(ws)
        for pending_by_client in (
            self._binary_pending.get(topic),
            self._text_waveform_pending.get(topic),
        ):
            if pending_by_client is None:
                continue
            pending_by_client.pop(ws, None)

    async def _close_evicted_socket(self, ws: WebSocket) -> None:
        try:
            await ws.close(code=1013, reason="slow websocket consumer")
        except TypeError:
            # Keep small test doubles and older ASGI adapters compatible with
            # the standard close() shape.
            try:
                await ws.close()
            except Exception:
                pass
        except Exception:
            pass

    def _schedule_socket_close(self, ws: WebSocket) -> None:
        """Close an evicted socket without blocking its publishing thread."""
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        close_coro = self._close_evicted_socket(ws)
        try:
            asyncio.run_coroutine_threadsafe(close_coro, loop)
        except RuntimeError:
            close_coro.close()

    @staticmethod
    def _encode_message(type_: str, data: dict) -> str:
        payload = data
        trace = data.get("trace") if isinstance(data, dict) else None
        if isinstance(trace, dict):
            payload = {**data, "trace": {
                **trace, "websocket_send_started_at": time.time()}}
        return json.dumps({"type": type_, "ts": time.time(), "data": payload})

    async def broadcast(self, topic: str, type_: str, data: dict) -> None:
        if topic in ("accelerometer", "accelerometer_pose", "accelerometer_waveform") \
                and not self._topics.get(topic):
            # Avoid building a large traced sensor payload when the optional
            # topic has no consumers. This also covers the small race where a
            # client disconnects after a producer enqueues a message.
            return
        # Copy the nested trace so an archival send and a pose send can carry
        # their own send timestamp without racing on one dict.
        msg = self._encode_message(type_, data)
        if topic in ("accelerometer", "accelerometer_pose", "accelerometer_waveform"):
            await self._broadcast_accelerometer(msg, topic)
            return
        clients = list(self._topics.get(topic, ()))
        # Send to every client at once, each under its own deadline, so a
        # stalled client delays the others by nothing rather than by up to
        # BROADCAST_SEND_TIMEOUT_S each. Each client still gets messages in
        # order: the next broadcast starts after this one returns.
        results = await asyncio.gather(
            *(_send_within(ws.send_text(msg), BROADCAST_SEND_TIMEOUT_S)
              for ws in clients),
            return_exceptions=True)
        dead = [ws for ws, result in zip(clients, results)
                if isinstance(result, BaseException)]
        for ws in dead:
            self._topics[topic].discard(ws)
            self._schedule_socket_close(ws)

    async def _broadcast_accelerometer(self, msg: str, topic: str = "accelerometer") -> None:
        """Fan out live samples without letting one socket block the rest."""
        clients = list(self._topics.get(topic, ()))
        if not clients:
            return
        tasks = {
            asyncio.create_task(ws.send_text(msg)): ws for ws in clients}
        done, pending = await asyncio.wait(
            tasks, timeout=ACCELEROMETER_SEND_TIMEOUT_S)
        for task in pending:
            task.cancel()
            self._topics[topic].discard(tasks[task])
        for task in done:
            try:
                task.result()
            except Exception:
                self._topics[topic].discard(tasks[task])

    @staticmethod
    def _copy_with_enqueue_trace(data: dict) -> dict:
        """Stamp a trace without mutating the producer's shared payload."""
        trace = data.get("trace") if isinstance(data, dict) else None
        if not isinstance(trace, dict):
            return data
        return {**data, "trace": {
            **trace, "websocket_enqueued_at": time.time()}}

    def publish_threadsafe(self, topic: str, type_: str, data: dict) -> None:
        """Publish from any thread; no-op if the loop isn't running yet."""
        if self._loop is None or self._loop.is_closed():
            return
        if topic == "accelerometer_waveform":
            self._publish_text_waveform_threadsafe(topic, type_, data)
            return
        if topic == "accelerometer":
            # The archival history socket is optional. Ordinary tracking has
            # no reason to enqueue or JSON-serialize every sample when nobody
            # is consuming that history; doing so can starve the separate
            # latest-value pose mailbox on the event loop.
            if not self._topics.get(topic):
                return
            with self._latest_lock:
                queue = self._latest_pending.setdefault(topic, deque())
                queue.append((type_, self._copy_with_enqueue_trace(data)))
                if topic in self._latest_draining:
                    return
                self._latest_draining.add(topic)
            try:
                asyncio.run_coroutine_threadsafe(
                    self._drain_latest(topic), self._loop)
            except RuntimeError:
                with self._latest_lock:
                    self._latest_draining.discard(topic)
            return
        try:
            asyncio.run_coroutine_threadsafe(
                self.broadcast(topic, type_, data), self._loop)
        except RuntimeError:
            pass

    def _publish_text_waveform_threadsafe(self, topic: str, type_: str,
                                           data: dict) -> None:
        clients = list(self._topics.get(topic, ()))
        if not clients:
            return
        item = (type_, self._copy_with_enqueue_trace(data))
        to_schedule: list[tuple[str, WebSocket]] = []
        evicted: list[WebSocket] = []
        with self._latest_lock:
            pending_by_client = self._text_waveform_pending.setdefault(topic, {})
            for ws in clients:
                if ws not in self._topics.get(topic, ()):
                    continue
                queue = pending_by_client.setdefault(ws, deque())
                if len(queue) >= MAX_WAVEFORM_PENDING_CHUNKS:
                    self._remove_pending_client(topic, ws)
                    evicted.append(ws)
                    continue
                queue.append(item)
                key = (topic, ws)
                if key not in self._text_waveform_draining:
                    self._text_waveform_draining.add(key)
                    to_schedule.append(key)
            if not pending_by_client:
                self._text_waveform_pending.pop(topic, None)
        for ws in evicted:
            self._schedule_socket_close(ws)
        for drain_topic, drain_ws in to_schedule:
            try:
                asyncio.run_coroutine_threadsafe(
                    self._drain_text_waveform_client(drain_topic, drain_ws),
                    self._loop)
            except RuntimeError:
                with self._latest_lock:
                    self._text_waveform_draining.discard((drain_topic, drain_ws))

    def publish_latest_threadsafe(self, topic: str, type_: str,
                                  data: dict) -> None:
        """Publish only the newest value for a replaceable topic.

        This is intentionally separate from ``publish_threadsafe``.  The
        accelerometer history topic is lossless, while the pose topic is a
        single latest target that must supersede any stale pending value.
        """
        if self._loop is None or self._loop.is_closed():
            return
        if not self._topics.get(topic):
            return
        with self._latest_lock:
            self._latest_value_pending[topic] = (
                type_, self._copy_with_enqueue_trace(data))
            if topic in self._latest_value_draining:
                return
            self._latest_value_draining.add(topic)
        try:
            asyncio.run_coroutine_threadsafe(
                self._drain_latest_value(topic), self._loop)
        except RuntimeError:
            with self._latest_lock:
                self._latest_value_draining.discard(topic)

    def publish_binary_threadsafe(self, topic: str, data: bytes) -> None:
        """Publish an ordered binary stream from a worker thread.

        Each binary subscriber gets its own tiny FIFO.  Do not use a shared
        latest-value queue here: dropping an old waveform packet creates a
        sequence gap that makes the frontend decoder discard the stream.
        """
        if self._loop is None or self._loop.is_closed():
            return
        clients = list(self._topics.get(topic, ()))
        if not clients:
            return
        to_schedule: list[tuple[str, WebSocket]] = []
        evicted: list[WebSocket] = []
        with self._latest_lock:
            pending_by_client = self._binary_pending.setdefault(topic, {})
            for ws in clients:
                # The client may have disconnected after the snapshot.
                if ws not in self._topics.get(topic, ()):
                    continue
                queue = pending_by_client.setdefault(ws, deque())
                if len(queue) >= MAX_WAVEFORM_PENDING_CHUNKS:
                    # This client has stopped consuming.  Removing it now is
                    # preferable to dropping an arbitrary waveform packet and
                    # pretending the remaining stream is still contiguous.
                    self._remove_pending_client(topic, ws)
                    evicted.append(ws)
                    continue
                queue.append(bytes(data))
                key = (topic, ws)
                if key not in self._binary_draining:
                    self._binary_draining.add(key)
                    to_schedule.append(key)
            if not pending_by_client:
                self._binary_pending.pop(topic, None)
        for ws in evicted:
            self._schedule_socket_close(ws)
        for drain_topic, drain_ws in to_schedule:
            try:
                asyncio.run_coroutine_threadsafe(
                    self._drain_binary_client(drain_topic, drain_ws), self._loop)
            except RuntimeError:
                with self._latest_lock:
                    self._binary_draining.discard((drain_topic, drain_ws))

    async def _broadcast_binary(self, topic: str, data: bytes) -> None:
        clients = list(self._topics.get(topic, ()))
        if not clients:
            return
        tasks = {
            asyncio.create_task(ws.send_bytes(data)): ws for ws in clients}
        done, pending = await asyncio.wait(
            tasks, timeout=BINARY_WAVEFORM_SEND_TIMEOUT_S)
        for task in pending:
            task.cancel()
            ws = tasks[task]
            self._topics[topic].discard(ws)
            self._schedule_socket_close(ws)
        for task in done:
            try:
                task.result()
            except Exception:
                ws = tasks[task]
                self._topics[topic].discard(ws)
                self._schedule_socket_close(ws)

    async def _drain_binary(self, topic: str) -> None:
        """Compatibility drain for callers from before per-client queues."""
        with self._latest_lock:
            clients = list(self._binary_pending.get(topic, {}))
        for ws in clients:
            await self._drain_binary_client(topic, ws)

    async def _drain_binary_client(self, topic: str, ws: WebSocket) -> None:
        pending = False
        key = (topic, ws)
        try:
            while True:
                with self._latest_lock:
                    pending_by_client = self._binary_pending.get(topic)
                    queue = pending_by_client.get(ws) if pending_by_client else None
                    item = queue.popleft() if queue else None
                    if queue is not None and not queue:
                        pending_by_client.pop(ws, None)
                        if not pending_by_client:
                            self._binary_pending.pop(topic, None)
                if item is None:
                    return
                try:
                    await _send_within(
                        ws.send_bytes(item), BINARY_WAVEFORM_SEND_TIMEOUT_S)
                except Exception:
                    with self._latest_lock:
                        self._remove_pending_client(topic, ws)
                    self._schedule_socket_close(ws)
                    return
                # Keep a busy local socket fair to the rest of the event loop.
                await asyncio.sleep(0)
        finally:
            with self._latest_lock:
                self._binary_draining.discard(key)
                pending_by_client = self._binary_pending.get(topic)
                pending = bool(
                    pending_by_client
                    and ws in pending_by_client
                    and ws in self._topics.get(topic, ())
                )
                if pending:
                    self._binary_draining.add(key)
            if pending:
                try:
                    asyncio.create_task(self._drain_binary_client(topic, ws))
                except RuntimeError:
                    with self._latest_lock:
                        self._binary_draining.discard(key)

    async def _drain_text_waveform_client(self, topic: str, ws: WebSocket) -> None:
        """Drain one legacy JSON waveform subscriber in packet order."""
        pending = False
        key = (topic, ws)
        try:
            while True:
                with self._latest_lock:
                    pending_by_client = self._text_waveform_pending.get(topic)
                    queue = pending_by_client.get(ws) if pending_by_client else None
                    item = queue.popleft() if queue else None
                    if queue is not None and not queue:
                        pending_by_client.pop(ws, None)
                        if not pending_by_client:
                            self._text_waveform_pending.pop(topic, None)
                if item is None:
                    return
                try:
                    await _send_within(
                        ws.send_text(self._encode_message(item[0], item[1])),
                        BINARY_WAVEFORM_SEND_TIMEOUT_S)
                except Exception:
                    with self._latest_lock:
                        self._remove_pending_client(topic, ws)
                    self._schedule_socket_close(ws)
                    return
                await asyncio.sleep(0)
        finally:
            with self._latest_lock:
                self._text_waveform_draining.discard(key)
                pending_by_client = self._text_waveform_pending.get(topic)
                pending = bool(
                    pending_by_client
                    and ws in pending_by_client
                    and ws in self._topics.get(topic, ())
                )
                if pending:
                    self._text_waveform_draining.add(key)
            if pending:
                try:
                    asyncio.create_task(
                        self._drain_text_waveform_client(topic, ws))
                except RuntimeError:
                    with self._latest_lock:
                        self._text_waveform_draining.discard(key)

    async def _drain_latest(self, topic: str) -> None:
        """Drain every ordered live item in FIFO order."""
        fairness_budget = 32
        try:
            while True:
                with self._latest_lock:
                    queue = self._latest_pending.get(topic)
                    item = queue.popleft() if queue else None
                    if queue is not None and not queue:
                        self._latest_pending.pop(topic, None)
                if item is None:
                    return
                await self.broadcast(topic, item[0], item[1])
                fairness_budget -= 1
                if fairness_budget <= 0:
                    # ``send_text`` can complete immediately (especially for
                    # a local browser). Yield after a bounded batch so a
                    # high-rate producer cannot monopolize the event loop,
                    # while avoiding one scheduler turn per sensor sample.
                    fairness_budget = 32
                    await asyncio.sleep(0)
        finally:
            with self._latest_lock:
                self._latest_draining.discard(topic)
                # A producer may have won the race after the empty check but
                # before cleanup. Leave a fresh drain scheduled for it.
                pending = bool(self._latest_pending.get(topic))
                if pending and self._loop is not None and not self._loop.is_closed():
                    self._latest_draining.add(topic)
            if pending and self._loop is not None and not self._loop.is_closed():
                try:
                    asyncio.create_task(self._drain_latest(topic))
                except RuntimeError:
                    with self._latest_lock:
                        self._latest_draining.discard(topic)

    async def _drain_latest_value(self, topic: str) -> None:
        """Send the newest pending value, dropping stale intermediate ones."""
        pending = False
        try:
            while True:
                with self._latest_lock:
                    item = self._latest_value_pending.pop(topic, None)
                if item is None:
                    return
                await self.broadcast(topic, item[0], item[1])
                # Yield so producers can replace the one-item mailbox without
                # adding a fixed display-period delay to acquisition.
                await asyncio.sleep(POSE_SEND_INTERVAL_S)
        finally:
            with self._latest_lock:
                self._latest_value_draining.discard(topic)
                pending = topic in self._latest_value_pending
                if pending and self._loop is not None and not self._loop.is_closed():
                    self._latest_value_draining.add(topic)
            if pending and self._loop is not None and not self._loop.is_closed():
                try:
                    asyncio.create_task(self._drain_latest_value(topic))
                except RuntimeError:
                    with self._latest_lock:
                        self._latest_value_draining.discard(topic)

    def publish(self, topic: str, type_: str, data: dict) -> None:
        """Publish from async context (fire-and-forget)."""
        if self._loop is None:
            return
        self._loop.create_task(self.broadcast(topic, type_, data))


manager = ConnectionManager()
