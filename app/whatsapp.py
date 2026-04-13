"""Cliente para WhatsApp via Twilio."""

import json
import logging

import httpx
from twilio.rest import Client

from app.config import TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, TWILIO_WHATSAPP_NUMBER

logger = logging.getLogger(__name__)

client = Client(TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN)

# Cache del Content Template SID para confirmaciones
_confirm_template_sid: str | None = None


def send_message(to: str, text: str, media_url: str | None = None) -> str:
    """Envía un mensaje de texto (y opcionalmente imagen) por WhatsApp via Twilio.

    Args:
        to: Número con formato whatsapp:+56912345678
        text: Texto del mensaje
        media_url: URL pública de la imagen a enviar
    """
    kwargs = {
        "from_": TWILIO_WHATSAPP_NUMBER,
        "body": text,
        "to": to,
    }
    if media_url:
        kwargs["media_url"] = [media_url]

    message = client.messages.create(**kwargs)
    return message.sid


def _get_or_create_confirm_template() -> str:
    """Obtiene o crea el Content Template para confirmaciones con botones."""
    global _confirm_template_sid
    if _confirm_template_sid:
        return _confirm_template_sid

    auth = (TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN)

    # Buscar si ya existe
    resp = httpx.get("https://content.twilio.com/v1/Content", auth=auth, timeout=15)
    if resp.status_code == 200:
        for tpl in resp.json().get("contents", []):
            if tpl.get("friendly_name") == "gastai_confirm":
                _confirm_template_sid = tpl["sid"]
                logger.info(f"Template existente: {_confirm_template_sid}")
                return _confirm_template_sid

    # Crear nuevo template
    data = {
        "friendly_name": "gastai_confirm",
        "language": "es",
        "types": {
            "twilio/quick-reply": {
                "body": "🧾 Confirma:\n\n{{1}}",
                "actions": [
                    {"id": "confirm_yes", "title": "✅ Sí"},
                    {"id": "confirm_no", "title": "❌ No"},
                ],
            },
            "twilio/text": {
                "body": "🧾 Confirma:\n\n{{1}}\n\nResponde *si* o *no*",
            },
        },
        "variables": {"1": "Detalle del gasto"},
    }
    resp = httpx.post(
        "https://content.twilio.com/v1/Content",
        json=data,
        auth=auth,
        timeout=15,
    )
    resp.raise_for_status()
    _confirm_template_sid = resp.json()["sid"]
    logger.info(f"Template creado: {_confirm_template_sid}")
    return _confirm_template_sid


def send_confirm_buttons(to: str, details: str) -> str:
    """Envía mensaje de confirmación con botones Sí/No.

    Args:
        to: Número con formato whatsapp:+56912345678
        details: Texto con el detalle del gasto a confirmar
    """
    try:
        content_sid = _get_or_create_confirm_template()
        message = client.messages.create(
            from_=TWILIO_WHATSAPP_NUMBER,
            content_sid=content_sid,
            content_variables=json.dumps({"1": details}),
            to=to,
        )
        return message.sid
    except Exception as e:
        logger.warning(f"Error enviando botones, fallback a texto: {e}")
        # Fallback a texto plano si falla
        return send_message(to, f"🧾 Confirma:\n\n{details}\n\nResponde *si* o *no*")


def extract_message_data(form_data: dict) -> dict | None:
    """Extrae mensaje de texto y/o media del webhook de Twilio.

    Returns:
        dict con "from", "text", "message_id", y opcionalmente
        "media_url", "media_type" (image/*, audio/*).
        None si no hay sender.
    """
    body = form_data.get("Body", "").strip()
    sender = form_data.get("From", "")
    num_media = int(form_data.get("NumMedia", "0"))

    if not sender:
        return None

    # Sin texto y sin media → nada que procesar
    if not body and num_media == 0:
        return None

    data = {
        "from": sender,
        "text": body,
        "message_id": form_data.get("MessageSid", ""),
        "media_url": None,
        "media_type": None,
        "button_payload": form_data.get("ButtonPayload", None),
    }

    if num_media > 0:
        data["media_url"] = form_data.get("MediaUrl0", "")
        data["media_type"] = form_data.get("MediaContentType0", "")

    return data
