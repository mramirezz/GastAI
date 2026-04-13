"""Generador de gráficos de gastos con Seaborn."""

from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.ticker as ticker
import numpy as np
import pandas as pd
import seaborn as sns

from app.config import CSV_PATH

CHARTS_DIR = CSV_PATH.parent / "charts"

# Estilo global
sns.set_theme(style="whitegrid", palette="muted", font_scale=1.1)
PALETTE = sns.color_palette("Set2")


def _fmt_clp(x, _=None):
    """Formatea montos en CLP legible."""
    if x >= 1_000_000:
        return f"${x/1_000_000:.1f}M"
    elif x >= 1_000:
        return f"${x/1_000:.0f}k"
    return f"${x:,.0f}"


def _load_user_expenses(telefono: str) -> pd.DataFrame:
    if not CSV_PATH.exists():
        return pd.DataFrame()
    df = pd.read_csv(CSV_PATH)
    if df.empty:
        return df
    df = df[df["telefono"] == telefono]
    df["fecha"] = pd.to_datetime(df["fecha"])
    df["monto"] = pd.to_numeric(df["monto"], errors="coerce")
    return df


def generate_report(telefono: str, report_type: str = "general", month: str | None = None) -> str | None:
    """Genera un gráfico y lo guarda como imagen.

    Args:
        month: Filtro de mes en formato YYYY-MM. Si es "all" o None para general, no filtra.

    Returns:
        Path al archivo de imagen, o None si no hay datos.
    """
    df = _load_user_expenses(telefono)
    if df.empty:
        return None

    # Filtrar por mes si se especifica (excepto "all")
    if month and month != "all":
        df = df[df["fecha"].dt.to_period("M").astype(str) == month]
        if df.empty:
            return None

    CHARTS_DIR.mkdir(parents=True, exist_ok=True)
    safe_phone = telefono.replace("+", "").replace(":", "_")
    chart_path = CHARTS_DIR / f"report_{safe_phone}.png"

    if report_type == "categorias":
        _chart_categorias(df, chart_path)
    elif report_type == "mensual":
        _chart_mensual(df, chart_path)
    else:
        _chart_general(df, chart_path)

    return str(chart_path)


