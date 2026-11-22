// Follow the Fake: built-in UI. A thin client of the HTTP API (ftf/api.py): every number and sentence comes from it.
// Materials go only to this API; landing pages are never opened.
"use strict";

const API = "/api";
const LEVELS = [
  ["page", "duplikaty", "Ta sama strona wystawiona ponownie, np. na innej domenie."],
  ["campaign", "kampania", "Ta sama kampania: wspólne identyfikatory kampanii, landingu albo te same pliki i treść."],
  ["operator", "operator", "To samo konto operatora: piksel, konto reklamowe, właściciel w trackerze."],
  ["tooling", "narzędzia", "Ten sam kit lub platforma. Słabszy związek: tego samego narzędzia używa wielu oszustów."],
];
const LEVEL_PL = Object.fromEntries(LEVELS.map(([k, pl]) => [k, pl]));
const STATUS_PL = { pending: "czeka", running: "w toku", done: "gotowe", skipped: "pominięte", failed: "błąd" };
const CONF = { high: [3, "wysoka"], medium: [2, "średnia"], low: [1, "niska"] };
const STAGE = {
  ingest: ["Wczytanie", "Folder dzielony na materiały: HTML, HAR, zrzuty, wideo."],
  extract: ["Ekstrakcja cech", "Z każdego materiału: identyfikatory, treść, obrazy, pliki strony."],
  enrich: ["Wzbogacenie", "Rejestracja domen, cechy kitu, filtr wspólnej infrastruktury."],
  link: ["Porównanie par", "Każda para ważona dowodami na czterech poziomach."],
  group: ["Grupowanie", "Grupy ze stałymi identyfikatorami kampanii."],
  report: ["Raport", "Wyjaśnienie każdej grupy i każdego połączenia."],
};
const LINK_STATUS = {
  linked: ["Połączone", "linked"],
  cut_by_guard: ["Przecięte przez zabezpieczenie", "conflict"],
  veto: ["Weto", "veto"],
  conflict: ["Dowody przeciw przeważają", "conflict"],
  below_threshold: ["Poniżej progu", "none"],
  corroboration_only: ["Tylko dowody potwierdzające", "none"],
  common_only: ["Tylko wartości powszechne", "none"],
  no_evidence: ["Brak wspólnych śladów", "none"],
};
const KIND = {
  decisive: "rozstrzygający", primary: "główny", corroboration: "potwierdzający", cap: "limit potwierdzeń",
  bonus: "premia za różnorodność", conflict: "przeciw", corroboration_unused: "potwierdzający, niewliczony",
};
const DECISION = { attach: "Pasuje do kampanii", ambiguous: "Niejednoznaczne", new: "Nowa, nieznana kampania" };
const DECISION_SHORT = { attach: "dołącz", ambiguous: "niejednoznaczne", new: "nowa" };
// group colours: never the evidence red (--thread) or the evidence-against blue (--against)
const PALETTE = ["#0f7c80", "#a86a00", "#6b3fa0", "#2d7a46", "#b3541e", "#9b3d72", "#5b7f1f", "#4b5a6a", "#7a5c3e", "#3f8f9f", "#c08a1e", "#7d4e9e"];

const S = { run: null, runData: null, level: "campaign", cy: null, poll: null, health: null, labels: null,
  groupColor: {}, items: {}, lastAssign: null, discoverJob: null, sel: null };

// ------------------------------------------------------------ helpers
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const nf = (x, d = 2) => typeof x === "number" ? x.toLocaleString("pl-PL", { maximumFractionDigits: d, minimumFractionDigits: Number.isInteger(x) ? 0 : Math.min(d, 2) }) : (x ?? "–");
const day = (iso) => iso ? new Date(iso).toLocaleDateString("pl-PL", { day: "numeric", month: "short", year: "numeric" }) : "–";
const plural = (n, one, few, many) => {
  const m10 = n % 10, m100 = n % 100;
  return `${n} ${n === 1 ? one : (m10 >= 2 && m10 <= 4 && !(m100 >= 12 && m100 <= 14)) ? few : many}`;
};
const famLabel = (f) => S.labels?.families?.[f]?.label || String(f).replaceAll("_", " ");
const enc = encodeURIComponent;

async function get(path) {
  const r = await fetch(API + path);
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || `${r.status} ${r.statusText}`);
  return r.json();
}
async function post(path, body) {
  const opts = body instanceof FormData ? { method: "POST", body }
    : { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) };
  const r = await fetch(API + path, opts);
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(typeof j.detail === "string" ? j.detail : `${r.status} ${r.statusText}`);
  return j;
}
let toastT;
function toast(msg, bad = false) {
  const t = $("toast");
  t.textContent = msg; t.className = "toast" + (bad ? " bad" : ""); t.hidden = false;
  clearTimeout(toastT); toastT = setTimeout(() => { t.hidden = true; }, bad ? 7000 : 3500);
}
const fail = (where) => (err) => { console.error(err); toast(`${where}: ${err.message}`, true); };

// ------------------------------------------------------------ views (hash routing)
function showView() {
  const v = (location.hash || "#kampanie").slice(1);
  const name = ["kampanie", "przebieg", "nowy", "biblioteka"].includes(v) ? v : "kampanie";
  document.querySelectorAll(".view").forEach((el) => { el.hidden = el.id !== `v-${name}`; });
  document.querySelectorAll(".views a").forEach((a) => a.classList.toggle("on", a.dataset.view === name));
  if (name === "kampanie" && S.cy) { S.cy.resize(); }
}
window.addEventListener("hashchange", showView);

