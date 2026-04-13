# GastAI

Bot de WhatsApp para registrar gastos personales con IA local (Ollama) + dashboard en Streamlit.

## Arquitectura

```
WhatsApp → Twilio Sandbox → FastAPI (webhook) → Ollama (Gemma) → CSV → Streamlit
```

**Stack:**
- **Backend**: FastAPI + Twilio WhatsApp Sandbox
- **IA**: Ollama con modelos Gemma locales (gratis, GPU Apple Silicon)
  - `gemma3:4b` — texto (~3s por request)
  - `gemma4:e4b` — multimodal: imágenes, audio, PDF (~15-30s)
- **Storage**: CSV multi-usuario
- **Dashboard**: Streamlit con Plotly
- **Infra**: Docker Compose + ngrok (dev)

## Features

- Registro de gastos por texto natural ("5 lucas en el super con débito")
- Análisis de boletas/comprobantes por foto
- Transcripción de audio (mensajes de voz)
- Extracción de gastos desde PDFs (historial bancario)
- Confirmación con botones interactivos (✅/❌)
- Edición y eliminación de gastos con lenguaje natural
- Reportes gráficos (general, mensual, por categoría) con filtro por mes
- Detalle de gastos como lista de texto (filtrado por mes, fecha, categoría)
- Multi-usuario (cada número tiene sus propios gastos)
- Personalidad chilena casual

## Setup

### 1. Prerrequisitos

- Docker y Docker Compose
- [Ollama](https://ollama.com/) instalado nativo (para GPU)
- Cuenta [Twilio](https://www.twilio.com/) (sandbox gratis)
- [ngrok](https://ngrok.com/) para desarrollo local

### 2. Instalar modelos Ollama

**macOS:**
```bash
brew install ollama
```

**Windows:**
Descargar el instalador desde [ollama.com/download](https://ollama.com/download/windows)

**Linux:**
```bash
curl -fsSL https://ollama.com/install.sh | sh
```

Luego descargar los modelos:
```bash
ollama pull gemma3:4b
ollama pull gemma4:e4b
```

### 3. Configurar variables de entorno

```bash
cp .env.example .env
# Editar con tus credenciales de Twilio
```

### 4. Levantar con Docker

```bash
docker compose up --build -d
```

Esto levanta:
- **webhook** (puerto 8000): recibe mensajes de WhatsApp
- **dashboard** (puerto 8501): visualización Streamlit

### 5. Exponer con ngrok

```bash
ngrok http 8000
```

Copiar la URL y configurarla en [Twilio Console](https://console.twilio.com/) → Messaging → WhatsApp Sandbox → Webhook URL:
```
https://xxxx.ngrok-free.app/webhook
```

### 6. Unirse al Sandbox

Enviar el código de unión al número del sandbox desde WhatsApp (aparece en la consola de Twilio).

## Uso

### Ejemplos de mensajes

| Mensaje | Acción |
|---------|--------|
| "5 lucas en el super" | Guarda: $5,000, comida |
| "Uber 3500" | Guarda: $3,500, transporte |
| *enviar foto de boleta* | Extrae todos los gastos de la imagen |
| *mensaje de voz* | Transcribe y extrae el gasto |
| "eran 1809" | Corrige el monto del último gasto |
| "borra el último gasto" | Elimina el gasto más reciente |
| "reporte mensual" | Gráfico del mes actual |
| "detalle de abril" | Lista de texto con cada gasto del mes |
| "qué gasté en comida" | Lista filtrada por categoría |

### Ver logs

```bash
docker compose logs -f webhook --tail 50
```

## Estructura

```
GastAI/
├── app/
│   ├── main.py          # FastAPI webhook + orquestación de flujos
│   ├── ai_parser.py     # Parseo de gastos con Ollama (Gemma 3 + 4)
│   ├── storage.py       # CRUD CSV multi-usuario
│   ├── whatsapp.py      # Cliente Twilio WhatsApp + botones
│   ├── media.py         # Descarga/conversión de media (imagen, audio, PDF)
│   ├── charts.py        # Gráficos Seaborn/Matplotlib
│   └── config.py        # Configuración desde .env
├── dashboard/
│   └── app.py           # Dashboard Streamlit
├── data/
│   └── gastos.csv       # Datos (gitignored)
├── docker-compose.yml
├── Dockerfile
├── .env.example
├── requirements.txt
└── README.md
```

## Costos

- **Ollama + Gemma**: Gratis, corre local con GPU
- **Twilio Sandbox**: Gratis (límite 50 msgs/día). Número propio ~$1/mes + ~$0.005/msg
- **Hosting**: Docker local para dev, ~$5/mes en Railway/Render para prod