def _chart_general(df: pd.DataFrame, path: Path):
    """Reporte general: pie categorías + tendencia diaria + KPIs."""
    fig = plt.figure(figsize=(14, 11))
    fig.suptitle("RESUMEN GENERAL DE GASTOS", fontsize=18, fontweight="bold", y=0.98)

    # Layout: 2x2 grid
    gs = fig.add_gridspec(2, 2, hspace=0.4, wspace=0.35, top=0.88, bottom=0.06)

    # --- KPIs arriba ---
    total = df["monto"].sum()
    n_gastos = len(df)
    promedio = df["monto"].mean()
    max_gasto = df["monto"].max()
    dias = (df["fecha"].max() - df["fecha"].min()).days or 1
    promedio_diario = total / dias
    cat_top = df.groupby("categoria")["monto"].sum().idxmax()

    kpi_text = (
        f"Total: ${total:,.0f}  |  {n_gastos} gastos  |  "
        f"Prom. diario: ${promedio_diario:,.0f}\n"
        f"Prom. por gasto: ${promedio:,.0f}  |  "
        f"Mayor gasto: ${max_gasto:,.0f}  |  "
        f"Top: {cat_top}"
    )
    fig.text(0.5, 0.92, kpi_text, ha="center", fontsize=10, family="monospace",
             bbox={"boxstyle": "round,pad=0.5", "facecolor": "#e8f4f8", "alpha": 0.9})

    # --- 1. Pie por categoría (arriba izq) ---
    ax1 = fig.add_subplot(gs[0, 0])
    cat = df.groupby("categoria")["monto"].sum().sort_values(ascending=False)
    colors = sns.color_palette("Set2", len(cat))
    wedges, texts, autotexts = ax1.pie(
        cat.values, labels=cat.index, autopct="%1.0f%%",
        colors=colors, startangle=140, pctdistance=0.78,
        wedgeprops={"edgecolor": "white", "linewidth": 1.5},
    )
    for t in autotexts:
        t.set_fontsize(9)
        t.set_fontweight("bold")
    ax1.set_title("Por Categoria", fontsize=13, pad=10)

    # --- 2. Tendencia diaria con linea de tendencia (arriba der) ---
    ax2 = fig.add_subplot(gs[0, 1])
    daily = df.groupby(df["fecha"].dt.date)["monto"].sum().reset_index()
    daily.columns = ["fecha", "monto"]
    daily["fecha_num"] = range(len(daily))

    ax2.bar(range(len(daily)), daily["monto"], color=sns.color_palette("Blues_d", len(daily)),
            edgecolor="white", linewidth=0.5, alpha=0.7)

    # Línea de tendencia (regresión lineal)
    if len(daily) > 2:
        z = np.polyfit(daily["fecha_num"], daily["monto"], 1)
        p = np.poly1d(z)
        ax2.plot(daily["fecha_num"], p(daily["fecha_num"]), "--", color="#e74c3c",
                 linewidth=2, label=f"Tendencia ({'↑' if z[0] > 0 else '↓'})")
        ax2.legend(fontsize=9)

    ax2.set_xticks(range(0, len(daily), max(1, len(daily) // 6)))
    ax2.set_xticklabels(
        [daily["fecha"].iloc[i].strftime("%d/%m") for i in range(0, len(daily), max(1, len(daily) // 6))],
        rotation=45, fontsize=8, ha="right"
    )
    ax2.set_title("Gasto Diario + Tendencia", fontsize=13, pad=10)
    ax2.set_ylabel("Monto ($)")
    ax2.yaxis.set_major_formatter(ticker.FuncFormatter(_fmt_clp))

    # --- 3. Top 5 gastos más grandes (abajo izq) ---
    ax3 = fig.add_subplot(gs[1, 0])
    top5 = df.nlargest(5, "monto")[["descripcion", "monto", "categoria", "fecha"]].reset_index(drop=True)
    y_pos = range(len(top5) - 1, -1, -1)
    colors_top = sns.color_palette("Reds_r", len(top5))
    ax3.barh(y_pos, top5["monto"], color=colors_top, edgecolor="white", linewidth=0.8)
    ax3.set_yticks(list(y_pos))
    ax3.set_yticklabels([f"{r['descripcion'][:28]}\n({r['fecha'].strftime('%d/%m')})" for _, r in top5.iterrows()],
                        fontsize=8)
    for i, v in enumerate(top5["monto"]):
        ax3.text(v + top5["monto"].max() * 0.02, len(top5) - 1 - i, _fmt_clp(v), va="center", fontsize=10)
    ax3.set_title("Top 5 Gastos", fontsize=13, pad=10)
    ax3.set_xlabel("")
    ax3.xaxis.set_major_formatter(ticker.FuncFormatter(_fmt_clp))
    sns.despine(left=True, ax=ax3)

    # --- 4. Distribución por medio de pago (abajo der) ---
    ax4 = fig.add_subplot(gs[1, 1])
    medio = df.groupby("medio_pago")["monto"].sum().sort_values(ascending=True).reset_index()
    colors_medio = sns.color_palette("Pastel1", len(medio))
    ax4.barh(medio["medio_pago"], medio["monto"], color=colors_medio, edgecolor="white", linewidth=0.8)
    for i, v in enumerate(medio["monto"]):
        ax4.text(v + medio["monto"].max() * 0.02, i, _fmt_clp(v), va="center", fontsize=10)
    ax4.set_title("Por Medio de Pago", fontsize=13, pad=10)
    ax4.xaxis.set_major_formatter(ticker.FuncFormatter(_fmt_clp))
    sns.despine(left=True, ax=ax4)

    fig.savefig(path, dpi=150, bbox_inches="tight")
    plt.close(fig)


def _chart_categorias(df: pd.DataFrame, path: Path):
    """Desglose por categoría: barras + promedio por transacción."""
    fig, axes = plt.subplots(1, 2, figsize=(14, 6))
    fig.suptitle("DESGLOSE POR CATEGORIA", fontsize=18, fontweight="bold", y=1.02)

    # Total por categoría
    cat = df.groupby("categoria")["monto"].sum().sort_values(ascending=True).reset_index()
    colors = sns.color_palette("Set2", len(cat))
    axes[0].barh(cat["categoria"], cat["monto"], color=colors, edgecolor="white", linewidth=0.8)
    for i, v in enumerate(cat["monto"]):
        axes[0].text(v + cat["monto"].max() * 0.02, i, _fmt_clp(v), va="center", fontsize=10)
    axes[0].set_title("Total por Categoria", fontsize=13, pad=10)
    axes[0].xaxis.set_major_formatter(ticker.FuncFormatter(_fmt_clp))
    sns.despine(left=True, ax=axes[0])

    # Cantidad de transacciones + promedio
    cat_stats = df.groupby("categoria").agg(
        total=("monto", "sum"),
        count=("monto", "count"),
        promedio=("monto", "mean")
    ).sort_values("total", ascending=True).reset_index()

    x = range(len(cat_stats))
    bars = axes[1].barh(cat_stats["categoria"], cat_stats["count"],
                        color=sns.color_palette("Pastel2", len(cat_stats)),
                        edgecolor="white", linewidth=0.8)
    for i, (cnt, prom) in enumerate(zip(cat_stats["count"], cat_stats["promedio"])):
        axes[1].text(cnt + 0.2, i, f"{cnt}x (prom: {_fmt_clp(prom)})", va="center", fontsize=9)
    axes[1].set_title("# Transacciones (promedio c/u)", fontsize=13, pad=10)
    axes[1].set_xlabel("Cantidad")
    sns.despine(left=True, ax=axes[1])

    total = df["monto"].sum()
    fig.text(0.5, -0.02, f"Total general: ${total:,.0f}", ha="center", fontsize=12, style="italic",
             bbox={"boxstyle": "round,pad=0.3", "facecolor": "#e8f4f8", "alpha": 0.8})

    plt.tight_layout()
    fig.savefig(path, dpi=150, bbox_inches="tight")
    plt.close(fig)


def _chart_mensual(df: pd.DataFrame, path: Path):
    """Gastos mensuales: barras + tendencia + desglose categorías por mes."""
    fig, axes = plt.subplots(2, 1, figsize=(12, 10), gridspec_kw={"height_ratios": [1, 1.2]})
    fig.suptitle("ANALISIS MENSUAL", fontsize=18, fontweight="bold", y=1.01)

    df = df.copy()
    df["mes"] = df["fecha"].dt.to_period("M").astype(str)
    df["mes_label"] = df["fecha"].dt.strftime("%b %Y")

    # --- Arriba: total mensual con tendencia ---
    monthly = df.groupby("mes").agg(
        total=("monto", "sum"),
        count=("monto", "count"),
        mes_label=("mes_label", "first")
    ).reset_index()

    bars = axes[0].bar(range(len(monthly)), monthly["total"],
                       color=sns.color_palette("coolwarm", len(monthly)),
                       edgecolor="white", linewidth=0.8)

    # Tendencia
    if len(monthly) > 1:
        z = np.polyfit(range(len(monthly)), monthly["total"], 1)
        p = np.poly1d(z)
        axes[0].plot(range(len(monthly)), p(range(len(monthly))), "--", color="#e74c3c",
                     linewidth=2, label=f"Tendencia ({'↑' if z[0] > 0 else '↓'} ${abs(z[0]):,.0f}/mes)")
        axes[0].legend(fontsize=10)

    # Variación mes a mes
    for i, (total, cnt) in enumerate(zip(monthly["total"], monthly["count"])):
        label = _fmt_clp(total)
        if i > 0:
            prev = monthly["total"].iloc[i - 1]
            pct = ((total - prev) / prev) * 100 if prev else 0
            color = "#e74c3c" if pct > 0 else "#27ae60"
            sign = "+" if pct > 0 else ""
            label += f"\n({sign}{pct:.0f}%)"
        axes[0].text(i, total + monthly["total"].max() * 0.02, label,
                     ha="center", fontsize=9, fontweight="bold")

    axes[0].set_xticks(range(len(monthly)))
    axes[0].set_xticklabels(monthly["mes_label"], fontsize=10)
    axes[0].set_title("Total Mensual + Tendencia", fontsize=13, pad=10)
    axes[0].yaxis.set_major_formatter(ticker.FuncFormatter(_fmt_clp))
    axes[0].set_ylabel("Monto ($)")

    # --- Abajo: stacked bar por categoría por mes ---
    pivot = df.pivot_table(index="mes", columns="categoria", values="monto",
                           aggfunc="sum", fill_value=0)
    pivot = pivot.reindex(monthly["mes"])  # ordenar

    colors_cat = sns.color_palette("Set2", len(pivot.columns))
    pivot.plot(kind="bar", stacked=True, ax=axes[1], color=colors_cat,
               edgecolor="white", linewidth=0.5)
    axes[1].set_xticklabels(monthly["mes_label"], rotation=0, fontsize=10)
    axes[1].set_title("Composición Mensual por Categoría", fontsize=13, pad=10)
    axes[1].set_ylabel("Monto ($)")
    axes[1].set_xlabel("")
    axes[1].yaxis.set_major_formatter(ticker.FuncFormatter(_fmt_clp))
    axes[1].legend(title="Categoría", bbox_to_anchor=(1.02, 1), loc="upper left", fontsize=9)

    plt.tight_layout()
    fig.savefig(path, dpi=150, bbox_inches="tight")
    plt.close(fig)
