"use strict";
// Wordfeud-motor – gränssnitt (vanilla JS)

const $ = (sel, root = document) => root.querySelector(sel);
const app = $("#app");
let CFG = null;

const BONUS = { ".": ["", ""], d: ["dl", "DL"], t: ["tl", "TL"], D: ["dw", "DW"], T: ["tw", "TW"] };
const esc = s => String(s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

// ---------- hjälpfunktioner ----------
async function api(method, path, body) {
  const res = await fetch(path, {
    method, headers: body ? { "Content-Type": "application/json" } : {},
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    let msg = data.detail;
    if (Array.isArray(msg)) msg = msg.map(d => d.msg).join("; ");
    // FastAPI:s standardsvar när adressen inte finns alls = servern är äldre än sidan.
    if (res.status === 404 && msg === "Not Found")
      msg = "Servern kör en äldre version än sidan. Starta om den (Ctrl+C och sedan python -m server) och ladda om sidan.";
    throw new Error(msg || `Fel ${res.status}`);
  }
  return data;
}

let toastTimer;
function toast(msg, isErr = false) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = "toast" + (isErr ? " err" : "");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.add("hidden"), isErr ? 5000 : 2500);
}
const fail = e => toast(e.message || String(e), true);

function debounce(fn, ms) {
  let t;
  return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); };
}

const PLIES = [1, 2, 3, 4, 5, 10, 0];                  // 0 = till slutet
const pliesName = p => p === 0 ? "Till slutet" : String(p);
const pos = (r, c, h) => `rad ${r + 1}, kol ${c + 1} ${h ? "→" : "↓"}`;
const fmtDate = s => s ? s.replace("T", " ").slice(0, 16) : "";
const tileValue = (letter, blank) => blank ? 0 : (CFG.values[letter] ?? 0);

// ---------- brädrendering ----------
function boardHTML(layout, { tiles = [], ghost = [], threat = [], sel = null, last = [] } = {}) {
  const N = CFG.size;
  const grid = Array.from({ length: N }, () => Array(N).fill(null));
  for (const t of tiles) grid[t.row][t.col] = { ...t, kind: "" };
  const lastSet = new Set(last.map(p => p.row * N + p.col));
  for (const t of ghost) if (!grid[t.row][t.col]) grid[t.row][t.col] = { ...t, kind: "ghost" };
  for (const t of threat) if (!grid[t.row][t.col]) grid[t.row][t.col] = { ...t, kind: "threat" };
  let h = "";
  for (let r = 0; r < N; r++) for (let c = 0; c < N; c++) {
    const [cls, label] = BONUS[layout[r][c]];
    const isStart = r === CFG.start[0] && c === CFG.start[1];
    const t = grid[r][c];
    const isSel = sel && sel.row === r && sel.col === c;
    let inner = t ? "" : (isStart && !label ? "" : label);
    if (t) {
      const k = [t.kind, t.blank ? "blank" : "", lastSet.has(r * N + c) ? "last" : ""].join(" ");
      inner = `<div class="tile ${k}">${t.blank ? t.letter.toLowerCase() : t.letter}<span class="v">${tileValue(t.letter, t.blank)}</span></div>`;
    }
    if (isSel && !t) inner += `<span class="arrow">${sel.horizontal ? "→" : "↓"}</span>`;
    h += `<div class="sq ${cls} ${isStart && !t && !label ? "start" : ""} ${isSel ? "sel" : ""}" data-r="${r}" data-c="${c}">${inner}</div>`;
  }
  return h;
}

function onSquare(el, fn) {
  el.addEventListener("click", e => {
    const sq = e.target.closest(".sq");
    if (sq) fn(+sq.dataset.r, +sq.dataset.c);
  });
}

// ---------- startsida ----------
async function viewHome() {
  $("#top-extra").innerHTML = "";
  const games = await api("GET", "/api/games");
  const dictWarn = !CFG.dict_available.normal
    ? `<div class="banner">Ordlistan saknas. Kör <code>python scripts/fetch_saldo.py</code> och starta om servern.</div>` : "";
  const unv = CFG.unverified.length
    ? `<div class="banner">Ej verifierat i config: ${CFG.unverified.join(", ")}</div>` : "";
  app.innerHTML = `
    ${dictWarn}${unv}
    <div class="panel">
      <div class="row"><h2 class="grow">Matcher</h2><button class="primary" id="new">Ny match</button></div>
      <div class="games-list">
        ${games.length ? games.map(g => `
          <div class="gcard" data-id="${esc(g.id)}" role="link" tabindex="0">
            <div class="gmain"><div class="gname">${esc(g.name)}
              ${g.opponent ? `<span class="muted">mot ${esc(g.opponent)}</span>` : ""}</div>
              <span class="muted">${fmtDate(g.updated)} · ${g.moves} drag · ${g.dict_mode}</span></div>
            <div class="gside"><b>${g.scores.me}–${g.scores.opp}</b>
              <button class="dots" data-menu="${esc(g.id)}" aria-label="Fler val" title="Fler val">⋯</button></div>
          </div>`).join("") : `<p class="muted">Inga sparade matcher ännu.</p>`}
      </div>
    </div>`;
  $("#new").onclick = () => location.hash = "#/new";
  const byId = Object.fromEntries(games.map(g => [g.id, g]));
  app.querySelectorAll(".gcard").forEach(card => {
    const open = () => location.hash = `#/game/${card.dataset.id}`;
    card.addEventListener("click", e => {
      if (e.target.closest(".dots")) return;          // menyknappen har företräde
      open();
    });
    card.addEventListener("keydown", e => { if (e.key === "Enter" && e.target === card) open(); });
  });
  app.querySelectorAll(".dots").forEach(b => b.addEventListener("click", e => {
    e.stopPropagation();
    const g = byId[b.dataset.menu];
    if (MENU && MENU.anchor === b) closeMenu(); else openGameMenu(b, g);
  }));
}

// ---------- meny för en match (⋯) ----------
let MENU = null;          // { el, anchor, onDoc, onKey }

function closeMenu() {
  if (!MENU) return;
  MENU.el.remove();
  document.removeEventListener("mousedown", MENU.onDoc, true);
  document.removeEventListener("touchstart", MENU.onDoc, true);
  document.removeEventListener("keydown", MENU.onKey);
  window.removeEventListener("resize", MENU.onResize);
  MENU = null;
}

function placeMenu() {
  // Under knappen, högerkanterna i linje. Ryms den inte nedåt hamnar den ovanför.
  const { el, anchor } = MENU;
  const r = anchor.getBoundingClientRect(), m = el.getBoundingClientRect();
  let top = r.bottom + 4;
  if (top + m.height > window.innerHeight - 8 && r.top - m.height - 4 > 8) top = r.top - m.height - 4;
  const left = Math.max(8, Math.min(r.right - m.width, window.innerWidth - m.width - 8));
  el.style.top = `${top + window.scrollY}px`;
  el.style.left = `${left + window.scrollX}px`;
}

function openGameMenu(anchor, g) {
  closeMenu();
  const el = document.createElement("div");
  el.className = "gmenu";
  el.setAttribute("role", "menu");
  document.body.appendChild(el);
  const onDoc = e => { if (!el.contains(e.target) && e.target !== anchor) closeMenu(); };
  const onKey = e => { if (e.key === "Escape") closeMenu(); };
  MENU = { el, anchor, onDoc, onKey, onResize: () => closeMenu() };
  document.addEventListener("mousedown", onDoc, true);
  document.addEventListener("touchstart", onDoc, true);
  document.addEventListener("keydown", onKey);
  window.addEventListener("resize", MENU.onResize);

  const head = `<div class="gmenu-head"><span class="gmenu-title">${esc(g.name)}</span>
    <button class="gmenu-x" aria-label="Stäng" title="Stäng">×</button></div>`;
  const showMain = () => {
    el.innerHTML = `${head}
      <button class="gmenu-item" data-act="rename">Ändra namn</button>
      <button class="gmenu-item danger" data-act="delete">Ta bort</button>`;
    bind();
  };
  const showRename = () => {
    el.innerHTML = `${head}
      <input class="gmenu-input" value="${esc(g.name)}" maxlength="60" aria-label="Nytt namn">
      <div class="row gmenu-btns"><button class="small" data-act="back">Avbryt</button>
        <button class="small primary" data-act="save">Spara</button></div>`;
    bind();
    const inp = el.querySelector("input");
    inp.focus(); inp.select();
    inp.addEventListener("keydown", e => { if (e.key === "Enter") save(); });
  };
  const showDelete = () => {
    el.innerHTML = `${head}
      <div class="gmenu-q">Ta bort matchen? Det går inte att ångra.</div>
      <div class="row gmenu-btns"><button class="small" data-act="back">Avbryt</button>
        <button class="small danger" data-act="confirm">Ta bort</button></div>`;
    bind();
  };
  const save = async () => {
    const name = el.querySelector("input").value.trim();
    if (!name) return toast("Namnet kan inte vara tomt", true);
    try { await api("PATCH", `/api/games/${g.id}`, { name }); closeMenu(); toast("Namnet ändrat"); viewHome(); }
    catch (e) { fail(e); }
  };
  const remove = async () => {
    try { await api("DELETE", `/api/games/${g.id}`); closeMenu(); toast("Matchen borttagen"); viewHome(); }
    catch (e) { fail(e); }
  };
  const actions = { rename: showRename, delete: showDelete, back: showMain, save, confirm: remove };
  function bind() {
    el.querySelector(".gmenu-x").onclick = closeMenu;
    el.querySelectorAll("[data-act]").forEach(b => b.onclick = () => actions[b.dataset.act]());
    placeMenu();
  }
  showMain();
}

