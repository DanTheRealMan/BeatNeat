# BeatNeat en español

BeatNeat te ayuda a organizar tu biblioteca de música. Compara el borrador con el original en inglés. ¿Se entiende qué va a cambiar, qué se conserva y cuándo puedes deshacer la operación? En tu respuesta, indica el número de la frase y sugiere una redacción más clara.

BeatNeat sustituye los marcadores como `{count}` por valores. Los números que preceden a las variantes indican cuándo aparece cada forma.

Esta lista tiene 2 partes. Así encuentras el número de una frase:

| Parte | Páginas | Números |
| ---: | --- | --- |
| [Parte 1](es.md) | Inicio, Revisión, Biblioteca, Duplicados, Actividad | 1–186, 400–944, 1567–1575, 1579–1600, 1623–1626, 1682–1689, 1704, 1800–1813, 1853–2040, 2110–2118, 2122–2139, 2143–2233, 2239–2248, 3120, 3212–3213, 3264–3265, 3286, 3289–3292, 3385–3515, 3519–3528, 3532–3536, 3633–3718, 3819–3836, 3933–3949, 4140–4166, 4250–4274 |
| [Parte 2](es-2.md) | Herramientas, Estadísticas, Ajustes, Configuración inicial, Menús, diálogos y ayuda | 190–397, 948–1566, 1576–1578, 1601–1622, 1627–1681, 1690–1702, 1705–1708, 1850–1852, 2100–2102, 2120–2121, 2140–2141, 2234–2238, 2249–3118, 3123–3210, 3240–3263, 3280–3285, 3287–3288, 3293–3384, 3516–3517, 3529–3531, 3537–3632, 3719–3818, 3837–3932, 3950–4105, 4167–4242 |

## 1. Avisos y confirmaciones (1194)

### Lee primero · riesgo de perder datos (348)

#### Inicio

| N.º | Inglés | Borrador en español |
| ---: | --- | --- |
| 1 | Review normally asks first. With “Apply approved changes immediately (no confirmation window)” on, routine changes can be written without asking again. Activity offers one Undo for the batch while its backups are kept. | Revisión suele pedir confirmación. Con «Aplicar los cambios aprobados de inmediato (sin ventana de confirmación)» activado, los cambios habituales se pueden guardar sin volver a preguntar. En Actividad puedes deshacer el lote mientras conserves sus copias de seguridad. |
| 2 | Home has no record of a verified backup of the library database. A backup puts the database back as it was if the file is ever damaged or lost. | Aquí no consta ninguna copia verificada de la base de datos de la biblioteca. Una copia permite restaurar la base a su estado anterior si el archivo se daña o se pierde. |
| 3 | Ratings and plays not carried for {detail} | Valoraciones y reproducciones sin transferir para {detail} |
| 4 | Lidarr can retag shared files | Lidarr puede cambiar las etiquetas de archivos compartidos |
| 5 | Check {label}'s settings: Lidarr can retag shared files | Comprueba los ajustes de {label}. Lidarr puede cambiar etiquetas de archivos compartidos |
| 6 | {label} saves managed fields in file tags | {label} guarda los campos gestionados en etiquetas de archivo |
| 7 | No verified backup has been recorded here | Aquí no consta ninguna copia verificada |
| 8 | Open the list of files whose audio can't be read, each with why and its readable copy; remove the ones you have another copy of (recoverable), or replace their audio from a backup. | Ver la lista de archivos con audio ilegible, el motivo y la copia legible. Retira los que tengan otra copia (se pueden recuperar) o sustituye su audio desde una copia de seguridad. |
| 9 | {label}: ratings and plays of removed copies not carried ({detail}) | {label}: valoraciones y reproducciones de copias retiradas sin transferir ({detail}) |
| 10 | Restore the exact files and paths from their verified backups. A confirmation follows. | Restaurar exactamente los archivos y rutas desde sus copias verificadas. Se pedirá confirmación. |
| 11 | Restore the folder as it was before this choice. A confirmation follows. | Restaurar la carpeta al estado anterior a esta elección. Se pedirá confirmación. |
| 12 | {drives} free. Home asks below {warning}% (Cache volume: warn below); writes need room for their backups. | {drives}. Inicio avisa cuando el espacio libre baja del {warning} % fijado para el volumen de caché. Para escribir se necesita espacio para las copias de seguridad. |
| 13 | This build cannot leave files untouched | Esta versión no puede dejar los archivos intactos |
| 14 | Files already written stay written. Check Activity for available Undo actions. | Se conservan los cambios guardados. Consulta Actividad para ver qué cambios puedes deshacer. |

#### Revisión

| N.º | Inglés | Borrador en español |
| ---: | --- | --- |
| 15 | Changes applied in {elapsed} s · Undo available | Cambios aplicados en {elapsed} s · Se puede deshacer |
| 16 | Undo keeps the old picture for {kept} of {count} cover writes. The other cover writes cannot be undone. | Se conserva la imagen anterior para {kept} de {count} carátulas. No puedes deshacer los otros cambios de carátula. |
| 19 | Remove {fields} | Campos que se eliminarán: {fields} |
| 20 | BeatNeat can't read its record of this Rename. So it can't undo the Rename or finish it. | BeatNeat no puede leer el registro de este cambio de nombre, por lo que no puede deshacerlo ni terminarlo. |
| 21 | opens one confirmation listing every change before anything is written. Activity offers one Undo for the batch while its backups are kept (the default). | antes de escribir verás todos los cambios en una sola ventana de confirmación. En Actividad puedes deshacer todo el lote mientras se conserven las copias de seguridad (la opción predeterminada). |
| 22 | Only the album frames change: the original-date frames follow the album date, and the compilation flag and a Various Artists album-artist sort are cleared | Solo cambian los marcos del álbum. Los de fecha original adoptan la fecha del álbum. Se eliminan el indicador de recopilatorio y la clave de ordenación «Various Artists» del artista del álbum |
| 1579 | 1 · Skip the selected proposals that need a decision (S). {n} is approved: Skip leaves it in the next Apply; use Undo the decision (U) to take it out.<br>2 · Skip the selected proposals that need a decision (S). {n} are approved: Skip leaves them in the next Apply; use Undo the decision (U) to take them out.<br>1 000 000 · Skip the selected proposals that need a decision (S). {n} are approved: Skip leaves them in the next Apply; use Undo the decision (U) to take them out. | 1 · Omite las propuestas seleccionadas pendientes de decisión (S). Hay {n} aprobada. «Omitir» la mantiene para la próxima vez que apliques cambios. Usa «Deshacer la decisión» (U) para quitarla.<br>2 · Omite las propuestas seleccionadas pendientes de decisión (S). Hay {n} aprobadas. «Omitir» las mantiene para la próxima vez que apliques cambios. Usa «Deshacer la decisión» (U) para quitarlas.<br>1 000 000 · Omite las propuestas seleccionadas pendientes de decisión (S). Hay {n} aprobadas. «Omitir» las mantiene para la próxima vez que apliques cambios. Usa «Deshacer la decisión» (U) para quitarlas. |
| 1801 | With your backup setting, these changes cannot be undone. Change it in Settings &gt; Backups and recovery. | Con tu configuración de copias de seguridad no podrás deshacer estos cambios. Cámbiala en Ajustes &gt; Copias de seguridad y recuperación. |
| 1813 | The previous disc title is cleared. No new title is confirmed. | Se quita el título anterior del disco. No se ha confirmado ningún título nuevo. |
| 1955 | Undo is possible. The original is kept (about {size} on {drive}). | Puedes deshacer el cambio. Se conserva el original (unos {size} en {drive}). |
| 1957 | Saving originals and writing the letters… | Guardando los originales y escribiendo los caracteres… |
| 1958 | Only the checked fields will change. | Solo cambiarán los campos marcados. |
| 1963 | Needs the repaired album title. | Necesita el título del álbum corregido. |
| 1965 | One Undo restores all originals (about {size} on {drive}). | Deshacer restaura todos los originales a la vez (unos {size} en {drive}). |
| 1967 | {song} changed. Check the refreshed list and confirm again. | {song} ha cambiado. Revisa la lista actualizada y vuelve a confirmar. |
| 1977 | Older ID3v1 tags stay as they are. Some players may still show the garbled name. | Las etiquetas antiguas ID3v1 se conservan sin cambios. Algunos reproductores pueden seguir mostrando el nombre con caracteres ilegibles. |
| 3501 | 1 · Puts {n} file back as it was before Apply, from its checked backup.<br>2 · Puts {n} files back as they were before Apply, each from its checked backup.<br>1 000 000 · Puts {n} files back as they were before Apply, each from its checked backup. | 1 · Deja {n} archivo como estaba antes de aplicar, desde su copia de seguridad comprobada.<br>2 · Deja {n} archivos como estaban antes de aplicar, cada uno desde su copia de seguridad comprobada.<br>1 000 000 · Deja {n} de archivos como estaban antes de aplicar, cada uno desde su copia de seguridad comprobada. |
| 3502 | Put back each file from its checked backup, the last one first. | Restaurar cada archivo desde su copia de seguridad comprobada, empezando por el último. |
| 3503 | Stop if a file changed since, or another file is in its old place. Nothing is written over. | Detenerse si un archivo cambió desde entonces o si hay otro archivo en su sitio anterior. No se escribe encima de nada. |
| 3519 | Undo this Review change | Deshacer este cambio de Revisión |
| 3520 | goes to the recovery folder | va a la carpeta de recuperación |
| 3521 | as before, unless it changed since | como antes, salvo que haya cambiado desde entonces |
| 3522 | Put back the covers this Apply replaced. | Restaurar las carátulas que sustituyó esta aplicación. |
| 3523 | Other files, your settings and the earlier entries in Activity | Los demás archivos, tus ajustes y las entradas anteriores de Actividad |
| 3524 | To write the changes again, approve and apply them again in Review. | Para volver a escribir los cambios, apruébalos y aplícalos otra vez en Revisión. |
| 3535 | Each file is backed up and verified first. BeatNeat then keeps the old tags, so Activity can undo the change. | Primero se guarda y se comprueba una copia de cada archivo. Después BeatNeat conserva las etiquetas antiguas, así que puedes deshacer el cambio en Actividad. |
| 3536 | Keep the old tags for Undo, record the change in Activity, then release the temporary backups. | Conservar las etiquetas antiguas para deshacer, anotar el cambio en Actividad y después liberar las copias temporales. |
| 4144 | This track | Esta canción |
| 4145 | Approve or Keep as is. Neither writes the file. | Aprobar o Conservar. El archivo queda intacto. |
| 4146 | Approved files: {n} ready to write | Archivos aprobados para escribir: {n} |
| 4147 | Check title | Revisar título |
| 4148 | Check song | Revisar canción |
| 4149 | Check the title | Revisa el título |
| 4150 | MusicBrainz changed this recording after BeatNeat matched your file. Is {title} right? | MusicBrainz cambió esta grabación después de la comparación. ¿Es correcto el título {title}? |
| 4151 | Check the title before you approve. Nothing is written yet. | Revisa el título antes de aprobar. Aún no se ha escrito nada. |
| 4154 | kept, not {value} | se conserva en lugar de {value} |
| 4160 | This song only. | Solo esta canción. |
| 4161 | You keep this cover. | Conservas esta portada. |
| 4162 | This cover will not be written with the tags. | Esta portada no se escribirá con las etiquetas. |
| 4165 | 1 · You keep {n} tag as it is.<br>2 · You keep {n} tags as they are.<br>1 000 000 · You keep {n} tags as they are. | 1 · Conservas {n} etiqueta sin cambios.<br>2 · Conservas {n} etiquetas sin cambios.<br>1 000 000 · Conservas {n} etiquetas sin cambios. |
| 4260 | Use for this album | Usar para este álbum |
| 4261 | Keep the covers as they are | Conservar las portadas actuales |
| 4262 | You decide for the whole album | Tú decides para todo el álbum |
| 4263 | Nothing is written yet. | Aún no se escribe nada. |
| 4267 | Songs with a saved choice keep it. | Se conservan las elecciones guardadas. |

#### Biblioteca

| N.º | Inglés | Borrador en español |
| ---: | --- | --- |
| 23 | Move the selected albums' files to the BeatNeat recovery folder, after one confirmation. Nothing is deleted permanently. | Tras una sola confirmación, mueve los archivos de los álbumes seleccionados a la carpeta de recuperación de BeatNeat. No se elimina nada de forma permanente. |
| 24 | Move the selected albums' files to the Windows Recycle Bin, or to the BeatNeat recovery folder for network files, after one confirmation. Nothing is deleted permanently. | Tras una sola confirmación, mueve los archivos de los álbumes seleccionados a la Papelera de reciclaje de Windows y los de red a la carpeta de recuperación de BeatNeat. No se elimina nada de forma permanente. |
| 25 | Look for each selected file in the mirror folders (Settings &gt; Tags and names &gt; Genres &gt; Genre repair: mirror folders); when a copy is the same recording and decodes with fewer errors, the file gets that copy's audio and keeps its own tags and cover. Never automatic; Undo is in Activity. | Buscar cada archivo en las carpetas espejo (Ajustes &gt; Etiquetas y nombres &gt; Géneros &gt; Reparación de géneros). Usar el audio de la misma grabación si se decodifica con menos errores. Se conservan las etiquetas y la carátula propias. Nunca es automático. Puedes deshacerlo en Actividad. |
| 26 | Replace this file with a good copy (from the original CD, a purchase, a download of the audio itself or a backup), then scan and check it again. BeatNeat doesn't write to a damaged file automatically: Full Auto refuses it, and Approve All and approvals of several rows skip it. | Sustituye este archivo por una copia en buen estado (del CD original, de una compra, de una descarga del propio archivo de audio o de una copia de seguridad) y después vuelve a analizarlo y comprobarlo. BeatNeat no escribe automáticamente en un archivo dañado: el modo automático lo rechaza, y «Aprobar todo» y las aprobaciones de varias filas lo omiten. |
| 27 | A forgotten padding block between the tags and the audio is joined to the tags (nothing re-encoded); anything else is encoded again with the same sample rate, bit depth and channels. The preview says how many samples, if any, the decoder already drops. Never automatic; Undo is in Activity. | Unir a las etiquetas un bloque de relleno olvidado antes del audio sin recodificar. En otros casos se recodifica con igual frecuencia, profundidad y canales. La vista previa indica cuántas muestras omite el decodificador. Nunca es automático. Puedes deshacerlo en Actividad. |
| 28 | Remove the incomplete last piece (at most 26 ms, which no player can play) of the selected MP3 files that need it. The rest of the sound and the tags stay exactly the same. You can undo it in Activity. | Quita el último fragmento incompleto (26 ms como máximo, que ningún reproductor puede reproducir) de los archivos MP3 seleccionados que lo necesiten. El resto del sonido y las etiquetas quedan exactamente iguales. Puedes deshacerlo en Actividad. |
| 1901 | Use saved research to fill empty fields. Existing values stay as they are. | Completa los campos vacíos con la investigación guardada. Los valores existentes se conservan. |
| 1906 | Fill empty fields | Completar campos vacíos |
| 1907 | Songs checked {checked} · To fill {changes} · Need research first {research} | Canciones comprobadas {checked} · Por completar {changes} · Requieren investigación {research} |
| 1914 | Songs changed {changes} · Left out while writing {skipped} | Canciones modificadas {changes} · Excluidas al guardar {skipped} |
| 1915 | The table shows the first {n} songs in the preview. | La tabla muestra las primeras {n} canciones de la vista previa. |
| 1916 | Check each song again and leave out any that have changed since the preview. | Vuelve a comprobar cada canción y omite las que hayan cambiado desde la vista previa. |
| 1978 | For each song it restores, Undo also clears any Review approvals you gave after Fill. | Al deshacer, cada canción restaurada pierde las aprobaciones que le diste en Revisión después de rellenar los campos. |
| 2001 | Copy lyrics between a song and a file beside it | Copiar letras entre una canción y un archivo de la misma carpeta |
| 2004 | Use the lyrics in the song or choose its .lrc or .txt file. Later changes stay separate. | Usa la letra de la canción o elige su archivo .lrc o .txt. Los cambios posteriores se mantienen separados. |
| 2020 | Fill empty lyrics tag | Rellenar la etiqueta de letra vacía |
| 2021 | Create a UTF-8 file beside this song. The song stays as it is. | Crea un archivo UTF-8 en la misma carpeta. La canción se conserva. |
| 2022 | Copy the words from this file into the song. The lyrics file stays as it is. | Copia la letra del archivo elegido en la canción. El archivo de letra se conserva. |
| 2023 | BeatNeat verifies a backup before saving. Undo restores the original song. | BeatNeat verifica una copia de seguridad antes de guardar. Deshacer restaura la canción original. |
| 2024 | BeatNeat verifies a backup before saving. Undo removes only the unchanged file it created. | BeatNeat verifica una copia de seguridad antes de guardar. Deshacer solo retira el archivo que creó si sigue intacto. |
| 2025 | Later edits to one copy leave the other alone. | Si editas una copia después, la otra se conserva. |
| 2029 | Remove the exported lyrics file | Retirar el archivo de letra exportado |
| 2030 | Restore the original song | Restaurar la canción original |
| 2031 | BeatNeat checks the file and its backup first. A file that changed stays in place. | BeatNeat comprueba primero el archivo y su copia de seguridad. Los archivos modificados se conservan. |
| 2214 | Preview the saved pattern in every library folder. Selections and filters have no effect. | Vista previa del patrón guardado en todas las carpetas de la biblioteca. Se ignoran la selección y los filtros. |
| 2215 | Also keep a copy of every song | Guardar también una copia de cada canción |
| 2216 | Undo can move an unchanged song back. Without a copy, it cannot recover a lost or damaged song. | Deshacer puede devolver una canción sin cambios a su lugar. Sin copia, no puede recuperar una canción perdida o dañada. |
| 2217 | BeatNeat keeps verified copies for Undo. Audio and tags stay the same. | BeatNeat guarda copias verificadas para deshacer. El audio y las etiquetas no cambian. |
| 2220 | Rename {songs} in {albums}? | ¿Renombrar {songs} en {albums}? |
| 2224 | Undo this album | Deshacer los cambios de este álbum |
| 2225 | Move this album back to its earlier paths. | Devolver este álbum a sus rutas anteriores. |
| 2226 | This album moved without a copy. Undo requires the same unchanged files. | El álbum se movió sin una copia. Para deshacer se requieren los mismos archivos sin cambios. |
| 2239 | Tags written: {tags} · Covers written: {covers} of {planned}. {reason} | Etiquetas escritas: {tags} · Carátulas escritas: {covers} de {planned}. {reason} |
| 2240 | Pick the song whose album details are right. The ticked fields go to the other selected songs. A field that is empty on that song is skipped, never cleared. | Elige la canción cuyos datos del álbum son correctos. Los campos marcados pasan a las demás canciones seleccionadas. Un campo vacío en esa canción se omite, nunca se borra. |
| 3504 | 1 · {n} file ({size}) moves out of its folder and leaves the Library. The list below shows where it goes.<br>2 · {n} files ({size}) move out of their folders and leave the Library. The list below shows where they go.<br>1 000 000 · {n} files ({size}) move out of their folders and leave the Library. The list below shows where they go. | 1 · {n} archivo ({size}) sale de su carpeta y deja de estar en la biblioteca. La lista de abajo muestra adónde va.<br>2 · {n} archivos ({size}) salen de sus carpetas y dejan de estar en la biblioteca. La lista de abajo muestra adónde van.<br>1 000 000 · {n} de archivos ({size}) salen de sus carpetas y dejan de estar en la biblioteca. La lista de abajo muestra adónde van. |
| 3505 | 1 · Remove {n} file<br>2 · Remove {n} files<br>1 000 000 · Remove {n} files | 1 · Quitar {n} archivo<br>2 · Quitar {n} archivos<br>1 000 000 · Quitar {n} de archivos |
| 3506 | Undo in Activity brings the files back from the recovery folder. | «Deshacer», en Actividad, recupera los archivos de la carpeta de recuperación. |
| 3507 | Files in the Windows Recycle Bin can only be restored there. Undo does not bring them back. | Los archivos de la Papelera de reciclaje de Windows solo se pueden restaurar allí. «Deshacer» no los recupera. |
| 3508 | Delete could not start. No file was moved. | No se pudo iniciar la eliminación. No se movió ningún archivo. |
| 3509 | Delete was cancelled. The files stay where they are. | Se canceló la eliminación. Los archivos se quedan donde están. |
| 3510 | Delete was cancelled · {moved} moved · {left} not moved | Se canceló la eliminación · movidos: {moved} · sin mover: {left} |
| 3511 | Delete paused · {moved} moved · {left} left · Continue moves them | Eliminación en pausa · movidos: {moved} · pendientes: {left} · «Reanudar» los mueve |
| 3512 | Delete is still paused. No more files were moved. | La eliminación sigue en pausa. No se movieron más archivos. |
| 3513 | Delete is still paused. The files left could not be checked. Continue checks them again. | La eliminación sigue en pausa. No se pudieron comprobar los archivos que faltan. «Reanudar» vuelve a comprobarlos. |
| 3514 | Delete finished · {moved} moved · {failed} failed | Eliminación terminada · movidos: {moved} · con error: {failed} |
| 3515 | Stays in place. {reason} | Se queda en su sitio. {reason} |
| 3525 | A written change was undone. The file is as it was before. | Se deshizo un cambio escrito. El archivo está como antes. |
| 3712 | Remove the saved view {name}? | ¿Quitar la vista guardada {name}? |
| 3819 | BeatNeat can't read the audio of these files. Remove the ones you have another readable copy of. Activity can restore the batch from the recovery folder. When a backup copy decodes better, replace the file's audio from it instead. | BeatNeat no puede leer el audio de estos archivos. Quita aquellos de los que tengas otra copia legible. Actividad puede restaurar el lote desde la carpeta de recuperación. Si una copia de seguridad se decodifica mejor, usa su audio. |
| 3820 | End the replacement after the current file (it asks first); the files done so far stay replaced, and Undo puts them back. It can't pause part-way. | Tras confirmar, terminar la sustitución al acabar este archivo. Los archivos sustituidos se mantienen y Deshacer los restaura. No se puede pausar. |
| 3821 | Take the selected files' audio from the backup copies that decode better, under their own tags (asks first). | Tras confirmar, usar el audio de copias que se decodifiquen mejor y conservar las etiquetas de los archivos elegidos. |
| 3822 | Remove the selected files that have a readable copy (all of them when none is selected): recoverable, asks first. | Quitar archivos elegidos con copia legible (todos si no hay selección). Pide confirmación y permite restaurarlos. |
| 3823 | No selected file has a readable copy to keep instead. | Ningún archivo elegido tiene una copia legible para conservar. |
| 3824 | Select files whose backup decodes better (Check backups finds them). | Elige archivos con una copia que se decodifique mejor (Comprobar copias). |
| 3825 | {words} · the removal stays paused with {left} left | {words} · retirada en pausa, quedan {left} |
| 3826 |  · paused with {files} left; Continue checks them again and asks you to confirm them |  · en pausa, quedan {files}. Continuar comprueba de nuevo y pide confirmación |
| 3827 | Nothing can be removed:  | No se puede quitar nada:  |
| 3828 | Removal cancelled. No files changed. | Retirada cancelada. No se modificó ningún archivo. |
| 3829 | Removal cancelled · nothing changed | Retirada cancelada · sin cambios |
| 3933 | Check each file and its readable copy are exactly as they were in the preview. | Comprobar que cada archivo y su copia legible coincidan exactamente con la vista previa. |
| 3934 | Give each file's Plex rating, plays, collections and labels to its readable copy, and record it. | Pasar la valoración, las reproducciones, las colecciones y las etiquetas de Plex de cada archivo a su copia legible y registrar el cambio. |
| 3935 | Move each file to the Recycle Bin or the recovery folder (never deleted) and point its Plex playlist entries at its copy. | Mover cada archivo a la papelera o a la carpeta de recuperación (sin borrarlo) y dirigir sus entradas en las listas de Plex a su copia. |
| 3936 | Ask Plex to rescan the folders and check it no longer lists the removed files. | Pedir a Plex que vuelva a analizar las carpetas y comprobar que ya no muestre los archivos retirados. |
| 3937 | Undo in Activity brings the files back from the recovery folder and takes back what moved in Plex. Restore files in the Recycle Bin in Windows. | Deshacer en Actividad recupera los archivos de la carpeta de recuperación y revierte los cambios en Plex. Restaura los archivos de la papelera desde Windows. |
| 3938 | 1 · Each file's Plex playlist entries go to its readable copy, and {count} file gives its Plex rating, plays, collections and labels to its copy.<br>2 · Each file's Plex playlist entries go to its readable copy, and {count} files give their Plex ratings, plays, collections and labels to their copies.<br>1 000 000 · Each file's Plex playlist entries go to its readable copy, and {count} files give their Plex ratings, plays, collections and labels to their copies. | 1 · Cada archivo se sustituye por su copia legible en las listas de Plex. La copia de {count} archivo también recibe su valoración, reproducciones, colecciones y etiquetas de Plex.<br>2 · Cada archivo se sustituye por su copia legible en las listas de Plex. Las copias de {count} archivos también reciben las valoraciones, reproducciones, colecciones y etiquetas de Plex.<br>1 000 000 · Cada archivo se sustituye por su copia legible en las listas de Plex. Las copias de {count} de archivos también reciben las valoraciones, reproducciones, colecciones y etiquetas de Plex. |
| 3939 | Each file's Plex playlist entries go to its readable copy. | En las listas de reproducción de Plex, cada archivo se sustituye por su copia legible. |
| 3940 | This moves {destinations}.  | Se moverá lo siguiente: {destinations}.  |
| 3941 | Their readable copies keep their place in Plex playlists. Restore in Activity brings them back. | Las copias legibles mantienen su lugar en las listas de Plex. Restaurar en Actividad recupera los archivos. |

#### Duplicados

