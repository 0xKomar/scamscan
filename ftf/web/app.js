// Follow the Fake: built-in UI. A thin client of the HTTP API (ftf/api.py): every number and sentence comes from it.
// Materials go only to this API; landing pages are never opened.
"use strict";

const API = "/api";
// from the strictest link to the loosest: [key, short name, filter title, one-line meaning, strictness 4..1]
const LEVELS = [
  ["page", "kopie", "Kopie tej samej strony", "Ta sama reklama lub strona, np. pod inną domeną.", 4],
  ["campaign", "kampania", "Ta sama kampania", "Ten sam identyfikator kampanii, oferta lub treść.", 3],
  ["operator", "operator", "Ten sam operator", "To samo konto: piksel lub konto reklamowe.", 2],
  ["tooling", "narzędzie", "To samo narzędzie", "Ten sam szablon strony.", 1],
];
const STRICT_PL = { 4: "związek bardzo ścisły", 3: "związek ścisły", 2: "związek średni", 1: "związek luźny" };
const LEVEL_PL = Object.fromEntries(LEVELS.map(([k, pl]) => [k, pl]));
const STATUS_PL = { pending: "czeka", running: "w toku", done: "gotowe", skipped: "pominięte", failed: "błąd" };
const CONF_PL = { high: "pewność wysoka", medium: "pewność średnia", low: "pewność niska" };
const STAGE = {
  ingest: ["Wczytanie", "Folder dzielony na materiały: HTML, HAR, zrzuty, wideo."],
  extract: ["Ekstrakcja cech", "Z każdego materiału: identyfikatory, treść, obrazy, pliki strony."],
  enrich: ["Wzbogacenie", "Rejestracja domen, cechy kitu, filtr wspólnej infrastruktury."],
  link: ["Porównanie par", "Każda para ważona dowodami na czterech poziomach."],
  group: ["Grupowanie", "Grupy ze stałymi identyfikatorami kampanii."],
  report: ["Raport", "Wyjaśnienie każdej grupy i każdego połączenia."],
};
const OUT_PL = {
  items: "materiały", files_by_kind: "pliki", items_without_page: "bez strony HTML", records: "rekordy cech",
  records_with_errors: "z błędami", feature_types: "typy cech", values: "wartości", common_limit: "próg powszechności",
  background_values: "wartości tła (pomijane)", items_with_registration_date: "z datą rejestracji domeny",
  items_with_registrar: "z rejestratorem", not_scored_types: "typy niewliczane", lines: "linie raportu", reason: "powód",
};
const LINK_STATUS = {
  linked: ["Połączone", "linked"], cut_by_guard: ["Przecięte przez zabezpieczenie", "conflict"], veto: ["Weto", "veto"],
  conflict: ["Dowody przeciw przeważają", "conflict"], below_threshold: ["Poniżej progu", "none"],
  corroboration_only: ["Tylko dowody potwierdzające", "none"], common_only: ["Tylko wartości powszechne", "none"],
  no_evidence: ["Brak wspólnych śladów", "none"],
};
const KIND = {
  decisive: "rozstrzygający", primary: "główny", corroboration: "potwierdzający", cap: "limit potwierdzeń",
  bonus: "premia za różnorodność", conflict: "przeciw", corroboration_unused: "potwierdzający, niewliczony",
};
const DECISION = { attach: "Pasuje do kampanii", ambiguous: "Niejednoznaczne", new: "Nowa, nieznana kampania" };
const DECISION_SHORT = { attach: "dołącz", ambiguous: "niejednoznaczne", new: "nowa" };
// group colours in graphs; the evidence blue and the veto red stay reserved
const PALETTE = ["#2f6ee3", "#c27a1a", "#7b4fc9", "#23874f", "#d0587e", "#0f8a94", "#8a6a2f", "#4f5d75", "#b4508f", "#5f8f1f", "#c4572a", "#3d8fd6"];

const S = { run: null, runData: null, runs: [], level: "campaign", health: null, labels: null, camps: {}, items: {},
  lastAssign: null, discoverJob: null, poll: null, cy: null, dropped: [] };

// ------------------------------------------------------------ helpers
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const enc = encodeURIComponent;
const nf = (x, d = 2) => typeof x === "number" ? x.toLocaleString("pl-PL", { maximumFractionDigits: d }) : (x ?? "–");
const day = (iso) => iso ? new Date(iso).toLocaleDateString("pl-PL", { day: "numeric", month: "short" }) : "–";
const dayY = (iso) => iso ? new Date(iso).toLocaleDateString("pl-PL", { day: "numeric", month: "short", year: "numeric" }) : "–";
const plural = (n, one, few, many) => {
  const m10 = n % 10, m100 = n % 100;
  return `${n.toLocaleString("pl-PL")} ${n === 1 ? one : (m10 >= 2 && m10 <= 4 && !(m100 >= 12 && m100 <= 14)) ? few : many}`;
};
const famLabel = (f) => S.labels?.families?.[f]?.label || String(f || "").replaceAll("_", " ");
const isMeta = () => /discover|features/.test(S.runData?.params?.features || "") || Object.keys(S.items).some((k) => k.startsWith("fb_"));
const noun = (n) => isMeta() ? plural(n, "reklama", "reklamy", "reklam") : plural(n, "materiał", "materiały", "materiałów");
const nounIn = (n) => `${n.toLocaleString("pl-PL")} ${n === 1 ? (isMeta() ? "reklamie" : "materiale") : (isMeta() ? "reklamach" : "materiałach")}`;
// a readable name for a material: its domain, else the advertiser before ":" in the title, else the id
const shortName = (id) => {
  const it = S.items[id] || {};
  if (it.domain) return it.domain;
  const who = (it.title || "").split(":")[0].trim();
  return who && who.length <= 40 ? who : id;
};
const thumb = (u, w = 480) => u ? `${u}${u.includes("?") ? "&" : "?"}w=${w}` : "";
const itemMedia = (id) => S.items[id]?.media?.[0] || `${API}/runs/${enc(S.run)}/media?item=${enc(id)}&n=0`;
const img = (src, alt = "", cls = "") => `<img ${cls ? `class="${cls}"` : ""} src="${esc(src)}" alt="${esc(alt)}" loading="lazy" onerror="this.replaceWith(Object.assign(document.createElement('div'),{className:'ph'}))">`;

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
const loading = (msg) => `<div class="wrap"><p class="loading">${esc(msg)}</p></div>`;

// ------------------------------------------------------------ runs
async function loadRuns() {
  S.runs = await get("/runs");
  let saved = null;
  try { saved = localStorage.getItem("ftf.run"); } catch (_) { /* private mode */ }
  // default: the richest finished data set, not the bundled examples
  const real = latestPerSource().filter((r) => r.status === "done" && !/tests\/fixtures/.test(r.source || ""))
    .sort((a, b) => (b.campaigns?.groups || 0) - (a.campaigns?.groups || 0))[0];
  const pick = S.runs.find((r) => r.id === saved)?.id || real?.id || S.runs[0]?.id;
  if (pick) await setRun(pick);
}
// one name per data set; the picker lists the newest finished run of each set, older runs below
function runSource(r) {
  const src = r.source || "";
  if (/combined/.test(src)) return "Meta i materiały organizatora";
  if (/discover|features/.test(src)) return "Biblioteka reklam Meta";
  if (/fixtures/.test(src)) return "Dane przykładowe";
  if (/udost/.test(src)) return "Materiały organizatora";
  return src.replace(/\/$/, "").split("/").pop() || "Analiza";
}
function runLabel(r, withDate = false) {
  const n = r.campaigns?.groups;
  const when = `${dayY(r.created_at)} ${new Date(r.created_at).toLocaleTimeString("pl-PL", { hour: "2-digit", minute: "2-digit" })}`;
  const what = n != null ? `, ${plural(n, "kampania", "kampanie", "kampanii")}` : "";
  const state = r.status === "done" ? "" : r.status === "running" ? " (w toku)" : ` (${STATUS_PL[r.status] || r.status})`;
  return withDate ? `${when}: ${runSource(r)}${what}${state}` : `${runSource(r)}${what}${state}`;
}
// runs that never finished and are older than an hour were interrupted (e.g. the server restarted)
const stale = (r) => r.status === "running" && Date.now() - Date.parse(r.created_at) > 36e5;
function latestPerSource() {
  const seen = new Set(), out = [];
  for (const r of S.runs) {
    if (r.status !== "done" && !(r.status === "running" && !stale(r))) continue;
    const k = runSource(r) + (r.status === "running" ? r.id : "");
    if (!seen.has(k)) { seen.add(k); out.push(r); }
  }
  // biggest data sets first, the bundled examples last
  const ex = (r) => /fixtures/.test(r.source || "");
  return out.sort((a, b) => ex(a) - ex(b) || (b.campaigns?.groups || 0) - (a.campaigns?.groups || 0));
}
function syncRunPicker() {
  const sel = $("runPick");
  if (sel) { sel.innerHTML = runOptions(); sel.value = S.run || ""; }
}
function runOptions() {
  const main = latestPerSource(), ids = new Set(main.map((r) => r.id));
  const older = S.runs.filter((r) => !ids.has(r.id) && r.status === "done");
  const opt = (r, d) => `<option value="${esc(r.id)}" ${r.id === S.run ? "selected" : ""}>${esc(runLabel(r, d))}</option>`;
  return main.map((r) => opt(r, false)).join("") + (older.length ? `<optgroup label="Starsze analizy">${older.map((r) => opt(r, true)).join("")}</optgroup>` : "");
}
async function setRun(id) {
  clearInterval(S.poll);
  S.run = id; S.camps = {}; S.items = {};
  syncRunPicker();
  try { localStorage.setItem("ftf.run", id); } catch (_) { /* private mode */ }
  S.runData = await get(`/runs/${enc(id)}`);
  if (S.runData.status === "done") {
    try { (await get(`/runs/${enc(id)}/items`)).forEach((it) => { S.items[it.id] = it; }); } catch (_) { /* optional */ }
  } else if (S.runData.status !== "failed") {
    S.poll = setInterval(async () => {
      const r = await get(`/runs/${enc(id)}`).catch(() => null);
      if (!r || S.run !== id) return;
      S.runData = r;
      if (r.status === "done" || r.status === "failed") { clearInterval(S.poll); S.runs = await get("/runs"); await setRun(id); route(); }
      else if (currentView() === "przebieg") renderRunPage();
    }, 1500);
  }
}
async function campaigns(level = S.level) {
  if (!S.camps[level]) S.camps[level] = await get(`/runs/${enc(S.run)}/campaigns?level=${level}`);
  return S.camps[level];
}
function colorOf(groups) {
  const m = {};
  groups.forEach((g, i) => { m[g.id] = PALETTE[i % PALETTE.length]; });
  return m;
}

