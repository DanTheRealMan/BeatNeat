**Mientras se aprueba una propuesta o se aplican cambios**, una línea en la parte inferior de
Revisión, junto a la barra ámbar de Aplicar, indica qué se está haciendo paso a paso. Si se aplican
cambios a varios archivos, también indica cuántos se han procesado, cuánto tiempo queda («12 of
20 files done · 60% · about 1 min left» significa «12 de 20 archivos procesados · 60 % · queda
1 min aprox.») y en qué archivo se está escribiendo. Los pasos incluyen «Recording the approval…
(Registrando la aprobación…)», «Reading the file's current tags… (Leyendo las etiquetas actuales
del archivo…)», «Checking space in the recovery folder… (Comprobando el espacio de la carpeta de
recuperación…)», «Backing up 1 file to the recovery folder… (Guardando una copia de seguridad de
1 archivo en la carpeta de recuperación…)», «Writing tags… (Escribiendo etiquetas…)», «Verifying
the file… (Verificando el archivo…)» y «Updating the Library… (Actualizando la Biblioteca…)».
La barra de actividad al pie de la ventana muestra la misma tarea y, al terminar, qué se completó
y cuándo. La ventana sigue respondiendo en todo momento.

Las decisiones y los controles de edición de esa pista esperan hasta que termine la tarea (mientras
tanto, puedes revisar otra fila). Verás **Cancel… (Cancelar…)** durante las comprobaciones previas a
la escritura. Como estas comprobaciones no cambian nada, si cancelas, el archivo queda como estaba
y la aprobación sigue vigente. La escritura en sí nunca se interrumpe. Se completan la copia de
seguridad, la verificación y el registro de la operación. Si se conserva la copia de seguridad,
puedes revertir la escritura con Deshacer.

| Otro control | Qué hace |
|---|---|
| **Incrustar portada elegida** (panel de pruebas, Portadas) | Está disponible cuando seleccionas una posible carátula. Esta acción solo escribe la imagen. No aprueba ni aplica ninguna propuesta de título, artista, álbum o ruta. |
| **Deshacer el último cambio de etiquetas o de ruta** (Más) | Si se conservó la copia de seguridad, reconstruye la última escritura completada a partir de su registro, verifica el archivo actual y restaura la copia exacta, incluida la carátula. Si el archivo cambió o no se conoce con certeza su estado, Deshacer explica por qué se detuvo. Si reiniciaste la aplicación y al aplicar los cambios se escribió una carátula, usa **Deshacer…** en Actividad. |
| **Undo the last bulk apply (Deshacer los últimos cambios aplicados en lote)** (Más) | Si se conservaron todas las copias de seguridad, la ventana que tiene el control de la escritura restaura los archivos, empezando por el último modificado. Actividad conserva el progreso del lote aunque reinicies la aplicación. Si el lote escribió carátulas, deshaz los cambios desde la fila del lote en Actividad para restaurar también las carátulas. Si hay varios cambios, el botón **Deshacer los N cambios…** indica cuántos son. |
| **Abrir fuente** (panel de pruebas) | Solo se activa si la URL del proveedor usa HTTPS y figura en la lista de permitidas. Solo la abre cuando haces clic expresamente. |
| **Buscar en MusicBrainz**, **Buscar en Discogs** (panel de pruebas) | Preparan búsquedas acotadas y codificadas a partir de la propuesta seleccionada y solo las abren cuando haces clic expresamente. |

Mostrar Revisión nunca implica conectarse a esos sitios. Solo se accede a ellos cuando haces clic
expresamente. Los enlaces sirven para consultar las fuentes y hacer búsquedas. No importan datos
de Discogs ni modifican ninguna propuesta.

Selecciona una sola pista y elige **Más > Discogs styles… (Estilos en Discogs…)** o **Discogs styles… (Estilos en Discogs…)**
en el menú de la pista. Elige **Look up styles (Consultar estilos)** para leer los estilos de la
edición vinculada. El enlace **Data provided by Discogs (Datos proporcionados por Discogs)** que
hay junto a cada estilo abre la edición exacta. Si un estilo coincide con un género de MusicBrainz,
verás **Add (Añadir)** junto al nombre del género. Esta acción muestra los géneros actuales y los
propuestos para la pista antes de pedirte que confirmes la escritura por separado. El resultado
incluye un enlace al comprobante de la escritura en **Activity & Undo (Actividad y Deshacer)**.

