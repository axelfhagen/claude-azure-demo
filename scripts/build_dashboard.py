"""Build dashboard.html from the read-only sales database.

Run:  python3 scripts/build_dashboard.py
Connection comes from PGHOST / PGDATABASE / PGUSER in the environment.
"""
import json
from datetime import date
from pathlib import Path

import pandas as pd
import plotly.graph_objects as go
from sqlalchemy import create_engine
from plotly.offline import get_plotlyjs

OUT = Path(__file__).resolve().parent.parent / "dashboard.html"

# Reference palette (dataviz skill), light / dark steps.
LIGHT = dict(surface="#fcfcfb", ink="#0b0b0b", ink2="#52514e", muted="#898781",
             grid="#e1e0d9", axis="#c3c2b7",
             s=["#2a78d6", "#eb6834", "#1baf7a"])
DARK = dict(surface="#1a1a19", ink="#f0efec", ink2="#c3c2b7", muted="#898781",
            grid="#2c2c2a", axis="#383835",
            s=["#3987e5", "#d95926", "#199e70"])
FONT = 'system-ui, -apple-system, "Segoe UI", sans-serif'

LINES = """
    select o.order_id, o.order_date, o.status, c.segment, r.name as region,
           p.name as product, p.category, c.name as customer,
           oi.quantity * oi.unit_price as revenue
    from shop.orders o
    join shop.order_items oi using (order_id)
    join shop.products p using (product_id)
    join shop.customers c using (customer_id)
    join shop.regions r on r.region_id = c.region_id
"""


def load():
    # Empty URL parts fall back to libpq env vars (PGHOST, PGDATABASE, PGUSER).
    with create_engine("postgresql+psycopg://").connect() as conn:
        lines = pd.read_sql(LINES, conn)
        orders = pd.read_sql("select order_id, order_date, status from shop.orders", conn)
    lines["order_date"] = pd.to_datetime(lines["order_date"])
    lines["revenue"] = lines["revenue"].astype(float)
    orders["order_date"] = pd.to_datetime(orders["order_date"])
    return lines, orders


def nok(v):
    if abs(v) >= 1e6:
        return f"NOK {v/1e6:,.1f}M"
    if abs(v) >= 1e3:
        return f"NOK {v/1e3:,.0f}k"
    return f"NOK {v:,.0f}"


def base_layout(**kw):
    t = LIGHT
    layout = dict(
        font=dict(family=FONT, size=12, color=t["ink2"]),
        paper_bgcolor=t["surface"], plot_bgcolor=t["surface"],
        margin=dict(l=8, r=16, t=8, b=8), height=320,
        hoverlabel=dict(font=dict(family=FONT)),
        xaxis=dict(gridcolor=t["grid"], linecolor=t["axis"], zeroline=False,
                   tickfont=dict(color=t["muted"])),
        yaxis=dict(gridcolor=t["grid"], linecolor=t["axis"], zeroline=False,
                   tickfont=dict(color=t["muted"])),
        legend=dict(orientation="h", y=1.08, x=0, font=dict(color=t["ink2"])),
        bargap=0.35,
    )
    layout.update(kw)
    return layout


def hbar(series, color, fmt=nok):
    s = series.sort_values()
    fig = go.Figure(go.Bar(
        x=s.values, y=s.index, orientation="h", marker=dict(color=color, cornerradius=4),
        text=[fmt(v) for v in s.values], textposition="outside", cliponaxis=False,
        textfont=dict(color=LIGHT["ink2"]),
        hovertemplate="%{y}: %{customdata}<extra></extra>",
        customdata=[fmt(v) for v in s.values],
    ))
    fig.update_layout(**base_layout(height=max(220, 40 * len(s) + 40),
                                    margin=dict(l=8, r=80, t=8, b=8)))
    fig.update_xaxes(showticklabels=False, showgrid=False)
    fig.update_yaxes(showgrid=False, ticksuffix="  ", tickfont=dict(color=LIGHT["ink2"]))
    return fig