// ------------------------------------------------------------ runs
async function loadRuns(selectId) {
  const runs = await get("/runs");
  const sel = $("runSelect");
  sel.innerHTML = runs.map((r) => {
    const src = (r.source || "").split("/").filter(Boolean).pop() || "";
    return `<option value="${esc(r.id)}">${esc(r.id.slice(0, 15).replace("T", " "))}  ${esc(src)}</option>`;
  }).join("") || `<option value="">brak przebiegów</option>`;
  const id = selectId || localStorage.getItem("ftf.run") || runs[0]?.id;
  const pick = runs.find((r) => r.id === id) ? id : runs[0]?.id;
  if (pick) { sel.value = pick; await openRun(pick); }
  else renderFlow(null);
}

async function openRun(id) {
  clearInterval(S.poll);
  S.run = id; S.sel = null;
  try { localStorage.setItem("ftf.run", id); } catch (_) { /* private mode */ }
  await refreshRun(true);
  if (S.runData && !["done", "failed"].includes(S.runData.status)) S.poll = setInterval(() => refreshRun(false), 1500);
}

async function refreshRun(first) {
  if (!S.run) return;
  const run = await get(`/runs/${S.run}`);
  const was = S.runData?.status;
  S.runData = run;
  const st = $("runStatus");
  st.textContent = STATUS_PL[run.status] || run.status;
  st.className = `status ${run.status}`;
  renderFlow(run);
  if (run.status === "done" && (first || was !== "done")) {
    clearInterval(S.poll);
    await loadItems();
    await renderResults();
  } else if (run.status === "failed") {
    clearInterval(S.poll);
    resetBoard("Przebieg zakończył się błędem. Szczegóły w widoku „Przebieg analizy”.");
  } else if (run.status !== "done") {
    resetBoard("Analiza trwa. Postęp widać w widoku „Przebieg analizy”, a wyniki pojawią się tu same.");
  }
}

async function loadItems() {
  S.items = {};
  try { (await get(`/runs/${S.run}/items`)).forEach((it) => { S.items[it.id] = it; }); } catch (_) { /* optional */ }
}

function resetBoard(msg) {
  $("groupList").innerHTML = "";
  $("levelSummary").textContent = "";
  if (S.cy) { S.cy.destroy(); S.cy = null; }
  $("inspector").innerHTML = `<div class="empty"><h2>Brak wyników</h2><p>${esc(msg)}</p></div>`;
}

// ------------------------------------------------------------ data flow view
const OUT_PL = {
  items: "materiały", files_by_kind: "pliki", items_without_page: "bez strony HTML", records: "rekordy cech",
  records_with_errors: "z błędami", feature_types: "typy cech", values: "wartości", most_common_feature_types: "najczęstsze cechy",
  common_limit: "próg powszechności", background_values: "wartości tła (pomijane)", items_with_registration_date: "z datą rejestracji domeny",
  items_with_registrar: "z rejestratorem", not_scored_types: "typy niewliczane", lines: "linie raportu", explained: "wyjaśnione",
  pairs_with_evidence: "pary z dowodami", linked: "połączone", blocked_by_conflict: "zablokowane", cut_by_guard: "przecięte", groups: "grupy",
};
const outPl = (k) => OUT_PL[k] || k.replaceAll("_", " ");
function stageOutputs(s) {
  const rows = [];
  for (const [k, v] of Object.entries(s.outputs || {})) {
    if (v && typeof v === "object" && !Array.isArray(v)) {
      if (LEVEL_PL[k]) {
        const n = v.groups ?? v.linked;
        rows.push([`${LEVEL_PL[k]}: ${v.groups != null ? "grupy" : "połączone"}`, typeof n === "number" ? n : Object.values(v).filter((x) => typeof x === "number").join(" / ")]);
      } else {
        if (k === "most_common_feature_types" || k === "explained") continue;
        for (const [a, b] of Object.entries(v).slice(0, 5)) if (typeof b !== "object" && b) rows.push([`${outPl(k)}: ${a}`, b]);
      }
    } else if (!Array.isArray(v)) rows.push([outPl(k), v]);
  }
  return rows.slice(0, 8);
}
function renderFlow(run) {
  if (!run) { $("flow").innerHTML = ""; $("runMeta").textContent = "Brak przebiegów. Uruchom analizę powyżej."; return; }
  const src = run.params?.data || run.params?.features || "";
  $("runMeta").innerHTML = `Przebieg <code>${esc(run.id)}</code> na <code>${esc(src)}</code>: ${esc(STATUS_PL[run.status] || run.status)}.`;
  $("flow").innerHTML = run.stages.map((s) => {
    const [name, what] = STAGE[s.name] || [s.name, s.title];
    const outs = stageOutputs(s);
    const arts = (s.artifacts || []).filter((a) => !a.endsWith("/"));
    return `<li class="${esc(s.status)}">
      <h3>${esc(name)}</h3>
      <p class="secs">${s.status === "done" && s.seconds != null ? `${nf(s.seconds, 1)} s` : esc(STATUS_PL[s.status] || s.status)}</p>
      <p class="what">${esc(what)}</p>
      ${outs.length ? `<dl>${outs.map(([k, v]) => `<dt title="${esc(k)}">${esc(k)}</dt><dd>${esc(nf(v))}</dd>`).join("")}</dl>` : ""}
      ${s.error ? `<p class="err">${esc(s.error)}</p>` : ""}
      ${arts.length ? `<div class="arts">${arts.map((a) => `<a href="${API}/runs/${enc(run.id)}/artifacts/${esc(a)}" target="_blank" rel="noopener" title="${esc(a)}">${esc(a)}</a>`).join("")}</div>` : ""}
    </li>`;
  }).join("");
}