// ---------- ny match ----------
function viewNew() {
  $("#top-extra").innerHTML = "";
  let layout = CFG.standard_layout.map(r => r.split(""));
  let brush = ".";
  app.innerHTML = `
    <div class="panel">
      <h2>Ny match</h2>
      <div class="row">
        <label>Matchnamn <input id="name" placeholder="t.ex. Kalle 3"></label>
        <label>Motståndare <input id="opp"></label>
        <label>Ordlista <select id="mode">
          <option value="normal">Normal (med böjningar)</option>
          <option value="strikt">Strikt (bara grundformer)</option></select></label>
        <label>Vem börjar? <select id="starter">
          <option value="me">Jag</option><option value="opp">Motståndaren</option></select></label>
      </div>
    </div>
    <div class="game">
      <div><div class="board" id="board"></div></div>
      <div class="panel">
        <h3>Bonusrutor</h3>
        <p class="muted">Välj typ och klicka på rutorna, eller slumpa ett bräde. Stämmer brädet med standardlayouten behöver du inte ändra något.</p>
        <div class="row palette" id="pal">
          ${[".", "d", "t", "D", "T"].map(k => `<button data-k="${k}" class="${BONUS[k][0]}">${BONUS[k][1] || "Ingen"}</button>`).join("")}
        </div>
        <div class="row" style="margin-top:8px">
          <button id="std">Standardlayout</button><button id="rnd">Slumpa bräde</button><button id="clear">Töm</button>
        </div>
        <div class="checklist" id="check"></div>
        <div class="row" style="margin-top:14px"><button class="primary" id="create">Skapa match</button></div>
      </div>
    </div>`;
  // Manuella ändringar sedan senaste standard/slump/töm – skyddas av en bekräftelsefråga.
  let manual = false;
  const NEED = CFG.bonus_counts || {};
  const problems = () => {
    const have = {};
    for (const row of layout) for (const ch of row) have[ch] = (have[ch] || 0) + 1;
    return Object.entries(NEED).map(([k, need]) => ({ k, have: have[k] || 0, need }));
  };
  // Antal per sort visas bara som information (jämfört med standardbrädet) – inget spärrar.
  const drawCheck = () => {
    const items = problems();
    $("#check").innerHTML = items.map(({ k, have, need }) => {
      const tip = have === need ? "Som standardbrädet" : have < need ? `${need - have} färre än standard` : `${have - need} fler än standard`;
      return `<div class="ci" title="${tip}"><span class="chip ${BONUS[k][0]}">${BONUS[k][1]}</span>
        <span class="mono">${have}</span><span class="muted">/ ${need}</span></div>`;
    }).join("") + `<div class="muted csum">Antal bonusrutor (standardbrädet har ${items.map(x => x.need).join("/")}).</div>`;
  };
  const draw = () => {
    $("#board").innerHTML = boardHTML(layout.map(r => r.join("")));
    app.querySelectorAll("#pal button").forEach(b => b.classList.toggle("on", b.dataset.k === brush));
    drawCheck();
  };
  const overwrite = (what) => !manual || confirm(`Du har ändrat bonusrutor för hand. Vill du ${what} och skriva över det du lagt ut?`);
  const randomLayout = () => {
    const N = CFG.size, [sr, sc] = CFG.start;
    const cells = [];
    for (let r = 0; r < N; r++) for (let c = 0; c < N; c++) if (r !== sr || c !== sc) cells.push([r, c]);
    for (let i = cells.length - 1; i > 0; i--) {           // Fisher–Yates
      const j = Math.floor(Math.random() * (i + 1));
      [cells[i], cells[j]] = [cells[j], cells[i]];
    }
    const out = Array.from({ length: N }, () => Array(N).fill("."));
    let i = 0;
    for (const [k, n] of Object.entries(NEED)) for (let x = 0; x < n; x++) { const [r, c] = cells[i++]; out[r][c] = k; }
    return out;
  };
  onSquare($("#board"), (r, c) => {
    if (layout[r][c] !== brush) { layout[r][c] = brush; manual = true; }
    draw();
  });
  $("#pal").onclick = e => { const b = e.target.closest("button"); if (b) { brush = b.dataset.k; draw(); } };
  $("#std").onclick = () => {
    if (!overwrite("använda standardlayouten")) return;
    layout = CFG.standard_layout.map(r => r.split("")); manual = false; draw();
  };
  $("#rnd").onclick = () => {
    if (!overwrite("slumpa ett nytt bräde")) return;
    layout = randomLayout(); manual = false; draw();
  };
  $("#clear").onclick = () => {
    if (!overwrite("tömma brädet")) return;
    layout = layout.map(r => r.map(() => ".")); manual = false; draw();
  };
  $("#create").onclick = async () => {
    try {
      const g = await api("POST", "/api/games", {
        name: $("#name").value || "Match", opponent: $("#opp").value,
        layout: layout.map(r => r.join("")), dict_mode: $("#mode").value, starter: $("#starter").value,
      });
      location.hash = `#/game/${g.id}`;
    } catch (e) { fail(e); }
  };
  draw();
}

// ---------- matchvy ----------
const S = {};   // tillstånd för matchvyn

async function viewGame(id) {
  stopSim();
  stopWin(true);
  Object.assign(S, { id, game: null, sel: null, player: "me", preview: null, points: null, chosen: null, ex: null,
                     sim: null, simNote: null, estimate: null, threats: null, threatGhost: null,
                     tab: store.get("tab", "points") });
  S.game = await api("GET", `/api/games/${id}`);
  app.innerHTML = `
    <div id="banners"></div>
    <div class="game">
      <div>
        <div class="board" id="board"></div>
        <div class="panel" style="margin-top:8px">
          <div class="row">
            <span id="selinfo" class="muted">Klicka på en ruta för att välja start. Klicka igen för att byta riktning.</span>
          </div>
          <div class="row" style="margin-top:6px">
            <input class="word" id="word" placeholder="ORD" autocomplete="off" autocapitalize="characters" spellcheck="false">
            <button id="dir">→ Vågrätt</button>
          </div>
          <div class="row" style="margin-top:6px">
            <span>Tur:</span>
            <button id="pl-me" class="on">Jag</button><button id="pl-opp">Motståndare</button>
            <button class="primary" id="playbtn" disabled>Lägg ord</button>
          </div>
          <div class="muted" style="margin-top:4px">Skriv ordet som vanligt. Blank väljs automatiskt utifrån din hand.
            Ange blank själv genom att blanda: <span class="mono">HUSet</span> = blank som E och T.</div>
          <div id="prev" style="margin-top:6px"></div>
          <label class="threat-toggle"><input type="checkbox" id="showthreats"> Visa motståndarens bästa svar</label>
          <div id="threats" class="threats hidden"></div>
          <div class="row" style="margin-top:8px">
            <button id="passbtn">Pass</button><button id="exbtn">Byte</button>
            <button id="undo">Ångra</button>
          </div>
          <div id="expanel" class="expanel hidden"></div>
        </div>
      </div>
      <div>
        <div class="panel">
          <div class="row">
            <label>Jag <input class="score" type="number" id="sc-me"></label>
            <label id="opp-label">Motståndare <input class="score" type="number" id="sc-opp"></label>
            <span class="muted" id="passes"></span>
          </div>
          <div class="row" style="margin-top:8px">
            <label>Min hand <input class="rack" id="rack" maxlength="7" autocomplete="off" autocapitalize="characters" spellcheck="false"></label>
            <span class="muted">? = blank</span>
          </div>
          <div class="racktiles" id="racktiles"></div>
        </div>
        <div class="panel">
          <div class="tabs" role="tablist">
            <button class="tab" data-tab="points" role="tab">Bästa ord</button>
            <button class="tab" data-tab="sim" role="tab">Simulering</button>
            <button class="tab" data-tab="win" role="tab">Vinstchans</button>
          </div>
          <div id="chosenbar" class="chosenbar hidden"></div>
          <div id="tab-points" class="tabpane">
            <div class="row pointsbar">
              <span id="pstatus" class="grow small"></span>
              <label class="small"><input type="checkbox" id="showpoints"> Visa listan</label>
            </div>
            <div id="points"></div>
          </div>
          <div id="tab-win" class="tabpane hidden"><div id="winbox"></div></div>
          <div id="tab-sim" class="tabpane hidden">
            <div id="endgame" class="endgame hidden"></div>
            <div id="simwrap">
            <div class="row simbar">
              <label title="Drag efter ditt drag, växelvis: motståndaren först, sedan du osv.">Drag framåt
                <select id="st-plies">${PLIES.map(p => `<option value="${p}">${pliesName(p)}</option>`).join("")}</select></label>
              <label>Motståndare <select id="st-opp">
                <option value="perfect">Perfekt</option><option value="human">Mänsklig</option></select></label>
            </div>
            <div class="row simbar">
              <label class="limit" title="Utan bock körs så många iterationer som hinns inom tidsgränsen">
                <input type="checkbox" id="st-limit"> Begränsa antal iterationer</label>
              <span id="st-iterwrap" class="hidden"><input type="number" id="st-iter" min="1" class="score" placeholder="antal">
                <span class="muted small" id="st-itermax"></span></span>
            </div>
            <div class="row simbar">
              <button class="primary" id="simulate">Simulera</button>
              <button id="simstop" class="hidden">Stoppa</button>
            </div>
            <details id="simset" class="simset">
              <summary>Avancerat</summary>
              <div class="row">
                <label>Kandidater <input type="number" id="st-cand" min="1" max="60" class="score"></label>
              </div>
              <div class="row">
                <label>Sortera <select id="st-sort">
                  <option value="win">vinstchans</option><option value="margin">marginal</option></select></label>
                <label><input type="checkbox" id="inclex"> byten/pass</label>
                <label><input type="checkbox" id="st-prune"> gallra dåliga drag</label>
              </div>
              <div class="row">
                <label>Seed <input type="number" id="st-seed" class="score"></label>
                <label title="0 = automatiskt (antal kärnor − 1)">Processer <input type="number" id="st-workers" min="0" max="61" class="score"></label>
              </div>
              <div class="muted estimate" id="st-est"></div>
            </details>
            <div id="sim"><p class="muted">Simuleringen spelar vidare från de bästa dragen och visar vinstchansen för vart och ett.</p></div>
            </div>
          </div>
        </div>
        <div class="panel">
          <h3>Brickor</h3>
          <div id="tiles"></div>
        </div>
        <div class="panel">
          <h3>Ordlista</h3>
          <div class="row">
            <input id="dword" placeholder="ord" autocomplete="off" style="width:9em">
            <button id="dcheck">Kolla</button>
            <button id="dadd">Lägg till ord</button><button id="drem">Ta bort ord</button>
          </div>
          <div class="row" style="margin-top:6px">
            <label>Läge <select id="dmode"><option value="normal">Normal</option><option value="strikt">Strikt</option></select></label>
            <span class="muted" id="dres"></span>
          </div>
        </div>
        <details class="panel logpanel" id="logpanel">
          <summary><h3>Draglogg <span class="muted small" id="logcount"></span></h3></summary>
          <div class="log" id="log"></div>
        </details>
      </div>
    </div>`;
  bindGame();
  renderGame();
  setPlayer(S.game.to_move);
  setTab(S.tab);
  loadSettings().catch(fail);
  loadPoints();
}

