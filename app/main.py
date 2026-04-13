"""FastAPI webhook para recibir mensajes de WhatsApp (Twilio) y procesar gastos."""

import asyncio
import logging
import re
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, Form, Request, Response
from fastapi.staticfiles import StaticFiles

from app.ai_parser import parse_expense, transcribe_audio_with_ollama
from app.charts import generate_report
from app.config import CSV_PATH
from app.media import audio_to_base64, download_media, image_to_base64, pdf_to_images_base64
from app.storage import delete_expense, edit_expense, get_last_expenses, load_expenses, save_expense
from app.whatsapp import extract_message_data, send_confirm_buttons, send_message

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Contexto de conversación simple (en memoria, por número de teléfono)
# En producción esto iría a Redis o similar
conversation_context: dict[str, list[dict]] = {}
MAX_CONTEXT_MESSAGES = 6  # últimos 3 pares user/assistant

# Gastos pendientes de confirmación (por número de teléfono)
pending_expenses: dict[str, dict] = {}

# Ediciones pendientes (por número de teléfono)
# States: "select" (eligiendo cuál gasto), "describe" (qué cambiar), "confirm" (confirmar cambio)
pending_edits: dict[str, dict] = {}

# Palabras que significan "sí" o "no" para confirmar
YES_WORDS = {"si", "sí", "yes", "dale", "ok", "okey", "confirmo", "va", "sip", "sep", "see", "claro", "bueno", "✅ sí"}
NO_WORDS = {"no", "nop", "nope", "cancel", "cancelar", "nel", "nah", "na", "❌ no"}


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Crear directorio de charts
    charts_dir = CSV_PATH.parent / "charts"
    charts_dir.mkdir(parents=True, exist_ok=True)
    logger.info("🚀 GastAI arrancando...")
    yield
    logger.info("GastAI apagándose")


app = FastAPI(title="GastAI", lifespan=lifespan)

# Servir imágenes de charts
charts_path = CSV_PATH.parent / "charts"
charts_path.mkdir(parents=True, exist_ok=True)
app.mount("/charts", StaticFiles(directory=str(charts_path)), name="charts")


# Timeout para la IA (en segundos) - si se pasa, manda mensaje de error
AI_TIMEOUT = 90


@app.post("/webhook")
async def handle_webhook(request: Request, background_tasks: BackgroundTasks):
    """Recibe mensajes de WhatsApp via Twilio y procesa gastos.
    
    Responde 200 inmediato a Twilio y procesa en background para evitar retries.
    """
    form = await request.form()
    form_data = dict(form)

    msg_data = extract_message_data(form_data)
    if not msg_data:
        return Response(content="<Response></Response>", media_type="application/xml")

    # Capturar host info antes de que el request se cierre
    host = request.headers.get("x-forwarded-host") or request.headers.get("host", "localhost:8000")
    scheme = request.headers.get("x-forwarded-proto", "https")

    # Procesar en background para no bloquear la respuesta a Twilio
    background_tasks.add_task(_process_message, msg_data, host, scheme)

    return Response(content="<Response></Response>", media_type="application/xml")


def _format_gasto_details(gasto: dict) -> str:
    """Formatea detalles de un gasto para mostrar en botones."""
    medio = gasto.get('medio_pago') or 'no especificado'
    return (
        f"📅 Fecha: {gasto.get('fecha', 'hoy')}\n"
        f"💰 Monto: ${gasto.get('monto', 0):,}\n"
        f"📁 Categoría: {gasto.get('categoria', '?')}\n"
        f"📝 Descripción: {gasto.get('descripcion', '?')}\n"
        f"💳 Medio: {medio}"
    )


async def _process_message(msg_data: dict, host: str, scheme: str):
    """Procesa el mensaje en background."""
    phone = msg_data["from"]
    text = msg_data["text"]
    media_url = msg_data.get("media_url")
    media_type = msg_data.get("media_type", "") or ""
    button_payload = msg_data.get("button_payload")

    try:
        await _process_message_inner(phone, text, media_url, media_type, host, scheme, button_payload)
    except Exception as e:
        logger.error(f"Error fatal procesando mensaje de {phone}: {e}", exc_info=True)
        try:
            send_message(phone, "Ups, algo falló 😅 Intenta de nuevo.")
        except Exception:
            pass


