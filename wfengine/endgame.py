"""Exakt slutspel när påsen är tom.

När påsen är tom är motståndarens hand känd (= de osedda brickorna), så matchen
är ett spel med full information. Lösaren söker med negamax + alfa–beta,
transpositionstabell och iterativ fördjupning:

* Värdet av en ställning = (spelaren vid draget) − (motståndaren) i poäng från
  och med nu till matchslut, inklusive slutjusteringen enligt
  rules.end_of_game (tappa egen handsumma, gå ut = få motståndarens).
* Drag: alla lagda ord + pass (byte är inte tillåtet med tom påse).
* Matchen slutar när någon gått ut eller efter N pass i rad (config).
* Djupet ökas ett drag i taget. Om en hel sökning aldrig når djupgränsen
  (alla linjer spelades till matchslut) är resultatet exakt. Hinns det inte
  inom tidsgränsen används det senast fullständiga djupet, där ställningarna
  vid djupgränsen värderas som "bästa draget just nu" (uppskattning).

Rotdragen kan delas upp på flera processer (solve_root tar en delmängd).
"""
from __future__ import annotations

import time
from dataclasses import dataclass

from .board import Board, Placement
from .dictionary import Dictionary
from .fastgen import scored_plays
from .rules import BLANK, Rules, rack_value

INF = 10 ** 9
PASS = ("pass", 0, (), "")


class Timeout(Exception):
    pass


def _remove(rack: str, used: str) -> str:
    r = list(rack)
    for ch in used:
        r.remove(ch)
    return "".join(sorted(r))


def used_letters(pl) -> str:
    return "".join(sorted(BLANK if b else ch for _, _, ch, b in pl))


@dataclass
class RootResult:
    move: tuple                 # ("play", poäng, placeringar, använda) eller PASS
    value: int                  # nettopoäng för mig från nu till slut (inkl. draget)
    upper_bound: bool           # True = värdet är bara en övre gräns (sämre än topplistan)
    pv: tuple                   # bästa fortsättning efter draget (motståndaren först)