async function startRun(body) {
  try {
    const r = await post("/runs", body);
    toast("Analiza uruchomiona.");
    location.hash = "#przebieg";
    await loadRuns(r.id);
  } catch (err) { toast(`Nie udało się uruchomić analizy: ${err.message}`, true); }
}
$("startForm").onsubmit = (e) => {
  e.preventDefault();
  const data = $("dataPath").value.trim();
  if (!data) { toast("Podaj folder z materiałami.", true); $("dataPath").focus(); return; }
  startRun({ data, no_video: $("noVideo").checked });
};
$("exampleBtn").onclick = () => startRun({ data: S.health.examples, no_video: $("noVideo").checked, keep_registry: false });
$("runSelect").onchange = (e) => openRun(e.target.value).catch(fail("Przebieg"));

// ------------------------------------------------------------ campaigns: level switch, list, graph
function renderTabs() {
  $("levelTabs").innerHTML = LEVELS.map(([k, pl]) =>
    `<button type="button" role="tab" data-level="${k}" aria-selected="${k === S.level}">${pl}</button>`).join("");
  $("levelHint").textContent = LEVELS.find(([k]) => k === S.level)[2];
  $("levelTabs").querySelectorAll("button").forEach((b) => b.onclick = () => {
    S.level = b.dataset.level; S.sel = null;
    renderResults().catch(fail("Wyniki"));
    if (S.lastAssign) renderAssign(S.lastAssign);
  });
}

async function renderResults() {
  renderTabs();
  if (!S.run || S.runData?.status !== "done") return;
  const [camps, graph] = await Promise.all([
    get(`/runs/${S.run}/campaigns?level=${S.level}`),
    get(`/runs/${S.run}/graph?level=${S.level}`),
  ]);
  S.groupColor = {};
  camps.groups.forEach((g, i) => { S.groupColor[g.id] = PALETTE[i % PALETTE.length]; });
  const inGroups = camps.groups.reduce((a, g) => a + g.size, 0);
  $("levelSummary").innerHTML = `<b>${plural(camps.groups.length, "grupa", "grupy", "grup")}</b> z ${plural(inGroups, "materiału", "materiałów", "materiałów")}, ${camps.unlinked.length} osobno`;
  $("groupList").innerHTML = (camps.groups.length ? "" : `<p class="hint">Na tym poziomie nic się nie łączy.</p>`) +
    camps.groups.map((g) => {
      const [bars, cpl] = CONF[g.confidence] || [0, g.confidence];
      const rep = g.members.find((m) => m.id === g.representative) || g.members[0];
      const domains = [...new Set(g.members.map((m) => m.domain).filter(Boolean))];
      return `<button type="button" class="gcard" data-group="${esc(g.id)}" style="--g:${S.groupColor[g.id]}">
        ${g.thumbnail ? `<img class="rep" src="${esc(g.thumbnail)}" alt="" loading="lazy">` : ""}
        <span class="gh"><span class="gid">${esc(g.id)}</span><span class="gsize">${plural(g.size, "materiał", "materiały", "materiałów")}</span>
          <span class="conf c${bars}" title="pewność ${esc(cpl)}"><i></i><i></i><i></i><span>${esc(cpl)}</span></span></span>
        <span class="gtitle">${esc(rep?.title || "")}</span>
        <span class="gdomains" title="${esc(domains.join(", "))}">${esc(domains.join(", ") || "brak domeny")}</span>
      </button>`;
    }).join("") +
    (camps.unlinked.length ? `<p class="solo-h">Bez grupy (${camps.unlinked.length})</p>` + camps.unlinked.map((m) =>
      `<button type="button" class="solo" data-item="${esc(m.id)}"><span class="mono">${esc(m.id)}</span> ${esc(m.domain || "")}</button>`).join("") : "");
  $("groupList").querySelectorAll("[data-group]").forEach((el) => el.onclick = () => explainGroup(el.dataset.group).catch(fail("Grupa")));
  $("groupList").querySelectorAll("[data-item]").forEach((el) => el.onclick = () => explainItem(el.dataset.item).catch(fail("Materiał")));
  drawGraph(graph);
  if (!S.sel) {
    $("inspector").innerHTML = `<div class="empty"><h2>Dlaczego te materiały są razem?</h2>
      <p>Kliknij grupę po lewej, materiał w grafie albo linię między dwoma materiałami. Tu pojawi się wyjaśnienie: jakie wspólne ślady je łączą, ile każdy waży i co przemawia przeciw.</p></div>`;
  }
}

