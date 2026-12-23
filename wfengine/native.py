"""C++-motorn (wfengine/_wfcore*.pyd, källkod i wfcore/), med Python som reserv.

* Bygg modulen:  python scripts/build_core.py
* Stäng av den:  miljövariabeln WF_NATIVE=0 (då används fastgen i ren Python).

Ordgrafen (GADDAG) byggs av ordlistans faktiska ordmängd och sparas i
dict/cache/ med en kontrollsumma av orden i filnamnet, så nästa start bara
läser filen (~0,5 s). Ändras ordlistan (Lägg till/Ta bort ord) byggs en ny
graf (~6 s) nästa gång drag genereras.

C++ och Python ger samma drag men i olika ordning. Därför väntar vi in grafen
i stället för att tillfälligt använda Python: annars kunde en simulering få
olika resultat beroende på vilken motor en process råkade använda.
"""
from __future__ import annotations

import hashlib
import os
import threading
from pathlib import Path

from .rules import BLANK, LETTER_MULT, WORD_MULT

try:
    from . import _wfcore
except ImportError:                      # inte byggd
    _wfcore = None

CACHE_DIR = Path(__file__).resolve().parent.parent / "dict" / "cache"
KEEP_CACHE_FILES = 6


def enabled() -> bool:
    return _wfcore is not None and os.environ.get("WF_NATIVE", "1") != "0"


# --- ordgraf ---------------------------------------------------------------------

_lock = threading.Lock()


def _encode(words, alphabet: str) -> bytes:
    table = {ord(ch): i for i, ch in enumerate(alphabet)}
    text = "\xff".join(sorted(words)).translate(table)
    return text.encode("latin-1") + b"\xff"


def _cache_path(data: bytes, alphabet: str) -> Path:
    h = hashlib.sha1(alphabet.encode("utf-8") + b"\0" + data).hexdigest()[:20]
    return CACHE_DIR / f"gaddag-{h}.bin"


def _prune_cache() -> None:
    files = sorted(CACHE_DIR.glob("gaddag-*.bin"), key=lambda p: p.stat().st_mtime, reverse=True)
    for p in files[KEEP_CACHE_FILES:]:
        try:
            p.unlink()
        except OSError:
            pass


def build_graph(words, alphabet: str):
    """Läser grafen från cachen eller bygger och sparar den."""
    data = _encode(words, alphabet)
    path = _cache_path(data, alphabet)
    if path.exists():
        try:
            os.utime(path)
            return _wfcore.Graph.load(str(path))
        except (RuntimeError, OSError):
            pass                         # trasig fil: bygg om
    g = _wfcore.Graph.build(data, len(alphabet))
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".{os.getpid()}.tmp")
        g.save(str(tmp))
        os.replace(tmp, path)
        _prune_cache()
    except (RuntimeError, OSError):
        pass                             # går ändå att använda utan cache
    return g


def _cached(dictionary, alphabet: str):
    hit = getattr(dictionary, "_native", None)
    if hit is not None and hit[0] == getattr(dictionary, "version", 0) and hit[1] == alphabet:
        return hit[2]
    return None


def graph(dictionary, alphabet: str):
    """GADDAG för ordlistans nuvarande ord (läses från cachen eller byggs).
    Bara en tråd bygger åt gången; övriga väntar och får samma graf."""
    if not enabled():
        return None
    g = _cached(dictionary, alphabet)
    if g is not None:
        return g
    with _lock:
        g = _cached(dictionary, alphabet)
        if g is not None:
            return g
        ver = getattr(dictionary, "version", 0)
        g = build_graph(frozenset(dictionary.words), alphabet)
        if getattr(dictionary, "version", 0) == ver:
            dictionary._native = (ver, alphabet, g)
        return g


# --- draggenerering --------------------------------------------------------------

_engines: dict[tuple, object] = {}
_layouts: dict[tuple, tuple[bytes, bytes]] = {}


def _engine(rules):
    key = (rules.alphabet, tuple(rules.values[ch] for ch in rules.alphabet), rules.size,
           tuple(rules.start), rules.bingo_tiles, rules.bingo_bonus)
    e = _engines.get(key)
    if e is None:
        e = _wfcore.Engine(list(rules.alphabet), list(key[1]), rules.size, rules.start[0],
                           rules.start[1], rules.bingo_tiles, rules.bingo_bonus)
        _engines[key] = e
    return e


def _layout(layout) -> tuple[bytes, bytes]:
    key = tuple(layout)
    hit = _layouts.get(key)
    if hit is None:
        lm = bytes(LETTER_MULT[ch] for row in layout for ch in row)
        wm = bytes(WORD_MULT[ch] for row in layout for ch in row)
        hit = _layouts[key] = (lm, wm)
    return hit


def scored_plays(board, rack: str, dictionary):
    """Som fastgen.scored_plays, eller None om C++-motorn inte kan användas."""
    rules = board.rules
    g = graph(dictionary, rules.alphabet)
    if g is None:
        return None
    index = {ch: i for i, ch in enumerate(rules.alphabet)}
    counts = [0] * (len(rules.alphabet) + 1)
    for ch in rack:
        if ch == BLANK:
            counts[-1] += 1
        elif ch in index:
            counts[index[ch]] += 1
        else:
            return None                  # okänt tecken: låt Python-motorn avgöra
    n = rules.size
    cells = bytearray(n * n)
    blanks = bytearray(n * n)
    for r, c, t in board.tiles():
        cells[r * n + c] = index[t.letter] + 1
        blanks[r * n + c] = 1 if t.blank else 0
    lm, wm = _layout(board.layout)
    return _engine(rules).scored_plays(g, bytes(cells), bytes(blanks), lm, wm, bytes(counts))
