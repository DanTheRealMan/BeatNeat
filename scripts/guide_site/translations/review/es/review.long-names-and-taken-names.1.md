### Nombres largos y nombres ya en uso

**Valores largos.** Un valor demasiado largo para una ruta de Windows, como un título de álbum
de 90 palabras, nunca impide la escritura. Se ignoran los campos que no usa el patrón. Si hace
falta acortar un campo, se corta entre palabras y solo en el nombre de la carpeta o del archivo.
La etiqueta conserva el texto completo. Las partes `{year}`, `{genre}` y `{first_letter}` nunca
hacen que se acorte el nombre del álbum. Si no caben junto al nombre, se omiten en la carpeta.
La ruta desde la raíz de la biblioteca no supera los 240 caracteres. Los nombres de archivo respetan
los límites de **Longest file name (Longitud máxima del nombre de archivo)** (`filename_max_characters`,
180 caracteres) y **Longest file name (bytes) (Longitud máxima del nombre de archivo en bytes)**
(`filename_max_utf8_bytes`, 255 bytes). Si el nombre está bloqueado o has marcado **Conservar la ruta y el nombre del archivo (solo etiquetas e imágenes)**, solo se acortará si la ruta es demasiado larga para conservarla (véase más abajo).

**Rutas demasiado largas para escribir.** Si la ruta de un archivo desde la raíz de la biblioteca
supera los 240 caracteres (según el recuento de Windows, en el que un emoji cuenta como dos) o
el espacio que deja disponible **Full path limit (Límite de la ruta completa)**, no se puede
escribir el archivo en su ubicación actual. **Ajustes > Etiquetas y nombres > File and folder names (Nombres de archivos y carpetas) > Paths too long to write (Rutas demasiado largas para escribir)**
(`over_long_paths`) determina qué sucede en las escrituras que conservarían esa ruta. Abarca la
reparación de géneros, Revisión y el Modo automático con **Conservar la ruta y el nombre del archivo (solo etiquetas e imágenes)**
o con el nombre de archivo bloqueado, y las herramientas Créditos, Identificadores de edición, Tramas de
comentarios, reescritura del ID de artista de Plex y Nombres de artistas.

- **Shorten the name to fit · Recommended (Acortar el nombre para que quepa · Recomendado)** (opción predeterminada).
  Durante la misma escritura se cambia el nombre según tu patrón, en la carpeta actual si el
  patrón solo cambia el nombre del archivo. El nombre se acorta entre palabras hasta que quepa
  la ruta. Solo cambian las carpetas si no basta con acortar el nombre. Si otro archivo ya tiene
  ese nombre, se le añade «(2)» al nuevo. La vista previa indica **Renamed to fit: old name → new name (Renombrado para acortar la ruta, nombre anterior → nombre nuevo)** y muestra cuántos archivos se renombran. El cambio de nombre usa la misma copia de seguridad que la escritura.
  Puedes deshacer el cambio si conservas la copia. Con la sincronización automática, Plex
  indexa la nueva ruta. Si activas las opciones de transferencia correspondientes, las entradas
  de listas de reproducción, las valoraciones, los recuentos de reproducciones, las colecciones
  y las etiquetas de Plex pueden acompañar a la canción. Consulta
  [Valoraciones y reproducciones al mover archivos](plex.md#ratings-and-plays-when-files-move).
  La etiqueta de valoración del archivo no cambia.
  Por ejemplo, `05 Lonnie Donegan & His Skiffle Group & Lonnie Donegan - Does Your Chewing Gum Lose Its
  Flavour (on the Bedpost Overnight).mp3` (242 caracteres contando las carpetas) pasa a llamarse `Lonnie Donegan
  & His Skiffle Group - Does Your Chewing Gum Lose Its Flavour (On The Bedpost Overnight).mp3`.
- **Leave it and skip the file (Dejar la ruta y omitir el archivo)**. No se escribe el archivo.
  La vista previa indica **Skipped: the path is too long (setting) (Omitido porque la ruta es demasiado larga según el ajuste)** y la tarea continúa con los demás.
- Al quitar duplicados nunca se cambia el nombre de la copia que se conserva, porque a ella
  quedan vinculadas las entradas de las listas y los datos de usuario de Plex de las copias
  retiradas. Se omite el grupo y se recomienda acortar primero el nombre.
- En **Inicio > Calidad de la biblioteca**, cuando hay archivos afectados, aparece **Rutas demasiado largas para escribir**
  en Pendiente, con el número de archivos. **Acortar nombres** procesa hasta 256 de esos archivos a la vez,
  incluso con
  **Conservar la ruta y el nombre del archivo (solo etiquetas e imágenes)**.
  `beatneat automation call library.paths.check` enumera los archivos y
  `library.rename.preview` con `over_long_only` muestra una vista previa del mismo cambio.
- Nunca se rechaza un nombre seguro que debas conservar solo porque el patrón lo escribiría
  de otra forma. Por ejemplo, `09 F__k That.mp3` conserva los dos guiones bajos. Si Windows no
  admite el nombre (por un carácter prohibido, un nombre reservado como `CON`, un punto o un
  espacio al final), se omite el archivo y se indica el motivo.

**Renombrar sin cambiar las etiquetas.** Guarda un patrón de nombres distinto de
**Conservar la ruta y el nombre del archivo (solo etiquetas e imágenes)** y elige una carpeta de
copias de seguridad. Renombrar no requiere aprobación ni modifica las etiquetas ni el audio.

1. En Revisión, selecciona hasta 256 filas y elige **Más > Rename only… (Solo cambiar el nombre…)**.
   También puedes seleccionar los archivos en Biblioteca, hacer clic con el botón derecho y elegir
   **Renombrar archivo…** o **Renombrar N archivos…**. La opción de Biblioteca funciona incluso si
   no hay propuestas para los archivos.
2. De forma predeterminada, comprueba las rutas anteriores y las nuevas y confirma. La ventana
   muestra hasta 24 cambios e indica cuántos más hay. Si has activado la aplicación inmediata de
   cambios, la aplicación de escritorio puede cambiar los nombres sin preguntarte en los casos
   habituales. El servidor, los archivos asociados, los cambios en listas de reproducción o las
   decisiones sobre cambios anteriores aún pueden requerir confirmación.

- BeatNeat omite los destinos ocupados o solicitados dos veces. Los archivos que ya siguen el
  formato no necesitan cambios. Si no se puede mover nada, **Filename unchanged (Nombre de archivo sin cambios)**
  explica el motivo.
- El cambio de nombre se registra en **Actividad > Todo el registro > Nombres de archivo**.
  Allí, **Deshacer el último cambio de nombre…** restaura todas las rutas originales tras volver
  a verificar los archivos y las copias de seguridad.