function nodeTitle(id) { return S.items[id]?.title || ""; }
function drawGraph(g) {
  if (S.cy) S.cy.destroy();
  const maxW = Math.max(1, ...g.edges.map((e) => e.weight));
  const els = [
    ...g.nodes.map((n) => ({ data: { id: n.id, label: n.id, domain: n.domain || "", title: n.label || "", group: n.group || "",
      color: n.group ? S.groupColor[n.group] || "#4b5a6a" : "#ffffff", border: n.group ? S.groupColor[n.group] || "#4b5a6a" : "#9aa3ad" } })),
    ...g.edges.map((e, i) => ({ data: { id: `e${i}`, source: e.source, target: e.target, weight: e.weight,
      w: 1.2 + 6 * Math.sqrt(e.weight / maxW), fams: e.families || [] } })),
  ];
  S.cy = cytoscape({
    container: $("graph"), elements: els, minZoom: 0.3, maxZoom: 2.5,
    layout: { name: "cose", animate: false, nodeRepulsion: 12000, idealEdgeLength: 80, gravity: 0.4, padding: 36, randomize: false },
    style: [
      { selector: "node", style: {
        "background-color": "data(color)", "border-width": 2, "border-color": "data(border)", width: 20, height: 20,
        label: "data(label)", "font-family": "Plex Mono, monospace", "font-size": 10, color: "#3b4652",
        "text-valign": "bottom", "text-margin-y": 4, "text-background-color": "#ffffff", "text-background-opacity": 0.85,
        "text-background-padding": 1 } },
      { selector: "edge", style: { width: "data(w)", "line-color": "#3b4652", opacity: 0.55, "curve-style": "bezier" } },
      { selector: "node:selected, node.hl", style: { "border-width": 4, "border-color": "#16202b", width: 20, height: 20, color: "#16202b" } },
      { selector: "edge:selected, edge.hl", style: { "line-color": "#c8102e", opacity: 1 } },
      { selector: ".dim", style: { opacity: 0.18 } },
    ],
  });
  // few nodes: cose fits them at maximum zoom, which makes labels huge
  if (S.cy.zoom() > 1.3) { S.cy.zoom(1.3); S.cy.center(); }
  const tip = $("tip");
  const showTip = (ev, html) => {
    const p = ev.renderedPosition || ev.target.renderedMidpoint?.() || { x: 0, y: 0 };
    tip.innerHTML = html; tip.hidden = false;
    tip.style.left = `${Math.min(p.x + 14, $("graph").clientWidth - 310)}px`; tip.style.top = `${p.y + 14}px`;
  };
  S.cy.on("mouseover", "node", (ev) => { const d = ev.target.data();
    showTip(ev, `<b class="mono">${esc(d.id)}</b> ${esc(d.domain)}<br>${esc(d.title || nodeTitle(d.id))}${d.group ? `<br>grupa ${esc(d.group)}` : ""}`); });
  S.cy.on("mouseover", "edge", (ev) => { const d = ev.target.data();
    showTip(ev, `<b>${esc(d.source)} i ${esc(d.target)}</b>: waga ${nf(d.weight)}<br>${d.fams.slice(0, 4).map((f) => esc(famLabel(f))).join("<br>")}<br><span class="mono">kliknij, żeby zobaczyć dlaczego</span>`); });
  S.cy.on("mouseout", () => { tip.hidden = true; });
  S.cy.on("tap", "node", (ev) => explainItem(ev.target.id()).catch(fail("Materiał")));
  S.cy.on("tap", "edge", (ev) => explainLink(ev.target.data("source"), ev.target.data("target")).catch(fail("Połączenie")));
  S.cy.on("tap", (ev) => { if (ev.target === S.cy) highlight([]); });
}
$("fitBtn").onclick = () => { if (!S.cy) return; S.cy.fit(undefined, 36); if (S.cy.zoom() > 1.3) { S.cy.zoom(1.3); S.cy.center(); } };

function highlight(ids, pair) {
  if (!S.cy) return;
  S.cy.elements().removeClass("hl dim").unselect();
  if (!ids.length) return;
  const set = new Set(ids);
  const nodes = S.cy.nodes().filter((n) => set.has(n.id()));
  const edges = pair ? S.cy.edges().filter((e) => set.has(e.data("source")) && set.has(e.data("target"))) : nodes.edgesWith(nodes);
  S.cy.elements().addClass("dim");
  nodes.union(edges).removeClass("dim").addClass("hl");
  if (!pair) nodes.closedNeighborhood().removeClass("dim");
}
function markCard(groupId) {
  document.querySelectorAll(".gcard").forEach((c) => c.classList.toggle("on", c.dataset.group === groupId));
}
function loadingInspector(what) { $("inspector").innerHTML = `<p class="loading">${esc(what)}</p>`; }

// ------------------------------------------------------------ explanations
function ledger(steps, threshold, weight) {
  threshold = Number(threshold) || 0;
  if (!steps?.length) return "";
  let pos = 0, lo = 0, hi = threshold || 0;
  const bars = steps.map((s) => {
    const d = Number(s.delta) || 0, counted = s.kind !== "corroboration_unused";
    const start = pos, end = pos + d;
    if (counted) pos = end;
    lo = Math.min(lo, start, end); hi = Math.max(hi, start, end);
    return { s, start: Math.min(start, end), end: Math.max(start, end), d };
  });
  hi = Math.max(hi, weight || 0) * 1.06;
  const x = (v) => (100 * (v - lo)) / ((hi - lo) || 1);
  const thr = `<div class="lg-thr" style="left:${x(threshold)}%"></div>`;
  const kinds = [...new Set(steps.map((s) => s.kind))];
  return `<div class="ledger">
    <div class="lg-scale">${Math.abs(x(threshold) - x(0)) > 25 ? `<span style="left:${x(0)}%">0</span>` : ""}<span class="thr" style="left:${x(threshold)}%">próg ${nf(threshold)}</span></div>
    ${bars.map(({ s, start, end, d }) => `<div class="lg-row">
      <span class="lbl" title="${esc(s.label || s.family)}">${s.veto ? "<b>weto:</b> " : ""}${esc(s.label || famLabel(s.family))}${s.kind !== "primary" ? ` <em>${esc(KIND[s.kind] || s.kind)}</em>` : ""}</span>
      <div class="lg-track">${thr}<div class="lg-bar k-${esc(s.kind)}" style="left:${x(start)}%;width:${Math.max(0.6, x(end) - x(start))}%"></div></div>
      <span class="val">${d > 0 ? "+" : ""}${nf(d)}</span></div>`).join("")}
    <div class="lg-row total"><span class="lbl">${steps.some((s) => s.veto) ? "Razem, ale weto zeruje wagę" : "Razem"}</span>
      <div class="lg-track">${thr}<div class="lg-bar k-total" style="left:${x(Math.min(0, pos))}%;width:${Math.max(0.6, x(Math.max(0, pos)) - x(Math.min(0, pos)))}%"></div></div>
      <span class="val">${nf(pos)}</span></div>
    <div class="lg-keys">${kinds.map((k) => `<span><i class="k-${esc(k)}"></i>${esc(KIND[k] || k)}</span>`).join("")}</div>
  </div>`;
}