Configura la consulta con **Offer genres from Discogs styles (Ofrecer géneros a partir de estilos de Discogs)**
en **Ajustes > Etiquetas y nombres > Géneros**. Si el ajuste está
desactivado, el cuadro de diálogo te indica dónde activarlo y deshabilita **Look up styles (Consultar estilos)**.

<a id="discogs-style-genre-proposals"></a>

**Estilos de Discogs como propuestas de género.** De forma predeterminada, un estilo de Discogs
solo se convierte en género si lo eliges de esta manera. Para recibir propuestas automáticamente,
activa **Offer matching Discogs styles as genre proposals (Proponer como géneros los estilos de Discogs que coincidan)**
(`genre_discogs_style_proposals`, desactivado de forma predeterminada) en el mismo grupo.

- Cuando la investigación verifica la edición exacta de una pista en Discogs, lee los estilos
  de esa edición.
- Cada estilo que coincide con un género de MusicBrainz se añade a los géneros propuestos con
  su nombre de MusicBrainz. Si la propuesta no tenía género, conserva los del archivo y añade
  la coincidencia al final.
- La propuesta lo muestra como una etiqueta de género más y las pruebas enlazan a la edición de Discogs.
- Puedes aprobar, editar o aplicar la propuesta como cualquier otra. Quita la etiqueta para excluir el género.

Se necesitan **Discogs catalog (Catálogo de Discogs)** con un token, **Discogs release proof (Prueba de publicación en Discogs)**
y **Exact source edition (Edición de origen exacta)**. Esta opción se aplica a las investigaciones
que hagas después de activarla y se queda en este equipo. Los perfiles de ajustes no la incluyen.

**Las decisiones en lote** solo actualizan el estado de las opciones candidatas y de la revisión en
SQLite. Antes de modificar ninguna fila, se comprueba que todas las propuestas seleccionadas
pertenezcan a la ejecución actual y admitan la acción. Si la selección está desactualizada, se
rechaza todo el lote. La misma transacción añade una instantánea inmutable de cada decisión y de
las pruebas que mostraba la propuesta.

**Una decisión por aprobación.** Al aprobar, guardas tu elección. Antes de escribir, Aplicar vincula una nueva instantánea de la ejecución a la decisión aprobada. Si la aprobación aún no se ha usado y los valores siguen intactos, al pulsar Aprobar y luego Aplicar verás una sola decisión **Aprobada** en Actividad. Si Aplicar ya usó la aprobación, incluso en una operación interrumpida, o si cambiaron la decisión o los valores, BeatNeat registra primero una nueva decisión.

**Aprobar y aplicar ahora… en detalle.**

- La propuesta seleccionada aparece con el contorno de las propuestas aprobadas y el estado
  confirma que has pulsado el botón antes de que empiece la validación para guardar la decisión.
- Si aún se están buscando imágenes, la acción conjunta registra la carátula elegida y detiene el
  resto de la búsqueda. Usa esa carátula para el archivo aprobado aunque pases a otra fila.
- Para reutilizar la carátula del mismo álbum exacto, se hace una consulta acotada a la base de
  datos sin recorrer toda la biblioteca.
- Cuando se inicia una acción en cola, se comprueban la propuesta aprobada y el archivo. Si
  alguno cambió, la fila explica por qué se detuvo Aplicar.
- Las nuevas copias de seguridad de Aplicar conservan la ruta de unidad o de red que indicaste
  en Ajustes. La recuperación y Deshacer siguen usando la ruta de la copia de seguridad registrada
  por versiones anteriores. Al comprobar el espacio se reconocen las dos formas de indicar la ruta
  de una carpeta de recuperación asignada a una unidad de red.
- Para comprobar el espacio de la carpeta de recuperación, se reutilizan las cifras de un recorrido
  reciente (`recovery_usage_check`, como en las escrituras del servicio de automatización). Un
  recorrido en segundo plano actualiza esas cifras. Así se evita recorrer toda la carpeta antes de
  cada aplicación de cambios, lo que lleva minutos en una carpeta de red grande.
- Mientras se aplican los cambios, el progreso se actualiza en la línea de estado y en Actividad
  sin volver a ordenar la cola. Tras una escritura, Revisión prepara en segundo plano las
  actualizaciones de colas grandes. Las decisiones esperan hasta que aparezcan las filas actualizadas.
  La cola ordenada por «Estado» y la pista siguiente, identificada de antemano, aparecen a
  la vez. Si seleccionas otra propuesta durante la actualización, Revisión conserva esa selección
  siempre que la propuesta siga en la cola.
