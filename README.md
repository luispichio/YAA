# YAA

YAA significa **Yet Another Assistant**. Tambien juega con la idea de inmediatez: algo que escucha y ayuda "ya".

YAA es una POC de asistente de conversacion para Linux que convierte audio en notas, resumenes y contexto. La traduccion e interpretacion son capacidades del asistente, no el unico objetivo del proyecto.

## Objetivo

Construir un pipeline modular capaz de:

- Capturar audio propio desde microfono.
- Capturar audio de terceros desde audio del sistema redirigido.
- Transcribir conversaciones a texto.
- Traducir o interpretar el contenido a un idioma destino configurable.
- Guardar conversaciones en archivos Markdown.
- Generar resumenes, puntos clave, tareas e interrogantes.
- Detectar interrogantes de la conversacion para proveer contexto o asistencia.
- Detectar posibles errores, contradicciones o imprecisiones para sugerir correcciones o clarificaciones.
- Opcionalmente grabar audio de la sesion.
- Opcionalmente buscar contexto en internet sobre puntos clave o dudas surgidas durante la conversacion.

El idioma destino inicial es español latino, pero debe ser configurable.

## Plataforma Inicial

La POC apunta inicialmente a:

- Linux.
- PipeWire para captura y ruteo de audio.
- Python para integracion del pipeline.
- Ollama local como backend IA preferente.
- APIs externas opcionales y configurables.

## Concepto

El sistema se plantea como un pipeline depurable, no como un agente monolitico.

```text
microfono + audio sistema
  -> captura PipeWire
  -> STT
  -> normalizacion por fuente
  -> traduccion / interpretacion
  -> notas Markdown
  -> resumenes
  -> deteccion de interrogantes y posibles errores
  -> feedback privado al usuario
  -> contexto web opcional
```

## Modo De Asistencia

En la POC inicial, YAA no participa en la conversacion observada.

El asistente escucha, transcribe y analiza, pero no responde por el usuario ni habla con terceros. Su salida debe ser feedback privado para el usuario mediante UI, Markdown o eventualmente audio dirigido a un canal/dispositivo de auriculares.

Esto permite asistir durante una charla sin alterar la dinamica de la conversacion original.

## Fuentes De Audio

YAA debe contemplar fuentes mixtas:

- **Microfono:** voz propia del usuario.
- **Audio del sistema:** voces de terceros, reuniones, llamadas, videos o aplicaciones redirigidas mediante PipeWire.

En fases iniciales alcanza con etiquetar por fuente. La diarizacion avanzada de hablantes queda fuera del alcance inicial.

## Fases De La POC

### MVP 1: Transcripcion Y Markdown

```text
microfono + audio sistema
  -> STT
  -> texto con timestamps y fuente
  -> archivo Markdown de sesion
```

El foco es validar captura, transcripcion y persistencia. La latencia no es prioritaria en esta etapa.

### MVP 2: Traduccion / Interpretacion

```text
transcripcion
  -> LLM local o API externa
  -> idioma destino configurable
  -> Markdown enriquecido
```

El backend IA debe ser configurable. Ollama local es el default deseado, pero se deben poder integrar proveedores externos.

### MVP 3: Resumenes Y Extraccion

```text
conversacion acumulada
  -> resumen por bloques
  -> decisiones
  -> tareas
  -> puntos clave
  -> interrogantes
  -> posibles errores
  -> aclaraciones sugeridas
```

El objetivo es convertir la conversacion en material accionable y consultable.

### MVP 4: Grabacion Opcional

```text
audio de sesion
  -> archivo asociado
  -> referencia desde Markdown
```

La grabacion debe ser opcional y explicita.

### MVP 5: Contexto Web

```text
puntos clave / interrogantes / posibles errores
  -> busqueda web
  -> resumen de contexto
  -> enlaces y fuentes en Markdown
```

Esta fase debe ayudar a ampliar contexto sin mezclar hechos verificados con inferencias del modelo.

### MVP 6: TTS Y Salida A Auriculares

```text
feedback privado / resumen / interpretacion
  -> TTS
  -> salida dirigida a auriculares del usuario
```

Esta capacidad queda para despues de validar notas, resumenes y contexto.

