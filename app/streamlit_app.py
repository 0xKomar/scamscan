"""Follow the Fake: demo GUI for the jury.

  streamlit run app/streamlit_app.py          (API: FTF_API_URL, default http://localhost:8000)

A thin client of the HTTP API (ftf/api.py): every number, group and sentence comes from the API.
Materials are sent only to that API; landing pages are never opened.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import graph_view
import pandas as pd
import streamlit as st
import streamlit.components.v1 as components
from api_client import LEVELS, STAGES, Api, ApiError, attached_section, waterfall_rows

SECTIONS = [
    "Zbiór i przebieg",
    "Kampanie",
    "Graf",
    "Dlaczego połączone?",
    "Nowy materiał",
    "Wyszukiwanie w bibliotece reklam",
    "Eksport",
]
STAGE_PL = {
    "ingest": "wczytanie",
    "extract": "ekstrakcja cech",
    "enrich": "wzbogacenie",
    "link": "połączenia",
    "group": "grupowanie",
    "report": "raport",
}
STATUS_PL = {"done": "gotowe", "running": "w toku", "failed": "błąd", "pending": "czeka", "skipped": "pominięte"}
CONF_PL = {"high": "wysoka", "medium": "średnia", "low": "niska"}
DECISION_PL = {"attach": "dołącz", "ambiguous": "niejednoznaczne", "new": "nowa grupa"}
INPUT_PL = {"files": "pliki", "url": "adres", "url_fetched": "adres (otwarta strona)", "name": "nazwa produktu"}
LINK_STATUS_PL = {
    "linked": "połączone",
    "cut_by_guard": "przecięte (zabezpieczenie przed łańcuchowaniem)",
    "veto": "weto",
    "conflict": "dowód przeciw",
    "below_threshold": "poniżej progu",
    "corroboration_only": "tylko dowody potwierdzające",
    "common_only": "tylko wartości powszechne",
    "no_evidence": "brak wspólnych dowodów",
}
KIND_PL = {
    "decisive": "rozstrzygający",
    "primary": "główny",
    "corroboration": "potwierdzający",
    "cap": "limit potwierdzeń",
    "bonus": "premia za różnorodność",
    "conflict": "dowód przeciw",
    "corroboration_unused": "potwierdzający, niewliczony",
}
KIND_COLOR = {
    "decisive": "#1a3a9c",
    "primary": "#2f5bd3",
    "corroboration": "#9db3ef",
    "cap": "#c2362b",
    "bonus": "#1f8a4c",
    "conflict": "#c2362b",
    "corroboration_unused": "#d0d5dd",
}


# ------------------------------------------------------------ plumbing


@st.cache_resource
def get_api(base: str) -> Api:
    return Api(base)


def api() -> Api:
    return get_api(st.session_state.get("api_url") or os.environ.get("FTF_API_URL") or "http://localhost:8000")


def call(fn, *args, **kw):
    """Run an API call; on failure show a Polish message and return None."""
    try:
        return fn(*args, **kw)
    except ApiError as exc:
        st.error(str(exc))
        return None


@st.cache_data(show_spinner=False, ttl=600)
def media_bytes(base: str, path: str) -> bytes | None:
    try:
        return get_api(base).media(path)
    except ApiError:
        return None


def run_id() -> str | None:
    return st.session_state.get("run_id")


def need_finished_run() -> str | None:
    rid = run_id()
    if not rid:
        st.info("Najpierw wybierz albo uruchom przebieg w sekcji „Zbiór i przebieg”.")
        return None
    run = call(api().run, rid)
    if run is None:
        return None
    if run["status"] != "done":
        st.warning(
            f"Przebieg {rid} ma status „{STATUS_PL.get(run['status'], run['status'])}”. Poczekaj, aż się zakończy."
        )
        return None
    return rid


def level_picker(key: str) -> str:
    names = list(LEVELS)
    current = st.session_state.get("level", "campaign")
    level = st.radio(
        "Poziom powiązania",
        names,
        index=names.index(current),
        horizontal=True,
        format_func=lambda n: f"{LEVELS[n]} ({n})",
        key=key,
    )
    st.session_state["level"] = level
    return level


def n_groups(v) -> str:
    return fmt(v.get("groups") if isinstance(v, dict) else v)


def group_name(lv: dict) -> str:
    """The group a decision points to: its id, or the lone published material it joins."""
    if lv.get("group_id"):
        return lv["group_id"]
    return "materiał " + ", ".join(lv["group"]) if lv.get("group") else "–"


def fmt(x, nd=2) -> str:
    if x is None:
        return "–"
    if isinstance(x, float):
        return f"{x:.{nd}f}".replace(".", ",")
    return str(x)


# ------------------------------------------------------------ 1. dataset and run


def stage_lines(name: str, out: dict) -> list[str]:
    if not out:
        return []
    if name == "ingest":
        kinds = ", ".join(f"{k} {v}" for k, v in (out.get("files_by_kind") or {}).items() if v)
        return [
            f"materiały: **{out.get('items')}**",
            f"pliki: {kinds or '–'}",
            f"bez strony: {out.get('items_without_page', 0)}",
        ]
    if name == "extract":
        return [
            f"rekordy: **{out.get('records')}**",
            f"typy cech: {out.get('feature_types')}",
            f"wartości: {out.get('values')}",
            f"z błędami: {out.get('records_with_errors', 0)}",
        ]
    if name == "enrich":
        return [
            f"materiały: **{out.get('items')}**",
            f"z datą rejestracji: {out.get('items_with_registration_date')}",
            f"wartości tła: {out.get('background_values')}",
        ]
    if name == "link":
        c = out.get("campaign") or {}
        return [
            f"pary z dowodami: {c.get('pairs_with_evidence')}",
            f"połączone (kampania): **{c.get('linked')}**",
            f"zablokowane: {c.get('blocked_by_conflict')}",
            f"przecięte mosty: {c.get('cut_by_guard')}",
        ]
    if name == "group":
        return [
            f"{LEVELS[lv]}: **{(out.get(lv) or {}).get('groups')}** grup, "
            f"{(out.get(lv) or {}).get('singletons')} osobno"
            for lv in LEVELS
            if lv in out
        ]
    if name == "report":
        return [f"linie raportu: {out.get('lines')}"]
    return [f"{k}: {v}" for k, v in out.items() if not isinstance(v, (dict, list))]


def show_stages(run: dict) -> None:
    by_name = {s["name"]: s for s in run.get("stages", [])}
    cols = st.columns(len(STAGES))
    for col, name in zip(cols, STAGES, strict=True):
        s = by_name.get(name, {})
        status = s.get("status", "pending")
        icon = {"done": "✅", "running": "⏳", "failed": "❌"}.get(status, "▫️")
        with col.container(border=True):
            st.markdown(f"**{icon} {name}**  \n{STAGE_PL[name]}")
            st.caption(
                f"{STATUS_PL.get(status, status)}" + (f" · {s['seconds']} s" if s.get("seconds") is not None else "")
            )
            for line in stage_lines(name, s.get("outputs") or {}):
                st.markdown(f"<small>{line}</small>", unsafe_allow_html=True)
            if s.get("error"):
                st.error(s["error"])


def section_run() -> None:
    st.header("Zbiór i przebieg")
    health = call(api().health)
    if health is None:
        return
    st.session_state["health"] = health
    left, right = st.columns(2)
    with left.container(border=True):
        st.subheader("Nowy przebieg")
        st.caption(
            "Folder z materiałami na serwerze API (tylko do odczytu). Przykładowe dane: "
            f"`{health.get('examples')}`. Backend może ograniczać foldery (FTF_ALLOWED_ROOTS). "
            "13 materiałów organizatora: około 5 minut (OCR zrzutów). Przebieg uruchomiony tutaj nie ma dat "
            "rejestracji domen; przebieg do demo przygotuj wcześniej (docs/DEMO.md)."
        )
        folder = st.text_input("Folder z materiałami", value=health.get("examples") or "", key="data_folder")
        c1, c2 = st.columns(2)
        no_video = c1.checkbox("bez wideo (szybciej)", value=True)
        keep = c2.checkbox("zachowaj identyfikatory kampanii z rejestru", value=False)
        if st.button("Uruchom analizę", type="primary"):
            res = call(api().start_run, data=folder.strip(), no_video=no_video, keep_registry=keep)
            if res:
                st.session_state["run_id"] = res["id"]
                st.success(f"Uruchomiono przebieg {res['id']}.")
    with right.container(border=True):
        st.subheader("Istniejący przebieg")
        runs = call(api().runs) or []
        if not runs:
            st.caption("Brak przebiegów.")
        else:
            ids = [r["id"] for r in runs]
            labels = {
                r["id"]: f"{r['id']} · {STATUS_PL.get(r['status'], r['status'])} · "
                f"kampanii: {n_groups(r.get('campaigns'))} · {os.path.basename(str(r.get('source') or ''))}"
                for r in runs
            }
            cur = run_id()
            pick = st.selectbox("Przebieg", ids, index=ids.index(cur) if cur in ids else 0, format_func=labels.get)
            if st.button("Wybierz ten przebieg"):
                st.session_state["run_id"] = pick
    rid = run_id()
    if not rid:
        return
    st.subheader(f"Przepływ danych: {rid}")

    def live():
        run = call(api().run, rid)
        if run is None:
            return
        p = run.get("params") or {}
        st.caption(
            f"Status: **{STATUS_PL.get(run['status'], run['status'])}** · źródło: "
            f"`{p.get('data') or p.get('features')}` · utworzono {run.get('created_at')}"
        )
        show_stages(run)
        if run["status"] == "running":
            st.caption("Odświeżam co 2 s…")
        elif st.session_state.get("run_polling"):
            # the run just finished: rerun the whole page once, which also stops the polling
            st.session_state["run_polling"] = False
            st.rerun()
        elif run["status"] == "done":
            st.success("Gotowe. Przejdź do sekcji „Kampanie”.")

    status = (call(api().run, rid) or {}).get("status")
    st.session_state["run_polling"] = status == "running"
    st.fragment(live, run_every=2 if status == "running" else None)()


# ------------------------------------------------------------ 2. campaigns


def show_group_explanation(rid: str, gid: str, level: str) -> None:
    ex = call(api().explain_group, rid, gid, level)
    if not ex:
        return
    st.markdown(f"> {ex.get('sentence', '')}")
    common = ex.get("common") or []
    if common:
        st.markdown("**Co łączy członków**")
        st.dataframe(
            pd.DataFrame(
                [
                    dict(
                        wartość=c.get("text"),
                        dowód=c.get("label"),
                        członkowie=f"{c.get('members')} z {c.get('size')}",
                        rzadkość=c.get("rarity"),
                        tworzy_połączenie="tak" if c.get("primary") else "tylko potwierdza",
                    )
                    for c in common[:15]
                ]
            ),
            hide_index=True,
            width="stretch",
        )
    if ex.get("decided_by"):
        st.markdown(
            "**Co trzyma grupę:** "
            + "; ".join(f"{d['label']} ({d['links']} z {d['of']} połączeń)" for d in ex["decided_by"])
        )
    near = ex.get("nearest_other")
    if near:
        st.markdown(f"**Najbliżej z zewnątrz:** {near.get('sentence') or near.get('reason')}")


def section_campaigns() -> None:
    st.header("Kampanie")
    rid = need_finished_run()
    if not rid:
        return
    level = level_picker("lvl_campaigns")
    data = call(api().campaigns, rid, level)
    if not data:
        return
    groups = data["groups"]
    st.caption(
        f"{len(groups)} grup, {len(data['unlinked'])} materiałów bez grupy. Kliknij wiersz, żeby zobaczyć szczegóły."
    )
    if not groups:
        st.info("Na tym poziomie nie ma grup.")
        return
    df = pd.DataFrame(
        [
            {
                "id": g["id"],
                "rozmiar": g["size"],
                "pewność": CONF_PL.get(g["confidence"], g["confidence"]),
                "wynik": g["score"],
                "materiały": ", ".join(m["id"] for m in g.get("members") or []),
                "domeny": ", ".join(sorted({m.get("domain") or "–" for m in g.get("members") or []})),
                "dowody": ", ".join(g["families"]),
                "reprezentatywny": g.get("representative"),
                "najsłabsze połączenie": g.get("weakest_link"),
            }
            for g in groups
        ]
    )
    df = df.dropna(axis=1, how="all")  # older API versions leave representative / weakest link empty
    ev = st.dataframe(
        df, hide_index=True, width="stretch", on_select="rerun", selection_mode="single-row", key=f"grp_table_{level}"
    )
    rows = ev.selection.rows if ev and ev.selection else []
    gid = groups[rows[0]]["id"] if rows else st.session_state.get(f"group_{level}")
    if gid not in {g["id"] for g in groups}:
        gid = groups[0]["id"]
    st.session_state[f"group_{level}"] = gid
    detail = call(api().campaign, rid, gid, level)
    if not detail:
        return
    st.subheader(
        f"{gid}: {len(detail['members'])} materiałów, pewność "
        f"{CONF_PL.get(detail['confidence'], detail['confidence'])} ({fmt(detail['score'])})"
    )
    tl = detail.get("timeline") or {}
    c = st.columns(4)
    c[0].metric("Pierwsze przechwycenie", (tl.get("first_seen") or "–")[:10])
    c[1].metric("Ostatnie przechwycenie", (tl.get("last_seen") or "–")[:10])
    c[2].metric("Najwcześniejsza rejestracja domeny", (tl.get("first_registered") or "–")[:10])
    c[3].metric("Najpóźniejsza rejestracja domeny", (tl.get("last_registered") or "–")[:10])
    base = api().base
    st.markdown("**Członkowie**")
    for m in detail["members"]:
        with st.container(border=True):
            a, b = st.columns([1, 3])
            imgs = [x for x in (media_bytes(base, p) for p in (m.get("media") or [])[:3]) if x]
            if imgs:
                a.image(imgs[0], width="stretch")
            else:
                a.caption("brak obrazu")
            b.markdown(f"**{m['id']}** · `{m.get('domain') or '–'}`  \n{m.get('title') or ''}")
            b.caption(
                f"przechwycono: {(m.get('first_seen') or '–')[:10]} – {(m.get('last_seen') or '–')[:10]} · "
                f"rejestracja domeny: {(m.get('registered') or '–')[:10]} · cech: {m.get('n_features', '–')}"
            )
            if len(imgs) > 1:
                b.image(imgs[1:], width=120)
    st.markdown("**Wyjaśnienie grupy**")
    show_group_explanation(rid, gid, level)
    with st.expander(f"Materiały bez grupy ({len(data['unlinked'])})"):
        st.dataframe(pd.DataFrame(data["unlinked"]), hide_index=True, width="stretch")
    if data.get("registry_events"):
        with st.expander("Zdarzenia rejestru kampanii"):
            st.write(data["registry_events"])


# ------------------------------------------------------------ 3. graph and 4. link explanation


def show_link(ex: dict) -> None:
    status = ex.get("status", "")
    tone = (
        st.success if ex.get("linked") else (st.error if status in ("veto", "conflict", "cut_by_guard") else st.warning)
    )
    tone(f"{LINK_STATUS_PL.get(status, status)} · siła: {ex.get('strength', '–')}")
    st.markdown(f"> {ex.get('sentence', '')}")
    c = st.columns(4)
    c[0].metric("Waga", fmt(ex.get("weight")))
    c[1].metric("Waga przed progiem", fmt(ex.get("raw_weight")))
    c[2].metric("Próg", fmt(ex.get("threshold")))
    c[3].metric("Poziom", LEVELS.get(ex.get("level"), ex.get("level") or "–"))
    if not ex.get("linked"):
        if ex.get("reason"):
            st.markdown(f"**Dlaczego nie:** {ex['reason']}")
        if ex.get("missing"):
            st.markdown(f"**Czego brakuje do progu:** {ex['missing']}")

    def parts(title, items):
        if items:
            st.markdown(f"**{title}**")
            for p in items:
                vals = " · ".join((v.get("text") or str(v.get("value"))) for v in (p.get("values") or [])[:3])
                st.markdown(
                    f"- {p.get('text') or p.get('brief') or p.get('label')}"
                    + (f"  \n  <small>{vals}</small>" if vals else ""),
                    unsafe_allow_html=True,
                )

    a, b = st.columns(2)
    with a:
        parts("Rozstrzygające", ex.get("decisive"))
        if ex.get("linked") and not ex.get("decisive"):
            st.caption("Brak jednego rozstrzygającego dowodu: dowody są nadmiarowe.")
        parts("Wspierające", ex.get("supporting"))
    with b:
        parts("Przeciw (konflikty, weta)", ex.get("against"))
        ign = ex.get("ignored_common") or []
        if ign:
            st.markdown("**Wspólne, ale zbyt powszechne (pominięte)**")
            st.markdown(
                "  \n".join(
                    f"~~{v.get('text') or v.get('value')}~~ <small>({v.get('rarity', '')})</small>" for v in ign[:8]
                ),
                unsafe_allow_html=True,
            )
    rows = waterfall_rows(ex.get("waterfall") or [])
    if rows:
        st.markdown("**Jak powstała waga (wykres kaskadowy)**")
        for r in rows:
            r["rodzaj"] = KIND_PL.get(r["kind"], r["kind"])
        layers = [
            {
                "mark": "bar",
                "encoding": {
                    "y": {"field": "step", "type": "nominal", "sort": None, "title": None, "axis": {"labelLimit": 320}},
                    "x": {"field": "start", "type": "quantitative", "title": "waga"},
                    "x2": {"field": "end"},
                    "color": {
                        "field": "rodzaj",
                        "type": "nominal",
                        "title": "krok",
                        "scale": {"domain": [KIND_PL[k] for k in KIND_COLOR], "range": list(KIND_COLOR.values())},
                    },
                    "tooltip": [{"field": "step"}, {"field": "rodzaj"}, {"field": "delta"}],
                },
            }
        ]
        if ex.get("threshold"):
            layers.append(
                {
                    "mark": {"type": "rule", "color": "#c2362b", "strokeWidth": 2},
                    "encoding": {"x": {"datum": ex["threshold"], "type": "quantitative"}},
                }
            )
        st.vega_lite_chart(
            {"data": {"values": rows}, "height": max(120, 28 * len(rows)), "layer": layers}, width="stretch"
        )
        st.caption(f"Czerwona linia: próg {fmt(ex.get('threshold'))}.")
    ol = ex.get("other_levels")
    if ol:
        st.caption("Waga na innych poziomach: " + ", ".join(f"{LEVELS.get(k, k)} {fmt(v)}" for k, v in ol.items()))


def section_graph() -> None:
    st.header("Graf")
    rid = need_finished_run()
    if not rid:
        return
    level = level_picker("lvl_graph")
    c1, c2 = st.columns(2)
    show_all = c1.checkbox("pokaż też krawędzie poniżej progu", value=False)
    hide_single = c2.checkbox("ukryj materiały bez połączeń", value=True)
    with st.spinner("Wczytuję graf…"):
        g = call(api().graph, rid, level, linked_only=not show_all)
    if not g:
        return
    st.caption(
        f"{len(g['nodes'])} materiałów, {len(g['edges'])} krawędzi. Kolor: grupa; grubość: waga; "
        "czerwona przerywana: dowód przeciw."
    )
    components.html(graph_view.page(g, height=640, hide_singletons=hide_single), height=650)
    edges = sorted(g["edges"], key=lambda e: -e["weight"])
    if edges:
        opts = [f"{e['source']} ↔ {e['target']} (waga {fmt(e['weight'])})" for e in edges]
        k = st.selectbox("Wyjaśnij krawędź", range(len(opts)), format_func=lambda i: opts[i])
        e = edges[k]
        ex = call(api().explain_link, rid, e["source"], e["target"], level)
        if ex:
            show_link(ex)


def section_link() -> None:
    st.header("Dlaczego połączone?")
    rid = need_finished_run()
    if not rid:
        return
    level = level_picker("lvl_link")
    with st.spinner("Wczytuję materiały i pary…"):
        items = call(api().items, rid) or []
        g = call(api().graph, rid, level, linked_only=False) or {"edges": []}
    if len(items) < 2:
        st.info("Za mało materiałów.")
        return
    ids = [i["id"] for i in items]
    label = {i["id"]: f"{i['id']} · {i.get('domain') or ''} · {(i.get('title') or '')[:50]}" for i in items}
    linked = sorted((e for e in g["edges"] if e["linked"]), key=lambda e: -e["weight"])
    # a non-link example: a conflict or veto first, otherwise the strongest pair below the threshold
    against = sorted(
        (e for e in g["edges"] if not e["linked"] and e.get("conflict")), key=lambda e: -e["conflict"]
    ) or sorted((e for e in g["edges"] if not e["linked"]), key=lambda e: -e["weight"])
    b1, b2, _ = st.columns([1, 1, 2])
    if b1.button("Przykład: połączenie", disabled=not linked) and linked:
        st.session_state["pair_a"], st.session_state["pair_b"] = linked[0]["source"], linked[0]["target"]
    if b2.button("Przykład: brak połączenia (weto)", disabled=not against) and against:
        st.session_state["pair_a"], st.session_state["pair_b"] = against[0]["source"], against[0]["target"]
    for key, default in (("pair_a", ids[0]), ("pair_b", ids[1])):
        if st.session_state.get(key) not in ids:
            st.session_state[key] = default
    c1, c2 = st.columns(2)
    a = c1.selectbox("Materiał A", ids, format_func=label.get, key="pair_a")
    b = c2.selectbox("Materiał B", ids, format_func=label.get, key="pair_b")
    if a == b:
        st.warning("Wybierz dwa różne materiały.")
        return
    with st.spinner("Liczę wyjaśnienie…"):
        ex = call(api().explain_link, rid, a, b, level)
    if ex:
        show_link(ex)


# ------------------------------------------------------------ 5. new material


def item_name(it: dict) -> str:
    """How a new material is named on screen: `new` is the API's folder for loose files."""
    src = it.get("extracted_from") or "–"
    if src == "new":
        return "przesłane pliki"
    return src


