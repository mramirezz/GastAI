"""Dashboard de gastos - Streamlit."""

import sys
from pathlib import Path

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

# Agregar el directorio raíz al path para importar app
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.config import CSV_PATH

st.set_page_config(page_title="GastAI Dashboard", page_icon="💰", layout="wide")

# --- Custom CSS ---
st.markdown("""
<style>
    /* Header */
    .main-header {
        background: linear-gradient(135deg, #1a1a2e 0%, #16213e 50%, #0f3460 100%);
        padding: 1.5rem 2rem;
        border-radius: 12px;
        margin-bottom: 1.5rem;
    }
    .main-header h1 {
        color: #e94560;
        font-size: 2rem;
        margin: 0;
    }
    .main-header p {
        color: #a8a8b3;
        margin: 0.3rem 0 0 0;
        font-size: 0.9rem;
    }

    /* KPI cards */
    div[data-testid="stMetric"] {
        background: linear-gradient(135deg, #1a1a2e, #16213e);
        border: 1px solid #0f3460;
        border-radius: 10px;
        padding: 1rem 1.2rem;
    }
    div[data-testid="stMetric"] label {
        color: #a8a8b3 !important;
        font-size: 0.8rem !important;
        text-transform: uppercase;
        letter-spacing: 0.5px;
    }
    div[data-testid="stMetric"] [data-testid="stMetricValue"] {
        color: #e94560 !important;
        font-size: 1.6rem !important;
        font-weight: 700 !important;
    }
    div[data-testid="stMetric"] [data-testid="stMetricDelta"] {
        font-size: 0.8rem !important;
    }

    /* Sidebar */
    section[data-testid="stSidebar"] {
        background: #16213e;
    }
    section[data-testid="stSidebar"] .stMarkdown h2 {
        color: #e94560;
    }

    /* Section headers */
    .section-header {
        color: #e8e8e8;
        font-size: 1.1rem;
        font-weight: 600;
        padding: 0.5rem 0;
        border-bottom: 2px solid #e94560;
        margin-bottom: 1rem;
    }

    /* Dataframe */
    .stDataFrame {
        border-radius: 8px;
        overflow: hidden;
    }
</style>
""", unsafe_allow_html=True)

# Header
st.markdown("""
<div class="main-header">
    <h1>💰 GastAI</h1>
    <p>Dashboard de gastos personales — datos en tiempo real desde WhatsApp</p>
</div>
""", unsafe_allow_html=True)


@st.cache_data(ttl=30)
def load_data() -> pd.DataFrame:
    if not CSV_PATH.exists():
        return pd.DataFrame(columns=["telefono", "fecha", "hora", "monto", "categoria", "descripcion", "medio_pago"])
    df = pd.read_csv(CSV_PATH)
    if df.empty:
        return df
    df["fecha"] = pd.to_datetime(df["fecha"])
    df["monto"] = pd.to_numeric(df["monto"], errors="coerce")
    df["mes"] = df["fecha"].dt.to_period("M").astype(str)
    df["mes_label"] = df["fecha"].dt.strftime("%b %Y")
    if "telefono" not in df.columns:
        df["telefono"] = "desconocido"
    return df


COLORS = ["#e94560", "#0f3460", "#533483", "#1a1a2e", "#16213e",
          "#e8a87c", "#41b3a3", "#c38d9e", "#659dbd", "#fbeec1"]
PLOT_LAYOUT = dict(
    paper_bgcolor="rgba(0,0,0,0)",
    plot_bgcolor="rgba(0,0,0,0)",
    font=dict(color="#e8e8e8", size=12),
    margin=dict(t=30, b=30, l=40, r=20),
    legend=dict(bgcolor="rgba(0,0,0,0)"),
)

df = load_data()

if df.empty:
    st.info("No hay gastos registrados aún. ¡Manda tu primer gasto por WhatsApp! 📱")
    st.stop()