async def _process_message_inner(phone: str, text: str, media_url: str | None,
                                  media_type: str, host: str, scheme: str,
                                  button_payload: str | None = None):
    """Lógica principal de procesamiento."""
    logger.info(f"Procesando mensaje de {phone}: text='{text}' media_type={media_type} button={button_payload}")

    # --- Verificar si hay gasto pendiente de confirmación ---
    if phone in pending_expenses and not media_url:
        answer = text.strip().lower()
        is_yes = button_payload == "confirm_yes" or answer in YES_WORDS
        is_no = button_payload == "confirm_no" or answer in NO_WORDS
        pending = pending_expenses[phone]

        if is_yes:
            # Confirmar y guardar
            if pending.get("type") == "multiple":
                gastos = pending["gastos"]
                lines = [f"✅ {len(gastos)} gastos registrados!\n"]
                for g in gastos:
                    row = save_expense(g, telefono=phone)
                    lines.append(f"  💰 ${row['monto']:,} - {row['categoria']} - {row['descripcion']}")
                reply = "\n".join(lines)
            else:
                row = save_expense(pending["gasto"], telefono=phone)
                reply = (
                    f"✅ Gasto registrado!\n"
                    f"📅 {row['fecha']} {row['hora']}\n"
                    f"💰 ${row['monto']:,}\n"
                    f"📁 {row['categoria']}\n"
                    f"📝 {row['descripcion']}"
                )
            pending_expenses.pop(phone, None)
            conversation_context.pop(phone, None)
            send_message(phone, reply)
            logger.info(f"Gasto confirmado por {phone}")
            return

        elif is_no:
            pending_expenses.pop(phone, None)
            send_message(phone, "❌ Cancelado. Mándame el gasto de nuevo o corrígelo 👍")
            return

        else:
            # No es sí ni no → tratar como corrección del gasto pendiente
            if pending.get("type") == "single":
                gasto = pending["gasto"]
                # Enviar la corrección a la AI con contexto del gasto actual
                correction_prompt = (
                    f"El usuario tenía este gasto pendiente: "
                    f"monto={gasto.get('monto')}, categoria={gasto.get('categoria')}, "
                    f"descripcion={gasto.get('descripcion')}, medio_pago={gasto.get('medio_pago')}, "
                    f"fecha={gasto.get('fecha')}. "
                    f"El usuario quiere corregir algo y dice: \"{text}\". "
                    f"Devuelve el gasto COMPLETO corregido con action=\"save\"."
                )
                try:
                    corrected = parse_expense(correction_prompt)
                    if corrected.get("action") == "save":
                        details = _format_gasto_details(corrected)
                        pending_expenses[phone] = {"type": "single", "gasto": corrected}
                        send_confirm_buttons(phone, f"Corregido! ¿Registro este gasto?\n\n{details}")
                        return
                except Exception as e:
                    logger.error(f"Error corrigiendo gasto: {e}")

            # Si falló la corrección o es multiple, limpiar y seguir flujo normal
            pending_expenses.pop(phone, None)

    # --- Verificar si hay edición pendiente ---
    if phone in pending_edits and not media_url:
        edit_state = pending_edits[phone]
        answer = text.strip().lower()

        if edit_state["state"] == "confirm":
            # Esperando sí/no para confirmar edición
            is_yes = button_payload == "confirm_yes" or answer in YES_WORDS
            is_no = button_payload == "confirm_no" or answer in NO_WORDS

            if is_yes:
                edited = edit_expense(telefono=phone, index=edit_state["index"],
                                      updates=edit_state["updates"])
                if edited:
                    reply = (
                        f"✏️ Gasto editado!\n"
                        f"📅 {edited['fecha']} {edited.get('hora', '')}\n"
                        f"💰 ${int(float(edited['monto'])):,}\n"
                        f"📁 {edited['categoria']}\n"
                        f"📝 {edited['descripcion']}"
                    )
                else:
                    reply = "No encontré ese gasto para editar 🤔"
                pending_edits.pop(phone, None)
                send_message(phone, reply)
                return
            elif is_no:
                pending_edits.pop(phone, None)
                send_message(phone, "❌ Edición cancelada 👍")
                return
            else:
                # No es sí ni no → cancelar y procesar como mensaje normal
                pending_edits.pop(phone, None)

        elif edit_state["state"] == "select":
            # Esperando número (1-5) para elegir gasto
            num_match = re.search(r'\d+', answer)
            if num_match:
                selection = int(num_match.group())
                expenses = edit_state["expenses"]
                if 1 <= selection <= len(expenses):
                    selected = expenses[selection - 1]
                    edit_state["index"] = selection - 1
                    edit_state["original"] = selected
                    edit_state["state"] = "describe"
                    details = _format_gasto_details(selected)
                    send_message(phone, f"Gasto seleccionado:\n{details}\n\n¿Qué quieres cambiar?")
                    return
                else:
                    send_message(phone, f"Elige un número del 1 al {len(expenses)} 👆")
                    return
            else:
                # No es número → cancelar y procesar normalmente
                pending_edits.pop(phone, None)

        elif edit_state["state"] == "describe":
            # El usuario describe qué cambiar → parsear con AI
            original = edit_state["original"]
            correction_prompt = (
                f"El usuario quiere editar este gasto: "
                f"monto={original.get('monto')}, categoria={original.get('categoria')}, "
                f"descripcion={original.get('descripcion')}, medio_pago={original.get('medio_pago')}, "
                f"fecha={original.get('fecha')}. "
                f"El usuario dice: \"{text}\". "
                f"Devuelve action=\"edit\" con index=0 y updates con SOLO los campos que cambian."
            )
            try:
                result = await asyncio.wait_for(
                    asyncio.to_thread(parse_expense, correction_prompt),
                    timeout=AI_TIMEOUT,
                )
                if result.get("action") == "edit" and result.get("updates"):
                    updates = result["updates"]
                    edit_state["updates"] = updates
                    edit_state["state"] = "confirm"

                    # Preview de cambios
                    emojis = {"monto": "💰", "categoria": "📁", "descripcion": "📝",
                              "medio_pago": "💳", "fecha": "📅"}
                    changes = []
                    for key, new_val in updates.items():
                        old_val = original.get(key, "?")
                        e = emojis.get(key, "")
                        changes.append(f"  {e} {key}: {old_val} → {new_val}")

                    preview = "✏️ Cambios propuestos:\n\n" + "\n".join(changes)
                    send_confirm_buttons(phone, preview)
                    return
            except Exception as e:
                logger.error(f"Error parsing edit description: {e}")

            pending_edits.pop(phone, None)
            send_message(phone, "No entendí qué quieres cambiar 🤔 Intenta de nuevo.")
            return

    # --- Procesar media si existe ---
    image_b64 = None
    pdf_images = None

    try:
        if media_url and media_type.startswith("image/"):
            # Foto: boleta, captura banco, etc.
            logger.info(f"Descargando imagen de {media_url}")
            img_bytes = download_media(media_url)
            image_b64 = image_to_base64(img_bytes)
            send_message(phone, "📸 Analizando tu imagen...")
            if not text:
                text = ""  # parse_expense maneja el default prompt

        elif media_url and media_type == "application/pdf":
            # PDF: factura, boleta, comprobante
            logger.info(f"Descargando PDF de {media_url}")
            pdf_bytes = download_media(media_url)
            pdf_images = pdf_to_images_base64(pdf_bytes)
            if not pdf_images:
                send_message(phone, "No pude leer el PDF 😅 Intenta mandarlo como foto.")
                return
            send_message(phone, f"📄 Analizando PDF ({len(pdf_images)} página{'s' if len(pdf_images) > 1 else ''})...")
            # Usar la primera página como imagen principal
            image_b64 = pdf_images[0]
            if not text:
                text = "Analiza esta factura/boleta PDF y extrae los gastos."

        elif media_url and media_type.startswith("audio/"):
            # Audio: nota de voz WhatsApp (OGG/OGA)
            logger.info(f"Descargando audio de {media_url}")
            audio_bytes = download_media(media_url)
            audio_b64 = audio_to_base64(audio_bytes)  # OGG → WAV → base64

            send_message(phone, "🎤 Escuchando tu audio...")

            # Transcribir con Gemma 4 via Ollama nativa
            transcription = transcribe_audio_with_ollama(audio_b64)
            logger.info(f"Transcripción: {transcription}")

            if not transcription:
                send_message(phone, "No pude entender el audio 😅 ¿Puedes mandarlo de nuevo o escribirlo?")
                return

            # Usar la transcripción como texto del mensaje
            text = transcription

    except Exception as e:
        logger.error(f"Error procesando media: {e}")
        send_message(phone, "No pude procesar el archivo 😅 Intenta de nuevo o mándalo como texto.")
        return

    # Si no hay texto ni imagen que procesar, salir
    if not text and not image_b64:
        return

    # Obtener contexto de conversación
    ctx = conversation_context.get(phone, [])

    # Parsear con AI (con timeout)
    t0 = time.monotonic()
    try:
        if pdf_images and len(pdf_images) > 1:
            # PDF multi-página: procesar cada página y combinar gastos
            all_gastos = []
            for i, page_b64 in enumerate(pdf_images):
                page_text = text if i == 0 else f"Página {i+1} del PDF. Extrae los gastos."
                page_result = await asyncio.wait_for(
                    asyncio.to_thread(parse_expense, page_text, None, page_b64),
                    timeout=AI_TIMEOUT,
                )
                if page_result.get("action") == "save":
                    all_gastos.append(page_result)
                elif page_result.get("action") == "save_multiple":
                    all_gastos.extend(page_result.get("gastos", []))
            # Combinar resultados
            if len(all_gastos) == 1:
                result = all_gastos[0]
                result["action"] = "save"
            elif len(all_gastos) > 1:
                result = {"action": "save_multiple", "gastos": all_gastos}
            else:
                result = {"action": "chat", "reply": "No encontré gastos en el PDF 🤔"}
        else:
            result = await asyncio.wait_for(
                asyncio.to_thread(parse_expense, text,
                                  ctx if ctx else None, image_b64),
                timeout=AI_TIMEOUT,
            )
    except asyncio.TimeoutError:
        elapsed = time.monotonic() - t0
        logger.error(f"Timeout ({elapsed:.1f}s) procesando mensaje de {phone}")
        send_message(phone, "Me demoré mucho analizando eso 😅 ¿Puedes intentar de nuevo? Si es imagen, prueba con una más nítida.")
        return
    except Exception as e:
        logger.error(f"Error parseando gasto: {e}")
        send_message(phone, "Ups, tuve un error procesando tu mensaje. Intenta de nuevo 🙏")
        return

    elapsed = time.monotonic() - t0
    action = result.get("action", "chat")
    logger.info(f"⏱️ AI respondió en {elapsed:.1f}s — action={action}")

    if action == "save":
        # Mostrar resumen y pedir confirmación con botones
        gasto = result
        details = _format_gasto_details(gasto)
        pending_expenses[phone] = {"type": "single", "gasto": gasto}
        conversation_context.pop(phone, None)
        send_confirm_buttons(phone, f"¿Registro este gasto?\n\n{details}")
        logger.info(f"Confirmación enviada a {phone} (botones)")
        return

    elif action == "save_multiple":
        gastos = result.get("gastos", [])
        if not gastos:
            reply = "No encontré gastos en la imagen 🤔"
        else:
            lines = [f"Encontré {len(gastos)} gastos:\n"]
            for i, g in enumerate(gastos, 1):
                medio = g.get('medio_pago') or 'no especificado'
                lines.append(
                    f"{i}. 💰 ${g.get('monto', 0):,} - {g.get('categoria', '?')} "
                    f"- {g.get('descripcion', '?')} ({medio})"
                )
            details = "\n".join(lines)
            pending_expenses[phone] = {"type": "multiple", "gastos": gastos}
            conversation_context.pop(phone, None)
            send_confirm_buttons(phone, details)
            logger.info(f"Confirmación múltiple enviada a {phone} (botones)")
            return
        conversation_context.pop(phone, None)

    elif action == "report":
        report_type = result.get("report_type", "general")
        month = result.get("month")
        chart_path = generate_report(phone, report_type, month=month)
        if chart_path:
            chart_filename = Path(chart_path).name
            chart_url = f"{scheme}://{host}/charts/{chart_filename}"
            month_label = f" ({month})" if month and month != "all" else ""
            send_message(phone, f"📊 Acá está tu reporte{month_label}:", media_url=chart_url)
            logger.info(f"Reporte enviado a {phone}: {chart_url}")
            return
        else:
            reply = "No tienes gastos registrados para ese período 🤷"
        conversation_context.pop(phone, None)

    elif action == "detail":
        # Lista detallada de gastos filtrada por fecha/categoría
        all_expenses = load_expenses()
        user_expenses = [e for e in all_expenses if e["telefono"] == phone]

        if not user_expenses:
            send_message(phone, "No tienes gastos registrados aún 🤷")
            return

        # Aplicar filtros
        month_filter = result.get("month")
        date_from = result.get("date_from")
        date_to = result.get("date_to")
        cat_filter = result.get("categoria")

        filtered = user_expenses
        if month_filter and month_filter != "all":
            filtered = [e for e in filtered if e["fecha"].startswith(month_filter)]
        if date_from:
            filtered = [e for e in filtered if e["fecha"] >= date_from]
        if date_to:
            filtered = [e for e in filtered if e["fecha"] <= date_to]
        if cat_filter:
            filtered = [e for e in filtered if e["categoria"].lower() == cat_filter.lower()]

        if not filtered:
            send_message(phone, "No encontré gastos para ese período/filtro 🤷")
            return

        # Calcular total y formatear lista
        total = sum(float(e["monto"]) for e in filtered)
        n = len(filtered)

        # Header
        if month_filter and month_filter != "all":
            header = f"📋 *Detalle de gastos ({month_filter})*"
        elif date_from or date_to:
            rango = f"{date_from or '...'} al {date_to or '...'}"
            header = f"📋 *Detalle de gastos ({rango})*"
        else:
            header = "📋 *Detalle de gastos*"

        if cat_filter:
            header += f" — _{cat_filter}_"

        lines = [header, f"*{n} gastos — Total: ${total:,.0f}*", ""]

        for e in filtered:
            fecha = e["fecha"]
            hora = e.get("hora", "")
            monto = float(e["monto"])
            cat = e["categoria"]
            desc = e["descripcion"]
            pago = e.get("medio_pago", "")
            pago_str = f" ({pago})" if pago and pago != "no especificado" else ""
            lines.append(f"• {fecha} {hora} — *${monto:,.0f}* {desc}{pago_str} [{cat}]")

        # WhatsApp tiene límite de ~1600 chars por mensaje
        reply_text = "\n".join(lines)
        if len(reply_text) > 1500:
            # Partir en chunks
            chunks = []
            current = lines[0] + "\n" + lines[1] + "\n" + lines[2] + "\n"
            for line in lines[3:]:
                if len(current) + len(line) + 1 > 1500:
                    chunks.append(current)
                    current = ""
                current += line + "\n"
            if current:
                chunks.append(current)
            for chunk in chunks:
                send_message(phone, chunk.strip())
        else:
            send_message(phone, reply_text)

        logger.info(f"Detalle enviado a {phone}: {n} gastos")
        conversation_context.pop(phone, None)
        return

    elif action == "edit":
        index = int(result.get("index", 0))
        updates = result.get("updates", {})
        last_expenses = get_last_expenses(phone, n=5)

        if not last_expenses:
            reply = "No tienes gastos registrados para editar 🤷"
            send_message(phone, reply)
            return

        if updates:
            # Edición directa con cambios claros → mostrar preview y confirmar
            if index < len(last_expenses):
                original = last_expenses[index]
                emojis = {"monto": "💰", "categoria": "📁", "descripcion": "📝",
                          "medio_pago": "💳", "fecha": "📅"}
                changes = []
                for key, new_val in updates.items():
                    old_val = original.get(key, "?")
                    e = emojis.get(key, "")
                    changes.append(f"  {e} {key}: {old_val} → {new_val}")

                preview = "✏️ Cambios propuestos:\n\n" + "\n".join(changes)
                pending_edits[phone] = {
                    "state": "confirm",
                    "index": index,
                    "updates": updates,
                    "original": original,
                }
                conversation_context.pop(phone, None)
                send_confirm_buttons(phone, preview)
                return
            else:
                reply = "No encontré ese gasto 🤔"
        else:
            # Sin cambios específicos → mostrar lista para elegir
            lines = ["¿Cuál gasto quieres editar?\n"]
            for i, exp in enumerate(last_expenses, 1):
                lines.append(
                    f"{i}. 💰 ${int(float(exp['monto'])):,} - {exp['categoria']} "
                    f"- {exp['descripcion']} ({exp['fecha']} {exp.get('hora', '')})"
                )
            lines.append("\nResponde con el número")
            pending_edits[phone] = {
                "state": "select",
                "expenses": last_expenses,
            }
            conversation_context.pop(phone, None)
            send_message(phone, "\n".join(lines))
            return

        conversation_context.pop(phone, None)

    elif action == "delete":
        index = int(result.get("index", 0))
        deleted = delete_expense(telefono=phone, index=index)
        if deleted:
            reply = (
                f"🗑️ Gasto eliminado:\n"
                f"💰 ${int(float(deleted['monto'])):,} - {deleted['categoria']} - {deleted['descripcion']}"
            )
        else:
            reply = "No encontré ese gasto para eliminar 🤔"
        conversation_context.pop(phone, None)

    elif action == "ask":
        reply = result.get("question", "¿Me puedes dar más detalles?")
        ctx.append({"role": "user", "content": text})
        ctx.append({"role": "assistant", "content": reply})
        conversation_context[phone] = ctx[-MAX_CONTEXT_MESSAGES:]

    else:  # chat
        reply = result.get("reply", "Mándame tus gastos y los registro 💪")
        conversation_context.pop(phone, None)

    send_message(phone, reply)
    logger.info(f"Respuesta a {phone}: {reply}")


@app.get("/health")
async def health():
    return {"status": "healthy", "app": "GastAI"}