function evList(parts, cls = "") {
  if (!parts?.length) return "";
  return `<ul class="ev ${cls}">${parts.map((p) => {
    const vals = (p.values || []).slice(0, 3).map((v) => v.text || v.value).filter(Boolean);
    return `<li>${p.contribution ? `<span class="w">+${nf(p.contribution)}</span>` : p.conflict ? `<span class="w">−${nf(p.conflict)}</span>` : ""}
      <span class="txt">${esc(p.label || famLabel(p.family))}</span>${p.veto ? `<span class="tag">weto</span>` : ""}${p.sufficient_alone ? `<span class="tag">wystarcza sam</span>` : ""}
      <div class="vals">${esc(p.text && !vals.length ? p.text : vals.join("; "))}</div></li>`;
  }).join("")}</ul>`;
}
function commonList(items) {
  if (!items?.length) return "";
  return `<p class="sec">Wspólne, ale zbyt powszechne <small>(nie liczą się)</small></p><ul class="ev struck">${items.slice(0, 8).map((c) =>
    `<li><span class="txt">${esc(c.text || c.value)}</span><div class="vals">${esc(c.rarity || "")}</div></li>`).join("")}</ul>`;
}
function matBox(id) {
  const it = S.items[id] || {};
  return `<button type="button" class="mat link" data-item="${esc(id)}"><b>${esc(id)}</b><span>${esc(it.domain || "")}</span><span>${esc(it.title || "")}</span></button>`;
}

function renderLink(l, compact = false) {
  const [word, cls] = LINK_STATUS[l.status] || [l.linked ? "Połączone" : "Brak połączenia", l.linked ? "linked" : "none"];
  const lv = l.other_levels ? `<p class="sec">Ta sama para na innych poziomach <small>(waga; próg ${nf(l.threshold)})</small></p>
    <div class="levels-mini">${LEVELS.map(([k, pl]) => { const w = l.other_levels[k];
      return `<div class="${k === l.level ? "on" : ""} ${w != null && w >= l.threshold ? "pass" : ""}">${esc(pl)}<b>${w == null ? "–" : nf(w)}</b></div>`; }).join("")}</div>` : "";
  return `${compact ? "" : `<p class="kicker">Połączenie na poziomie „${esc(LEVEL_PL[l.level] || l.level)}”</p>`}
    <div class="verdict ${cls}"><h2>${esc(word)}</h2>${l.linked ? `<span class="strength">siła: ${esc(l.strength)}</span>` : ""}</div>
    ${compact ? "" : `<div class="pair">${matBox(l.a)}<span class="join ${l.linked ? "" : "cut"}"></span>${matBox(l.b)}</div>`}
    <p class="sentence">${esc(l.sentence)}</p>
    ${l.missing ? `<p class="missing">${esc(l.missing)}</p>` : ""}
    <p class="sec">Jak sumuje się waga <small>(${nf(l.weight)} przy progu ${nf(l.threshold)})</small></p>
    ${ledger(l.waterfall, l.threshold, l.weight)}
    ${l.decisive?.length ? `<p class="sec">Rozstrzygające <small>(bez nich nie ma połączenia)</small></p>${evList(l.decisive)}` : ""}
    ${l.supporting?.length ? `<p class="sec">Wspólne ślady</p>${evList(l.supporting.filter((p) => p.tier !== "corroboration" || p.contribution))}` : ""}
    ${l.against?.length ? `<p class="sec">Przeciw</p>${evList(l.against, "against")}` : ""}
    ${commonList(l.ignored_common)}
    ${compact ? "" : lv}`;
}

async function explainLink(a, b) {
  S.sel = { kind: "link", a, b };
  loadingInspector("Liczę wyjaśnienie połączenia…");
  highlight([a, b], true);
  const l = await get(`/runs/${S.run}/explain/link?a=${enc(a)}&b=${enc(b)}&level=${S.level}`);
  $("inspector").innerHTML = renderLink(l);
  bindInspector($("inspector"));
}

