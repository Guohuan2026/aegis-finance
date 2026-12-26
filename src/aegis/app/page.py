"""The app page (M4 slice 8b, M6 increment 4; Codex AAB, BAW; D-171, D-173, D-240): Hershey's approved case first, then
the issuer monitor with its simulated book.

Run from the repository root: `streamlit run src/aegis/app/page.py` (local only: `.streamlit/config.toml` keeps it on
this Mac and sends no usage statistics). It is read-only: what a visitor picks is looked up in figures that were
computed, checked and logged before, and only a grid cell's distance from the base case is worked out. The figures come
from `aegis.app.case` and `aegis.app.views`, which refuse files that are not the logged ones. The two parts stand alone:
a part that is refused shows its error and no figure, and the other part still works. Exposures are SIMULATED.
"""

from __future__ import annotations

import altair as alt
import streamlit as st

from aegis.app import case, views


def plain(text: str) -> str:
    """Text for a place that reads markdown: a pair of dollar signs would turn into a formula."""
    return text.replace("$", r"\$")


def table(rows: list[dict], *words: str) -> None:
    """A whole table; its figures stand to the right, the columns named in `words` to the left."""
    figures = [k for k in rows[0] if k not in words]
    st.dataframe(rows, hide_index=True, height="content",
                 column_config={k: st.column_config.Column(alignment="right") for k in figures})  # fmt: skip


def chart(rows: list[dict]) -> alt.Chart:
    """The base case, and a scenario beside it: always in this order, so each keeps its colour (the theme's)."""
    names = [k for k in rows[0] if k != "Year"]
    data = [{"Year": r["Year"], "Case": n, "Value": r[n]} for r in rows for n in names]
    return alt.Chart(alt.Data(values=data)).mark_line(point=alt.OverlayMarkDef(size=60)).encode(
        x=alt.X("Year:O", title=None, axis=alt.Axis(labelAngle=0)),
        y=alt.Y("Value:Q", title=None, scale=alt.Scale(zero=True)),
        color=alt.Color("Case:N", title=None, scale=alt.Scale(domain=names),
                        legend=alt.Legend(orient="top") if len(names) > 1 else None),
        tooltip=["Case:N", "Year:O", alt.Tooltip("Value:Q", title="$ millions", format=",.1f")])  # fmt: skip


def show_case() -> None:
    try:
        c = case.load()
    except case.CaseError as exc:
        st.error(f"The Hershey case cannot be shown: {exc}")
        return
    st.warning("\n\n".join(case.LABELS))
    st.header("The Hershey Company: value, cash and credit")
    st.caption(f"Data as of {c['as_of']}. Figures as approved.")
    for col, h in zip(st.columns(len(c["headline"])), c["headline"], strict=True):
        col.metric(plain(h["label"]), h["value"])
        col.caption(plain(h["note"]))

    st.subheader("What if the business does worse?")
    names = [s["name"] for s in c["scenarios"]]
    picked = st.segmented_control("Scenario", names, default=names[0], required=True)
    s = c["scenarios"][names.index(picked)]
    st.markdown(f"**{s['name']}.** {plain(s['about'])}")
    st.warning(case.UNVALIDATED)
    for col, (label, rows) in zip(st.columns(len(s["charts"])), s["charts"].items(), strict=True):
        col.markdown(f"**{label}**, \\$ millions")
        col.altair_chart(chart(rows), width="stretch", height=280)
        if len(rows[0]) == 3 and all(r["Base"] == r[s["name"]] for r in rows):  # one line hides the other
            col.caption("The same as in the base case.")
    st.markdown("**Cash and credit under this scenario**")
    table(s["measures"], "Measure", *(k for k in s["measures"][0] if k.startswith("When")))
    st.caption(case.REVOLVER)
    st.markdown("**The forecast, year by year**")
    table(s["forecast"], "$ millions")

    st.subheader("What if the assumptions are different?")
    st.write(f"Each grid holds 25 valuations around the base case, all at {c['valued_at']} and computed in advance. "
             "Move the sliders to look one up; the page only subtracts the base case.")  # fmt: skip
    for n, (col, g) in enumerate(zip(st.columns(len(c["grids"])), c["grids"], strict=True)):
        with col.container(border=True):
            st.markdown(f"**{g['title']}**")
            row = st.select_slider(g["row"], g["rows"], value=g["rows"][g["base"][0]], key=f"row {n}")
            across = st.select_slider(g["col"], g["cols"], value=g["cols"][g["base"][1]], key=f"col {n}")
            cell = g["cells"][g["rows"].index(row)][g["cols"].index(across)]
            st.metric("Modelled value per share", cell["value"], cell["change"], delta_color="off", delta_arrow="off")
            with st.expander("All 25 values"):
                corner = f"{g['row']} ↓ {g['col']} →"
                table([{corner: at} | {k: v["value"] for k, v in zip(g["cols"], line, strict=True)}
                       for at, line in zip(g["rows"], g["cells"], strict=True)], corner)  # fmt: skip

    st.subheader("Credit ratios, reported and modelled")
    table(c["credit"], "Year", "Basis")
    with st.expander("Where these figures come from"):
        st.write("Each figure is an approved result of this project's run log. `aegis reproduce` rebuilds all of them "
                 "from the public files in `data/public`, without a key or a network.")  # fmt: skip
        st.dataframe(c["sources"], hide_index=True)


