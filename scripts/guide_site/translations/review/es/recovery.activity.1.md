## Actividad

En **Actividad** (`Ctrl+6`) verás una fila por cada acción que realizaste, de la más
reciente a la más antigua. Se agrupan bajo **Hoy**, **Ayer** y, a partir de ahí, por
fecha. Todas las horas se muestran en tu horario local. Cada fila lleva un icono según
el tipo de acción. Un lápiz sobre fondo ámbar indica un cambio en los archivos, una
marca de verificación indica una decisión en Revisión, una flecha circular indica un
análisis y dos cuadrados superpuestos indican duplicados. También verás el símbolo de
Plex, una llave inglesa para las herramientas y un triángulo si algo se detuvo y
requiere atención. Al lado aparece una frase sencilla con la cantidad correspondiente
(«Se escribieron 3 canciones», «3 propuestas aprobadas», «Análisis finalizado»,
«Se reciclaron 2 duplicados», «Nombres de artistas unificados: Neon Atlas»,
«Plex sincronizado») y una línea que indica qué elementos se vieron afectados y qué
se verificó («Desde Revisión · 3 archivos etiquetados, 2 movidos a carpetas de álbumes ·
archivos verificados», «Solo decisiones, no se escribió nada»).

La indicación **archivos verificados** se refiere a la escritura que ya terminó.
La opción predeterminada **Copia de seguridad del archivo completo · Recomendado** conserva la copia
para que puedas deshacer el cambio. Con **Solo historial de la base de datos (no se pueden deshacer cambios en el archivo tras confirmarlos)**, la entrada
permanece en Actividad aunque se libere la copia de seguridad.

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
- Todos los archivos de un lote aparecen en la fila del lote.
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
comprobación del archivo, se volverá a comprobar en la siguiente auditoría. Si otro programa
tiene abierto el archivo, la opción de conservar ambas copias te lo indica y no cambia nada.
Vuelve a intentarlo cuando lo hayas cerrado.