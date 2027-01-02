# BeatNeat en español · Parte 2

[Instrucciones e índice de todas las partes](es.md)

BeatNeat sustituye los marcadores como `{count}` por valores. Los números que preceden a las variantes indican cuándo aparece cada forma.

## 1. Avisos y confirmaciones (1603)

### Lee primero · riesgo de perder datos (692)

#### Herramientas

| N.º | Inglés | Borrador en español |
| ---: | --- | --- |
| 190 | Look for cleaner copies of the selected damaged MP3 and FLAC files in the mirror folders and take their audio under the files' own tags (asks first). | Busca mejores copias de los MP3 y FLAC dañados que seleccionaste en las carpetas espejo y utiliza su audio tras pedir confirmación. Se conservan las etiquetas originales. |
| 196 | Plex did not return the new playlist identity. Check its name in Plex. | Plex no devolvió el identificador de la nueva lista. Comprueba su nombre en Plex. |
| 198 | 1 · Leave out {n} matching track beyond the preview.<br>2 · Leave out {n} matching tracks beyond the preview.<br>1 000 000 · Leave out {n} matching tracks beyond the preview. | 1 · Omitir {n} pista coincidente fuera de la vista previa.<br>2 · Omitir {n} pistas coincidentes fuera de la vista previa.<br>1 000 000 · Omitir {n} pistas coincidentes fuera de la vista previa. |
| 199 | Remove {name} from your saved recipes? | ¿Quitar «{name}» de tus recetas guardadas? |
| 200 | This sync can merge parts of a split album in Plex. For Various Artists albums it can also merge empty album entries left after tracks move. Plex has no automatic Undo for these merges. | La sincronización puede unir las partes de un álbum dividido en Plex. En los álbumes de «Various Artists» también puede fusionar las entradas de álbum que queden vacías al mover canciones. Plex no puede deshacer estas fusiones automáticamente. |
| 201 | End after the active bounded Plex request. Requests already accepted by Plex cannot be recalled. | Termina tras la solicitud de Plex en curso, que tiene un límite de tiempo. Las solicitudes ya aceptadas por Plex no se pueden retirar. |
| 203 | BeatNeat backs up each file and verifies the copy first. Undo needs the saved backup. | BeatNeat crea y verifica primero una copia de seguridad de cada archivo. Para deshacer el cambio, necesitas conservar la copia. |
| 205 | Also remove the identifiers of files whose former release nothing names (the Unverified rows become selectable). | Retira también los identificadores de archivos cuya edición anterior no consta. Podrás seleccionar las filas sin verificar. |
| 206 | Plex indexes a renamed file as a new item. Its playlist entries are carried to the new name, and its Plex stars, play count, collections and labels are given to the new item once Plex indexes it, unless Ratings and plays is set to leave them to Plex (then the stars and plays stay only when Plex matches it to the same track again). The file's own rating and play-count tags stay in the file. | Plex indexa cada archivo renombrado como un elemento nuevo. Las listas se actualizan con el nuevo nombre. Tras la indexación se transfieren las estrellas, el número de reproducciones, las colecciones y las etiquetas de Plex. Si dejas las valoraciones y reproducciones a cargo de Plex, las estrellas y reproducciones solo se conservan si Plex vuelve a identificar la misma canción. Las etiquetas de valoración y reproducciones del archivo se mantienen. |
| 207 | Each file keeps its path. BeatNeat backs it up and verifies the copy first. Undo needs the saved backup. | Cada archivo conserva su ruta. BeatNeat crea y verifica primero una copia de seguridad. Para deshacer el cambio, necesitas conservar la copia. |
| 208 | Synchronize Plex for the written files, then merge emptied duplicate artists. | Sincronizar Plex para los archivos modificados y fusionar los artistas duplicados que hayan quedado vacíos. |
| 209 | After the write, synchronize Plex for the written files and merge the emptied duplicate Plex artists into the one spelling. A Plex merge has no automatic Undo. | Después de escribir, sincroniza los archivos modificados con Plex y fusiona los artistas duplicados que quedaron vacíos bajo el nombre elegido. La fusión en Plex no se puede deshacer automáticamente. |
| 210 | If Plex is enabled, BeatNeat updates it. Artists merged in Plex stay merged. | Si Plex está activado, BeatNeat lo actualiza. Los artistas fusionados en Plex siguen unidos. |
| 211 | Every file of this {operation} goes back to its verified backup from before the write: tags and paths as they were. | Se restaura cada archivo de esta operación ({operation}) desde su copia verificada anterior a la escritura, con las etiquetas y rutas originales. |
| 212 | Check each file is exactly as the write left it; a file changed since is refused. | Comprobar que cada archivo sigue igual que tras la escritura. Se rechaza todo archivo modificado desde entonces. |
| 213 | Back up each local playlist and write its new lines. | Hacer una copia de cada lista local y escribir sus nuevas líneas. |
| 214 | A full-file backup is kept, so each repair can be undone. | Se conserva una copia de seguridad del archivo completo para que puedas deshacer cada reparación. |
| 215 | The repair keeps the trimmed bytes for Undo. | Se conservan los bytes recortados para que puedas deshacer la reparación. |
| 216 | The repair is one confirmed batch of verified writes: it can't pause or be cancelled part-way, and Undo reverses it. | La reparación se realiza en un solo lote confirmado de escrituras verificadas. No puedes pausarla ni cancelarla a medias. Después puedes deshacerla. |
| 217 |  · cleanup waiting for {count}: both copies of the original are kept |  · limpiezas pendientes: {count}. Se conservan las dos copias del original |
| 218 | Each file's repair is one step with a backup and a check of the new file: it can't pause or be cancelled part-way, and Undo in Activity takes it back. | La reparación de cada archivo es un solo paso, con una copia de seguridad y una comprobación del archivo nuevo: no se puede pausar ni cancelar a medias. Puedes deshacerla en Actividad. |
| 219 | 1 · The incomplete final MP3 frame of {n} file is trimmed: at most about 26 ms that cannot be decoded. Every complete frame and the tags stay byte for byte. {undo}<br>2 · The incomplete final MP3 frame of {n} files is trimmed: at most about 26 ms that cannot be decoded. Every complete frame and the tags stay byte for byte. {undo}<br>1 000 000 · The incomplete final MP3 frame of {n} files is trimmed: at most about 26 ms that cannot be decoded. Every complete frame and the tags stay byte for byte. {undo} | 1 · Se recorta la última trama MP3 incompleta de {n} archivo, como máximo unos 26 ms que no se pueden decodificar. Todas las tramas completas y las etiquetas se conservan byte por byte. {undo}<br>2 · Se recorta la última trama MP3 incompleta de {n} archivos, como máximo unos 26 ms por archivo que no se pueden decodificar. Todas las tramas completas y las etiquetas se conservan byte por byte. {undo}<br>1 000 000 · Se recorta la última trama MP3 incompleta de {n} archivos, como máximo unos 26 ms por archivo que no se pueden decodificar. Todas las tramas completas y las etiquetas se conservan byte por byte. {undo} |
| 220 | Back up each file and verify the copy. | Crear una copia de seguridad de cada archivo y verificarla. |
| 234 | Another copy is in your library: {name}. It is shorter at this place, and BeatNeat can't tell which of the two is complete. Compare them before you trim. | Hay otra copia en tu biblioteca: {name}. Es más corta en este punto y BeatNeat no puede determinar cuál está completa. Compara las dos antes de recortar. |
| 235 | Near silence, with faint noise in it. Listen before you trim. | Casi en silencio, con un ruido leve. Escucha antes de recortar. |
| 236 | {side}: {seconds} s removed, maybe of the next song | {side}: se quitan {seconds} s, quizá de la canción siguiente |
| 237 | {side}: {seconds} s removed, maybe of the previous song | {side}: se quitan {seconds} s, quizá de la canción anterior |
| 238 | BeatNeat cannot tell for certain. Listen and decide. | BeatNeat no puede determinarlo con certeza. Escucha y decide. |
| 240 | Restore the verified backup for the last written track or album? | ¿Restaurar la copia de seguridad verificada de la última pista o álbum que se modificó? |
| 241 | 1 · Write the displayed tag changes for {n} file? A verified backup of the file is kept.<br>2 · Write the displayed tag changes for {n} files? A verified backup is kept for each file.<br>1 000 000 · Write the displayed tag changes for {n} files? A verified backup is kept for each file. | 1 · ¿Escribir los cambios de etiquetas que ves en {n} archivo? Se conservará una copia de seguridad verificada.<br>2 · ¿Escribir los cambios de etiquetas que ves en {n} archivos? Se conservará una copia de seguridad verificada de cada archivo.<br>1 000 000 · ¿Escribir los cambios de etiquetas que ves en {n} archivos? Se conservará una copia de seguridad verificada de cada archivo. |
| 242 | Keep a verified copy of each original. | Conservar una copia verificada de cada original. |
| 244 | Apply previewed audio leveling? | ¿Aplicar la nivelación de volumen de la vista previa? |
| 245 | The original is kept in the recovery folder for Undo. | El original se conserva en la carpeta de recuperación para poder deshacer el cambio. |
| 246 | This lossy re-encode loses audio quality. | Esta recodificación con pérdida reduce la calidad del audio. |
| 247 | Apply gain to decoded audio. Re-encoding a lossy file can reduce quality. | Aplica la ganancia al audio decodificado. Volver a codificar un archivo con pérdida puede reducir la calidad. |
| 248 | Remove the old playback tags to keep players from applying the old gain. | Eliminar las etiquetas de reproducción antiguas para que los reproductores no apliquen la ganancia anterior. |
| 251 | 1 · {n} file gets the audio of a backup copy that is the same recording and decodes with fewer errors; each file keeps its own tags and cover. The backup copies are only read.<br>2 · {n} files get the audio of a backup copy that is the same recording and decodes with fewer errors; each file keeps its own tags and cover. The backup copies are only read.<br>1 000 000 · {n} files get the audio of a backup copy that is the same recording and decodes with fewer errors; each file keeps its own tags and cover. The backup copies are only read. | 1 · {n} archivo recibe el audio de una copia de seguridad de la misma grabación con menos errores de decodificación. Conserva sus etiquetas y su carátula. Las copias de seguridad solo se leen.<br>2 · {n} archivos reciben el audio de copias de seguridad de las mismas grabaciones con menos errores de decodificación. Cada archivo conserva sus etiquetas y su carátula. Las copias de seguridad solo se leen.<br>1 000 000 · {n} archivos reciben el audio de copias de seguridad de las mismas grabaciones con menos errores de decodificación. Cada archivo conserva sus etiquetas y su carátula. Las copias de seguridad solo se leen. |
| 252 | audio samples lie past the end of the file: the copy is cut short and its audio is lost | hay muestras de audio más allá del final del archivo. La copia está truncada y se ha perdido esa parte del audio |
| 253 | the damaged frames may contain sound. Use a complete copy | las tramas dañadas podrían contener sonido. Usa una copia completa |
| 254 | the backup copy is another recording | la copia de seguridad contiene otra grabación |
| 255 | 1 · encoded again · {n} sample lost<br>2 · encoded again · {n} samples lost<br>1 000 000 · encoded again · {n} samples lost | 1 · nueva codificación · {n} muestra perdida<br>2 · nueva codificación · {n} muestras perdidas<br>1 000 000 · nueva codificación · {n} muestras perdidas |
| 256 | its gapless information would change | cambiarían los datos de reproducción continua |
| 257 | removing the first frame could change what you hear | eliminar la primera trama podría cambiar lo que oyes |
| 258 | May be missing audio. Choose this file in Tools &gt; Audio files &gt; Repair MP3 duration headers to review the proposed changes. | Puede faltar audio. Elige este archivo en Herramientas &gt; Archivos de audio &gt; Reparar cabeceras de duración MP3 para revisar los cambios propuestos. |
| 259 | its header describes a longer file: it may be cut short | la cabecera indica un archivo más largo. Puede faltar el final |
| 260 | audio appears to be missing. Replace this file with a complete copy | parece que falta audio. Sustituye el archivo por una copia completa |
| 261 | Remove only the listed unplayed first frames or zero bytes and make any listed header and checksum changes. Both files must decode to identical audio. | Eliminar solo las primeras tramas que no se reproducen o los bytes nulos indicados y aplicar los cambios de cabeceras y sumas de comprobación indicados. Ambos archivos deben producir audio idéntico al decodificarlos. |
| 262 | no backup folder is set (Settings &gt; Backups and recovery) | no hay carpeta de copias de seguridad configurada (Ajustes &gt; Copias de seguridad y recuperación) |
| 263 | 1 ·  {n} repair is not finished. Activity gives the reason and the place of the original's copy in the backup folder.<br>2 ·  {n} repairs are not finished. Activity gives the reason and the place of the original's copy in the backup folder.<br>1 000 000 ·  {n} repairs are not finished. Activity gives the reason and the place of the original's copy in the backup folder. | 1 ·  Queda {n} reparación sin terminar. En Actividad puedes consultar el motivo y la ubicación de la copia del original en la carpeta de copias de seguridad.<br>2 ·  Quedan {n} reparaciones sin terminar. En Actividad puedes consultar el motivo y la ubicación de la copia del original en la carpeta de copias de seguridad.<br>1 000 000 ·  Quedan {n} reparaciones sin terminar. En Actividad puedes consultar el motivo y la ubicación de la copia del original en la carpeta de copias de seguridad. |
| 264 | Move the original to the recovery folder and verify it, then give the repaired file its name. | Mover el original a la carpeta de recuperación, verificarlo y después dar su nombre al archivo reparado. |
| 265 | Remove the unplayed first frame and add {header}. | Quitar la primera trama que no se reproduce y añadir {header}. |
| 266 | Replace with {header} and a new seek table. The VBRI fields are removed. | Sustituir por {header} y una nueva tabla de búsqueda. Se eliminan los campos VBRI. |
| 267 | Every file verified; the originals are in the recovery folder and Undo is in Activity. | Se verificaron todos los archivos. Los originales están en la carpeta de recuperación y puedes deshacer la reparación en Actividad. |
| 268 | its header describes a shorter file: listen to it first | la cabecera indica un archivo más corto. Escúchalo primero |
| 269 | May be missing audio.  | Puede faltar audio.  |
| 270 | Remove the zero bytes. This cannot restore missing audio. | Eliminar los bytes nulos. Esto no permite recuperar el audio que falta. |
| 272 | Back up each original. | Crear una copia de seguridad de cada original. |
| 278 | Apply these BPM and key tags? | ¿Aplicar estas etiquetas de BPM y tonalidad? |
| 281 | Keep the original in the backup folder. | Guardar el original en la carpeta de copias de seguridad. |
| 282 | 1 · Trim {n} song?<br>2 · Trim {n} songs?<br>1 000 000 · Trim {n} songs? | 1 · ¿Recortar {n} canción?<br>2 · ¿Recortar {n} canciones?<br>1 000 000 · ¿Recortar {n} canciones? |
| 283 | {seconds} seconds are cut off in all.  | En total se quitan {seconds} segundos.  |
| 285 | 1 · {n} of them are Check it yourself: listen before you trim.<br>2 · {n} of them are Check it yourself: listen before you trim.<br>1 000 000 · {n} of them are Check it yourself: listen before you trim. | 1 · {n} canciones llevan la indicación «Compruébalo». Escúchalas antes de recortarlas.<br>2 · {n} canciones llevan la indicación «Compruébalo». Escúchalas antes de recortarlas.<br>1 000 000 · {n} canciones llevan la indicación «Compruébalo». Escúchalas antes de recortarlas. |
| 286 | One of them is Check it yourself: listen before you trim. | Una canción lleva la indicación «Compruébalo». Escúchala antes de recortarla. |
| 287 | Undo puts the original files back. | Al deshacer se restauran los archivos originales. |
| 288 | removed, and {seconds} s of it may be this song's own end | se quita, pero {seconds} s podrían pertenecer al final de esta canción |
| 289 | removed, and {seconds} s of it may be this song's own start | se quita, pero {seconds} s podrían pertenecer al inicio de esta canción |
| 290 | Put the copy in its place, under the same name. | Poner la copia en lugar del original con el mismo nombre. |
| 291 | The songs of the last trim get their original files back. | Se recuperarán los archivos originales de las canciones del último recorte. |
| 292 | Undo this trim? | ¿Deshacer este recorte? |
| 302 | Images sent to the Windows Recycle Bin are restored there. | Las imágenes enviadas a la Papelera de reciclaje de Windows se restauran desde allí. |
| 304 | Undo also reverses companion images this cover write added. | Al deshacer también se retiran las imágenes adicionales que se añadieron al escribir esta carátula. |
| 305 | 1 · Move the shared images of {n} mixed-album folder to the destinations below.<br>2 · Move the shared images of {n} mixed-album folders to the destinations below.<br>1 000 000 · Move the shared images of {n} mixed-album folders to the destinations below. | 1 · Mover las imágenes compartidas de {n} carpeta con varios álbumes a los destinos indicados abajo.<br>2 · Mover las imágenes compartidas de {n} carpetas con varios álbumes a los destinos indicados abajo.<br>1 000 000 · Mover las imágenes compartidas de {n} carpetas con varios álbumes a los destinos indicados abajo. |
| 306 | Upload {covers} and refresh {albums}. | Subir {covers} y actualizar {albums}. |
| 307 | Restore the verified original files from recovery. | Restaurar los archivos originales verificados desde la carpeta de recuperación. |
| 308 | Use Undo for images in the recovery folder. Restore Recycle Bin items in Windows. | Usa Deshacer para las imágenes de la carpeta de recuperación. Restaura en Windows los elementos de la Papelera de reciclaje. |
| 309 | Every track is backed up and its cover is verified after writing. | Se guarda una copia de seguridad de cada canción y se verifica la carátula después de escribirla. |
| 310 | Undo restores the backed-up covers and removes images this write created. | Al deshacer se restauran las carátulas guardadas y se retiran las imágenes creadas al escribir. |
| 312 | Backup space: {warning} | Espacio para copias de seguridad: {warning} |
| 313 | The old pictures are not kept. These cover writes cannot be undone. | No se conservan las imágenes anteriores. Estas escrituras de carátula no se pueden deshacer. |
| 314 | Undo can restore {retained} of {total} tracks. The other original pictures are not kept. | Canciones que puedes restaurar al deshacer: {retained} de {total}. Las demás imágenes originales no se conservan. |
| 315 | Restore each file from its verified backup and verify it. | Restaurar cada archivo desde su copia de seguridad verificada y comprobarlo. |
| 316 | 1 · The {n} file this cover write changed is restored from its verified backup.<br>2 · The {n} files this cover write changed are restored from their verified backups.<br>1 000 000 · The {n} files this cover write changed are restored from their verified backups. | 1 · El archivo modificado por esta escritura de carátula ({n}) se restaura desde su copia de seguridad verificada.<br>2 · Los {n} archivos modificados por esta escritura de carátula se restauran desde sus copias de seguridad verificadas.<br>1 000 000 · Los {n} archivos modificados por esta escritura de carátula se restauran desde sus copias de seguridad verificadas. |
| 318 | 1 · The front cover is written into {n} file. Each file is backed up and verified first.<br>2 · The front cover is written into {n} files. Each file is backed up and verified first.<br>1 000 000 · The front cover is written into {n} files. Each file is backed up and verified first. | 1 · La carátula frontal se escribe en {n} archivo. Antes se hace una copia de seguridad del archivo y se verifica.<br>2 · La carátula frontal se escribe en {n} archivos. Antes se hace una copia de seguridad de cada archivo y se verifica.<br>1 000 000 · La carátula frontal se escribe en {n} archivos. Antes se hace una copia de seguridad de cada archivo y se verifica. |
| 319 | Trim the incomplete final MP3 frame before writing the cover. Undo restores both changes. | Recortar la última trama MP3 incompleta antes de escribir la carátula. Al deshacer se revierten ambos cambios. |
| 320 | Use the next chosen cover for every album in this audited selection. | Usa la próxima carátula que elijas para todos los álbumes de esta selección revisada. |
| 321 | Files already written stay written. If their backups are kept, Undo can still put them back. | Los archivos ya escritos conservan los cambios. Si se guardan sus copias de seguridad, aún puedes deshacerlos. |
| 324 | If the cover is made smaller, keep a full-size picture in the album folder. | Si la carátula se reduce, se conserva una imagen a tamaño completo en la carpeta del álbum. |
| 325 | The chosen picture replaces the current front cover. | La imagen elegida sustituye a la carátula frontal actual. |
| 326 | Each checked track gets the cover reviewed for its album. Every write is verified. | Cada canción marcada recibe la carátula revisada para su álbum. Se verifica cada escritura. |
| 327 |  The incomplete final frame is trimmed first. Undo restores it. |  Primero se recorta la última trama incompleta. Al deshacer se restaura. |
| 330 | Cancelled with {n} left. Files already written stay written. | Operación cancelada. Pistas pendientes: {n}. Se conservan los cambios guardados. |
| 331 | Cancelling after the batch being written. Files already written stay written. | Se cancelará tras el lote actual. Se conservan los cambios guardados. |
| 332 | The recovery folder cannot hold the next batch's backups. | No hay espacio en la carpeta de recuperación para las copias de seguridad del siguiente lote. |
| 334 | They do not fit: the repair stops at the first batch that cannot be held. | No hay espacio suficiente. La corrección se detendrá antes del primer lote cuya copia de seguridad no quepa. |
| 335 | Only the genre changes, and the name of a track whose path is too long; every other tag and the audio stay. | Solo cambian el género y el nombre de los archivos con una ruta demasiado larga. Las demás etiquetas y el audio no cambian. |
| 336 | Pause after the batch being written: what was written stays, and Continue repairs the rest with the same confirmation. | Pausa después del lote actual. Se conservan los cambios guardados. «Continuar» corrige el resto con la misma confirmación. |
| 337 | 1 · {n} track is renamed to fit: its path is too long to keep.<br>2 · {n} tracks are renamed to fit: their paths are too long to keep.<br>1 000 000 · {n} tracks are renamed to fit: their paths are too long to keep. | 1 · Se cambiará el nombre de {n} pista porque su ruta es demasiado larga.<br>2 · Se cambiará el nombre de {n} pistas porque sus rutas son demasiado largas.<br>1 000 000 · Se cambiará el nombre de {n} pistas porque sus rutas son demasiado largas. |
| 338 | You can undo a batch in Activity while its verified backups are kept. | Puedes deshacer un lote desde Actividad mientras se conserven sus copias de seguridad verificadas. |
| 339 | You can undo a batch in Activity while its verified backups are kept. | Puedes deshacer un lote desde Actividad mientras se conserven sus copias de seguridad verificadas. |
| 340 | Restore this batch from its verified backups. | Restaura este lote desde sus copias de seguridad verificadas. |
| 341 | Back up each file and check the copy. Write and verify the genre, then record the change. | Crea una copia de seguridad de cada archivo y compruébala. Escribe y verifica el género y registra el cambio. |
| 343 | Rebuild the playlist in the new order and read it back. | Reconstruir la lista en el orden nuevo y volver a leerla. |
| 344 | Each removed copy's place goes to the kept copy at the same position; where the playlist holds the kept copy already, the place goes. Smartlists and media files are not touched. | La copia conservada sustituye a cada copia eliminada en la misma posición. Si la lista ya contiene la copia conservada, se quita la entrada anterior. Las Smartlists y los archivos multimedia no cambian. |
| 345 | Each repaired playlist gets back exactly the order it had just before the change. A playlist changed in JRiver since is left alone. | Cada lista reparada recupera exactamente el orden que tenía justo antes del cambio. Las listas modificadas desde entonces en JRiver se dejan como están. |
| 346 | Rebuild it in its saved order and read it back. | Reconstruirla en su orden guardado y volver a leerla. |
| 347 | Put each removed copy whose places all moved back on JRiver's waiting changes, so its old entry can go in that separate step (only under Remove). | Volver a poner en los cambios pendientes de JRiver cada copia eliminada cuyas posiciones se hayan reasignado por completo. Su entrada anterior se podrá quitar en ese paso aparte (solo en Eliminar). |
| 348 | Replace the existing shared cover | Sustituir la carátula compartida existente |
| 350 | Check each source and folder again. Back up any replaced picture. | Volver a comprobar cada origen y carpeta. Hacer una copia de seguridad de cada imagen antes de sustituirla. |
| 351 | Move the new picture to the recovery folder. | Mover la imagen nueva a la carpeta de recuperación. |
| 352 | Replace this folder's shared picture with the saved album cover. | Sustituir la imagen compartida de esta carpeta por la carátula guardada del álbum. |
| 353 | Restore the original picture from its verified backup. | Restaurar la imagen original desde la copia de seguridad verificada. |
| 354 | The pictures keep their own Undo in Activity. Kodi scans have no Undo. | Puedes seguir deshaciendo el guardado de las imágenes en Actividad. Los análisis de Kodi no se pueden deshacer. |
| 355 | Verify the backups and refuse any playlist changed since the repair. | Verificar las copias de seguridad y rechazar las listas modificadas desde la reparación. |
| 356 | Put back the original bytes of the playlists in this repair. | Restaurar los bytes originales de las listas de esta reparación. |
| 357 | Check the exact playlists again, keep verified backups, then replace them. | Volver a comprobar las listas exactas, conservar copias de seguridad verificadas y sustituir las listas. |
| 358 | Removed as a duplicate, but the copy it kept is not in the Library | Se eliminó como duplicado. La copia conservada no está en la Biblioteca. |
| 359 | Removed as a duplicate without a recorded kept copy | Se eliminó como duplicado sin constancia de una copia conservada |
| 360 | The Bulk Apply that wrote it was interrupted. Use Check and resolve in Activity first. | La aplicación por lotes que lo escribió se interrumpió. Usa primero «Comprobar y resolver» en Actividad. |
| 361 | Undo the carries its removal made (playlist entries, ratings) where all copies are back. | Cuando se hayan recuperado todas las copias, deshacer los traspasos de entradas de listas y valoraciones realizados al eliminar. |
| 362 | Check each recovery copy against its removal's record and that its path is free. | Comprobar cada copia de recuperación con su registro de eliminación y verificar que la ruta esté libre. |
| 363 | 1 · {n} file of the same albums come back with them (Recovery: restore whole albums).<br>2 · {n} files of the same albums come back with them (Recovery: restore whole albums).<br>1 000 000 · {n} files of the same albums come back with them (Recovery: restore whole albums). | 1 · La recuperación de álbumes completos incluye también {n} archivo de los mismos álbumes.<br>2 · La recuperación de álbumes completos incluye también {n} archivos de los mismos álbumes.<br>1 000 000 · La recuperación de álbumes completos incluye también {n} archivos de los mismos álbumes. |
| 364 | 1 · {n} file comes back from the recovery folder to the place it was removed from. BeatNeat checks that it is the same file, and never writes over another one.<br>2 · {n} files come back from the recovery folder to the places they were removed from. BeatNeat checks that they are the same files, and never writes over another one.<br>1 000 000 · {n} files come back from the recovery folder to the places they were removed from. BeatNeat checks that they are the same files, and never writes over another one. | 1 · {n} archivo vuelve de la carpeta de recuperación al lugar del que se quitó. BeatNeat comprueba que es el mismo archivo y nunca escribe encima de otro.<br>2 · {n} archivos vuelven de la carpeta de recuperación a los lugares de los que se quitaron. BeatNeat comprueba que son los mismos archivos y nunca escribe encima de otro.<br>1 000 000 · {n} de archivos vuelven de la carpeta de recuperación a los lugares de los que se quitaron. BeatNeat comprueba que son los mismos archivos y nunca escribe encima de otro. |
| 365 | Save any existing sidecar to verified recovery before replacing it. | Guardar y verificar una copia de recuperación del archivo NFO existente antes de sustituirlo. |
| 366 | Replace this sidecar after saving its existing bytes to verified recovery. | Sustituir este archivo NFO tras guardar y verificar sus bytes actuales en la carpeta de recuperación. |
| 367 | Review the fields. Replacing the existing file keeps its verified bytes for Undo. | Revisa los campos. Al sustituir el archivo existente se conservarán los bytes verificados para poder deshacer el cambio. |
| 368 | The saved sidecar changed. Check its entry again before undoing it. | El archivo NFO guardado ha cambiado. Revisa su entrada de nuevo antes de deshacer la escritura. |
| 369 | merge into {key} | fusionar con {key} |
| 370 | 1 · keep; merge {n} duplicate into it<br>2 · keep; merge {n} duplicates into it<br>1 000 000 · keep; merge {n} duplicates into it | 1 · conservar y fusionar aquí {n} duplicado<br>2 · conservar y fusionar aquí {n} duplicados<br>1 000 000 · conservar y fusionar aquí {n} duplicados |
| 371 | Merge the duplicate albums into the primary album in Plex. | Fusionar los álbumes duplicados con el álbum principal de Plex. |
| 372 | {duplicates} of {groups} join their primary albums in Plex ({tracks}). Tracks keep their play counts, ratings and playlist entries; the duplicate albums' own ratings and edits are not carried over. | Se fusionarán los duplicados con los álbumes principales en Plex ({duplicates} de {groups}, {tracks}). Las canciones conservarán sus recuentos de reproducción, valoraciones y entradas en las listas. Las valoraciones y los cambios de los álbumes duplicados no se conservarán. |
| 374 | Merge the duplicate items into the primary item, then set its title where planned. | Fusionar las entradas duplicadas con la principal y establecer su título si está previsto. |
| 375 | The tool can't undo a merge of Plex artists: Plex doesn't bring back a merged item. Split Apart in Plex Web makes new items. BeatNeat keeps the names and Plex IDs of every merged item, for a repair by hand. | La herramienta no puede deshacer una fusión de artistas de Plex: Plex no recupera una ficha fusionada. La opción Separar de Plex Web crea fichas nuevas. BeatNeat guarda los nombres y los ID de Plex de todas las fichas fusionadas, por si quieres repararlo a mano. |
| 376 | Items merged: {items} · tracks kept: {tracks} · titles set: {titles}. Only Plex changes: tracks keep their play counts, ratings and playlist entries. | Entradas fusionadas: {items} · canciones conservadas: {tracks} · títulos establecidos: {titles}. Solo cambia Plex. Las canciones conservan sus recuentos de reproducción, valoraciones y entradas en las listas. |
| 377 | A Plex merge has no automatic Undo. | Las fusiones de Plex no se pueden deshacer automáticamente. |
| 378 | Undo puts the earlier title, sort title and locks back. When a repair removed the match with an artist, Undo matches the item to that artist again. An item whose title changed since then needs a look first. Tracks that moved to another artist stay where their tags place them. | «Deshacer» restaura el título, el título de ordenación y los bloqueos anteriores. Si una reparación quitó la coincidencia con un artista, «Deshacer» vuelve a asociar la ficha a ese artista. Una ficha cuyo título cambió desde entonces se debe revisar antes. Las canciones que pasaron a otro artista se quedan donde las sitúan sus etiquetas. |
| 379 | Every item of this repair gets its previous title, lock and agent match back. Re-filed tracks stay where their tags file them. | Cada entrada reparada recupera el título, el bloqueo y la coincidencia del agente anteriores. Las canciones reclasificadas se quedan donde indican sus etiquetas. |
| 383 | The files already written stay written. Check Activity for available Undo actions. | Se conservan los cambios guardados. Consulta Actividad para ver qué cambios puedes deshacer. |
| 384 | The files already written stay written. | Los archivos ya escritos conservan los cambios. |
| 385 | No more files are written. {note} | No se escribirán más archivos. {note} |
| 386 | Files already written stay written. Check Activity for available Undo actions. | Se conservan los cambios guardados. Consulta Actividad para ver qué cambios puedes deshacer. |
| 387 | Tools that change files use these five steps. Apply stays off until a preview has run. File Undo needs a kept backup. | Las herramientas que modifican archivos siguen estos cinco pasos. «Aplicar» se habilita tras la vista previa. Para deshacer un cambio en un archivo, necesitas conservar su copia de seguridad. |
| 388 | Plex keeps one album per folder, so the same album in several folders, or with tags that disagree, shows several times under one artist. This tool lists each group with its cause and merges the groups that can be consolidated into their primary album in Plex. Different releases, artists or editions stay separate; media files never change, and a Plex merge has no automatic Undo. | Plex guarda un álbum por carpeta. Si el mismo álbum ocupa varias carpetas o las etiquetas difieren, puede aparecer varias veces bajo un artista. Esta herramienta explica la causa y fusiona los grupos compatibles con su álbum principal en Plex. Los artistas y ediciones diferentes se mantienen separados. Los archivos no cambian. La fusión en Plex no se puede deshacer automáticamente. |
| 389 | Clean Kodi's library of songs whose files are gone. Refresh cached covers for a replacement. For a new picture, Kodi must scan the folder. | Quita de la biblioteca de Kodi las canciones cuyos archivos ya no existen. Actualiza las carátulas en caché tras una sustitución. Para una imagen nueva, Kodi debe analizar la carpeta. |
| 390 | Clean removes songs whose files are gone. Refresh cached covers for a replacement. For a new picture, Kodi must scan the folder. | La limpieza quita las canciones cuyos archivos ya no existen. Actualiza las carátulas en caché tras una sustitución. Para una imagen nueva, Kodi debe analizar la carpeta. |
| 391 | Merge the checked duplicate items of an artist into its primary item: verified by reading Plex again, with no automatic Undo. It plans first and asks before Plex changes; media files never change. | Fusiona las fichas duplicadas marcadas con la principal del artista. Verás una vista previa y tendrás que confirmar antes de cambiar Plex. Luego se vuelve a consultar Plex para verificar el resultado. No hay una opción automática para deshacer. Los archivos se mantienen intactos. |
| 1662 | 1 · Use the present version of {n} saved file from this filter?<br>2 · Use the present versions of {n} saved files from this filter?<br>1 000 000 · Use the present versions of {n} saved files from this filter? | 1 · ¿Usar la versión actual de {n} archivo guardado de este filtro?<br>2 · ¿Usar las versiones actuales de {n} archivos guardados de este filtro?<br>1 000 000 · ¿Usar las versiones actuales de {n} archivos guardados de este filtro? |
| 1665 | 1 · Give up the earlier record for {n} selected file?<br>2 · Give up the earlier records for {n} selected files?<br>1 000 000 · Give up the earlier records for {n} selected files? | 1 · ¿Descartar el registro anterior de {n} archivo seleccionado?<br>2 · ¿Descartar los registros anteriores de {n} archivos seleccionados?<br>1 000 000 · ¿Descartar los registros anteriores de {n} archivos seleccionados? |
| 1666 | The earlier record is given up. BeatNeat can't tell any more whether this file was damaged before. | Se descartará el registro anterior. BeatNeat ya no podrá saber si este archivo se había dañado antes. |
| 2249 | This decision has no Undo. It was made before BeatNeat kept the earlier record. | Esta decisión no se puede deshacer. Se tomó antes de que BeatNeat conservara el registro anterior. |
| 2250 | Each cover is verified after writing. Tracks without a backup can't be undone. | Cada carátula se verifica después de escribirla. Las canciones sin copia de seguridad no se pueden deshacer. |
| 2708 | Written {when}: {tracks}. Each file gets back exactly what it held before. | Escrito {when}: {tracks}. Cada archivo recupera exactamente lo que contenía antes. |
| 2709 | Earlier changes could not be read, so their Undo is missing here: {detail} | No se pudieron leer los cambios anteriores, así que aquí falta la opción de deshacerlos: {detail} |
| 2733 | Lossless gain: the audio changes, without encoding it again. | Ganancia sin pérdida: el audio cambia, sin volver a codificarlo. |
| 2734 | Re-encode: the audio is encoded again. | Volver a codificar: el audio se codifica de nuevo. |
| 2735 | Tags only: the audio stays as it is. | Solo etiquetas: el audio se queda como está. |
| 2740 | 1 · {n} of them also gets new loudness tags for the track and its album.<br>2 · {n} of them also get new loudness tags for the track and its album.<br>1 000 000 · {n} of them also get new loudness tags for the track and its album. | 1 · {n} de ellas también recibe nuevas etiquetas de volumen de la pista y su álbum.<br>2 · {n} de ellas también reciben nuevas etiquetas de volumen de la pista y su álbum.<br>1 000 000 · {n} de ellas también reciben nuevas etiquetas de volumen de la pista y su álbum. |
| 2741 | 1 · {n} track gets a lossless gain: its audio changes, without encoding it again.<br>2 · {n} tracks get a lossless gain: their audio changes, without encoding it again.<br>1 000 000 · {n} tracks get a lossless gain: their audio changes, without encoding it again. | 1 · {n} pista recibe una ganancia sin pérdida: su audio cambia, sin volver a codificarlo.<br>2 · {n} pistas reciben una ganancia sin pérdida: su audio cambia, sin volver a codificarlo.<br>1 000 000 · {n} de pistas reciben una ganancia sin pérdida: su audio cambia, sin volver a codificarlo. |
| 2742 | 1 · {n} track is encoded again: its audio changes.<br>2 · {n} tracks are encoded again: their audio changes.<br>1 000 000 · {n} tracks are encoded again: their audio changes. | 1 · {n} pista se vuelve a codificar: su audio cambia.<br>2 · {n} pistas se vuelven a codificar: su audio cambia.<br>1 000 000 · {n} de pistas se vuelven a codificar: su audio cambia. |
| 2743 | 1 · {n} track gets loudness tags. Its audio stays as it is.<br>2 · {n} tracks get loudness tags. Their audio stays as it is.<br>1 000 000 · {n} tracks get loudness tags. Their audio stays as it is. | 1 · {n} pista recibe etiquetas de volumen. Su audio se queda como está.<br>2 · {n} pistas reciben etiquetas de volumen. Su audio se queda como está.<br>1 000 000 · {n} de pistas reciben etiquetas de volumen. Su audio se queda como está. |
| 2746 | 1 · {n} lossy file is encoded again, which loses audio quality.<br>2 · {n} lossy files are encoded again, which loses audio quality.<br>1 000 000 · {n} lossy files are encoded again, which loses audio quality. | 1 · {n} archivo con pérdida se vuelve a codificar, lo que reduce la calidad del audio.<br>2 · {n} archivos con pérdida se vuelven a codificar, lo que reduce la calidad del audio.<br>1 000 000 · {n} de archivos con pérdida se vuelven a codificar, lo que reduce la calidad del audio. |
| 2748 | 1 · {n} file becomes another file. Its original is kept for Undo.<br>2 · {n} files become other files. Their originals are kept for Undo.<br>1 000 000 · {n} files become other files. Their originals are kept for Undo. | 1 · {n} archivo se convierte en otro archivo. Su original se conserva para poder deshacerlo.<br>2 · {n} archivos se convierten en otros archivos. Sus originales se conservan para poder deshacerlo.<br>1 000 000 · {n} de archivos se convierten en otros archivos. Sus originales se conservan para poder deshacerlo. |
| 2752 | 1 · {n} track gets the listed change.<br>2 · {n} tracks get the listed changes.<br>1 000 000 · {n} tracks get the listed changes. | 1 · {n} pista recibe el cambio de la lista.<br>2 · {n} pistas reciben los cambios de la lista.<br>1 000 000 · {n} de pistas reciben los cambios de la lista. |
| 2754 | 1 · {n} track has loudness tags for its old audio. They are removed.<br>2 · {n} tracks have loudness tags for their old audio. They are removed.<br>1 000 000 · {n} tracks have loudness tags for their old audio. They are removed. | 1 · {n} pista tiene etiquetas de volumen de su audio anterior. Se eliminan.<br>2 · {n} pistas tienen etiquetas de volumen de su audio anterior. Se eliminan.<br>1 000 000 · {n} de pistas tienen etiquetas de volumen de su audio anterior. Se eliminan. |
| 2755 | 1 · {n} track has loudness tags already. They get new values.<br>2 · {n} tracks have loudness tags already. They get new values.<br>1 000 000 · {n} tracks have loudness tags already. They get new values. | 1 · {n} pista ya tiene etiquetas de volumen. Reciben valores nuevos.<br>2 · {n} pistas ya tienen etiquetas de volumen. Reciben valores nuevos.<br>1 000 000 · {n} de pistas ya tienen etiquetas de volumen. Reciben valores nuevos. |
| 2759 | Verified backups kept. | Copias de seguridad verificadas conservadas. |
| 2763 | The background server may have gone on. Look in Activity. | Es posible que el servidor en segundo plano haya continuado. Consulta Actividad. |
| 2775 | Each group of changes needs its own preview and confirmation. | Cada grupo de cambios requiere su propia vista previa y confirmación. |
| 2778 | Not known if it was changed. Look in Activity. | No se sabe si cambió. Consulta Actividad. |
| 2779 | 1 · {n} file stays as it is: {detail}<br>2 · {n} files stay as they are. {detail}<br>1 000 000 · {n} files stay as they are. {detail} | 1 · {n} archivo se queda como está: {detail}<br>2 · {n} archivos se quedan como están. {detail}<br>1 000 000 · {n} de archivos se quedan como están. {detail} |
| 2780 | 1 · Cancelled. {n} change stays. Undo goes on with it.<br>2 · Cancelled. {n} changes stay. Undo goes on with them.<br>1 000 000 · Cancelled. {n} changes stay. Undo goes on with them. | 1 · Cancelado. Queda {n} cambio. «Deshacer» continúa con él.<br>2 · Cancelado. Quedan {n} cambios. «Deshacer» continúa con ellos.<br>1 000 000 · Cancelado. Quedan {n} de cambios. «Deshacer» continúa con ellos. |
| 2781 | 1 · {n} file gets back exactly what it held before.<br>2 · {n} files get back exactly what they held before.<br>1 000 000 · {n} files get back exactly what they held before. | 1 · {n} archivo recupera exactamente lo que contenía antes.<br>2 · {n} archivos recuperan exactamente lo que contenían antes.<br>1 000 000 · {n} de archivos recuperan exactamente lo que contenían antes. |
| 2782 | You can undo this change in Activity. | Puedes deshacer este cambio en Actividad. |
| 2783 | Undo these changes? | ¿Deshacer estos cambios? |
| 2785 | Cancelled. The changes already made stay made. | Cancelado. Los cambios ya hechos se mantienen. |
| 2786 | Writing stopped before it was finished. | La escritura se detuvo antes de terminar. |
| 2787 | In tests 49 of 59 suggested moods (83%) matched what listeners said. Play a few before you fill many. | En las pruebas, 49 de 59 estados de ánimo sugeridos (83 %) coincidieron con lo que dijeron los oyentes. Escucha algunas pistas antes de rellenar muchas. |
| 2788 | In tests 49 of 59 suggested moods (83%) were right | En las pruebas, 49 de 59 estados de ánimo sugeridos (83 %) fueron correctos |
| 2803 | Fills empty mood tags only | Solo rellena etiquetas de estado de ánimo vacías |
| 2804 | 1 · Filled {n} mood tag. Verified backup kept.<br>2 · Filled {n} mood tags. Verified backups kept.<br>1 000 000 · Filled {n} mood tags. Verified backups kept. | 1 · Se rellenó {n} etiqueta de estado de ánimo. Copia de seguridad verificada conservada.<br>2 · Se rellenaron {n} etiquetas de estado de ánimo. Copias de seguridad verificadas conservadas.<br>1 000 000 · Se rellenaron {n} de etiquetas de estado de ánimo. Copias de seguridad verificadas conservadas. |
| 2815 | 1 · Fill the empty mood tag of {n} track?<br>2 · Fill the empty mood tags of {n} tracks?<br>1 000 000 · Fill the empty mood tags of {n} tracks? | 1 · ¿Rellenar la etiqueta de estado de ánimo vacía de {n} pista?<br>2 · ¿Rellenar las etiquetas de estado de ánimo vacías de {n} pistas?<br>1 000 000 · ¿Rellenar las etiquetas de estado de ánimo vacías de {n} de pistas? |
| 2816 | 1 · Fill {n} mood tag<br>2 · Fill {n} mood tags<br>1 000 000 · Fill {n} mood tags | 1 · Rellenar {n} etiqueta<br>2 · Rellenar {n} etiquetas<br>1 000 000 · Rellenar {n} de etiquetas |
| 2817 | 1 · {n} track is left out<br>2 · {n} tracks are left out<br>1 000 000 · {n} tracks are left out | 1 · Se omite {n} pista<br>2 · Se omiten {n} pistas<br>1 000 000 · Se omiten {n} de pistas |
| 2818 | Each track gets the mood its measurement suggests: {moods}. | Cada pista recibe el estado de ánimo que sugiere su medición: {moods}. |
| 2819 | One Undo, here or in Activity, puts every file back, also after a restart. Verified backups are kept. | Con un solo «Deshacer», aquí o en Actividad, se restauran todos los archivos, también después de reiniciar. Se conservan copias de seguridad verificadas. |
| 2821 | The file has a mood tag. BeatNeat leaves it as it is. | El archivo tiene una etiqueta de estado de ánimo. BeatNeat la deja como está. |
| 2823 | 1 · Undo the mood tag of {n} track?<br>2 · Undo the mood tags of {n} tracks?<br>1 000 000 · Undo the mood tags of {n} tracks? | 1 · ¿Deshacer la etiqueta de estado de ánimo de {n} pista?<br>2 · ¿Deshacer las etiquetas de estado de ánimo de {n} pistas?<br>1 000 000 · ¿Deshacer las etiquetas de estado de ánimo de {n} de pistas? |
| 2826 | 1 · {n} original file was already back.<br>2 · {n} original files were already back.<br>1 000 000 · {n} original files were already back. | 1 · {n} archivo original ya estaba restaurado.<br>2 · {n} archivos originales ya estaban restaurados.<br>1 000 000 · {n} de archivos originales ya estaban restaurados. |
| 2827 | 1 · {n} file was put back before. A later repair may have changed it. Look in Activity.<br>2 · {n} files were put back before. A later repair may have changed them. Look in Activity.<br>1 000 000 · {n} files were put back before. A later repair may have changed them. Look in Activity. | 1 · {n} archivo ya se había restaurado antes. Es posible que una reparación posterior lo haya cambiado. Consulta Actividad.<br>2 · {n} archivos ya se habían restaurado antes. Es posible que una reparación posterior los haya cambiado. Consulta Actividad.<br>1 000 000 · {n} de archivos ya se habían restaurado antes. Es posible que una reparación posterior los haya cambiado. Consulta Actividad. |
| 2829 | The sound could not be matched to the original, so some of it may already be damaged. After the repair, nothing shows that any more. Listen to the song or compare it with a backup first, and tick it only if it sounds right. | No se pudo confirmar que el audio coincida con el original. Puede que ya esté dañado. Tras la reparación no quedará ningún indicio. Escucha la canción o compárala con una copia de seguridad y márcala solo si suena bien. |
| 2830 | Music may have been in these gaps. After the repair, nothing shows where. Listen to the song, and tick it only if it sounds complete. | Es posible que hubiera música en estos huecos. Después de la reparación, nada indica dónde. Escucha la canción y márcala solo si suena completa. |
| 2831 | The length tag says that the song lasts longer than what plays, so music may be missing. Listen to the song, and tick it only if it sounds complete. | La etiqueta de duración dice que la canción dura más de lo que se reproduce, así que es posible que falte música. Escucha la canción y márcala solo si suena completa. |
| 2832 | The file also holds about {seconds} seconds of audio in another format. After the repair, players may show {after} and stop there. Tick it only if that is the right length. | El archivo también contiene unos {seconds} segundos de audio en otro formato. Después de la reparación, es posible que los reproductores muestren {after} y se detengan ahí. Márcalo solo si esa es la duración correcta. |
| 2833 | May lose audio. Choose the file in Tools &gt; Audio files &gt; Repair files. | Es posible que pierda audio. Elige el archivo en Herramientas &gt; Archivos de audio &gt; Reparar archivos. |
| 2834 | Tags, covers and ratings stay. Each new file is checked before it takes the old one's place, and the original is kept. | Se conservan las etiquetas, las carátulas y las valoraciones. Cada archivo nuevo se comprueba antes de ocupar el lugar del antiguo, y el original se conserva. |
| 2835 | 1 · {n} file changed since the check and is left out.<br>2 · {n} files changed since the check and are left out.<br>1 000 000 · {n} files changed since the check and are left out. | 1 · {n} archivo cambió desde la comprobación y se omite.<br>2 · {n} archivos cambiaron desde la comprobación y se omiten.<br>1 000 000 · {n} de archivos cambiaron desde la comprobación y se omiten. |
| 2836 | 1 · {n} file may be missing audio. You ticked it yourself. After the repair, nothing shows that any more.<br>2 · {n} files may be missing audio. You ticked them yourself. After the repair, nothing shows that any more.<br>1 000 000 · {n} files may be missing audio. You ticked them yourself. After the repair, nothing shows that any more. | 1 · Es posible que a {n} archivo le falte audio. Lo marcaste tú. Después de la reparación, ya nada lo indica.<br>2 · Es posible que a {n} archivos les falte audio. Los marcaste tú. Después de la reparación, ya nada lo indica.<br>1 000 000 · Es posible que a {n} de archivos les falte audio. Los marcaste tú. Después de la reparación, ya nada lo indica. |
| 2837 | 1 · {n} file is no longer in the library and is left out.<br>2 · {n} files are no longer in the library and are left out.<br>1 000 000 · {n} files are no longer in the library and are left out. | 1 · {n} archivo ya no está en la biblioteca y se omite.<br>2 · {n} archivos ya no están en la biblioteca y se omiten.<br>1 000 000 · {n} de archivos ya no están en la biblioteca y se omiten. |
| 2838 | Another window or program is making these repairs now. Look in Activity. | Otra ventana u otro programa está haciendo ahora estas reparaciones. Consulta Actividad. |
| 2839 | Stopped before it finished. Check again to see which files still need a repair. | Se detuvo antes de terminar. Vuelve a comprobar para ver qué archivos aún necesitan una reparación. |
| 2840 | 1 · {n} file could not be repaired. This repair left it as it was.<br>2 · {n} files could not be repaired. This repair left them as they were.<br>1 000 000 · {n} files could not be repaired. This repair left them as they were. | 1 · No se pudo reparar {n} archivo. Esta reparación lo dejó como estaba.<br>2 · No se pudieron reparar {n} archivos. Esta reparación los dejó como estaban.<br>1 000 000 · No se pudieron reparar {n} de archivos. Esta reparación los dejó como estaban. |
| 2844 | 1 · The repair of {n} file is undone.<br>2 · The repairs of {n} files are undone.<br>1 000 000 · The repairs of {n} files are undone. | 1 · La reparación de {n} archivo está deshecha.<br>2 · Las reparaciones de {n} archivos están deshechas.<br>1 000 000 · Las reparaciones de {n} de archivos están deshechas. |
| 2847 | Only the first of its two repairs was made. | Solo se hizo la primera de sus dos reparaciones. |
| 2848 | Its repair did not finish. Activity says why. | Su reparación no terminó. Actividad dice por qué. |
| 2849 | It is not known whether the file was repaired. Look in Activity. | No se sabe si el archivo se reparó. Consulta Actividad. |
| 2911 | {file}: may be missing audio, ticked by you | {file}: es posible que falte audio, marcado por ti |
| 2913 | The background server does not answer. It may have gone on. Look in Activity. | El servidor en segundo plano no responde. Es posible que haya continuado. Consulta Actividad. |
| 2914 | {repair} (may be missing audio) | {repair} (es posible que falte audio) |
| 2917 | Look for a complete copy in Tools &gt; Audio files &gt; Compare with backup copies. | Busca una copia completa en Herramientas &gt; Archivos de audio &gt; Comparar con copias de seguridad. |
| 2918 | The original is kept, and Undo puts it back. | El original se conserva y «Deshacer» lo restaura. |
| 2920 | 1 · {n} file got only the first of its two repairs.<br>2 · {n} files got only the first of their two repairs.<br>1 000 000 · {n} files got only the first of their two repairs. | 1 · En {n} archivo solo se hizo la primera de sus dos reparaciones.<br>2 · En {n} archivos solo se hizo la primera de sus dos reparaciones.<br>1 000 000 · En {n} de archivos solo se hizo la primera de sus dos reparaciones. |
| 2926 | 1 · {n} file was put back before and then repaired again. It is repaired now.<br>2 · {n} files were put back before and then repaired again. They are repaired now.<br>1 000 000 · {n} files were put back before and then repaired again. They are repaired now. | 1 · {n} archivo ya se había restaurado antes y después se volvió a reparar. Ahora está reparado.<br>2 · {n} archivos ya se habían restaurado antes y después se volvieron a reparar. Ahora están reparados.<br>1 000 000 · {n} de archivos ya se habían restaurado antes y después se volvieron a reparar. Ahora están reparados. |
| 2927 | Choose which files to check and which repairs to look for. The check only reads. Every repair keeps the tags, covers and ratings, checks the new file before it takes the old one's place, and keeps the original for Undo. | Elige qué archivos comprobar y qué reparaciones buscar. La comprobación solo lee. Cada reparación conserva las etiquetas, las carátulas y las valoraciones, comprueba el archivo nuevo antes de que ocupe el lugar del antiguo y conserva el original para poder deshacerla. |
| 2928 | 1 · Repair {n} file<br>2 · Repair {n} files<br>1 000 000 · Repair {n} files | 1 · Reparar {n} archivo<br>2 · Reparar {n} archivos<br>1 000 000 · Reparar {n} de archivos |
| 2930 | 1 · {n} file could not be put back. Undo tries it again.<br>2 · {n} files could not be put back. Undo tries them again.<br>1 000 000 · {n} files could not be put back. Undo tries them again. | 1 · No se pudo restaurar {n} archivo. «Deshacer» vuelve a intentarlo.<br>2 · No se pudieron restaurar {n} archivos. «Deshacer» vuelve a intentarlo.<br>1 000 000 · No se pudieron restaurar {n} de archivos. «Deshacer» vuelve a intentarlo. |
| 2931 | The original files come back exactly as they were. | Los archivos originales vuelven exactamente como estaban. |
| 2932 | 1 · Undo the repair of {n} file<br>2 · Undo the repair of {n} files<br>1 000 000 · Undo the repair of {n} files | 1 · Deshacer la reparación de {n} archivo<br>2 · Deshacer la reparación de {n} archivos<br>1 000 000 · Deshacer la reparación de {n} de archivos |
| 2933 | 1 · {n} file has a repair that did not finish. Activity says why.<br>2 · {n} files have a repair that did not finish. Activity says why.<br>1 000 000 · {n} files have a repair that did not finish. Activity says why. | 1 · {n} archivo tiene una reparación que no terminó. Actividad dice por qué.<br>2 · {n} archivos tienen una reparación que no terminó. Actividad dice por qué.<br>1 000 000 · {n} de archivos tienen una reparación que no terminó. Actividad dice por qué. |
| 2934 | 1 · It is not known whether {n} file was repaired.<br>2 · It is not known whether {n} files were repaired.<br>1 000 000 · It is not known whether {n} files were repaired. | 1 · No se sabe si {n} archivo se reparó.<br>2 · No se sabe si {n} archivos se repararon.<br>1 000 000 · No se sabe si {n} de archivos se repararon. |
| 2937 | A silent extra piece at the start gives players the wrong length. The repair removes it without changing the sound. | Un fragmento silencioso extra al principio falsea la duración. La reparación lo quita sin cambiar el audio. |
| 2938 | Some players may skip parts of the song. Repair files rebuilds the file from the sound it can read. | Algunos reproductores podrían saltar partes de la canción. «Reparar archivos» reconstruye el archivo con el audio que se puede leer. |
| 2939 | {seconds} seconds of audio can't be read any more. No repair brings them back. | Ya no se pueden leer {seconds} segundos de audio. Ninguna reparación los recupera. |
| 2941 | The song ends abruptly. The repair removes the broken ending. If music is missing, look for a complete copy first. | La canción se corta de golpe. La reparación quita el final dañado. Si falta música, busca primero una copia completa. |
| 2942 | Empty gaps interrupt this MP3. The repair removes the gaps. | Hay huecos que interrumpen este MP3. La reparación los quita. |
| 2948 | Only tags change. Each file gets a verified backup first. | Solo cambian las etiquetas. Antes se crea una copia de seguridad verificada de cada archivo. |
| 2954 | Only one place gave this tempo. Listen before you write it. | Solo un fragmento dio este tempo. Escúchalo antes de escribirlo. |
| 2958 | 1 · Write the listed tags to {n} track?<br>2 · Write the listed tags to {n} tracks?<br>1 000 000 · Write the listed tags to {n} tracks? | 1 · ¿Escribir las etiquetas de la lista en {n} pista?<br>2 · ¿Escribir las etiquetas de la lista en {n} pistas?<br>1 000 000 · ¿Escribir las etiquetas de la lista en {n} de pistas? |
| 2959 | A song whose tag says something else is listed with both values. Nothing changes until you tick it and apply. | Una canción cuya etiqueta dice otra cosa aparece con los dos valores. Nada cambia hasta que la marcas y aplicas. |
| 2960 | 1 · {n} tag that has a value gets another one.<br>2 · {n} tags that have a value get another one.<br>1 000 000 · {n} tags that have a value get another one. | 1 · {n} etiqueta que tiene un valor recibe otro.<br>2 · {n} etiquetas que tienen un valor reciben otro.<br>1 000 000 · {n} de etiquetas que tienen un valor reciben otro. |
| 2965 | 1 · Undo the BPM and key tags of {n} track?<br>2 · Undo the BPM and key tags of {n} tracks?<br>1 000 000 · Undo the BPM and key tags of {n} tracks? | 1 · ¿Deshacer las etiquetas de BPM y tonalidad de {n} pista?<br>2 · ¿Deshacer las etiquetas de BPM y tonalidad de {n} pistas?<br>1 000 000 · ¿Deshacer las etiquetas de BPM y tonalidad de {n} de pistas? |
| 2968 | 1 · {n} in doubt: {file}. {detail}<br>2 · {n} in doubt. The first one is {file}. {detail}<br>1 000 000 · {n} in doubt. The first one is {file}. {detail} | 1 · {n} con estado incierto: {file}. {detail}<br>2 · {n} con estado incierto. La primera es {file}. {detail}<br>1 000 000 · {n} con estado incierto. La primera es {file}. {detail} |
| 3000 | Saving your choice did not finish: {detail} It may have been saved anyway. Check again. | No terminó de guardarse tu elección: {detail} Es posible que se haya guardado de todos modos. Vuelve a comprobar. |
| 3001 | The action did not finish: {detail} It may have been saved anyway. Check again. | La acción no terminó: {detail} Es posible que se haya guardado de todos modos. Vuelve a comprobar. |
| 3002 | Undo can take back only a part of these changes. | «Deshacer» solo puede revertir una parte de estos cambios. |
| 3003 | 1 · {n} file may have changed and could not be put back. Look in Activity.<br>2 · {n} files may have changed and could not be put back. Look in Activity.<br>1 000 000 · {n} files may have changed and could not be put back. Look in Activity. | 1 · {n} archivo puede haber cambiado y no se pudo restaurar. Consulta Actividad.<br>2 · {n} archivos pueden haber cambiado y no se pudieron restaurar. Consulta Actividad.<br>1 000 000 · {n} de archivos pueden haber cambiado y no se pudieron restaurar. Consulta Actividad. |
| 3004 | This was cancelled in Activity before it finished. Activity shows what was done. | Esto se canceló en Actividad antes de terminar. Actividad muestra lo que se hizo. |
| 3005 | Another program changed the album or the album artist in this file after the last scan, so it is left alone. Scan its folder, then check again. | Otro programa cambió el álbum o el artista del álbum en este archivo después del último análisis, así que se deja como está. Analiza su carpeta y vuelve a comprobar. |
| 3006 | Its new parts are joined again (no Undo) | Sus partes nuevas se vuelven a unir (no se puede deshacer) |
| 3008 | These can be another artist, so each one waits for your tick. | Estos pueden ser otro artista, así que cada uno espera a que lo marques. |
| 3009 | 1 · The artist and album artist tags change in {n} file.<br>2 · The artist and album artist tags change in {n} files.<br>1 000 000 · The artist and album artist tags change in {n} files. | 1 · Las etiquetas de artista y artista del álbum cambian en {n} archivo.<br>2 · Las etiquetas de artista y artista del álbum cambian en {n} archivos.<br>1 000 000 · Las etiquetas de artista y artista del álbum cambian en {n} de archivos. |
| 3010 | Plex can split an album while the names change. BeatNeat then joins its new parts again, which has no Undo. | Plex puede dividir un álbum mientras cambian los nombres. En ese caso, BeatNeat vuelve a unir sus partes nuevas, y eso no se puede deshacer. |
| 3011 | 1 · Your spelling for {n} artist is saved as your choice, also when you cancel here.<br>2 · Your spellings for {n} artists are saved as your choice, also when you cancel here.<br>1 000 000 · Your spellings for {n} artists are saved as your choice, also when you cancel here. | 1 · Tu grafía para {n} artista queda guardada como tu elección, aunque canceles aquí.<br>2 · Tus grafías para {n} artistas quedan guardadas como tu elección, aunque canceles aquí.<br>1 000 000 · Tus grafías para {n} de artistas quedan guardadas como tu elección, aunque canceles aquí. |
| 3012 | 1 · Then Plex merges {n} duplicate artist with {songs}. BeatNeat can't undo a Plex merge.<br>2 · Then Plex merges {n} duplicate artists with {songs}. BeatNeat can't undo a Plex merge.<br>1 000 000 · Then Plex merges {n} duplicate artists with {songs}. BeatNeat can't undo a Plex merge. | 1 · Después, Plex fusiona {n} artista duplicado ({songs}). BeatNeat no puede deshacer una fusión en Plex.<br>2 · Después, Plex fusiona {n} artistas duplicados ({songs}). BeatNeat no puede deshacer una fusión en Plex.<br>1 000 000 · Después, Plex fusiona {n} de artistas duplicados ({songs}). BeatNeat no puede deshacer una fusión en Plex. |
| 3013 | 1 · No file is written, because your files already agree. Plex merges {n} duplicate artist with {songs}. BeatNeat can't undo a Plex merge.<br>2 · No file is written, because your files already agree. Plex merges {n} duplicate artists with {songs}. BeatNeat can't undo a Plex merge.<br>1 000 000 · No file is written, because your files already agree. Plex merges {n} duplicate artists with {songs}. BeatNeat can't undo a Plex merge. | 1 · No se escribe ningún archivo porque los tuyos ya coinciden. Plex fusiona {n} artista duplicado ({songs}). BeatNeat no puede deshacer una fusión en Plex.<br>2 · No se escribe ningún archivo porque los tuyos ya coinciden. Plex fusiona {n} artistas duplicados ({songs}). BeatNeat no puede deshacer una fusión en Plex.<br>1 000 000 · No se escribe ningún archivo porque los tuyos ya coinciden. Plex fusiona {n} de artistas duplicados ({songs}). BeatNeat no puede deshacer una fusión en Plex. |
| 3014 | 1 · {n} of them gets a new name from your template.<br>2 · {n} of them get a new name from your template.<br>1 000 000 · {n} of them get a new name from your template. | 1 · {n} de ellos recibe un nombre nuevo según tu plantilla.<br>2 · {n} de ellos reciben un nombre nuevo según tu plantilla.<br>1 000 000 · {n} de ellos reciben un nombre nuevo según tu plantilla. |
| 3015 | 1 · Plex merged {n} artist. No file was written.<br>2 · Plex merged {n} artists. No file was written.<br>1 000 000 · Plex merged {n} artists. No file was written. | 1 · Plex fusionó {n} artista. No se escribió ningún archivo.<br>2 · Plex fusionó {n} artistas. No se escribió ningún archivo.<br>1 000 000 · Plex fusionó {n} de artistas. No se escribió ningún archivo. |
| 3017 | 1 · {n} file could not be written. Activity shows why.<br>2 · {n} files could not be written. Activity shows why.<br>1 000 000 · {n} files could not be written. Activity shows why. | 1 · {n} archivo no se pudo escribir. Actividad muestra el motivo.<br>2 · {n} archivos no se pudieron escribir. Actividad muestra el motivo.<br>1 000 000 · {n} de archivos no se pudieron escribir. Actividad muestra el motivo. |
| 3019 | You ticked both artists, so these files take the second name: {names}. | Marcaste los dos artistas, así que estos archivos reciben el segundo nombre: {names}. |
| 3020 | The artist that Plex keeps changed after the question. Check again to merge it. | El artista que Plex conserva cambió después de la confirmación. Vuelve a comprobar para fusionarlo. |
| 3021 | 1 · {n} artist changed since this check and is left out. Check again to see it.<br>2 · {n} artists changed since this check and are left out. Check again to see them.<br>1 000 000 · {n} artists changed since this check and are left out. Check again to see them. | 1 · {n} artista cambió desde esta comprobación y se omite. Vuelve a comprobar para verlo.<br>2 · {n} artistas cambiaron desde esta comprobación y se omiten. Vuelve a comprobar para verlos.<br>1 000 000 · {n} de artistas cambiaron desde esta comprobación y se omiten. Vuelve a comprobar para verlos. |
| 3023 | 1 · The check got no answer from Plex, so {n} artist is left out. Check again.<br>2 · The check got no answer from Plex, so {n} artists are left out. Check again.<br>1 000 000 · The check got no answer from Plex, so {n} artists are left out. Check again. | 1 · Plex no respondió durante la comprobación, así que se omite {n} artista. Vuelve a comprobar.<br>2 · Plex no respondió durante la comprobación, así que se omiten {n} artistas. Vuelve a comprobar.<br>1 000 000 · Plex no respondió durante la comprobación, así que se omiten {n} de artistas. Vuelve a comprobar. |
| 3024 | Undo puts your files back. BeatNeat can't undo a merge in Plex. | «Deshacer» restaura tus archivos. BeatNeat no puede deshacer una fusión en Plex. |
| 3025 | 1 · Merge {n} artist in Plex<br>2 · Merge {n} artists in Plex<br>1 000 000 · Merge {n} artists in Plex | 1 · Fusionar {n} artista en Plex<br>2 · Fusionar {n} artistas en Plex<br>1 000 000 · Fusionar {n} de artistas en Plex |
| 3026 | BeatNeat can't undo a merge in Plex, so this artist waits for your tick. | BeatNeat no puede deshacer una fusión en Plex, así que este artista espera a que lo marques. |
| 3028 | It wasn't in the question you confirmed. Check again to merge it. | No estaba en la confirmación que aceptaste. Vuelve a comprobar para fusionarlo. |
| 3029 | With your backup setting this can't be undone, so this artist waits for your tick. | Con tu ajuste de copias de seguridad esto no se puede deshacer, así que este artista espera a que lo marques. |
| 3030 | Plex has no artist with this spelling yet, so nothing joins it in this run. Check again afterwards. | Plex aún no tiene ningún artista con esta grafía, así que en esta ejecución no se le une ninguno. Vuelve a comprobar después. |
| 3031 | Not merged in Plex: “{name}”. {reason} | Sin fusionar en Plex: «{name}». {reason} |
| 3032 | 1 · Nothing was written: {n} file can't be changed now. “Show every step” says why.<br>2 · Nothing was written: {n} files can't be changed now. “Show every step” says why.<br>1 000 000 · Nothing was written: {n} files can't be changed now. “Show every step” says why. | 1 · No se escribió nada: {n} archivo no se puede cambiar ahora. «Mostrar los pasos» indica el motivo.<br>2 · No se escribió nada: {n} archivos no se pueden cambiar ahora. «Mostrar los pasos» indica el motivo.<br>1 000 000 · No se escribió nada: {n} de archivos no se pueden cambiar ahora. «Mostrar los pasos» indica el motivo. |
| 3034 | Plex did not take over everything. “Show every step” says what. | Plex no aplicó todos los cambios. «Mostrar los pasos» indica cuáles faltan. |
| 3035 | {names}. After the files are written they merge into one. | {names}. Después de escribir los archivos se fusionan en uno solo. |
| 3036 | It changed in Plex after the question. Check again to merge it. | Cambió en Plex después de la confirmación. Vuelve a comprobar para fusionarlo. |
| 3037 | Plex did not answer, so no artist was merged there. | Plex no respondió, así que allí no se fusionó ningún artista. |
| 3038 | After the files are written, Plex reads them again and merges its duplicate artists. BeatNeat can't undo a Plex merge, so those artists wait for your tick. | Después de escribir los archivos, Plex los vuelve a leer y fusiona sus artistas duplicados. BeatNeat no puede deshacer una fusión en Plex, así que esos artistas esperan a que los marques. |
| 3040 | BeatNeat chooses the spelling of the selected artist again. No file changes. | BeatNeat vuelve a elegir la grafía del artista seleccionado. Ningún archivo cambia. |
| 3042 | This artist changed since the check, so the write left it out. Check again to see it. | Este artista cambió desde la comprobación, así que la escritura lo omitió. Vuelve a comprobar para verlo. |
| 3044 | The check got no answer from Plex, so the write left this artist out. Check again. | Plex no respondió durante la comprobación, así que la escritura omitió este artista. Vuelve a comprobar. |
| 3046 | Merge the duplicate artists in Plex. One that changed since is left out. | Fusionar los artistas duplicados en Plex. Se omite el que haya cambiado desde entonces. |
| 3048 | 1 · Undo restored {n} file.<br>2 · Undo restored {n} files.<br>1 000 000 · Undo restored {n} files. | 1 · Al deshacer se restauró {n} archivo.<br>2 · Al deshacer se restauraron {n} archivos.<br>1 000 000 · Al deshacer se restauraron {n} de archivos. |
| 3049 | An alias, a typo or an accent can be another artist. Tick it only when it is the same one. | Un alias, una errata o un acento pueden corresponder a otro artista. Márcalo solo si es el mismo. |
| 3050 | The last write did not finish this artist. Check again to see what is left. | La última escritura no terminó este artista. Vuelve a comprobar para ver qué queda. |
| 3051 | Your files use this spelling. Plex still lists the artist more than once, so only Plex changes. | Tus archivos usan esta grafía. Plex sigue mostrando el artista más de una vez, así que solo cambia Plex. |
| 3053 | Plex or MusicBrainz lists these as different artists, so BeatNeat keeps them apart. | Plex o MusicBrainz los muestran como artistas distintos, así que BeatNeat los mantiene separados. |
| 3055 | No track was changed. | No cambió ninguna pista. |
| 3056 | Some tracks may be changed already. Look in Activity. | Es posible que algunas pistas ya hayan cambiado. Consulta Actividad. |
| 3057 | 1 · {n} track was changed before that. Activity lists it.<br>2 · {n} tracks were changed before that. Activity lists them.<br>1 000 000 · {n} tracks were changed before that. Activity lists them. | 1 · {n} pista cambió antes de eso. Actividad la muestra.<br>2 · {n} pistas cambiaron antes de eso. Actividad las muestra.<br>1 000 000 · {n} de pistas cambiaron antes de eso. Actividad las muestra. |
| 3061 | Files may have changed since this check. | Es posible que algunos archivos hayan cambiado desde esta comprobación. |
| 3063 | Nothing was written. | No se escribió nada. |
| 3064 | Pause waits for the batch being written. What is written stays written. | «Pausar» espera al lote que se está escribiendo. Lo que ya se escribió se conserva. |
| 3066 | Check compares the genres of every track with your genre rules. No file changes. | «Comprobar» compara los géneros de cada pista con tus reglas de género. Ningún archivo cambia. |
| 3068 | 1 · {n} track holds a genre that can't be written, so it is left out.<br>2 · {n} tracks hold a genre that can't be written, so they are left out.<br>1 000 000 · {n} tracks hold a genre that can't be written, so they are left out. | 1 · {n} pista tiene un género que no se puede escribir, así que se omite.<br>2 · {n} pistas tienen un género que no se puede escribir, así que se omiten.<br>1 000 000 · {n} de pistas tienen un género que no se puede escribir, así que se omiten. |
| 3069 | Repair reads these tracks again and shows the changes before anything is written. | «Corregir» vuelve a leer estas pistas y muestra los cambios antes de escribir nada. |
| 3071 | Activity can undo verified fields. | Actividad permite restaurar los campos verificados. |
| 3072 | Album and date are cleared | Se borran el álbum y la fecha |
| 3074 | Ends after the current request to Plex. It asks first. | Termina tras la solicitud a Plex en curso. Antes te pide confirmación. |
| 3075 | Cancelled. Nothing was sent to Plex. | Cancelado. No se envió nada a Plex. |
| 3076 | Cancelled. Plex keeps what it already received. | Cancelado. Plex conserva lo que ya recibió. |
| 3077 | 1 · Update Plex for {n} track<br>2 · Update Plex for {n} tracks<br>1 000 000 · Update Plex for {n} tracks | 1 · Actualizar {n} pista en Plex<br>2 · Actualizar {n} pistas en Plex<br>1 000 000 · Actualizar {n} pistas en Plex |
| 3078 | 1 · {n} change in Plex, locked so Plex keeps it.<br>2 · {n} changes in Plex, locked so Plex keeps them.<br>1 000 000 · {n} changes in Plex, locked so Plex keeps them. | 1 · {n} cambio en Plex, bloqueado para que Plex lo conserve.<br>2 · {n} cambios en Plex, bloqueados para que Plex los conserve.<br>1 000 000 · {n} de cambios en Plex, bloqueados para que Plex los conserve. |
| 3079 | 1 · {n} split album is merged into one.<br>2 · {n} split albums are merged, each into one.<br>1 000 000 · {n} split albums are merged, each into one. | 1 · {n} álbum dividido se fusiona en uno solo.<br>2 · {n} álbumes divididos se fusionan, cada uno en uno solo.<br>1 000 000 · {n} de álbumes divididos se fusionan, cada uno en uno solo. |
| 3080 | 1 · {n} track is not in Plex yet: BeatNeat asks Plex to scan its folder, waits, then updates it.<br>2 · {n} tracks are not in Plex yet: BeatNeat asks Plex to scan their folders, waits, then updates them.<br>1 000 000 · {n} tracks are not in Plex yet: BeatNeat asks Plex to scan their folders, waits, then updates them. | 1 · {n} pista aún no está en Plex: BeatNeat pide a Plex que analice su carpeta, espera y después la actualiza.<br>2 · {n} pistas aún no están en Plex: BeatNeat pide a Plex que analice sus carpetas, espera y después las actualiza.<br>1 000 000 · {n} de pistas aún no están en Plex: BeatNeat pide a Plex que analice sus carpetas, espera y después las actualiza. |
| 3081 | Only Plex changes. Your music files and Plex's own library settings stay as they are. | Solo cambia Plex. Tus archivos de música y los ajustes de la biblioteca de Plex se quedan como están. |
| 3082 | 1 · {n} request to Plex failed.<br>2 · {n} requests to Plex failed.<br>1 000 000 · {n} requests to Plex failed. | 1 · Falló {n} solicitud a Plex.<br>2 · Fallaron {n} solicitudes a Plex.<br>1 000 000 · Fallaron {n} de solicitudes a Plex. |
| 3083 | Activity shows which fields you can undo. | Actividad muestra qué campos puedes restaurar. |
| 3085 | The update leaves these as they are. | La actualización los deja como están. |
| 3086 | 1 · {n} split album is left out: it changed since the comparison.<br>2 · {n} split albums are left out: they changed since the comparison.<br>1 000 000 · {n} split albums are left out: they changed since the comparison. | 1 · Se omite {n} álbum dividido: cambió desde la comparación.<br>2 · Se omiten {n} álbumes divididos: cambiaron desde la comparación.<br>1 000 000 · Se omiten {n} de álbumes divididos: cambiaron desde la comparación. |
| 3087 | Nothing was sent to Plex. | No se envió nada a Plex. |
| 3088 | 1 · {n} track is left out: it changed since the comparison.<br>2 · {n} tracks are left out: they changed since the comparison.<br>1 000 000 · {n} tracks are left out: they changed since the comparison. | 1 · Se omite {n} pista: cambió desde la comparación.<br>2 · Se omiten {n} pistas: cambiaron desde la comparación.<br>1 000 000 · Se omiten {n} de pistas: cambiaron desde la comparación. |
| 3089 | 1 · {n} track is left out: its change is newer than the list. Compare again to see it.<br>2 · {n} tracks are left out: their changes are newer than the list. Compare again to see them.<br>1 000 000 · {n} tracks are left out: their changes are newer than the list. Compare again to see them. | 1 · Se omite {n} pista: su cambio es más reciente que la lista. Vuelve a comparar para verlo.<br>2 · Se omiten {n} pistas: sus cambios son más recientes que la lista. Vuelve a comparar para verlos.<br>1 000 000 · Se omiten {n} de pistas: sus cambios son más recientes que la lista. Vuelve a comparar para verlos. |
| 3090 | 1 · {n} track is left out: it could not be compared again.<br>2 · {n} tracks are left out: they could not be compared again.<br>1 000 000 · {n} tracks are left out: they could not be compared again. | 1 · Se omite {n} pista: no se pudo volver a comparar.<br>2 · Se omiten {n} pistas: no se pudieron volver a comparar.<br>1 000 000 · Se omiten {n} de pistas: no se pudieron volver a comparar. |
| 3091 | Only compared: an automatic update of Plex is paused. Continue or cancel it before you update Plex here. | Solo se comparó: hay una actualización automática de Plex en pausa. Continúala o cancélala antes de actualizar Plex aquí. |
| 3092 | 1 · Merges {n} split album. Plex has no Undo for a merge.<br>2 · Merges {n} split albums. Plex has no Undo for a merge.<br>1 000 000 · Merges {n} split albums. Plex has no Undo for a merge. | 1 · Fusiona {n} álbum dividido. En Plex, una fusión no se puede deshacer.<br>2 · Fusiona {n} álbumes divididos. En Plex, una fusión no se puede deshacer.<br>1 000 000 · Fusiona {n} de álbumes divididos. En Plex, una fusión no se puede deshacer. |
| 3093 | 1 · {n} split album is not ticked: Plex has no Undo for a merge.<br>2 · {n} split albums are not ticked: Plex has no Undo for a merge.<br>1 000 000 · {n} split albums are not ticked: Plex has no Undo for a merge. | 1 · {n} álbum dividido está sin marcar: en Plex, una fusión no se puede deshacer.<br>2 · {n} álbumes divididos están sin marcar: en Plex, una fusión no se puede deshacer.<br>1 000 000 · {n} de álbumes divididos están sin marcar: en Plex, una fusión no se puede deshacer. |
| 3094 | Nothing was sent to Plex. This list is new: something changed since the last comparison. | No se envió nada a Plex. Esta lista es nueva: algo cambió desde la última comparación. |
| 3095 | Activity can undo verified fields and their locks. Covers and merges stay as they are. | Actividad permite restaurar los campos verificados y sus bloqueos. Se conservan las portadas y las fusiones. |
| 3097 | 1 · Only some tracks of {n} album get another album or album artist, so Plex shows it apart.<br>2 · Only some tracks of {n} albums get another album or album artist, so Plex shows them apart.<br>1 000 000 · Only some tracks of {n} albums get another album or album artist, so Plex shows them apart. | 1 · Solo algunas pistas de {n} álbum reciben otro álbum u otro artista del álbum, así que Plex lo muestra aparte.<br>2 · Solo algunas pistas de {n} álbumes reciben otro álbum u otro artista del álbum, así que Plex los muestra aparte.<br>1 000 000 · Solo algunas pistas de {n} de álbumes reciben otro álbum u otro artista del álbum, así que Plex los muestra aparte. |
| 3098 | Ends after the current request to Plex. Continue goes on with what is left. | Termina tras la solicitud a Plex en curso. «Continuar» sigue con lo que queda. |
| 3100 | 1 · An automatic update of Plex is paused with {n} file left. Continue it, or only compare: nothing is sent then.<br>2 · An automatic update of Plex is paused with {n} files left. Continue it, or only compare: nothing is sent then.<br>1 000 000 · An automatic update of Plex is paused with {n} files left. Continue it, or only compare: nothing is sent then. | 1 · Hay una actualización automática de Plex en pausa con {n} archivo pendiente. Continúala o solo compara: en ese caso no se envía nada.<br>2 · Hay una actualización automática de Plex en pausa con {n} archivos pendientes. Continúala o solo compara: en ese caso no se envía nada.<br>1 000 000 · Hay una actualización automática de Plex en pausa con {n} de archivos pendientes. Continúala o solo compara: en ese caso no se envía nada. |
| 3101 | Plex gets only these fields, locked so it keeps them. Your music files never change. | Plex solo recibe estos campos, bloqueados para que los conserve. Tus archivos de música nunca cambian. |
| 3102 | Plex only scans the folders. Your music files never change. | Plex solo analiza las carpetas. Tus archivos de música nunca cambian. |
| 3103 | The connection to the background server was lost. It may have gone on: look in Activity, then compare again. | Se perdió la conexión con el servidor en segundo plano. Es posible que haya continuado: consulta Actividad y luego vuelve a comparar. |
| 3104 | Plex scans only the requested folders. | Plex solo analiza las carpetas solicitadas. |
| 3105 | BeatNeat sends only the listed fields and locks them in Plex. | BeatNeat envía solo los campos de la lista y los bloquea en Plex. |
| 3106 | The update stopped before it finished, so Plex may have only some of the changes. Compare again to see what is left. | La actualización se detuvo antes de terminar, así que es posible que Plex solo tenga algunos de los cambios. Vuelve a comparar para ver qué falta. |
| 3108 | Plex files this track under another album. The update moves it to the album in your file: the one Plex already shows, or a new one. Tracks that are not sent stay where they are. | Plex clasifica esta pista en otro álbum. La actualización la mueve al álbum de tu archivo: el que Plex ya muestra o uno nuevo. Las pistas que no se envían se quedan donde están. |
| 3110 | Your file has no value here. Your setting for blank values clears it in Plex too. | Tu archivo no tiene ningún valor aquí. Tu ajuste para los valores en blanco lo borra también en Plex. |
| 3112 | Plex shows something else than your file. The update sends your file's value and locks it, so Plex keeps it. | Plex muestra algo distinto de tu archivo. La actualización envía el valor de tu archivo y lo bloquea para que Plex lo conserve. |
| 3113 | The file or Plex changed after the comparison, so the update left this out. Compare again to see it. | El archivo o Plex cambiaron después de la comparación, así que la actualización omitió este resultado. Vuelve a comparar para verlo. |
| 3115 | 1 · Plex shows this album {n} times, with some of its tracks in each. The update merges them. Plex has no Undo for that.<br>2 · Plex shows this album {n} times, with some of its tracks in each. The update merges them. Plex has no Undo for that.<br>1 000 000 · Plex shows this album {n} times, with some of its tracks in each. The update merges them. Plex has no Undo for that. | 1 · Plex muestra este álbum {n} vez, con algunas de sus pistas. La actualización fusiona esas partes. En Plex, eso no se puede deshacer.<br>2 · Plex muestra este álbum {n} veces, cada una con algunas de sus pistas. La actualización fusiona esas partes. En Plex, eso no se puede deshacer.<br>1 000 000 · Plex muestra este álbum {n} de veces, cada una con algunas de sus pistas. La actualización fusiona esas partes. En Plex, eso no se puede deshacer. |
| 3116 | The update did not merge this album. Show every step has the reason. | La actualización no fusionó este álbum. «Mostrar los pasos» indica el motivo. |
| 3118 | No scan has read this whole folder yet, or a new version finds more kinds of files, so songs can be missing here. Scan it in Library, then compare again. | Ningún análisis ha leído aún esta carpeta completa, o una versión nueva encuentra más tipos de archivos, así que es posible que falten canciones aquí. Analízala en la biblioteca y vuelve a comparar. |
| 3123 | Not checked, because the last scan could not reach: {folders}. | Sin comprobar porque el último análisis no pudo acceder a: {folders}. |
| 3124 | 1 · {n} file in this folder could not be read, so BeatNeat offers no cover.<br>2 · {n} files in this folder could not be read, so BeatNeat offers no cover.<br>1 000 000 · {n} files in this folder could not be read, so BeatNeat offers no cover. | 1 · {n} archivo de esta carpeta no se pudo leer, así que BeatNeat no propone ninguna carátula.<br>2 · {n} archivos de esta carpeta no se pudieron leer, así que BeatNeat no propone ninguna carátula.<br>1 000 000 · {n} de archivos de esta carpeta no se pudieron leer, así que BeatNeat no propone ninguna carátula. |
| 3125 | BeatNeat could not read this folder: {reason} | BeatNeat no pudo leer esta carpeta: {reason} |
| 3128 | BeatNeat can't reach this library folder, so its folders were not checked. Connect it, then scan your library. | BeatNeat no puede acceder a esta carpeta de la biblioteca, así que no se comprobaron sus carpetas. Conéctala y después analiza tu biblioteca. |
| 3129 | Delete did not finish. Activity shows which files were moved. | La eliminación no terminó. Actividad muestra qué archivos se movieron. |
| 3130 | Restore did not finish. Activity shows which files are back. | La restauración no terminó. Actividad muestra qué archivos se restauraron. |
| 3131 | Not every track checked · {count} | No todas las pistas comprobadas · {count} |
| 3132 | Found nothing so far. Open to check the rest: | Aún no se ha encontrado nada. Ábrelas para comprobar el resto: |
| 3133 | Nothing found so far. | Aún no se ha encontrado nada. |
| 3134 | {checked} of {total} tools checked the whole library as it is now. | {checked} de {total} herramientas comprobaron toda la biblioteca tal como está ahora. |
| 3135 | This file changed after the last scan, so it is left alone. Scan its folder, then check again. | Este archivo cambió después del último análisis, así que se deja como está. Analiza su carpeta y vuelve a comprobar. |
| 3136 | {checked} of {total} tools up to date | {checked} de {total} herramientas al día |
| 3137 | Not up to date: {tools}. | No están al día: {tools}. |
| 3138 | Nothing found so far | Aún no se ha encontrado nada |
| 3143 | The job ended before it was done. Check again to see what is left. | La tarea acabó antes de completarse. Vuelve a comprobar para ver qué queda. |
| 3145 | The list holds the first {limit} places. The repair takes all {n}. | La lista muestra las primeras {limit} posiciones. La reparación abarca las {n}. |
| 3146 | JRiver had another address then. Continue and Undo make sure first that this is still the same JRiver library. | JRiver tenía entonces otra dirección. Al continuar o deshacer, primero se comprueba que sigue siendo la misma biblioteca de JRiver. |
| 3148 | 1 · {n} playlist that changed in JRiver since stays as it is.<br>2 · {n} playlists that changed in JRiver since stay as they are.<br>1 000 000 · {n} playlists that changed in JRiver since stay as they are. | 1 · {n} lista que cambió después en JRiver se queda como está.<br>2 · {n} listas que cambiaron después en JRiver se quedan como están.<br>1 000 000 · {n} de listas que cambiaron después en JRiver se quedan como están. |
| 3149 | 1 · {n} playlist was not repaired.<br>2 · {n} playlists were not repaired.<br>1 000 000 · {n} playlists were not repaired. | 1 · {n} lista no se reparó.<br>2 · {n} listas no se repararon.<br>1 000 000 · {n} de listas no se repararon. |
| 3150 | 1 · Rebuilt {n} playlist as it was.<br>2 · Rebuilt {n} playlists as they were.<br>1 000 000 · Rebuilt {n} playlists as they were. | 1 · Se reconstruyó {n} lista tal como estaba.<br>2 · Se reconstruyeron {n} listas tal como estaban.<br>1 000 000 · Se reconstruyeron {n} de listas tal como estaban. |
| 3151 | Songs are missing now in: {names} | Ahora faltan canciones en: {names} |
| 3152 | The repair of {when} stopped before it was done. | La reparación ({when}) se detuvo antes de terminar. |
| 3153 | As before the repair | Como antes de la reparación |
| 3154 | The Undo was cancelled in Activity. Check again to see what it put back. | La restauración se canceló en Actividad. Vuelve a comprobar para ver qué se restauró. |
| 3155 | This repair is undone already. | Esta reparación ya se deshizo. |
| 3156 | Songs in their order | Canciones en su orden |
| 3157 | 1 · {n} place repaired<br>2 · {n} places repaired<br>1 000 000 · {n} places repaired | 1 · {n} posición reparada<br>2 · {n} posiciones reparadas<br>1 000 000 · {n} de posiciones reparadas |
| 3158 | The Undo isn't finished. Undo again to finish it. | La restauración no ha terminado. Vuelve a deshacer para completarla. |
| 3159 | Only a part of its songs | Solo una parte de sus canciones |
| 3160 | The repair of {when} | La reparación ({when}) |
| 3161 | Not checked, because an earlier change stopped halfway: {names}. Continue or undo that one first. | Sin comprobar porque un cambio anterior se detuvo a medias: {names}. Primero, continúalo o deshazlo. |
| 3162 | The copy at this place was removed, and the playlist holds the copy you kept already. The place goes. | La copia de esta posición se retiró y la lista ya contiene la copia que conservaste. La posición se quita. |
| 3163 | Clean can't leave a song out: Kodi removes every song whose file is gone. Tick them all, or don't run it. | La limpieza no puede dejar fuera ninguna canción: Kodi quita todas las canciones cuyo archivo ya no existe. Márcalas todas o no la ejecutes. |
| 3164 | 1 · Remove {n} song from Kodi…<br>2 · Remove {n} songs from Kodi…<br>1 000 000 · Remove {n} songs from Kodi… | 1 · Quitar {n} canción de Kodi…<br>2 · Quitar {n} canciones de Kodi…<br>1 000 000 · Quitar {n} de canciones de Kodi… |
| 3165 | Clean is library-wide and has no Undo. Kodi removes every song whose file it can't find when Clean runs, and can't put them back: also songs beyond the ones listed here, and every song on a share that Kodi can't reach then. BeatNeat saves the ratings and plays of the listed songs only. | La limpieza de Kodi («Clean library») abarca toda la biblioteca y no se puede deshacer. Kodi quita todas las canciones cuyo archivo no encuentre cuando se ejecute la limpieza y no puede restaurarlas: también canciones que no están en esta lista y todas las canciones de un recurso compartido al que Kodi no pueda acceder en ese momento. BeatNeat solo guarda las valoraciones y las reproducciones de las canciones de la lista. |
| 3166 | 1 · Kodi removed {n} song.<br>2 · Kodi removed {n} songs.<br>1 000 000 · Kodi removed {n} songs. | 1 · Kodi quitó {n} canción.<br>2 · Kodi quitó {n} canciones.<br>1 000 000 · Kodi quitó {n} de canciones. |
| 3167 | Nothing is ticked for you, because there is no Undo. Clean takes all these songs or none. | No hay nada marcado de antemano porque no se puede deshacer. La limpieza abarca todas estas canciones o ninguna. |
| 3168 | There is no Undo: Kodi can't put removed songs back. | No se puede deshacer: Kodi no puede restaurar las canciones quitadas. |
| 3171 | Ask Kodi to clean its whole library: every song whose file it can't find then, also songs that aren't listed here. | Pedir a Kodi que limpie toda su biblioteca: todas las canciones cuyo archivo no encuentre en ese momento, también las que no están en esta lista. |
| 3172 | 1 · Kodi removes {n} song from {device}, with its rating and plays. It also removes songs beyond this one if their files are gone by then, and every song on a share that Kodi can't reach then. BeatNeat saves the rating and plays of the listed song only.<br>2 · Kodi removes {n} songs from {device}, with their ratings and plays. It also removes songs beyond these if their files are gone by then, and every song on a share that Kodi can't reach then. BeatNeat saves the ratings and plays of the listed songs only.<br>1 000 000 · Kodi removes {n} songs from {device}, with their ratings and plays. It also removes songs beyond these if their files are gone by then, and every song on a share that Kodi can't reach then. BeatNeat saves the ratings and plays of the listed songs only. | 1 · Kodi quita {n} canción de {device}, con su valoración y sus reproducciones. También quita otras canciones si sus archivos ya no existen para entonces, y todas las canciones de un recurso compartido al que Kodi no pueda acceder en ese momento. BeatNeat solo guarda la valoración y las reproducciones de la canción de la lista.<br>2 · Kodi quita {n} canciones de {device}, con sus valoraciones y reproducciones. También quita otras canciones si sus archivos ya no existen para entonces, y todas las canciones de un recurso compartido al que Kodi no pueda acceder en ese momento. BeatNeat solo guarda las valoraciones y las reproducciones de las canciones de la lista.<br>1 000 000 · Kodi quita {n} de canciones de {device}, con sus valoraciones y reproducciones. También quita otras canciones si sus archivos ya no existen para entonces, y todas las canciones de un recurso compartido al que Kodi no pueda acceder en ese momento. BeatNeat solo guarda las valoraciones y las reproducciones de las canciones de la lista. |
| 3173 | I understand that Kodi's Clean has no Undo | Entiendo que la limpieza de Kodi no se puede deshacer |
| 3174 | Remove the songs whose files are gone from Kodi. There is no Undo. | Quita de Kodi las canciones cuyos archivos ya no existen. No se puede deshacer. |
| 3175 | Every folder you ticked changed since the check. Check again. | Todas las carpetas que marcaste cambiaron desde la comprobación. Vuelve a comprobar. |
| 3177 | 1 · {n} cover is left out, because its folder changed since the check: {names}.<br>2 · {n} covers are left out, because their folders changed since the check: {names}.<br>1 000 000 · {n} covers are left out, because their folders changed since the check: {names}. | 1 · Se omite {n} carátula porque su carpeta cambió desde la comprobación: {names}.<br>2 · Se omiten {n} carátulas porque sus carpetas cambiaron desde la comprobación: {names}.<br>1 000 000 · Se omiten {n} de carátulas porque sus carpetas cambiaron desde la comprobación: {names}. |
| 3178 | 1 · Saved and verified {done} of {n} cover.<br>2 · Saved and verified {done} of {n} covers.<br>1 000 000 · Saved and verified {done} of {n} covers. | 1 · Guardado y verificado: {done} de {n} carátula.<br>2 · Guardado y verificado: {done} de {n} carátulas.<br>1 000 000 · Guardado y verificado: {done} de {n} de carátulas. |
| 3179 | After that, refresh the folder in Cached pictures. Kodi shows the songs' own pictures again after it scans the folder. | Después, actualiza la carpeta en «Imágenes en caché». Kodi vuelve a mostrar las imágenes propias de las canciones cuando analiza la carpeta. |
| 3180 | It is not known whether the cover was saved. Check Activity before you try again. | No se sabe si la carátula se guardó. Consulta Actividad antes de volver a intentarlo. |
| 3181 | Whole folders are gone. Tick above the list that they were really deleted, or connect their drive and check again. | Faltan carpetas enteras. Marca encima de la lista que se eliminaron de verdad, o conecta su unidad y vuelve a comprobar. |
| 3182 | Is a drive off? Then connect it and check again: Kodi can't put these songs back. | ¿Hay una unidad desconectada? Entonces conéctala y vuelve a comprobar: Kodi no puede restaurar estas canciones. |
| 3185 | This folder was really deleted | Esta carpeta se eliminó de verdad |
| 3186 | These folders were really deleted | Estas carpetas se eliminaron de verdad |
| 3187 | 1 · No files found at Kodi's paths in {n} folder. Check the folder and its drive.<br>2 · No files found at Kodi's paths in {n} folders. Check the folders and their drives.<br>1 000 000 · No files found at Kodi's paths in {n} folders. Check the folders and their drives. | 1 · No se encontraron archivos en las rutas de Kodi en {n} carpeta. Comprueba la carpeta y la unidad.<br>2 · No se encontraron archivos en las rutas de Kodi en {n} carpetas. Comprueba las carpetas y las unidades.<br>1 000 000 · No se encontraron archivos en las rutas de Kodi en {n} carpetas. Comprueba las carpetas y las unidades. |
| 3190 | 1 · No files found at Kodi's paths in {n} small folder ({songs}). Check the folder and its drive.<br>2 · No files found at Kodi's paths in {n} small folders ({songs}). Check the folders and their drives.<br>1 000 000 · No files found at Kodi's paths in {n} small folders ({songs}). Check the folders and their drives. | 1 · No se encontraron archivos en las rutas de Kodi en {n} carpeta pequeña ({songs}). Comprueba la carpeta y la unidad.<br>2 · No se encontraron archivos en las rutas de Kodi en {n} carpetas pequeñas ({songs}). Comprueba las carpetas y las unidades.<br>1 000 000 · No se encontraron archivos en las rutas de Kodi en {n} carpetas pequeñas ({songs}). Comprueba las carpetas y las unidades. |
| 3191 | 1 · and {n} smaller folder ({songs})<br>2 · and {n} smaller folders ({songs})<br>1 000 000 · and {n} smaller folders ({songs}) | 1 · y {n} carpeta de menor tamaño ({songs})<br>2 · y {n} carpetas de menor tamaño ({songs})<br>1 000 000 · y {n} de carpetas de menor tamaño ({songs}) |
| 3197 | Kodi can't find this file any more, so Clean removes the song from Kodi's library. | Kodi ya no encuentra este archivo, así que la limpieza quita la canción de la biblioteca de Kodi. |
| 3198 | BeatNeat saves its rating and plays first. Kodi can't put the song back. | BeatNeat guarda antes su valoración y sus reproducciones. Kodi no puede recuperar la canción. |
| 3199 | This folder has another picture. The confirmation shows both before you replace it. | Esta carpeta tiene otra imagen. La confirmación muestra las dos antes de que la sustituyas. |
| 3200 | 1 · {n} write is left out: its files or its servers changed since the check.<br>2 · {n} writes are left out: their files or their servers changed since the check.<br>1 000 000 · {n} writes are left out: their files or their servers changed since the check. | 1 · Se omite {n} escritura: sus archivos o sus servidores cambiaron desde la comprobación.<br>2 · Se omiten {n} escrituras: sus archivos o sus servidores cambiaron desde la comprobación.<br>1 000 000 · Se omiten {n} de escrituras: sus archivos o sus servidores cambiaron desde la comprobación. |
| 3204 | This list was sent already. Check again to see what is left. | Esta lista ya se envió. Vuelve a comprobar para ver qué queda. |
| 3206 | A change isn't finished yet | Un cambio aún no ha terminado |
| 3207 | This change of Plex did not finish, and how far it came was not recorded. Plex may have received some of it. Preview it again to see what is left. | Este cambio en Plex no terminó y no se registró hasta dónde llegó. Es posible que Plex haya recibido una parte. Vuelve a abrir la vista previa para ver qué falta. |
| 3208 | An update of Plex started, and its end is not recorded yet. Plex may have received some of the changes. | Empezó una actualización de Plex y su final aún no está registrado. Es posible que Plex haya recibido algunos de los cambios. |
| 3209 | Plex synchronization stopped before it finished; media files were unchanged. Plex may have received some of the changes. Compare again to see what is left. | La sincronización con Plex se detuvo antes de terminar; los archivos multimedia quedaron sin cambios. Es posible que Plex haya recibido algunos de los cambios. Vuelve a comparar para ver qué falta. |
| 3210 | Plex synchronization did not finish, and how far it came was not recorded. Plex may have received some of the changes. Compare again to see what is left. | La sincronización con Plex no terminó y no se registró hasta dónde llegó. Es posible que Plex haya recibido algunos de los cambios. Vuelve a comparar para ver qué falta. |
| 3240 | As before the write | Como antes de la escritura |
| 3242 | Plex Sync verified | Sincronización con Plex verificada |
| 3243 | Plex Sync finished | Sincronización con Plex terminada |
| 3244 | 1 · Plex Sync finished, but {n} track still needs you<br>2 · Plex Sync finished, but {n} tracks still need you<br>1 000 000 · Plex Sync finished, but {n} tracks still need you | 1 · Sincronización con Plex terminada, pero {n} pista sigue pendiente<br>2 · Sincronización con Plex terminada, pero {n} pistas siguen pendientes<br>1 000 000 · Sincronización con Plex terminada, pero {n} de pistas siguen pendientes |
| 3245 | Plex Sync cancelled · Plex already has {counts} | Sincronización con Plex cancelada · Plex ya ha recibido {counts} |
| 3250 | 1 · {n} request failure<br>2 · {n} request failures<br>1 000 000 · {n} request failures | 1 · {n} solicitud fallida<br>2 · {n} solicitudes fallidas<br>1 000 000 · {n} de solicitudes fallidas |
| 3252 | 1 · {n} direct update completed.<br>2 · {n} direct updates completed.<br>1 000 000 · {n} direct updates completed. | 1 · Se completó {n} actualización directa.<br>2 · Se completaron {n} actualizaciones directas.<br>1 000 000 · Se completaron {n} de actualizaciones directas. |
| 3253 | 1 · {n} track is still missing or different in Plex.<br>2 · {n} tracks are still missing or different in Plex.<br>1 000 000 · {n} tracks are still missing or different in Plex. | 1 · {n} pista aún falta en Plex o es distinta allí.<br>2 · {n} pistas aún faltan en Plex o son distintas allí.<br>1 000 000 · {n} de pistas aún faltan en Plex o son distintas allí. |
| 3261 | There is no automatic Undo, because Plex can't split a merged album reliably. BeatNeat's record keeps the old albums, so you can check the merge or split it by hand in Plex Web. | No se puede deshacer automáticamente, porque Plex no puede dividir de forma fiable un álbum fusionado. El registro de BeatNeat conserva los álbumes anteriores, así que puedes comprobar la fusión o dividir el álbum a mano en Plex Web. |
| 3281 | There is no Undo: Kodi can't put a forgotten picture back. | No se puede deshacer: Kodi no puede restaurar una imagen olvidada. |
| 3283 | 1 · Kodi forgets the pictures it keeps of {n} file on {device}. It reads the file again the next time it shows it.<br>2 · Kodi forgets the pictures it keeps of {n} files on {device}. It reads the files again the next time it shows them.<br>1 000 000 · Kodi forgets the pictures it keeps of {n} files on {device}. It reads the files again the next time it shows them. | 1 · Kodi olvida las imágenes que guarda de {n} archivo en {device}. Volverá a leer el archivo la próxima vez que lo muestre.<br>2 · Kodi olvida las imágenes que guarda de {n} archivos en {device}. Volverá a leer los archivos la próxima vez que los muestre.<br>1 000 000 · Kodi olvida las imágenes que guarda de {n} de archivos en {device}. Volverá a leer los archivos la próxima vez que los muestre. |
| 3287 | Undo brings the earlier record back while the file stays as it is now. Your music stays untouched. | «Deshacer» restaura el registro anterior y el archivo se queda como está ahora. Tu música no cambia. |
| 3288 | 1 · {n} file was accepted on {when}. Undo brings its earlier record back.<br>2 · {n} files were accepted on {when}. Undo brings their earlier records back.<br>1 000 000 · {n} files were accepted on {when}. Undo brings their earlier records back. | 1 · Se aceptó {n} archivo el {when}. «Deshacer» restaura su registro anterior.<br>2 · Se aceptaron {n} archivos el {when}. «Deshacer» restaura sus registros anteriores.<br>1 000 000 · Se aceptaron {n} de archivos el {when}. «Deshacer» restaura sus registros anteriores. |
| 3293 | Compared by size only: a damaged song that kept its size is not noticed. To compare the contents too, choose By size and SHA-256 in Settings. | Solo se comparó el tamaño: una canción dañada que conserva su tamaño pasa inadvertida. Para comparar también el contenido, elige «Por tamaño y SHA-256» en Ajustes. |
| 3294 | BeatNeat removed {path} as a duplicate, and it can't check that the copy it kept still has the whole song. If you can, listen to that copy to the end. | BeatNeat retiró {path} como duplicado y no puede comprobar que la copia conservada aún tenga la canción entera. Si puedes, escucha esa copia hasta el final. |
| 3295 | BeatNeat changed or removed {path}, and it can't check that the song is whole. The original is gone, or another program changed the song since. If you still have it, listen to it to the end. | BeatNeat modificó o quitó {path} y no puede comprobar que la canción esté entera. El original ya no está, u otro programa cambió después la canción. Si aún la tienes, escúchala hasta el final. |
| 3296 | 1 · {n} file may be back, but its restore did not end. Look in Activity.<br>2 · {n} files may be back, but their restore did not end. Look in Activity.<br>1 000 000 · {n} files may be back, but their restore did not end. Look in Activity. | 1 · Es posible que {n} archivo haya vuelto, pero su restauración no terminó. Consulta Actividad.<br>2 · Es posible que {n} archivos hayan vuelto, pero su restauración no terminó. Consulta Actividad.<br>1 000 000 · Es posible que {n} de archivos hayan vuelto, pero su restauración no terminó. Consulta Actividad. |
| 3297 | No move, removal or change by BeatNeat explains these files. | Ningún traslado, retirada o cambio de BeatNeat explica estos archivos. |
| 3298 | Tick it to bring it back. BeatNeat removed it on purpose, so it is never ticked for you. | Márcalo para recuperarlo. BeatNeat lo quitó a propósito, así que nunca lo marca por ti. |
| 3299 | BeatNeat cannot restore this file from the backup. There is no verified recovery copy. | BeatNeat no puede restaurar este archivo desde la copia de seguridad. No hay una copia de recuperación verificada. |
| 3300 | BeatNeat removed it as a duplicate, but the copy that was kept has changed since. | BeatNeat lo retiró como duplicado, pero la copia que se conservó ha cambiado desde entonces. |
| 3301 | BeatNeat removed it as a duplicate, and can't check that the copy it kept has the song. | BeatNeat lo retiró como duplicado y no puede comprobar que la copia conservada tenga la canción. |
| 3302 | BeatNeat changed or removed it, and can't check that it is whole. | BeatNeat lo modificó o lo quitó, y no puede comprobar que esté entero. |
| 3303 | A file is still at this place, so nothing is restored over it. Compare it with the backup copy first. | En este lugar aún hay un archivo, así que no se restaura nada encima. Compáralo primero con la copia de seguridad. |
| 3304 | No file came back. Nothing was written. | No se recuperó ningún archivo. No se escribió nada. |
| 3305 | 1 · {n} file was not restored yet and is still ticked.<br>2 · {n} files were not restored yet and are still ticked.<br>1 000 000 · {n} files were not restored yet and are still ticked. | 1 · {n} archivo aún no se ha restaurado y sigue marcado.<br>2 · {n} archivos aún no se han restaurado y siguen marcados.<br>1 000 000 · {n} de archivos aún no se han restaurado y siguen marcados. |
| 3306 | 1 · {n} file was not tried, because the restore stops after a failure. It is still ticked: choose Restore to go on.<br>2 · {n} files were not tried, because the restore stops after a failure. They are still ticked: choose Restore to go on.<br>1 000 000 · {n} files were not tried, because the restore stops after a failure. They are still ticked: choose Restore to go on. | 1 · No se intentó con {n} archivo, porque la restauración se detiene tras un fallo. Sigue marcado: elige Restaurar para continuar.<br>2 · No se intentó con {n} archivos, porque la restauración se detiene tras un fallo. Siguen marcados: elige Restaurar para continuar.<br>1 000 000 · No se intentó con {n} de archivos, porque la restauración se detiene tras un fallo. Siguen marcados: elige Restaurar para continuar. |
| 3307 | 1 · {n} file was not undone:<br>2 · {n} files were not undone:<br>1 000 000 · {n} files were not undone: | 1 · No se deshizo el cambio de {n} archivo:<br>2 · No se deshicieron los cambios de {n} archivos:<br>1 000 000 · No se deshicieron los cambios de {n} de archivos: |
| 3308 | {file} is not restored. {reason} | {file} no se restaura. {reason} |
| 3309 | 1 · {n} file was not undone. The reason is below.<br>2 · {n} files were not undone. The reasons are below.<br>1 000 000 · {n} files were not undone. The reasons are below. | 1 · No se deshizo el cambio de {n} archivo. El motivo está abajo.<br>2 · No se deshicieron los cambios de {n} archivos. Los motivos están abajo.<br>1 000 000 · No se deshicieron los cambios de {n} de archivos. Los motivos están abajo. |
| 3310 | 1 · {n} file left the Library, but its Undo is not finished yet:<br>2 · {n} files left the Library, but their Undo is not finished yet:<br>1 000 000 · {n} files left the Library, but their Undo is not finished yet: | 1 · {n} archivo salió de la biblioteca, pero aún no ha terminado de deshacerse:<br>2 · {n} archivos salieron de la biblioteca, pero aún no han terminado de deshacerse:<br>1 000 000 · {n} de archivos salieron de la biblioteca, pero aún no han terminado de deshacerse: |
| 3311 | BeatNeat has no record of its removal any more. | BeatNeat ya no tiene registro de su retirada. |
| 3312 | The Library still has the file from before it was saved. Scan it, then undo again. | La biblioteca aún tiene el archivo de antes de guardarlo. Analízalo y vuelve a deshacer. |
| 3313 | 1 · BeatNeat gives up the earlier record. It can't tell any more whether this file was damaged before.<br>2 · BeatNeat gives up the earlier records. It can't tell any more whether these files were damaged before.<br>1 000 000 · BeatNeat gives up the earlier records. It can't tell any more whether these files were damaged before. | 1 · BeatNeat descarta el registro anterior. Ya no podrá saber si este archivo se había dañado antes.<br>2 · BeatNeat descarta los registros anteriores. Ya no podrá saber si estos archivos se habían dañado antes.<br>1 000 000 · BeatNeat descarta los registros anteriores. Ya no podrá saber si estos archivos se habían dañado antes. |
| 3314 | 1 · Undo brings the earlier record back. The file stays as it is now.<br>2 · Undo brings the earlier records back. The files stay as they are now.<br>1 000 000 · Undo brings the earlier records back. The files stay as they are now. | 1 · «Deshacer» recupera el registro anterior. El archivo se queda como está ahora.<br>2 · «Deshacer» recupera los registros anteriores. Los archivos se quedan como están ahora.<br>1 000 000 · «Deshacer» recupera los registros anteriores. Los archivos se quedan como están ahora. |
| 3315 | 1 · {n} file is not undone yet. Its new record stays until you choose Undo again.<br>2 · {n} files are not undone yet. Their new records stay until you choose Undo again.<br>1 000 000 · {n} files are not undone yet. Their new records stay until you choose Undo again. | 1 · Aún no se ha deshecho en {n} archivo. Su registro nuevo se conserva hasta que vuelvas a elegir Deshacer.<br>2 · Aún no se ha deshecho en {n} archivos. Sus registros nuevos se conservan hasta que vuelvas a elegir Deshacer.<br>1 000 000 · Aún no se ha deshecho en {n} de archivos. Sus registros nuevos se conservan hasta que vuelvas a elegir Deshacer. |
| 3316 | BeatNeat knows only that the file was saved after its record was made. It can't tell whether the song was damaged or cut short. After this, it will not notice damage that is there now. | BeatNeat solo sabe que el archivo se guardó después de crear su registro. No puede saber si la canción se dañó o se cortó. A partir de ahora no detectará los daños que ya tenga. |
| 3317 | The file was saved after its record was made, and the record has no sound to compare with. BeatNeat can't tell a normal save from damage. | El archivo se guardó después de crear su registro, y el registro no tiene audio con el que comparar. BeatNeat no puede distinguir un guardado normal de un daño. |
| 3318 | Saved after the record was made, and the record has no sound to compare with. Damage would not be noticed. | Se guardó después de crear el registro, y el registro no tiene audio con el que comparar. No se detectaría un daño. |
| 3319 | No record was replaced. | No se sustituyó ningún registro. |
| 3346 | Puts back the original of each file from the recovery folder. | Restaura el original de cada archivo desde la carpeta de recuperación. |
| 3347 | Check only reads. It compares the fingerprints and marks nothing for removal. | La comprobación solo lee. Compara las huellas y no marca nada para retirar. |
| 3348 | Groups you decided. Nothing moves until you press Remove and confirm. | Grupos que ya has decidido. No se mueve nada hasta que pulses Retirar y confirmes. |
| 3349 | 1 · Moved {n} copy, then the removal ended early: {detail}<br>2 · Moved {n} copies, then the removal ended early: {detail}<br>1 000 000 · Moved {n} copies, then the removal ended early: {detail} | 1 · Se movió {n} copia y después la retirada terminó antes de tiempo: {detail}<br>2 · Se movieron {n} copias y después la retirada terminó antes de tiempo: {detail}<br>1 000 000 · Se movieron {n} de copias y después la retirada terminó antes de tiempo: {detail} |
| 3350 | Something about the copies differs, so listen before you remove one. Not decided yet. | Hay alguna diferencia entre las copias, así que escúchalas antes de retirar una. Aún sin decidir. |
| 3351 | Lost with {name}: {what}. | Se pierde con {name}: {what}. |
| 3352 | 1 · {n} more copy loses something too.<br>2 · {n} more copies lose something too.<br>1 000 000 · {n} more copies lose something too. | 1 · {n} copia más también pierde algo.<br>2 · {n} copias más también pierden algo.<br>1 000 000 · {n} de copias más también pierden algo. |
| 3353 | Ratings, plays and labels of the copies that go are lost: Settings does not pass them on. | Se pierden las valoraciones, las reproducciones y las etiquetas de Plex de las copias que se retiran: según Ajustes, no se traspasan. |
| 3354 | Decided: keep {stay}, remove {n}. Nothing moves until you confirm. | Decidido: conservar {stay}, retirar {n}. No se mueve nada hasta que confirmes. |
| 3355 | Measure the sound of these copies first. BeatNeat needs it to suggest which one to keep. | Mide primero el sonido de estas copias para que BeatNeat pueda sugerirte cuál conservar. |
| 3356 | Nothing was moved: the recovery settings changed meanwhile. Press Remove again. | No se movió nada: mientras tanto cambiaron los ajustes de recuperación. Vuelve a pulsar Retirar. |
| 3357 | The paused removal can't go on after the update. The groups left were not touched. Check again to remove their copies. | La retirada en pausa no puede continuar tras la actualización. Los grupos que faltaban no se han tocado. Vuelve a comprobar para retirar sus copias. |
| 3358 | The removal could not be planned: {detail} Nothing was moved. | No se pudo preparar la retirada: {detail} No se movió nada. |
| 3359 | the recovery folder can't be reached now | ahora no se puede acceder a la carpeta de recuperación |
| 3360 | its copy in the recovery folder is missing | falta su copia en la carpeta de recuperación |
| 3361 | The removal could not start: {detail} No copy was moved now. | No se pudo iniciar la retirada: {detail} Ahora no se movió ninguna copia. |
| 3362 | Mark this copy for removal. Nothing moves until you confirm. (R) | Marca esta copia para retirarla. No se mueve nada hasta que confirmes. (R) |
| 3363 | 1 · Moved {n} copy to the recovery folder and the Windows Recycle Bin. The copies you kept stay where they are.<br>2 · Moved {n} copies to the recovery folder and the Windows Recycle Bin. The copies you kept stay where they are.<br>1 000 000 · Moved {n} copies to the recovery folder and the Windows Recycle Bin. The copies you kept stay where they are. | 1 · Se movió {n} copia a la carpeta de recuperación y a la Papelera de reciclaje de Windows. Las copias que conservaste se quedan donde están.<br>2 · Se movieron {n} copias a la carpeta de recuperación y a la Papelera de reciclaje de Windows. Las copias que conservaste se quedan donde están.<br>1 000 000 · Se movieron {n} de copias a la carpeta de recuperación y a la Papelera de reciclaje de Windows. Las copias que conservaste se quedan donde están. |
| 3364 | Copy the file to the recovery folder and verify the copy before the file leaves its folder. | Copiar el archivo a la carpeta de recuperación y verificar la copia antes de que el archivo salga de su carpeta. |
| 3365 | It was not checked for damage. | No se ha comprobado si tiene daños. |
| 3366 | 1 · Marked {n} copy in sure groups. Look through Decided, then press Remove.<br>2 · Marked {n} copies in sure groups. Look through Decided, then press Remove.<br>1 000 000 · Marked {n} copies in sure groups. Look through Decided, then press Remove. | 1 · Se marcó {n} copia en grupos seguros. Repasa «Decididos» y después pulsa Retirar.<br>2 · Se marcaron {n} copias en grupos seguros. Repasa «Decididos» y después pulsa Retirar.<br>1 000 000 · Se marcaron {n} de copias en grupos seguros. Repasa «Decididos» y después pulsa Retirar. |
| 3367 | Copies in the Windows Recycle Bin can only be restored there. Undo does not bring them back. | Las copias de la Papelera de reciclaje de Windows solo se pueden restaurar allí. «Deshacer» no las recupera. |
| 3368 | The places in Plex playlists stay with the copy you keep, also after Undo. | Las posiciones en las listas de Plex se quedan con la copia que conservas, también después de deshacer. |
| 3369 | Undo puts the copies back in their folders. It is on this page and in Activity. | «Deshacer» devuelve las copias a sus carpetas. Está en esta página y en Actividad. |
| 3370 | Undo moves the restored files back to the recovery folder and gives playlists, ratings and Plex back what the restore changed. A file that changes until then stays. | «Deshacer» devuelve los archivos restaurados a la carpeta de recuperación y revierte lo que la restauración cambió en las listas, las valoraciones y Plex. Si un archivo cambia antes, se queda donde está. |
| 3371 | Checks which files of the latest restore can go back to the recovery folder, then asks once. Restores made before this version have no Undo. | Comprueba qué archivos de la última restauración pueden volver a la carpeta de recuperación y pide una sola confirmación. Las restauraciones hechas antes de esta versión no se pueden deshacer. |
| 3372 | This restore can't be undone now. {reason} | Ahora no se puede deshacer esta restauración. {reason} |
| 3373 | The Undo could not start. The restored files stay in the Library. | No se pudo empezar a deshacer la restauración. Los archivos restaurados se quedan en la biblioteca. |
| 3374 | 1 · {n} file has no other copy in the Library. After the Undo it exists only in the recovery folder.<br>2 · {n} files have no other copy in the Library. After the Undo they exist only in the recovery folder.<br>1 000 000 · {n} files have no other copy in the Library. After the Undo they exist only in the recovery folder. | 1 · {n} archivo no tiene otra copia en la biblioteca. Después de deshacer, solo existirá en la carpeta de recuperación.<br>2 · {n} archivos no tienen otra copia en la biblioteca. Después de deshacer, solo existirán en la carpeta de recuperación.<br>1 000 000 · {n} de archivos no tienen otra copia en la biblioteca. Después de deshacer, solo existirán en la carpeta de recuperación. |
| 3375 | Copy each file to the recovery folder, verify it, then remove it from the Library. | Copiar cada archivo a la carpeta de recuperación, verificarlo y después quitarlo de la biblioteca. |
| 3376 | Stopped. Undo again for the files that are left. | Detenido. Vuelve a deshacer para los archivos que faltan. |
| 3377 | 1 · {n} file goes back to the recovery folder. Playlists, ratings and Plex return to what they were before the restore.<br>2 · {n} files go back to the recovery folder. Playlists, ratings and Plex return to what they were before the restore.<br>1 000 000 · {n} files go back to the recovery folder. Playlists, ratings and Plex return to what they were before the restore. | 1 · {n} archivo vuelve a la carpeta de recuperación. Las listas, las valoraciones y Plex quedan como estaban antes de la restauración.<br>2 · {n} archivos vuelven a la carpeta de recuperación. Las listas, las valoraciones y Plex quedan como estaban antes de la restauración.<br>1 000 000 · {n} de archivos vuelven a la carpeta de recuperación. Las listas, las valoraciones y Plex quedan como estaban antes de la restauración. |
| 3378 | 1 · Undo the restore of {n} file<br>2 · Undo the restore of {n} files<br>1 000 000 · Undo the restore of {n} files | 1 · Deshacer la restauración de {n} archivo<br>2 · Deshacer la restauración de {n} archivos<br>1 000 000 · Deshacer la restauración de {n} de archivos |
| 3379 | 1 · {n} file left the Library. BeatNeat finishes its record at the next start.<br>2 · {n} files left the Library. BeatNeat finishes their records at the next start.<br>1 000 000 · {n} files left the Library. BeatNeat finishes their records at the next start. | 1 · {n} archivo salió de la biblioteca. BeatNeat completará su registro en el siguiente arranque.<br>2 · {n} archivos salieron de la biblioteca. BeatNeat completará sus registros en el siguiente arranque.<br>1 000 000 · {n} de archivos salieron de la biblioteca. BeatNeat completará sus registros en el siguiente arranque. |
| 3380 | 1 · {n} file left the Library. Restart the background server, not this window, to finish its record.<br>2 · {n} files left the Library. Restart the background server, not this window, to finish their records.<br>1 000 000 · {n} files left the Library. Restart the background server, not this window, to finish their records. | 1 · {n} archivo salió de la biblioteca. Para completar su registro, reinicia el servidor en segundo plano, no esta ventana.<br>2 · {n} archivos salieron de la biblioteca. Para completar sus registros, reinicia el servidor en segundo plano, no esta ventana.<br>1 000 000 · {n} de archivos salieron de la biblioteca. Para completar sus registros, reinicia el servidor en segundo plano, no esta ventana. |
| 3381 | 1 · {n} more file waited and is still in the Library. Undo again after the restart.<br>2 · {n} more files waited and are still in the Library. Undo again after the restart.<br>1 000 000 · {n} more files waited and are still in the Library. Undo again after the restart. | 1 · {n} archivo más quedó en espera y sigue en la biblioteca. Vuelve a deshacer después del reinicio.<br>2 · {n} archivos más quedaron en espera y siguen en la biblioteca. Vuelve a deshacer después del reinicio.<br>1 000 000 · {n} de archivos más quedaron en espera y siguen en la biblioteca. Vuelve a deshacer después del reinicio. |
| 3382 | Removed with each cut: ReplayGain and Sound Check values and a stored AcoustID fingerprint. MP3s lose whole frames only. FLAC is encoded again without loss. | Con cada corte se quitan los valores de ReplayGain y Sound Check y la huella de AcoustID guardada. Los MP3 solo pierden tramas enteras. FLAC se vuelve a codificar sin pérdida. |
| 3383 | Original is back | Original restaurado |
| 3384 | Not finished yet | Aún sin terminar |
| 3516 | A file is still at this place, so nothing is restored over it. | En este lugar aún hay un archivo, así que no se restaura nada encima. |
| 3517 | The copy you kept may still have ratings or tags of the restored one. | Es posible que la copia que conservaste aún tenga valoraciones o etiquetas de la restaurada. |
| 3546 | Check {artist} ({fields}) in Plex. | Revisa {artist} ({fields}) en Plex. |
| 3547 | The list kept changing. BeatNeat skipped the remaining changes. Compare again. | La lista cambió varias veces. BeatNeat omitió los cambios restantes. Vuelve a comparar. |
| 3548 | Skipped | Omitido |
| 3565 | Save this {provider} image for personal use in your own library. | Guardar esta imagen de {provider} en tu biblioteca para uso personal. |
| 3566 | Save the artist image from {provider}. | Guardar la imagen de artista de {provider}. |
| 3567 | Verify the exact artist and image. | Verificar el artista y la imagen exactos. |
| 3568 | Save any previous image for Undo. | Guardar la imagen anterior para Deshacer. |
| 3569 | Read back the result. | Volver a leer el resultado. |
| 3570 | Undo is available from the artist image receipt in Activity. | Deshacer está disponible en el comprobante de Actividad. |
| 3719 | CSV import summary | Resumen de la importación CSV |
| 3720 | 1 · Wrote tags for {count} track. Undo is in Activity.<br>2 · Wrote tags for {count} tracks. Undo is in Activity.<br>1 000 000 · Wrote tags for {count} tracks. Undo is in Activity. | 1 · Etiquetas escritas en {count} pista. Deshacer está en Actividad.<br>2 · Etiquetas escritas en {count} pistas. Deshacer está en Actividad.<br>1 000 000 · Etiquetas escritas en {count} de pistas. Deshacer está en Actividad. |
| 3721 | To leave out waiting songs, open a smaller CSV and preview it again. | Para omitir canciones pendientes, abre un CSV más pequeño y repite la vista previa. |
| 3722 | Cancelled. No tags were changed. {smaller} | Cancelado. No se cambiaron etiquetas. {smaller} |
| 3723 | 1 · Write tags for {count} track<br>2 · Write tags for {count} tracks<br>1 000 000 · Write tags for {count} tracks | 1 · Escribir etiquetas de {count} pista<br>2 · Escribir etiquetas de {count} pistas<br>1 000 000 · Escribir etiquetas de {count} de pistas |
| 3724 | Writes the listed tag values. A verified backup is kept for each track. | Escribe los valores indicados y conserva una copia verificada por pista. |
| 3725 | Verify each track again. | Verificar cada pista otra vez. |
| 3726 | Back up and journal the confirmed changes. | Guardar una copia y registrar los cambios confirmados. |
| 3727 | 1 · {count} row was refused. Open More to read each reason.<br>2 · {count} rows were refused. Open More to read each reason.<br>1 000 000 · {count} rows were refused. Open More to read each reason. | 1 · {count} fila rechazada. Motivos en Más.<br>2 · {count} filas rechazadas. Motivos en Más.<br>1 000 000 · {count} de filas rechazadas. Motivos en Más. |
| 3728 | One Undo in Activity restores the batch. | Deshacer en Actividad restaura todo el lote en un paso. |
| 3729 | Nothing was written: the confirmation was closed. | No se escribió nada: se cerró la confirmación. |
| 3962 | I have permission to use this {provider} image in my own library. | Tengo permiso para usar esta imagen de {provider} en mi biblioteca personal. |
| 3963 | The licence restricts saving this image. Choose another image. | La licencia limita el guardado. Elige otra imagen. |
| 3964 | Discovery only. Choose an image with a stated reuse licence. | Solo consulta. Elige una imagen con licencia de reutilización indicada. |
| 3965 | Confirm personal use before previewing this image. | Confirma el uso personal antes de la vista previa. |
| 3966 | Preview the selected artist image before saving. | Revisa la imagen elegida antes de guardarla. |
| 3967 | Preview the updated choice before saving. | Revisa la nueva selección antes de guardarla. |
| 3968 | Preview the image before saving. | Revisa la imagen antes de guardarla. |
| 3969 | The image choice changed. Preview it again before saving. | La selección cambió. Revísala de nuevo antes de guardar. |
| 3970 | Restore the artist image that was here before this write. | Restaurar la imagen de artista anterior. |
| 3971 | Verify the current image. | Verificar la imagen actual. |
| 3972 | Save a recovery copy and restore the previous state. | Guardar una copia y restaurar el estado anterior. |
| 3973 | The image or destination changed. Preview it again. | Cambió la imagen o el destino. Repite la vista previa. |
| 4100 | Kept by you | Conservada por ti |
| 4101 | Change {title} too. You kept its cover. | Cambiar también {title}. Conservaste su portada. |
| 4102 | 1 · {n} stays as you kept it<br>2 · {n} stay as you kept them<br>1 000 000 · {n} stay as you kept them | 1 · {n} queda como elegiste<br>2 · {n} quedan como elegiste<br>1 000 000 · {n} quedan como elegiste |
| 4103 | Some covers could not be checked. | No se pudieron comprobar todas las portadas. |
| 4104 | The highest ranked cover is marked. You still confirm. | Se marca la mejor valorada. Tú confirmas. |
| 4105 | 1 · {n} song gets this cover<br>2 · {n} songs get this cover<br>1 000 000 · {n} songs get this cover | 1 · {n} canción recibirá esta portada<br>2 · {n} canciones recibirán esta portada<br>1 000 000 · {n} canciones recibirán esta portada |

