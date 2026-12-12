"""The recent RO waveform of the open RS-485 bus, for the app to draw.

The bridge and the monitor stream RO only, so this is the logic level the
MAX485 receiver saw, not the A and B voltages. Only the level changes are
kept, which is small enough to read a few times a second.
"""
from __future__ import annotations

import collections
import threading
import time

import numpy as np

from .uart_format import UartFormat, frame_symbols

KEEP_EDGES = 6000
KEEP_BYTES = 600
WINDOW_S = 0.25            # most of one burst shown
QUIET_S = 0.03             # a gap this long starts a new burst
PAD_S = 0.001              # idle drawn either side of it
KEEP_LINES = 500
JOIN_S = 0.15              # received words this close make one line


class RoTrace:
    def __init__(self):
        self._lock = threading.Lock()
        # What went over the bus, for the app's transcript. It outlives the
        # bridge or monitor that heard it.
        self._lines: collections.deque = collections.deque(maxlen=KEEP_LINES)
        self._seq = 0
        self.start("", UartFormat(), 1.0)

    def say(self, direction: str, words, join: bool = False) -> None:
        """A transcript line: *words* sent ("TX") or heard ("RX").

        With *join*, words that follow closely are added to the same line,
        since the open bus delivers a message in pieces.
        """
        now = time.time()
        with self._lock:
            last = self._lines[-1] if self._lines else None
            if (join and last and last["dir"] == direction
                    and now - last["until"] <= JOIN_S):
                last["words"] += list(words)
                last["until"] = now
            else:
                self._seq += 1
                self._lines.append({"seq": self._seq, "time": now,
                                    "until": now, "dir": direction,
                                    "words": list(words),
                                    "data_bits": self._data_bits})
            self._version += 1

    def start(self, source: str, fmt: UartFormat, rate: float) -> None:
        """Forget everything: *source* is taking the bus at *rate* samples/s."""
        with self._lock:
            self._source = source
            self._baud, self._data_bits = fmt.baud, fmt.data_bits
            self._rate = float(rate)
            self._position = 0
            self._level = 0 if fmt.invert else 1
            self._edges: collections.deque = collections.deque(maxlen=KEEP_EDGES)
            self._bytes: collections.deque = collections.deque(maxlen=KEEP_BYTES)
            self._version = getattr(self, "_version", 0) + 1

    def feed(self, bits: np.ndarray, rate: float) -> None:
        """The next samples of RO, as 0 and 1."""
        if not len(bits):
            return
        with self._lock:
            self._rate = float(rate)
            changes = np.flatnonzero(np.diff(bits.astype(np.int8),
                                             prepend=self._level))
            for index in changes[-KEEP_EDGES:].tolist():
                self._edges.append((self._position + index, int(bits[index])))
            if changes.size:
                self._version += 1
            self._level = int(bits[-1])
            self._position += len(bits)

    def mark(self, start: int, word: int, ok: bool, length: float,
             sent: bool = False) -> None:
        """A character decoded at sample *start*, *length* samples long."""
        with self._lock:
            self._bytes.append((start, start + length, word, ok, sent))
            self._version += 1

    def simulate(self, words, fmt: UartFormat, sent: bool = False) -> None:
        """No bus (the mock device): draw the frame *words* would make."""
        symbols = frame_symbols(words, fmt, 0, 2)
        quiet = np.full(int(QUIET_S * 2 * self._rate), 0 if fmt.invert else 1,
                        dtype=np.int8)
        self.feed(quiet, self._rate)
        start = self._position
        per_symbol = self._rate / fmt.symbol_rate
        index = (np.arange(int(len(symbols) * per_symbol)) / per_symbol)
        self.feed((np.array(symbols, dtype=np.int8) & 1)[
            index.astype(np.int64)], self._rate)
        char = fmt.char_bits * self._rate / fmt.baud
        step = char + fmt.word_gap_bits * self._rate / fmt.baud
        lead = (2 if fmt.lead_bits is None else fmt.lead_bits)
        first = start + lead * self._rate / fmt.baud
        for number, word in enumerate(words):
            self.mark(int(first + number * step), word, True, char, sent)

    def snapshot(self) -> dict:
        """The latest burst: times in milliseconds from its start."""
        with self._lock:
            edges = list(self._edges)
            marks = list(self._bytes)
            rate, version = self._rate, self._version
            head = {"source": self._source, "baud": self._baud,
                    "data_bits": self._data_bits, "version": version,
                    "lines": [{key: value for key, value in line.items()
                               if key != "until"} | {
                                   "words": list(line["words"])}
                              for line in self._lines]}
        if not edges:
            return {**head, "length_ms": 0, "level": 1, "edges": [],
                    "bytes": []}
        end = edges[-1][0]
        first = len(edges) - 1
        while (first > 0 and edges[first][0] - edges[first - 1][0]
               <= QUIET_S * rate and end - edges[first - 1][0]
               <= WINDOW_S * rate):
            first -= 1
        origin = edges[first][0] - PAD_S * rate
        stop = end + PAD_S * rate
        shown = [m for m in marks if m[1] > origin and m[0] < stop]
        stop = max([stop] + [m[1] for m in shown])

        def ms(sample: float) -> float:
            return round((sample - origin) / rate * 1000, 4)

        return {**head, "length_ms": ms(stop),
                # The level before the first change shown.
                "level": 1 - edges[first][1],
                "edges": [[ms(at), level] for at, level in edges[first:]],
                "bytes": [{"start_ms": ms(a), "end_ms": ms(b), "byte": word,
                           "error": not ok, "sent": sent}
                          for a, b, word, ok, sent in shown]}


ro_trace = RoTrace()
