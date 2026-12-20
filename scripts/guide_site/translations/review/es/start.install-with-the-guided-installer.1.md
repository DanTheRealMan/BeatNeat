### Instalar BeatNeat con el instalador guiado

El instalador guiado te hace unas preguntas y muestra un resumen antes de realizar
cambios. Si falla un paso, comprueba los archivos de la base de datos que creó, revierte
sus cambios e informa de lo que queda pendiente. Si necesita revertir una migración,
comprueba el SHA-256 y el esquema de la copia de seguridad antes de apartar la base de
datos actual y sus archivos asociados. Si otro archivo ocupa el nombre de la base de
datos durante la restauración, el instalador conserva ese archivo y te indica dónde
guardó los originales. Cierra cualquier otra instancia de la aplicación y comprueba
esos archivos antes de volver a intentarlo.

Al instalar o actualizar, el instalador prepara el código de bytes de Python de la
copia nueva. El acceso directo del escritorio abre esa copia una vez que el instalador
la ha validado y activado.

```powershell
git clone https://github.com/DanTheRealMan/beatneat.git
cd beatneat
.\install.ps1
```

También puedes hacer doble clic en `install.cmd`. En Linux y macOS, ejecuta `./install.sh`.

Tanto en la ventana como en la terminal interactiva hay cinco pasos.

1. En **Tu música** eliges las carpetas y la ubicación de recuperación.
2. En **Programas** eliges las herramientas externas.
3. En **Extras** encontrarás accesos directos, automatización,
   complementos y servicios en línea opcionales.
