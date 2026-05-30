# AGENTS.md

## Proposito

Este repositorio contiene la POC de YAA, **Yet Another Assistant**: un asistente de conversacion para Linux que captura audio, transcribe, traduce o interpreta, genera notas en Markdown, resume conversaciones, detecta interrogantes o posibles errores y eventualmente aporta contexto web.

El concepto principal es asistente de conversacion y toma de notas. La traduccion es una capacidad dentro del sistema, no el producto completo.

## Prioridad Actual

Primero validar:

- Captura de audio.
- Transcripcion.
- Persistencia en Markdown.
- Configuracion de idioma destino.
- Configuracion de backend IA.

No optimizar latencia, UI, TTS ni ruteo avanzado antes de estabilizar esos puntos. La deteccion de interrogantes, errores y clarificaciones debe apoyarse primero en una transcripcion persistida y verificable.

## Plataforma

La plataforma inicial es Linux con PipeWire.

El diseno debe contemplar dos tipos de fuente:

- Microfono local para voz propia.
- Audio del sistema redirigido para voces de terceros.

## Defaults Iniciales

- Idioma destino: español latino.
- STT: `faster-whisper`.
- Modelo STT: `small` por defecto, configurable via `YAA_STT_MODEL`.
- STT device: `auto` por defecto, configurable via `YAA_STT_DEVICE`.
- STT compute type: `auto` por defecto, configurable via `YAA_STT_COMPUTE_TYPE`.
- STT workers: `1` por defecto, configurable via `YAA_STT_WORKERS` o `--stt-workers`.
- Backend IA local: Ollama.
- Backend LLM: OpenAI-compatible, default Ollama en `http://localhost:11434/v1`.
- Modelo LLM inicial: `gemma4:latest`, configurable via `YAA_LLM_MODEL` o `--ollama-model`.
- Analisis IA vivo: opt-in via `--live-analysis`, con intervalo configurable via `YAA_LLM_INTERVAL_SECONDS`.
- Backend externo: configurable, no obligatorio.
- Salida inicial: terminal y Markdown.
- UI minima: `yaa ui` con CustomTkinter, modo oscuro por defecto, usando el pipeline de `yaa listen` como proceso hijo.
- Configuracion persistida de UI: `$XDG_CONFIG_HOME/yaa/config.json` o `~/.config/yaa/config.json`.
- Latencia: no critica para la primera POC.

## Principios De Implementacion

- Preferir cambios pequenos y verificables.
- Mantener el pipeline modular y depurable.
- Evitar abstracciones prematuras.
- Separar captura de audio, STT, IA, persistencia y UI.
- No acoplar el codigo a un unico proveedor IA.
- No introducir APIs cloud como dependencia obligatoria.
- No implementar TTS antes de validar notas y resumenes.
- No asumir diarizacion avanzada en el MVP.
- Registrar supuestos y limitaciones en la documentacion.

## Arquitectura Conceptual

```text
microfono + audio sistema
  -> audio_capture
  -> stt_worker
  -> source_normalizer
  -> translator_or_interpreter
  -> session_writer
  -> summarizer
  -> insight_detector
  -> clarification_detector
  -> feedback_output
  -> web_context_optional
```

## Componentes Previstos

- `audio_capture`: captura audio desde PipeWire o fuentes configuradas.
- `stt_worker`: convierte audio en segmentos de texto.
- `source_normalizer`: etiqueta segmentos segun fuente conocida.
- `translator_worker`: traduce texto cuando el modo lo requiere.
- `interpreter_worker`: adapta o interpreta texto usando LLM.
- `summarizer`: genera resumenes, puntos clave, tareas e interrogantes.
- `insight_detector`: detecta interrogantes, puntos clave y temas que requieren contexto.
- `clarification_detector`: detecta posibles errores, contradicciones, imprecisiones o afirmaciones a validar.
- `session_writer`: persiste la sesion en Markdown.
- `web_context`: busca y resume contexto externo de forma opcional.
- `feedback_output`: presenta asistencia privada al usuario por UI, Markdown o audio dirigido.
- `tts_worker`: futuro componente para salida de audio sintetizada.
- `audio_router`: futuro componente para dirigir TTS a auriculares u otro sink.

## Modelo De Dominio

Conceptos esperados:

- `Session`: unidad de conversacion capturada.
- `AudioSource`: microfono, sistema u otra fuente configurada.
- `AudioChunk`: fragmento de audio capturado.
- `TranscriptSegment`: texto transcripto con timestamp y fuente.
- `Translation`: traduccion a idioma destino.
- `Interpretation`: version adaptada con contexto.
- `Summary`: resumen parcial o final.
- `KeyPoint`: punto clave detectado.
- `OpenQuestion`: duda o interrogante a investigar.
- `ActionItem`: tarea o decision accionable.
- `PotentialError`: posible error, contradiccion o imprecision detectada.
- `Clarification`: aclaracion sugerida para el usuario.
- `AssistantFeedback`: feedback privado generado para el usuario.
- `WebContext`: contexto externo con referencias.

## Modo De Participacion Del Asistente

En la POC inicial, YAA no participa activamente en la charla.

- No responde por el usuario.
- No habla con terceros.
- No interrumpe la conversacion observada.
- No debe mezclar sus sugerencias con la transcripcion original.

