# Wordfeud-motor

Se SPEC.md för fullständig specifikation och byggordning (stanna efter varje fas).

## Status
- Fas 1 (klar): `wfengine/` – regler (config/rules_sv.json, verifierade utom standardlayout), ordlista + DAWG (lägen normal/strikt), bräde, poäng, draggenerering, osedda brickor, matchslutsregler i ren Python.

- Fas 2 (klar): `wfengine/game.py` (matchtillstånd, ångra, lagring i games/), `server/` (FastAPI + vanilla JS i server/static). Analys = statisk rankning efter poäng.
- Fas 3 (C++), steg 1 klart: draggenerering med poäng i C++ (`wfcore/`).
  - `gaddag.hpp`: GADDAG byggd med inkrementell minimering (~1 M noder, ~6 s). Sparas i `dict/cache/` med kontrollsumma av orden; läses på ~0,5 s.
  - `movegen.hpp`: Gordons algoritm, poäng under genereringen. Ger samma drag och poäng som `fastgen.python_scored_plays` (tests/test_native.py).
  - `module.cpp`: pybind11-modul `wfengine/_wfcore*.pyd`. `wfengine/native.py` laddar den.
  - `fastgen.scored_plays` använder C++ automatiskt. Saknas modulen, eller är `WF_NATIVE=0` satt, används Python.
  - Grafen väntas alltid in (ingen tillfällig Python-reserv), eftersom motorerna ger dragen i olika ordning och simuleringen ska vara deterministisk.
  - `Dictionary.version` ökar vid ändring, och grafen byggs då om.
  - Uppmätt: draggenerering 16–57× snabbare, simulering 5–6× fler iterationer, slutspel ~10× snabbare.
  - Flaskhalsen är nu Python-koden runt omkring: leave-värdering per drag, rollout-loopen och slutspelets sökning.
  - Nästa steg: flytta dem till C++, sedan WebAssembly för iPhone.
- Fas 4 (klar, ren Python): Monte Carlo-simulering.
  - `wfengine/fastgen.py`: draggenerering med inbyggd poäng, ~3× snabbare, korstestad mot movegen.
  - `wfengine/evaluation.py`: leave-värde och vinstmodell v1, parametrar i `config/sim_sv.json`.
  - `wfengine/sim.py`: policyer, rollout och gallring.
  - `wfengine/simrunner.py`: körning inline eller i processpool.
  - `server/simjobs.py`: jobb och inställningar, sparas i `settings.json` (gitignored).
  - API: `POST /api/games/{id}/simulate`, `GET /api/sim/{job}`, `POST /api/sim/{job}/stop`, `GET/PUT /api/settings`.
- Motståndaren (`wfengine/threats.py`):
  - `POST /api/games/{id}/threats` med mitt drag: motståndarens 5 bästa svar efter poäng.
  - Kandidaterna hittas med ~140 slumpade händer. Chansen per drag räknas exakt (hypergeometriskt, blanka ersätter).
  - Svar under 1 % chans visas inte.
  - `opponent_rack` i matchvyn: troligaste hand och chans per bokstav.
- Exakt slutspel (`wfengine/endgame.py`, `POST /api/games/{id}/endgame`):
  - Används när påsen är tom; motståndarens hand är då känd.
  - Negamax med alfa–beta, transpositionstabell och iterativ fördjupning. Värdet inkluderar slutjusteringen.
  - Exakt om ingen linje når djupgränsen. Annars bästa bedömning från senast klara djup inom `endgame.max_seconds` (config/sim_sv.json, 30 s).
  - Rotdragen delas mellan processerna (`_worker_endgame`). Testat mot ren minimax (tests/test_endgame.py).
  - Fliken "Simulering" byter namn till "Slutspel" och visar lösningen i stället för Monte Carlo.
  - Små slutspel löses på sekunder; 6 mot 7 brickor hinns ofta inte exakt.
