import os
import sqlite3
from datetime import date, datetime, timedelta

import pandas as pd
import plotly.express as px
import streamlit as st

DB_PATH = "business.db"
CURRENCY = "$"  # change to "Rs" etc.

st.set_page_config(page_title="Business Dashboard", page_icon="📊", layout="wide")


# ---------------------------------------------------------------- password
def check_password() -> bool:
    try:
        pw = st.secrets["APP_PASSWORD"]
    except Exception:
        pw = os.getenv("APP_PASSWORD")
    if not pw or st.session_state.get("authed"):
        return True
    entered = st.text_input("Password", type="password")
    if entered:
        if entered == pw:
            st.session_state["authed"] = True
            st.rerun()
        else:
            st.error("Wrong password")
    return False


# ---------------------------------------------------------------- database
def get_conn():
    return sqlite3.connect(DB_PATH)


def init_db():
    with get_conn() as c:
        c.execute(
            """CREATE TABLE IF NOT EXISTS transactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date TEXT NOT NULL,
                type TEXT NOT NULL,          -- Income or Expense
                category TEXT,
                amount REAL NOT NULL,
                note TEXT
            )"""
        )
        c.execute(
            """CREATE TABLE IF NOT EXISTS reports (
                report_date TEXT PRIMARY KEY,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL
            )"""
        )


def save_report(rd, content):
    with get_conn() as c:
        c.execute(
            "INSERT OR REPLACE INTO reports (report_date, content, created_at) VALUES (?,?,?)",
            (str(rd), content, datetime.now().isoformat(timespec="seconds")),
        )


def get_report(rd):
    with get_conn() as c:
        row = c.execute("SELECT content FROM reports WHERE report_date = ?", (str(rd),)).fetchone()
    return row[0] if row else None


def list_reports():
    with get_conn() as c:
        return c.execute("SELECT report_date, content FROM reports ORDER BY report_date DESC LIMIT 30").fetchall()


def load_data() -> pd.DataFrame:
    with get_conn() as c:
        df = pd.read_sql_query("SELECT * FROM transactions ORDER BY date DESC", c)
    if not df.empty:
        df["date"] = pd.to_datetime(df["date"])
    return df


def add_transaction(d, ttype, category, amount, note):
    with get_conn() as c:
        c.execute(
            "INSERT INTO transactions (date, type, category, amount, note) VALUES (?,?,?,?,?)",
            (str(d), ttype, category, float(amount), note),
        )


def delete_transaction(tid: int):
    with get_conn() as c:
        c.execute("DELETE FROM transactions WHERE id = ?", (tid,))


# --------------------------------------------------------------- analytics
def monthly_summary(df: pd.DataFrame) -> pd.DataFrame:
    d = df.copy()
    d["month"] = d["date"].dt.to_period("M").dt.to_timestamp()
    m = d.pivot_table(
        index="month", columns="type", values="amount", aggfunc="sum", fill_value=0
    )
    for col in ["Income", "Expense"]:
        if col not in m.columns:
            m[col] = 0.0
    m["Profit"] = m["Income"] - m["Expense"]
    m["Revenue Growth %"] = m["Income"].pct_change() * 100
    m["Profit Growth %"] = m["Profit"].pct_change() * 100
    m = m.replace([float("inf"), float("-inf")], pd.NA)
    return m.reset_index()


def period_totals(df, start, end):
    p = df[(df["date"].dt.date >= start) & (df["date"].dt.date <= end)]
    inc = p.loc[p["type"] == "Income", "amount"].sum()
    exp = p.loc[p["type"] == "Expense", "amount"].sum()
    return inc, exp, inc - exp


def chg(new, old):
    return float("nan") if not old else (new / old - 1) * 100


def build_daily_stats(df, rd):
    y = rd - timedelta(days=1)
    first = rd.replace(day=1)
    lm_end = first - timedelta(days=1)
    lm_start = lm_end.replace(day=1)
    lm_same_end = lm_start.replace(day=min(rd.day, lm_end.day))
    return {
        "today": period_totals(df, rd, rd),
        "yesterday": period_totals(df, y, y),
        "week": period_totals(df, rd - timedelta(days=6), rd),
        "prev_week": period_totals(df, rd - timedelta(days=13), rd - timedelta(days=7)),
        "month": period_totals(df, first, rd),
        "last_month_same_period": period_totals(df, lm_start, lm_same_end),
    }


