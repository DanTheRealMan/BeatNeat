Mientras se aplican los cambios, la línea de progreso junto a la barra de Aplicar y el espacio de
trabajo Actividad muestran el paso en curso. El resultado aparece al pie del panel de decisiones
cuando termina el paso.

Durante la búsqueda, la línea de progreso de Revisión muestra las carpetas comprobadas, el
porcentaje y el tiempo restante, junto a **Pause (Pausar)** y **Cancel… (Cancelar…)**.

- **Pause (Pausar)** conserva la lista de carpetas ya comprobadas y **Continue (Reanudar)**
  continúa desde ese punto.
- **Cancel… (Cancelar…)** pide confirmación antes de detener la aplicación de los cambios.
  No se escribe nada y la aprobación sigue vigente.

**Use the playlist index (Usar el índice de listas de reproducción)** y
**List every folder again after (Volver a listar el contenido de cada carpeta después de)**
están junto al ajuste de las listas de reproducción. **Network share: files read at once (Archivos leídos a la vez en el recurso compartido de red)**
determina cuántas carpetas se comprueban a la vez.

**Buscar listas de reproducción nuevas.** Junto a esas opciones, **Check for new playlists (Buscar listas de reproducción nuevas)**
determina cuándo se comprueban todas las carpetas de la biblioteca.

- **In the background (En segundo plano)** (opción predeterminada). Cuando termina la actividad
  de inicio, después de cada análisis completado y cada 6 horas mientras no haya otras tareas en curso.
- **Before each Apply (Antes de cada aplicación)**. Cada vez que aplicas cambios, primero se
  comprueban todas las carpetas.
- **Once when BeatNeat opens (Una vez al abrir BeatNeat)**. Una comprobación después del inicio
  y otra tras cada análisis completado.
- **Only after scans and when asked (Solo después de los análisis y cuando lo pidas)**. Tras
  completar un análisis y al pulsar **Check for new playlists now (Buscar listas de reproducción nuevas ahora)**.

Salvo con **Before each Apply (Antes de cada aplicación)**, al aplicar los cambios solo se
comprueban las carpetas de las canciones que se van a mover. Se comprueban la carpeta de cada
canción y todas las carpetas superiores hasta la carpeta de la biblioteca que la contiene.
Para el resto se usa la última comprobación completa. La vista previa indica cuánto tiempo ha
pasado desde entonces («Última comprobación de las listas
de reproducción hace 2 h»). Si BeatNeat ha cambiado una lista desde esa comprobación, la vuelve
a leer, esté donde esté.

- Si han pasado más de 24 horas desde la última comprobación o nunca se ha hecho ninguna, antes
  de aplicar los cambios se comprueban todas las carpetas.
- Durante esa comprobación, si existe una anterior, la línea de progreso de Revisión ofrece
  **Skip (Omitir)** («usar las listas de reproducción
  conocidas a las 14:05»). La entrada de Aplicar en Actividad deja constancia de que se omitió.
- Puedes usar **Pausar** y **Cancelar…** en los controles de tareas de la Biblioteca para la
  comprobación en segundo plano. Esta se interrumpe cuando se aplican cambios o se ejecuta otra
  tarea y vuelve a iniciarse más tarde.
- La comprobación en segundo plano obtiene la hora de modificación de cada carpeta del listado
  de la carpeta superior. En un recurso compartido de red esto es unas cuatro veces más rápido.
  Si un cambio aún no aparece en el listado, se detecta en una comprobación posterior, a más
  tardar al volver a listar todas las carpetas, una vez por semana de forma predeterminada. Al aplicar los cambios,
  siempre se consultan directamente las carpetas de las canciones que se van a mover.