- Fliken "Vinstchans":
  - Spelar `winchance.games` (10 000) hela partier från ställningen just nu, oavsett vems tur det är, med perfekt spel för båda (`sim.playout`, `simrunner.WinChance`).
  - API: `POST /api/games/{id}/winchance`, `GET /api/winchance/{job}`, `POST /api/winchance/{job}/stop`.
  - Kan avbrytas; resultatet bygger då på de partier som hunnits. Egen jobblista (`SimManager.wc_jobs`), oberoende av den vanliga simuleringen.
  - Antal partier kan ändras i fliken (gäller tills sidan laddas om).
  - Rutan "Stoppa när resultatet är stabilt" (tidig stoppning) stoppar när 95 %-felmarginalen är högst ±m procentenheter (m väljs i fliken, standard 0,5), räknad med Agresti–Coull (+2/+2).
    - Kontroll var 25:e parti, tidigast efter 100 partier. Parametrar i config `winchance.early_stop_*`. Testat i tests/test_winchance.py.
    - Partier som behövs för en jämn match (~50 %): 1,96²·0,25/m², t.ex. ~38 400 för ±0,5.
- Dragloggen är en utfällbar ruta, stängd från början.
- Motståndarprofiler ska inte byggas (användarens beslut).
- Gränssnitt: flikarna "Bästa ord" (efter poäng, laddas automatiskt), "Simulering" (inställningar under "Avancerat") och "Vinstchans".
  - "Bästa ord" söks i bakgrunden (`server/search.py`, `POST /api/games/{id}/search`, `GET /api/search/{job}`); `fastgen.scored_plays(progress=...)` ger delresultat efter varje rad. Listan visas bara om "Visa listan" är ikryssad.

## Kommandon
- Starta: `python -m server` (port 8000, skriver ut LAN-adress för mobilen)
- Beroenden: `python -m pip install fastapi uvicorn httpx pytest`
- Bygg C++-motorn: `python scripts/build_core.py` (kräver VS Build Tools 2022 + `python -m pip install pybind11 setuptools`)
- Tester: `python -m pytest -q`  (brute force-korstest av draggenerering ingår, ~20 s)
- Hämta ordlista: `python scripts/fetch_saldo.py` → dict/words.txt + dict/words_strict.txt (SALDOM, CC BY 4.0)
- Demo/prestanda: `python scripts/demo.py ARSTL?E [normal|strikt]`

## Konventioner
- Koordinater (rad, kolumn), 0-indexerade, startruta (7,7).
- Blank: `?` i handen; på brädet versal bokstav + `blank=True`; i ordtext gemen.
- Bonusantal:
  - Antalet bonusrutor är fritt (slumpade Wordfeud-bräden följer inte standardantalet).
  - `board.bonus_counts` i config (24 DL, 20 TL, 12 DW, 8 TW) visas bara som jämförelse när ett bräde skapas.
  - Slumpat bräde (i JS) lägger aldrig bonus på startrutan.
- Bonuskoder i layout: `.` `d`=DL `t`=TL `D`=DW `T`=TW.
- Inga regelvärden hårdkodade – allt i config/rules_sv.json (flaggor `verified`).
- Python-referensen använder Appel–Jacobson/DAWG; C++ (fas 3) ska använda GADDAG och ge identiska dragmängder (`Move.key`) och poäng.
- Rättelser: normal = added/removed.txt; strikt = added_strict/removed_strict.txt + removed.txt. Se wfengine/dictionary.py.
- Simuleringsbudget (`wfengine/budget.py`, `config/sim_sv.json` → `budget`):
  - Drag framåt kan vara 1–5, 10 eller 0 (= till slutet, med taket `END_PLIES` = 100).
  - Iterationer är enda stoppvillkoret.
  - Före start kalibreras tiden per drag i ställningen. Mitt drag mäts med kandidaternas leave när blanka sparas.
  - Max iterationer sätts så att körningen ryms inom `max_seconds` × `safety`.
  - Ryms inte ens en iteration nekas starten (`BudgetError`).
  - `max_seconds` är också en hård gräns under körningen.
  - Känt: uppskattningen kan slå fel med 0,9–1,7× på grund av brus i kalibreringen. Idé: adaptivt mål från uppmätt hastighet.
- Simulering:
  - En rollout är en ren funktion av (kontext, kandidat, iteration).
  - Slumpdragningen beror bara på (seed, iteration), alltså samma för alla kandidater (common random numbers).
  - Processpoolen ger därför identiska resultat med inline-körning (testat).
  - Arbetsprocesserna laddar ordlistan själva (~3,5 s, ~170 MB per process).
- Passräkning: tre pass i rad totalt avslutar; byte nollställer (wfengine/rules.py). Antal pass i rad ska sparas i matchtillståndet (fas 2).
