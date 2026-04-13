"""Script para probar el parser de AI desde la terminal."""
import json
import sys
sys.path.insert(0, ".")

from app.ai_parser import parse_expense

mensajes = [
    "5 lucas en el super",
    "Uber 3500",
    "pagué 20 lucas",
    "15 lucas almuerzo con tarjeta",
    "hola!",
]

for msg in mensajes:
    print(f"\n{'='*50}")
    print(f"📩 Mensaje: {msg}")
    result = parse_expense(msg)
    print(f"🤖 Respuesta: {json.dumps(result, ensure_ascii=False, indent=2)}")