def show_monitor(tabs) -> None:
    try:
        ex = views.load(views.FOLDER, views.LOG, views.EXPORT)
        watch, book, quality = views.watchlist(ex), views.book(ex), views.quality(ex)
    except views.ExportError as exc:
        for tab in tabs:
            tab.error(f"The export cannot be shown: {exc}")
        return
    for tab in tabs:
        tab.warning("\n\n".join(watch["banner"]))
        tab.caption(f"Run-log entry {ex.entry_id[:12]}, as of {views.EXPORT.as_of}. Figures as logged; nothing is "
                    "recomputed.")  # fmt: skip
    watch_tab, issuer_tab, book_tab, quality_tab = tabs

    with watch_tab:
        for col, (state, n) in zip(st.columns(len(watch["counts"])), watch["counts"].items(), strict=True):
            col.metric(state, n)
        st.dataframe(watch["rows"], hide_index=True)

    with issuer_tab:
        names = {r["issuer_key"]: f"{r['name']} ({'reference' if r['reference'] else r['watch_state']})"
                 for r in watch["rows"]}  # fmt: skip
        key = st.selectbox("Issuer", list(names), format_func=names.get)
        one = views.issuer(ex, key)
        st.subheader(one["issuer"]["name"])
        why = one["watch"]["watch_why"]
        st.write(f"Watch state: **{one['watch']['watch_state']}**" + (f" ({why})" if why else ""))
        st.markdown("**Signals S1 to S7**")
        st.dataframe(one["signals"], hide_index=True)
        st.markdown("**Treasury figures** (unavailable values stay empty, never zero)")
        if one["treasury"]:
            st.dataframe(one["treasury"], hide_index=True)
        else:
            st.info("No treasury figures in the export for this issuer.")
        st.markdown("**Simulated facilities**")
        if one["exposures"]:
            st.dataframe(one["exposures"], hide_index=True)
        else:
            st.info("No simulated facilities: the reference issuer has no book.")

    with book_tab:
        st.markdown("**SIMULATED** totals by watch state (USD): not real positions, not a loss estimate.")
        st.dataframe(book["rows"], hide_index=True)
        st.markdown("The same book by whether the issuer **counts for G4** or was only admitted.")
        st.dataframe(book["by_count"], hide_index=True)

    with quality_tab:
        cols = st.columns(4)
        cols[0].metric("Admitted issuers", quality["admitted"])
        cols[1].metric("Monitor-eligible issuers", quality["eligible"])
        cols[2].metric("Counted after input QA", quality["final_count"])
        cols[3].metric("Treasury values unavailable", f"{quality['unavailable']} of {quality['values']}")
        st.dataframe(quality["rows"], hide_index=True)
        st.markdown("**Sources** (run-log entries)")
        st.dataframe([{"source": k, "entry": v} for k, v in quality["sources"].items()], hide_index=True)
        st.caption("DAX measures unverified: Power BI cannot run on macOS (L129).")


st.set_page_config(page_title="Aegis Finance", layout="wide")
st.title("Aegis Finance")
st.caption("Corporate credit, valuation and issuer monitoring. This page only reads figures that were computed, "
           "checked and logged before.")  # fmt: skip
case_tab, *monitor_tabs = st.tabs(["Hershey case", "Watchlist", "Issuer", "Simulated book", "Data quality"])
with case_tab:
    show_case()
show_monitor(monitor_tabs)
