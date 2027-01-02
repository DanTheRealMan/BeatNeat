Cada fila ofrece las acciones que corresponden.

| Acción | Qué hace |
|---|---|
| **Deshacer…** (ámbar) | Disponible para las escrituras que se pueden deshacer, como la última aplicación de cambios, un lote, una carátula incrustada, un cambio de nombre, la retirada de un duplicado a la carpeta de recuperación o la escritura de una herramienta (nombres de artistas, créditos, identificadores de ediciones, tramas de comentarios, una conversión a FLAC o una reparación de la última trama). Pide una sola confirmación, la misma que en Revisión, y restaura los archivos y las rutas exactos a partir de las copias de seguridad verificadas. |
| **Retirar la aprobación** | Si aún no has aplicado las propuestas aprobadas, vuelven a quedar pendientes de tu decisión. No se modifica ningún archivo. |
| **Reanudar análisis** | Si el análisis se interrumpió, lo reanuda a partir de las carpetas guardadas. |

Haz clic con el botón derecho en una fila que indique archivos (o pulsa `Shift+F10` o
la tecla Menú sobre la fila) para reproducir, mostrar o copiar las pistas. En Deshacer
encontrarás **Deshacer…** o **Retirar la aprobación** (consulta [Menús del botón
derecho](the-desktop-app.md#right-click-menus)).

Haz clic en la fila o en su flecha, o pulsa `Space` sobre la flecha, para ver las
pistas con su título, los datos que se sustituyeron y la carpeta a la que se movieron
o el nombre que recibieron. Debajo, **Pasos: N pasos verificados** muestra los pasos
de ese cambio y **Abrir todo el registro** lo abre completo.

La opción **Mostrar siempre los pasos**, junto a la línea de estado que hay debajo de
las filas, muestra los pasos de cada fila al abrirla.

- Si la activas, cada fila que abras mostrará enseguida sus pasos verificados. Las filas
  que ya están abiertas también los mostrarán.
- Si la desactivas (opción predeterminada), los pasos se mantienen contraídos. Los que ya
  hayas desplegado seguirán abiertos.
- BeatNeat recuerda esta elección como parte del estado de la interfaz, igual que el
  ancho de las columnas. No es un ajuste y los perfiles de ajustes no la incluyen.

Al abrir una ejecución de Nivelar el volumen o Conversión de formato, verás sus
archivos. Cada archivo cuyos cambios aún pueda deshacer la herramienta tiene su propio
botón ámbar **Deshacer en esta pista…** (nivelación) o **Deshacer en este archivo…**
(conversión).

- El botón usa la misma opción de deshacer para ese archivo que ofrece la herramienta
  en Herramientas y pide la misma confirmación, una sola vez.
- El archivo modificado pasa a la carpeta de recuperación y el original vuelve a su sitio.
- Aquí no puedes deshacer los cambios de un archivo cuyo procesamiento falló ni
  los de un álbum que la aplicación dejó a medias. BeatNeat resuelve el caso del álbum
  en el siguiente arranque. Si un archivo ha cambiado desde entonces, BeatNeat rechaza
  la operación y te explica por qué.
- Si un archivo se quedó a medias (0.9.9), se indica dónde está su original, con la ruta
  completa. Al deshacer, el original vuelve a su sitio.

**El recorte de varias canciones** ([Recortar el inicio y el final](tools.md#trim-song-starts-and-ends))
ocupa una fila, por ejemplo *Se recortaron 250 canciones*.

- **Deshacer los 250 cambios…** restaura los originales de todas las canciones. Si alguna
  cambió después, BeatNeat la deja como está e indica cuál es.
- Abre la fila para ver las canciones, cada una con su botón **Deshacer en esta canción…**.
  Tras deshacer tres recortes, la fila indica
  *Canciones recortadas: 247 de 250 · Cambios deshechos: 3*.
- Si no se ha terminado de recortar una canción, aparece primero, junto con el motivo y
  la ubicación del original en la carpeta de recuperación.
- **Buscar en la actividad** encuentra la fila por el nombre o la carpeta de cualquiera
  de las canciones.
- Si pausaste el recorte y luego lo reanudaste, verás una fila por cada parte.

**La división de un álbum** ([Dividir álbumes en canciones](tools.md#split-albums-into-songs)) ocupa una sola
fila, por ejemplo *Álbum dividido en 12 canciones*. Se deshace toda la división, nunca una sola canción. Al
deshacerla, primero vuelven el archivo grande y su hoja CUE, si la división los movió, y después las canciones
van a la carpeta de recuperación. Una canción cambiada desde entonces se queda y se indica cuál es.

Los cambios se muestran en el orden anterior → nuevo, por ejemplo *Título: "afterglow"
→ "Afterglow"; Álbum: "Old Album" → "Copper Fields"*. BeatNeat compara el título, el
artista, el álbum, el artista del álbum, la fecha, el género y el compositor escritos
con las etiquetas anteriores del archivo. El registro de escritura las conserva gracias
a la opción Historial de etiquetas, activada de forma predeterminada. La línea de cada
pista muestra tres cambios e indica cuántos más hay. Pasa el puntero por encima para
verlos todos. Si al realizar la escritura el registro aún no guardaba las etiquetas
anteriores o si la opción Historial de etiquetas estaba desactivada,
verás «etiquetas escritas».

Si quitas un archivo de la Biblioteca y lo envías a la carpeta de recuperación (como
ocurre siempre con los archivos de un recurso compartido de red), Actividad ofrece
**Deshacer…** hasta que se restaure, aunque lo hayas quitado en otra sesión.
Antes de restaurar, Deshacer muestra una vista previa y comprueba cada copia de
recuperación y la ruta original.

La fila de filtros ofrece **Todo**, **Cambios en archivos**, **Decisiones**, **Duplicados**,
**Plex**, **Herramientas** o **Análisis**. **Buscar en la actividad** conserva las filas
cuyos títulos, artistas, álbumes o carpetas contienen todas las palabras que escribas.
Actividad muestra inicialmente 250 filas por página, empezando por las más recientes.
Cada vez que pides una página, se leen las filas correspondientes y el número de
coincidencias en la actividad reciente. Usa **Filas por página** para cambiar la
cantidad. Al cambiar el filtro o la búsqueda, vuelves a la primera página.

Abre un cambio para ver los nombres de archivo, las carpetas y los valores registrados. Al elegir **Deshacer**, la pregunta muestra los cambios en sentido inverso. Para archivos antiguos sin valores guardados, indica qué archivo se recuperará. Puedes cancelar antes de que cambie nada.

La búsqueda también incluye escrituras anteriores, retiradas, carátulas y cambios de nombre. Prueba con el título anterior o nuevo, el nombre de un archivo o el de una lista. Los resultados antiguos fuera de la lista reciente son de solo lectura. Las nuevas retiradas de duplicados guardan los nombres de canciones, artistas y álbumes junto a las rutas aunque los archivos salgan de la biblioteca. Para retiradas antiguas, prueba el nombre del archivo o carpeta.

Si el registro también indica la copia conservada, puedes buscar su ruta. **Ahora en la biblioteca** muestra el título o artista que figura ahora en esa ruta. Puede cambiar tras una retirada. Solo el registro guardado de la retirada identifica los archivos afectados.

**Deshecho después** indica un cambio que se revirtió más tarde. Aunque canceles **Sincronizar con Plex**, puede que ya se hayan enviado algunos cambios. Comprueba la última respuesta antes de volver a enviar nada.

En las filas de **Sincronizar con Plex**, **Deshacer** restaura los valores verificados y
quita solo los bloqueos que añadió BeatNeat. Indica qué campos no se pudieron verificar
o cambiaron después. Si no se guardó información sobre los bloqueos, se conserva la
sincronización. Las carátulas y los elementos combinados se mantienen tal como están.

**Todo el registro** contiene las entradas más antiguas. Si abres una fila desde Inicio
o desde la barra de actividad, se muestran todos los tipos de actividad y se abre la
página de esa fila si aparece en la actividad reciente.

**Los cambios interrumpidos aparecen primero.** Si BeatNeat se detuvo en mitad de un
cambio, un aviso en la parte superior lo explica en palabras sencillas («Se interrumpió
1 cambio. Tienes que decidir cómo seguir.») e indica el nombre del archivo (hasta tres
nombres si hay varios). Estas son las opciones de recuperación.

- **Comprobar y conciliar** concilia el inventario de todos los elementos que puede
  resolver. Comprueba cada archivo y registra que el cambio se completó o que el
  original nunca llegó a sustituirse. Nunca escribe en archivos multimedia.
- **Comprobar y resolver** muestra el estado actual de cada archivo afectado y te permite resolver lo que BeatNeat no puede demostrar (consulta [Comprobar y resolver](#check-and-resolve)).
- **Abrir en Revisión** abre los archivos afectados en Revisión para que vuelvas a decidir.
- **Detalles** abre la lista de recuperación (consulta [Recuperación](#recovery-attention)).

El botón **Actividad** de la barra de actividad, **Ver** y **Toda la actividad** en Inicio
y **Ver** en el aviso de finalización abren Actividad en la fila correspondiente.
Los clientes de automatización leen las mismas filas con `history.activity` y las pistas
y los pasos de una fila con `history.activity.detail` (consulta [Actividad para clientes
de automatización](automation-server.md#activity-for-automation-clients)).