function renderGame() {
  const g = S.game;
  $("#top-extra").innerHTML = `${esc(g.name)}${g.opponent ? " – " + esc(g.opponent) : ""}`;
  const banners = [];
  if (g.dict_missing) banners.push("Ordlistan saknas – kör python scripts/fetch_saldo.py");
  if (g.tile_status.error) banners.push("Felinmatat: " + g.tile_status.error);
  if (g.game_over) banners.push(g.game_over);
  $("#banners").innerHTML = banners.map(b => `<div class="banner">${esc(b)}</div>`).join("");
  $("#sc-me").value = g.scores.me;
  $("#sc-opp").value = g.scores.opp;
  if (document.activeElement !== $("#rack")) $("#rack").value = g.rack;
  $("#dmode").value = g.dict_mode;
  $("#passes").textContent = g.consecutive_passes ? `${g.consecutive_passes} pass i rad` : "";
  $("#racktiles").innerHTML = [...g.rack].map(ch =>
    `<div class="rt">${ch === "?" ? "?" : ch}<span class="v">${ch === "?" ? 0 : CFG.values[ch] ?? ""}</span></div>`).join("");
  renderBoard();
  renderTiles();
  renderLog();
  renderPreview();
  renderEndgame();
  if (S.tab === "win" && (!S.win || S.win.error)) renderWin();   // t.ex. handen fylldes i
}

function renderBoard() {
  const g = S.game;
  let ghost = [];
  if (S.chosen) ghost = S.chosen.placements;
  else if (S.preview) ghost = S.preview.placements;
  const lastPlay = [...g.log].reverse().find(e => e.kind === "play");
  $("#board").innerHTML = boardHTML(g.layout, { tiles: g.tiles, ghost, threat: S.threatGhost || [], sel: S.sel,
                                                last: lastPlay ? lastPlay.placements : [] });
  if ($("#showthreats") && $("#showthreats").checked) updateThreats();
  $("#selinfo").textContent = S.sel ? `Start: ${pos(S.sel.row, S.sel.col, S.sel.horizontal)}`
    : "Klicka på en ruta för att välja start. Klicka igen för att byta riktning.";
  $("#dir").textContent = (!S.sel || S.sel.horizontal) ? "→ Vågrätt" : "↓ Lodrätt";
}

function renderTiles() {
  const ts = S.game.tile_status;
  if (ts.error) { $("#tiles").innerHTML = `<p class="error">${esc(ts.error)}</p>`; return; }
  const parts = Object.entries(ts.unseen).map(([k, n]) => `${k === "?" ? "?" : k}×${n}`);
  const oppRack = Math.min(CFG.rack_size, ts.unseen_count);
  const o = S.game.opponent_rack;
  let opp = "";
  if (o) {
    const who = S.game.opponent ? esc(S.game.opponent) + "s" : "Motståndarens";
    const rackTiles = [...o.rack].map(ch => `<div class="rt sm">${ch}<span class="v">${ch === "?" ? 0 : CFG.values[ch] ?? ""}</span></div>`).join("");
    const chips = o.letters.map(l => `<span class="lp ${l.letter === "?" ? "blank" : ""}" title="I snitt ${l.expected} st">
      <b>${l.letter}</b>${l.p_any >= 99.95 ? "100" : l.p_any < 1 ? "<1" : l.p_any.toFixed(0)}%</span>`).join("");
    opp = `<div class="opprack">
      <div class="small">${o.known ? `${who} hand (påsen är tom):` : `${who} troligaste hand:`}</div>
      <div class="racktiles">${rackTiles}</div>
      ${o.known ? "" : `<div class="muted small">Även den troligaste kombinationen är ovanlig (${o.rack_prob < 0.01 ? "<0,01" : String(o.rack_prob).replace(".", ",")} %). Chansen att motståndaren har minst en av varje bokstav:</div>
      <div class="lps">${chips}</div>`}
    </div>`;
  }
  $("#tiles").innerHTML = `
    <div class="muted">Osedda: <b>${ts.unseen_count}</b> · i påsen: <b>${ts.bag}</b> · motståndarens hand: ${oppRack}</div>
    <div class="unseen">${parts.join("  ")}</div>${opp}`;
}

function renderLog() {
  const log = S.game.log;
  const name = p => p === "me" ? "Jag" : (S.game.opponent || "Motståndare");
  $("#logcount").textContent = log.length ? `(${log.length} drag)` : "";
  $("#log").innerHTML = log.length ? [...log].reverse().map(e => {
    const what = e.kind === "play" ? `<b class="mono">${esc(e.word)}</b> ${pos(e.row, e.col, e.horizontal)} – ${e.score} p`
      : e.kind === "pass" ? "pass"
      : `byte av ${e.count || e.word.length || "?"} ${(e.count || e.word.length) === 1 ? "bricka" : "brickor"}${e.word ? ` (<span class="mono">${esc(e.word)}</span>)` : ""}`;
    return `<div>${name(e.player)}: ${what}</div>`;
  }).join("") : `<span class="muted">Inga drag ännu.</span>`;
}

function renderPreview() {
  const p = S.preview, el = $("#prev");
  $("#playbtn").disabled = !p;
  if (S.previewError) { el.innerHTML = `<div class="warn">${esc(S.previewError)}</div>`; return; }
  if (!p) { el.innerHTML = ""; return; }
  const words = p.words.map(w =>
    `<span class="${w.valid ? "okc" : "error"} mono">${esc(w.text)}${w.valid ? " ✓" : " ✗"}</span>`).join(" ");
  const invalid = p.words.filter(w => !w.valid).map(w => w.text.toUpperCase());
  el.innerHTML = `
    <div><b>${p.score} p</b>${p.bingo ? " (inkl. bonus för alla 7 brickor)" : ""} · ${words}</div>
    ${p.blanks.length ? `<div class="muted">Blank används som: <b>${p.blanks.join(", ")}</b></div>` : ""}
    ${p.warnings.map(w => `<div class="warn">${esc(w)}</div>`).join("")}
    ${invalid.length ? `<div class="row" style="margin-top:4px">${invalid.map(w =>
      `<button class="small" data-approve="${esc(w)}">Godkänn ${esc(w)}</button>`).join("")}</div>` : ""}`;
  el.querySelectorAll("[data-approve]").forEach(b => b.onclick = async () => {
    try {
      await api("POST", "/api/dict/add", { word: b.dataset.approve, mode: S.game.dict_mode });
      toast(`${b.dataset.approve} tillagt i ordlistan`);
      await refreshPreview();
    } catch (e) { fail(e); }
  });
}

