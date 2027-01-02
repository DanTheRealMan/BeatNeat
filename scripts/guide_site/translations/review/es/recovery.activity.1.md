## Actividad

Busca por canción, artista o nombre de archivo. La canción que coincide aparece primero, con el nombre del archivo y el tamaño del grupo. Si las palabras coinciden con distintas canciones, abre la fila para ver el grupo. **Deshacer todo** sigue afectando a toda la fila, incluso durante una búsqueda. Revisa los archivos en la vista previa antes de confirmar.

Después de restaurar un duplicado, puedes buscar cualquiera de los dos nombres registrados. Despliega la fila para ver qué copia se quitó, cuál se conservó y cuándo se restauró la canción. Si solo se restauraron algunas copias, **Ver la eliminación** y **Ver la restauración** te llevan de una fila a otra. Los enlaces aparecen cuando los registros identifican la otra fila. Al seguir un enlace se borra la búsqueda si hace falta. Deshacer afecta a las copias que aún faltan.

En **Actividad** (`Ctrl+6`) verás una fila por cada acción que realizaste, de la más reciente a la más antigua. Se agrupan bajo **Hoy**, **Ayer** y, a partir de ahí, por fecha. Todas las horas se muestran en tu horario local. Cada fila lleva un icono según el tipo de acción. Un lápiz sobre fondo ámbar indica un cambio en los archivos, una marca de verificación indica una decisión en Revisión, una flecha circular indica un análisis y dos cuadrados superpuestos indican duplicados. También verás el símbolo de Plex, una llave inglesa para las herramientas y un triángulo si algo se detuvo y requiere atención. Al lado aparece una frase sencilla con la cantidad correspondiente («Se cambiaron 3 canciones», «3 propuestas aprobadas», «Análisis finalizado», «Copper Rain · 2 copias retiradas», «Nombres de artistas unificados: Neon Atlas», «Plex sincronizado») y una línea que indica qué elementos se vieron afectados y qué se verificó («Desde Revisión · 3 archivos etiquetados, 2 movidos a carpetas de álbumes · archivos verificados», «Solo decisiones, no se escribió nada»).

La indicación **archivos verificados** se refiere a la escritura que ya terminó. La opción predeterminada **Copia de seguridad del archivo completo · Recomendado** conserva la copia para que puedas deshacer el cambio. Con **Solo historial de la base de datos**, BeatNeat guarda las etiquetas y carátulas anteriores antes de liberar la copia de seguridad. Al deshacer, compara el archivo reconstruido con el original.

Si una solicitud de Revisión en el servidor se detiene antes de que empiece la escritura,
Actividad muestra **No se ejecutó** seguido del nombre de la operación. Si el servidor se
detuvo antes de poder comunicar el resultado y es posible que la escritura ya hubiera
empezado, Actividad muestra **Se interrumpió**. Comprueba las decisiones guardadas, los
cambios en los archivos y el estado de la recuperación antes de volver a intentarlo.

Al aplicar cambios, los registros recogen muchos pasos por cada operación. Por cada
archivo constan la intención de escribir, la copia de seguridad verificada, la copia
preparada, su traslado al destino definitivo y la confirmación de la escritura
(de siete a nueve pasos por archivo). También se registran los eventos del lote y las
aprobaciones. El historial los repartía en siete pestañas. Actividad los agrupa según
la acción que realizaste.

- Cada transacción ocupa una fila y sus eventos son los pasos del registro.
- Todos los archivos de un lote aparecen en la fila del lote. Si el registro vincula carátulas a esa aplicación, puedes deshacerlo todo junto. Abre la fila para ver los pasos, incluida una acción posterior de deshacer. Una retirada también puede incluir la respuesta a la solicitud de actualización de Plex.
- Las escrituras individuales del mismo tipo y origen (Revisión, Modo automático o una
  herramienta) con menos de diez minutos de diferencia se agrupan en una fila. Así,
  cada ejecución del Modo automático aparece en una fila con su resultado.
- Las decisiones consecutivas del mismo tipo en Revisión ocupan una fila. Las aprobaciones
  que se usaron en los dos minutos siguientes para aplicar cambios («Aprobar y aplicar
  ahora…») aparecen en la fila de esa operación.
- Cada análisis, sincronización con Plex, proceso de identificación, intento rechazado
  de aplicar cambios, conversión a FLAC, reparación de la última trama o corrección de
  un artista o álbum de Plex ocupa una fila.
- El recorte de varias canciones ocupa una fila.
- Cada vez que aplicas Estado de ánimo o BPM y tonalidad, todo ocupa una fila. También cada
  ejecución de Nivelar el volumen o de Conversión de formato.

**Cambios grandes.** Una fila cuenta todos los archivos de su ejecución, aunque sean 10 000. Una
ejecución grande nunca oculta las anteriores.

- **Estado de ánimo, y BPM y tonalidad.** Un solo **Deshacer** en la fila revierte todo lo que sigue aplicado. Los detalles muestran las canciones en grupos de 50. Usa **Canciones siguientes** o **Canciones anteriores** para ver más. La lista aparte de opciones para deshacer individualmente abarca el grupo actual de hasta 1000 archivos.
- **Nivelar el volumen y Conversión de formato.** La fila no ofrece **Deshacer** para toda la
  ejecución. Los detalles muestran todos los archivos, cada uno con su propio **Deshacer**.
  Si varios archivos empezaron a la vez, mantienen el orden en que BeatNeat los registró,
  incluso al cambiar de página. Para
  revertir de una vez todo lo que aplicaste en Nivelar el volumen, usa **Deshacer…** en su página
  antes de cerrar BeatNeat.

