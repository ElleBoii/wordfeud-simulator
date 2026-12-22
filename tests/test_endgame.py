"""Slutspelslösaren mot ren minimax (utan alfa–beta och tabeller) i små slutspel."""
import random
from pathlib import Path

import pytest

from wfengine.board import Board, Placement
from wfengine.dictionary import Dictionary
from wfengine.endgame import _remove, solve, used_letters
from wfengine.fastgen import scored_plays
from wfengine.rules import load_rules, rack_value

ROOT = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.skipif(not (ROOT / "dict" / "words.txt").exists(), reason="ordlista saknas")


@pytest.fixture(scope="module")
def env():
    rules = load_rules()
    return rules, Dictionary.load(rules.alphabet, ROOT / "dict", mode="normal")


def position(rules, d, seed):
    """Spelar girigt tills påsen är tom."""
    rng = random.Random(seed)
    bag = [ch for ch, n in rules.counts.items() for _ in range(n)]
    rng.shuffle(bag)
    b, racks, p, stuck = Board(rules, rules.standard_layout), ["", ""], 0, 0
    while True:
        need = rules.rack_size - len(racks[p])
        racks[p] += "".join(bag[:need]); del bag[:need]
        if not bag:
            return b, racks
        plays = scored_plays(b, racks[p], d)
        if not plays:
            stuck += 1
            if stuck > 4:
                return None, None
            p = 1 - p
            continue
        stuck = 0
        s, pl = max(plays, key=lambda x: x[0])
        b.apply(Placement(*t) for t in pl)
        racks[p] = _remove(racks[p], used_letters(pl))
        p = 1 - p


def brute(rules, d, b, me, opp, passes):
    ov = rack_value(rules, opp)
    best = (ov - rack_value(rules, me)) if passes + 1 >= 3 else -brute(rules, d, b, opp, me, passes + 1)
    for s, pl in scored_plays(b, me, d):
        rest = _remove(me, used_letters(pl))
        if not rest:
            v = s + 2 * ov
        else:
            b.apply(Placement(*t) for t in pl)
            v = s - brute(rules, d, b, opp, rest, 0)
            b.remove(Placement(*t) for t in pl)
        best = max(best, v)
    return best


@pytest.mark.parametrize("seed", [0, 1, 5])
def test_endgame_matches_minimax(env, seed):
    rules, d = env
    b, racks = position(rules, d, seed)
    me, opp = racks[0][:2], racks[1][:2]
    res, depth, exact, timed_out, _ = solve(rules, b, me, opp, 0, d, 60)
    assert exact and not timed_out
    assert res[0].value == brute(rules, d, b, me, opp, 0)
