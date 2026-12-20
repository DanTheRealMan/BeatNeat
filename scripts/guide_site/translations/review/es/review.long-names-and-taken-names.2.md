**Cambios solo de mayúsculas y minúsculas.** Si el nombre normalizado se distingue del actual solo
por las mayúsculas y minúsculas (por ejemplo, `artist - title.mp3` pasa a ser `Artist - Title.mp3`),
BeatNeat cambia el nombre después de escribir las etiquetas y usa un nombre temporal como paso
intermedio. Así se ve el cambio tanto en Windows como en los volúmenes SMB.

**Canciones con archivos asociados.** «Aplicar» y «Aplicar lote» muestran los cambios exactos de
ruta de las letras e imágenes asociadas antes de moverlas. Las imágenes de la carpeta pueden
acompañar a la única canción de una carpeta de álbum reconocida o a un álbum entero que vaya a
una sola carpeta en la misma vista previa de «Aplicar lote». Si algunas canciones se quedan,
la opción **Ajustes > Etiquetas y nombres > File and folder names (Nombres de archivos y carpetas) > Copy shared album images (Copiar las imágenes compartidas del álbum)**
(activada de forma predeterminada) copia las imágenes reconocidas de la carátula, la contraportada
y el disco junto a las canciones trasladadas si van a una misma carpeta para el mismo álbum.
Para comprobar que es el mismo álbum, debe coincidir el identificador de edición o deben coincidir
tanto el álbum como el artista del álbum. Las imágenes originales se quedan con las demás canciones.
Si el destino de una imagen está ocupado, BeatNeat lo rechaza y explica el motivo. Deshacer
restaura los archivos trasladados a partir de las copias de seguridad verificadas y envía
las copias verificadas a recuperación. El Modo automático utiliza su propia vista previa de rutas
confirmada.

**Archivos locales de listas de reproducción.** «Aplicar» en Revisión, «Aplicar lote» y «Renombrar»
actualizan las rutas correspondientes en los archivos M3U y M3U8 de las carpetas guardadas de la
biblioteca. La misma vista previa muestra cada línea afectada antes de que confirmes. Aplicar
mantiene las rutas relativas como relativas y las absolutas como absolutas, y conserva la
codificación, la marca de orden de bytes (BOM) y los finales de línea del archivo. En Windows,
si un archivo M3U solo contiene caracteres ASCII y el nombre nuevo requiere tildes u otros
caracteres que no sean ASCII, se usa la página de códigos ANSI del sistema. En Actividad,
«Deshacer…» restaura el audio y las listas originales a partir de las copias de seguridad
verificadas. Si han cambiado varias canciones de una misma lista, deshaz todo el lote. Si una
lista que figura en la vista previa cambia después de verla o de aplicar los cambios, revisa
el archivo modificado o actualiza la vista previa antes de volver a intentarlo.

Si «Aplicar» en Revisión, «Aplicar lote» o «Renombrar» no puede actualizar una lista de reproducción,
abre **Más** en esa misma vista previa para ver la ruta y el motivo. Para aplicar los cambios en
el audio y los demás cambios revisados en las listas de reproducción, selecciona
**Leave these playlists unchanged (Dejar estas listas de reproducción sin cambios)**. Esta decisión
solo vale para esta vista previa.

Una carpeta de la biblioteca que no se haya podido explorar durante la búsqueda nunca bloquea Aplicar.

- La vista previa indica cuántas carpetas hay en ese caso («No se pudieron buscar listas de
  reproducción en 1 carpeta de la biblioteca, así que no se comprobaron las listas que pudiera
  contener»). **Mostrar la lista** indica cada carpeta y el motivo.
- Aplicar sigue disponible y actualiza todas las listas de reproducción encontradas.
- Si una carpeta guardada de la biblioteca está dentro de otra carpeta guardada que incluye
  sus subcarpetas, no aparece en la lista. La búsqueda de la carpeta superior ya la recorre.