def show_assignment(res: dict, level: str) -> None:
    for cap in res.get("captures") or []:
        if cap.get("ok"):
            st.caption(
                f"Otwarto {cap['url']} → {cap.get('final')} (HTTP {cap.get('status')}, {cap.get('seconds')} s): "
                f"{', '.join(cap.get('saved') or [])}"
            )
        else:
            st.warning(f"Nie udało się otworzyć {cap['url']}: {cap.get('error')}. Użyto samego adresu.")
    rows = []
    for it in res.get("items", []):
        lv = (it.get("levels") or {}).get(level) or {}
        ex = lv.get("explanation") or {}
        rows.append(
            {
                "materiał": item_name(it),
                "wejście": INPUT_PL.get(it.get("input"), it.get("input")),
                "tytuł": (it.get("title") or "")[:80],
                "decyzja": DECISION_PL.get(lv.get("decision"), lv.get("decision") or "–"),
                "grupa": group_name(lv),
                "wynik": lv.get("score"),
                "drugi kandydat": ex.get("runner_up_group") or "–",
                "drugi wynik": ex.get("runner_up"),
                "próg": ex.get("threshold"),
            }
        )
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")
    base = api().base
    for it in res.get("items", []):
        lv = (it.get("levels") or {}).get(level) or {}
        ex = lv.get("explanation") or {}
        dec = lv.get("decision")
        icon = {"attach": "🟢", "ambiguous": "🟡", "new": "⚪"}.get(dec, "▫️")
        with st.expander(
            f"{icon} {item_name(it)} → {DECISION_PL.get(dec, dec)} {group_name(lv) if dec != 'new' else ''}",
            expanded=len(res.get("items", [])) <= 3,
        ):
            st.markdown(f"> {ex.get('sentence', '')}")
            st.caption(
                f"wynik {fmt(ex.get('score'))} · drugi kandydat {ex.get('runner_up_group') or '–'} "
                f"({fmt(ex.get('runner_up'))}) · margines {fmt(ex.get('margin'))} "
                f"(niejednoznaczne poniżej {fmt(ex.get('ambiguity_margin'))}) · próg {fmt(ex.get('threshold'))}"
            )
            other = {
                LEVELS[k]: DECISION_PL.get(v.get("decision"), v.get("decision"))
                + (f" {group_name(v)}" if v.get("decision") != "new" else "")
                for k, v in (it.get("levels") or {}).items()
                if k in LEVELS
            }
            st.caption("Na innych poziomach: " + ", ".join(f"{k}: {v}" for k, v in other.items()))
            if it.get("errors"):
                st.warning("Uwagi ekstrakcji: " + "; ".join(map(str, it["errors"]))[:500])
            st.caption("Cechy: " + (", ".join(it.get("feature_types") or []) or "brak"))
            imgs = [x for x in (media_bytes(base, p) for p in (it.get("media") or [])[:3]) if x]
            if imgs:
                st.image(imgs, width=160)
            if ex.get("best_link"):
                st.markdown("**Najlepsze połączenie z opublikowanym materiałem**")
                show_link(ex["best_link"])
    batch = (res.get("batch_groups") or {}).get(level) or []
    if batch:
        st.subheader("Grupy wśród nowych materiałów")
        for bg in batch:
            kind = (
                "Proponowana nowa kampania"
                if bg.get("decision") == "new_campaign"
                else f"Dołączają do znanych: {', '.join(bg.get('known_groups') or [])}"
            )
            with st.container(border=True):
                st.markdown(
                    f"**{kind}**: {bg['size']} materiałów, pewność "
                    f"{CONF_PL.get(bg.get('confidence'), bg.get('confidence'))} ({fmt(bg.get('score'))}), "
                    f"dowody: {', '.join(bg.get('families') or [])}"
                )
                st.caption("Członkowie: " + ", ".join(bg.get("members") or []))
                for ln in (bg.get("links") or [])[:5]:
                    st.markdown(f"- {ln.get('sentence')}")
    elif len(res.get("items", [])) > 1:
        st.caption("Nowe materiały nie tworzą między sobą grupy na tym poziomie.")