async function explainGroup(id) {
  S.sel = { kind: "group", id };
  markCard(id);
  loadingInspector("Wczytuję grupę…");
  const [g, det] = await Promise.all([
    get(`/runs/${S.run}/explain/group/${enc(id)}?level=${S.level}`),
    get(`/runs/${S.run}/campaigns/${enc(id)}?level=${S.level}`),
  ]);
  highlight(g.members);
  const [, cpl] = CONF[g.confidence] || [0, g.confidence];
  const common = (g.common || []).filter((c) => c.primary !== false).slice(0, 10);
  const corr = (g.common || []).filter((c) => c.primary === false).slice(0, 6);
  $("inspector").innerHTML = `
    <p class="kicker">Grupa na poziomie „${esc(LEVEL_PL[S.level])}”</p>
    <div class="verdict linked"><h2 style="color:${S.groupColor[id] || "inherit"}"><span class="mono" style="font-size:.85em">${esc(id)}</span></h2>
      <span class="strength">${plural(g.size, "materiał", "materiały", "materiałów")}, pewność ${esc(cpl)}</span></div>
    ${groupFacts(det)}
    ${common.length ? `<p class="sec">Co je łączy</p><ul class="ev">${common.map((c) =>
      `<li><span class="w">${c.members} z ${c.size}</span><span class="txt">${esc(c.text || c.value)}</span><div class="vals">${esc(c.label || "")}; ${esc(c.rarity || "")}</div></li>`).join("")}</ul>` : ""}
    ${corr.length ? `<p class="sec">Potwierdza</p><ul class="ev corr">${corr.map((c) =>
      `<li><span class="w">${c.members} z ${c.size}</span><span class="txt">${esc(c.text || c.value)}</span><div class="vals">${esc(c.rarity || "")}</div></li>`).join("")}</ul>` : ""}
    ${commonList(g.ignored_common)}
    ${g.spanning_links?.length ? `<p class="sec">Połączenia w grupie <small>(kliknij, żeby rozpisać)</small></p>` +
      g.spanning_links.map((l) => `<button type="button" class="linkrow" data-a="${esc(l.a)}" data-b="${esc(l.b)}"><span class="w">${nf(l.weight)}</span><span class="mono">${esc(l.a)}</span> i <span class="mono">${esc(l.b)}</span>: ${esc(l.strength)}</button>`).join("") : ""}
    ${g.nearest_other ? `<p class="sec">Najbliżej spoza grupy</p><p class="sentence" style="font-size:14px">${esc(g.nearest_other.sentence)}</p>
      <button type="button" class="ghost small" data-a="${esc(g.nearest_other.member)}" data-b="${esc(g.nearest_other.item)}">Dlaczego nie w grupie?</button>` : ""}
    ${thumbs(det.members)}`;
  bindInspector($("inspector"));
}

function groupFacts(det) {
  const t = det.timeline || {};
  const reg = t.first_registered ? day(t.first_registered) + (t.last_registered && day(t.last_registered) !== day(t.first_registered) ? ` do ${day(t.last_registered)}` : "") : "brak danych";
  const seen = t.first_seen ? day(t.first_seen) + (t.last_seen && day(t.last_seen) !== day(t.first_seen) ? ` do ${day(t.last_seen)}` : "") : "brak danych";
  return `<div class="facts">
    <div>Materiał reprezentatywny<b><button type="button" class="link mono" data-item="${esc(det.representative)}">${esc(det.representative || "–")}</button></b>najsilniej związany z resztą</div>
    <div>Najsłabsze połączenie<b>${det.weakest_link != null ? nf(det.weakest_link) : "–"}</b>krawędź, która pękłaby pierwsza</div>
    <div>Widziane<b>${seen}</b>przechwycenia materiałów</div>
    <div>Rejestracja domen<b>${reg}</b>z RDAP</div>
  </div>${timeline(det.members || [])}`;
}
function timeline(members) {
  const ts = members.flatMap((m) => [m.first_seen, m.last_seen, m.registered]).filter(Boolean).map((v) => Date.parse(v));
  if (!ts.length) return "";
  const lo = Math.min(...ts), hi = Math.max(...ts), span = (hi - lo) || 1;
  const x = (iso) => (100 * (Date.parse(iso) - lo)) / span;
  const rows = members.filter((m) => m.first_seen || m.registered).map((m) => `<div class="tl-row">
    <span title="${esc(m.id)}">${esc(m.domain || m.id)}</span><div class="tl-track">
    ${m.first_seen ? `<div class="tl-seen" style="left:${x(m.first_seen)}%;width:${Math.max(0.8, x(m.last_seen || m.first_seen) - x(m.first_seen))}%" title="widziane ${day(m.first_seen)} do ${day(m.last_seen)}"></div>` : ""}
    ${m.registered ? `<div class="tl-reg" style="left:${x(m.registered)}%" title="rejestracja domeny ${day(m.registered)}"></div>` : ""}
    </div></div>`).join("");
  return `<p class="sec">Oś czasu <small>(pasek: przechwycenia, romb: rejestracja domeny)</small></p>
    <div class="tl">${rows}</div><div class="tl-axis"><span>${day(new Date(lo).toISOString())}</span><span>${day(new Date(hi).toISOString())}</span></div>`;
}
function thumbs(members) {
  const imgs = (members || []).flatMap((m) => (m.media || []).slice(0, 3).map((u) => [m, u]));
  if (!imgs.length) return "";
  return `<p class="sec">Zrzuty i kreacje</p><div class="thumbs">${imgs.slice(0, 24).map(([m, u]) =>
    `<img src="${esc(u)}" alt="materiał ${esc(m.id || m.item || "")}" loading="lazy" title="${esc(m.id || m.item || "")}">`).join("")}</div>`;
}