# --- Sidebar Filtros ---
with st.sidebar:
    st.markdown("## 🎛️ Filtros")

    usuarios = sorted(df["telefono"].unique())
    nombres = {u: u.replace("whatsapp:+56", "📱 +56") for u in usuarios}
    user_sel = st.multiselect("Usuario", usuarios, default=usuarios,
                              format_func=lambda x: nombres.get(x, x))

    meses = sorted(df["mes"].unique(), reverse=True)
    mes_labels = dict(zip(df["mes"], df["mes_label"]))
    mes_sel = st.multiselect("Mes", meses, default=meses[:1] if meses else [],
                             format_func=lambda x: mes_labels.get(x, x))

    categorias = sorted(df["categoria"].unique())
    cat_sel = st.multiselect("Categoría", categorias, default=categorias)

    medios = sorted(df["medio_pago"].unique())
    medio_sel = st.multiselect("Medio de pago", medios, default=medios)

    st.markdown("---")
    st.caption("Los datos se actualizan cada 30 segundos")

# Aplicar filtros
mask = pd.Series(True, index=df.index)
if user_sel:
    mask &= df["telefono"].isin(user_sel)
if mes_sel:
    mask &= df["mes"].isin(mes_sel)
if cat_sel:
    mask &= df["categoria"].isin(cat_sel)
if medio_sel:
    mask &= df["medio_pago"].isin(medio_sel)
filtered = df[mask]

if filtered.empty:
    st.warning("No hay datos para los filtros seleccionados.")
    st.stop()

# --- KPIs ---
total = filtered["monto"].sum()
n_tx = len(filtered)
promedio = filtered["monto"].mean()
maximo = filtered["monto"].max()
dias = (filtered["fecha"].max() - filtered["fecha"].min()).days or 1
prom_diario = total / dias

k1, k2, k3, k4, k5 = st.columns(5)
k1.metric("Total", f"${total:,.0f}")
k2.metric("Transacciones", f"{n_tx}")
k3.metric("Promedio x gasto", f"${promedio:,.0f}")
k4.metric("Gasto mayor", f"${maximo:,.0f}")
k5.metric("Prom. diario", f"${prom_diario:,.0f}")

st.markdown("")

# --- Fila 1: Categorías (donut) + Tendencia diaria ---
c1, c2 = st.columns([1, 1.5])

with c1:
    st.markdown('<div class="section-header">Distribución por Categoría</div>', unsafe_allow_html=True)
    cat_totals = filtered.groupby("categoria")["monto"].sum().sort_values(ascending=False).reset_index()
    fig = go.Figure(go.Pie(
        labels=cat_totals["categoria"],
        values=cat_totals["monto"],
        hole=0.55,
        marker=dict(colors=COLORS[:len(cat_totals)]),
        textinfo="label+percent",
        textfont=dict(size=11),
        hovertemplate="<b>%{label}</b><br>$%{value:,.0f}<br>%{percent}<extra></extra>"
    ))
    fig.update_layout(**PLOT_LAYOUT, height=350, showlegend=False)
    fig.add_annotation(text=f"${total:,.0f}", x=0.5, y=0.5, font_size=16,
                       font_color="#e94560", showarrow=False)
    st.plotly_chart(fig, use_container_width=True)

with c2:
    st.markdown('<div class="section-header">Tendencia Diaria</div>', unsafe_allow_html=True)
    daily = filtered.groupby(filtered["fecha"].dt.date).agg(
        total=("monto", "sum"), count=("monto", "count")
    ).reset_index()
    daily.columns = ["fecha", "total", "count"]
    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=daily["fecha"], y=daily["total"], mode="lines+markers",
        line=dict(color="#e94560", width=2),
        marker=dict(size=6),
        hovertemplate="<b>%{x}</b><br>$%{y:,.0f}<br><extra></extra>",
        fill="tozeroy",
        fillcolor="rgba(233,69,96,0.1)",
    ))
    fig.update_layout(**PLOT_LAYOUT, height=350,
                      xaxis=dict(gridcolor="rgba(255,255,255,0.05)"),
                      yaxis=dict(gridcolor="rgba(255,255,255,0.05)"))
    st.plotly_chart(fig, use_container_width=True)

# --- Fila 2: Top gastos + Medio de pago ---
c3, c4 = st.columns([1.2, 1])

