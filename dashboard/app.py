"""Streamlit dashboard for GenAI Inventory Assistant.
It only talks to the FastAPI backend (API_URL); it never opens the database itself."""
import io
import os
from datetime import date

import altair as alt
import pandas as pd
import requests
import streamlit as st

API = os.getenv("API_URL", "http://localhost:8000")

# colours: slate-teal background, turmeric accent, leaf green / chilli red for status
INK, PANEL, LINE, TEXT, MUTED = "#13212B", "#1B2D38", "#2A4250", "#EAE6DA", "#93A7B0"
TURMERIC, LEAF, CHILLI, SKY = "#F2B33D", "#6CC28A", "#EF6B57", "#6FB3D2"

HERE = os.path.dirname(os.path.abspath(__file__))
st.set_page_config(page_title="Inventory Assistant", page_icon=os.path.join(HERE, "static", "favicon.png"), layout="wide")

# fonts are bundled in dashboard/static/fonts, so they also work offline
FONT_FACES = "".join(
    f"@font-face {{font-family:'{family}';src:url('app/static/fonts/{file}-latin-{w}-normal.woff2') format('woff2');"
    f"font-weight:{w};font-display:swap;}}"
    for family, file, weights in [("Bricolage Grotesque", "bricolage-grotesque", (600, 700, 800)),
                                  ("Manrope", "manrope", (400, 500, 600, 700))]
    for w in weights)

st.markdown(f"""
<style>
{FONT_FACES}
html, body, p, li, label, input, textarea, button, [data-testid="stMarkdownContainer"] {{
    font-family: 'Manrope', sans-serif;}}
h1, h2, h3, .display {{font-family: 'Bricolage Grotesque', sans-serif !important; letter-spacing: -0.015em;}}
.block-container {{padding-top: 2.6rem; padding-bottom: 3rem; max-width: 1280px;}}
[data-testid="stSidebar"] {{background: #0F1B23; border-right: 1px solid {LINE};}}
button[kind="primary"] {{color: {INK} !important; font-weight: 700;}}
button[kind="primary"] p {{color: {INK} !important;}}

/* page header */
.pagehead {{border-bottom: 1px solid {LINE}; padding-bottom: 14px; margin-bottom: 22px;}}
.pagehead h1 {{font-size: 2.4rem; font-weight: 800; margin: 0; padding: 0; color: {TEXT};}}
.pagehead p {{color: {MUTED}; margin: 4px 0 0 0;}}

/* stat strip: one panel, four numbers */
.strip {{display: grid; grid-template-columns: repeat(4, 1fr); background: {PANEL}; border: 1px solid {LINE};
         border-radius: 10px; margin-bottom: 18px;}}
.strip > div {{padding: 16px 20px; border-left: 1px solid {LINE};}}
.strip > div:first-child {{border-left: none;}}
.strip .label {{color: {MUTED}; font-size: .86rem;}}
.strip .num {{font-family: 'Bricolage Grotesque', sans-serif; font-size: 2.3rem; font-weight: 700; line-height: 1.1;
              color: {TEXT}; margin-top: 4px;}}
.dot {{display: inline-block; width: 9px; height: 9px; border-radius: 50%; margin-right: 7px; vertical-align: middle;}}

/* draft cards, edge colour = status */
[class*="st-key-draft-"] {{background: {PANEL}; border: 1px solid {LINE}; border-radius: 10px; padding: 14px 18px;
                          box-sizing: border-box;}}
[class*="st-key-draft-pending"] {{border-left: 5px solid {TURMERIC};}}
[class*="st-key-draft-approved"] {{border-left: 5px solid {LEAF};}}
[class*="st-key-draft-rejected"] {{border-left: 5px solid {CHILLI};}}
[class*="st-key-alert-"] {{background: {PANEL}; border: 1px solid {LINE}; border-radius: 10px; padding: 12px 18px; box-sizing: border-box;}}
[class*="st-key-alert-critical"] {{border-left: 5px solid {CHILLI};}}
[class*="st-key-alert-warning"] {{border-left: 5px solid {TURMERIC};}}
.qty {{font-family: 'Bricolage Grotesque', sans-serif; font-size: 1.9rem; font-weight: 700; color: {TURMERIC}; line-height: 1;}}

/* panels used on the overview and import pages */
.st-key-plan-panel, .st-key-import-stock, .st-key-import-sales {{background: {PANEL}; border: 1px solid {LINE};
       border-radius: 10px; padding: 18px; box-sizing: border-box;}}
.st-key-plan-panel [data-testid="stElementContainer"], .st-key-import-stock [data-testid="stElementContainer"],
.st-key-import-sales [data-testid="stElementContainer"] {{width: 100% !important; max-width: 100%;}}
.step {{font-family: 'Bricolage Grotesque', sans-serif; color: {TURMERIC}; font-size: 2rem; font-weight: 800; line-height: 1;}}
.brand {{font-family: 'Bricolage Grotesque', sans-serif; font-size: 1.45rem; font-weight: 800; color: {TEXT}; line-height: 1.15;}}
.brand span {{display: inline-block; width: 12px; height: 12px; background: {TURMERIC}; border-radius: 3px; margin-right: 8px;}}
</style>
""", unsafe_allow_html=True)