const refetchEstimate = debounce(() => fetchEstimate(), 600);

async function refreshGame(g) {
  const before = S.game ? JSON.stringify([S.game.rack, S.game.tiles, S.game.dict_mode]) : null;
  S.game = g || await api("GET", `/api/games/${S.id}`);
  if (before !== JSON.stringify([S.game.rack, S.game.tiles, S.game.dict_mode])) {
    S.estimate = null;                         // ställningen har ändrats
    S.threatGhost = null;
    S.endgame = null;
    stopWin(true);                             // ställningen har ändrats
    renderEstimate();
    if (S.tab === "sim") refetchEstimate();
    reloadPoints();
  }
  renderGame();
  setPlayer(S.game.to_move);
  if (S.ex) {
    S.ex.selected = new Set([...S.ex.selected].filter(i => i < S.game.rack.length));
    renderExchange();
  }
}

async function refreshPreview() {
  const word = $("#word").value.trim();
  S.previewError = null;
  if (!S.sel || !word) { S.preview = null; renderPreview(); renderBoard(); return; }
  try {
    S.preview = await api("POST", `/api/games/${S.id}/preview`, { ...S.sel, word, player: S.player });
  } catch (e) { S.preview = null; S.previewError = e.message; }
  renderPreview(); renderBoard();
}
const updatePreview = debounce(refreshPreview, 200);

// ---------- byte ----------
function openExchange() {
  S.ex = { selected: new Set(), count: 7 };
  renderExchange();
}

function closeExchange() {
  S.ex = null;
  const el = $("#expanel");
  if (el) { el.classList.add("hidden"); el.innerHTML = ""; }
  const b = $("#exbtn");
  if (b) b.classList.remove("on");
}

function renderExchange() {
  const el = $("#expanel"), ex = S.ex;
  if (!ex) return closeExchange();
  $("#exbtn").classList.add("on");
  el.classList.remove("hidden");
  const bag = S.game.tile_status.bag;
  const bagNote = bag !== null && bag < 7
    ? `<div class="warn">Påsen har bara ${bag} brickor – byte är inte tillåtet (minst 7).</div>` : "";
  if (S.player === "me") {
    const rack = S.game.rack;
    if (!rack) {
      el.innerHTML = `${bagNote}<p class="muted">Fyll i din hand först, sedan väljer du vilka brickor du byter.</p>
        <button id="excancel">Avbryt</button>`;
    } else {
      const chosen = [...ex.selected].map(i => rack[i]).join("");
      el.innerHTML = `${bagNote}
        <div><b>Vilka brickor byter du?</b> <span class="muted">Tryck på brickorna.</span></div>
        <div class="racktiles pick">${[...rack].map((ch, i) =>
          `<div class="rt ${ex.selected.has(i) ? "picked" : ""}" data-i="${i}">${ch}<span class="v">${ch === "?" ? 0 : CFG.values[ch] ?? ""}</span></div>`).join("")}
        </div>
        <div class="row" style="margin-top:8px">
          <button class="small" id="exall">Alla</button><button class="small" id="exnone">Inga</button>
          <button class="primary" id="exgo" ${chosen ? "" : "disabled"}>Byt ${chosen.length || ""} ${chosen.length === 1 ? "bricka" : "brickor"}</button>
          <button id="excancel">Avbryt</button>
        </div>`;
      el.querySelectorAll(".pick .rt").forEach(t => t.onclick = () => {
        const i = +t.dataset.i;
        ex.selected.has(i) ? ex.selected.delete(i) : ex.selected.add(i);
        renderExchange();
      });
      $("#exall").onclick = () => { ex.selected = new Set([...rack].map((_, i) => i)); renderExchange(); };
      $("#exnone").onclick = () => { ex.selected = new Set(); renderExchange(); };
      $("#exgo").onclick = () => doExchange({ tiles: chosen });
    }
  } else {
    const max = Math.min(CFG.rack_size, S.game.tile_status.unseen_count ?? CFG.rack_size);
    el.innerHTML = `${bagNote}
      <div><b>Hur många brickor byter ${esc(S.game.opponent || "motståndaren")}?</b></div>
      <div class="row" style="margin-top:6px">${Array.from({ length: max }, (_, k) => k + 1).map(n =>
        `<button class="small ${ex.count === n ? "on" : ""}" data-n="${n}">${n}</button>`).join("")}</div>
      <div class="row" style="margin-top:8px">
        <button class="primary" id="exgo">Byt ${ex.count} ${ex.count === 1 ? "bricka" : "brickor"}</button>
        <button id="excancel">Avbryt</button>
      </div>`;
    el.querySelectorAll("[data-n]").forEach(b => b.onclick = () => { ex.count = +b.dataset.n; renderExchange(); });
    $("#exgo").onclick = () => doExchange({ count: ex.count });
  }
  $("#excancel").onclick = closeExchange;
}

async function doExchange(what) {
  const who = S.player;
  try {
    const g = await api("POST", `/api/games/${S.id}/exchange`, { player: who, ...what });
    closeExchange();
    clearAnalysis();
    await refreshGame(g);
    if (who === "me") {
      toast("Byte registrerat – fyll i dina nya brickor");
      $("#rack").focus();
    } else toast("Byte registrerat – din tur");
  } catch (e) { fail(e); }
}

function setPlayer(p) {
  S.player = p;
  if (S.ex) renderExchange();
  if (S.preview || S.previewError) updatePreview();
  $("#pl-me").classList.toggle("on", p === "me");
  $("#pl-opp").classList.toggle("on", p === "opp");
}

function bindGame() {
  onSquare($("#board"), (r, c) => {
    S.chosen = null;
    if (S.sel && S.sel.row === r && S.sel.col === c) S.sel.horizontal = !S.sel.horizontal;
    else S.sel = { row: r, col: c, horizontal: S.sel ? S.sel.horizontal : true };
    renderBoard(); updatePreview();
    $("#word").focus({ preventScroll: true });
  });
  $("#dir").onclick = () => {
    if (!S.sel) return toast("Välj en startruta först");
    S.sel.horizontal = !S.sel.horizontal; renderBoard(); updatePreview();
    $("#word").focus({ preventScroll: true });          // fortsätt skriva direkt
  };
  $("#word").addEventListener("input", () => { S.chosen = null; updatePreview(); });
  $("#word").addEventListener("keydown", e => { if (e.key === "Enter" && S.preview) playWord(); });
  const chooseTurn = async (p) => {
    if (p === S.game.to_move) return;
    if (S.game.log.length) {
      return toast(`Det är ${S.game.to_move === "me" ? "din" : (S.game.opponent ? S.game.opponent + "s" : "motståndarens")} tur. Ångra senaste draget om något blev fel.`, true);
    }
    try { await refreshGame(await api("PATCH", `/api/games/${S.id}`, { starter: p })); toast("Ändrat vem som börjar"); }
    catch (e) { fail(e); }
  };
  $("#pl-me").onclick = () => chooseTurn("me");
  $("#pl-opp").onclick = () => chooseTurn("opp");
  $("#playbtn").onclick = playWord;

  $("#passbtn").onclick = async () => {
    try {
      await refreshGame(await api("POST", `/api/games/${S.id}/pass`, { player: S.player }));
      clearAnalysis();
      toast(`Pass registrerat – ${S.player === "me" ? "motståndarens" : "din"} tur`);
      closeExchange();
    } catch (e) { fail(e); }
  };
  $("#exbtn").onclick = () => S.ex ? closeExchange() : openExchange();
  $("#undo").onclick = async () => {
    try { await refreshGame(await api("POST", `/api/games/${S.id}/undo`)); toast("Ångrat"); clearAnalysis(); }
    catch (e) { fail(e); }
  };

  const saveRack = debounce(async () => {
    try { await refreshGame(await api("PATCH", `/api/games/${S.id}`, { rack: $("#rack").value })); }
    catch (e) { fail(e); }
  }, 400);
  $("#rack").addEventListener("input", saveRack);
  const saveScores = debounce(async () => {
    try {
      await refreshGame(await api("PATCH", `/api/games/${S.id}`,
        { scores: { me: +$("#sc-me").value || 0, opp: +$("#sc-opp").value || 0 } }));
    } catch (e) { fail(e); }
  }, 500);
  $("#sc-me").addEventListener("input", saveScores);
  $("#sc-opp").addEventListener("input", saveScores);
  $("#dmode").onchange = async () => {
    try { await refreshGame(await api("PATCH", `/api/games/${S.id}`, { dict_mode: $("#dmode").value })); toast("Ordlisteläge ändrat"); }
    catch (e) { fail(e); }
  };

  document.querySelectorAll(".tab").forEach(b => b.onclick = () => setTab(b.dataset.tab));
  $("#simulate").onclick = simulate;
  $("#simstop").onclick = () => stopSim(false);
  $("#st-limit").addEventListener("change", () => {
    const on = $("#st-limit").checked;
    $("#st-iterwrap").classList.toggle("hidden", !on);
    if (on) $("#st-iter").focus();
  });
  ["#st-opp", "#st-plies", "#st-limit", "#st-cand", "#st-iter", "#st-sort", "#inclex", "#st-prune", "#st-seed", "#st-workers"]
    .forEach(sel => $(sel).addEventListener("change", saveSettings));
  const sp = $("#showpoints");
  sp.checked = false;                                  // alltid avkryssad från början
  sp.onchange = () => renderPoints();
  const th = $("#showthreats");
  th.checked = false;
  $("#threats").classList.toggle("hidden", !th.checked);
  th.onchange = () => {
    $("#threats").classList.toggle("hidden", !th.checked);
    if (th.checked) fetchThreats(); else { S.threatGhost = null; renderBoard(); }
  };

  const dictCall = async (action) => {
    const word = $("#dword").value.trim();
    if (!word) return;
    try {
      if (action === "check") {
        const r = await api("GET", `/api/dict/check?word=${encodeURIComponent(word)}&mode=${S.game.dict_mode}`);
        $("#dres").innerHTML = r.valid ? `<span class="okc">${esc(r.word)} finns</span>` : `<span class="error">${esc(r.word)} finns inte</span>`;
      } else {
        const r = await api("POST", `/api/dict/${action}`, { word, mode: S.game.dict_mode });
        $("#dres").textContent = action === "add" ? `${r.word} tillagt` : `${r.word} borttaget`;
        await refreshPreview();
        S.threats = null; S.threatKey = null;
        loadPoints();
        if (S.sim) toast("Ordlistan har ändrats – simulera igen för uppdaterat resultat");
      }
    } catch (e) { fail(e); }
  };
  $("#dcheck").onclick = () => dictCall("check");
  $("#dadd").onclick = () => dictCall("add");
  $("#drem").onclick = () => dictCall("remove");
}

