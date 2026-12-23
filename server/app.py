"""FastAPI-app: API för matcher, ordlista och analys + statiska webbfiler."""
from __future__ import annotations

import math
import threading
from collections import Counter
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from wfengine import Dictionary, add_word, generate_moves, load_rules, rack_after, remove_word
from wfengine.dictionary import (ADDED_FILE, ADDED_STRICT_FILE, BASE_FILES, DEFAULT_DICT_DIR,
                                 MODES, REMOVED_FILE, REMOVED_STRICT_FILE)
from wfengine.evaluation import load_sim_config
from wfengine.game import PLAYERS, Game, GameStore, interpret_word
from wfengine.board import Placement
from server.search import SearchManager
from wfengine.threats import likely_rack
from wfengine.tiles import TileCountError

from .simjobs import BudgetError, Settings, SettingsStore, SimManager

STATIC = Path(__file__).resolve().parent / "static"


class DictCache:
    """Håller ordlistorna i minnet och laddar om när källfilerna ändras."""

    def __init__(self, alphabet: str, dict_dir: Path) -> None:
        self.alphabet, self.dir = alphabet, Path(dict_dir)
        self._cache: dict[str, tuple[tuple, Dictionary]] = {}
        self._lock = threading.Lock()

    def stamp(self, mode: str) -> tuple:
        files = [BASE_FILES[mode], ADDED_FILE, REMOVED_FILE, ADDED_STRICT_FILE, REMOVED_STRICT_FILE]
        out = []
        for f in files:
            p = self.dir / f
            out.append(p.stat().st_mtime_ns if p.exists() else 0)
        return tuple(out)

    def base_exists(self, mode: str) -> bool:
        return (self.dir / BASE_FILES[mode]).exists()

    def get(self, mode: str) -> Dictionary:
        with self._lock:
            stamp = self.stamp(mode)
            hit = self._cache.get(mode)
            if hit is None or hit[0] != stamp:
                d = Dictionary.load(self.alphabet, self.dir, mode=mode)
                self._cache[mode] = (stamp, d)
                return d
            return hit[1]

    def apply_correction(self, word: str) -> None:
        """Uppdaterar inlästa ordlistor direkt efter en rättelse (utan ombyggnad)."""
        with self._lock:
            for mode, (_, d) in list(self._cache.items()):
                d.refresh_word(word)
                self._cache[mode] = (self.stamp(mode), d)

    def preload(self, mode: str = "normal") -> None:
        if self.base_exists(mode):
            threading.Thread(target=self.get, args=(mode,), daemon=True).start()


# --- förfrågningsmodeller ------------------------------------------------------

class NewGame(BaseModel):
    name: str
    opponent: str = ""
    starter: str = "me"
    layout: list[str] | None = None      # None = standardlayout
    dict_mode: str = "normal"


class WordInput(BaseModel):
    row: int
    col: int
    horizontal: bool = True
    word: str
    player: str = "me"


PlayInput = WordInput


class PlayerInput(BaseModel):
    player: str = "me"
    tiles: str = ""
    count: int | None = None


class GamePatch(BaseModel):
    name: str | None = None
    opponent: str | None = None
    rack: str | None = None
    scores: dict[str, int] | None = None
    consecutive_passes: int | None = None
    dict_mode: str | None = None
    starter: str | None = None


class AnalyzeInput(BaseModel):
    include_exchanges: bool = True
    include_pass: bool = True
    limit: int = 100


class DictWord(BaseModel):
    word: str
    mode: str = "normal"


class SimInput(BaseModel):
    settings: Settings | None = None     # None = sparade inställningar


class PlacementIn(BaseModel):
    row: int
    col: int
    letter: str
    blank: bool = False


class WinChanceInput(BaseModel):
    games: int | None = Field(None, ge=1, le=100_000)   # None = config (500)
    early_stop: bool = False                            # sluta när resultatet är stabilt
    margin: float | None = Field(None, ge=0.1, le=50)    # ± procentenheter (95 %); None = config


class ThreatInput(BaseModel):
    placements: list[PlacementIn] = []   # mitt drag; tomt = nuvarande bräde