def build():
    lines, orders = load()
    done = lines[lines.status == "completed"]
    last = orders.order_date.max()
    cur_year = last.year
    ytd_end = (last.month, last.day)

    def ytd(df, year):
        d = df[df.order_date.dt.year == year]
        return d[(d.order_date.dt.month < ytd_end[0]) |
                 ((d.order_date.dt.month == ytd_end[0]) & (d.order_date.dt.day <= ytd_end[1]))]

    rev_ytd = ytd(done, cur_year).revenue.sum()
    rev_prev = ytd(done, cur_year - 1).revenue.sum()
    ord_ytd = ytd(done, cur_year).order_id.nunique()
    ord_prev = ytd(done, cur_year - 1).order_id.nunique()
    aov, aov_prev = rev_ytd / ord_ytd, rev_prev / ord_prev
    o_ytd = ytd(orders, cur_year)
    o_prev = ytd(orders, cur_year - 1)
    lost = (o_ytd.status != "completed").mean()
    lost_prev = (o_prev.status != "completed").mean()

    def delta(a, b, pct_points=False, good_up=True):
        d = (a - b) * 100 if pct_points else (a / b - 1) * 100
        unit = " pp" if pct_points else "%"
        good = (d >= 0) == good_up
        return dict(text=f"{'▲' if d >= 0 else '▼'} {abs(d):.1f}{unit} vs {cur_year-1} YTD",
                    cls="good" if good else "bad")

    kpis = [
        dict(label=f"Revenue {cur_year} YTD", value=nok(rev_ytd), **delta(rev_ytd, rev_prev)),
        dict(label="Completed orders YTD", value=f"{ord_ytd:,}", **delta(ord_ytd, ord_prev)),
        dict(label="Average order value", value=nok(aov), **delta(aov, aov_prev)),
        dict(label="Cancelled + refunded", value=f"{lost*100:.1f}%",
             **delta(lost, lost_prev, pct_points=True, good_up=False)),
    ]

    figs = {}

    # Monthly revenue, year over year
    m = done.assign(y=done.order_date.dt.year, mo=done.order_date.dt.month) \
            .groupby(["y", "mo"]).revenue.sum().reset_index()
    months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
    fig = go.Figure()
    for i, y in enumerate(sorted(m.y.unique())):
        d = m[m.y == y]
        fig.add_trace(go.Scatter(
            x=[months[k - 1] for k in d.mo], y=d.revenue, name=str(y), mode="lines+markers",
            line=dict(width=2, color=LIGHT["s"][i]), marker=dict(size=8),
            customdata=[nok(v) for v in d.revenue],
            hovertemplate=f"{y}: %{{customdata}}<extra></extra>"))
    fig.update_layout(**base_layout(hovermode="x unified"))
    fig.update_xaxes(showgrid=False, categoryorder="array", categoryarray=months)
    fig.update_yaxes(tickprefix="NOK ", tickformat="~s", rangemode="tozero")
    figs["trend"] = fig

    figs["category"] = hbar(done.groupby("category").revenue.sum(), LIGHT["s"][0])
    figs["region"] = hbar(done.groupby("region").revenue.sum(), LIGHT["s"][0])

    # Segment revenue by quarter (grouped bars, 3 categorical slots)
    q = done.assign(q=done.order_date.dt.to_period("Q").astype(str)) \
            .groupby(["q", "segment"]).revenue.sum().reset_index()
    fig = go.Figure()
    for i, seg in enumerate(["Enterprise", "SMB", "Public"]):
        d = q[q.segment == seg]
        fig.add_trace(go.Bar(x=d.q, y=d.revenue, name=seg,
                             marker=dict(color=LIGHT["s"][i], cornerradius=4),
                             customdata=[nok(v) for v in d.revenue],
                             hovertemplate=f"{seg} %{{x}}: %{{customdata}}<extra></extra>"))
    fig.update_layout(**base_layout(barmode="group", bargap=0.25, bargroupgap=0.08))
    fig.update_xaxes(showgrid=False)
    fig.update_yaxes(tickprefix="NOK ", tickformat="~s")
    figs["segment"] = fig

    # Cancellation / refund rate by month
    om = orders.assign(m=orders.order_date.dt.to_period("M").dt.to_timestamp())
    rate = pd.crosstab(om.m, om.status, normalize="index") * 100
    fig = go.Figure()
    for i, st in enumerate(["cancelled", "refunded"]):
        fig.add_trace(go.Scatter(x=rate.index, y=rate[st], name=st.capitalize(), mode="lines",
                                 line=dict(width=2, color=LIGHT["s"][i]),
                                 hovertemplate=f"{st.capitalize()}: %{{y:.1f}}%<extra></extra>"))
    fig.update_layout(**base_layout(hovermode="x unified"))
    fig.update_xaxes(showgrid=False, tickformat="%b %Y")
    fig.update_yaxes(ticksuffix="%", rangemode="tozero")
    figs["status"] = fig

    # Tables
    prod = done.groupby(["product", "category"]).agg(
        revenue=("revenue", "sum"), orders=("order_id", "nunique")).reset_index() \
        .sort_values("revenue", ascending=False)
    cust = done.groupby(["customer", "segment", "region"]).agg(
        revenue=("revenue", "sum"), orders=("order_id", "nunique")).reset_index() \
        .sort_values("revenue", ascending=False).head(10)

    def table(df, cols):
        head = "".join(f"<th{' class=num' if n else ''}>{c}</th>" for c, n in cols)
        rows = []
        for _, r in df.iterrows():
            cells = []
            for (c, n), v in zip(cols, r.values):
                if c == "Revenue":
                    v = f"NOK {v:,.0f}"
                elif isinstance(v, (int, float)):
                    v = f"{v:,}"
                cells.append(f"<td{' class=num' if n else ''}>{v}</td>")
            rows.append("<tr>" + "".join(cells) + "</tr>")
        return f"<table><thead><tr>{head}</tr></thead><tbody>{''.join(rows)}</tbody></table>"

    prod_tbl = table(prod, [("Product", 0), ("Category", 0), ("Revenue", 1), ("Orders", 1)])
    cust_tbl = table(cust, [("Customer", 0), ("Segment", 0), ("Region", 0),
                            ("Revenue", 1), ("Orders", 1)])

    return dict(kpis=kpis, figs=figs, prod_tbl=prod_tbl, cust_tbl=cust_tbl,
                first=orders.order_date.min(), last=last, cur_year=cur_year,
                total_rev=done.revenue.sum())