| N.º | Inglés | Borrador en español |
| ---: | --- | --- |
| 29 | Some companion files could not enter recovery. Check their paths above. | Algunos archivos asociados no se pudieron enviar a recuperación. Comprueba las rutas anteriores. |
| 30 | 1 · {n} copy was not removed (status {status}); they stay where they were.<br>2 · {n} copies were not removed (status {status}); they stay where they were.<br>1 000 000 · {n} copies were not removed (status {status}); they stay where they were. | 1 · No se quitó {n} copia y sigue en su sitio (estado: {status}).<br>2 · No se quitaron {n} copias y siguen en su sitio (estado: {status}).<br>1 000 000 · No se quitaron {n} copias y siguen en su sitio (estado: {status}). |
| 31 | These copies cannot be removed now: {reasons} | Ahora no se pueden quitar estas copias: {reasons} |
| 32 | Recovery settings changed. Choose Remove again. | Los ajustes de recuperación cambiaron. Vuelve a elegir «Retirar». |
| 33 | A copy changed during the byte check. Compare again before retrying. | Una copia cambió durante la comprobación de bytes. Vuelve a comparar antes de intentarlo de nuevo. |
| 34 | The removal stopped: {detail} | Se detuvo la eliminación: {detail} |
| 35 | These copies are kept or removed with their whole albums, so another copy cannot be chosen here. | Estas copias se conservan o se retiran con sus álbumes completos. Por eso aquí no puedes elegir otra copia. |
| 36 | Preview removal for this group on different albums. A separate confirmation applies. | Previsualiza la retirada de este grupo presente en distintos álbumes. Se requiere una confirmación aparte. |
| 37 | Review where the copies marked Remove will go and what the kept copy will receive before confirming the removal. | Antes de confirmar, revisa adónde irán las copias marcadas para retirar y qué recibirá la copia conservada. |
| 38 | Back up and verify the listed companion files before moving them. | Hacer una copia de seguridad de los archivos asociados indicados y verificarla antes de moverlos. |
| 39 | Move the listed audio files to the {trash}. | Mover los archivos de audio indicados a la {trash}. |
| 40 | Apply the listed Plex changes and record each transfer. | Aplicar los cambios de Plex indicados y registrar cada transferencia. |
| 41 | Copy the listed audio files to the recovery folder and verify them before removal. | Copiar los archivos de audio indicados en la carpeta de recuperación y verificarlos antes de quitarlos. |
| 42 | {size} could be freed. The removal moves {destinations}. Nothing is deleted permanently. | Puedes liberar {size}. Al quitar los archivos se moverán así: {destinations}. No se borra nada de forma permanente. |
| 43 | Undo takes back the carries where backups are available. | Deshacer revierte las transferencias para las que hay copias de seguridad. |
| 44 | Undo restores files from the recovery folder and takes back the carries where backups are available. | Deshacer restaura los archivos de la carpeta de recuperación y revierte las transferencias para las que hay copias de seguridad. |
| 45 | Restore audio copies moved to the {trash} from there. | Restaura las copias de audio enviadas a la {trash} desde allí. |
| 46 | Write the removed copies' reviewed tags and rating frames to the kept copy, backed up and verified first (only when there are any). | Si los hay, escribir las etiquetas revisadas y los marcos de valoración de las copias que quites en la que conservas, tras crear y verificar una copia de seguridad. |
| 47 | From your backup in {path}, with its older tags; tags researched after restore. It is not byte-identical to the removed copy. | De tu copia de seguridad en {path}, con sus etiquetas anteriores. Se investigarán después de restaurarla. Sus bytes difieren de los de la copia retirada. |
| 48 | End after the current swap and forget the swaps not started; it asks first. The swaps carried out stay carried out, and Activity shows how to bring their copies back. | Tras pedirte confirmación, termina después del intercambio actual y olvida los pendientes. Los intercambios realizados se mantienen. Actividad te indica cómo recuperar las copias. |
| 49 | No two copies have the same bytes (their tags or audio data differ). | No hay dos copias idénticas byte por byte. Las etiquetas o los datos de audio difieren. |
| 50 | {largest} of {copies} copies are byte-identical; the others differ in their bytes. | {largest} de {copies} copias son idénticas byte por byte. Las demás difieren. |
| 51 | Removing one group's copies is one confirmed step: it can't pause or be cancelled part-way, and Restore brings them back. | La retirada de las copias de un grupo es un único paso confirmado que no se puede pausar ni cancelar a medias. «Restaurar» las recupera. |
| 52 | Removing one group's copies is one confirmed step (each copy to the Recycle Bin or recovery, recorded): it can't hold part-way. | La retirada de las copias de un grupo es un solo paso confirmado que no se puede pausar a medias. Cada traslado a la Papelera de reciclaje o a la carpeta de recuperación queda registrado. |
| 53 | Check the affected playlists and restore the entries this repair changed. | Comprobar las listas afectadas y restaurar las entradas que cambió esta reparación. |
| 54 | Past duplicate removals compared again with today's ranking and proof. Each row is a swap that would bring a better copy or another recording back from the recovery folder, from a backup copy proven to be the removed file, or from your backup's original with its older tags (researched after restore). Review swaps before carrying them out. The swap repairs a copy with a repairable finding. Activity shows how to restore the copies a swap removed. | Se han vuelto a evaluar las retiradas anteriores con la clasificación y las pruebas actuales. Cada fila propone recuperar una copia mejor u otra grabación de la carpeta de recuperación, de una copia de seguridad idéntica verificada o del original de tu copia de seguridad con sus etiquetas anteriores. Estas se investigarán tras la restauración. Revisa los intercambios antes de realizarlos. Se corregirán los problemas reparables. En Actividad puedes ver cómo restaurar las copias retiradas. |
| 55 | When the copy you keep is not in a playlist yet, it takes the place of the removed one. When it is there already, only the entry of the removed copy goes. No song is in a playlist twice after that. Smart playlists and music files are not changed. Undo takes the added entries out and puts the old ones back, as long as Plex still has them. | Si la copia que conservas aún no está en una lista, ocupa el lugar de la copia retirada. Si ya está en ella, solo se quita la entrada de la copia retirada. Después, ninguna canción aparece dos veces en una lista. No se cambian las listas inteligentes ni los archivos de música. «Deshacer» quita las entradas añadidas y restaura las anteriores, siempre que Plex aún las tenga. |
| 56 | Point the entry at the retained copy, or remove it where the playlist holds that copy already. | Dirigir la entrada a la copia conservada o quitarla si la lista ya contiene esa copia. |
| 57 | The app could not verify where to move the copies. | No se pudo verificar el destino de las copias. |
| 58 | The app could not check space in the recovery folder. | No se pudo comprobar el espacio en la carpeta de recuperación. |
| 60 | The whole albums only partly overlap (not every track of one has a proven copy in the other); both are kept whole and nothing is removed from them. | Los álbumes completos solo coinciden en parte. No todas las pistas tienen una copia demostrada en el otro álbum. Se conservan ambos álbumes completos. |
| 61 | Another track of this whole album cannot be removed; an album is removed whole or not at all, so every copy in it is kept. | No se puede quitar otra pista del álbum. Como los álbumes solo se quitan completos, se conservan todas las copias. |
| 62 | The selection names only some files of whole albums the rule decides together; name every file of both albums so the losing album is removed whole, never in part. | La selección solo incluye parte de los álbumes que se evalúan juntos. Selecciona todos los archivos de ambos álbumes para quitar el álbum descartado completo. |
| 63 | The kept copy's metadata carry was not written; nothing was removed. | No se pudieron escribir los metadatos en la copia que conservas. No se quitó nada. |
| 64 | The removed copy's reviewed title names another version than the kept copy's tags; its metadata is not carried and the group is not removed. | El título revisado de la copia que vas a quitar indica una versión distinta de la de las etiquetas de la copia que conservas. No se transfieren los metadatos ni se quita el grupo. |
| 65 | The copy the rule keeps is a damaged source; nothing is removed. | La copia que conservaría la regla está dañada. No se quita nada. |
| 66 | A removed copy is in a static Plex playlist but the kept copy is outside the Plex folder mapping, so its entries could not follow it. | Una copia que vas a quitar está en una lista estática de Plex. La copia que conservas queda fuera de las carpetas asignadas a Plex y no puede recibir sus entradas. |
| 67 | The copy the rule keeps could not be read just now (its storage did not answer); compare again when it answers. Nothing is removed. | No se pudo leer la copia que conservaría la regla porque el almacenamiento no responde. Vuelve a comparar cuando responda. No se quita nada. |
| 68 | A removed copy is in a static Plex playlist and playlist carry is off in Settings; its entries would be lost. | Una copia que vas a quitar está en una lista estática de Plex. La transferencia de listas está desactivada en Ajustes y se perderían sus entradas. |
| 69 | The Plex playlists could not be read, so the removed copies' playlist entries cannot be recorded; try again when Plex answers. | No se pudieron leer las listas de Plex ni registrar las entradas de las copias que vas a quitar. Vuelve a intentarlo cuando Plex responda. |
| 70 | A copy to remove is the same file as the kept copy (another name for it: a link, a hard link, a folder junction, or a mapped drive and its network name); removing it would remove the kept copy, so nothing in the group is removed. | Una copia que vas a quitar es el mismo archivo que la que conservas, con otro nombre por un enlace, un enlace físico, una unión de carpetas o una unidad de red. Quitarla también quitaría la que conservas. No se quita nada del grupo. |
| 71 | The removed copies' user data was not carried to the retained copy; nothing was removed (what was applied was undone). | Los datos de usuario de las copias que ibas a quitar no se transfirieron a la que conservas. Se deshicieron los cambios aplicados y no se quitó nada. |
| 72 | A copy's rating and play-count frames could not be read, so they could not be carried. | No se pudieron leer ni transferir los marcos de valoración y número de reproducciones de una copia. |
| 73 | A removed copy has a Plex rating, plays or tags, but the retained copy that would receive them is not in Plex; synchronize it and preview again. | Una copia que vas a quitar tiene una valoración, reproducciones o etiquetas en Plex. La copia que las recibiría no está en Plex. Sincronízala y vuelve a ver la vista previa. |
| 74 | Plex did not answer, so the removed copies' ratings, plays and tags could not be recorded. Try again when Plex answers, or choose Carry what can be carried in Duplicate copies: user data to allow such removals and report what could not be carried. | Plex no respondió. No se pudieron registrar las valoraciones, reproducciones y etiquetas de las copias que vas a quitar. Vuelve a intentarlo cuando Plex responda o elige «Transferir lo que se pueda» en «Copias duplicadas: datos de usuario» para permitir la eliminación y ver qué no se pudo transferir. |
| 75 | The retained copy cannot be written with the removed copy's rating and play-count frames (see refusal&#95;detail). | No se pueden escribir los marcos de valoración y número de reproducciones de la copia que vas a quitar en la que conservas (consulta refusal&#95;detail). |
| 76 | Copy it back to its folder (never over a file that is there now) and verify it. | Volver a copiar el archivo en su carpeta, sin sobrescribir ningún archivo existente, y verificarlo. |
| 77 | Some copies could not be restored. Check Activity for details. | No se pudieron restaurar algunas copias. Consulta Actividad para más información. |
| 78 | 1 · {n} copy is in the {trash}. Restore those from there.<br>2 · {n} copies are in the {trash}. Restore those from there.<br>1 000 000 · {n} copies are in the {trash}. Restore those from there. | 1 · Hay {n} copia en la {trash}. Restáurala desde allí.<br>2 · Hay {n} copias en la {trash}. Restáuralas desde allí.<br>1 000 000 · Hay {n} copias en la {trash}. Restáuralas desde allí. |
| 79 | Restore verified copies from the recovery folder and reverse any changes to the kept copy where possible. Restore copies in the {trash} from there. | Recupera las copias verificadas de la carpeta de recuperación y revierte los cambios en la copia conservada cuando sea posible. Restaura las copias de la {trash} desde allí. |
| 80 | Undo any supported transfers of ratings, plays, tags and rating frames. | Deshacer las transferencias de valoraciones, reproducciones, etiquetas y marcos de valoración que se puedan revertir. |
| 81 | 1 · {n} copy comes back, {backups} of them copied from backup copies (the backup copies don't change)<br>2 · {n} copies come back, {backups} of them copied from backup copies (the backup copies don't change)<br>1 000 000 · {n} copies come back, {backups} of them copied from backup copies (the backup copies don't change) | 1 · Se recupera {n} copia, de una copia de seguridad: {backups} (las copias de seguridad no cambian)<br>2 · Se recuperan {n} copias, de copias de seguridad: {backups} (las copias de seguridad no cambian)<br>1 000 000 · Se recuperan {n} copias, de copias de seguridad: {backups} (las copias de seguridad no cambian) |
| 82 | Fingerprint the restored copies, then remove the copies they replace through the normal duplicate removal checks for proof, whole albums, carries and Plex. | Calcular las huellas de las copias restauradas y quitar las sustituidas tras las comprobaciones habituales de pruebas, álbumes completos, transferencias y Plex. |
| 83 | Repair a restored copy's repairable finding (the existing repairs). | Corregir los problemas reparables de una copia restaurada con las reparaciones disponibles. |
| 84 | Playlist entries, Plex user data and reviewed tags follow the kept copy. | Las entradas de listas, los datos de usuario de Plex y las etiquetas revisadas pasan a la copia que conservas. |
| 85 | 1 · {n} copy leaves the Library<br>2 · {n} copies leave the Library<br>1 000 000 · {n} copies leave the Library | 1 · {n} copia sale de la biblioteca<br>2 · {n} copias salen de la biblioteca<br>1 000 000 · {n} copias salen de la biblioteca |
| 86 | 1 · {n} copy moves to the recovery folder<br>2 · {n} copies move to the recovery folder<br>1 000 000 · {n} copies move to the recovery folder | 1 · {n} copia se mueve a la carpeta de recuperación<br>2 · {n} copias se mueven a la carpeta de recuperación<br>1 000 000 · {n} copias se mueven a la carpeta de recuperación |
| 87 | 1 · {n} copy is your backup's original, not byte-identical to the removed copy: restored with its older tags, no tag is written or carried onto it, and its tags are researched after restore.<br>2 · {n} copies are your backup's original, not byte-identical to the removed copy: restored with its older tags, no tag is written or carried onto it, and its tags are researched after restore.<br>1 000 000 · {n} copies are your backup's original, not byte-identical to the removed copy: restored with its older tags, no tag is written or carried onto it, and its tags are researched after restore. | 1 · {n} copia es el original de tu copia de seguridad. Sus bytes difieren de los de la copia retirada. Vuelve con sus etiquetas anteriores, sin escribir ni transferir etiquetas. Tras restaurarla se investigan sus etiquetas.<br>2 · {n} copias son originales de tu copia de seguridad. Sus bytes difieren de los de las copias retiradas. Vuelven con sus etiquetas anteriores, sin escribir ni transferir etiquetas. Tras restaurarlas se investigan sus etiquetas.<br>1 000 000 · {n} copias son originales de tu copia de seguridad. Sus bytes difieren de los de las copias retiradas. Vuelven con sus etiquetas anteriores, sin escribir ni transferir etiquetas. Tras restaurarlas se investigan sus etiquetas. |
| 88 | 1 · {n} restored copy is repaired<br>2 · {n} restored copies are repaired<br>1 000 000 · {n} restored copies are repaired | 1 · se repara {n} copia restaurada<br>2 · se reparan {n} copias restauradas<br>1 000 000 · se reparan {n} copias restauradas |
| 89 | 1 · {n} copy comes back from the recovery folder<br>2 · {n} copies come back from the recovery folder<br>1 000 000 · {n} copies come back from the recovery folder | 1 · {n} copia vuelve de la carpeta de recuperación<br>2 · {n} copias vuelven de la carpeta de recuperación<br>1 000 000 · {n} copias vuelven de la carpeta de recuperación |
| 90 | The copies the swap restored from the recovery folder stay in the Library; Undo moves the copies it copied from backup copies to the recovery folder. | Las copias restauradas desde la carpeta de recuperación siguen en la biblioteca. Deshacer mueve las copias procedentes de copias de seguridad a la carpeta de recuperación. |
| 91 | Restore each better copy from the recovery folder, or copy it from your backup, and check that it is the same file. | Restaurar cada copia mejor desde la carpeta de recuperación, o copiarla de tu copia de seguridad, y comprobar que es el mismo archivo. |
| 92 | Choose the recovery folder for local removals before confirming a swap. | Antes de confirmar un intercambio, elige la carpeta de recuperación para las retiradas locales. |
| 1567 | No retention-expired backups · retention preserves current Undo evidence · Clear All can retire {count} terminal directories ({files} files · {size}); {protected} recovery/unknown directories remain protected{totals}{note} | No hay copias caducadas · Se conservan los datos necesarios para deshacer cambios. «Borrar todo» puede retirar {count} carpetas de operaciones terminadas ({files} archivos · {size}). Carpetas de recuperación o desconocidas que siguen protegidas: {protected}{totals}{note} |
| 1568 | Clear all backups paused · {scope} · {left} transactions left; Continue checks them again and asks you to confirm them | Borrado de todas las copias en pausa · {scope} · Operaciones pendientes: {left}. Al reanudar, BeatNeat las vuelve a comprobar y te pide que las confirmes. |
| 1569 | Clear all backups paused while previewing · {scope}; Continue checks the folders left | Borrado de todas las copias en pausa durante la vista previa · {scope}. Al reanudar, BeatNeat comprueba las carpetas restantes. |
| 1570 | No retention-expired backups · current Undo and recovery evidence remains protected | No hay copias caducadas · Los datos necesarios para deshacer cambios y recuperar archivos siguen protegidos. |
| 1571 | Also the Undo backups of older changes | También las copias para deshacer cambios antiguos |
| 1572 | Every finished change older than the chosen age loses its backup: those changes can no longer be undone. | Cada cambio completado hace más tiempo del que indicas pierde su copia de seguridad. Ya no podrás deshacer esos cambios. |
| 1573 | Only backups Undo no longer needs · Recommended | Solo las copias que Deshacer ya no necesita · Recomendado |
| 1574 | Changes that failed, were rolled back or were already undone. Every change you can still undo keeps its backup. | Cambios que fallaron, se revirtieron o ya se deshicieron. Cada cambio que aún puedes deshacer conserva su copia de seguridad. |
| 1575 | 3. Restart BeatNeat with no other BeatNeat process running: the start writes and checks the copy and swaps it in; the current file is kept beside it. | 3. Reinicia BeatNeat sin ningún otro proceso de BeatNeat en ejecución. Al arrancar, BeatNeat escribe la copia, la comprueba y la pone en su sitio. El archivo actual se conserva junto a ella. |
| 3120 | The copy the rule keeps wins only by its higher bit depth or sample rate, and nothing measured shows that the extra detail is real. Choose Analyse the audio, or choose the copy to keep. | La copia que conservaría la regla solo gana por su mayor profundidad de bits o frecuencia de muestreo, y nada de lo medido demuestra que el detalle adicional sea real. Elige «Analizar audio» o elige la copia que quieres conservar. |
| 3212 | The rule would keep a lossy copy and remove a lossless one. Nothing is removed until you choose the copy to keep. | La regla conservaría una copia con pérdida y quitaría una sin pérdida. No se quita nada hasta que elijas la copia que quieres conservar. |
| 3213 | Nothing shows for certain which copy is better: the one the rule keeps may come from a file of lower quality, such as an MP3, or the recording itself has no higher frequencies. Nothing is removed until you choose the copy to keep. | Nada demuestra con certeza qué copia es mejor: es posible que la que conserva la regla proceda de un archivo de menor calidad, como un MP3, o que la propia grabación no tenga frecuencias más altas. No se quita nada hasta que elijas la copia que quieres conservar. |
| 3289 | The copy that would stay has more damage. Choose which copy to keep before removing any. | La copia que se conservaría tiene más daños. Elige qué copia conservar antes de quitar ninguna. |
| 3290 | The sound of one or more copies has not been measured. Choose Analyse the audio before removing any copies. | No se ha medido el sonido de una o varias copias. Elige «Analizar audio» antes de quitar ninguna copia. |
| 3291 | BeatNeat repairs a small fault in this file when it removes the others. The sound stays the same. | BeatNeat repara un pequeño fallo de este archivo al retirar las demás copias. El sonido no cambia. |
| 3292 | You cleared “Remove this copy”, so it stays. | Desmarcaste «Retirar esta copia», así que se queda. |
| 3528 | Moves files where you can get them back | Mueve los archivos a un lugar del que puedes recuperarlos |

#### Actividad

| N.º | Inglés | Borrador en español |
| ---: | --- | --- |
| 115 | Undo the tag change first, then the repair Apply ran before it, each through its own Undo, so the file is exactly as it was before Apply. The row's own Undo undoes the tag change alone and keeps the repair. A confirmation follows. | Deshacer por separado el cambio de etiquetas y después la reparación que hizo Aplicar antes del cambio. El archivo quedará exactamente como estaba antes de aplicar. El botón Deshacer de la fila solo revierte las etiquetas y mantiene la reparación. Se pedirá confirmación. |
| 116 | Put this song's original back from the backup folder. The other songs stay trimmed. A confirmation follows. | Restaurar el original de esta canción desde la carpeta de copias de seguridad. Las demás canciones siguen recortadas. Se pedirá confirmación. |
| 117 | Put back every file this Bulk Apply wrote and kept, newest first, each from its verified backup. A file changed since, or without a backup, is left as it is and listed. A confirmation follows. | Restaurar todos los archivos escritos y conservados al aplicar este lote, del más reciente al más antiguo, desde sus copias verificadas. Los archivos modificados después o sin copia se enumeran y quedan como están. Se pedirá confirmación. |
| 118 | Undo the repairs too? | ¿Deshacer también las reparaciones? |
| 119 | 1 · Put back the {n} file Review wrote, newest first, each from its verified backup and at its old place.<br>2 · Put back the {n} files Review wrote, newest first, each from its verified backup and at its old place.<br>1 000 000 · Put back the {n} files Review wrote, newest first, each from its verified backup and at its old place. | 1 · Restaurar {n} archivo escrito en Revisión desde su copia verificada en su ubicación original.<br>2 · Restaurar los {n} archivos escritos en Revisión desde sus copias verificadas en su ubicación original, del más reciente al más antiguo.<br>1 000 000 · Restaurar los {n} archivos escritos en Revisión desde sus copias verificadas en su ubicación original, del más reciente al más antiguo. |
| 120 | 1 · Put back the {n} file Review wrote, newest first, each from its verified backup and at its old place, and undo the repairs Apply ran before its tags.<br>2 · Put back the {n} files Review wrote, newest first, each from its verified backup and at its old place, and undo the repairs Apply ran before their tags.<br>1 000 000 · Put back the {n} files Review wrote, newest first, each from its verified backup and at its old place, and undo the repairs Apply ran before their tags. | 1 · Restaurar {n} archivo escrito en Revisión desde su copia verificada en su ubicación original. Deshacer las reparaciones realizadas antes de escribir las etiquetas.<br>2 · Restaurar los {n} archivos escritos en Revisión desde sus copias verificadas en su ubicación original, del más reciente al más antiguo. Deshacer las reparaciones realizadas antes de escribir las etiquetas.<br>1 000 000 · Restaurar los {n} archivos escritos en Revisión desde sus copias verificadas en su ubicación original, del más reciente al más antiguo. Deshacer las reparaciones realizadas antes de escribir las etiquetas. |
| 121 | Leave a file that changed since, or has no backup, as it is, and list it. | Dejar tal como están los archivos modificados después o sin copia y mostrarlos en una lista. |
| 122 | Restore it from its verified backup through its own Undo, newest first, then undo its repairs, newest first. | Deshacer cada cambio para restaurar el archivo desde su copia verificada, del más reciente al más antiguo. Después, deshacer sus reparaciones, de la más reciente a la más antigua. |
| 123 | 1 · Put back the {n} file this Bulk Apply wrote and kept, newest first, each from its verified backup and at its old place.<br>2 · Put back the {n} files this Bulk Apply wrote and kept, newest first, each from its verified backup and at its old place.<br>1 000 000 · Put back the {n} files this Bulk Apply wrote and kept, newest first, each from its verified backup and at its old place. | 1 · Restaurar {n} archivo escrito y conservado al aplicar este lote desde su copia verificada en su ubicación original.<br>2 · Restaurar los {n} archivos escritos y conservados al aplicar este lote desde sus copias verificadas en su ubicación original, del más reciente al más antiguo.<br>1 000 000 · Restaurar los {n} archivos escritos y conservados al aplicar este lote desde sus copias verificadas en su ubicación original, del más reciente al más antiguo. |
| 124 | 1 · Put back the {n} file this Bulk Apply wrote and kept, newest first, each from its verified backup and at its old place, and undo the repairs Apply ran before its tags.<br>2 · Put back the {n} files this Bulk Apply wrote and kept, newest first, each from its verified backup and at its old place, and undo the repairs Apply ran before their tags.<br>1 000 000 · Put back the {n} files this Bulk Apply wrote and kept, newest first, each from its verified backup and at its old place, and undo the repairs Apply ran before their tags. | 1 · Restaurar {n} archivo escrito y conservado al aplicar este lote desde su copia verificada en su ubicación original. Deshacer las reparaciones realizadas antes de escribir las etiquetas.<br>2 · Restaurar los {n} archivos escritos y conservados al aplicar este lote desde sus copias verificadas en su ubicación original, del más reciente al más antiguo. Deshacer las reparaciones realizadas antes de escribir las etiquetas.<br>1 000 000 · Restaurar los {n} archivos escritos y conservados al aplicar este lote desde sus copias verificadas en su ubicación original, del más reciente al más antiguo. Deshacer las reparaciones realizadas antes de escribir las etiquetas. |
| 125 | Save any displaced file in recovery. Restore the previous file or its absence. | Guardar cualquier archivo desplazado en la carpeta de recuperación. Restaurar el archivo anterior o volver al estado en el que no existía. |
| 126 | Restore the folder as it was just before you settled this change. | Restaurar la carpeta tal como estaba justo antes de que resolvieras este cambio. |
| 127 | Undo this choice? | ¿Deshacer esta elección? |
| 128 | End after the current file and forget the files left; it asks first. The files put back so far stay put back, and the files left keep their changes, each with its own Undo. | Tras pedir confirmación, terminar después del archivo actual y olvidar la lista de pendientes. Los archivos restaurados se quedan así. Los demás conservan sus cambios, que puedes deshacer por separado. |
| 129 | {reason} Files already written stay written. Check Activity for available Undo actions. | {reason} Se conservan los cambios guardados. Consulta Actividad para ver qué cambios puedes deshacer. |
| 130 | Check each file is still the one its Apply left; a changed or missing file is left as it is and its cover stays saved. | Comprobar que cada archivo sigue tal como quedó al aplicar los cambios. Si falta o se modificó, se dejará como está y la carátula seguirá guardada. |
| 131 | 1 · Embed the cover chosen in Review in {n} file whose approved tags were already applied.<br>2 · Embed the cover chosen in Review in {n} files whose approved tags were already applied.<br>1 000 000 · Embed the cover chosen in Review in {n} files whose approved tags were already applied. | 1 · Incrustar la carátula elegida en Revisión en {n} archivo al que ya se aplicaron las etiquetas aprobadas.<br>2 · Incrustar la carátula elegida en Revisión en {n} archivos a los que ya se aplicaron las etiquetas aprobadas.<br>1 000 000 · Incrustar la carátula elegida en Revisión en {n} archivos a los que ya se aplicaron las etiquetas aprobadas. |
| 132 | The old picture is not kept. These cover writes cannot be undone. | No se conserva la imagen anterior. No podrás deshacer estas escrituras de carátulas. |
| 133 | Could not confirm which covers were written. Check Activity. | No se pudo confirmar qué carátulas se escribieron. Consulta Actividad. |
| 134 | Confirm the listed files to embed each waiting cover. BeatNeat backs up and verifies each file. Undo needs the backup, which BeatNeat keeps by default. | Confirma los archivos de la lista para incrustar las carátulas pendientes. BeatNeat crea una copia de seguridad de cada archivo y lo verifica. Para deshacer el cambio necesitas la copia, que BeatNeat conserva de forma predeterminada. |
| 135 | The changed file goes to the recovery folder and the original is in its place again with its tags, as before the conversion. Activity keeps both the change and its Undo. | El archivo modificado va a la carpeta de recuperación y el original vuelve a su sitio con sus etiquetas, como antes de la conversión. Actividad conserva el cambio y la operación de deshacerlo. |
| 136 | The changed file goes to the recovery folder and the original is in its place again with its tags, as before the leveling. Activity keeps both the change and its Undo. | El archivo modificado va a la carpeta de recuperación y el original vuelve a su sitio con sus etiquetas, como antes de nivelar el volumen. Actividad conserva el cambio y la operación de deshacerlo. |
| 137 | Move the changed file to the recovery folder and put back an original it replaced, verified. | Mover el archivo modificado a la carpeta de recuperación y restaurar y verificar el original que sustituyó, si lo hubo. |
| 138 | Restore the original audio bytes recorded for this repair. | Restaurar los bytes de audio originales registrados para esta reparación. |
| 139 | None of the songs left has a backup to go back to. | Ninguna de las canciones que quedan tiene una copia de seguridad a la que volver. |
| 140 | The album cover Undo could not be verified. Check Activity. | No se pudo verificar la reversión del cambio de carátula del álbum. Consulta Actividad. |
| 141 | Undo did not finish · check Activity | Restauración incompleta · consulta Actividad |
| 142 | BeatNeat can't tell whether the Undo worked. Look in Activity. | BeatNeat no puede saber si el cambio se deshizo. Consulta Actividad. |
| 143 | The file was not restored. | No se restauró el archivo. |
| 144 | The folder change could not be verified. Check Activity. | No se pudo verificar el cambio en la carpeta. Consulta Actividad. |
| 145 | Could not confirm the folder choice · check Activity | No se pudo confirmar la elección de carpeta · consulta Actividad |
| 146 | Undo did not finish · nothing more was changed | Restauración incompleta · no se cambió nada más |
| 147 | {outcome} Left as they are: {files}. | {outcome} Archivos sin cambios: {files}. |
| 148 | 1 · {outcome} Left as they are: {files}; and {n} more.<br>2 · {outcome} Left as they are: {files}; and {n} more.<br>1 000 000 · {outcome} Left as they are: {files}; and {n} more. | 1 · {outcome} Archivos sin cambios: {files} y {n} más.<br>2 · {outcome} Archivos sin cambios: {files} y {n} más.<br>1 000 000 · {outcome} Archivos sin cambios: {files} y {n} más. |
| 149 | Its cleanup is waiting: the file could not be read to check it, so both copies of the original are kept. | La limpieza está pendiente. No se pudo leer el archivo para verificarlo, por lo que se conservan ambas copias del original. |
| 150 | The tag change was undone, but a repair could not be: {problems} Undo it from its own row in Activity. | Se deshizo el cambio de etiquetas, pero no se pudo deshacer una reparación. {problems} Deshazla desde su propia fila en Actividad. |
| 151 | The repair Undo is incomplete. Check Activity for its result. | La reversión de la reparación está incompleta. Consulta el resultado en Actividad. |
| 152 | Tags undone · a repair is still in place | Etiquetas restauradas · se mantiene una reparación |
| 153 | The sidecar Undo did not verify. | No se pudo verificar la restauración del archivo complementario. |
| 154 | Some files were not put back | Algunos archivos no se restauraron |
| 155 | Undo did not finish · Activity names the songs | Restauración incompleta · Actividad indica las canciones |
| 156 | That change can no longer be undone from here | Ya no se puede deshacer ese cambio desde aquí |
| 157 | Move it to the recovery folder and restore any picture it replaced. | Mover la imagen a la carpeta de recuperación y restaurar la que sustituyó, si la había. |
| 158 | The saved pictures could not be checked. Look in Activity. | No se pudieron comprobar las imágenes guardadas. Consulta Actividad. |
| 159 | 1 · Move {n} picture to the recovery folder. Leave all other files in place.<br>2 · Move {n} pictures to the recovery folder. Leave all other files in place.<br>1 000 000 · Move {n} pictures to the recovery folder. Leave all other files in place. | 1 · Mover {n} imagen a la carpeta de recuperación. Dejar los demás archivos en su sitio.<br>2 · Mover {n} imágenes a la carpeta de recuperación. Dejar los demás archivos en su sitio.<br>1 000 000 · Mover {n} de imágenes a la carpeta de recuperación. Dejar los demás archivos en su sitio. |
| 160 | Verify a recovery copy before removing each matching picture. | Verificar una copia de recuperación antes de quitar cada imagen coincidente. |
| 161 | 1 · {n} interrupted change needs a check: {names}.<br>2 · {n} interrupted changes need a check: {names}.<br>1 000 000 · {n} interrupted changes need a check: {names}. | 1 · Hay que comprobar {n} cambio interrumpido: {names}.<br>2 · Hay que comprobar {n} cambios interrumpidos: {names}.<br>1 000 000 · Hay que comprobar {n} cambios interrumpidos: {names}. |
| 162 | 1 · BeatNeat couldn't prove whether it took effect<br>2 · BeatNeat couldn't prove whether they took effect<br>1 000 000 · BeatNeat couldn't prove whether they took effect | 1 · BeatNeat no pudo comprobar si se realizó el cambio<br>2 · BeatNeat no pudo comprobar si se realizaron los cambios<br>1 000 000 · BeatNeat no pudo comprobar si se realizaron los cambios |
| 163 | 1 · BeatNeat couldn't prove whether {n} of them took effect<br>2 · BeatNeat couldn't prove whether {n} of them took effect<br>1 000 000 · BeatNeat couldn't prove whether {n} of them took effect | 1 · BeatNeat no pudo comprobar si se realizó {n} de ellos<br>2 · BeatNeat no pudo comprobar si se realizaron {n} de ellos<br>1 000 000 · BeatNeat no pudo comprobar si se realizaron {n} de ellos |
| 164 | 1 · {n} is written but not yet recorded in the library<br>2 · {n} are written but not yet recorded in the library<br>1 000 000 · {n} are written but not yet recorded in the library | 1 · Se escribió {n} cambio, pero aún no figura en la biblioteca<br>2 · Se escribieron {n} cambios, pero aún no figuran en la biblioteca<br>1 000 000 · Se escribieron {n} cambios, pero aún no figuran en la biblioteca |
| 165 | These files stay in the Windows Recycle Bin, including items removed before the recovery folder became the default. Right-click a file in the Recycle Bin and choose Restore to put it back. | Estos archivos siguen en la Papelera de reciclaje de Windows, incluidos los que se quitaron antes de que la carpeta de recuperación fuera la opción predeterminada. Para recuperar uno, haz clic con el botón derecho sobre él en la Papelera de reciclaje y elige Restaurar. |
| 166 | Move the repaired file to the recovery folder and copy the original back, verified. | Mover el archivo reparado a la carpeta de recuperación y copiar y verificar el original en su sitio. |
| 167 | The original file comes back from the recovery folder, byte for byte; the repaired file goes there in its place. Activity keeps both the repair and its Undo. | El archivo original vuelve de la carpeta de recuperación, byte a byte, y el archivo reparado ocupa su lugar allí. Actividad conserva la reparación y la operación de deshacerla. |
| 168 | This list shows what still needs attention now, not every earlier warning. Some files may be written already, and only Library or Review still shows the old state. Nothing here writes a music file. | Esta lista muestra lo que aún requiere atención ahora, no todos los avisos anteriores. Es posible que algunos archivos ya estén escritos y que solo Biblioteca o Revisión muestren aún el estado anterior. Nada de lo que hay aquí escribe un archivo de música. |
| 169 | The selected files need a new decision in Review. Activity never writes them again by itself. | Los archivos seleccionados necesitan una nueva decisión en Revisión. Actividad nunca vuelve a escribir en ellos por su cuenta. |
| 170 | The comparison does not match this change. Check the file in Activity again. | La comparación no corresponde a este cambio. Vuelve a comprobar el archivo en Actividad. |
| 171 | Keeping the folder as shown closes this change. It leaves the files alone. | Conservar la carpeta tal como se muestra cierra este cambio sin modificar los archivos. |
| 172 | What should be in the folder? | ¿Qué debe haber en la carpeta? |
| 173 | Choosing the earlier state moves the current file to {folder}. You can undo this in Activity. | Si eliges el estado anterior, el archivo actual se moverá a {folder}. Puedes deshacerlo en Actividad. |
| 174 | Keep the written bytes and restore the verified original when there was one. | Conservar los bytes escritos y restaurar el original verificado, si lo había. |
| 175 | Move the written sidecar to recovery. If it replaced a sidecar, put the original back. | Mover el archivo complementario escrito a la carpeta de recuperación. Si sustituyó a otro archivo complementario, restaurar el original. |
| 176 | A repair that cannot be undone stays in place and is named; its own row in Activity offers its Undo. | Si no se puede deshacer una reparación, se conserva y se indica cuál es. Su propia fila en Actividad ofrece la opción de deshacerla. |
| 177 | Restore the tags, original path and any linked files or cover changed by this Apply. | Restaurar las etiquetas, la ruta original y los archivos vinculados o la carátula modificados al aplicar este cambio. |
| 178 | Restore one song from its verified backup. The other songs in this group stay as they are. | Restaurar una canción desde su copia verificada. Las demás canciones del grupo se quedan como están. |
| 179 | Undo the Review change for this song? | ¿Deshacer el cambio de Revisión en esta canción? |
| 180 | Undo the tag change, then the repair Apply ran before it, so the file is exactly as it was before Apply. | Deshacer el cambio de etiquetas y después la reparación previa para que el archivo quede exactamente como estaba antes de aplicar los cambios. |
| 181 | Album Undo needs every verified backup. The copies can be cleared under the {days}-day retention setting after this date. | Para deshacer un álbum se necesitan todas las copias verificadas. Tras esta fecha se pueden borrar según el plazo de conservación de {days} días. |
| 182 | 1 · {n} could not be put back.<br>2 · {n} could not be put back.<br>1 000 000 · {n} could not be put back. | 1 · No se pudo restaurar {n} canción.<br>2 · No se pudieron restaurar {n} canciones.<br>1 000 000 · No se pudieron restaurar {n} canciones. |
| 183 | 1 · {n} could not be put back: {reason}.<br>2 · {n} could not be put back: {reason}.<br>1 000 000 · {n} could not be put back: {reason}. | 1 · No se pudo restaurar {n} canción: {reason}.<br>2 · No se pudieron restaurar {n} canciones: {reason}.<br>1 000 000 · No se pudieron restaurar {n} canciones: {reason}. |
| 184 | Save the trimmed file in the backup folder and put the original back, verified. | Guardar el archivo recortado en la carpeta de copias de seguridad y restaurar y verificar el original. |
| 185 | 1 · The original file of {n} song comes back from the backup folder, byte for byte, and the trimmed file goes there. A song that changed after the trim is left as it is and named.<br>2 · The original files of {n} songs come back from the backup folder, byte for byte, and the trimmed files go there. A song that changed after the trim is left as it is and named.<br>1 000 000 · The original files of {n} songs come back from the backup folder, byte for byte, and the trimmed files go there. A song that changed after the trim is left as it is and named. | 1 · Se restaura el archivo original de {n} canción desde la carpeta de copias de seguridad, byte a byte. El archivo recortado pasa a esa carpeta. Si una canción se modificó después del recorte, se deja como está y se indica cuál es.<br>2 · Se restauran los archivos originales de {n} canciones desde la carpeta de copias de seguridad, byte a byte. Los archivos recortados pasan a esa carpeta. Si una canción se modificó después del recorte, se deja como está y se indica cuál es.<br>1 000 000 · Se restauran los archivos originales de {n} canciones desde la carpeta de copias de seguridad, byte a byte. Los archivos recortados pasan a esa carpeta. Si una canción se modificó después del recorte, se deja como está y se indica cuál es. |
| 186 | 1 · The {n} file this change wrote goes back to its verified backup: tags and paths as they were before it. Activity keeps both the change and its Undo.<br>2 · The {n} files this change wrote go back to their verified backups: tags and paths as they were before it. Activity keeps both the change and its Undo.<br>1 000 000 · The {n} files this change wrote go back to their verified backups: tags and paths as they were before it. Activity keeps both the change and its Undo. | 1 · Se restaurará {n} archivo modificado desde su copia verificada con las etiquetas y rutas anteriores. Actividad conserva el cambio y su reversión.<br>2 · Se restaurarán los {n} archivos modificados desde sus copias verificadas con las etiquetas y rutas anteriores. Actividad conserva el cambio y su reversión.<br>1 000 000 · Se restaurarán los {n} archivos modificados desde sus copias verificadas con las etiquetas y rutas anteriores. Actividad conserva el cambio y su reversión. |
| 2034 | BeatNeat could not verify an interrupted lyrics copy. | BeatNeat no ha podido verificar una copia de letra interrumpida. |
| 2035 | Keep this file and close the entry | Conservar este archivo y cerrar la entrada |
| 2036 | Leave the song, lyrics file and any backup as they are. Close only this entry. | La canción, el archivo de letra y la copia de seguridad se mantienen intactos. Solo se cierra esta entrada. |
| 2037 | You cannot reopen this entry or undo this copy. | No podrás volver a abrir esta entrada ni deshacer esta copia. |
| 3286 | The result of the Undo is not known | No se sabe si el cambio se deshizo |
| 3526 | Check every file before you confirm. This closes the recovery entry and records your decision in Activity. BeatNeat will leave every file where it is. | Comprueba todos los archivos antes de confirmar. Esto cierra la entrada de recuperación y registra tu decisión en Actividad. BeatNeat dejará todos los archivos donde están. |
| 3527 | Decision recorded in Activity. No files changed. | Decisión registrada en Actividad. No ha cambiado ningún archivo. |
| 3633 | When an Apply, a cover write or an Undo was interrupted before it published anything, startup recovery moved its own incomplete copy into the backup folder's interrupted-stage folder and kept it. The file the operation started from was unchanged, so these copies are no longer needed. Nothing is removed until you confirm the preview. | Si se interrumpió Aplicar, la escritura de una carátula o Deshacer antes de cambiar nada, la recuperación guardó la copia incompleta en interrupted-stage dentro de las copias de seguridad. El original no cambió. Ya no se necesitan estas copias. No se quitará nada sin confirmar la vista previa. |
| 3634 | Clears the copies of {folders}: {files}, {size}. | Quita las copias de {folders}: {files}, {size}. |
| 3635 | 1 · {folders} kept: its operation still needs recovery attention or is still open.<br>2 · {folders} kept: their operation still needs recovery attention or is still open.<br>1 000 000 · {folders} kept: their operation still needs recovery attention or is still open. | 1 · Se conserva {folders}: operación abierta o pendiente de recuperación.<br>2 · Se conservan {folders}: operación abierta o pendiente de recuperación.<br>1 000 000 · Se conservan {folders}: operación abierta o pendiente de recuperación. |
| 3636 | They go to the Windows Recycle Bin, where you can restore them until it is emptied. | Van a la papelera de Windows y se pueden restaurar hasta que se vacíe. |
| 3637 | Clear {folders} of interrupted-stage copies? | ¿Quitar copias interrumpidas de {folders}? |
| 3638 | Moves copies to the Recycle Bin | Mueve copias a la papelera |
| 3639 | The incomplete copies of {folders} ({files}, {size}) go to the Windows Recycle Bin. | Las copias incompletas de {folders} ({files}, {size}) van a la papelera de Windows. |
| 3640 | In the Windows Recycle Bin | En la papelera de Windows |
| 3641 | the copies of operations that still need recovery | las copias de operaciones pendientes de recuperación |
| 3642 | Check every planned file is exactly as it was in the preview; stop and remove nothing if one changed. | Comparar cada archivo con la vista previa. Si algo cambió, detenerse sin quitar nada. |
| 3643 | Move each planned folder to the Windows Recycle Bin. | Mover cada carpeta prevista a la papelera de Windows. |
| 3644 | Record the cleanup in Activity. | Registrar la limpieza en Actividad. |
| 3645 | Restore them from the Windows Recycle Bin until it is emptied. | Restaurar desde la papelera de Windows antes de vaciarla. |
| 3646 | Preview what would be cleared first. | Revisa primero lo que se quitaría. |
| 3647 | Review what goes, then clear the copies. | Revisa lo que se quitará y quita las copias. |
| 3648 | Cleanup cancelled. The folders already cleared stay in the Recycle Bin. | Limpieza cancelada. Las carpetas retiradas quedan en la papelera. |
| 3657 | Decide the files again in Review instead; a fresh decision is needed before any write. | Vuelve a decidir sobre los archivos en Revisión. Hace falta una decisión nueva antes de escribir. |
| 3658 | BeatNeat can prove what happened to this entry: record it. No file is changed. | BeatNeat puede demostrar qué pasó. Regístralo sin cambiar archivos. |
| 3659 | Record that you checked these files and they are as you expect. Only the journal changes; Undo puts the entry back. | Registra que comprobaste los archivos y están como esperabas. Solo cambia el diario. Deshacer restaura la entrada. |
| 3660 | Put this entry back in the recovery list. No file changes. | Devolver la entrada a la lista de recuperación sin cambiar archivos. |
| 3661 | This entry cannot be settled from its records. | Los registros no bastan para resolver esta entrada. |
| 3662 | Check this entry before marking it resolved. | Comprueba esta entrada antes de marcarla como resuelta. |
| 3663 | This entry has no recovery decision to undo. | No hay decisión que deshacer para esta entrada. |
| 3664 | Marked as resolved. Undo puts it back in the recovery list. | Marcada como resuelta. Deshacer la devuelve a la lista de recuperación. |
| 3665 | If these files are as you expect, mark the entry as resolved. No file changes. | Si los archivos están como esperabas, marca la entrada como resuelta. No se cambia ningún archivo. |
| 3670 | Full file backup (the default) keeps the originals for Undo. Remove older backups to free space in the recovery folder. Library files are never touched, and nothing is removed until you confirm the preview. | La copia completa predeterminada conserva los originales para Deshacer. Quita copias antiguas para liberar espacio en la carpeta de recuperación. Los archivos de la biblioteca no cambian. No se quita nada hasta confirmar la vista previa. |
| 3671 | On a network share the Windows Recycle Bin cannot take them, so they are removed from the recovery folder. The NAS may keep them in its own recycle bin until it is emptied, so the space may not come back until then. | En una ubicación de red, la papelera de Windows no puede recibirlos. Se quitan de la carpeta de recuperación. El NAS puede conservarlos en su papelera y el espacio podría no liberarse hasta vaciarla. |
| 3672 | They go to the Windows Recycle Bin, where you can restore them until it is emptied. | Van a la papelera de Windows y se pueden restaurar hasta que se vacíe. |
| 3673 | On a network share the Windows Recycle Bin cannot take them, so they are removed from the recovery folder. This share has a recycle bin folder ({folder}): while the NAS recycle bin is on, it keeps them until it is emptied, so the space may not come back until then. | En la red no se puede usar la papelera de Windows. Se quitan de la carpeta de recuperación. Si la papelera del NAS ({folder}) está activa, los conserva y puede que no recuperes espacio hasta vaciarla. |
| 3674 | They are removed from the recovery folder. | Se quitan de la carpeta de recuperación. |
| 3675 | Nothing to remove: no change older than {days} (before {cutoff}) has a backup this choice removes. | Nada que quitar: no hay copias que coincidan para cambios de hace más de {days} (antes del {cutoff}). |
| 3676 | Removes the backups of {changes} older than {days} (before {cutoff}): {files}, {size}. | Quita las copias de {changes} de hace más de {days} (antes del {cutoff}): {files}, {size}. |
| 3677 | Space that comes back: {size} once the Recycle Bin is emptied. | Espacio recuperado al vaciar la papelera: {size}. |
| 3678 | Space that comes back: up to {size}, once the NAS recycle bin is emptied if the share keeps one. | Espacio recuperado: hasta {size}, al vaciar la papelera del NAS si existe. |
| 3679 | Space that comes back: {size}. | Espacio recuperado: {size}. |
| 3680 | Undo is lost: {changes} can no longer be undone. | Se pierde Deshacer para {changes}. |
| 3681 | Undo is kept: these changes failed, were rolled back or were already undone; every change you can still undo keeps its backup. | Se conserva Deshacer. Estos cambios fallaron o ya se revirtieron. Cada cambio que aún puedes deshacer conserva su copia. |
| 3682 | 1 · {changes} older than the cutoff remains for the next run (at most {limit} at a time); run Free recovery space again to continue.<br>2 · {changes} older than the cutoff remain for the next run (at most {limit} at a time); run Free recovery space again to continue.<br>1 000 000 · {changes} older than the cutoff remain for the next run (at most {limit} at a time); run Free recovery space again to continue. | 1 · Queda {changes} anterior al límite (máximo {limit} por vez). Vuelve a liberar espacio de recuperación.<br>2 · Quedan {changes} anteriores al límite (máximo {limit} por vez). Vuelve a liberar espacio de recuperación.<br>1 000 000 · Quedan {changes} anteriores al límite (máximo {limit} por vez). Vuelve a liberar espacio de recuperación. |
| 3683 | 1 · {count} backup stays, because a change that is not finished still needs it.<br>2 · {count} backups stay, because a change that is not finished still needs them.<br>1 000 000 · {count} backups stay, because a change that is not finished still needs them. | 1 · Se conserva {count} copia necesaria para un cambio pendiente.<br>2 · Se conservan {count} copias necesarias para cambios pendientes.<br>1 000 000 · Se conservan {count} de copias necesarias para cambios pendientes. |
| 3684 | 1 · {changes} older than the cutoff keeps its backup because Undo still needs it. Choose Also the Undo backups of older changes to remove it too.<br>2 · {changes} older than the cutoff keep their backups because Undo still needs them. Choose Also the Undo backups of older changes to remove them too.<br>1 000 000 · {changes} older than the cutoff keep their backups because Undo still needs them. Choose Also the Undo backups of older changes to remove them too. | 1 · {changes} anterior al límite conserva su copia para Deshacer. Incluye las copias de Deshacer para quitarla.<br>2 · {changes} anteriores al límite conservan sus copias para Deshacer. Incluye las copias de Deshacer para quitarlas.<br>1 000 000 · {changes} anteriores al límite conservan sus copias para Deshacer. Incluye las copias de Deshacer para quitarlas. |
| 3685 | {changes} can no longer be undone. | Ya no se puede deshacer lo siguiente: {changes}. |
| 3686 | Every change you can still undo keeps its backup. | Cada cambio que puedes deshacer conserva su copia. |
| 3687 | removal from the network recovery folder | retirada de la carpeta de recuperación de red |
| 3688 | Free {size} of recovery space? | ¿Liberar {size} de espacio de recuperación? |
| 3689 | Moves backups to the Recycle Bin | Mueve las copias a la papelera |
| 3690 | Removes backups | Quita copias de seguridad |
| 3691 | The backups of {changes} older than {days} ({files}, {size}) go to {where}. {undo} | Copias de {changes} de hace más de {days} ({files}, {size}): {where}. {undo} |
| 3692 | In the Windows Recycle Bin | En la papelera de Windows |
| 3693 | Removed from the recovery folder | Retiradas de la carpeta de recuperación |
| 3694 | No longer possible | Ya no es posible |
| 3695 | Check every planned backup file is exactly as it was in the preview; stop and remove nothing if one changed. | Comparar cada copia con la vista previa. Si algo cambió, detenerse sin quitar nada. |
| 3696 | Move the planned backup folders to the Windows Recycle Bin together. | Mover juntas las carpetas previstas a la papelera de Windows. |
| 3697 | Remove the planned backup files and their emptied folders from the network recovery folder (the NAS may keep them in its own recycle bin). | Quitar de la red las copias previstas y sus carpetas vacías. El NAS puede guardarlas en su papelera. |
| 3698 | Measure the recovery folder again. | Volver a medir la carpeta de recuperación. |
| 3699 | Restore them from the Windows Recycle Bin until it is emptied. | Restaurar desde la papelera de Windows antes de vaciarla. |
| 3700 | Only the NAS recycle bin, if the share has one, can give them back. | Solo la papelera del NAS permite recuperarlas si existe. |
| 3701 | Preview what would be removed first. | Revisa primero lo que se quitaría. |
| 3702 | Review what goes, then free the space. | Revisa lo que se quitará y libera espacio. |
| 3703 | Removed the backups of {changes} ({files}, {size}) {where}. | Copias de {changes} ({files}, {size}) retiradas: {where}. |
| 3704 |  The NAS may keep them in its own recycle bin until it is emptied. |  El NAS puede conservarlas en su papelera hasta vaciarla. |
| 3705 | 1 ·  {changes} older than the cutoff remains: preview again to continue.<br>2 ·  {changes} older than the cutoff remain: preview again to continue.<br>1 000 000 ·  {changes} older than the cutoff remain: preview again to continue. | 1 ·  Queda {changes} anterior al límite. Repite la vista previa.<br>2 ·  Quedan {changes} anteriores al límite. Repite la vista previa.<br>1 000 000 ·  Quedan {changes} anteriores al límite. Repite la vista previa. |
| 3706 | Nothing was removed: {detail} Preview again. | No se quitó nada: {detail} Repite la vista previa. |

### Otros avisos y confirmaciones (846)

#### Inicio

| N.º | Inglés | Borrador en español |
| ---: | --- | --- |
| 400 | The last verified backup ({amount}) finished {age}. Home asks for one every {interval}. | La última copia verificada ({amount}) terminó {age}. Inicio pide una cada {interval}. |
| 401 | Database backup is overdue | Copia de la base de datos vencida |
| 402 | A confirmation follows. | Se pedirá confirmación. |
| 403 | Continue needs a new confirmation of what is left: open it in Activity. | Para reanudar debes volver a confirmar lo que queda. Abre Actividad. |
| 404 | Your changes appear here. Undo needs the saved backup. | Aquí verás tus cambios. Conserva la copia de seguridad para deshacerlos. |
| 405 | measured overnight; nothing is written until you preview and confirm | medición nocturna. No se escribe nada hasta que veas la vista previa y confirmes |
| 406 | {percent}% of its limit is in use ({detail}). | Se usa el {percent} % del límite ({detail}). |
| 407 | The recovery folder is near its limit | La carpeta de recuperación se acerca a su límite |
| 408 | This window can only read, because another window or the background server is writing. It can't save decisions or apply changes. | Esta ventana solo puede leer, porque está escribiendo otra ventana o el servidor en segundo plano. No puede guardar decisiones ni aplicar cambios. |
| 409 | Check the reconnected drive and settle the interrupted file change. | Comprobar la unidad reconectada y resolver el cambio de archivo interrumpido. |
| 410 | Review the matching album pictures before moving them to recovery. | Revisa las imágenes coincidentes del álbum antes de moverlas a recuperación. |
| 411 | Compare the folder now with the earlier file and choose what to keep. | Compara la carpeta actual con el archivo anterior y elige qué conservar. |
| 412 | Preview names shortened at word breaks. With “Apply approved changes immediately (no confirmation window)” on, routine renames run without asking again. Undo requires a kept backup. | Vista previa de los nombres acortados entre palabras. Con «Aplicar los cambios aprobados de inmediato (sin ventana de confirmación)» activado, los cambios de nombre habituales se hacen sin volver a preguntar. Para deshacerlos, conserva la copia de seguridad. |
| 413 | Every file's backup and result were verified before it counted. | Se verificaron la copia y el resultado de cada archivo antes de contarlo. |
| 1580 | BeatNeat checks unfinished{since} · {checks}. Restart BeatNeat to try again. | Comprobaciones de BeatNeat sin terminar{since} · {checks}. Reinicia BeatNeat para volver a intentarlo. |
| 1581 | Server checks unfinished{since} · {checks}. Restart the server to try again. | Comprobaciones del servidor sin terminar{since} · {checks}. Reinicia el servidor para volver a intentarlo. |
| 2110 | Undoing a tag edit | Deshaciendo una edición de etiquetas |
| 2111 | Tag edit undone | Edición de etiquetas deshecha |
| 2112 | Repairing garbled letters | Corrigiendo caracteres ilegibles |
| 2113 | Garbled letters repaired | Caracteres ilegibles corregidos |
| 2114 | Checking disc titles, sort names, artist lists and conductors | Comprobando títulos de disco, nombres de ordenación, listas de artistas y directores |
| 2115 | Disc titles, sort names, artist lists and conductors preview | Vista previa de títulos de disco, nombres de ordenación, listas de artistas y directores |
| 2116 | Filling disc titles, sort names, artist lists and conductors | Completando títulos de disco, nombres de ordenación, listas de artistas y directores |
| 2117 | Disc titles, sort names, artist lists and conductors filled | Títulos de disco, nombres de ordenación, listas de artistas y directores completados |
| 2118 | Songs | Canciones |

#### Revisión

| N.º | Inglés | Borrador en español |
| ---: | --- | --- |
| 414 | Tags change in 1 file. Each file is backed up and verified first, and Activity can undo the change. | Se modificarán las etiquetas de un archivo. BeatNeat guardará una copia y verificará el archivo antes de cambiarlo. Podrás deshacer el cambio en Actividad. |
| 415 | Back up the file under {folder} and verify the copy. | Guardar una copia de seguridad en {folder} y verificarla. |
| 416 | Undo restores every file of the batch from its verified backup, in reverse order. | Al deshacer el lote, se restauran los archivos en orden inverso desde sus copias de seguridad verificadas. |
| 417 | Undo is available for the whole batch. | Puedes deshacer todo el lote. |
| 418 | Check the file is exactly as it was when you approved it. | Comprobar que el archivo sigue exactamente igual que cuando lo aprobaste. |
| 419 | Keep the verified backups and record the change in Activity so Undo can restore it. | Conservar las copias verificadas y registrar el cambio en Actividad para poder deshacerlo. |
| 420 | Put the verified copy in place without replacing any other file; for a rename or a move, retire the old path only after the new one is verified. | Colocar la copia verificada sin sobrescribir otro archivo. Si cambia el nombre o la ubicación, retirar la ruta anterior solo después de verificar la nueva. |
| 421 | Each file is backed up and verified first, and Activity can undo the whole batch. | Primero se crea y verifica la copia de seguridad de cada archivo. Puedes deshacer todo el lote en Actividad. |
| 422 | Each file is backed up and verified first, and Activity can undo the change. | Primero se crea y verifica la copia de seguridad. Puedes deshacer el cambio en Actividad. |
| 423 | Activity can restore the exact originals. | Puedes restaurar los originales sin cambios en Actividad. |
| 424 | Changes applied in {elapsed} s · verified backup: {path} · Undo available | Cambios aplicados en {elapsed} s · copia de seguridad verificada: {path} · puedes deshacerlos |
| 425 | Undo restores the exact backup and the original path. | Al deshacer el cambio, se recuperan la copia exacta y la ruta original. |
| 426 | Write only the listed tag and path changes into a staged copy and verify it. | Aplicar solo los cambios de etiquetas y de ruta indicados a una copia provisional y verificarla. |
| 427 | Unchanged: {items}. | Sin cambios: {items}. |
| 428 | Approved · Apply in the bar below lists every change in one confirmation before writing. | Propuesta aprobada · Pulsa «Aplicar» en la barra inferior para revisar y confirmar los cambios antes de guardarlos. |
| 429 | Decision required · Approve or Keep as is; neither writes the file. | Elige «Aprobar» o «Dejar como está». Ninguna de las dos opciones modifica el archivo. |
| 430 | Embedded image is not decodable | No se puede leer la imagen incrustada |
| 431 | Choose a current persisted candidate for one file. Multi-row approval uses each file's top-ranked proposal. | Elige una propuesta guardada para un archivo. Si apruebas varias filas, se usa la propuesta mejor clasificada de cada archivo. |
| 432 | Requires an explicit full-resolution preview and configured verified backup directory. | Requiere abrir la vista previa a resolución completa y configurar una carpeta de copias verificada. |
| 433 | {dimensions} · Current artwork kept; proposed cover excluded | {dimensions} · Se conserva la carátula actual y se excluye la propuesta |
| 434 | Use a JPEG or PNG file (local or on a network share) as this proposal's cover. It is validated like a provider image; Embed refuses it if the file changes. | Usa un archivo JPEG o PNG local o en la red. Se verifica como una imagen de proveedor. Si cambia, no se incrustará. |
| 435 | {dimensions} · Approved; included with Apply | {dimensions} · Aprobada, se incluirá al aplicar los cambios |
| 436 | Exclude the selected proposed cover from Embed and Approve &amp; Apply while keeping the metadata proposal available. | Excluye la carátula propuesta al incrustar y al aprobar y aplicar. La propuesta de metadatos sigue disponible. |
| 437 | {dimensions} · Selected; approve to include with Apply | {dimensions} · Seleccionada, apruébala para incluirla al aplicar los cambios |
| 438 | Nothing will be replaced | No se sustituirá nada |
| 439 | Embedded art could not be read | No se pudo leer la carátula incrustada |
| 440 | Pick a cover (the gallery's selection is filled in), preview the files it is written to and the decoded image, confirm, write and Undo. Tags and names stay. | Elige una carátula. Se propone la selección de la galería. Revisa los archivos y la imagen decodificada antes de confirmar la escritura. Puedes deshacerla. Se conservan etiquetas y nombres. |
| 441 | "{album}" keeps its folder: a song of it can't move, and the album stays together. | «{album}» conserva su carpeta. Una canción no se puede mover y las canciones del álbum deben quedar juntas. |
| 442 | The renamed file changed before BeatNeat recorded it. | El archivo renombrado cambió antes de que BeatNeat lo registrara. |
| 443 | "{album}" has {count} songs. BeatNeat renames up to {total} at a time, so its folder keeps its name. | «{album}» tiene {count} canciones. BeatNeat renombra hasta {total} a la vez, así que la carpeta conserva su nombre. |
| 444 | Another album is called "{album}", so the year and genre are left out. | Otro álbum se llama «{album}», así que se omiten el año y el género. |
| 445 | Another album is called "{album}", so the genre is left out. | Otro álbum se llama «{album}», así que se omite el género. |
| 446 | Another album is called "{album}", so the year is left out. | Otro álbum se llama «{album}», así que se omite el año. |
| 447 | 1 · "{album}" keeps its folder: {n} song of another album is in it too. Select it as well.<br>2 · "{album}" keeps its folder: {n} songs of another album are in it too. Select them as well.<br>1 000 000 · "{album}" keeps its folder: {n} songs of another album are in it too. Select them as well. | 1 · «{album}» conserva su carpeta. También contiene {n} canción de otro álbum. Selecciónala también.<br>2 · «{album}» conserva su carpeta. También contiene {n} canciones de otro álbum. Selecciónalas también.<br>1 000 000 · «{album}» conserva su carpeta. También contiene {n} canciones de otro álbum. Selecciónalas también. |
| 448 | "{album}" keeps its folder: {count} of its {total} songs are selected. Select all of them to give the folder its new name. | «{album}» conserva su carpeta. Has seleccionado {count} de {total} canciones. Selecciónalas todas para renombrar la carpeta. |
| 449 | The rename failed, and the files moved so far are back in their places. The renamed file changed before BeatNeat recorded it. | No se pudo completar el cambio de nombre, y los archivos ya movidos vuelven a estar en su sitio. El archivo renombrado cambió antes de que BeatNeat lo registrara. |
| 450 | "{album}" stays in {count} folders because the years differ. | «{album}» queda en {count} carpetas porque los años no coinciden. |
| 451 | 1 · {n} other file stays in the old folder "{folder}": {names}.<br>2 · {n} other files stay in the old folder "{folder}": {names}.<br>1 000 000 · {n} other files stay in the old folder "{folder}": {names}. | 1 · En la carpeta anterior «{folder}» queda {n} archivo más: {names}.<br>2 · En la carpeta anterior «{folder}» quedan {n} archivos más: {names}.<br>1 000 000 · En la carpeta anterior «{folder}» quedan {n} archivos más: {names}. |
| 452 | These {count} songs have so many long names, lyrics files or playlist lines that one Rename can't record them all. Nothing was renamed. Select fewer songs and rename them in two or more steps. | Estas {count} canciones tienen tantos nombres largos, archivos de letras o líneas de listas de reproducción que BeatNeat no puede registrarlo todo de una vez. No se ha renombrado nada. Selecciona menos canciones y renómbralas en varios pasos. |
| 453 | 1 · "{album}" keeps its folder: {n} file in it isn't in the Library yet. Scan it, then rename the whole album.<br>2 · "{album}" keeps its folder: {n} files in it aren't in the Library yet. Scan them, then rename the whole album.<br>1 000 000 · "{album}" keeps its folder: {n} files in it aren't in the Library yet. Scan them, then rename the whole album. | 1 · «{album}» conserva su carpeta. Contiene {n} archivo que aún falta en la biblioteca. Analízalo y luego renombra todo el álbum.<br>2 · «{album}» conserva su carpeta. Contiene {n} archivos que aún faltan en la biblioteca. Analízalos y luego renombra todo el álbum.<br>1 000 000 · «{album}» conserva su carpeta. Contiene {n} archivos que aún faltan en la biblioteca. Analízalos y luego renombra todo el álbum. |
| 454 | "{album}" gets the year {year}: {count} of {total} songs say {stated&#95;year}. | La carpeta de «{album}» llevará el año {year}. De {total} canciones, {count} indican {stated&#95;year}. |
| 455 | Preview again. | Vuelve a abrir la vista previa. |
| 456 | The file changed or is in use. Preview the album again. | El archivo ha cambiado o está en uso. Vuelve a abrir la vista previa del álbum. |
| 457 | The file changed. Preview the album again. | El archivo ha cambiado. Vuelve a abrir la vista previa del álbum. |
| 458 | The confirmed album members changed. Preview the album again. | La lista de pistas confirmadas del álbum ha cambiado. Vuelve a abrir la vista previa del álbum. |
| 459 | The approval changed. Review it again. | La aprobación ha cambiado. Vuelve a revisarla. |
| 460 | Approved. {reason} | Aprobado. {reason} |
| 461 | This file sounds different from the one you approved. Listen to it and approve it again. | Este archivo suena distinto al que aprobaste. Escúchalo y vuelve a aprobarlo. |
| 462 | This file changed outside BeatNeat after you approved it, and its sound can't be compared. Listen to it and approve it again. | Este archivo se modificó fuera de BeatNeat después de que lo aprobaras y no se puede comparar el audio. Escúchalo y vuelve a aprobarlo. |
| 463 | Check that the file is available and retry. | Comprueba que el archivo esté disponible y vuelve a intentarlo. |
| 464 | Bulk Apply needs at least two approved files that are still exactly as approved. {reason} | Para aplicar un lote se necesitan al menos dos archivos aprobados que no hayan cambiado desde su aprobación. {reason} |
| 465 | {names} can't be read now. | Ya no se puede leer lo siguiente: {names}. |
| 466 | {names} changed since the preview. | Cambios desde la vista previa en {names}. |
| 467 | 1 · {reason} Check {n} more before applying.<br>2 · {reason} Check {n} more before applying.<br>1 000 000 · {reason} Check {n} more before applying. | 1 · {reason} Comprueba {n} grabación más antes de aplicar los cambios.<br>2 · {reason} Comprueba {n} grabaciones más antes de aplicar los cambios.<br>1 000 000 · {reason} Comprueba {n} grabaciones más antes de aplicar los cambios. |
| 468 | This file sounds different from the one this proposal describes. Listen to it before approving this proposal. | Este archivo suena distinto al que describe esta propuesta. Escúchalo antes de aprobarla. |
| 469 | Another program has this file open. Close that program, then preview again. | Otro programa tiene abierto este archivo. Cierra ese programa y vuelve a abrir la vista previa. |
| 470 | Left out: {reason} | Se ha omitido: {reason} |
| 471 | Left out: {name}: {reason}. It stays in Review. | Se ha omitido {name}: {reason}. El archivo sigue en Revisión. |
| 472 | the confirmation does not match what this Apply would write now. | La confirmación ya no coincide con los cambios previstos. |
| 473 | the confirmation does not match what this Bulk Apply would write now. | La confirmación ya no coincide con los cambios previstos para este lote. |
| 474 | The file changed. The fingerprint tool (fpcalc) is missing. Set it up in Settings &gt; Identification and research &gt; Fingerprints, then preview again. | El archivo ha cambiado. Falta la herramienta de huellas de audio (fpcalc). Configúrala en Ajustes &gt; Identificación e investigación &gt; Huellas de audio y vuelve a abrir la vista previa. |
| 475 | The song moved. Review it again. | La canción se ha movido. Vuelve a revisarla. |
| 476 | Not recorded: {details} | Sin registrar: {details} |
| 477 | Nothing was written. {reason} | No se ha escrito nada. {reason} |
| 478 | 1 · Only one approved file is left after {n} left out ({reason}); apply it on its own.<br>2 · Only one approved file is left after {n} left out ({reason}); apply it on its own.<br>1 000 000 · Only one approved file is left after {n} left out ({reason}); apply it on its own. | 1 · Tras omitir {n} archivo solo queda un archivo aprobado ({reason}). Aplica los cambios a ese archivo por separado.<br>2 · Tras omitir {n} archivos solo queda un archivo aprobado ({reason}). Aplica los cambios a ese archivo por separado.<br>1 000 000 · Tras omitir {n} archivos solo queda un archivo aprobado ({reason}). Aplica los cambios a ese archivo por separado. |
| 479 | This file holds a different recording than the one you approved. Scan it, then check it again. | Este archivo contiene una grabación distinta de la que aprobaste. Analiza el archivo y vuelve a comprobarlo. |
| 480 | The file changed outside BeatNeat after this proposal. Check the recording. | El archivo se modificó fuera de BeatNeat después de esta propuesta. Comprueba la grabación. |
| 481 | The file changed outside BeatNeat after this proposal. Its length is unchanged. Check the recording. | El archivo se modificó fuera de BeatNeat después de esta propuesta. La duración no ha cambiado. Comprueba la grabación. |
| 482 | The proposal changed. Review the song again. | La propuesta ha cambiado. Vuelve a revisar la canción. |
| 483 | The write was refused before it started. {reason} | Se ha rechazado la escritura antes de empezar. {reason} |
| 484 | A reviewer rejected the release this track was approved for. Choose again in Review. | Un revisor ha rechazado la edición aprobada para esta pista. Vuelve a elegir en Revisión. |
| 485 | What would be written for {names} changed since the preview. | Lo que se escribiría en {names} ha cambiado desde la vista previa. |
| 486 | Review the song again. | Vuelve a revisar la canción. |
| 487 | {reason} Its length is unchanged. | {reason} La duración no ha cambiado. |
| 488 | Nothing was written: {said} {advice} | No se ha escrito nada: {said} {advice} |
| 489 | The file changed outside BeatNeat and its sound can't be compared. Listen to it before approving this proposal. | El archivo se modificó fuera de BeatNeat y no se puede comparar el audio. Escucha la grabación antes de aprobar esta propuesta. |
| 490 | The file changed and BeatNeat could not verify the recording you approved. Scan it, then check it again. | El archivo ha cambiado y BeatNeat no ha podido verificar la grabación que aprobaste. Analiza el archivo y vuelve a comprobarlo. |
| 491 | Apply the approved changes (asks first by default) | Aplicar los cambios aprobados (pide confirmación de forma predeterminada) |
| 492 | Requires one selected proposal, a saved containing library root, verified backup settings, and either the normal confirmation or the saved immediate-Apply preference. | Selecciona una propuesta. La carpeta que contiene el archivo debe figurar en la biblioteca y hay que verificar los ajustes de copia de seguridad. Confirma el cambio, salvo que hayas elegido aplicarlo de inmediato. |
| 493 | Approve the selected proposals and open the confirmation to write them now. | Aprobar las propuestas seleccionadas y abrir la confirmación para escribirlas ahora. |
| 494 | records your decision; no file is written until you apply. | se guarda tu decisión. El archivo solo cambia cuando aplicas la propuesta. |
| 495 | one confirmation lists every change first | antes de confirmar verás todos los cambios |
| 496 | Changes {items}. | Cambios en {items}. |
| 497 | approve values research never offered (album, date, credits) for one selected track with a required evidence note; Apply writes them as usual. | aprobar valores que la búsqueda no propuso (álbum, fecha, créditos) para una sola pista. Hay que justificar los valores. «Aplicar» los escribe como de costumbre. |
| 498 | Media writes are disabled in Safe Mode | El modo seguro impide modificar los archivos de música. |
| 499 | No changes selected. | No has seleccionado cambios. |
| 500 | Apply not started · first approve this proposal or keep it unresolved | No se aplicó ningún cambio · Primero aprueba la propuesta o déjala pendiente. |
| 501 | the audio changed: another recording or another file | el audio cambió, otra grabación u otro archivo |
| 502 | the written values are gone (an Undo or a later write) | los valores escritos ya no están tras deshacer o volver a escribir |
| 503 | Never write the track automatically. | No escribir nunca en esta pista de forma automática. |
| 504 | The current tags are right: close the Review row; Full Auto leaves the track. | Las etiquetas actuales son correctas. Se cierra la fila de revisión. El modo automático deja la pista intacta. |
| 505 | A stale decision no longer decides the track. Full Auto follows Settings &gt; Automation &gt; Full Auto &gt; Advanced &gt; Stale decisions. Revoke it or record a new one. | Una decisión obsoleta ya no se aplica a la pista. El modo automático sigue el ajuste de Ajustes &gt; Automatización &gt; Modo automático &gt; Avanzado &gt; Decisiones obsoletas. Revoca la decisión o registra otra. |
| 506 | Record a decision that stays for the selected track or tracks: it is kept when BeatNeat researches or renames them again, and Full Auto follows it first. Nothing is written to the files. | Registra una decisión permanente para la canción o las canciones seleccionadas: se conserva cuando BeatNeat las vuelve a investigar o les cambia el nombre, y el modo automático la sigue en primer lugar. No se escribe nada en los archivos. |
| 507 | Never propose or approve automatically the candidate's MusicBrainz release (one row: the chosen candidate; several: each row's proposal). | No proponer ni aprobar automáticamente esta edición de MusicBrainz. Con una fila se usa la opción elegida. Con varias, la propuesta de cada fila. |
| 508 | Withdraw one of this track's open decisions, with a reason. The Review row and any approval it made stay as they are. | Retira una decisión vigente de esta pista indicando el motivo. La fila de revisión y su posible aprobación no cambian. |
| 509 | the tags the reviewer kept changed | las etiquetas conservadas han cambiado |
| 510 | Your own values for one selected track become its approval, now and later. | Tus valores para una pista seleccionada cuentan como aprobación ahora y en el futuro. |
| 511 | Check before approving | Revisa antes de aprobar |
| 512 | Listen before approving | Escucha antes de aprobar |
| 513 | You approved these values. They are written exactly as recorded when you apply. | Aprobaste estos valores. Al aplicar los cambios, se escribirán tal como se registraron. |
| 514 | You approved this proposal. It is written when you apply. | Aprobaste esta propuesta. Se escribirá cuando apliques los cambios. |
| 515 | The act's album came out before its single; choose which counts. | El álbum del artista salió antes que el sencillo. Elige qué publicación cuenta. |
| 516 | The album is dated years before the song's own single, so its date is probably wrong. | La fecha del álbum es anterior en varios años a la publicación de la canción como sencillo. Probablemente sea incorrecta. |
| 517 | Copies you approved with the file's fingerprint name different songs or albums. | Las copias que aprobaste con la misma huella acústica que el archivo indican canciones o álbumes distintos. |
| 518 | Research found nothing to confirm these values; they are the values written to a copy you approved. | La búsqueda no encontró nada que confirmara estos valores. Son los que se escribieron en una copia que aprobaste. |
| 519 | Copies you approved with the same fingerprint disagree, or one sits on a compilation. | Las copias que aprobaste con la misma huella acústica se contradicen o una de ellas figura en una recopilación. |
| 520 | Copies you approved chose another release than research; both are offered. | Las copias que aprobaste indican una publicación distinta de la elegida en la búsqueda. Se ofrecen ambas. |
| 521 | The recording was released by the singer's band; the band is credited. | El grupo del cantante publicó la grabación y figura como intérprete. |
| 522 | The song is a bonus track on only some first-year editions of the album. | La canción solo figura como pista adicional en algunas ediciones del año de lanzamiento del álbum. |
| 523 | This proposal was built from MusicBrainz's release history for an album rule. | Para generar esta propuesta, se aplicó una regla de selección de álbum al historial de publicaciones de MusicBrainz. |
| 524 | The catalog's album is dated years before every studio album with this recording. | El catálogo sitúa el álbum varios años antes de todos los álbumes de estudio que contienen esta grabación. |
| 525 | This new recording was first released on the act's own collection. | Esta nueva grabación se publicó por primera vez en una recopilación del propio artista. |
| 526 | Research found no original album, only this compilation. | La búsqueda no encontró ningún álbum original, solo esta recopilación. |
| 527 | The act's albums of two countries cannot be ordered by date. | Las fechas no permiten determinar en qué orden se publicaron los álbumes del artista en los dos países. |
| 528 | The act's debut LP is titled like a best-of collection. | El título del primer LP del artista parece el de una recopilación de grandes éxitos. |
| 529 | The act's debut LP collects its earlier singles. | El primer LP del artista reúne sus sencillos anteriores. |
| 530 | A Discogs album master of the act may carry the song later. | Según la ficha principal de un álbum del artista en Discogs, la canción podría figurar en un álbum posterior. |
| 531 | Only Discogs knows this release; MusicBrainz has none of the song as early. | Solo Discogs incluye esta publicación. MusicBrainz no registra ninguna publicación tan antigua de la canción. |
| 532 | Discogs lists several singles of the song in its first year; the earliest leads. | Discogs registra varios sencillos de la canción en su primer año. Tiene prioridad el más antiguo. |
| 533 | This album belongs to the duet's other singer, not the credited primary artist. | Este álbum pertenece a la otra voz del dúo y no al artista principal indicado. |
| 534 | The duet's primary artist has no album that carries it. | El dúo no figura en ningún álbum del artista principal. |
| 535 | An earlier album of the act is not classified yet, so the original is unproven. | Aún no se ha clasificado un álbum anterior del artista, por lo que falta confirmar cuál es el álbum original. |
| 536 | An earlier album of the act carries the same song. | La misma canción figura en un álbum anterior del artista. |
| 537 | An earlier album of the act may be the original; nothing proves this one is. | Un álbum anterior del artista podría ser el original. Nada demuestra que sea este. |
| 538 | The recording first appeared on a compilation before this album. | La grabación apareció primero en una recopilación, antes de que se publicara este álbum. |
| 539 | This edit's full take was first released as a B-side. | La toma completa de la que procede esta versión editada se publicó por primera vez como cara B. |
| 540 | This edit was not released in the album's era; it may be another performance. | Esta versión editada no se publicó en la época del álbum. Puede tratarse de otra interpretación. |
| 541 | The song's only original release is the edition or collection that added it. | La única publicación original de la canción es la edición o recopilación a la que se añadió. |
| 542 | Research's first choice was flagged, so this release moved up. | La primera opción de la búsqueda recibió una advertencia, por lo que esta publicación subió de posición. |
| 543 | Research's first choice was flagged; the earliest clean release leads instead. | La primera opción de la búsqueda recibió una advertencia. Ahora encabeza la lista la publicación más antigua sin advertencias. |
| 544 | This take is only on the bonus disc of a hits collection. | Esta toma solo figura en el disco adicional de una recopilación de éxitos. |
| 545 | The album collects the act's earlier recordings, so it is probably not the song's original album. | El álbum reúne grabaciones anteriores del artista. Probablemente no sea el álbum original de la canción. |
| 546 | This is a brand-new song first released on the act's hits collection. | Esta canción nueva se publicó por primera vez en la recopilación de éxitos del artista. |
| 547 | Research's choice is a later hits, budget or reissue compilation. | La búsqueda eligió una recopilación posterior de éxitos, de bajo precio o reeditada. |
| 548 | The song is only a bonus or later-disc track of a much later album. | La canción solo aparece como pista adicional o en uno de los discos posteriores de un álbum publicado mucho después. |
| 549 | A long version takes the release it first appeared on. | Una versión larga se asigna a la primera publicación en la que apareció. |
| 550 | The album came out much later than the song's first release. | El álbum salió mucho después de la primera publicación de la canción. |
| 551 | The soundtrack is credited both to the artist and to Various Artists. | La banda sonora se atribuye tanto al artista como a «Varios artistas». |
| 552 | The song's only albums are later collections, remakes or bonus editions. | La canción solo figura en recopilaciones, nuevas versiones o ediciones con pistas adicionales publicadas más tarde. |
| 553 | This album is a part of the act's album of the same year. | Este álbum forma parte de otro álbum del artista publicado el mismo año. |
| 554 | The proposed album came out more than a year after the file's own release. | El álbum propuesto salió más de un año después de la publicación de la que procede el archivo. |
| 555 | The edition is a volume of a reissue series. | Esta edición forma parte de una serie de reediciones. |
| 556 | No copy in your library confirms by fingerprint that this is the remix album's mix. | Ninguna copia de tu biblioteca tiene una huella acústica que confirme que esta es la mezcla del álbum de remezclas. |
| 557 | An earlier automatic approval kept the file's old album instead of this proposal. | Una aprobación automática anterior conservó el álbum que ya figuraba en el archivo en lugar del que se propone aquí. |
| 558 | An earlier automatic approval wrote the file's old compilation album instead of this proposal. | Una aprobación automática anterior escribió en el archivo la recopilación que ya figuraba en él en lugar del álbum propuesto aquí. |
| 559 | The duet's albums came out the same day. | Los álbumes que incluyen el dúo salieron el mismo día. |
| 560 | The single was collected on an album more than five years later. | El sencillo se incluyó en un álbum más de cinco años después de su publicación. |
| 561 | The single and the soundtrack cannot be ordered by date. | Las fechas no permiten saber si se publicó antes el sencillo o la banda sonora. |
| 562 | The song may have debuted on the compilation the file comes from. | Puede que la canción se publicara por primera vez en la recopilación de la que procede el archivo. |
| 563 | No source shows the song on the album's original tracklist. | Ninguna fuente muestra la canción en la lista de pistas original del álbum. |
| 564 | The release's tracklist gives this recording another song's title. | En la lista de pistas de esta publicación, la grabación lleva el título de otra canción. |
| 565 | Nothing dates the edition that ties the recording to this album. | No hay ninguna fecha documentada para la edición que vincula esta grabación al álbum. |
| 566 | The single and a Various Artists compilation cannot be ordered by date. | Las fechas no permiten saber si se publicó antes el sencillo o la recopilación de varios artistas. |
| 567 | The single and the act's hits collection cannot be ordered by date. | Las fechas no permiten saber si se publicó antes el sencillo o la recopilación de éxitos del artista. |
| 568 | A copy you approved sits on a Various Artists compilation, which proves no original; that copy needs another look. | Una copia que aprobaste figura en una recopilación de varios artistas. Eso no demuestra que sea la publicación original. Revisa de nuevo esa copia. |
| 569 | The soundtrack is credited to Various Artists; it counts as its lead act's album. | La banda sonora figura a nombre de «Varios artistas». Cuenta como álbum del artista principal. |
| 570 | The album's version has another length, so the exact version is unproven. | La versión del álbum tiene otra duración, por lo que falta confirmar la versión exacta. |
| 571 | A catalog dates the album differently than MusicBrainz. | Un catálogo indica para el álbum una fecha distinta de la de MusicBrainz. |
| 572 | No catalog confirms the month or day of the original date. | Ningún catálogo confirma el mes ni el día de la publicación original. |
| 573 | This classical excerpt stays on its album only because a copy you approved sits on a Various Artists set; it waits until its original recording is matched. | Este fragmento de música clásica se mantiene en su álbum solo porque una copia que aprobaste figura en una recopilación de varios artistas. La decisión queda pendiente hasta que se identifique la grabación original. |
| 574 | The audio runs far longer than the file's header says; it may be damaged or several recordings joined. | El audio dura mucho más de lo que indica la cabecera del archivo. El archivo podría estar dañado o contener varias grabaciones unidas. |
| 575 | The fingerprint's best match is another act's recording, not the one the tags name. | La grabación que mejor coincide con la huella acústica es de un artista distinto del que indican las etiquetas. |
| 576 | The proposed recording is not one the fingerprint names. | La grabación propuesta no figura entre los resultados de la búsqueda por huella acústica. |
| 577 | The file name says “{file&#95;name}”, which disagrees with the fingerprint and the tags. | El nombre de archivo «{file&#95;name}» contradice la huella acústica y las etiquetas. |
| 578 | The file name says something else, which disagrees with the fingerprint and the tags. | El nombre del archivo contradice la huella acústica y las etiquetas. |
| 579 | The fingerprint's match has no MusicBrainz recording and is far from every copy of the song in your library. | El resultado de la búsqueda por huella acústica no tiene una grabación asociada en MusicBrainz y difiere mucho de todas las copias de la canción en tu biblioteca. |
| 580 | The file name says instrumental or a cappella, but the tags name the vocal song. | El nombre del archivo indica una versión instrumental o a capela, pero las etiquetas indican la versión cantada. |
| 581 | The proposal looks like a much later remake of the song. | La propuesta parece corresponder a una nueva versión de la canción grabada mucho después. |
| 582 | The file comes from a live album, but the proposal is a studio release. | El archivo procede de un álbum en directo, pero la propuesta corresponde a una versión de estudio. |
| 583 | The file name names another song; the tags and the folder decided. | El nombre del archivo indica otra canción. Las etiquetas y el nombre de la carpeta fueron decisivos. |
| 584 | The file name and the tags name different acts. | El nombre del archivo y las etiquetas indican artistas distintos. |
| 585 | This mix is close to the album version; choose the album or the mix's own release. | Esta mezcla se parece a la versión del álbum. Elige entre el álbum y la publicación propia de la mezcla. |
| 586 | The artist or title may differ. The fingerprint did not confirm this recording. | El artista o el título podrían ser distintos. La huella acústica no confirmó esta grabación. |
| 587 | The proposal is another version of the song than the file's own recording. | La versión propuesta de la canción es distinta de la del archivo. |
| 588 | The file comes from a remix album and runs longer than the proposed recording. | El archivo procede de un álbum de remezclas y dura más que la grabación propuesta. |
| 589 | The fingerprint and the length cannot tell the soundtrack original from its acoustic or live re-recording. | La huella acústica y la duración no permiten distinguir la grabación original de la banda sonora de una nueva grabación acústica o en directo. |
| 590 | This is a stereo copy of a song first released before stereo, so it is probably a re-recording. | Esta copia en estéreo de una canción publicada antes de la llegada del estéreo probablemente sea una nueva grabación. |
| 591 | The names embedded by a tagging program differ from the file and folder names. | Los nombres que añadió un programa de etiquetado difieren de los nombres del archivo y de la carpeta. |
| 592 | The file could not be fingerprinted, so it was researched from its tags alone. | No se pudo obtener la huella acústica del archivo. La búsqueda se basó solo en las etiquetas. |
| 593 | The proposal credits the song's composer as its performer. | La propuesta atribuye la interpretación de la canción a quien la compuso. |
| 594 | The artist tag names the song's composer; the fingerprint's recording names the performer. | La etiqueta de artista indica quién compuso la canción. La grabación que coincide con la huella acústica indica quién la interpreta. |
| 595 | The file is tagged as the band, but the song is a solo single of one of its members. | Las etiquetas del archivo indican el grupo, pero la canción es un sencillo en solitario de uno de sus integrantes. |
| 596 | The soundtrack's credit may name one act or several. | La banda sonora podría estar atribuida a uno o a varios artistas. |
| 597 | Nothing tells whether this is a film soundtrack or a stage cast album. | No hay datos para determinar si se trata de la banda sonora de una película o de un álbum grabado por el reparto de una obra teatral. |
| 598 | MusicBrainz changed this recording after the track was matched. Check the new values before you approve them. | MusicBrainz modificó esta grabación después de identificar la canción. Comprueba los valores nuevos antes de aprobarlos. |
| 1585 | 1 · {n} damaged source is skipped and stays in Review &gt; Damaged sources for manual review.<br>2 · {n} damaged sources are skipped and stay in Review &gt; Damaged sources for manual review.<br>1 000 000 · {n} damaged sources are skipped and stay in Review &gt; Damaged sources for manual review. | 1 · Se omite {n} archivo de origen dañado. Queda en Revisión &gt; Archivos de origen dañados para revisión manual.<br>2 · Se omiten {n} archivos de origen dañados. Quedan en Revisión &gt; Archivos de origen dañados para revisión manual.<br>1 000 000 · Se omiten {n} archivos de origen dañados. Quedan en Revisión &gt; Archivos de origen dañados para revisión manual. |
| 1586 | 1 · {n} proposal has a different date. Approval uses the file's date.<br>2 · {n} proposals have a different date. Approval uses the file's date.<br>1 000 000 · {n} proposals have a different date. Approval uses the file's date. | 1 · {n} propuesta tiene otra fecha. Al aprobar se usa la fecha del archivo.<br>2 · {n} propuestas tienen otra fecha. Al aprobar se usa la fecha de cada archivo.<br>1 000 000 · {n} propuestas tienen otra fecha. Al aprobar se usa la fecha de cada archivo. |
| 1587 | This records decisions only. It does not write any MP3 file. | Solo se registran tus decisiones. No se escribe en ningún archivo MP3. |
| 1588 | 1 · {n} proposal has a different date. Approval uses the proposed date.<br>2 · {n} proposals have a different date. Approval uses the proposed date.<br>1 000 000 · {n} proposals have a different date. Approval uses the proposed date. | 1 · {n} propuesta tiene otra fecha. Al aprobar se usa la fecha propuesta.<br>2 · {n} propuestas tienen otra fecha. Al aprobar se usa la fecha de cada propuesta.<br>1 000 000 · {n} propuestas tienen otra fecha. Al aprobar se usa la fecha de cada propuesta. |
| 1589 | 1 · Approve {n} current metadata proposal?<br>2 · Approve {n} current metadata proposals?<br>1 000 000 · Approve {n} current metadata proposals? | 1 · ¿Aprobar {n} propuesta actual de metadatos?<br>2 · ¿Aprobar {n} propuestas actuales de metadatos?<br>1 000 000 · ¿Aprobar {n} propuestas actuales de metadatos? |
| 1590 | 1 · {n} proposal from an unrecognized source left for individual review<br>2 · {n} proposals from an unrecognized source left for individual review<br>1 000 000 · {n} proposals from an unrecognized source left for individual review | 1 · Queda {n} propuesta de una fuente no reconocida para revisar por separado<br>2 · Quedan {n} propuestas de una fuente no reconocida para revisar por separado<br>1 000 000 · Quedan {n} propuestas de una fuente no reconocida para revisar por separado |
| 1591 | Every proposed change is kept back. This confirms the file as it is. It leaves Review as Up to date, and research waits until it changes. Nothing is written. | Has descartado todos los cambios propuestos. Confirmas el archivo tal cual. Sale de Revisión con el estado «Al día». Se volverá a investigar cuando cambie el archivo. No se escribe nada. |
| 1592 | Nothing needs to change. This confirms the file as it is. It leaves Review as Up to date, and research waits until it changes. Nothing is written. | No hay que cambiar nada. Confirmas el archivo tal cual. Sale de Revisión con el estado «Al día». Se volverá a investigar cuando cambie el archivo. No se escribe nada. |
| 1593 | The selected songs need no changes. Each confirmed song leaves Review as Up to date. Research waits until it changes. If something now needs changing, Review names the song it left out. | Las canciones seleccionadas no necesitan cambios. Cada canción confirmada sale de Revisión con el estado «Al día». Se volverá a investigar cuando cambie. Si ahora hace falta algún cambio, Revisión indica qué canción se ha omitido. |
| 1594 | Approve the {n} selected proposals (A). Approval writes nothing; a damaged source is approved on its own. | Aprueba las {n} propuestas seleccionadas (A). Al aprobar no se escribe nada. Cada archivo de origen dañado se aprueba por separado. |
| 1595 | Keep the {n} selected files as they are{key}: their proposals leave Review and nothing is written. | Deja los {n} archivos seleccionados como están{key}. Sus propuestas salen de Revisión y no se escribe nada. |
| 1596 | Nothing to change · Approve as is confirms the file and takes it out of Review; nothing is written. A cover can still be chosen first. | Nada que cambiar · «Aprobar tal cual» confirma el archivo y lo retira de Revisión. No se escribe nada. Aún puedes elegir una carátula antes de confirmar. |
| 1597 | Check again first. An older version of the integrity check found a problem in this file, and it could not be checked again just now, so Apply leaves it as it is. Use Tools &gt; Audio files &gt; Integrity check, then apply it again. | Vuelve a comprobar primero. Una versión anterior de la comprobación de integridad detectó un problema en este archivo. No se ha podido volver a comprobar ahora, así que el archivo se queda como está. Usa Herramientas &gt; Archivos de audio &gt; Comprobación de integridad y vuelve a aplicar los cambios. |
| 1598 | Damaged sources · {damaged} of the {selected} selected files are damaged sources. A multi-row approval skips them; approve a damaged source on its own. | Archivos de origen dañados · Archivos dañados en la selección: {damaged} de {selected}. Se omiten al aprobar varias filas. Aprueba cada archivo dañado por separado. |
| 1599 | Apply skipped: the file is damaged · nothing changed | No se aplicaron los cambios: el archivo está dañado · sin cambios |
| 1600 | Apply skipped: check again first · nothing changed | No se aplicaron los cambios: vuelve a comprobar primero · sin cambios |
| 1623 | By default, Full Auto uses its usual rules for the track. In Settings &gt; Automation &gt; Full Auto &gt; Advanced &gt; Stale decisions, you can also flag the track for attention or hold it for review. | Por defecto, el modo automático aplica sus reglas habituales a la pista. En Ajustes &gt; Automatización &gt; Modo automático &gt; Avanzado &gt; Decisiones obsoletas también puedes marcar la pista para que la atiendas o retenerla para revisarla. |
| 1624 | Reconcile every track with an open decision (at most 500)? | ¿Comprobar las decisiones de todas las pistas con una decisión abierta (hasta 500)? |
| 1625 | Reconcile the {tracks} of the selected decisions? | ¿Comprobar las decisiones de la selección ({tracks})? |
| 1626 | A decision is recorded as stale if the audio or kept tags changed, research no longer offers the chosen release or the written values are gone. A candidate or values decision that still fits becomes the track's manual Review approval on its current research. No file is written. | La decisión se marca como obsoleta si han cambiado el audio o las etiquetas conservadas, si el lanzamiento elegido ya no aparece en la búsqueda o si faltan los valores escritos. Una decisión que aún encaja sobre una propuesta o unos valores cuenta como aprobación manual en la búsqueda actual. No se escribe en ningún archivo. |
| 1682 | The edition is longer than 40 characters, so it is left out. | Se omite la edición porque supera los 40 caracteres. |
| 1684 | Two versions of this album share one folder. Give them different album titles to keep them apart. | Dos versiones de este álbum comparten una carpeta. Dales títulos de álbum diferentes para separarlas. |
| 1687 | Another album is called "{album}", so the edition is left out. | Ya hay un álbum llamado «{album}», así que se omite la edición. |
| 1688 | Another album is called "{album}", so the release type is left out. | Ya hay un álbum llamado «{album}», así que se omite el tipo de lanzamiento. |
| 1689 | Some details are left out because another album is called "{album}". | Se omiten algunos datos porque otro álbum se llama «{album}». |
| 1704 | The release labels would make the path too long. | Los datos del lanzamiento harían que la ruta fuera demasiado larga. |
| 1800 | Undo is possible. The originals are kept (about {size} on {drive}). | Puedes deshacer los cambios. Se conservan los originales (unos {size} en {drive}). |
| 1802 | Disc title from approved MusicBrainz release {release}. | Título de disco de la edición aprobada de MusicBrainz {release}. |
| 1803 | 1 · Add {n} disc title from an approved MusicBrainz release.<br>2 · Add {n} disc titles from approved MusicBrainz releases.<br>1 000 000 · Add {n} disc titles from approved MusicBrainz releases. | 1 · Añadir {n} título de disco de una edición aprobada de MusicBrainz.<br>2 · Añadir {n} títulos de disco de ediciones aprobadas de MusicBrainz.<br>1 000 000 · Añadir {n} títulos de disco de ediciones aprobadas de MusicBrainz. |
| 1804 | 1 · The disc title stays as it is in {n} file. See How this is done.<br>2 · Disc titles stay as they are in {n} files. See How this is done.<br>1 000 000 · Disc titles stay as they are in {n} files. See How this is done. | 1 · El título de disco no cambia en {n} archivo. Consulta «Cómo se hace».<br>2 · El título de disco no cambia en {n} archivos. Consulta «Cómo se hace».<br>1 000 000 · El título de disco no cambia en {n} archivos. Consulta «Cómo se hace». |
| 1805 | The file may already have a disc title. BeatNeat leaves it alone. | Puede que el archivo ya tenga un título de disco. BeatNeat no lo cambiará. |
| 1806 | The saved track list is incomplete. Research the song again to get the disc title. | La lista de pistas guardada está incompleta. Vuelve a investigar la canción para obtener el título del disco. |
| 1807 | Disc titles are not supported for this file format or tag version. | Los títulos de disco no son compatibles con este formato de archivo o versión de etiquetas. |
| 1808 | The title of disc {disc} isn't known, so it stays empty. | No se conoce el título del disco {disc}, así que el campo queda vacío. |
| 1810 | No disc title added. The song or its position could not be matched to the approved release. | No se añade el título del disco. No se pudo asociar la canción o su posición con la edición aprobada. |
| 1811 | Full Auto can fill missing disc titles from approved MusicBrainz releases only when writing other tag changes. When the album or disc changes, the old disc title is cleared even if no new title is known. | El modo automático solo completa los títulos de disco que faltan con los de las ediciones aprobadas de MusicBrainz al guardar otros cambios de etiquetas. Si cambia el álbum o el disco, se quita el título anterior del disco aunque no se conozca el nuevo. |
| 1812 | An older tag or several possible disc titles are kept. | Se conserva la etiqueta antigua o los posibles títulos de disco. |
| 1853 | Artist sort | Nombre de ordenación del artista |
| 1854 | Album artist sort | Nombre de ordenación del artista del álbum |
| 1855 | Sort names come from the approved MusicBrainz release. | Los nombres de ordenación proceden de la edición aprobada de MusicBrainz. |
| 1856 | No sort names added. {reason} | No se han añadido nombres de ordenación. {reason} |
| 1857 | Both names are already filled. | Ambos nombres ya están rellenados. |
| 1858 | Sort names are not supported for this file. | Este archivo no admite nombres de ordenación. |
| 1859 | Research this song first. | Investiga primero esta canción. |
| 1860 | The saved credits do not match a single artist for this song. | Los créditos guardados no identifican a un único artista para esta canción. |
| 1861 | Songs with a skipped sort name · {count}. See the steps for details. | Canciones con algún nombre de ordenación omitido · {count}. Consulta los pasos para más detalles. |
| 1862 | Full Auto fills empty artist and album artist sort names from the approved MusicBrainz release only when the artist ID matches. If an artist changes, the old sort name is cleared even if no new one is known. | El modo automático rellena los nombres de ordenación que falten del artista y del artista del álbum con los de la edición aprobada de MusicBrainz solo si coincide el identificador del artista. Si cambia el artista, se quita el nombre de ordenación anterior aunque no se conozca el nuevo. |
| 1863 | No release was approved. | No se aprobó ninguna edición. |
| 1864 | Already filled. | Ya está rellenado. |
| 1865 | A joint credit has no single sort name. | Varios artistas acreditados juntos no tienen un único nombre de ordenación. |
| 1866 | The name differs from the saved artist credit. | El nombre no coincide con el del artista guardado en los créditos. |
| 1867 | This artist is credited under another name. | Este artista figura con otro nombre en los créditos. |
| 1868 | The artist IDs do not match one artist. | Los identificadores no corresponden a un único artista. |
| 1869 | Needs research first. No saved artist ID. | Primero hay que investigar. No se ha guardado el identificador del artista. |
| 1870 | Needs research first. No matching artist ID. | Primero hay que investigar. No coincide ningún identificador de artista. |
| 1871 | Needs research first. No saved main name. | Primero hay que investigar. No se ha guardado el nombre principal. |
| 1872 | Needs research first. No usable sort name. | Primero hay que investigar. No hay un nombre de ordenación válido. |
| 1873 | The old Various Artists sort name is cleared. | Se borra el nombre de ordenación anterior «Various Artists». |
| 1874 | MusicBrainz couldn't be reached. | No se pudo conectar con MusicBrainz. |
| 1875 | An older tag or several possible sort names are kept. | Se conserva la etiqueta antigua o los posibles nombres de ordenación. |
| 1950 | Find and fix garbled letters in Review | Buscar y corregir caracteres ilegibles en la revisión |
| 1951 | Fix garbled letters… | Corregir caracteres ilegibles… |
| 1952 | Check up to 256 songs against saved research. Untick any change you want to leave out. | Comparar hasta 256 canciones con los resultados guardados. Desmarca los cambios que quieras omitir. |
| 1953 | Fix garbled letters | Corregir caracteres ilegibles |
| 1954 | The saved research for this song writes the name this way. | El nombre se escribe así en los resultados guardados para esta canción. |
| 1956 | Checking saved research… | Comprobando los resultados guardados… |
| 1959 | Letters fixed. You can undo this change in Activity. | Letras corregidas. Puedes deshacer este cambio en Actividad. |
| 1960 | No letters changed. | No se ha cambiado ningún carácter. |
| 1961 | Choose 1 to 256 current proposals and check the letters again. | Selecciona de 1 a 256 propuestas actuales y vuelve a comprobar los caracteres. |
| 1962 | The saved research proves no change to the letters in the unlocked fields. | Los resultados guardados no confirman errores de caracteres en los campos desbloqueados. |
| 1964 | The saved research for each song spells the names this way. | Los resultados guardados para cada canción confirman estas grafías. |
| 1966 | Tick at least one change. | Marca al menos un cambio. |
| 1970 | Garbled letters | Caracteres ilegibles |
| 1971 | Saved research proves how to repair the letters in at least one unlocked field. | La investigación guardada confirma la ortografía correcta en al menos un campo desbloqueado. |
| 1972 | Checking saved research for garbled letters… | Comprobando si hay caracteres ilegibles con la investigación guardada… |
| 1973 | Could not check for garbled letters. Reload Review to try again. | No se pudo comprobar si hay caracteres ilegibles. Vuelve a cargar Revisión para intentarlo de nuevo. |
| 1974 | Garbled letters repaired | Caracteres ilegibles corregidos |
| 1975 | Garbled letter repair undone | Corrección de caracteres ilegibles deshecha |
| 1976 | Wait for Fix garbled letters to finish. | Espera a que termine la corrección de caracteres ilegibles. |
| 2122 | Separate artists | Artistas por separado |
| 2123 | From the approved MusicBrainz recording. | De la grabación de MusicBrainz aprobada. |
| 2124 | The separate artists belong to the previous credit. | Los artistas por separado corresponden al crédito anterior. |
| 2125 | The existing list of artists is kept. | Se conserva la lista de artistas existente. |
| 2126 | Already filled. | Ya se ha completado. |
| 2127 | Needs research first. The complete recording credit is missing. | Primero hay que buscar información. Falta el crédito completo de la grabación. |
| 2128 | Separate artists are not supported for this file. | Este archivo no admite artistas por separado. |
| 2129 | The artist credit or IDs do not match the approved recording. | El crédito de los artistas o sus identificadores no coinciden con la grabación aprobada. |
| 2130 | Only collaborations need a separate list. | Solo las colaboraciones necesitan una lista aparte. |
| 2131 | This file's tag version can't hold a list that servers read. Nothing was added. | La versión de las etiquetas de este archivo no admite listas que puedan leer los servidores. No se ha añadido nada. |
| 2132 | An older tag or several possible credits are kept. | Se conserva una etiqueta antigua o varios créditos posibles. |
| 2133 | Replace the previous credit's separate artists. | Se sustituyen los artistas por separado del crédito anterior. |
| 2134 | {main} is credited as {name}. | {main} aparece en los créditos como {name}. |
| 2135 | MusicBrainz artist IDs | Identificadores de artista de MusicBrainz |
| 2136 | Separate artists · Lists changed {changed} · Left as they are {kept} | Artistas por separado · Listas modificadas {changed} · Sin cambios {kept} |
| 2137 | When writing other tags, Full Auto can add the separate artists of an approved song credit. If the credit changes, a list matching the previous names and IDs can be replaced or removed. The original file is kept in either case. Other existing artist lists stay as they are. | Al escribir otras etiquetas, el modo automático puede añadir por separado a los artistas del crédito aprobado. Si cambia el crédito, puede sustituir o eliminar una lista que coincida con los nombres e identificadores anteriores. En ambos casos conserva el archivo original. Las demás listas de artistas se mantienen. |
| 2138 | With database history only, additions cannot be undone unless the original is kept for another change. | Con solo el historial en la base de datos, las adiciones no se pueden deshacer salvo que se conserve el original por otro cambio. |
| 2139 | Separate artists stay as they are: {names} | Se conservan los artistas por separado: {names} |
| 2143 | The credit changed since your approval. | El crédito ha cambiado desde que lo aprobaste. |
| 2144 | The guest is in the title, by your setting. | Según tus ajustes, el artista invitado figura en el título. |
| 2145 | The artist credit cannot be stored as a separate list. | No se puede guardar el crédito de los artistas en una lista aparte. |
| 2146 | You kept the artist, so the list stays as it is. | Elegiste conservar el artista. La lista queda como está. |
| 2147 | MusicBrainz has no ID for one of the artists. | Falta el identificador de MusicBrainz de uno de los artistas. |
| 2148 | Another tag in the file also holds the artist. | Otra etiqueta del archivo también contiene el nombre del artista. |
| 2149 | The old list was removed. This file's tag version can't hold a new one. | Se ha quitado la lista anterior. La versión de las etiquetas de este archivo no admite una lista nueva. |
| 2160 | Conductor | Director |
| 2161 | One conductor on the approved MusicBrainz recording. | MusicBrainz indica un solo director para la grabación aprobada. |
| 2162 | Needs research first. No current performance credits for this recording. | Primero hay que investigar. Faltan datos actuales sobre los participantes en esta grabación. |
| 2163 | MusicBrainz lists no conductor for this recording. | MusicBrainz no indica ningún director para esta grabación. |
| 2164 | The file already has a conductor. | El archivo ya indica quién dirige la orquesta. |
| 2165 | Check the recording and conductor credits in Review. | Comprueba la grabación y los créditos del director en Revisión. |
| 2166 | This file does not support a conductor tag. | Este archivo no admite una etiqueta de director. |
| 2167 | Left out by Only songs I approved myself. | Se ha excluido con «Solo canciones que aprobé personalmente». |
| 2168 | Full Auto found the work, but not exactly this recording. | El modo automático encontró la obra, pero no pudo confirmar que fuera esta grabación exacta. |
| 2169 | The audio fingerprint confirms the recording chosen by Full Auto. | La huella acústica confirma la grabación que eligió el modo automático. |
| 2170 | The position on the release confirms the recording chosen by Full Auto. | La posición en la edición confirma la grabación que eligió el modo automático. |
| 2171 | No linked work. | Sin obra vinculada. |
| 2172 | MusicBrainz recording | Grabación de MusicBrainz |
| 2173 | Conductor · Added {changed} · Left as they are {kept} | Director · Añadidos {changed} · Sin cambios {kept} |
| 2180 | At least two conductors are credited on this recording. Check it in Review. | En esta grabación figuran al menos dos directores. Compruébala en Revisión. |
| 2181 | The file already has a conductor in another field ({field}). | El archivo ya indica el director en otro campo ({field}). |
| 2182 | This recording is a medley. Check the conductor in Review. | Esta grabación es un popurrí. Comprueba el director en Revisión. |
| 2183 | The credit may cover only part of the recording. Check it in Review. | Es posible que el crédito solo corresponda a una parte de la grabación. Compruébalo en Revisión. |
| 2184 | The conductor has a special role, such as guest or assistant. Check it in Review. | El director tiene una función especial, por ejemplo de invitado o asistente. Compruébala en Revisión. |
| 2185 | At least two spellings in your library match this conductor. Choose one in Artist name spellings. | En tu biblioteca hay al menos dos grafías para este director. Elige una en «Grafías de artistas». |
| 2186 | This recording has at least two linked works. Check the conductor in Review. | Esta grabación tiene al menos dos obras vinculadas. Comprueba el director en Revisión. |
| 2200 | After this Undo, {songs} will stay in {folder} without {picture}. | Si deshaces el cambio, la carpeta {folder} se quedará sin {picture}. Esto afecta a {songs}. |
| 2201 | The picture is still in {folder}. | La imagen sigue en {folder}. |
| 2202 | MusicBrainz no longer has this recording. Check the song's identification in Review. | MusicBrainz ya no tiene esta grabación. Comprueba la identificación de la canción en Revisión. |
| 2203 | Songs whose recording is no longer at MusicBrainz: {n} | Canciones cuya grabación ya no está en MusicBrainz: {n} |
| 2210 | MusicBrainz credits the same conductor more than once. Check the recording in Review. | MusicBrainz menciona al mismo director más de una vez. Comprueba la grabación en Revisión. |
| 2211 | This approval specifies exact tag values. It cannot supply a conductor. | Esta aprobación fija los valores exactos de las etiquetas. No permite deducir quién dirigió la grabación. |
| 2233 | The picture goes back to {folder}. | La imagen vuelve a {folder}. |
| 3532 | its original, at {path} | su original, en {path} |
| 3533 | made by Apply | creado al aplicar |
| 3534 | 1 · {n} skipped proposal waits again<br>2 · {n} skipped proposals wait again<br>1 000 000 · {n} skipped proposals wait again | 1 · {n} propuesta omitida vuelve a estar pendiente<br>2 · {n} propuestas omitidas vuelven a estar pendientes<br>1 000 000 · {n} de propuestas omitidas vuelven a estar pendientes |
| 4140 | Choose a song | Elige una canción |
| 4141 | Here you see what would change, old beside new, and decide. | Compara los valores actuales con los nuevos y decide. |
| 4142 | Start with the first | Empezar por la primera |
| 4143 | Up and Down walk through the list | Recorre la lista con ↑ y ↓ |
| 4152 | Match confidence {score} | Confianza {score} |
| 4153 | becomes {title} | pasa a ser {title} |
| 4155 | Show all tags | Mostrar todas las etiquetas |
| 4156 | Hide unchanged tags | Ocultar etiquetas sin cambios |
| 4157 | {n} unchanged | {n} sin cambios |
| 4158 | Cover now | Portada actual |
| 4159 | Compare large | Ampliar para comparar |
| 4163 | in the file | en el archivo |
| 4164 | Chosen file | Archivo elegido |
| 4166 | Chosen link | Enlace elegido |
| 4250 | Which song has which cover | Qué portada tiene cada canción |
| 4251 | See the covers | Ver las portadas |
| 4252 | 1 · This album has {n} cover<br>2 · This album has {n} different covers<br>1 000 000 · This album has {n} different covers | 1 · Este álbum tiene {n} portada<br>2 · Este álbum tiene {n} portadas distintas<br>1 000 000 · {n} portadas distintas |
| 4253 | 1 · {n} song<br>2 · {n} songs<br>1 000 000 · {n} songs | 1 · {n} canción<br>2 · {n} canciones<br>1 000 000 · {n} canciones |
| 4254 | Back to the list | Volver a la lista |
| 4255 | Album {index} of {total} | Álbum {index} de {total} |
| 4256 | Previous album | Álbum anterior |
| 4257 | Next album | Álbum siguiente |
| 4258 | No cover | Sin portada |
| 4259 | Not checked | Sin comprobar |
| 4264 | Saving your cover choices… | Guardando tus elecciones… |
| 4265 | Cover choice saved. No files changed. | Elección guardada. No se ha cambiado ningún archivo. |
| 4266 | Could not save this choice. Check the album and try again. | No se pudo guardar la elección. Comprueba el álbum e inténtalo de nuevo. |
| 4268 | Turn on saving reviewed covers in Settings first. | Primero activa el guardado de portadas revisadas en los ajustes. |
| 4269 | Chosen in Review for this album. | Elegida en la revisión de este álbum. |
| 4270 | Keep the current covers on this album. | Conservar las portadas actuales de este álbum. |
| 4271 | Check all covers in Albums first. | Primero comprueba todas las portadas en Álbumes. |
| 4272 | Could not check this album. Go back to the list and try again. | No se pudo comprobar el álbum. Vuelve a la lista e inténtalo de nuevo. |
| 4273 | The selection changed. Choose again. | La selección cambió. Vuelve a elegir. |
| 4274 | Choose an album with up to 256 songs. | Elige un álbum con un máximo de 256 canciones. |

#### Biblioteca

| N.º | Inglés | Borrador en español |
| ---: | --- | --- |
| 599 | Its main cover is small: search for a larger one with Write a cover. Nothing is written until you confirm. | La carátula principal es pequeña. Busca una mayor con «Escribir carátula». No se escribe nada hasta que confirmes. |
| 600 | Write the album's main cover (the picture most of its tracks carry) to its odd tracks, after you look at it in the write confirmation. | Escribe la carátula principal del álbum, la que tiene la mayoría de las canciones, en las demás tras revisarla en la confirmación. |
| 601 | Select at most {max} Mixed covers albums at a time. | Selecciona como máximo {max} álbumes con carátulas distintas a la vez. |
| 602 | None of the selected albums is Mixed covers. | Ningún álbum seleccionado tiene carátulas distintas. |
| 603 | Write a cover reviews up to {max} tracks at a time. Show the tracks in Library and choose a smaller selection. | «Escribir carátula» revisa hasta {max} canciones a la vez. Muestra las canciones en la biblioteca y selecciona menos. |
| 604 | At most {max} files move to the Recycle Bin at a time; these albums hold {count}. | Puedes mover hasta {max} archivos a la Papelera de reciclaje a la vez. Estos álbumes tienen {count}. |
| 605 | Its most common pictures tie: the write confirmation shows them side by side and writes the one you pick to the tracks that do not carry it. | Varias imágenes son igual de frecuentes. La confirmación las muestra juntas y escribe la que elijas en las canciones que no la tienen. |
| 606 | Wait for the album covers being written. | Espera a que termine la escritura de las carátulas. |
| 607 | A cover chosen in Review waits to be written ({tracks}); the files keep their previous cover | Queda pendiente escribir una carátula elegida en Revisión ({tracks}). Los archivos conservan la carátula anterior. |
| 608 | Write each selected Mixed covers album's main cover to its odd tracks, after you look at every cover and track in one write confirmation. | En cada álbum seleccionado con carátulas distintas, escribe la carátula principal en las canciones que no la tienen. Antes revisas todas las carátulas y canciones en una sola confirmación. |
| 609 | Choose a Recovery folder in Settings &gt; Backups and recovery &gt; Backups and Undo before Full Auto Process. | Elige una carpeta de recuperación en Ajustes &gt; Copias de seguridad y recuperación &gt; Copias y deshacer antes del proceso totalmente automático. |
| 610 | A Full Auto Process batch is already active. | Ya hay un lote en proceso automático completo. |
| 611 | Enable artwork embedding in Settings &gt; Covers and art &gt; Writing covers before Full Auto Process. | Antes del proceso automático completo, activa la incrustación de carátulas en Ajustes &gt; Carátulas e imágenes &gt; Escritura de carátulas. |
| 612 | For the selected tracks, BeatNeat chooses the best cover, approves the best proposals and writes the changes, with a backup of each file and Undo in Activity. Process to approval can run beside it with other songs. | En las canciones seleccionadas, BeatNeat elige la mejor carátula, aprueba las mejores propuestas y escribe los cambios, con una copia de seguridad de cada archivo. Puedes deshacerlos en Actividad. «Procesar hasta la aprobación» puede ejecutarse a la vez con otras canciones. |
| 614 | Full Auto is disabled. Click to see which settings it needs. | El proceso totalmente automático está desactivado. Haz clic para ver los ajustes necesarios. |
| 615 | Enable Online Lookup in Settings &gt; Identification and research &gt; Online sources before Full Auto Process. | Antes del proceso automático completo, activa la búsqueda en línea en Ajustes &gt; Identificación e investigación &gt; Fuentes en línea. |
| 616 | Full Auto Process is unavailable in Safe Mode because it changes files. | El proceso automático completo cambia archivos y no está disponible en modo seguro. |
| 617 | Select one or more tracks in Library to run Full Auto Process. | Selecciona al menos una canción en la biblioteca para iniciar el proceso automático completo. |
| 618 | Disabled by default. Enable Full Auto Process in Settings &gt; Automation &gt; Full Auto to let BeatNeat select artwork, approve proposals, and apply verified file changes. | Desactivado de forma predeterminada. Activa el proceso automático completo en Ajustes &gt; Automatización &gt; Modo automático para que BeatNeat elija las carátulas, apruebe las propuestas y aplique cambios verificados a los archivos. |
| 619 | Cancel the paused job on the background server: its progress is discarded. It asks first. | Cancelar la tarea en pausa en el servidor en segundo plano. Se perderá su progreso. Primero se pide confirmación. |
| 620 | Open Write a cover for this album's files: search, an image file or address, a stored cover or a stand-in. Nothing is written until you confirm. | Abre «Escribir carátula» para los archivos del álbum. Usa la búsqueda, un archivo de imagen, una dirección, una carátula guardada o una imagen de sustitución. No se escribe nada hasta que confirmes. |
| 621 | Find files BeatNeat wrote that hold a copied ID3v1 comment, and preview and confirm removing exactly those frames. | Buscar archivos escritos por BeatNeat que contengan un comentario ID3v1 copiado. Ver y confirmar que solo se quiten esos marcos. |
| 622 | Paused on the background server. Continue goes on from where it paused, or Start over cancels it and starts again. | En pausa en el servidor en segundo plano. «Reanudar» continúa desde la pausa. «Volver a empezar» cancela la tarea y la inicia de nuevo. |
| 623 | Convert the selected tracks, a folder or the filtered Library to another audio format, with a preview first (WAV and SHN to FLAC is one of its presets). A FLAC from a lossless source is kept only after its decoded audio is proven identical to the original's; originals move to the recovery folder when Settings &gt; Audio and formats &gt; Formats and conversion &gt; Converted originals says so. Pause, Continue and Cancel work as for every long job, and Undo is available. | Convertir la selección, una carpeta o la biblioteca filtrada tras una vista previa, por ejemplo de WAV o SHN a FLAC. Si el origen es sin pérdida, el FLAC solo se conserva si el audio decodificado es idéntico. El traslado de los originales a la carpeta de recuperación depende de Ajustes &gt; Audio y formatos &gt; Formatos y conversión &gt; Originales convertidos. Puedes pausar, reanudar, cancelar y deshacer. |
| 624 | Replace or restore the file from a known-good source before fingerprinting. | Sustituye o restaura el archivo desde una fuente fiable antes de calcular la huella. |
| 625 | Find files BeatNeat wrote whose credits an earlier write dropped or joined, and preview and confirm writing them back exactly. | Buscar archivos escritos por BeatNeat con créditos omitidos o unidos. Ver y confirmar su restauración exacta. |
| 626 | A saved integrity check found damage in the current source. | Una comprobación de integridad guardada detectó daños en el archivo de origen actual. |
| 627 | Give each selected MP3 whose header shows players a wrong playing time a correct header. The sound stays the same, and BeatNeat checks that. The original goes to the recovery folder, and Undo is in Activity. | Da una cabecera correcta a cada MP3 seleccionado cuya cabecera indica a los reproductores una duración errónea. El sonido no cambia, y BeatNeat lo comprueba. El original va a la carpeta de recuperación. Puedes deshacer el cambio en Actividad. |
| 628 | 1 · Narrow the selection to {n} track or fewer, or raise Maximum tracks per tag edit in Settings.<br>2 · Narrow the selection to {n} tracks or fewer, or raise Maximum tracks per tag edit in Settings.<br>1 000 000 · Narrow the selection to {n} tracks or fewer, or raise Maximum tracks per tag edit in Settings. | 1 · Selecciona como máximo {n} canción o aumenta el límite por edición de etiquetas en Ajustes.<br>2 · Selecciona como máximo {n} canciones o aumenta el límite por edición de etiquetas en Ajustes.<br>1 000 000 · Selecciona como máximo {n} canciones o aumenta el límite por edición de etiquetas en Ajustes. |
| 629 | Could not turn on the tag editor. Check Settings. | No se ha podido activar el editor de etiquetas. Comprueba los ajustes. |
| 630 | Select the tracks whose tags you want to edit. | Selecciona las canciones cuyas etiquetas quieras editar. |
| 631 | Export stopped. Choose a file format or a filename ending in .csv, .json or .m3u8. Nothing was written. | Exportación detenida. Elige un formato o un nombre de archivo que termine en .csv, .json o .m3u8. No se ha escrito nada. |
| 632 | Export failed: Plex's plays couldn't be read just now. | Error de exportación. No se han podido leer las reproducciones de Plex en este momento. |
| 633 | Export stopped. The path privacy choice is unclear. Nothing was written. | Exportación detenida. No está clara la opción de privacidad de las rutas. No se ha escrito nada. |
| 634 | Files whose damage a tag write can't fix: an MP4 that was cut off, no MPEG audio, or an unreadable bit rate or length. BeatNeat never writes them automatically. | Archivos con daños que no se arreglan al escribir etiquetas: un MP4 cortado, sin audio MPEG, o con la tasa de bits o la duración ilegibles. BeatNeat nunca escribe en ellos automáticamente. |
| 635 | Files with a video track (a music video saved as an MP4, M4A or WMA file). Duplicates leaves them out: they are never grouped, kept or removed as copies of a song. | Archivos con pista de vídeo, como un videoclip MP4, M4A o WMA. Duplicados los omite. Nunca se agrupan, conservan ni quitan como copias de una canción. |
| 636 | {label} · Repair duration header (or Full Auto, as set in Backups and recovery) rewrites the header; the audio does not change. | {label} · La reparación de la cabecera de duración o el proceso automático según «Copias de seguridad y recuperación» reescribe la cabecera. El audio no cambia. |
| 637 | {label} · Repair Frames (or Full Auto, as set in Backups and recovery) trims the cut-short last frame. | {label} · La reparación de tramas o el proceso automático según «Copias de seguridad y recuperación» recorta la última trama truncada. |
| 638 | Find Folder.jpg and Windows Media Player AlbumArt images that Plex shows as the poster of every album in a mixed-album folder; preview their move to the recovery folder (Undo available) and repair the Plex posters. | Buscar imágenes Folder.jpg y AlbumArt de Windows Media Player que Plex muestra como póster de todos los álbumes de una carpeta con varios álbumes. Ver antes su traslado a la carpeta de recuperación, que se puede deshacer, y reparar los pósteres de Plex. |
| 639 | Safe Mode does not permit media-file changes. | El modo seguro no permite modificar archivos multimedia. |
| 640 | Compare these tracks with Plex and update the fields that differ; files are not changed. | Comparar estas canciones con Plex y actualizar los campos diferentes. Los archivos no cambian. |
| 641 | Select at most {max} tracks to sync at a time. | Selecciona hasta {max} canciones por sincronización. |
| 642 | Find files whose content is another format than their extension, and preview and confirm renaming each to its content's extension in the same folder (Undo available). | Buscar archivos cuya extensión no coincide con el contenido. Ver y confirmar el cambio a la extensión correcta en la misma carpeta. Puedes deshacerlo. |
| 643 | Open Repair MP4 containers in Tools for the selected files: an M4A whose container size still counts a video track a downloader removed gets the right size. Every audio sample, tag and cover stays; preview first, Undo in Activity. | Abrir «Reparar contenedores MP4» en Herramientas con los archivos seleccionados. Corregir el tamaño del M4A si aún incluye una pista de vídeo que eliminó un programa de descarga. El audio, las etiquetas y la carátula se conservan. Primero hay una vista previa y puedes deshacerlo en Actividad. |
| 644 | Find artists spelled more than one way, choose each one's canonical spelling, and preview and confirm writing it to the tags, renaming the files and syncing Plex. | Buscar variantes y elegir una grafía común. Ver y confirmar los cambios de etiquetas, de nombres y la sincronización con Plex. |
| 645 | A later scan found a change that BeatNeat didn't make. | Un análisis posterior encontró un cambio que no hizo BeatNeat. |
| 646 | Some songs are already being checked for approval. Choose other songs to run both jobs at once. | Ya se están revisando algunas canciones para su aprobación. Elige otras para ejecutar ambas tareas a la vez. |
| 647 | Select up to 500 scanned tracks. | Selecciona hasta 500 canciones analizadas. |
| 648 | Find Plex artists that list the same album more than once, review each group's cause and proposal, and preview and confirm merging the duplicates into one album in Plex. | Buscar artistas con un álbum repetido en Plex. Revisar la causa y la propuesta de cada grupo, ver y confirmar la unión de los duplicados en Plex. |
| 649 | Find Plex artist items whose title is another spelling of their artist, that hold another act's tracks or several acts, and preview and confirm the repair in Plex. Undo puts titles and matches back. | Buscar fichas de artista de Plex con otra grafía del nombre, con canciones de otro artista o con varios artistas. Ver y confirmar la reparación en Plex. Deshacer restaura los nombres y las coincidencias. |
| 650 | A Plex synchronization is already active. | Ya hay una sincronización de Plex en curso. |
| 651 | Select tracks in Library to sync with Plex. | Selecciona canciones en la biblioteca para sincronizarlas con Plex. |
| 652 | Compare the selected tracks with Plex, update what differs there and check it. No music file changes. | Compara las canciones seleccionadas con Plex, actualiza allí lo que sea distinto y lo comprueba. No cambia ningún archivo de música. |
| 653 | Startup recovery is running: changes wait until it has finished. Try again in a moment. | La recuperación al iniciar sigue en curso. Los cambios deben esperar. Vuelve a intentarlo en un momento. |
| 654 | Read-only: startup recovery failed, so this window changes nothing. Close BeatNeat and start it again. | Solo lectura. La recuperación al iniciar falló y esta ventana no hace cambios. Cierra BeatNeat y vuelve a abrirlo. |
| 655 | Find files BeatNeat wrote whose MusicBrainz release identifiers still name another album, and preview and confirm writing the chosen release's identifiers. | Buscar archivos escritos por BeatNeat cuyos identificadores de edición de MusicBrainz aún indican otro álbum. Ver y confirmar la escritura de los identificadores de la edición elegida. |
| 656 | Preview the selected files and their recovery destinations before confirming. | Ver los archivos seleccionados y sus destinos de recuperación antes de confirmar. |
| 657 | Take the selected folder or file off this list. No file is changed or moved. | Quitar la carpeta o el archivo de esta lista. No se modifica ni se mueve ningún archivo. |
| 658 | The files selected in Apply are renamed, not those selected in Library. | Se cambia el nombre de los archivos seleccionados en Aplicar, no de los seleccionados en la biblioteca. |
| 659 | Choose a backup directory in Settings &gt; Backups and recovery before renaming files. | Antes de renombrar, elige una carpeta de copia de seguridad en Ajustes &gt; Copias de seguridad y recuperación. |
| 660 | Select files in Apply. If none is selected there, the tracks selected in Library are used. | Selecciona archivos en Aplicar. Si no hay ninguno seleccionado allí, se usan las canciones seleccionadas en la biblioteca. |
| 661 | Choose a filename or folder naming format in Settings &gt; Tags and names first. | Elige primero un formato de nombre de archivo o carpeta en Ajustes &gt; Etiquetas y nombres. |
| 662 | One rename takes up to 256 files. | Cada cambio de nombre admite hasta 256 archivos. |
| 663 | {precedence} Preview the new names from the saved naming format, then confirm. Only the names change, and Undo puts them back. | {precedence} Revisa los nombres nuevos según el formato guardado y después confirma. Solo cambian los nombres, y «Deshacer» los restaura. |
| 664 | Filename updates are disabled in Safe Mode. | El cambio de nombre está desactivado en modo seguro. |
| 665 | Nothing is selected in Apply, so the tracks selected in Library are renamed. | No hay nada seleccionado en Aplicar, así que se cambia el nombre de las canciones seleccionadas en la biblioteca. |
| 666 | Preview the new names from the saved naming format, then confirm. Only the names change, and Undo puts them back. | Revisa los nombres nuevos según el formato guardado y después confirma. Solo cambian los nombres, y «Deshacer» los restaura. |
| 667 | Safe Mode: files are not changed. | Modo seguro. No se modifican archivos. |
| 668 | Confirm Approval, then review and confirm Apply. | Confirma la aprobación. Después revisa y confirma la aplicación de los cambios. |
| 669 | Preview and confirm recovery with the background server. | Ver y confirmar la recuperación con el servidor en segundo plano. |
| 670 | Preview and confirm repair with the background server. | Ver y confirmar la reparación con el servidor en segundo plano. |
| 671 | The Library selection changed. Select the tracks again. | La selección de la biblioteca ha cambiado. Vuelve a seleccionar las canciones. |
| 672 | Wait for the conflicting active task to finish. | Espera a que termine la tarea en conflicto. |
| 673 | 1 · A cover chosen in Review could not be fetched when {n} track was written, so it keeps the previous cover.<br>2 · A cover chosen in Review could not be fetched when {n} tracks were written, so they keep the previous cover.<br>1 000 000 · A cover chosen in Review could not be fetched when {n} tracks were written, so they keep the previous cover. | 1 · No se pudo obtener la carátula elegida en Revisión al escribir {n} canción. Conserva la carátula anterior.<br>2 · No se pudo obtener la carátula elegida en Revisión al escribir {n} canciones. Conservan la carátula anterior.<br>1 000 000 · No se pudo obtener la carátula elegida en Revisión al escribir {n} de canciones. Conservan la carátula anterior. |
| 674 | Review and write front covers for selected tracks that have no proposal in Review. Use an image file, a link to an image, a saved cover or one BeatNeat found. Preview, confirm, write; Undo is available. | Revisa y escribe carátulas frontales en las canciones seleccionadas que no tienen propuesta en Revisión. Usa un archivo de imagen, un enlace a una imagen, una carátula guardada o una que haya encontrado BeatNeat. Vista previa, confirmación y escritura. Se puede deshacer. |
| 1900 | Fill missing disc titles, sort names, artist lists and conductors | Completar los títulos de disco, los nombres de ordenación, las listas de artistas y los directores que faltan |
| 1902 | In Settings, turn on Fill missing disc titles, Fill missing sort names, Save each song artist separately or Fill missing conductor first. | En Ajustes, activa primero «Títulos de disco», «Completar los nombres de ordenación que falten», «Guardar por separado a cada artista de la canción» o «Completar el director que falta». |
| 1903 | Selected in Library ({n}) | Selección en la biblioteca ({n}) |
| 1904 | The whole library | Toda la biblioteca |
| 1905 | Songs to check | Canciones que se van a comprobar |
| 1908 | Changes ({n}) | Cambios ({n}) |
| 1909 | Left out ({n}) | Excluidas ({n}) |
| 1910 | Unchanged ({n}) | Sin cambios ({n}) |
| 1911 | Results | Resultados |
| 1912 | Notes | Notas |
| 1913 | Reason | Motivo |
| 1917 | Elapsed {time} | Tiempo transcurrido {time} |
| 1918 | Stopped. Choose Continue to pick up where you left off. | Se ha detenido. Elige Continuar para retomar el proceso donde lo dejaste. |
| 1919 | Stopping after this portion… | Se detendrá al finalizar esta parte… |
| 1921 | Filled missing release fields ({n}) | Campos de edición completados ({n}) |
| 1922 | Needs research first. | Primero se necesita investigar. |
| 1923 | Not supported for this file format. | Este formato de archivo no es compatible. |
| 1924 | Checking saved research… | Comprobando la investigación guardada… |
| 1925 | Filling empty fields… | Completando campos vacíos… |
| 1926 | New preview for these songs | Nueva vista previa para estas canciones |
| 1927 | Fill did not finish. Choose Preview to see which fields are still empty. | No se terminó de rellenar los campos. Elige Vista previa para ver cuáles siguen vacíos. |
| 1928 | Recovery limits | Límites de recuperación |
| 1929 | New preview for the rest | Nueva vista previa del resto |
| 1930 | The recovery folder has room for {n} more originals. These songs can be filled now. | En la carpeta de recuperación caben {n} originales más. Puedes completar estas canciones ahora. |
| 1931 | The recovery folder has room for one more original. This song can be filled now. | En la carpeta de recuperación cabe un original más. Puedes completar esta canción ahora. |
| 1932 | {n} songs of your selection are left for later. | Quedan {n} canciones de tu selección para más adelante. |
| 1933 | One song of your selection is left for later. | Queda una canción de tu selección para más adelante. |
| 1934 | The album has changed since approval. | El álbum ha cambiado desde la aprobación. |
| 1935 | The disc number has changed since approval. | El número de disco ha cambiado desde la aprobación. |
| 1936 | The track number has changed since approval. | El número de pista ha cambiado desde la aprobación. |
| 1937 | Continue checking the original selection of {n} songs. | Continúa revisando las {n} canciones de la selección original. |
| 1938 | Continue filling the songs you already confirmed. | Continúa completando las canciones que ya confirmaste. |
| 2000 | Local lyrics | Letras locales |
| 2002 | Compare lyrics in a song and a file without going online. | Comparar sin conexión la letra de una canción y la de un archivo. |
| 2003 | Select one song to compare lyrics. | Elige una canción para comparar las letras. |
| 2005 | Turn on Local lyrics in Settings to copy lyrics. You can still undo an export. | Activa Letras locales en Ajustes para copiar letras. Aún puedes deshacer una exportación. |
| 2006 | From the song to a file | De la canción a un archivo |
| 2007 | From a file into the song… | De un archivo a la canción… |
| 2008 | Choose a version to copy | Elige la versión que quieres copiar |
| 2009 | Lyrics files (&#42;.lrc &#42;.txt) | Archivos de letras (&#42;.lrc &#42;.txt) |
| 2010 | Lyrics in the song | Letra de la canción |
| 2011 | Lyrics file | Archivo de letra |
| 2012 | The lyrics tag is empty. | La etiqueta de letra está vacía. |
| 2013 | A new file will contain the words shown here. | Un archivo nuevo contendrá la letra que se muestra aquí. |
| 2014 | The existing file stays as it is. | El archivo existente se conserva. |
| 2015 | Checking the song and file… | Comprobando la canción y el archivo… |
| 2016 | Verifying the backup and the copy… | Verificando la copia de seguridad y la letra… |
| 2017 | Check the words and the file name before you copy. | Comprueba la letra y el nombre del archivo antes de copiar. |
| 2018 | Copy lyrics… | Copiar letra… |
| 2019 | Create lyrics file | Crear archivo de letra |
| 2026 | Lyrics copied and verified. | Letra copiada y verificada. |
| 2027 | Undo copy… | Deshacer copia… |
| 2028 | Copy to undo | Copia que se va a deshacer |
| 2032 | Copy undone. | Copia deshecha. |
| 2033 | Could not verify this copy. Check the song and try again. | No se pudo verificar esta copia. Comprueba la canción y vuelve a intentarlo. |
| 2038 | Lyrics of {title} | Letra de {title} |
| 2039 | Earlier lyrics file: {path} | Archivo de letra anterior: {path} |
| 2040 | Turn this on to save the lyrics in a song as an .lrc or .txt file, or to fill an empty lyrics tag from such a file. | Activa esta opción para guardar la letra de una canción en un archivo .lrc o .txt, o para rellenar el campo de letra vacío con el contenido de uno de estos archivos. |
| 2174 | Only songs I approved myself | Solo canciones que aprobé personalmente |
| 2175 | This choice affects conductors only. | Esta opción solo afecta a los directores. |
| 2176 | Conductors to add {ready} · Need research {research} · No known conductor {unknown} · Already present {present} · Check in Review {conflict} · Unsupported {unsupported} · Filtered out {excluded} | Directores por añadir {ready} · Requieren investigación {research} · Sin director conocido {unknown} · Ya presentes {present} · Por revisar {conflict} · No compatibles {unsupported} · Excluidos por el filtro {excluded} |
| 2177 | Approved by you {manual} · Full Auto with proof {automatic} · Full Auto without proof {unproven} | Con tu aprobación {manual} · Modo automático con pruebas {automatic} · Modo automático sin pruebas {unproven} |
| 2178 | No linked work {n} of {ready}. Some may be songs with an orchestra. | Sin obra vinculada en {n} de {ready} grabaciones. Algunas pueden ser canciones con orquesta. |
| 2187 | Research conductors | Investigar directores |
| 2188 | No approved recordings need new performance credits. | Ninguna grabación aprobada necesita nuevos créditos de interpretación. |
| 2189 | Look up these recordings at MusicBrainz now? Only recording IDs are sent. | ¿Consultar ahora estas grabaciones en MusicBrainz? Solo se envían los identificadores de grabación. |
| 2190 | Researching conductors… | Investigando directores… |
| 2191 | Your setting keeps automatic lookups to saved answers. This lookup leaves it unchanged. | Las consultas automáticas solo usan respuestas guardadas. Esta consulta mantiene ese ajuste. |
| 2192 | Recordings needing research: {n} | Grabaciones que requieren investigación: {n} |
| 2193 | 1 · Refreshed {n} recording.<br>2 · Refreshed {n} recordings.<br>1 000 000 · Refreshed {n} recordings. | 1 · {n} grabación actualizada.<br>2 · {n} grabaciones actualizadas.<br>1 000 000 · {n} de grabaciones actualizadas. |
| 2194 | The public service may answer if the mirror is unavailable. | Si la réplica no está disponible, puede responder el servicio público. |
| 2195 | BeatNeat tries your MusicBrainz mirror first. | BeatNeat consulta primero tu réplica de MusicBrainz. |
| 2196 | Turn on online lookups and MusicBrainz in Settings, then count again. | Activa las consultas en línea y MusicBrainz en Ajustes y vuelve a contar. |
| 2197 | Choose Research conductors again to count the remaining recordings. | Vuelve a elegir Investigar directores para contar las grabaciones pendientes. |
| 2198 | The lookup stopped because the service is unavailable. | La consulta se detuvo porque el servicio no está disponible. |
| 2199 | Turn on MusicBrainz work lookups in Settings, then count again. | Activa las consultas de obras en MusicBrainz en Ajustes y vuelve a contar. |
| 2204 | {n} recordings are no longer at MusicBrainz. | {n} grabaciones ya no están en MusicBrainz. |
| 2205 | One recording is no longer at MusicBrainz. | Una grabación ya no está en MusicBrainz. |
| 2212 | 1 · {n} still needs research.<br>2 · {n} still need research.<br>1 000 000 · {n} still need research. | 1 · Queda {n} grabación por investigar.<br>2 · Quedan {n} grabaciones por investigar.<br>1 000 000 · Quedan {n} de grabaciones por investigar. |
| 2213 | Choose Preview to check the songs. | Elige Vista previa para comprobar las canciones. |
| 2218 | Albums that require copies anyway: {n} | Álbumes que siempre necesitan copias: {n} |
| 2219 | Recovery folder · Files: {files} · {size} | Carpeta de recuperación · Archivos: {files} · {size} |
| 2221 | This preview is incomplete. Preview again before renaming. | La vista previa está incompleta. Revísala de nuevo antes de renombrar. |
| 2222 | Wait for the active task to finish. | Espera a que termine la tarea en curso. |
| 2223 | Rename stopped. Check Activity for completed albums and Undo. | Se detuvo el cambio de nombres. En Actividad puedes ver los álbumes terminados y deshacer los cambios. |
| 2227 | Verify the files and refuse any occupied return path. | Verificar los archivos y rechazar cualquier ruta de vuelta ocupada. |
| 2228 | Activity keeps the record of this Undo. | Actividad guarda el registro de esta acción. |
| 2229 | 1 · {n} approved song goes back to Review.<br>2 · {n} approved songs go back to Review.<br>1 000 000 · {n} approved songs go back to Review. | 1 · {n} canción aprobada vuelve a Revisión.<br>2 · {n} canciones aprobadas vuelven a Revisión.<br>1 000 000 · {n} canciones aprobadas vuelven a Revisión. |
| 2230 | Preview skips full song reads. During Rename, one full read of the songs to move covers {size}. The first albums give the read speed for estimating time left. | La vista previa evita leer canciones completas. Al renombrar, una lectura completa de las canciones que se moverán abarca {size}. El tiempo restante se calcula según la velocidad de lectura de los primeros álbumes. |
| 2231 | At the last measured speed, that read takes {duration}. | A la última velocidad medida, la lectura tarda {duration}. |
| 2232 | Keeping copies of every song is unavailable in this preview. | En esta vista previa no se pueden guardar copias de todas las canciones. |
| 2241 | 1 · Write tags to {n} song<br>2 · Write tags to {n} songs<br>1 000 000 · Write tags to {n} songs | 1 · Escribir etiquetas en {n} canción<br>2 · Escribir etiquetas en {n} canciones<br>1 000 000 · Escribir etiquetas en {n} de canciones |
| 2242 | Each song is backed up and checked before its tags change. | Cada canción se respalda y se comprueba antes de que cambien sus etiquetas. |
| 2243 | One Undo in Activity restores the tags. | Un solo Deshacer en Actividad restaura las etiquetas. |
| 2244 | {file} · list {listed} · differs | {file} · lista {listed} · no coincide |
| 2245 | 1 · Copy album details to {n} song<br>2 · Copy album details to {n} songs<br>1 000 000 · Copy album details to {n} songs | 1 · Copiar los datos del álbum a {n} canción<br>2 · Copiar los datos del álbum a {n} canciones<br>1 000 000 · Copiar los datos del álbum a {n} de canciones |
| 2246 | Skipped, empty on the song to copy from: {fields} | Omitidos, vacíos en la canción de origen: {fields} |
| 2247 | To undo, undo the cover writes in Activity first, then the tags. | Para deshacer, deshaz primero las carátulas en Actividad y luego las etiquetas. |
| 2248 | Covers written: {covers} of {planned}. {reason} | Carátulas escritas: {covers} de {planned}. {reason} |
| 3713 | Export progress requires the active database writer. | El progreso de exportación requiere acceso de escritura a la base. |
| 3714 | Saving view preferences requires the active database writer. | Guardar las preferencias requiere acceso de escritura a la base. |
| 3715 | A saved view can include up to 40 columns. | Una vista admite hasta 40 columnas. |
| 3716 | That custom text column is already in the view. | La vista ya incluye esa columna personalizada. |
| 3717 | The saved view returned an unreadable result. | La vista devolvió un resultado ilegible. |
| 3718 | 1 · . {count} track on this page needs a custom tag index. Choose Index custom tags from the Tracks column menu.<br>2 · . {count} tracks on this page need a custom tag index. Choose Index custom tags from the Tracks column menu.<br>1 000 000 · . {count} tracks on this page need a custom tag index. Choose Index custom tags from the Tracks column menu. | 1 · . {count} pista necesita un índice de etiquetas personalizadas. Elige Indexar etiquetas personalizadas en el menú de columnas de Pistas.<br>2 · . {count} pistas necesitan un índice de etiquetas personalizadas. Elige Indexar etiquetas personalizadas en el menú de columnas de Pistas.<br>1 000 000 · . {count} de pistas necesitan un índice de etiquetas personalizadas. Elige Indexar etiquetas personalizadas en el menú de columnas de Pistas. |
| 3830 | The list could not be read | No se pudo leer la lista |
| 3831 | The check ended safely · nothing changed | La comprobación terminó de forma segura · sin cambios |
| 3832 | The comparison ended safely · nothing changed | Comparación terminada de forma segura · nada ha cambiado |
| 3833 | 1 ·  · {count} more file can't be decoded (Tools &gt; Full decode check lists them)<br>2 ·  · {count} more files can't be decoded (Tools &gt; Full decode check lists them)<br>1 000 000 ·  · {count} more files can't be decoded (Tools &gt; Full decode check lists them) | 1 ·  · {count} archivo más no se puede decodificar (Herramientas &gt; Decodificación completa)<br>2 ·  · {count} archivos más no se pueden decodificar (Herramientas &gt; Decodificación completa)<br>1 000 000 ·  · {count} de archivos más no se pueden decodificar (Herramientas &gt; Decodificación completa) |
| 3834 |  · {files} could not be read during measurement |  · No se pudieron leer al medir: {files} |
| 3835 | {files} can't be read · {copies} | No se pueden leer: {files} · {copies} |
| 3836 | 1 ·  · {count} more file failed on an older version: Retry on Home first<br>2 ·  · {count} more files failed on an older version: Retry on Home first<br>1 000 000 ·  · {count} more files failed on an older version: Retry on Home first | 1 ·  · {count} fallo más en una versión anterior: reintenta primero en Inicio<br>2 ·  · {count} fallos más en una versión anterior: reintenta primero en Inicio<br>1 000 000 ·  · {count} fallos más en una versión anterior: reintenta primero en Inicio |
| 3942 | its audio is not recorded as unreadable (fingerprint it first) | el audio no figura como ilegible (calcula primero su huella) |
| 3943 | its readable copy is gone | ya no está la copia legible |
| 3944 | the chosen copy is not one of its copies | la copia elegida no es una de sus copias |
| 3945 | the backups could not be compared (ffmpeg is not available) | no se pudieron comparar las copias de seguridad (ffmpeg no está disponible) |
| 3946 | Plex did not answer, so its ratings and plays could not be kept | Plex no respondió. No se pudieron conservar las valoraciones ni las reproducciones |
| 3947 | its readable copy is not in Plex yet; synchronize it first | la copia legible aún no está en Plex. Sincronízala primero |
| 3948 | its Plex ratings and plays could not be carried; it was kept | no se pudieron transferir las valoraciones ni las reproducciones de Plex. Se conservó el archivo |
| 3949 | Some companion files could not enter recovery. | Algunos archivos adjuntos no pudieron pasar a recuperación. |

#### Duplicados

| N.º | Inglés | Borrador en español |
| ---: | --- | --- |
| 675 | Preview the pattern again. | Vuelve a ver la vista previa del patrón. |
| 676 | Every copy is kept: no copy is marked Remove. | Se conservan todas las copias. Ninguna está marcada para quitarla. |
| 677 | The byte check failed: {detail} | Falló la comprobación de bytes: {detail} |
| 678 | Removal cancelled. All copies stay where they are. | Se canceló la eliminación. Todas las copias se quedan en su sitio. |
| 679 | The selection changed. Preview the pattern again. | La selección cambió. Vuelve a ver la vista previa del patrón. |
| 680 | {headline} Choose Continue to pick up this removal. | {headline} Elige «Continuar» para reanudar la eliminación. |
| 681 | Preview these groups again. | Vuelve a ver la vista previa de estos grupos. |
| 682 | Moved to the Recycle Bin or the recovery folder. | Los archivos están en la Papelera de reciclaje o en la carpeta de recuperación. |
| 683 | Removal cancelled · no file changed. | Se canceló la eliminación · no cambió ningún archivo. |
| 684 | The pattern has no removable groups now. | El patrón ya no tiene grupos que puedas quitar. |
| 685 | Nothing was removed. | No se quitó nada. |
| 686 | 1 · Paused after {n} removal.<br>2 · Paused after {n} removals.<br>1 000 000 · Paused after {n} removals. | 1 · En pausa tras quitar {n} copia.<br>2 · En pausa tras quitar {n} copias.<br>1 000 000 · En pausa tras quitar {n} copias. |
| 687 | The selection changed. Choose Remove to plan it again. | La selección cambió. Elige «Retirar» para volver a planificar la retirada. |
| 688 | The removal of this group could not be planned: {detail} | No se pudo planificar la eliminación de este grupo: {detail} |
| 689 | Pattern preview stopped. No copies were removed. | Se detuvo la vista previa del patrón. No se quitó ninguna copia. |
| 690 | These copies cannot be removed now. | Ahora no se pueden quitar estas copias. |
| 691 | Review the current groups and try again. | Revisa los grupos actuales y vuelve a intentarlo. |
| 692 | 1 · {n} copy stayed in place.<br>2 · {n} copies stayed in place.<br>1 000 000 · {n} copies stayed in place. | 1 · {n} copia sigue en su sitio.<br>2 · {n} copias siguen en su sitio.<br>1 000 000 · {n} copias siguen en su sitio. |
| 693 | Nothing more was changed. | No se cambió nada más. |
| 694 | Choose a different copy to keep and review the changes before removal. | Elige otra copia para conservar y revisa los cambios antes de retirar las demás. |
| 695 | 1 group keeps every copy: {words} | Un grupo conserva todas las copias: {words} |
| 696 | Check each copy is exactly as it was in the preview. | Comprobar que cada copia sigue tal y como aparece en la vista previa. |
| 697 | Recovery space checked. | Espacio de recuperación comprobado. |
| 698 | The copy you chose to keep stays in place. | La copia que elegiste conservar se queda en su sitio. |
| 699 | The reviewed album of {name} is a compilation, so it is not carried; the kept copy keeps its own tags. | El álbum revisado de {name} es una recopilación y no se transfiere. La copia que conservas mantiene sus etiquetas. |
| 700 | Record the run. | Registrar la operación. |
| 701 | Clear all filters before previewing removal for the whole pattern. | Borra todos los filtros antes de ver la retirada para todo el patrón. |
| 702 | Restores from the backup copy in {path}. | Se restaura desde la copia de seguridad en {path}. |
| 703 | Open Past removals to review, check the swaps left again and confirm them. Declining keeps the swaps paused. | Abre «Revisar retiradas anteriores», vuelve a comprobar los intercambios pendientes y confírmalos. Si no los confirmas, siguen en pausa. |
| 704 | Pause after the current swap: each swap started is finished, and the swaps not started are kept, also when you close BeatNeat. Continue checks them again and asks you to confirm them. | Pausa tras el intercambio actual. Se terminan los intercambios iniciados y se guardan los pendientes aunque cierres BeatNeat. «Continuar» vuelve a comprobarlos y te pide confirmación. |
| 705 | All {copies} copies are byte-identical. | Las {copies} copias son idénticas byte por byte. |
| 706 | The byte check stopped before it finished. | La comprobación de bytes se detuvo antes de terminar. |
| 707 | 1 · {n} changed since the scan.<br>2 · {n} changed since the scan.<br>1 000 000 · {n} changed since the scan. | 1 · {n} archivo cambió desde el análisis.<br>2 · {n} archivos cambiaron desde el análisis.<br>1 000 000 · {n} archivos cambiaron desde el análisis. |
| 708 | 1 · {n} left out: a video track, or a track list that could not be read.<br>2 · {n} left out: a video track, or a track list that could not be read.<br>1 000 000 · {n} left out: a video track, or a track list that could not be read. | 1 · Se omitió {n} archivo por una pista de vídeo o una lista de pistas ilegible.<br>2 · Se omitieron {n} archivos por una pista de vídeo o una lista de pistas ilegible.<br>1 000 000 · Se omitieron {n} archivos por una pista de vídeo o una lista de pistas ilegible. |
| 709 | 1 · {n} could not be read.<br>2 · {n} could not be read.<br>1 000 000 · {n} could not be read. | 1 · No se pudo leer {n} archivo.<br>2 · No se pudieron leer {n} archivos.<br>1 000 000 · No se pudieron leer {n} archivos. |
| 710 | 1 · {n} file with a video track was left out of Duplicates. It stays in Library and is never grouped, kept or removed as a copy of a song.<br>2 · {n} files with a video track were left out of Duplicates. They stay in Library and are never grouped, kept or removed as copies of a song.<br>1 000 000 · {n} files with a video track were left out of Duplicates. They stay in Library and are never grouped, kept or removed as copies of a song. | 1 · Se ha excluido de Duplicados {n} archivo con pista de vídeo. Sigue en la biblioteca y nunca se agrupa, conserva ni retira como copia de una canción.<br>2 · Se han excluido de Duplicados {n} archivos con pista de vídeo. Siguen en la biblioteca y nunca se agrupan, conservan ni retiran como copias de una canción.<br>1 000 000 · Se han excluido de Duplicados {n} archivos con pista de vídeo. Siguen en la biblioteca y nunca se agrupan, conservan ni retiran como copias de una canción. |
| 711 | 1 · {n} file could not be checked for a video track, so it is left out until it can be read.<br>2 · {n} files could not be checked for a video track, so they are left out until they can be read.<br>1 000 000 · {n} files could not be checked for a video track, so they are left out until they can be read. | 1 · No se pudo comprobar si {n} archivo tiene pista de vídeo. Se excluye hasta que se pueda leer.<br>2 · No se pudo comprobar si {n} archivos tienen pista de vídeo. Se excluyen hasta que se puedan leer.<br>1 000 000 · No se pudo comprobar si {n} archivos tienen pista de vídeo. Se excluyen hasta que se puedan leer. |
| 712 | Copies changed. Compare again to refresh these results.  | Las copias cambiaron. Vuelve a comparar para actualizar los resultados.  |
| 713 | The library changed during the comparison. Compare again to refresh these results. | La biblioteca cambió durante la comparación. Vuelve a comparar para actualizar los resultados. |
| 714 | The library has changed. Compare again to refresh these results. | La biblioteca cambió. Vuelve a comparar para actualizar los resultados. |
| 715 | Cancelled. Playlists are unchanged. | Cancelado. Las listas de reproducción no han cambiado. |
| 716 | Preview the playlist repair first. | Consulta primero la vista previa de la reparación de las listas. |
| 717 | 1 · {n} entry pointed at the retained copy. {stale} already present. {failed} left unchanged.<br>2 · {n} entries pointed at the retained copy. {stale} already present. {failed} left unchanged.<br>1 000 000 · {n} entries pointed at the retained copy. {stale} already present. {failed} left unchanged. | 1 · {n} entrada apunta ahora a la copia conservada. Ya presentes: {stale}. Sin cambios: {failed}.<br>2 · {n} entradas apuntan ahora a la copia conservada. Ya presentes: {stale}. Sin cambios: {failed}.<br>1 000 000 · {n} entradas apuntan ahora a la copia conservada. Ya presentes: {stale}. Sin cambios: {failed}. |
| 718 | Put the affected playlist entries back as they were before this repair. | Devolver las entradas afectadas de las listas al estado anterior a esta reparación. |
| 719 | 1 · {n} entry restored. {failed} failed.<br>2 · {n} entries restored. {failed} failed.<br>1 000 000 · {n} entries restored. {failed} failed. | 1 · {n} entrada restaurada. Fallos: {failed}.<br>2 · {n} entradas restauradas. Fallos: {failed}.<br>1 000 000 · {n} entradas restauradas. Fallos: {failed}. |
| 720 | Keep the suggested copy, as Approve in Review (A or Enter). Nothing is removed until you preview and confirm the decisions. | Conserva la copia sugerida, como al aprobar en la revisión (A o Intro). No se retira nada hasta que veas la vista previa y confirmes las decisiones. |
| 721 | No approved swap. Approve swaps from Waiting for review first. | No hay intercambios aprobados. Aprueba primero los de «Pendiente de revisión». |
| 722 | Read each playlist again and check the entry is still where the preview found it. | Volver a leer cada lista y comprobar que la entrada siga en la posición de la vista previa. |
| 723 | No playlist entry to repair · {summary}. | No hay entradas que reparar · {summary}. |
| 724 | Record the repair in Activity, so it can be undone. | Registrar la reparación en Actividad para poder deshacerla. |
| 725 | The confirmation lists the first {count}; Results lists them all. | La confirmación muestra las primeras {count} entradas. Resultados las muestra todas. |
| 726 | 1 · {n} playlist entry point to removed copies in {lists}: {replace} to point at the retained copy, {stale} stale where the playlist holds it already, {missing} retained copies not in Plex yet, {none} without a retained copy<br>2 · {n} playlist entries point to removed copies in {lists}: {replace} to point at the retained copy, {stale} stale where the playlist holds it already, {missing} retained copies not in Plex yet, {none} without a retained copy<br>1 000 000 · {n} playlist entries point to removed copies in {lists}: {replace} to point at the retained copy, {stale} stale where the playlist holds it already, {missing} retained copies not in Plex yet, {none} without a retained copy | 1 · En {lists}, {n} entrada apunta a una copia retirada. Para redirigir a la copia conservada: {replace}, ya presentes: {stale}, aún fuera de Plex: {missing}, sin copia conservada: {none}<br>2 · En {lists}, {n} entradas apuntan a copias retiradas. Para redirigir a la copia conservada: {replace}, ya presentes: {stale}, aún fuera de Plex: {missing}, sin copia conservada: {none}<br>1 000 000 · En {lists}, {n} entradas apuntan a copias retiradas. Para redirigir a la copia conservada: {replace}, ya presentes: {stale}, aún fuera de Plex: {missing}, sin copia conservada: {none} |
| 727 | 1 · {n} play carries to the kept copy<br>2 · {n} plays carry to the kept copy<br>1 000 000 · {n} plays carry to the kept copy | 1 · Se transfiere {n} reproducción a la copia conservada<br>2 · Se transfieren {n} reproducciones a la copia conservada<br>1 000 000 · Se transfieren {n} reproducciones a la copia conservada |
| 728 | A rating of {rating} carries to the kept copy | La valoración de {rating} se transfiere a la copia conservada |
| 731 | The copy in a whole album and a better loose copy are both kept; nothing is left to remove. | Se conservan tanto la copia de un álbum completo como otra copia suelta de mejor calidad. No queda nada que quitar. |
| 732 | This audit page did not reach every copy of the whole albums this group links; audit the whole library (report) to decide them. | Esta página del análisis no abarca todas las copias de los álbumes completos vinculados por el grupo. Analiza toda la biblioteca en el informe para decidir. |
| 733 | Every copy of the group belongs to a whole album that is kept whole; nothing is left to remove. | Todas las copias del grupo pertenecen a álbumes que se conservan completos. No queda nada que quitar. |
| 734 | The folded primary artists disagree. | Los nombres normalizados de los artistas principales no coinciden. |
| 735 | Comparing these files failed unexpectedly; nothing is proven. | La comparación falló de forma inesperada. No se ha demostrado nada. |
| 736 | To carry metadata or remove a copy on a network share, choose a folder in Settings → Backups and recovery → Backups and Undo → Recovery folder. | Para transferir metadatos o quitar una copia en un recurso de red compartido, elige una carpeta en Ajustes → Copias de seguridad y recuperación → Copias de seguridad y deshacer → Carpeta de recuperación. |
| 737 | The removed copy's reviewed album is a compilation. Your Duplicate copies: compilation albums setting leaves the kept copy's tags as they are. | El álbum revisado de la copia que vas a quitar es una recopilación. Tu ajuste para recopilaciones deja intactas las etiquetas de la copia que conservas. |
| 738 | The kept copy cannot receive the removed copy's reviewed metadata. | La copia que conservas no puede recibir los metadatos revisados de la copia que vas a quitar. |
| 739 | A file changed since the Library scan (size or modification time); rescan its folder. | El tamaño o la fecha de modificación de un archivo cambió desde el análisis de la biblioteca. Vuelve a analizar su carpeta. |
| 740 | Two positions of one album (different track or disc numbers): never copies of each other, even with identical audio. | Dos posiciones del mismo álbum con números de pista o de disco distintos nunca son copias entre sí, aunque el audio sea idéntico. |
| 741 | The copies are on different albums. Your Duplicate copies: albums setting limits removal to copies from the same album. | Las copias están en álbumes distintos. Tu ajuste de álbumes solo permite quitar copias del mismo álbum. |
| 742 | The durations differ by more than the tolerance. | La diferencia de duración supera la tolerancia. |
| 743 | The files' acoustic fingerprints differ enough to indicate another recording or performance. Your Duplicate copies: matching fingerprints setting keeps them apart. | Las huellas acústicas indican grabaciones o interpretaciones distintas. Tu ajuste de coincidencia de huellas mantiene los archivos separados. |
| 744 | The audit measured as many fingerprints as one audit may before these files were compared. Fingerprint the library and compare again. | Se alcanzó el máximo de huellas por análisis antes de comparar estos archivos. Calcula las huellas de la biblioteca y vuelve a comparar. |
| 745 | No group of the named files has this id now; audit again. | Ya no hay ningún grupo de estos archivos con este identificador. Repite el análisis. |
| 746 | The comparison reached the limit in Duplicate copies: audio read per audit before checking these files. | Se alcanzó el límite de lectura de audio por análisis antes de comprobar estos archivos. |
| 747 | Proofs link the files, but two of them that are not identical audio disagree on duration, version or channels; the files are not grouped. | Hay indicios que relacionan los archivos, pero dos con audio distinto difieren en duración, versión o canales. Los archivos no se agrupan. |
| 748 | The group's copies are kept or removed with their whole albums, so another kept copy cannot be chosen for it; every copy is kept. | Las copias se conservan o se quitan con sus álbumes completos. No puedes elegir otra copia para conservarla. Se conservan todas. |
| 749 | One file is mono and the other stereo. | Un archivo es mono y el otro estéreo. |
| 750 | No identical audio, fingerprint (the same, or a matching one) or reviewed recording id links the files. | Los archivos no comparten audio idéntico, huellas idénticas o coincidentes ni un identificador de grabación revisado. |
| 751 | The named files do not form a proven duplicate group. | No se ha demostrado que los archivos indicados formen un grupo de duplicados. |
| 752 | The file is not a current Library file; scan its folder first. | El archivo no figura en la biblioteca actual. Analiza primero su carpeta. |
| 753 | The group is not one of the named group&#95;ids. | El grupo no está entre los group&#95;ids indicados. |
| 754 | Your Duplicates: numbered titles setting treats numbered titles on one album or show as distinct performances unless their audio is identical. | Tu ajuste trata los títulos numerados del mismo álbum o espectáculo como interpretaciones distintas salvo que el audio sea idéntico. |
| 755 | The fingerprints show the same take in another mix (every stretch close, few matching): another recording. Your Duplicate copies: same take, another mix setting keeps both. | Las huellas muestran la misma toma con otra mezcla. Todos los fragmentos se parecen, pero pocos coinciden. Cuenta como otra grabación. Tu ajuste para mezclas distintas conserva ambas. |
| 756 | The group's proof falls short of your Duplicate copies: required proof setting. | Las pruebas del grupo no alcanzan el nivel exigido en los ajustes de copias duplicadas. |
| 757 | The files carry the same reviewed recording id, but no agreeing fingerprints confirm it as your Duplicate copies: recording proof setting requires. Fingerprint the files and compare again. | Los archivos comparten el identificador de grabación revisado, pero faltan las huellas coincidentes que exigen tus ajustes. Calcula las huellas y vuelve a comparar. |
| 758 | You marked these copies as not duplicates. | Marcaste estas copias como «No son duplicados». |
| 759 | The folded titles disagree. | Los títulos normalizados no coinciden. |
| 760 | Too many look-alike files to compare in one group. | Hay demasiados archivos similares para compararlos en un solo grupo. |
| 761 | A file of the group is not available. | Un archivo del grupo no está disponible. |
| 762 | A file could not be read to compare its audio. | No se pudo leer un archivo para comparar su audio. |
| 763 | The titles (or albums) name different versions. | Los títulos o los álbumes indican versiones distintas. |
| 764 | The file has a video track. Files with a video track are left out of Duplicates (Files with a video track in Duplicates), so it is never removed or kept as a copy; it stays in Library. | El archivo tiene una pista de vídeo. Tus ajustes excluyen estos archivos de Duplicados. No se quita ni se elige como copia y sigue en la biblioteca. |
| 765 | BeatNeat could not read this file's list of tracks, so it cannot tell whether it has a video track. It is left out until it can be checked, and it stays in Library. | BeatNeat no pudo leer la lista de pistas de este archivo para saber si incluye vídeo. Hasta que pueda comprobarlo, queda fuera de la comparación y en la biblioteca. |
| 766 | Check each recovery copy is the one the removal made. | Comprobar que cada copia de recuperación es la que se creó al quitar el archivo. |
| 767 | Verified the restored copies in their folders. | Se verificaron las copias restauradas en sus carpetas. |
| 768 | Nothing was restored. | No se restauró nada. |
| 769 | Record the restore. | Registrar la restauración. |
| 770 | 1 · Restored {n} duplicate copy.<br>2 · Restored {n} duplicate copies.<br>1 000 000 · Restored {n} duplicate copies. | 1 · Se restauró {n} copia duplicada.<br>2 · Se restauraron {n} copias duplicadas.<br>1 000 000 · Se restauraron {n} copias duplicadas. |
| 771 | Restore from Activity to bring back the copies moved to the recovery folder.  | Usa Restaurar en Actividad para recuperar las copias que se movieron a la carpeta de recuperación.  |
| 772 | Activity shows how to bring back the copies this swap removed.  | En Actividad puedes ver cómo recuperar las copias retiradas en este intercambio.  |
| 773 | {copies}: changed since you approved; not included. | {copies}: la propuesta cambió desde que la aprobaste y se ha excluido. |
| 774 | 1 · {n} approved swap changed since you approved and is not included.<br>2 · {n} approved swaps changed since you approved and are not included.<br>1 000 000 · {n} approved swaps changed since you approved and are not included. | 1 · {n} intercambio cambió desde que lo aprobaste y no se incluye.<br>2 · {n} intercambios cambiaron desde que los aprobaste y no se incluyen.<br>1 000 000 · {n} intercambios cambiaron desde que los aprobaste y no se incluyen. |
| 775 | Approve the selected swaps (changes no file until you carry them out). | Aprueba los intercambios seleccionados. No se modifica ningún archivo hasta que los realices. |
| 776 | Preview approved swaps and see which copies return or leave the Library. Activity shows how to bring back the copies that were removed. | Consulta qué copias volverán a la biblioteca o saldrán de ella al realizar los intercambios aprobados. Actividad te indica cómo recuperar las copias retiradas. |
| 777 | A swap batch can hold {limit} proposals. Start with a pilot or select rows. | Un lote admite {limit} propuestas. Empieza con una prueba o selecciona filas. |
| 778 | There are no waiting proposals in this pattern. Compare again. | No hay propuestas pendientes para este patrón. Vuelve a comparar. |
| 779 | Nothing to carry out: no approved swap still applies (find swaps again). | No hay nada que realizar. Ya no se aplica ningún intercambio aprobado. Vuelve a buscar. |
| 780 | Preview the matching swaps and see which copies move to the recovery folder. | Consulta los intercambios coincidentes y qué copias pasarían a la carpeta de recuperación. |
| 781 | 1 · paused with {n} swap left; Continue checks them again and asks you to confirm them<br>2 · paused with {n} swaps left; Continue checks them again and asks you to confirm them<br>1 000 000 · paused with {n} swaps left; Continue checks them again and asks you to confirm them | 1 · en pausa, queda {n} intercambio. «Continuar» vuelve a comprobarlo y te pide confirmación<br>2 · en pausa, quedan {n} intercambios. «Continuar» vuelve a comprobarlos y te pide confirmación<br>1 000 000 · en pausa, quedan {n} intercambios. «Continuar» vuelve a comprobarlos y te pide confirmación |
| 790 | The removal could not finish. | No se pudo terminar de quitar las copias. |
| 791 | This window is read-only while {holder} writes. Take over writing to remove copies. | Esta ventana es de solo lectura mientras {holder} escribe. Toma el control de la escritura para quitar copias. |
| 792 | This window is read-only while {holder} writes. Take over writing to resume removing copies. | Esta ventana es de solo lectura mientras {holder} escribe. Toma el control de la escritura para seguir quitando copias. |
| 793 | Available when Full Auto finishes. | Disponible cuando termine el modo automático completo. |
| 797 | Exact-byte verification failed safely. | La verificación de bytes falló de forma segura. |
| 801 | Available when Removing duplicate copies finishes. | Disponible cuando termine la retirada de duplicados. |
| 804 | Stale · file changed; refresh required | Desactualizado · el archivo cambió y hay que actualizar |
| 811 | No removal of duplicates can be undone now. | Ahora no se puede deshacer ninguna retirada de duplicados. |
| 1582 | Review eligible backups paused · {done} of {total} backup folders checked; Continue reads the records again and checks the rest | Revisión de copias aptas en pausa · {done} de {total} carpetas de copias de seguridad comprobadas. «Reanudar» vuelve a leer los registros y comprueba las demás |
| 1583 | 1. Compress: in short steps you can pause or cancel; each step is checked before it is kept. | 1. Compresión en pasos cortos que puedes pausar o cancelar. BeatNeat comprueba cada paso antes de guardarlo. |
| 1584 | 2. Schedule: the smaller copy is made at the next start, while nothing can write. | 2. Programación: BeatNeat crea la copia reducida en el siguiente arranque, mientras nadie puede escribir en la base de datos. |
| 3385 | More irregular spots than the {format} you keep. | Más puntos irregulares que el {format} que conservas. |
| 3386 | Fails its built-in damage check, unlike the {format} you keep. | No supera su comprobación de daños integrada, a diferencia del {format} que conservas. |
| 3387 | Faults count before the bit rate in your settings. | En tus ajustes, los fallos cuentan antes que la tasa de bits. |
| 3388 | The bit rate counts before faults in your settings. | En tus ajustes, la tasa de bits cuenta antes que los fallos. |
| 3389 | Its bit rate is too far below the highest one here, {rate} kbps. | Su tasa de bits queda demasiado por debajo de la más alta de aquí, {rate} kbps. |
| 3390 | Another copy here is better at this step: {step}. | En este paso hay otra copia mejor: {step}. |
| 3391 | 1 · {n} irregular spot<br>2 · {n} irregular spots<br>1 000 000 · {n} irregular spots | 1 · {n} punto irregular<br>2 · {n} puntos irregulares<br>1 000 000 · {n} de puntos irregulares |
| 3392 | Built-in check failed | Prueba integrada fallida |

#### Actividad

| N.º | Inglés | Borrador en español |
| ---: | --- | --- |
| 816 | Restore only this chunk's files from their verified backups. The row's Undo restores every chunk of the run, newest first. | Restaurar solo los archivos de esta parte desde sus copias verificadas. Deshacer en la fila restaura todas las partes de la ejecución, empezando por la más reciente. |
| 817 | {detail} A confirmation follows. | {detail} Se pedirá confirmación. |
| 818 | Undo this file with its tool's own Undo: the changed file goes to the recovery folder and the original is in its place again. A confirmation follows. | Deshacer este archivo con la función de su propia herramienta: el archivo modificado va a la carpeta de recuperación y el original vuelve a su sitio. Se pedirá confirmación. |
| 819 | Move just this matching picture to the recovery folder after confirmation. | Tras confirmar, mover solo esta imagen coincidente a la carpeta de recuperación. |
| 820 | Check the saved pictures and choose whether to undo the ones that still match. | Comprueba las imágenes guardadas y decide si quieres deshacer el guardado de las que aún coincidan. |
| 821 | Restore the original audio bytes recorded for this repair. A confirmation follows. | Restaurar los datos de audio originales registrados para esta reparación. Se pedirá confirmación. |
| 822 | Withdraw the approvals not applied yet; the proposals wait for a decision again. No file changes. | Retirar las aprobaciones aún sin aplicar. Las propuestas vuelven a quedar pendientes de decisión. No cambia ningún archivo. |
| 823 | Review the Undo for this song alone. Earlier audio repairs stay in place. | Revisar lo que se deshará solo en esta canción. Se mantienen las reparaciones de audio anteriores. |
| 824 | Preview these Review changes and put the files back newest first. | Previsualizar estos cambios de Revisión y restaurar los archivos empezando por el más reciente. |
| 825 | Verify the current image and save a recovery copy. | Verificar la imagen actual y guardar una copia de recuperación. |
| 826 | Restore and verify the previous image state. | Restaurar y verificar el estado anterior de la imagen. |
| 827 | Restore the artist image state from before this change. | Restaurar el estado de la imagen del artista anterior al cambio. |
| 828 | 1 · {n} change was interrupted and needs your choice.<br>2 · {n} changes were interrupted and need your choice.<br>1 000 000 · {n} changes were interrupted and need your choice. | 1 · Se interrumpió {n} cambio. Tienes que decidir cómo seguir.<br>2 · Se interrumpieron {n} cambios. Tienes que decidir cómo seguir.<br>1 000 000 · Se interrumpieron {n} cambios. Tienes que decidir cómo seguir. |
| 829 | Check and resolve shows each file as it is now; Details lists each one. | «Comprobar y resolver» muestra el estado actual de cada archivo. «Detalles» los enumera todos. |
| 830 | The changes of {names} were interrupted when BeatNeat stopped. | Los cambios de {names} se interrumpieron al detenerse BeatNeat. |
| 831 | See each affected file as it is now and mark what BeatNeat can't prove as resolved. No file is changed. | Revisa el estado actual de cada archivo afectado y marca como resuelto lo que BeatNeat no pueda verificar. No se modifica ningún archivo. |
| 832 | Decide the affected files again in Review; a fresh decision is needed before any write. | Vuelve a decidir sobre los archivos afectados en Revisión. Se necesita una decisión nueva antes de escribir. |
| 833 | The existing recovery: check each file and finish recording the change, or record that the original was never replaced. No media file is written. | Recuperación habitual. Se comprueba cada archivo para terminar de registrar el cambio o dejar constancia de que nunca se sustituyó el original. No se escribe en archivos multimedia. |
| 834 | “{name}” was in the middle of {kind} when BeatNeat stopped. | Al detenerse BeatNeat, estaba en curso la siguiente operación en «{name}»: {kind}. |
| 835 | Check each file still holds exactly what the Bulk Apply wrote. | Comprobar que cada archivo conserva exactamente lo escrito al aplicar el lote. |
| 836 | Check each file still holds exactly what Review wrote. | Comprobar que cada archivo conserva exactamente lo escrito en Revisión. |
| 837 | Record the counts and the files left on the batch's row in Activity. | Registrar los totales y los archivos sin restaurar en la fila del lote en Actividad. |
| 838 | Record each file's Undo in Activity. | Registrar la reversión de cada archivo en Actividad. |
| 839 | Restore it from its verified backup through its own Undo, newest first. | Deshacer cada cambio para restaurar el archivo desde su copia verificada, del más reciente al más antiguo. |
| 840 | Each file's own Undo is recorded; approve and apply a file again in Review to write it again. | Se registra la reversión de cada archivo. Para volver a escribirlo, aprueba y aplica de nuevo los cambios en Revisión. |
| 841 | Writing the covers waits for the running job to finish. | La escritura de carátulas espera a que termine la tarea en curso. |
| 842 | Writing the covers is not available in Safe Mode. | No puedes escribir carátulas en modo seguro. |
| 843 | Writing the covers waits for the tool's write to finish. | La escritura de carátulas espera a que la herramienta termine de escribir. |
| 844 | Undo waits for the running job to finish. | La restauración espera a que termine la tarea en curso. |
| 845 | Undo is not available in Safe Mode. | No puedes deshacer cambios en modo seguro. |
| 846 | Undo waits for the tool's write to finish. | La restauración espera a que la herramienta termine de escribir. |
| 847 | Undo waits for the running Undo to finish. | La restauración espera a que termine la anterior. |
| 848 | Check the file or its absence and verify the saved copy. | Comprobar el archivo o su ausencia y verificar la copia guardada. |
| 849 | Verify the folder and record the Undo in Activity. | Verificar la carpeta y registrar la reversión en Actividad. |
| 850 | Pause after the current file: the files put back so far stay put back, and the files left are kept, also when you close BeatNeat. Continue checks them again and asks you to confirm them. | Pausar después del archivo actual. Los archivos restaurados se quedan así y BeatNeat recuerda los pendientes incluso al cerrar. Al reanudar, se vuelven a comprobar y se pide confirmación. |
| 851 | Check the files the stopped Bulk Apply wrote again and confirm them. Declining keeps the Undo paused. | Volver a comprobar y confirmar los archivos escritos al aplicar el lote interrumpido. Si no confirmas, la restauración seguirá en pausa. |
| 852 | An Undo restores one recorded change's files together (a chunked run, chunk by chunk): it can't hold part-way. | Al deshacer se restauran juntos los archivos de un cambio registrado. Si la ejecución se dividió en bloques, se restaura bloque a bloque. No se puede pausar a medias. |
| 853 | An Undo of one recorded change finishes in one piece so the files are never half restored, so it can't be cancelled part-way; a chunked run's Undo ends by itself at a refusal. | Cada cambio registrado se deshace de una vez para evitar que los archivos queden a medio restaurar. No se puede cancelar a medias. En una ejecución por bloques, el proceso se detiene si se rechaza un bloque. |
| 854 | This step writes one file with a backup and checks it. It can't pause or be cancelled part-way. Activity shows what can be undone. | Este paso escribe un archivo con una copia de seguridad y lo comprueba. No se puede pausar ni cancelar a medias. Actividad muestra qué se puede deshacer. |
| 855 | Cover write cancelled. | Escritura de carátulas cancelada. |
| 856 | The waiting covers changed. Open Activity again. | Las carátulas pendientes han cambiado. Vuelve a abrir Actividad. |
| 857 | {names}. Their tags were applied, but the cover their approval saved is not in the file yet (embedding was off, the window closed first, or a file failed). The covers stay saved. | {names}. Se aplicaron las etiquetas, pero la carátula guardada al aprobar aún no está en el archivo. La incrustación estaba desactivada, la ventana se cerró antes o se produjo un error en un archivo. Las carátulas siguen guardadas. |
| 858 | Back up each file, embed the cover and verify it, one file after the other. | Crear una copia de seguridad, incrustar la carátula y verificarla, archivo por archivo. |
| 859 | The waiting covers or the write access changed meanwhile. Open Activity again. | Mientras tanto cambiaron las carátulas pendientes o el permiso de escritura. Vuelve a abrir Actividad. |
| 860 | No confirmed cover is waiting to be written. | No hay ninguna carátula confirmada pendiente de escritura. |
| 861 | Record each cover write in Activity. | Registrar cada escritura de carátula en Actividad. |
| 862 | Update the background server to confirm the cover backups. | Actualiza el servidor en segundo plano para confirmar las copias de seguridad de las carátulas. |
| 863 | Each cover write has its own Undo in Activity. | Puedes deshacer la escritura de cada carátula por separado en Actividad. |
| 864 | The write access changed meanwhile. Open Activity again. | Mientras tanto cambió el permiso de escritura. Vuelve a abrir Actividad. |
| 865 | {summary}. Undo restores the exact files and paths from verified backups. | {summary}. Deshacer restaura los archivos y las rutas exactos desde copias de seguridad verificadas. |
| 866 | Check the file is exactly as the conversion left it; a file changed since is refused. | Comprobar que el archivo está exactamente como quedó tras la conversión. Si se modificó después, se rechazará. |
| 867 | Check the file is exactly as the leveling left it; a file changed since is refused. | Comprobar que el archivo está exactamente como quedó tras la nivelación de volumen. Si se modificó después, se rechazará. |
| 868 | Record the Undo in Activity and update the library. | Registrar en Actividad que se ha deshecho y actualizar la biblioteca. |
| 869 | The changed copy stays in the recovery folder. | La copia modificada permanece en la carpeta de recuperación. |
| 870 | Check the file still matches the repaired file. | Comprobar que el archivo sigue coincidiendo con el reparado. |
| 871 | Restore the recorded original bytes and verify the file. | Restaurar los bytes originales registrados y verificar el archivo. |
| 872 | Restore the newest eligible artwork transaction from its verified backup. | Restaurar el último cambio de carátula reversible desde su copia verificada. |
| 873 | Restore every file in the newest eligible batch from verified backups. | Restaurar todos los archivos del último lote reversible desde sus copias verificadas. |
| 874 | Restore the newest eligible tag or path transaction from its verified backup. | Restaurar el último cambio reversible de etiquetas o rutas desde su copia verificada. |
| 875 | Restore every original path in the newest eligible rename transaction. | Restaurar todas las rutas originales del último cambio de nombre reversible. |
| 876 | Restores the exact verified pre-artwork backup after confirmation. | Tras confirmar, restaura la copia verificada exacta de antes del cambio de carátula. |
| 877 | Restores every file in the latest committed batch after confirmation. | Tras confirmar, restaura todos los archivos del último lote completado. |
| 878 | Restores the exact verified pre-Apply backup and original path after confirmation. | Tras confirmar, restaura la copia verificada exacta anterior a la aplicación y la ruta original. |
| 879 | Restores every original path after exact target and backup verification. | Restaura cada ruta original tras verificar exactamente el destino y la copia de seguridad. |
| 880 | Decisions and the steps of each change, in your local time. This list is a record: nothing here writes a file. | Decisiones y pasos de cada cambio, en tu hora local. Esta lista es un registro: nada de lo que hay aquí escribe un archivo. |
| 881 | Open the Recycle Bin from the Windows desktop. | Abre la Papelera de reciclaje desde el escritorio de Windows. |
| 882 | The write access changed, or another job is writing. Review Undo again. | Cambió el permiso de escritura, o hay otra tarea escribiendo. Vuelve a revisar lo que se deshará. |
| 883 | That change was undone already · nothing changed | Ese cambio ya se deshizo · sin cambios |
| 884 | The choice is no longer available. Check the folder again. | Esta opción ya no está disponible. Vuelve a comprobar la carpeta. |
| 885 | That file was undone already · nothing changed | El cambio en ese archivo ya se deshizo · sin cambios |
| 886 | The write access changed meanwhile. Check the folder again. | Mientras tanto cambió el permiso de escritura. Vuelve a comprobar la carpeta. |
| 887 | The group changed. Open Activity again. | El grupo ha cambiado. Vuelve a abrir Actividad. |
| 888 | Undo did not finish | Restauración incompleta |
| 889 | Nothing is left to undo. | No queda nada por deshacer. |
| 890 | Nothing was undone. | No se ha deshecho ningún cambio. |
| 891 | The changed file went to the recovery folder; the original is in its place. | El archivo modificado fue a la carpeta de recuperación. El original está en su sitio. |
| 892 | The write access changed meanwhile. Review the pictures again. | Mientras tanto cambió el permiso de escritura. Vuelve a revisar las imágenes. |
| 893 | The Undo preview could not start. Try again. | No se pudo iniciar la vista previa de la restauración. Vuelve a intentarlo. |
| 894 | The original file was restored and verified. | El archivo original se restauró y verificó. |
| 895 | The files came back from their backups. | Se han restaurado los archivos desde sus copias de seguridad. |
| 896 | The result could not be read. | No se pudo leer el resultado. |
| 897 | The written sidecar was moved to the recovery folder. | El archivo complementario escrito se movió a la carpeta de recuperación. |
| 898 | That song was undone already · nothing changed | El cambio en esa canción ya se deshizo · sin cambios |
| 899 | Undo could not start. Check Activity and try again. | No se pudo iniciar la restauración. Consulta Actividad y vuelve a intentarlo. |
| 900 | The write access changed meanwhile. Review Undo again. | Mientras tanto cambió el permiso de escritura. Vuelve a revisar lo que se deshará. |
| 901 | Check that the picture still matches the file that was written. | Comprobar que la imagen sigue coincidiendo con el archivo escrito. |
| 902 | Verify the album folder and record the Undo in Activity. | Verificar la carpeta del álbum y registrar la reversión en Actividad. |
| 903 | Undo this album cover change. | Deshacer este cambio de carátula de álbum. |
| 904 | The picture selection changed. Review it again in Activity. | La selección de imágenes ha cambiado. Vuelve a revisarla en Actividad. |
| 905 | Refresh cached covers in Tools &gt; Media servers &gt; Kodi after restoring or removing a picture. Scan the folder in Kodi to show an embedded picture again. | Actualiza las carátulas en caché en Herramientas &gt; Servidores multimedia &gt; Kodi tras restaurar o quitar una imagen. Analiza la carpeta en Kodi para volver a mostrar una imagen incrustada. |
| 906 | No matching pictures to undo. | No hay imágenes coincidentes que restaurar. |
| 907 | Review the remaining pictures in Activity. | Revisa las imágenes restantes en Actividad. |
| 908 | 1 · Undid {done} of {n} picture.<br>2 · Undid {done} of {n} pictures.<br>1 000 000 · Undid {done} of {n} pictures. | 1 · Cambios deshechos en {done} de {n} imagen.<br>2 · Cambios deshechos en {done} de {n} imágenes.<br>1 000 000 · Cambios deshechos en {done} de {n} imágenes. |
| 909 | No media write was attempted. | No se intentó escribir en archivos multimedia. |
| 910 | 1 · {n} requires Review.<br>2 · {n} require Review.<br>1 000 000 · {n} require Review. | 1 · {n} requiere Revisión.<br>2 · {n} requieren Revisión.<br>1 000 000 · {n} requieren Revisión. |
| 911 | Check and resolve shows each file as it is now. No file was changed during this check. | «Comprobar y resolver» muestra el estado actual de cada archivo. No se modificó ningún archivo durante la comprobación. |
| 912 | Check the file is exactly as the repair left it; a file changed since is refused. | Comprobar que el archivo está exactamente como quedó tras la reparación. Si se modificó después, se rechazará. |
| 913 | Record the Undo in Activity and read the file's facts again. | Registrar en Actividad que se ha deshecho y volver a leer los datos del archivo. |
| 914 | The repaired file stays in the recovery folder. | El archivo reparado permanece en la carpeta de recuperación. |
| 915 | See each affected file of the selected entries as it is now, and mark what BeatNeat can't prove as resolved. No file is changed. | Revisa el estado actual de cada archivo afectado por la selección y marca como resuelto lo que BeatNeat no pueda verificar. No cambia ningún archivo. |
| 916 | Check the files from older conversions, companion file changes and removals that stopped. Nothing is retried or changed. | Comprobar los archivos de conversiones, cambios de archivos asociados y eliminaciones que se interrumpieron anteriormente. No se reintenta ni se cambia nada. |
| 917 | Check a file that was written already, and show its new state in Library and Review. No music file is changed. | Comprobar un archivo que ya se escribió y mostrar su nuevo estado en Biblioteca y Revisión. No cambia ningún archivo de música. |
| 918 | 1 · Opened {matched} of {n} affected file · nothing is written before you approve it again in Review<br>2 · Opened {matched} of {n} affected files · nothing is written before you approve them again in Review<br>1 000 000 · Opened {matched} of {n} affected files · nothing is written before you approve them again in Review | 1 · {matched} de {n} archivo afectado abierto · no se escribe nada hasta que vuelvas a aprobarlo en Revisión<br>2 · {matched} de {n} archivos afectados abiertos · no se escribe nada hasta que vuelvas a aprobarlos en Revisión<br>1 000 000 · {matched} de {n} de archivos afectados abiertos · no se escribe nada hasta que vuelvas a aprobarlos en Revisión |
| 919 | Open the affected files in Review. Nothing is written before you approve it there. | Abrir en Revisión los archivos afectados. No se escribe nada hasta que lo apruebes allí. |
| 920 | 1 · For {n} selected item, BeatNeat can check the file and bring Library and Review up to date, or close a change that never wrote the file. No music file is changed.<br>2 · For {n} selected items, BeatNeat can check the files and bring Library and Review up to date, or close changes that never wrote a file. No music file is changed.<br>1 000 000 · For {n} selected items, BeatNeat can check the files and bring Library and Review up to date, or close changes that never wrote a file. No music file is changed. | 1 · Con {n} elemento seleccionado, BeatNeat puede comprobar el archivo y poner al día Biblioteca y Revisión, o cerrar un cambio que nunca llegó a escribir el archivo. No cambia ningún archivo de música.<br>2 · Con {n} elementos seleccionados, BeatNeat puede comprobar los archivos y poner al día Biblioteca y Revisión, o cerrar cambios que nunca llegaron a escribir un archivo. No cambia ningún archivo de música.<br>1 000 000 · Con {n} de elementos seleccionados, BeatNeat puede comprobar los archivos y poner al día Biblioteca y Revisión, o cerrar cambios que nunca llegaron a escribir un archivo. No cambia ningún archivo de música. |
| 921 | Putting the file back can be undone in Activity. | Puedes deshacer la restauración del archivo en Actividad. |
| 922 | The verified copies stay in the recovery folder. | Las copias verificadas se quedan en la carpeta de recuperación. |
| 923 | Record the Undo in Activity. | Registrar en Actividad que se ha deshecho. |
| 924 | Verify that the sidecar still matches the recorded write. | Verificar que el archivo complementario aún coincide con la escritura registrada. |
| 925 | Check the saved change and its backup. | Comprobar el cambio guardado y su copia de seguridad. |
| 926 | Record the Undo in Activity. | Registrar en Actividad que se ha deshecho. |
| 927 | Record both Undos in Activity. | Registrar ambas reversiones en Actividad. |
| 928 | Then undo each repair, newest first, through its own Undo: each checks the file is exactly its result before it puts the original back. | Después, deshacer cada reparación por separado, de la más reciente a la más antigua. Antes de restaurar el original se comprueba que el archivo coincide exactamente con el resultado de cada reparación. |
| 929 | Restore the file from the tag change's verified backup. | Restaurar el archivo desde la copia verificada del cambio de etiquetas. |
| 930 | Any audio repair made before this change stays in place. | Se conservan las reparaciones de audio anteriores al cambio. |
| 931 | 1 · {n} queued Apply will wait in Approved when you reopen.<br>2 · {n} queued Applies will wait in Approved when you reopen.<br>1 000 000 · {n} queued Applies will wait in Approved when you reopen. | 1 · Cuando vuelvas a abrir la aplicación, habrá {n} cambio en cola para aplicar en Aprobados.<br>2 · Cuando vuelvas a abrir la aplicación, habrá {n} cambios en cola para aplicar en Aprobados.<br>1 000 000 · Cuando vuelvas a abrir la aplicación, habrá {n} cambios en cola para aplicar en Aprobados. |
| 932 | 1 · {n} cover will wait in Review when you reopen.<br>2 · {n} covers will wait in Review when you reopen.<br>1 000 000 · {n} covers will wait in Review when you reopen. | 1 · Cuando vuelvas a abrir la aplicación, habrá {n} carátula pendiente en Revisión.<br>2 · Cuando vuelvas a abrir la aplicación, habrá {n} carátulas pendientes en Revisión.<br>1 000 000 · Cuando vuelvas a abrir la aplicación, habrá {n} carátulas pendientes en Revisión. |
| 933 | Safe Mode · online lookup, automatic processing, and media writes are disabled | Modo seguro · la consulta en línea, el procesamiento automático y la escritura en archivos multimedia están desactivados |
| 934 | Check that each file is exactly as the trim left it. | Comprobar que cada archivo está exactamente como quedó tras el recorte. |
| 935 | Record each Undo in Activity and read the file's facts again. | Registrar cada reversión en Actividad y volver a leer los datos del archivo. |
| 936 | 1 · {n} song has its original file back.<br>2 · {n} songs have their original files back.<br>1 000 000 · {n} songs have their original files back. | 1 · Se ha restaurado el archivo original de {n} canción.<br>2 · Se han restaurado los archivos originales de {n} canciones.<br>1 000 000 · Se han restaurado los archivos originales de {n} canciones. |
| 937 | The trimmed files stay in the backup folder. | Los archivos recortados permanecen en la carpeta de copias de seguridad. |
| 938 | Undo cancelled · nothing changed | Restauración cancelada · sin cambios |
| 939 | Check each file is exactly as the change left it; a file changed since is refused. | Comprobar que cada archivo sigue tal como quedó tras el cambio. Si se modificó después, se rechazará. |
| 940 | Record the Undo in Activity, which keeps both. | Registrar en Actividad que se ha deshecho. Ambas operaciones se conservan allí. |
| 941 | Put the verified copy from before the change back in place and verify it. | Restaurar la copia verificada anterior al cambio y volver a verificarla. |
| 942 | 1 · {n} file came back from its verified backup.<br>2 · {n} files came back from their verified backups.<br>1 000 000 · {n} files came back from their verified backups. | 1 · Se ha restaurado {n} archivo desde su copia verificada.<br>2 · Se han restaurado {n} archivos desde sus copias verificadas.<br>1 000 000 · Se han restaurado {n} archivos desde sus copias verificadas. |
| 943 | The files came back from their verified backups. | Se han restaurado los archivos desde sus copias verificadas. |
| 944 | The Undo stays in Activity too; the files' backups stay until backup cleanup. | Actividad también conserva la operación de deshacer. Las copias de seguridad de los archivos se conservan hasta la limpieza de copias. |
| 3264 | 1 · Kodi forgot {n} picture<br>2 · Kodi forgot {n} pictures<br>1 000 000 · Kodi forgot {n} pictures | 1 · Kodi olvidó {n} imagen<br>2 · Kodi olvidó {n} imágenes<br>1 000 000 · Kodi olvidó {n} de imágenes |
| 3265 | 1 · Gave back {n} approval<br>2 · Gave back {n} approvals<br>1 000 000 · Gave back {n} approvals | 1 · {n} aprobación restablecida<br>2 · {n} aprobaciones restablecidas<br>1 000 000 · {n} de aprobaciones restablecidas |
| 3649 | Nothing to clear: no interrupted-stage copy can be cleared now. | Ahora no se puede quitar ninguna copia interrumpida. |
| 3650 | Nothing to clear: the backup folder has no interrupted-stage copies. | No hay copias interrumpidas en la carpeta de seguridad. |
| 3651 | Available when the cleanup check finishes. | Disponible tras comprobar la limpieza. |
| 3652 | Clearing copies is off in Safe Mode. | No se pueden quitar copias en modo seguro. |
| 3653 | There is no interrupted-copies cleanup to cancel. | No hay limpieza que cancelar. |
| 3654 | The cleanup could not finish. | No se pudo terminar la limpieza. |
| 3655 | Could not update the cleanup. {detail} | No se pudo actualizar la limpieza. {detail} |
| 3656 | The preview could not be completed: {detail} | No se pudo completar la vista previa: {detail} |
| 3666 | Available after restarting outside Safe Mode. | Disponible tras reiniciar fuera del modo seguro. |
| 3667 | Choose a recovery entry to check. | Elige una entrada de recuperación para comprobarla. |
| 3668 | This recovery entry is already resolved. | Esta entrada ya está resuelta. |
| 3669 | There are no files to open in Review. | No hay archivos que abrir en Revisión. |
| 3707 | Available when the running recovery folder check finishes. | Disponible tras comprobar la carpeta de recuperación. |
| 3708 | Freeing recovery space is off in Safe Mode. | No se puede liberar espacio en modo seguro. |
| 3709 | Nothing to free with this choice. | Esta opción no libera espacio. |
| 3710 | The preview could not be completed: {detail} | No se pudo completar la vista previa: {detail} |
| 3711 | Recovery space cleanup could not finish | No se pudo completar la limpieza |

## 2. Otros textos por página (16360)

| Página | Cantidad |
| --- | ---: |
| [Inicio](../es.po) | 682 |
| [Revisión](../es.po) | 1941 |
| [Biblioteca](../es.po) | 1450 |
| [Duplicados](../es.po) | 1004 |
| [Actividad](../es.po) | 856 |
| [Herramientas](../es.po) | 6923 |
| [Estadísticas](../es.po) | 1244 |
| [Ajustes](../es.po) | 1079 |
| [Configuración inicial](../es.po) | 386 |
| [Modo automático](../es.po) | 158 |
| [Entrada](../es.po) | 4 |
| [Menús, diálogos y ayuda](../es.po) | 633 |
