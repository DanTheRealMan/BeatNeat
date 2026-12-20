8. **«Tu biblioteca de música» y «Servicios y cuentas en línea».**
   Elige las carpetas de música y la carpeta de recuperación. Allí BeatNeat guarda
   las canciones retiradas y, con la opción predeterminada **Copia de seguridad del archivo completo · Recomendado**,
   los originales de los archivos que modifica. Así puedes deshacer ambas operaciones.
   Coloca esa carpeta en la misma unidad que tu música para que los traslados sean
   inmediatos y no necesiten espacio adicional. Decide si permites las consultas en línea.
   También puedes indicar la dirección de una réplica
   de MusicBrainz (opción avanzada, consulta [Proveedores](providers.md)), un servidor
   Plex y claves opcionales. En la ventana, **Buscar en esta red**
   envía una sola consulta de detección local cuando lo eliges. Introduce las claves
   personales en los Ajustes de la aplicación. Si introduces una credencial en las
   preguntas de texto simple, no se muestra al escribirla y se guarda en el almacén
   de credenciales del sistema.
9. **Resumen.** A continuación se realiza la instalación con una barra de
   progreso y, por último, se muestra la lista de comprobaciones.

   La barra muestra el progreso de toda la instalación y el tiempo restante. Cada paso
   hace avanzar la parte que le corresponde, así que la barra nunca retrocede cuando
   empieza un paso.

   - **La descarga de los modelos de estado de ánimo** (unos 640 MB) muestra en una
     línea aparte los bytes recibidos, el porcentaje y el tiempo restante según los
     datos de la propia descarga. Por ejemplo, «Mood models: 307.3 MiB of 614.6 MiB
     (50 %), about 2 min left» (Modelos de estado de ánimo: 307,3 MiB de 614,6 MiB
     (50 %), quedan unos 2 min). Los archivos de versiones fijadas y sus comprobaciones
     siguen siendo los mismos. No se usa ningún archivo hasta que el tamaño exacto y
     el SHA-256 de todos coinciden con los valores previstos.
   - **Pausar la descarga** y **Detener y deshacer los cambios**
     esperan hasta el siguiente punto de control de la descarga. Ctrl+C interrumpe
     la descarga de inmediato. Al detener la instalación se revierten los cambios y se
     retira la copia temporal de la instalación. Los datos guardados de la descarga se
     conservan por separado.
   - Vuelve a ejecutar el instalador con el análisis del estado de ánimo seleccionado para
     reanudar o descartar una descarga guardada. Si el origen no puede confirmar la parte
     guardada, el instalador reinicia la descarga desde el principio. Si hay una copia
     verificada de una versión anterior, se reutiliza.

   | Comprobación | Qué demuestra |
   |---|---|
   | Versión | La versión instalada responde |
   | Lanzadores | `current.txt` indica esa versión y el lanzador la inicia |
   | Diagnóstico (doctor) | La base de datos está en buen estado |
   | Base de datos | Se abre o se crea con la versión más reciente del esquema |
   | Ajustes | Se han registrado las rutas de las herramientas y la carpeta de recuperación |
   | Escritorio (complemento de plataforma de Qt) | La ventana se puede abrir |
   | Chromaprint fpcalc, ffmpeg (con ffprobe) | Cada programa se ejecuta desde su ruta real registrada |
   | Complemento de reconocimiento de voz | Se carga y, si descargaste su modelo, este está en caché |
   | Servidor de automatización | El servidor se inicia en un puerto libre, responde a `/health` y se detiene |
   | Accesos directos e inicio al iniciar sesión | Inician el lanzador y este existe |
   | Línea de comandos en PATH | La carpeta `bin` está en tu PATH |

   El primer inicio de una versión nueva (la comprobación de la versión, la de Qt y la
   del complemento de reconocimiento de voz) puede tardar unos minutos si el equipo está ocupado o mientras
   el antivirus lee los archivos nuevos. Verás un aviso en pantalla. Cada una de esas
   comprobaciones espera hasta 10 minutos.

   Si falla una comprobación, el instalador revierte la instalación e indica qué debes
   corregir. Si todas se superan, te ofrece iniciar la aplicación de escritorio o el
   servidor de automatización.