## STT Inicial

La recomendacion inicial es usar `faster-whisper`.

Motivos:

- Buena calidad de transcripcion.
- Integracion directa en Python.
- Menos complejidad que un motor realtime completo.
- Adecuado para tomar notas donde la latencia no es critica.

Alternativas futuras:

- `RealtimeSTT` si se prioriza interaccion mas fluida o parciales en vivo.
- `whisper.cpp` si se prioriza portabilidad y ejecucion liviana.
- Whisper-Streaming si la latencia conversacional pasa a ser importante.

## Backends IA

El diseno debe evitar acoplar el pipeline a un proveedor unico.

Backends previstos:

- `OpenAICompatibleProvider` para Ollama local, OpenAI y servidores compatibles.
- `NoopProvider` o passthrough para depuracion.

Variables conceptuales de configuracion:

```text
YAA_AI_BACKEND=ollama
YAA_LLM_BASE_URL=http://localhost:11434/v1
YAA_LLM_MODEL=gemma4:latest
YAA_LLM_API_KEY_ENV=YAA_LLM_API_KEY
YAA_TARGET_LANGUAGE=es-AR
YAA_STT_MODEL=small
YAA_STT_DEVICE=auto
YAA_STT_COMPUTE_TYPE=auto
YAA_STT_WORKERS=1
YAA_MODE=transcribe | translate | interpret | summarize
```

Perfiles STT sugeridos para CPU:

- Rapido: `YAA_STT_MODEL=small YAA_STT_DEVICE=cpu YAA_STT_COMPUTE_TYPE=int8`.
- Mejor calidad: `YAA_STT_MODEL=medium YAA_STT_DEVICE=cpu YAA_STT_COMPUTE_TYPE=int8`.
- Maxima calidad local: `YAA_STT_MODEL=large-v3 YAA_STT_DEVICE=cpu YAA_STT_COMPUTE_TYPE=int8`, con mayor tiempo de procesamiento.
- Candidato futuro: `YAA_STT_MODEL=distil-large-v3`, si la calidad/velocidad resulta adecuada para conversaciones.

`faster-whisper` tiene soporte GPU principalmente mediante CUDA/NVIDIA. En AMD, para esta POC conviene priorizar CPU y evaluar alternativas especificas mas adelante si hace falta.

La transcripcion de chunks puede ejecutarse en paralelo con `YAA_STT_WORKERS` o `--stt-workers`. Cada worker reutiliza su propio modelo cargado, por lo que mas workers pueden mejorar throughput si sobra CPU, pero tambien consumen mas memoria.

## Formato De Sesion

Cada sesion deberia poder producir un archivo Markdown con:

- Metadatos de la sesion.
- Fuentes de audio usadas.
- Segmentos transcritos con timestamps.
- Traducciones o interpretaciones.
- Resumenes parciales y finales.
- Puntos clave.
- Tareas detectadas.
- Preguntas abiertas.
- Posibles errores o inconsistencias detectadas.
- Clarificaciones sugeridas.
- Feedback privado generado para el usuario.
- Contexto web y referencias, si aplica.

## Criterios De Exito Iniciales

- Crear una sesion nueva.
- Capturar al menos una fuente de audio.
- Transcribir audio con `faster-whisper`.
- Guardar segmentos en Markdown.
- Mantener idioma destino configurable.
- Mantener backend IA configurable.
- Generar un resumen basico a partir de la conversacion acumulada.
- Detectar interrogantes y posibles errores en la conversacion.

## Fase 1 Implementada

La primera base ejecutable permite transcribir un archivo de audio existente, capturar fuentes PipeWire por chunks y generar una sesion Markdown.

La captura actual es near-real-time por chunks: cada fuente se graba en fragmentos temporales usando `parec`, se comprime a MP3 por defecto, cada fragmento se transcribe al terminar y el Markdown de sesion se actualiza incrementalmente. No es streaming token-a-token todavia.

