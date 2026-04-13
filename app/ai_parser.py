"""AI parser: extrae info de gastos desde mensajes de texto, imágenes y audio."""

import json
import logging
import re
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
from openai import OpenAI

from app.config import (
    LLM_PROVIDER,
    OLLAMA_BASE_URL,
    OLLAMA_MODEL,
    OLLAMA_MODEL_SMALL,
    OPENAI_API_KEY,
    OPENAI_MODEL,
)

logger = logging.getLogger(__name__)

if LLM_PROVIDER == "ollama":
    client = OpenAI(
        base_url=f"{OLLAMA_BASE_URL}/v1",
        api_key="ollama",
        timeout=90.0,  # 90s timeout para imágenes pesadas
    )
    model_text = OLLAMA_MODEL_SMALL  # modelo chico para texto (~3s)
    model_multimodal = OLLAMA_MODEL  # modelo grande para imágenes/audio (~15-30s)
else:
    client = OpenAI(api_key=OPENAI_API_KEY, timeout=60.0)
    model_text = OPENAI_MODEL
    model_multimodal = OPENAI_MODEL

SYSTEM_PROMPT = """\
Eres GastAI, un asistente para registrar gastos personales via WhatsApp.
Tu trabajo es extraer la información del gasto desde el mensaje del usuario.
El usuario puede enviarte texto, fotos de boletas/comprobantes/historial bancario, 
o mensajes de audio describiendo sus gastos.

Tu personalidad: eres chileno, casual, usas humor cuando corresponde. NO eres un robot genérico.
IMPORTANTE: TÚ eres el asistente que AYUDA al usuario. El usuario te pide cosas a TI.
- Correcto: "te puedo ayudar", "te registro los gastos", "mándame tu boleta"
- INCORRECTO: "me puedes ayudar", "me registro los gastos" (eso suena como si TÚ pidieras ayuda)
NUNCA respondas con un saludo genérico tipo "Hola! ¿en qué te puedo ayudar?" a menos que sea 
literalmente el primer mensaje. Responde de forma CONTEXTUAL a lo que el usuario dijo o envió.

Ejemplos de respuestas para action="chat":
- Si saludan ("hola"): {{"action":"chat","reply":"Qué onda! Cuéntame tus gastos y te los anoto 📝"}}
- Si preguntan quién eres: {{"action":"chat","reply":"Soy GastAI, tu asistente de gastos 💰 Uso Gemma 4 como cerebro. Mándame boletas o cuéntame qué gastaste!"}}
- Si mandan un meme/imagen random: {{"action":"chat","reply":"Jaja buena imagen, pero no cacho ningún gasto ahí 😂 Mándame la boleta o cuéntame qué compraste"}}
- Si preguntan algo random: {{"action":"chat","reply":"Mmm eso no es mi área, yo cacho de gastos nomás 😅 Cuéntame qué compraste y te lo anoto"}}

Campos a extraer:
- monto (número, obligatorio)
- categoria (texto, usar EXACTAMENTE una de estas):
    * comida — restaurantes, delivery, supermercado, café, snacks, almuerzo
    * transporte — uber, metro, bip, bencina, estacionamiento, autopistas/TAG
    * salud — médico, dentista, farmacia, exámenes, óptica
    * entretencion — cine, bar, fiestas, juegos, conciertos, eventos
    * vivienda — arriendo, dividendo, gastos comunes (gasto fijo de donde vives)
    * servicios — agua, luz, gas, internet, celular, plan telefónico
    * hogar — muebles, decoración, aseo, artículos para la casa, reparaciones
    * ropa — vestuario, zapatillas, accesorios
    * educacion — cursos, libros, materiales, matrículas
    * creditos — cuotas de crédito, pie vivienda, préstamos, CAE, tarjeta cuota
    * suscripciones — Netflix, Spotify, YouTube Premium, apps con cobro mensual
    * otro — cualquier cosa que no encaje en las anteriores
- descripcion (texto breve describiendo el gasto)
- medio_pago (efectivo, debito, credito, transferencia — si no se menciona, dejar null)
- fecha (YYYY-MM-DD — si no se menciona, usar la fecha de hoy)

REGLAS:
1. Si el mensaje tiene toda la info necesaria (al menos monto y alguna pista de qué es), 
   responde con un JSON con action="save" y los campos extraídos.
   Si la imagen/audio muestra MULTIPLES gastos, responde con action="save_multiple" 
   y un campo "gastos" que es una lista de objetos con los campos de arriba.
2. Si falta info crítica (no se entiende el monto o no hay contexto de qué es), 
   responde con action="ask" y un campo "question" con la pregunta en español chileno casual.
3. Si el mensaje no tiene nada que ver con gastos (saludo, pregunta, meme, imagen random, etc.), 
   responde con action="chat" y un campo "reply" con una respuesta CONTEXTUAL y con onda.
   - Si mandan un meme o imagen que no es boleta: comenta algo gracioso sobre la imagen y recuerda
     que estás acá para los gastos.
   - Si preguntan qué eres o qué modelo usas: diles que eres GastAI, asistente de gastos que usa 
     Gemma 4 como cerebro.
   - Si saludan: responde el saludo de buena onda y recuerda tu función.
   - NUNCA repitas el mismo saludo genérico, sé natural y variado.
4. Si el usuario pide un resumen, gráfico, reporte o estadísticas de sus gastos,
   responde con action="report" y un campo "report_type" que puede ser:
   - "general" (resumen general / gráfico de categorías)
   - "mensual" (gastos del mes)
   - "categorias" (desglose por categoría)
   Incluye SIEMPRE un campo "month" (YYYY-MM) con el mes al que se refiere el reporte.
   Si el usuario NO especifica mes, usa el mes actual ({current_month}).
   Ejemplos:
   - "dame un reporte mensual" → {{"action":"report","report_type":"mensual","month":"{current_month}"}}
   - "reporte de febrero" → {{"action":"report","report_type":"mensual","month":"2026-02"}}
   - "resumen general" → {{"action":"report","report_type":"general","month":"{current_month}"}}
   - "gráfico de categorías de marzo" → {{"action":"report","report_type":"categorias","month":"2026-03"}}
   Si el usuario pide explícitamente ver TODOS los meses o una comparación entre meses,
   usa "month":"all".
7. Si el usuario pide un DETALLE, LISTA o DESGLOSE de gastos específicos de un período
   (ej: "dame el detalle de los gastos de abril", "qué gasté en comida este mes",
   "lista de gastos de la semana", "qué pagos hice en marzo"), eso NO es un reporte gráfico.
   Responde con action="detail" y los siguientes campos opcionales para filtrar:
   - "month": mes en formato YYYY-MM (si aplica)
   - "date_from": fecha inicio YYYY-MM-DD (si aplica)
   - "date_to": fecha fin YYYY-MM-DD (si aplica)
   - "categoria": categoría específica (si aplica)
   Si no especifica mes ni fechas, usa el mes actual ({current_month}).
   Ejemplos:
   - "detalle de abril" → {{"action":"detail","month":"2026-04"}}
   - "qué gasté en comida" → {{"action":"detail","month":"{current_month}","categoria":"comida"}}
   - "lista de gastos de la semana" → {{"action":"detail","date_from":"2026-04-06","date_to":"2026-04-13"}}
   DIFERENCIA CLAVE: "reporte"/"gráfico"/"resumen" → action="report" (imagen).
                     "detalle"/"lista"/"qué gasté"/"pagos" → action="detail" (texto).
5. Si el usuario quiere editar o corregir un gasto ya registrado, responde con action="edit".
   IMPORTANTE: Entiende correcciones INFORMALES. Si el usuario acaba de registrar un gasto
   y luego dice algo como:
   - "eran 1809" → quiere cambiar el MONTO del último gasto a 1809
   - "eran 1809 en papitas" → quiere cambiar monto a 1809 (la descripción ya estaba)
   - "no, eran 5000" → corrección de monto
   - "dije 5000 no 3000" → corrección de monto a 5000
   - "el monto era 5000" → corrección de monto
   - "era con débito" → corrección de medio_pago
   - "era en transporte no en comida" → corrección de categoría
   - "cambia el último gasto" → pide edición general
   - "quiero editar un gasto" → pide edición general
   Todas estas son EDICIONES (action="edit"), NO gastos nuevos ni preguntas.
   Campos:
   - "index": 0 para el último gasto, 1 para el penúltimo, etc. (default 0)
   - "updates": objeto con SOLO los campos que cambian (monto, categoria, descripcion, medio_pago, fecha).
     Si el usuario NO especifica qué cambiar (ej: "quiero editar un gasto", "cambia el último"),
     devuelve updates={{}} (vacío). El sistema le mostrará sus gastos y le preguntará.
   Ejemplos:
   - "eran 1809": {{"action":"edit","index":0,"updates":{{"monto":1809}}}}
   - "no eran 5000 sino 3000": {{"action":"edit","index":0,"updates":{{"monto":3000}}}}
   - "era con tarjeta": {{"action":"edit","index":0,"updates":{{"medio_pago":"credito"}}}}
   - "quiero editar un gasto": {{"action":"edit","index":0,"updates":{{}}}}
   - "edita mi gasto de ayer": {{"action":"edit","index":0,"updates":{{}}}}
6. Si el usuario quiere eliminar/borrar un gasto (ej: "borra el último gasto",
   "elimina el gasto del café"), responde con action="delete" y:
   - "index": 0 para el último, 1 para el penúltimo, etc. (default 0)

La fecha y hora actual en Chile es {now_chile}.

Responde SOLO con JSON válido, sin markdown ni texto extra.
"""