class Solver:
    def __init__(self, rules: Rules, board: Board, dictionary: Dictionary, deadline: float,
                 width: int = 0):
        self.rules = rules
        self.board = board.copy()
        self.d = dictionary
        self.deadline = deadline
        self.width = width                      # 0 = alla drag (exakt)
        eog = rules.end_of_game
        self.k_out = int(eog.get("going_out_adds_opponent_rack", True)) + int(eog.get("subtract_own_rack", True))
        self.sub_own = int(eog.get("subtract_own_rack", True))
        self.max_passes = eog["consecutive_passes_to_end"]
        self.placed: list[tuple] = []           # drag lagda sedan roten (för nycklar)
        self.mcache: dict[tuple, list] = {}
        self.tt: dict[tuple, tuple] = {}
        self.horizon = 0                        # antal gånger djupgränsen nåtts
        self.nodes = 0

    # --- drag ---
    def _key(self) -> tuple:
        return tuple(sorted(self.placed))

    def moves(self, rack: str) -> list[tuple]:
        key = (self._key(), rack)
        hit = self.mcache.get(key)
        if hit is None:
            if time.time() > self.deadline:
                raise Timeout
            hit = [("play", s, pl, used_letters(pl)) for s, pl in scored_plays(self.board, rack, self.d)]
            hit.sort(key=lambda m: -m[1])
            if len(self.mcache) > 100_000:
                self.mcache.clear()
            self.mcache[key] = hit
        return hit

    def _do(self, m):
        self.board.apply(Placement(*t) for t in m[2])
        self.placed.extend(m[2])

    def _undo(self, m):
        self.board.remove(Placement(*t) for t in m[2])
        del self.placed[-len(m[2]):]

    # --- sökning ---
    def _leaf(self, me: str, opp: str) -> int:
        """Uppskattning vid djupgränsen: bästa draget nu (gå ut räknas fullt)."""
        self.horizon += 1
        best = 0
        ov = rack_value(self.rules, opp)
        for m in self.moves(me):
            v = m[1] + (ov * self.k_out if len(m[3]) == len(me) else 0)
            if v > best:
                best = v
        return best

    def negamax(self, me: str, opp: str, passes: int, depth: int, alpha: int, beta: int):
        """Ger (värde, pv) för spelaren vid draget med hand 'me'."""
        self.nodes += 1
        if depth <= 0:
            return self._leaf(me, opp), ()
        key = (self._key(), me, opp, passes)
        e = self.tt.get(key)
        best_first = None
        if e is not None:
            e_depth, lo, hi, complete, pv, best_first = e
            if complete or e_depth >= depth:
                if not complete:
                    self.horizon += 1               # värdet bygger på en djupgräns
                if lo == hi:
                    return lo, pv
                if lo >= beta:
                    return lo, ()
                if hi <= alpha:
                    return hi, ()
        a0 = alpha
        h0 = self.horizon
        ov = rack_value(self.rules, opp)
        moves = self.moves(me)
        if self.width and len(moves) > self.width:
            outs = [m for m in moves[self.width:] if len(m[3]) == len(me)]
            moves = moves[:self.width] + outs
        order = sorted(moves, key=lambda m: (len(m[3]) != len(me), -m[1]))   # gå ut först
        if best_first is not None and best_first in order:
            order.remove(best_first)
            order.insert(0, best_first)
        order.append(PASS)

        best, best_pv, best_m = -INF, (), None
        for m in order:
            if m is PASS:
                if passes + 1 >= self.max_passes:
                    v, pv = self.sub_own * (ov - rack_value(self.rules, me)), ()
                else:
                    cv, cpv = self.negamax(opp, me, passes + 1, depth - 1, -beta, -alpha)
                    v, pv = -cv, cpv
            else:
                rest = _remove(me, m[3])
                if not rest:
                    v, pv = m[1] + ov * self.k_out, ()
                else:
                    self._do(m)
                    try:
                        cv, cpv = self.negamax(opp, rest, 0, depth - 1, m[1] - beta, m[1] - alpha)
                    finally:
                        self._undo(m)
                    v, pv = m[1] - cv, cpv
            if v > best:
                best, best_pv, best_m = v, (m,) + pv, m
                if v > alpha:
                    alpha = v
                    if alpha >= beta:
                        break
        complete = self.horizon == h0
        lo, hi = (-INF, INF)
        if best <= a0:
            hi = best
        elif best >= beta:
            lo = best
        else:
            lo = hi = best
        if len(self.tt) > 400_000:
            self.tt.clear()
        self.tt[key] = (depth, lo, hi, complete, best_pv if lo == hi else (), best_m if best_m is not PASS else None)
        return best, best_pv

    def root_value(self, m, me: str, opp: str, passes: int, depth: int, alpha: int):
        """Värdet för mig av rotdraget m (fönster [alpha, ∞))."""
        ov = rack_value(self.rules, opp)
        if m is PASS or m[0] == "pass":
            if passes + 1 >= self.max_passes:
                return self.sub_own * (ov - rack_value(self.rules, me)), ()
            cv, pv = self.negamax(opp, me, passes + 1, depth - 1, -INF, -alpha)
            return -cv, pv
        rest = _remove(me, m[3])
        if not rest:
            return m[1] + ov * self.k_out, ()
        self._do(m)
        try:
            cv, pv = self.negamax(opp, rest, 0, depth - 1, -INF, m[1] - alpha)
        finally:
            self._undo(m)
        return m[1] - cv, pv

    def solve_root(self, me: str, opp: str, passes: int, roots: list, keep: int = 10,
                   max_depth: int = 40, progress=None):
        """Iterativ fördjupning över rotdragen 'roots'.
        Ger (resultat sorterade bäst först, djup, exakt, avbruten)."""
        results: list[RootResult] = []
        order = list(roots)
        depth = 1
        done_depth = 0
        exact = False
        timed_out = False
        while depth <= max_depth:
            h0 = self.horizon
            cur: list[RootResult] = []
            try:
                for m in order:
                    tops = sorted((r.value for r in cur if not r.upper_bound), reverse=True)
                    alpha = tops[keep - 1] if len(tops) >= keep else -INF
                    v, pv = self.root_value(m, me, opp, passes, depth, alpha)
                    cur.append(RootResult(m, v, alpha > -INF and v <= alpha, pv))
            except Timeout:
                timed_out = True
                if not results:                          # inget djup klart: ta det som hanns
                    results, done_depth = cur, depth
                break
            results, done_depth = cur, depth
            if progress:
                progress(depth)
            if self.horizon == h0:                       # ingen linje nådde djupgränsen
                exact = True
                break
            order = [r.move for r in sorted(results, key=lambda r: (r.upper_bound, -r.value))]
            depth += 1
        results.sort(key=lambda r: (r.upper_bound, -r.value))
        return results, done_depth, exact, timed_out


def root_moves(board: Board, rack: str, dictionary: Dictionary) -> list[tuple]:
    ms = [("play", s, pl, used_letters(pl)) for s, pl in scored_plays(board, rack, dictionary)]
    ms.sort(key=lambda m: (len(m[3]) != len(rack), -m[1]))
    return ms + [PASS]


def solve(rules: Rules, board: Board, me: str, opp: str, passes: int, dictionary: Dictionary,
          seconds: float, roots: list | None = None, keep: int = 10, width: int = 0):
    """Hela lösningen i en process (roots = None: alla rotdrag)."""
    s = Solver(rules, board, dictionary, time.time() + seconds, width)
    if roots is None:
        roots = root_moves(board, me, dictionary)
    res, depth, exact, timed_out = s.solve_root(me, opp, passes, roots, keep)
    return res, depth, exact, timed_out, s.nodes
