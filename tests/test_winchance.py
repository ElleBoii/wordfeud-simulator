"""Fliken Vinstchans: hela partier från ställningen nu, kan avbrytas."""
import random
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from server.app import create_app
from wfengine.dictionary import Dictionary
from wfengine.rules import load_rules
from wfengine.sim import SimContext, playout
from wfengine.evaluation import LeaveModel, WinModel, load_sim_config

ROOT = Path(__file__).resolve().parent.parent
pytestmark = pytest.mark.skipif(not (ROOT / "dict" / "words.txt").exists(), reason="ordlista saknas")


def test_playout_ends_game_and_is_deterministic():
    rules = load_rules()
    cfg = load_sim_config()
    d = Dictionary.load(rules.alphabet, ROOT / "dict")
    bag = sorted(ch for ch, n in rules.counts.items() for _ in range(n))
    rack = "".join(random.Random(2).sample(bag, 7))
    unseen = list(bag)
    for ch in rack:
        unseen.remove(ch)
    ctx = SimContext(rules=rules, layout=tuple(rules.standard_layout), tiles=(), rack=rack,
                     unseen=tuple(unseen), scores=(0, 0), passes=0, leave_cfg=cfg["leave"],
                     win_cfg=cfg["winmodel"], plies=0)
    leave, win = LeaveModel(cfg["leave"], rules), WinModel(cfg["winmodel"], rules)
    a = playout(ctx, 1, 3, d, leave, win)        # motståndaren börjar
    assert a == playout(ctx, 1, 3, d, leave, win)
    assert a[0] in (0.0, 0.5, 1.0)                # partiet spelades till slut


def test_winchance_api_start_and_stop(tmp_path):
    with TestClient(create_app(tmp_path, ROOT / "dict", sim_workers=1)) as c:
        gid = c.post("/api/games", json={"name": "t"}).json()["id"]
        assert c.post(f"/api/games/{gid}/winchance").status_code == 400      # handen saknas
        c.patch(f"/api/games/{gid}", json={"rack": "ARSTLNE"})
        r = c.post(f"/api/games/{gid}/winchance").json()
        assert r["target"] == 10000 and r["to_move"] == "me"
        for _ in range(100):
            s = c.get(f"/api/winchance/{r['job']}").json()
            if s["n"] >= 2:
                break
            time.sleep(0.2)
        s = c.post(f"/api/winchance/{r['job']}/stop").json()
        for _ in range(100):
            s = c.get(f"/api/winchance/{r['job']}").json()
            if s["status"] != "running":
                break
            time.sleep(0.2)
        assert s["status"] == "stopped" and 2 <= s["n"] < 10000
        assert s["wins"] + s["losses"] + s["ties"] == s["n"]
        assert 0 <= s["win"] <= 100


def _job(**kw):
    from wfengine.simrunner import WinChance
    return WinChance(ctx=None, to_move=0, target=500, job_key="t", early_stop=True, **kw)


def test_early_stop_waits_for_min_games_and_stops_lopsided():
    j = _job()
    for _ in range(99):
        j._record(1.0, 30)
    assert not j.stopped_early                       # aldrig före 100 partier
    j._record(1.0, 30)
    assert j.stopped_early and j.n == 100            # 100 raka vinster: säkert inom ±3


def test_early_stop_does_not_stop_even_game():
    j = _job()
    for i in range(500):
        j._record(1.0 if i % 2 else 0.0, 0)
    assert not j.stopped_early                       # 50 %: ±3 kräver ~1 000 partier


def test_early_stop_off_by_default():
    from wfengine.simrunner import WinChance
    j = WinChance(ctx=None, to_move=0, target=500, job_key="t")
    for _ in range(300):
        j._record(1.0, 30)
    assert not j.stopped_early