#### Ajustes

| N.º | Inglés | Borrador en español |
| ---: | --- | --- |
| 1576 | Database history only | Solo historial de la base de datos |
| 1577 | Delete Permanently (Not Recoverable) | Eliminar permanentemente (no recuperable) |
| 1578 | Move to Windows Recycle Bin (Recoverable) | Mover a la Papelera de reciclaje de Windows (recuperable) |
| 3537 | Cannot save the backup in {folder}. {reason} Try a writable folder such as {other}. | No se puede guardar la copia en {folder}. {reason} Prueba con una carpeta donde puedas escribir, como {other}. |
| 3538 | BeatNeat does not have permission to access the files. | BeatNeat no tiene permiso para acceder a los archivos. |
| 3539 | There is too little free space. | No hay suficiente espacio libre. |
| 3540 | A file or folder is unavailable. | Un archivo o una carpeta no está disponible. |
| 3541 | BeatNeat could not copy and verify the database. | BeatNeat no pudo copiar y verificar la base de datos. |
| 3542 | The backup needs {needed}. Only {free} is free in {folder}. Choose a folder with more room. | La copia necesita {needed}. Solo quedan {free} en {folder}. Elige una carpeta con más espacio. |
| 3543 | The recovery folder is full. | La carpeta de recuperación está llena. |
| 3544 | Files after this change · {needed} (limit {limit}) | Archivos tras el cambio · {needed} (límite {limit}) |
| 3545 | Space after this change · {needed} (limit {limit}) | Espacio tras el cambio · {needed} (límite {limit}) |
| 3549 | BeatNeat compares the songs at both places. Then it keeps your reviews, choices and history for the new place. No music file is changed. | BeatNeat compara las canciones en ambos lugares. Después conserva sus revisiones, sus elecciones y el historial para el nuevo lugar. No se cambia ningún archivo de música. |
| 3550 | This drive may only be disconnected. If it is, connect it again and change nothing here. | Puede que esta unidad solo esté desconectada. En ese caso, vuelva a conectarla y no cambie nada aquí. |
| 3551 | The old folder is gone for good. Its drive is not only disconnected. | La carpeta anterior ya no existe. Su unidad no está solo desconectada. |
| 3552 | 1 · Take over {n} song<br>2 · Take over {n} songs<br>1 000 000 · Take over {n} songs | 1 · Pasar {n} canción<br>2 · Pasar {n} canciones<br>1 000 000 · Pasar {n} canciones |
| 3553 | Undo gives the songs of {folder} their old place back in BeatNeat. No music file is changed. | Deshacer devuelve a las canciones de {folder} su lugar anterior en BeatNeat. No se cambia ningún archivo de música. |
| 3554 | 1 · {n} earlier change to these songs can't be undone any more after this. Its Undo only works at the old place.<br>2 · {n} earlier changes to these songs can't be undone any more after this. Their Undo only works at the old place.<br>1 000 000 · {n} earlier changes to these songs can't be undone any more after this. Their Undo only works at the old place. | 1 · {n} cambio anterior de estas canciones ya no se podrá deshacer después. Solo se puede en el lugar anterior.<br>2 · {n} cambios anteriores de estas canciones ya no se podrán deshacer después. Solo se puede en el lugar anterior.<br>1 000 000 · {n} cambios anteriores de estas canciones ya no se podrán deshacer después. Solo se puede en el lugar anterior. |
| 3555 | BeatNeat first copies its database to {folder}. The copy needs {size}, and {free} are free. You can remove it later in Settings &gt; Backups and recovery &gt; Database size. | BeatNeat copia primero su base de datos en {folder}. La copia ocupa {size} y hay {free} libres. Podrá quitarla más tarde en Ajustes &gt; Copias de seguridad y recuperación &gt; Tamaño de la base de datos. |
| 3556 | Everything else in BeatNeat waits until this is done, so that no other change mixes up the songs' places. Cancel leaves everything as it was. | Todo lo demás en BeatNeat espera hasta que termine. Así ningún otro cambio mezcla los lugares de las canciones. Cancelar deja todo como estaba. |
| 3557 | This can't be undone any more: the music folder moved to {folder} afterwards. | Esto ya no se puede deshacer: la carpeta de música se movió después a {folder}. |
| 3558 | Some of these files can't be undone any more: their music folder moved to {folder} afterwards. | Algunos de estos archivos ya no se pueden deshacer: su carpeta de música se movió después a {folder}. |
| 3559 | BeatNeat copies its whole database before a large change and never removes a copy by itself. Choose the copies that you don't need any more. | Antes de un cambio grande, BeatNeat copia toda su base de datos. Nunca quita una copia por su cuenta. Elija las copias que ya no necesita. |
| 3560 | The Undo of the takeover of {folder} uses this copy. Without it, the Undo first makes a new one. | Deshacer la adopción de {folder} usa esta copia. Sin ella, BeatNeat hace primero una nueva. |
| 3561 | 1 · Move {n} copy ({size}) to the Recycle Bin<br>2 · Move {n} copies ({size}) to the Recycle Bin<br>1 000 000 · Move {n} copies ({size}) to the Recycle Bin | 1 · Mover {n} copia ({size}) a la papelera de reciclaje<br>2 · Mover {n} copias ({size}) a la papelera de reciclaje<br>1 000 000 · Mover {n} copias ({size}) a la papelera de reciclaje |
| 3562 | Only you can confirm that the old folder is gone. Open Music folder moved in BeatNeat. | Solo tú puedes confirmar que la carpeta anterior ya no existe. Abre «Carpeta de música movida» en BeatNeat. |
| 3563 | The old folder still has songs. Check both folders before continuing. | La carpeta anterior aún contiene canciones. Comprueba ambas carpetas antes de continuar. |
| 3564 | BeatNeat could not check whether the change was saved. The database copy was kept. Open Music folder moved again to check. | BeatNeat no pudo comprobar si se guardó el cambio. Se conservó la copia de la base de datos. Vuelve a abrir «Carpeta de música movida» para comprobarlo. |
| 3581 | BeatNeat stores the history of every change, research results, the provider cache and fingerprints in its database. This stores the largest of those records compressed and each fingerprint once, then makes the database file smaller at the next start. Nothing is lost: every record reads back exactly as it was. | La base guarda los cambios, resultados de investigación, caché de proveedores y huellas. Se comprimen los registros más grandes y se guarda cada huella una vez. La base se reduce al próximo inicio. Todos los registros se leen igual que antes. |
| 3582 | Before you start, back up the database (Settings &gt; Updates and diagnostics &gt; Diagnostics and maintenance &gt; Create Database Backup…). The smaller copy needs free space on the database's drive at that start, about the size the preview shows. | Antes de empezar, guarda una copia de la base (Ajustes &gt; Actualizaciones y diagnósticos &gt; Diagnósticos y mantenimiento &gt; Crear copia de seguridad de la base de datos…). Al iniciar, la copia reducida necesita el espacio indicado en el disco de la base. |
| 3583 | Nothing is lost: every record reads back exactly as it was, and each step is checked before it is kept. | Sin pérdidas: cada registro se lee igual que antes y cada paso se comprueba antes de guardarlo. |
| 3584 | Done. The database becomes about {size} (now {before}) when BeatNeat next starts with no other BeatNeat process running (stop the background server too): the start writes the smaller copy, checks it and swaps it in, a few minutes for a large database. The current file is kept beside it as {filename}; you can remove it once you are happy. | Listo. La base ocupará unos {size} (ahora {before}) al iniciar sin otros procesos de BeatNeat. Detén también el servidor. BeatNeat escribe, verifica e instala la copia reducida. Una base grande tarda unos minutos. El archivo anterior queda al lado como {filename}. Puedes quitarlo cuando todo esté bien. |
| 3585 | Compression could not go on: {detail} Nothing is lost; the step that failed was not kept. Continue tries again. | Se detuvo la compresión: {detail} Sin pérdidas. Se descartó el paso fallido. Continuar lo reintenta. |
| 3586 | The smaller copy could not be scheduled: {detail} The database is unchanged and compressed; try again later. | No se pudo programar la copia: {detail} La base sigue igual y comprimida. Inténtalo más tarde. |
| 4180 | Checking the backup destination | Comprobando el destino |
| 4181 | In Updates and diagnostics, find Database backup. Back up saves BeatNeat’s records. A failure stays beside the button with Try again and View details. Last verified backup describes a separate copy. Settings saved refers only to settings. | En Actualizaciones y diagnóstico, busque Copia de la base de datos. Crear copia guarda los registros de BeatNeat. Si falla, verá Reintentar y Ver detalles. La última copia verificada es otra copia. Ajustes guardados solo se refiere a los ajustes. |
| 4182 | Files kept include those needed for Undo. | Se conservan las copias necesarias para deshacer. |
| 4185 | Drive {volume} in use | Disco {volume} en uso |
| 4186 | 1 · {n} file can go.<br>2 · {n} files can go.<br>1 000 000 · {n} files can go. | 1 · Se puede retirar {n} archivo.<br>2 · Se pueden retirar {n} archivos.<br>1 000 000 · Se pueden retirar {n} archivos. |
| 4195 | Could not check every file. Review the preview before cleanup. | Comprobación incompleta. Revise la vista previa antes de limpiar. |
| 4206 | The drive has too little free space. | Falta espacio libre en el disco. |
| 4207 | The drive fills first. | El disco se llena primero. |
| 4208 | Free space is at or below the warning level. | Espacio libre en el umbral de aviso o por debajo. |
| 4211 | Database backup failed · {time} | Error al copiar la base de datos · {time} |
| 4212 | Failed {time} · {title} | Error a las {time} · {title} |
| 4214 | File limit reached | Límite de archivos alcanzado |
| 4216 | Last verified backup: {time} · {size} | Última copia verificada: {time} · {size} |
| 4219 | BeatNeat’s own records, not your music files. No restore is scheduled. | Datos de BeatNeat sin sus archivos de música. No hay restauración prevista. |
| 4228 | Restore… | Restaurar… |
| 4234 | Space limit reached | Límite de espacio alcanzado |
| 4235 | In Backups and recovery, compare files, space and drive usage above Backups for Undo. Free recovery space opens a preview. Check what stays for Undo before confirming. | En Copias y recuperación, compare archivos, espacio y disco encima de las copias para deshacer. Liberar espacio abre una vista previa. Compruebe qué se conserva antes de confirmar. |