# ---------------------------------------------------------------- helpers
def api(path, method="get", **kwargs):
    """Call the backend and return JSON, or show a readable error and return None."""
    try:
        response = requests.request(method, f"{API}{path}", timeout=60, **kwargs)
        if response.status_code >= 400:
            detail = response.json().get("detail", response.text) if response.headers.get("content-type", "").startswith("application/json") else response.text
            st.error(f"Request failed ({response.status_code}): {detail}")
            return None
        return response.json()
    except requests.RequestException:
        st.error(f"Could not reach the API at {API}. Is the backend running?")
        return None


def backend_online():
    try:
        return requests.get(f"{API}/health", timeout=3).ok
    except requests.RequestException:
        return False


def go_to(page):
    st.session_state.page = page


def page_header(title, subtitle):
    st.markdown(f"<div class='pagehead'><h1>{title}</h1><p>{subtitle}</p></div>", unsafe_allow_html=True)


def stat_strip(items):
    """One panel with up to four numbers. items = [(label, value, dot_colour_or_None), ...]"""
    cells = "".join(
        f"<div><div class='label'>{(f'<span class=dot style=background:{c}></span>' if c else '')}{label}</div>"
        f"<div class='num'>{value}</div></div>" for label, value, c in items)
    st.markdown(f"<div class='strip'>{cells}</div>", unsafe_allow_html=True)


def dark_chart(chart):
    """Shared chart styling so every chart matches the page."""
    return (chart.configure(background="transparent", font="Manrope")
            .configure_axis(labelColor=MUTED, titleColor=MUTED, gridColor=LINE, domainColor=LINE, tickColor=LINE)
            .configure_legend(labelColor=TEXT, orient="top", title=None)
            .configure_view(strokeWidth=0))


PAGES = ["Overview", "Alerts", "Approvals", "Assistant", "Import data"]

# ---------------------------------------------------------------- sidebar
with st.sidebar:
    st.markdown("<div class='brand'><span></span>Inventory Assistant</div>", unsafe_allow_html=True)
    st.caption("Stock, demand and reorders for your shop")
    page = st.radio("Menu", PAGES, key="page", label_visibility="collapsed")
    st.divider()
    horizon = st.slider("Forecast period (days)", min_value=7, max_value=28, value=14, step=7)
    st.divider()
    online = backend_online()
    status = api("/api/status") if online else None
    st.markdown(f"<span class=dot style=background:{LEAF if online else CHILLI}></span>"
                f"{'Connected' if online else 'Backend offline'}", unsafe_allow_html=True)
    if st.button("Refresh", use_container_width=True):
        st.rerun()

if not online:
    page_header("Inventory Assistant", "The dashboard can't reach the backend.")
    st.error(f"Nothing is answering at {API}. Start the backend, then press Refresh.")
    st.code("cd api\npython -m uvicorn app:app --host 127.0.0.1 --port 8000", language="bash")
    st.stop()

