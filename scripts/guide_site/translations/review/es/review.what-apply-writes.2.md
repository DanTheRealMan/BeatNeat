**Rutas y cambios de nombre.**

- En el modo **Conservar la ruta y el nombre del archivo (solo etiquetas e imágenes)**,
  Aplicar actualiza el archivo en su ubicación actual. BeatNeat prepara el archivo aparte
  y lo coloca en su sitio sin sobrescribir ningún archivo que haya en el destino. Si usas
  una plantilla de nombres, los datos preparados pasan al destino que se muestra.
- En la misma confirmación, un cambio de nombre dentro de la carpeta aparece en una fila
  **File name (Nombre de archivo)**. Un cambio de carpeta aparece en una fila **Location (Ubicación)**.
  Es un traslado y nunca se presenta como la eliminación de una canción. Si cancelas la
  confirmación, no se aplica ningún cambio.
- Si otro archivo ya ocupa el destino, BeatNeat lo deja intacto, aplica los metadatos y las
  imágenes que aprobaste en la ruta de origen actual e indica que se omitió el cambio de nombre.
- Si había una imagen seleccionada al aprobar la propuesta, la misma vista previa indica el
  cambio de carátula. Tras la transacción de metadatos, BeatNeat ejecuta automáticamente la
  transacción verificada de la imagen.

**Títulos de disco.** El disco 2 de una caja puede llamarse *Night takes*. Para guardar
ese nombre, abre **Ajustes > Albums and releases (Álbumes y ediciones) > Editions and dates
(Ediciones y fechas) > Advanced (Avanzado) > Títulos de disco**. Activa **Completar los
títulos de disco que faltan**. La opción viene desactivada.

Aplicar solo completa un título de disco vacío en ediciones de varios discos. El álbum,
la grabación, el disco y la pista deben coincidir con la lista completa de pistas de MusicBrainz
guardada para la edición aprobada. Si cambias el nombre del álbum por el de tu propia recopilación,
el título del disco queda vacío. Antes de escribir verás el nuevo título. Si aplicas los cambios
de inmediato, omitir un título de disco no añade otra pregunta. Actividad muestra el título
añadido si se registraron los datos originales de las etiquetas.

Si la lista está incompleta, el campo queda vacío. Vuelve a investigar la canción. Si la
página guardada para la primera opción es anterior a la función de títulos de disco,
BeatNeat puede volver a pedir solo esa página cuando inicias la investigación de una o
varias canciones. Si la respuesta ya no incluye esa edición, BeatNeat conserva la lista de
pistas guardada. La investigación automática y Full Auto omiten esta consulta adicional.
Aplicar utiliza los datos guardados.
Full Auto puede añadir el título al guardar otros cambios de etiquetas. Si solo falta el
título de disco, Full Auto no escribe ni mueve el archivo.

Con esta opción, al cambiar de álbum o de disco se puede borrar el título del disco anterior,
aunque lo haya escrito usted. Revisión muestra el nuevo título o **Eliminado** si no hay uno
confirmado. Conserve el álbum y el disco para mantener el título. También se conserva si solo
cambia la ortografía o si es el mismo disco de la misma edición. Los títulos contradictorios
y las etiquetas antiguas, incluidas las APEv2 en MP3, se conservan.

Funciona con MP3 y MP2 (ID3v2.3 o ID3v2.4), FLAC, Ogg Vorbis, Opus, Monkey's
Audio, M4A y MP4. Si el MP3 no tiene etiqueta ID3v2, Aplicar puede crearla como de costumbre.
La vista previa indica si tu configuración de copias de seguridad permite deshacer los cambios.

**Después de aplicar los cambios.** Revisión conserva tu posición en la lista y selecciona
la siguiente fila que queda según el orden anterior a la aplicación de los cambios. La
aprobación, la actualización de las filas ordenadas y de los detalles y el paso a la siguiente
fila se muestran en una sola transición. Nunca se intercala la primera fila de la lista si no
guarda relación con la canción. La selección no sigue a un archivo renombrado hasta su nueva
posición en la lista ordenada. Si habías seleccionado la última fila, se selecciona la fila
anterior más cercana.

**Confirmación y orden de escritura.**