def build_alerts(df, rd, s):
    """Rule-based warnings (no AI needed)."""
    alerts = []
    t_in, t_out, t_profit = s["today"]
    w_in, w_out, w_profit = s["week"]
    pw_in, pw_out, _ = s["prev_week"]
    m_in, m_out, m_profit = s["month"]

    if t_profit < 0:
        alerts.append(f"🔴 Loss today: expenses exceeded income by {fmt_money(-t_profit)}.")
    if w_profit < 0:
        alerts.append(f"🔴 Last 7 days are running at a loss of {fmt_money(-w_profit)}.")
    if m_profit < 0:
        alerts.append(f"🔴 This month is at a loss of {fmt_money(-m_profit)} so far.")
    if pw_in and chg(w_in, pw_in) < -10:
        alerts.append(f"🟠 Revenue fell {abs(chg(w_in, pw_in)):.0f}% vs the previous 7 days.")
    if pw_out and chg(w_out, pw_out) > 10 and chg(w_in, pw_in) <= 0:
        alerts.append(f"🟠 Expenses rose {chg(w_out, pw_out):.0f}% while revenue did not grow.")
    if w_in and (w_profit / w_in * 100) < 10 and w_profit >= 0:
        alerts.append(f"🟠 Weekly profit margin is thin ({w_profit / w_in * 100:.1f}%).")

    month_df = df[(df["date"].dt.date >= rd - timedelta(days=29)) & (df["date"].dt.date <= rd)]
    exp = month_df[month_df["type"] == "Expense"].groupby("category")["amount"].sum()
    if exp.sum() > 0 and exp.max() / exp.sum() > 0.4:
        alerts.append(f"🟠 '{exp.idxmax()}' is {exp.max() / exp.sum() * 100:.0f}% of your 30-day expenses.")

    recent_income = df[(df["type"] == "Income") & (df["date"].dt.date > rd - timedelta(days=3)) & (df["date"].dt.date <= rd)]
    if recent_income.empty:
        alerts.append("🟡 No income recorded in the last 3 days (or data not entered yet).")
    if not alerts:
        alerts.append("🟢 No warning signs detected in your numbers.")
    return alerts


def report_context(df, rd, s, alerts):
    def line(name, v):
        return f"{name}: income {v[0]:,.0f}, expenses {v[1]:,.0f}, profit {v[2]:,.0f}"

    m30 = df[(df["date"].dt.date >= rd - timedelta(days=29)) & (df["date"].dt.date <= rd)]
    cats = m30.groupby(["type", "category"])["amount"].sum().sort_values(ascending=False).head(12)
    return (
        f"Report date: {rd}\nCurrency: {CURRENCY}\n"
        + "\n".join(line(k.replace("_", " ").title(), v) for k, v in s.items())
        + f"\n\nWeek-over-week revenue change: {fmt_pct(chg(s['week'][0], s['prev_week'][0]))}"
        + f"\nMonth-to-date revenue vs same period last month: {fmt_pct(chg(s['month'][0], s['last_month_same_period'][0]))}"
        + "\n\nAutomatic alerts:\n" + "\n".join(alerts)
        + "\n\nTop categories (last 30 days):\n" + cats.to_string()
    )


def generate_daily_report(context: str) -> str:
    from groq import Groq

    client = Groq(api_key=get_groq_key())
    resp = client.chat.completions.create(
        model="llama-3.3-70b-versatile",
        temperature=0.3,
        messages=[
            {
                "role": "system",
                "content": (
                    "You are a practical business advisor writing a DAILY REPORT for a small "
                    "business owner. Use ONLY the numbers provided; never invent figures. "
                    "Use exactly these sections with short bullet points:\n"
                    "## Today's snapshot\n## What is going well\n## Risks and loss warnings\n"
                    "## Changes to make (numbered, specific, actionable, most important first)\n"
                    "## Focus for tomorrow\n"
                    "Explain growth ratios in plain words. If data is too thin, say what to record."
                ),
            },
            {"role": "user", "content": context},
        ],
    )
    return resp.choices[0].message.content


def fmt_money(x):
    return f"{CURRENCY}{x:,.0f}"


def fmt_pct(x):
    return "n/a" if pd.isna(x) else f"{x:+.1f}%"


# --------------------------------------------------------------------- AI
def get_groq_key():
    try:
        key = st.secrets["GROQ_API_KEY"]
        if key:
            return key
    except Exception:
        pass
    return os.getenv("GROQ_API_KEY")