def render(d):
    fig_json = {k: json.loads(f.to_json()) for k, f in d["figs"].items()}
    kpi_html = "".join(
        f'<div class="tile"><div class="label">{k["label"]}</div>'
        f'<div class="value">{k["value"]}</div>'
        f'<div class="delta {k["cls"]}">{k["text"]}</div></div>' for k in d["kpis"])

    def card(key, title, sub, wide=False):
        return (f'<section class="card{" wide" if wide else ""}"><h2>{title}</h2>'
                f'<p class="sub">{sub}</p><div class="chart" id="{key}"></div></section>')

    period = f'{d["first"]:%-d %b %Y} – {d["last"]:%-d %b %Y}'
    html = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Sales dashboard</title>
<style>
  :root {{
    color-scheme: light;
    --page: #f9f9f7; --surface: #fcfcfb; --ink: #0b0b0b; --ink2: #52514e; --muted: #898781;
    --border: rgba(11,11,11,0.10); --grid: #e1e0d9; --good: #006300; --bad: #b42318;
  }}
  @media (prefers-color-scheme: dark) {{
    :root {{
      color-scheme: dark;
      --page: #0d0d0d; --surface: #1a1a19; --ink: #f0efec; --ink2: #c3c2b7; --muted: #898781;
      --border: rgba(255,255,255,0.10); --grid: #2c2c2a; --good: #0ca30c; --bad: #f97066;
    }}
  }}
  * {{ box-sizing: border-box; }}
  body {{ margin: 0; background: var(--page); color: var(--ink);
         font-family: system-ui, -apple-system, "Segoe UI", sans-serif; line-height: 1.45; }}
  main {{ max-width: 1200px; margin: 0 auto; padding: 40px 20px 64px; }}
  header {{ display: flex; justify-content: space-between; align-items: baseline; flex-wrap: wrap; gap: 8px; }}
  h1 {{ font-size: 1.8rem; margin: 0; }}
  header p {{ margin: 0; color: var(--ink2); }}
  a {{ color: inherit; }}
  .kpis {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 16px; margin: 24px 0; }}
  .tile, .card {{ background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 18px 20px; }}
  .tile .label {{ color: var(--ink2); font-size: .9rem; }}
  .tile .value {{ font-size: 2rem; font-weight: 600; margin: 4px 0; }}
  .delta {{ font-size: .85rem; }}
  .delta.good {{ color: var(--good); }} .delta.bad {{ color: var(--bad); }}
  .grid {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; }}
  .wide {{ grid-column: 1 / -1; }}
  @media (max-width: 800px) {{ .grid {{ grid-template-columns: 1fr; }} }}
  h2 {{ font-size: 1.05rem; margin: 0; }}
  .sub {{ color: var(--ink2); margin: 2px 0 12px; font-size: .88rem; }}
  table {{ width: 100%; border-collapse: collapse; font-size: .9rem; }}
  th, td {{ text-align: left; padding: 7px 8px; border-bottom: 1px solid var(--grid); }}
  th {{ color: var(--ink2); font-weight: 600; }}
  .num {{ text-align: right; font-variant-numeric: tabular-nums; }}
  tbody tr:hover {{ background: var(--grid); }}
  footer {{ margin-top: 32px; color: var(--muted); font-size: .85rem; }}