forecasts = api(f"/api/forecasts?horizon_days={horizon}") or []
drafts = api("/api/drafts") or []
pending = [d for d in drafts if d["status"] == "pending"]

# ================================================================ OVERVIEW
if page == "Overview":
    page_header("Inventory overview", f"Forecast for the next {horizon} days, from {date.today():%A %d %B}.")
    if not forecasts:
        st.info("No products yet. Import your stock list to get started.")
        st.button("Go to Import data", on_click=go_to, args=("Import data",))
        st.stop()

    frame = pd.DataFrame(forecasts)
    frame["per_day"] = frame.forecast_quantity / horizon
    frame["days_left"] = (frame.on_hand / frame.per_day.where(frame.per_day > 0)).round(1)
    frame["days_text"] = frame.days_left.map(lambda d: "no sales yet" if pd.isna(d) else f"{d:.1f}")
    frame["status"] = "OK"
    frame.loc[frame.days_left <= frame.lead_time_days, "status"] = "Reorder soon"
    frame.loc[frame.on_hand <= frame.safety_stock, "status"] = "Low"
    low = frame[frame.on_hand <= frame.safety_stock]

    stat_strip([("Products", len(frame), None),
                ("Below safety stock", len(low), CHILLI if len(low) else LEAF),
                ("Drafts to approve", len(pending), TURMERIC if pending else None),
                (f"Expected sales, {horizon} days", int(frame.forecast_quantity.sum()), None)])
    if len(low):
        st.warning("Low stock: " + ", ".join(f"**{r['name']}** ({r['on_hand']} left, safety stock {r['safety_stock']})"
                                             for _, r in low.iterrows()))

    status_scale = alt.Scale(domain=["Low", "Reorder soon", "OK"], range=[CHILLI, TURMERIC, LEAF])
    left, right = st.columns([1, 1], gap="large")
    with left:
        st.subheader("How long will the stock last?")
        runway = frame.dropna(subset=["days_left"]).sort_values("days_left")
        order = runway.name.tolist()
        bars = alt.Chart(runway).mark_bar(cornerRadiusEnd=3, size=16).encode(
            y=alt.Y("name:N", title=None, sort=order), x=alt.X("days_left:Q", title="Days of stock left"),
            color=alt.Color("status:N", scale=status_scale, legend=alt.Legend(title=None)),
            tooltip=[alt.Tooltip("name", title="Product"), alt.Tooltip("days_left", title="Days left"),
                     alt.Tooltip("lead_time_days", title="Delivery takes (days)")])
        ticks = alt.Chart(runway).mark_tick(color=TEXT, thickness=2, size=24).encode(
            y=alt.Y("name:N", sort=order), x="lead_time_days:Q")
        st.altair_chart(dark_chart((bars + ticks).properties(height=290)), use_container_width=True)
        st.caption("The white mark is the supplier's delivery time. A bar that ends before its mark runs out "
                   "before a new delivery can arrive.")
    with right:
        st.subheader("Stock vs expected sales")
        long = frame.melt(id_vars="name", value_vars=["on_hand", "forecast_quantity"], var_name="measure", value_name="units")
        long["measure"] = long.measure.map({"on_hand": "In stock", "forecast_quantity": f"Expected sales ({horizon} days)"})
        grouped = alt.Chart(long).mark_bar(cornerRadiusEnd=3).encode(
            y=alt.Y("name:N", title=None, sort=order), yOffset="measure:N",
            x=alt.X("units:Q", title="Units"),
            color=alt.Color("measure:N", scale=alt.Scale(domain=["In stock", f"Expected sales ({horizon} days)"],
                                                         range=[SKY, TURMERIC])),
            tooltip=["name", "measure", "units"])
        st.altair_chart(dark_chart(grouped.properties(height=290)), use_container_width=True)

    st.subheader("Products")
    st.dataframe(
        frame[["status", "name", "sku", "on_hand", "forecast_quantity", "days_text", "lead_time_days", "safety_stock", "supplier"]],
        hide_index=True, use_container_width=True,
        column_config={
            "status": "Status", "name": "Product", "sku": "SKU",
            "on_hand": st.column_config.ProgressColumn("In stock", format="%d", min_value=0,
                                                       max_value=int(max(frame.on_hand.max(), 1))),
            "forecast_quantity": st.column_config.NumberColumn(f"Forecast ({horizon} d)"),
            "days_text": "Days left",
            "lead_time_days": st.column_config.NumberColumn("Delivery (days)", help="Days the supplier takes to deliver"),
            "safety_stock": st.column_config.NumberColumn("Safety stock", help="Minimum stock to keep at all times"),
            "supplier": "Supplier"})
    with st.expander("How the forecast works"):
        st.markdown("For each day of the week we average the sales of the last 56 days, then add those averages "
                    "for every day in the forecast period. Weekends sell more, so this keeps that pattern.")
        for _, r in frame.iterrows():
            st.markdown(f"- **{r['name']}:** {r['method']}")

    st.subheader("Reorder")
    plan, trend = st.columns([2, 3], gap="large")
    with plan:
        with st.container(key="plan-panel"):
            st.markdown("Drafts an order for every product that needs one: "
                        "**demand until the next delivery + safety stock - stock on hand**. You approve each one.")
            if st.button("Create reorder drafts", type="primary", use_container_width=True):
                created = api("/api/reorders/draft", "post")
                if created is not None:
                    st.session_state.draft_msg = (
                        f"Created {len(created)} draft(s): " + ", ".join(f"{c['item_name']} ({c['quantity']})" for c in created)
                        if created else "No new drafts needed. Every product has enough stock or already has a pending draft.")
                    st.rerun()   # reload so the numbers above include the new drafts
            if st.session_state.get("draft_msg"):
                msg = st.session_state.pop("draft_msg")
                (st.success if msg.startswith("Created") else st.info)(msg)
            st.button("Review drafts", on_click=go_to, args=("Approvals",), use_container_width=True)
    with trend:
        product = st.selectbox("Sales in the last 60 days", frame.name.tolist())
        sku = frame.loc[frame.name == product, "sku"].iloc[0]
        sales = pd.DataFrame(api(f"/api/sales?sku={sku}&days=60") or [])
        if sales.empty:
            st.info("No sales recorded for this product yet.")
        else:
            sales["date"] = pd.to_datetime(sales["date"])
            base = alt.Chart(sales).encode(x=alt.X("date:T", title=None), y=alt.Y("quantity:Q", title="Units sold"))
            area = base.mark_area(color=TURMERIC, opacity=0.15)
            line = base.mark_line(color=TURMERIC, strokeWidth=2).encode(
                tooltip=[alt.Tooltip("date:T", format="%a %d %b", title="Date"), alt.Tooltip("quantity", title="Sold")])
            st.altair_chart(dark_chart((area + line).properties(height=230)), use_container_width=True)