4. En **Aplicaciones de IA** aparecen las aplicaciones de IA de este equipo,
   como Claude Code o Codex. Marca una para hacerle preguntas sobre tu biblioteca.
   Puedes saltarte este paso. Consulta [qué puede hacer una aplicación conectada](ai-and-cli-examples.md#what-a-connected-app-may-do).
5. **Revisar e instalar** te muestra qué ajustes y archivos cambiará el instalador
   y después te pide que confirmes la instalación.

Usa `--text` para abrir la terminal. También se abre si no está disponible la ventana
de instalación. Usa las flechas para desplazarte entre las opciones, la barra espaciadora
para seleccionar elementos y Esc para volver atrás. Para ver la salida sin colores,
usa `--no-color` o `NO_COLOR`. Con `--quiet` o si rediriges la salida, verás líneas de
texto sin formato.

Durante la instalación, la lista de tareas muestra el paso actual, el porcentaje
completado y, cuando hay datos suficientes, el tiempo estimado que falta. El instalador
muestra la velocidad de transferencia de las descargas que realiza. **Pausar**
espera hasta que sea seguro hacer una pausa, **Reanudar** reanuda el proceso
y **Detener y deshacer los cambios** revierte los cambios del instalador.
En la terminal, pulsa `p` para pausar o reanudar y `s` para detener la instalación.
Tu música y el contenido de la carpeta de recuperación se quedan como están.

En Linux, la entrada de menú `.desktop` se crea en tu carpeta de aplicaciones de XDG.
En macOS, la opción de acceso directo de menú crea `~/Applications/BeatNeat.command`.
Si activas el inicio del servidor al iniciar sesión, el instalador crea para tu cuenta
una entrada de inicio automático en Linux o un LaunchAgent en macOS. Tanto el acceso
directo `.command` de macOS como los lanzadores del instalador de Linux y macOS admiten
rutas con espacios y apóstrofos.

Las preguntas en modo de texto simple ofrecen las mismas opciones.

1. **uv y Python.** El script busca `uv`. Si falta, explica qué es y de dónde procede
   (el instalador oficial de Astral) y te pide permiso antes de instalarlo. A continuación,
   busca Python 3.12 o te pide permiso para que `uv` lo descargue en su propia carpeta.
   No se modifica nada más en el equipo.
2. **Bienvenida.** La instalación ocupa unos 900 MB, en su mayor parte por
   las herramientas de Qt. Para una instalación nueva, el instalador guiado coloca el
   programa en `%LOCALAPPDATA%\Programs\beatneat-app` en Windows, `~/.local/share/beatneat-app`
   en Linux o `~/Library/Application Support/beatneat-app` en macOS. Si actualizas, se
   conserva la carpeta actual del programa. Tu biblioteca y tus ajustes se guardan por
   separado. Usa el desinstalador para quitar el programa y conservar la biblioteca.
3. **Comprobando este equipo.** Se comprueban el sistema operativo,
   Python, `uv`, el espacio libre en disco, el permiso de escritura, si ya hay una
   instalación, si BeatNeat está en ejecución, los datos de tu biblioteca y si ya tienes
   `fpcalc` y ffmpeg, con sus versiones.
4. **Elige qué instalar.** Cada opción se explica en una línea.
   Las recomendadas ya están marcadas. Escribe un número para activar o desactivar
   una opción.

   | Opción | Qué instala | Recomendado |
   |---|---|---|
   | Aplicación de escritorio | La ventana de BeatNeat (Qt) | Sí |
   | Línea de comandos y, por separado, Usar BeatNeat con aplicaciones de IA, scripts o «Revisión» en el navegador. | La primera opción te da acceso a los comandos `beatneat`. La segunda activa el servidor de automatización en segundo plano. | Sí para la línea de comandos. No para el servidor de automatización |
   | Añadir `beatneat` a PATH | Una entrada en la variable PATH de tu usuario en Windows o un pequeño lanzador en `~/.local/bin` | Sí |
   | Accesos directos del menú Inicio | **BeatNeat** y **BeatNeat setup (Instalación de BeatNeat)** en una carpeta del menú Inicio. En Linux, una entrada en el menú de aplicaciones | Sí |
   | Acceso directo en el escritorio | Un icono de BeatNeat | Sí |
   | Iniciar el servidor al iniciar sesión, si has elegido el servidor | Una entrada de inicio de sesión para tu cuenta (la carpeta Inicio, `~/.config/autostart` o un agente de inicio en macOS). Nunca se instala como servicio del sistema | No |

5. **Complementos opcionales.** Elige Análisis del tempo y la tonalidad (`audio-analysis`),
   Reconocimiento de voz (`speech`) o Análisis del estado de ánimo (`mood`). El instalador indica
   el tamaño de cada descarga, el espacio en disco, las licencias y los requisitos de
   CPU o GPU. En una instalación nueva, todos los complementos están desactivados al
   principio. El de reconocimiento de voz permite guardar en caché el modelo de Whisper
   elegido durante la instalación. Tanto la ventana como la terminal indican los bytes
   descargados del modelo y el tiempo restante estimado. Si detienes la instalación,
   se descarta la descarga incompleta de Whisper y se conservan los modelos existentes.
   El instalador opcional de análisis del estado de ánimo descarga y verifica los
   [modelos de versiones fijadas](user-guide/tools.md#set-up-local-mood-analysis).
   Al descargar uno de estos modelos, **Pausar la descarga** guarda los
   bytes que el instalador puede comprobar. **Reanudar la descarga**
   muestra los bytes y el porcentaje, y estima el tiempo restante en cuanto se reciben
   nuevos bytes. **Detener y deshacer los cambios** revierte la
   instalación y conserva la parte inicial verificada de la descarga si el origen
   permite reanudarla. Abre de nuevo el instalador con el análisis del estado de ánimo
   seleccionado para reanudar o descartar la descarga guardada. Antes de instalar cada
   modelo se comprueban el tamaño completo y el SHA-256. **Revisión del estado de ánimo**
   y **Carpeta alternativa del modelo CLAP** solo se
   guardan en este equipo.
6. **Aplicaciones de IA.** Marca las que quieras
   conectar. Después elige si pueden aplicar cambios o solo consultar datos y preparar
   cambios. Al principio solo están marcadas las aplicaciones ya conectadas.
7. **Programas externos.** Para Chromaprint `fpcalc` 1.6.2 o posterior
   (huellas acústicas e identificación) y ffmpeg con ffprobe (análisis de calidad del
   audio, reparaciones y conversiones sin pérdidas, reproducción de APE y decodificación
   tolerante a errores), puedes usar la copia detectada, pedir que se instale el programa
   (con winget en Windows, apt, dnf o pacman en Linux y Homebrew en macOS), indicar dónde
   tienes una copia u omitir el programa. El instalador guarda en los ajustes de BeatNeat
   la ruta real del programa. Nunca guarda un acceso directo de `Links` de winget, porque
   iniciar programas desde esos enlaces provoca una fuga gradual de memoria en el núcleo
   de Windows. El instalador recuerda qué programas instaló por su cuenta.