**Origen de los programas.** «Automático» da preferencia
a una versión compatible del gestor de paquetes. Si el gestor solo ofrece una versión
anterior, el instalador interactivo recomienda un archivo de distribución verificado
cuando está disponible. Revisa el archivo elegido antes de confirmar la instalación.
«Solo gestor de paquetes» usa el gestor o una copia que ya
tengas en el equipo. «Solo enlace» permite usar una copia existente o abrir
la página oficial de descarga y mantiene desactivadas las actualizaciones de las
herramientas. «Administrar BeatNeat» y «Acerca de BeatNeat» muestran el origen guardado.
Ollama, Plex, Claude Code y la réplica de MusicBrainz tienen sus propios enlaces de
instalación.

El instalador deja en su sitio las copias existentes que no se pueden usar. Si no
consigue instalar un paquete opcional y revierte los cambios de ese paquete, la
instalación de la aplicación continúa e indica dónde conseguir una copia que funcione.

Tienes que elegir expresamente el archivo de distribución. El instalador muestra el
distribuidor, la versión, la licencia y el tamaño antes de descargarlo. Lo descarta
si el tamaño o el SHA-256 no coinciden. AcoustID proporciona los archivos de Chromaprint.
Gyan.dev (Windows x64) y FFmpeg-Builds (Linux x64 y ARM64) ofrecen compilaciones de
terceros con licencia GPL enlazadas desde la [página de descarga de FFmpeg](https://ffmpeg.org/download.html).
En macOS, usa Homebrew para instalar FFmpeg, indica dónde tienes una copia o abre
la página de descarga.

Cada operación escribe un registro en la subcarpeta `logs` de la instalación. El de
la desinstalación se guarda en tu carpeta temporal. No se incluye ninguna clave ni
token. Para instalar mediante un script, usa `--yes` (opciones recomendadas) y
`--answers FILE` (un archivo JSON con las opciones, por ejemplo `{"addons": ["audio-analysis", "speech"],
"tools": {"ffmpeg":
"skip"}, "library_folders": ["D:\\Music"]}`). Para indicar una clave en una instalación
mediante un script, especifica el nombre de la variable de entorno que la contiene
(`"credentials_from_env": {"acoustid": "MY_KEY"}`). Nunca escribas la clave en el archivo.

Usa `install --program-route auto`, `package-manager-only` o `link-only` para indicar
esa preferencia. Las opciones de instalación `--archive-program ffmpeg` y
`--archive-program fpcalc` seleccionan el archivo de distribución de la versión fijada.
En el archivo de respuestas, los equivalentes son `program_route` y
`"tools": {"ffmpeg": "archive"}`. Comprueba el distribuidor y el tamaño en «Programas» antes de seleccionar un archivo de distribución en un script.

**Pasar de la aplicación empaquetada para Windows a la instalación guiada.** En
**Ajustes > Actualizaciones y diagnósticos > Diagnósticos y mantenimiento**,
elige **Añadir o quitar complementos…** para abrir esta guía.
Cierra esa copia de BeatNeat y detén su servidor de automatización. Después ejecuta
el instalador guiado descrito más arriba con la misma cuenta de Windows. El instalador
usa los ajustes, las carpetas de la biblioteca y la base de datos de tu cuenta. Hace
una copia de seguridad de la base de datos antes de abrirla con la nueva versión e
instala la aplicación en su propia carpeta. Acepta **Conservar el ajuste actual**
para conservar la configuración de tus programas externos. Inicia la copia instalada
con el instalador guiado una vez que se haya validado.
