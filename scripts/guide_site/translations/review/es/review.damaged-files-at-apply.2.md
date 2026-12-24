**Una pista.**

1. Aprueba la propuesta y elige **Aplicar**.
2. La ventana de confirmación muestra una fila **Repair first (Reparar primero)** antes de los
   cambios de etiquetas, por ejemplo *Repair: trim 1 truncated final frame (412 bytes)* (reparación de una trama final truncada mediante la eliminación de 412 bytes). Siempre
   se abre cuando hay que reparar un archivo, aunque hayas configurado **Apply confirmation (Confirmación al aplicar)** para aplicar los cambios de inmediato.
3. Cuando confirmas, la reparación se realiza en una transacción verificada independiente, con
   copia de seguridad, una nueva lectura para verificar el resultado y su propia opción Deshacer
   en Actividad. Se vuelve a comprobar la integridad del archivo y solo se escriben las etiquetas
   si supera la comprobación.

**Archivos omitidos.** En los siguientes casos, se omite el archivo, se indica el motivo y se
deja el archivo tal como estaba.

- El daño no se puede reparar, como ocurre si se interrumpe la descarga de un MP4.
- Has elegido **Skip it (Omitirlo)**.
- Falta algo necesario para la reparación, como una carpeta de copias de seguridad, espacio
  dentro de los límites de recuperación o ffmpeg para reparar la cabecera de duración, los
  archivos FLAC o los contenedores MP4.
- Al reparar un FLAC se perderían muestras que el decodificador ya descarta. Si aceptas esa
  pérdida, puedes repararlo tú desde Herramientas.
- El audio de un FLAC que habría que volver a codificar no coincide con la suma de comprobación
  guardada en él, o el archivo no tiene ninguna, así que una parte puede estar ya dañada. Escúchalo
  primero y después repáralo tú desde Herramientas.
- La reparación falla o la comprobación posterior sigue detectando daños. Primero se deshacen
  todas las reparaciones realizadas en ese archivo.

**Lotes.** Si aplicas los cambios en lote, los archivos se reparan uno a uno dentro de la misma
operación, antes de escribir las etiquetas. Puedes ver el progreso y usar **Pausar**,
**Reanudar** y **Cancelar…**.

- **Pausar** hace una pausa antes de pasar al archivo siguiente.
- **Reanudar** sigue con los archivos que ya confirmaste. Nunca confirma nada nuevo.
- **Cancelar…** te pide confirmación y detiene las reparaciones antes de pasar al archivo
  siguiente. No se escribe ninguna etiqueta. Se restaura el archivo que se estaba reparando.
  Los archivos reparados antes mantienen sus reparaciones, cada una con su opción Deshacer en
  Actividad. Vuelve a elegir Aplicar para ver una nueva vista previa.
- Si una reparación falla, se omite ese archivo y se indica el motivo. Se escriben los demás.
- El modo álbum necesita todas las pistas. Si se rechaza una sola reparación, se detiene la
  operación para todo el álbum y se deshacen todas las reparaciones. El modo álbum te muestra
  las pistas que Aplicar omitiría para que las revises una a una.

**Deshacer.** Actividad muestra el cambio de etiquetas y cada reparación por separado. Con la opción predeterminada **Copia de seguridad del archivo completo · Recomendado**, puedes deshacer solo el cambio de etiquetas o elegir **Deshacer el cambio y su reparación…** para deshacer primero el cambio de etiquetas y después cada reparación, empezando por la más reciente. Con cualquiera de las dos estrategias de copia de seguridad, BeatNeat conserva lo necesario para deshacer la reparación. Si no puedes deshacer un cambio posterior de la misma canción, tampoco podrás deshacer la reparación.

El Modo automático tiene sus propios ajustes, **Truncated final MP3 frame (Última trama MP3 truncada)**
y **Wrong duration header (Cabecera de duración incorrecta)**, y nunca repara los archivos FLAC.
Tanto Aprobar todo como la aprobación de varias filas dejan los archivos de origen dañados
pendientes de una decisión individual por fila.
