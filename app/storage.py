"""CSV storage layer para gastos."""

import csv
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from app.config import CSV_PATH

CHILE_TZ = ZoneInfo("America/Santiago")
FIELDNAMES = ["telefono", "fecha", "hora", "monto", "categoria", "descripcion", "medio_pago"]


def _ensure_csv():
    """Crea el CSV con headers si no existe."""
    CSV_PATH.parent.mkdir(parents=True, exist_ok=True)
    if not CSV_PATH.exists():
        with open(CSV_PATH, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
            writer.writeheader()


def save_expense(data: dict, telefono: str = "") -> dict:
    """Guarda un gasto en el CSV.

    Args:
        data: dict con monto, categoria, descripcion, medio_pago, fecha
        telefono: número de teléfono del usuario

    Returns:
        El registro guardado con todos los campos.
    """
    _ensure_csv()

    now = datetime.now(CHILE_TZ)
    row = {
        "telefono": telefono,
        "fecha": data.get("fecha") or now.strftime("%Y-%m-%d"),
        "hora": now.strftime("%H:%M"),
        "monto": data.get("monto", 0),
        "categoria": data.get("categoria", "otro"),
        "descripcion": data.get("descripcion", ""),
        "medio_pago": data.get("medio_pago") or "no especificado",
    }

    with open(CSV_PATH, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
        writer.writerow(row)

    return row


def load_expenses() -> list[dict]:
    """Carga todos los gastos del CSV."""
    _ensure_csv()

    with open(CSV_PATH, "r", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        return list(reader)


def get_last_expenses(telefono: str, n: int = 5) -> list[dict]:
    """Retorna los últimos N gastos de un usuario (más reciente primero)."""
    all_expenses = load_expenses()
    user_expenses = [e for e in all_expenses if e["telefono"] == telefono]
    return list(reversed(user_expenses[-n:]))


def edit_expense(telefono: str, index: int, updates: dict) -> dict | None:
    """Edita un gasto por índice (0 = más reciente) del usuario.

    Args:
        telefono: número del usuario
        index: 0 = último gasto, 1 = penúltimo, etc.
        updates: campos a actualizar (monto, categoria, descripcion, medio_pago, fecha)

    Returns:
        El registro editado, o None si no se encontró.
    """
    _ensure_csv()

    all_rows = load_expenses()

    # Encontrar los índices de gastos del usuario
    user_indices = [i for i, r in enumerate(all_rows) if r["telefono"] == telefono]
    if not user_indices or index >= len(user_indices):
        return None

    # index=0 → último, index=1 → penúltimo
    target_idx = user_indices[-(index + 1)]

    # Aplicar updates
    for key in ("monto", "categoria", "descripcion", "medio_pago", "fecha"):
        if key in updates and updates[key] is not None:
            all_rows[target_idx][key] = updates[key]

    # Reescribir CSV completo
    with open(CSV_PATH, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
        writer.writeheader()
        writer.writerows(all_rows)

    return all_rows[target_idx]


def delete_expense(telefono: str, index: int = 0) -> dict | None:
    """Elimina un gasto por índice (0 = más reciente) del usuario.

    Returns:
        El registro eliminado, o None si no se encontró.
    """
    _ensure_csv()

    all_rows = load_expenses()

    user_indices = [i for i, r in enumerate(all_rows) if r["telefono"] == telefono]
    if not user_indices or index >= len(user_indices):
        return None

    target_idx = user_indices[-(index + 1)]
    deleted = all_rows.pop(target_idx)

    with open(CSV_PATH, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES)
        writer.writeheader()
        writer.writerows(all_rows)

    return deleted