async function explainItem(id) {
  S.sel = { kind: "item", id };
  markCard(null);
  loadingInspector("Wczytuję materiał…");
  const [it, trace] = await Promise.all([
    get(`/runs/${S.run}/explain/item/${enc(id)}?level=${S.level}`),
    get(`/runs/${S.run}/items/${enc(id)}`).catch(() => null),
  ]);
  highlight([id]);
  if (S.cy) { const n = S.cy.getElementById(id); n.select(); }
  const meta = S.items[id] || {};
  const feats = trace?.["2_features"]?.features || {};
  const nTypes = Object.keys(feats).length, nVals = Object.values(feats).reduce((a, v) => a + v.length, 0);
  const groupsByLevel = trace?.["4_5_links_and_groups"];
  $("inspector").innerHTML = `
    <p class="kicker">Materiał</p>
    <div class="verdict none"><h2 class="mono" style="font-size:22px">${esc(id)}</h2>${it.group ? `<span class="strength">w grupie <button type="button" class="link mono" data-group="${esc(it.group)}">${esc(it.group)}</button></span>` : `<span class="strength">bez grupy</span>`}</div>
    <p class="hint" style="margin:-4px 0 12px"><span class="mono">${esc(meta.domain || "")}</span> ${esc(meta.title || "")}</p>
    <p class="sentence">${esc(it.sentence)}</p>
    ${(it.nearest || []).length ? `<p class="sec">Najbliższe materiały <small>(kliknij, żeby rozpisać)</small></p>` + it.nearest.map((n) =>
      `<button type="button" class="linkrow" data-a="${esc(id)}" data-b="${esc(n.item)}"><span class="w">${n.raw_weight != null ? nf(n.raw_weight) : ""}</span><span class="mono">${esc(n.item)}</span>${n.group ? ` (${esc(n.group)})` : ""}: ${esc((LINK_STATUS[n.status] || [n.status])[0])}</button>`).join("") : ""}
    ${thumbs(meta.media ? [{ id, media: meta.media }] : [])}
    <details class="trace"><summary>Ślad materiału przez etapy</summary><dl>
      <dt>Wejście</dt><dd class="mono">${esc(JSON.stringify(trace?.["1_input"] ?? {}))}</dd>
      <dt>Cechy</dt><dd>${plural(nTypes, "typ", "typy", "typów")}, ${plural(nVals, "wartość", "wartości", "wartości")}${trace?.["2_features"]?.errors?.length ? `; błędy: ${esc(trace["2_features"].errors.join("; "))}` : ""}</dd>
      <dt>Wzbogacenie</dt><dd>${esc(Object.entries(trace?.["3_enrichment"]?.values_by_family || {}).map(([k, v]) => `${famLabel(k)}: ${v}`).join("; ") || "–")}</dd>
      <dt>Grupy</dt><dd>${groupsByLevel ? LEVELS.map(([k, pl]) => { const g = groupsByLevel[k]?.group; return `${pl}: ${g ? `${esc(g.id)} (${g.size})` : "brak"}`; }).join("; ") : "–"}</dd>
    </dl></details>`;
  bindInspector($("inspector"));
}

function bindInspector(root) {
  root.querySelectorAll("[data-a]").forEach((el) => el.onclick = () => explainLink(el.dataset.a, el.dataset.b).catch(fail("Połączenie")));
  root.querySelectorAll("[data-item]").forEach((el) => el.onclick = (ev) => { ev.preventDefault(); location.hash = "#kampanie"; explainItem(el.dataset.item).catch(fail("Materiał")); });
  root.querySelectorAll("[data-group]").forEach((el) => el.onclick = () => explainGroup(el.dataset.group).catch(fail("Grupa")));
  root.querySelectorAll(".thumbs img").forEach((img) => img.onclick = () => { $("lightbox").querySelector("img").src = img.src; $("lightbox").hidden = false; });
}
$("lightbox").onclick = () => { $("lightbox").hidden = true; };
document.addEventListener("keydown", (e) => { if (e.key === "Escape") $("lightbox").hidden = true; });

// ------------------------------------------------------------ new material
const picked = () => [...$("files").files, ...$("folder").files, ...(S.dropped || [])];
function showPicked() {
  const f = picked();
  $("fileList").innerHTML = f.slice(0, 40).map((x) => `<li>${esc(x.webkitRelativePath || x.name)}</li>`).join("") + (f.length > 40 ? `<li>i ${f.length - 40} więcej</li>` : "");
}
$("files").onchange = showPicked;
$("folder").onchange = showPicked;
const drop = $("drop");
drop.ondragover = (e) => { e.preventDefault(); drop.classList.add("over"); };
drop.ondragleave = () => drop.classList.remove("over");
drop.ondrop = (e) => { e.preventDefault(); drop.classList.remove("over"); S.dropped = [...(S.dropped || []), ...e.dataTransfer.files]; showPicked(); };

$("assignForm").onsubmit = async (e) => {
  e.preventDefault();
  const files = picked(), urls = $("urls").value.trim();
  if (!S.run || S.runData?.status !== "done") { toast("Najpierw wybierz zakończony przebieg (u góry).", true); return; }
  if (!files.length && !urls) { toast("Wpisz adres lub nazwę albo wybierz pliki.", true); return; }
  const fd = new FormData();
  files.forEach((f) => fd.append("files", f, f.webkitRelativePath || f.name));
  if (urls) fd.append("urls", urls);
  $("assignBtn").disabled = true;
  $("assignOut").innerHTML = `<p class="loading">Wyciągam cechy i porównuję z kampaniami przebiegu ${esc(S.run)}…</p>`;
  try {
    const r = await post(`/runs/${S.run}/assign?no_video=${$("noVideo").checked}&separate=${$("separate").checked}`, fd);
    S.lastAssign = r;
    renderAssign(r);
  } catch (err) {
    $("assignOut").innerHTML = `<div class="result"><p class="decision" style="color:var(--thread)">Nie udało się sprawdzić</p><p>${esc(err.message)}</p></div>`;
  } finally { $("assignBtn").disabled = false; }
};