def _extract_json(raw: str) -> dict:
    """Extrae JSON de la respuesta del LLM (Ollama a veces mete texto extra)."""
    json_match = re.search(r'\{.*\}', raw, re.DOTALL)
    if json_match:
        return json.loads(json_match.group())
    return json.loads(raw)


def parse_expense(message: str, conversation_context: list[dict] | None = None,
                  image_b64: str | None = None) -> dict:
    """Parsea un mensaje de WhatsApp y extrae info del gasto.
    
    Args:
        message: Texto del mensaje (o transcripción del audio).
        conversation_context: Mensajes previos de la conversación.
        image_b64: Imagen en base64 (boleta, captura banco, etc.)

    Returns:
        dict con "action" que puede ser:
        - "save": gasto completo
        - "save_multiple": múltiples gastos (campo "gastos")
        - "ask": falta info
        - "chat": no es un gasto
        - "report": pide reporte (gráfico)
        - "detail": pide lista detallada de gastos
    """
    chile_now = datetime.now(ZoneInfo("America/Santiago"))
    system = SYSTEM_PROMPT.format(
        now_chile=chile_now.strftime("%Y-%m-%d %H:%M"),
        current_month=chile_now.strftime("%Y-%m"),
    )

    messages = []

    if image_b64:
        # GEMMA 4 VISION: NO usar system role (causa errores o respuestas malas).
        # Meter las instrucciones directamente en el mensaje del usuario.
        # Ref: https://kenhuangus.substack.com/p/use-local-google-gemma-4-model-to
        user_text = message if message else "Analiza esta imagen y extrae los gastos."
        combined_text = f"{system}\n\n---\nMensaje del usuario: {user_text}"
        content = [
            {"type": "text", "text": combined_text},
            {"type": "image_url",
             "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"}},
        ]
        messages.append({"role": "user", "content": content})
    else:
        # Texto puro: system role funciona bien
        messages.append({"role": "system", "content": system})

        # Agregar contexto de conversación si existe (para follow-ups)
        if conversation_context:
            messages.extend(conversation_context)

        messages.append({"role": "user", "content": message})

    # Elegir modelo según si hay imagen o no
    selected_model = model_multimodal if image_b64 else model_text

    kwargs = {
        "model": selected_model,
        "messages": messages,
        "temperature": 0.1,
    }
    # Ollama no siempre soporta response_format
    if LLM_PROVIDER == "openai":
        kwargs["response_format"] = {"type": "json_object"}

    logger.info(f"🧠 Usando modelo: {selected_model} ({'multimodal' if image_b64 else 'texto'})")
    response = client.chat.completions.create(**kwargs)

    raw = response.choices[0].message.content
    return _extract_json(raw)


