La vista previa de Aprobar todo muestra exactamente las propuestas que puede aprobar quien tiene
el control de la escritura. Si algunas cambian antes de aprobarlas, el resultado indica cuántas se
aprobaron y cuáles siguen pendientes en Revisión. El servidor registra hasta 500 aprobaciones a la
vez. Si detienes la tarea, se termina el grupo en curso y la ventana te indica cuántas aprobaciones
se guardaron. Vuelve a abrir **Aprobar todo** para las demás. La vista previa es válida durante
diez minutos en el servidor actual. Si reinicias el servidor o caduca la vista previa, abre otra.
Si se pierde la conexión, la ventana comprueba el ID de la solicitud original.

Puedes cerrar la aplicación de escritorio mientras espera una vista previa del servidor para
quitar archivos, cambiar nombres de archivo, usar el Modo automático o trabajar en Revisión.
La vista previa pendiente de respuesta se cierra con la ventana. Vuelve a abrir la herramienta
para ver una vista previa actualizada y confirmarla.

**Una confirmación.** De forma predeterminada, **Aplicar**, **Aprobar y aplicar ahora…** y
**Rename only… (Solo cambiar el nombre…)** abren la ventana **Aplicar los cambios**.
Si activas **Apply approved changes immediately (no confirmation window) (Aplicar los cambios
aprobados de inmediato sin ventana de confirmación)**, la aplicación de escritorio puede realizar
una escritura habitual sin volver a preguntarte, incluso con `Ctrl+Enter`. BeatNeat sigue pidiendo
confirmación antes de quitar un campo o cuando tienes que decidir algo, por ejemplo, si queda poco
espacio para las copias de seguridad. La [incrustación de carátulas](#embedding-artwork) tiene su
propia opción. Para quitar archivos y deshacer cambios aún tienes que confirmar. Cuando se abre
la ventana, lo primero que ves es un resumen.

1. El título indica la acción y la cantidad («Aplicar 48 cambios»), junto a la etiqueta ámbar
   **Modifica archivos**. A la derecha, **Writing should take (Duración estimada de la escritura)**
   indica cuánto debería tardar la escritura. Aparece tras cinco escrituras sin incidencias en
   esa biblioteca.
2. **Los problemas aparecen primero.** Si el archivo de una pista cambió en el disco o la aprobación
   dejó de estar vigente, esa pista se excluye y sigue en Revisión. Si ya existe el destino,
   se conserva el nombre del archivo. Aquí también se indica si queda poco espacio para las
   copias de seguridad.
3. La franja de escritura indica cuántos archivos y cambios hay y qué se va a escribir.
   BeatNeat primero hace una copia de seguridad de cada archivo y la verifica. Si no se conservan
   las copias, Actividad guarda el registro, pero no te permite deshacer los cambios en los archivos.
   La ventana cuenta las carátulas guardadas que se pueden incrustar y muestra la canción, la fuente,
   las dimensiones y el tamaño en kB de cada una.
4. Si hay dos o más archivos, verás **Changes by kind (Cambios por tipo)** (los archivos que
   reciben nuevas etiquetas, nombres, carpetas, carátulas o géneros y los que se quitan) y
   **Fields changed most (Campos con más cambios)** (los cambios por campo). Después aparecen
   **Most changes (Más cambios)** (los álbumes con más cambios, cada uno con título y artista del
   álbum, y **Artists (Artistas)** para ver los artistas) y **Needs care (Requiere atención)**
   (las listas de reproducción que se actualizan al mover archivos, cada una con su ruta, las
   carátulas que se sustituyen, los archivos que van a la Papelera de reciclaje y la actualización
   posterior de Plex si activaste la sincronización automática en Ajustes).
5. **Mostrar todos los cambios** abre una lista que reúne etiquetas y rutas. Verás la pista,
   el campo, el valor actual (tachado) y el nuevo. Un cambio de nombre aparece en una fila
   **File name (Nombre de archivo)** y un traslado en una fila **Location (Ubicación)**. Se
   muestran 50 cambios por página (puedes ajustar la cantidad en **Filas por página**). Puedes
   buscar una pista, un campo, un valor o la ruta de un archivo mientras escribes, filtrar por
   tipo (cada filtro indica cuántos cambios hay) y ordenar todos los cambios haciendo clic en una
   columna. Si dos copias de una canción tienen el mismo nombre, verás el archivo de cada una
   debajo del nombre. En un lote muy grande, los dos gráficos se contraen mientras la lista está
   abierta. Si solo hay un archivo, verás sus cambios de inmediato.
6. **Cómo se hace** despliega los pasos de la transacción. Junto al título, **Se puede deshacer**
   indica que es posible deshacer el cambio completo (en Herramientas).
7. El único botón muestra el mismo texto que el título. `Ctrl+Enter` lo activa, `Enter` nunca lo
   activa y `Esc` cancela. Mientras se cuentan los cambios de un lote grande, el botón y
   `Ctrl+Enter` quedan en espera y el pie de la ventana indica «Contando los cambios…». No se
   escribe nada antes de que puedas ver qué se va a cambiar. Si falla el recuento, se muestran
   todos los cambios página a página y entonces ya puedes usar el botón.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../images/apply-changes-midnight.png">
  <img src="../images/apply-changes-daylight.png" alt="Aplicar los cambios muestra un archivo excluido, 36 archivos con 101 cambios, dos gráficos, los álbumes más afectados y el botón de confirmación." width="900">
</picture>

Si al aplicar los cambios el archivo se renombra o se mueve, no se pide una segunda confirmación
después de la vista previa. El cambio de nombre o de ubicación figura en una fila de la misma tabla.