function renderAssign(r) {
  const title = (id) => r.items.find((i) => i.item === id)?.extracted_from || id;
  const props = (r.batch_groups?.[S.level] || []).map((g) => `<div class="result proposal">
      <p class="decision ${g.decision === "new_campaign" ? "new" : "attach"}">${g.decision === "new_campaign"
        ? "Proponowana nowa kampania" : `Nowe materiały łączą się ze sobą i z ${esc(g.known_groups.join(", "))}`}</p>
      <div class="chips">${g.members.map((m) => `<span class="chip mono">${esc(title(m))}</span>`).join("")}</div>
      <p class="hint" style="margin-top:8px">Pewność ${esc((CONF[g.confidence] || [0, g.confidence])[1])}, najsłabsze połączenie ${nf(g.weakest_link)}, reprezentatywny: <span class="mono">${esc(title(g.representative))}</span>.
        Ślady: ${g.families.map((f) => esc(famLabel(f))).join(", ")}.</p>
      ${g.links.slice(0, 3).map((l) => `<details><summary>${esc(l.sentence)}</summary><div>${renderLink(l, true)}</div></details>`).join("")}
    </div>`).join("");
  const items = r.items.map((it) => {
    const x = it.levels[S.level] || {}, e = x.explanation || {};
    const via = it.input === "url" ? "adres, nie otwierany" : it.input === "name" ? "nazwa produktu" : "plik";
    return `<div class="result">
      <div class="rh"><span class="src">${esc(it.extracted_from)}</span><span class="via">${esc(via)}, ${plural(it.feature_types.length, "typ cech", "typy cech", "typów cech")}</span></div>
      <p class="decision ${esc(x.decision)}">${x.decision === "attach" && !x.group_id && x.matched_item
        ? `Pasuje do materiału <span class="mono">${esc(x.matched_item)}</span>`
        : `${esc(DECISION[x.decision] || x.decision || "")}${x.group_id ? ` <span class="mono">${esc(x.group_id)}</span>` : ""}`}</p>
      <div class="lvlrow">${LEVELS.map(([k, pl]) => { const y = it.levels[k]; return y ? `<span class="${esc(y.decision)}">${esc(pl)}: ${esc(DECISION_SHORT[y.decision] || y.decision)}${y.group_id ? ` ${esc(y.group_id)}` : ""}</span>` : ""; }).join("")}</div>
      ${it.media?.length ? `<div class="thumbs">${it.media.slice(0, 4).map((u) => `<img src="${esc(u)}" alt="" loading="lazy">`).join("")}</div>` : ""}
      <p class="sentence" style="margin:10px 0 0">${esc(e.sentence || "")}</p>
      ${e.best_link ? `<details><summary>Rozpisz najlepsze połączenie</summary><div>${renderLink(e.best_link, true)}</div></details>` : ""}
    </div>`;
  }).join("");
  $("assignOut").innerHTML = (props ? `<p class="outhead">Nowe materiały między sobą <small>(poziom: ${esc(LEVEL_PL[S.level])})</small></p>${props}` : "") +
    `<p class="outhead">Każdy materiał wobec znanych kampanii <small>(poziom: ${esc(LEVEL_PL[S.level])}; zmienisz go w widoku „Kampanie”)</small></p>${items}`;
  bindInspector($("assignOut"));
}

// ------------------------------------------------------------ ad library discovery
$("discoverForm").onsubmit = async (e) => {
  e.preventDefault();
  const keywords = $("keywords").value.split(",").map((s) => s.trim()).filter(Boolean);
  if (!keywords.length) { toast("Podaj co najmniej jedno słowo kluczowe.", true); return; }
  try {
    const j = await post("/discover", { keywords, days: +$("days").value, max_total: +$("maxAds").value, no_video: $("noVideo").checked });
    S.discoverJob = j;
    $("discoverLog").hidden = false; $("discoverRunBtn").disabled = true; $("discoverBtn").disabled = true;
    $("discoverState").innerHTML = `<span class="loading">Szukam reklam</span>`;
    const t = setInterval(async () => {
      try {
        const s = await get(`/discover/${j.id}`);
        $("discoverLog").textContent = s.log_tail || "start…";
        $("discoverLog").scrollTop = 1e9;
        if (s.status !== "running") {
          clearInterval(t); $("discoverBtn").disabled = false;
          $("discoverRunBtn").disabled = s.status !== "done";
          $("discoverState").textContent = s.status === "done" ? "Gotowe. Znalezione reklamy można teraz przeanalizować." : `Wyszukiwanie zakończone: ${STATUS_PL[s.status] || s.status}.`;
        }
      } catch (err) { clearInterval(t); $("discoverBtn").disabled = false; fail("Biblioteka reklam")(err); }
    }, 2000);
  } catch (err) { fail("Biblioteka reklam")(err); }
};
$("discoverRunBtn").onclick = () => startRun({ features: S.discoverJob.features, keep_registry: true });

// ------------------------------------------------------------ start
(async () => {
  showView();
  renderTabs();
  try {
    [S.health, S.labels] = await Promise.all([get("/health"), get("/labels").catch(() => null)]);
    await loadRuns();
  } catch (err) {
    resetBoard(`Brak połączenia z API: ${err.message}`);
  }
})();