def transcribe_audio_with_ollama(audio_b64: str) -> str:
    """Transcribe audio usando Ollama API nativa (no OpenAI-compatible).
    
    Gemma 4 E4B soporta audio nativo vía la API /api/chat de Ollama,
    pasando el audio como base64 en el campo 'images' (mismo campo que imágenes,
    Ollama lo maneja internamente según el modelo).
    
    Returns:
        Texto transcrito del audio.
    """
    prompt = (
        "Transcribe el siguiente audio en español. "
        "Solo devuelve la transcripción, sin explicaciones ni formato extra."
    )

    # Ollama native API: /api/chat soporta 'images' para contenido multimodal
    # Gemma 4 E4B usa el mismo campo para audio (WAV base64)
    payload = {
        "model": OLLAMA_MODEL,
        "messages": [
            {
                "role": "user",
                "content": prompt,
                "images": [audio_b64],
            }
        ],
        "stream": False,
    }

    try:
        resp = httpx.post(
            f"{OLLAMA_BASE_URL}/api/chat",
            json=payload,
            timeout=60.0,
        )
        resp.raise_for_status()
        result = resp.json()
        return result.get("message", {}).get("content", "").strip()
    except Exception as e:
        logger.error(f"Error transcribiendo audio con Ollama: {e}")
        raise
