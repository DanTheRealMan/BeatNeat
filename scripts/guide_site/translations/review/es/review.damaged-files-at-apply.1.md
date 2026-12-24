## Archivos dañados al aplicar los cambios

**Ajustes > Copias de seguridad y recuperación > Writes (Escrituras) > When an approved file is damaged (Cuando un archivo aprobado está dañado)** determina qué hace Aplicar si la comprobación de integridad detectó daños en un archivo aprobado. Se usa en todas las formas de escritura de Revisión. Abarca una sola pista, la aplicación en lote y el lote de la barra de Aplicar, el modo álbum, los cambios que envías al servidor de automatización desde una ventana de solo lectura y la misma operación Aplicar desde la API HTTP, MCP y la línea de comandos.

| Opción | Qué hace Aplicar |
|---|---|
| **Repair it first, then apply · Recommended (Reparar primero y luego aplicar · Recomendado)** (opción predeterminada) | Si las reparaciones de BeatNeat pueden solucionar todos los problemas detectados, la vista previa muestra cada reparación como un paso separado antes de los cambios de etiquetas. Basta una sola confirmación para ambas cosas. Aplicar repara el archivo, vuelve a comprobarlo y solo escribe las etiquetas si supera la comprobación. |
| **Skip it (Omitirlo)** | Omite todos los archivos dañados e indica el motivo. Los demás archivos se escriben como de costumbre. |

Estas son las reparaciones disponibles y los problemas que corrige cada una.

| Problema detectado | Reparación | Qué cambia |
|---|---|---|
| La última trama MP3 está incompleta | **Reparar tramas finales** | Solo se elimina la última trama incompleta (como máximo, unos 26 ms que ningún reproductor puede decodificar). Se conservan todas las tramas completas y todas las etiquetas. |
| La cabecera de un MP3 indica una duración incorrecta | **Repair duration header (Reparar cabecera de duración)** | Se corrige la cabecera, se conservan todas las tramas de audio y se comprueba que el audio decodificado sea idéntico. |
| Las tramas o los bloques de metadatos de un FLAC no superan las comprobaciones | **FLAC repair (Reparación de FLAC)** | Se corrige la cadena de metadatos o se vuelve a codificar el audio con las mismas muestras. Aplicar solo lo hace si no se pierde ninguna muestra y el audio coincide con la suma de comprobación guardada en el archivo. |
| El tamaño del contenedor de un MP4 aún incluye una pista de vídeo que se eliminó (es un aviso, no un daño, porque están todas las muestras de audio, pero el programa que escribe los MP4 rechaza el archivo) | **MP4 container repair (Reparación del contenedor MP4)** | Solo cambia ese campo de tamaño. Se conservan todas las muestras, etiquetas y carátulas y se comprueba que el audio decodificado sea idéntico. |

**Se vuelven a comprobar los resultados antiguos.** Si el resultado guardado para un archivo
procede de una versión anterior de la comprobación de integridad y la versión actual lo evalúa
de otra forma, Aplicar vuelve a comprobar el archivo en modo de solo lectura antes de decidir
según el nuevo resultado.

- Si no se puede volver a comprobar un archivo (cambió desde el análisis o la unidad no respondió),
  se omite con el aviso **Check again first (Vuelve a comprobar primero)** antes de cualquier
  reparación, sea cual sea el ajuste. Los demás archivos se escriben como de costumbre.
  Usa [Volver a comprobar archivos](tools.md#check-files-again) y vuelve a aplicar los cambios.
- Aplicar consulta el resultado una vez más después de que confirmes. Si ha cambiado entretanto,
  no se repara ni se escribe el archivo. La explicación indica que debes volver a comprobarlo o
  generar otra vista previa.

**El audio MPEG Layer II con extensión .mp3** no está dañado, pero en los archivos con esa extensión
solo se escriben etiquetas si el audio es MP3. El ajuste **Ajustes > Copias de seguridad y recuperación > Writes (Escrituras) > When an approved file is MPEG Layer II under .mp3 (Cuando un archivo aprobado contiene audio MPEG Layer II con extensión .mp3)** determina qué hace Aplicar en ese caso.

| Opción | Qué hace Aplicar |
|---|---|
| **Leave it out and name the conversion · Recommended (Omitirlo e indicar la conversión · Recomendado)** (opción predeterminada) | Omite el archivo e indica el motivo. Conviértelo tú con la conversión de MPEG Layer II (`library.mp2_in_mp3.preview` y después `.execute`) y vuelve a aplicar los cambios. |
| **Convert it first, then apply (Convertir primero y luego aplicar)** | La vista previa muestra una fila **Convert first (lossy) (Convertir primero, con pérdida)** antes de los cambios de etiquetas, por ejemplo *MPEG Layer II 160 kbps to MP3 320 kbps CBR (de MPEG Layer II a 160 kbps a MP3 con tasa constante de 320 kbps)*. Cuando confirmas, se convierte el archivo (se copian las etiquetas y la carátula y se guarda el original en la carpeta de recuperación administrada), se vuelve a comprobar y se escriben las etiquetas. |

- La opción de convertir primero solo funciona si **MPEG Layer II under .mp3 (MPEG Layer II con extensión .mp3)** está en **Convert to a real MP3 · Recommended (Convertir a un MP3 auténtico · Recomendado)**, ffmpeg dispone del codificador de MP3 (libmp3lame) y se ha configurado una carpeta de copias de seguridad. Si no se cumplen estas condiciones, se omite el archivo y se indica el motivo.
- La conversión vuelve a codificar el audio con pérdida, por lo que nunca es la opción predeterminada.
- Con la opción predeterminada **Copia de seguridad del archivo completo · Recomendado**, puedes deshacer solo el cambio de etiquetas o deshacerlo junto con la conversión. Si no puedes deshacer el cambio de etiquetas posterior, tampoco podrás deshacer la conversión.
- Aplicar nunca cambia la extensión del archivo a .mp2. Si la conversión falla, el archivo queda como estaba.