</style>
<script>{get_plotlyjs()}</script>
</head>
<body>
<main>
  <header>
    <h1>Sales dashboard</h1>
    <p>Orders {period} · <a href="./">← back to demo</a></p>
  </header>
  <div class="kpis">{kpi_html}</div>
  <div class="grid">
    {card("trend", "Monthly revenue", "Completed orders, by month, year over year", wide=True)}
    {card("category", "Revenue by category", "Completed orders, all time")}
    {card("region", "Revenue by region", "Completed orders, all time, by customer region")}
    {card("segment", "Revenue by customer segment", "Completed orders, per quarter")}
    {card("status", "Cancellation & refund rate", "Share of all orders placed each month")}
    <section class="card"><h2>Products</h2><p class="sub">Completed revenue, all time</p>{d["prod_tbl"]}</section>
    <section class="card"><h2>Top 10 customers</h2><p class="sub">Completed revenue, all time</p>{d["cust_tbl"]}</section>
  </div>
  <footer>Synthetic data from the <code>shop</code> schema of the demo sales database. Revenue = quantity × unit price on completed orders, in NOK.
  Generated {date.today():%-d %b %Y} by <code>scripts/build_dashboard.py</code>.</footer>
</main>
<script>
const FIGS = {json.dumps(fig_json)};
const LIGHT = {json.dumps(LIGHT)}, DARK = {json.dumps(DARK)};
const mq = window.matchMedia("(prefers-color-scheme: dark)");
function theme(fig, t) {{
  const L = fig.layout;
  L.paper_bgcolor = L.plot_bgcolor = t.surface;
  L.font.color = t.ink2;
  for (const ax of [L.xaxis, L.yaxis]) {{
    ax.gridcolor = t.grid; ax.linecolor = t.axis;
    ax.tickfont = Object.assign(ax.tickfont || {{}}, {{color: ax.tickfont && ax.tickfont.color === LIGHT.ink2 || ax.tickfont && ax.tickfont.color === DARK.ink2 ? t.ink2 : t.muted}});
  }}
  if (L.legend) L.legend.font = {{color: t.ink2}};
  for (const tr of fig.data) {{
    const recolor = c => {{ const i = LIGHT.s.indexOf(c) >= 0 ? LIGHT.s.indexOf(c) : DARK.s.indexOf(c); return i >= 0 ? t.s[i] : c; }};
    if (tr.marker && tr.marker.color) tr.marker.color = recolor(tr.marker.color);
    if (tr.line && tr.line.color) tr.line.color = recolor(tr.line.color);
    if (tr.textfont) tr.textfont.color = t.ink2;
  }}
}}
function draw() {{
  const t = mq.matches ? DARK : LIGHT;
  for (const [id, fig] of Object.entries(FIGS)) {{
    theme(fig, t);
    Plotly.react(id, fig.data, fig.layout, {{displayModeBar: false, responsive: true}});
  }}
}}
mq.addEventListener("change", draw);
draw();
</script>
</body>
</html>
"""
    OUT.write_text(html)
    print(f"wrote {OUT} ({OUT.stat().st_size/1e6:.1f} MB)")


if __name__ == "__main__":
    render(build())
