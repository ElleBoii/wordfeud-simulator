"""Motståndarens bästa svar och troliga brickor.

1. Hitta kandidater: dra ett urval möjliga motståndarhänder ur de osedda
   brickorna och generera alla drag för var och en (find_moves, kan köras
   fördelat på flera processer). Varje placering sparas med sin högsta poäng.
2. Exakt sannolikhet (play_probability): chansen att en slumpad hand med k
   brickor ur de osedda innehåller de bokstäver placeringen kräver, där blanka
   får ersätta saknade bokstäver. Räknas exakt med kombinatorik, inte urval.
3. Fördelningen av motståndarens bästa poäng tas från urvalet av händer.
"""
from __future__ import annotations

import math
import random
from collections import Counter
from functools import lru_cache

from .board import Board, Placement
from .dictionary import Dictionary
from .fastgen import scored_plays
from .rules import BLANK


def sample_racks(unseen: list[str], k: int, n: int, seed: int) -> list[str]:
    """n slumpade händer med k brickor. Är alla osedda brickor motståndarens
    (påsen tom) finns bara en möjlig hand."""
    if len(unseen) <= k:
        return ["".join(sorted(unseen))]
    rng = random.Random(seed)
    return ["".join(rng.sample(unseen, k)) for _ in range(n)]


def find_moves(board: Board, racks: list[str], dictionary: Dictionary, keep: int = 20000):
    """Ger (bästa placeringar, bästa poäng per hand).
    Placeringar: {nyckel: (poäng, placeringar)} där nyckeln är placeringen utan
    blankflaggor (samma ord på samma plats), med högsta poängen som setts."""
    best: dict[tuple, tuple[int, tuple]] = {}
    per_rack = []
    for rack in racks:
        top = 0
        for score, pl in scored_plays(board, rack, dictionary):
            if score > top:
                top = score
            key = tuple(sorted((r, c, ch) for r, c, ch, _ in pl))
            hit = best.get(key)
            if hit is None or score > hit[0]:
                best[key] = (score, pl)
        per_rack.append(top)
    if len(best) > keep:
        best = dict(sorted(best.items(), key=lambda kv: -kv[1][0])[:keep])
    return best, per_rack


@lru_cache(maxsize=None)
def _comb(n: int, k: int) -> int:
    return math.comb(n, k) if 0 <= k <= n else 0


def play_probability(unseen: Counter, k: int, need: Counter) -> float:
    """P(en slumpad hand med k brickor ur 'unseen' räcker till 'need').
    Blanka i handen ersätter saknade bokstäver. Exakt (hypergeometrisk)."""
    total_n = sum(unseen.values())
    if k <= 0 or total_n == 0:
        return 0.0
    k = min(k, total_n)
    blanks = unseen.get(BLANK, 0)
    letters = [(ch, n) for ch, n in need.items() if ch != BLANK]
    need_letters = {ch for ch, _ in letters}
    others = total_n - blanks - sum(unseen.get(ch, 0) for ch in need_letters)
    # DP över de bokstäver som behövs: (antal dragna, underskott) -> antal sätt
    states = {(0, 0): 1}
    for ch, n in letters:
        avail = unseen.get(ch, 0)
        nxt: dict[tuple[int, int], int] = {}
        for (used, deficit), ways in states.items():
            for x in range(0, min(avail, k - used) + 1):
                key = (used + x, deficit + max(0, n - x))
                nxt[key] = nxt.get(key, 0) + ways * _comb(avail, x)
        states = nxt
    good = 0
    for (used, deficit), ways in states.items():
        for b in range(deficit, min(blanks, k - used) + 1):
            rest = k - used - b
            good += ways * _comb(blanks, b) * _comb(others, rest)
    return good / _comb(total_n, k)


def describe_move(board: Board, pl: tuple) -> dict:
    placements = tuple(sorted(Placement(*t) for t in pl))
    res = board.evaluate(placements)
    w = res.main_word
    return {"word": w.text if w else "", "row": w.row if w else -1, "col": w.col if w else -1,
            "horizontal": w.horizontal if w else True, "score": res.score,
            "placements": [{"row": p.row, "col": p.col, "letter": p.letter, "blank": p.blank}
                           for p in placements]}


def summarize(board: Board, unseen: Counter, k: int, best: dict, per_rack: list[int],
              my_score: int | None, top: int = 5, min_prob: float = 0.01) -> dict:
    """De 'top' högst poänggivande svaren med minst min_prob chans + fördelning."""
    rows = []
    for key, (score, pl) in sorted(best.items(), key=lambda kv: -kv[1][0]):
        need = Counter(ch for _, _, ch in key)
        p = play_probability(unseen, k, need)
        if p < min_prob:
            continue
        d = describe_move(board, pl)
        d["probability"] = round(100 * p, 1)
        rows.append(d)
        if len(rows) >= top:
            break
    n = len(per_rack)
    out = {"moves": rows, "samples": n, "min_prob": round(100 * min_prob, 1),
           "avg_best": round(sum(per_rack) / n, 1) if n else None}
    if my_score is not None and n:
        out["my_score"] = my_score
        out["p_beats_me"] = round(100 * sum(1 for s in per_rack if s > my_score) / n, 1)
    return out


def likely_rack(unseen: Counter, k: int) -> tuple[str, float]:
    """Den mest sannolika handen (som multimängd) och dess sannolikhet."""
    total_n = sum(unseen.values())
    k = min(k, total_n)
    items = sorted(unseen.items())
    # DP: antal valda -> (log-vikt, val)
    dp = {0: (0.0, ())}
    for ch, n in items:
        nxt = {}
        for used, (lw, pick) in dp.items():
            for x in range(0, min(n, k - used) + 1):
                cand = (lw + math.log(_comb(n, x)), pick + ((ch, x),) if x else pick)
                u = used + x
                if u not in nxt or cand[0] > nxt[u][0]:
                    nxt[u] = cand
        dp = nxt
    lw, pick = dp[k]
    rack = "".join(ch * x for ch, x in pick)
    return rack, math.exp(lw) / _comb(total_n, k)