async function playWord() {
  if (!S.sel || !S.preview) return;
  const p = S.preview;
  const bad = p.words.some(w => !w.valid) || p.warnings.length;
  if (bad && !confirm("Draget har varningar:\n" + p.warnings.join("\n") + "\n\nLägg ändå?")) return;
  try {
    const r = await api("POST", `/api/games/${S.id}/play`, { ...S.sel, word: $("#word").value.trim(), player: S.player });
    $("#word").value = "";
    S.preview = null; S.sel = null;
    clearAnalysis();
    await refreshGame(r.game);
    const extra = r.warnings.filter(w => w.startsWith("Handen"));
    toast(`${r.score} p` + (extra.length ? " – " + extra.join("; ") : ""));

  } catch (e) { fail(e); }
}

// ---------- analys ----------
const moveKey = m => m.kind + "|" + (m.exchanged || "") + "|" +
  m.placements.map(p => `${p.row},${p.col},${p.letter},${p.blank ? 1 : 0}`).join(";");

const store = {
  get(k, def) { try { const v = localStorage.getItem("wf." + k); return v == null ? def : JSON.parse(v); } catch { return def; } },
  set(k, v) { try { localStorage.setItem("wf." + k, JSON.stringify(v)); } catch { } },
};

function setTab(t) {
  S.tab = t; store.set("tab", t);
  document.querySelectorAll(".tab").forEach(b => b.classList.toggle("on", b.dataset.tab === t));
  $("#tab-points").classList.toggle("hidden", t !== "points");
  $("#tab-sim").classList.toggle("hidden", t !== "sim");
  $("#tab-win").classList.toggle("hidden", t !== "win");
  if (t === "sim" && !S.estimate) fetchEstimate();
  if (t === "win") renderWin();
}

// --- Bästa ord (efter poäng), söks i bakgrunden med delresultat ---
async function loadPoints() {
  const g = S.game;
  if (S.pointsTimer) { clearTimeout(S.pointsTimer); S.pointsTimer = null; }
  if (!g.rack) { S.points = null; return renderPoints(); }
  const gid = S.id;
  try {
    const r = await api("POST", `/api/games/${gid}/search`);
    if (S.id !== gid) return;
    S.points = r; S.pointsJob = r.job;
  } catch (e) { S.points = { status: "error", error: e.message }; S.pointsJob = null; }
  renderPoints();
  if (S.points.status === "running") pollPoints();
}
const reloadPoints = debounce(loadPoints, 300);

function pollPoints() {
  S.pointsTimer = setTimeout(async () => {
    const job = S.pointsJob;
    if (!job) return;
    let r;
    try { r = await api("GET", `/api/search/${job}`); }
    catch (e) { S.pointsTimer = null; return; }
    if (S.pointsJob !== job) return;               // ny sökning har startats
    S.points = r;
    renderPoints();
    if (r.status === "running") pollPoints(); else S.pointsTimer = null;
  }, 250);
}

function wordCell(m) {
  if (m.kind === "pass") return "Pass";
  if (m.kind === "exchange") return `Byt <span class="mono">${esc(m.exchanged)}</span>`;
  return `<span class="mono w">${esc(m.word)}</span> <span class="where">${pos(m.row, m.col, m.horizontal)}</span>`;
}

function renderPoints() {
  const el = $("#points"), st = $("#pstatus");
  if (!el) return;
  const a = S.points, show = $("#showpoints").checked;
  el.classList.toggle("hidden", !show);
  if (!S.game.rack) { st.innerHTML = `<span class="muted">Fyll i din hand så letar programmet efter dina bästa ord.</span>`; el.innerHTML = ""; return; }
  if (!a) { st.innerHTML = `<span class="muted">Startar sökningen…</span>`; el.innerHTML = ""; return; }
  if (a.status === "error") { st.innerHTML = `<span class="error">${esc(a.error)}</span>`; el.innerHTML = ""; return; }
  const running = a.status === "running";
  if (running) {
    st.innerHTML = a.phase === "dict" ? `<span class="spin"></span> Laddar ordlistan…`
      : `<span class="spin"></span> Hittat <b>${a.found}</b> ord än så länge, letar vidare…`;
  } else if (a.status === "done") {
    st.innerHTML = `<span class="okc">Sökning klar!</span> <span class="muted">${a.total_plays} möjliga ord${a.elapsed >= 0.5 ? ` · ${String(a.elapsed).replace(".", ",")} s` : ""}</span>`;
  } else st.innerHTML = `<span class="muted">Sökningen avbröts.</span>`;
  if (!show) { el.innerHTML = ""; return; }
  const plays = a.moves;
  if (!plays.length) {
    el.innerHTML = running ? "" : `<p class="muted">Inga lagliga ord med den här handen.</p>`;
    return;
  }
  const ck = S.chosen ? moveKey(S.chosen) : null;
  S.pointRows = plays;
  const wrap = el.querySelector(".tablewrap");
  const scroll = wrap ? wrap.scrollTop : 0;
  el.innerHTML = `
    ${(a.notes || []).map(n => `<div class="warn">${esc(n)}</div>`).join("")}
    <div class="muted small">${running ? `De ${plays.length} bästa hittills` : `De ${plays.length} bästa`}</div>
    <div class="tablewrap"><table class="moves ${running ? "live" : ""}">
      <thead><tr><th>Ord</th><th class="num">Poäng</th><th>Kvar</th></tr></thead>
      <tbody>${plays.map((m, i) => `<tr data-i="${i}" class="${moveKey(m) === ck ? "chosen" : ""}">
        <td>${wordCell(m)}</td><td class="num"><b>${m.score}</b></td><td class="mono muted">${esc(m.leave) || "–"}</td></tr>`).join("")}
      </tbody></table></div>`;
  el.querySelector(".tablewrap").scrollTop = scroll;
  el.querySelector("tbody").onclick = e => {
    const tr = e.target.closest("tr[data-i]");
    if (tr) choose(S.pointRows[+tr.dataset.i]);
  };
}

function choose(m) {
  S.chosen = S.chosen && moveKey(S.chosen) === moveKey(m) ? null : m;
  renderPoints(); renderSim(); renderEndgame(); renderBoard(); renderChosenBar();
}

// --- inställningar ---
async function loadSettings() {
  S.settings = await api("GET", "/api/settings");
  const st = S.settings;
  $("#st-opp").value = st.opponent_model;
  $("#st-plies").value = String(st.plies);
  $("#st-cand").value = st.candidates;
  // "Begränsa antal iterationer" är alltid avbockad från början (= så många som hinns).
  $("#st-limit").checked = false;
  $("#st-iter").value = "";
  $("#st-iterwrap").classList.add("hidden");
  if (st.iterations) saveSettings();
  $("#st-sort").value = st.sort;
  $("#inclex").checked = st.include_exchanges;
  $("#st-prune").checked = st.prune;
  $("#st-seed").value = st.seed;
  $("#st-workers").value = st.workers;
  renderEstimate();
}