# ================================================================ ALERTS
elif page == "Alerts":
    page_header("Alerts", f"The Monitoring Agent checks every product after each import"
                + (f" and every {status['monitor_interval_minutes']} minutes." if status and status.get("monitor_interval_minutes") else "."))
    alerts = api("/api/alerts") or []
    critical = [a for a in alerts if a["level"] == "critical"]
    stat_strip([("Open alerts", len(alerts), CHILLI if alerts else LEAF), ("Below safety stock", len(critical), CHILLI if critical else None),
                ("Runs out before delivery", len(alerts) - len(critical), TURMERIC if len(alerts) > len(critical) else None),
                ("Drafts to approve", len(pending), TURMERIC if pending else None)])
    if st.button("Run check now", type="primary"):
        result = api("/api/monitor/run", "post")
        if result is not None:
            st.session_state.check_msg = result["summary"]
            st.rerun()
    if st.session_state.get("check_msg"):
        st.success("Check finished: " + st.session_state.pop("check_msg"))

    level_colour = {"critical": CHILLI, "warning": TURMERIC}
    if not alerts:
        st.info("No open alerts. Every product has enough stock for now.")
    for a in alerts:
        with st.container(key=f"alert-{a['level']}-{a['id']}"):
            text, when, action = st.columns([6, 1.6, 1.4])
            text.markdown(f"<span class=dot style=background:{level_colour[a['level']]}></span>"
                          f"**{'Below safety stock' if a['level'] == 'critical' else 'Runs out before delivery'}**  \n{a['message']}",
                          unsafe_allow_html=True)
            when.markdown(f"<small>{a['created_at'][:16].replace('T', ' ')} UTC</small>", unsafe_allow_html=True)
            if action.button("Dismiss", key=f"dismiss-{a['id']}", use_container_width=True):
                api(f"/api/alerts/{a['id']}/dismiss", "post")
                st.rerun()

    st.subheader("Agent activity")
    runs = api("/api/agent-runs?limit=12") or []
    if not runs:
        st.caption("Nothing yet.")
    for r in runs:
        with st.expander(f"{r['created_at'][:16].replace('T', ' ')} UTC - {r['trigger']}: {r['goal'][:70]}"):
            st.markdown(f"**Result:** {r['result'][:400]}")
            for s in r["steps"]:
                st.markdown(f"- **{s['agent']}** {s['action']}: {s['detail'][:200]}")