### Preparar entorno

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
```

Para usar `faster-whisper`:

```bash
pip install -e '.[stt]'
```

### Transcribir con STT real

```bash
yaa transcribe audio.wav --source system
```

Opciones utiles:

```bash
YAA_STT_MODEL=small yaa transcribe audio.wav --source mic
YAA_STT_MODEL=medium YAA_STT_DEVICE=cpu YAA_STT_COMPUTE_TYPE=int8 yaa transcribe audio.wav
YAA_TARGET_LANGUAGE="español latino" yaa transcribe audio.wav
YAA_SESSIONS_DIR=sessions yaa transcribe audio.wav
```

### Probar sin modelo STT

Para validar CLI y Markdown sin instalar modelos pesados:

```bash
yaa transcribe audio.wav --stt-backend noop
```

### Listar fuentes PipeWire / PulseAudio

```bash
yaa sources
```

El comando usa `pactl list short sources`. Las fuentes de audio del sistema suelen aparecer como monitores con sufijo `.monitor`.

YAA usa `parec --device SOURCE`, por lo que los nombres mostrados por `yaa sources` se pasan directamente a la captura. Esto permite capturar monitores `.monitor` sin caer al microfono por defecto.

### Grabar una fuente

```bash
yaa record --source alsa_input.pci-0000_00_1f.3.analog-stereo --duration 10 --output recordings/mic.mp3
```

Por defecto `record` guarda MP3. Para conservar WAV:

```bash
yaa record --source alsa_input.pci-0000_00_1f.3.analog-stereo --duration 10 --output recordings/mic.wav --audio-format wav
```

### Escuchar y transcribir multiples fuentes

```bash
yaa listen \
  --source mic=alsa_input.pci-0000_00_1f.3.analog-stereo \
  --source system=alsa_output.pci-0000_00_1f.3.analog-stereo.monitor \
  --chunk-seconds 10
```

```bash
YAA_STT_MODEL=medium YAA_STT_DEVICE=cpu YAA_STT_COMPUTE_TYPE=int8 \
yaa listen \
  --source mic=alsa_input.usb-Logitech_G_series_G435_Wireless_Gaming_Headset_202105190004-00.mono-fallback \
  --source system=alsa_output.usb-Logitech_G_series_G435_Wireless_Gaming_Headset_202105190004-00.analog-stereo.monitor \
  --chunk-seconds 10 \
  --stt-workers 2
```

### Analisis vivo con backend OpenAI-compatible

`listen` puede analizar la transcripcion en vivo con un backend OpenAI-compatible sin bloquear captura ni STT. Ollama se usa por defecto via `http://localhost:11434/v1`, pero tambien se puede apuntar a OpenAI, LM Studio, vLLM u otro servidor compatible.

```bash
yaa listen \
  --source mic=alsa_input.usb-Logitech_G_series_G435_Wireless_Gaming_Headset_202105190004-00.mono-fallback \
  --source system=alsa_output.usb-Logitech_G_series_G435_Wireless_Gaming_Headset_202105190004-00.analog-stereo.monitor \
  --chunk-seconds 10 \
  --stt-workers 2 \
  --live-analysis \
  --ollama-model gemma4:latest
```

Opciones utiles:

```bash
YAA_AI_BACKEND=ollama
YAA_LLM_BASE_URL=http://localhost:11434/v1
YAA_LLM_MODEL=gemma4:latest
YAA_LLM_INTERVAL_SECONDS=30
YAA_LLM_MIN_NEW_SEGMENTS=3
```

Para OpenAI:

```bash
export OPENAI_API_KEY=...
YAA_AI_BACKEND=openai \
YAA_LLM_BASE_URL=https://api.openai.com/v1 \
YAA_LLM_MODEL=gpt-4.1-mini \
YAA_LLM_API_KEY_ENV=OPENAI_API_KEY \
yaa listen ... --live-analysis
```

Para smoke tests sin usar Ollama:

```bash
yaa listen \
  --source system=alsa_output.pci-0000_00_1f.3.analog-stereo.monitor \
  --max-chunks 1 \
  --stt-backend noop \
  --ai-backend noop \
  --live-analysis \
  --analysis-min-new-segments 1 \
  --analysis-interval-seconds 0
```

Si el procesamiento se atrasa y sobra CPU, probar `--stt-workers 2` o `YAA_STT_WORKERS=2`. Para modelos mas pesados como `medium`, empezar con 2 workers; para `large-v3`, usar 1 o 2 segun memoria disponible.