// ------------------------------------------------------------ router
function currentView() { return (location.hash.replace(/^#\/?/, "").split("/")[0]) || "home"; }
async function route() {
  closeSheet();
  const parts = location.hash.replace(/^#\/?/, "").split("/").map(decodeURIComponent);
  const view = parts[0] || "home";
  document.querySelectorAll(".nav a").forEach((a) => a.classList.toggle("on", a.dataset.nav === (view === "k" ? "home" : view)));
  if (S.cy) { S.cy.destroy(); S.cy = null; }
  window.scrollTo(0, 0);
  try {
    if (view === "k") return await renderCampaign(parts[1], parts.slice(2).join("/"));
    if (view === "graf") return await renderGraph();
    if (view === "sprawdz") return renderCheck();
    if (view === "biblioteka") return renderLibrary();
    if (view === "przebieg") return renderRunPage(true);
    return await renderHome();
  } catch (err) {
    $("app").innerHTML = `<div class="wrap"><div class="emptystate"><h2>Nie udało się wczytać widoku</h2><p>${esc(err.message)}</p>
      <a class="btn" href="#/przebieg">Przejdź do przebiegów</a></div></div>`;
  }
}
window.addEventListener("hashchange", route);

function noRun() {
  if (S.runData?.status === "done") return false;
  const msg = !S.run ? ["Nie ma jeszcze żadnej analizy", "Uruchom analizę folderu z materiałami albo wyszukaj reklamy w bibliotece Meta."]
    : S.runData?.status === "failed" ? ["Ta analiza zakończyła się błędem", "Szczegóły są w widoku przebiegu."]
    : ["Analiza trwa", "Wyniki pojawią się tu same, gdy przebieg się skończy."];
  $("app").innerHTML = `<div class="wrap"><div class="emptystate"><h2>${msg[0]}</h2><p>${msg[1]}</p>
    <a class="btn" href="#/przebieg">Przebieg analizy</a> <a class="btn line" href="#/biblioteka">Biblioteka reklam</a></div></div>`;
  return true;
}

// ------------------------------------------------------------ home: hero + campaign gallery
function levelCount(level) {
  const g = (S.runData?.stages || []).find((s) => s.name === "group")?.outputs?.[level];
  return g?.groups;
}
async function renderHome() {
  if (noRun()) return;
  $("app").innerHTML = loading("Wczytuję kampanie…");
  const c = await campaigns();
  const total = Object.keys(S.items).length || c.groups.reduce((a, g) => a + g.size, 0) + c.unlinked.length;
  const inGroups = c.groups.reduce((a, g) => a + g.size, 0);
  const src = runSource({ source: S.runData.params?.features || S.runData.params?.data || "" });
  const groupWord = { campaign: ["kampania", "kampanie", "kampanii"], page: ["duplikat", "duplikaty", "duplikatów"],
    operator: ["operator", "operatorów", "operatorów"], tooling: ["narzędzie", "narzędzia", "narzędzi"] }[S.level];
  const head = S.level === "operator" ? plural(c.groups.length, "operator", "operatorów", "operatorów").replace(/operatorów$/, c.groups.length % 10 >= 2 && c.groups.length % 10 <= 4 && !(c.groups.length % 100 >= 12 && c.groups.length % 100 <= 14) ? "operatorzy" : "operatorów")
    : plural(c.groups.length, ...groupWord);
  $("app").innerHTML = `<div class="wrap">
    <section class="hero">
      <div>
        <p class="src">${esc(src)}, analiza z ${esc(dayY(S.runData.created_at))}</p>
        <h1>${esc(head)}<span>w ${esc(nounIn(total))}</span></h1>
        <p class="lede">${esc(inGroups.toLocaleString("pl-PL"))} z nich należy do grup. Kliknij grupę, żeby zobaczyć dlaczego.</p>
      </div>
      <div class="constellation" aria-hidden="true">${constellation(c)}</div>
    </section>
    <div class="sechead"><div class="grow"><h2>Jak grupować</h2>
      <p>Od najściślejszego związku do najluźniejszego.</p></div></div>
    <div class="lvtiles" role="radiogroup" aria-label="Sposób grupowania">${LEVELS.map(([k, , title, desc, st]) => `
      <button type="button" role="radio" class="lvtile" data-level="${k}" aria-checked="${k === S.level}">
        <span class="lvtop"><b>${esc(title)}</b><span class="lvn">${esc(String(levelCount(k) ?? ""))}</span></span>
        <span class="lvdesc">${esc(desc)}</span>
        <span class="lvstrict" title="${esc(STRICT_PL[st])}">${[1, 2, 3, 4].map((i) => `<i class="${i <= st ? "on" : ""}"></i>`).join("")}<em>${esc(STRICT_PL[st])}</em></span>
      </button>`).join("")}</div>
    <div class="filterbar">
      <div class="pills" role="group" aria-label="Pewność">${[["", "każda pewność"], ["high", "tylko wysoka"], ["big", "co najmniej 5 " + (isMeta() ? "reklam" : "materiałów")]].map(([k, pl]) =>
        `<button type="button" data-filter="${k}" aria-pressed="${(S.filter || "") === k}">${esc(pl)}</button>`).join("")}</div>
      <input type="search" id="q" placeholder="Szukaj: domena, tytuł, numer grupy" aria-label="Szukaj grupy">
      <span class="count" id="count"></span></div>
    <div class="gallery" id="gallery"></div>
    ${c.unlinked.length ? `<details class="solos"><summary>Bez grupy <small>${esc(noun(c.unlinked.length))}, które z niczym się nie łączą</small></summary>
      <div class="sololist">${c.unlinked.map((m) => `<button type="button" data-item="${esc(m.id)}">${img(thumb(itemMedia(m.id), 96))}<span>${esc(m.title || m.id)}</span></button>`).join("")}</div></details>` : ""}
  </div>`;
  const draw = (q = "") => {
    const ql = q.trim().toLowerCase();
    const list = c.groups.filter((g) => (!S.filter || (S.filter === "high" ? g.confidence === "high" : g.size >= 5)) &&
      (!ql || g.id.toLowerCase().includes(ql) || g.members.some((m) => `${m.title} ${m.domain} ${m.id}`.toLowerCase().includes(ql))));
    $("gallery").innerHTML = list.map(campaignCard).join("") || `<p class="hint">Nic nie pasuje do tych filtrów.</p>`;
    $("count").textContent = list.length === c.groups.length ? plural(c.groups.length, "grupa", "grupy", "grup") : `${list.length} z ${c.groups.length}`;
  };
  draw();
  $("q").oninput = (e) => draw(e.target.value);
  document.querySelectorAll(".lvtile").forEach((b) => b.onclick = () => { S.level = b.dataset.level; const y = window.scrollY;
    renderHome().then(() => window.scrollTo(0, y)).catch(fail("Kampanie")); });
  document.querySelectorAll("[data-filter]").forEach((b) => b.onclick = () => { S.filter = b.dataset.filter;
    document.querySelectorAll("[data-filter]").forEach((x) => x.setAttribute("aria-pressed", String(x === b))); draw($("q").value); });
  bindCommon($("app"));
}

function campaignCard(g) {
  const rep = g.members.find((m) => m.id === g.representative) || g.members[0];
  const domains = [...new Set(g.members.map((m) => m.domain).filter(Boolean))];
  const others = g.members.filter((m) => m.id !== rep.id).slice(0, 3);
  // no image on disk: show the ad's own words instead, as a text creative
  const words = (rep.title || "").split(/:\s(.+)/s);
  const pic = g.thumbnail ? `<img src="${esc(thumb(g.thumbnail))}" alt="" loading="lazy">`
    : `<div class="textad"><span class="who">${esc(words[1] ? words[0] : domains[0] || "")}</span><span class="what">${esc(words[1] || words[0] || rep.id)}</span></div>`;
  return `<a class="ccard" href="#/k/${esc(S.level)}/${enc(g.id)}">
    <div class="pic">${pic}<span class="badge">${esc(g.id)}</span><span class="size">${g.size}</span>
      ${g.thumbnail && others.length ? `<span class="stack">${others.map((m) => img(thumb(itemMedia(m.id), 96))).join("")}</span>` : ""}</div>
    ${g.thumbnail ? `<h3>${esc(rep.title || rep.id)}</h3>` : `<div style="height:14px"></div>`}
    <div class="meta"><span class="conf ${esc(g.confidence)}">${esc(CONF_PL[g.confidence] || g.confidence)}</span>
      <span class="dom" title="${esc(domains.join(", "))}">${esc(domains.length > 1 ? `${domains[0]} i ${domains.length - 1} inne` : domains[0] || "bez domeny")}</span></div>
  </a>`;
}

// the hero picture: this run's own groups as constellations (dot = material, cluster = group)
function constellation(c) {
  const W = 600, H = 420, groups = c.groups.slice(0, 60);
  let seed = 7;
  const rnd = () => { seed = (seed * 16807) % 2147483647; return seed / 2147483647; };
  const out = [];
  const placed = [];
  groups.forEach((g, i) => {
    const r = 10 + 9 * Math.sqrt(g.size);
    let x, y, tries = 0;
    do {
      const a = i * 2.399963 + rnd() * 0.6, d = 26 * Math.sqrt(i + 1) + rnd() * 18;
      x = W / 2 + Math.cos(a) * d * 1.35; y = H / 2 + Math.sin(a) * d * 0.95; tries++;
    } while (tries < 30 && placed.some((p) => Math.hypot(p.x - x, p.y - y) < p.r + r + 6));
    placed.push({ x, y, r });
    const n = Math.min(g.size, 24);
    const pts = Array.from({ length: n }, (_, k) => {
      const a = (k / n) * Math.PI * 2 + rnd(), d = k === 0 ? 0 : r * (0.45 + 0.55 * rnd());
      return [x + Math.cos(a) * d, y + Math.sin(a) * d];
    });
    const lines = pts.slice(1).map(([px, py], k) => {
      const [qx, qy] = k % 3 === 2 ? pts[k] : pts[0];
      return `<line x1="${qx.toFixed(1)}" y1="${qy.toFixed(1)}" x2="${px.toFixed(1)}" y2="${py.toFixed(1)}"/>`;
    }).join("");
    const dots = pts.map(([px, py], k) => `<circle cx="${px.toFixed(1)}" cy="${py.toFixed(1)}" r="${k === 0 ? 4.2 : 2.6}"/>`).join("");
    out.push(`<a href="#/k/${esc(S.level)}/${enc(g.id)}" class="cl"><title>${esc(g.id)}: ${esc(noun(g.size))}</title>${lines}${dots}</a>`);
  });
  const solo = c.unlinked.slice(0, 120).map(() => `<circle cx="${(rnd() * W).toFixed(1)}" cy="${(rnd() * H).toFixed(1)}" r="1.6"/>`).join("");
  return `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="xMidYMid meet"><g class="solo">${solo}</g>${out.join("")}</svg>`;
}

// ------------------------------------------------------------ campaign page
async function renderCampaign(level, id) {
  if (noRun()) return;
  if (LEVEL_PL[level]) S.level = level;
  $("app").innerHTML = loading(`Wczytuję ${id}…`);
  const [det, g, list] = await Promise.all([
    get(`/runs/${enc(S.run)}/campaigns/${enc(id)}?level=${S.level}`),
    get(`/runs/${enc(S.run)}/explain/group/${enc(id)}?level=${S.level}`),
    campaigns(),
  ]);
  const card = list.groups.find((x) => x.id === id) || {};
  const members = det.members || [];
  members.forEach((m) => { if (m.media?.length) S.items[m.id] = { ...(S.items[m.id] || {}), media: m.media }; });
  const rep = members.find((m) => m.id === det.representative) || members[0] || {};
  const domains = [...new Set(members.map((m) => m.domain).filter(Boolean))];
  const t = det.timeline || {};
  const seen = t.first_seen ? (day(t.first_seen) === day(t.last_seen) ? dayY(t.first_seen) : `${day(t.first_seen)} – ${dayY(t.last_seen)}`) : "brak danych";
  const primary = (g.common || []).filter((x) => x.primary !== false).slice(0, 9);
  const corr = (g.common || []).filter((x) => x.primary === false).slice(0, 6);
  const shots = members.flatMap((m) => (m.media || []).slice(0, 2).map((u) => [m, u])).slice(0, 60);
  const fig = ([m, u]) => `<figure>${img(thumb(u, 360), `materiał ${m.id}`)}<figcaption>${esc(shortName(m.id))}</figcaption></figure>`;
  const links = [...(g.spanning_links || [])].sort((a, b) => b.weight - a.weight);
  const parts = g.sentence.split(". ").slice(1);
  const why = parts[0] || g.sentence, whyMore = parts.slice(1).join(". ");

  $("app").innerHTML = `<div class="wrap">
    <a class="back" href="#/">← Wszystkie ${S.level === "campaign" ? "kampanie" : "grupy"}</a>
    <header class="chead">
      <div class="tags"><span class="tag mono">${esc(id)}</span><span class="tag conf ${esc(g.confidence)}">${esc(CONF_PL[g.confidence] || g.confidence)}</span>
        <span class="tag">poziom: ${esc(LEVEL_PL[S.level])}</span></div>
      <h1>${esc(rep.title || id)}</h1>
    </header>
    <div class="stats">
      <div class="stat"><b>${esc(String(g.size))}</b><span>${esc(noun(g.size).replace(/^\S+ /, ""))} w grupie</span></div>
      <div class="stat"><b title="${esc(domains.join(", "))}">${domains.length || "0"}</b><span>${!domains.length ? "domen (same reklamy, bez strony)" : domains.length === 1 ? esc(domains[0]) : esc(plural(domains.length, "domena", "domeny", "domen").replace(/^\S+ /, ""))}</span></div>
      <div class="stat"><b>${esc(seen)}</b><span>widziane</span></div>
      <div class="stat"><b>${det.weakest_link != null ? nf(det.weakest_link) : "–"}</b><span>najsłabsze połączenie (próg 0,8)</span></div>
    </div>
    <section class="why">
      <h2>Dlaczego to jedna ${S.level === "campaign" ? "kampania" : "grupa"}</h2>
      <p class="say">${esc(why)}${why.endsWith(".") ? "" : "."}</p>
      ${whyMore ? `<details class="more"><summary>Pełne wyjaśnienie</summary><p class="say">${esc(whyMore)}</p></details>` : ""}
      ${primary.length ? `<div class="evgrid">${primary.map((x) => evTile(x)).join("")}${corr.map((x) => evTile(x, true)).join("")}</div>` : ""}
    </section>
    ${shots.length ? `<div class="sechead"><div class="grow"><h2>Kreacje</h2><p>${esc(noun(members.filter((m) => m.media?.length).length))} z obrazem. Kliknij, żeby powiększyć.</p></div></div>
      <div class="creatives" id="shots">${shots.slice(0, 12).map(fig).join("")}</div>
      ${shots.length > 12 ? `<p class="moreline"><button type="button" class="btn line sm" id="moreShots">Pokaż wszystkie kreacje (${shots.length})</button></p>` : ""}` : ""}
    <div class="sechead"><div class="grow"><h2>Jak są połączone</h2><p>Kliknij linię albo pozycję, żeby zobaczyć dowody.</p></div></div>
    <div class="two">
      <div class="card graphholder"><div class="minigraph" id="miniGraph"></div><div id="tip" class="tip" hidden></div></div>
      <div class="card"><h2>Połączenia</h2><p class="sub">${plural(links.length, "połączenie spaja", "połączenia spajają", "połączeń spaja")} grupę, od najsilniejszego.</p>
        <div class="rows" id="linkRows">${links.slice(0, 10).map(linkRow).join("")}
        ${links.length > 10 ? `<button type="button" id="moreLinks"><span class="t more">Pokaż wszystkie (${links.length})</span></button>` : ""}</div></div>
    </div>
    <div class="two" style="margin-top:20px">
      <div class="card"><h2>${esc(isMeta() ? "Reklamy" : "Materiały")}</h2>
        <div class="rows scroll">${members.map((m) => `<button type="button" data-item="${esc(m.id)}"><span class="t">${esc(m.title || m.id)}</span>
          <span class="d">${esc(m.id)}${m.domain ? `  ${esc(m.domain)}` : ""}</span><span class="w" style="font-weight:400;color:var(--muted);font-size:13px">${esc(day(m.first_seen))}</span></button>`).join("")}</div></div>
      <div class="card"><h2>Oś czasu</h2><p class="sub">Pasek: kiedy widziana. Romb: rejestracja domeny.</p><div class="scroll">${timeline(members)}</div></div>
    </div>
    ${g.nearest_other ? `<section class="card outsider"><h2>Najbliżej spoza grupy</h2><p class="say">${esc(g.nearest_other.sentence)}</p>
      <button type="button" class="btn line sm" data-a="${esc(g.nearest_other.member)}" data-b="${esc(g.nearest_other.item)}">Dlaczego nie w grupie?</button></section>` : ""}
  </div>`;
  const ms = $("moreShots");
  if (ms) ms.onclick = () => { $("shots").innerHTML = shots.map(fig).join(""); ms.remove(); bindCommon($("shots")); };
  const more = $("moreLinks");
  if (more) more.onclick = () => { $("linkRows").innerHTML = links.map(linkRow).join(""); bindCommon($("linkRows")); };
  drawMiniGraph(members, det.links || [], card.id ? colorOf(list.groups)[card.id] : PALETTE[0]);
  bindCommon($("app"));
}
function evTile(x, corr = false) {
  const share = x.size ? x.members / x.size : 0;
  return `<div class="ev ${corr ? "corr" : ""}"><div class="what">${esc(x.label || famLabel(x.family))}${corr ? ", potwierdza" : ""}</div>
    <div class="val">${esc((x.text || x.value || "").replace(/^[^„"]*?(?=„)/, "") || x.text || x.value)}</div>
    <div class="meter"><i style="width:${Math.round(100 * share)}%"></i></div>
    <div class="n">u ${x.members} z ${x.size} w grupie; ${esc(x.rarity || "")}</div></div>`;
}
function linkRow(l) {
  const ta = shortName(l.a), tb = shortName(l.b);
  return `<button type="button" data-a="${esc(l.a)}" data-b="${esc(l.b)}"><span class="t">${esc(ta)} i ${esc(tb)}</span>
    <span class="d">${esc(l.a)}  ${esc(l.b)}</span><span class="w">${nf(l.weight)}</span></button>`;
}
function timeline(members) {
  const ms = members.filter((m) => m.first_seen || m.registered).slice(0, 200);
  const ts = ms.flatMap((m) => [m.first_seen, m.last_seen, m.registered]).filter(Boolean).map((v) => Date.parse(v));
  if (!ts.length) return `<p class="hint">Brak dat dla tych materiałów.</p>`;
  const lo = Math.min(...ts), hi = Math.max(...ts), span = (hi - lo) || 1;
  const x = (iso) => (100 * (Date.parse(iso) - lo)) / span;
  return `<div class="tl">${ms.map((m) => `<div class="tl-row"><span title="${esc(m.id)}">${esc(m.domain || shortName(m.id))}</span><div class="tl-track">
    ${m.first_seen ? `<div class="tl-seen" style="left:${x(m.first_seen)}%;width:${Math.max(1, x(m.last_seen || m.first_seen) - x(m.first_seen))}%" title="widziane ${dayY(m.first_seen)} – ${dayY(m.last_seen)}"></div>` : ""}
    ${m.registered ? `<div class="tl-reg" style="left:${x(m.registered)}%" title="rejestracja domeny ${dayY(m.registered)}"></div>` : ""}
    </div></div>`).join("")}</div><div class="tl-axis"><span>${dayY(new Date(lo).toISOString())}</span><span>${dayY(new Date(hi).toISOString())}</span></div>`;
}

// ------------------------------------------------------------ graphs
const NODE_STYLE = (big) => [
  { selector: "node", style: { "background-color": "data(color)", width: big ? 14 : 18, height: big ? 14 : 18, "border-width": 2, "border-color": "#fff",
    label: big ? "" : "data(label)", "font-family": "Geist Mono, monospace", "font-size": 10, color: "#3a414b", "text-valign": "bottom", "text-margin-y": 4 } },
  { selector: "node[?solo]", style: { "background-color": "#ffffff", "border-color": "#b7bec8", "border-width": 1.5 } },
  { selector: "edge", style: { width: "data(w)", "line-color": "#b9c6da", "curve-style": "haystack", opacity: 0.9 } },
  { selector: "node:selected, node.hl", style: { "border-color": "#0e1116", "border-width": 3, label: "data(label)", "z-index": 10 } },
  { selector: "edge:selected, edge.hl", style: { "line-color": "#2f6ee3", opacity: 1 } },
  { selector: ".dim", style: { opacity: 0.15 } },
];
function bindTips(cy, container) {
  const tip = $("tip");
  if (!tip) return;
  const place = (ev, html) => {
    const p = ev.renderedPosition || ev.target.renderedMidpoint?.() || { x: 0, y: 0 };
    tip.innerHTML = html; tip.hidden = false;
    const box = container.getBoundingClientRect(), host = tip.offsetParent?.getBoundingClientRect() || box;
    tip.style.left = `${Math.min(box.left - host.left + p.x + 14, host.width - 310)}px`; tip.style.top = `${box.top - host.top + p.y + 14}px`;
  };
  cy.on("mouseover", "node", (ev) => { const d = ev.target.data();
    place(ev, `<b>${esc(d.title || d.id)}</b><br><span class="mono">${esc(d.id)}</span> ${esc(d.domain || "")}${d.group ? `<br>grupa ${esc(d.group)}` : ""}`); });
  cy.on("mouseover", "edge", (ev) => { const d = ev.target.data();
    place(ev, `Waga ${nf(d.weight)}<br>${(d.fams || []).slice(0, 4).map((f) => esc(famLabel(f))).join("<br>")}`); });
  cy.on("mouseout", () => { tip.hidden = true; });
}
function drawMiniGraph(members, links, color) {
  const ids = new Set(members.map((m) => m.id));
  const maxW = Math.max(1, ...links.map((l) => l.weight));
  S.cy = cytoscape({
    container: $("miniGraph"), minZoom: 0.3, maxZoom: 2,
    elements: [
      ...members.map((m) => ({ data: { id: m.id, label: shortName(m.id), title: m.title, domain: m.domain, color } })),
      ...links.filter((l) => ids.has(l.a) && ids.has(l.b) && l.linked !== false).map((l, i) => ({ data: { id: `e${i}`, source: l.a, target: l.b, weight: l.weight,
        w: 1.5 + 6 * Math.sqrt(l.weight / maxW), fams: (l.hits || []).filter((h) => h.contribution > 0).map((h) => h.family) } })),
    ],
    layout: { name: "cose", animate: false, nodeRepulsion: 9000, idealEdgeLength: 70, padding: 24 },
    style: NODE_STYLE(members.length > 12),
  });
  if (S.cy.zoom() > 1.4) { S.cy.zoom(1.4); S.cy.center(); }
  bindTips(S.cy, $("miniGraph"));
  S.cy.on("tap", "edge", (ev) => openLink(ev.target.data("source"), ev.target.data("target")));
  S.cy.on("tap", "node", (ev) => openItem(ev.target.id()));
}

async function renderGraph() {
  if (noRun()) return;
  $("app").innerHTML = loading("Rysuję graf…");
  const [c, gr] = await Promise.all([campaigns(), get(`/runs/${enc(S.run)}/graph?level=${S.level}`)]);
  const colors = colorOf(c.groups);
  $("app").innerHTML = `<div class="wrap">
    <div class="graphbar"><h1>Graf powiązań</h1>
      <div class="pills" role="group" aria-label="Poziom powiązania">${LEVELS.map(([k, pl]) => `<button type="button" data-level="${k}" aria-pressed="${k === S.level}">${pl}</button>`).join("")}</div>
      <p>${esc(noun(gr.nodes.length))}, ${esc(plural(gr.edges.length, "połączenie", "połączenia", "połączeń"))}. Kolor to grupa, grubość linii to waga.</p></div>
    <div class="graphcard"><div id="bigGraph"></div><div id="tip" class="tip" hidden></div>
      <div class="tools"><button type="button" class="btn line sm" id="fit">Dopasuj widok</button></div>
      <div class="legend"><span><i style="background:${PALETTE[0]}"></i>w grupie</span><span><i style="background:#fff;box-shadow:inset 0 0 0 1.5px #b7bec8"></i>bez grupy</span><span>kliknij linię: dlaczego połączone</span></div>
    </div></div>`;
  const maxW = Math.max(1, ...gr.edges.map((e) => e.weight));
  S.cy = cytoscape({
    container: $("bigGraph"), minZoom: 0.1, maxZoom: 2.5,
    elements: [
      ...gr.nodes.map((n) => ({ data: { id: n.id, label: n.domain || n.id, title: n.label, domain: n.domain, group: n.group || "",
        solo: !n.group, color: n.group ? colors[n.group] || "#4f5d75" : "#fff" } })),
      ...gr.edges.map((e, i) => ({ data: { id: `e${i}`, source: e.source, target: e.target, weight: e.weight, fams: e.families || [],
        w: 1 + 5 * Math.sqrt(e.weight / maxW) } })),
    ],
    layout: { name: "cose", animate: false, nodeRepulsion: 6000, idealEdgeLength: 40, gravity: 0.6, padding: 30, componentSpacing: 30 },
    style: NODE_STYLE(gr.nodes.length > 60),
  });
  if (S.cy.zoom() > 1.4) { S.cy.zoom(1.4); S.cy.center(); }
  bindTips(S.cy, $("bigGraph"));
  S.cy.on("tap", "edge", (ev) => openLink(ev.target.data("source"), ev.target.data("target")));
  S.cy.on("tap", "node", (ev) => openItem(ev.target.id()));
  $("fit").onclick = () => { S.cy.fit(undefined, 30); if (S.cy.zoom() > 1.4) { S.cy.zoom(1.4); S.cy.center(); } };
  document.querySelectorAll(".graphbar [data-level]").forEach((b) => b.onclick = () => { S.level = b.dataset.level; route(); });
}

// ------------------------------------------------------------ explanation sheet (link and item)
function openSheet(html) {
  $("sheetBody").innerHTML = html;
  $("sheet").classList.add("open"); $("sheet").setAttribute("aria-hidden", "false");
  $("sheet").querySelector(".sheet-panel").scrollTop = 0;
  bindCommon($("sheetBody"));
  $("sheet").querySelector(".sheet-close").focus();
}
function closeSheet() { $("sheet").classList.remove("open"); $("sheet").setAttribute("aria-hidden", "true"); }
document.querySelectorAll("[data-close]").forEach((el) => el.onclick = closeSheet);
document.addEventListener("keydown", (e) => { if (e.key === "Escape") { $("lightbox").hidden = true; closeSheet(); } });

function ledger(steps, threshold, weight) {
  if (!steps?.length) return "";
  threshold = Number(threshold) || 0;
  let pos = 0, lo = 0, hi = threshold;
  const bars = steps.map((s) => {
    const d = Number(s.delta) || 0, start = pos, end = pos + d;
    if (s.kind !== "corroboration_unused") pos = end;
    lo = Math.min(lo, start, end); hi = Math.max(hi, start, end);
    return { s, a: Math.min(start, end), b: Math.max(start, end), d };
  });
  hi = Math.max(hi, weight || 0) * 1.05;
  const x = (v) => (100 * (v - lo)) / ((hi - lo) || 1);
  const thr = `<div class="lg-thr" style="left:${x(threshold)}%"></div>`;
  const veto = steps.some((s) => s.veto);
  return `<div class="ledger">
    <div class="lg-scale">${Math.abs(x(threshold) - x(0)) > 25 ? `<span style="left:${x(0)}%">0</span>` : ""}<span class="thr" style="left:${x(threshold)}%">próg ${nf(threshold)}</span></div>
    ${bars.map(({ s, a, b, d }) => `<div class="lg-row"><span class="lbl" title="${esc(s.label || s.family)}">${s.veto ? "<b>weto:</b> " : ""}${esc(s.label || famLabel(s.family))}${s.kind !== "primary" ? ` <em>${esc(KIND[s.kind] || s.kind)}</em>` : ""}</span>
      <div class="lg-track">${thr}<div class="lg-bar k-${esc(s.kind)}" style="left:${x(a)}%;width:${Math.max(1, x(b) - x(a))}%"></div></div>
      <span class="val">${d > 0 ? "+" : ""}${nf(d)}</span></div>`).join("")}
    <div class="lg-row total"><span class="lbl">${veto ? "Razem, ale weto zeruje wagę" : "Razem"}</span>
      <div class="lg-track">${thr}<div class="lg-bar k-total" style="left:${x(Math.min(0, pos))}%;width:${Math.max(1, x(Math.max(0, pos)) - x(Math.min(0, pos)))}%"></div></div>
      <span class="val">${nf(pos)}</span></div>
    <div class="lg-keys">${[...new Set(steps.map((s) => s.kind))].map((k) => `<span><i class="k-${esc(k)}"></i>${esc(KIND[k] || k)}</span>`).join("")}</div></div>`;
}
function evList(parts, cls = "") {
  if (!parts?.length) return "";
  return `<ul class="list ${cls}">${parts.map((p) => {
    const vals = (p.values || []).slice(0, 3).map((v) => v.text || v.value).filter(Boolean);
    const w = p.contribution ? `+${nf(p.contribution)}` : p.conflict ? `−${nf(p.conflict)}` : "";
    return `<li>${w ? `<span class="w">${w}</span>` : ""}<span class="t">${esc(p.label || famLabel(p.family))}</span>${p.veto ? `<span class="flag">weto</span>` : ""}${p.sufficient_alone ? `<span class="flag">wystarcza sam</span>` : ""}
      <span class="v">${esc(vals.length ? vals.join("; ") : p.text || "")}</span></li>`;
  }).join("")}</ul>`;
}
function matBox(id) {
  const it = S.items[id] || {};
  return `<button type="button" class="mat" data-item="${esc(id)}">${img(thumb(itemMedia(id), 96))}<div><b>${esc(it.domain || id)}</b><span>${esc(it.title || id)}</span></div></button>`;
}
function renderLink(l, inline = false) {
  const [word, cls] = LINK_STATUS[l.status] || [l.linked ? "Połączone" : "Brak połączenia", l.linked ? "linked" : "none"];
  return `${inline ? "" : `<p class="kicker">Para materiałów, poziom „${esc(LEVEL_PL[l.level] || l.level)}”</p>`}
    <div class="verdict ${cls}">${esc(word)}</div>${l.linked ? `<p class="strength">siła: ${esc(l.strength)}</p>` : ""}
    ${inline ? "" : `<div class="pair">${matBox(l.a)}<span class="join ${l.linked ? "" : "cut"}"></span>${matBox(l.b)}</div>`}
    ${(l.supporting || []).length ? `<p class="h3">${l.linked ? "Łączy je" : "Wspólne"}</p><div class="because">${l.supporting.slice(0, 5).map((p) => `<span>${esc(p.label || famLabel(p.family))}</span>`).join("")}</div>` : ""}
    ${l.missing ? `<p class="missing">${esc(l.missing)}</p>` : ""}
    <details class="more"><summary>Pełne wyjaśnienie</summary><p class="say">${esc(l.sentence)}</p></details>
    <p class="h3">Waga <small>${nf(l.weight)}, próg ${nf(l.threshold)}</small></p>
    ${ledger(l.waterfall, l.threshold, l.weight)}
    ${l.decisive?.length ? `<p class="h3">Rozstrzygające <small>bez nich nie ma połączenia</small></p>${evList(l.decisive)}` : ""}
    ${l.supporting?.length ? `<p class="h3">Wspólne ślady</p>${evList(l.supporting)}` : ""}
    ${l.against?.length ? `<p class="h3">Przeciw</p>${evList(l.against, "against")}` : ""}
    ${l.ignored_common?.length ? `<p class="h3">Wspólne, ale zbyt powszechne <small>nie liczą się</small></p><ul class="list struck">${l.ignored_common.slice(0, 6).map((c) =>
      `<li><span class="t">${esc(c.text || c.value)}</span><span class="v">${esc(c.rarity || "")}</span></li>`).join("")}</ul>` : ""}
    ${!inline && l.other_levels ? `<p class="h3">Ta sama para na innych poziomach <small>waga przy progu ${nf(l.threshold)}</small></p>
      <div class="levels4">${LEVELS.map(([k, pl]) => { const w = l.other_levels[k];
        return `<div class="${k === l.level ? "on" : ""} ${w != null && w >= l.threshold ? "pass" : ""}">${esc(pl)}<b>${w == null ? "–" : nf(w)}</b></div>`; }).join("")}</div>` : ""}`;
}
async function openLink(a, b) {
  openSheet(`<p class="loading">Liczę wyjaśnienie…</p>`);
  try {
    const l = await get(`/runs/${enc(S.run)}/explain/link?a=${enc(a)}&b=${enc(b)}&level=${S.level}`);
    openSheet(renderLink(l));
    if (S.cy) { S.cy.elements().removeClass("hl dim"); const n = S.cy.nodes().filter((x) => x.id() === a || x.id() === b);
      if (n.length) { S.cy.elements().addClass("dim"); n.union(n.edgesWith(n)).removeClass("dim").addClass("hl"); } }
  } catch (err) { openSheet(`<p class="say">${esc(err.message)}</p>`); }
}
async function openItem(id) {
  openSheet(`<p class="loading">Wczytuję materiał…</p>`);
  try {
    const [it, trace] = await Promise.all([
      get(`/runs/${enc(S.run)}/explain/item/${enc(id)}?level=${S.level}`),
      get(`/runs/${enc(S.run)}/items/${enc(id)}`).catch(() => null),
    ]);
    const meta = S.items[id] || {};
    const feats = trace?.["2_features"]?.features || {};
    const nTypes = Object.keys(feats).length, nVals = Object.values(feats).reduce((a, v) => a + v.length, 0);
    const byLevel = trace?.["4_5_links_and_groups"];
    openSheet(`<p class="kicker">${esc(isMeta() ? "Reklama" : "Materiał")} <span class="mono">${esc(id)}</span></p>
      <h2 class="itemtitle">${esc(meta.title || id)}</h2>
      <p class="strength">${[meta.domain ? `<span class="mono">${esc(meta.domain)}</span>` : "", it.group ? `w grupie <a class="textlink" href="#/k/${esc(S.level)}/${enc(it.group)}">${esc(it.group)}</a>` : "bez grupy"].filter(Boolean).join(", ")}</p>
      <div class="shots" style="margin:18px 0">${img(thumb(itemMedia(id), 360), "kreacja")}</div>
      ${signalsBlock(trace?.signals)}
      <p class="say">${esc(it.sentence)}</p>
      ${(it.nearest || []).length ? `<p class="h3">Najbliższe materiały <small>kliknij, żeby rozpisać</small></p>${it.nearest.map((n) =>
        `<button type="button" class="rowbtn" data-a="${esc(id)}" data-b="${esc(n.item)}"><span><span class="mono">${esc(S.items[n.item]?.domain || n.item)}</span>${n.group ? ` (${esc(n.group)})` : ""}: ${esc((LINK_STATUS[n.status] || [n.status])[0])}</span><span class="w">${n.raw_weight != null ? nf(n.raw_weight) : ""}</span></button>`).join("")}` : ""}
      <details class="trace"><summary>Ślad przez etapy analizy</summary><dl>
        <dt>Wejście</dt><dd class="mono">${esc(JSON.stringify(trace?.["1_input"] ?? {}))}</dd>
        <dt>Cechy</dt><dd>${plural(nTypes, "typ", "typy", "typów")}, ${plural(nVals, "wartość", "wartości", "wartości")}${trace?.["2_features"]?.errors?.length ? `; błędy: ${esc(trace["2_features"].errors.join("; "))}` : ""}</dd>
        <dt>Grupy</dt><dd>${byLevel ? LEVELS.map(([k, pl]) => { const gg = byLevel[k]?.group; return `${pl}: ${gg ? `${esc(gg.id)} (${gg.size})` : "brak"}`; }).join("; ") : "–"}</dd>
      </dl></details>`);
    $("sheetBody").querySelectorAll(".shots img").forEach((im) => im.onclick = () => lightbox(itemMedia(id)));
  } catch (err) { openSheet(`<p class="say">${esc(err.message)}</p>`); }
}
// warning signs found in the material; shown as facts, not as a verdict
function signalsBlock(sig) {
  if (!sig) return "";
  const rows = [
    ["Kategoria", sig.scam_category],
    ["Podszywa się pod", sig.brand_impersonated],
    ["Wizerunek osoby", sig.person_ref],
    ["Techniki nacisku", sig.persuasion_technique],
  ].filter(([, v]) => v?.length);
  const reg = sig.registered ? Math.round((Date.now() - Date.parse(sig.registered)) / 864e5) : null;
  if (!rows.length && reg == null) return "";
  return `<div class="signals"><p class="h3" style="margin-top:0">Sygnały ostrzegawcze</p>
    ${rows.map(([k, v]) => `<div class="sigrow"><span>${esc(k)}</span><div>${v.map((x) => `<b>${esc(x.label || x.value)}</b>`).join("")}</div></div>`).join("")}
    ${reg != null ? `<div class="sigrow"><span>Domena</span><div><b class="${reg < 60 ? "hot" : ""}">zarejestrowana ${esc(dayY(sig.registered))}${reg < 60 ? `, ${reg} dni temu` : ""}</b></div></div>` : ""}
  </div>`;
}
function lightbox(src) { $("lightbox").querySelector("img").src = src; $("lightbox").hidden = false; }
$("lightbox").onclick = () => { $("lightbox").hidden = true; };

function bindCommon(root) {
  root.querySelectorAll("[data-a]").forEach((el) => el.onclick = () => openLink(el.dataset.a, el.dataset.b));
  root.querySelectorAll("[data-item]").forEach((el) => el.onclick = (ev) => { ev.preventDefault(); openItem(el.dataset.item); });
  root.querySelectorAll(".creatives img").forEach((im) => im.onclick = () => lightbox(im.src.replace(/[&?]w=\d+/, "")));
}

// ------------------------------------------------------------ run page (data flow)
function stageRows(s) {
  const rows = [];
  for (const [k, v] of Object.entries(s.outputs || {})) {
    if (v && typeof v === "object" && !Array.isArray(v)) {
      if (LEVEL_PL[k]) { const n = v.groups ?? v.linked; rows.push([`${LEVEL_PL[k]}: ${v.groups != null ? "grupy" : "połączone pary"}`, n]); }
      else if (k === "files_by_kind") for (const [a, b] of Object.entries(v)) { if (b) rows.push([`pliki ${a}`, b]); }
    } else if (!Array.isArray(v)) rows.push([OUT_PL[k] || k.replaceAll("_", " "), v]);
  }
  return rows.slice(0, 8);
}
function stageHeadline(s) {
  const o = s.outputs || {};
  if (o.reason && s.name !== "extract") return ["", "Pominięte: wczytano gotowe rekordy cech."];
  switch (s.name) {
    case "ingest": return [o.items, "materiałów w folderze"];
    case "extract": return [o.records, o.feature_types ? `rekordów, ${nf(o.feature_types)} typów cech` : "rekordów cech"];
    case "enrich": return [o.items, "materiałów wzbogaconych"];
    case "link": return [o.campaign?.linked, `połączeń z ${nf(o.campaign?.pairs_with_evidence)} par z dowodami`];
    case "group": return [o.campaign?.groups, "kampanii"];
    case "report": return [o.explained?.campaign?.links ?? o.lines, "wyjaśnionych połączeń"];
    default: return ["", ""];
  }
}
function renderRunPage(animate = false) {
  const run = S.runData;
  const st = Object.fromEntries((run?.stages || []).map((s) => [s.name, s.outputs || {}]));
  const total = st.extract?.records ?? st.ingest?.items;
  const funnel = run?.status === "done" ? [
    [total, isMeta() ? "reklam i stron" : "materiałów", "extract"],
    [st.link?.campaign?.pairs_with_evidence, "par ze wspólnymi śladami", "link"],
    [st.link?.campaign?.linked, "połączeń ponad progiem", "link"],
    [st.group?.campaign?.groups, "kampanii", "group"],
  ].filter(([n]) => n != null) : [];
  const secs = (run?.stages || []).reduce((a, s) => a + (s.seconds || 0), 0);
  const src = run ? runSource({ source: run.params?.features || run.params?.data || "" }) : "";
  $("app").innerHTML = `<div class="wrap">
    <div class="runhead">
      <div><h1>Przebieg analizy</h1>
        ${run ? `<p class="runsub">${esc(src)}, ${esc(dayY(run.created_at))}${secs ? `, ${nf(secs, 0)} s` : ""} <span class="state ${esc(run.status)}">${esc(STATUS_PL[run.status] || run.status)}</span>
          ${run.status === "done" ? `<button type="button" class="btn line sm" id="replay">Odtwórz przebieg</button>` : ""}</p>` : ""}</div>
    </div>
    ${funnel.length ? `<div class="funnel">${funnel.map(([n, l, after], k) => `<div class="fstep" data-after="${after}"><b data-n="${Number(n) || 0}">${esc(nf(n))}</b><span>${esc(l)}</span></div>${k < funnel.length - 1 ? `<i aria-hidden="true"></i>` : ""}`).join("")}</div>` : ""}
    ${run ? `<ol class="pipe">${run.stages.map((s) => {
      const [name, what] = STAGE[s.name] || [s.name, s.title];
      const [big, label] = stageHeadline(s);
      const rows = stageRows(s).filter(([k]) => k !== "powód");
      const arts = (s.artifacts || []).filter((a) => !a.endsWith("/"));
      const runningFor = s.status === "running" && s.started_at ? Math.max(0, Math.round((Date.now() - Date.parse(s.started_at)) / 1000)) : null;
      return `<li class="${esc(s.status)}" data-stage="${esc(s.name)}">
        <div class="pname"><h3>${esc(name)}</h3><p>${esc(what)}</p></div>
        <div class="pmain">${s.status === "done" || s.status === "skipped" ? `${big != null && big !== "" ? `<b data-n="${Number(big) || 0}">${esc(nf(big))}</b>` : ""}<span>${esc(label)}</span>`
          : s.status === "running" ? `<span class="state running">trwa${runningFor != null ? ` ${runningFor} s` : ""}</span><div class="progress"><i></i></div>`
          : `<span class="state ${esc(s.status)}">${esc(STATUS_PL[s.status] || s.status)}</span>`}</div>
        <div class="pmeta"><span class="time">${s.seconds != null && s.status === "done" ? (s.seconds < 0.05 ? "poniżej 0,1 s" : `${nf(s.seconds, 1)} s`) : ""}</span>
          ${rows.length || arts.length ? `<details><summary>Szczegóły</summary>
            ${rows.length ? `<dl>${rows.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(nf(v))}</dd>`).join("")}</dl>` : ""}
            ${arts.length ? `<div class="arts">${arts.map((a) => `<a href="${API}/runs/${enc(run.id)}/artifacts/${esc(a)}" target="_blank" rel="noopener" title="${esc(a)}">${esc(a.split("/").pop())}</a>`).join("")}</div>` : ""}
          </details>` : ""}</div>
        ${s.error ? `<p class="err">${esc(s.error)}</p>` : ""}
      </li>`;
    }).join("")}</ol>` : ""}
    <section class="card newrun">
      <h2>Nowa analiza</h2>
      <p class="sub">Folder z materiałami: HTML, HAR, zrzuty ekranu, wideo. Każdy podfolder to jeden materiał.</p>
      <form id="startForm" class="newrunform">
        <label class="field grow"><span>Folder</span><input id="dataPath" type="text" placeholder="/ścieżka/do/materiałów" autocomplete="off"></label>
        <label class="check"><input id="noVideo" type="checkbox"> Pomiń wideo</label>
        <button type="submit" class="btn">Uruchom</button>
        <button type="button" class="btn line" id="exampleBtn">Dane przykładowe</button>
      </form>
    </section>
  </div>`;
  $("startForm").onsubmit = (e) => {
    e.preventDefault();
    const data = $("dataPath").value.trim();
    if (!data) { toast("Podaj folder z materiałami.", true); $("dataPath").focus(); return; }
    startRun({ data, no_video: $("noVideo").checked });
  };
  $("exampleBtn").onclick = () => startRun({ data: S.health.examples, no_video: $("noVideo").checked, keep_registry: false });
  if ($("replay")) $("replay").onclick = () => playRun();
  if (animate && run?.status === "done") playRun();
}
// the finished run replayed step by step: each step lights up, its numbers count up, the funnel fills
let playTimers = [];
function countUp(el, ms = 650) {
  const to = Number(el.dataset.n) || 0, t0 = performance.now();
  const tick = (t) => {
    const k = Math.min(1, (t - t0) / ms), e = 1 - Math.pow(1 - k, 3);
    el.textContent = nf(Math.round(to * e));
    if (k < 1) requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);
}
function playRun() {
  playTimers.forEach(clearTimeout); playTimers = [];
  const lis = [...document.querySelectorAll(".pipe li")], fs = [...document.querySelectorAll(".fstep")];
  if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  document.querySelector(".pipe")?.classList.add("anim");
  document.querySelector(".funnel")?.classList.add("anim");
  [...lis, ...fs].forEach((el) => { el.classList.remove("lit"); el.querySelectorAll("[data-n]").forEach((b) => { b.textContent = "0"; }); });
  lis.forEach((li, i) => playTimers.push(setTimeout(() => {
    li.classList.add("lit");
    li.querySelectorAll("[data-n]").forEach((b) => countUp(b));
    fs.filter((f) => f.dataset.after === li.dataset.stage).forEach((f) => { f.classList.add("lit"); f.querySelectorAll("[data-n]").forEach((b) => countUp(b, 900)); });
  }, 300 + i * 650)));
}
async function startRun(body) {
  try {
    const r = await post("/runs", body);
    toast("Analiza uruchomiona.");
    S.runs = await get("/runs");
    await setRun(r.id);
    location.hash = "#/przebieg";
    renderRunPage();
  } catch (err) { toast(`Nie udało się uruchomić analizy: ${err.message}`, true); }
}

// ------------------------------------------------------------ check a new material
function renderCheck() {
  $("app").innerHTML = `<div class="wrap">
    <div class="pagehead"><h1>Sprawdź nowy materiał</h1><p>Wklej adres albo dodaj pliki. Pokażemy, do której kampanii pasuje.</p></div>
    <div class="split">
      <form class="card intake" id="assignForm">
        <label class="field"><span>Adres, domena lub nazwa produktu</span>
          <textarea id="urls" rows="4" placeholder="https://podejrzana-strona.example/oferta?utm_source=fb&#10;inna-domena.example&#10;Uromexil Forte"></textarea></label>
        <div class="drop" id="drop"><b>Pliki</b>: HTML, HAR, zrzut ekranu. Przeciągnij tutaj.
          <div class="row"><label class="btn line sm">Wybierz pliki<input id="files" type="file" multiple></label>
            <label class="btn line sm">Wybierz folder<input id="folder" type="file" webkitdirectory multiple></label></div>
          <ul class="filelist" id="fileList"></ul></div>
        <label class="check"><input id="separate" type="checkbox"> Każdy plik osobno</label>
        <label class="check"><input id="noVideo2" type="checkbox"> Pomiń wideo</label>
        <button type="submit" class="btn" id="assignBtn">Sprawdź</button>
      </form>
      <section class="results" id="assignOut" aria-live="polite"><div class="tryit"><p class="outhead">Wypróbuj</p><div class="examples" id="examples"></div></div></section>
    </div></div>`;
  S.dropped = [];
  // examples from the current run: a domain we know, and a page we don't
  campaigns("campaign").then((c) => {
    const known = c.groups.flatMap((g) => g.members).find((m) => m.domain)?.domain;
    const ex = [[known, "Znana domena", `https://${known}/oferta?utm_source=fb`], [true, "Zwykła strona", "https://www.onet.pl/"]].filter(([k]) => k);
    if (!$("examples")) return;
    $("examples").innerHTML = ex.map(([, label, v]) => `<button type="button" class="example" data-v="${esc(v)}"><b>${esc(label)}</b><span class="mono">${esc(v)}</span></button>`).join("");
    $("examples").querySelectorAll("[data-v]").forEach((b) => b.onclick = () => { $("urls").value = b.dataset.v; $("assignForm").requestSubmit(); });
  }).catch(() => {});
  const picked = () => [...$("files").files, ...$("folder").files, ...S.dropped];
  const show = () => { const f = picked(); $("fileList").innerHTML = f.slice(0, 40).map((x) => `<li>${esc(x.webkitRelativePath || x.name)}</li>`).join("") + (f.length > 40 ? `<li>i ${f.length - 40} więcej</li>` : ""); };
  $("files").onchange = show; $("folder").onchange = show;
  const drop = $("drop");
  drop.ondragover = (e) => { e.preventDefault(); drop.classList.add("over"); };
  drop.ondragleave = () => drop.classList.remove("over");
  drop.ondrop = (e) => { e.preventDefault(); drop.classList.remove("over"); S.dropped.push(...e.dataTransfer.files); show(); };
  $("assignForm").onsubmit = async (e) => {
    e.preventDefault();
    const files = picked(), urls = $("urls").value.trim();
    if (S.runData?.status !== "done") { toast("Najpierw wybierz zakończoną analizę.", true); return; }
    if (!files.length && !urls) { toast("Wpisz adres lub nazwę albo wybierz pliki.", true); return; }
    const fd = new FormData();
    files.forEach((f) => fd.append("files", f, f.webkitRelativePath || f.name));
    if (urls) fd.append("urls", urls);
    $("assignBtn").disabled = true;
    $("assignOut").innerHTML = `<p class="loading">Wyciągam cechy i porównuję z kampaniami…</p>`;
    try {
      S.lastAssign = await post(`/runs/${enc(S.run)}/assign?no_video=${$("noVideo2").checked}&separate=${$("separate").checked}`, fd);
      renderAssign(S.lastAssign);
    } catch (err) {
      $("assignOut").innerHTML = `<div class="res"><p class="dec" style="color:var(--veto)">Nie udało się sprawdzić</p><p>${esc(err.message)}</p></div>`;
    } finally { $("assignBtn").disabled = false; }
  };
  if (S.lastAssign) renderAssign(S.lastAssign);
}
function renderAssign(r) {
  const title = (id) => r.items.find((i) => i.item === id)?.extracted_from || id;
  const props = (r.batch_groups?.[S.level] || []).map((g) => `<div class="res proposal">
      <p class="dec ${g.decision === "new_campaign" ? "new" : "attach"}">${g.decision === "new_campaign" ? "Proponowana nowa kampania" : `Łączą się ze sobą i z ${esc(g.known_groups.join(", "))}`}</p>
      <div class="chips">${g.members.map((m) => `<span class="chip">${esc(title(m))}</span>`).join("")}</div>
      <p class="hint" style="margin-top:10px">${esc(CONF_PL[g.confidence] || g.confidence)}, najsłabsze połączenie ${nf(g.weakest_link)}. Ślady: ${g.families.map((f) => esc(famLabel(f))).join(", ")}.</p>
      ${g.links.slice(0, 3).map((l) => `<details><summary>${esc(l.sentence)}</summary><div>${renderLink(l, true)}</div></details>`).join("")}</div>`).join("");
  const items = r.items.map((it) => {
    const x = it.levels[S.level] || {}, e = x.explanation || {};
    const via = it.input === "url" ? "adres" : it.input === "name" ? "nazwa produktu" : "plik";
    const gname = (S.camps[S.level]?.groups || []).find((g) => g.id === x.group_id);
    const gtitle = gname ? (gname.members.find((m) => m.id === gname.representative) || gname.members[0])?.title : "";
    const dec = x.decision === "attach" && x.group_id ? `Pasuje do <a class="textlink" href="#/k/${esc(S.level)}/${enc(x.group_id)}">${esc(x.group_id)}</a>${gtitle ? `<span class="gname">${esc(gtitle)}</span>` : ""}`
      : x.decision === "attach" && x.matched_item ? `Pasuje do <button type="button" class="textlink" data-item="${esc(x.matched_item)}">${esc(S.items[x.matched_item]?.domain || x.matched_item)}</button>`
      : esc(DECISION[x.decision] || x.decision || "");
    return `<div class="res"><p><span class="src">${esc(it.extracted_from)}</span><span class="via">${esc(via)}</span></p>
      <p class="dec ${esc(x.decision)}">${dec}</p>
      <div class="lv">${LEVELS.map(([k, pl]) => { const y = it.levels[k]; return y ? `<span class="${esc(y.decision)}">${esc(pl)}: ${esc(DECISION_SHORT[y.decision] || y.decision)}${y.group_id ? ` ${esc(y.group_id)}` : ""}</span>` : ""; }).join("")}</div>
      ${it.media?.length ? `<div class="shots">${it.media.slice(0, 4).map((u) => img(thumb(u, 240))).join("")}</div>` : ""}
      ${signalsBlock(it.signals)}
      <p class="say" style="margin-top:10px">${esc(e.sentence || "")}</p>
      ${e.best_link ? `<details><summary>Rozpisz najlepsze połączenie</summary><div>${renderLink(e.best_link, true)}</div></details>` : ""}</div>`;
  }).join("");
  $("assignOut").innerHTML = (props ? `<p class="outhead">Razem tworzą grupę</p>${props}` : "") +
    `<p class="outhead">Wynik</p>${items}`;
  bindCommon($("assignOut"));
}

// ------------------------------------------------------------ Meta Ad Library
// ready-made phrases (same list as ftf/discover/run_once.py KEYWORDS_PL)
const PHRASES = ["Sweet Bonanza", "kasyno online", "darmowe spiny", "Aviator gra", "Plinko", "Brzoska", "InPost akcje",
  "platforma inwestycyjna", "Baltic Pipe", "bitcoin zarabiaj", "Nawrocki", "Olejnik", "Tusk inwestycja",
  "zarobić 1000 zł dziennie", "prostata", "bóle stawów", "odchudzanie"];
const DSTEPS = [["search", "Wyszukiwanie"], ["records", "Pobieranie reklam"], ["grouping", "Grupowanie"]];
const roundWhen = (r) => { const m = /^(\d{4})(\d\d)(\d\d)T(\d\d)(\d\d)/.exec(r || ""); return m ? `${Number(m[3])} ${["sty", "lut", "mar", "kwi", "maj", "cze", "lip", "sie", "wrz", "paź", "lis", "gru"][m[2] - 1]}, ${m[4]}:${m[5]}` : r; };

function renderLibrary() {
  S.lib = S.lib || { picked: new Set(["platforma inwestycyjna", "Sweet Bonanza"]) };
  const organizer = latestPerSource().find((r) => /udost/.test(r.source || ""));
  $("app").innerHTML = `<div class="wrap">
    <div class="pagehead"><h1>Biblioteka reklam Meta</h1><p>Wyszukaj reklamy i sprawdź, czy łączą się ze znanymi kampaniami.</p></div>
    <div class="libsplit">
      <aside class="libside">
        <form class="card libform" id="discoverForm">
          <p class="fieldlabel">Czego szukać</p>
          <div class="phrases">${PHRASES.map((k) => `<button type="button" class="phrase" aria-pressed="${S.lib.picked.has(k)}" data-k="${esc(k)}">${esc(k)}</button>`).join("")}</div>
          <label class="field"><span>Własne słowa, po przecinku</span><input id="keywords" type="text" placeholder="np. darmowa platforma, dywidenda"></label>
          <div class="row2">
            <label class="field"><span>Dni wstecz</span><input id="days" type="number" value="14" min="1" max="90"></label>
            <label class="field"><span>Limit reklam</span><input id="maxAds" type="number" value="60" min="10" max="300"></label>
          </div>
          <label class="field"><span>Dopasuj do analizy</span><select id="baseRun">
            <option value="">bez dopasowania</option>
            ${latestPerSource().filter((r) => r.status === "done").map((r) => `<option value="${esc(r.id)}" ${r.id === organizer?.id ? "selected" : ""}>${esc(runLabel(r))}</option>`).join("")}
          </select></label>
          <button type="submit" class="btn" id="discoverBtn">Szukaj reklam</button>
        </form>
        <section class="card history"><h2>Historia</h2><div id="rounds"><p class="loading">Wczytuję…</p></div></section>
      </aside>
      <section id="libOut" aria-live="polite"><div class="emptystate" style="margin-top:0"><h2>Wybierz frazy i szukaj</h2><p>Albo otwórz wcześniejsze wyszukiwanie z historii.</p></div></section>
    </div></div>`;
  document.querySelectorAll(".phrase").forEach((b) => b.onclick = () => {
    const k = b.dataset.k; S.lib.picked.has(k) ? S.lib.picked.delete(k) : S.lib.picked.add(k);
    b.setAttribute("aria-pressed", String(S.lib.picked.has(k)));
  });
  $("discoverForm").onsubmit = startDiscover;
  loadRounds();
  if (S.lib.job && S.lib.jobRunning) pollDiscover(S.lib.job);
  else if (S.lib.round) openRound(S.lib.round);
}

async function loadRounds() {
  try {
    const rounds = await get("/discover/rounds");
    S.lib.rounds = rounds;
    $("rounds").innerHTML = rounds.length ? rounds.map((r) => `<button type="button" class="roundrow ${r.round === S.lib.round ? "on" : ""}" data-round="${esc(r.round)}">
      <span class="rw">${esc(roundWhen(r.round))}${r.blocked ? ` <em class="blk">zablokowane</em>` : ""}</span>
      <span class="rk">${esc((r.keywords || []).join(", "))}</span>
      <span class="rn">${esc(plural(r.ads || 0, "reklama", "reklamy", "reklam"))}${r.formed ? `, ${plural(r.formed, "nowa kampania", "nowe kampanie", "nowych kampanii")}` : ""}${r.attached ? `, ${r.attached} dołączyło` : ""}</span>
    </button>`).join("") : `<p class="hint">Jeszcze nic nie szukano.</p>`;
    $("rounds").querySelectorAll("[data-round]").forEach((b) => b.onclick = () => openRound(b.dataset.round));
  } catch (err) { $("rounds").innerHTML = `<p class="hint">${esc(err.message)}</p>`; }
}

async function startDiscover(e) {
  e.preventDefault();
  const own = $("keywords").value.split(",").map((x) => x.trim()).filter(Boolean);
  const keywords = [...S.lib.picked, ...own];
  if (!keywords.length) { toast("Wybierz frazę albo wpisz własną.", true); return; }
  try {
    const j = await post("/discover", { keywords, days: +$("days").value, max_total: +$("maxAds").value, no_video: true, base_run: $("baseRun").value || null });
    S.lib.job = j; S.lib.jobRunning = true; S.lib.round = null;
    pollDiscover(j);
  } catch (err) { fail("Biblioteka reklam")(err); }
}

function stepper(stage, detail) {
  const idx = stage === "done" ? 3 : DSTEPS.findIndex(([k]) => k === stage);
  return `<div class="card dprog"><div class="dsteps">${DSTEPS.map(([k, pl], n) => `<div class="dstep ${n < idx ? "done" : n === idx ? "now" : ""}">
      <i>${n < idx ? "✓" : n + 1}</i><b>${esc(pl)}</b>${n === idx && detail ? `<span>${esc(detail)}</span>` : ""}</div>`).join("")}</div>
    ${idx < 3 ? `<div class="progress wide"><i></i></div>` : ""}</div>`;
}
function pollDiscover(j) {
  $("discoverBtn").disabled = true;
  $("libOut").innerHTML = stepper("search", "");
  clearInterval(S.lib.timer);
  S.lib.timer = setInterval(async () => {
    if (!$("libOut")) { clearInterval(S.lib.timer); return; }
    let s;
    try { s = await get(`/discover/${enc(j.id)}`); } catch (err) { clearInterval(S.lib.timer); fail("Biblioteka reklam")(err); return; }
    const log = `<details class="more"><summary>Szczegóły</summary><pre class="log">${esc(s.log_tail || "")}</pre></details>`;
    if (s.stage === "blocked") {
      clearInterval(S.lib.timer); S.lib.jobRunning = false; $("discoverBtn").disabled = false;
      $("libOut").innerHTML = `<div class="card calm"><h2>Meta wstrzymała wyszukiwanie</h2><p>Biblioteka reklam poprosiła o weryfikację albo ograniczyła liczbę zapytań. Nie ponawiamy automatycznie. Spróbuj później albo z mniejszym limitem.</p>${log}</div>`;
      loadRounds(); return;
    }
    if (s.status === "running") { $("libOut").innerHTML = stepper(s.stage, s.stage_detail) + log; return; }
    clearInterval(S.lib.timer); S.lib.jobRunning = false; $("discoverBtn").disabled = false;
    if (s.status === "done" && s.round) { await loadRounds(); openRound(s.round); }
    else $("libOut").innerHTML = `<div class="card calm"><h2>Wyszukiwanie się nie udało</h2><p>Szczegóły poniżej.</p>${log}</div>`;
  }, 1500);
}

function adCard(c) {
  const sig = c.signals || {};
  const chips = [...(sig.scam_category || []), ...(sig.brand_impersonated || []), ...(sig.person_ref || []), ...(sig.persuasion_technique || [])].slice(0, 4);
  const dates = c.start ? `${day(c.start)}${c.end ? ` – ${day(c.end)}` : ""}` : "";
  return `<article class="adcard">
    <div class="adpic">${c.thumb ? `<img src="${esc(c.thumb)}" alt="" loading="lazy" onerror="this.remove()">` : ""}</div>
    <div class="adbody">
      <p class="adwho">${esc(c.page_name || "")}${c.active ? `<span class="live">aktywna</span>` : ""}</p>
      <p class="adtext">${esc([c.title, c.text].filter(Boolean).join(" · "))}</p>
      ${chips.length ? `<div class="adchips">${chips.map((x) => `<span>${esc(x.label || x.value)}</span>`).join("")}</div>` : ""}
      <p class="admeta">${esc(dates)}${c.display_domain ? `<span class="mono">${esc(c.display_domain)}</span>` : ""}</p>
      <a class="textlink" href="${esc(c.library_url)}" target="_blank" rel="noopener noreferrer">Otwórz w Bibliotece reklam</a>
    </div></article>`;
}
function groupSection(g, cards, kind) {
  const ids = g.members || [...(g.new || []), ...(g.known || [])];
  const mine = ids.map((id) => cards.get(id)).filter(Boolean);
  const mats = g.materials || [];
  return `<section class="card dgroup ${mats.length ? "hl" : ""}">
    ${mats.length ? `<p class="matflag">Łączy się z ${mats.length === 1 ? "materiałem" : "materiałami"} ${mats.map((m) => `<b>${esc(m)}</b>`).join(", ")}</p>` : ""}
    <header class="dghead">
      <div><span class="tag mono">${esc(g.group)}</span> <span class="tag conf ${esc(g.confidence)}">${esc(CONF_PL[g.confidence] || g.confidence || "")}</span>
        <h3>${esc(kind === "attached" ? "Dołączyły do znanej kampanii" : "Nowa kampania")}: ${esc(plural(g.size || ids.length, "reklama", "reklamy", "reklam"))}, ${esc(plural(g.pages || 1, "strona", "strony", "stron"))}</h3>
        <p class="dgsub">${esc((g.page_names || []).join(", "))}${(g.landing_domains || []).length ? ` → <span class="mono">${esc(g.landing_domains.join(", "))}</span>` : ""}</p>
        ${g.sample_text ? `<p class="dgquote">„${esc(g.sample_text.slice(0, 180))}${g.sample_text.length > 180 ? "…" : ""}”</p>` : ""}</div>
      <div class="strip">${mine.filter((c) => c.thumb).slice(0, 5).map((c) => `<img src="${esc(c.thumb)}" alt="" loading="lazy" onerror="this.remove()">`).join("")}</div>
    </header>
    <details class="more"><summary>Pokaż reklamy (${mine.length})</summary><div class="adgrid">${mine.map(adCard).join("")}</div></details>
  </section>`;
}
async function openRound(round) {
  S.lib.round = round;
  document.querySelectorAll(".roundrow").forEach((b) => b.classList.toggle("on", b.dataset.round === round));
  $("libOut").innerHTML = `<p class="loading">Wczytuję wyniki…</p>`;
  let d;
  try { d = await get(`/discover/rounds/${enc(round)}`); } catch (err) { $("libOut").innerHTML = `<div class="card calm"><p>${esc(err.message)}</p></div>`; return; }
  const cards = new Map((d.cards || []).map((c) => [c.id, c]));
  const att = d.attached || [], formed = d.formed || [];
  const solo = (d.cards || []).filter((c) => !c.campaign);
  const order = (a, b) => (b.materials?.length || 0) - (a.materials?.length || 0) || (b.size || 0) - (a.size || 0);
  $("libOut").innerHTML = `
    <div class="dsum">
      <div><b>${nf(d.ads || 0)}</b><span>znalezionych reklam</span></div>
      <div><b>${nf(d.new_ads || 0)}</b><span>nowych</span></div>
      <div><b>${nf(att.reduce((a, g) => a + (g.new || g.members || []).length, 0))}</b><span>dołączyło do znanych kampanii</span></div>
      <div><b>${nf(formed.length)}</b><span>nowych kampanii</span></div>
    </div>
    ${d.blocked ? `<div class="card calm"><p>Część zapytań zablokowała Meta: ${esc(d.blocked)}. Pokazujemy to, co udało się pobrać.</p></div>` : ""}
    ${(d.per_query || []).length ? `<div class="perq">${d.per_query.map((q) => `<span>${esc(q.query)} <b>${q.ads}</b></span>`).join("")}</div>` : ""}
    ${[...att].sort(order).map((g) => groupSection(g, cards, "attached")).join("")}
    ${[...formed].sort(order).map((g) => groupSection(g, cards, "formed")).join("")}
    ${!att.length && !formed.length ? `<div class="card calm"><p>Żadna z nowych reklam nie łączy się w kampanię.</p></div>` : ""}
    ${solo.length ? `<details class="card solos2"><summary>Bez kampanii <small>${esc(plural(solo.length, "reklama", "reklamy", "reklam"))}</small></summary><div class="adgrid">${solo.map(adCard).join("")}</div></details>` : ""}
    <div class="nextstep"><p>Dodaj znalezione reklamy do pełnej analizy, żeby zobaczyć je na stronie kampanii.</p>
      <button type="button" class="btn" id="discoverRunBtn">Analizuj znalezione</button></div>`;
  $("discoverRunBtn").onclick = () => startRun({ features: S.health.discover_features, keep_registry: true });
}

// ------------------------------------------------------------ start
$("runPick").onchange = async (e) => { await setRun(e.target.value); route(); };

(async () => {
  try {
    [S.health, S.labels] = await Promise.all([get("/health"), get("/labels").catch(() => null)]);
    await loadRuns();
  } catch (err) { toast(`Brak połączenia z API: ${err.message}`, true); }
  route();
})();