# ================================================================ APPROVALS
elif page == "Approvals":
    page_header("Approvals", "Nothing is ordered until you approve it. A decision can't be changed later.")
    counts = {s: sum(d["status"] == s for d in drafts) for s in ("pending", "approved", "rejected")}
    stat_strip([("Pending", counts["pending"], TURMERIC), ("Approved", counts["approved"], LEAF),
                ("Rejected", counts["rejected"], CHILLI), ("Units waiting", sum(d["quantity"] for d in pending), None)])

    view = st.segmented_control("Show", ["Pending", "Approved", "Rejected", "All"], default="Pending", key="draft_filter")
    view = view or "Pending"
    shown = drafts if view == "All" else [d for d in drafts if d["status"] == view.lower()]
    if not drafts:
        st.info("No drafts yet. Create them from the Overview page.")
        st.button("Go to Overview", on_click=go_to, args=("Overview",))
    elif not shown:
        st.info(f"No {view.lower()} drafts.")

    colour = {"pending": TURMERIC, "approved": LEAF, "rejected": CHILLI}
    for d in shown:
        with st.container(key=f"draft-{d['status']}-{d['id']}"):
            info, qty, state, actions = st.columns([4, 1.3, 1.6, 2])
            info.markdown(f"**{d['item_name']}**  \n{d['sku']} · {d['supplier']}  \n<small>Prepared by the {d.get('created_by', 'user')}</small>"
                          if d.get("created_by", "user") != "user" else f"**{d['item_name']}**  \n{d['sku']} · {d['supplier']}",
                          unsafe_allow_html=True)
            qty.markdown(f"<div class='qty'>{d['quantity']}</div><small>units</small>", unsafe_allow_html=True)
            state.markdown(f"<span class=dot style=background:{colour.get(d['status'], MUTED)}></span>"
                           f"{d['status'].capitalize()}<br><small>{d['created_at'][:10]}</small>", unsafe_allow_html=True)
            formula, _, reason = d["explanation"].partition(". ")
            if d["status"] == "pending":
                if actions.button("Approve", key=f"approve-{d['id']}", type="primary", use_container_width=True):
                    if api(f"/api/drafts/{d['id']}/decision", "post", json={"decision": "approved"}):
                        st.toast(f"Approved {d['quantity']} units of {d['item_name']}")
                        st.rerun()
                if actions.button("Reject", key=f"reject-{d['id']}", use_container_width=True):
                    if api(f"/api/drafts/{d['id']}/decision", "post", json={"decision": "rejected"}):
                        st.toast(f"Rejected the draft for {d['item_name']}")
                        st.rerun()
            st.caption(formula + (f"  \n{reason}" if reason else ""))