def ask_groq(question: str, context: str) -> str:
    from groq import Groq

    client = Groq(api_key=get_groq_key())
    resp = client.chat.completions.create(
        model="llama-3.3-70b-versatile",
        temperature=0.3,
        messages=[
            {
                "role": "system",
                "content": (
                    "You are a concise business analyst. Use ONLY the data given. "
                    "Give clear insights, growth observations, risks and 3 practical "
                    "recommendations. If data is insufficient, say so."
                ),
            },
            {"role": "user", "content": f"Business data:\n{context}\n\nQuestion: {question}"},
        ],
    )
    return resp.choices[0].message.content


# ------------------------------------------------------------------- UI
if not check_password():
    st.stop()
init_db()
st.title("📊 Business Dashboard")

# ---- sidebar: add data
with st.sidebar:
    st.header("Add transaction")
    with st.form("add_form", clear_on_submit=True):
        d = st.date_input("Date", value=date.today())
        ttype = st.selectbox("Type", ["Income", "Expense"])
        category = st.text_input("Category", placeholder="Sales, Rent, Salaries...")
        amount = st.number_input("Amount", min_value=0.0, step=100.0)
        note = st.text_input("Note (optional)")
        if st.form_submit_button("Save"):
            if amount > 0:
                add_transaction(d, ttype, category.strip() or "General", amount, note)
                st.success("Saved")
                st.rerun()
            else:
                st.warning("Amount must be greater than 0")

    st.divider()
    st.header("Import CSV")
    st.caption("Columns: date, type (Income/Expense), category, amount, note")
    up = st.file_uploader("CSV file", type="csv")
    if up is not None and st.button("Import"):
        try:
            imp = pd.read_csv(up)
            imp.columns = [c.strip().lower() for c in imp.columns]
            imp["date"] = pd.to_datetime(imp["date"]).dt.date
            imp["type"] = imp["type"].str.strip().str.capitalize()
            for _, r in imp.iterrows():
                add_transaction(
                    r["date"], r["type"], r.get("category", "General"),
                    r["amount"], r.get("note", ""),
                )
            st.success(f"Imported {len(imp)} rows")
            st.rerun()
        except Exception as e:
            st.error(f"Import failed: {e}")

df = load_data()

if df.empty:
    st.info("No data yet. Add your first transaction from the sidebar or import a CSV.")
    st.stop()

# ---- filters
min_d, max_d = df["date"].min().date(), df["date"].max().date()
c1, c2 = st.columns(2)
start = c1.date_input("From", min_d, min_value=min_d, max_value=max_d)
end = c2.date_input("To", max_d, min_value=min_d, max_value=max_d)
fdf = df[(df["date"].dt.date >= start) & (df["date"].dt.date <= end)]

if fdf.empty:
    st.warning("No data in this date range.")
    st.stop()

monthly = monthly_summary(fdf)

# ---- KPIs
total_in = fdf.loc[fdf["type"] == "Income", "amount"].sum()
total_out = fdf.loc[fdf["type"] == "Expense", "amount"].sum()
profit = total_in - total_out
margin = (profit / total_in * 100) if total_in else float("nan")

k1, k2, k3, k4 = st.columns(4)
k1.metric("Revenue", fmt_money(total_in))
k2.metric("Expenses", fmt_money(total_out))
k3.metric("Profit", fmt_money(profit))
k4.metric("Profit margin", "n/a" if pd.isna(margin) else f"{margin:.1f}%")

if len(monthly) >= 2:
    last, prev = monthly.iloc[-1], monthly.iloc[-2]
    g1, g2, g3 = st.columns(3)
    g1.metric(
        f"Revenue ({last['month']:%b %Y})", fmt_money(last["Income"]),
        fmt_pct(last["Revenue Growth %"]),
    )
    g2.metric(
        f"Expenses ({last['month']:%b %Y})", fmt_money(last["Expense"]),
        fmt_pct((last["Expense"] / prev["Expense"] - 1) * 100 if prev["Expense"] else float("nan")),
        delta_color="inverse",
    )
    g3.metric(
        f"Profit ({last['month']:%b %Y})", fmt_money(last["Profit"]),
        fmt_pct(last["Profit Growth %"]),
    )
else:
    st.caption("Add data for at least two months to see growth ratios.")

# ---- charts
tab_daily, tab1, tab2, tab3, tab4 = st.tabs(
    ["📅 Daily report", "Trends", "Categories", "Data", "🤖 AI assistant"]
)