def section_new() -> None:
    st.header("Nowy materiał")
    rid = need_finished_run()
    if not rid:
        return
    st.caption(
        "Każdy materiał dostaje decyzję wobec kampanii z wybranego przebiegu: dołącz, niejednoznaczne "
        "albo nowa grupa. Domyślnie adresy **nie są otwierane**: liczy się sam napis (domena, ścieżka, "
        "parametry). Po zaznaczeniu „otwórz stronę” adres jest raz otwierany w przeglądarce bez interfejsu "
        "(tylko publiczne adresy, bez pobierania plików) i zapisywany jako HTML + HAR + zrzut ekranu."
    )
    urls = st.text_area(
        "Adres, domena albo nazwa produktu (po jednej w wierszu)",
        placeholder="https://zysk-alpha.example/oferta\nnowa-domena.example\nSuplement Y",
    )
    files = st.file_uploader(
        "Pliki: zrzut ekranu, HAR, HTML, MHTML, wideo (jeden materiał albo partia)", accept_multiple_files=True
    )
    c1, c2, c3 = st.columns(3)
    separate = c1.checkbox("każdy plik to osobny materiał (partia)", value=len(files or []) > 1)
    no_video = c2.checkbox("bez wideo (szybciej)", value=True)
    fetch = c3.checkbox(
        "otwórz stronę pod adresem",
        value=False,
        help="Otwiera stronę oszustwa z Twojej sieci (ok. 20 s na adres, najwyżej 10 adresów).",
    )
    if st.button("Przypisz", type="primary"):
        st.session_state.pop("assign_result", None)  # never show an old decision under a new error
        if not (urls or "").strip() and not files:
            st.warning("Wklej adres lub nazwę albo dodaj pliki.")
        else:
            payload = [(f.name, f.getvalue()) for f in files or []]
            with st.spinner("Analizuję i przypisuję…"):
                res = call(
                    api().assign, rid, files=payload, urls=urls, separate=separate, no_video=no_video, fetch=fetch
                )
            if res:
                st.session_state["assign_result"] = res
    res = st.session_state.get("assign_result")
    if res:
        level = level_picker("lvl_new")
        show_assignment(res, level)