async function saveSettings(e) {
  if (!S.settings) return;
  const st = { ...S.settings };
  st.opponent_model = $("#st-opp").value;
  st.plies = +$("#st-plies").value;
  st.candidates = Math.min(60, Math.max(1, Math.round(+$("#st-cand").value || 15)));
  st.iterations = $("#st-limit").checked ? Math.max(0, Math.round(+$("#st-iter").value || 0)) : 0;
  st.sort = $("#st-sort").value;
  st.include_exchanges = $("#inclex").checked;
  st.prune = $("#st-prune").checked;
  st.seed = Math.round(+$("#st-seed").value || 0);
  st.workers = Math.max(0, Math.round(+$("#st-workers").value || 0));
  try { S.settings = await api("PUT", "/api/settings", st); }
  catch (err) { return fail(err); }
  // Antal kandidater, byten och processer påverkar hur många iterationer som ryms.
  if (e && ["st-cand", "inclex", "st-workers"].includes(e.target.id)) { S.estimate = null; fetchEstimate(); }
  else renderEstimate();
}

// --- tidsbudget ---
async function fetchEstimate() {
  if (!S.game || !S.game.rack || S.tab !== "sim" || S.game.to_move !== "me" || S.game.game_over) return renderEstimate();
  const gid = S.id, rack = S.game.rack;
  $("#st-est").textContent = "Beräknar hur mycket som hinns med…";
  try {
    const est = await api("GET", `/api/games/${gid}/estimate`);
    if (S.id === gid && S.game.rack === rack) S.estimate = est;
  } catch (e) { S.estimate = { error: e.message }; }
  renderEstimate();
}

function renderEstimate() {
  const el = $("#st-est"), sel = $("#st-plies");
  if (!el || !sel) return;
  const est = S.estimate;
  const byPlies = {};
  if (est && est.options) for (const o of est.options) byPlies[o.plies] = o;
  for (const opt of sel.options) {
    const o = byPlies[opt.value];
    opt.disabled = !!o && !o.feasible;
    opt.textContent = pliesName(+opt.value) + (o && !o.feasible ? " (för långsamt)" : "");
  }
  const cur = S.settings ? byPlies[S.settings.plies] : null;
  $("#st-itermax").textContent = cur && cur.feasible ? `max ${cur.max_iterations}` : "";
  if (!est) { el.textContent = ""; return; }
  if (est.error) { el.innerHTML = `<span class="error">${esc(est.error)}</span>`; return; }
  const details = `${est.ply_ms} ms per drag · ${est.candidates} kandidater · ${est.workers} processer`
    + (est.kept_blanks ? ` · ${est.kept_blanks} kandidater sparar blank` : "");
  el.innerHTML = `<span title="${esc(details)}">Ca ${est.moves_left} drag kvar i matchen · högst ${est.max_seconds} s per simulering</span>`;
}

// --- simulering ---
function stopSim(forget = true) {
  if (S.simTimer) { clearTimeout(S.simTimer); S.simTimer = null; }
  if (S.sim && S.sim.status === "running") {
    api("POST", `/api/sim/${S.sim.job}/stop`).then(r => {
      if (!forget && S.sim && S.sim.job === r.job) { S.sim = { ...r, notes: S.sim.notes }; renderSim(); }
    }).catch(() => {});
  }
  if (forget) S.sim = null;
  const b = $("#simstop");
  if (b) b.classList.add("hidden");
  const s = $("#simulate");
  if (s) s.classList.remove("hidden");
}

function clearAnalysis() {
  stopSim();
  S.chosen = null; S.simNote = null; S.points = null; S.pointsJob = null; S.endgame = null;
  renderSim(); renderPoints(); renderChosenBar(); renderEndgame();
}

async function simulate() {
  if (S.game.game_over) return toast("Matchen är slut", true);
  if (S.game.to_move !== "me") return toast("Simuleringen körs när det är din tur", true);
  if (!S.game.rack) return toast("Fyll i din hand först", true);
  stopSim();
  S.simNote = null;
  const btn = $("#simulate");
  btn.disabled = true;
  try {
    S.sim = await api("POST", `/api/games/${S.id}/simulate`, {});
    S.estimate = S.sim.estimate;
    renderEstimate();
    btn.classList.add("hidden");
    $("#simstop").classList.remove("hidden");
    pollSim();
  } catch (e) {
    S.simNote = e.message;
    S.estimate = null; fetchEstimate();
  } finally { btn.disabled = false; }
  renderSim();
}

function pollSim() {
  S.simTimer = setTimeout(async () => {
    if (!S.sim) return;
    const job = S.sim.job, notes = S.sim.notes;
    let r;
    try { r = await api("GET", `/api/sim/${job}`); }
    catch (e) { S.simTimer = null; return fail(e); }
    if (!S.sim || S.sim.job !== job) return;      // ny simulering har startats
    S.sim = { ...r, notes };
    renderSim();
    if (r.status === "running" || r.status === "pending") pollSim();
    else {
      S.simTimer = null;
      $("#simstop").classList.add("hidden");
      $("#simulate").classList.remove("hidden");
      if (r.status === "error") toast("Simuleringen misslyckades: " + r.error, true);
    }
  }, 700);
}

const signed = x => (Math.round(x) > 0 ? "+" : "") + Math.round(x);
const sv = x => String(x).replace(".", ",");   // svenskt decimaltecken

function renderSim() {
  const el = $("#sim");
  if (!el) return;
  const sim = S.sim;
  if (!sim) {
    el.innerHTML = S.simNote ? `<div class="error">${esc(S.simNote)}</div>`
      : `<p class="muted">Simuleringen spelar vidare från de bästa dragen och visar vinstchansen för vart och ett.</p>`;
    return;
  }
  const ck = S.chosen ? moveKey(S.chosen) : null;
  const st = sim.settings;
  const state = { running: "pågår…", done: "klar", stopped: "stoppad", error: "fel", pending: "startar…" }[sim.status] || sim.status;
  const target = sim.target_iterations != null ? `/${sim.target_iterations}` : "";
  const details = `${sim.rollouts} rollouts (${sim.rate}/s) · ${st.opponent_model === "human" ? "mänsklig" : "perfekt"} motståndare · `
    + (st.plies === 0 ? "till slutet" : `${st.plies} drag framåt`) + ` · ${sim.elapsed} s`;
  const pruned = sim.candidates.length - sim.active;
  let extra = pruned ? ` · ${pruned} bortsorterade` : "";
  if (sim.time_limited) extra += " · tidsgräns nådd";
  const running = sim.status === "running" || sim.status === "pending";
  const pct = sim.target_iterations ? Math.min(100, 100 * sim.iterations / sim.target_iterations) : 0;
  S.simRows = sim.candidates;
  const best = sim.candidates.find(m => m.win != null && !m.pruned);
  const rows = sim.candidates.map((m, i) => {
    const tip = [m.win_se != null ? `Vinst ±${m.win_se.toFixed(1)} %` : "", m.margin_se != null ? `marginal ±${m.margin_se.toFixed(1)}` : "",
      `${m.n} spelade`, m.pruned ? "bortsorterad: klart sämre än bästa" : ""].filter(Boolean).join(" · ");
    const w = m.win != null ? m.win : null;
    return `<tr data-i="${i}" title="${esc(tip)}" class="${moveKey(m) === ck ? "chosen" : ""} ${m.pruned ? "pruned" : ""} ${m === best && !running ? "best" : ""}">
      <td>${wordCell(m)}</td><td class="num">${m.kind === "play" ? m.score : ""}</td>
      <td class="winc">${w != null ? `<div class="bar"><i style="width:${w}%"></i></div><span>${w.toFixed(0)} %</span>` : "…"}</td>
      <td class="num">${m.margin != null ? signed(m.margin) : "…"}</td></tr>`;
  }).join("");
  const wrap = el.querySelector(".tablewrap");
  const scroll = wrap ? wrap.scrollTop : 0;
  el.innerHTML = `
    <div class="simstatus" title="${esc(details)}">
      <span>Simulering ${state} · ${sim.iterations}${target} iterationer${extra}</span>
      ${running ? `<div class="progress"><i style="width:${pct}%"></i></div>` : ""}
    </div>
    ${sim.error ? `<div class="error">${esc(sim.error)}</div>` : ""}
    ${(sim.notes || []).map(n => `<div class="warn">${esc(n)}</div>`).join("")}
    <div class="tablewrap"><table class="moves">
      <thead><tr><th>Drag</th><th class="num">Poäng</th><th>Vinstchans</th><th class="num" title="Genomsnittlig poängskillnad vid simuleringens slut">Marginal</th></tr></thead>
      <tbody>${rows}</tbody></table></div>
    <div class="muted small">Håll muspekaren över en rad för felmarginal.</div>`;
  el.querySelector(".tablewrap").scrollTop = scroll;
  el.querySelector("tbody").onclick = e => {
    const tr = e.target.closest("tr[data-i]");
    if (tr) choose(S.simRows[+tr.dataset.i]);
  };
}