- De forma predeterminada, la opción **Ajustes > Copias de seguridad y recuperación > Writes (Escrituras) > Apply confirmation (Confirmación al aplicar)**
  pide confirmación. Si activas **Apply approved changes immediately (no confirmation window) (Aplicar los cambios aprobados de inmediato sin ventana de confirmación)**,
  la aplicación de escritorio puede realizar los cambios habituales sin volver a preguntarte.
  BeatNeat sigue comprobando el archivo de origen, haciendo una copia de seguridad, rechazando
  los conflictos de destino y registrando el cambio en Actividad. La posibilidad de deshacer el
  cambio en el archivo depende de la copia de seguridad. Las escrituras mediante MCP, la API y
  la línea de comandos siguen exigiendo los identificadores exactos de confirmación. Si el plan
  incluye valores de obra y movimiento, siempre verás la confirmación. Aplicar también pide
  siempre confirmación antes de eliminar expresamente un campo, incluso si la aprobación es
  antigua. La pregunta indica los campos y para cuántos archivos se conservará una copia de
  seguridad verificada.
- Incluso con la opción **Solo historial de la base de datos (no se pueden deshacer cambios en el archivo tras confirmarlos)**, BeatNeat conserva el original de cada
  archivo para el que hayas indicado expresamente que se elimine un campo. Si Aplicar incrusta
  después una carátula guardada, también conserva esa copia de seguridad. Deshacer restaura
  primero la carátula y luego las etiquetas. Para los demás archivos se usa tu ajuste de copias
  de seguridad, salvo que el lote necesite todas sus copias, por ejemplo si varios archivos
  comparten un cambio en una lista de reproducción.
- Mientras se escribe un archivo, puedes poner en cola la aplicación de cambios aprobados a otro
  archivo individual. Los archivos se escriben uno a uno. En una biblioteca compartida por SMB,
  colocar varios archivos a la vez en sus destinos aumentaría los conflictos de acceso y
  complicaría el orden de restauración en caso de error. Las comprobaciones previas y las
  consultas a proveedores siguen ejecutándose en paralelo y puedes seguir usando Revisión.
  La cola guarda la ruta exacta y la autorización correspondiente al candidato elegido. Mientras
  se ejecuta, no cambia la selección visible en Revisión. Poner en cola Aprobar y aplicar
  permite que siga la búsqueda de carátulas de otra pista.
- **Aprobar y aplicar** puede continuar durante las actualizaciones automáticas de Plex y
  mientras se investigan o se procesan en la biblioteca otras pistas. Si otra tarea interfiere
  con la aplicación de cambios a las pistas seleccionadas, la operación se pone en cola. Tanto
  la aprobación como cualquier confirmación de escritura necesaria se realizan antes de la
  espera. Revisión y Actividad muestran la tarea que bloquea la escritura y cuántas operaciones
  están pendientes. Las operaciones confirmadas se ejecutan en el orden en que hiciste clic
  y mantienen tu selección. Si el plan cambia o cancelas, la aprobación sigue en Aprobadas y
  el archivo permanece intacto. Cuando cierras la ventana, un aviso indica cuántas operaciones
  de la cola quedarán pendientes en Aprobadas. Si el servidor de automatización ya no puede
  mostrar la vista previa de una operación en cola, Revisión te pide que vuelvas a comprobar
  la propuesta actual. **Aplicar**, **Aplicar lote** y **Aprobar todo** están disponibles
  durante las actualizaciones automáticas de Plex.
- Si otra tarea mantiene pendiente una carátula confirmada después de escribir las etiquetas
  de la pista, la fila indica **Aplicada · Carátula pendiente**. Al cerrar, el aviso indica
  cuántas carátulas están pendientes junto al número de operaciones en cola. Al iniciar, la
  aplicación de escritorio o el servidor de automatización que tenga acceso de escritura vuelve
  a intentar escribir la imagen guardada. Si la pista cambió mientras tanto, Revisión te pide
  que la compruebes otra vez.

En **Estrategia de copia de seguridad**, dentro de **Ajustes > Copias de seguridad y recuperación > Copias de seguridad y deshacer**,
la opción predeterminada es **Copia de seguridad del archivo completo · Recomendado**. Con **Solo historial de la base de datos (no se pueden deshacer cambios en el archivo tras confirmarlos)**,
BeatNeat sigue creando y verificando una copia de recuperación. Normalmente libera esa copia
cuando se completan correctamente tanto la escritura como la actualización de la biblioteca.
Actividad conserva el registro, pero ya no permite deshacer ese cambio en el archivo. Cuando
hace falta una copia de seguridad, por ejemplo para deshacer la eliminación expresa de un
campo, BeatNeat la conserva. Estas reglas también se aplican a la línea de comandos, la API y MCP.