# ------------------------------------------------------------ 6. ad library discovery


def show_discover_summary(sm: dict) -> None:
    """The structured result of a discovery job (summary.json): counts, then the groups new ads joined or formed."""
    lvl = LEVELS.get(sm.get("level"), sm.get("level") or "kampania")
    c = st.columns(4)
    c[0].metric("Reklamy", fmt(sm.get("ads")))
    c[1].metric("Nowe reklamy", fmt(sm.get("new_ads")))
    c[2].metric("Dołączyły do znanych grup", len(sm.get("attached") or []))
    c[3].metric("Nowe grupy", len(sm.get("formed") or []))
    if sm.get("blocked"):
        st.warning(f"Meta przerwała wyszukiwanie: {sm['blocked']}")
    if sm.get("ads") and not sm.get("new_ads"):
        st.info("Wszystkie znalezione reklamy były już w zbiorze z wcześniejszych wyszukiwań.")
    for title, key in ((f"Nowe reklamy dołączone do znanych grup ({lvl})", "attached"), ("Nowe grupy", "formed")):
        entries = sm.get(key) or []
        if not entries:
            continue
        st.markdown(f"**{title}**")
        for e in entries[:10]:
            with st.container(border=True):
                st.markdown(
                    f"**{e.get('group')}**: {e.get('size')} reklam (nowe: {len(e.get('new') or [])}, znane: "
                    f"{len(e.get('known') or [])}), stron reklamodawców: {e.get('pages')}, pewność "
                    f"{CONF_PL.get(e.get('confidence'), e.get('confidence'))}; dowody: "
                    f"{', '.join(e.get('families') or [])}"
                )
                if e.get("page_names"):
                    st.caption("Strony: " + "; ".join(e["page_names"]))
                if e.get("landing_domains"):
                    st.caption("Domeny docelowe (nieotwierane): " + ", ".join(e["landing_domains"]))
                if e.get("sample_text"):
                    st.caption(f"Tekst: {str(e['sample_text'])[:200]}")