function renderChosenBar() {
  const m = S.chosen, bar = $("#chosenbar");
  if (!bar) return;
  bar.classList.toggle("hidden", !m);
  if (!m) { bar.innerHTML = ""; return; }
  const label = m.kind === "play" ? `${m.word} – ${m.score} p` : m.kind === "pass" ? "Pass" : `Byt ${m.exchanged}`;
  if (S.game.to_move !== "me") {
    bar.innerHTML = `<b>${esc(label)}</b> <span class="muted">– väntar på ${esc(S.game.opponent ? S.game.opponent + "s" : "motståndarens")} drag</span>`;
    return;
  }
  bar.innerHTML = `<b class="mono">${esc(label)}</b><span class="grow"></span>
    <button class="primary small" id="dochosen">Lägg draget</button><button class="small" id="unchoose" title="Avmarkera">×</button>`;
  $("#unchoose").onclick = () => choose(m);
  $("#dochosen").onclick = async () => {
    try {
      let g;
      if (m.kind === "play") {
        const r = await api("POST", `/api/games/${S.id}/play`,
          { row: m.row, col: m.col, horizontal: m.horizontal, word: m.word, player: "me" });
        g = r.game; toast(`${r.score} p – fyll i nya brickor i handen`);
      } else if (m.kind === "pass") {
        g = await api("POST", `/api/games/${S.id}/pass`, { player: "me" });
      } else {
        g = await api("POST", `/api/games/${S.id}/exchange`, { player: "me", tiles: m.exchanged });
        toast("Byte registrerat – fyll i dina nya brickor");
      }
      S.sel = null; S.preview = null;
      clearAnalysis();
      await refreshGame(g);
      $("#rack").focus();
    } catch (e) { fail(e); }
  };
}

// --- exakt slutspel (påsen tom) ---
const endgameReady = () => {
  const g = S.game;
  return !!(g && g.opponent_rack && g.opponent_rack.known && g.to_move === "me" && !g.game_over && g.rack);
};

function marginText(x) {
  return x > 0 ? `<span class="okc">Vinst med ${x}</span>` : x < 0 ? `<span class="error">Förlust med ${-x}</span>` : "Oavgjort";
}

function lineText(line, first) {
  const name = p => p === "me" ? "du" : (S.game.opponent ? esc(S.game.opponent) : "motståndaren");
  if (!line.length) return first.kind === "pass" ? "matchen är slut (pass i rad)." : "du går ut och matchen är slut.";
  return line.map(x => `${name(x.player)}: ${x.kind === "pass" ? "pass" : `<b class="mono">${esc(x.word)}</b> ${x.score} p`}`).join(" → ");
}

function renderEndgame() {
  const box = $("#endgame");
  if (!box) return;
  const ready = endgameReady();
  box.classList.toggle("hidden", !ready);
  $("#simwrap").classList.toggle("hidden", ready);
  document.querySelector('.tab[data-tab="sim"]').textContent = ready ? "Slutspel" : "Simulering";
  if (!ready) return;
  const e = S.endgame, o = S.game.opponent_rack;
  const who = S.game.opponent ? esc(S.game.opponent) + "s" : "motståndarens";
  const intro = `<div class="small">Påsen är tom, så ${who} brickor är kända: <b class="mono">${esc(o.rack)}</b>.
    Slutspelet kan räknas ut exakt – båda spelar perfekt till slutet.</div>`;
  if (!e) {
    box.innerHTML = `${intro}<div class="row" style="margin-top:6px"><button class="primary" id="egrun">Räkna ut slutspelet</button></div>`;
    $("#egrun").onclick = runEndgame;
    return;
  }
  if (e.running) {
    box.innerHTML = `${intro}<div class="small" style="margin-top:6px"><span class="spin"></span> Räknar ut slutspelet… ${e.t} s (högst ${e.max} s)</div>`;
    return;
  }
  if (e.error) {
    box.innerHTML = `${intro}<div class="error">${esc(e.error)}</div><button id="egrun">Försök igen</button>`;
    $("#egrun").onclick = runEndgame;
    return;
  }
  const ck = S.chosen ? moveKey(S.chosen) : null;
  S.egRows = e.moves;
  const status = e.exact
    ? `<span class="okc">Exakt lösning</span> <span class="muted">· ${String(e.seconds).replace(".", ",")} s</span>`
    : `<span class="warn">Inte helt löst på ${e.max_seconds} s</span> <span class="muted">– bästa bedömning när ${e.depth} drag framåt räknats igenom</span>`;
  const shown = S.chosen && e.moves.find(m => moveKey(m) === ck) || e.moves[0];
  box.innerHTML = `<div class="small">${status}</div>
    <div class="tablewrap"><table class="moves">
      <thead><tr><th>Drag</th><th class="num">Poäng</th><th title="Ställningen när matchen är slut, om båda spelar perfekt">Slutresultat</th></tr></thead>
      <tbody>${e.moves.map((m, i) => `<tr data-i="${i}" class="${moveKey(m) === ck ? "chosen" : ""} ${i === 0 && !m.upper_bound ? "best" : ""} ${m.upper_bound ? "pruned" : ""}">
        <td>${m.kind === "pass" ? "Pass" : wordCell(m)}</td><td class="num">${m.kind === "play" ? m.score : ""}</td>
        <td>${m.upper_bound ? `<span class="muted" title="Högst ${m.final_margin >= 0 ? "+" : ""}${m.final_margin}">sämre</span>` : marginText(m.final_margin)}</td></tr>`).join("")}
      </tbody></table></div>
    ${shown && !shown.upper_bound ? `<div class="egline small"><b>${shown.kind === "pass" ? "Pass" : esc(shown.word)}</b>${shown.line.length ? ", sedan: " : " – "}${lineText(shown.line, shown)}</div>` : ""}`;
  box.querySelector("tbody").onclick = ev => {
    const tr = ev.target.closest("tr[data-i]");
    if (tr) choose(S.egRows[+tr.dataset.i]);
  };
}

async function runEndgame() {
  const gid = S.id;
  const started = performance.now();
  S.endgame = { running: true, t: 0, max: CFG.endgame_seconds || 30 };
  const tick = setInterval(() => {
    if (!S.endgame || !S.endgame.running) return clearInterval(tick);
    S.endgame.t = Math.round((performance.now() - started) / 1000); renderEndgame();
  }, 1000);
  renderEndgame();
  try {
    const r = await api("POST", `/api/games/${gid}/endgame`);
    if (S.id === gid && S.endgame && S.endgame.running) S.endgame = r;
  } catch (err) {
    if (S.id === gid && S.endgame && S.endgame.running) S.endgame = { error: err.message };
  }
  clearInterval(tick);
  renderEndgame();
}

// --- Vinstchans: hela partier från ställningen just nu ---
function renderWin() {
  const box = $("#winbox");
  if (!box) return;
  const w = S.win, g = S.game;
  const turn = g.to_move === "me" ? "din" : (g.opponent ? esc(g.opponent) + "s" : "motståndarens");
  if (!S.winGames) S.winGames = CFG.winchance_games || 500;
  if (!S.winMargin) S.winMargin = CFG.winchance_margin || 3;
  const intro = `<p class="muted small">Spelar hela partier härifrån till slutet, där både du och motståndaren spelar perfekt.
    Motståndarens brickor och påsen slumpas ur de osedda brickorna. Det är ${turn} tur.</p>`;
  // Saknas något som behövs: säg vad, i stället för att låta knappen ge ett fel.
  const missing = g.game_over ? "Matchen är slut, så det finns ingen vinstchans att räkna ut."
    : !g.rack ? "Fyll i dina brickor under ”Min hand” för att kunna beräkna vinstchansen."
    : g.tile_status.error ? "Brickorna stämmer inte: " + g.tile_status.error : "";
  if (!w || (w.error && !w.job)) {
    const problem = missing || (w && w.error ? "Kunde inte beräkna vinstchansen: " + w.error : "");
    box.innerHTML = `${intro}${problem ? `<div class="problem">${esc(problem)}</div>` : ""}
      <div class="row">${gamesField()}<button class="primary" id="wcrun" ${missing ? "disabled" : ""}>${w && w.error && !missing ? "Försök igen" : "Beräkna vinstchans"}</button></div>`;
    if (!missing) $("#wcrun").onclick = startWin;
    bindGamesField();
    return;
  }
  const running = w.status === "running" || w.status === "pending";
  const pct = w.target ? Math.min(100, 100 * w.n / w.target) : 0;
  const state = running ? "Simulering pågår…" : w.stopped_early ? "Klar i förtid" : w.status === "stopped" ? "Avbruten" : w.status === "error" ? "Fel" : "Klar";
  const result = w.win != null ? `
    <div class="winres">
      <div class="winbig ${w.win >= 50 ? "okc" : "error"}">${sv(w.win.toFixed(1))} %</div>
      <div class="small">vinstchans${w.win_ci != null ? ` <span class="muted" title="95 % säkerhet">(±${sv(w.win_ci.toFixed(1))})</span>` : ""}</div>
      <div class="bar big"><i style="width:${w.win}%"></i></div>
      <div class="muted small">${w.wins} vinster · ${w.losses} förluster${w.ties ? ` · ${w.ties} oavgjorda` : ""} ·
        slutmarginal i snitt ${w.margin > 0 ? "+" : ""}${Math.round(w.margin)}</div>
    </div>` : "";
  const note = w.stopped_early
    ? `<div class="okc small">Stabilt efter ${w.n} av ${w.target} partier – vinstchansen ligger inom ±${sv(w.margin_target)} procentenheter med 95 % säkerhet.</div>`
    : w.status === "stopped" && w.n
    ? `<div class="warn small">Avbruten efter ${w.n} av ${w.target} partier – vinstchansen bygger på dessa ${w.n}.</div>`
    : w.status === "stopped" ? `<div class="muted small">Avbruten innan något parti hann bli klart.</div>` : "";
  box.innerHTML = `${intro}
    <div class="simstatus">
      <span>${state} · ${w.n}/${w.target} partier · ${sv(w.elapsed)} s</span>
      ${running ? `<div class="progress"><i style="width:${pct}%"></i></div>` : ""}
    </div>
    ${w.error ? `<div class="error">${esc(w.error)}</div>` : ""}
    ${result}${note}
    <div class="row" style="margin-top:8px">${running
      ? `<button id="wcstop">Avbryt</button>`
      : `${gamesField()}<button class="primary" id="wcrun">Beräkna igen</button>`}</div>`;
  if (running) $("#wcstop").onclick = () => stopWin(false);
  else { $("#wcrun").onclick = startWin; bindGamesField(); }
}