Los chunks se guardan como MP3 por defecto en `recordings/<session-id>/`. Para guardar WAV:

```bash
yaa listen \
  --source mic=alsa_input.pci-0000_00_1f.3.analog-stereo \
  --source system=alsa_output.pci-0000_00_1f.3.analog-stereo.monitor \
  --chunk-seconds 10 \
  --audio-format wav
```

YAA mide el volumen de cada chunk antes de enviarlo a STT. Los archivos se conservan siempre, incluso si son silenciosos, pero los chunks silenciosos no se transcriben.

```bash
yaa listen \
  --source mic=alsa_input.pci-0000_00_1f.3.analog-stereo \
  --chunk-seconds 10 \
  --silence-mean-threshold-db -50 \
  --silence-peak-threshold-db -35
```

Para detener automaticamente cuando todas las fuentes llevan varios chunks silenciosos consecutivos:

```bash
yaa listen \
  --source mic=alsa_input.pci-0000_00_1f.3.analog-stereo \
  --source system=alsa_output.pci-0000_00_1f.3.analog-stereo.monitor \
  --chunk-seconds 10 \
  --max-silent-chunks 6
```

`--max-silent-chunks 0` desactiva el corte automatico. Si no se puede medir volumen, el chunk se trata como audio para evitar perder transcripciones.

Para validar sin instalar `faster-whisper`:

```bash
yaa listen \
  --source mic=alsa_input.pci-0000_00_1f.3.analog-stereo \
  --source system=alsa_output.pci-0000_00_1f.3.analog-stereo.monitor \
  --chunk-seconds 5 \
  --max-chunks 2 \
  --stt-backend noop
```

`listen` corre hasta `Ctrl+C` si no se define `--max-chunks`.

### UI minima

YAA incluye una UI minima con CustomTkinter para iniciar, detener y crear sesiones nuevas usando el mismo pipeline de `listen`. Usa modo oscuro por defecto y permite cambiar apariencia/tema desde `Settings`.

La UI persiste configuracion en `$XDG_CONFIG_HOME/yaa/config.json` o `~/.config/yaa/config.json` si `XDG_CONFIG_HOME` no esta definido. La seleccion de fuentes, modelos, directorios, umbrales de silencio y parametros de analisis quedan guardados entre ejecuciones.

```bash
yaa ui
```

Tambien se pueden pasar fuentes iniciales por CLI; tienen prioridad sobre la configuracion guardada:

```bash
yaa ui \
  --source mic=alsa_input.usb-Logitech_G_series_G435_Wireless_Gaming_Headset_202105190004-00.mono-fallback \
  --source system=alsa_output.usb-Logitech_G_series_G435_Wireless_Gaming_Headset_202105190004-00.analog-stereo.monitor \
  --chunk-seconds 10 \
  --stt-workers 2 \
  --live-analysis \
  --ollama-model gemma4:latest
```

La pantalla principal permite seleccionar multiples dispositivos de captura, refrescar la lista de sources, iniciar/detener sesiones y ver estados de captura, STT, IA, ultimo chunk, Markdown, logs y metricas basicas. El boton `Settings` abre un dialogo para editar la configuracion persistida, incluyendo modo de apariencia (`dark`, `light`, `system`) y tema de color.

Si Ollama devuelve uso de tokens, se muestra en metadata del Markdown y en la barra superior de la UI.

### Estado de captura

```bash
yaa capture-info
```

## Riesgos Tecnicos

- Ruteo de audio con PipeWire.
- Calidad de captura en fuentes mixtas.
- Separacion entre voz propia y terceros.
- Calidad STT con ruido, solapamiento o audio comprimido.
- Crecimiento del contexto acumulado.
- Costo, privacidad y dependencia de red al usar APIs externas.
- Mezcla entre informacion observada, inferida y buscada en internet.
- Falsos positivos al detectar errores o contradicciones.
- Separacion clara entre conversacion observada y feedback privado del asistente.

## Fuera De Alcance Inicial

- UI grafica final.
- Overlay de escritorio.
- TTS en tiempo real.
- Diarizacion avanzada.
- Soporte multiplataforma.
- Empaquetado para distribucion.
- Optimizacion agresiva de latencia.
