## Cómo decidir y aplicar los cambios

**Ver las portadas** abre el álbum de la canción elegida en la biblioteca. En una ventana estrecha, los títulos aparecen debajo de las imágenes. Usa las flechas o **Omitir** para cambiar de álbum en la lista. **Volver a la lista** muestra la propuesta.

**Usar para este álbum** guarda la elección para el número de canciones indicado. Se excluyen las que ya tienen esa imagen u otra elección guardada. Para incluir una canción cuya portada conservaste, marca su casilla. **Conservar las portadas actuales** guarda las portadas de las canciones sin decisión. Comprueba primero la información que falta en Álbumes. La decisión abarca hasta 256 canciones. Puedes revocarla en las decisiones de revisión. La elección para el modo automático deja intactas las aprobaciones y la lista de escritura. Para escribir archivos aún hacen falta una vista previa y una confirmación.

**Escribir archivos** cuenta los archivos del lote. Mostrar todos los cambios enumera cada edición y la ubicación de cada archivo. La vista previa cuenta por separado las carátulas nuevas y las sustituciones.

Puedes aprobar propuestas antes de elegir una carpeta de recuperación. Si Aplicar espera esa carpeta, usa **Elegir carpeta…** en Revisión para abrir el ajuste de copias para deshacer. Vuelve a Revisión para ver la vista previa de los cambios aprobados.

**Decide rápido y aplica los cambios por lotes.** Aprueba las propuestas que te convenzan.
Los cambios esperan en la barra ámbar de la parte inferior de Revisión hasta que los apliques juntos.
De forma predeterminada, BeatNeat te pide confirmación antes de escribir.

**La columna derecha** muestra la propuesta seleccionada. **Esta canción** se refiere solo a la canción elegida. Si la selección cambia mientras pulsas un botón, revisa la propuesta y vuelve a pulsarlo. Al pasar el puntero sobre cada botón verás
su tecla («Aprobar (A)»). Con `?` verás todas las teclas agrupadas por tarea en la Ayuda.