#### Configuración inicial

| N.º | Inglés | Borrador en español |
| ---: | --- | --- |
| 393 | BeatNeat suggests changes to tags, covers and file names. You approve and apply them. Full file backup (the default) keeps the originals for Undo. | BeatNeat propone cambios en las etiquetas, las carátulas y los nombres de archivo. Tú decides cuáles aprobar y aplicar. Full file backup (opción predeterminada) conserva los originales para que puedas deshacer los cambios. |
| 394 | Local removals go to the Windows Recycle Bin (no app Undo). | Los archivos retirados en el equipo van a la Papelera de reciclaje de Windows (no se puede deshacer en BeatNeat). |
| 3600 | Move the whole folder back, including changes you made since the move. | Devolver la carpeta completa con los cambios posteriores al traslado. |
| 3601 | The app's new name is BeatNeat. You can give your library's data the new folder name too, or leave it where it is. You can move it back at any time. | La aplicación ahora se llama BeatNeat. Puedes dar el nuevo nombre a la carpeta de datos o dejarla donde está. Puedes devolverla en cualquier momento. |
| 3602 | Your songs stay where they are. | Tus canciones se quedan donde están. |
| 3603 | Last complete backup — {backup} | Última copia completa — {backup} |
| 3604 | Back up first saves your library's data, reviewed covers and saved work separately. | Crear copia primero guarda aparte los datos de la biblioteca, las carátulas revisadas y el trabajo guardado. |
| 3605 | If a backup program or virus scanner uses the old path, give it the new path. | Si una aplicación de copias o un antivirus usa la ruta anterior, dale la nueva. |
| 3606 | These shortcuts or apps may start an older program. It won't start after the move. Choose Repair in setup to renew the entries. | Estos accesos o aplicaciones pueden iniciar una versión anterior que dejará de funcionar tras el traslado. Elige Reparar en la instalación. |
| 3607 | Save {size} MB in {path} before moving. At 10 MB/s allow about {minutes} min plus time to check the copy. | Guarda {size} MB en {path} antes del traslado. A 10 MB/s calcula unos {minutes} min más la verificación. |
| 3608 | Skip the extra backup | Omitir la copia adicional |
| 3617 | BeatNeat can rename the app shortcuts and any server sign-in entry that guided setup manages. Setup removes its old commands. Use beatneat instead of mp3-cleaner and beatneat-setup instead of mp3-cleaner-setup.  | BeatNeat puede cambiar el nombre de sus accesos directos y de las entradas de inicio del servidor gestionadas por la instalación guiada. Esta quita los comandos antiguos. Usa beatneat en lugar de mp3-cleaner y beatneat-setup en lugar de mp3-cleaner-setup.  |
| 3618 | Open beatneat-addons.command instead of mp3-cleaner-addons.command.  | Abre beatneat-addons.command en lugar de mp3-cleaner-addons.command.  |
| 3619 | Your settings and music stay as they are. | Tus ajustes y tu música no cambian. |
| 3620 | Review both folders at the next start. Nothing moves until you agree. | Revisa ambas carpetas en el próximo inicio. No se moverá nada sin tu permiso. |
| 3621 |  Left your changed shortcuts in place at {paths}. |  Tus accesos directos modificados siguen en {paths}. |

