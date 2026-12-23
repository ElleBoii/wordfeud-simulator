"""Simuleringsjobb för servern: ett jobb åt gången, körs i en bakgrundstråd.

Innan ett jobb startas kalibreras tidsåtgången i den aktuella ställningen
(wfengine/budget.py) och antalet iterationer begränsas så att simuleringen
ryms inom budgetens maxtid. Ryms inte ens en iteration startas inget jobb.

Inställningarna sparas i settings.json (bredvid games/) så att de är desamma
på datorn och mobilen.
"""
from __future__ import annotations

import json
import threading
import time
import uuid
import zlib
from concurrent.futures.process import BrokenProcessPool
from collections import OrderedDict
from pathlib import Path

from pydantic import BaseModel, Field, field_validator

from wfengine.budget import PLIES_OPTIONS, Calibration, calibrate, moves_left, plan, plan_all
from wfengine.board import Board, Placement
from wfengine.evaluation import LeaveModel
from wfengine.game import Game
from wfengine.rules import Rules
from wfengine.sim import HUMAN, PERFECT, SimContext, select_candidates
from wfengine.simrunner import Simulation, SimSettings, WinChance, WorkerPool, _worker_endgame, _worker_threats, auto_workers
from wfengine.endgame import Solver, root_moves, _remove as _rest
from wfengine.threats import describe_move, find_moves, sample_racks, summarize
from wfengine.tiles import unseen_tiles


def plies_label(p: int) -> str:
    return "till slutet" if p == 0 else f"{p} drag framåt"


class Settings(BaseModel):
    opponent_model: str = Field(PERFECT, pattern=f"^({PERFECT}|{HUMAN})$")
    plies: int = 2                                # 1–5, 10 eller 0 = till slutet
    candidates: int = Field(15, ge=1, le=60)
    iterations: int = Field(0, ge=0, le=100000)   # 0 = max inom tidsbudgeten
    sort: str = Field("win", pattern="^(win|margin)$")
    include_exchanges: bool = True
    seed: int = 1
    prune: bool = True
    workers: int = Field(0, ge=0, le=61)          # 0 = automatiskt (kärnor − 1)

    @field_validator("plies")
    @classmethod
    def _plies(cls, v: int) -> int:
        if v not in PLIES_OPTIONS:
            raise ValueError(f"plies måste vara något av {PLIES_OPTIONS} (0 = till slutet)")
        return v


class SettingsStore:
    def __init__(self, path: Path, defaults: dict) -> None:
        self.path = Path(path)
        self.defaults = Settings(**{k: v for k, v in defaults.items() if k in Settings.model_fields})

    def load(self) -> Settings:
        data = self.defaults.model_dump()
        if self.path.exists():
            try:
                saved = json.loads(self.path.read_text(encoding="utf-8"))
                for k, v in saved.items():
                    if k in Settings.model_fields:
                        merged = dict(data, **{k: v})
                        try:
                            Settings(**merged)          # hoppa över enstaka ogiltiga/gamla värden
                            data = merged
                        except ValueError:
                            pass
            except (OSError, ValueError):
                pass
        return Settings(**data)

    def save(self, s: Settings) -> Settings:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(s.model_dump(), ensure_ascii=False, indent=1), encoding="utf-8")
        return s


class BudgetError(ValueError):
    """Inte ens en iteration ryms inom tidsbudgeten."""

    def __init__(self, message: str, estimate: dict):
        super().__init__(message)
        self.estimate = estimate


