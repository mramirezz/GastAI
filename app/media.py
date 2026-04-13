"""Descarga y procesamiento de media (audio/imágenes) desde Twilio."""

import base64
import logging
import subprocess
import tempfile
from pathlib import Path

import httpx

from app.config import TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN

logger = logging.getLogger(__name__)


def download_media(media_url: str) -> bytes:
    """Descarga un archivo media desde Twilio (requiere auth)."""
    resp = httpx.get(
        media_url,
        auth=(TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN),
        follow_redirects=True,
        timeout=30.0,
    )
    resp.raise_for_status()
    return resp.content


def image_to_base64(image_bytes: bytes) -> str:
    """Convierte bytes de imagen a base64 string."""
    return base64.b64encode(image_bytes).decode("utf-8")


def audio_ogg_to_wav(ogg_bytes: bytes) -> str:
    """Convierte audio OGG (WhatsApp) a WAV 16kHz mono para Gemma 4.

    Returns:
        Path al archivo WAV temporal.
    """
    with tempfile.NamedTemporaryFile(suffix=".ogg", delete=False) as ogg_file:
        ogg_file.write(ogg_bytes)
        ogg_path = ogg_file.name

    wav_path = ogg_path.replace(".ogg", ".wav")

    try:
        subprocess.run(
            [
                "ffmpeg", "-y",
                "-i", ogg_path,
                "-ar", "16000",      # 16kHz sample rate
                "-ac", "1",          # mono
                "-sample_fmt", "s16", # 16-bit signed int (ffmpeg output)
                wav_path,
            ],
            capture_output=True,
            check=True,
            timeout=30,
        )
    except subprocess.CalledProcessError as e:
        logger.error(f"ffmpeg error: {e.stderr.decode()}")
        raise RuntimeError("Error convirtiendo audio") from e
    finally:
        Path(ogg_path).unlink(missing_ok=True)

    return wav_path


def audio_to_base64(ogg_bytes: bytes) -> str:
    """Convierte audio OGG a WAV y luego a base64."""
    wav_path = audio_ogg_to_wav(ogg_bytes)
    try:
        with open(wav_path, "rb") as f:
            return base64.b64encode(f.read()).decode("utf-8")
    finally:
        Path(wav_path).unlink(missing_ok=True)


def pdf_to_images_base64(pdf_bytes: bytes, max_pages: int = 5) -> list[str]:
    """Convierte un PDF a lista de imágenes base64 (una por página).

    Args:
        pdf_bytes: bytes del PDF
        max_pages: máximo de páginas a procesar (para no saturar)

    Returns:
        Lista de strings base64 (JPEG), una por página.
    """
    import fitz  # PyMuPDF

    images = []
    try:
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        pages_to_process = min(len(doc), max_pages)
        logger.info(f"📄 PDF con {len(doc)} páginas, procesando {pages_to_process}")

        for page_num in range(pages_to_process):
            page = doc[page_num]
            # Renderizar a 200 DPI para buena calidad sin ser enorme
            pix = page.get_pixmap(dpi=200)
            img_bytes = pix.tobytes(output="jpeg", jpg_quality=85)
            images.append(base64.b64encode(img_bytes).decode("utf-8"))

        doc.close()
    except Exception as e:
        logger.error(f"Error procesando PDF: {e}")
        raise RuntimeError("Error procesando PDF") from e

    return images