// Antal partier: 500 från början (config), går att ändra; gäller tills sidan laddas om.
function gamesField() {
  const m = sv(CFG.winchance_margin || 3), min = CFG.winchance_min_games || 100;
  return `<label title="Fler partier ger säkrare resultat men tar längre tid">Antal partier
    <input type="number" id="wcgames" class="score" min="1" max="100000" value="${S.winGames}"></label>
    <label title="Slutar när vinstchansen med 95 % säkerhet ligger inom ±${m} procentenheter. Tidigast efter ${min} partier, kontroll var 25:e parti. Jämna matcher brukar behöva alla partier.">
    <input type="checkbox" id="wcearly" ${S.winEarly ? "checked" : ""}> Stoppa när resultatet är stabilt</label>
    <span id="wcmarginwrap" class="${S.winEarly ? "" : "hidden"}">
      <label title="Vinstchansen ska med 95 % sannolikhet ligga inom ± så här många procentenheter">inom ±
        <input type="number" id="wcmargin" class="score" min="0.1" max="50" step="0.1" value="${S.winMargin}"> procentenheter</label></span>`;
}

function bindGamesField() {
  const e = $("#wcearly");
  if (e) e.onchange = () => { S.winEarly = e.checked; $("#wcmarginwrap").classList.toggle("hidden", !e.checked); };
  const mg = $("#wcmargin");
  if (mg) mg.onchange = () => {
    const v = Math.round(+String(mg.value).replace(",", ".") * 10) / 10;
    S.winMargin = v >= 0.1 ? Math.min(50, v) : (CFG.winchance_margin || 3);
    mg.value = S.winMargin;
  };
  const f = $("#wcgames");
  if (!f) return;
  f.onchange = () => {
    const n = Math.round(+f.value);
    S.winGames = n >= 1 ? Math.min(100000, n) : (CFG.winchance_games || 500);
    f.value = S.winGames;
  };
}

async function startWin() {
  const f = $("#wcgames");
  if (f) f.onchange();                       // ta med nyss inskrivna värden
  const mg = $("#wcmargin");
  if (mg) mg.onchange();
  stopWin(true);
  const gid = S.id;
  try {
    S.win = await api("POST", `/api/games/${gid}/winchance`, { games: S.winGames, early_stop: !!S.winEarly, margin: S.winMargin });
    renderWin();
    pollWin();
  } catch (e) { S.win = { error: e.message }; renderWin(); }
}

function pollWin() {
  S.winTimer = setTimeout(async () => {
    const job = S.win && S.win.job;
    if (!job) return;
    let r;
    try { r = await api("GET", `/api/winchance/${job}`); }
    catch (e) { S.winTimer = null; return; }
    if (!S.win || S.win.job !== job) return;
    S.win = r;
    renderWin();
    if (r.status === "running" || r.status === "pending") pollWin(); else S.winTimer = null;
  }, 500);
}

function stopWin(forget = false) {
  if (S.winTimer) { clearTimeout(S.winTimer); S.winTimer = null; }
  const w = S.win;
  if (w && w.job && (w.status === "running" || w.status === "pending")) {
    api("POST", `/api/winchance/${w.job}/stop`).then(r => {
      if (!forget && S.win && S.win.job === r.job) { S.win = r; renderWin(); pollWin(); }
    }).catch(() => {});
  }
  if (forget) { S.win = null; renderWin(); }
}

// --- motståndarens bästa svar ---
function myGhost() {
  if (S.chosen && S.chosen.kind === "play") return S.chosen.placements;
  if (S.preview) return S.preview.placements;
  return [];
}

async function fetchThreats() {
  const box = $("#threats");
  if (!box || !$("#showthreats").checked) return;
  const pl = myGhost().map(p => ({ row: p.row, col: p.col, letter: p.letter, blank: !!p.blank }));
  const key = JSON.stringify([S.game.tiles.length, S.game.rack, pl]);
  if (S.threatKey === key && S.threats) return renderThreats();
  S.threatKey = key;
  box.innerHTML = `<span class="muted">Räknar ut motståndarens bästa svar…</span>`;
  try {
    const r = await api("POST", `/api/games/${S.id}/threats`, { placements: pl });
    if (S.threatKey !== key) return;
    S.threats = r;
  } catch (e) {
    if (S.threatKey !== key) return;
    S.threats = { error: e.message };
  }
  renderThreats();
}
const updateThreats = debounce(fetchThreats, 350);

function renderThreats() {
  const box = $("#threats"), t = S.threats;
  if (!box || !t) return;
  if (t.error) { box.innerHTML = `<span class="error">${esc(t.error)}</span>`; return; }
  const name = S.game.opponent ? esc(S.game.opponent) : null;
  const head = t.my_score != null
    ? `Efter ditt drag (${t.my_score} p) får ${name || "motståndaren"} fler poäng i sitt svar i <b>${sv(t.p_beats_me)} %</b> av fallen · bästa svaret ger i snitt ${sv(t.avg_best)} p`
    : `${name ? name + "s" : "Motståndarens"} bästa drag ger i snitt ${sv(t.avg_best)} p`;
  S.threatRows = t.moves;
  box.innerHTML = `<div class="small">${head}</div>
    ${t.moves.length ? `<table class="moves threat-table"><thead><tr><th>Ord</th><th class="num">Poäng</th><th class="num" title="Chans att motståndaren har brickorna">Chans</th></tr></thead>
    <tbody>${t.moves.map((m, i) => `<tr data-i="${i}"><td>${wordCell({ ...m, kind: "play" })}</td>
      <td class="num"><b>${m.score}</b></td><td class="num">${m.probability < 1 ? "<1" : m.probability.toFixed(0)} %</td></tr>`).join("")}</tbody></table>`
      : `<div class="muted">Inga svar med minst ${t.min_prob} % chans hittades.</div>`}
    <div class="muted small">${t.bag_empty ? "Påsen är tom – motståndarens hand är känd." : "Chans = sannolikheten att motståndaren har brickorna (av de osedda). Peka på en rad för att se den på brädet."}</div>`;
  const tb = box.querySelector("tbody");
  if (!tb) return;
  const show = tr => { S.threatGhost = tr ? S.threatRows[+tr.dataset.i].placements : null; renderBoard(); };
  tb.onmouseover = e => show(e.target.closest("tr[data-i]"));
  tb.onmouseleave = () => show(null);
  tb.onclick = e => {   // på mobilen: tryck för att visa/dölja
    const tr = e.target.closest("tr[data-i]");
    const pl = tr ? S.threatRows[+tr.dataset.i].placements : null;
    S.threatGhost = S.threatGhost === pl ? null : pl; renderBoard();
  };
}

// ---------- routing ----------
async function route() {
  closeMenu();
  try {
    if (!CFG) CFG = await api("GET", "/api/config");
    const h = location.hash || "#/";
    if (h.startsWith("#/game/")) await viewGame(decodeURIComponent(h.slice(7)));
    else if (h === "#/new") viewNew();
    else await viewHome();
  } catch (e) {
    app.innerHTML = `<div class="panel error">${esc(e.message)}</div>`;
  }
}
window.addEventListener("hashchange", route);
route();