def create_app(games_dir: str | Path | None = None, dict_dir: str | Path | None = None,
               sim_workers: int | None = None) -> FastAPI:
    """sim_workers: antal processer för simuleringen (1 = i serverprocessen,
    None = enligt inställningarna)."""
    rules = load_rules()
    store = GameStore(games_dir) if games_dir else GameStore()
    dict_dir = Path(dict_dir) if dict_dir else DEFAULT_DICT_DIR
    dicts = DictCache(rules.alphabet, dict_dir)
    dicts.preload()
    sim_cfg = load_sim_config()
    settings = SettingsStore(store.dir.parent / "settings.json", sim_cfg.get("defaults", {}))
    sims = SimManager(rules, sim_cfg, dicts, dict_dir, workers=sim_workers)
    searches = SearchManager()

    @asynccontextmanager
    async def lifespan(_app):
        yield
        sims.shutdown()

    app = FastAPI(title="Wordfeud-motor", lifespan=lifespan)
    app.state.sims = sims
    app.state.settings = settings

    # --- hjälpfunktioner -----------------------------------------------------
    def get_game(gid: str) -> Game:
        try:
            return store.load(gid)
        except (KeyError, ValueError):
            raise HTTPException(404, "Matchen finns inte")

    def normalize_rack(rack: str) -> str:
        r = "".join(ch for ch in rack.strip().upper() if not ch.isspace())
        bad = [ch for ch in r if ch != "?" and ch not in rules.alphabet]
        if bad:
            raise HTTPException(400, f"Ogiltiga tecken i handen: {''.join(bad)}")
        if len(r) > rules.rack_size:
            raise HTTPException(400, f"Handen kan ha högst {rules.rack_size} brickor")
        return r

    def game_view(g: Game) -> dict:
        d = g.to_dict()
        d["tile_status"] = g.tile_status(rules)
        d["game_over"] = g.game_over_reason(rules)
        d["dict_missing"] = not dicts.base_exists(g.dict_mode)
        d["to_move"] = g.to_move
        d["opponent_rack"] = opponent_rack_info(d["tile_status"])
        return d

    def opponent_rack_info(ts: dict) -> dict | None:
        """Motståndarens troligaste hand och chans per bokstav (ur de osedda)."""
        if ts.get("error") or not ts.get("unseen"):
            return None
        unseen = Counter(ts["unseen"])
        n = sum(unseen.values())
        k = min(rules.rack_size, n)
        rack, p = likely_rack(unseen, k)
        letters = []
        for ch, cnt in unseen.items():
            p1 = 1 - math.comb(n - cnt, k) / math.comb(n, k)
            letters.append({"letter": ch, "p_any": round(100 * p1, 1), "expected": round(k * cnt / n, 2)})
        letters.sort(key=lambda x: -x["p_any"])
        return {"rack": rack, "rack_prob": round(100 * p, 3), "size": k, "known": n <= rules.rack_size,
                "letters": letters}

    def check_word(g: Game, w: WordInput) -> dict:
        """Placeringar, poäng, ord och varningar för ett inmatat ord."""
        board = g.board(rules)
        text = w.word.strip()
        if not text:
            raise HTTPException(400, "Skriv ett ord")
        bad = [ch for ch in text if ch.upper() not in rules.alphabet]
        if bad:
            raise HTTPException(400, f"Ogiltiga tecken: {''.join(bad)}")
        text = interpret_word(board, w.row, w.col, w.horizontal, text,
                              g.rack if w.player == "me" else "")
        try:
            placements = board.placements_for_word(w.row, w.col, w.horizontal, text)
        except ValueError as e:
            raise HTTPException(400, str(e))
        if not placements:
            raise HTTPException(400, "Ordet lägger inga nya brickor")
        res = board.evaluate(placements)
        hard = [e for e in res.errors if "upptagen" in e or "utanför" in e]
        if hard:
            raise HTTPException(400, "; ".join(hard))
        d = dicts.get(g.dict_mode)
        words = [{"text": x.text, "valid": x.plain in d, "score": x.score} for x in res.words]
        warnings = list(res.errors)
        missing = [x["text"].upper() for x in words if not x["valid"]]
        if missing:
            warnings.append("Finns inte i ordlistan: " + ", ".join(missing))
        main = res.main_word
        blanks = [p.letter for p in placements if p.blank]
        if w.player == "me" and g.rack:
            try:
                rack_after(g.rack, placements)
            except ValueError:
                used = "".join("?" if p.blank else p.letter for p in placements)
                warnings.append(f"Din hand ({g.rack}) räcker inte till {used}")
        return {
            "interpreted": text, "blanks": blanks,
            "placements": [{"row": p.row, "col": p.col, "letter": p.letter, "blank": p.blank}
                           for p in placements],
            "_placements": placements,
            "score": res.score, "bingo": res.bingo, "words": words, "warnings": warnings,
            "word": main.text if main else text,
            "row": main.row if main else w.row, "col": main.col if main else w.col,
            "horizontal": main.horizontal if main else w.horizontal,
        }

    # --- regler / config -----------------------------------------------------
    @app.get("/api/config")
    def config():
        return {"alphabet": rules.alphabet, "values": rules.values, "counts": rules.counts,
                "size": rules.size, "start": rules.start, "rack_size": rules.rack_size,
                "standard_layout": rules.standard_layout, "unverified": rules.unverified,
                "bonus_counts": rules.bonus_counts,
                "endgame_seconds": float(sim_cfg.get("endgame", {}).get("max_seconds", 30)),
                "winchance_games": int(sim_cfg.get("winchance", {}).get("games", 500)),
                "winchance_margin": float(sim_cfg.get("winchance", {}).get("early_stop_margin", 3.0)),
                "winchance_min_games": int(sim_cfg.get("winchance", {}).get("early_stop_min_games", 100)),
                "dict_modes": MODES,
                "dict_available": {m: dicts.base_exists(m) for m in MODES}}

    # --- matcher ---------------------------------------------------------------
    @app.get("/api/games")
    def list_games():
        return store.list()

    @app.post("/api/games")
    def create_game(body: NewGame):
        try:
            g = Game.new(rules, body.name, body.layout, body.opponent, body.dict_mode, body.starter)
        except ValueError as e:
            raise HTTPException(400, str(e))
        store.save(g)
        return game_view(g)

    @app.get("/api/games/{gid}")
    def read_game(gid: str):
        return game_view(get_game(gid))

    @app.delete("/api/games/{gid}")
    def delete_game(gid: str):
        get_game(gid)
        store.delete(gid)
        return {"ok": True}

    @app.patch("/api/games/{gid}")
    def patch_game(gid: str, body: GamePatch):
        g = get_game(gid)
        if body.name is not None:
            g.name = body.name.strip() or g.name
        if body.opponent is not None:
            g.opponent = body.opponent.strip()
        if body.rack is not None:
            g.rack = normalize_rack(body.rack)
        if body.scores is not None:
            for k in PLAYERS:
                if k in body.scores:
                    g.scores[k] = int(body.scores[k])
        if body.consecutive_passes is not None:
            g.consecutive_passes = max(0, body.consecutive_passes)
        if body.starter is not None:
            if body.starter not in PLAYERS:
                raise HTTPException(400, "Okänd spelare")
            if g.log:
                raise HTTPException(400, "Vem som börjar kan bara ändras innan första draget")
            g.starter = body.starter
            g.turn = body.starter
        if body.dict_mode is not None:
            if body.dict_mode not in MODES:
                raise HTTPException(400, "Okänt ordlisteläge")
            g.dict_mode = body.dict_mode
        store.save(g)
        return game_view(g)

    @app.post("/api/games/{gid}/preview")
    def preview(gid: str, body: WordInput):
        info = check_word(get_game(gid), body)
        info.pop("_placements")
        return info

    @app.post("/api/games/{gid}/play")
    def play(gid: str, body: PlayInput):
        if body.player not in PLAYERS:
            raise HTTPException(400, "Okänd spelare")
        g = get_game(gid)
        try:
            g.check_turn(body.player)
        except ValueError as e:
            raise HTTPException(400, str(e))
        info = check_word(g, body)
        try:
            warnings = info["warnings"] + g.play(rules, body.player, info["_placements"], info["score"],
                                                 info["word"], info["row"], info["col"], info["horizontal"])
        except ValueError as e:
            raise HTTPException(400, str(e))
        store.save(g)
        return {"game": game_view(g), "score": info["score"], "warnings": warnings}

    @app.post("/api/games/{gid}/pass")
    def pass_turn(gid: str, body: PlayerInput):
        if body.player not in PLAYERS:
            raise HTTPException(400, "Okänd spelare")
        g = get_game(gid)
        try:
            g.pass_turn(rules, body.player)
        except ValueError as e:
            raise HTTPException(400, str(e))
        store.save(g)
        return game_view(g)

    @app.post("/api/games/{gid}/exchange")
    def exchange(gid: str, body: PlayerInput):
        if body.player not in PLAYERS:
            raise HTTPException(400, "Okänd spelare")
        g = get_game(gid)
        try:
            g.check_turn(body.player)
        except ValueError as e:
            raise HTTPException(400, str(e))
        bag = g.tile_status(rules)["bag"]
        if bag is not None and bag < rules.exchange_min_bag:
            raise HTTPException(400, f"Byte är inte tillåtet: påsen har bara {bag} brickor "
                                     f"(minst {rules.exchange_min_bag} krävs)")
        try:
            g.exchange(rules, body.player, body.tiles, body.count)
        except ValueError as e:
            raise HTTPException(400, str(e))
        store.save(g)
        return game_view(g)

    @app.post("/api/games/{gid}/undo")
    def undo(gid: str):
        g = get_game(gid)
        if g.undo() is None:
            raise HTTPException(400, "Inget att ångra")
        store.save(g)
        return game_view(g)

    @app.post("/api/games/{gid}/analyze")
    def analyze(gid: str, body: AnalyzeInput):
        g = get_game(gid)
        if not g.rack:
            raise HTTPException(400, "Fyll i din hand först")
        status = g.tile_status(rules)
        d = dicts.get(g.dict_mode)
        board = g.board(rules)
        moves = generate_moves(board, g.rack, d, bag_count=status["bag"],
                               include_exchanges=body.include_exchanges,
                               include_pass=body.include_pass)
        plays = sorted((m for m in moves if m.kind == "play"),
                       key=lambda m: (-m.score, m.word))
        others = [m for m in moves if m.kind != "play"]
        out = []
        for m in plays[:max(1, body.limit)] + others:
            out.append({
                "kind": m.kind, "word": m.word, "row": m.row, "col": m.col,
                "horizontal": m.horizontal, "score": m.score, "leave": m.leave,
                "exchanged": m.exchanged, "label": m.describe(),
                "placements": [{"row": p.row, "col": p.col, "letter": p.letter, "blank": p.blank}
                               for p in m.placements],
            })
        notes = []
        if status["error"]:
            notes.append(status["error"])
        if body.include_exchanges and status["bag"] is not None and status["bag"] < rules.exchange_min_bag:
            notes.append(f"Byte inte tillåtet: bara {status['bag']} brickor i påsen")
        if not dicts.base_exists(g.dict_mode):
            notes.append("Ordlistan saknas – kör python scripts/fetch_saldo.py")
        return {"moves": out, "total_plays": len(plays), "notes": notes}

    @app.post("/api/games/{gid}/search")
    def search(gid: str):
        """Startar sökning efter mina bästa ord; läget hämtas med GET /api/search/{job}."""
        g = get_game(gid)
        if not g.rack:
            raise HTTPException(400, "Fyll i din hand först")
        if not dicts.base_exists(g.dict_mode):
            raise HTTPException(400, "Ordlistan saknas – kör python scripts/fetch_saldo.py")
        status = g.tile_status(rules)
        notes = [status["error"]] if status["error"] else []
        board = g.board(rules)
        tiles = tuple(sorted((r, c, t.letter, t.blank) for r, c, t in board.tiles()))
        key = (gid, g.rack, tiles, g.dict_mode, dicts.stamp(g.dict_mode))
        return searches.start(key, board, g.rack, lambda: dicts.get(g.dict_mode), notes)

    @app.get("/api/search/{job}")
    def search_status(job: str):
        st = searches.get(job)
        if st is None:
            raise HTTPException(404, "Sökningen finns inte")
        return st

    # --- inställningar och simulering ---------------------------------------------
    @app.get("/api/settings")
    def get_settings():
        return settings.load().model_dump()

    @app.put("/api/settings")
    def put_settings(body: Settings):
        return settings.save(body).model_dump()

    @app.post("/api/games/{gid}/simulate")
    def simulate(gid: str, body: SimInput):
        g = get_game(gid)
        if not g.rack:
            raise HTTPException(400, "Fyll i din hand först")
        if g.to_move != "me":
            raise HTTPException(400, "Simuleringen kräver att det är din tur")
        if g.game_over_reason(rules):
            raise HTTPException(400, "Matchen är slut")
        if not dicts.base_exists(g.dict_mode):
            raise HTTPException(400, "Ordlistan saknas – kör python scripts/fetch_saldo.py")
        s = body.settings or settings.load()
        try:
            job_id, sim, notes, est = sims.start(g, s)
        except TileCountError as e:
            raise HTTPException(400, f"Felinmatat: {e}")
        except BudgetError as e:
            raise HTTPException(400, str(e))
        return {"job": job_id, "notes": notes, "estimate": est, **sim.snapshot()}

    @app.post("/api/games/{gid}/winchance")
    def winchance(gid: str, body: WinChanceInput | None = None):
        """Startar fliken Vinstchans: N hela partier med perfekt spel från ställningen nu."""
        g = get_game(gid)
        if not dicts.base_exists(g.dict_mode):
            raise HTTPException(400, "Ordlistan saknas – kör python scripts/fetch_saldo.py")
        try:
            return sims.winchance(g, settings.load(), body.games if body else None,
                                  bool(body and body.early_stop), body.margin if body else None).snapshot()
        except TileCountError as e:
            raise HTTPException(400, f"Felinmatat: {e}")
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.get("/api/winchance/{job}")
    def winchance_status(job: str):
        j = sims.wc_jobs.get(job)
        if j is None:
            raise HTTPException(404, "Beräkningen finns inte")
        return j.snapshot()

    @app.post("/api/winchance/{job}/stop")
    def winchance_stop(job: str):
        j = sims.wc_jobs.get(job)
        if j is None:
            raise HTTPException(404, "Beräkningen finns inte")
        j.stop()
        return j.snapshot()

    @app.post("/api/games/{gid}/endgame")
    def endgame(gid: str):
        """Exakt slutspel när påsen är tom (tar högst endgame.max_seconds)."""
        g = get_game(gid)
        if not dicts.base_exists(g.dict_mode):
            raise HTTPException(400, "Ordlistan saknas – kör python scripts/fetch_saldo.py")
        try:
            return sims.endgame(g, settings.load())
        except TileCountError as e:
            raise HTTPException(400, f"Felinmatat: {e}")
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/games/{gid}/threats")
    def threats(gid: str, body: ThreatInput):
        """Motståndarens 5 bästa svar (poäng) med chans i procent."""
        g = get_game(gid)
        if not dicts.base_exists(g.dict_mode):
            raise HTTPException(400, "Ordlistan saknas – kör python scripts/fetch_saldo.py")
        pl = [Placement(p.row, p.col, p.letter.upper(), p.blank) for p in body.placements]
        try:
            return sims.threats(g, pl, settings.load())
        except TileCountError as e:
            raise HTTPException(400, f"Felinmatat: {e}")
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.get("/api/games/{gid}/estimate")
    def estimate(gid: str):
        """Max antal iterationer inom tidsbudgeten för varje val av drag framåt."""
        g = get_game(gid)
        if not g.rack:
            raise HTTPException(400, "Fyll i din hand först")
        if not dicts.base_exists(g.dict_mode):
            raise HTTPException(400, "Ordlistan saknas – kör python scripts/fetch_saldo.py")
        try:
            return sims.estimate(g, settings.load())
        except TileCountError as e:
            raise HTTPException(400, f"Felinmatat: {e}")

    @app.get("/api/sim/{job_id}")
    def sim_status(job_id: str):
        sim = sims.get(job_id)
        if sim is None:
            raise HTTPException(404, "Simuleringen finns inte")
        return {"job": job_id, **sim.snapshot()}

    @app.post("/api/sim/{job_id}/stop")
    def sim_stop(job_id: str):
        sim = sims.get(job_id)
        if sim is None:
            raise HTTPException(404, "Simuleringen finns inte")
        sim.stop()
        return {"job": job_id, **sim.snapshot()}

    # --- ordlista ---------------------------------------------------------------
    @app.get("/api/dict/check")
    def dict_check(word: str, mode: str = "normal"):
        if mode not in MODES:
            raise HTTPException(400, "Okänt ordlisteläge")
        return {"word": word.upper(), "valid": word.strip().upper() in dicts.get(mode)}

    @app.post("/api/dict/add")
    def dict_add(body: DictWord):
        try:
            w = add_word(body.word, rules.alphabet, dict_dir, mode=body.mode)
        except ValueError as e:
            raise HTTPException(400, str(e))
        dicts.apply_correction(w)
        return {"word": w, "ok": True}

    @app.post("/api/dict/remove")
    def dict_remove(body: DictWord):
        try:
            w = remove_word(body.word, rules.alphabet, dict_dir, mode=body.mode)
        except ValueError as e:
            raise HTTPException(400, str(e))
        dicts.apply_correction(w)
        return {"word": w, "ok": True}

    # --- webbfiler --------------------------------------------------------------
    @app.get("/")
    def index():
        """index.html med versionsnummer på app.js/style.css (filernas ändringstid),
        så att webbläsaren alltid hämtar nya filer efter en uppdatering."""
        html = (STATIC / "index.html").read_text(encoding="utf-8")
        for name in ("app.js", "style.css"):
            v = int((STATIC / name).stat().st_mtime)
            html = html.replace(f"/static/{name}\"", f"/static/{name}?v={v}\"")
        return HTMLResponse(html, headers={"Cache-Control": "no-cache"})

    @app.middleware("http")
    async def no_stale_static(request, call_next):
        """Webbläsaren ska alltid fråga efter nya versioner av sidans filer
        (annars kan en gammal app.js ligga kvar efter en uppdatering)."""
        response = await call_next(request)
        if request.url.path.startswith("/static/"):
            response.headers["Cache-Control"] = "no-cache"
        return response

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app
