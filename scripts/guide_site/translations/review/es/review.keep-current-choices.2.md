**La carátula que apruebas queda guardada.** Al pulsar Aprobar, la carátula elegida se guarda
con la aprobación, ya sea desde la aplicación de escritorio o a través del servidor que tiene
el control de la escritura. La imagen sigue ahí cuando actualizas la vista o reinicias la aplicación.

- La columna Estado de la fila indica **Aprobada · Carátula** o
  **Aprobada · Solo carátula** si no cambia ninguna etiqueta.
- Cuando vuelves a seleccionar la fila, ves la carátula guardada como aprobada, junto con su tamaño.
- Cuando Aplicar te pide confirmación, indica qué carátula guardada puede escribir. Tanto si aplicas los
  cambios a una sola pista como si lo haces por lotes o pones la tarea en cola, la carátula se
  puede escribir después de las etiquetas, incluso desde el servidor o el navegador. Con la opción
  predeterminada **Copia de seguridad del archivo completo · Recomendado**, puedes deshacer la escritura de la
  carátula en Actividad. Si Aplicar elimina un campo, BeatNeat conserva la copia de seguridad de
  la carátula guardada de esa canción incluso con la opción **Solo historial de la base de datos (no se pueden deshacer cambios en el archivo tras confirmarlos)**.
- Las carátulas se escriben al terminar de aplicar los cambios, incluso mientras Plex se pone al
  día, se investiga o se buscan más carátulas. Si la investigación o el procesamiento de la
  biblioteca está leyendo una canción en ese momento, se espera a que termine la lectura. Mientras
  tanto, se escriben las carátulas de las demás canciones. Si la comprobación de inicio también
  detectó la carátula pendiente, la omite una vez que Aplicar la haya escrito.
- Si aún no se puede escribir una carátula, sigue guardada y la columna Estado de la fila
  indica **Aplicada · Carátula pendiente**. Se escribe en cuanto termina
  la tarea que lo impedía, tarde lo que tarde. Si BeatNeat se cerró antes o falló la escritura,
  en el siguiente inicio se escriben las carátulas confirmadas al aplicar los cambios. Actividad
  muestra todas las carátulas pendientes y la opción **Escribir ahora…** (consulta
  [Actividad](activity-undo-and-recovery.md#activity)). Si se guarda una carátula después de la
  vista previa de Aplicar, queda pendiente hasta que elijas esa opción y confirmes la escritura.
- Aquí también se respeta la política de carátulas de **Reglas de escritura de campos**
  en Ajustes. Con **No cambiar nunca**, la carátula guardada queda pendiente.
  Lo mismo ocurre con **Rellenar solo si está vacío** si el archivo ya tiene
  carátula. La línea de estado explica el motivo.
- Cuenta el estado de **Conservar esta carátula** en el momento en que pulsaste Aplicar. Si la
  casilla estaba marcada, se retira la carátula guardada y el archivo conserva la suya.
- Si un archivo ya no está o cambió después de aplicar los cambios, no se le añade la carátula.
  La línea de estado explica el motivo y las demás carátulas se escriben.
- Si se han conservado las copias de seguridad, Deshacer comprueba el archivo y restaura la
  carátula, las etiquetas y el nombre de archivo anteriores. Usa **Deshacer el último cambio de
  etiquetas o de ruta**
  mientras la ventana siga abierta o **Deshacer…** en Actividad después de reiniciar la aplicación.
  Si se han conservado todas las copias de seguridad de un lote, deshaz los cambios desde la
  fila del lote en Actividad. Si hay varios cambios, el botón **Deshacer los N cambios…**
  indica cuántos son.
  Antes de retirar la primera carátula guardada, Deshacer comprueba los archivos y las copias de
  seguridad de todas las canciones. Si algo cambia tras esas comprobaciones y Deshacer se detiene,
  el mensaje indica de qué canciones ya se restauraron las carátulas.
  La carátula guardada se conserva. Solo se usa si la eliges en una nueva aprobación. La fila
  indica **Deshecha · carátula conservada** o **Deshecho** si no
  hay una carátula guardada.
- **Deshacer la decisión** retira la carátula guardada junto con la aprobación. Ocurre lo mismo
  si vuelves a aprobar con la casilla **Conservar esta carátula** marcada.
- Si solo se había cargado la vista previa de la carátula, Aprobar registra las etiquetas de
  inmediato y descarga la imagen después. Mientras tanto, puedes seguir tomando decisiones. La
  barra de actividad muestra **Guardado de la carátula elegida** y la opción Cancelar. Una vez
  guardada, la fila indica **Aprobada · Carátula**. Si no se puede descargar
  la imagen en 60 segundos o si cancelas, la línea de estado indica que no se ha guardado la
  carátula. Vuelve a elegirla cuando responda la fuente. Si el servidor de automatización tiene
  el control de la escritura y ya se le había enviado la imagen, la aplicación le pregunta si la
  guardó y te muestra la respuesta en la ventana. Si entretanto se aplicaron los cambios a la
  pista, la imagen queda pendiente hasta que pulses **Escribir ahora…**.
- La carátula se propone para las demás canciones pendientes del mismo álbum si no tienen
  carátula o cambia su álbum, incluso después de reiniciar la aplicación. Cada canción sigue
  necesitando tu aprobación.