with tab_daily:
    rd = st.date_input("Report for", value=date.today(), key="report_date")
    stats = build_daily_stats(df, rd)
    alerts = build_alerts(df, rd, stats)

    t_in, t_out, t_profit = stats["today"]
    y_in, y_out, y_profit = stats["yesterday"]
    d1, d2, d3 = st.columns(3)
    d1.metric("Income today", fmt_money(t_in), fmt_pct(chg(t_in, y_in)))
    d2.metric("Expenses today", fmt_money(t_out), fmt_pct(chg(t_out, y_out)), delta_color="inverse")
    d3.metric("Profit today", fmt_money(t_profit), fmt_pct(chg(t_profit, y_profit)))

    w1, w2 = st.columns(2)
    w1.metric(
        "Last 7 days revenue", fmt_money(stats["week"][0]),
        fmt_pct(chg(stats["week"][0], stats["prev_week"][0])) + " vs previous 7 days",
    )
    w2.metric(
        "Month-to-date revenue", fmt_money(stats["month"][0]),
        fmt_pct(chg(stats["month"][0], stats["last_month_same_period"][0])) + " vs same period last month",
    )

    st.subheader("Alerts")
    for a in alerts:
        st.write(a)

    st.subheader("AI daily report")
    if not get_groq_key():
        st.warning("Add GROQ_API_KEY to enable the AI report.")
    else:
        saved = get_report(rd)
        regen = st.button("Regenerate report" if saved else "Generate report")
        if regen or (saved is None and rd == date.today()):
            with st.spinner("Writing your report..."):
                try:
                    saved = generate_daily_report(report_context(df, rd, stats, alerts))
                    save_report(rd, saved)
                except Exception as e:
                    st.error(f"Could not generate report: {e}")
        if saved:
            st.markdown(saved)
            st.download_button("Download report", saved, f"report_{rd}.md", "text/markdown")
        else:
            st.caption("No saved report for this date yet.")

    with st.expander("Past reports"):
        for r_date, r_text in list_reports():
            st.markdown(f"**{r_date}**")
            st.markdown(r_text)
            st.divider()

with tab1:
    long = monthly.melt(
        id_vars="month", value_vars=["Income", "Expense", "Profit"],
        var_name="Metric", value_name="Amount",
    )
    st.plotly_chart(
        px.line(long, x="month", y="Amount", color="Metric", markers=True,
                title="Monthly revenue, expenses and profit"),
        width="stretch",
    )
    gr = monthly.dropna(subset=["Revenue Growth %"])
    if not gr.empty:
        st.plotly_chart(
            px.bar(gr, x="month", y="Revenue Growth %", title="Revenue growth % (month over month)"),
            width="stretch",
        )
    st.dataframe(monthly, width="stretch", hide_index=True)

with tab2:
    a, b = st.columns(2)
    inc = fdf[fdf["type"] == "Income"].groupby("category", as_index=False)["amount"].sum()
    exp = fdf[fdf["type"] == "Expense"].groupby("category", as_index=False)["amount"].sum()
    if not inc.empty:
        a.plotly_chart(px.pie(inc, names="category", values="amount", title="Income by category"),
                       width="stretch")
    if not exp.empty:
        b.plotly_chart(px.pie(exp, names="category", values="amount", title="Expenses by category"),
                       width="stretch")

with tab3:
    st.dataframe(fdf, width="stretch", hide_index=True)
    col_a, col_b = st.columns([1, 3])
    del_id = col_a.number_input("Delete row by id", min_value=0, step=1)
    if col_a.button("Delete") and del_id:
        delete_transaction(int(del_id))
        st.rerun()
    col_b.download_button(
        "Download CSV", fdf.to_csv(index=False).encode(), "business_data.csv", "text/csv"
    )

with tab4:
    if not get_groq_key():
        st.warning(
            "Add GROQ_API_KEY in .streamlit/secrets.toml (local) or in the Streamlit "
            "Cloud app's Secrets settings."
        )
    else:
        cat_text = fdf.groupby(["type", "category"])["amount"].sum().to_string()
        context = (
            f"Currency: {CURRENCY}\nMonthly summary:\n{monthly.round(1).to_string(index=False)}"
            f"\n\nTotals by category:\n{cat_text}"
        )
        if st.button("Generate business insights"):
            with st.spinner("Analyzing..."):
                st.markdown(ask_groq("Give me a summary of growth, problems and recommendations.", context))
        q = st.text_input("Or ask a question", placeholder="Why did profit drop last month?")
        if q:
            with st.spinner("Thinking..."):
                st.markdown(ask_groq(q, context))