| Control | Tecla | Qué hace |
|---|---|---|
| **Aprobar** | `A` | Registra tu decisión. Si seleccionas varias filas, aprueba las propuestas mejor puntuadas en ese momento en una sola transacción con comprobaciones previas. La aplicación de escritorio con acceso de escritura guarda la carátula seleccionada con la aprobación y la incrusta al aplicar los cambios (consulta [Cómo conservar los valores actuales](#keep-current-choices)). Puedes volver a aprobar una fila aprobada cuando haya nuevos valores en pantalla o una carátula seleccionada que puedas aprobar. Se añade una nueva decisión inmutable y la anterior sigue en Actividad. |
| **Aprobar ▾ > Aprobar y aplicar ahora…** | | Aprueba la selección e inicia la aplicación de los cambios. De forma predeterminada, BeatNeat te pide confirmación antes de escribir. |
| **Aprobar ▾ > Editar los valores propuestos…** | `C` | Edita la propuesta seleccionada sin salir de ella y añade pruebas que respalden tus valores. |
| **Dejar como está** | `K` | Conserva las etiquetas actuales. Se apartan las opciones candidatas y la pista queda sin resolver en **Sin cambios**. Si seleccionas varias filas, se registra la misma decisión para toda la selección o para ninguna fila. En **Ajustes > Identificación e investigación > Revisión > The K key in Review (La tecla K en Revisión)** puedes hacer que `K` lleve a la propuesta anterior, como antes de la versión 0.8.58. |
| **Omitir** | `S` | Deja la propuesta para más tarde (queda en **Omitidas** durante esta sesión) y selecciona la siguiente que aún necesite una decisión. Una propuesta aprobada que aún no se haya escrito sigue incluida la próxima vez que apliques los cambios. Omitir te pregunta si quieres retirarla con **Deshacer la decisión** (`U`). En la barra de acciones en lote, **Omitir las N** omite las propuestas seleccionadas que necesitan una decisión, indica cuántas están aprobadas y mantiene estas últimas seleccionadas para **Deshacer la decisión**. |
| **Pruebas (E)** | `E` | Abre o cierra el panel de pruebas desde el encabezado de la propuesta. |
| **Más** | | **Aplicar los cambios seleccionados…**, **Rename only… (Solo cambiar el nombre…)** y **Remove files… (Quitar archivos…)** para la selección, **Revisar como álbum…**, **Volver a investigar**, análisis de grupos de álbumes, **Volver a comprobar los álbumes seleccionados**, **Recheck all original albums (Volver a comprobar todos los álbumes originales)**, **Recheck filename conflicts (Volver a comprobar los conflictos de nombres de archivo)**, **Apartar las propuestas seleccionadas (N)**, menú de decisiones del revisor, opciones para deshacer una operación individual o en lote y **Activity & Undo (Actividad y Deshacer)**. |

`J` y `P` te llevan a la propuesta siguiente y a la anterior, y `/` permite buscar en la lista.
Consulta todas las teclas en [Teclas de Revisión](#review-keys).

**Varias filas.** Si seleccionas dos o más propuestas, aparece una barra flotante sobre la lista
con «5 seleccionadas · **Aprobar las 5** · **Dejar las 5 como están** ·
**Omitir las 5** · **Revisar como álbum…** · **✕**» (Revisar como álbum…
aparece cuando está activo el modo álbum y **✕** borra la selección). La columna derecha pasa a
resumir toda la selección. Muestra qué cambiaría en todas las propuestas («Shared by all 5
(En común en las 5)»), en qué difieren, cuántas son fiables, cuáles deberías revisar y por qué.
Si unas coinciden y otras no, **Approve the 4 that agree (Aprobar las 4 que coinciden)** selecciona
y aprueba las que coinciden. Las demás quedan pendientes de tu decisión.

En Ajustes encontrarás **Album agreement in Review (Coincidencia de álbum en Revisión)** en
**Revisión > Advanced (Opciones avanzadas)**. De forma predeterminada, más de la mitad
de las pistas seleccionadas deben proponer el mismo álbum. En caso de empate, la opción
**Approve the N that agree (Aprobar las N que coinciden)** no está disponible y Revisión explica
por qué. Elige **Two thirds (Dos tercios)**, **Three quarters (Tres cuartos)** o
**All tracks (Todas las pistas)** para exigir más coincidencias. Puedes seguir seleccionando
pistas como siempre y usar las acciones de cada pista.

`U` **deshace la decisión**. Una aprobación aún sin escribir vuelve a quedar pendiente y se ofrecen
de nuevo las opciones candidatas de la propuesta (los valores propios del revisor siguen apartados).
La decisión de aprobar sigue en Actividad, pero ya no autoriza a aplicar los cambios. No se escribe
nada. Desde la terminal, la API HTTP y MCP se usa `review.unapprove`.

**La barra de Aplicar.** Mientras haya cambios aprobados sin escribir, verás una barra ámbar en la parte inferior de Revisión. Muestra «**Archivos aprobados para escribir**: 3», qué se modificará («Etiquetas de 3 archivos · 1 archivo cambia de nombre · 2 archivos se mueven a sus carpetas de álbum»), **Revisar (3)** (el estado Aprobadas, que muestra solo los cambios aprobados) y **Aplicar 3 cambios…**, también disponible con `Ctrl+Enter`. Es la única zona ámbar de Revisión. Con ambos ajustes de copia puedes deshacer en Actividad todo el lote una vez terminado.

- Si has aprobado una sola canción, haz clic una vez en **Aplicar**. Revisión espera a que se cargue la propuesta, aunque se actualice la lista. Si mientras esperas cambia tu selección o alguna de las propuestas, Revisión cancela toda la operación y te pide que vuelvas a seleccionar las canciones.
- Aplica todas las canciones aprobadas juntas con cualquiera de los dos modos de copia. La confirmación indica cuántas copias se harán y cuánto ocuparán aproximadamente. Si hay espacio, puedes subir los límites solo para esta operación.
- **Historial de la base de datos** necesita espacio temporal para una parte. BeatNeat guarda copias para las carátulas aprobadas y las canciones que no pueda restaurar con exactitud a partir de sus etiquetas anteriores. **Copia de seguridad del archivo completo** conserva todos los originales. Al pasar al historial se mantienen las copias anteriores.
- BeatNeat comprueba toda la selección y pide confirmación una sola vez. Escribe hasta 256 canciones a la vez y mantiene unido cada álbum que quepa. Pausa entre canciones o cancela para que el resto siga aprobado. Tras una interrupción, espera a que termine la recuperación y elige **Seguir aplicando**.
- Si solo hay un cambio aprobado, se aplica como cambio de una sola pista. También se escribe la
  carátula aprobada.
- Tras aplicar un lote, BeatNeat incrusta las carátulas guardadas con las aprobaciones, con una escritura verificada por archivo. En Actividad puedes deshacer a la vez los cambios de etiquetas y carátulas aprobadas.
- Aplicar se desactiva mientras haya otra escritura en curso, en modo seguro o cuando las filas
  visibles sean anteriores al último cambio. Pasa el puntero sobre el botón para ver el motivo.

Si el servidor de automatización tiene el control de la escritura, Aprobar guarda la carátula elegida
a través del servidor. Tanto la acción principal Aplicar para las propuestas seleccionadas como
Aplicar en Revisión desde el navegador muestran las carátulas guardadas en sus confirmaciones.
El servidor escribe cada carátula confirmada después de las etiquetas.
Puedes deshacerlo en Actividad con cualquiera de los dos modos de copia. Si quieres aplicar otra carátula de las que ves en Revisión, apruébala primero. Si tienes
marcada la casilla **Conservar esta carátula** cuando pulsas Aplicar, el servidor conserva la
carátula actual y retira la elección guardada para esa pista.

Si la incrustación de carátulas está
desactivada o no has elegido una carpeta de recuperación, la confirmación explica por qué
la imagen sigue guardada. Desde una ventana de solo lectura, la barra de Aplicar y las opciones
para aplicar en lote, aprobar todo y deshacer usan el plan confirmado por quien tiene el control
de la escritura. El servidor muestra el progreso de la ejecución y conserva el resultado cuando
cierras la ventana. Abre Actividad para ver esa misma ejecución y su comprobante.