class SimManager:
    def __init__(self, rules: Rules, sim_cfg: dict, dicts, dict_dir: Path,
                 workers: int | None = None) -> None:
        self.rules, self.cfg, self.dicts, self.dict_dir = rules, sim_cfg, dicts, dict_dir
        self.budget = dict(sim_cfg.get("budget", {}))
        self.fixed_workers = workers           # None = från inställningarna
        self.jobs: dict[str, tuple[str, Simulation]] = {}   # id -> (match-id, sim)
        self.current: str | None = None
        self.wc_jobs: dict[str, WinChance] = {}               # fliken Vinstchans
        self._pool: WorkerPool | None = None
        self._lock = threading.Lock()
        self._cal_cache: OrderedDict[tuple, Calibration] = OrderedDict()
        self._threat_cache: OrderedDict[tuple, tuple] = OrderedDict()
        self.leave = LeaveModel.from_config(sim_cfg["leave"], rules)

    # --- processpool ---
    def n_workers(self, s: Settings) -> int:
        if self.fixed_workers is not None:
            return self.fixed_workers
        return s.workers or auto_workers()

    def pool(self, n: int) -> WorkerPool:
        if self._pool is None or self._pool.workers != n:
            if self._pool is not None:
                self._pool.shutdown()
            self._pool = WorkerPool(self.rules.alphabet, self.dict_dir, n)
        return self._pool

    def warm(self, s: Settings, mode: str = "normal") -> None:
        n = self.n_workers(s)
        if n > 1 and self.dicts.base_exists(mode):
            self.pool(n).warm((mode, self.dicts.stamp(mode)))

    def shutdown(self) -> None:
        self.stop_all()
        self.stop_winchance()
        if self._pool is not None:
            self._pool.shutdown()

    # --- förberedelse och budget ---
    def _prepare(self, g: Game, s: Settings):
        rules = self.rules
        board = g.board(rules)
        unseen = unseen_tiles(rules, board, g.rack)          # kastar vid felinmatning
        n_unseen = sum(unseen.values())
        bag = max(0, n_unseen - rules.rack_size)
        d = self.dicts.get(g.dict_mode)
        cands = select_candidates(board, g.rack, bag, d, self.leave, s.candidates,
                                  include_exchanges=s.include_exchanges,
                                  include_pass=s.include_exchanges)
        opp_cfg = self.cfg.get("opponent", {})
        ctx = SimContext(
            rules=rules, layout=tuple(g.layout),
            tiles=tuple((t["row"], t["col"], t["letter"], t["blank"]) for t in g.tiles),
            rack=g.rack, unseen=tuple(sorted(unseen.elements())),
            scores=(g.scores["me"], g.scores["opp"]), passes=g.consecutive_passes,
            leave_cfg=self.cfg["leave"], win_cfg=self.cfg["winmodel"],
            opponent_model=s.opponent_model,
            human_top_n=int(opp_cfg.get("human_top_n", 10)),
            human_temperature=float(opp_cfg.get("human_temperature", 8.0)),
            plies=s.plies, seed=s.seed)
        leaves = tuple(sorted({m.leave for m, _ in cands if "?" in m.leave}))
        key = (g.id, g.rack, g.dict_mode, self.dicts.stamp(g.dict_mode), leaves,
               tuple(sorted((t["row"], t["col"], t["letter"], t["blank"]) for t in g.tiles)))
        cal = self._cal_cache.get(key)
        if cal is None:
            cal = calibrate(ctx, d, self.leave,
                            int(self.budget.get("calibration_plain_samples", 4)),
                            int(self.budget.get("calibration_blank_samples", 2)), leaves,
                            int(self.budget.get("calibration_max_leaves", 6)))
            self._cal_cache[key] = cal
            while len(self._cal_cache) > 16:
                self._cal_cache.popitem(last=False)
        return ctx, cands, cal, bag, d

    def _estimate_dict(self, cal: Calibration, leaves: list[str], workers: int, s: Settings) -> dict:
        n_cands = len(leaves)
        plans = plan_all(cal, leaves, workers, self.budget)
        return {
            "max_seconds": float(self.budget.get("max_seconds", 60)),
            "candidates": n_cands, "workers": workers,
            "moves_left": moves_left(cal), "tiles_left": cal.tiles_left,
            "tiles_per_move": round(cal.tiles_per_move, 2),
            "ply_ms": round(1000 * cal.opp_seconds, 1),
            "kept_blanks": sum(1 for lv in leaves if "?" in lv),
            "kept_blank_ply_ms": round(1000 * max(cal.leave_seconds.values(), default=0), 1),
            "blank_share": round(cal.p_blank, 2),
            "calibration_ms": round(1000 * cal.seconds),
            "options": [p.as_dict() for p in plans],
            "selected": plan(cal, s.plies, leaves, workers, self.budget).as_dict(),
        }

    def estimate(self, g: Game, s: Settings) -> dict:
        _, cands, cal, _, _ = self._prepare(g, s)
        return self._estimate_dict(cal, [m.leave for m, _ in cands], self.n_workers(s), s)

    # --- jobb ---
    def stop_all(self) -> None:
        for _, sim in self.jobs.values():
            sim.stop()

    def stop_winchance(self) -> None:
        for job in self.wc_jobs.values():
            job.stop()

    def start(self, g: Game, s: Settings) -> tuple[str, Simulation, list[str], dict]:
        rules = self.rules
        ctx, cands, cal, bag, d = self._prepare(g, s)
        n = self.n_workers(s)
        est = self._estimate_dict(cal, [m.leave for m, _ in cands], n, s)
        sel = est["selected"]
        max_it = sel["max_iterations"]
        if max_it < 1:
            options = [p for p in est["options"] if p["feasible"]]
            hint = (f" Längst möjliga just nu: {plies_label(max(options, key=lambda p: (p['plies'] == 0, p['plies']))['plies'])}."
                    if options else "")
            raise BudgetError(
                f"Simuleringen ryms inte inom {est['max_seconds']:.0f} s: en iteration med "
                f"{plies_label(s.plies)} och {len(cands)} kandidater beräknas ta "
                f"{sel['iteration_seconds']:.0f} s. Välj färre drag framåt eller färre kandidater.{hint}", est)
        iterations = max_it if s.iterations == 0 else min(s.iterations, max_it)
        notes = []
        if s.iterations > max_it:
            notes.append(f"Kör {max_it} iterationer ({s.iterations} ryms inte inom {est['max_seconds']:.0f} s).")
        if s.include_exchanges and bag < rules.exchange_min_bag:
            notes.append(f"Byte inte tillåtet ({bag} i påsen).")
        if bag == 0:
            notes.append("Påsen är tom – resultatet är en uppskattning.")
        job_id = uuid.uuid4().hex[:12]
        sim = Simulation(ctx, cands, SimSettings(iterations=iterations,
                                                 max_seconds=est["max_seconds"],
                                                 sort=s.sort, prune=s.prune), job_key=job_id)
        with self._lock:
            self.stop_all()
            self.jobs = {k: v for k, v in self.jobs.items() if v[1].status == "running"}
            self.jobs[job_id] = (g.id, sim)
            self.current = job_id
        if n > 1:
            pool = self.pool(n)
            stamp = self.dicts.stamp(g.dict_mode)
            target, args = sim.run_pool, (pool, g.dict_mode, stamp)
        else:
            target, args = sim.run_inline, (d,)
        threading.Thread(target=target, args=args, daemon=True).start()
        return job_id, sim, notes, est

    def get(self, job_id: str) -> Simulation | None:
        hit = self.jobs.get(job_id)
        return hit[1] if hit else None

    # --- vinstchans: hela partier från ställningen just nu ---
    def winchance(self, g: Game, s: Settings, games: int | None = None, early_stop: bool = False,
                  margin: float | None = None) -> WinChance:
        rules = self.rules
        if g.game_over_reason(rules):
            raise ValueError("Matchen är slut")
        if not g.rack:
            raise ValueError("Fyll i din hand först")
        board = g.board(rules)
        unseen = unseen_tiles(rules, board, g.rack)           # kastar vid felinmatning
        opp_cfg = self.cfg.get("opponent", {})
        ctx = SimContext(
            rules=rules, layout=tuple(g.layout),
            tiles=tuple((t["row"], t["col"], t["letter"], t["blank"]) for t in g.tiles),
            rack=g.rack, unseen=tuple(sorted(unseen.elements())),
            scores=(g.scores["me"], g.scores["opp"]), passes=g.consecutive_passes,
            leave_cfg=self.cfg["leave"], win_cfg=self.cfg["winmodel"], opponent_model=PERFECT,
            human_top_n=int(opp_cfg.get("human_top_n", 10)),
            human_temperature=float(opp_cfg.get("human_temperature", 8.0)), plies=0, seed=s.seed)
        target = games or int(self.cfg.get("winchance", {}).get("games", 500))
        wc = self.cfg.get("winchance", {})
        job = WinChance(ctx, 0 if g.to_move == "me" else 1, target, "wc-" + uuid.uuid4().hex[:10],
                        early_stop=early_stop, margin=float(margin or wc.get("early_stop_margin", 3.0)),
                        min_games=int(wc.get("early_stop_min_games", 100)),
                        check_every=int(wc.get("early_stop_check_every", 25)))
        with self._lock:
            self.stop_winchance()
            self.wc_jobs = {k: v for k, v in self.wc_jobs.items() if v.status == "running"}
            self.wc_jobs[job.job_key] = job
        n = self.n_workers(s)
        if n > 1:
            target_fn, args = job.run_pool, (self.pool(n), g.dict_mode, self.dicts.stamp(g.dict_mode))
        else:
            target_fn, args = job.run_inline, (self.dicts.get(g.dict_mode),)
        threading.Thread(target=target_fn, args=args, daemon=True).start()
        return job

    # --- exakt slutspel ---
    def endgame(self, g: Game, s: Settings) -> dict:
        """Exakt slutspel (påsen tom). Rotdragen delas mellan processerna."""
        rules = self.rules
        if g.game_over_reason(rules):
            raise ValueError("Matchen är slut")
        if g.to_move != "me":
            raise ValueError("Slutspelet räknas ut när det är din tur")
        if not g.rack:
            raise ValueError("Fyll i din hand först")
        board = g.board(rules)
        unseen = unseen_tiles(rules, board, g.rack)           # kastar vid felinmatning
        if sum(unseen.values()) > rules.rack_size:
            raise ValueError("Påsen är inte tom än – använd simuleringen")
        if sum(unseen.values()) == 0:
            raise ValueError("Motståndaren har inga brickor kvar")
        me = "".join(sorted(g.rack))
        opp = "".join(sorted(unseen.elements()))
        cfg = self.cfg.get("endgame", {})
        seconds = float(cfg.get("max_seconds", 30))
        keep = int(cfg.get("keep", 10))
        tiles = tuple(sorted((r, c, t.letter, t.blank) for r, c, t in board.tiles()))
        stamp = self.dicts.stamp(g.dict_mode)
        key = ("endgame", tuple(g.layout), tiles, me, opp, g.consecutive_passes, g.dict_mode, stamp)
        hit = self._threat_cache.get(key)
        if hit is not None:
            return hit
        d = self.dicts.get(g.dict_mode)
        roots = root_moves(board, me, d)
        t0 = time.time()
        deadline = t0 + seconds
        n = min(self.n_workers(s), len(roots))
        parts = None
        if n > 1:
            try:
                ex = self.pool(n).executor((g.dict_mode, stamp))
                futs = [ex.submit(_worker_endgame, tuple(g.layout), tiles, me, opp, g.consecutive_passes,
                                  roots[i::n], deadline, g.dict_mode, stamp, rules, keep) for i in range(n)]
                parts = [f.result() for f in futs]
            except BrokenProcessPool:                    # en process dog: starta om poolen, kör här
                self._pool.shutdown()
                self._pool = None
                deadline = max(deadline, time.time() + 5)
        if parts is None:
            sv = Solver(rules, board, d, deadline)
            parts = [(*sv.solve_root(me, opp, g.consecutive_passes, roots, keep), sv.nodes)]
        results = sorted((r for p in parts for r in p[0]), key=lambda r: (r.upper_bound, -r.value))
        depth = min(p[1] for p in parts)
        exact = all(p[2] for p in parts)
        margin = g.scores["me"] - g.scores["opp"]

        def describe(b: Board, m: tuple, who: str) -> dict:
            if m[0] == "pass":
                return {"player": who, "kind": "pass", "word": "", "score": 0}
            dd = describe_move(b, m[2])
            dd.update(player=who, kind="play", score=m[1])
            return dd

        rows = []
        for r in results[:max(keep, 1)]:
            row = describe(board, r.move, "me")
            row.update(exchanged="", leave=_rest(me, r.move[3]), value=r.value, final_margin=margin + r.value,
                       upper_bound=r.upper_bound)
            line, b = [], board.copy()
            who = "me"
            for m in (r.move,) + tuple(r.pv):
                line.append(describe(b, m, who))
                if m[0] == "play":
                    b.apply(Placement(*t) for t in m[2])
                who = "opp" if who == "me" else "me"
            row["line"] = line[1:]                        # efter mitt drag
            rows.append(row)
        out = {"moves": rows, "exact": exact, "depth": depth, "seconds": round(time.time() - t0, 1),
               "total_moves": len(roots), "opp_rack": opp, "max_seconds": seconds,
               "nodes": sum(p[4] for p in parts)}
        self._threat_cache[key] = out
        while len(self._threat_cache) > 32:
            self._threat_cache.popitem(last=False)
        return out

    # --- motståndarens bästa svar ---
    def threats(self, g: Game, placements, s: Settings, samples: int = 140) -> dict:
        """Motståndarens bästa svar efter 'placements' (mitt drag; tomt = nuvarande
        bräde), med exakt chans att motståndarens hand räcker till varje drag."""
        rules = self.rules
        board = g.board(rules)
        unseen = unseen_tiles(rules, board, g.rack)           # kastar vid felinmatning
        my_score = None
        if placements:
            res = board.evaluate(placements)
            hard = [e for e in res.errors if "upptagen" in e or "utanför" in e]
            if hard:
                raise ValueError("; ".join(hard))
            my_score = res.score
            board.apply(placements)
        k = min(rules.rack_size, sum(unseen.values()))
        tiles = tuple(sorted((r, c, t.letter, t.blank) for r, c, t in board.tiles()))
        stamp = self.dicts.stamp(g.dict_mode)
        key = (tuple(g.layout), tiles, tuple(sorted(unseen.items())), g.dict_mode, stamp, samples)
        hit = self._threat_cache.get(key)
        if hit is None:
            seed = zlib.crc32(repr(key[1:3]).encode())
            racks = sample_racks(sorted(unseen.elements()), k, samples, seed)
            n = self.n_workers(s)
            if n > 1 and len(racks) > 1:
                ex = self.pool(n).executor((g.dict_mode, stamp))
                futs = [ex.submit(_worker_threats, tuple(g.layout), tiles, racks[i::n], g.dict_mode, stamp, rules)
                        for i in range(n) if racks[i::n]]
                best, per_rack = {}, []
                for f in futs:
                    b, pr = f.result()
                    per_rack += pr
                    for kk, v in b.items():
                        if kk not in best or v[0] > best[kk][0]:
                            best[kk] = v
            else:
                best, per_rack = find_moves(board, racks, self.dicts.get(g.dict_mode))
            hit = (best, per_rack)
            self._threat_cache[key] = hit
            while len(self._threat_cache) > 32:
                self._threat_cache.popitem(last=False)
        best, per_rack = hit
        out = summarize(board, unseen, k, best, per_rack, my_score)
        out["bag_empty"] = sum(unseen.values()) <= rules.rack_size
        return out