# ================================================================ ASSISTANT
elif page == "Assistant":
    page_header("Ask about your stock", "Ask in plain English. Every number in the answer comes from your own data.")
    if not (status and status["llm_enabled"]):
        st.info("The AI model isn't available right now, so the assistant answers simple questions about "
                "stock, low stock, forecasts and reorders.")
    if "messages" not in st.session_state:
        st.session_state.messages = []

    def use_suggestion():
        # remember the clicked example and clear the chip, so it can be clicked again later
        st.session_state.queued = st.session_state.suggestion
        st.session_state.suggestion = None

    st.pills("Try asking", ["What should I reorder this week?", "Which products are running low?",
                            "What is the demand forecast for Ghee?", "How much Basmati rice do we have?"],
             key="suggestion", on_change=use_suggestion)
    typed = st.chat_input("Ask about stock, demand or reorders")
    question = typed or st.session_state.pop("queued", None)

    if "session_id" not in st.session_state:
        import uuid
        st.session_state.session_id = uuid.uuid4().hex   # lets the agents remember this conversation

    def show_steps(steps):
        """Collapsed panel showing which agents and tools produced the answer."""
        if steps:
            with st.expander("How the agents worked on this"):
                for s in steps:
                    st.markdown(f"**{s['agent']}** {s['action']}: {s['detail'][:220]}")

    for m in st.session_state.messages:
        with st.chat_message(m["role"]):
            st.markdown(m["content"])
            show_steps(m.get("steps"))

    if question:
        st.session_state.messages.append({"role": "user", "content": question})
        with st.chat_message("user"):
            st.markdown(question)
        with st.chat_message("assistant"):
            with st.spinner("Checking your stock..."):
                reply = api("/api/assistant", "post", json={"question": question, "session_id": st.session_state.session_id})
            if reply:
                st.markdown(reply["answer"])
                show_steps(reply.get("steps"))
                st.session_state.messages.append({"role": "assistant", "content": reply["answer"], "steps": reply.get("steps")})
    if st.session_state.messages and st.button("Clear conversation"):
        st.session_state.messages = []
        st.session_state.pop("session_id")
        st.rerun()

# ================================================================ IMPORT
else:
    page_header("Import data", "Add your stock list first, then your sales history.")
    templates = {
        "stock": "sku,name,on_hand,lead_time_days,safety_stock,supplier\nSKU-100,Kaju 500g,120,5,30,Sharma Traders\n",
        "sales": "date,sku,quantity,promotion\n2026-12-01,SKU-100,8,false\n",
    }
    info = {
        "stock": ("Stock list", "**Needs:** sku, name, on_hand  \n**Optional:** lead_time_days (default 5), "
                                "safety_stock (default 10), supplier"),
        "sales": ("Sales history", "**Needs:** date (YYYY-MM-DD), sku, quantity  \n**Optional:** promotion (yes/no)"),
    }
    for step, (col, kind) in enumerate(zip(st.columns(2, gap="large"), ("stock", "sales")), 1):
        title, needs = info[kind]
        with col, st.container(key=f"import-{kind}"):
            st.markdown(f"<div class='step'>{step}</div>", unsafe_allow_html=True)
            st.subheader(title)
            st.markdown(needs)
            st.download_button("Download template", templates[kind], file_name=f"{kind}_template.csv",
                               mime="text/csv", key=f"tpl-{kind}")
            upload = st.file_uploader(f"Choose a {title.lower()} CSV", type="csv", key=f"file-{kind}")
            if upload:
                try:
                    preview = pd.read_csv(io.BytesIO(upload.getvalue()))
                    st.caption(f"{len(preview)} rows found. First rows:")
                    st.dataframe(preview.head(5), hide_index=True)
                except Exception as exc:
                    st.error(f"This file can't be read as CSV: {exc}")
                if st.button(f"Import {title.lower()}", type="primary", key=f"import-{kind}-btn", use_container_width=True):
                    result = api(f"/api/import/{kind}", "post", files={"file": (upload.name, upload.getvalue(), "text/csv")})
                    if result is not None:
                        st.session_state[f"done-{kind}"] = (f"Imported {result['imported']} rows from {upload.name}. "
                                                            f"Monitoring Agent: {result.get('monitoring', 'no check run')}.")
            if st.session_state.get(f"done-{kind}"):
                st.success(st.session_state[f"done-{kind}"])