#### Menús, diálogos y ayuda

| N.º | Inglés | Borrador en español |
| ---: | --- | --- |
| 395 | Files already written stay written. Check Activity for available Undo actions. | Se conservan los cambios guardados. Consulta Actividad para ver qué cambios puedes deshacer. |
| 396 | No more files are written. The files already written stay written. Check Activity for available Undo actions. | No se modificará ningún otro archivo. Se conservan los cambios guardados. Consulta Actividad para ver qué cambios puedes deshacer. |
| 397 | If the sound differs or cannot be compared after an outside edit, listen to the song and approve it again if the proposal fits. | Si la canción suena distinta tras un cambio externo o no se puede comparar el sonido, escúchala y vuelve a aprobarla si la propuesta es correcta. |
| 2102 | This library was last used by a newer BeatNeat. Open it with that version, or go back with the backup from before the update. | La última vez que se usó esta biblioteca fue con una versión más reciente de BeatNeat. Ábrela con esa versión o vuelve a la versión anterior con la copia de seguridad que hiciste antes de actualizar. |
| 3737 | When should the server restart? | ¿Cuándo debe reiniciarse el servidor? |
| 3738 | When should the server stop? | ¿Cuándo debe detenerse el servidor? |
| 3739 | It will finish the file in progress and take no new changes. A job that can't pause will finish first. This may take several minutes. | Terminará el archivo en curso y no aceptará más cambios. Las tareas que no se puedan pausar terminarán primero. Puede tardar varios minutos. |
| 3740 | Pause work and restart | Pausar el trabajo y reiniciar |
| 3741 | Pause work and stop | Pausar el trabajo y detener |
| 3742 | Close BeatNeat status? | ¿Cerrar el estado de BeatNeat? |
| 3743 | Closing status leaves the server and its work running. | Al cerrar el estado, el servidor y sus tareas siguen en marcha. |
| 3744 | Stop server and close | Detener servidor y cerrar |
| 3753 | Stop the server while it works? | ¿Detener el servidor mientras trabaja? |
| 3754 | It finishes the current file. Jobs that can pause continue at the next start. Other jobs finish first. | Termina el archivo actual. Las tareas que se puedan pausar continuarán en el próximo inicio. Las demás terminarán primero. |
| 3755 | Pause work and stop | Pausar y detener |
| 3756 | Stop the server after this job | Detener el servidor tras esta tarea |
| 3757 | An update is waiting. Finish the update before starting or stopping the server. | Hay una actualización pendiente. Termínala antes de iniciar o detener el servidor. |
| 3758 | Of the {kept} processed, any files already written stay written. | De lo procesado ({kept}), los archivos ya escritos se conservan. |
| 3759 | Work already finished on {kept} is kept. | Se conserva el trabajo realizado en {kept}. |
| 3760 | No completed {unit} reported yet for {job}.  | No se han registrado elementos terminados ({unit}) para {job}.  |
| 3769 | Another program has the server address | Otro programa usa la dirección del servidor |
| 3770 | BeatNeat could not verify the program using this address. | BeatNeat no pudo verificar el programa que usa esta dirección. |
| 3771 | Check which program is running before trying again. | Comprueba qué programa se está ejecutando antes de reintentarlo. |
| 3772 | No database backup on record | No consta una copia de la base de datos |
| 3773 | BeatNeat has no record of a verified database backup. | BeatNeat no tiene constancia de una copia verificada de la base de datos. |
| 3774 | The database backup is overdue | La copia de la base de datos está atrasada |
| 3775 | Disk space is low | Queda poco espacio en disco |
| 3776 | {names} · Less than {percent} % free. Make room before changing files. | {names} · Menos del {percent} % libre. Libera espacio antes de modificar archivos. |
| 3777 | Disk space is unknown | Espacio en disco desconocido |
| 3778 | Check that the data drive is available and retry. | Comprueba que el disco de datos esté disponible y vuelve a intentarlo. |
| 3779 | Music folders could not be checked | No se pudieron comprobar las carpetas de música |
| 3780 | The check could not finish. | La comprobación no pudo terminar. |
| 3781 | The folder check ran out of time | Se agotó el tiempo para comprobar las carpetas |
| 3782 | Some music folders did not answer | Algunas carpetas de música no respondieron |
| 3783 | Check the drive or connection, then choose Check now to retry. | Comprueba la unidad o la conexión y elige Comprobar ahora. |
| 3784 | A startup check could not finish | Una comprobación de inicio no pudo terminar |
| 3785 | Open Activity to see which changes still need you. | Abre Actividad para ver qué cambios aún requieren tu atención. |
| 3786 | Not enough room for the next backup of the database ({size}). | Falta espacio para la próxima copia de la base de datos ({size}). |
| 3787 | Make room or choose a different drive for the next backup. | Libera espacio o elige otra unidad para la próxima copia. |
| 3788 | Opening this window checks the server once. Choose Check now to check the music folders and the recovery drive. This can wake a sleeping drive. | Al abrir se comprueba el servidor una vez. Comprobar ahora revisa también las carpetas de música y la unidad de recuperación. Puede activar una unidad en reposo. |
| 3789 | Choose Check now to check your music folders and recovery drive. | Elige «Comprobar ahora» para comprobar las carpetas de música y la unidad de recuperación. |
| 3814 | Open the local diagnostics folder. Original files can contain private details. | Abrir la carpeta local de diagnóstico. Los archivos originales pueden contener datos privados. |
| 3815 | Report saved. Nothing was sent. | Informe guardado. No se envió nada. |
| 3837 | This window writes the library database. It took writing over from the background server, which is stopped; {give} starts it again and lets it write. | Esta ventana escribe en la base de la biblioteca en lugar del servidor en segundo plano, ahora detenido. {give} lo reinicia y le permite escribir. |
| 3838 | Closing: handing writing back to the background server… | Cerrando: devolviendo la escritura al servidor en segundo plano… |
| 3839 | This window stopped the background server for Take over writing, but that server did not say how it was started (an older version), so it can't be started again automatically. Until it runs, nothing writes in the background (automation, operation runs, Plex health and sync from the API). | Esta ventana detuvo el servidor en segundo plano para asumir el control de la escritura. La versión anterior no indicó cómo se inició y no puede reiniciarse automáticamente. Hasta que se inicie no habrá escritura en segundo plano (automatización, operaciones, estado y sincronización de Plex desde la API). |
| 3840 | The background server didn't restart | El servidor en segundo plano no se reinició |
| 3841 | When BeatNeat closed at {when}, it couldn't start the background server it had stopped for Take over writing: {reason} | Al cerrar a las {when}, BeatNeat no pudo iniciar el servidor detenido para asumir la escritura: {reason} |
| 3842 | BeatNeat will finish or safely stop active work as it closes. | Al cerrar, BeatNeat terminará o detendrá de forma segura el trabajo activo. |
| 3843 | Change refused ·  | Cambio rechazado ·  |
| 3844 | {action} did not start: answer the open question first | {action} no se inició: responde primero a la pregunta abierta |
| 3845 | Not started · what writes changed while the question was open; click {button} again | No iniciado · El control de escritura cambió mientras la pregunta estaba abierta. Pulsa {button} otra vez. |
| 3846 | Not started · what you clicked changed while this window switched to writing; click {button} again | No iniciado · La selección cambió al pasar a escritura. Vuelve a pulsar {button}. |
| 3847 | Not started · this window stays read-only; nothing changed | No iniciado · Esta ventana sigue en modo de solo lectura. Nada ha cambiado. |
| 3848 | read-only: startup recovery failed. Close BeatNeat and start it again. | solo lectura: falló la recuperación inicial. Cierra BeatNeat y vuelve a abrirlo. |
| 3849 | The application database is unavailable. | La base de datos de la aplicación no está disponible. |
| 3850 | Hand writing to the server is not available ·  | No se puede pasar la escritura al servidor ·  |
| 3851 | Hand-over cancelled · nothing changed; this window keeps writing | Transferencia cancelada · Sin cambios. Esta ventana sigue escribiendo. |
| 3852 | Give writing back is not available · this window did not take writing over from the background server, or it is not writing now | No se puede devolver la escritura · Esta ventana no la tomó del servidor en segundo plano o no está escribiendo. |
| 3853 | Give writing back cancelled · nothing changed; this window keeps writing | Devolución cancelada · Sin cambios. Esta ventana sigue escribiendo. |
| 3854 | The background server still runs. Once it answers read-only beside this window, {button} (the writer chip's menu) hands writing to it. | El servidor sigue activo. Cuando responda en modo de solo lectura, usa {button} en el menú de escritura para darle el control. |
| 3855 | The background server did not say how it was started (an older version), so it can't be started from here. Start it with: {hint}. Once it answers, {button} hands writing to it. | El servidor anterior no indicó cómo se inició. Inícialo manualmente con {hint}. Cuando responda, usa {button} para darle el control. |
| 3856 | It started again, but it can't take writing from this window: {reason} This window keeps writing. | Se reinició pero no puede asumir la escritura: {reason} Esta ventana sigue escribiendo. |
| 3857 | The background server runs again, read-only; this window keeps writing. {button} (the writer chip's menu) hands writing to it. | El servidor funciona en modo de solo lectura. Esta ventana sigue escribiendo. Usa {button} en el menú de escritura para darle el control. |
| 3858 | The background server runs again, but this window no longer writes, so nothing was handed over.  | El servidor vuelve a funcionar, pero esta ventana ya no escribe. No se transfirió nada.  |
| 3859 | The background server runs again, read-only; this window keeps writing. Once it answers, {button} (the writer chip's menu) hands writing to it. | El servidor vuelve a funcionar en modo de solo lectura. Esta ventana sigue escribiendo. Cuando responda, usa {button} en el menú de escritura para darle el control. |
| 3860 | It started again but has not answered yet, so this window keeps writing. Once it answers, {button} (the writer chip's menu) hands writing to it. | Se reinició pero aún no responde. Esta ventana sigue escribiendo. Cuando responda, usa {button} en el menú de escritura para darle el control. |
| 3861 | It could not be started again: {reason} This window keeps writing. | No pudo reiniciarse: {reason} Esta ventana sigue escribiendo. |
| 3862 | Give writing back stopped · nothing changed; this window keeps writing | Devolución detenida · Sin cambios. Esta ventana sigue escribiendo. |
| 3863 | Starting the background server failed ({message}). This window keeps writing. | Falló el inicio del servidor en segundo plano ({message}). Esta ventana sigue escribiendo. |
| 3864 | Hand-over cancelled · this window is not writing now, so there is nothing to hand over | Transferencia cancelada · Esta ventana no escribe y no puede transferir nada |
| 3865 | Hand-over not started · try again in a moment | Transferencia no iniciada · inténtalo en un momento |
| 3866 | Handing writing to the server · it takes at most about a minute and cannot stop halfway | Transferencia · tarda como máximo un minuto y no se puede interrumpir |
| 3867 | The hand-over to the server failed ({message}). If the server did not take writing, the next change made here takes it back; the server also takes it by itself within about 20 seconds. | Falló la transferencia al servidor ({message}). Si no asumió la escritura, el próximo cambio aquí la recuperará. El servidor también la asume por sí solo en unos 20 segundos. |
| 3868 | Take over writing is not available ·  | No se puede asumir la escritura ·  |
| 3869 | Take over writing is not available · nothing was asked of the lease holder | No se puede asumir la escritura · no se pidió nada al programa que escribe |
| 3870 | Take over cancelled · nothing was asked of the server; the window stays read-only | Control cancelado · no se pidió nada al servidor. La ventana sigue en modo de solo lectura |
| 3871 | Taking over writing · stopping; once asked to drain, the server keeps draining | Deteniendo la toma de control · si ya se solicitó, el servidor seguirá terminando sus tareas |
| 3872 | Taking over writing · draining now, without waiting for the server to be idle | Asumiendo el control · terminando tareas sin esperar a que el servidor quede libre |
| 3873 | Take over stopped · nothing was asked of the server; the window stays read-only | Toma de control detenida · no se pidió nada al servidor. La ventana sigue en modo de solo lectura |
| 3874 | Took over writing · the background server has exited; startup recovery runs first, changes are refused until it has finished | Control asumido · el servidor terminó. No se permiten cambios hasta que acabe la recuperación inicial |
| 3875 | {button} asks the server from here, after checking that it still holds the lease (refused once it has started exiting). | {button} lo pide al servidor tras verificar que aún controla la escritura. Se rechaza si ya está cerrando. |
| 3876 | Take over writing failed ({message}); this window stays read-only. | Falló la toma de control ({message}). Esta ventana sigue en modo de solo lectura. |
| 3877 | Drain not cancelled · Take over writing is waiting for the server again; stop waiting first (the Taking over… chip's menu) | Parada no cancelada · se espera al servidor otra vez. Deja de esperar primero en el menú Asumiendo el control… |
| 3878 | Cancelling the server's drain failed ({message}); it may still be draining. This window stays read-only. | Falló la cancelación ({message}). Puede que el servidor siga terminando tareas. Esta ventana sigue en modo de solo lectura. |
| 3898 | Ask the background server that holds the database writer lease to drain and exit, then take the lease (asks for confirmation first). | Tras confirmar, pedir al servidor que termine sus tareas y se cierre para asumir la escritura. |
| 3899 | Stop waiting; the window stays read-only and the server keeps draining. | Dejar de esperar. La ventana sigue en modo de solo lectura y el servidor termina sus tareas. |
| 3900 | Let the background server on this computer write instead of this window: once nothing runs here, the server takes writing and this window becomes read-only (asks for confirmation first). | Tras confirmar y terminar las tareas locales, el servidor asume la escritura. Esta ventana queda en modo de solo lectura. |
| 3901 | Start the background server again and let it write instead of this window: once nothing runs here, it takes writing and this window becomes read-only (asks for confirmation first). | Tras confirmar, reiniciar el servidor. Al terminar las tareas locales, escribe el servidor y esta ventana queda en modo de solo lectura. |
| 3902 | Let the background server on this computer write instead of this window (offered while it runs read-only beside this window). | Permitir que el servidor local escriba en lugar de esta ventana cuando él esté en modo de solo lectura. |
| 3903 | Ask the background server that writes now to stop, then write here (offered while this window is read-only beside it). | Pedir al servidor que deje de escribir y se detenga para escribir aquí cuando esta ventana sea de solo lectura. |
| 3904 | Start the background server this window took writing from again, and let it write (offered after Take over writing, while that server is stopped). | Tras asumir el control, reiniciar el servidor detenido y devolverle la escritura. |
| 3905 | The background server on this computer is running read-only, because this window writes the library database. Hand writing to it? | El servidor local solo lee porque esta ventana escribe en la base de datos de la biblioteca. ¿Pasarle la escritura? |
| 3906 | This window first waits until nothing runs here, then stops starting changes. | Esta ventana espera a que terminen sus tareas y deja de iniciar cambios. |
| 3907 | The server takes writing and checks for interrupted work first. | El servidor asume la escritura y comprueba primero las tareas interrumpidas. |
| 3908 | This window becomes read-only. Changes that can run on the server go through it; Take over writing… brings writing back here. | Esta ventana queda en modo de solo lectura. Los cambios compatibles se hacen en el servidor. Asumir el control de la escritura… devuelve el control aquí. |
| 3909 | If the server has not taken writing within {seconds} seconds, this window takes it back and says so. | Si el servidor no asume el control en {seconds} segundos, esta ventana lo recuperará y te avisará. |
| 3910 | This window could not read which process holds the database writer lease, so it asks nothing of any process. When that process stops, the next change made here takes the lease (startup recovery runs first). | No se pudo identificar qué programa escribe. No se envió ninguna solicitud. Cuando termine, el siguiente cambio aquí asumirá el control tras la recuperación inicial. |
| 3911 | After it stops, the next change made here takes the lease (startup recovery runs first). | Cuando termine, el siguiente cambio aquí asumirá el control tras la recuperación inicial. |
| 3912 | {name} holds the database writer lease: another BeatNeat window. A desktop window cannot be drained, so this window asks nothing of it. Close that window (it releases the lease when it closes).  | {name} escribe en la base desde otra ventana de BeatNeat. No se le puede pedir que pare. Cierra esa ventana para liberar la escritura.  |
| 3913 | {name} holds the database writer lease: the automation MCP server. This window can drain only the background server, so it asks nothing of the MCP server; the client that started it stops it (or drains it over MCP).  | {name}, el servidor MCP, escribe en la base. Aquí solo se puede detener el servidor en segundo plano. No se pidió nada a MCP. El cliente que lo inició debe detenerlo.  |
| 3914 | {name} holds the database writer lease. This window can drain only the background server, so it asks nothing of this process.  | {name} escribe en la base. Solo se puede detener el servidor en segundo plano. No se envió ninguna solicitud.  |
| 3915 | {name} holds the database writer lease, but it runs on another computer ({host}); this window drains only a background server on this computer, so it asks nothing of it. Drain it where it runs (beatneat automation drain).  | {name} escribe en la base en otro equipo ({host}). Esta ventana solo actúa en local y no pide nada a ese equipo. Ejecuta allí beatneat automation drain.  |
| 3916 | Take over writing from the background server? | ¿Asumir la escritura del servidor en segundo plano? |
| 3917 | {wait} (recommended): this window asks for the drain only after the server has run no operation for {duration}. A client's ledger batch runs as separate operations (approve, Full Auto, verify); waiting keeps a batch from being cut between them. It waits at most {limit} and then asks nothing. {now} asks at once: a batch between two of its steps is left half done (recoverable). | {wait} (recomendado): la ventana espera a que el servidor pase {duration} sin operaciones. Un lote tiene varios pasos (aprobar, modo automático, verificar). La espera evita interrumpirlo entre pasos. Tras {limit} no se envía nada. {now} actúa de inmediato y puede dejar un lote a medias. Se puede recuperar. |
| 3919 | This window took writing over from the background server, which stopped. Give writing back to it? | Esta ventana asumió la escritura del servidor en segundo plano, que se detuvo. ¿Devolverle el control? |
| 3920 | BeatNeat starts the server again, as it does when this window closes. | BeatNeat reinicia el servidor como al cerrar esta ventana. |
| 3921 | Once it answers, this window waits until nothing runs here, then hands writing to it. | Cuando responda, esta ventana esperará a que terminen sus tareas y le pasará la escritura. |
| 3922 | The server checks for interrupted work first, then writes. This window becomes read-only; Take over writing… brings writing back here. | El servidor comprueba las tareas interrumpidas antes de escribir. Esta ventana queda en modo de solo lectura. Asumir el control de la escritura… lo devuelve aquí. |
| 3923 | If the server has not taken writing within {seconds} seconds of the hand-over, this window takes it back and says so. | Si el servidor no asume el control en {seconds} segundos, esta ventana lo recupera y te avisa. |
| 3924 | Hand writing to the server? | ¿Pasar la escritura al servidor? |
| 3925 | Give writing back to the background server? | ¿Devolver la escritura al servidor en segundo plano? |
| 3926 | This window hands writing over only when nothing runs in it. Running now: | Esta ventana solo transfiere la escritura al terminar sus tareas. En curso: |
| 3927 | {wait} waits until it has finished (its progress shows meanwhile; stop it in the activity strip to hand over sooner). Cancel changes nothing. | {wait} espera a que termine y muestra el progreso. Detén la tarea en la barra de actividad para transferir antes. Cancelar no cambia nada. |
| 3928 | Ask the server to drain at once, without waiting for it to be idle. | Pedir al servidor que termine sus tareas sin esperar a que quede libre. |
| 3929 | Stop the take-over: before the drain request nothing is asked of the server; after it, the server keeps draining. | Detener la toma de control. Antes de la solicitud no se pide nada al servidor. Después, el servidor sigue terminando sus tareas. |
| 3930 | Stop waiting and keep writing here; nothing has changed yet. | Dejar de esperar y seguir escribiendo aquí. Aún no ha cambiado nada. |
| 3931 | The hand-over takes at most about a minute; it cannot stop halfway. | La transferencia dura como máximo un minuto y no se puede interrumpir. |
| 3950 | Waiting for the background server to connect. Try Undo again once it connects. | Esperando la conexión con el servidor en segundo plano. Cuando se conecte, vuelve a intentar Deshacer. |
| 3951 | Some checks have no result. | Faltan los resultados de algunas comprobaciones. |
| 3952 | Could not check free space on the recovery drive. | No se pudo comprobar el espacio libre en la unidad de recuperación. |
| 3957 | Disk space is getting low. | Queda poco espacio en el disco. |

### Otros avisos y confirmaciones (911)

#### Herramientas

| N.º | Inglés | Borrador en español |
| ---: | --- | --- |
| 948 | Select damaged MP3 or FLAC files to replace from backup. | Selecciona archivos MP3 o FLAC dañados para sustituirlos desde la copia de seguridad. |
| 949 | Continue or cancel the paused decode check first. | Primero continúa o cancela la comprobación de decodificación en pausa. |
| 950 | The comparison ended safely · nothing changed | Comparación terminada de forma segura · nada ha cambiado |
| 951 | Replacement cancelled · nothing changed | Sustitución cancelada · nada ha cambiado |
| 952 | Return to Full decode check and preview the replacement again. | Vuelve a «Decodificación completa» y revisa de nuevo la vista previa de la sustitución. |
| 953 | The write access changed meanwhile. Reopen Full decode check. | Mientras tanto cambió el permiso de escritura. Vuelve a abrir «Decodificación completa». |
| 954 | Check the folders and songs again and save the ratings and plays. | Volver a comprobar las carpetas y las canciones y guardar las valoraciones y las reproducciones. |
| 955 | Review the changes and confirm. Music files stay as they are. | Revisa los cambios y confirma. Los archivos de música quedan intactos. |
| 956 | Apply cancelled · nothing changed. | Aplicación cancelada · sin cambios. |
| 958 | Choose an absolute path ending in .m3u. | Elige una ruta absoluta que termine en .m3u. |
| 959 | The playlist request was cancelled. | Se canceló la solicitud de lista. |
| 960 | The recipe changed. Preview it again. | La receta ha cambiado. Vuelve a abrir la vista previa. |
| 962 | Recipe deleted. The Plex playlist and its history are still available. | Receta eliminada. La lista de Plex y su historial siguen disponibles. |
| 963 | Playlist file change was restored. | Se deshizo el cambio del archivo de lista. |
| 964 | A selected Library track is no longer available. | Una pista seleccionada de la biblioteca ya no está disponible. |
| 965 | Keep the Plex playlist and its change history. | Se conservan la lista de Plex y su historial de cambios. |
| 966 | No tracks match this recipe. | Ninguna pista coincide con esta receta. |
| 967 | The selected change is different. Choose it again. | El cambio seleccionado es distinto. Vuelve a elegirlo. |
| 968 | Return to Plex playlists and preview the recipe deletion again. | Vuelve a las listas de Plex y revisa de nuevo la eliminación de la receta. |
| 972 | Plex playlist change was restored. | Se deshizo el cambio de la lista de Plex. |
| 973 | Select 1 to 500 scanned tracks in Library. | Selecciona de 1 a 500 pistas analizadas en la biblioteca. |
| 974 | Plex targets are unavailable. You can choose a playlist file. | Los destinos de Plex no están disponibles. Puedes elegir un archivo de lista de reproducción. |
| 975 | The playlist already matches this recipe. | La lista ya coincide con esta receta. |
| 976 | Verify the current file and confirm the saved order after writing. | Verificar el archivo actual y confirmar el orden guardado tras la escritura. |
| 977 | Verify the current order, then read back each Plex change. | Verificar el orden actual y volver a leer cada cambio en Plex. |
| 978 | Verify the current playlist before restoring its prior contents. | Verificar la lista actual antes de restaurar el contenido anterior. |
| 979 | The write access changed meanwhile. Reopen Plex playlists. | Mientras tanto cambió el permiso de escritura. Vuelve a abrir las listas de Plex. |
| 981 | 1 · BPM or key is unavailable for {n} track. Read any still-unread tags, then preview again.<br>2 · BPM or key is unavailable for {n} tracks. Read any still-unread tags, then preview again.<br>1 000 000 · BPM or key is unavailable for {n} tracks. Read any still-unread tags, then preview again. | 1 · Faltan BPM o tonalidad en {n} pista. Lee las etiquetas pendientes y vuelve a abrir la vista previa.<br>2 · Faltan BPM o tonalidad en {n} pistas. Lee las etiquetas pendientes y vuelve a abrir la vista previa.<br>1 000 000 · Faltan BPM o tonalidad en {n} pistas. Lee las etiquetas pendientes y vuelve a abrir la vista previa. |
| 982 | 1 · {n} track left out by the 500-track limit<br>2 · {n} tracks left out by the 500-track limit<br>1 000 000 · {n} tracks left out by the 500-track limit | 1 · {n} pista omitida por el límite de 500<br>2 · {n} pistas omitidas por el límite de 500<br>1 000 000 · {n} pistas omitidas por el límite de 500 |
| 983 | 1 · The BPM, key and mood tags of {n} track are not read yet, so this recipe cannot list every match. Choose “{button}” to read them.<br>2 · The BPM, key and mood tags of {n} tracks are not read yet, so this recipe cannot list every match. Choose “{button}” to read them.<br>1 000 000 · The BPM, key and mood tags of {n} tracks are not read yet, so this recipe cannot list every match. Choose “{button}” to read them. | 1 · Las etiquetas de BPM, tonalidad y estado de ánimo de {n} pista aún no se han leído, así que esta receta no puede mostrar todas las coincidencias. Elige «{button}» para leerlas.<br>2 · Las etiquetas de BPM, tonalidad y estado de ánimo de {n} pistas aún no se han leído, así que esta receta no puede mostrar todas las coincidencias. Elige «{button}» para leerlas.<br>1 000 000 · Las etiquetas de BPM, tonalidad y estado de ánimo de {n} pistas aún no se han leído, así que esta receta no puede mostrar todas las coincidencias. Elige «{button}» para leerlas. |
| 984 | Available when {job} finishes. | Disponible al finalizar esta operación: {job}. |
| 985 | If the paused batch also included Kodi, continuing sends those changes to Kodi too. | Si el lote en pausa también incluía cambios para Kodi, al reanudarlo se enviarán esos cambios a Kodi. |
| 986 | If Plex is enabled, BeatNeat asks Plex to rescan the affected folders after removal. If Plex rejects a folder scan, BeatNeat can request a full music library scan. | Si Plex está activado, BeatNeat le pide que vuelva a analizar las carpetas afectadas tras la retirada. Si Plex rechaza el análisis de una carpeta, BeatNeat puede pedirle que analice toda la biblioteca de música. |
| 987 | Find the affected files and run synchronization now. This can update Plex for those files. | Busca los archivos afectados e inicia la sincronización. BeatNeat puede actualizar las entradas correspondientes en Plex. |
| 988 | Run Sync to Plex again. | Vuelve a ejecutar «Sincronizar con Plex». |
| 990 | Plex Sync is already active · use Cancel Plex Sync to stop it | Ya hay una sincronización con Plex en curso. Usa «Cancelar sincronización con Plex» para detenerla. |
| 992 | The check before the update changed, so nothing was sent to Plex. | Cambió el resultado de la comprobación previa a la actualización. No se envió nada a Plex. |
| 993 | Plex comparison cancelled - no synchronization request sent | Comparación con Plex cancelada – no se envió ninguna solicitud de sincronización |
| 994 | The comparison with Plex stopped before anything was sent to Plex. | La comparación con Plex se detuvo antes de enviar nada a Plex. |
| 995 | Plex Sync could not access the application database | La sincronización con Plex no pudo acceder a la base de datos de la aplicación |
| 996 | The Plex sync did not finish · your music files are unchanged | La sincronización con Plex no terminó · tus archivos de música no han cambiado |
| 997 | Plex did not accept the request. Check Settings &gt; Plex and media servers &gt; Connection and retry. | Plex no aceptó la solicitud. Comprueba Ajustes &gt; Plex y servidores multimedia &gt; Conexión y vuelve a intentarlo. |
| 998 | Navidrome picks up the playlist file at its next scan. | Navidrome detectará el archivo de la lista en su próximo análisis. |
| 999 | Read BPM, key and mood tags to confirm every match. | Lee las etiquetas de BPM, tonalidad y estado de ánimo para confirmar todas las coincidencias. |
| 1000 | Plex Sync preview was invalid · no request sent | Vista previa de sincronización con Plex no válida · no se envió ninguna solicitud |
| 1001 | Plex Sync preview could not be displayed. | No se pudo mostrar la vista previa de la sincronización con Plex. |
| 1002 | Plex update paused. Continue to check the remaining files. | Actualización de Plex en pausa. Pulsa «Reanudar» para comprobar los archivos restantes. |
| 1003 | Plex Sync paused. Continue to compare the scope again. | Sincronización con Plex en pausa. Pulsa «Reanudar» para volver a comparar el ámbito. |
| 1004 | Read BPM, key and mood tags before this recipe can confirm every match. | Para que estas reglas puedan confirmar todas las coincidencias, lee primero las etiquetas de BPM, tonalidad y estado de ánimo. |
| 1005 | Continue the paused Plex update before synchronizing. | Reanuda la actualización de Plex en pausa antes de sincronizar. |
| 1006 | Select one or more tracks in Library for Plex Sync | Selecciona una o más canciones en la biblioteca para sincronizar con Plex |
| 1007 | Choose a saved Scan Scope folder for Plex Folder Sync | Elige una carpeta guardada del ámbito de análisis para sincronizar carpetas con Plex |
| 1009 | The recipe matches more than 1,000,000 songs. | Más de 1.000.000 de canciones cumplen las reglas. |
| 1010 | The update stopped before it finished. Plex may have received a part of it. Compare again to see what is left. | La actualización se detuvo antes de terminar. Es posible que Plex haya recibido una parte. Vuelve a comparar para ver qué falta. |
| 1011 | Plex lists each spelling of an artist separately. This tool finds artists spelled more than one way and gives each one spelling, in your files and in Plex. Only the artist and album artist tags change; files are renamed by your template. | Plex muestra por separado cada variante del nombre de un artista. Esta herramienta unifica la escritura en tus archivos y en Plex. Solo cambian las etiquetas de artista y artista del álbum. Los archivos se renombran según tu plantilla. |
| 1012 | A unification names at most {limit} artists: the first {first} of the {selected} checked are planned; preview again for the rest. | Cada unificación admite hasta {limit} artistas. Se incluyen los primeros {first} de los {selected} marcados. Abre otra vista previa para el resto. |
| 1016 | Back up each file and verify the copy. | Crear una copia de seguridad de cada archivo y verificarla. |
| 1017 | Check each file is exactly as the audit read it. | Comprobar que cada archivo sigue exactamente igual que en el análisis. |
| 1018 | Check each file is exactly as the preview read it and the new name is free. | Comprobar que cada archivo sigue igual que en la vista previa y que el nombre nuevo está libre. |
| 1019 | Writes of older versions saved the ID3v1 trailer's comment as an extra ID3v2 frame. Where evidence proves a write added it, this tool removes that frame; the comment stays in the trailer and nothing else changes. | Las versiones anteriores copiaban el comentario del bloque ID3v1 al final del archivo en un marco ID3v2 adicional. Esta herramienta solo elimina el marco si hay pruebas de que se añadió al escribir. El comentario original y los demás datos se conservan. |
| 1020 | Writes of older versions could drop or join credits (the involved people, several producers, composers or labels). Where evidence of the original credits remains, this tool writes them back exactly; nothing else changes. | Al escribir, las versiones anteriores podían perder o combinar créditos de participantes, productores, compositores o sellos. Si se conservan pruebas de los créditos originales, esta herramienta los restaura tal cual sin cambiar nada más. |
| 1022 | A repair names at most {limit} files: the first {first} of the {selected} checked are planned; preview again for the rest. | Cada reparación admite hasta {limit} archivos. Se incluyen los primeros {first} de los {selected} marcados. Abre otra vista previa para el resto. |
| 1023 | {files&#95;text} renamed to fit: its path is too long to keep. | Cambio de nombre de {files&#95;text} porque las rutas son demasiado largas. |
| 1025 | Record the new spelling in Activity. | Registrar la nueva grafía en Actividad. |
| 1026 | Rename each file, check it and record the rename in Activity. | Renombrar cada archivo, comprobarlo y registrar el cambio de nombre en Actividad. |
| 1027 | Record the repair in Activity. | Registrar la reparación en Actividad. |
| 1028 | Little room for backups: {detail} | Queda poco espacio para las copias de seguridad – {detail} |
| 1029 | Some files hold AAC (MP4) or other audio under an .mp3 name, so no writer can tag them. This tool renames each to its content's extension in the same folder (.m4a for AAC), never over another file; its Plex playlists, stars and plays follow it, and Undo puts the old name back. MPEG Layer II audio is converted by its own tool instead. With Matroska: rename audio-only WebM and MKV to .mka on, it also proposes the .mka name media servers add for each audio-only .webm and .mkv file. | Algunos archivos .mp3 contienen AAC (MP4) u otro formato de audio, lo que impide escribir las etiquetas. Esta herramienta adapta la extensión al contenido en la misma carpeta (.m4a para AAC) sin sobrescribir archivos. Se mantienen las listas, las valoraciones y las reproducciones de Plex. «Deshacer» restaura el nombre anterior. Otra herramienta convierte el audio MPEG Layer II. Si activas el cambio de nombre de Matroska, también se propone la extensión .mka que reconocen los servidores multimedia para los archivos .webm y .mkv que solo contienen audio. |
| 1030 | The backup folder has no room for this · {detail} | Espacio insuficiente en la carpeta de copias de seguridad · {detail} |
| 1031 | Plex is not synchronized and no Plex artist is merged. | No se sincroniza Plex ni se fusionan artistas en Plex. |
| 1032 | Nothing to rename · {excluded} left out | Nada que renombrar · {excluded} excluidos |
| 1033 | Nothing to repair · {excluded} left out, {skipped} already consistent. | Nada que reparar · {excluded} excluidos, {skipped} ya coinciden. |
| 1035 | 1 · {n} local playlist line follows the new names, and Undo puts them back.<br>2 · {n} local playlist lines follow the new names, and Undo puts them back.<br>1 000 000 · {n} local playlist lines follow the new names, and Undo puts them back. | 1 · Se actualiza {n} línea de una lista local. «Deshacer» la restaura.<br>2 · Se actualizan {n} líneas de listas locales. «Deshacer» las restaura.<br>1 000 000 · Se actualizan {n} líneas de listas locales. «Deshacer» las restaura. |
| 1036 | Preview ready: {files&#95;text} would change. Apply… asks once before anything is written. | Vista previa lista. Se prevén cambios en {files&#95;text}. «Aplicar…» pide una sola confirmación antes de escribir. |
| 1037 | A file written for one album can keep MusicBrainz identifiers of an album it was on before, so Plex may group it with the wrong album. This tool writes the chosen release's identifiers and removes the former ones; nothing else changes. | Un archivo puede conservar identificadores de MusicBrainz de un álbum anterior y aparecer en el álbum equivocado en Plex. Esta herramienta escribe los identificadores de la edición elegida y retira los anteriores sin cambiar nada más. |
| 1038 | Rename files whose name follows the artist, by your template. | Renombrar según tu plantilla los archivos cuyo nombre depende del artista. |
| 1039 | Each of {files&#95;text} gets its content's extension, or the .mka name media servers add, in the same folder | Se asigna a {files&#95;text} la extensión correspondiente a su contenido o la extensión .mka que reconocen los servidores multimedia, en la misma carpeta |
| 1040 | Each of {files&#95;text} gets the .mka name in the same folder, which media servers add | Se asigna a {files&#95;text} la extensión .mka que reconocen los servidores multimedia en la misma carpeta |
| 1041 | A media server may list the renamed file as a new item: its Plex playlist entries, stars and plays follow it, and other servers are told the old and new paths. | Un servidor multimedia puede mostrar el archivo renombrado como un elemento nuevo. Se mantienen las listas, las estrellas y las reproducciones de Plex. Los demás servidores reciben las rutas anterior y nueva. |
| 1042 | Its Plex playlist entries, stars and plays follow it to the new name. | Las listas, las estrellas y las reproducciones de Plex se mantienen con el nuevo nombre. |
| 1043 | Preview ready: {files&#95;text} would be renamed. Apply… asks once before anything is renamed. | Vista previa lista. Se cambiará el nombre de {files&#95;text}. «Aplicar…» pide una sola confirmación antes de renombrar. |
| 1044 | Each of {files&#95;text} gets its content's extension in the same folder | Se ajusta la extensión al contenido de {files&#95;text} en la misma carpeta |
| 1045 | The planned values are written to {files&#95;text}. | Se escribirán los valores previstos en {files&#95;text}. |
| 1046 | Scan the renamed files again as their real format and update Plex. | Volver a analizar los archivos renombrados en su formato real y actualizar Plex. |
| 1047 | Write the new artist tags into a copy, verify it and put it in place. | Escribir las nuevas etiquetas de artista en una copia, verificarla y colocarla en su lugar. |
| 1048 | Write the planned values into a copy, verify it and put it in place. | Escribir los valores previstos en una copia, verificarla y colocarla en su lugar. |
| 1050 | Put the verified backup back in place and verify it. | Restaurar la copia verificada y volver a comprobarla. |
| 1051 | Check each renamed file and its former name are as the rename left them. | Comprobar que cada archivo renombrado sigue igual y que su nombre anterior sigue libre. |
| 1052 | Record the Undo in Activity, which keeps both. | Registrar en Actividad que se ha deshecho. Ambas operaciones se conservan allí. |
| 1053 | Every file of this rename gets its former name back, if it is still exactly as the rename left it. | Cada archivo renombrado recuperará su nombre anterior si sigue exactamente igual que tras el cambio de nombre. |
| 1054 | Put the former name back and verify the file. | Restaurar el nombre anterior y verificar el archivo. |
| 1055 | Also unify the checked artists' aliases, typos and diacritics (the Review class). Checking an artist of the Review class includes its own review variants anyway. | Unifica también los alias, las erratas y los signos diacríticos de los artistas marcados. Si marcas un artista de la categoría «Para revisar», siempre se incluyen sus variantes. |
| 1056 | Integrity findings are advisory, source-bound, and never authorize deletion. Hover an Integrity cell for its persisted summary. | Los resultados de integridad son orientativos y están vinculados al archivo de origen. Nunca autorizan a borrar nada. Pasa el puntero por una celda de Integridad para ver el resumen guardado. |
| 1057 | Repair cancelled · nothing changed | Reparación cancelada · sin cambios |
| 1058 | Write the file without its incomplete last frame and verify the result. | Escribir el archivo sin la última trama incompleta y verificar el resultado. |
| 1059 | Frame repair is unavailable in Safe Mode. | La reparación de tramas no está disponible en el modo seguro. |
| 1060 | The final-frame repair of the selected files is one confirmed batch that finishes in seconds: it can't hold part-way. | La reparación de las últimas tramas de los archivos seleccionados se hace en un solo lote confirmado. Dura unos segundos y no se puede pausar. |
| 1061 | Frame repair preview failed · {error} | Error en la vista previa de la reparación de tramas · {error} |
| 1062 | Record the repair so it can be undone. | Registrar la reparación para poder deshacerla. |
| 1063 | The repair preview did not match these files. | La vista previa de la reparación no coincide con estos archivos. |
| 1064 | May be missing audio. Choose files in Tools &gt; Audio files &gt; Repair MP3 duration headers. | Puede que falte audio. Elige archivos en Herramientas &gt; Archivos de audio &gt; Reparar cabeceras de duración MP3. |
| 1065 | None of the selected files ends in a truncated MP3 frame. | Ningún archivo seleccionado termina en una trama MP3 incompleta. |
| 1066 | Frame repair did not finish · check Activity for completed repairs | Reparación de tramas incompleta · Consulta las reparaciones terminadas en Actividad |
| 1067 | A lossless repair is one confirmed batch of verified writes: it can't hold part-way. | La reparación sin pérdidas se realiza en un solo lote confirmado de escrituras verificadas y no se puede pausar. |
| 1068 | Select one or more files to repair. | Selecciona uno o más archivos para reparar. |
| 1069 | The repair preview must be refreshed before confirming. | Actualiza la vista previa de la reparación antes de confirmar. |
| 1070 | Audio repair is unavailable in Safe Mode. | La reparación de audio no está disponible en el modo seguro. |
| 1071 | The selected files changed. Preview again. | Han cambiado los archivos seleccionados. Vuelve a abrir la vista previa. |
| 1072 | Repair stopped · check Activity for completed files | Reparación detenida · Consulta los archivos terminados en Actividad |
| 1073 | Repair result unavailable · check Activity | Resultado de la reparación no disponible · Consulta Actividad |
| 1074 | The write access changed meanwhile. Open a fresh preview. | Mientras tanto cambió el permiso de escritura. Abre una vista previa nueva. |
| 1075 | The write access changed meanwhile. Preview again. | Mientras tanto cambió el permiso de escritura. Vuelve a abrir la vista previa. |
| 1092 | Another copy is in your library: {name}. | Hay otra copia en tu biblioteca: {name}. |
| 1093 | Select every track in the album to write its album gain. | Selecciona todas las pistas del álbum para escribir la ganancia del álbum. |
| 1094 | Enable loudness tag writes in Settings to preview changes. | Activa la escritura de etiquetas de volumen en Ajustes para ver los cambios. |
| 1095 | The album folder could not be checked. | No se pudo comprobar la carpeta del álbum. |
| 1096 | Every album track must be measurable and writable. | Se debe poder medir y escribir cada pista del álbum. |
| 1097 | No eligible tag changes in this selection. | No hay cambios de etiquetas aplicables a esta selección. |
| 1098 | Album gain requires a complete set of distinct track positions. | Para la ganancia del álbum, la numeración de las pistas debe estar completa y sin duplicados. |
| 1099 | Every file in this write was already processed. | Ya se han procesado todos los archivos de esta escritura. |
| 1100 | Every album track must be readable and writable. | Se debe poder leer y escribir cada pista del álbum. |
| 1101 | The album folder changed since scanning. Scan it again. | La carpeta del álbum ha cambiado desde el análisis. Vuelve a analizarla. |
| 1102 | Restored the verified backup. | Se ha restaurado la copia de seguridad verificada. |
| 1103 | ReplayGain tags changed while planning. Preview the album again. | Las etiquetas ReplayGain cambiaron durante la preparación. Vuelve a abrir la vista previa del álbum. |
| 1104 | Too many files in this folder to check album membership | Hay demasiados archivos en esta carpeta para comprobar la composición del álbum |
| 1105 | Undo the last loudness write? | ¿Deshacer la última escritura de etiquetas de volumen? |
| 1106 | Write the previewed ReplayGain tags? | ¿Escribir las etiquetas ReplayGain de la vista previa? |
| 1107 | BeatNeat can't write to the library now. Try again in a moment. | BeatNeat no puede escribir ahora en la biblioteca. Vuelve a intentarlo dentro de un momento. |
| 1108 | Nothing more was written; the files already written stay written, with their Undo. | No se ha escrito nada más. Se conservan los cambios ya escritos y puedes deshacerlos. |
| 1109 | Lossless gain changes MP3 audio in 1.5 dB steps. AAC files get playback tags only, as the AAC files with lossless gain setting chooses. | La ganancia sin pérdida ajusta el MP3 en pasos de 1,5 dB. Los archivos AAC solo reciben etiquetas de reproducción según el ajuste de ganancia sin pérdida para AAC. |
| 1111 | Album tags are held until the full album is selected. | Las etiquetas de álbum quedan pendientes hasta que selecciones el álbum completo. |
| 1112 | Adjust MP3 and AAC-LC frame gain in 1.5 dB steps without re-encoding. HE-AAC and files that can't be checked get playback tags only. | Ajusta la ganancia de las tramas MP3 y AAC-LC en pasos de 1,5 dB sin volver a codificar. Los archivos HE-AAC y los que no se pueden comprobar solo reciben etiquetas de reproducción. |
| 1113 | Lossless gain changes MP3 and AAC-LC audio in 1.5 dB steps and proves each change by decoding. HE-AAC and any AAC file that can't be checked exactly get playback tags only. | La ganancia sin pérdida ajusta el audio MP3 y AAC-LC en pasos de 1,5 dB y comprueba cada cambio mediante decodificación. Los archivos HE-AAC y los AAC que no se pueden verificar con precisión solo reciben etiquetas de reproducción. |
| 1114 | Available for tags only in your settings. | Según tus ajustes, solo está disponible para etiquetas. |
| 1116 | Apply a shared album gain and measure fresh track and album tags. | Aplicar una ganancia común al álbum y medir nuevos valores para las etiquetas de pista y álbum. |
| 1118 | Write playback loudness tags and keep the audio unchanged. | Escribe etiquetas de volumen para la reproducción sin cambiar el audio. |
| 1119 | Check the current file and its backup before restoring. | Comprobar el archivo actual y la copia de seguridad antes de restaurar. |
| 1120 | Undo restores the exact original file. | Al deshacer el cambio se restaura el archivo original exacto. |
| 1121 | Decode and verify each changed file. | Decodificar y comprobar cada archivo modificado. |
| 1123 | No selected file has a backup copy that decodes better. | Ningún archivo seleccionado tiene una copia de seguridad con menos errores de decodificación. |
| 1124 | frames don't verify | las tramas no superan la verificación |
| 1125 | gap removal cannot be verified because the first frames need data from before the start of this recording | no se puede verificar la eliminación del hueco porque las primeras tramas necesitan datos anteriores al inicio de la grabación |
| 1126 | a tag block sits before its audio | hay un bloque de etiquetas antes del audio |
| 1127 | a container box other than the media data is cut short | hay un bloque del contenedor truncado fuera de los datos multimedia |
| 1128 | the file changed while it was read | el archivo cambió durante la lectura |
| 1129 | the checksum repair needs complete, consecutive audio frames | la reparación de las sumas de comprobación requiere tramas de audio completas y consecutivas |
| 1130 | Recalculate the listed frame checksums and apply any listed playing-time repairs. Encoded audio is preserved and both files must decode to identical sound. | Recalcular las sumas de comprobación indicadas y aplicar las correcciones de duración indicadas. Se conserva el audio codificado y ambos archivos deben producir sonido idéntico al decodificarlos. |
| 1131 | Vorbis comments and pictures stay. | Se conservan los comentarios Vorbis y las imágenes. |
| 1132 | Check each file is exactly as it was in the preview. | Comprobar que cada archivo siga exactamente como en la vista previa. |
| 1133 | the file is not an MP4 container | el archivo no es un contenedor MP4 |
| 1134 | its container size already matches the file | el tamaño del contenedor ya coincide con el archivo |
| 1135 | the decoder could not verify the audio | el decodificador no pudo verificar el audio |
| 1136 | ffmpeg is not available | ffmpeg no está disponible |
| 1137 | the decoder could not play the expected audio cleanly | el decodificador no pudo reproducir el audio esperado sin errores |
| 1138 | No selected MP3 is ready for repair. | No hay ningún MP3 seleccionado listo para reparar. |
| 1139 | its header already gives the right playing time | la cabecera ya indica la duración correcta |
| 1140 | 1 ·  {n} file was refused and left unchanged.<br>2 ·  {n} files were refused and left unchanged.<br>1 000 000 ·  {n} files were refused and left unchanged. | 1 ·  Se rechazó {n} archivo y quedó sin cambios.<br>2 ·  Se rechazaron {n} archivos y quedaron sin cambios.<br>1 000 000 ·  Se rechazaron {n} archivos y quedaron sin cambios. |
| 1141 | the proposed repair did not pass verification | la reparación propuesta no superó la verificación |
| 1142 | the header lacks fields needed to keep the gapless information | a la cabecera le faltan campos necesarios para conservar la reproducción continua |
| 1143 | None of the selected FLAC files needs a repair. | Ningún archivo FLAC seleccionado necesita reparación. |
| 1144 | its frames verify | las tramas superan la verificación |
| 1145 | the backup copy holds the same bytes | la copia de seguridad contiene los mismos bytes |
| 1146 | 1 · {n} file has a forgotten padding block between the tags and the audio: it is joined to the tags, nothing is re-encoded and no sample is lost. <br>2 · {n} files have a forgotten padding block between the tags and the audio: it is joined to the tags, nothing is re-encoded and no sample is lost. <br>1 000 000 · {n} files have a forgotten padding block between the tags and the audio: it is joined to the tags, nothing is re-encoded and no sample is lost.  | 1 · En {n} archivo se unirá a las etiquetas un bloque de relleno omitido entre las etiquetas y el audio. No se vuelve a codificar nada ni se pierde ninguna muestra. <br>2 · En {n} archivos se unirá a las etiquetas un bloque de relleno omitido entre las etiquetas y el audio. No se vuelve a codificar nada ni se pierde ninguna muestra. <br>1 000 000 · En {n} archivos se unirá a las etiquetas un bloque de relleno omitido entre las etiquetas y el audio. No se vuelve a codificar nada ni se pierde ninguna muestra.  |
| 1147 | Keep the original length tag. | Conservar la etiqueta de duración original. |
| 1148 | None of the selected files has an MP4 container size to correct. | No hay que corregir el tamaño de ningún contenedor MP4 en la selección. |
| 1149 | 1 · {n} file declares more media data than it holds, often the size of a video track a downloader removed. Only that size field is corrected: every audio sample, tag and cover stays byte for byte, and both files must decode to identical audio.<br>2 · {n} files declare more media data than they hold, often the size of a video track a downloader removed. Only that size field is corrected: every audio sample, tag and cover stays byte for byte, and both files must decode to identical audio.<br>1 000 000 · {n} files declare more media data than they hold, often the size of a video track a downloader removed. Only that size field is corrected: every audio sample, tag and cover stays byte for byte, and both files must decode to identical audio. | 1 · {n} archivo indica más datos de los que contiene, a menudo por el tamaño de una pista de vídeo eliminada durante la descarga. Solo se corrige ese tamaño. Las muestras, etiquetas y carátulas se conservan byte a byte. Ambos archivos deben producir audio idéntico al decodificarlos.<br>2 · {n} archivos indican más datos de los que contienen, a menudo por el tamaño de una pista de vídeo eliminada durante la descarga. Solo se corrige ese tamaño. Las muestras, etiquetas y carátulas se conservan byte a byte. Cada par de archivos debe producir audio idéntico al decodificarlos.<br>1 000 000 · {n} archivos indican más datos de los que contienen, a menudo por el tamaño de una pista de vídeo eliminada durante la descarga. Solo se corrige ese tamaño. Las muestras, etiquetas y carátulas se conservan byte a byte. Cada par de archivos debe producir audio idéntico al decodificarlos. |
| 1150 | no copy in the mirror folders | no hay copia en las carpetas espejo |
| 1151 | no mirror folder is set (Settings &gt; Tags and names &gt; Genres &gt; Genre repair: mirror folders) | no hay ninguna carpeta espejo configurada (Ajustes &gt; Etiquetas y nombres &gt; Géneros &gt; Reparación de géneros: carpetas espejo) |
| 1152 | no MPEG audio found | no se encontró audio MPEG |
| 1153 | the backup copies decode no better | las copias de seguridad no se decodifican mejor |
| 1154 | not a FLAC file | no es un archivo FLAC |
| 1155 | not an MP3 | no es un MP3 |
| 1156 | not an M4A or MP4 file | no es un archivo M4A ni MP4 |
| 1157 |  Only the listed length tags (TLEN) change. |  Solo cambian las etiquetas de duración indicadas (TLEN). |
| 1158 | it is write-protected. Remove the protection, then repair it | el archivo está protegido contra escritura. Quita la protección antes de repararlo |
| 1159 | Record the repair so Activity can undo it, and audit the file again. | Registrar la reparación para poder deshacerla en Actividad y volver a comprobar el archivo. |
| 1160 | 1 · {n} file is encoded again with the same sample rate, bit depth and channels; the decoded audio is checked to match. <br>2 · {n} files are encoded again with the same sample rate, bit depth and channels; the decoded audio is checked to match. <br>1 000 000 · {n} files are encoded again with the same sample rate, bit depth and channels; the decoded audio is checked to match.  | 1 · Se vuelve a codificar {n} archivo con la misma frecuencia de muestreo, profundidad y canales. Se verifica que el audio decodificado coincida. <br>2 · Se vuelven a codificar {n} archivos con la misma frecuencia de muestreo, profundidad y canales. Se verifica que el audio decodificado coincida. <br>1 000 000 · Se vuelven a codificar {n} archivos con la misma frecuencia de muestreo, profundidad y canales. Se verifica que el audio decodificado coincida.  |
| 1161 | its audio samples could not be counted | no se pudieron contar las muestras de audio |
| 1162 | 1 · {n} file gets a header that gives the right playing time. Every audio frame stays byte for byte and both files must decode to identical audio.<br>2 · {n} files get a header that gives the right playing time. Every audio frame stays byte for byte and both files must decode to identical audio.<br>1 000 000 · {n} files get a header that gives the right playing time. Every audio frame stays byte for byte and both files must decode to identical audio. | 1 · {n} archivo recibe una cabecera con la duración correcta. Se conserva cada byte de las tramas de audio y ambos archivos deben producir audio idéntico al decodificarlos.<br>2 · {n} archivos reciben una cabecera con la duración correcta. Se conserva cada byte de las tramas de audio y cada par de archivos debe producir audio idéntico al decodificarlos.<br>1 000 000 · {n} archivos reciben una cabecera con la duración correcta. Se conserva cada byte de las tramas de audio y cada par de archivos debe producir audio idéntico al decodificarlos. |
| 1163 | only MP3 and FLAC files are repaired | solo se reparan archivos MP3 y FLAC |
| 1164 | extra bytes after the last frame prevent verification of gap removal | hay bytes tras la última trama que impiden verificar la eliminación del hueco |
| 1165 | Undo in Activity puts the original back from the recovery folder. | «Deshacer», en Actividad, restaura el original desde la carpeta de recuperación. |
| 1166 | the file could not be read | no se pudo leer el archivo |
| 1167 | its length information could not be verified | no se pudieron verificar los datos de duración |
| 1168 | the VBRI repair needs complete, consecutive audio frames | la reparación VBRI requiere tramas de audio completas y consecutivas |
| 1169 | the VBRI header or its seek table cannot be rebuilt safely | no se puede reconstruir con seguridad la cabecera VBRI o su tabla de búsqueda |
| 1170 | Write the repaired file beside it and verify it (decoding both files). | Escribir el archivo reparado junto al original y verificarlo decodificando ambos. |
| 1173 | Verify the current track and its recovery copy before restoring. | Comprobar la pista actual y su copia de recuperación antes de restaurar. |
| 1184 | Verify the tags and audio before saving each file. | Comprobar las etiquetas y el audio antes de guardar cada archivo. |
| 1186 | BeatNeat can't write to the library now. Try again in a moment. | BeatNeat no puede escribir ahora en la biblioteca. Vuelve a intentarlo dentro de un momento. |
| 1187 | 1 · {n} file changed since the last scan. Scan its folder, then look again.<br>2 · {n} files changed since the last scan. Scan their folder, then look again.<br>1 000 000 · {n} files changed since the last scan. Scan their folder, then look again. | 1 · {n} archivo cambió desde el último análisis. Analiza su carpeta y vuelve a buscar.<br>2 · {n} archivos cambiaron desde el último análisis. Analiza su carpeta y vuelve a buscar.<br>1 000 000 · {n} archivos cambiaron desde el último análisis. Analiza su carpeta y vuelve a buscar. |
| 1188 | Check each song and its original before it is put back. | Comprobar cada canción y su original antes de restaurarlo. |
| 1189 | Make the trimmed copy beside the song and compare its sound. | Crear la copia recortada junto a la canción y comparar el audio. |
| 1190 | 1 · {n} could not be trimmed and stayed as it was: {why}.<br>2 · {n} could not be trimmed and stayed as they were: {why}.<br>1 000 000 · {n} could not be trimmed and stayed as they were: {why}. | 1 · No se pudo recortar {n} canción y quedó intacta: {why}.<br>2 · No se pudieron recortar {n} canciones y quedaron intactas: {why}.<br>1 000 000 · No se pudieron recortar {n} canciones y quedaron intactas: {why}. |
| 1191 | A player without gapless playback plays an MP3 up to {start} s more at the start and {end} s more at the end. | Un reproductor sin reproducción continua puede reproducir hasta {start} s más al inicio de un MP3 y {end} s más al final. |
| 1192 | The trim stopped. {why} | Se detuvo el recorte. {why} |
| 1194 | The file is not there any more. Scan its folder, then look again. | El archivo ya no está. Analiza la carpeta y vuelve a buscar. |
| 1196 | Nothing was trimmed. {why} | No se ha recortado nada. {why} |
| 1197 | No song was to be put back. | No había canciones que restaurar. |
| 1198 | No song was trimmed and no file was changed. | No se recortó ninguna canción ni se modificó ningún archivo. |
| 1199 | 1 · {n} songs can't be trimmed now, for example {first}<br>2 · {n} songs can't be trimmed now, for example {first}<br>1 000 000 · {n} songs can't be trimmed now, for example {first} | 1 · Ahora no se pueden recortar {n} canciones, por ejemplo {first}<br>2 · Ahora no se pueden recortar {n} canciones, por ejemplo {first}<br>1 000 000 · Ahora no se pueden recortar {n} canciones, por ejemplo {first} |
| 1200 | cannot be trimmed. | no se puede recortar. |
| 1201 | 1 · The Library could not be updated for {n} song: scan its folder.<br>2 · The Library could not be updated for {n} songs: scan their folders.<br>1 000 000 · The Library could not be updated for {n} songs: scan their folders. | 1 · No se pudo actualizar la biblioteca para {n} canción. Analiza su carpeta.<br>2 · No se pudo actualizar la biblioteca para {n} canciones. Analiza sus carpetas.<br>1 000 000 · No se pudo actualizar la biblioteca para {n} canciones. Analiza sus carpetas. |
| 1202 | {parts}, and no other was changed.{undo} | Resultado: {parts}. No se modificó ninguna otra canción.{undo} |
| 1203 | 1 · {n} song is still trimmed.<br>2 · {n} songs are still trimmed.<br>1 000 000 · {n} songs are still trimmed. | 1 · {n} canción sigue recortada.<br>2 · {n} canciones siguen recortadas.<br>1 000 000 · {n} canciones siguen recortadas. |
| 1204 | The music that stays is not changed. | La música que se conserva no cambia. |
| 1205 |  Undo is in Activity. |  Puedes deshacerlo en Actividad. |
| 1206 | 1 · {n} is in a format BeatNeat cannot trim.<br>2 · {n} are in a format BeatNeat cannot trim.<br>1 000 000 · {n} are in a format BeatNeat cannot trim. | 1 · BeatNeat no puede recortar el formato de {n} archivo.<br>2 · BeatNeat no puede recortar el formato de {n} archivos.<br>1 000 000 · BeatNeat no puede recortar el formato de {n} archivos. |
| 1207 | BeatNeat can't write to the library now. Try again in a moment. | BeatNeat no puede escribir ahora en la biblioteca. Vuelve a intentarlo dentro de un momento. |
| 1226 | The tracks already have this cover. | Las canciones ya tienen esta carátula. |
| 1229 | 1 · {n} image could not be put back.<br>2 · {n} images could not be put back.<br>1 000 000 · {n} images could not be put back. | 1 · No se pudo restaurar {n} imagen.<br>2 · No se pudieron restaurar {n} imágenes.<br>1 000 000 · No se pudieron restaurar {n} de imágenes. |
| 1232 | Recheck the chosen picture and track identities | Volver a comprobar la imagen elegida y la identidad de las canciones |
| 1233 | Check the folders that should receive the new album image files. | Marca las carpetas que deben recibir los nuevos archivos de imagen del álbum. |
| 1236 | Plex refused the request | Plex rechazó la solicitud |
| 1237 | First {limit} of {total} folders. Review the remaining folders separately. | Las primeras {limit} de {total} carpetas. Revisa las demás por separado. |
| 1239 | No usable front cover was found. | No se encontró ninguna carátula frontal utilizable. |
| 1241 | Preview moving the listed mixed-album folders' shared images to recovery. | Ver una vista previa del traslado a recuperación de las imágenes compartidas en las carpetas de la lista con varios álbumes. |
| 1242 | Preview moving the shared folder images to recovery. | Ver una vista previa del traslado de las imágenes compartidas a la carpeta de recuperación. |
| 1243 | Preview the folder action before confirming it. | Consulta la vista previa de la acción sobre la carpeta antes de confirmarla. |
| 1244 | No Plex poster is ready to repair. | No hay ningún póster de Plex listo para reparar. |
| 1245 | There are no eligible same-album folders to choose. | No hay carpetas válidas del mismo álbum para elegir. |
| 1246 | No approved cover can be written. | No se puede escribir ninguna carátula aprobada. |
| 1247 | Two choices include the same folder. Uncheck one folder or remove its copy to the other album folder before previewing again. | Dos opciones incluyen la misma carpeta. Desmarca una carpeta o quita la copia a la otra carpeta del álbum antes de volver a abrir la vista previa. |
| 1248 | Preview the approved folder covers before writing. | Consulta la vista previa de las carátulas de carpeta aprobadas antes de escribir. |
| 1249 | Record its recovery location | Registrar su ubicación de recuperación |
| 1250 | Preview the remaining folders before writing again. | Consulta la vista previa de las carpetas restantes antes de volver a escribir. |
| 1251 | This selection includes an embedded or discovered cover. This window is read-only while the background server writes. Take over writing to preview it here. | La selección incluye una carátula incrustada o encontrada. Esta ventana es de solo lectura mientras escribe el servidor en segundo plano. Toma el control de la escritura para ver aquí la vista previa. |
| 1253 | The current cover is under your preferred {value} px. | La carátula actual mide menos de los {value} px que prefieres. |
| 1254 | The file holding the chosen cover could not be read. | No se pudo leer el archivo que contiene la carátula elegida. |
| 1256 | Verify the recovery copies | Verificar las copias de recuperación |
| 1257 | Write and verify the approved covers | Escribir y verificar las carátulas aprobadas |
| 1258 | BeatNeat can't write to the library now. Try again in a moment. | BeatNeat no puede escribir ahora en la biblioteca. Vuelve a intentarlo dentro de un momento. |
| 1259 | the file changed since it was reviewed | el archivo ha cambiado desde que lo revisaste |
| 1260 | Keep this credit with any copy you share. | Conserva esta mención en todas las copias que compartas. |
| 1261 | Put the verified copy in place. | Colocar la copia verificada en su sitio. |
| 1262 | Check the picture code. Copy the whole code from the picture you reviewed. | Compruebe el código de la imagen. Copie el código completo de la imagen que revisó. |
| 1263 | {action} in {path} ({size} px, proposed {proposed}). | {action} en {path} ({size} px, propuesta: {proposed}). |
| 1264 | Enter the web address and code of the picture you reviewed. | Introduzca la dirección web y el código de la imagen que revisó. |
| 1265 | Check each file is still as the write left it. | Comprobar que cada archivo siga como quedó tras la escritura. |
| 1266 | Record the write in Activity. | Registrar la escritura en Actividad. |
| 1267 | Record the Undo in Activity. | Registrar en Actividad que se ha deshecho. |
| 1268 | The cover the file has now is the reviewed one: Full Auto leaves it as it is. | La carátula actual del archivo es la revisada. El modo automático la deja como está. |
| 1269 | Selected cover: {selected} px. Embedded cover: {embedded} px after the size cap. | Carátula elegida: {selected} px. Carátula insertada tras aplicar el límite de tamaño: {embedded} px. |
| 1270 | The cover is {size} px, under the preferred {minimum} px: no larger cover was offered, so it is written and marked for a later upgrade. | La carátula de {size} px está por debajo de los {minimum} px preferidos. No se ofreció otra mayor, así que se escribe y se marca para mejorarla más adelante. |
| 1271 |  The cover is a stand-in for an original that was not found, and is marked so a later check can look for one. |  La carátula sustituye a una original que no se encontró. Se marca para volver a buscar la original en otra comprobación. |
| 1272 | Check each file is exactly as it was in the preview. | Comprobar que cada archivo esté exactamente como en la vista previa. |
| 1273 | Write the cover into a copy of the file and verify it. | Escribir la carátula en una copia del archivo y verificarla. |
| 1274 | This title does not identify one release. Choose a cover for each track. | Este título no identifica una sola edición. Elige una carátula para cada canción. |
| 1275 | Apply or clear the current cover preview before choosing another image. | Aplica o borra la vista previa de carátula actual antes de elegir otra imagen. |
| 1276 | The preview exceeds the cover cache. Review fewer albums at once. | La vista previa supera la capacidad de la caché de carátulas. Revisa menos álbumes a la vez. |
| 1277 | Cancelled.{kept} | Cancelado.{kept} |
| 1278 | The chosen cover changed. Review the current image again. | La carátula elegida ha cambiado. Vuelve a revisar la imagen actual. |
| 1279 | BeatNeat can't write to the library now. Try again in a moment. | BeatNeat no puede escribir ahora en la biblioteca. Vuelve a intentarlo dentro de un momento. |
| 1280 | The file is empty. | El archivo está vacío. |
| 1281 | This selection is limited to one file. | Esta selección se limita a un archivo. |
| 1282 | Cover kept by your field policy (Fill only if empty). | La regla de campo «Rellenar solo si está vacío» conserva la carátula. |
| 1284 | The track already has this picture. | La canción ya tiene esta imagen. |
| 1285 | Review the current and new front covers before writing. | Revisa la carátula frontal actual y la nueva antes de escribir. |
| 1286 | Select {count} tracks or fewer for one cover review. | Selecciona como máximo {count} canciones por revisión de carátulas. |
| 1288 | An album and album artist are needed to share a cover. | Para compartir una carátula se necesitan el álbum y su artista. |
| 1289 | Cover kept by your field policy (Never change). | La regla de campo «No cambiar nunca» conserva la carátula. |
| 1290 | The checked tracks have no cover changes to write. | No hay cambios de carátula que escribir en las canciones marcadas. |
| 1291 | The cover chosen for {name} was not applied. {reason} | No se aplicó la carátula elegida para {name}. {reason} |
| 1294 | The track's tags or embedded cover could not be read. | No se pudieron leer las etiquetas o la carátula incrustada de la canción. |
| 1295 | This window is read-only while the background server writes. Take over writing to write the chosen cover. | Esta ventana es de solo lectura mientras escribe el servidor en segundo plano. Asume el control de la escritura para escribir la carátula elegida. |
| 1296 | 1 · Preview ready. {n} track will get its reviewed cover.<br>2 · Preview ready. {n} tracks will get their reviewed cover.<br>1 000 000 · Preview ready. {n} tracks will get their reviewed cover. | 1 · Vista previa lista. {n} canción recibirá su carátula revisada.<br>2 · Vista previa lista. {n} canciones recibirán su carátula revisada.<br>1 000 000 · Vista previa lista. {n} canciones recibirán su carátula revisada. |
| 1298 | The write access changed meanwhile. Look in Activity for this change. | Mientras tanto cambió el permiso de escritura. Busca este cambio en Actividad. |
| 1299 | Choose a JPEG or PNG file for the background server. This window is read-only while the background server writes. Take over writing to use another cover source. | Elige un archivo JPEG o PNG para el servidor en segundo plano. Esta ventana es de solo lectura mientras escribe el servidor. Asume el control de la escritura para usar otra fuente de carátulas. |
| 1300 | BeatNeat can't write to the library now. Try again in a moment. | BeatNeat no puede escribir ahora en la biblioteca. Vuelve a intentarlo dentro de un momento. |
| 1302 | Write in batches; each file is read again and left alone if it changed. | Se escribe por lotes. Se vuelve a leer cada archivo y, si ha cambiado, se deja intacto. |
| 1304 | {n} tracks changed since the plan and are left out. | Pistas omitidas por haber cambiado desde la planificación: {n}. |
| 1305 | {n} changed since the preview and were left alone. | Pistas sin modificar por cambios desde la vista previa: {n}. |
| 1307 | Go on from where the repair paused, with the same confirmation. | Reanuda la corrección donde se pausó con la misma confirmación. |
| 1308 | {n} left out (listed in Activity with their reasons). | Pistas omitidas: {n}. Consulta los motivos en Actividad. |
| 1309 | The repair stopped: {message} | Se detuvo la corrección: {message} |
| 1311 | The undo stopped: {message} | Se detuvo la restauración: {message} |
| 1312 | {n} could not be written. | Errores de escritura: {n}. |
| 1313 | {n} tracks were held by the genre order checks. | Pistas apartadas al comprobar el orden de los géneros: {n}. |
| 1314 | This track has a protected content label. | Esta pista tiene una etiqueta de contenido protegida. |
| 1315 | The existing genre rules hold this track. | Las reglas de género actuales dejan esta pista sin cambios. |
| 1316 | Genres per track is set to One genre. | El ajuste de géneros por pista permite un solo género. |
| 1317 | Only the genre changes; every other tag, the file name and the audio stay. | Solo cambia el género. Las demás etiquetas, el nombre del archivo y el audio no cambian. |
| 1320 | Backups need {size} GB in the recovery folder | Las copias de seguridad necesitan {size} GB en la carpeta de recuperación |
| 1322 | Nothing was written. | No se guardó nada. |
| 1323 | The rules would change a genre's letters or digits | Las reglas cambiarían letras o cifras de un género |
| 1324 | it holds {size} GB now | espacio ocupado: {size} GB |
| 1325 | Paused with {n} left. Choose Continue to repair those tracks. | En pausa. Pistas pendientes: {n}. Elige «Continuar» para corregirlas. |
| 1326 | Pausing after the batch being written; what was written stays. | Se pausará tras el lote actual. Se conservan los cambios guardados. |
| 1327 | Record each batch in Activity. | Registra cada lote en Actividad. |
| 1332 | {file} left out: {reason} | Se omitió {file}: {reason} |
| 1333 | And {n} more left out for their path. | Otras pistas omitidas por su ruta: {n}. |
| 1334 | Where the genres come from: {sources}. | Origen de los géneros: {sources}. |
| 1336 | End after the batch being written and forget the rest of the repair. BeatNeat asks first. | Tras pedir confirmación, termina el lote actual y descarta el resto de la corrección. |
| 1337 | If {provider} is enabled, wait for it to update after each batch. Record the result in Activity. | Si {provider} está activo, esperar a que se actualice después de cada lote. El resultado se registra en Actividad. |
| 1338 | Verify the recovery copies and restore the batch. | Verifica las copias de recuperación y restaura el lote. |
| 1339 | Save the playlist's full order and read it back. | Guardar el orden completo de la lista y volver a leerlo. |
| 1341 | Read each playlist again; one that changed since this preview is refused. | Volver a leer cada lista y rechazar las que hayan cambiado desde esta vista previa. |
| 1342 | Undo puts each playlist back exactly in its saved order. | «Deshacer» devuelve cada lista exactamente a su orden guardado. |
| 1343 | Read each playlist; one changed in JRiver since is left alone. | Leer cada lista y dejar como están las modificadas desde entonces en JRiver. |
| 1344 | Playlist edits wait until your JRiver build is verified on a real install. The preview shows what the repair would do; it can't be started yet. | Las listas no se pueden editar hasta que se verifique tu versión de JRiver en una instalación real. La vista previa muestra los efectos de la reparación. Aún no puedes iniciarla. |
| 1346 | Select a cover available to save. | Selecciona una carátula que se pueda guardar. |
| 1347 | Both pictures are needed. Preview again. | Se necesitan ambas imágenes. Vuelve a abrir la vista previa. |
| 1348 | The selection changed. Check the device again. | La selección ha cambiado. Vuelve a comprobar el dispositivo. |
| 1350 | 1 · Ready to drop {n} cached cover from Kodi.<br>2 · Ready to drop {n} cached covers from Kodi.<br>1 000 000 · Ready to drop {n} cached covers from Kodi. | 1 · Todo listo para eliminar {n} carátula de la caché de Kodi.<br>2 · Todo listo para eliminar {n} carátulas de la caché de Kodi.<br>1 000 000 · Todo listo para eliminar {n} carátulas de la caché de Kodi. |
| 1351 | A cover or folder changed. Check the device again. | Ha cambiado una carátula o carpeta. Vuelve a comprobar el dispositivo. |
| 1355 | Undo moves the picture to the recovery folder. | «Deshacer» mueve la imagen a la carpeta de recuperación. |
| 1356 | Undo the saved pictures together or one at a time in Activity. Undo moves matching pictures to the recovery folder. | En Actividad puedes deshacer todas las imágenes guardadas juntas o de una en una. «Deshacer» mueve las imágenes que coinciden a la carpeta de recuperación. |
| 1357 | 1 · Repair {n} confirmed playlist entry for {device}.<br>2 · Repair {n} confirmed playlist entries for {device}.<br>1 000 000 · Repair {n} confirmed playlist entries for {device}. | 1 · Reparar {n} entrada confirmada de una lista de reproducción de {device}.<br>2 · Reparar {n} entradas confirmadas de listas de reproducción de {device}.<br>1 000 000 · Reparar {n} entradas confirmadas de listas de reproducción de {device}. |
| 1358 | Undo restores the verified original picture. | Deshacer restaura la imagen original verificada. |
| 1359 | Undo restores the verified original playlist bytes. | Deshacer restaura los bytes originales verificados de las listas. |
| 1360 | Save new pictures here first. For earlier saves, use Kodi's Update library. | Guarda aquí primero las imágenes nuevas. Para las ya guardadas, usa Actualizar biblioteca en Kodi. |
| 1361 | 1 · Save {n} new cover in the listed folders.<br>2 · Save {n} new covers in the listed folders.<br>1 000 000 · Save {n} new covers in the listed folders. | 1 · Guardar {n} carátula nueva en las carpetas indicadas.<br>2 · Guardar {n} carátulas nuevas en las carpetas indicadas.<br>1 000 000 · Guardar {n} carátulas nuevas en las carpetas indicadas. |
| 1362 | The saved folders changed. Check the device again. | Las carpetas guardadas han cambiado. Vuelve a comprobar el dispositivo. |
| 1364 | 1 · Ask {device} to scan {n} folder for new album pictures.<br>2 · Ask {device} to scan {n} folders for new album pictures.<br>1 000 000 · Ask {device} to scan {n} folders for new album pictures. | 1 · Pedir a {device} que busque nuevas carátulas en {n} carpeta.<br>2 · Pedir a {device} que busque nuevas carátulas en {n} carpetas.<br>1 000 000 · Pedir a {device} que busque nuevas carátulas en {n} carpetas. |
| 1365 | Select one replacement at a time, on its own. | Selecciona una sola sustitución cada vez, sin otras imágenes. |
| 1367 | This restores the original playlist entries from the verified copies. | Se restaurarán las entradas originales de las listas a partir de las copias verificadas. |
| 1368 | The cover confirmations are not unique. Preview again. | Hay confirmaciones de carátula duplicadas. Vuelve a abrir la vista previa. |
| 1369 | Verify the picture still matches the one written. | Verificar que la imagen aún coincida con la que se escribió. |
| 1370 | Wait for Kodi to finish any current scan. Scan one folder at a time. | Esperar a que Kodi termine cualquier análisis en curso. Analizar las carpetas de una en una. |
| 1371 | Looks for every file of your backup copies (the mirror folders in Settings) in your library, and says what happened to each one that is missing, changed or empty. The check only reads. A file that BeatNeat still keeps in its recovery folder can be restored after a preview. A restore has its own Undo. | Busca en tu biblioteca todos los archivos de tus copias de seguridad (las carpetas espejo de Ajustes) e indica qué ocurrió con cada uno que falta, ha cambiado o está vacío. La comprobación solo lee. Un archivo que BeatNeat aún conserva en su carpeta de recuperación se puede restaurar tras una vista previa. Cada restauración se puede deshacer. |
| 1372 | Read each file again, and check that it is still as before the write and that nothing newer was decided about it. | Volver a leer cada archivo y comprobar que sigue como antes de la escritura y que no se decidió nada más reciente sobre él. |
| 1374 | No approval was given back; each file has its reason. | No se ha restablecido ninguna aprobación. Consulta el motivo de cada archivo. |
| 1375 | In earlier versions, a Bulk Apply that stopped part-way put every file it had written back from its backup, but left the files' approvals marked as used: Review showed them as applied and no longer offered them. This tool finds those files and gives their approvals back. No file is written; Undo marks them as used again. | En versiones anteriores, una aplicación por lotes que se detenía a medias restauraba desde su copia de seguridad todos los archivos que había escrito, pero dejaba sus aprobaciones marcadas como usadas: Revisión los mostraba como aplicados y ya no los ofrecía. Esta herramienta encuentra esos archivos y les devuelve sus aprobaciones. No se escribe ningún archivo. «Deshacer» vuelve a marcarlas como usadas. |
| 1376 | nothing qualifies now | ahora ningún archivo cumple los requisitos |
| 1377 | 1 · Preview ready: {n} approval would be given back. Give back… asks once; no file is written.<br>2 · Preview ready: {n} approvals would be given back. Give back… asks once; no file is written.<br>1 000 000 · Preview ready: {n} approvals would be given back. Give back… asks once; no file is written. | 1 · Vista previa lista. Se restablecería {n} aprobación. «Restablecer…» pide una sola confirmación. No se escribe ningún archivo.<br>2 · Vista previa lista. Se restablecerían {n} aprobaciones. «Restablecer…» pide una sola confirmación. No se escribe ningún archivo.<br>1 000 000 · Vista previa lista. Se restablecerían {n} aprobaciones. «Restablecer…» pide una sola confirmación. No se escribe ningún archivo. |
| 1378 | Nothing to give back · {reason} | Sin aprobaciones que restablecer · {reason} |
| 1379 | Record how each approval was marked before, so Undo can put it back. | Registrar cómo estaba marcada antes cada aprobación, para que «Deshacer» pueda restaurarlo. |
| 1380 | 1 · The {n} approval given back are marked as used again, and each file's record gets back exactly what it held before. No file is written.<br>2 · The {n} approvals given back are marked as used again, and each file's record gets back exactly what it held before. No file is written.<br>1 000 000 · The {n} approvals given back are marked as used again, and each file's record gets back exactly what it held before. No file is written. | 1 · La aprobación restablecida ({n}) se volverá a marcar como usada. El registro recuperará exactamente su contenido anterior. No se escribirá ningún archivo.<br>2 · Las {n} aprobaciones restablecidas se volverán a marcar como usadas. Cada registro recuperará exactamente su contenido anterior. No se escribirá ningún archivo.<br>1 000 000 · Las {n} aprobaciones restablecidas se volverán a marcar como usadas. Cada registro recuperará exactamente su contenido anterior. No se escribirá ningún archivo. |
| 1381 | Select its approved proposal again and give the file its approved state. | Volver a seleccionar la propuesta aprobada y devolver al archivo su estado de aprobado. |
| 1383 | Nothing to give back: tick the files to give back. | No hay aprobaciones que restablecer. Marca los archivos que quieras volver a aprobar. |
| 1384 | Whether an approval was given back is not known. Undo reverses it. | Se desconoce si se ha restablecido alguna aprobación. Puedes deshacer el cambio. |
| 1385 | Check each file, its record and its decisions are still as the give-back left them; one that changed stays as it is. | Comprobar que cada archivo, su registro y sus decisiones siguen igual que al restablecer la aprobación. Si algo ha cambiado, se deja como está. |
| 1386 | Mark each approval as it was before. | Marcar cada aprobación como estaba antes. |
| 1387 | The Library file is empty (0 bytes); the mirror copy has its bytes | El archivo de la Biblioteca está vacío (0 bytes). La copia espejo conserva los datos. |
| 1388 | Removed as a poorer duplicate; the copy it kept is in the Library | Se eliminó como duplicado de peor calidad. La copia conservada está en la Biblioteca. |
| 1389 | The app saw this file, and no removal or move is recorded | La aplicación detectó este archivo. No consta que se haya eliminado ni movido. |
| 1390 | Its approved proposal is no longer stored. | La propuesta aprobada ya no está guardada. |
| 1391 | Its record or its approval changed since the preview, so its approval was not given back. | El registro o la aprobación ha cambiado desde la vista previa. No se ha restablecido la aprobación. |
| 1392 | BeatNeat has no exact record of the file this approval was written for, so nothing proves that the file is unchanged. Approve it again in Review. | BeatNeat no tiene un registro exacto del archivo para el que se escribió esta aprobación, así que nada demuestra que el archivo no haya cambiado. Vuelve a aprobarlo en Revisión. |
| 1393 | The file changed since its write was put back. | El archivo ha cambiado desde que se restauró. |
| 1394 | The file changed since the preview, so its approval was not given back. | El archivo ha cambiado desde la vista previa. No se ha restablecido su aprobación. |
| 1395 | Its audio has no fingerprint of its own, so its state before the write cannot be rebuilt exactly. Identify it again from the Library. | El audio no tiene huella propia. No se puede reconstruir su estado exacto anterior a la escritura. Vuelve a identificarlo desde la Biblioteca. |
| 1396 | The file was fingerprinted again since, with another result. | Se ha vuelto a calcular la huella del archivo con otro resultado. |
| 1397 | File no longer in the library: It was removed from the library (its record is marked unavailable). | El archivo ya no está en la biblioteca. Se quitó y su registro está marcado como no disponible. |
| 1398 | The Bulk Apply that put it back kept its approval itself, so there is nothing to give back. | La aplicación por lotes conservó la aprobación al restaurar el archivo. No hay nada que restablecer. |
| 1399 | File no longer in the library: The file is not on disk any more. | El archivo ya no está en la biblioteca. Ya no se encuentra en el disco. |
| 1400 | The file is no longer at the path its write was put back to, or left it since. | El archivo ya no está en la ruta de restauración o se movió después. |
| 1401 | A newer decision exists for this file, so its earlier approval is not brought back. | Hay una decisión más reciente para este archivo. No se restablece su aprobación anterior. |
| 1402 | The file cannot be read now, or its last scan could not read it. Scan it again first. | El archivo no se puede leer o no se pudo leer en el último análisis. Vuelve a analizarlo primero. |
| 1403 | File no longer in the library: Its record is no longer in the database. | El archivo ya no está en la biblioteca. Su registro ya no está en la base de datos. |
| 1404 | A repair of the file was undone too, and nothing proves that this Apply made and undid it. Approve it again in Review. | También se deshizo una reparación del archivo, y nada demuestra que esta aplicación la hiciera y la deshiciera. Vuelve a aprobarlo en Revisión. |
| 1405 | The research its approval came from is no longer stored. | Ya no se conserva la investigación que dio lugar a la aprobación. |
| 1406 | The file was researched again since its write was put back; decide its new proposal in Review. | Se volvió a investigar el archivo tras restaurarlo. Decide sobre la nueva propuesta en Revisión. |
| 1407 | Its write was undone on request with Undo, not put back by a failed Apply. Approve it again in Review if you still want it. | Se deshizo la escritura a petición del usuario. La restauración no se debió a un fallo al aplicar. Si aún quieres el cambio, apruébalo de nuevo en Revisión. |
| 1408 | The file was written, or a write of it was started, since its write was put back. | Desde la restauración se ha escrito el archivo o se ha iniciado una escritura. |
| 1409 | Move each copy back to its path and verify it. | Devolver cada copia a su ruta y verificarla. |
| 1410 | nothing can be restored now | ahora no se puede restaurar nada |
| 1411 | 1 · Preview ready: {n} file would be restored. Apply… asks once before anything moves.<br>2 · Preview ready: {n} files would be restored. Apply… asks once before anything moves.<br>1 000 000 · Preview ready: {n} files would be restored. Apply… asks once before anything moves. | 1 · Vista previa lista. Se restauraría {n} archivo. «Aplicar…» pide una sola confirmación antes de mover nada.<br>2 · Vista previa lista. Se restaurarían {n} archivos. «Aplicar…» pide una sola confirmación antes de mover nada.<br>1 000 000 · Vista previa lista. Se restaurarían {n} archivos. «Aplicar…» pide una sola confirmación antes de mover nada. |
| 1412 | Nothing to restore · {reason} | Nada que restaurar · {reason} |
| 1413 | Scan the restored folders and synchronize them with Plex. | Analizar las carpetas restauradas y sincronizarlas con Plex. |
| 1414 | Nothing to restore: tick files with a recovery copy. | No hay nada que restaurar. Marca archivos con una copia de recuperación. |
| 1415 | The sidecar choice changed. Preview it again before writing. | La selección del archivo NFO ha cambiado. Vuelve a abrir la vista previa antes de escribirlo. |
| 1416 | Check that the scanned folder and destination still match the preview. | Comprobar que la carpeta analizada y el destino aún coinciden con la vista previa. |
| 1417 | Preview a new sidecar before writing it. | Abre la vista previa del nuevo archivo NFO antes de escribirlo. |
| 1418 | The sidecar preview could not be read. Preview it again. | No se pudo leer la vista previa del archivo NFO. Vuelve a abrirla. |
| 1420 | Review the fields and destination. Writing this sidecar can be undone. | Revisa los campos y el destino. Puedes deshacer la escritura de este archivo NFO. |
| 1421 | Plex reads local NFO files from 1.43.5, but doesn't promise to import every field. BeatNeat writes the fields documented for this format. | A partir de la versión 1.43.5, Plex lee archivos NFO locales, pero no garantiza la importación de todos los campos. BeatNeat escribe los campos documentados para este formato. |
| 1422 | Use Undo here or in Activity to reverse this write. | Usa Deshacer aquí o en Actividad para revertir esta escritura. |
| 1423 | Sidecar Undo complete. The written file is in recovery. | Se ha deshecho la escritura. El archivo NFO escrito está en la carpeta de recuperación. |
| 1424 | The sidecar operation returned an unexpected response. | La operación del archivo NFO devolvió una respuesta inesperada. |
| 1425 | Write the exact XML and verify the resulting sidecar. | Escribir el XML exacto y verificar el archivo NFO resultante. |
| 1427 | Create this sidecar and verify the written file. | Crear este archivo NFO y verificar el archivo escrito. |
| 1428 | Merge {quantity} into {key} | Fusionar {quantity} con {key} |
| 1429 | Not merged ({code}): {detail} | Sin fusionar ({code}): {detail} |
| 1430 | re-file {tracks} by their tags | reclasificar según sus etiquetas: {tracks} |
| 1431 | remove the agent match | eliminar la coincidencia del agente |
| 1432 | Not repaired ({code}): {detail} | Sin reparar ({code}): {detail} |
| 1433 | then the title is set to {title} | a continuación se establece el título en {title} |
| 1434 | spelling left for review ({code}): {detail} | grafía pendiente de revisión ({code}): {detail} |
| 1435 | Keep separate: {reasons} | Mantener separados: {reasons} |
| 1436 | set the title to {title} | establecer el título en {title} |
| 1437 | {title} ({key}) stays: {code} | Se conserva {title} ({key}): {code} |
| 1438 | 1. remove the online agent match (it names another act) | 1. eliminar la coincidencia del agente en línea (indica otro artista) |
| 1439 | Read each group again from Plex and check it is as the preview found it. | Volver a leer cada grupo de Plex y comprobar que siga coincidiendo con la vista previa. |
| 1440 | 1 · Preview ready: {n} group would merge in Plex. Apply… asks once first.<br>2 · Preview ready: {n} groups would merge in Plex. Apply… asks once first.<br>1 000 000 · Preview ready: {n} groups would merge in Plex. Apply… asks once first. | 1 · Vista previa lista. Se fusionaría {n} grupo en Plex. Aplicar… te pedirá confirmación una vez.<br>2 · Vista previa lista. Se fusionarían {n} grupos en Plex. Aplicar… te pedirá confirmación una vez.<br>1 000 000 · Vista previa lista. Se fusionarían {n} grupos en Plex. Aplicar… te pedirá confirmación una vez. |
| 1443 | Read Plex again to verify each item, and record the repair so Undo can put it back. | Volver a leer Plex para verificar cada entrada y registrar la reparación para poder deshacerla. |
| 1444 | The confirmation lists the first {limit}; Results lists them all. | La confirmación muestra las primeras {limit} entradas. En Resultados se muestran todas. |
| 1445 | No checked duplicate item can be merged here. | Aquí no se puede fusionar ninguna de las entradas duplicadas marcadas. |
| 1446 | Read Plex again to check each merge, and record it in Activity. | Volver a leer Plex para comprobar cada fusión y registrarla en Actividad. |
| 1448 | Read each artist's items again and check they are as the plan found them. | Volver a leer las entradas de cada artista y comprobar que sigan coincidiendo con el plan. |
| 1452 | 1 · Preview ready: {n} artist would change in Plex. Apply… asks once first.<br>2 · Preview ready: {n} artists would change in Plex. Apply… asks once first.<br>1 000 000 · Preview ready: {n} artists would change in Plex. Apply… asks once first. | 1 · Vista previa lista. Cambiaría {n} artista en Plex. Aplicar… te pedirá confirmación una vez.<br>2 · Vista previa lista. Cambiarían {n} artistas en Plex. Aplicar… te pedirá confirmación una vez.<br>1 000 000 · Vista previa lista. Cambiarían {n} artistas en Plex. Aplicar… te pedirá confirmación una vez. |
| 1454 | Re-file other acts' tracks by their tags. | Reclasificar las canciones de otros artistas según sus etiquetas. |
| 1456 | No checked group can be consolidated. | No se puede fusionar ningún grupo marcado. |
| 1457 | Record the Undo in Activity. | Registrar en Actividad que se ha deshecho. |
| 1458 | Put back its title, lock and agent match, and verify it. | Restaurar su título, bloqueo y coincidencia del agente y verificar el resultado. |
| 1459 | Read each item again and check it is as the repair left it. | Volver a leer cada entrada y comprobar que no haya cambiado desde la reparación. |
| 1460 | Remove an agent match that names another act, then set and lock the title. | Eliminar la coincidencia del agente con otro artista y luego establecer y bloquear el título. |
| 1461 | File each batch's tracks under Various Artists through the Plex sync. | Clasificar las canciones de cada lote en Various Artists mediante la sincronización con Plex. |
| 1462 | Read Plex again to check each track, and record each one in Activity. | Volver a leer Plex para comprobar cada canción y registrarlas en Actividad. |
| 1463 | {tracks} of {albums} are filed under Various Artists in Plex, in {batches} with {pause} s between them. {note} | En Plex se clasificará este contenido en Various Artists: {tracks} de {albums}. Se procesará en {batches} con pausas de {pause} s. {note} |
| 1464 | Read each item again and check that it is as the check found it. | Volver a leer cada entrada y comprobar que siga igual que en la revisión. |
| 1465 | No request sent. Check the selected changes and folder mappings. | No se ha enviado ninguna solicitud. Comprueba los cambios seleccionados y las asignaciones de carpetas. |
| 1466 | JRiver's changes join its waiting changes for an exact preview. | Los cambios de JRiver pasan a su lista de cambios pendientes para una vista previa exacta. |
| 1467 | Kodi's changes join its waiting changes for an exact preview. | Los cambios de Kodi pasan a su lista de cambios pendientes para una vista previa exacta. |
| 1468 | 1 · Left out {n} receipt without verified changes.<br>2 · Left out {n} receipts without verified changes.<br>1 000 000 · Left out {n} receipts without verified changes. | 1 · Se ha omitido {n} comprobante sin cambios verificados.<br>2 · Se han omitido {n} comprobantes sin cambios verificados.<br>1 000 000 · Se han omitido {n} comprobantes sin cambios verificados. |
| 1469 | Navidrome reads the changes with its next scan. | Navidrome leerá los cambios en su próximo análisis. |
| 1470 | No checked receipts match your server mappings. | Ningún comprobante seleccionado coincide con tus asignaciones de servidores. |
| 1471 | 1 · Left out {n} change outside the server mappings.<br>2 · Left out {n} changes outside the server mappings.<br>1 000 000 · Left out {n} changes outside the server mappings. | 1 · Se ha omitido {n} cambio sin asignación a un servidor.<br>2 · Se han omitido {n} cambios sin asignación a un servidor.<br>1 000 000 · Se han omitido {n} cambios sin asignación a un servidor. |
| 1472 | 1 · Ready to send {n} refresh request to {targets}.<br>2 · Ready to send {n} refresh requests to {targets}.<br>1 000 000 · Ready to send {n} refresh requests to {targets}. | 1 · Todo listo para enviar {n} solicitud de actualización a {targets}.<br>2 · Todo listo para enviar {n} solicitudes de actualización a {targets}.<br>1 000 000 · Todo listo para enviar {n} solicitudes de actualización a {targets}. |
| 1473 | 1 · {count} of {total} changes match a server mapping across {n} local folder in the selected receipts. Music files stay as they are.<br>2 · {count} of {total} changes match a server mapping across {n} local folders in the selected receipts. Music files stay as they are.<br>1 000 000 · {count} of {total} changes match a server mapping across {n} local folders in the selected receipts. Music files stay as they are. | 1 · Los comprobantes seleccionados abarcan {n} carpeta local. Cambios asignados a un servidor: {count} de {total}. Los archivos de música no cambian.<br>2 · Los comprobantes seleccionados abarcan {n} carpetas locales. Cambios asignados a un servidor: {count} de {total}. Los archivos de música no cambian.<br>1 000 000 · Los comprobantes seleccionados abarcan {n} carpetas locales. Cambios asignados a un servidor: {count} de {total}. Los archivos de música no cambian. |
| 1475 | Re-add the removed tracks at their original playlist positions. | Volver a añadir las canciones eliminadas en sus posiciones originales en la lista. |
| 1476 | Check the last recorded order and verify each restored position. | Comprobar el último orden registrado y verificar cada posición restaurada. |
| 1482 | Choose the value this row uses. Your choice is saved at once; files change only after Preview and Apply. | Elige el valor de esta fila. Tu elección se guarda al momento; los archivos solo cambian tras «Vista previa» y «Aplicar». |
| 1483 | Apply cancelled · nothing was written. | Aplicación cancelada · no se escribió nada. |
| 1484 | Preview the chosen changes before applying them. | Revisa los cambios elegidos en la vista previa antes de aplicarlos. |
| 1485 | Write the previewed changes; one confirmation follows. | Escribe los cambios de la vista previa tras una única confirmación. |
| 1486 | Cancel did not finish: {detail} | No se completó la cancelación – {detail} |
| 1487 | Cancel after the current group (it asks first): nothing more is written. | Cancela tras el grupo actual y te pide confirmación antes. Después no se escribe nada más. |
| 1488 | Cancel after the current step (it asks first): nothing more is written. | Cancela tras el paso actual y te pide confirmación antes. Después no se escribe nada más. |
| 1489 | Cancelled · nothing was changed. | Acción cancelada · nada ha cambiado. |
| 1490 | Cancelled · {message} | Acción cancelada · {message} |
| 1491 | Continue the exact confirmed changes. | Continúa con los cambios exactos que confirmaste. |
| 1492 | Continue at the next picture while confirmation is valid. | Continúa con la siguiente imagen mientras la confirmación siga vigente. |
| 1493 | The action did not finish: {detail} Nothing was written. | No se completó la acción – {detail} No se escribió nada. |
| 1494 | Apply did not finish: {detail} | No se terminó de aplicar – {detail} |
| 1495 | Saving your choice did not finish: {detail} Nothing was written. | No se terminó de guardar tu elección – {detail} No se escribió nada. |
| 1496 | The preview did not finish: {detail} Nothing was written. | No se completó la vista previa – {detail} No se escribió nada. |
| 1497 | The step did not finish: {detail} | No se completó el paso – {detail} |
| 1498 | Undo did not finish: {detail} | No se pudo terminar de deshacer – {detail} |
| 1499 | The write did not finish: {detail} | No se completó la escritura – {detail} |
| 1500 | This step can't hold part-way: Cancel ends it at its next safe point. | Este paso no se puede pausar. «Cancelar» lo detiene en cuanto sea seguro. |
| 1501 | There is no finished change to undo here. | Aquí no hay cambios completados que puedas deshacer. |
| 1502 | Pause before the next picture. Continue checks the confirmation again. | Pausa antes de la imagen siguiente. «Continuar» vuelve a comprobar la confirmación. |
| 1503 | The preview changed during confirmation · preview again. | La vista previa cambió durante la confirmación. Vuelve a abrirla. |
| 1504 | Choose changes to preview first. | Elige primero los cambios de la vista previa. |
| 1505 | Preview the chosen changes first; Apply stays off until a preview has run. | Abre primero la vista previa de los cambios elegidos para habilitar «Aplicar». |
| 1506 | Run the previewed request. Music files stay as they are. | Ejecuta la solicitud de la vista previa sin cambiar los archivos de música. |
| 1507 | the choice changed: preview again | selección modificada – vuelve a abrir la vista previa |
| 1508 | the filters changed: preview again | filtros modificados – vuelve a abrir la vista previa |
| 1509 | the options changed: preview again | opciones modificadas – vuelve a abrir la vista previa |
| 1510 | The choice changed since the preview · preview again. | Tu selección cambió. Vuelve a abrir la vista previa. |
| 1511 | The filters changed since the preview · preview again. | Los filtros cambiaron. Vuelve a abrir la vista previa. |
| 1512 | The options changed since the preview · preview again. | Las opciones cambiaron. Vuelve a abrir la vista previa. |
| 1513 | The selected Undo changed. Review the current result before undoing it. | La restauración seleccionada ha cambiado. Revisa el resultado actual antes de deshacerlo. |
| 1514 | Undo cancelled · nothing changed. | Se canceló la restauración · nada ha cambiado. |
| 1515 | {name} is still writing; a write is never cut off | «{name}» sigue escribiendo. Nunca se interrumpe una escritura |
| 1516 | File every split Various Artists album under Various Artists in Plex, in batches. It plans first and asks before Plex changes; media files never change. | Reclasifica por lotes todos los álbumes divididos de «Various Artists» bajo ese nombre en Plex. Confirmas después de la vista previa, antes de cambiar Plex. Los archivos no se modifican. |
| 1517 | Plex can show an artist under another spelling, file another act's tracks under it, or list one artist twice. This tool compares every Plex artist item with its tracks' tags, sets the artist's spelling as the item's title (locked), removes an agent match that names another act, re-files other acts' tracks, and merges duplicate items. Only Plex changes; media files never change. | Plex puede mostrar un artista con otra grafía, atribuirle canciones de otro artista o duplicarlo. Esta herramienta compara cada ficha con las etiquetas de sus canciones, fija y bloquea el nombre correcto, quita las coincidencias erróneas del agente, reasigna las canciones y fusiona las fichas duplicadas. Solo cambia Plex. Los archivos no se modifican. |
| 1518 | Allow a preview of replacement. The exact original bytes are saved for Undo. | Permite ver una vista previa de la sustitución. Se guarda el contenido original byte por byte para poder deshacerla. |
| 1519 | Give the places removed duplicate copies left in JRiver's static playlists to the kept copies, at the same positions, after an exact preview. | Sustituye los duplicados retirados de las listas estáticas de JRiver por las copias conservadas, en las mismas posiciones y tras una vista previa exacta. |
| 1520 | Use the saved album picture as the shared cover in its folder. For artist.jpg, choose Artist images &gt; Kodi artist picture. | Usa la imagen guardada del álbum como carátula compartida en su carpeta. Para artist.jpg, elige Imágenes de artistas &gt; Imagen de artista de Kodi. |
| 1521 | Refresh cached covers for a replacement. For a new picture, Kodi must scan the folder. | Actualiza las carátulas en caché tras una sustitución. Para una imagen nueva, Kodi debe analizar la carpeta. |
| 1522 | Repair saved playlist entries that still point to a moved library file. | Repara las entradas de listas guardadas que aún apuntan a la ruta anterior de un archivo de la biblioteca. |
| 1523 | File whole folder albums of up to 50 tracks under Various Artists in Plex. It plans first and asks before Plex changes; media files never change. | Clasifica en Plex los álbumes completos de una carpeta de hasta 50 canciones bajo «Various Artists». Verás una vista previa y tendrás que confirmar antes de cambiar Plex. Los archivos no se modifican. |
| 1524 | Write one artist or album sidecar from a scanned track. Plex reads local NFO files from 1.43.5, but doesn't promise to import every field. BeatNeat writes the fields documented for this format. | Crea un archivo NFO auxiliar de artista o álbum a partir de una canción analizada. Desde la versión 1.43.5, Plex lee archivos NFO locales sin garantizar que importe todos los campos. BeatNeat escribe los campos documentados para este formato. |
| 1525 | Preview a scratch playlist check and confirm it separately. | Muestra una vista previa de la prueba con una lista temporal. La confirmas por separado. |
| 1534 | Compare the current scope again before synchronizing. | Vuelve a comparar la selección antes de sincronizar. |
| 1539 | Another Plex sync is active. Wait for its current request to end. | Ya hay otra sincronización de Plex activa. Espera a que termine la solicitud actual. |
| 1541 | The preview or the write access changed meanwhile. Compare the scope again. | Mientras tanto cambió la vista previa o el permiso de escritura. Vuelve a comparar la selección. |
| 1543 | Safe Mode blocks requests to Plex. | El modo seguro bloquea las solicitudes a Plex. |
| 1546 | The Plex setup or the write access changed meanwhile. Compare the scope again. | Mientras tanto cambió la configuración de Plex o el permiso de escritura. Vuelve a comparar la selección. |
| 1601 | Create playlist in Plex | Crear lista en Plex |
| 1602 | Create it with the {tracks} songs that were found | Crear la lista con las {tracks} canciones encontradas |
| 1603 | The M3U file, songs and existing Plex playlists stay unchanged. | El archivo M3U, las canciones y las listas de Plex existentes quedan intactos. |
| 1604 | Undo removes an unchanged new playlist. If you added songs, it keeps the list and removes only the entries BeatNeat confirmed it added. | Deshacer elimina la lista nueva si no ha cambiado. Si añadiste canciones, BeatNeat conserva la lista y solo quita las entradas que ha podido confirmar que añadió. |
| 1605 | Remove this new Plex playlist? | ¿Eliminar esta nueva lista de Plex? |
| 1606 | Plex stopped before verification. Check the new playlist and use Undo if needed. | Plex se detuvo antes de verificar. Revisa la nueva lista y deshaz la operación si es necesario. |
| 1607 | Tick the box to go on without the {lines} skipped lines. | Marca la casilla para continuar sin las {lines} líneas omitidas. |
| 1622 | Use this saved version for future comparisons? BeatNeat will check it again. Only the record changes. | ¿Usar esta versión en futuras comparaciones? BeatNeat volverá a comprobarla. Solo cambia el registro. |
| 1634 | Keep the list and close this change | Conservar la lista y cerrar este cambio |
| 1635 | BeatNeat stops tracking this unfinished change. The playlist stays in Plex as it is now. You can't undo it here afterwards. | BeatNeat dejará de hacer un seguimiento de este cambio incompleto. La lista de reproducción se quedará en Plex tal y como está. Después no podrás deshacer este cambio aquí. |
| 1656 | Only the tags or the cover changed. That is normal after a save. BeatNeat can't tell a damaged tag from a changed one. | Solo cambiaron las etiquetas o la carátula. Es normal después de guardar. BeatNeat no puede distinguir una etiqueta dañada de una modificada. |
| 1657 | Needs a look: the sound changed with a save | Revisar: el sonido cambió al guardar |
| 1658 | Tags or cover changed | Etiquetas o carátula modificadas |
| 1659 | Sound changed on save | El sonido cambió al guardar |
| 1660 | 1 · The sound changed in {n} saved file<br>2 · The sound changed in {n} saved files<br>1 000 000 · The sound changed in {n} saved files | 1 · El sonido cambió en {n} archivo guardado<br>2 · El sonido cambió en {n} archivos guardados<br>1 000 000 · El sonido cambió en {n} archivos guardados |
| 1661 | Use the present files from now on | Usar los archivos actuales a partir de ahora |
| 1663 | BeatNeat will read each file again. Files that need a look keep their earlier records. Your music stays untouched. | BeatNeat volverá a leer cada archivo. Los que requieren revisión conservan su registro anterior. Tu música no cambia. |
| 1667 | BeatNeat could not record the sound separately. It can compare the whole file. | BeatNeat no pudo registrar el sonido por separado. Puede comparar el archivo entero. |
| 1668 | BeatNeat could not check this file again. The earlier finding still stands. | BeatNeat no pudo volver a comprobar este archivo. Se conserva el resultado anterior. |
| 1669 | 1 · {n} file is no longer in the Library.<br>2 · {n} files are no longer in the Library.<br>1 000 000 · {n} files are no longer in the Library. | 1 · {n} archivo ya no está en la biblioteca.<br>2 · {n} archivos ya no están en la biblioteca.<br>1 000 000 · {n} archivos ya no están en la biblioteca. |
| 1670 | 1 · BeatNeat checked {n} changed file again at the end.<br>2 · BeatNeat checked {n} changed files again at the end.<br>1 000 000 · BeatNeat checked {n} changed files again at the end. | 1 · BeatNeat volvió a comprobar {n} archivo modificado al final.<br>2 · BeatNeat volvió a comprobar {n} archivos modificados al final.<br>1 000 000 · BeatNeat volvió a comprobar {n} archivos modificados al final. |
| 1690 | The sound could be read before and can't be read now. | Antes se podía leer el sonido y ahora no. |
| 1691 | The file is smaller. BeatNeat can't separate the sound from the tags. | El archivo es más pequeño. BeatNeat no puede separar el sonido de las etiquetas. |
| 1692 | Sound unreadable | Sonido ilegible |
| 1693 | Smaller file | Archivo más pequeño |
| 1694 | 1 · {n} file needs a look<br>2 · {n} files need a look<br>1 000 000 · {n} files need a look | 1 · {n} archivo por revisar<br>2 · {n} archivos por revisar<br>1 000 000 · {n} archivos por revisar |
| 1695 | The Library database is busy. Choose Continue to try again. | La base de datos de la biblioteca está ocupada. Selecciona Continuar para volver a intentarlo. |
| 1696 | 1 · {n} file no longer matches the selection.<br>2 · {n} files no longer match the selection.<br>1 000 000 · {n} files no longer match the selection. | 1 · {n} archivo ya no coincide con la selección.<br>2 · {n} archivos ya no coinciden con la selección.<br>1 000 000 · {n} archivos ya no coinciden con la selección. |
| 1705 | The list is being saved. | Se está guardando la lista. |
| 1706 | A check is running. Pause or cancel it first. | Hay una comprobación en curso. Ponla en pausa o cancélala primero. |
| 1707 | Continue or cancel the earlier check first. | Primero reanuda o cancela la comprobación anterior. |
| 1708 | The page is still reading the saved results. | La página sigue leyendo los resultados guardados. |
| 2100 | Add your music folder first. | Añade primero tu carpeta de música. |
| 2234 | Stop asking about this song while Plex lists it under this artist. No file and nothing in Plex changes. | Deja de preguntar por esta canción mientras Plex la tenga bajo este artista. No cambia ningún archivo ni nada en Plex. |
| 2235 | Keeping Plex's artist needs write access to the library. | Para conservar el artista de Plex hace falta permiso de escritura en la biblioteca. |
| 2237 | Not started · this song no longer needs you | No se ha iniciado · esta canción ya no necesita tu atención |
| 2238 | Not started · Plex's artist is no longer kept for this song | No se ha iniciado · ya no se conserva el artista de Plex para esta canción |
| 2251 | Undo on this page, or later in Activity, puts the original back from the recovery folder. | «Deshacer», en esta página o más tarde en Actividad, restaura el original desde la carpeta de recuperación. |
| 2700 | The older songs of this series stay as they are. All journal entries lists them. | Las canciones más antiguas de esta serie se quedan como están. Aparecen en «Todo el registro». |
| 2701 | Undo takes back only these {n}, the older ones are in All journal entries | «Deshacer» solo revierte estos {n}; los más antiguos están en «Todo el registro» |
| 2702 | 1 · {n} was undone before.<br>2 · {n} were undone before.<br>1 000 000 · {n} were undone before. | 1 · {n} ya se había deshecho antes.<br>2 · {n} ya se habían deshecho antes.<br>1 000 000 · {n} ya se habían deshecho antes. |
| 2703 | 1 · Library shows {n} restored file after its next update.<br>2 · Library shows {n} restored files after its next update.<br>1 000 000 · Library shows {n} restored files after its next update. | 1 · La biblioteca mostrará {n} archivo restaurado después de su próxima actualización.<br>2 · La biblioteca mostrará {n} archivos restaurados después de su próxima actualización.<br>1 000 000 · La biblioteca mostrará {n} de archivos restaurados después de su próxima actualización. |
| 2704 | The list of tracks has changed. Nothing was undone. Choose Undo again. | La lista de pistas ha cambiado. No se deshizo nada. Vuelve a elegir «Deshacer». |
| 2705 | It stays here and in Activity, also after a restart. | «Deshacer» sigue disponible aquí y en Actividad, también después de reiniciar. |
| 2706 | 1 · {n} track was left as it is. {tracks}<br>2 · {n} tracks were left as they are. {tracks}<br>1 000 000 · {n} tracks were left as they are. {tracks} | 1 · {n} pista se quedó como estaba. {tracks}<br>2 · {n} pistas se quedaron como estaban. {tracks}<br>1 000 000 · {n} de pistas se quedaron como estaban. {tracks} |
| 2707 | Undo stopped before this file. Choose Undo again. | La restauración se detuvo antes de este archivo. Vuelve a elegir «Deshacer». |
| 2710 | The check reads parts of each file and saves what it finds. No file changes. A file that changed since the last scan waits for the next scan. | La comprobación lee partes de cada archivo y guarda lo que encuentra. Ningún archivo cambia. Un archivo que cambió desde el último análisis espera al próximo. |
| 2711 | 1 · Cancelled after {n} file. Its verdict is saved, and no file changed.<br>2 · Cancelled after {n} files. Their verdicts are saved, and no file changed.<br>1 000 000 · Cancelled after {n} files. Their verdicts are saved, and no file changed. | 1 · Cancelado tras {n} archivo. Su resultado está guardado y ningún archivo cambió.<br>2 · Cancelado tras {n} archivos. Sus resultados están guardados y ningún archivo cambió.<br>1 000 000 · Cancelado tras {n} de archivos. Sus resultados están guardados y ningún archivo cambió. |
| 2712 | The file changed since the last scan. Scan it, then check again. | El archivo cambió desde el último análisis. Analízalo y vuelve a comprobar. |
| 2713 | 1 · {n} file could not be checked.<br>2 · {n} files could not be checked.<br>1 000 000 · {n} files could not be checked. | 1 · No se pudo comprobar {n} archivo.<br>2 · No se pudieron comprobar {n} archivos.<br>1 000 000 · No se pudieron comprobar {n} de archivos. |
| 2714 | The check of this file ended with an error. | La comprobación de este archivo terminó con un error. |
| 2715 | The background server does not answer. The check may go on there. Look in Activity. | El servidor en segundo plano no responde. Es posible que la comprobación continúe allí. Consulta Actividad. |
| 2716 | The file was not there. Scan its folder again. | El archivo no estaba allí. Vuelve a analizar su carpeta. |
| 2717 | The library doesn't list this file now. It may be hidden, moved or deleted. Scan its folder again. | Este archivo no figura ahora en la biblioteca. Es posible que esté oculto o que se haya movido o eliminado. Vuelve a analizar su carpeta. |
| 2718 | 1 · {n} file was not reached.<br>2 · {n} files were not reached.<br>1 000 000 · {n} files were not reached. | 1 · No se llegó a comprobar {n} archivo.<br>2 · No se llegaron a comprobar {n} archivos.<br>1 000 000 · No se llegaron a comprobar {n} de archivos. |
| 2719 | The check runs on the background server and goes on when you close this window. | La comprobación se ejecuta en el servidor en segundo plano y continúa cuando cierras esta ventana. |
| 2720 | Library says “check again” for them. Today's check judges some files differently. | Para ellas, la biblioteca indica «Vuelve a comprobarlo». La comprobación actual valora algunos archivos de otra forma. |
| 2721 | Repair files shows what a repair would change. | «Reparar archivos» muestra qué cambiaría una reparación. |
| 2722 | Its drive or network share did not answer. Check again when it is back. | Su unidad o recurso compartido de red no respondió. Vuelve a comprobar cuando esté disponible. |
| 2723 | The file could not be read. Another program may have it open, or its drive may be failing. | No se pudo leer el archivo. Es posible que otro programa lo tenga abierto o que su unidad esté fallando. |
| 2724 | Tags only: this AAC file was not checked for lossless gain. Measure it again for that. | Solo etiquetas: no se comprobó si este archivo AAC admite la ganancia sin pérdida. Para eso, vuelve a medirlo. |
| 2725 | Re-encode needs its own measurement. Measure again to use it, or choose another method. | «Volver a codificar» necesita su propia medición. Vuelve a medir para usarlo o elige otro método. |
| 2726 | The album folder can't be read. Check that it is there, then try again. Or level by track. | No se puede leer la carpeta del álbum. Comprueba que está ahí y vuelve a intentarlo. O nivela por pista. |
| 2727 | The Library misses a track or a track number of this album. Complete the album and measure it again, or level by track. | A la biblioteca le falta una pista o un número de pista de este álbum. Completa el álbum y vuelve a medirlo, o nivela por pista. |
| 2728 | One gain for the album also needs a reading of “{file}”. The row of that track says why there is none. Or level by track. | La ganancia única del álbum también necesita una medida de «{file}». La fila de esa pista explica por qué no la hay. O nivela por pista. |
| 2729 | This track has no album in its tags, so it can only be leveled by track. | Esta pista no tiene ningún álbum en sus etiquetas, así que solo se puede nivelar por pista. |
| 2730 | Select and measure every track in this album. | Selecciona y mide todas las pistas de este álbum. |
| 2731 | “{file}” and “{other}” are both track {number} of this album. Correct the track number or remove one of the files, scan the folder and measure again. Or level by track. | «{file}» y «{other}» son ambos la pista {number} de este álbum. Corrige el número de pista o quita uno de los archivos, analiza la carpeta y vuelve a medir. O nivela por pista. |
| 2732 | One gain for an album needs 2 to 256 measured tracks. Measure the whole album, or level by track. | La ganancia única de un álbum necesita entre 2 y 256 pistas medidas. Mide el álbum completo o nivela por pista. |
| 2736 | These readings were made for Re-encode. Measure again to use another method. | Estas medidas se hicieron para «Volver a codificar». Vuelve a medir para usar otro método. |
| 2737 | The file is no longer in the Library. | El archivo ya no está en la biblioteca. |
| 2738 | This track already has loudness tags. | Esta pista ya tiene etiquetas de volumen. |
| 2739 | Their audio stays as it is: they get loudness tags instead. Ready lists them too. | Su audio se queda como está: en su lugar reciben etiquetas de volumen. «Listo» también las incluye. |
| 2744 | {gain}, not {wanted}: the peak would pass {peak} dBTP | {gain}, no {wanted}: el pico superaría {peak} dBTP |
| 2745 | {gain}, less than the target needs: a peak would pass {peak} dBTP | {gain}, menos de lo que necesita el objetivo: un pico superaría {peak} dBTP |
| 2747 | Measure this track again for this choice. | Vuelve a medir esta pista para esta opción. |
| 2749 | Measure again to use this choice. | Vuelve a medir para usar esta opción. |
| 2750 | No ticked track can be leveled now. Each one says why. | Ahora no se puede nivelar ninguna de las pistas marcadas. Cada una dice por qué. |
| 2751 | Its change is no longer the one that was listed. Look at it again. | Su cambio ya no es el que se mostraba. Revísalo de nuevo. |
| 2753 | It has loudness tags, so it was not measured. Measure again to include it. | Tiene etiquetas de volumen, así que no se midió. Vuelve a medir para incluirla. |
| 2756 | The Library doesn't know “{file}” in the album folder. Scan the folder and measure again, or level by track. | La biblioteca no conoce «{file}», que está en la carpeta del álbum. Analiza la carpeta y vuelve a medir, o nivela por pista. |
| 2757 | 1 · The Library doesn't know “{file}” and {n} more in the album folder. Scan the folder and measure again, or level by track.<br>2 · The Library doesn't know “{file}” and {n} more in the album folder. Scan the folder and measure again, or level by track.<br>1 000 000 · The Library doesn't know “{file}” and {n} more in the album folder. Scan the folder and measure again, or level by track. | 1 · La biblioteca no conoce «{file}» ni {n} más de la carpeta del álbum. Analiza la carpeta y vuelve a medir, o nivela por pista.<br>2 · La biblioteca no conoce «{file}» ni {n} más de la carpeta del álbum. Analiza la carpeta y vuelve a medir, o nivela por pista.<br>1 000 000 · La biblioteca no conoce «{file}» ni {n} más de la carpeta del álbum. Analiza la carpeta y vuelve a medir, o nivela por pista. |
| 2758 | Its album shares one gain. Tick every track of the album. | Su álbum comparte una sola ganancia. Marca todas las pistas del álbum. |
| 2760 | Measuring was cancelled. No file changed. | Se canceló la medición. Ningún archivo cambió. |
| 2761 | The file changed after it was measured. Measure it again. | El archivo cambió después de medirlo. Vuelve a medirlo. |
| 2762 | Measure first to see what would change. | Mide primero para ver qué cambiaría. |
| 2764 | 1 · {n} left out: {detail}<br>2 · {n} left out. The first one: {detail}<br>1 000 000 · {n} left out. The first one: {detail} | 1 · {n} omitida: {detail}<br>2 · {n} omitidas. La primera: {detail}<br>1 000 000 · {n} omitidas. La primera: {detail} |
| 2765 | 1 · {n} track is left out: {detail}<br>2 · {n} tracks are left out: {detail}<br>1 000 000 · {n} tracks are left out: {detail} | 1 · Se omite {n} pista: {detail}<br>2 · Se omiten {n} pistas: {detail}<br>1 000 000 · Se omiten {n} de pistas: {detail} |
| 2766 | BeatNeat can't write to the Library now. Try again in a moment. | BeatNeat no puede escribir ahora en la biblioteca. Vuelve a intentarlo en un momento. |
| 2767 | A newer measurement is not finished. | Hay una medición más reciente sin terminar. |
| 2768 | The background server doesn't answer. It may still go on with the work. BeatNeat asks again. | El servidor en segundo plano no responde. Es posible que siga con el trabajo. BeatNeat vuelve a preguntar. |
| 2769 | It could not be changed. | No se pudo cambiar. |
| 2770 | The readings could not be listed: {detail} | No se pudieron mostrar las medidas: {detail} |
| 2771 | No file was changed. | No se cambió ningún archivo. |
| 2772 | Cancelled. No file was changed. | Cancelado. No se cambió ningún archivo. |
| 2773 | Measuring reads your songs and keeps the readings. No file changes. | La medición lee tus canciones y conserva las medidas. Ningún archivo cambia. |
| 2774 | You chose other tracks. Measure them, or go back to the tracks in the list. | Elegiste otras pistas. Mídelas o vuelve a las pistas de la lista. |
| 2776 | The check of the files ended early. | La comprobación de los archivos terminó antes de tiempo. |
| 2777 | Reads the chosen tracks. No file changes. | Lee las pistas elegidas. Ningún archivo cambia. |
| 2784 | The change was undone. | El cambio se deshizo. |
| 2789 | Measuring needs the mood add-on. Saved readings can still be reviewed and written. | Para medir hace falta el complemento de estado de ánimo. Las medidas guardadas se pueden seguir revisando y escribiendo. |
| 2790 | This page is busy. Every measured track can be shown when it is done. | Esta página está ocupada. Cuando termine, se podrán mostrar todas las pistas medidas. |
| 2791 | 1 · Confirmed {n} track for playlists. No file was changed.<br>2 · Confirmed {n} tracks for playlists. No file was changed.<br>1 000 000 · Confirmed {n} tracks for playlists. No file was changed. | 1 · Se confirmó {n} pista para las listas de reproducción. No se cambió ningún archivo.<br>2 · Se confirmaron {n} pistas para las listas de reproducción. No se cambió ningún archivo.<br>1 000 000 · Se confirmaron {n} de pistas para las listas de reproducción. No se cambió ningún archivo. |
| 2792 | 1 · {n} track was not confirmed. {tracks}<br>2 · {n} tracks were not confirmed. {tracks}<br>1 000 000 · {n} tracks were not confirmed. {tracks} | 1 · No se confirmó {n} pista. {tracks}<br>2 · No se confirmaron {n} pistas. {tracks}<br>1 000 000 · No se confirmaron {n} de pistas. {tracks} |
| 2793 | Confirming changes no file. | Confirmar no cambia ningún archivo. |
| 2794 | Nothing sure left to confirm | No queda nada seguro por confirmar |
| 2795 | Save this energy and feel for playlists. Unknown leaves one open. | Guarda esta energía y esta sensación para las listas de reproducción. «Desconocida» deja una sin confirmar. |
| 2796 | Cancelled: the rest is as it was. | Cancelado: el resto está como estaba. |
| 2797 | 1 · {n} track is as it was before confirming.<br>2 · {n} tracks are as they were before confirming.<br>1 000 000 · {n} tracks are as they were before confirming. | 1 · {n} pista está como antes de confirmar.<br>2 · {n} pistas están como antes de confirmar.<br>1 000 000 · {n} de pistas están como antes de confirmar. |
| 2798 | 1 · The background server didn't answer for {n} track. The page reads again what is saved.<br>2 · The background server didn't answer for {n} tracks. The page reads again what is saved.<br>1 000 000 · The background server didn't answer for {n} tracks. The page reads again what is saved. | 1 · El servidor en segundo plano no respondió sobre {n} pista. La página vuelve a leer lo que está guardado.<br>2 · El servidor en segundo plano no respondió sobre {n} pistas. La página vuelve a leer lo que está guardado.<br>1 000 000 · El servidor en segundo plano no respondió sobre {n} de pistas. La página vuelve a leer lo que está guardado. |
| 2799 | 1 · {n} track is unsure and stays open. Choose a mood above to confirm it.<br>2 · {n} tracks are unsure and stay open. Choose a mood above to confirm them.<br>1 000 000 · {n} tracks are unsure and stay open. Choose a mood above to confirm them. | 1 · {n} pista es dudosa y sigue sin confirmar. Elige arriba un estado de ánimo para confirmarla.<br>2 · {n} pistas son dudosas y siguen sin confirmar. Elige arriba un estado de ánimo para confirmarlas.<br>1 000 000 · {n} de pistas son dudosas y siguen sin confirmar. Elige arriba un estado de ánimo para confirmarlas. |
| 2800 | {sides}, both at least 80% sure or confirmed | {sides}, ambas con al menos un 80 % de seguridad o confirmadas |
| 2801 | 1 · {n} chosen track is not measured. {tracks}<br>2 · {n} chosen tracks are not measured. {tracks}<br>1 000 000 · {n} chosen tracks are not measured. {tracks} | 1 · {n} pista elegida queda sin medir. {tracks}<br>2 · {n} pistas elegidas quedan sin medir. {tracks}<br>1 000 000 · {n} de pistas elegidas quedan sin medir. {tracks} |
| 2802 | BeatNeat listens to 10 seconds from the middle of each track. Nothing leaves this computer. | BeatNeat escucha 10 segundos del centro de cada pista. Nada sale de este equipo. |
| 2805 | No mood tag is suggested: the separate mood check was not sure. | No se sugiere ninguna etiqueta de estado de ánimo: la comprobación aparte del estado de ánimo no fue segura. |
| 2806 | It is not in Library | No está en la biblioteca |
| 2807 | The file is no longer there | El archivo ya no está ahí |
| 2808 | Nothing was written. {reason} | No se escribió nada. {reason} |
| 2809 | The suggestion changed after it was listed. | La sugerencia cambió después de aparecer en la lista. |
| 2810 | {n} of {total} picked can get their mood | {n} de {total} elegidas pueden recibir su estado de ánimo |
| 2811 | One Apply takes {limit} at most. The others stay picked for the next Apply. | Se aplican {limit} como máximo cada vez. Las demás siguen elegidas para la próxima. |
| 2812 | None of these has an empty mood tag and a sure suggestion. | Ninguna de estas tiene una etiqueta de estado de ánimo vacía y una sugerencia segura. |
| 2813 | 1 · {n} has another suggestion and is left as it is<br>2 · {n} have another suggestion and are left as they are<br>1 000 000 · {n} have another suggestion and are left as they are | 1 · {n} tiene otra sugerencia y se queda como está<br>2 · {n} tienen otra sugerencia y se quedan como están<br>1 000 000 · {n} tienen otra sugerencia y se quedan como están |
| 2814 | Playlist recipes can use what you confirm. No file changes. | Las recetas de listas de reproducción pueden usar lo que confirmes. No cambia ningún archivo. |
| 2820 | The mood tag is empty and the measurement is sure of a mood | La etiqueta de estado de ánimo está vacía y la medición indica un estado de ánimo con seguridad |
| 2822 | Energy or feel is measured, and you have not confirmed it for playlists | La energía o la sensación está medida y no la has confirmado para las listas de reproducción |
| 2824 | The measurement was not sure, or could not read the file | La medición no fue segura o no pudo leer el archivo |
| 2825 | The background server never got this request. Nothing was changed. | Esta solicitud no llegó al servidor en segundo plano. No cambió nada. |
| 2828 | These files changed since the check, so nothing was planned. Check again. | Estos archivos cambiaron desde la comprobación, así que no se planificó nada. Vuelve a comprobar. |
| 2841 | Move spare space so tags can be saved, or rewrite the sound without losing quality. | Mover el espacio libre para guardar etiquetas o reescribir el audio sin perder calidad. |
| 2842 | Remove an incomplete piece at the end of a song. | Quitar un fragmento incompleto al final de la canción. |
| 2843 | Correct the playing time shown by music players. | Corregir la duración que muestran los reproductores. |
| 2845 | The file changed since the check. | El archivo cambió desde la comprobación. |
| 2846 | The file is no longer in the library. | El archivo ya no está en la biblioteca. |
| 2910 | {file}: changed since the check, left out | {file}: cambió desde la comprobación, omitido |
| 2912 | {file}: no longer in the library, left out | {file}: ya no está en la biblioteca, omitido |
| 2915 | A size that still counts a removed video is corrected. | Se corrige el tamaño que aún cuenta un vídeo eliminado. |
| 2916 | 1 · {n} file was not started.<br>2 · {n} files were not started.<br>1 000 000 · {n} files were not started. | 1 · No se empezó con {n} archivo.<br>2 · No se empezó con {n} archivos.<br>1 000 000 · No se empezó con {n} de archivos. |
| 2919 | 1 · {n} other file was left out: no chosen repair fits it.<br>2 · {n} other files were left out: no chosen repair fits them.<br>1 000 000 · {n} other files were left out: no chosen repair fits them. | 1 · Se omitió {n} archivo más: no se le aplica ninguna reparación elegida.<br>2 · Se omitieron {n} archivos más: no se les aplica ninguna reparación elegida.<br>1 000 000 · Se omitieron {n} de archivos más: no se les aplica ninguna reparación elegida. |
| 2921 | 1 · Checked {n} file. Nothing was written.<br>2 · Checked {n} files. Nothing was written.<br>1 000 000 · Checked {n} files. Nothing was written. | 1 · Se comprobó {n} archivo. No se escribió nada.<br>2 · Se comprobaron {n} archivos. No se escribió nada.<br>1 000 000 · Se comprobaron {n} de archivos. No se escribió nada. |
| 2922 | a temporary copy could not be made | no se pudo hacer una copia temporal |
| 2923 | it isn't an ordinary file | no es un archivo normal |
| 2924 | it is no longer in the library | ya no está en la biblioteca |
| 2925 | it can't be repaired safely | no se puede reparar de forma segura |
| 2935 | {repair}: {reason}. | {repair}: {reason}. |
| 2936 | Some players skip parts of this song. The repair corrects the playback checks without changing the sound. | Algunos reproductores saltan partes de la canción. La reparación corrige las sumas de comprobación sin cambiar el audio. |
| 2940 | None of the chosen repairs fits this kind of file. | Ninguna de las reparaciones elegidas se aplica a este tipo de archivo. |
| 2943 | Players may show the wrong length. The repair corrects it without changing the sound. | Los reproductores pueden mostrar una duración incorrecta. La reparación la corrige sin cambiar el audio. |
| 2944 | Players show the wrong length. The repair corrects it without changing the sound. | Los reproductores muestran una duración incorrecta. La reparación la corrige sin cambiar el audio. |
| 2945 | The file still counts a part that was removed, such as a video, and some programs then refuse to write tags. The repair corrects that size. Nothing else changes. | El archivo aún cuenta una parte que se eliminó, como un vídeo, y, por eso, algunos programas se niegan a escribir etiquetas. La reparación corrige ese tamaño. No cambia nada más. |
| 2946 | A forgotten block of padding stands before the audio, and some programs then refuse to write tags. The repair joins it to the tags. The audio stays as it is. | Hay un bloque de relleno olvidado antes del audio y, por eso, algunos programas se niegan a escribir etiquetas. La reparación lo une a las etiquetas. El audio se queda como está. |
| 2947 | An old reading. Measure this song again to write its tags. | Una medida antigua. Vuelve a medir esta canción para escribir sus etiquetas. |
| 2949 | The places of the song gave no clear answer, so nothing is suggested. | Los fragmentos de la canción no dieron una respuesta clara, así que no se sugiere nada. |
| 2950 | Settings keeps the BPM and key tags as they are. Change their rules under Settings to measure here. | Los ajustes dejan las etiquetas de BPM y tonalidad como están. Para medir aquí, cambia sus reglas en Ajustes. |
| 2951 | The file could not be read, or it changed after it was measured. The list says why. | No se pudo leer el archivo, o cambió después de medirlo. La lista dice por qué. |
| 2952 | Its suggestion is no longer the one that was listed. Look at it again. | Su sugerencia ya no es la que se mostraba. Revísala de nuevo. |
| 2953 | No ticked track can be written now. Each one says why. | Ahora no se puede escribir ninguna de las pistas marcadas. Cada una dice por qué. |
| 2955 | The audio file changed since measurement. Measure it again. | El archivo de audio cambió desde la medición. Vuelve a medirlo. |
| 2956 | The tags or settings changed after measurement. Measure it again. | Las etiquetas o los ajustes cambiaron después de la medición. Vuelve a medir la pista. |
| 2957 | Settings never changes this tag from a measurement. | Según los ajustes, una medición nunca cambia esta etiqueta. |
| 2961 | 1 · {n} more ticked track waits for another Apply.<br>2 · {n} more ticked tracks wait for another Apply.<br>1 000 000 · {n} more ticked tracks wait for another Apply. | 1 · Queda {n} pista marcada más para la próxima vez que apliques.<br>2 · Quedan {n} pistas marcadas más para la próxima vez que apliques.<br>1 000 000 · Quedan {n} de pistas marcadas más para la próxima vez que apliques. |
| 2962 | Songs with their earlier tags again. Measure them again to write new ones. | Canciones que vuelven a tener sus etiquetas anteriores. Vuelve a medirlas para escribir otras nuevas. |
| 2963 | The decoder skipped a faulty spot. | El decodificador se saltó un punto defectuoso. |
| 2964 | The chosen tags have values, and they stay as they are. | Las etiquetas elegidas tienen valores y se quedan como están. |
| 2966 | Its tags were restored. Measure it again to write them. | Se restauraron sus etiquetas. Vuelve a medirla para escribirlas. |
| 2967 | Three 15-second places of each song vote. Weak or split votes stay blank. Audio stays on this computer. | Votan tres fragmentos de 15 segundos de cada canción. Los votos débiles o divididos se quedan en blanco. El audio permanece en este equipo. |
| 3007 | Alias or typo | Alias o errata |
| 3016 | 1 · Plex merged {n} artist.<br>2 · Plex merged {n} artists.<br>1 000 000 · Plex merged {n} artists. | 1 · Plex fusionó {n} artista.<br>2 · Plex fusionó {n} artistas.<br>1 000 000 · Plex fusionó {n} de artistas. |
| 3018 | Fewer files change than this check showed: {names}. | Cambian menos archivos de los que mostró esta comprobación: {names}. |
| 3022 | 1 · {n} more file follows after the next check.<br>2 · {n} more files follow after the next check.<br>1 000 000 · {n} more files follow after the next check. | 1 · Queda {n} archivo más para después de la próxima comprobación.<br>2 · Quedan {n} archivos más para después de la próxima comprobación.<br>1 000 000 · Quedan {n} de archivos más para después de la próxima comprobación. |
| 3027 | 1 · {n} song keeps this name. Show in Library lists it.<br>2 · {n} songs keep this name. Show in Library lists them.<br>1 000 000 · {n} songs keep this name. Show in Library lists them. | 1 · {n} canción conserva este nombre. «Ver en Biblioteca» la muestra.<br>2 · {n} canciones conservan este nombre. «Ver en Biblioteca» las muestra.<br>1 000 000 · {n} de canciones conservan este nombre. «Ver en Biblioteca» las muestra. |
| 3033 | {names}. They stay apart, because “Merge the artists in Plex too” is off. | {names}. Siguen separados porque «Fusionar también los artistas en Plex» está desactivado. |
| 3041 | Removed your choice for {name}. Nothing was written. | Se quitó tu elección para {name}. No se escribió nada. |
| 3043 | The write took {n} of {total} files. | La escritura incluyó {n} de {total} archivos. |
| 3045 | “{name}” is the spelling to use. Nothing was written. | «{name}» es la grafía que se usará. No se escribió nada. |
| 3047 | “{name}” is another name, not a spelling of {artist}. Only capitals, spaces, punctuation, “The” and “&amp;” can differ. | «{name}» es otro nombre, no una grafía de {artist}. Solo pueden variar las mayúsculas, los espacios, la puntuación, «The» y «&amp;». |
| 3052 | Your files use one spelling, but Plex lists the artist more than once. Turn on “Merge the artists in Plex too” to merge them. | Tus archivos usan una sola grafía, pero Plex muestra el artista más de una vez. Activa «Fusionar también los artistas en Plex» para fusionarlos. |
| 3054 | Plex matches this name to more than one artist. Choose the spelling to use, or leave the artist unticked. | Plex asocia este nombre con más de un artista. Elige la grafía que se usará o deja el artista sin marcar. |
| 3058 | End the check here. It shows what it read so far. | Termina aquí la comprobación. Muestra lo leído hasta ahora. |
| 3059 | 1 · Only the first genre of {n} track was checked.<br>2 · Only the first genre of {n} tracks was checked.<br>1 000 000 · Only the first genre of {n} tracks was checked. | 1 · Solo se comprobó el primer género de {n} pista.<br>2 · Solo se comprobó el primer género de {n} pistas.<br>1 000 000 · Solo se comprobó el primer género de {n} de pistas. |
| 3060 | A repair took these tracks. Check again to see what is left. | Una corrección ya incluyó estas pistas. Vuelve a comprobar para ver qué queda. |
| 3062 | 1 · {n} track without a genre is left out by your genre settings.<br>2 · {n} tracks without a genre are left out by your genre settings.<br>1 000 000 · {n} tracks without a genre are left out by your genre settings. | 1 · Tus ajustes de géneros omiten {n} pista sin género.<br>2 · Tus ajustes de géneros omiten {n} pistas sin género.<br>1 000 000 · Tus ajustes de géneros omiten {n} de pistas sin género. |
| 3065 | Backups need {size}. The drive has {free} free. | Las copias necesitan {size}. La unidad tiene {free} libres. |
| 3067 | Read every genre first: it finds more to fix. | Lee primero todos los géneros: así se encuentra más por corregir. |
| 3073 | Plex keeps its value | Plex conserva su valor |
| 3084 | Plex does not scan the folders this time, because not every change is sent. | Plex no analiza las carpetas esta vez porque no se envían todos los cambios. |
| 3096 | Nothing to send: tag updates to Plex are off in Settings. | No hay nada que enviar: las actualizaciones de etiquetas en Plex están desactivadas en Ajustes. |
| 3099 | Continue compares again and goes on with what is left. | «Continuar» vuelve a comparar y sigue con lo que queda. |
| 3111 | Plex has one cover per album. If the song changes albums, compare again before sending the cover. | Plex usa una portada por álbum. Si la canción cambia de álbum, vuelva a comparar antes de enviar la portada. |
| 3114 | Tag updates to Plex are off (“Reconciliation” in Settings), so Plex keeps this value. | Las actualizaciones de etiquetas en Plex están desactivadas («Reconciliation» en Ajustes), así que Plex conserva este valor. |
| 3117 | Your file says Various Artists, but nobody confirmed that yet, so Plex keeps its own album artist. Research the track or confirm its tags in Review. | Tu archivo indica Various Artists, pero nadie lo ha confirmado aún, así que Plex conserva su propio artista del álbum. Investiga la pista o confirma sus etiquetas en Revisión. |
| 3126 | This folder holds an image and no tracks, so there is no cover to compare. | Esta carpeta contiene una imagen y ninguna pista, así que no hay ninguna carátula que comparar. |
| 3127 | 1 · {n} without one clear album<br>2 · {n} without one clear album<br>1 000 000 · {n} without one clear album | 1 · {n} sin un álbum claro<br>2 · {n} sin un álbum claro<br>1 000 000 · {n} sin un álbum claro |
| 3139 | 1 · {n} file is no longer there.<br>2 · {n} files are no longer there.<br>1 000 000 · {n} files are no longer there. | 1 · {n} archivo ya no está.<br>2 · {n} archivos ya no están.<br>1 000 000 · {n} de archivos ya no están. |
| 3140 | Nothing waits for the servers that answered | No hay nada pendiente para los servidores que respondieron |
| 3141 | The request was cancelled in Activity. | La solicitud se canceló en Actividad. |
| 3142 | The list changed since the check. Check again. | La lista cambió desde la comprobación. Vuelve a comprobar. |
| 3144 | 1 · Repair {n} place…<br>2 · Repair {n} places…<br>1 000 000 · Repair {n} places… | 1 · Reparar {n} posición…<br>2 · Reparar {n} posiciones…<br>1 000 000 · Reparar {n} de posiciones… |
| 3147 | The repair takes all these places or none. | La reparación abarca todas estas posiciones o ninguna. |
| 3169 | Clean can't run now | La limpieza no se puede ejecutar ahora |
| 3170 | Kodi's Clean started. Activity shows its progress, with Pause and Cancel. | La limpieza de Kodi empezó. Actividad muestra el progreso, con «Pausar» y «Cancelar». |
| 3176 | Choose the saved covers in Activity to undo them. | Para deshacerlo, elige en Actividad las carátulas guardadas. |
| 3183 | 1 · Repair {n} entry…<br>2 · Repair {n} entries…<br>1 000 000 · Repair {n} entries… | 1 · Reparar {n} entrada…<br>2 · Reparar {n} entradas…<br>1 000 000 · Reparar {n} de entradas… |
| 3184 | The repair takes all these entries or none. | La reparación abarca todas estas entradas o ninguna. |
| 3188 | Folders without a song on disk | Carpetas sin ninguna canción en disco |
| 3189 | Show the smaller folders | Mostrar las carpetas más pequeñas |
| 3192 | {reason} Check the user name and the password of this Kodi in Settings. | {reason} Comprueba el nombre de usuario y la contraseña de este Kodi en Ajustes. |
| 3193 | The refresh takes all these files or none. | La actualización abarca todos estos archivos o ninguno. |
| 3194 | The Kodi devices that answered keep no picture of this folder | Los dispositivos Kodi que respondieron no guardan ninguna imagen de esta carpeta |
| 3195 | The pictures of {device} aren't listed: {reason} | Las imágenes de {device} no aparecen en la lista: {reason} |
| 3196 | 1 · {n} song<br>2 · {n} songs<br>1 000 000 · {n} songs | 1 · {n} canción<br>2 · {n} canciones<br>1 000 000 · {n} de canciones |
| 3201 | There is nothing to undo: a refresh changes no data. | No hay nada que deshacer: una actualización no cambia ningún dato. |
| 3202 | The job could not start. Nothing was sent. | No se pudo iniciar la tarea. No se envió nada. |
| 3203 | Nothing could be checked | No se pudo comprobar nada |
| 3205 | No clear answer from {names}. The list says why. | Sin una respuesta clara de {names}. La lista indica el motivo. |
| 3241 | Available when the current request finishes. | Disponible cuando termine la solicitud actual. |
| 3246 | 1 · {n} folder scanned<br>2 · {n} folders scanned<br>1 000 000 · {n} folders scanned | 1 · {n} carpeta analizada<br>2 · {n} carpetas analizadas<br>1 000 000 · {n} carpetas analizadas |
| 3247 | 1 · {n} song updated<br>2 · {n} songs updated<br>1 000 000 · {n} songs updated | 1 · {n} canción actualizada<br>2 · {n} canciones actualizadas<br>1 000 000 · {n} canciones actualizadas |
| 3248 | 1 · {n} cover refreshed<br>2 · {n} covers refreshed<br>1 000 000 · {n} covers refreshed | 1 · {n} carátula actualizada<br>2 · {n} carátulas actualizadas<br>1 000 000 · {n} carátulas actualizadas |
| 3249 | 1 · {n} extra library scan<br>2 · {n} extra library scans<br>1 000 000 · {n} extra library scans | 1 · {n} análisis adicional de la biblioteca<br>2 · {n} análisis adicionales de la biblioteca<br>1 000 000 · {n} análisis adicionales de la biblioteca |
| 3251 | 1 · {n} former folder scan<br>2 · {n} former folder scans<br>1 000 000 · {n} former folder scans | 1 · {n} análisis de una carpeta anterior<br>2 · {n} análisis de carpetas anteriores<br>1 000 000 · {n} de análisis de carpetas anteriores |
| 3254 | Activity keeps the operation. The first affected tracks and what to do are below. | Actividad conserva la operación. Abajo están las primeras pistas afectadas y lo que hay que hacer. |
| 3260 | 1 · {n} could not be fingerprinted and is left out. Deep research can use its tags.<br>2 · {n} could not be fingerprinted and are left out. Deep research can use their tags.<br>1 000 000 · {n} could not be fingerprinted and are left out. Deep research can use their tags. | 1 · No se pudo calcular la huella de {n} pista, que se omite. La investigación avanzada puede usar sus etiquetas.<br>2 · No se pudo calcular la huella de {n} pistas, que se omiten. La investigación avanzada puede usar sus etiquetas.<br>1 000 000 · No se pudo calcular la huella de {n} de pistas, que se omiten. La investigación avanzada puede usar sus etiquetas. |
| 3262 | Plex scans every folder only when every change is ticked. | Plex solo analiza todas las carpetas cuando están marcados todos los cambios. |
| 3263 | 1 · Plex scans only {n} folder this time, because not every change is sent.<br>2 · Plex scans only {n} folders this time, because not every change is sent.<br>1 000 000 · Plex scans only {n} folders this time, because not every change is sent. | 1 · Plex solo analiza {n} carpeta esta vez porque no se envían todos los cambios.<br>2 · Plex solo analiza {n} carpetas esta vez porque no se envían todos los cambios.<br>1 000 000 · Plex solo analiza {n} de carpetas esta vez porque no se envían todos los cambios. |
| 3280 | 1 · Refresh pictures of {n} file…<br>2 · Refresh pictures of {n} files…<br>1 000 000 · Refresh pictures of {n} files… | 1 · Actualizar imágenes de {n} archivo…<br>2 · Actualizar imágenes de {n} archivos…<br>1 000 000 · Actualizar imágenes de {n} de archivos… |
| 3282 | 1 · Kodi forgot {n} picture. It reads the file again the next time it shows it.<br>2 · Kodi forgot {n} pictures. It reads the files again the next time it shows them.<br>1 000 000 · Kodi forgot {n} pictures. It reads the files again the next time it shows them. | 1 · Kodi olvidó {n} imagen. Volverá a leer el archivo la próxima vez que la muestre.<br>2 · Kodi olvidó {n} imágenes. Volverá a leer los archivos la próxima vez que las muestre.<br>1 000 000 · Kodi olvidó {n} de imágenes. Volverá a leer los archivos la próxima vez que las muestre. |
| 3284 | 1 · {n} never checked<br>2 · {n} never checked<br>1 000 000 · {n} never checked | 1 · {n} sin comprobar nunca<br>2 · {n} sin comprobar nunca<br>1 000 000 · {n} sin comprobar nunca |
| 3285 | BeatNeat hasn't asked {names} yet. | BeatNeat aún no ha preguntado a {names}. |
| 3529 | Plex answered, but with another library or folder than the saved one. Look at them in Settings, then save. | Plex respondió, pero con otra biblioteca o carpeta distinta de la guardada. Revísalas en Ajustes y después guarda. |
| 3530 | BeatNeat hasn't reached your Plex server with these settings yet. | BeatNeat aún no ha llegado a tu servidor Plex con estos ajustes. |
| 3531 | Not all of it is done: a part could not be checked, or can't be put right here. | No está todo hecho: una parte no se pudo comprobar o no se puede arreglar aquí. |
| 3571 | There is no saved artist image to undo. | No hay imagen de artista guardada que deshacer. |
| 3572 | Choose an image with a stated reuse licence. | Elige una imagen que indique su licencia de reutilización. |
| 3573 | The artist image operation returned an unexpected response. | Respuesta inesperada al procesar la imagen. |
| 3574 | The exact save preview could not be displayed. | No se pudo mostrar la vista previa exacta. |
| 3575 | The current image could not be displayed. | No se pudo mostrar la imagen actual. |
| 3576 | The change stopped. Check the artist image receipt in Activity. | Cambio detenido. Revisa el comprobante en Actividad. |
| 3577 | The thumbnail did not match the requested artist image. | La miniatura no coincide con la imagen pedida. |
| 3578 |  Some sources could not be reached. |  No se pudo acceder a algunas fuentes. |
| 3579 | The thumbnail is unavailable. | Miniatura no disponible. |
| 3580 | The selected sources returned no images for this artist. | Las fuentes elegidas no devolvieron imágenes del artista. |
| 3730 | Choose the spreadsheet's encoding, then read its columns. | Elige la codificación de la hoja y lee las columnas. |
| 3731 | Preview changes to review the current and proposed tags. | Compara etiquetas actuales y propuestas en la vista previa. |
| 3732 | The tag import could not finish. See Activity for the outcome. | No terminó la importación. Consulta el resultado en Actividad. |
| 3733 | There are no changes ready to apply. | No hay cambios listos para aplicar. |
| 3734 | Nothing was imported. | No se importó nada. |
| 3735 | Ready to review and confirm. | Listo para revisar y confirmar. |
| 3736 | The summary could not be saved: {error} | No se pudo guardar el resumen: {error} |
| 4176 | From the newest accuracy report in Analytics &gt; Quality &gt; Accuracy. | Del último informe en Análisis &gt; Calidad &gt; Precisión. |

#### Estadísticas

| N.º | Inglés | Borrador en español |
| ---: | --- | --- |
| 4167 | Growth and storage | Crecimiento y espacio |
| 4168 | Quality | Calidad |
| 4169 | Changes and services | Cambios y servicios |
| 4170 | Pages of {group} | Páginas de {group} |
| 4171 | Every chart opens its tracks in Library. Nothing here changes files. | Cada gráfico abre sus pistas en la biblioteca. Aquí no se modifican archivos. |
| 4172 | Choose a tab, then a page below it. The count beside the filters shows how many tracks match. | Elige una pestaña y luego una página debajo. Junto a los filtros se muestra cuántas canciones coinciden. |
| 4173 | Choose one of five tabs. Collection starts with Growth and storage. Quality has Health and Accuracy. Genre explorer sits beside Quality. Changes and services has Changes, Plex and Providers. Each tab remembers your last page until you close the window. Whole library marks figures that ignore the filters. Accuracy pauses the filters. | Elija una de las cinco pestañas. Colección empieza por Crecimiento y espacio. Calidad incluye Estado y Precisión. El explorador de géneros está junto a Calidad. Cambios y servicios incluye Cambios, Plex y Proveedores. Cada pestaña recuerda la última página hasta que cierre la ventana. «Toda la biblioteca» indica las cifras que no dependen de los filtros. En Precisión, los filtros se desactivan temporalmente. |
| 4174 | The server runs reports in the background. You can pause, continue or cancel them. Find them in Analytics &gt; Quality &gt; Accuracy. Choose Run report now for a new one. | El servidor crea informes en segundo plano. Puede pausarlos, reanudarlos o cancelarlos. Están en Análisis &gt; Calidad &gt; Precisión. Elija Generar informe ahora para crear uno. |
| 4175 | Reading {page}… | Leyendo {page}… |
| 4238 | Whole library | Toda la biblioteca |
| 4239 | 1 · {n} track<br>2 · {n} tracks<br>1 000 000 · {n} tracks | 1 · {n} canción<br>2 · {n} canciones<br>1 000 000 · {n} canciones |
| 4240 | Filters are off because Accuracy measures your decisions in Review. | Los filtros se desactivan porque Precisión mide sus decisiones en Revisión. |
| 4241 | Choose Folders, Genres or Years above the tabs. The count beside them tells you how many tracks match. A track with two chosen genres counts once. Clear filters shows everything again. | Elija Carpetas, Géneros o Años sobre las pestañas. Al lado verá cuántas canciones coinciden. Una canción con dos géneros elegidos cuenta una sola vez. Borrar filtros vuelve a mostrar todo. |
| 4242 | Each page reads its figures in the background. When you change filters, the previous figures disappear until the new ones are ready. | Cada página lee las cifras en segundo plano. Cuando cambia los filtros, las cifras anteriores desaparecen hasta que llegan las nuevas. |

#### Ajustes

| N.º | Inglés | Borrador en español |
| ---: | --- | --- |
| 1547 | This naming pattern needs a value the whole album shares, and none was settled. | Este patrón necesita un valor común para todo el álbum y no se ha determinado ninguno. |
| 1548 | {part} belongs in the file name, after the last {slash}. In a folder it would split every album. | {part} debe ir en el nombre del archivo, después de la última barra {slash}. En el nombre de una carpeta, esta parte dividiría cada álbum en varias carpetas. |
| 1549 | This pattern puts a folder between the artist and the album. Artist pictures and notes go into the folder right above the album, so they would go there. | Este patrón coloca una carpeta entre la del artista y la del álbum. Las imágenes y notas del artista se guardan en la carpeta situada justo encima del álbum, así que irían en esa carpeta intermedia. |
| 1550 | The naming template cannot render a path within the {platform} length limit. | La plantilla de ruta no permite generar una ruta que respete la longitud máxima de {platform}. |
| 1551 | Current path and filename will be kept; only reviewed tags/artwork can change. | Se conservarán la ruta y el nombre del archivo. Solo pueden cambiar las etiquetas e imágenes revisadas. |
| 1552 | A pattern without folders renames a file where it is. A pattern with folders also moves it, below its Library folder. Every change is shown in a preview first. | Un patrón sin carpetas cambia el nombre del archivo en su carpeta actual. Un patrón con carpetas también lo mueve dentro de su carpeta de la biblioteca. Cada cambio se muestra antes en una vista previa. |
| 1553 | Songs you approve and apply are also renamed and moved into artist and album folders: every preview shows it, and you can change it in Settings &gt; Tags and names. | Cuando apruebas las pistas y aplicas los cambios, los archivos también cambian de nombre y se mueven a las carpetas de artistas y álbumes. Lo verás en cada vista previa. Puedes cambiar esta opción en Ajustes &gt; Etiquetas y nombres. |
| 1554 | Songs you approve and apply are also renamed: every preview shows it, and you can change it in Settings &gt; Tags and names. | Cuando apruebas las pistas y aplicas los cambios, los archivos también cambian de nombre. Lo verás en cada vista previa. Puedes cambiar esta opción en Ajustes &gt; Etiquetas y nombres. |
| 1555 | Songs you approve and apply are also renamed and moved into the folders of your own pattern: every preview shows it, and you can change it in Settings &gt; Tags and names. | Cuando apruebas las pistas y aplicas los cambios, los archivos también cambian de nombre y se mueven a las carpetas de tu propio patrón. Lo verás en cada vista previa. Puedes cambiar esta opción en Ajustes &gt; Etiquetas y nombres. |
| 1627 | The background server is writing. Choose Take over writing… to make changes here. | El servidor en segundo plano está escribiendo. Elige «Asumir el control de la escritura…» para hacer cambios aquí. |
| 1628 | This window is read-only while the background server writes. Check the server or keep reading here. | Esta ventana es de solo lectura mientras escribe el servidor en segundo plano. Comprueba el servidor o sigue consultando la biblioteca aquí. |
| 1629 | This window could not verify the server. Check that the server is running on this computer and try again, or keep reading here. | Esta ventana no ha podido verificar el servidor. Comprueba que se esté ejecutando en este equipo e inténtalo de nuevo, o sigue consultando la biblioteca aquí. |
| 1630 | An AI app's helper makes the changes now. Close the AI app that started it, or keep reading here. | El asistente de una aplicación de IA hace los cambios ahora. Cierra la aplicación de IA que lo inició o sigue consultando la biblioteca aquí. |
| 1631 | Another BeatNeat window is making changes. Close the other window or work there. | Otra ventana de BeatNeat está haciendo cambios. Cierra la otra ventana o trabaja en ella. |
| 1632 | This window is read-only while the background server writes. You can keep reading here or stop the server where it runs. | Esta ventana es de solo lectura mientras escribe el servidor en segundo plano. Puedes seguir consultando la biblioteca aquí o detener el servidor en el equipo donde se ejecuta. |
| 1633 | This window is read-only while another BeatNeat process writes. You can keep reading here. Try again when the other process finishes. | Esta ventana es de solo lectura mientras escribe otro proceso de BeatNeat. Puedes seguir consultando la biblioteca aquí. Vuelve a intentarlo cuando termine el otro proceso. |
| 1681 | {part} belongs in a folder, before the last {slash}. | Pon {part} en un nombre de carpeta, antes de la última {slash}. |
| 1850 | Fill missing sort names | Completar los nombres de ordenación que falten |
| 1851 | Add missing sort names for the artist and album artist in Apply and Full Auto. | Añadir los nombres de ordenación que falten del artista y del artista del álbum al aplicar cambios y en el modo automático. |
| 1852 | A player can list The Alders under A. Only empty fields with a matching MusicBrainz artist ID are filled. | Un reproductor puede ordenar The Alders por la A. Solo se rellenan los campos vacíos si el identificador del artista en MusicBrainz coincide. |
| 2120 | Save each song artist separately | Guardar por separado a cada artista de la canción |
| 2121 | Navidrome, Kodi, Music Assistant and Emby read this list. Jellyfin reads it when its library option Prefer non-standard artists tag is on. | Navidrome, Kodi, Music Assistant y Emby leen esta lista. Jellyfin la lee si activas la opción «Prefer non-standard artists tag» de la biblioteca. |
| 2140 | Fill missing conductor | Completar el director que falta |
| 2141 | Use one confirmed conductor from the approved recording in manual Apply and Fill. | Usar un solo director confirmado de la grabación aprobada al aplicar cambios manualmente y al completar campos. |
| 3587 | Preview how much smaller the database gets, then compress its largest records and write a smaller copy. Nothing is lost. | Comprueba cuánto se ahorra, comprime los registros más grandes y escribe una copia reducida sin pérdidas. |
| 3588 | About {saving} smaller: the database goes from {before} to about {after}. | Unos {saving} menos: la base pasa de {before} a unos {after}. |
| 3589 | About {duration} to compress, then a few minutes to write the smaller copy. | Unos {duration} para comprimir y unos minutos para escribir la copia reducida. |
| 3590 | Database compression is off in Settings, so nothing is compressed. Turn it on (Database compression) to make the database smaller. | La compresión está desactivada. Actívala en Ajustes para reducir la base. |
| 3591 | The database is already stored compressed: nothing to gain. | La base ya está comprimida. No se gana espacio. |
| 3592 | Review what changes, then make the database smaller. | Revisa los cambios y reduce la base. |
| 3593 | Making the database smaller is off in Safe Mode. | No se puede reducir la base en modo seguro. |
| 3594 | 1 · Cancelled. {count} record compressed so far ({saved} saved) stays compressed; nothing is lost.<br>2 · Cancelled. {count} records compressed so far ({saved} saved) stay compressed; nothing is lost.<br>1 000 000 · Cancelled. {count} records compressed so far ({saved} saved) stay compressed; nothing is lost. | 1 · Cancelado. {count} registro sigue comprimido (ahorro: {saved}). Sin pérdidas.<br>2 · Cancelado. {count} registros siguen comprimidos (ahorro: {saved}). Sin pérdidas.<br>1 000 000 · Cancelado. {count} de registros siguen comprimidos (ahorro: {saved}). Sin pérdidas. |
| 3595 | 1 · Paused. {count} record compressed so far ({saved} saved); nothing is lost. Continue picks up where it left off.<br>2 · Paused. {count} records compressed so far ({saved} saved); nothing is lost. Continue picks up where it left off.<br>1 000 000 · Paused. {count} records compressed so far ({saved} saved); nothing is lost. Continue picks up where it left off. | 1 · Pausa. {count} registro comprimido (ahorro: {saved}). Sin pérdidas. Continuar reanuda aquí.<br>2 · Pausa. {count} registros comprimidos (ahorro: {saved}). Sin pérdidas. Continuar reanuda aquí.<br>1 000 000 · Pausa. {count} de registros comprimidos (ahorro: {saved}). Sin pérdidas. Continuar reanuda aquí. |
| 3596 | BeatNeat will write and check the smaller copy at the next launch. | BeatNeat escribirá y comprobará la copia reducida al volver a iniciar. |
| 3597 | Database maintenance could not finish | No se pudo terminar el mantenimiento |
| 3598 | The preview could not be completed: {detail} | No se pudo completar la vista previa: {detail} |
| 3599 | Making the database smaller is off in Safe Mode | Reducción desactivada en modo seguro |
| 4177 | Add-ons | Complementos |
| 4178 | BeatNeat updates | Actualizaciones de BeatNeat |
| 4179 | Back up… | Crear copia… |
| 4183 | {used} of {limit} | {used} de {limit} |
| 4184 | 1 · Older than {n} day:<br>2 · Older than {n} days:<br>1 000 000 · Older than {n} days: | 1 · Más de {n} día:<br>2 · Más de {n} días:<br>1 000 000 · Más de {n} días: |
| 4187 | Files | Archivos |
| 4188 | {free}% free, warns at {limit}% | {free} % libre, aviso al {limit} % |
| 4189 | Tag history: {size} in the database. | Historial de etiquetas: {size} en la base. |
| 4190 | 1 · {n} stays.<br>2 · {n} stay.<br>1 000 000 · {n} stay. | 1 · {n} se conserva.<br>2 · {n} se conservan.<br>1 000 000 · {n} se conservan. |
| 4191 | {amount} left | Quedan {amount} |
| 4192 | No limit | Sin límite |
| 4193 | 1 · Room for about {n} more file<br>2 · Room for about {n} more files<br>1 000 000 · Room for about {n} more files | 1 · Espacio para {n} archivo más aprox.<br>2 · Espacio para {n} archivos más aprox.<br>1 000 000 · Espacio para {n} archivos más aprox. |
| 4194 | Space | Espacio |
| 4196 | Recovery space | Espacio de recuperación |
| 4197 | Add or remove… | Añadir o quitar… |
| 4198 | Check now | Comprobar |
| 4199 | Clear | Borrar |
| 4200 | Counting recovery files | Recuento de archivos de recuperación |
| 4201 | Counting… | Contando… |
| 4202 | Backup usage is unavailable | Uso de copias no disponible |
| 4203 | Crash report | Informe de fallos |
| 4204 | Database backup | Copia de la base de datos |
| 4205 | Database backup in Updates and diagnostics | Copia de la base en Actualizaciones y diagnóstico |
| 4209 | Export… | Exportar… |
| 4210 | Extra parts, such as speech and mood. | Funciones como voz y ambiente. |
| 4213 | The file limit comes first. | Primero se alcanza el límite de archivos. |
| 4215 | Import… | Importar… |
| 4217 | Copies of your music files are in Backups and recovery | Copias de música en Copias y recuperación |
| 4218 | None on this computer. | Ninguno en este equipo. |
| 4220 | Normal mode. After an unexpected shutdown, restart with --safe-mode. | Modo normal. Tras un cierre inesperado, reinicie con --safe-mode. |
| 4221 | Take your settings to another computer. Passwords and folder paths stay out. | Lleve los ajustes a otro equipo sin contraseñas ni rutas de carpetas. |
| 4222 | 1 · {name} · {n} changed<br>2 · {name} · {n} changed<br>1 000 000 · {name} · {n} changed | 1 · {name} · {n} cambio<br>2 · {name} · {n} cambios<br>1 000 000 · {name} · {n} cambios |
| 4223 | See the changed settings | Ver los ajustes modificados |
| 4224 | Export portable profile… | Exportar perfil portátil… |
| 4225 | Open the profile row above the groups for See the changed settings, Pinned settings, Saved profiles, reset, export and import. Switching groups keeps unsaved changes. | Abra la fila del perfil sobre los grupos para ver ajustes modificados y fijados, perfiles guardados, restablecimiento, exportación e importación. Cambiar de grupo conserva los cambios pendientes. |
| 4226 | Import profile… | Importar perfil… |
| 4227 | Release page | Página de la versión |
| 4229 | Try again | Reintentar |
| 4230 | Settings saved just now | Ajustes guardados ahora |
| 4231 | Settings file | Archivo de ajustes |
| 4232 | View details | Ver detalles |
| 4233 | The space limit comes first. | Primero se alcanza el límite de espacio. |
| 4236 | SQLite | SQLite |
| 4237 | Checks GitHub when you ask. No library data is sent. | Consulta GitHub cuando lo solicita. No envía datos de la biblioteca. |

#### Configuración inicial

| N.º | Inglés | Borrador en español |
| ---: | --- | --- |
| 1556 | Undo needs a Recovery folder for copies of your songs. | Para deshacer, BeatNeat necesita una carpeta de recuperación con copias de tus canciones. |
| 1557 | Choose a recovery folder outside the Library. | Elige una carpeta de recuperación fuera de la biblioteca. |
| 3609 | The folders changed. Reopen BeatNeat to check them. | Las carpetas cambiaron. Vuelve a abrir BeatNeat para comprobarlas. |
| 3610 | Wait for the current step to finish before starting a move. | Espera a que termine este paso antes de mover. |
| 3611 | Ask to move back in Settings &gt; Updates and diagnostics. | Solicita la devolución en Ajustes &gt; Actualizaciones y diagnósticos. |
| 3612 | Done opens BeatNeat. Restart any server or AI apps you use. | Listo abre BeatNeat. Reinicia los servidores y aplicaciones de IA que uses. |
| 3613 | Later leaves everything in place. You can ask again in Settings. | Más tarde deja todo en su sitio. Puedes volver a solicitarlo en Ajustes. |
| 3614 | {close} clears this request. You can ask again in Settings &gt; Updates and diagnostics. | {close} borra esta solicitud. Puedes repetirla en Ajustes &gt; Actualizaciones y diagnósticos. |
| 3615 | Waiting for a safe place to stop… | Esperando un punto seguro para parar… |
| 3616 | BeatNeat couldn't clear the request. It may appear again. | BeatNeat no pudo borrar la solicitud. Puede volver a aparecer. |
| 3622 | One AI app still starts the old command. | Una aplicación de IA aún ejecuta el comando anterior. |
| 3623 | {number} AI apps still start the old command. | {number} aplicaciones de IA aún ejecutan el comando anterior. |
| 3624 | Switch to the beatneat command to reconnect. You can review the commands now or later in Settings &gt; AI providers &gt; AI apps. | Cambia al comando beatneat para reconectar. Revisa los comandos ahora o después en Ajustes &gt; Proveedores de IA &gt; Aplicaciones de IA. |
| 3625 | Check the library folders and try again. | Comprueba las carpetas de la biblioteca e inténtalo de nuevo. |
| 3626 | Close BeatNeat and its server and apps. Reopen BeatNeat to review the move. | Cierra BeatNeat, su servidor y sus aplicaciones. Vuelve a abrir BeatNeat para revisar el traslado. |
| 3627 | Wait for setup to finish, then try again. | Espera a que termine la configuración y vuelve a intentarlo. |
| 3628 | Sign-in choices are unavailable in Safe Mode. | Las opciones de inicio de sesión no están disponibles en modo seguro. |
| 3629 | Finish the open setup dialog before reviewing your sign-in choices. | Termina la configuración abierta antes de revisar las opciones de inicio de sesión. |
| 3630 | BeatNeat couldn't finish updating the shortcuts and command. | BeatNeat no pudo terminar de actualizar los accesos directos y el comando. |
| 3631 | BeatNeat couldn't verify your sign-in choices. | BeatNeat no pudo verificar tus opciones de inicio de sesión. |
| 3632 | Try again in Settings &gt; Updates and diagnostics. | Inténtalo de nuevo en Ajustes &gt; Actualizaciones y diagnósticos. |
| 3953 | Get an AcoustID approval code and approve it in your browser. | Obtén un código de autorización de AcoustID y apruébalo en el navegador. |
| 3958 | Could not connect to AcoustID. Try again. | No se pudo conectar con AcoustID. Inténtalo de nuevo. |
| 3959 | Sign in to AcoustID in your browser and approve this code. | Inicia sesión en AcoustID en el navegador y aprueba este código. |
| 3960 | Open the address below in your browser and approve this code. | Abre la dirección de abajo en el navegador y aprueba este código. |
| 3961 | Paste your AcoustID user API key here. | Pega aquí tu clave de API de usuario de AcoustID. |

#### Menús, diálogos y ayuda

| N.º | Inglés | Borrador en español |
| ---: | --- | --- |
| 1558 | Tick “{choice}” to continue | Marca «{choice}» para continuar |
| 1559 | Check at least one track to continue | Marca al menos una canción para continuar |
| 1560 | {job} ends at its next safe point and its progress{progress} is discarded. The next Start begins from the beginning. | «{job}» terminará en cuanto sea seguro hacerlo. Se perderá el progreso{progress}. La próxima vez, la tarea empezará desde el principio. |
| 1561 | {job} ends now and its progress{progress} is discarded. The next Start begins from the beginning. | «{job}» termina ahora. Se perderá el progreso{progress}. La próxima vez, la tarea empezará desde el principio. |
| 1562 | Start over discards the paused progress and goes over the whole scope again. | «Volver a empezar» descarta el progreso en pausa y vuelve a procesar todo desde el principio. |
| 1563 | Both pictures must be visible before replacing a cover. Preview again. | Para sustituir la carátula deben verse ambas imágenes. Vuelve a abrir la vista previa. |
| 1564 | Pick at least one cover to continue | Elige al menos una carátula para continuar |
| 1565 | Use Keep to preserve the exact value already in a file. | Marca «Conservar» para mantener el valor exacto que ya tiene el archivo. |
| 1566 | Approving writes nothing. | Aprobar no modifica ningún archivo. |
| 1700 | Filename notes | Notas sobre los nombres de archivo |
| 1701 | Close | Cerrar |
| 1702 | Show all {count} notes | Mostrar las {count} notas |
| 3745 | Another user or app may be running it. You can only watch. | Puede que lo use otra persona o aplicación. Solo puedes ver su estado. |
| 3746 | After an update, close this icon and open it again. | Tras una actualización, cierra este icono y vuelve a abrirlo. |
| 3747 | If the server still runs the earlier version, restart it. | Si el servidor sigue usando la versión anterior, reinícialo. |
| 3748 | Check interrupted work in BeatNeat | Revisa las tareas interrumpidas en BeatNeat |
| 3749 | Can't reach the server | No se puede acceder al servidor |
| 3750 | The server stopped unexpectedly | El servidor se detuvo de forma inesperada |
| 3751 | Use Task Scheduler to make changes | Usa el Programador de tareas para hacer cambios |
| 3752 | Start it again from the terminal | Vuelve a iniciarlo desde la terminal |
| 3761 | Another program has this address. | Otro programa usa esta dirección. |
| 3762 | Only status is available. | Solo está disponible el estado. |
| 3763 | Check the server before continuing. | Comprueba el servidor antes de continuar. |
| 3764 | Open BeatNeat to check the recovery details. | Abre BeatNeat para revisar los detalles de recuperación. |
| 3765 | The server is waiting for an update. | El servidor espera una actualización. |
| 3766 | It may change your library. | Puede cambiar tu biblioteca. |
| 3767 | Getting low | Queda poco |
| 3768 | Check disk space in Health | Comprueba el espacio en Estado |
| 3790 | BeatNeat could not verify the local server. | BeatNeat no pudo verificar el servidor local. |
| 3791 | Choose Check now to retry. After an update, reopen this icon and check that both versions match. | Elige Comprobar ahora para reintentarlo. Tras una actualización, vuelve a abrir este icono y comprueba que las versiones coinciden. |
| 3792 | The server stopped unexpectedly | El servidor se detuvo de forma inesperada |
| 3793 | The last server process has exited. | El último proceso del servidor ha terminado. |
| 3794 | Choose Start in BeatNeat status, then check again. | Elige Iniciar en Estado de BeatNeat y vuelve a comprobarlo. |
| 3795 | Stopped. Choose Start in BeatNeat status to check it again. | Detenido. Elige Iniciar en Estado de BeatNeat para volver a comprobarlo. |
| 3796 | Starting. Check again when the server is ready. | Iniciando. Vuelve a comprobarlo cuando el servidor esté listo. |
| 3797 | Stopping safely. Check again after the next start. | Deteniendo de forma segura. Vuelve a comprobarlo tras el próximo inicio. |
| 3798 | Open backups and choose when to make a copy. | Abre las copias de seguridad y elige cuándo hacer una copia. |
| 3799 | 1 · Home asks for a backup every {days} day.<br>2 · Home asks for a backup every {days} days.<br>1 000 000 · Home asks for a backup every {days} days. | 1 · Inicio pide una copia cada {days} día.<br>2 · Inicio pide una copia cada {days} días.<br>1 000 000 · Inicio pide una copia cada {days} días. |
| 3800 | Disk space · Getting low | Queda poco espacio en disco |
| 3801 | Choose Check now to try the saved folders. | Elige Comprobar ahora para probar las carpetas guardadas. |
| 3802 | The server needs a restart. | Hay que reiniciar el servidor. |
| 3803 | Open BeatNeat and follow the update instructions. | Abre BeatNeat y sigue las instrucciones de actualización. |
| 3804 | Health details are unavailable | Detalles de estado no disponibles |
| 3805 | The server answered without these checks. | El servidor respondió sin estas comprobaciones. |
| 3806 | Choose Check now to retry. If this continues, check that both versions match. | Elige Comprobar ahora. Si el problema persiste, comprueba que las versiones coincidan. |
| 3807 | The built-in application key is invalid. BeatNeat ignores it. | La clave de aplicación integrada no es válida. BeatNeat la ignora. |
| 3808 | Use your own application key in Settings &gt; Identification and research &gt; Online sources. | Usa tu clave de aplicación en Ajustes &gt; Identificación e investigación &gt; Fuentes en línea. |
| 3809 | Did not answer · {age} | Sin respuesta · {age} |
| 3810 | Check Plex in BeatNeat. This icon only watches it. | Comprueba Plex en BeatNeat. Este icono solo supervisa Plex. |
| 3811 | Allow time for search to start, then choose Check now. | Espera a que comience la búsqueda y elige Comprobar ahora. |
| 3812 | {count} of {total} checks need you. | {count} de {total} comprobaciones requieren tu atención. |
| 3813 | 1 check needs you. | 1 comprobación requiere tu atención. |
| 3816 | Could not open the folder. | No se pudo abrir la carpeta. |
| 3817 | The diagnostics folder is unavailable. Choose Refresh to retry. | La carpeta de diagnóstico no está disponible. Elige Actualizar para reintentarlo. |
| 3818 |  Some entries could not be read. |  No se pudieron leer algunas entradas. |
| 3879 | start {action} again here once this window writes | vuelve a iniciar {action} aquí cuando esta ventana escriba |
| 3880 | only your last click continues once this window writes: {action} | solo continúa el último clic cuando esta ventana escriba: {action} |
| 3881 | Not started · the window you clicked in has closed; open it and {action} again | No iniciado · Se cerró la ventana donde pulsaste. Ábrela y repite {action}. |
| 3882 | This window writes now · {action} again here | Esta ventana ya escribe · Repite aquí: {action} |
| 3883 | Not started · the window you clicked {button} in has closed; open it and click {again} again | No iniciado · Se cerró la ventana donde pulsaste {button}. Ábrela y vuelve a pulsar {again}. |
| 3884 | startup recovery is running; try again in a moment. | recuperación de inicio en curso. Inténtalo en un momento. |
| 3885 | this window is handing writing to the server; {verb} again in a moment. | esta ventana pasa la escritura al servidor. Repite en un momento: {verb}. |
| 3886 | startup recovery is running | recuperación inicial en curso |
| 3887 | read-only (startup recovery failed) | solo lectura (falló la recuperación) |
| 3888 | An interrupted change could not be closed | No se pudo cerrar un cambio interrumpido |
| 3889 | Some files didn't follow their album | Algunos archivos no se movieron con su álbum |
| 3890 | The database writer changed. Review the action again. | Ha cambiado quién escribe en la base de datos. Revisa la acción otra vez. |
| 3891 | This window writes the library database. The background server on this computer runs read-only beside it. | Esta ventana escribe en la base de la biblioteca. El servidor local en segundo plano solo lee. |
| 3892 | This window writes the library database. No read-only background server answers on this computer, so there is nothing to hand writing to. | Esta ventana escribe en la base de la biblioteca. Ningún servidor local de solo lectura responde para asumir la escritura. |
| 3893 | This window checks for interrupted work before it writes. | Esta ventana comprueba si hay tareas interrumpidas antes de escribir. |
| 3894 | This window is read-only: its check for interrupted work failed. | Esta ventana es de solo lectura: falló la comprobación de tareas interrumpidas. |
| 3895 | Take over writing · still cancelling the server's drain; try again once the server has answered | Asumir el control · cancelando la parada. Inténtalo cuando responda el servidor |
| 3896 | Still read-only · take over writing failed | Sigue en modo de solo lectura · falló la toma de control |
| 3897 | Drain not cancelled · cancelling the drain failed | Parada no cancelada · falló la cancelación |
| 3918 | Take over writing is not available | No se puede asumir la escritura |
| 3932 | Something is still running here | Aún hay una tarea en curso aquí |
| 3954 | Who writes | Quién escribe |
| 3955 | Estimating time left | Calculando el tiempo restante |
| 3956 | {left} left | Queda {left} |