Su salida es feedback privado para el usuario mediante:

- UI o terminal.
- Markdown de sesion.
- Audio privado futuro dirigido a un canal/dispositivo de auriculares.

Mantener separada la conversacion observada de las sugerencias, correcciones, dudas y contexto generados por el asistente.

## Proveedores Configurables

Mantener interfaces intercambiables para:

- `STTProvider`.
- `LLMProvider`.
- `SearchProvider`.
- `TTSProvider` futuro.

Implementaciones previstas:

- `FasterWhisperProvider` para STT inicial.
- `OpenAICompatibleProvider` para Ollama local, OpenAI y servidores compatibles.
- `ExternalAPIProvider` para APIs externas.
- `NoopProvider` para depuracion o pruebas.

Perfiles STT CPU recomendados:

- Rapido: `small`, `cpu`, `int8`.
- Mejor calidad: `medium`, `cpu`, `int8`.
- Maxima calidad local: `large-v3`, `cpu`, `int8`, aceptando mayor tiempo de procesamiento.

No asumir soporte GPU AMD para `faster-whisper` en la POC. El camino GPU mas directo de CTranslate2 es CUDA/NVIDIA; en AMD priorizar CPU salvo investigacion especifica posterior.

Para captura por chunks, la transcripcion puede correr concurrentemente. Cada worker STT debe reutilizar su propio provider/modelo para evitar recargar `faster-whisper` por chunk. No escribir Markdown desde workers; la escritura debe quedar centralizada para evitar corrupcion y mantener orden cronologico.

## Prompt Base Para Interpretacion

```text
Traduci al español latino manteniendo intencion, tono y tecnicismos.
No traduzcas palabra por palabra si eso empeora la comprension.
Mantene nombres propios, comandos, numeros y terminos tecnicos.
Si el hablante se corrige, refleja la version final.
Si hay ambiguedad, no inventes; indica la duda brevemente.
Responde en frases cortas aptas para notas y, eventualmente, TTS.
```

## Markdown De Sesion

Una sesion debe poder contener:

- Metadatos.
- Configuracion usada.
- Fuentes de audio.
- Segmentos transcritos.
- Traducciones o interpretaciones.
- Resumenes.
- Puntos clave.
- Tareas.
- Preguntas abiertas.
- Posibles errores o inconsistencias.
- Clarificaciones sugeridas.
- Feedback privado del asistente.
- Contexto web y fuentes.

## Validacion Minima Por Iteracion

Documentar cuando aplique:

- Fuente de audio usada.
- Modelo STT usado.
- Backend IA usado.
- Idioma origen detectado o configurado.
- Idioma destino configurado.
- Archivo Markdown generado.
- Calidad subjetiva de transcripcion.
- Problemas conocidos de captura, ruteo o contexto.

## Fase 1 Ejecutable

La base actual incluye un paquete Python instalable en modo editable dentro de `.venv`.

Comandos esperados:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
pip install -e '.[stt]'
yaa transcribe audio.wav --source system
```

Para validar sin `faster-whisper`:

```bash
yaa transcribe audio.wav --stt-backend noop
```

La fase 1 tambien incluye captura PipeWire near-real-time por chunks usando herramientas del sistema:

```bash
yaa sources
yaa record --source SOURCE_NAME --duration 10 --output recordings/test.mp3
yaa listen --source mic=MIC_SOURCE --source system=SYSTEM_MONITOR --chunk-seconds 10
```

`yaa sources` usa `pactl list short sources`. `yaa record` y `yaa listen` usan `parec --device SOURCE`.

Para sources de sistema con sufijo `.monitor`, YAA debe pasar el nombre completo de `pactl` a `parec`. No usar `pw-record --target` para esta ruta, porque puede resolver el target como sink y terminar conectado al microfono por defecto.

`yaa listen` captura multiples fuentes en paralelo por chunks, transcribe cada chunk al terminar y reescribe el Markdown de sesion incrementalmente. No es streaming token-a-token; la latencia esperada es `chunk-seconds + tiempo STT`.

Con `--live-analysis`, `yaa listen` manda la transcripcion acumulada a un worker IA separado. Solo debe haber un analisis pendiente a la vez, y la escritura Markdown sigue centralizada. El backend default es OpenAI-compatible apuntando a Ollama (`YAA_AI_BACKEND=ollama`, `YAA_LLM_BASE_URL=http://localhost:11434/v1`) y el modelo inicial es `gemma4:latest`.

Los chunks se comprimen a MP3 por defecto mediante `ffmpeg` despues de grabar un WAV temporal. Usar `--audio-format wav` solo para debugging cuando sea necesario conservar WAV.

Los chunks se guardan siempre, incluso cuando son silenciosos, para conservar historia y permitir reprocesamiento. El filtro de silencio solo evita enviar chunks silenciosos a STT. `--max-silent-chunks` puede cortar la sesion cuando todas las fuentes acumulan varios chunks silenciosos consecutivos.

## Fuera De Alcance Del MVP Inicial

- Overlay grafico.
- TTS en tiempo real.
- Diarizacion avanzada.
- Optimizacion de baja latencia.
- Empaquetado para usuarios finales.
- Soporte multiplataforma.
