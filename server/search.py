"""Sökning efter mina bästa ord i bakgrunden, med delresultat medan den pågår.

POST /api/games/{id}/search startar (eller återanvänder) en sökning och
GET /api/search/{job} ger läget: antal ord hittills och de bästa hittills.
"""
from __future__ import annotations

import heapq
import threading
import time
import uuid
from collections import Counter, OrderedDict

from wfengine.board import Placement
from wfengine.fastgen import scored_plays
from wfengine.rules import BLANK


class _Cancelled(Exception):
    pass


def _leave(rack: str, pl: tuple) -> str:
    left = Counter(rack)
    for _, _, ch, blank in pl:
        left[BLANK if blank else ch] -= 1
    return "".join(ch * n for ch, n in sorted(left.items()) if n > 0)


def _describe(board, rack: str, score: int, pl: tuple) -> dict:
    placements = tuple(sorted(Placement(*t) for t in pl))
    w = board.evaluate(placements).main_word
    return {"kind": "play", "word": w.text if w else "", "row": w.row if w else -1,
            "col": w.col if w else -1, "horizontal": w.horizontal if w else True,
            "score": score, "leave": _leave(rack, pl), "exchanged": "",
            "placements": [{"row": p.row, "col": p.col, "letter": p.letter, "blank": p.blank}
                           for p in placements]}


def _top(board, rack: str, plays: list, n: int) -> list[dict]:
    best = heapq.nlargest(n, plays, key=lambda x: x[0])
    rows = [_describe(board, rack, s, pl) for s, pl in best]
    rows.sort(key=lambda m: (-m["score"], m["word"]))
    return rows


class Search:
    def __init__(self, key: tuple, limit: int):
        self.id = uuid.uuid4().hex[:12]
        self.key = key
        self.limit = limit
        self.cancelled = False
        self.state = {"job": self.id, "status": "running", "phase": "start", "found": 0,
                      "moves": [], "total_plays": None, "notes": [], "elapsed": 0.0}

    def run(self, board, rack: str, get_dict, notes: list[str]):
        t0 = time.perf_counter()
        last = [0.0]
        try:
            self.state = {**self.state, "phase": "dict"}
            d = get_dict()                                  # kan ta några sekunder första gången
            self.state = {**self.state, "phase": "search"}

            def progress(out):
                if self.cancelled:
                    raise _Cancelled
                now = time.perf_counter()
                if now - last[0] >= 0.15:                   # uppdatera listan ~7 ggr/s
                    last[0] = now
                    self.state = {**self.state, "found": len(out), "moves": _top(board, rack, out, self.limit),
                                  "elapsed": round(now - t0, 1)}

            plays = scored_plays(board, rack, d, progress)
            self.state = {**self.state, "status": "done", "found": len(plays), "total_plays": len(plays),
                          "moves": _top(board, rack, plays, self.limit), "notes": notes,
                          "elapsed": round(time.perf_counter() - t0, 1)}
        except _Cancelled:
            self.state = {**self.state, "status": "stopped"}
        except Exception as e:                              # visas i gränssnittet
            self.state = {**self.state, "status": "error", "error": str(e)}


class SearchManager:
    def __init__(self):
        self.jobs: OrderedDict[str, Search] = OrderedDict()
        self.lock = threading.Lock()

    def start(self, key: tuple, board, rack: str, get_dict, notes: list[str], limit: int = 30) -> dict:
        with self.lock:
            for s in self.jobs.values():                    # samma ställning: återanvänd
                if s.key == key and s.state["status"] in ("running", "done"):
                    return s.state
            for s in self.jobs.values():                    # samma match, ny ställning: avbryt gamla
                if s.key[0] == key[0]:
                    s.cancelled = True
            job = Search(key, limit)
            self.jobs[job.id] = job
            while len(self.jobs) > 20:
                self.jobs.popitem(last=False)
        threading.Thread(target=job.run, args=(board, rack, get_dict, notes), daemon=True).start()
        return job.state

    def get(self, job_id: str) -> dict | None:
        s = self.jobs.get(job_id)
        return s.state if s else None