def section_discover() -> None:
    st.header("Wyszukiwanie w bibliotece reklam")
    st.caption(
        "Przeszukuje publiczną bibliotekę reklam Meta (headless Chromium na serwerze API). Strony docelowe "
        "reklam nie są otwierane. Wynik dopisuje reklamy do zbioru wyszukiwania i pokazuje, które dołączyły "
        "do znanych kampanii."
    )
    kw = st.text_area("Słowa kluczowe (po jednym w wierszu)", value="Sweet Bonanza")
    c = st.columns(3)
    days = c[0].number_input("Ostatnie dni", 1, 90, 14)
    max_total = c[1].number_input("Najwięcej reklam", 5, 500, 20)
    no_video = c[2].checkbox("bez wideo", value=True)
    if st.button("Szukaj", type="primary"):
        keywords = [k.strip() for k in kw.splitlines() if k.strip()]
        if not keywords:
            st.warning("Podaj co najmniej jedno słowo kluczowe.")
        else:
            res = call(api().start_discover, keywords, days=int(days), max_total=int(max_total), no_video=no_video)
            if res:
                st.session_state["discover"] = res
    job = st.session_state.get("discover")
    if not job:
        return

    def live():
        s = call(api().discover_status, job["id"])
        if s is None:
            return
        st.markdown(
            f"Zadanie `{job['id']}` · status: **{STATUS_PL.get(s['status'], s['status'])}** · "
            f"słowa: {', '.join(s.get('keywords') or [])}"
        )
        log = s.get("log_tail") or ""
        summary = s.get("summary") or None
        sec = "" if summary else attached_section(log).replace("## ", "#### ")
        if s["status"] == "running":
            st.caption("Odświeżam co 3 s… Wyszukiwanie trwa od kilkunastu sekund do około 2 minut.")
        elif st.session_state.get("discover_polling"):
            # the job just finished: rerun the whole page once (enables the button below, stops polling)
            st.session_state["discover_polling"] = False
            st.rerun()
        elif s["status"] == "failed":
            st.error(
                "Wyszukiwanie się nie powiodło (sieć, brak Chromium albo blokada Meta). Szczegóły w logu. "
                "Plan awaryjny: analizuj reklamy zebrane wcześniej przyciskiem poniżej."
            )
        if summary:
            show_discover_summary(summary)
        elif sec:
            st.markdown("**Co znaleziono**")
            st.markdown(sec)
        elif s["status"] == "done":
            facts = [ln for ln in log.splitlines() if ln.startswith(("Queries:", "Per query:", "[run_once]"))]
            if facts:
                st.markdown("  \n".join(facts[-4:]))
            st.info(
                "Pełne podsumowanie (które reklamy dołączyły do znanych kampanii) nie zmieściło się w końcówce "
                "logu, którą zwraca API. Jest w pliku summary.md wyszukiwania na serwerze. Reklamy można "
                "przeanalizować przyciskiem poniżej albo wkleić adres ich strony docelowej w „Nowy materiał”."
            )
        with st.expander("Log", expanded=not (sec or summary)):
            st.code(log[-3000:] or "(start…)", language=None)

    status = (call(api().discover_status, job["id"]) or {}).get("status")
    st.session_state["discover_polling"] = status == "running"
    st.fragment(live, run_every=3 if status == "running" else None)()
    health = st.session_state.get("health") or call(api().health) or {}
    if health.get("discover_features") and st.button(
        "Analizuj znalezione reklamy (nowy przebieg)", disabled=status == "running"
    ):
        res = call(api().start_run, features=health["discover_features"], keep_registry=True)
        if res:
            st.session_state["run_id"] = res["id"]
            st.success(
                f"Uruchomiono przebieg {res['id']} na reklamach z wyszukiwania. Postęp w sekcji „Zbiór i przebieg”."
            )