**Reanudar una operación anterior de Aplicar.**

- Si una fila aprobada anteriormente representa una escritura que ya llegó al disco pero no
  se terminó de actualizar la Biblioteca, **Aplicar** reanuda esa actualización sin escribir el
  archivo por segunda vez. También puedes repetir exactamente una operación ya completada sin
  causar daños. Si el destino o la copia de seguridad han cambiado desde entonces, la aplicación
  te pide una propuesta actualizada y una nueva aprobación en lugar de mostrar un error genérico
  de transacción.
- En las aprobaciones antiguas, dejar vacíos los campos Álbum, Fecha o Género podía significar
  «conservar el valor actual». Antes de mostrar la vista previa, BeatNeat renueva esas
  aprobaciones indicando expresamente los valores que se van a usar. Así evita detectar por
  error una discrepancia con la instantánea inmutable. La comprobación de que la decisión y
  el manifiesto coinciden exactamente sigue siendo igual de estricta.
- Para las filas que aún indican **Recuperación necesaria**, consulta
  [Actividad, Deshacer y recuperación](activity-undo-and-recovery.md).

**Completar los nombres de ordenación que falten.** Un reproductor puede ordenar The Alders
por la A y seguir mostrando The Alders. Active **Ajustes > Etiquetas y nombres > Nombres de
artistas > Avanzado > Completar los nombres de ordenación que falten** para aplicar los
cambios a una canción o a un lote y para el proceso automático completo. La opción empieza
desactivada. Revisión distingue el **Nombre de ordenación del artista** del **Nombre de
ordenación del artista del álbum**. Por ejemplo, ambos pueden ser «Alders, The».
También en el modo de álbum se explica por qué se omite un nombre.

Con esta opción, al cambiar de artista se puede borrar su nombre de ordenación anterior,
aunque lo haya escrito usted. Revisión muestra el nombre nuevo o **Eliminado** si no hay
uno confirmado. Conserve el artista para mantener su nombre de ordenación. Se mantiene si
solo cambia la ortografía, si coincide el identificador o si ya contiene las palabras del
nuevo nombre. Si solo se añade o se quita un invitado, se mantiene el nombre de ordenación
del artista principal. Si el campo del artista estaba vacío, solo un nombre de ordenación
confirmado puede sustituir al anterior. Se conservan las etiquetas antiguas y los nombres contradictorios. La limpieza
del álbum puede eliminar el nombre de ordenación «Various Artists». El proceso automático
completo solo cambia estos nombres cuando escribe otras etiquetas. El
[comando de relleno](scanning-and-the-library.md#fill-missing-disc-titles-sort-names-and-artist-lists)
también está en el menú contextual de la selección en la Biblioteca. Solo completa
campos vacíos. Puedes pausar y reanudar la escritura.

Si al aplicar se borra o reemplaza un nombre de ordenación o un título de disco, BeatNeat
guarda el original para poder deshacer el cambio, incluso con **Solo historial de la
base de datos**. Para los campos vacíos se usa la configuración de copia habitual.

Para cada campo vacío deben coincidir un único identificador de artista, un crédito y un
nombre de ordenación en la investigación guardada de la edición aprobada de MusicBrainz.
El campo queda vacío si figuran varios artistas o se usa otro nombre en lugar del principal.
Se admiten diferencias de mayúsculas, puntuación o acentos. Para actualizar resultados antiguos,
inicie la identificación o la investigación a fondo de una o varias canciones. Solo se vuelve
a consultar la grabación de la primera propuesta para completar los datos del artista.
Si MusicBrainz no responde, BeatNeat usa la página guardada y explica por qué falta el nombre
de ordenación. La aplicación de cambios, el procesamiento automático y el proceso automático
completo omiten esta consulta adicional. MP3, MP2, M4A, MP4,
FLAC, Ogg Vorbis y Opus admiten estos campos. Los demás formatos no son compatibles.
Revisión pide confirmación incluso si se ha activado la aplicación inmediata. Conserve
las copias completas para poder deshacer. El historial de la base de datos por sí solo
no permite restaurar una canción.
