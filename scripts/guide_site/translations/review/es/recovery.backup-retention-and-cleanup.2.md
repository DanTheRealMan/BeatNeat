**Borrar todas las copias de seguridad…** muestra una vista previa
de todas las copias de transacciones finalizadas que se pueden retirar con seguridad
e indica cuánto se va a borrar.

- En Windows, la acción recomendada para las copias locales reúne los archivos y los
  envía a la Papelera de reciclaje en un solo grupo.
  **Eliminar permanentemente (no recuperable)**
  advierte de que no se podrán recuperar. Elige esta opción solo si quieres realizar
  esa acción irreversible.
- En ambos modos están protegidas las carpetas de copias activas, las que requieren
  recuperación, las indirectas y las desconocidas.
- También se conservan las copias de un cambio interrumpido y las de todas las canciones
  de su lote. La vista previa indica cuántas son. Si quieres retirarlas, completa primero
  el cambio con **Reintentar ahora** en **Inicio**.
- Las transacciones completadas siguen en Actividad, pero una vez retiradas las copias
  ya no se pueden usar para deshacer esos cambios.
- Durante la limpieza, la barra de progreso de Ajustes se actualiza a medida que se
  procesa cada archivo. Actividad registra el mismo identificador de operación al
  iniciarse (Iniciado) y al terminar (Finalizado, Error o Bloqueado).
- Las vistas previas cuentan una sola vez cada transacción, aunque se hayan añadido
  muchos eventos al registro. Así puedes revisar una colección grande de copias incluso
  si hay muchas entradas por cada escritura completada.

**Pausar, Reanudar y Cancelar…** «Borrar todas las copias de seguridad…» es una sola tarea
larga. La vista previa comprueba las carpetas de copias y, cuando confirmas, la limpieza
las retira. En una biblioteca grande, la vista previa de una página (hasta 10 000
transacciones) tarda más de un minuto. En un disco local, la limpieza de 30 000 archivos
tarda unos 15 s. En un recurso compartido de red lleva más tiempo.

- **Pausar** detiene la vista previa antes de la siguiente carpeta de copias o la
  limpieza entre las copias de una transacción y las de la siguiente. Las copias que
  ya se retiraron no vuelven a su sitio. La lista de tareas pendientes se guarda en
  disco incluso si cierras BeatNeat. La barra de actividad muestra la tarea en pausa,
  por ejemplo, con el mensaje «N de M archivos procesados».
- **Reanudar** vuelve a comprobar lo que queda. También puedes elegir
  **Borrar todas las copias de seguridad…**, que te da a elegir
  entre **Reanudar desde N de M** y **Empezar de nuevo**. Si pausaste la limpieza,
  se te volverá a pedir confirmación para retirar exactamente esas copias. Una
  confirmación nunca se reutiliza. Si no aceptas, la tarea sigue en pausa.
- **Cancelar…** pide confirmación antes de descartar la lista de pendientes. Las copias
  ya retiradas no se restauran. Si se enviaron a la Papelera de reciclaje, siguen allí.
  Ya no están disponibles para deshacer los cambios.

**Retirar copias de escrituras interrumpidas…**, en
la fila Copias interrumpidas, retira las copias incompletas que la
recuperación de arranque apartó cuando se interrumpió una operación de aplicar cambios,
escribir una carátula o deshacer un cambio antes de colocar ningún archivo en su destino.
Estas copias están en la subcarpeta `interrupted-stage` de la carpeta de copias de seguridad.
Ni la limpieza de todas las copias ni la política de conservación seleccionan esa subcarpeta.

- **Vista previa** indica cuántas carpetas, archivos y bytes se retirarán y
  cuántos se conservarán. Se conserva toda copia cuya operación siga abierta o aún
  requiera atención para la recuperación.
- Confirma la vista previa para enviar esas carpetas a la Papelera de reciclaje de Windows.
  La tarea muestra el porcentaje de carpetas retiradas y calcula el tiempo que falta.
  Pausar y Cancelar… surten efecto entre carpetas.
- Reanudar… muestra una vista previa de las carpetas pendientes de esa
  ejecución y vuelve a pedirte confirmación.
- La API, MCP y la terminal usan `maintenance.interrupted_stage.preview` y `.clear`.
  Al enviar la tarea, indica los identificadores de las operaciones sin protección que
  figuran en la vista previa. Para reanudarla, envía una nueva confirmación para los
  identificadores de las operaciones pendientes.
- Si las copias de seguridad están en la red, no puedes usar esta limpieza porque la
  Papelera de reciclaje de Windows no está disponible.
- Los comprobantes de las transacciones, a los que solo se pueden añadir entradas,
  permiten reconocer tanto las carpetas de operaciones actuales con nombres de
  32 caracteres como las antiguas con nombres de 64 caracteres derivados de la suma
  de comprobación del manifiesto. Si varios comprobantes de transacciones finalizadas
  se refieren a la misma carpeta antigua, se cuenta y se retira una sola vez. Las
  carpetas que requieren recuperación, las desconocidas, las enlazadas y las que
  han cambiado siguen protegidas.