Algunas series largas no se registran como una sola ejecución: las canciones que escribiste una a
una en Revisión y las etiquetas de Estado de ánimo o de BPM y tonalidad anteriores a la versión
0.9.10. Actividad lee 1000 cambios de archivos de una serie así. En ese caso, la fila añade
«sin contar los más antiguos» y **Deshacer** solo revierte los que muestra. Los más antiguos están
en **Todo el registro**. Si aún se conserva el plan de una aplicación anterior de Estado de ánimo o de
BPM y tonalidad (BeatNeat guarda las tareas terminadas durante 30 días), la fila lo abarca entero.

**Deshacer un grupo de escrituras de Revisión.** Si escribiste varias canciones de una
en una y aparecen en la misma fila de Actividad, elige **Deshacer…** en esa fila.
La vista previa enumera los archivos del más reciente al más antiguo e indica cuáles
dejará intactos. Confirma para restaurar cada archivo que cumpla los requisitos desde
su copia de seguridad verificada. Una sola operación puede restaurar una canción que
escribiste dos veces y una carátula guardada, y revertir los cambios en una lista de reproducción
que comparten las canciones. Puedes hacer una pausa entre archivos y elegir **Reanudar**,
o cancelar para dejar el resto como está. La fila indica cuántas canciones se han
restaurado. Si ninguna de las pendientes tiene copia de seguridad, la fila explica por
qué no está disponible Deshacer.
Si la fila cambia, vuelve a abrir Actividad y comprueba la nueva vista previa.

**Deshacer el cambio de una sola canción del grupo.** Abre los detalles de la fila y
elige **Deshacer en esta canción…** junto a la canción. Las demás se quedan como están.
Si escribiste una canción dos veces, primero se deshace el cambio más reciente. Después
aparece un botón para deshacer el anterior.

**Deshacer los cambios de un álbum.** Abre la fila y elige **Deshacer los cambios de este álbum…**
junto al álbum. Para los cambios individuales de Revisión, las canciones deben tener el mismo
identificador de edición guardado. Dos ediciones con el mismo nombre se mantienen separadas.
Si cambiaste los nombres de una selección con copias de seguridad, puedes elegir cada álbum
cuyo cambio de nombres haya terminado. Solo se incluyen los cambios de esa entrada.
Antes de confirmar, comprueba el número de archivos y los nombres de los que quedarán
sin cambios. Si no se puede restaurar ningún archivo, no hay nada que confirmar.

Cada herramienta ofrece las opciones que permite su historial. Los cambios guardados como
una sola operación se mantienen juntos. Una fila con varias operaciones puede permitirte
deshacer una parte o todo el lote. Un cambio posterior o la falta de una copia de seguridad
pueden impedir que deshagas los cambios.

**Deshacer la retirada de varias canciones.** Vuelven todas las canciones cuya copia de recuperación
está en su sitio.

- BeatNeat indica cada canción que no puede volver y el motivo. Elige **Deshacer** otra vez cuando
  su copia vuelva a estar en la carpeta de recuperación.
- Si la lista ha cambiado fuera de BeatNeat después de pasar a la copia conservada, al deshacer se deja intacta toda la lista. La canción vuelve, pero esas entradas siguen reproduciendo la copia conservada. Abre la lista indicada en tu editor de listas de reproducción para modificarlas.
- Antes de actualizar una lista editada, BeatNeat guarda una copia que puedes restaurar desde Actividad. Si al deshacer vuelve a colocar una canción eliminada junto a otra que tenía al lado, comprueba su posición.

El botón **Deshacer…** del aviso de que terminó un cambio de nombre abre la
confirmación para deshacer ese cambio, aunque después haya terminado otro.
En Actividad, **Deshacer el último cambio de nombre…** sigue seleccionando el cambio
de nombre más reciente que se pueda deshacer.

**Carátulas pendientes de escritura.** Si al usar «Aplicar» no se pudo escribir una carátula
aprobada, una franja encima de las filas indica las canciones afectadas («2 carátulas
confirmadas pendientes de escritura»). Puede ocurrir si la opción de incrustar carátulas
estaba desactivada, si BeatNeat se cerró o si falló una escritura. **Escribir ahora…**
enumera los archivos en una sola confirmación y verifica la escritura de cada carátula.
Puedes deshacer el cambio si se conserva la copia de seguridad. Si un archivo cambió o
desapareció desde que aplicaste los cambios, BeatNeat lo deja como está y conserva la
carátula guardada. El servidor de automatización escribe las carátulas pendientes al iniciarse.
Después de elegir **Escribir ahora…** o **Deshacer…**, verás el resultado debajo de las filas.
Si aún hay una carátula pendiente, consulta esa línea para saber por qué.

Puedes deshacer la reparación de una última trama truncada con cualquiera de las dos
estrategias de copia de seguridad. BeatNeat conserva los pocos bytes que quitó durante
la reparación. Si la fila indica **limpieza pendiente**, BeatNeat no pudo leer el archivo
reparado o el archivo cambió después de la reparación. Se conservan las dos copias y se
vuelve a intentar en cada arranque. El aviso de **Pendiente** ofrece **Reintentar ahora**
o **Conservar ambas copias** para dejar de intentarlo. No se elimina nada. Si falló la última
comprobación del archivo, se volverá a comprobar en la siguiente comprobación de integridad. Si otro programa
tiene abierto el archivo, la opción de conservar ambas copias te lo indica y no cambia nada.
Vuelve a intentarlo cuando lo hayas cerrado.