with c3:
    st.markdown('<div class="section-header">Top 10 Gastos</div>', unsafe_allow_html=True)
    top = filtered.nlargest(10, "monto")[["fecha", "descripcion", "monto", "categoria", "medio_pago"]].reset_index(drop=True)
    top["fecha"] = top["fecha"].dt.strftime("%d/%m/%Y")
    top["monto"] = top["monto"].apply(lambda x: f"${x:,.0f}")
    top.index = top.index + 1
    st.dataframe(top, use_container_width=True, height=390)

with c4:
    st.markdown('<div class="section-header">Medio de Pago</div>', unsafe_allow_html=True)
    pay = filtered.groupby("medio_pago")["monto"].sum().sort_values(ascending=True).reset_index()
    fig = go.Figure(go.Bar(
        y=pay["medio_pago"], x=pay["monto"], orientation="h",
        marker=dict(color=COLORS[:len(pay)]),
        hovertemplate="<b>%{y}</b><br>$%{x:,.0f}<extra></extra>",
        text=[f"${v:,.0f}" for v in pay["monto"]],
        textposition="outside",
        textfont=dict(size=11),
    ))
    fig.update_layout(**PLOT_LAYOUT, height=390,
                      xaxis=dict(gridcolor="rgba(255,255,255,0.05)", showticklabels=False),
                      yaxis=dict(gridcolor="rgba(255,255,255,0.05)"))
    st.plotly_chart(fig, use_container_width=True)

# --- Fila 3: Mensual + Categoría por mes ---
c5, c6 = st.columns(2)

with c5:
    st.markdown('<div class="section-header">Total Mensual</div>', unsafe_allow_html=True)
    monthly = filtered.groupby("mes").agg(
        total=("monto", "sum"), label=("mes_label", "first")
    ).reset_index().sort_values("mes")
    fig = go.Figure(go.Bar(
        x=monthly["label"], y=monthly["total"],
        marker=dict(color="#e94560", cornerradius=4),
        text=[f"${v:,.0f}" for v in monthly["total"]],
        textposition="outside",
        textfont=dict(size=11),
        hovertemplate="<b>%{x}</b><br>$%{y:,.0f}<extra></extra>",
    ))
    fig.update_layout(**PLOT_LAYOUT, height=350,
                      xaxis=dict(gridcolor="rgba(255,255,255,0.05)"),
                      yaxis=dict(gridcolor="rgba(255,255,255,0.05)"))
    st.plotly_chart(fig, use_container_width=True)

with c6:
    st.markdown('<div class="section-header">Categorías por Mes</div>', unsafe_allow_html=True)
    month_cat = filtered.groupby(["mes", "mes_label", "categoria"])["monto"].sum().reset_index()
    month_cat = month_cat.sort_values("mes")
    month_order = month_cat.drop_duplicates("mes").sort_values("mes")["mes_label"].tolist()
    fig = px.bar(month_cat, x="mes_label", y="monto", color="categoria",
                 color_discrete_sequence=COLORS,
                 labels={"mes_label": "", "monto": "", "categoria": ""},
                 category_orders={"mes_label": month_order},
                 )
    layout = {**PLOT_LAYOUT, "height": 350, "barmode": "stack",
              "xaxis": dict(gridcolor="rgba(255,255,255,0.05)"),
              "yaxis": dict(gridcolor="rgba(255,255,255,0.05)"),
              "legend": dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1,
                             font=dict(size=10), bgcolor="rgba(0,0,0,0)")}
    fig.update_layout(**layout)
    st.plotly_chart(fig, use_container_width=True)

# --- Tabla completa ---
st.markdown('<div class="section-header">Detalle Completo</div>', unsafe_allow_html=True)

display_df = filtered[["fecha", "hora", "monto", "categoria", "descripcion", "medio_pago"]].copy()
display_df["fecha"] = display_df["fecha"].dt.strftime("%d/%m/%Y")
display_df = display_df.sort_values("fecha", ascending=False).reset_index(drop=True)
display_df.index = display_df.index + 1

st.dataframe(
    display_df,
    use_container_width=True,
    height=400,
    column_config={
        "fecha": "Fecha",
        "hora": "Hora",
        "monto": st.column_config.NumberColumn("Monto", format="$%d"),
        "categoria": "Categoría",
        "descripcion": "Descripción",
        "medio_pago": "Medio de Pago",
    }
)