# ------------------------------------------------------------ 7. export


def section_export() -> None:
    st.header("Eksport")
    rid = need_finished_run()
    if not rid:
        return
    run = call(api().run, rid) or {}
    group = next((s for s in run.get("stages", []) if s["name"] == "group"), {})
    link = next((s for s in run.get("stages", []) if s["name"] == "link"), {})
    ingest = next((s for s in run.get("stages", []) if s["name"] == "ingest"), {})
    out = group.get("outputs") or {}
    c = st.columns(5)
    c[0].metric("Materiały", (ingest.get("outputs") or {}).get("items", "–"))
    for col, lv in zip(c[1:], LEVELS, strict=True):
        col.metric(f"Grupy: {LEVELS[lv]}", (out.get(lv) or {}).get("groups", "–"))
    lc = (link.get("outputs") or {}).get("campaign") or {}
    st.caption(
        f"Poziom kampanii: {lc.get('linked', '–')} połączeń z {lc.get('pairs_with_evidence', '–')} par z "
        f"dowodami; {lc.get('blocked_by_conflict', '–')} zablokowanych dowodem przeciw; "
        f"{lc.get('cut_by_guard', '–')} przeciętych mostów."
    )
    produced = {a for s in run.get("stages", []) for a in (s.get("artifacts") or [])}
    files = [
        ("06_report/dataset.csv", "Zbiór wzbogacony (CSV)", "text/csv"),
        ("06_report/dataset.jsonl", "Zbiór wzbogacony (JSONL)", "application/x-ndjson"),
        ("06_report/explanations.json", "Wyjaśnienia (JSON)", "application/json"),
        ("06_report/report.md", "Raport (Markdown)", "text/markdown"),
        ("05_group/graph.json", "Graf dowodów (JSON)", "application/json"),
    ]
    cols = st.columns(len(files))
    for col, (path, title, mime) in zip(cols, files, strict=True):
        if path not in produced:
            col.caption(f"{title}: brak w tym przebiegu")
            continue
        try:
            body = api().artifact(rid, path)
        except ApiError as exc:
            col.caption(f"{title}: {exc}")
            continue
        col.download_button(title, body, file_name=f"{rid}_{os.path.basename(path)}", mime=mime, key=f"dl_{path}")
    if not {"06_report/dataset.csv", "06_report/dataset.jsonl"} & produced:
        st.warning("Ten przebieg powstał przed dodaniem eksportu zbioru (dataset.*). Uruchom nowy przebieg.")
    first = next((p for p, _, _ in files if p in produced), None)
    if first:
        st.caption(f"Te same pliki bezpośrednio z API, np. `{api().url(f'/api/runs/{rid}/artifacts/{first}')}`")
    if "06_report/report.md" in produced:
        with st.expander("Raport przebiegu"):
            try:
                st.markdown(api().artifact(rid, "06_report/report.md").decode("utf-8", "replace"))
            except ApiError as exc:
                st.error(str(exc))


# ------------------------------------------------------------ main

PAGES = {
    "Zbiór i przebieg": section_run,
    "Kampanie": section_campaigns,
    "Graf": section_graph,
    "Dlaczego połączone?": section_link,
    "Nowy materiał": section_new,
    "Wyszukiwanie w bibliotece reklam": section_discover,
    "Eksport": section_export,
}


def main() -> None:
    st.set_page_config(page_title="Follow the Fake", page_icon="🕵️", layout="wide")
    with st.sidebar:
        st.title("Follow the Fake")
        st.caption("Łączy reklamy i strony oszustw w kampanie i wyjaśnia każde połączenie.")
        section = st.radio("Sekcja", SECTIONS, key="section")
        st.divider()
        st.text_input("Adres API", value=os.environ.get("FTF_API_URL", "http://localhost:8000"), key="api_url")
        slot = st.empty()
    PAGES[section]()
    slot.caption(f"Przebieg: `{run_id() or 'nie wybrano'}`")


if __name__ == "__main__":
    main()
