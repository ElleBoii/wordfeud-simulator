"""C++-motorn (wfengine/_wfcore) mot Python-referensen: samma drag och poäng."""
import random
from pathlib import Path

import pytest

from wfengine import native
from wfengine.board import Board, Placement
from wfengine.dictionary import Dictionary
from wfengine.fastgen import python_scored_plays
from wfengine.rules import load_rules

ROOT = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.skipif(not native.enabled(), reason="C++-motorn är inte byggd (python scripts/build_core.py)")


def norm(moves):
    return sorted((s, tuple(sorted(pl))) for s, pl in moves)


@pytest.fixture(scope="module")
def rules():
    return load_rules()


def test_small_dictionary_and_edits(rules):
    d = Dictionary.from_words(["HUS", "HUSET", "SET", "ET", "TE", "HE", "US"], rules.alphabet)
    b = Board(rules, rules.standard_layout)
    assert norm(native.scored_plays(b, "HUSETAB", d)) == norm(python_scored_plays(b, "HUSETAB", d))
    before = len(native.scored_plays(b, "TAKE", d))
    d.add("TAK")                                     # ny version -> grafen byggs om
    after = native.scored_plays(b, "TAKE", d)
    assert len(after) > before
    assert norm(after) == norm(python_scored_plays(b, "TAKE", d))


@pytest.mark.skipif(not (ROOT / "dict" / "words.txt").exists(), reason="ordlista saknas")
def test_matches_python_on_random_positions(rules):
    d = Dictionary.load(rules.alphabet, ROOT / "dict", mode="normal")
    rng = random.Random(11)
    bag0 = [ch for ch, n in rules.counts.items() for _ in range(n)]
    checked = 0
    for _ in range(3):
        bag = bag0[:]
        rng.shuffle(bag)
        b = Board(rules, rules.standard_layout)
        for _ in range(12):
            rack = "".join(rng.sample(bag0, 7))
            if rng.random() < 0.3:
                rack = rack[:6] + "?"                # minst en blank ibland
            py = python_scored_plays(b, rack, d)
            assert norm(native.scored_plays(b, rack, d)) == norm(py), rack
            checked += 1
            plays = python_scored_plays(b, "".join(bag[:7]), d)
            del bag[:7]
            if plays:
                b.apply(Placement(*t) for t in max(plays)[1])
    assert checked == 36