- Si una carpeta guardada de la biblioteca ya no existe, aparece en la lista junto con el
  siguiente paso. Quítala de **Carpetas** en la página Biblioteca. Al quitarla no se toca
  ningún archivo.
- Si una carpeta se ha movido o eliminado, el aviso indica que ya no existe. Si la unidad o el
  recurso compartido no responde, el aviso lo indica. Vuelve a intentarlo cuando esté disponible.
- Si la búsqueda en todas las carpetas (sin el índice de listas de reproducción) alcanza el límite
  de entradas de directorio, la línea indica que se detuvo antes de terminar y que no se comprobaron
  las listas de las carpetas que no llegó a explorar.
- Si activas **Apply approved changes immediately (no confirmation window) (Aplicar los cambios aprobados de inmediato sin ventana de confirmación)**,
  la presencia de una carpeta así no basta para abrir la ventana de confirmación. La línea de
  progreso de Revisión y la de Aplicar en Actividad te lo indican.
- Si una carpeta así aparece o desaparece entre la confirmación y la escritura, por ejemplo
  tras una reparación, la escritura continúa y la línea correspondiente de Actividad lo indica.
- Si una lista que aparecía en la confirmación está en una carpeta que ya no se puede explorar
  al escribir, esa lista no se modifica. Se escribe el resto y la línea de Actividad indica el
  nombre de la lista.

Sin el índice de listas de reproducción, la comprobación recorre todas las carpetas y se detiene
tras 2 millones de entradas de directorio. La búsqueda con índice no tiene ese límite global.
En ambos casos se leen hasta 8 MiB por lista y 128 MiB en total. Una vista previa permite
actualizar hasta 64 listas y 4096 entradas en una misma lista. **Más** enumera las listas o
carpetas que no se han podido comprobar o actualizar y te avisa si esa relación alcanza su propio
límite. Los archivos M3U8 requieren UTF-8 válido. Los archivos M3U en UTF-16 necesitan una marca
de orden de bytes. La vista previa señala las entradas HLS y los URI de archivo coincidentes para
que los revises a mano. También muestra las entradas UNC que podrían apuntar a una canción
seleccionada en una unidad con letra asignada.

El Modo automático muestra las canciones cuyas rutas podrían cambiar si una lista local hace
referencia a ellas o no se puede comprobar. Aplica los cambios de esas canciones en Revisión para
ver los cambios exactos en las listas. El Modo automático puede seguir aplicando etiquetas si la
ruta confirmada va a seguir siendo la misma.

**Cómo encontrar rápido las listas de reproducción.** BeatNeat guarda un índice de listas en un
archivo junto a la base de datos. Incluye las subcarpetas y las listas de cada carpeta de la
biblioteca, cuándo se modificó por última vez y las canciones a las que hace referencia cada
lista. En cada búsqueda, BeatNeat sigue estos pasos.

- Consulta todas las carpetas guardadas de la biblioteca, varias a la vez, para saber si han
  cambiado desde la última búsqueda.
- Enumera solo el contenido de las carpetas modificadas y lee solo las listas nuevas o modificadas.
- Lee únicamente las listas que pueden hacer referencia al archivo que se va a mover.

Las líneas de la vista previa siguen procediendo del contenido actual de cada lista. Si has
añadido una lista desde la última búsqueda, BeatNeat la detecta porque añadir un archivo cambia
la hora de modificación de la carpeta. Si una carpeta ha cambiado en los últimos cinco minutos,
vuelve a comprobarla por completo.

La primera búsqueda y una búsqueda a la semana enumeran todas las carpetas y leen todas las listas.
En una biblioteca de red con 25 000 carpetas tardan alrededor de un minuto. Las demás búsquedas
tardan segundos. Cuando termina un análisis, se hace ese recuento semanal y no hay que repetirlo
la próxima vez que uses Aplicar.
