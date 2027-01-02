# BeatNeat en français · Partie 2

[Consignes et sommaire de toutes les parties](fr.md)

BeatNeat remplace les champs comme `{count}` par des valeurs. Les nombres devant les variantes indiquent quand chaque forme apparaît.

## 1. Avertissements et confirmations (1603)

### À lire en premier · risque de perte de données (692)

#### Outils

| Nº | Anglais | Traduction proposée |
| ---: | --- | --- |
| 190 | Look for cleaner copies of the selected damaged MP3 and FLAC files in the mirror folders and take their audio under the files' own tags (asks first). | Rechercher dans les dossiers miroirs de meilleures copies des fichiers MP3 et FLAC endommagés sélectionnés. Utiliser leur audio après confirmation en conservant les tags d’origine. |
| 196 | Plex did not return the new playlist identity. Check its name in Plex. | Plex n’a pas renvoyé l’identifiant de la nouvelle liste. Vérifiez son nom dans Plex. |
| 198 | 1 · Leave out {n} matching track beyond the preview.<br>2 · Leave out {n} matching tracks beyond the preview.<br>1 000 000 · Leave out {n} matching tracks beyond the preview. | 1 · Écarter {n} morceau correspondant hors aperçu.<br>2 · Écarter {n} morceaux correspondants hors aperçu.<br>1 000 000 · Écarter {n} morceaux correspondants hors aperçu. |
| 199 | Remove {name} from your saved recipes? | Retirer « {name} » des recettes enregistrées ? |
| 200 | This sync can merge parts of a split album in Plex. For Various Artists albums it can also merge empty album entries left after tracks move. Plex has no automatic Undo for these merges. | La synchronisation peut fusionner les parties d’un album scindé dans Plex. Pour les albums « Various Artists », elle peut aussi fusionner les fiches d’album laissées vides après le déplacement de morceaux. Plex ne peut pas annuler automatiquement ces fusions. |
| 201 | End after the active bounded Plex request. Requests already accepted by Plex cannot be recalled. | Arrêter après la requête Plex en cours, dont la durée est limitée. Les requêtes déjà acceptées par Plex ne peuvent pas être retirées. |
| 203 | BeatNeat backs up each file and verifies the copy first. Undo needs the saved backup. | BeatNeat sauvegarde chaque fichier et vérifie la copie au préalable. Pour annuler la modification, vous devez avoir conservé la sauvegarde. |
| 205 | Also remove the identifiers of files whose former release nothing names (the Unverified rows become selectable). | Retire aussi les identifiants des fichiers dont l’ancienne édition n’est indiquée nulle part. Vous pouvez alors sélectionner les lignes non vérifiées. |
| 206 | Plex indexes a renamed file as a new item. Its playlist entries are carried to the new name, and its Plex stars, play count, collections and labels are given to the new item once Plex indexes it, unless Ratings and plays is set to leave them to Plex (then the stars and plays stay only when Plex matches it to the same track again). The file's own rating and play-count tags stay in the file. | Plex indexe le fichier renommé comme un nouvel élément. Les listes de lecture reprennent le nouveau nom. Après l’indexation, les étoiles, le nombre d’écoutes, les collections et les étiquettes Plex passent au nouvel élément. Si vous confiez les notes et écoutes à Plex, les étoiles et écoutes ne sont conservées que si Plex reconnaît le même morceau. Les tags de note et de nombre d’écoutes restent dans le fichier. |
| 207 | Each file keeps its path. BeatNeat backs it up and verifies the copy first. Undo needs the saved backup. | Chaque fichier conserve son chemin. BeatNeat le sauvegarde et vérifie la copie au préalable. Pour annuler la modification, vous devez avoir conservé la sauvegarde. |
| 208 | Synchronize Plex for the written files, then merge emptied duplicate artists. | Synchroniser Plex pour les fichiers modifiés, puis fusionner les doublons d’artistes désormais vides. |
| 209 | After the write, synchronize Plex for the written files and merge the emptied duplicate Plex artists into the one spelling. A Plex merge has no automatic Undo. | Après l’écriture, synchronise les fichiers modifiés avec Plex et fusionne les doublons d’artistes désormais vides sous le nom choisi. Cette fusion dans Plex ne peut pas être annulée automatiquement. |
| 210 | If Plex is enabled, BeatNeat updates it. Artists merged in Plex stay merged. | Si Plex est activé, BeatNeat le met à jour. Les artistes fusionnés dans Plex le restent. |
| 211 | Every file of this {operation} goes back to its verified backup from before the write: tags and paths as they were. | Chaque fichier de cette opération ({operation}) est restauré à partir de sa sauvegarde vérifiée avant l’écriture, avec ses tags et son chemin d’origine. |
| 212 | Check each file is exactly as the write left it; a file changed since is refused. | Vérifier que chaque fichier est identique à son état après l’écriture. Tout fichier modifié depuis est refusé. |
| 213 | Back up each local playlist and write its new lines. | Sauvegarder chaque liste de lecture locale et écrire ses nouvelles lignes. |
| 214 | A full-file backup is kept, so each repair can be undone. | Une sauvegarde complète du fichier est conservée pour vous permettre d’annuler chaque réparation. |
| 215 | The repair keeps the trimmed bytes for Undo. | La réparation conserve les octets retirés pour vous permettre de l’annuler. |
| 216 | The repair is one confirmed batch of verified writes: it can't pause or be cancelled part-way, and Undo reverses it. | La réparation forme un seul lot confirmé d’écritures vérifiées. Vous ne pouvez ni la mettre en pause ni l’interrompre. Une fois terminée, vous pouvez l’annuler. |
| 217 |  · cleanup waiting for {count}: both copies of the original are kept |  · nettoyages en attente : {count}. Les deux copies de l’original sont conservées |
| 218 | Each file's repair is one step with a backup and a check of the new file: it can't pause or be cancelled part-way, and Undo in Activity takes it back. | La réparation de chaque fichier forme une seule étape, avec une sauvegarde et un contrôle du nouveau fichier. Vous ne pouvez ni la mettre en pause ni l’interrompre. Vous pouvez ensuite l’annuler dans Activité. |
| 219 | 1 · The incomplete final MP3 frame of {n} file is trimmed: at most about 26 ms that cannot be decoded. Every complete frame and the tags stay byte for byte. {undo}<br>2 · The incomplete final MP3 frame of {n} files is trimmed: at most about 26 ms that cannot be decoded. Every complete frame and the tags stay byte for byte. {undo}<br>1 000 000 · The incomplete final MP3 frame of {n} files is trimmed: at most about 26 ms that cannot be decoded. Every complete frame and the tags stay byte for byte. {undo} | 1 · La dernière trame MP3 incomplète de {n} fichier est retirée, soit environ 26 ms indécodables au maximum. Les trames complètes et les tags sont conservés à l’octet près. {undo}<br>2 · La dernière trame MP3 incomplète de {n} fichiers est retirée, soit environ 26 ms indécodables au maximum par fichier. Les trames complètes et les tags sont conservés à l’octet près. {undo}<br>1 000 000 · La dernière trame MP3 incomplète de {n} fichiers est retirée, soit environ 26 ms indécodables au maximum par fichier. Les trames complètes et les tags sont conservés à l’octet près. {undo} |
| 220 | Back up each file and verify the copy. | Sauvegarder chaque fichier et vérifier la copie. |
| 234 | Another copy is in your library: {name}. It is shorter at this place, and BeatNeat can't tell which of the two is complete. Compare them before you trim. | Votre bibliothèque contient une autre copie : {name}. Elle est plus courte à cet endroit et BeatNeat ne peut pas déterminer laquelle est complète. Comparez-les avant de couper. |
| 235 | Near silence, with faint noise in it. Listen before you trim. | Presque le silence, avec un léger bruit. Écoutez avant de couper. |
| 236 | {side}: {seconds} s removed, maybe of the next song | {side} : {seconds} s retirées, peut-être du morceau suivant |
| 237 | {side}: {seconds} s removed, maybe of the previous song | {side} : {seconds} s retirées, peut-être du morceau précédent |
| 238 | BeatNeat cannot tell for certain. Listen and decide. | BeatNeat ne peut pas se prononcer avec certitude. Écoutez et décidez. |
| 240 | Restore the verified backup for the last written track or album? | Restaurer la sauvegarde vérifiée du dernier morceau ou album modifié ? |
| 241 | 1 · Write the displayed tag changes for {n} file? A verified backup of the file is kept.<br>2 · Write the displayed tag changes for {n} files? A verified backup is kept for each file.<br>1 000 000 · Write the displayed tag changes for {n} files? A verified backup is kept for each file. | 1 · Écrire les modifications affichées des tags dans {n} fichier ? Une sauvegarde vérifiée sera conservée.<br>2 · Écrire les modifications affichées des tags dans {n} fichiers ? Une sauvegarde vérifiée sera conservée pour chaque fichier.<br>1 000 000 · Écrire les modifications affichées des tags dans {n} fichiers ? Une sauvegarde vérifiée sera conservée pour chaque fichier. |
| 242 | Keep a verified copy of each original. | Conserver une copie vérifiée de chaque original. |
| 244 | Apply previewed audio leveling? | Appliquer la normalisation de l’aperçu ? |
| 245 | The original is kept in the recovery folder for Undo. | L’original est conservé dans le dossier de récupération pour permettre l’annulation. |
| 246 | This lossy re-encode loses audio quality. | Ce réencodage avec perte réduit la qualité audio. |
| 247 | Apply gain to decoded audio. Re-encoding a lossy file can reduce quality. | Applique le gain à l’audio décodé. Réencoder un fichier déjà compressé avec perte peut réduire la qualité. |
| 248 | Remove the old playback tags to keep players from applying the old gain. | Retirer les anciens tags de lecture pour empêcher les lecteurs d’appliquer l’ancien gain. |
| 251 | 1 · {n} file gets the audio of a backup copy that is the same recording and decodes with fewer errors; each file keeps its own tags and cover. The backup copies are only read.<br>2 · {n} files get the audio of a backup copy that is the same recording and decodes with fewer errors; each file keeps its own tags and cover. The backup copies are only read.<br>1 000 000 · {n} files get the audio of a backup copy that is the same recording and decodes with fewer errors; each file keeps its own tags and cover. The backup copies are only read. | 1 · {n} fichier reçoit l’audio d’une sauvegarde du même enregistrement avec moins d’erreurs de décodage. Il garde ses tags et sa pochette. Les sauvegardes sont seulement lues.<br>2 · {n} fichiers reçoivent l’audio de sauvegardes des mêmes enregistrements avec moins d’erreurs de décodage. Chaque fichier garde ses tags et sa pochette. Les sauvegardes sont seulement lues.<br>1 000 000 · {n} fichiers reçoivent l’audio de sauvegardes des mêmes enregistrements avec moins d’erreurs de décodage. Chaque fichier garde ses tags et sa pochette. Les sauvegardes sont seulement lues. |
| 252 | audio samples lie past the end of the file: the copy is cut short and its audio is lost | des échantillons audio dépassent la fin du fichier. La copie est tronquée et cette partie de l’audio est perdue |
| 253 | the damaged frames may contain sound. Use a complete copy | les trames endommagées contiennent peut-être du son. Utilisez une copie complète |
| 254 | the backup copy is another recording | la sauvegarde contient un autre enregistrement |
| 255 | 1 · encoded again · {n} sample lost<br>2 · encoded again · {n} samples lost<br>1 000 000 · encoded again · {n} samples lost | 1 · réencodage · {n} échantillon perdu<br>2 · réencodage · {n} échantillons perdus<br>1 000 000 · réencodage · {n} échantillons perdus |
| 256 | its gapless information would change | les informations de lecture en continu changeraient |
| 257 | removing the first frame could change what you hear | retirer la première trame pourrait modifier le son entendu |
| 258 | May be missing audio. Choose this file in Tools &gt; Audio files &gt; Repair MP3 duration headers to review the proposed changes. | Il manque peut-être de l’audio. Sélectionnez ce fichier dans Outils &gt; Fichiers audio &gt; Réparer les en-têtes de durée MP3 pour vérifier les modifications proposées. |
| 259 | its header describes a longer file: it may be cut short | l’en-tête indique un fichier plus long. La fin manque peut-être |
| 260 | audio appears to be missing. Replace this file with a complete copy | une partie de l’audio semble manquer. Remplacez ce fichier par une copie complète |
| 261 | Remove only the listed unplayed first frames or zero bytes and make any listed header and checksum changes. Both files must decode to identical audio. | Retirer uniquement les premières trames non lues ou les octets nuls indiqués et appliquer les modifications d’en-têtes et de sommes de contrôle indiquées. Les deux fichiers doivent produire un audio identique au décodage. |
| 262 | no backup folder is set (Settings &gt; Backups and recovery) | aucun dossier de sauvegarde défini (Paramètres &gt; Sauvegarde et récupération) |
| 263 | 1 ·  {n} repair is not finished. Activity gives the reason and the place of the original's copy in the backup folder.<br>2 ·  {n} repairs are not finished. Activity gives the reason and the place of the original's copy in the backup folder.<br>1 000 000 ·  {n} repairs are not finished. Activity gives the reason and the place of the original's copy in the backup folder. | 1 ·  {n} réparation n’est pas terminée. Activité indique pourquoi et où se trouve la copie de l’original dans le dossier de sauvegarde.<br>2 ·  {n} réparations ne sont pas terminées. Activité indique pourquoi et où se trouve la copie de l’original dans le dossier de sauvegarde.<br>1 000 000 ·  {n} réparations ne sont pas terminées. Activité indique pourquoi et où se trouve la copie de l’original dans le dossier de sauvegarde. |
| 264 | Move the original to the recovery folder and verify it, then give the repaired file its name. | Déplacer l’original dans le dossier de récupération et le vérifier, puis donner son nom au fichier réparé. |
| 265 | Remove the unplayed first frame and add {header}. | Retirer la première trame non lue et ajouter {header}. |
| 266 | Replace with {header} and a new seek table. The VBRI fields are removed. | Remplacer par {header} et une nouvelle table de recherche. Les champs VBRI seront retirés. |
| 267 | Every file verified; the originals are in the recovery folder and Undo is in Activity. | Tous les fichiers ont été vérifiés. Les originaux sont dans le dossier de récupération et l’annulation est disponible dans Activité. |
| 268 | its header describes a shorter file: listen to it first | l’en-tête indique un fichier plus court. Écoutez-le d’abord |
| 269 | May be missing audio.  | Il manque peut-être de l’audio.  |
| 270 | Remove the zero bytes. This cannot restore missing audio. | Retirer les octets nuls. Cela ne peut pas restaurer l’audio manquant. |
| 272 | Back up each original. | Sauvegarder chaque original. |
| 278 | Apply these BPM and key tags? | Appliquer ces tags de BPM et de tonalité ? |
| 281 | Keep the original in the backup folder. | Garder l’original dans le dossier de sauvegarde. |
| 282 | 1 · Trim {n} song?<br>2 · Trim {n} songs?<br>1 000 000 · Trim {n} songs? | 1 · Raccourcir {n} morceau ?<br>2 · Raccourcir {n} morceaux ?<br>1 000 000 · Raccourcir {n} morceaux ? |
| 283 | {seconds} seconds are cut off in all.  | Durée totale retirée : {seconds} secondes.  |
| 285 | 1 · {n} of them are Check it yourself: listen before you trim.<br>2 · {n} of them are Check it yourself: listen before you trim.<br>1 000 000 · {n} of them are Check it yourself: listen before you trim. | 1 · {n} morceaux portent la mention « À vérifier ». Écoutez-les avant de couper.<br>2 · {n} morceaux portent la mention « À vérifier ». Écoutez-les avant de couper.<br>1 000 000 · {n} morceaux portent la mention « À vérifier ». Écoutez-les avant de couper. |
| 286 | One of them is Check it yourself: listen before you trim. | Un morceau porte la mention « À vérifier ». Écoutez-le avant de couper. |
| 287 | Undo puts the original files back. | L’annulation rétablit les fichiers d’origine. |
| 288 | removed, and {seconds} s of it may be this song's own end | retiré, dont {seconds} s appartiennent peut-être à la fin de ce morceau |
| 289 | removed, and {seconds} s of it may be this song's own start | retiré, dont {seconds} s appartiennent peut-être au début de ce morceau |
| 290 | Put the copy in its place, under the same name. | Mettre la copie à la place de l’original, sous le même nom. |
| 291 | The songs of the last trim get their original files back. | Les morceaux de la dernière coupe retrouvent leurs fichiers d’origine. |
| 292 | Undo this trim? | Annuler cette coupe ? |
| 302 | Images sent to the Windows Recycle Bin are restored there. | Les images placées dans la Corbeille Windows sont à restaurer depuis celle-ci. |
| 304 | Undo also reverses companion images this cover write added. | L’annulation retire aussi les images annexes ajoutées lors de cette écriture. |
| 305 | 1 · Move the shared images of {n} mixed-album folder to the destinations below.<br>2 · Move the shared images of {n} mixed-album folders to the destinations below.<br>1 000 000 · Move the shared images of {n} mixed-album folders to the destinations below. | 1 · Déplacer les images partagées de {n} dossier contenant plusieurs albums vers les destinations ci-dessous.<br>2 · Déplacer les images partagées de {n} dossiers contenant plusieurs albums vers les destinations ci-dessous.<br>1 000 000 · Déplacer les images partagées de {n} dossiers contenant plusieurs albums vers les destinations ci-dessous. |
| 306 | Upload {covers} and refresh {albums}. | Envoyer {covers} et actualiser {albums}. |
| 307 | Restore the verified original files from recovery. | Restaurer les fichiers d’origine vérifiés depuis le dossier de récupération. |
| 308 | Use Undo for images in the recovery folder. Restore Recycle Bin items in Windows. | Utilisez « Annuler la modification » pour les images du dossier de récupération. Restaurez les éléments de la Corbeille dans Windows. |
| 309 | Every track is backed up and its cover is verified after writing. | Chaque morceau est sauvegardé et sa pochette vérifiée après l’écriture. |
| 310 | Undo restores the backed-up covers and removes images this write created. | L’annulation restaure les pochettes sauvegardées et retire les images créées lors de cette écriture. |
| 312 | Backup space: {warning} | Espace de sauvegarde : {warning} |
| 313 | The old pictures are not kept. These cover writes cannot be undone. | Les anciennes images ne sont pas conservées. Ces écritures de pochettes ne peuvent pas être annulées. |
| 314 | Undo can restore {retained} of {total} tracks. The other original pictures are not kept. | Morceaux récupérables par annulation : {retained} sur {total}. Les autres images d’origine ne sont pas conservées. |
| 315 | Restore each file from its verified backup and verify it. | Restaurer chaque fichier depuis sa sauvegarde vérifiée et le vérifier. |
| 316 | 1 · The {n} file this cover write changed is restored from its verified backup.<br>2 · The {n} files this cover write changed are restored from their verified backups.<br>1 000 000 · The {n} files this cover write changed are restored from their verified backups. | 1 · Le fichier modifié par cette écriture de pochette ({n}) est restauré depuis sa sauvegarde vérifiée.<br>2 · Les {n} fichiers modifiés par cette écriture de pochette sont restaurés depuis leurs sauvegardes vérifiées.<br>1 000 000 · Les {n} fichiers modifiés par cette écriture de pochette sont restaurés depuis leurs sauvegardes vérifiées. |
| 318 | 1 · The front cover is written into {n} file. Each file is backed up and verified first.<br>2 · The front cover is written into {n} files. Each file is backed up and verified first.<br>1 000 000 · The front cover is written into {n} files. Each file is backed up and verified first. | 1 · La pochette avant est écrite dans {n} fichier. Le fichier est d’abord sauvegardé et vérifié.<br>2 · La pochette avant est écrite dans {n} fichiers. Chaque fichier est d’abord sauvegardé et vérifié.<br>1 000 000 · La pochette avant est écrite dans {n} fichiers. Chaque fichier est d’abord sauvegardé et vérifié. |
| 319 | Trim the incomplete final MP3 frame before writing the cover. Undo restores both changes. | Retirer la dernière trame MP3 incomplète avant d’écrire la pochette. L’annulation rétablit les deux éléments. |
| 320 | Use the next chosen cover for every album in this audited selection. | Utiliser la prochaine pochette choisie pour tous les albums de cette sélection contrôlée. |
| 321 | Files already written stay written. If their backups are kept, Undo can still put them back. | Les fichiers déjà écrits restent modifiés. Vous pouvez encore annuler ces changements si les sauvegardes sont conservées. |
| 324 | If the cover is made smaller, keep a full-size picture in the album folder. | Si la pochette est réduite, une image en taille réelle est conservée dans le dossier de l’album. |
| 325 | The chosen picture replaces the current front cover. | L’image choisie remplace la pochette avant actuelle. |
| 326 | Each checked track gets the cover reviewed for its album. Every write is verified. | Chaque morceau coché reçoit la pochette examinée pour son album. Chaque écriture est vérifiée. |
| 327 |  The incomplete final frame is trimmed first. Undo restores it. |  La dernière trame incomplète est retirée au préalable. L’annulation la rétablit. |
| 330 | Cancelled with {n} left. Files already written stay written. | Opération annulée. Morceaux restants : {n}. Les modifications déjà enregistrées sont conservées. |
| 331 | Cancelling after the batch being written. Files already written stay written. | Annulation après le lot en cours. Les modifications déjà enregistrées sont conservées. |
| 332 | The recovery folder cannot hold the next batch's backups. | Le dossier de récupération manque de place pour les sauvegardes du prochain lot. |
| 334 | They do not fit: the repair stops at the first batch that cannot be held. | Espace insuffisant. La correction s’arrête avant le premier lot impossible à sauvegarder. |
| 335 | Only the genre changes, and the name of a track whose path is too long; every other tag and the audio stay. | Seuls le genre et le nom des fichiers dont le chemin est trop long changent. Les autres tags et l’audio restent intacts. |
| 336 | Pause after the batch being written: what was written stays, and Continue repairs the rest with the same confirmation. | Mettre en pause après le lot en cours. Les changements enregistrés sont conservés. « Reprendre » corrige le reste avec la même confirmation. |
| 337 | 1 · {n} track is renamed to fit: its path is too long to keep.<br>2 · {n} tracks are renamed to fit: their paths are too long to keep.<br>1 000 000 · {n} tracks are renamed to fit: their paths are too long to keep. | 1 · {n} morceau sera renommé car son chemin est trop long.<br>2 · {n} morceaux seront renommés car leurs chemins sont trop longs.<br>1 000 000 · {n} morceaux seront renommés car leurs chemins sont trop longs. |
| 338 | You can undo a batch in Activity while its verified backups are kept. | Vous pouvez annuler un lot dans Activité tant que ses sauvegardes vérifiées sont conservées. |
| 339 | You can undo a batch in Activity while its verified backups are kept. | Vous pouvez annuler un lot dans Activité tant que ses sauvegardes vérifiées sont conservées. |
| 340 | Restore this batch from its verified backups. | Restaurer ce lot à partir de ses sauvegardes vérifiées. |
| 341 | Back up each file and check the copy. Write and verify the genre, then record the change. | Sauvegarder chaque fichier et vérifier la copie. Écrire et vérifier le genre, puis consigner la modification. |
| 343 | Rebuild the playlist in the new order and read it back. | Recréer la liste dans le nouvel ordre, puis la relire. |
| 344 | Each removed copy's place goes to the kept copy at the same position; where the playlist holds the kept copy already, the place goes. Smartlists and media files are not touched. | La copie conservée prend la place de chaque copie retirée, à la même position. Si elle figure déjà dans la liste, l’ancienne entrée est retirée. Les Smartlists et les fichiers multimédias restent inchangés. |
| 345 | Each repaired playlist gets back exactly the order it had just before the change. A playlist changed in JRiver since is left alone. | Chaque liste réparée retrouve exactement l’ordre qu’elle avait juste avant la modification. Une liste modifiée depuis dans JRiver est laissée telle quelle. |
| 346 | Rebuild it in its saved order and read it back. | La recréer dans son ordre enregistré, puis la relire. |
| 347 | Put each removed copy whose places all moved back on JRiver's waiting changes, so its old entry can go in that separate step (only under Remove). | Remettre dans les modifications en attente de JRiver chaque copie retirée dont toutes les positions ont été réattribuées. Son ancienne entrée pourra alors être retirée à cette étape distincte (uniquement avec Retirer). |
| 348 | Replace the existing shared cover | Remplacer la pochette commune existante |
| 350 | Check each source and folder again. Back up any replaced picture. | Vérifier à nouveau chaque source et chaque dossier. Sauvegarder toute image à remplacer. |
| 351 | Move the new picture to the recovery folder. | Déplacer la nouvelle image vers le dossier de récupération. |
| 352 | Replace this folder's shared picture with the saved album cover. | Remplacer l’image commune de ce dossier par la pochette enregistrée de l’album. |
| 353 | Restore the original picture from its verified backup. | Restaurer l’image d’origine depuis sa sauvegarde vérifiée. |
| 354 | The pictures keep their own Undo in Activity. Kodi scans have no Undo. | Vous pouvez toujours annuler l’enregistrement des images dans Activité. Les analyses de Kodi sont irréversibles. |
| 355 | Verify the backups and refuse any playlist changed since the repair. | Vérifier les sauvegardes et refuser toute liste modifiée depuis la réparation. |
| 356 | Put back the original bytes of the playlists in this repair. | Rétablir à l’identique le contenu d’origine des listes de cette réparation. |
| 357 | Check the exact playlists again, keep verified backups, then replace them. | Vérifier à nouveau les listes concernées, conserver des sauvegardes vérifiées, puis remplacer les listes. |
| 358 | Removed as a duplicate, but the copy it kept is not in the Library | Retiré comme doublon. La copie conservée est absente de la bibliothèque. |
| 359 | Removed as a duplicate without a recorded kept copy | Retiré comme doublon sans trace d’une copie conservée |
| 360 | The Bulk Apply that wrote it was interrupted. Use Check and resolve in Activity first. | L’application par lot qui l’a écrit a été interrompue. Utilisez d’abord « Contrôler et résoudre » dans Activité. |
| 361 | Undo the carries its removal made (playlist entries, ratings) where all copies are back. | Quand toutes les copies sont de retour, annuler les transferts d’entrées de listes de lecture et de notes effectués lors du retrait. |
| 362 | Check each recovery copy against its removal's record and that its path is free. | Vérifier chaque copie de récupération à l’aide du relevé de retrait et s’assurer que son emplacement est libre. |
| 363 | 1 · {n} file of the same albums come back with them (Recovery: restore whole albums).<br>2 · {n} files of the same albums come back with them (Recovery: restore whole albums).<br>1 000 000 · {n} files of the same albums come back with them (Recovery: restore whole albums). | 1 · La restauration des albums entiers inclut aussi {n} fichier des mêmes albums.<br>2 · La restauration des albums entiers inclut aussi {n} fichiers des mêmes albums.<br>1 000 000 · La restauration des albums entiers inclut aussi {n} fichiers des mêmes albums. |
| 364 | 1 · {n} file comes back from the recovery folder to the place it was removed from. BeatNeat checks that it is the same file, and never writes over another one.<br>2 · {n} files come back from the recovery folder to the places they were removed from. BeatNeat checks that they are the same files, and never writes over another one.<br>1 000 000 · {n} files come back from the recovery folder to the places they were removed from. BeatNeat checks that they are the same files, and never writes over another one. | 1 · {n} fichier revient du dossier de récupération à l’endroit d’où il a été retiré. BeatNeat vérifie qu’il s’agit du même fichier et n’en écrase jamais un autre.<br>2 · {n} fichiers reviennent du dossier de récupération aux endroits d’où ils ont été retirés. BeatNeat vérifie qu’il s’agit des mêmes fichiers et n’en écrase jamais un autre.<br>1 000 000 · {n} fichiers reviennent du dossier de récupération aux endroits d’où ils ont été retirés. BeatNeat vérifie qu’il s’agit des mêmes fichiers et n’en écrase jamais un autre. |
| 365 | Save any existing sidecar to verified recovery before replacing it. | Avant le remplacement, sauvegarder tout fichier annexe existant dans l’espace de récupération et vérifier la copie. |
| 366 | Replace this sidecar after saving its existing bytes to verified recovery. | Remplacer ce fichier annexe après avoir sauvegardé et vérifié son contenu actuel dans l’espace de récupération. |
| 367 | Review the fields. Replacing the existing file keeps its verified bytes for Undo. | Vérifiez les champs. Le contenu vérifié du fichier existant sera conservé pour pouvoir annuler le remplacement. |
| 368 | The saved sidecar changed. Check its entry again before undoing it. | Le fichier annexe enregistré a changé. Vérifiez à nouveau son entrée avant d’annuler l’écriture. |
| 369 | merge into {key} | fusionner avec {key} |
| 370 | 1 · keep; merge {n} duplicate into it<br>2 · keep; merge {n} duplicates into it<br>1 000 000 · keep; merge {n} duplicates into it | 1 · conserver et y fusionner {n} doublon<br>2 · conserver et y fusionner {n} doublons<br>1 000 000 · conserver et y fusionner {n} doublons |
| 371 | Merge the duplicate albums into the primary album in Plex. | Fusionner les albums en double avec l’album principal dans Plex. |
| 372 | {duplicates} of {groups} join their primary albums in Plex ({tracks}). Tracks keep their play counts, ratings and playlist entries; the duplicate albums' own ratings and edits are not carried over. | Fusion de {duplicates} de {groups} avec leurs albums principaux dans Plex ({tracks}). Les morceaux gardent leurs compteurs de lecture, notes et entrées dans les listes de lecture. Les notes et modifications propres aux albums en double ne sont pas reprises. |
| 374 | Merge the duplicate items into the primary item, then set its title where planned. | Fusionner les doublons avec la fiche principale, puis définir son titre si le plan le prévoit. |
| 375 | The tool can't undo a merge of Plex artists: Plex doesn't bring back a merged item. Split Apart in Plex Web makes new items. BeatNeat keeps the names and Plex IDs of every merged item, for a repair by hand. | L’outil ne peut pas annuler une fusion d’artistes Plex, car Plex ne rétablit pas un élément fusionné. La commande de séparation (Split Apart) de Plex Web crée de nouveaux éléments. BeatNeat conserve les noms et les identifiants Plex de chaque élément fusionné pour une réparation manuelle. |
| 376 | Items merged: {items} · tracks kept: {tracks} · titles set: {titles}. Only Plex changes: tracks keep their play counts, ratings and playlist entries. | Éléments fusionnés : {items} · morceaux conservés : {tracks} · titres définis : {titles}. Seul Plex change. Les morceaux gardent leurs compteurs de lecture, notes et entrées dans les listes de lecture. |
| 377 | A Plex merge has no automatic Undo. | Une fusion dans Plex ne peut pas être annulée automatiquement. |
| 378 | Undo puts the earlier title, sort title and locks back. When a repair removed the match with an artist, Undo matches the item to that artist again. An item whose title changed since then needs a look first. Tracks that moved to another artist stay where their tags place them. | L’annulation rétablit l’ancien titre, l’ancien titre de tri et les verrouillages. Si une réparation a retiré l’association avec un artiste, l’annulation associe de nouveau l’élément à cet artiste. Un élément dont le titre a changé depuis doit d’abord être vérifié. Les morceaux passés à un autre artiste restent là où leurs tags les placent. |
| 379 | Every item of this repair gets its previous title, lock and agent match back. Re-filed tracks stay where their tags file them. | Chaque élément réparé retrouve son titre, son verrouillage et sa correspondance d’origine avec l’agent. Les morceaux reclassés gardent le classement indiqué par leurs tags. |
| 383 | The files already written stay written. Check Activity for available Undo actions. | Les modifications déjà enregistrées sont conservées. Consultez Activité pour voir les modifications que vous pouvez annuler. |
| 384 | The files already written stay written. | Les fichiers déjà écrits restent modifiés. |
| 385 | No more files are written. {note} | Aucun autre fichier ne sera écrit. {note} |
| 386 | Files already written stay written. Check Activity for available Undo actions. | Les modifications déjà enregistrées sont conservées. Consultez Activité pour voir les modifications que vous pouvez annuler. |
| 387 | Tools that change files use these five steps. Apply stays off until a preview has run. File Undo needs a kept backup. | Les outils qui modifient des fichiers suivent ces cinq étapes. « Appliquer » devient disponible après l’aperçu. Pour annuler une modification, il faut avoir conservé la sauvegarde. |
| 388 | Plex keeps one album per folder, so the same album in several folders, or with tags that disagree, shows several times under one artist. This tool lists each group with its cause and merges the groups that can be consolidated into their primary album in Plex. Different releases, artists or editions stay separate; media files never change, and a Plex merge has no automatic Undo. | Plex conserve un album par dossier. Si les tags diffèrent ou si plusieurs dossiers contiennent le même album, il peut apparaître plusieurs fois sous un artiste. Cet outil explique chaque groupe et fusionne les groupes compatibles avec leur album principal dans Plex. Les éditions et artistes distincts restent séparés. Les fichiers restent intacts. La fusion dans Plex ne peut pas être annulée automatiquement. |
| 389 | Clean Kodi's library of songs whose files are gone. Refresh cached covers for a replacement. For a new picture, Kodi must scan the folder. | Retire de la médiathèque de Kodi les morceaux dont le fichier a disparu. Actualisez le cache des pochettes après un remplacement. Pour une nouvelle image, Kodi doit analyser le dossier. |
| 390 | Clean removes songs whose files are gone. Refresh cached covers for a replacement. For a new picture, Kodi must scan the folder. | Le nettoyage retire les morceaux dont les fichiers ont disparu. Actualisez les pochettes en cache après un remplacement. Pour une nouvelle image, Kodi doit analyser le dossier. |
| 391 | Merge the checked duplicate items of an artist into its primary item: verified by reading Plex again, with no automatic Undo. It plans first and asks before Plex changes; media files never change. | Fusionne les doublons cochés avec la fiche principale de l’artiste. Vous voyez un aperçu avant de confirmer la modification dans Plex. L’outil relit ensuite Plex pour vérifier le résultat. Pas d’annulation automatique. Les fichiers restent intacts. |
| 1662 | 1 · Use the present version of {n} saved file from this filter?<br>2 · Use the present versions of {n} saved files from this filter?<br>1 000 000 · Use the present versions of {n} saved files from this filter? | 1 · Utiliser la version actuelle de {n} fichier enregistré dans ce filtre ?<br>2 · Utiliser les versions actuelles de {n} fichiers enregistrés dans ce filtre ?<br>1 000 000 · Utiliser les versions actuelles de {n} fichiers enregistrés dans ce filtre ? |
| 1665 | 1 · Give up the earlier record for {n} selected file?<br>2 · Give up the earlier records for {n} selected files?<br>1 000 000 · Give up the earlier records for {n} selected files? | 1 · Abandonner la référence antérieure de {n} fichier sélectionné ?<br>2 · Abandonner les références antérieures de {n} fichiers sélectionnés ?<br>1 000 000 · Abandonner les références antérieures de {n} fichiers sélectionnés ? |
| 1666 | The earlier record is given up. BeatNeat can't tell any more whether this file was damaged before. | La référence antérieure sera abandonnée. BeatNeat ne pourra plus déterminer si ce fichier était déjà endommagé. |
| 2249 | This decision has no Undo. It was made before BeatNeat kept the earlier record. | Cette décision ne peut pas être annulée. Elle a été prise avant que BeatNeat ne conserve la référence antérieure. |
| 2250 | Each cover is verified after writing. Tracks without a backup can't be undone. | Chaque pochette est vérifiée après l’écriture. Les morceaux sans sauvegarde ne peuvent pas être annulés. |
| 2708 | Written {when}: {tracks}. Each file gets back exactly what it held before. | Écrit {when} : {tracks}. Chaque fichier retrouve exactement son contenu d’avant. |
| 2709 | Earlier changes could not be read, so their Undo is missing here: {detail} | Impossible de lire les modifications antérieures. Leur annulation n’est donc pas proposée ici : {detail} |
| 2733 | Lossless gain: the audio changes, without encoding it again. | Gain sans perte : l’audio est modifié, sans réencodage. |
| 2734 | Re-encode: the audio is encoded again. | Réencodage : l’audio est encodé à nouveau. |
| 2735 | Tags only: the audio stays as it is. | Tags uniquement : l’audio reste tel quel. |
| 2740 | 1 · {n} of them also gets new loudness tags for the track and its album.<br>2 · {n} of them also get new loudness tags for the track and its album.<br>1 000 000 · {n} of them also get new loudness tags for the track and its album. | 1 · {n} d’entre eux reçoit aussi de nouveaux tags de volume pour le morceau et son album.<br>2 · {n} d’entre eux reçoivent aussi de nouveaux tags de volume pour le morceau et son album.<br>1 000 000 · {n} d’entre eux reçoivent aussi de nouveaux tags de volume pour le morceau et son album. |
| 2741 | 1 · {n} track gets a lossless gain: its audio changes, without encoding it again.<br>2 · {n} tracks get a lossless gain: their audio changes, without encoding it again.<br>1 000 000 · {n} tracks get a lossless gain: their audio changes, without encoding it again. | 1 · {n} morceau reçoit un gain sans perte : son audio est modifié, sans réencodage.<br>2 · {n} morceaux reçoivent un gain sans perte : leur audio est modifié, sans réencodage.<br>1 000 000 · {n} morceaux reçoivent un gain sans perte : leur audio est modifié, sans réencodage. |
| 2742 | 1 · {n} track is encoded again: its audio changes.<br>2 · {n} tracks are encoded again: their audio changes.<br>1 000 000 · {n} tracks are encoded again: their audio changes. | 1 · {n} morceau est réencodé : son audio est modifié.<br>2 · {n} morceaux sont réencodés : leur audio est modifié.<br>1 000 000 · {n} morceaux sont réencodés : leur audio est modifié. |
| 2743 | 1 · {n} track gets loudness tags. Its audio stays as it is.<br>2 · {n} tracks get loudness tags. Their audio stays as it is.<br>1 000 000 · {n} tracks get loudness tags. Their audio stays as it is. | 1 · {n} morceau reçoit des tags de volume. Son audio reste tel quel.<br>2 · {n} morceaux reçoivent des tags de volume. Leur audio reste tel quel.<br>1 000 000 · {n} morceaux reçoivent des tags de volume. Leur audio reste tel quel. |
| 2746 | 1 · {n} lossy file is encoded again, which loses audio quality.<br>2 · {n} lossy files are encoded again, which loses audio quality.<br>1 000 000 · {n} lossy files are encoded again, which loses audio quality. | 1 · {n} fichier avec perte est réencodé, ce qui entraîne une perte de qualité audio.<br>2 · {n} fichiers avec perte sont réencodés, ce qui entraîne une perte de qualité audio.<br>1 000 000 · {n} fichiers avec perte sont réencodés, ce qui entraîne une perte de qualité audio. |
| 2748 | 1 · {n} file becomes another file. Its original is kept for Undo.<br>2 · {n} files become other files. Their originals are kept for Undo.<br>1 000 000 · {n} files become other files. Their originals are kept for Undo. | 1 · {n} fichier devient un autre fichier. Son original est conservé pour l’annulation.<br>2 · {n} fichiers deviennent d’autres fichiers. Leurs originaux sont conservés pour l’annulation.<br>1 000 000 · {n} fichiers deviennent d’autres fichiers. Leurs originaux sont conservés pour l’annulation. |
| 2752 | 1 · {n} track gets the listed change.<br>2 · {n} tracks get the listed changes.<br>1 000 000 · {n} tracks get the listed changes. | 1 · {n} morceau reçoit la modification indiquée.<br>2 · {n} morceaux reçoivent les modifications indiquées.<br>1 000 000 · {n} morceaux reçoivent les modifications indiquées. |
| 2754 | 1 · {n} track has loudness tags for its old audio. They are removed.<br>2 · {n} tracks have loudness tags for their old audio. They are removed.<br>1 000 000 · {n} tracks have loudness tags for their old audio. They are removed. | 1 · {n} morceau a des tags de volume pour son ancien audio. Ils sont retirés.<br>2 · {n} morceaux ont des tags de volume pour leur ancien audio. Ils sont retirés.<br>1 000 000 · {n} morceaux ont des tags de volume pour leur ancien audio. Ils sont retirés. |
| 2755 | 1 · {n} track has loudness tags already. They get new values.<br>2 · {n} tracks have loudness tags already. They get new values.<br>1 000 000 · {n} tracks have loudness tags already. They get new values. | 1 · {n} morceau a déjà des tags de volume. Ils reçoivent de nouvelles valeurs.<br>2 · {n} morceaux ont déjà des tags de volume. Ils reçoivent de nouvelles valeurs.<br>1 000 000 · {n} morceaux ont déjà des tags de volume. Ils reçoivent de nouvelles valeurs. |
| 2759 | Verified backups kept. | Sauvegardes vérifiées conservées. |
| 2763 | The background server may have gone on. Look in Activity. | Le serveur en arrière-plan a peut-être continué. Consultez Activité. |
| 2775 | Each group of changes needs its own preview and confirmation. | Chaque groupe de modifications nécessite un aperçu et une confirmation distincts. |
| 2778 | Not known if it was changed. Look in Activity. | On ne sait pas s’il a été modifié. Consultez Activité. |
| 2779 | 1 · {n} file stays as it is: {detail}<br>2 · {n} files stay as they are. {detail}<br>1 000 000 · {n} files stay as they are. {detail} | 1 · {n} fichier reste tel quel : {detail}<br>2 · {n} fichiers restent tels quels. {detail}<br>1 000 000 · {n} fichiers restent tels quels. {detail} |
| 2780 | 1 · Cancelled. {n} change stays. Undo goes on with it.<br>2 · Cancelled. {n} changes stay. Undo goes on with them.<br>1 000 000 · Cancelled. {n} changes stay. Undo goes on with them. | 1 · Restauration interrompue. {n} modification reste en place. Vous pouvez encore l’annuler.<br>2 · Restauration interrompue. {n} modifications restent en place. Vous pouvez encore les annuler.<br>1 000 000 · Restauration interrompue. {n} modifications restent en place. Vous pouvez encore les annuler. |
| 2781 | 1 · {n} file gets back exactly what it held before.<br>2 · {n} files get back exactly what they held before.<br>1 000 000 · {n} files get back exactly what they held before. | 1 · {n} fichier retrouve exactement son contenu d’avant.<br>2 · {n} fichiers retrouvent exactement leur contenu d’avant.<br>1 000 000 · {n} fichiers retrouvent exactement leur contenu d’avant. |
| 2782 | You can undo this change in Activity. | Vous pouvez annuler cette modification dans Activité. |
| 2783 | Undo these changes? | Annuler ces modifications ? |
| 2785 | Cancelled. The changes already made stay made. | Annulé. Les modifications déjà effectuées sont conservées. |
| 2786 | Writing stopped before it was finished. | L’écriture s’est arrêtée avant la fin. |
| 2787 | In tests 49 of 59 suggested moods (83%) matched what listeners said. Play a few before you fill many. | Lors des tests, 49 des 59 ambiances suggérées (83 %) correspondaient à l’avis des auditeurs. Écoutez quelques morceaux avant de remplir beaucoup de tags. |
| 2788 | In tests 49 of 59 suggested moods (83%) were right | Lors des tests, 49 des 59 ambiances suggérées (83 %) étaient justes |
| 2803 | Fills empty mood tags only | Remplit uniquement les tags d’ambiance vides |
| 2804 | 1 · Filled {n} mood tag. Verified backup kept.<br>2 · Filled {n} mood tags. Verified backups kept.<br>1 000 000 · Filled {n} mood tags. Verified backups kept. | 1 · {n} tag d’ambiance rempli. Sauvegarde vérifiée conservée.<br>2 · {n} tags d’ambiance remplis. Sauvegardes vérifiées conservées.<br>1 000 000 · {n} tags d’ambiance remplis. Sauvegardes vérifiées conservées. |
| 2815 | 1 · Fill the empty mood tag of {n} track?<br>2 · Fill the empty mood tags of {n} tracks?<br>1 000 000 · Fill the empty mood tags of {n} tracks? | 1 · Remplir le tag d’ambiance vide de {n} morceau ?<br>2 · Remplir les tags d’ambiance vides de {n} morceaux ?<br>1 000 000 · Remplir les tags d’ambiance vides de {n} morceaux ? |
| 2816 | 1 · Fill {n} mood tag<br>2 · Fill {n} mood tags<br>1 000 000 · Fill {n} mood tags | 1 · Remplir {n} tag d’ambiance<br>2 · Remplir {n} tags d’ambiance<br>1 000 000 · Remplir {n} tags d’ambiance |
| 2817 | 1 · {n} track is left out<br>2 · {n} tracks are left out<br>1 000 000 · {n} tracks are left out | 1 · {n} morceau est exclu<br>2 · {n} morceaux sont exclus<br>1 000 000 · {n} morceaux sont exclus |
| 2818 | Each track gets the mood its measurement suggests: {moods}. | Chaque morceau reçoit l’ambiance que sa mesure suggère : {moods}. |
| 2819 | One Undo, here or in Activity, puts every file back, also after a restart. Verified backups are kept. | Une seule annulation, ici ou dans Activité, restaure tous les fichiers, même après un redémarrage. Des sauvegardes vérifiées sont conservées. |
| 2821 | The file has a mood tag. BeatNeat leaves it as it is. | Le fichier a un tag d’ambiance. BeatNeat le laisse tel quel. |
| 2823 | 1 · Undo the mood tag of {n} track?<br>2 · Undo the mood tags of {n} tracks?<br>1 000 000 · Undo the mood tags of {n} tracks? | 1 · Annuler le tag d’ambiance de {n} morceau ?<br>2 · Annuler les tags d’ambiance de {n} morceaux ?<br>1 000 000 · Annuler les tags d’ambiance de {n} morceaux ? |
| 2826 | 1 · {n} original file was already back.<br>2 · {n} original files were already back.<br>1 000 000 · {n} original files were already back. | 1 · {n} fichier d’origine était déjà restauré.<br>2 · {n} fichiers d’origine étaient déjà restaurés.<br>1 000 000 · {n} fichiers d’origine étaient déjà restaurés. |
| 2827 | 1 · {n} file was put back before. A later repair may have changed it. Look in Activity.<br>2 · {n} files were put back before. A later repair may have changed them. Look in Activity.<br>1 000 000 · {n} files were put back before. A later repair may have changed them. Look in Activity. | 1 · {n} fichier avait déjà été restauré. Une réparation ultérieure l’a peut-être modifié. Consultez Activité.<br>2 · {n} fichiers avaient déjà été restaurés. Une réparation ultérieure les a peut-être modifiés. Consultez Activité.<br>1 000 000 · {n} fichiers avaient déjà été restaurés. Une réparation ultérieure les a peut-être modifiés. Consultez Activité. |
| 2829 | The sound could not be matched to the original, so some of it may already be damaged. After the repair, nothing shows that any more. Listen to the song or compare it with a backup first, and tick it only if it sounds right. | Impossible de confirmer que le son correspond à l’original. Il est peut-être déjà endommagé. Après la réparation, rien ne le signalera plus. Écoutez le morceau ou comparez-le à une sauvegarde avant de le cocher, uniquement si le son est bon. |
| 2830 | Music may have been in these gaps. After the repair, nothing shows where. Listen to the song, and tick it only if it sounds complete. | Ces intervalles contenaient peut-être de la musique. Après la réparation, plus rien n’indique où. Écoutez le morceau et ne le cochez que s’il semble complet. |
| 2831 | The length tag says that the song lasts longer than what plays, so music may be missing. Listen to the song, and tick it only if it sounds complete. | D’après le tag de durée, le morceau est plus long que ce qui est lu. Il manque donc peut-être de la musique. Écoutez le morceau et ne le cochez que s’il semble complet. |
| 2832 | The file also holds about {seconds} seconds of audio in another format. After the repair, players may show {after} and stop there. Tick it only if that is the right length. | Le fichier contient aussi environ {seconds} secondes d’audio dans un autre format. Après la réparation, les lecteurs peuvent afficher {after} et s’arrêter là. Ne le cochez que si c’est la bonne durée. |
| 2833 | May lose audio. Choose the file in Tools &gt; Audio files &gt; Repair files. | Risque de perte de son. Choisissez le fichier dans Outils &gt; Fichiers audio &gt; Réparer les fichiers. |
| 2834 | Tags, covers and ratings stay. Each new file is checked before it takes the old one's place, and the original is kept. | Les tags, les pochettes et les notes sont conservés. Chaque nouveau fichier est contrôlé avant de prendre la place de l’ancien, et l’original est conservé. |
| 2835 | 1 · {n} file changed since the check and is left out.<br>2 · {n} files changed since the check and are left out.<br>1 000 000 · {n} files changed since the check and are left out. | 1 · {n} fichier a changé depuis le contrôle et est exclu.<br>2 · {n} fichiers ont changé depuis le contrôle et sont exclus.<br>1 000 000 · {n} fichiers ont changé depuis le contrôle et sont exclus. |
| 2836 | 1 · {n} file may be missing audio. You ticked it yourself. After the repair, nothing shows that any more.<br>2 · {n} files may be missing audio. You ticked them yourself. After the repair, nothing shows that any more.<br>1 000 000 · {n} files may be missing audio. You ticked them yourself. After the repair, nothing shows that any more. | 1 · Il manque peut-être du son dans {n} fichier. Vous l’avez coché vous-même. Après la réparation, plus rien ne l’indique.<br>2 · Il manque peut-être du son dans {n} fichiers. Vous les avez cochés vous-même. Après la réparation, plus rien ne l’indique.<br>1 000 000 · Il manque peut-être du son dans {n} fichiers. Vous les avez cochés vous-même. Après la réparation, plus rien ne l’indique. |
| 2837 | 1 · {n} file is no longer in the library and is left out.<br>2 · {n} files are no longer in the library and are left out.<br>1 000 000 · {n} files are no longer in the library and are left out. | 1 · {n} fichier n’est plus dans la bibliothèque et est exclu.<br>2 · {n} fichiers ne sont plus dans la bibliothèque et sont exclus.<br>1 000 000 · {n} fichiers ne sont plus dans la bibliothèque et sont exclus. |
| 2838 | Another window or program is making these repairs now. Look in Activity. | Une autre fenêtre ou un autre programme effectue ces réparations en ce moment. Consultez Activité. |
| 2839 | Stopped before it finished. Check again to see which files still need a repair. | Arrêt avant la fin. Recontrôlez pour voir quels fichiers ont encore besoin d’une réparation. |
| 2840 | 1 · {n} file could not be repaired. This repair left it as it was.<br>2 · {n} files could not be repaired. This repair left them as they were.<br>1 000 000 · {n} files could not be repaired. This repair left them as they were. | 1 · {n} fichier n’a pas pu être réparé. Cette réparation l’a laissé tel quel.<br>2 · {n} fichiers n’ont pas pu être réparés. Cette réparation les a laissés tels quels.<br>1 000 000 · {n} fichiers n’ont pas pu être réparés. Cette réparation les a laissés tels quels. |
| 2844 | 1 · The repair of {n} file is undone.<br>2 · The repairs of {n} files are undone.<br>1 000 000 · The repairs of {n} files are undone. | 1 · La réparation de {n} fichier est annulée.<br>2 · Les réparations de {n} fichiers sont annulées.<br>1 000 000 · Les réparations de {n} fichiers sont annulées. |
| 2847 | Only the first of its two repairs was made. | Seule la première de ses deux réparations a été effectuée. |
| 2848 | Its repair did not finish. Activity says why. | Sa réparation n’a pas abouti. Activité indique pourquoi. |
| 2849 | It is not known whether the file was repaired. Look in Activity. | On ne sait pas si le fichier a été réparé. Consultez Activité. |
| 2911 | {file}: may be missing audio, ticked by you | {file} : il manque peut-être du son, coché par vous |
| 2913 | The background server does not answer. It may have gone on. Look in Activity. | Le serveur en arrière-plan ne répond pas. Il a peut-être continué. Consultez Activité. |
| 2914 | {repair} (may be missing audio) | {repair} (il manque peut-être du son) |
| 2917 | Look for a complete copy in Tools &gt; Audio files &gt; Compare with backup copies. | Cherchez une copie complète dans Outils &gt; Fichiers audio &gt; Comparer aux sauvegardes. |
| 2918 | The original is kept, and Undo puts it back. | L’original est conservé et l’annulation le remet en place. |
| 2920 | 1 · {n} file got only the first of its two repairs.<br>2 · {n} files got only the first of their two repairs.<br>1 000 000 · {n} files got only the first of their two repairs. | 1 · {n} fichier n’a reçu que la première de ses deux réparations.<br>2 · {n} fichiers n’ont reçu que la première de leurs deux réparations.<br>1 000 000 · {n} fichiers n’ont reçu que la première de leurs deux réparations. |
| 2926 | 1 · {n} file was put back before and then repaired again. It is repaired now.<br>2 · {n} files were put back before and then repaired again. They are repaired now.<br>1 000 000 · {n} files were put back before and then repaired again. They are repaired now. | 1 · {n} fichier avait été restauré, puis réparé à nouveau. Il est maintenant réparé.<br>2 · {n} fichiers avaient été restaurés, puis réparés à nouveau. Ils sont maintenant réparés.<br>1 000 000 · {n} fichiers avaient été restaurés, puis réparés à nouveau. Ils sont maintenant réparés. |
| 2927 | Choose which files to check and which repairs to look for. The check only reads. Every repair keeps the tags, covers and ratings, checks the new file before it takes the old one's place, and keeps the original for Undo. | Choisissez les fichiers à contrôler et les réparations à rechercher. Le contrôle ne fait que lire. Chaque réparation conserve les tags, les pochettes et les notes, contrôle le nouveau fichier avant qu’il prenne la place de l’ancien et garde l’original pour l’annulation. |
| 2928 | 1 · Repair {n} file<br>2 · Repair {n} files<br>1 000 000 · Repair {n} files | 1 · Réparer {n} fichier<br>2 · Réparer {n} fichiers<br>1 000 000 · Réparer {n} fichiers |
| 2930 | 1 · {n} file could not be put back. Undo tries it again.<br>2 · {n} files could not be put back. Undo tries them again.<br>1 000 000 · {n} files could not be put back. Undo tries them again. | 1 · {n} fichier n’a pas pu être restauré. Relancez l’annulation pour réessayer.<br>2 · {n} fichiers n’ont pas pu être restaurés. Relancez l’annulation pour réessayer.<br>1 000 000 · {n} fichiers n’ont pas pu être restaurés. Relancez l’annulation pour réessayer. |
| 2931 | The original files come back exactly as they were. | Les fichiers d’origine reviennent exactement tels qu’ils étaient. |
| 2932 | 1 · Undo the repair of {n} file<br>2 · Undo the repair of {n} files<br>1 000 000 · Undo the repair of {n} files | 1 · Annuler la réparation de {n} fichier<br>2 · Annuler la réparation de {n} fichiers<br>1 000 000 · Annuler la réparation de {n} fichiers |
| 2933 | 1 · {n} file has a repair that did not finish. Activity says why.<br>2 · {n} files have a repair that did not finish. Activity says why.<br>1 000 000 · {n} files have a repair that did not finish. Activity says why. | 1 · La réparation de {n} fichier n’a pas abouti. Activité indique pourquoi.<br>2 · La réparation de {n} fichiers n’a pas abouti. Activité indique pourquoi.<br>1 000 000 · La réparation de {n} fichiers n’a pas abouti. Activité indique pourquoi. |
| 2934 | 1 · It is not known whether {n} file was repaired.<br>2 · It is not known whether {n} files were repaired.<br>1 000 000 · It is not known whether {n} files were repaired. | 1 · On ne sait pas si {n} fichier a été réparé.<br>2 · On ne sait pas si {n} fichiers ont été réparés.<br>1 000 000 · On ne sait pas si {n} fichiers ont été réparés. |
| 2937 | A silent extra piece at the start gives players the wrong length. The repair removes it without changing the sound. | Un silence en trop au début fausse la durée affichée. La réparation le retire sans modifier le son. |
| 2938 | Some players may skip parts of the song. Repair files rebuilds the file from the sound it can read. | Certains lecteurs risquent de sauter des passages. « Réparer les fichiers » reconstruit le fichier à partir du son lisible. |
| 2939 | {seconds} seconds of audio can't be read any more. No repair brings them back. | {seconds} secondes d’audio ne sont plus lisibles. Aucune réparation ne les rétablit. |
| 2941 | The song ends abruptly. The repair removes the broken ending. If music is missing, look for a complete copy first. | Le morceau s’arrête brusquement. La réparation retire la fin endommagée. S’il manque de la musique, cherchez d’abord une copie complète. |
| 2942 | Empty gaps interrupt this MP3. The repair removes the gaps. | Des vides interrompent ce MP3. La réparation les retire. |
| 2948 | Only tags change. Each file gets a verified backup first. | Seuls les tags changent. Une sauvegarde vérifiée de chaque fichier est d’abord créée. |
| 2954 | Only one place gave this tempo. Listen before you write it. | Un seul passage a donné ce tempo. Écoutez avant de l’écrire. |
| 2958 | 1 · Write the listed tags to {n} track?<br>2 · Write the listed tags to {n} tracks?<br>1 000 000 · Write the listed tags to {n} tracks? | 1 · Écrire les tags indiqués dans {n} morceau ?<br>2 · Écrire les tags indiqués dans {n} morceaux ?<br>1 000 000 · Écrire les tags indiqués dans {n} morceaux ? |
| 2959 | A song whose tag says something else is listed with both values. Nothing changes until you tick it and apply. | Un morceau dont le tag indique autre chose est affiché avec les deux valeurs. Rien ne change tant que vous ne l’avez pas coché et appliqué. |
| 2960 | 1 · {n} tag that has a value gets another one.<br>2 · {n} tags that have a value get another one.<br>1 000 000 · {n} tags that have a value get another one. | 1 · {n} tag déjà rempli reçoit une autre valeur.<br>2 · {n} tags déjà remplis reçoivent une autre valeur.<br>1 000 000 · {n} tags déjà remplis reçoivent une autre valeur. |
| 2965 | 1 · Undo the BPM and key tags of {n} track?<br>2 · Undo the BPM and key tags of {n} tracks?<br>1 000 000 · Undo the BPM and key tags of {n} tracks? | 1 · Annuler les tags de BPM et de tonalité de {n} morceau ?<br>2 · Annuler les tags de BPM et de tonalité de {n} morceaux ?<br>1 000 000 · Annuler les tags de BPM et de tonalité de {n} morceaux ? |
| 2968 | 1 · {n} in doubt: {file}. {detail}<br>2 · {n} in doubt. The first one is {file}. {detail}<br>1 000 000 · {n} in doubt. The first one is {file}. {detail} | 1 · {n} fichier dans un état incertain : {file}. {detail}<br>2 · {n} fichiers dans un état incertain. Le premier est {file}. {detail}<br>1 000 000 · {n} fichiers dans un état incertain. Le premier est {file}. {detail} |
| 3000 | Saving your choice did not finish: {detail} It may have been saved anyway. Check again. | L’enregistrement de votre choix n’a pas abouti : {detail} Il a peut-être été enregistré malgré tout. Recontrôlez. |
| 3001 | The action did not finish: {detail} It may have been saved anyway. Check again. | L’action n’a pas abouti : {detail} Elle a peut-être été enregistrée malgré tout. Recontrôlez. |
| 3002 | Undo can take back only a part of these changes. | L’annulation ne peut revenir que sur une partie de ces modifications. |
| 3003 | 1 · {n} file may have changed and could not be put back. Look in Activity.<br>2 · {n} files may have changed and could not be put back. Look in Activity.<br>1 000 000 · {n} files may have changed and could not be put back. Look in Activity. | 1 · {n} fichier a peut-être changé et n’a pas pu être restauré. Consultez Activité.<br>2 · {n} fichiers ont peut-être changé et n’ont pas pu être restaurés. Consultez Activité.<br>1 000 000 · {n} fichiers ont peut-être changé et n’ont pas pu être restaurés. Consultez Activité. |
| 3004 | This was cancelled in Activity before it finished. Activity shows what was done. | Cette opération a été annulée dans Activité avant la fin. Activité indique ce qui a été fait. |
| 3005 | Another program changed the album or the album artist in this file after the last scan, so it is left alone. Scan its folder, then check again. | Un autre programme a modifié l’album ou l’artiste de l’album dans ce fichier après la dernière analyse. Le fichier est donc laissé intact. Analysez son dossier, puis recontrôlez. |
| 3006 | Its new parts are joined again (no Undo) | Ses nouvelles parties sont de nouveau réunies (annulation impossible) |
| 3008 | These can be another artist, so each one waits for your tick. | Il peut s’agir d’un autre artiste. Chacun attend donc que vous le cochiez. |
| 3009 | 1 · The artist and album artist tags change in {n} file.<br>2 · The artist and album artist tags change in {n} files.<br>1 000 000 · The artist and album artist tags change in {n} files. | 1 · Les tags d’artiste et d’artiste de l’album changent dans {n} fichier.<br>2 · Les tags d’artiste et d’artiste de l’album changent dans {n} fichiers.<br>1 000 000 · Les tags d’artiste et d’artiste de l’album changent dans {n} fichiers. |
| 3010 | Plex can split an album while the names change. BeatNeat then joins its new parts again, which has no Undo. | Plex peut scinder un album pendant le changement des noms. BeatNeat réunit alors ses nouvelles parties, ce qui ne peut pas être annulé. |
| 3011 | 1 · Your spelling for {n} artist is saved as your choice, also when you cancel here.<br>2 · Your spellings for {n} artists are saved as your choice, also when you cancel here.<br>1 000 000 · Your spellings for {n} artists are saved as your choice, also when you cancel here. | 1 · Votre orthographe pour {n} artiste est enregistrée comme votre choix, même si vous annulez ici.<br>2 · Vos orthographes pour {n} artistes sont enregistrées comme vos choix, même si vous annulez ici.<br>1 000 000 · Vos orthographes pour {n} artistes sont enregistrées comme vos choix, même si vous annulez ici. |
| 3012 | 1 · Then Plex merges {n} duplicate artist with {songs}. BeatNeat can't undo a Plex merge.<br>2 · Then Plex merges {n} duplicate artists with {songs}. BeatNeat can't undo a Plex merge.<br>1 000 000 · Then Plex merges {n} duplicate artists with {songs}. BeatNeat can't undo a Plex merge. | 1 · Ensuite, Plex fusionne {n} artiste en double ({songs}). BeatNeat ne peut pas annuler une fusion dans Plex.<br>2 · Ensuite, Plex fusionne {n} artistes en double ({songs}). BeatNeat ne peut pas annuler une fusion dans Plex.<br>1 000 000 · Ensuite, Plex fusionne {n} artistes en double ({songs}). BeatNeat ne peut pas annuler une fusion dans Plex. |
| 3013 | 1 · No file is written, because your files already agree. Plex merges {n} duplicate artist with {songs}. BeatNeat can't undo a Plex merge.<br>2 · No file is written, because your files already agree. Plex merges {n} duplicate artists with {songs}. BeatNeat can't undo a Plex merge.<br>1 000 000 · No file is written, because your files already agree. Plex merges {n} duplicate artists with {songs}. BeatNeat can't undo a Plex merge. | 1 · Aucun fichier n’est écrit, car vos fichiers concordent déjà. Plex fusionne {n} artiste en double ({songs}). BeatNeat ne peut pas annuler une fusion dans Plex.<br>2 · Aucun fichier n’est écrit, car vos fichiers concordent déjà. Plex fusionne {n} artistes en double ({songs}). BeatNeat ne peut pas annuler une fusion dans Plex.<br>1 000 000 · Aucun fichier n’est écrit, car vos fichiers concordent déjà. Plex fusionne {n} artistes en double ({songs}). BeatNeat ne peut pas annuler une fusion dans Plex. |
| 3014 | 1 · {n} of them gets a new name from your template.<br>2 · {n} of them get a new name from your template.<br>1 000 000 · {n} of them get a new name from your template. | 1 · {n} d’entre eux reçoit un nouveau nom d’après votre modèle.<br>2 · {n} d’entre eux reçoivent un nouveau nom d’après votre modèle.<br>1 000 000 · {n} d’entre eux reçoivent un nouveau nom d’après votre modèle. |
| 3015 | 1 · Plex merged {n} artist. No file was written.<br>2 · Plex merged {n} artists. No file was written.<br>1 000 000 · Plex merged {n} artists. No file was written. | 1 · Plex a fusionné {n} artiste. Aucun fichier n’a été écrit.<br>2 · Plex a fusionné {n} artistes. Aucun fichier n’a été écrit.<br>1 000 000 · Plex a fusionné {n} artistes. Aucun fichier n’a été écrit. |
| 3017 | 1 · {n} file could not be written. Activity shows why.<br>2 · {n} files could not be written. Activity shows why.<br>1 000 000 · {n} files could not be written. Activity shows why. | 1 · {n} fichier n’a pas pu être écrit. Activité indique pourquoi.<br>2 · {n} fichiers n’ont pas pu être écrits. Activité indique pourquoi.<br>1 000 000 · {n} fichiers n’ont pas pu être écrits. Activité indique pourquoi. |
| 3019 | You ticked both artists, so these files take the second name: {names}. | Vous avez coché les deux artistes. Ces fichiers prennent donc le second nom : {names}. |
| 3020 | The artist that Plex keeps changed after the question. Check again to merge it. | L’artiste que Plex conserve a changé après la question. Recontrôlez pour fusionner celui-ci. |
| 3021 | 1 · {n} artist changed since this check and is left out. Check again to see it.<br>2 · {n} artists changed since this check and are left out. Check again to see them.<br>1 000 000 · {n} artists changed since this check and are left out. Check again to see them. | 1 · {n} artiste a changé depuis ce contrôle et est exclu. Recontrôlez pour le voir.<br>2 · {n} artistes ont changé depuis ce contrôle et sont exclus. Recontrôlez pour les voir.<br>1 000 000 · {n} artistes ont changé depuis ce contrôle et sont exclus. Recontrôlez pour les voir. |
| 3023 | 1 · The check got no answer from Plex, so {n} artist is left out. Check again.<br>2 · The check got no answer from Plex, so {n} artists are left out. Check again.<br>1 000 000 · The check got no answer from Plex, so {n} artists are left out. Check again. | 1 · Le contrôle n’a reçu aucune réponse de Plex. {n} artiste est donc exclu. Recontrôlez.<br>2 · Le contrôle n’a reçu aucune réponse de Plex. {n} artistes sont donc exclus. Recontrôlez.<br>1 000 000 · Le contrôle n’a reçu aucune réponse de Plex. {n} artistes sont donc exclus. Recontrôlez. |
| 3024 | Undo puts your files back. BeatNeat can't undo a merge in Plex. | L’annulation restaure vos fichiers. BeatNeat ne peut pas annuler une fusion dans Plex. |
| 3025 | 1 · Merge {n} artist in Plex<br>2 · Merge {n} artists in Plex<br>1 000 000 · Merge {n} artists in Plex | 1 · Fusionner {n} artiste dans Plex<br>2 · Fusionner {n} artistes dans Plex<br>1 000 000 · Fusionner {n} artistes dans Plex |
| 3026 | BeatNeat can't undo a merge in Plex, so this artist waits for your tick. | BeatNeat ne peut pas annuler une fusion dans Plex. Cet artiste attend donc que vous le cochiez. |
| 3028 | It wasn't in the question you confirmed. Check again to merge it. | Il ne figurait pas dans la question que vous avez confirmée. Recontrôlez pour le fusionner. |
| 3029 | With your backup setting this can't be undone, so this artist waits for your tick. | Avec votre réglage de sauvegarde, cette modification est impossible à annuler. Cet artiste attend donc que vous le cochiez. |
| 3030 | Plex has no artist with this spelling yet, so nothing joins it in this run. Check again afterwards. | Plex n’a pas encore d’artiste avec cette orthographe. Aucune fusion n’est donc possible cette fois-ci. Recontrôlez ensuite. |
| 3031 | Not merged in Plex: “{name}”. {reason} | Non fusionné dans Plex : « {name} ». {reason} |
| 3032 | 1 · Nothing was written: {n} file can't be changed now. “Show every step” says why.<br>2 · Nothing was written: {n} files can't be changed now. “Show every step” says why.<br>1 000 000 · Nothing was written: {n} files can't be changed now. “Show every step” says why. | 1 · Rien n’a été écrit : {n} fichier ne peut pas être modifié pour le moment. « Afficher chaque étape » indique pourquoi.<br>2 · Rien n’a été écrit : {n} fichiers ne peuvent pas être modifiés pour le moment. « Afficher chaque étape » indique pourquoi.<br>1 000 000 · Rien n’a été écrit : {n} fichiers ne peuvent pas être modifiés pour le moment. « Afficher chaque étape » indique pourquoi. |
| 3034 | Plex did not take over everything. “Show every step” says what. | Plex n’a pas tout repris. « Afficher chaque étape » indique ce qui manque. |
| 3035 | {names}. After the files are written they merge into one. | {names}. Une fois les fichiers écrits, ils fusionnent en un seul. |
| 3036 | It changed in Plex after the question. Check again to merge it. | Il a changé dans Plex après la question. Recontrôlez pour le fusionner. |
| 3037 | Plex did not answer, so no artist was merged there. | Plex n’a pas répondu. Aucun artiste n’y a donc été fusionné. |
| 3038 | After the files are written, Plex reads them again and merges its duplicate artists. BeatNeat can't undo a Plex merge, so those artists wait for your tick. | Une fois les fichiers écrits, Plex les relit et fusionne ses artistes en double. BeatNeat ne peut pas annuler une fusion dans Plex. Ces artistes attendent donc que vous les cochiez. |
| 3040 | BeatNeat chooses the spelling of the selected artist again. No file changes. | BeatNeat choisit de nouveau l’orthographe de l’artiste sélectionné. Aucun fichier ne change. |
| 3042 | This artist changed since the check, so the write left it out. Check again to see it. | Cet artiste a changé depuis le contrôle. L’écriture l’a donc exclu. Recontrôlez pour le voir. |
| 3044 | The check got no answer from Plex, so the write left this artist out. Check again. | Le contrôle n’a reçu aucune réponse de Plex. L’écriture a donc exclu cet artiste. Recontrôlez. |
| 3046 | Merge the duplicate artists in Plex. One that changed since is left out. | Fusionner les artistes en double dans Plex. Ceux qui ont changé depuis sont exclus. |
| 3048 | 1 · Undo restored {n} file.<br>2 · Undo restored {n} files.<br>1 000 000 · Undo restored {n} files. | 1 · L’annulation a restauré {n} fichier.<br>2 · L’annulation a restauré {n} fichiers.<br>1 000 000 · L’annulation a restauré {n} fichiers. |
| 3049 | An alias, a typo or an accent can be another artist. Tick it only when it is the same one. | Un alias, une faute de frappe ou un accent peut désigner un autre artiste. Cochez-le seulement s’il s’agit bien du même. |
| 3050 | The last write did not finish this artist. Check again to see what is left. | La dernière écriture n’a pas terminé cet artiste. Recontrôlez pour voir ce qui reste. |
| 3051 | Your files use this spelling. Plex still lists the artist more than once, so only Plex changes. | Vos fichiers utilisent cette orthographe. Plex affiche encore l’artiste plusieurs fois. Seul Plex change donc. |
| 3053 | Plex or MusicBrainz lists these as different artists, so BeatNeat keeps them apart. | Plex ou MusicBrainz les considère comme des artistes différents. BeatNeat les garde donc séparés. |
| 3055 | No track was changed. | Aucun morceau n’a été modifié. |
| 3056 | Some tracks may be changed already. Look in Activity. | Certains morceaux sont peut-être déjà modifiés. Consultez Activité. |
| 3057 | 1 · {n} track was changed before that. Activity lists it.<br>2 · {n} tracks were changed before that. Activity lists them.<br>1 000 000 · {n} tracks were changed before that. Activity lists them. | 1 · {n} morceau a été modifié avant cela. Activité l’affiche.<br>2 · {n} morceaux ont été modifiés avant cela. Activité les affiche.<br>1 000 000 · {n} morceaux ont été modifiés avant cela. Activité les affiche. |
| 3061 | Files may have changed since this check. | Des fichiers ont peut-être changé depuis ce contrôle. |
| 3063 | Nothing was written. | Rien n’a été écrit. |
| 3064 | Pause waits for the batch being written. What is written stays written. | La pause attend la fin du lot en cours d’écriture. Ce qui est écrit reste écrit. |
| 3066 | Check compares the genres of every track with your genre rules. No file changes. | Le contrôle compare les genres de chaque morceau à vos règles de genre. Aucun fichier ne change. |
| 3068 | 1 · {n} track holds a genre that can't be written, so it is left out.<br>2 · {n} tracks hold a genre that can't be written, so they are left out.<br>1 000 000 · {n} tracks hold a genre that can't be written, so they are left out. | 1 · {n} morceau contient un genre impossible à écrire et est donc exclu.<br>2 · {n} morceaux contiennent un genre impossible à écrire et sont donc exclus.<br>1 000 000 · {n} morceaux contiennent un genre impossible à écrire et sont donc exclus. |
| 3069 | Repair reads these tracks again and shows the changes before anything is written. | La correction relit ces morceaux et montre les modifications avant toute écriture. |
| 3071 | Activity can undo verified fields. | Activité permet de rétablir les champs vérifiés. |
| 3072 | Album and date are cleared | L’album et la date sont effacés |
| 3074 | Ends after the current request to Plex. It asks first. | S’arrête après la requête en cours vers Plex. Une confirmation est d’abord demandée. |
| 3075 | Cancelled. Nothing was sent to Plex. | Annulé. Rien n’a été envoyé à Plex. |
| 3076 | Cancelled. Plex keeps what it already received. | Annulé. Plex conserve ce qu’il a déjà reçu. |
| 3077 | 1 · Update Plex for {n} track<br>2 · Update Plex for {n} tracks<br>1 000 000 · Update Plex for {n} tracks | 1 · Mettre à jour {n} titre dans Plex<br>2 · Mettre à jour {n} titres dans Plex<br>1 000 000 · Mettre à jour {n} titres dans Plex |
| 3078 | 1 · {n} change in Plex, locked so Plex keeps it.<br>2 · {n} changes in Plex, locked so Plex keeps them.<br>1 000 000 · {n} changes in Plex, locked so Plex keeps them. | 1 · {n} modification dans Plex, verrouillée pour que Plex la conserve.<br>2 · {n} modifications dans Plex, verrouillées pour que Plex les conserve.<br>1 000 000 · {n} modifications dans Plex, verrouillées pour que Plex les conserve. |
| 3079 | 1 · {n} split album is merged into one.<br>2 · {n} split albums are merged, each into one.<br>1 000 000 · {n} split albums are merged, each into one. | 1 · {n} album scindé est fusionné en un seul.<br>2 · {n} albums scindés sont fusionnés, chacun en un seul.<br>1 000 000 · {n} albums scindés sont fusionnés, chacun en un seul. |
| 3080 | 1 · {n} track is not in Plex yet: BeatNeat asks Plex to scan its folder, waits, then updates it.<br>2 · {n} tracks are not in Plex yet: BeatNeat asks Plex to scan their folders, waits, then updates them.<br>1 000 000 · {n} tracks are not in Plex yet: BeatNeat asks Plex to scan their folders, waits, then updates them. | 1 · {n} morceau n’est pas encore dans Plex : BeatNeat demande à Plex d’analyser son dossier, attend, puis le met à jour.<br>2 · {n} morceaux ne sont pas encore dans Plex : BeatNeat demande à Plex d’analyser leurs dossiers, attend, puis les met à jour.<br>1 000 000 · {n} morceaux ne sont pas encore dans Plex : BeatNeat demande à Plex d’analyser leurs dossiers, attend, puis les met à jour. |
| 3081 | Only Plex changes. Your music files and Plex's own library settings stay as they are. | Seul Plex change. Vos fichiers de musique et les réglages de bibliothèque propres à Plex restent tels quels. |
| 3082 | 1 · {n} request to Plex failed.<br>2 · {n} requests to Plex failed.<br>1 000 000 · {n} requests to Plex failed. | 1 · {n} requête vers Plex a échoué.<br>2 · {n} requêtes vers Plex ont échoué.<br>1 000 000 · {n} requêtes vers Plex ont échoué. |
| 3083 | Activity shows which fields you can undo. | Activité indique quels champs vous pouvez rétablir. |
| 3085 | The update leaves these as they are. | La mise à jour les laisse tels quels. |
| 3086 | 1 · {n} split album is left out: it changed since the comparison.<br>2 · {n} split albums are left out: they changed since the comparison.<br>1 000 000 · {n} split albums are left out: they changed since the comparison. | 1 · {n} album scindé est exclu : il a changé depuis la comparaison.<br>2 · {n} albums scindés sont exclus : ils ont changé depuis la comparaison.<br>1 000 000 · {n} albums scindés sont exclus : ils ont changé depuis la comparaison. |
| 3087 | Nothing was sent to Plex. | Rien n’a été envoyé à Plex. |
| 3088 | 1 · {n} track is left out: it changed since the comparison.<br>2 · {n} tracks are left out: they changed since the comparison.<br>1 000 000 · {n} tracks are left out: they changed since the comparison. | 1 · {n} morceau est exclu : il a changé depuis la comparaison.<br>2 · {n} morceaux sont exclus : ils ont changé depuis la comparaison.<br>1 000 000 · {n} morceaux sont exclus : ils ont changé depuis la comparaison. |
| 3089 | 1 · {n} track is left out: its change is newer than the list. Compare again to see it.<br>2 · {n} tracks are left out: their changes are newer than the list. Compare again to see them.<br>1 000 000 · {n} tracks are left out: their changes are newer than the list. Compare again to see them. | 1 · {n} morceau est exclu : sa modification est plus récente que la liste. Comparez à nouveau pour la voir.<br>2 · {n} morceaux sont exclus : leurs modifications sont plus récentes que la liste. Comparez à nouveau pour les voir.<br>1 000 000 · {n} morceaux sont exclus : leurs modifications sont plus récentes que la liste. Comparez à nouveau pour les voir. |
| 3090 | 1 · {n} track is left out: it could not be compared again.<br>2 · {n} tracks are left out: they could not be compared again.<br>1 000 000 · {n} tracks are left out: they could not be compared again. | 1 · {n} morceau est exclu : il n’a pas pu être comparé à nouveau.<br>2 · {n} morceaux sont exclus : ils n’ont pas pu être comparés à nouveau.<br>1 000 000 · {n} morceaux sont exclus : ils n’ont pas pu être comparés à nouveau. |
| 3091 | Only compared: an automatic update of Plex is paused. Continue or cancel it before you update Plex here. | Comparaison uniquement : une mise à jour automatique de Plex est en pause. Reprenez-la ou annulez-la avant de mettre Plex à jour ici. |
| 3092 | 1 · Merges {n} split album. Plex has no Undo for a merge.<br>2 · Merges {n} split albums. Plex has no Undo for a merge.<br>1 000 000 · Merges {n} split albums. Plex has no Undo for a merge. | 1 · Fusionne {n} album scindé. Plex ne permet pas d’annuler une fusion.<br>2 · Fusionne {n} albums scindés. Plex ne permet pas d’annuler une fusion.<br>1 000 000 · Fusionne {n} albums scindés. Plex ne permet pas d’annuler une fusion. |
| 3093 | 1 · {n} split album is not ticked: Plex has no Undo for a merge.<br>2 · {n} split albums are not ticked: Plex has no Undo for a merge.<br>1 000 000 · {n} split albums are not ticked: Plex has no Undo for a merge. | 1 · {n} album scindé n’est pas coché : Plex ne permet pas d’annuler une fusion.<br>2 · {n} albums scindés ne sont pas cochés : Plex ne permet pas d’annuler une fusion.<br>1 000 000 · {n} albums scindés ne sont pas cochés : Plex ne permet pas d’annuler une fusion. |
| 3094 | Nothing was sent to Plex. This list is new: something changed since the last comparison. | Rien n’a été envoyé à Plex. Cette liste est nouvelle : quelque chose a changé depuis la dernière comparaison. |
| 3095 | Activity can undo verified fields and their locks. Covers and merges stay as they are. | Activité permet de rétablir les champs vérifiés et leurs verrouillages. Les pochettes et fusions sont conservées. |
| 3097 | 1 · Only some tracks of {n} album get another album or album artist, so Plex shows it apart.<br>2 · Only some tracks of {n} albums get another album or album artist, so Plex shows them apart.<br>1 000 000 · Only some tracks of {n} albums get another album or album artist, so Plex shows them apart. | 1 · Seuls certains morceaux de {n} album reçoivent un autre album ou artiste de l’album. Plex les affiche donc à part.<br>2 · Seuls certains morceaux de {n} albums reçoivent un autre album ou artiste de l’album. Plex les affiche donc à part.<br>1 000 000 · Seuls certains morceaux de {n} albums reçoivent un autre album ou artiste de l’album. Plex les affiche donc à part. |
| 3098 | Ends after the current request to Plex. Continue goes on with what is left. | S’arrête après la requête en cours vers Plex. « Reprendre » continue avec ce qui reste. |
| 3100 | 1 · An automatic update of Plex is paused with {n} file left. Continue it, or only compare: nothing is sent then.<br>2 · An automatic update of Plex is paused with {n} files left. Continue it, or only compare: nothing is sent then.<br>1 000 000 · An automatic update of Plex is paused with {n} files left. Continue it, or only compare: nothing is sent then. | 1 · Une mise à jour automatique de Plex est en pause avec {n} fichier restant. Reprenez-la ou comparez uniquement : rien n’est alors envoyé.<br>2 · Une mise à jour automatique de Plex est en pause avec {n} fichiers restants. Reprenez-la ou comparez uniquement : rien n’est alors envoyé.<br>1 000 000 · Une mise à jour automatique de Plex est en pause avec {n} fichiers restants. Reprenez-la ou comparez uniquement : rien n’est alors envoyé. |
| 3101 | Plex gets only these fields, locked so it keeps them. Your music files never change. | Plex reçoit uniquement ces champs, verrouillés pour qu’il les conserve. Vos fichiers de musique ne changent jamais. |
| 3102 | Plex only scans the folders. Your music files never change. | Plex analyse uniquement les dossiers. Vos fichiers de musique ne changent jamais. |
| 3103 | The connection to the background server was lost. It may have gone on: look in Activity, then compare again. | La connexion au serveur en arrière-plan a été perdue. Il a peut-être continué : consultez Activité, puis comparez à nouveau. |
| 3104 | Plex scans only the requested folders. | Plex analyse uniquement les dossiers demandés. |
| 3105 | BeatNeat sends only the listed fields and locks them in Plex. | BeatNeat envoie uniquement les champs affichés et les verrouille dans Plex. |
| 3106 | The update stopped before it finished, so Plex may have only some of the changes. Compare again to see what is left. | La mise à jour s’est arrêtée avant la fin. Plex n’a donc peut-être reçu qu’une partie des modifications. Comparez à nouveau pour voir ce qui reste. |
| 3108 | Plex files this track under another album. The update moves it to the album in your file: the one Plex already shows, or a new one. Tracks that are not sent stay where they are. | Plex range ce morceau dans un autre album. La mise à jour le déplace vers l’album de votre fichier : celui que Plex affiche déjà ou un nouveau. Les morceaux qui ne sont pas envoyés restent où ils sont. |
| 3110 | Your file has no value here. Your setting for blank values clears it in Plex too. | Votre fichier n’a pas de valeur ici. Votre réglage pour les valeurs vides l’efface aussi dans Plex. |
| 3112 | Plex shows something else than your file. The update sends your file's value and locks it, so Plex keeps it. | Plex affiche autre chose que votre fichier. La mise à jour envoie la valeur de votre fichier et la verrouille pour que Plex la conserve. |
| 3113 | The file or Plex changed after the comparison, so the update left this out. Compare again to see it. | Le fichier ou Plex a changé après la comparaison. La mise à jour a donc exclu cet élément. Comparez à nouveau pour le voir. |
| 3115 | 1 · Plex shows this album {n} times, with some of its tracks in each. The update merges them. Plex has no Undo for that.<br>2 · Plex shows this album {n} times, with some of its tracks in each. The update merges them. Plex has no Undo for that.<br>1 000 000 · Plex shows this album {n} times, with some of its tracks in each. The update merges them. Plex has no Undo for that. | 1 · Plex affiche cet album {n} fois, avec une partie de ses morceaux à chaque fois. La mise à jour fusionne le tout. Plex ne permet pas d’annuler cette fusion.<br>2 · Plex affiche cet album {n} fois, avec une partie de ses morceaux à chaque fois. La mise à jour fusionne le tout. Plex ne permet pas d’annuler cette fusion.<br>1 000 000 · Plex affiche cet album {n} fois, avec une partie de ses morceaux à chaque fois. La mise à jour fusionne le tout. Plex ne permet pas d’annuler cette fusion. |
| 3116 | The update did not merge this album. Show every step has the reason. | La mise à jour n’a pas fusionné cet album. « Afficher chaque étape » en indique la raison. |
| 3118 | No scan has read this whole folder yet, or a new version finds more kinds of files, so songs can be missing here. Scan it in Library, then compare again. | Aucune analyse n’a encore lu tout ce dossier, ou une nouvelle version trouve plus de types de fichiers. Il peut donc manquer des morceaux ici. Analysez-le dans Bibliothèque, puis comparez à nouveau. |
| 3123 | Not checked, because the last scan could not reach: {folders}. | Non contrôlé, car la dernière analyse n’a pas pu accéder à : {folders}. |
| 3124 | 1 · {n} file in this folder could not be read, so BeatNeat offers no cover.<br>2 · {n} files in this folder could not be read, so BeatNeat offers no cover.<br>1 000 000 · {n} files in this folder could not be read, so BeatNeat offers no cover. | 1 · {n} fichier de ce dossier n’a pas pu être lu. BeatNeat ne propose donc aucune pochette.<br>2 · {n} fichiers de ce dossier n’ont pas pu être lus. BeatNeat ne propose donc aucune pochette.<br>1 000 000 · {n} fichiers de ce dossier n’ont pas pu être lus. BeatNeat ne propose donc aucune pochette. |
| 3125 | BeatNeat could not read this folder: {reason} | BeatNeat n’a pas pu lire ce dossier : {reason} |
| 3128 | BeatNeat can't reach this library folder, so its folders were not checked. Connect it, then scan your library. | BeatNeat n’a pas accès à ce dossier de la bibliothèque. Ses sous-dossiers n’ont donc pas été contrôlés. Reconnectez-le, puis analysez votre bibliothèque. |
| 3129 | Delete did not finish. Activity shows which files were moved. | La suppression ne s’est pas terminée. Activité indique quels fichiers ont été déplacés. |
| 3130 | Restore did not finish. Activity shows which files are back. | La restauration ne s’est pas terminée. Activité indique quels fichiers ont été remis en place. |
| 3131 | Not every track checked · {count} | Morceaux pas tous contrôlés · {count} |
| 3132 | Found nothing so far. Open to check the rest: | Aucun résultat jusqu’ici. À ouvrir pour contrôler le reste : |
| 3133 | Nothing found so far. | Aucun résultat jusqu’ici. |
| 3134 | {checked} of {total} tools checked the whole library as it is now. | Outils ayant contrôlé toute la bibliothèque dans son état actuel : {checked} sur {total}. |
| 3135 | This file changed after the last scan, so it is left alone. Scan its folder, then check again. | Ce fichier a changé après la dernière analyse. Il est donc laissé intact. Analysez son dossier, puis recontrôlez. |
| 3136 | {checked} of {total} tools up to date | Outils à jour : {checked} sur {total} |
| 3137 | Not up to date: {tools}. | Pas à jour : {tools}. |
| 3138 | Nothing found so far | Aucun résultat jusqu’ici |
| 3143 | The job ended before it was done. Check again to see what is left. | L’opération s’est arrêtée avant la fin. Recontrôlez pour voir ce qui reste. |
| 3145 | The list holds the first {limit} places. The repair takes all {n}. | La liste affiche les {limit} premières positions. La réparation les traite toutes ({n}). |
| 3146 | JRiver had another address then. Continue and Undo make sure first that this is still the same JRiver library. | JRiver avait alors une autre adresse. La reprise et l’annulation vérifient d’abord qu’il s’agit toujours de la même bibliothèque JRiver. |
| 3148 | 1 · {n} playlist that changed in JRiver since stays as it is.<br>2 · {n} playlists that changed in JRiver since stay as they are.<br>1 000 000 · {n} playlists that changed in JRiver since stay as they are. | 1 · {n} liste de lecture modifiée depuis dans JRiver reste telle quelle.<br>2 · {n} listes de lecture modifiées depuis dans JRiver restent telles quelles.<br>1 000 000 · {n} listes de lecture modifiées depuis dans JRiver restent telles quelles. |
| 3149 | 1 · {n} playlist was not repaired.<br>2 · {n} playlists were not repaired.<br>1 000 000 · {n} playlists were not repaired. | 1 · {n} liste de lecture n’a pas été réparée.<br>2 · {n} listes de lecture n’ont pas été réparées.<br>1 000 000 · {n} listes de lecture n’ont pas été réparées. |
| 3150 | 1 · Rebuilt {n} playlist as it was.<br>2 · Rebuilt {n} playlists as they were.<br>1 000 000 · Rebuilt {n} playlists as they were. | 1 · {n} liste de lecture reconstituée telle qu’elle était.<br>2 · {n} listes de lecture reconstituées telles qu’elles étaient.<br>1 000 000 · {n} listes de lecture reconstituées telles qu’elles étaient. |
| 3151 | Songs are missing now in: {names} | Des morceaux manquent maintenant dans : {names} |
| 3152 | The repair of {when} stopped before it was done. | La réparation du {when} s’est arrêtée avant la fin. |
| 3153 | As before the repair | Comme avant la réparation |
| 3154 | The Undo was cancelled in Activity. Check again to see what it put back. | L’annulation de la réparation a été interrompue dans Activité. Recontrôlez pour voir ce qui a été remis en place. |
| 3155 | This repair is undone already. | Cette réparation est déjà annulée. |
| 3156 | Songs in their order | Morceaux dans leur ordre |
| 3157 | 1 · {n} place repaired<br>2 · {n} places repaired<br>1 000 000 · {n} places repaired | 1 · {n} position réparée<br>2 · {n} positions réparées<br>1 000 000 · {n} positions réparées |
| 3158 | The Undo isn't finished. Undo again to finish it. | L’annulation n’est pas terminée. Relancez-la pour la terminer. |
| 3159 | Only a part of its songs | Une partie de ses morceaux seulement |
| 3160 | The repair of {when} | La réparation du {when} |
| 3161 | Not checked, because an earlier change stopped halfway: {names}. Continue or undo that one first. | Non contrôlées, car une modification précédente s’est arrêtée en cours de route : {names}. Reprenez-la ou annulez-la d’abord. |
| 3162 | The copy at this place was removed, and the playlist holds the copy you kept already. The place goes. | La copie à cette position a été retirée et la liste contient déjà celle que vous avez conservée. La position disparaît. |
| 3163 | Clean can't leave a song out: Kodi removes every song whose file is gone. Tick them all, or don't run it. | Le nettoyage ne peut exclure aucun morceau : Kodi retire tous ceux dont le fichier a disparu. Cochez-les tous ou ne lancez pas le nettoyage. |
| 3164 | 1 · Remove {n} song from Kodi…<br>2 · Remove {n} songs from Kodi…<br>1 000 000 · Remove {n} songs from Kodi… | 1 · Retirer {n} morceau de Kodi…<br>2 · Retirer {n} morceaux de Kodi…<br>1 000 000 · Retirer {n} morceaux de Kodi… |
| 3165 | Clean is library-wide and has no Undo. Kodi removes every song whose file it can't find when Clean runs, and can't put them back: also songs beyond the ones listed here, and every song on a share that Kodi can't reach then. BeatNeat saves the ratings and plays of the listed songs only. | Le nettoyage porte sur toute la médiathèque et ne peut pas être annulé. Kodi retire chaque morceau dont il ne trouve pas le fichier au moment du nettoyage et ne peut pas le rétablir. Cela concerne aussi des morceaux absents de cette liste et tous ceux d’un partage que Kodi ne peut pas joindre à ce moment-là. BeatNeat enregistre uniquement les notes et les écoutes des morceaux de la liste. |
| 3166 | 1 · Kodi removed {n} song.<br>2 · Kodi removed {n} songs.<br>1 000 000 · Kodi removed {n} songs. | 1 · Kodi a retiré {n} morceau.<br>2 · Kodi a retiré {n} morceaux.<br>1 000 000 · Kodi a retiré {n} morceaux. |
| 3167 | Nothing is ticked for you, because there is no Undo. Clean takes all these songs or none. | Rien n’est coché d’avance, car l’annulation est impossible. Le nettoyage traite tous ces morceaux ou aucun. |
| 3168 | There is no Undo: Kodi can't put removed songs back. | Annulation impossible : Kodi ne peut pas rétablir les morceaux retirés. |
| 3171 | Ask Kodi to clean its whole library: every song whose file it can't find then, also songs that aren't listed here. | Demander à Kodi de nettoyer toute sa médiathèque : il retire tous les morceaux dont il ne trouve alors pas le fichier, y compris ceux qui ne figurent pas ici. |
| 3172 | 1 · Kodi removes {n} song from {device}, with its rating and plays. It also removes songs beyond this one if their files are gone by then, and every song on a share that Kodi can't reach then. BeatNeat saves the rating and plays of the listed song only.<br>2 · Kodi removes {n} songs from {device}, with their ratings and plays. It also removes songs beyond these if their files are gone by then, and every song on a share that Kodi can't reach then. BeatNeat saves the ratings and plays of the listed songs only.<br>1 000 000 · Kodi removes {n} songs from {device}, with their ratings and plays. It also removes songs beyond these if their files are gone by then, and every song on a share that Kodi can't reach then. BeatNeat saves the ratings and plays of the listed songs only. | 1 · Kodi retire {n} morceau de {device}, avec sa note et ses écoutes. Il retire aussi d’autres morceaux si leurs fichiers ont disparu d’ici là, ainsi que tous ceux d’un partage que Kodi ne peut pas joindre à ce moment-là. BeatNeat enregistre uniquement la note et les écoutes du morceau de la liste.<br>2 · Kodi retire {n} morceaux de {device}, avec leurs notes et leurs écoutes. Il retire aussi d’autres morceaux si leurs fichiers ont disparu d’ici là, ainsi que tous ceux d’un partage que Kodi ne peut pas joindre à ce moment-là. BeatNeat enregistre uniquement les notes et les écoutes des morceaux de la liste.<br>1 000 000 · Kodi retire {n} morceaux de {device}, avec leurs notes et leurs écoutes. Il retire aussi d’autres morceaux si leurs fichiers ont disparu d’ici là, ainsi que tous ceux d’un partage que Kodi ne peut pas joindre à ce moment-là. BeatNeat enregistre uniquement les notes et les écoutes des morceaux de la liste. |
| 3173 | I understand that Kodi's Clean has no Undo | Je comprends que le nettoyage de Kodi ne peut pas être annulé |
| 3174 | Remove the songs whose files are gone from Kodi. There is no Undo. | Retirer de Kodi les morceaux dont les fichiers ont disparu. Annulation impossible. |
| 3175 | Every folder you ticked changed since the check. Check again. | Tous les dossiers que vous avez cochés ont changé depuis le contrôle. Recontrôlez. |
| 3177 | 1 · {n} cover is left out, because its folder changed since the check: {names}.<br>2 · {n} covers are left out, because their folders changed since the check: {names}.<br>1 000 000 · {n} covers are left out, because their folders changed since the check: {names}. | 1 · {n} pochette est exclue, car son dossier a changé depuis le contrôle : {names}.<br>2 · {n} pochettes sont exclues, car leurs dossiers ont changé depuis le contrôle : {names}.<br>1 000 000 · {n} pochettes sont exclues, car leurs dossiers ont changé depuis le contrôle : {names}. |
| 3178 | 1 · Saved and verified {done} of {n} cover.<br>2 · Saved and verified {done} of {n} covers.<br>1 000 000 · Saved and verified {done} of {n} covers. | 1 · Pochettes enregistrées et vérifiées : {done} sur {n}.<br>2 · Pochettes enregistrées et vérifiées : {done} sur {n}.<br>1 000 000 · Pochettes enregistrées et vérifiées : {done} sur {n}. |
| 3179 | After that, refresh the folder in Cached pictures. Kodi shows the songs' own pictures again after it scans the folder. | Ensuite, actualisez le dossier dans « Images en cache ». Kodi réaffiche les images propres aux morceaux après avoir analysé le dossier. |
| 3180 | It is not known whether the cover was saved. Check Activity before you try again. | On ne sait pas si la pochette a été enregistrée. Consultez Activité avant de réessayer. |
| 3181 | Whole folders are gone. Tick above the list that they were really deleted, or connect their drive and check again. | Des dossiers entiers ont disparu. Confirmez au-dessus de la liste qu’ils ont vraiment été supprimés, ou reconnectez leur lecteur et recontrôlez. |
| 3182 | Is a drive off? Then connect it and check again: Kodi can't put these songs back. | Un lecteur est-il éteint ? Dans ce cas, reconnectez-le et recontrôlez : Kodi ne peut pas rétablir ces morceaux. |
| 3185 | This folder was really deleted | Ce dossier a vraiment été supprimé |
| 3186 | These folders were really deleted | Ces dossiers ont vraiment été supprimés |
| 3187 | 1 · No files found at Kodi's paths in {n} folder. Check the folder and its drive.<br>2 · No files found at Kodi's paths in {n} folders. Check the folders and their drives.<br>1 000 000 · No files found at Kodi's paths in {n} folders. Check the folders and their drives. | 1 · Aucun fichier trouvé aux chemins de Kodi dans {n} dossier. Vérifiez le dossier et le disque.<br>2 · Aucun fichier trouvé aux chemins de Kodi dans {n} dossiers. Vérifiez les dossiers et les disques.<br>1 000 000 · Aucun fichier trouvé aux chemins de Kodi dans {n} dossiers. Vérifiez les dossiers et les disques. |
| 3190 | 1 · No files found at Kodi's paths in {n} small folder ({songs}). Check the folder and its drive.<br>2 · No files found at Kodi's paths in {n} small folders ({songs}). Check the folders and their drives.<br>1 000 000 · No files found at Kodi's paths in {n} small folders ({songs}). Check the folders and their drives. | 1 · Aucun fichier trouvé aux chemins de Kodi dans {n} petit dossier ({songs}). Vérifiez le dossier et le disque.<br>2 · Aucun fichier trouvé aux chemins de Kodi dans {n} petits dossiers ({songs}). Vérifiez les dossiers et les disques.<br>1 000 000 · Aucun fichier trouvé aux chemins de Kodi dans {n} petits dossiers ({songs}). Vérifiez les dossiers et les disques. |
| 3191 | 1 · and {n} smaller folder ({songs})<br>2 · and {n} smaller folders ({songs})<br>1 000 000 · and {n} smaller folders ({songs}) | 1 · et {n} dossier plus petit ({songs})<br>2 · et {n} dossiers plus petits ({songs})<br>1 000 000 · et {n} dossiers plus petits ({songs}) |
| 3197 | Kodi can't find this file any more, so Clean removes the song from Kodi's library. | Kodi ne trouve plus ce fichier. Le nettoyage retire donc le morceau de la médiathèque de Kodi. |
| 3198 | BeatNeat saves its rating and plays first. Kodi can't put the song back. | BeatNeat enregistre d’abord sa note et ses écoutes. Kodi ne peut pas rétablir le morceau. |
| 3199 | This folder has another picture. The confirmation shows both before you replace it. | Ce dossier contient une autre image. La confirmation montre les deux avant le remplacement. |
| 3200 | 1 · {n} write is left out: its files or its servers changed since the check.<br>2 · {n} writes are left out: their files or their servers changed since the check.<br>1 000 000 · {n} writes are left out: their files or their servers changed since the check. | 1 · {n} écriture est exclue : ses fichiers ou ses serveurs ont changé depuis le contrôle.<br>2 · {n} écritures sont exclues : leurs fichiers ou leurs serveurs ont changé depuis le contrôle.<br>1 000 000 · {n} écritures sont exclues : leurs fichiers ou leurs serveurs ont changé depuis le contrôle. |
| 3204 | This list was sent already. Check again to see what is left. | Cette liste a déjà été envoyée. Recontrôlez pour voir ce qui reste. |
| 3206 | A change isn't finished yet | Une modification n’est pas encore terminée |
| 3207 | This change of Plex did not finish, and how far it came was not recorded. Plex may have received some of it. Preview it again to see what is left. | Cette modification de Plex ne s’est pas terminée et son avancement n’a pas été enregistré. Plex en a peut-être reçu une partie. Relancez l’aperçu pour voir ce qui reste. |
| 3208 | An update of Plex started, and its end is not recorded yet. Plex may have received some of the changes. | Une mise à jour de Plex a commencé et sa fin n’est pas encore enregistrée. Plex a peut-être reçu une partie des modifications. |
| 3209 | Plex synchronization stopped before it finished; media files were unchanged. Plex may have received some of the changes. Compare again to see what is left. | La synchronisation Plex s’est arrêtée avant la fin. Les fichiers multimédias n’ont pas été modifiés. Plex a peut-être reçu une partie des modifications. Comparez à nouveau pour voir ce qui reste. |
| 3210 | Plex synchronization did not finish, and how far it came was not recorded. Plex may have received some of the changes. Compare again to see what is left. | La synchronisation Plex ne s’est pas terminée et son avancement n’a pas été enregistré. Plex a peut-être reçu une partie des modifications. Comparez à nouveau pour voir ce qui reste. |
| 3240 | As before the write | Comme avant l’écriture |
| 3242 | Plex Sync verified | Synchronisation Plex vérifiée |
| 3243 | Plex Sync finished | Synchronisation Plex terminée |
| 3244 | 1 · Plex Sync finished, but {n} track still needs you<br>2 · Plex Sync finished, but {n} tracks still need you<br>1 000 000 · Plex Sync finished, but {n} tracks still need you | 1 · Synchronisation Plex terminée, mais {n} morceau reste à traiter<br>2 · Synchronisation Plex terminée, mais {n} morceaux restent à traiter<br>1 000 000 · Synchronisation Plex terminée, mais {n} morceaux restent à traiter |
| 3245 | Plex Sync cancelled · Plex already has {counts} | Synchronisation Plex annulée · Plex a déjà reçu {counts} |
| 3250 | 1 · {n} request failure<br>2 · {n} request failures<br>1 000 000 · {n} request failures | 1 · {n} échec de requête<br>2 · {n} échecs de requête<br>1 000 000 · {n} échecs de requête |
| 3252 | 1 · {n} direct update completed.<br>2 · {n} direct updates completed.<br>1 000 000 · {n} direct updates completed. | 1 · {n} mise à jour directe terminée.<br>2 · {n} mises à jour directes terminées.<br>1 000 000 · {n} mises à jour directes terminées. |
| 3253 | 1 · {n} track is still missing or different in Plex.<br>2 · {n} tracks are still missing or different in Plex.<br>1 000 000 · {n} tracks are still missing or different in Plex. | 1 · {n} morceau est encore absent de Plex ou différent dans Plex.<br>2 · {n} morceaux sont encore absents de Plex ou différents dans Plex.<br>1 000 000 · {n} morceaux sont encore absents de Plex ou différents dans Plex. |
| 3261 | There is no automatic Undo, because Plex can't split a merged album reliably. BeatNeat's record keeps the old albums, so you can check the merge or split it by hand in Plex Web. | Il n’y a pas d’annulation automatique, car Plex ne peut pas scinder de façon fiable un album fusionné. Le journal de BeatNeat conserve les anciens albums : vous pouvez ainsi contrôler la fusion ou la scinder à la main dans Plex Web. |
| 3281 | There is no Undo: Kodi can't put a forgotten picture back. | Annulation impossible : Kodi ne peut pas rétablir une image oubliée. |
| 3283 | 1 · Kodi forgets the pictures it keeps of {n} file on {device}. It reads the file again the next time it shows it.<br>2 · Kodi forgets the pictures it keeps of {n} files on {device}. It reads the files again the next time it shows them.<br>1 000 000 · Kodi forgets the pictures it keeps of {n} files on {device}. It reads the files again the next time it shows them. | 1 · Kodi oublie les images qu’il garde de {n} fichier sur {device}. Il relira le fichier la prochaine fois qu’il l’affichera.<br>2 · Kodi oublie les images qu’il garde de {n} fichiers sur {device}. Il relira les fichiers la prochaine fois qu’il les affichera.<br>1 000 000 · Kodi oublie les images qu’il garde de {n} fichiers sur {device}. Il relira les fichiers la prochaine fois qu’il les affichera. |
| 3287 | Undo brings the earlier record back while the file stays as it is now. Your music stays untouched. | L’annulation rétablit la référence antérieure, tandis que le fichier reste dans son état actuel. Votre musique reste intacte. |
| 3288 | 1 · {n} file was accepted on {when}. Undo brings its earlier record back.<br>2 · {n} files were accepted on {when}. Undo brings their earlier records back.<br>1 000 000 · {n} files were accepted on {when}. Undo brings their earlier records back. | 1 · {n} fichier a été accepté le {when}. L’annulation rétablit sa référence antérieure.<br>2 · {n} fichiers ont été acceptés le {when}. L’annulation rétablit leurs références antérieures.<br>1 000 000 · {n} fichiers ont été acceptés le {when}. L’annulation rétablit leurs références antérieures. |
| 3293 | Compared by size only: a damaged song that kept its size is not noticed. To compare the contents too, choose By size and SHA-256 in Settings. | Comparaison par taille uniquement : un morceau endommagé qui a gardé sa taille passe inaperçu. Pour comparer aussi le contenu, choisissez « Par taille et SHA-256 » dans Paramètres. |
| 3294 | BeatNeat removed {path} as a duplicate, and it can't check that the copy it kept still has the whole song. If you can, listen to that copy to the end. | BeatNeat a retiré {path} comme doublon et ne peut pas vérifier que la copie conservée contient encore le morceau entier. Si possible, écoutez cette copie jusqu’au bout. |
| 3295 | BeatNeat changed or removed {path}, and it can't check that the song is whole. The original is gone, or another program changed the song since. If you still have it, listen to it to the end. | BeatNeat a modifié ou retiré {path} et ne peut pas vérifier que le morceau est entier. L’original a disparu, ou un autre programme a modifié le morceau depuis. Si vous l’avez encore, écoutez-le jusqu’au bout. |
| 3296 | 1 · {n} file may be back, but its restore did not end. Look in Activity.<br>2 · {n} files may be back, but their restore did not end. Look in Activity.<br>1 000 000 · {n} files may be back, but their restore did not end. Look in Activity. | 1 · {n} fichier est peut-être de retour, mais sa restauration n’est pas allée au bout. Consultez Activité.<br>2 · {n} fichiers sont peut-être de retour, mais leur restauration n’est pas allée au bout. Consultez Activité.<br>1 000 000 · {n} fichiers sont peut-être de retour, mais leur restauration n’est pas allée au bout. Consultez Activité. |
| 3297 | No move, removal or change by BeatNeat explains these files. | Aucun déplacement, retrait ou changement effectué par BeatNeat n’explique ces fichiers. |
| 3298 | Tick it to bring it back. BeatNeat removed it on purpose, so it is never ticked for you. | Cochez-le pour le restaurer. BeatNeat l’a retiré volontairement, il n’est donc jamais coché d’office. |
| 3299 | BeatNeat cannot restore this file from the backup. There is no verified recovery copy. | BeatNeat ne peut pas restaurer ce fichier depuis la sauvegarde. Il n’y a pas de copie de récupération vérifiée. |
| 3300 | BeatNeat removed it as a duplicate, but the copy that was kept has changed since. | BeatNeat l’a retiré comme doublon, mais la copie conservée a changé depuis. |
| 3301 | BeatNeat removed it as a duplicate, and can't check that the copy it kept has the song. | BeatNeat l’a retiré comme doublon et ne peut pas vérifier que la copie conservée contient le morceau. |
| 3302 | BeatNeat changed or removed it, and can't check that it is whole. | BeatNeat l’a modifié ou retiré et ne peut pas vérifier qu’il est entier. |
| 3303 | A file is still at this place, so nothing is restored over it. Compare it with the backup copy first. | Un fichier se trouve encore à cet emplacement, rien n’est donc restauré par-dessus. Comparez-le d’abord à la sauvegarde. |
| 3304 | No file came back. Nothing was written. | Aucun fichier n’a été restauré. Rien n’a été écrit. |
| 3305 | 1 · {n} file was not restored yet and is still ticked.<br>2 · {n} files were not restored yet and are still ticked.<br>1 000 000 · {n} files were not restored yet and are still ticked. | 1 · {n} fichier n’est pas encore restauré et reste coché.<br>2 · {n} fichiers ne sont pas encore restaurés et restent cochés.<br>1 000 000 · {n} fichiers ne sont pas encore restaurés et restent cochés. |
| 3306 | 1 · {n} file was not tried, because the restore stops after a failure. It is still ticked: choose Restore to go on.<br>2 · {n} files were not tried, because the restore stops after a failure. They are still ticked: choose Restore to go on.<br>1 000 000 · {n} files were not tried, because the restore stops after a failure. They are still ticked: choose Restore to go on. | 1 · La restauration s’arrête après un échec : {n} fichier n’a pas été traité. Il reste coché. Choisissez « Restaurer » pour continuer.<br>2 · La restauration s’arrête après un échec : {n} fichiers n’ont pas été traités. Ils restent cochés. Choisissez « Restaurer » pour continuer.<br>1 000 000 · La restauration s’arrête après un échec : {n} fichiers n’ont pas été traités. Ils restent cochés. Choisissez « Restaurer » pour continuer. |
| 3307 | 1 · {n} file was not undone:<br>2 · {n} files were not undone:<br>1 000 000 · {n} files were not undone: | 1 · Annulation non aboutie pour {n} fichier :<br>2 · Annulation non aboutie pour {n} fichiers :<br>1 000 000 · Annulation non aboutie pour {n} fichiers : |
| 3308 | {file} is not restored. {reason} | {file} n’est pas restauré. {reason} |
| 3309 | 1 · {n} file was not undone. The reason is below.<br>2 · {n} files were not undone. The reasons are below.<br>1 000 000 · {n} files were not undone. The reasons are below. | 1 · L’annulation n’a pas abouti pour {n} fichier. Le motif figure ci-dessous.<br>2 · L’annulation n’a pas abouti pour {n} fichiers. Les motifs figurent ci-dessous.<br>1 000 000 · L’annulation n’a pas abouti pour {n} fichiers. Les motifs figurent ci-dessous. |
| 3310 | 1 · {n} file left the Library, but its Undo is not finished yet:<br>2 · {n} files left the Library, but their Undo is not finished yet:<br>1 000 000 · {n} files left the Library, but their Undo is not finished yet: | 1 · {n} fichier a quitté la bibliothèque, mais son annulation n’est pas encore terminée :<br>2 · {n} fichiers ont quitté la bibliothèque, mais leur annulation n’est pas encore terminée :<br>1 000 000 · {n} fichiers ont quitté la bibliothèque, mais leur annulation n’est pas encore terminée : |
| 3311 | BeatNeat has no record of its removal any more. | BeatNeat n’a plus de trace de son retrait. |
| 3312 | The Library still has the file from before it was saved. Scan it, then undo again. | La bibliothèque contient encore la version d’avant l’enregistrement. Analysez le fichier, puis relancez l’annulation. |
| 3313 | 1 · BeatNeat gives up the earlier record. It can't tell any more whether this file was damaged before.<br>2 · BeatNeat gives up the earlier records. It can't tell any more whether these files were damaged before.<br>1 000 000 · BeatNeat gives up the earlier records. It can't tell any more whether these files were damaged before. | 1 · BeatNeat abandonne la référence antérieure. Il ne pourra plus déterminer si ce fichier était déjà endommagé.<br>2 · BeatNeat abandonne les références antérieures. Il ne pourra plus déterminer si ces fichiers étaient déjà endommagés.<br>1 000 000 · BeatNeat abandonne les références antérieures. Il ne pourra plus déterminer si ces fichiers étaient déjà endommagés. |
| 3314 | 1 · Undo brings the earlier record back. The file stays as it is now.<br>2 · Undo brings the earlier records back. The files stay as they are now.<br>1 000 000 · Undo brings the earlier records back. The files stay as they are now. | 1 · L’annulation rétablit la référence antérieure. Le fichier reste dans son état actuel.<br>2 · L’annulation rétablit les références antérieures. Les fichiers restent dans leur état actuel.<br>1 000 000 · L’annulation rétablit les références antérieures. Les fichiers restent dans leur état actuel. |
| 3315 | 1 · {n} file is not undone yet. Its new record stays until you choose Undo again.<br>2 · {n} files are not undone yet. Their new records stay until you choose Undo again.<br>1 000 000 · {n} files are not undone yet. Their new records stay until you choose Undo again. | 1 · L’annulation reste à faire pour {n} fichier. Sa nouvelle référence reste en place tant que vous ne relancez pas l’annulation.<br>2 · L’annulation reste à faire pour {n} fichiers. Leurs nouvelles références restent en place tant que vous ne relancez pas l’annulation.<br>1 000 000 · L’annulation reste à faire pour {n} fichiers. Leurs nouvelles références restent en place tant que vous ne relancez pas l’annulation. |
| 3316 | BeatNeat knows only that the file was saved after its record was made. It can't tell whether the song was damaged or cut short. After this, it will not notice damage that is there now. | BeatNeat sait seulement que le fichier a été enregistré après la création de sa référence. Il ne peut pas dire si le morceau a été endommagé ou tronqué. Ensuite, il ne remarquera plus un dommage déjà présent. |
| 3317 | The file was saved after its record was made, and the record has no sound to compare with. BeatNeat can't tell a normal save from damage. | Le fichier a été enregistré après la création de sa référence, qui ne contient aucun son à comparer. BeatNeat ne peut pas distinguer un enregistrement normal d’un dommage. |
| 3318 | Saved after the record was made, and the record has no sound to compare with. Damage would not be noticed. | Enregistré après la création de la référence, qui ne contient aucun son à comparer. Un dommage passerait inaperçu. |
| 3319 | No record was replaced. | Aucune référence n’a été remplacée. |
| 3346 | Puts back the original of each file from the recovery folder. | Remet en place l’original de chaque fichier depuis le dossier de récupération. |
| 3347 | Check only reads. It compares the fingerprints and marks nothing for removal. | Le contrôle ne fait que lire. Il compare les empreintes et ne marque rien à retirer. |
| 3348 | Groups you decided. Nothing moves until you press Remove and confirm. | Groupes que vous avez décidés. Rien n’est déplacé avant que vous cliquiez sur « Retirer » et confirmiez. |
| 3349 | 1 · Moved {n} copy, then the removal ended early: {detail}<br>2 · Moved {n} copies, then the removal ended early: {detail}<br>1 000 000 · Moved {n} copies, then the removal ended early: {detail} | 1 · {n} copie déplacée, puis le retrait s’est arrêté prématurément : {detail}<br>2 · {n} copies déplacées, puis le retrait s’est arrêté prématurément : {detail}<br>1 000 000 · {n} copies déplacées, puis le retrait s’est arrêté prématurément : {detail} |
| 3350 | Something about the copies differs, so listen before you remove one. Not decided yet. | Quelque chose distingue ces copies. Écoutez-les avant d’en retirer une. Pas encore décidé. |
| 3351 | Lost with {name}: {what}. | Perdu avec {name} : {what}. |
| 3352 | 1 · {n} more copy loses something too.<br>2 · {n} more copies lose something too.<br>1 000 000 · {n} more copies lose something too. | 1 · {n} autre copie perd aussi quelque chose.<br>2 · {n} autres copies perdent aussi quelque chose.<br>1 000 000 · {n} autres copies perdent aussi quelque chose. |
| 3353 | Ratings, plays and labels of the copies that go are lost: Settings does not pass them on. | Les notes, les écoutes et les étiquettes des copies qui partent sont perdues : Paramètres ne prévoit pas de les transmettre. |
| 3354 | Decided: keep {stay}, remove {n}. Nothing moves until you confirm. | Décidé : garder {stay}, retirer {n}. Rien n’est déplacé avant votre confirmation. |
| 3355 | Measure the sound of these copies first. BeatNeat needs it to suggest which one to keep. | Mesurez d’abord le son de ces copies pour que BeatNeat puisse vous suggérer laquelle conserver. |
| 3356 | Nothing was moved: the recovery settings changed meanwhile. Press Remove again. | Rien n’a été déplacé : les paramètres de récupération ont changé entre-temps. Cliquez de nouveau sur « Retirer ». |
| 3357 | The paused removal can't go on after the update. The groups left were not touched. Check again to remove their copies. | Le retrait en pause ne peut pas continuer après la mise à jour. Les groupes restants n’ont pas été touchés. Relancez le contrôle pour retirer leurs copies. |
| 3358 | The removal could not be planned: {detail} Nothing was moved. | Impossible de planifier le retrait : {detail} Rien n’a été déplacé. |
| 3359 | the recovery folder can't be reached now | le dossier de récupération est inaccessible pour le moment |
| 3360 | its copy in the recovery folder is missing | sa copie dans le dossier de récupération est introuvable |
| 3361 | The removal could not start: {detail} No copy was moved now. | Impossible de démarrer le retrait : {detail} Aucune copie n’a été déplacée cette fois. |
| 3362 | Mark this copy for removal. Nothing moves until you confirm. (R) | Marquer cette copie à retirer. Rien n’est déplacé avant votre confirmation. (R) |
| 3363 | 1 · Moved {n} copy to the recovery folder and the Windows Recycle Bin. The copies you kept stay where they are.<br>2 · Moved {n} copies to the recovery folder and the Windows Recycle Bin. The copies you kept stay where they are.<br>1 000 000 · Moved {n} copies to the recovery folder and the Windows Recycle Bin. The copies you kept stay where they are. | 1 · {n} copie déplacée dans le dossier de récupération et la Corbeille de Windows. Les copies que vous avez gardées restent à leur place.<br>2 · {n} copies déplacées dans le dossier de récupération et la Corbeille de Windows. Les copies que vous avez gardées restent à leur place.<br>1 000 000 · {n} copies déplacées dans le dossier de récupération et la Corbeille de Windows. Les copies que vous avez gardées restent à leur place. |
| 3364 | Copy the file to the recovery folder and verify the copy before the file leaves its folder. | Copier le fichier dans le dossier de récupération et vérifier cette copie avant que le fichier ne quitte son dossier. |
| 3365 | It was not checked for damage. | Elle n’a pas été contrôlée pour les dommages. |
| 3366 | 1 · Marked {n} copy in sure groups. Look through Decided, then press Remove.<br>2 · Marked {n} copies in sure groups. Look through Decided, then press Remove.<br>1 000 000 · Marked {n} copies in sure groups. Look through Decided, then press Remove. | 1 · {n} copie marquée dans des groupes certains. Parcourez « Décidés », puis cliquez sur « Retirer ».<br>2 · {n} copies marquées dans des groupes certains. Parcourez « Décidés », puis cliquez sur « Retirer ».<br>1 000 000 · {n} copies marquées dans des groupes certains. Parcourez « Décidés », puis cliquez sur « Retirer ». |
| 3367 | Copies in the Windows Recycle Bin can only be restored there. Undo does not bring them back. | Les copies placées dans la Corbeille de Windows ne peuvent être restaurées que là. L’annulation ne les ramène pas. |
| 3368 | The places in Plex playlists stay with the copy you keep, also after Undo. | Les positions dans les listes de lecture Plex restent à la copie que vous gardez, même après l’annulation. |
| 3369 | Undo puts the copies back in their folders. It is on this page and in Activity. | L’annulation remet les copies dans leurs dossiers. Elle est disponible sur cette page et dans Activité. |
| 3370 | Undo moves the restored files back to the recovery folder and gives playlists, ratings and Plex back what the restore changed. A file that changes until then stays. | L’annulation remet les fichiers restaurés dans le dossier de récupération et rend aux listes de lecture, aux notes et à Plex ce que la restauration a modifié. Un fichier modifié entre-temps reste en place. |
| 3371 | Checks which files of the latest restore can go back to the recovery folder, then asks once. Restores made before this version have no Undo. | Vérifie quels fichiers de la dernière restauration peuvent retourner dans le dossier de récupération, puis demande une seule confirmation. Les restaurations faites avant cette version ne peuvent pas être annulées. |
| 3372 | This restore can't be undone now. {reason} | Cette restauration ne peut pas être annulée pour le moment. {reason} |
| 3373 | The Undo could not start. The restored files stay in the Library. | L’annulation n’a pas pu démarrer. Les fichiers restaurés restent dans la bibliothèque. |
| 3374 | 1 · {n} file has no other copy in the Library. After the Undo it exists only in the recovery folder.<br>2 · {n} files have no other copy in the Library. After the Undo they exist only in the recovery folder.<br>1 000 000 · {n} files have no other copy in the Library. After the Undo they exist only in the recovery folder. | 1 · {n} fichier n’a aucune autre copie dans la bibliothèque. Après l’annulation, il n’existera plus que dans le dossier de récupération.<br>2 · {n} fichiers n’ont aucune autre copie dans la bibliothèque. Après l’annulation, ils n’existeront plus que dans le dossier de récupération.<br>1 000 000 · {n} fichiers n’ont aucune autre copie dans la bibliothèque. Après l’annulation, ils n’existeront plus que dans le dossier de récupération. |
| 3375 | Copy each file to the recovery folder, verify it, then remove it from the Library. | Copier chaque fichier dans le dossier de récupération, vérifier la copie, puis retirer le fichier de la bibliothèque. |
| 3376 | Stopped. Undo again for the files that are left. | Arrêté. Relancez l’annulation pour les fichiers restants. |
| 3377 | 1 · {n} file goes back to the recovery folder. Playlists, ratings and Plex return to what they were before the restore.<br>2 · {n} files go back to the recovery folder. Playlists, ratings and Plex return to what they were before the restore.<br>1 000 000 · {n} files go back to the recovery folder. Playlists, ratings and Plex return to what they were before the restore. | 1 · {n} fichier retourne dans le dossier de récupération. Les listes de lecture, les notes et Plex retrouvent leur état d’avant la restauration.<br>2 · {n} fichiers retournent dans le dossier de récupération. Les listes de lecture, les notes et Plex retrouvent leur état d’avant la restauration.<br>1 000 000 · {n} fichiers retournent dans le dossier de récupération. Les listes de lecture, les notes et Plex retrouvent leur état d’avant la restauration. |
| 3378 | 1 · Undo the restore of {n} file<br>2 · Undo the restore of {n} files<br>1 000 000 · Undo the restore of {n} files | 1 · Annuler la restauration de {n} fichier<br>2 · Annuler la restauration de {n} fichiers<br>1 000 000 · Annuler la restauration de {n} fichiers |
| 3379 | 1 · {n} file left the Library. BeatNeat finishes its record at the next start.<br>2 · {n} files left the Library. BeatNeat finishes their records at the next start.<br>1 000 000 · {n} files left the Library. BeatNeat finishes their records at the next start. | 1 · {n} fichier a quitté la bibliothèque. BeatNeat complétera sa fiche au prochain démarrage.<br>2 · {n} fichiers ont quitté la bibliothèque. BeatNeat complétera leurs fiches au prochain démarrage.<br>1 000 000 · {n} fichiers ont quitté la bibliothèque. BeatNeat complétera leurs fiches au prochain démarrage. |
| 3380 | 1 · {n} file left the Library. Restart the background server, not this window, to finish its record.<br>2 · {n} files left the Library. Restart the background server, not this window, to finish their records.<br>1 000 000 · {n} files left the Library. Restart the background server, not this window, to finish their records. | 1 · {n} fichier a quitté la bibliothèque. Redémarrez le serveur en arrière-plan, et non cette fenêtre, pour compléter sa fiche.<br>2 · {n} fichiers ont quitté la bibliothèque. Redémarrez le serveur en arrière-plan, et non cette fenêtre, pour compléter leurs fiches.<br>1 000 000 · {n} fichiers ont quitté la bibliothèque. Redémarrez le serveur en arrière-plan, et non cette fenêtre, pour compléter leurs fiches. |
| 3381 | 1 · {n} more file waited and is still in the Library. Undo again after the restart.<br>2 · {n} more files waited and are still in the Library. Undo again after the restart.<br>1 000 000 · {n} more files waited and are still in the Library. Undo again after the restart. | 1 · {n} autre fichier a attendu et se trouve toujours dans la bibliothèque. Relancez l’annulation après le redémarrage.<br>2 · {n} autres fichiers ont attendu et se trouvent toujours dans la bibliothèque. Relancez l’annulation après le redémarrage.<br>1 000 000 · {n} autres fichiers ont attendu et se trouvent toujours dans la bibliothèque. Relancez l’annulation après le redémarrage. |
| 3382 | Removed with each cut: ReplayGain and Sound Check values and a stored AcoustID fingerprint. MP3s lose whole frames only. FLAC is encoded again without loss. | Chaque coupe retire aussi les valeurs ReplayGain et Sound Check ainsi que l’empreinte AcoustID enregistrée. Un MP3 ne perd que des trames entières. Un FLAC est réencodé sans perte. |
| 3383 | Original is back | Original rétabli |
| 3384 | Not finished yet | Pas encore terminé |
| 3516 | A file is still at this place, so nothing is restored over it. | Un fichier se trouve encore à cet emplacement, rien n’est donc restauré par-dessus. |
| 3517 | The copy you kept may still have ratings or tags of the restored one. | La copie conservée a peut-être encore des notes ou des tags de la copie restaurée. |
| 3546 | Check {artist} ({fields}) in Plex. | Vérifiez {artist} ({fields}) dans Plex. |
| 3547 | The list kept changing. BeatNeat skipped the remaining changes. Compare again. | La liste a changé plusieurs fois. BeatNeat a ignoré les changements restants. Relancez la comparaison. |
| 3548 | Skipped | Ignoré |
| 3565 | Save this {provider} image for personal use in your own library. | Enregistrer cette image de {provider} dans votre bibliothèque pour usage personnel. |
| 3566 | Save the artist image from {provider}. | Enregistrer l’image d’artiste de {provider}. |
| 3567 | Verify the exact artist and image. | Vérifier l’artiste et l’image exacts. |
| 3568 | Save any previous image for Undo. | Garder l’image précédente pour pouvoir utiliser « Annuler la modification ». |
| 3569 | Read back the result. | Relire le résultat. |
| 3570 | Undo is available from the artist image receipt in Activity. | « Annuler la modification » est disponible sur le reçu dans Activité. |
| 3719 | CSV import summary | Bilan de l’import CSV |
| 3720 | 1 · Wrote tags for {count} track. Undo is in Activity.<br>2 · Wrote tags for {count} tracks. Undo is in Activity.<br>1 000 000 · Wrote tags for {count} tracks. Undo is in Activity. | 1 · Balises écrites pour {count} morceau. « Annuler la modification » dans Activité.<br>2 · Balises écrites pour {count} morceaux. « Annuler la modification » dans Activité.<br>1 000 000 · Balises écrites pour {count} morceaux. « Annuler la modification » dans Activité. |
| 3721 | To leave out waiting songs, open a smaller CSV and preview it again. | Pour exclure les morceaux en attente, ouvrez un CSV plus petit et relancez l’aperçu. |
| 3722 | Cancelled. No tags were changed. {smaller} | Annulé. Aucune balise modifiée. {smaller} |
| 3723 | 1 · Write tags for {count} track<br>2 · Write tags for {count} tracks<br>1 000 000 · Write tags for {count} tracks | 1 · Écrire les balises de {count} morceau<br>2 · Écrire les balises de {count} morceaux<br>1 000 000 · Écrire les balises de {count} morceaux |
| 3724 | Writes the listed tag values. A verified backup is kept for each track. | Écrit les valeurs indiquées et garde une sauvegarde vérifiée par morceau. |
| 3725 | Verify each track again. | Revérifier chaque morceau. |
| 3726 | Back up and journal the confirmed changes. | Sauvegarder et consigner les modifications confirmées. |
| 3727 | 1 · {count} row was refused. Open More to read each reason.<br>2 · {count} rows were refused. Open More to read each reason.<br>1 000 000 · {count} rows were refused. Open More to read each reason. | 1 · {count} ligne refusée. Motifs sous Plus.<br>2 · {count} lignes refusées. Motifs sous Plus.<br>1 000 000 · {count} lignes refusées. Motifs sous Plus. |
| 3728 | One Undo in Activity restores the batch. | « Annuler la modification » dans Activité restaure le lot en une fois. |
| 3729 | Nothing was written: the confirmation was closed. | Aucune écriture : confirmation fermée. |
| 3962 | I have permission to use this {provider} image in my own library. | Je peux utiliser cette image de {provider} dans ma bibliothèque personnelle. |
| 3963 | The licence restricts saving this image. Choose another image. | La licence limite l’enregistrement. Choisissez une autre image. |
| 3964 | Discovery only. Choose an image with a stated reuse licence. | Consultation seule. Choisissez une image avec licence de réutilisation. |
| 3965 | Confirm personal use before previewing this image. | Confirmez l’usage personnel avant l’aperçu. |
| 3966 | Preview the selected artist image before saving. | Prévisualisez l’image choisie avant l’enregistrement. |
| 3967 | Preview the updated choice before saving. | Prévisualisez le nouveau choix avant l’enregistrement. |
| 3968 | Preview the image before saving. | Prévisualisez l’image avant de l’enregistrer. |
| 3969 | The image choice changed. Preview it again before saving. | Choix modifié. Revoyez l’aperçu avant d’enregistrer. |
| 3970 | Restore the artist image that was here before this write. | Restaurer l’image d’artiste précédente. |
| 3971 | Verify the current image. | Vérifier l’image actuelle. |
| 3972 | Save a recovery copy and restore the previous state. | Sauvegarder une copie et restaurer l’état précédent. |
| 3973 | The image or destination changed. Preview it again. | Image ou destination modifiée. Revoyez l’aperçu. |
| 4100 | Kept by you | Conservée par vous |
| 4101 | Change {title} too. You kept its cover. | Changer aussi {title}. Vous aviez gardé sa pochette. |
| 4102 | 1 · {n} stays as you kept it<br>2 · {n} stay as you kept them<br>1 000 000 · {n} stay as you kept them | 1 · {n} reste comme prévu<br>2 · {n} restent comme prévu<br>1 000 000 · {n} restent comme prévu |
| 4103 | Some covers could not be checked. | Certaines pochettes n’ont pas pu être vérifiées. |
| 4104 | The highest ranked cover is marked. You still confirm. | La mieux classée est cochée. Vous confirmez toujours. |
| 4105 | 1 · {n} song gets this cover<br>2 · {n} songs get this cover<br>1 000 000 · {n} songs get this cover | 1 · {n} titre recevra cette pochette<br>2 · {n} titres recevront cette pochette<br>1 000 000 · {n} titres recevront cette pochette |

#### Paramètres

| Nº | Anglais | Traduction proposée |
| ---: | --- | --- |
| 1576 | Database history only | Historique de la base uniquement |
| 1577 | Delete Permanently (Not Recoverable) | Supprimer définitivement (irrécupérable) |
| 1578 | Move to Windows Recycle Bin (Recoverable) | Déplacer vers la Corbeille Windows (récupérable) |
| 3537 | Cannot save the backup in {folder}. {reason} Try a writable folder such as {other}. | Impossible d’enregistrer la sauvegarde dans {folder}. {reason} Essayez un dossier où vous pouvez écrire, comme {other}. |
| 3538 | BeatNeat does not have permission to access the files. | BeatNeat n’a pas l’autorisation d’accéder aux fichiers. |
| 3539 | There is too little free space. | Il manque de l’espace libre. |
| 3540 | A file or folder is unavailable. | Un fichier ou un dossier est indisponible. |
| 3541 | BeatNeat could not copy and verify the database. | BeatNeat n’a pas pu copier et vérifier la base de données. |
| 3542 | The backup needs {needed}. Only {free} is free in {folder}. Choose a folder with more room. | La sauvegarde nécessite {needed}. Il ne reste que {free} dans {folder}. Choisissez un dossier avec plus d’espace. |
| 3543 | The recovery folder is full. | Le dossier de récupération est plein. |
| 3544 | Files after this change · {needed} (limit {limit}) | Fichiers après la modification · {needed} (limite {limit}) |
| 3545 | Space after this change · {needed} (limit {limit}) | Espace après la modification · {needed} (limite {limit}) |
| 3549 | BeatNeat compares the songs at both places. Then it keeps your reviews, choices and history for the new place. No music file is changed. | BeatNeat compare les morceaux aux deux endroits. Ensuite, il garde vos vérifications, vos choix et l’historique pour le nouvel endroit. Aucun fichier de musique n’est modifié. |
| 3550 | This drive may only be disconnected. If it is, connect it again and change nothing here. | Ce lecteur est peut-être seulement déconnecté. Dans ce cas, reconnectez-le et ne changez rien ici. |
| 3551 | The old folder is gone for good. Its drive is not only disconnected. | L’ancien dossier n’existe plus. Son lecteur n’est pas seulement déconnecté. |
| 3552 | 1 · Take over {n} song<br>2 · Take over {n} songs<br>1 000 000 · Take over {n} songs | 1 · Reprendre {n} morceau<br>2 · Reprendre {n} morceaux<br>1 000 000 · Reprendre {n} morceaux |
| 3553 | Undo gives the songs of {folder} their old place back in BeatNeat. No music file is changed. | Annuler rend aux morceaux de {folder} leur ancien endroit dans BeatNeat. Aucun fichier de musique n’est modifié. |
| 3554 | 1 · {n} earlier change to these songs can't be undone any more after this. Its Undo only works at the old place.<br>2 · {n} earlier changes to these songs can't be undone any more after this. Their Undo only works at the old place.<br>1 000 000 · {n} earlier changes to these songs can't be undone any more after this. Their Undo only works at the old place. | 1 · {n} modification antérieure de ces morceaux ne pourra plus être annulée ensuite. L’annulation ne fonctionne qu’à l’ancien endroit.<br>2 · {n} modifications antérieures de ces morceaux ne pourront plus être annulées ensuite. L’annulation ne fonctionne qu’à l’ancien endroit.<br>1 000 000 · {n} modifications antérieures de ces morceaux ne pourront plus être annulées ensuite. L’annulation ne fonctionne qu’à l’ancien endroit. |
| 3555 | BeatNeat first copies its database to {folder}. The copy needs {size}, and {free} are free. You can remove it later in Settings &gt; Backups and recovery &gt; Database size. | BeatNeat copie d’abord sa base de données dans {folder}. La copie prend {size}, et {free} sont libres. Vous pourrez la supprimer plus tard dans Paramètres &gt; Sauvegarde et récupération &gt; Taille de la base de données. |
| 3556 | Everything else in BeatNeat waits until this is done, so that no other change mixes up the songs' places. Cancel leaves everything as it was. | Tout le reste dans BeatNeat attend la fin. Ainsi, aucune autre modification ne mélange les endroits des morceaux. Annuler laisse tout comme avant. |
| 3557 | This can't be undone any more: the music folder moved to {folder} afterwards. | Ceci ne peut plus être annulé : le dossier de musique a été déplacé ensuite vers {folder}. |
| 3558 | Some of these files can't be undone any more: their music folder moved to {folder} afterwards. | Certains de ces fichiers ne peuvent plus être rétablis : leur dossier de musique a été déplacé ensuite vers {folder}. |
| 3559 | BeatNeat copies its whole database before a large change and never removes a copy by itself. Choose the copies that you don't need any more. | Avant une grande modification, BeatNeat copie toute sa base de données. Il ne supprime jamais une copie de lui-même. Choisissez les copies dont vous n’avez plus besoin. |
| 3560 | The Undo of the takeover of {folder} uses this copy. Without it, the Undo first makes a new one. | L’annulation de la reprise de {folder} utilise cette copie. Sans elle, BeatNeat en fait d’abord une nouvelle. |
| 3561 | 1 · Move {n} copy ({size}) to the Recycle Bin<br>2 · Move {n} copies ({size}) to the Recycle Bin<br>1 000 000 · Move {n} copies ({size}) to the Recycle Bin | 1 · Mettre {n} copie ({size}) à la corbeille<br>2 · Mettre {n} copies ({size}) à la corbeille<br>1 000 000 · Mettre {n} copies ({size}) à la corbeille |
| 3562 | Only you can confirm that the old folder is gone. Open Music folder moved in BeatNeat. | Vous seul pouvez confirmer que l’ancien dossier a disparu. Ouvrez « Dossier de musique déplacé » dans BeatNeat. |
| 3563 | The old folder still has songs. Check both folders before continuing. | L’ancien dossier contient encore des morceaux. Vérifiez les deux dossiers avant de continuer. |
| 3564 | BeatNeat could not check whether the change was saved. The database copy was kept. Open Music folder moved again to check. | BeatNeat n’a pas pu vérifier si la modification a été enregistrée. La copie de la base de données a été conservée. Rouvrez « Dossier de musique déplacé » pour vérifier. |
| 3581 | BeatNeat stores the history of every change, research results, the provider cache and fingerprints in its database. This stores the largest of those records compressed and each fingerprint once, then makes the database file smaller at the next start. Nothing is lost: every record reads back exactly as it was. | La base contient les modifications, résultats de recherche, données en cache et empreintes. Les plus grandes entrées sont compressées et chaque empreinte conservée une seule fois. La base sera réduite au prochain démarrage. Chaque entrée reste lisible à l’identique. |
| 3582 | Before you start, back up the database (Settings &gt; Updates and diagnostics &gt; Diagnostics and maintenance &gt; Create Database Backup…). The smaller copy needs free space on the database's drive at that start, about the size the preview shows. | Sauvegardez la base avant de commencer (Paramètres &gt; Mises à jour et diagnostic &gt; Diagnostic et maintenance &gt; Sauvegarder la base de données…). Au démarrage, la copie réduite nécessite environ l’espace indiqué sur le disque de la base. |
| 3583 | Nothing is lost: every record reads back exactly as it was, and each step is checked before it is kept. | Aucune perte : chaque entrée reste lisible à l’identique et chaque étape est vérifiée avant validation. |
| 3584 | Done. The database becomes about {size} (now {before}) when BeatNeat next starts with no other BeatNeat process running (stop the background server too): the start writes the smaller copy, checks it and swaps it in, a few minutes for a large database. The current file is kept beside it as {filename}; you can remove it once you are happy. | Terminé. La base fera environ {size} (actuellement {before}) au prochain démarrage sans autre instance de BeatNeat. Arrêtez aussi le serveur. BeatNeat écrit, vérifie et installe la copie réduite en quelques minutes pour une grande base. L’ancien fichier reste à côté sous le nom {filename}. Supprimez-le quand tout vous convient. |
| 3585 | Compression could not go on: {detail} Nothing is lost; the step that failed was not kept. Continue tries again. | Compression interrompue : {detail} Aucune perte. Étape échouée ignorée. Choisissez Reprendre pour réessayer. |
| 3586 | The smaller copy could not be scheduled: {detail} The database is unchanged and compressed; try again later. | Copie réduite non planifiée : {detail} Base inchangée et compressée. Réessayez plus tard. |
| 4180 | Checking the backup destination | Vérification de la destination |
| 4181 | In Updates and diagnostics, find Database backup. Back up saves BeatNeat’s records. A failure stays beside the button with Try again and View details. Last verified backup describes a separate copy. Settings saved refers only to settings. | Dans Mises à jour et diagnostic, ouvrez Sauvegarde de la base. Sauvegarder copie les données de BeatNeat. En cas d’échec, Réessayer et Voir les détails restent visibles. La dernière sauvegarde vérifiée est une copie distincte. Paramètres enregistrés concerne uniquement les paramètres. |
| 4182 | Files kept include those needed for Undo. | Les copies nécessaires à l’annulation sont conservées. |
| 4185 | Drive {volume} in use | Disque {volume} utilisé |
| 4186 | 1 · {n} file can go.<br>2 · {n} files can go.<br>1 000 000 · {n} files can go. | 1 · {n} fichier peut être supprimé.<br>2 · {n} fichiers peuvent être supprimés.<br>1 000 000 · {n} fichiers peuvent être supprimés. |
| 4195 | Could not check every file. Review the preview before cleanup. | Vérification incomplète. Consultez l’aperçu avant le nettoyage. |
| 4206 | The drive has too little free space. | Trop peu d’espace libre sur le disque. |
| 4207 | The drive fills first. | Le disque se remplit en premier. |
| 4208 | Free space is at or below the warning level. | Espace libre au seuil d’alerte ou en dessous. |
| 4211 | Database backup failed · {time} | Échec de la sauvegarde de la base · {time} |
| 4212 | Failed {time} · {title} | Échec à {time} · {title} |
| 4214 | File limit reached | Limite de fichiers atteinte |
| 4216 | Last verified backup: {time} · {size} | Dernière sauvegarde vérifiée : {time} · {size} |
| 4219 | BeatNeat’s own records, not your music files. No restore is scheduled. | Les données de BeatNeat, sans vos fichiers musicaux. Aucune restauration prévue. |
| 4228 | Restore… | Restaurer… |
| 4234 | Space limit reached | Limite d’espace atteinte |
| 4235 | In Backups and recovery, compare files, space and drive usage above Backups for Undo. Free recovery space opens a preview. Check what stays for Undo before confirming. | Dans Sauvegardes et récupération, comparez les fichiers, l’espace et le disque au-dessus des copies pour annulation. Libérer de l’espace ouvre un aperçu. Vérifiez les copies conservées avant de confirmer. |

#### Installation

| Nº | Anglais | Traduction proposée |
| ---: | --- | --- |
| 393 | BeatNeat suggests changes to tags, covers and file names. You approve and apply them. Full file backup (the default) keeps the originals for Undo. | BeatNeat propose de modifier les tags, les pochettes et les noms de fichiers. Vous approuvez puis appliquez ces modifications. Pour les annuler, « Full file backup » conserve les originaux par défaut. |
| 394 | Local removals go to the Windows Recycle Bin (no app Undo). | Les fichiers retirés en local vont dans la Corbeille Windows (impossible d’annuler cette action dans BeatNeat). |
| 3600 | Move the whole folder back, including changes you made since the move. | Remettre tout le dossier en place avec les changements effectués depuis. |
| 3601 | The app's new name is BeatNeat. You can give your library's data the new folder name too, or leave it where it is. You can move it back at any time. | L’application s’appelle désormais BeatNeat. Renommez le dossier de données de la bibliothèque ou laissez-le en place. Vous pourrez toujours revenir en arrière. |
| 3602 | Your songs stay where they are. | Vos morceaux restent à leur place. |
| 3603 | Last complete backup — {backup} | Dernière sauvegarde complète — {backup} |
| 3604 | Back up first saves your library's data, reviewed covers and saved work separately. | Sauvegarder d’abord enregistre séparément les données de la bibliothèque, les pochettes vérifiées et le travail enregistré. |
| 3605 | If a backup program or virus scanner uses the old path, give it the new path. | Si un logiciel de sauvegarde ou un antivirus utilise l’ancien chemin, indiquez-lui le nouveau. |
| 3606 | These shortcuts or apps may start an older program. It won't start after the move. Choose Repair in setup to renew the entries. | Ces raccourcis ou applications peuvent lancer une ancienne version qui ne démarrera plus après le déplacement. Choisissez Réparer dans l’installation. |
| 3607 | Save {size} MB in {path} before moving. At 10 MB/s allow about {minutes} min plus time to check the copy. | Sauvegardez {size} Mo dans {path} avant le déplacement. À 10 Mo/s, comptez {minutes} min plus la vérification. |
| 3608 | Skip the extra backup | Ignorer la sauvegarde supplémentaire |
| 3617 | BeatNeat can rename the app shortcuts and any server sign-in entry that guided setup manages. Setup removes its old commands. Use beatneat instead of mp3-cleaner and beatneat-setup instead of mp3-cleaner-setup.  | BeatNeat peut renommer les raccourcis et les entrées de démarrage du serveur gérées par l’installation guidée. L’installation retire ses anciennes commandes. Utilisez beatneat au lieu de mp3-cleaner et beatneat-setup au lieu de mp3-cleaner-setup.  |
| 3618 | Open beatneat-addons.command instead of mp3-cleaner-addons.command.  | Ouvrez beatneat-addons.command au lieu de mp3-cleaner-addons.command.  |
| 3619 | Your settings and music stay as they are. | Vos paramètres et votre musique restent inchangés. |
| 3620 | Review both folders at the next start. Nothing moves until you agree. | Vérifiez les deux dossiers au prochain démarrage. Aucun déplacement sans votre accord. |
| 3621 |  Left your changed shortcuts in place at {paths}. |  Vos raccourcis modifiés restent ici : {paths}. |

#### Menus, fenêtres et aide

| Nº | Anglais | Traduction proposée |
| ---: | --- | --- |
| 395 | Files already written stay written. Check Activity for available Undo actions. | Les modifications déjà enregistrées sont conservées. Consultez Activité pour voir les modifications que vous pouvez annuler. |
| 396 | No more files are written. The files already written stay written. Check Activity for available Undo actions. | Aucun autre fichier ne sera modifié. Les modifications déjà enregistrées sont conservées. Consultez Activité pour voir les modifications que vous pouvez annuler. |
| 397 | If the sound differs or cannot be compared after an outside edit, listen to the song and approve it again if the proposal fits. | Si le son a changé après une modification externe ou si la comparaison est impossible, écoutez le morceau. Approuvez-le de nouveau si la proposition convient. |
| 2102 | This library was last used by a newer BeatNeat. Open it with that version, or go back with the backup from before the update. | Cette bibliothèque a été utilisée pour la dernière fois avec une version plus récente de BeatNeat. Ouvrez-la avec cette version ou revenez à la version précédente avec la sauvegarde faite avant la mise à jour. |
| 3737 | When should the server restart? | Quand faut-il redémarrer le serveur ? |
| 3738 | When should the server stop? | Quand faut-il arrêter le serveur ? |
| 3739 | It will finish the file in progress and take no new changes. A job that can't pause will finish first. This may take several minutes. | Le serveur termine le fichier en cours et n’accepte plus de modifications. Une tâche sans pause possible se termine d’abord. Cela peut prendre plusieurs minutes. |
| 3740 | Pause work and restart | Suspendre le travail et redémarrer |
| 3741 | Pause work and stop | Suspendre le travail et arrêter |
| 3742 | Close BeatNeat status? | Fermer l’état de BeatNeat ? |
| 3743 | Closing status leaves the server and its work running. | Si vous fermez l’état, le serveur et ses tâches continuent. |
| 3744 | Stop server and close | Arrêter le serveur et fermer |
| 3753 | Stop the server while it works? | Arrêter le serveur en plein travail ? |
| 3754 | It finishes the current file. Jobs that can pause continue at the next start. Other jobs finish first. | Le serveur termine le fichier en cours. Les tâches qui peuvent être suspendues reprennent au prochain démarrage. Les autres se terminent d’abord. |
| 3755 | Pause work and stop | Suspendre et arrêter |
| 3756 | Stop the server after this job | Arrêter le serveur après cette tâche |
| 3757 | An update is waiting. Finish the update before starting or stopping the server. | Une mise à jour attend. Terminez-la avant de démarrer ou d’arrêter le serveur. |
| 3758 | Of the {kept} processed, any files already written stay written. | Sur les {kept} traités, les fichiers déjà écrits restent tels quels. |
| 3759 | Work already finished on {kept} is kept. | Le travail terminé sur {kept} est conservé. |
| 3760 | No completed {unit} reported yet for {job}.  | Aucun élément terminé ({unit}) signalé pour {job}.  |
| 3769 | Another program has the server address | Un autre programme utilise l’adresse du serveur |
| 3770 | BeatNeat could not verify the program using this address. | BeatNeat n’a pas pu vérifier le programme qui utilise cette adresse. |
| 3771 | Check which program is running before trying again. | Vérifiez quel programme est en cours avant de réessayer. |
| 3772 | No database backup on record | Aucune sauvegarde de la base enregistrée |
| 3773 | BeatNeat has no record of a verified database backup. | BeatNeat n’a enregistré aucune sauvegarde vérifiée de la base. |
| 3774 | The database backup is overdue | La sauvegarde de la base est en retard |
| 3775 | Disk space is low | Espace disque faible |
| 3776 | {names} · Less than {percent} % free. Make room before changing files. | {names} · Moins de {percent} % libres. Libérez de l’espace avant de modifier des fichiers. |
| 3777 | Disk space is unknown | Espace disque inconnu |
| 3778 | Check that the data drive is available and retry. | Vérifiez que le disque de données est disponible et réessayez. |
| 3779 | Music folders could not be checked | Impossible de vérifier les dossiers de musique |
| 3780 | The check could not finish. | La vérification n’a pas pu se terminer. |
| 3781 | The folder check ran out of time | Délai de vérification des dossiers dépassé |
| 3782 | Some music folders did not answer | Certains dossiers de musique n’ont pas répondu |
| 3783 | Check the drive or connection, then choose Check now to retry. | Vérifiez le disque ou la connexion et choisissez Contrôler maintenant. |
| 3784 | A startup check could not finish | Une vérification au démarrage n’a pas pu se terminer |
| 3785 | Open Activity to see which changes still need you. | Ouvrez Activité pour voir les modifications qui nécessitent votre attention. |
| 3786 | Not enough room for the next backup of the database ({size}). | Espace insuffisant pour la prochaine sauvegarde de la base ({size}). |
| 3787 | Make room or choose a different drive for the next backup. | Libérez de l’espace ou choisissez un autre disque pour la prochaine sauvegarde. |
| 3788 | Opening this window checks the server once. Choose Check now to check the music folders and the recovery drive. This can wake a sleeping drive. | L’ouverture vérifie le serveur une fois. Contrôler maintenant teste aussi les dossiers de musique et le disque de récupération. Cela peut réveiller un disque en veille. |
| 3789 | Choose Check now to check your music folders and recovery drive. | Choisissez « Contrôler maintenant » pour vérifier les dossiers de musique et le disque de récupération. |
| 3814 | Open the local diagnostics folder. Original files can contain private details. | Ouvrir le dossier local de diagnostic. Les fichiers d’origine peuvent contenir des données privées. |
| 3815 | Report saved. Nothing was sent. | Rapport enregistré. Aucun envoi. |
| 3837 | This window writes the library database. It took writing over from the background server, which is stopped; {give} starts it again and lets it write. | Cette fenêtre écrit dans la base de la bibliothèque à la place du serveur en arrière-plan, à présent arrêté. {give} le redémarre et lui permet d’écrire. |
| 3838 | Closing: handing writing back to the background server… | Fermeture : restitution de l’écriture au serveur en arrière-plan… |
| 3839 | This window stopped the background server for Take over writing, but that server did not say how it was started (an older version), so it can't be started again automatically. Until it runs, nothing writes in the background (automation, operation runs, Plex health and sync from the API). | Cette fenêtre a arrêté le serveur en arrière-plan pour prendre la main sur l’écriture. Cette ancienne version n’a pas indiqué son mode de démarrage, ce qui empêche la relance automatique. Aucune écriture en arrière-plan avant la relance (automatisation, opérations, état et synchronisation Plex via l’API). |
| 3840 | The background server didn't restart | Le serveur en arrière-plan n’a pas redémarré |
| 3841 | When BeatNeat closed at {when}, it couldn't start the background server it had stopped for Take over writing: {reason} | À la fermeture à {when}, BeatNeat n’a pas pu relancer le serveur arrêté pour reprendre l’écriture : {reason} |
| 3842 | BeatNeat will finish or safely stop active work as it closes. | À la fermeture, BeatNeat termine ou arrête les tâches en cours en toute sécurité. |
| 3843 | Change refused ·  | Modification refusée ·  |
| 3844 | {action} did not start: answer the open question first | {action} n’a pas démarré : répondez d’abord à la question ouverte |
| 3845 | Not started · what writes changed while the question was open; click {button} again | Non démarré · Les droits d’écriture ont changé pendant la question. Cliquez de nouveau sur {button}. |
| 3846 | Not started · what you clicked changed while this window switched to writing; click {button} again | Non démarré · La sélection a changé au passage en écriture. Cliquez de nouveau sur {button}. |
| 3847 | Not started · this window stays read-only; nothing changed | Non démarré · Cette fenêtre reste en lecture seule. Aucun changement. |
| 3848 | read-only: startup recovery failed. Close BeatNeat and start it again. | lecture seule : échec de la récupération au démarrage. Fermez et relancez BeatNeat. |
| 3849 | The application database is unavailable. | La base de l’application est indisponible. |
| 3850 | Hand writing to the server is not available ·  | Transfert au serveur indisponible ·  |
| 3851 | Hand-over cancelled · nothing changed; this window keeps writing | Transfert annulé · Aucun changement. Cette fenêtre continue d’écrire. |
| 3852 | Give writing back is not available · this window did not take writing over from the background server, or it is not writing now | Restitution impossible · Cette fenêtre n’a pas repris l’écriture du serveur en arrière-plan ou n’écrit pas actuellement. |
| 3853 | Give writing back cancelled · nothing changed; this window keeps writing | Restitution annulée · Aucun changement. Cette fenêtre continue d’écrire. |
| 3854 | The background server still runs. Once it answers read-only beside this window, {button} (the writer chip's menu) hands writing to it. | Le serveur en arrière-plan fonctionne encore. Dès qu’il répond en lecture seule, {button} dans le menu d’écriture lui donne la main. |
| 3855 | The background server did not say how it was started (an older version), so it can't be started from here. Start it with: {hint}. Once it answers, {button} hands writing to it. | L’ancien serveur n’a pas indiqué son mode de démarrage. Relancez-le vous-même avec {hint}. Dès sa réponse, {button} lui donne la main. |
| 3856 | It started again, but it can't take writing from this window: {reason} This window keeps writing. | Il a redémarré mais ne peut pas reprendre l’écriture : {reason} Cette fenêtre continue d’écrire. |
| 3857 | The background server runs again, read-only; this window keeps writing. {button} (the writer chip's menu) hands writing to it. | Le serveur en arrière-plan fonctionne en lecture seule. Cette fenêtre continue d’écrire. {button} dans le menu d’écriture lui donne la main. |
| 3858 | The background server runs again, but this window no longer writes, so nothing was handed over.  | Le serveur en arrière-plan fonctionne à nouveau, mais cette fenêtre n’écrit plus. Aucun transfert.  |
| 3859 | The background server runs again, read-only; this window keeps writing. Once it answers, {button} (the writer chip's menu) hands writing to it. | Le serveur fonctionne en lecture seule. Cette fenêtre continue d’écrire. Dès sa réponse, {button} dans le menu d’écriture lui donne la main. |
| 3860 | It started again but has not answered yet, so this window keeps writing. Once it answers, {button} (the writer chip's menu) hands writing to it. | Il a redémarré mais n’a pas encore répondu. Cette fenêtre continue d’écrire. Dès sa réponse, {button} dans le menu d’écriture lui donne la main. |
| 3861 | It could not be started again: {reason} This window keeps writing. | Relance impossible : {reason} Cette fenêtre continue d’écrire. |
| 3862 | Give writing back stopped · nothing changed; this window keeps writing | Restitution arrêtée · Aucun changement. Cette fenêtre continue d’écrire. |
| 3863 | Starting the background server failed ({message}). This window keeps writing. | Échec du démarrage du serveur en arrière-plan ({message}). Cette fenêtre continue d’écrire. |
| 3864 | Hand-over cancelled · this window is not writing now, so there is nothing to hand over | Transfert annulé · Cette fenêtre n’écrit pas et ne peut rien transférer |
| 3865 | Hand-over not started · try again in a moment | Transfert non démarré · réessayez dans un instant |
| 3866 | Handing writing to the server · it takes at most about a minute and cannot stop halfway | Transfert · environ une minute au maximum, sans interruption possible |
| 3867 | The hand-over to the server failed ({message}). If the server did not take writing, the next change made here takes it back; the server also takes it by itself within about 20 seconds. | Échec du transfert au serveur ({message}). S’il n’a pas pris la main, la prochaine modification ici la reprend. Le serveur prend aussi la main de lui-même sous 20 secondes environ. |
| 3868 | Take over writing is not available ·  | Prise en main indisponible ·  |
| 3869 | Take over writing is not available · nothing was asked of the lease holder | Prise en main impossible · aucune demande au programme qui écrit |
| 3870 | Take over cancelled · nothing was asked of the server; the window stays read-only | Prise en main annulée · aucune demande au serveur. La fenêtre reste en lecture seule |
| 3871 | Taking over writing · stopping; once asked to drain, the server keeps draining | Arrêt de la prise en main · le serveur termine ses tâches si la demande est déjà faite |
| 3872 | Taking over writing · draining now, without waiting for the server to be idle | Prise en main · fin des tâches sans attendre que le serveur soit libre |
| 3873 | Take over stopped · nothing was asked of the server; the window stays read-only | Prise en main arrêtée · aucune demande au serveur. La fenêtre reste en lecture seule |
| 3874 | Took over writing · the background server has exited; startup recovery runs first, changes are refused until it has finished | Écriture reprise · serveur arrêté. Les modifications sont refusées jusqu’à la fin de la récupération au démarrage |
| 3875 | {button} asks the server from here, after checking that it still holds the lease (refused once it has started exiting). | {button} interroge le serveur après vérification de son droit d’écriture. Refus s’il est en train de quitter. |
| 3876 | Take over writing failed ({message}); this window stays read-only. | Échec de la prise en main ({message}). Cette fenêtre reste en lecture seule. |
| 3877 | Drain not cancelled · Take over writing is waiting for the server again; stop waiting first (the Taking over… chip's menu) | Arrêt non annulé · la prise en main attend à nouveau le serveur. Arrêtez d’abord l’attente dans le menu Prise en main… |
| 3878 | Cancelling the server's drain failed ({message}); it may still be draining. This window stays read-only. | Échec de l’annulation ({message}). Le serveur termine peut-être encore ses tâches. Cette fenêtre reste en lecture seule. |
| 3898 | Ask the background server that holds the database writer lease to drain and exit, then take the lease (asks for confirmation first). | Après confirmation, demander au serveur de terminer ses tâches et de quitter puis reprendre l’écriture. |
| 3899 | Stop waiting; the window stays read-only and the server keeps draining. | Cesser d’attendre. La fenêtre reste en lecture seule et le serveur termine ses tâches. |
| 3900 | Let the background server on this computer write instead of this window: once nothing runs here, the server takes writing and this window becomes read-only (asks for confirmation first). | Après confirmation et à la fin des tâches locales, le serveur prend la main. Cette fenêtre passe en lecture seule. |
| 3901 | Start the background server again and let it write instead of this window: once nothing runs here, it takes writing and this window becomes read-only (asks for confirmation first). | Après confirmation, relancer le serveur. À la fin des tâches locales, il écrit et cette fenêtre passe en lecture seule. |
| 3902 | Let the background server on this computer write instead of this window (offered while it runs read-only beside this window). | Laisser le serveur local écrire à la place de cette fenêtre quand il est en lecture seule. |
| 3903 | Ask the background server that writes now to stop, then write here (offered while this window is read-only beside it). | Demander au serveur qui écrit de s’arrêter pour écrire ici, quand cette fenêtre est en lecture seule. |
| 3904 | Start the background server this window took writing from again, and let it write (offered after Take over writing, while that server is stopped). | Après la prise en main, relancer le serveur arrêté pour lui rendre l’écriture. |
| 3905 | The background server on this computer is running read-only, because this window writes the library database. Hand writing to it? | Le serveur local est en lecture seule car cette fenêtre écrit dans la base de la bibliothèque. Lui transférer l’écriture ? |
| 3906 | This window first waits until nothing runs here, then stops starting changes. | Cette fenêtre attend la fin de ses tâches puis ne lance plus de modifications. |
| 3907 | The server takes writing and checks for interrupted work first. | Le serveur reprend l’écriture et vérifie d’abord les tâches interrompues. |
| 3908 | This window becomes read-only. Changes that can run on the server go through it; Take over writing… brings writing back here. | Cette fenêtre passe en lecture seule. Les modifications possibles passent par le serveur. Prendre la main sur l’écriture… rétablit l’écriture ici. |
| 3909 | If the server has not taken writing within {seconds} seconds, this window takes it back and says so. | Si le serveur ne prend pas la main dans les {seconds} secondes, cette fenêtre la reprend et vous prévient. |
| 3910 | This window could not read which process holds the database writer lease, so it asks nothing of any process. When that process stops, the next change made here takes the lease (startup recovery runs first). | Impossible d’identifier le programme qui écrit. Aucune demande envoyée. Après son arrêt, la prochaine modification ici reprend la main après récupération. |
| 3911 | After it stops, the next change made here takes the lease (startup recovery runs first). | Après son arrêt, la prochaine modification ici reprend la main après la récupération au démarrage. |
| 3912 | {name} holds the database writer lease: another BeatNeat window. A desktop window cannot be drained, so this window asks nothing of it. Close that window (it releases the lease when it closes).  | {name} écrit dans la base depuis une autre fenêtre BeatNeat. Aucune demande possible. Fermez cette fenêtre pour libérer l’écriture.  |
| 3913 | {name} holds the database writer lease: the automation MCP server. This window can drain only the background server, so it asks nothing of the MCP server; the client that started it stops it (or drains it over MCP).  | {name}, le serveur MCP, écrit dans la base. Seul le serveur en arrière-plan peut être arrêté ici. Aucune demande MCP. Le client qui l’a lancé doit l’arrêter.  |
| 3914 | {name} holds the database writer lease. This window can drain only the background server, so it asks nothing of this process.  | {name} écrit dans la base. Seul le serveur en arrière-plan peut être arrêté ici. Aucune demande envoyée.  |
| 3915 | {name} holds the database writer lease, but it runs on another computer ({host}); this window drains only a background server on this computer, so it asks nothing of it. Drain it where it runs (beatneat automation drain).  | {name} écrit dans la base sur un autre ordinateur ({host}). Cette fenêtre agit uniquement en local et n’envoie aucune demande. Exécutez beatneat automation drain sur cet ordinateur.  |
| 3916 | Take over writing from the background server? | Reprendre l’écriture du serveur en arrière-plan ? |
| 3917 | {wait} (recommended): this window asks for the drain only after the server has run no operation for {duration}. A client's ledger batch runs as separate operations (approve, Full Auto, verify); waiting keeps a batch from being cut between them. It waits at most {limit} and then asks nothing. {now} asks at once: a batch between two of its steps is left half done (recoverable). | {wait} (recommandé) : la fenêtre attend {duration} sans opération sur le serveur. Un lot comporte plusieurs étapes (approbation, mode automatique, vérification). Attendre évite une interruption entre elles. Au bout de {limit}, aucune demande n’est envoyée. {now} agit immédiatement et peut interrompre un lot entre deux étapes. Il reste récupérable. |
| 3919 | This window took writing over from the background server, which stopped. Give writing back to it? | Cette fenêtre a repris l’écriture du serveur en arrière-plan, qui s’est arrêté. Lui rendre la main ? |
| 3920 | BeatNeat starts the server again, as it does when this window closes. | BeatNeat relance le serveur comme à la fermeture de cette fenêtre. |
| 3921 | Once it answers, this window waits until nothing runs here, then hands writing to it. | Dès sa réponse, cette fenêtre attend la fin de ses tâches puis lui transfère l’écriture. |
| 3922 | The server checks for interrupted work first, then writes. This window becomes read-only; Take over writing… brings writing back here. | Le serveur vérifie les tâches interrompues puis écrit. Cette fenêtre passe en lecture seule. Prendre la main sur l’écriture… lui rend la main. |
| 3923 | If the server has not taken writing within {seconds} seconds of the hand-over, this window takes it back and says so. | Si le serveur ne prend pas la main dans les {seconds} secondes, cette fenêtre la reprend et vous prévient. |
| 3924 | Hand writing to the server? | Transférer l’écriture au serveur ? |
| 3925 | Give writing back to the background server? | Rendre la main au serveur en arrière-plan ? |
| 3926 | This window hands writing over only when nothing runs in it. Running now: | Cette fenêtre ne transfère l’écriture qu’à la fin de ses tâches. En cours : |
| 3927 | {wait} waits until it has finished (its progress shows meanwhile; stop it in the activity strip to hand over sooner). Cancel changes nothing. | {wait} attend la fin et affiche la progression. Arrêtez la tâche dans la barre d’activité pour transférer plus tôt. Annuler ne change rien. |
| 3928 | Ask the server to drain at once, without waiting for it to be idle. | Demander au serveur de terminer ses tâches sans attendre qu’il soit libre. |
| 3929 | Stop the take-over: before the drain request nothing is asked of the server; after it, the server keeps draining. | Arrêter la prise en main. Avant la demande, le serveur ne reçoit rien. Après, il continue de terminer ses tâches. |
| 3930 | Stop waiting and keep writing here; nothing has changed yet. | Cesser d’attendre et continuer d’écrire ici. Rien n’a changé. |
| 3931 | The hand-over takes at most about a minute; it cannot stop halfway. | Le transfert dure au plus une minute environ et ne peut pas être interrompu. |
| 3950 | Waiting for the background server to connect. Try Undo again once it connects. | En attente de la connexion au serveur en arrière-plan. Une fois la connexion établie, réessayez « Annuler la modification ». |
| 3951 | Some checks have no result. | Certains contrôles n’ont pas donné de résultat. |
| 3952 | Could not check free space on the recovery drive. | Impossible de vérifier l’espace libre sur le disque de récupération. |
| 3957 | Disk space is getting low. | L’espace disque sera bientôt insuffisant. |

### Autres avertissements et confirmations (911)

#### Outils

| Nº | Anglais | Traduction proposée |
| ---: | --- | --- |
| 948 | Select damaged MP3 or FLAC files to replace from backup. | Sélectionnez les MP3 ou FLAC endommagés à remplacer depuis la sauvegarde. |
| 949 | Continue or cancel the paused decode check first. | Reprenez ou annulez d’abord le contrôle de décodage en pause. |
| 950 | The comparison ended safely · nothing changed | Comparaison terminée en toute sécurité · aucune modification |
| 951 | Replacement cancelled · nothing changed | Remplacement annulé · aucune modification |
| 952 | Return to Full decode check and preview the replacement again. | Revenez à « Décodage complet » et affichez de nouveau l’aperçu du remplacement. |
| 953 | The write access changed meanwhile. Reopen Full decode check. | L’accès en écriture a changé entre-temps. Rouvrez « Décodage complet ». |
| 954 | Check the folders and songs again and save the ratings and plays. | Revérifier les dossiers et les morceaux, puis enregistrer les notes et les écoutes. |
| 955 | Review the changes and confirm. Music files stay as they are. | Vérifiez les modifications et confirmez. Les fichiers musicaux restent intacts. |
| 956 | Apply cancelled · nothing changed. | Application annulée · aucune modification. |
| 958 | Choose an absolute path ending in .m3u. | Choisissez un chemin absolu se terminant par .m3u. |
| 959 | The playlist request was cancelled. | La demande de liste a été annulée. |
| 960 | The recipe changed. Preview it again. | La recette a changé. Relancez l’aperçu. |
| 962 | Recipe deleted. The Plex playlist and its history are still available. | Recette supprimée. La liste Plex et son historique restent disponibles. |
| 963 | Playlist file change was restored. | La modification du fichier de liste a été annulée. |
| 964 | A selected Library track is no longer available. | Un morceau sélectionné dans la bibliothèque n’est plus disponible. |
| 965 | Keep the Plex playlist and its change history. | La liste de lecture Plex et son historique sont conservés. |
| 966 | No tracks match this recipe. | Aucun morceau ne correspond à cette recette. |
| 967 | The selected change is different. Choose it again. | La modification sélectionnée a changé. Sélectionnez-la à nouveau. |
| 968 | Return to Plex playlists and preview the recipe deletion again. | Revenez aux listes de lecture Plex et vérifiez à nouveau l’aperçu de la suppression de la recette. |
| 972 | Plex playlist change was restored. | La modification de la liste Plex a été annulée. |
| 973 | Select 1 to 500 scanned tracks in Library. | Sélectionnez de 1 à 500 morceaux analysés dans la bibliothèque. |
| 974 | Plex targets are unavailable. You can choose a playlist file. | Les destinations Plex sont indisponibles. Vous pouvez choisir un fichier de liste de lecture. |
| 975 | The playlist already matches this recipe. | La liste correspond déjà à cette recette. |
| 976 | Verify the current file and confirm the saved order after writing. | Vérifier le fichier actuel et confirmer l’ordre enregistré après écriture. |
| 977 | Verify the current order, then read back each Plex change. | Vérifier l’ordre actuel, puis relire chaque modification dans Plex. |
| 978 | Verify the current playlist before restoring its prior contents. | Vérifier la liste actuelle avant de restaurer son contenu antérieur. |
| 979 | The write access changed meanwhile. Reopen Plex playlists. | L’accès en écriture a changé entre-temps. Rouvrez les listes de lecture Plex. |
| 981 | 1 · BPM or key is unavailable for {n} track. Read any still-unread tags, then preview again.<br>2 · BPM or key is unavailable for {n} tracks. Read any still-unread tags, then preview again.<br>1 000 000 · BPM or key is unavailable for {n} tracks. Read any still-unread tags, then preview again. | 1 · Il manque les BPM ou la tonalité pour {n} morceau. Lisez les tags restants, puis relancez l’aperçu.<br>2 · Il manque les BPM ou la tonalité pour {n} morceaux. Lisez les tags restants, puis relancez l’aperçu.<br>1 000 000 · Il manque les BPM ou la tonalité pour {n} morceaux. Lisez les tags restants, puis relancez l’aperçu. |
| 982 | 1 · {n} track left out by the 500-track limit<br>2 · {n} tracks left out by the 500-track limit<br>1 000 000 · {n} tracks left out by the 500-track limit | 1 · {n} morceau écarté au-delà de la limite de 500<br>2 · {n} morceaux écartés au-delà de la limite de 500<br>1 000 000 · {n} morceaux écartés au-delà de la limite de 500 |
| 983 | 1 · The BPM, key and mood tags of {n} track are not read yet, so this recipe cannot list every match. Choose “{button}” to read them.<br>2 · The BPM, key and mood tags of {n} tracks are not read yet, so this recipe cannot list every match. Choose “{button}” to read them.<br>1 000 000 · The BPM, key and mood tags of {n} tracks are not read yet, so this recipe cannot list every match. Choose “{button}” to read them. | 1 · Les tags de BPM, de tonalité et d’ambiance de {n} morceau ne sont pas encore lus, donc cette recette ne peut pas lister toutes les correspondances. Choisissez « {button} » pour les lire.<br>2 · Les tags de BPM, de tonalité et d’ambiance de {n} morceaux ne sont pas encore lus, donc cette recette ne peut pas lister toutes les correspondances. Choisissez « {button} » pour les lire.<br>1 000 000 · Les tags de BPM, de tonalité et d’ambiance de {n} morceaux ne sont pas encore lus, donc cette recette ne peut pas lister toutes les correspondances. Choisissez « {button} » pour les lire. |
| 984 | Available when {job} finishes. | Disponible à la fin de l’opération suivante : {job}. |
| 985 | If the paused batch also included Kodi, continuing sends those changes to Kodi too. | Si le lot en pause comprenait aussi des modifications pour Kodi, la reprise les envoie également à Kodi. |
| 986 | If Plex is enabled, BeatNeat asks Plex to rescan the affected folders after removal. If Plex rejects a folder scan, BeatNeat can request a full music library scan. | Si Plex est activé, BeatNeat lui demande de réanalyser les dossiers concernés après le retrait. Si Plex refuse, BeatNeat peut demander une analyse de toute la bibliothèque musicale. |
| 987 | Find the affected files and run synchronization now. This can update Plex for those files. | Recherche les fichiers concernés et lance la synchronisation. BeatNeat met à jour les entrées correspondantes dans Plex si nécessaire. |
| 988 | Run Sync to Plex again. | Relancez « Synchroniser avec Plex ». |
| 990 | Plex Sync is already active · use Cancel Plex Sync to stop it | Une synchronisation Plex est déjà en cours. Utilisez « Annuler la synchronisation Plex » pour l’arrêter. |
| 992 | The check before the update changed, so nothing was sent to Plex. | Le contrôle avant la mise à jour a donné un résultat différent. Rien n’a été envoyé à Plex. |
| 993 | Plex comparison cancelled - no synchronization request sent | Comparaison Plex annulée – aucune demande de synchronisation envoyée |
| 994 | The comparison with Plex stopped before anything was sent to Plex. | La comparaison avec Plex s’est arrêtée avant tout envoi à Plex. |
| 995 | Plex Sync could not access the application database | La synchronisation Plex n’a pas pu accéder à la base de données de l’application |
| 996 | The Plex sync did not finish · your music files are unchanged | La synchronisation Plex ne s’est pas terminée · vos fichiers musicaux sont inchangés |
| 997 | Plex did not accept the request. Check Settings &gt; Plex and media servers &gt; Connection and retry. | Plex n’a pas accepté la requête. Vérifiez Paramètres &gt; Plex et serveurs multimédias &gt; Connexion et réessayez. |
| 998 | Navidrome picks up the playlist file at its next scan. | Navidrome détectera le fichier de liste de lecture lors de sa prochaine analyse. |
| 999 | Read BPM, key and mood tags to confirm every match. | Lisez les tags de tempo (BPM), de tonalité et d’ambiance pour confirmer toutes les correspondances. |
| 1000 | Plex Sync preview was invalid · no request sent | Aperçu de synchronisation Plex invalide · aucune requête envoyée |
| 1001 | Plex Sync preview could not be displayed. | Impossible d’afficher l’aperçu de la synchronisation Plex. |
| 1002 | Plex update paused. Continue to check the remaining files. | Mise à jour Plex en pause. Choisissez « Reprendre » pour contrôler les fichiers restants. |
| 1003 | Plex Sync paused. Continue to compare the scope again. | Synchronisation Plex en pause. Choisissez « Reprendre » pour comparer à nouveau le périmètre. |
| 1004 | Read BPM, key and mood tags before this recipe can confirm every match. | Pour que ces règles puissent confirmer toutes les correspondances, lisez d’abord les tags de tempo (BPM), de tonalité et d’ambiance. |
| 1005 | Continue the paused Plex update before synchronizing. | Reprenez la mise à jour Plex en pause avant de synchroniser. |
| 1006 | Select one or more tracks in Library for Plex Sync | Sélectionnez au moins un morceau dans Bibliothèque pour la synchronisation Plex |
| 1007 | Choose a saved Scan Scope folder for Plex Folder Sync | Choisissez un dossier enregistré dans le périmètre d’analyse pour synchroniser les dossiers avec Plex |
| 1009 | The recipe matches more than 1,000,000 songs. | Plus de 1 000 000 de morceaux correspondent aux règles. |
| 1010 | The update stopped before it finished. Plex may have received a part of it. Compare again to see what is left. | La mise à jour s’est arrêtée avant la fin. Plex en a peut-être reçu une partie. Relancez la comparaison pour voir ce qu’il reste. |
| 1011 | Plex lists each spelling of an artist separately. This tool finds artists spelled more than one way and gives each one spelling, in your files and in Plex. Only the artist and album artist tags change; files are renamed by your template. | Plex répertorie séparément chaque orthographe d’un nom d’artiste. Cet outil les harmonise dans vos fichiers et dans Plex. Seuls les tags d’artiste et d’artiste de l’album changent. Les fichiers sont renommés selon votre modèle. |
| 1012 | A unification names at most {limit} artists: the first {first} of the {selected} checked are planned; preview again for the rest. | L’harmonisation est limitée à {limit} artistes. Les {first} premiers des {selected} artistes cochés sont prévus. Affichez un nouvel aperçu pour les autres. |
| 1016 | Back up each file and verify the copy. | Sauvegarder chaque fichier et vérifier la copie. |
| 1017 | Check each file is exactly as the audit read it. | Vérifier que chaque fichier est resté identique depuis le contrôle. |
| 1018 | Check each file is exactly as the preview read it and the new name is free. | Vérifier que chaque fichier est identique à celui de l’aperçu et que le nouveau nom est libre. |
| 1019 | Writes of older versions saved the ID3v1 trailer's comment as an extra ID3v2 frame. Where evidence proves a write added it, this tool removes that frame; the comment stays in the trailer and nothing else changes. | Les anciennes versions copiaient le commentaire du bloc ID3v1 de fin de fichier dans une trame ID3v2 supplémentaire. Cet outil ne retire la trame que si son ajout lors de l’écriture est prouvé. Le commentaire d’origine et tout le reste sont conservés. |
| 1020 | Writes of older versions could drop or join credits (the involved people, several producers, composers or labels). Where evidence of the original credits remains, this tool writes them back exactly; nothing else changes. | Les anciennes versions pouvaient omettre ou regrouper les crédits des participants, producteurs, compositeurs ou labels. Si les crédits d’origine sont encore attestés, cet outil les rétablit à l’identique sans autre modification. |
| 1022 | A repair names at most {limit} files: the first {first} of the {selected} checked are planned; preview again for the rest. | La réparation est limitée à {limit} fichiers. Les {first} premiers des {selected} fichiers cochés sont prévus. Affichez un nouvel aperçu pour les autres. |
| 1023 | {files&#95;text} renamed to fit: its path is too long to keep. | Renommage de {files&#95;text} en raison de chemins trop longs. |
| 1025 | Record the new spelling in Activity. | Consigner la nouvelle orthographe dans Activité. |
| 1026 | Rename each file, check it and record the rename in Activity. | Renommer chaque fichier, le contrôler et consigner le renommage dans Activité. |
| 1027 | Record the repair in Activity. | Consigner la réparation dans Activité. |
| 1028 | Little room for backups: {detail} | Peu d’espace pour les sauvegardes – {detail} |
| 1029 | Some files hold AAC (MP4) or other audio under an .mp3 name, so no writer can tag them. This tool renames each to its content's extension in the same folder (.m4a for AAC), never over another file; its Plex playlists, stars and plays follow it, and Undo puts the old name back. MPEG Layer II audio is converted by its own tool instead. With Matroska: rename audio-only WebM and MKV to .mka on, it also proposes the .mka name media servers add for each audio-only .webm and .mkv file. | Certains fichiers .mp3 contiennent de l’AAC (MP4) ou un autre format audio, ce qui empêche l’écriture des tags. Cet outil adapte l’extension au contenu dans le même dossier (.m4a pour l’AAC), sans écraser de fichier. Les listes de lecture, notes et écoutes de Plex restent associées. Vous pouvez restaurer le nom précédent en annulant la modification. Un autre outil convertit le MPEG Layer II. Si le renommage Matroska est activé, l’outil propose aussi l’extension .mka reconnue par les serveurs multimédias pour les fichiers .webm et .mkv contenant uniquement du son. |
| 1030 | The backup folder has no room for this · {detail} | Espace insuffisant dans le dossier de sauvegarde · {detail} |
| 1031 | Plex is not synchronized and no Plex artist is merged. | Plex n’est pas synchronisé et aucun artiste n’y est fusionné. |
| 1032 | Nothing to rename · {excluded} left out | Rien à renommer · {excluded} exclus |
| 1033 | Nothing to repair · {excluded} left out, {skipped} already consistent. | Rien à réparer · {excluded} exclus, {skipped} déjà cohérents. |
| 1035 | 1 · {n} local playlist line follows the new names, and Undo puts them back.<br>2 · {n} local playlist lines follow the new names, and Undo puts them back.<br>1 000 000 · {n} local playlist lines follow the new names, and Undo puts them back. | 1 · {n} ligne de liste de lecture locale est mise à jour. Annuler la modification la rétablit.<br>2 · {n} lignes de listes de lecture locales sont mises à jour. Annuler la modification les rétablit.<br>1 000 000 · {n} lignes de listes de lecture locales sont mises à jour. Annuler la modification les rétablit. |
| 1036 | Preview ready: {files&#95;text} would change. Apply… asks once before anything is written. | Aperçu prêt. Modifications prévues pour {files&#95;text}. « Appliquer… » demande une seule confirmation avant l’écriture. |
| 1037 | A file written for one album can keep MusicBrainz identifiers of an album it was on before, so Plex may group it with the wrong album. This tool writes the chosen release's identifiers and removes the former ones; nothing else changes. | Un fichier peut conserver les identifiants MusicBrainz d’un ancien album. Plex risque alors de l’associer au mauvais album. Cet outil écrit les identifiants de l’édition choisie et retire les anciens sans autre modification. |
| 1038 | Rename files whose name follows the artist, by your template. | Renommer selon votre modèle les fichiers dont le nom dépend de l’artiste. |
| 1039 | Each of {files&#95;text} gets its content's extension, or the .mka name media servers add, in the same folder | Dans le même dossier, {files&#95;text} prennent l’extension correspondant au contenu ou l’extension .mka reconnue par les serveurs multimédias |
| 1040 | Each of {files&#95;text} gets the .mka name in the same folder, which media servers add | L’extension .mka reconnue par les serveurs multimédias est attribuée à {files&#95;text} dans le même dossier |
| 1041 | A media server may list the renamed file as a new item: its Plex playlist entries, stars and plays follow it, and other servers are told the old and new paths. | Un serveur multimédia peut considérer le fichier renommé comme un nouvel élément. Ses listes de lecture, étoiles et écoutes Plex restent associées. Les autres serveurs reçoivent l’ancien et le nouveau chemin. |
| 1042 | Its Plex playlist entries, stars and plays follow it to the new name. | Les entrées des listes de lecture Plex, les étoiles et les écoutes suivent le nouveau nom. |
| 1043 | Preview ready: {files&#95;text} would be renamed. Apply… asks once before anything is renamed. | Aperçu prêt. Renommage prévu pour {files&#95;text}. « Appliquer… » demande une seule confirmation avant le renommage. |
| 1044 | Each of {files&#95;text} gets its content's extension in the same folder | L’extension de {files&#95;text} est adaptée au contenu dans le même dossier |
| 1045 | The planned values are written to {files&#95;text}. | Les valeurs prévues sont écrites dans {files&#95;text}. |
| 1046 | Scan the renamed files again as their real format and update Plex. | Réanalyser les fichiers renommés dans leur format réel et mettre Plex à jour. |
| 1047 | Write the new artist tags into a copy, verify it and put it in place. | Écrire les nouveaux tags d’artiste dans une copie, la vérifier et la mettre en place. |
| 1048 | Write the planned values into a copy, verify it and put it in place. | Écrire les valeurs prévues dans une copie, la vérifier et la mettre en place. |
| 1050 | Put the verified backup back in place and verify it. | Remettre la sauvegarde vérifiée en place et la vérifier à nouveau. |
| 1051 | Check each renamed file and its former name are as the rename left them. | Vérifier que chaque fichier renommé est inchangé et que son ancien nom est toujours libre. |
| 1052 | Record the Undo in Activity, which keeps both. | Consigner l’annulation dans Activité, qui conserve les deux. |
| 1053 | Every file of this rename gets its former name back, if it is still exactly as the rename left it. | Chaque fichier renommé retrouve son ancien nom s’il est resté strictement identique depuis le renommage. |
| 1054 | Put the former name back and verify the file. | Rétablir l’ancien nom et vérifier le fichier. |
| 1055 | Also unify the checked artists' aliases, typos and diacritics (the Review class). Checking an artist of the Review class includes its own review variants anyway. | Harmonise aussi les pseudonymes, fautes de frappe et signes diacritiques des artistes cochés. Cocher un artiste de la catégorie « À vérifier » inclut toujours ses variantes. |
| 1056 | Integrity findings are advisory, source-bound, and never authorize deletion. Hover an Integrity cell for its persisted summary. | Les résultats d’intégrité sont indicatifs et liés à la source vérifiée. Ils n’autorisent jamais la suppression. Survolez une cellule de la colonne Intégrité pour lire le résumé enregistré. |
| 1057 | Repair cancelled · nothing changed | Réparation annulée · aucune modification |
| 1058 | Write the file without its incomplete last frame and verify the result. | Écrire le fichier sans sa dernière trame incomplète et vérifier le résultat. |
| 1059 | Frame repair is unavailable in Safe Mode. | La réparation des trames est indisponible en mode sans échec. |
| 1060 | The final-frame repair of the selected files is one confirmed batch that finishes in seconds: it can't hold part-way. | La réparation des dernières trames des fichiers sélectionnés s’effectue en une seule opération confirmée. Elle ne prend que quelques secondes et ne peut pas être mise en pause. |
| 1061 | Frame repair preview failed · {error} | Échec de l’aperçu de la réparation des trames · {error} |
| 1062 | Record the repair so it can be undone. | Enregistrer la réparation pour pouvoir l’annuler. |
| 1063 | The repair preview did not match these files. | L’aperçu de la réparation ne correspond pas à ces fichiers. |
| 1064 | May be missing audio. Choose files in Tools &gt; Audio files &gt; Repair MP3 duration headers. | Il manque peut-être du son. Choisissez des fichiers dans Outils &gt; Fichiers audio &gt; Réparer les en-têtes de durée MP3. |
| 1065 | None of the selected files ends in a truncated MP3 frame. | Aucun des fichiers sélectionnés ne se termine par une trame MP3 incomplète. |
| 1066 | Frame repair did not finish · check Activity for completed repairs | Réparation des trames inachevée · Consultez Activité pour voir les réparations terminées |
| 1067 | A lossless repair is one confirmed batch of verified writes: it can't hold part-way. | La réparation sans perte forme un seul lot confirmé d’écritures vérifiées et ne peut pas être mise en pause. |
| 1068 | Select one or more files to repair. | Sélectionnez un ou plusieurs fichiers à réparer. |
| 1069 | The repair preview must be refreshed before confirming. | Actualisez l’aperçu de la réparation avant de confirmer. |
| 1070 | Audio repair is unavailable in Safe Mode. | La réparation audio est indisponible en mode sans échec. |
| 1071 | The selected files changed. Preview again. | Les fichiers sélectionnés ont changé. Relancez l’aperçu. |
| 1072 | Repair stopped · check Activity for completed files | Réparation arrêtée · Consultez Activité pour voir les fichiers traités |
| 1073 | Repair result unavailable · check Activity | Résultat de la réparation indisponible · Consultez Activité |
| 1074 | The write access changed meanwhile. Open a fresh preview. | L’accès en écriture a changé entre-temps. Ouvrez un nouvel aperçu. |
| 1075 | The write access changed meanwhile. Preview again. | L’accès en écriture a changé entre-temps. Relancez l’aperçu. |
| 1092 | Another copy is in your library: {name}. | Votre bibliothèque contient une autre copie : {name}. |
| 1093 | Select every track in the album to write its album gain. | Sélectionnez tous les morceaux de l’album pour écrire son gain. |
| 1094 | Enable loudness tag writes in Settings to preview changes. | Dans les paramètres, activez l’écriture des tags de volume pour afficher l’aperçu. |
| 1095 | The album folder could not be checked. | Impossible de contrôler le dossier de l’album. |
| 1096 | Every album track must be measurable and writable. | Il faut pouvoir mesurer et modifier chaque morceau de l’album. |
| 1097 | No eligible tag changes in this selection. | Aucune modification de tag n’est possible pour cette sélection. |
| 1098 | Album gain requires a complete set of distinct track positions. | Le gain d’album nécessite une numérotation complète et sans doublons. |
| 1099 | Every file in this write was already processed. | Tous les fichiers de cette écriture ont déjà été traités. |
| 1100 | Every album track must be readable and writable. | Tous les morceaux de l’album doivent être accessibles en lecture et en écriture. |
| 1101 | The album folder changed since scanning. Scan it again. | Le dossier de l’album a changé depuis l’analyse. Relancez celle-ci. |
| 1102 | Restored the verified backup. | Sauvegarde vérifiée restaurée. |
| 1103 | ReplayGain tags changed while planning. Preview the album again. | Les tags ReplayGain ont changé pendant la préparation. Rouvrez l’aperçu de l’album. |
| 1104 | Too many files in this folder to check album membership | Trop de fichiers dans ce dossier pour contrôler la composition de l’album |
| 1105 | Undo the last loudness write? | Annuler la dernière écriture des tags de volume ? |
| 1106 | Write the previewed ReplayGain tags? | Écrire les tags ReplayGain de l’aperçu ? |
| 1107 | BeatNeat can't write to the library now. Try again in a moment. | BeatNeat ne peut pas écrire dans la bibliothèque pour le moment. Réessayez dans un instant. |
| 1108 | Nothing more was written; the files already written stay written, with their Undo. | Aucune autre écriture n’a eu lieu. Les modifications déjà écrites sont conservées et restent réversibles. |
| 1109 | Lossless gain changes MP3 audio in 1.5 dB steps. AAC files get playback tags only, as the AAC files with lossless gain setting chooses. | Le gain sans perte ajuste le MP3 par pas de 1,5 dB. Conformément au réglage du gain sans perte pour les fichiers AAC, seuls les tags de lecture sont écrits pour ces fichiers. |
| 1111 | Album tags are held until the full album is selected. | Les tags de l’album restent en attente tant que l’album entier n’est pas sélectionné. |
| 1112 | Adjust MP3 and AAC-LC frame gain in 1.5 dB steps without re-encoding. HE-AAC and files that can't be checked get playback tags only. | Ajuste le gain des trames MP3 et AAC-LC par pas de 1,5 dB sans réencodage. Seuls les tags de lecture sont écrits pour les fichiers HE-AAC ou impossibles à vérifier. |
| 1113 | Lossless gain changes MP3 and AAC-LC audio in 1.5 dB steps and proves each change by decoding. HE-AAC and any AAC file that can't be checked exactly get playback tags only. | Le gain sans perte ajuste l’audio MP3 et AAC-LC par pas de 1,5 dB. Chaque modification est vérifiée par décodage. Seuls les tags de lecture sont écrits pour les fichiers HE-AAC et les fichiers AAC impossibles à vérifier exactement. |
| 1114 | Available for tags only in your settings. | Vos paramètres ne le permettent que pour les tags. |
| 1116 | Apply a shared album gain and measure fresh track and album tags. | Appliquer le même gain à tout l’album et mesurer de nouvelles valeurs pour les tags des morceaux et de l’album. |
| 1118 | Write playback loudness tags and keep the audio unchanged. | Écrit les tags de volume pour la lecture sans modifier l’audio. |
| 1119 | Check the current file and its backup before restoring. | Vérifier le fichier actuel et sa sauvegarde avant la restauration. |
| 1120 | Undo restores the exact original file. | L’annulation restaure le fichier d’origine à l’identique. |
| 1121 | Decode and verify each changed file. | Décoder et vérifier chaque fichier modifié. |
| 1123 | No selected file has a backup copy that decodes better. | Aucun fichier sélectionné n’a de sauvegarde présentant moins d’erreurs de décodage. |
| 1124 | frames don't verify | les trames ne passent pas la vérification |
| 1125 | gap removal cannot be verified because the first frames need data from before the start of this recording | impossible de vérifier le retrait de l’intervalle, car les premières trames nécessitent des données antérieures au début de cet enregistrement |
| 1126 | a tag block sits before its audio | un bloc de tags précède l’audio |
| 1127 | a container box other than the media data is cut short | un bloc du conteneur autre que les données multimédias est tronqué |
| 1128 | the file changed while it was read | le fichier a changé pendant la lecture |
| 1129 | the checksum repair needs complete, consecutive audio frames | la réparation des sommes de contrôle exige des trames audio complètes et consécutives |
| 1130 | Recalculate the listed frame checksums and apply any listed playing-time repairs. Encoded audio is preserved and both files must decode to identical sound. | Recalculer les sommes de contrôle des trames indiquées et appliquer les corrections de durée prévues. L’audio encodé est conservé et les deux fichiers doivent produire un son identique au décodage. |
| 1131 | Vorbis comments and pictures stay. | Les commentaires Vorbis et les images sont conservés. |
| 1132 | Check each file is exactly as it was in the preview. | Vérifier que chaque fichier est identique à celui de l’aperçu. |
| 1133 | the file is not an MP4 container | le fichier n’est pas un conteneur MP4 |
| 1134 | its container size already matches the file | la taille du conteneur correspond déjà au fichier |
| 1135 | the decoder could not verify the audio | le décodeur n’a pas pu vérifier l’audio |
| 1136 | ffmpeg is not available | ffmpeg est indisponible |
| 1137 | the decoder could not play the expected audio cleanly | le décodeur n’a pas pu lire l’audio attendu sans erreur |
| 1138 | No selected MP3 is ready for repair. | Aucun MP3 sélectionné n’est prêt à être réparé. |
| 1139 | its header already gives the right playing time | l’en-tête indique déjà la bonne durée de lecture |
| 1140 | 1 ·  {n} file was refused and left unchanged.<br>2 ·  {n} files were refused and left unchanged.<br>1 000 000 ·  {n} files were refused and left unchanged. | 1 ·  {n} fichier refusé et laissé intact.<br>2 ·  {n} fichiers refusés et laissés intacts.<br>1 000 000 ·  {n} fichiers refusés et laissés intacts. |
| 1141 | the proposed repair did not pass verification | la réparation proposée n’a pas passé la vérification |
| 1142 | the header lacks fields needed to keep the gapless information | l’en-tête ne contient pas les champs nécessaires pour préserver la lecture en continu |
| 1143 | None of the selected FLAC files needs a repair. | Aucun fichier FLAC sélectionné n’a besoin d’être réparé. |
| 1144 | its frames verify | les trames sont valides |
| 1145 | the backup copy holds the same bytes | la sauvegarde contient exactement les mêmes octets |
| 1146 | 1 · {n} file has a forgotten padding block between the tags and the audio: it is joined to the tags, nothing is re-encoded and no sample is lost. <br>2 · {n} files have a forgotten padding block between the tags and the audio: it is joined to the tags, nothing is re-encoded and no sample is lost. <br>1 000 000 · {n} files have a forgotten padding block between the tags and the audio: it is joined to the tags, nothing is re-encoded and no sample is lost.  | 1 · Dans {n} fichier, un bloc de remplissage oublié entre les tags et l’audio sera rattaché aux tags. Aucun réencodage ni perte d’échantillons. <br>2 · Dans {n} fichiers, un bloc de remplissage oublié entre les tags et l’audio sera rattaché aux tags. Aucun réencodage ni perte d’échantillons. <br>1 000 000 · Dans {n} fichiers, un bloc de remplissage oublié entre les tags et l’audio sera rattaché aux tags. Aucun réencodage ni perte d’échantillons.  |
| 1147 | Keep the original length tag. | Conserver le tag de durée d’origine. |
| 1148 | None of the selected files has an MP4 container size to correct. | Aucune taille de conteneur MP4 à corriger dans la sélection. |
| 1149 | 1 · {n} file declares more media data than it holds, often the size of a video track a downloader removed. Only that size field is corrected: every audio sample, tag and cover stays byte for byte, and both files must decode to identical audio.<br>2 · {n} files declare more media data than they hold, often the size of a video track a downloader removed. Only that size field is corrected: every audio sample, tag and cover stays byte for byte, and both files must decode to identical audio.<br>1 000 000 · {n} files declare more media data than they hold, often the size of a video track a downloader removed. Only that size field is corrected: every audio sample, tag and cover stays byte for byte, and both files must decode to identical audio. | 1 · {n} fichier déclare plus de données qu’il n’en contient, souvent la taille d’une piste vidéo retirée au téléchargement. Seule cette taille est corrigée. Chaque échantillon, tag et pochette reste identique à l’octet près. Les deux fichiers doivent produire un audio identique au décodage.<br>2 · {n} fichiers déclarent plus de données qu’ils n’en contiennent, souvent la taille d’une piste vidéo retirée au téléchargement. Seule cette taille est corrigée. Chaque échantillon, tag et pochette reste identique à l’octet près. Chaque paire de fichiers doit produire un audio identique au décodage.<br>1 000 000 · {n} fichiers déclarent plus de données qu’ils n’en contiennent, souvent la taille d’une piste vidéo retirée au téléchargement. Seule cette taille est corrigée. Chaque échantillon, tag et pochette reste identique à l’octet près. Chaque paire de fichiers doit produire un audio identique au décodage. |
| 1150 | no copy in the mirror folders | aucune copie dans les dossiers miroirs |
| 1151 | no mirror folder is set (Settings &gt; Tags and names &gt; Genres &gt; Genre repair: mirror folders) | aucun dossier miroir défini (Paramètres &gt; Tags et noms &gt; Genres &gt; Réparation des genres : dossiers miroirs) |
| 1152 | no MPEG audio found | aucun audio MPEG détecté |
| 1153 | the backup copies decode no better | les sauvegardes ne se décodent pas mieux |
| 1154 | not a FLAC file | ce n’est pas un fichier FLAC |
| 1155 | not an MP3 | ce n’est pas un MP3 |
| 1156 | not an M4A or MP4 file | ce n’est ni un fichier M4A ni un fichier MP4 |
| 1157 |  Only the listed length tags (TLEN) change. |  Seuls les tags de durée indiqués (TLEN) changent. |
| 1158 | it is write-protected. Remove the protection, then repair it | le fichier est protégé en écriture. Retirez la protection avant de le réparer |
| 1159 | Record the repair so Activity can undo it, and audit the file again. | Consigner la réparation pour pouvoir l’annuler dans Activité, puis recontrôler le fichier. |
| 1160 | 1 · {n} file is encoded again with the same sample rate, bit depth and channels; the decoded audio is checked to match. <br>2 · {n} files are encoded again with the same sample rate, bit depth and channels; the decoded audio is checked to match. <br>1 000 000 · {n} files are encoded again with the same sample rate, bit depth and channels; the decoded audio is checked to match.  | 1 · {n} fichier est réencodé avec la même fréquence d’échantillonnage, la même profondeur et les mêmes canaux. La concordance de l’audio décodé est vérifiée. <br>2 · {n} fichiers sont réencodés avec la même fréquence d’échantillonnage, la même profondeur et les mêmes canaux. La concordance de l’audio décodé est vérifiée. <br>1 000 000 · {n} fichiers sont réencodés avec la même fréquence d’échantillonnage, la même profondeur et les mêmes canaux. La concordance de l’audio décodé est vérifiée.  |
| 1161 | its audio samples could not be counted | impossible de compter les échantillons audio |
| 1162 | 1 · {n} file gets a header that gives the right playing time. Every audio frame stays byte for byte and both files must decode to identical audio.<br>2 · {n} files get a header that gives the right playing time. Every audio frame stays byte for byte and both files must decode to identical audio.<br>1 000 000 · {n} files get a header that gives the right playing time. Every audio frame stays byte for byte and both files must decode to identical audio. | 1 · {n} fichier reçoit un en-tête indiquant la bonne durée. Chaque trame audio reste identique à l’octet près et les deux fichiers doivent produire un audio identique au décodage.<br>2 · {n} fichiers reçoivent un en-tête indiquant la bonne durée. Chaque trame audio reste identique à l’octet près et chaque paire de fichiers doit produire un audio identique au décodage.<br>1 000 000 · {n} fichiers reçoivent un en-tête indiquant la bonne durée. Chaque trame audio reste identique à l’octet près et chaque paire de fichiers doit produire un audio identique au décodage. |
| 1163 | only MP3 and FLAC files are repaired | seuls les fichiers MP3 et FLAC sont réparés |
| 1164 | extra bytes after the last frame prevent verification of gap removal | des octets après la dernière trame empêchent de vérifier le retrait de l’intervalle |
| 1165 | Undo in Activity puts the original back from the recovery folder. | L’annulation dans Activité restaure l’original depuis le dossier de récupération. |
| 1166 | the file could not be read | impossible de lire le fichier |
| 1167 | its length information could not be verified | la durée indiquée n’a pas pu être vérifiée |
| 1168 | the VBRI repair needs complete, consecutive audio frames | la réparation VBRI exige des trames audio complètes et consécutives |
| 1169 | the VBRI header or its seek table cannot be rebuilt safely | impossible de reconstruire l’en-tête VBRI ou sa table de recherche sans risque |
| 1170 | Write the repaired file beside it and verify it (decoding both files). | Écrire le fichier réparé à côté de l’original et le vérifier en décodant les deux fichiers. |
| 1173 | Verify the current track and its recovery copy before restoring. | Vérifier le morceau actuel et sa copie de récupération avant la restauration. |
| 1184 | Verify the tags and audio before saving each file. | Vérifier les tags et l’audio avant d’enregistrer chaque fichier. |
| 1186 | BeatNeat can't write to the library now. Try again in a moment. | BeatNeat ne peut pas écrire dans la bibliothèque pour le moment. Réessayez dans un instant. |
| 1187 | 1 · {n} file changed since the last scan. Scan its folder, then look again.<br>2 · {n} files changed since the last scan. Scan their folder, then look again.<br>1 000 000 · {n} files changed since the last scan. Scan their folder, then look again. | 1 · {n} fichier a changé depuis la dernière analyse. Analysez son dossier puis relancez la recherche.<br>2 · {n} fichiers ont changé depuis la dernière analyse. Analysez leur dossier puis relancez la recherche.<br>1 000 000 · {n} fichiers ont changé depuis la dernière analyse. Analysez leur dossier puis relancez la recherche. |
| 1188 | Check each song and its original before it is put back. | Vérifier chaque morceau et son original avant la restauration. |
| 1189 | Make the trimmed copy beside the song and compare its sound. | Créer une copie raccourcie à côté du morceau et comparer le son. |
| 1190 | 1 · {n} could not be trimmed and stayed as it was: {why}.<br>2 · {n} could not be trimmed and stayed as they were: {why}.<br>1 000 000 · {n} could not be trimmed and stayed as they were: {why}. | 1 · {n} morceau n’a pas pu être raccourci et reste inchangé : {why}.<br>2 · {n} morceaux n’ont pas pu être raccourcis et restent inchangés : {why}.<br>1 000 000 · {n} morceaux n’ont pas pu être raccourcis et restent inchangés : {why}. |
| 1191 | A player without gapless playback plays an MP3 up to {start} s more at the start and {end} s more at the end. | Sans lecture en continu, un lecteur MP3 peut jouer jusqu’à {start} s de plus au début et {end} s de plus à la fin. |
| 1192 | The trim stopped. {why} | La coupe s’est arrêtée. {why} |
| 1194 | The file is not there any more. Scan its folder, then look again. | Le fichier n’est plus là. Analysez son dossier puis relancez la recherche. |
| 1196 | Nothing was trimmed. {why} | Aucun morceau raccourci. {why} |
| 1197 | No song was to be put back. | Aucun morceau à restaurer. |
| 1198 | No song was trimmed and no file was changed. | Aucun morceau raccourci, aucun fichier modifié. |
| 1199 | 1 · {n} songs can't be trimmed now, for example {first}<br>2 · {n} songs can't be trimmed now, for example {first}<br>1 000 000 · {n} songs can't be trimmed now, for example {first} | 1 · Impossible de raccourcir {n} morceaux pour le moment, par exemple {first}<br>2 · Impossible de raccourcir {n} morceaux pour le moment, par exemple {first}<br>1 000 000 · Impossible de raccourcir {n} morceaux pour le moment, par exemple {first} |
| 1200 | cannot be trimmed. | coupe impossible. |
| 1201 | 1 · The Library could not be updated for {n} song: scan its folder.<br>2 · The Library could not be updated for {n} songs: scan their folders.<br>1 000 000 · The Library could not be updated for {n} songs: scan their folders. | 1 · Impossible de mettre à jour la bibliothèque pour {n} morceau. Analysez son dossier.<br>2 · Impossible de mettre à jour la bibliothèque pour {n} morceaux. Analysez leurs dossiers.<br>1 000 000 · Impossible de mettre à jour la bibliothèque pour {n} morceaux. Analysez leurs dossiers. |
| 1202 | {parts}, and no other was changed.{undo} | {parts}. Aucun autre morceau modifié.{undo} |
| 1203 | 1 · {n} song is still trimmed.<br>2 · {n} songs are still trimmed.<br>1 000 000 · {n} songs are still trimmed. | 1 · {n} morceau reste raccourci.<br>2 · {n} morceaux restent raccourcis.<br>1 000 000 · {n} morceaux restent raccourcis. |
| 1204 | The music that stays is not changed. | La musique conservée reste intacte. |
| 1205 |  Undo is in Activity. |  Vous pouvez annuler la coupe dans Activité. |
| 1206 | 1 · {n} is in a format BeatNeat cannot trim.<br>2 · {n} are in a format BeatNeat cannot trim.<br>1 000 000 · {n} are in a format BeatNeat cannot trim. | 1 · Le format de {n} fichier ne permet pas à BeatNeat de le raccourcir.<br>2 · Le format de {n} fichiers ne permet pas à BeatNeat de les raccourcir.<br>1 000 000 · Le format de {n} fichiers ne permet pas à BeatNeat de les raccourcir. |
| 1207 | BeatNeat can't write to the library now. Try again in a moment. | BeatNeat ne peut pas écrire dans la bibliothèque pour le moment. Réessayez dans un instant. |
| 1226 | The tracks already have this cover. | Les morceaux ont déjà cette pochette. |
| 1229 | 1 · {n} image could not be put back.<br>2 · {n} images could not be put back.<br>1 000 000 · {n} images could not be put back. | 1 · {n} image n’a pas pu être remise en place.<br>2 · {n} images n’ont pas pu être remises en place.<br>1 000 000 · {n} images n’ont pas pu être remises en place. |
| 1232 | Recheck the chosen picture and track identities | Revérifier l’image choisie et l’identité des morceaux |
| 1233 | Check the folders that should receive the new album image files. | Cochez les dossiers qui doivent recevoir les nouvelles images de l’album. |
| 1236 | Plex refused the request | Plex a refusé la demande |
| 1237 | First {limit} of {total} folders. Review the remaining folders separately. | Les {limit} premiers dossiers sur {total}. Vérifiez les autres séparément. |
| 1239 | No usable front cover was found. | Aucune pochette avant utilisable n’a été trouvée. |
| 1241 | Preview moving the listed mixed-album folders' shared images to recovery. | Voir un aperçu du déplacement vers la récupération des images partagées des dossiers de la liste contenant plusieurs albums. |
| 1242 | Preview moving the shared folder images to recovery. | Voir un aperçu du déplacement des images partagées du dossier vers la récupération. |
| 1243 | Preview the folder action before confirming it. | Affichez l’aperçu de l’action sur le dossier avant de la confirmer. |
| 1244 | No Plex poster is ready to repair. | Aucune affiche Plex n’est prête à être réparée. |
| 1245 | There are no eligible same-album folders to choose. | Aucun autre dossier admissible pour cet album. |
| 1246 | No approved cover can be written. | Aucune pochette approuvée ne peut être écrite. |
| 1247 | Two choices include the same folder. Uncheck one folder or remove its copy to the other album folder before previewing again. | Deux choix incluent le même dossier. Décochez-en un ou retirez la copie vers l’autre dossier de l’album avant de rouvrir l’aperçu. |
| 1248 | Preview the approved folder covers before writing. | Affichez l’aperçu des pochettes de dossier approuvées avant l’écriture. |
| 1249 | Record its recovery location | Enregistrer son emplacement de récupération |
| 1250 | Preview the remaining folders before writing again. | Affichez l’aperçu des dossiers restants avant de reprendre l’écriture. |
| 1251 | This selection includes an embedded or discovered cover. This window is read-only while the background server writes. Take over writing to preview it here. | La sélection comprend une pochette intégrée ou trouvée. Cette fenêtre est en lecture seule tant que le serveur en arrière-plan écrit. Prenez la main sur l’écriture pour en voir un aperçu ici. |
| 1253 | The current cover is under your preferred {value} px. | La pochette actuelle est plus petite que les {value} px souhaités. |
| 1254 | The file holding the chosen cover could not be read. | Impossible de lire le fichier contenant la pochette choisie. |
| 1256 | Verify the recovery copies | Vérifier les copies de récupération |
| 1257 | Write and verify the approved covers | Écrire et vérifier les pochettes approuvées |
| 1258 | BeatNeat can't write to the library now. Try again in a moment. | BeatNeat ne peut pas écrire dans la bibliothèque pour le moment. Réessayez dans un instant. |
| 1259 | the file changed since it was reviewed | le fichier a changé depuis sa vérification |
| 1260 | Keep this credit with any copy you share. | Conservez cette mention avec chaque copie que vous partagez. |
| 1261 | Put the verified copy in place. | Mettre en place la copie vérifiée. |
| 1262 | Check the picture code. Copy the whole code from the picture you reviewed. | Vérifiez le code de l’image. Copiez le code entier de l’image que vous avez vérifiée. |
| 1263 | {action} in {path} ({size} px, proposed {proposed}). | {action} dans {path} ({size} px, proposition : {proposed}). |
| 1264 | Enter the web address and code of the picture you reviewed. | Saisissez l’adresse web et le code de l’image que vous avez vérifiée. |
| 1265 | Check each file is still as the write left it. | Vérifier que chaque fichier est resté tel qu’il était après l’écriture. |
| 1266 | Record the write in Activity. | Enregistrer l’écriture dans Activité. |
| 1267 | Record the Undo in Activity. | Consigner l’annulation dans Activité. |
| 1268 | The cover the file has now is the reviewed one: Full Auto leaves it as it is. | La pochette actuelle du fichier a été examinée. Le mode automatique la conserve telle quelle. |
| 1269 | Selected cover: {selected} px. Embedded cover: {embedded} px after the size cap. | Pochette choisie : {selected} px. Pochette intégrée après limitation de la taille : {embedded} px. |
| 1270 | The cover is {size} px, under the preferred {minimum} px: no larger cover was offered, so it is written and marked for a later upgrade. | La pochette de {size} px est plus petite que les {minimum} px souhaités. Aucune image plus grande n’a été proposée. Elle est donc écrite et signalée pour un remplacement ultérieur. |
| 1271 |  The cover is a stand-in for an original that was not found, and is marked so a later check can look for one. |  Cette pochette remplace un original introuvable. Elle est signalée pour permettre une nouvelle recherche de l’original lors d’un prochain contrôle. |
| 1272 | Check each file is exactly as it was in the preview. | Vérifier que chaque fichier est identique à celui de l’aperçu. |
| 1273 | Write the cover into a copy of the file and verify it. | Écrire la pochette dans une copie du fichier et la vérifier. |
| 1274 | This title does not identify one release. Choose a cover for each track. | Ce titre ne permet pas d’identifier une seule parution. Choisissez une pochette par morceau. |
| 1275 | Apply or clear the current cover preview before choosing another image. | Appliquez ou effacez l’aperçu de pochette actuel avant de choisir une autre image. |
| 1276 | The preview exceeds the cover cache. Review fewer albums at once. | L’aperçu dépasse la capacité du cache des pochettes. Examinez moins d’albums à la fois. |
| 1277 | Cancelled.{kept} | Annulé.{kept} |
| 1278 | The chosen cover changed. Review the current image again. | La pochette choisie a changé. Vérifiez à nouveau l’image actuelle. |
| 1279 | BeatNeat can't write to the library now. Try again in a moment. | BeatNeat ne peut pas écrire dans la bibliothèque pour le moment. Réessayez dans un instant. |
| 1280 | The file is empty. | Le fichier est vide. |
| 1281 | This selection is limited to one file. | Cette sélection se limite à un fichier. |
| 1282 | Cover kept by your field policy (Fill only if empty). | La règle de champ « Remplir uniquement si vide » conserve la pochette. |
| 1284 | The track already has this picture. | Le morceau contient déjà cette image. |
| 1285 | Review the current and new front covers before writing. | Comparez la pochette avant actuelle et la nouvelle avant l’écriture. |
| 1286 | Select {count} tracks or fewer for one cover review. | Sélectionnez au plus {count} morceaux par examen des pochettes. |
| 1288 | An album and album artist are needed to share a cover. | Pour partager une pochette, il faut un album et un artiste de l’album. |
| 1289 | Cover kept by your field policy (Never change). | La règle de champ « Ne jamais modifier » conserve la pochette. |
| 1290 | The checked tracks have no cover changes to write. | Aucune modification de pochette à écrire pour les morceaux cochés. |
| 1291 | The cover chosen for {name} was not applied. {reason} | La pochette choisie pour {name} n’a pas été appliquée. {reason} |
| 1294 | The track's tags or embedded cover could not be read. | Impossible de lire les tags ou la pochette intégrée du morceau. |
| 1295 | This window is read-only while the background server writes. Take over writing to write the chosen cover. | Cette fenêtre est en lecture seule pendant les écritures du serveur en arrière-plan. Prenez la main sur l’écriture pour écrire la pochette choisie. |
| 1296 | 1 · Preview ready. {n} track will get its reviewed cover.<br>2 · Preview ready. {n} tracks will get their reviewed cover.<br>1 000 000 · Preview ready. {n} tracks will get their reviewed cover. | 1 · Aperçu prêt. {n} morceau recevra la pochette examinée.<br>2 · Aperçu prêt. {n} morceaux recevront leur pochette examinée.<br>1 000 000 · Aperçu prêt. {n} morceaux recevront leur pochette examinée. |
| 1298 | The write access changed meanwhile. Look in Activity for this change. | L’accès en écriture a changé entre-temps. Retrouvez cette modification dans Activité. |
| 1299 | Choose a JPEG or PNG file for the background server. This window is read-only while the background server writes. Take over writing to use another cover source. | Choisissez un fichier JPEG ou PNG pour le serveur en arrière-plan. Cette fenêtre est en lecture seule pendant les écritures du serveur. Prenez la main sur l’écriture pour utiliser une autre source de pochette. |
| 1300 | BeatNeat can't write to the library now. Try again in a moment. | BeatNeat ne peut pas écrire dans la bibliothèque pour le moment. Réessayez dans un instant. |
| 1302 | Write in batches; each file is read again and left alone if it changed. | Écrire par lots. Chaque fichier est relu et laissé intact s’il a changé. |
| 1304 | {n} tracks changed since the plan and are left out. | Morceaux exclus suite à une modification depuis la préparation : {n}. |
| 1305 | {n} changed since the preview and were left alone. | Modifiés depuis l’aperçu et laissés intacts : {n}. |
| 1307 | Go on from where the repair paused, with the same confirmation. | Reprendre la correction au point d’arrêt avec la même confirmation. |
| 1308 | {n} left out (listed in Activity with their reasons). | Morceaux exclus : {n}. Consultez les motifs dans Activité. |
| 1309 | The repair stopped: {message} | Correction interrompue : {message} |
| 1311 | The undo stopped: {message} | Annulation interrompue : {message} |
| 1312 | {n} could not be written. | Échecs d’écriture : {n}. |
| 1313 | {n} tracks were held by the genre order checks. | Morceaux mis de côté lors du contrôle de l’ordre des genres : {n}. |
| 1314 | This track has a protected content label. | Ce morceau porte une mention de contenu protégée. |
| 1315 | The existing genre rules hold this track. | Les règles actuelles sur les genres laissent ce morceau intact. |
| 1316 | Genres per track is set to One genre. | Le réglage des genres par morceau autorise un seul genre. |
| 1317 | Only the genre changes; every other tag, the file name and the audio stay. | Seul le genre change. Les autres tags, le nom du fichier et l’audio restent intacts. |
| 1320 | Backups need {size} GB in the recovery folder | Les sauvegardes nécessitent {size} Go dans le dossier de récupération |
| 1322 | Nothing was written. | Rien n’a été écrit. |
| 1323 | The rules would change a genre's letters or digits | Les règles modifieraient les lettres ou chiffres d’un genre |
| 1324 | it holds {size} GB now | espace déjà occupé : {size} Go |
| 1325 | Paused with {n} left. Choose Continue to repair those tracks. | En pause. Morceaux restants : {n}. Choisissez « Reprendre » pour les corriger. |
| 1326 | Pausing after the batch being written; what was written stays. | Pause après le lot en cours. Les modifications enregistrées sont conservées. |
| 1327 | Record each batch in Activity. | Enregistrer chaque lot dans Activité. |
| 1332 | {file} left out: {reason} | {file} exclu : {reason} |
| 1333 | And {n} more left out for their path. | Autres morceaux exclus à cause de leur chemin : {n}. |
| 1334 | Where the genres come from: {sources}. | Origine des genres : {sources}. |
| 1336 | End after the batch being written and forget the rest of the repair. BeatNeat asks first. | Après confirmation, terminer le lot en cours et abandonner le reste de la correction. |
| 1337 | If {provider} is enabled, wait for it to update after each batch. Record the result in Activity. | Si {provider} est activé, attendre la mise à jour après chaque lot. Le résultat apparaît dans Activité. |
| 1338 | Verify the recovery copies and restore the batch. | Vérifier les copies de récupération et restaurer le lot. |
| 1339 | Save the playlist's full order and read it back. | Enregistrer l’ordre complet de la liste, puis le relire. |
| 1341 | Read each playlist again; one that changed since this preview is refused. | Relire chaque liste et refuser toute liste modifiée depuis cet aperçu. |
| 1342 | Undo puts each playlist back exactly in its saved order. | L’annulation rétablit chaque liste exactement dans son ordre enregistré. |
| 1343 | Read each playlist; one changed in JRiver since is left alone. | Lire chaque liste et laisser telle quelle toute liste modifiée depuis dans JRiver. |
| 1344 | Playlist edits wait until your JRiver build is verified on a real install. The preview shows what the repair would do; it can't be started yet. | Les modifications des listes de lecture attendent la vérification de votre version de JRiver sur une installation réelle. L’aperçu décrit la réparation prévue. Vous ne pouvez pas encore la lancer. |
| 1346 | Select a cover available to save. | Sélectionnez une pochette disponible pour l’enregistrement. |
| 1347 | Both pictures are needed. Preview again. | Les deux images sont nécessaires. Affichez un nouvel aperçu. |
| 1348 | The selection changed. Check the device again. | La sélection a changé. Contrôlez à nouveau l’appareil. |
| 1350 | 1 · Ready to drop {n} cached cover from Kodi.<br>2 · Ready to drop {n} cached covers from Kodi.<br>1 000 000 · Ready to drop {n} cached covers from Kodi. | 1 · Prêt à supprimer {n} pochette du cache de Kodi.<br>2 · Prêt à supprimer {n} pochettes du cache de Kodi.<br>1 000 000 · Prêt à supprimer {n} pochettes du cache de Kodi. |
| 1351 | A cover or folder changed. Check the device again. | Une pochette ou un dossier a changé. Contrôlez à nouveau l’appareil. |
| 1355 | Undo moves the picture to the recovery folder. | L’annulation déplace l’image vers le dossier de récupération. |
| 1356 | Undo the saved pictures together or one at a time in Activity. Undo moves matching pictures to the recovery folder. | Dans Activité, annulez l’enregistrement de toutes les images ou d’une seule à la fois. L’annulation déplace les images correspondantes vers le dossier de récupération. |
| 1357 | 1 · Repair {n} confirmed playlist entry for {device}.<br>2 · Repair {n} confirmed playlist entries for {device}.<br>1 000 000 · Repair {n} confirmed playlist entries for {device}. | 1 · Réparer {n} entrée confirmée de liste de lecture pour {device}.<br>2 · Réparer {n} entrées confirmées de listes de lecture pour {device}.<br>1 000 000 · Réparer {n} entrées confirmées de listes de lecture pour {device}. |
| 1358 | Undo restores the verified original picture. | L’annulation restaure l’image d’origine vérifiée. |
| 1359 | Undo restores the verified original playlist bytes. | L’annulation restaure le contenu d’origine vérifié des listes. |
| 1360 | Save new pictures here first. For earlier saves, use Kodi's Update library. | Enregistrez d’abord de nouvelles images ici. Pour les images déjà enregistrées, mettez à jour la médiathèque dans Kodi. |
| 1361 | 1 · Save {n} new cover in the listed folders.<br>2 · Save {n} new covers in the listed folders.<br>1 000 000 · Save {n} new covers in the listed folders. | 1 · Enregistrer {n} nouvelle pochette dans les dossiers indiqués.<br>2 · Enregistrer {n} nouvelles pochettes dans les dossiers indiqués.<br>1 000 000 · Enregistrer {n} nouvelles pochettes dans les dossiers indiqués. |
| 1362 | The saved folders changed. Check the device again. | Les dossiers enregistrés ont changé. Contrôlez à nouveau l’appareil. |
| 1364 | 1 · Ask {device} to scan {n} folder for new album pictures.<br>2 · Ask {device} to scan {n} folders for new album pictures.<br>1 000 000 · Ask {device} to scan {n} folders for new album pictures. | 1 · Demander à {device} de rechercher de nouvelles pochettes dans {n} dossier.<br>2 · Demander à {device} de rechercher de nouvelles pochettes dans {n} dossiers.<br>1 000 000 · Demander à {device} de rechercher de nouvelles pochettes dans {n} dossiers. |
| 1365 | Select one replacement at a time, on its own. | Ne sélectionnez qu’un seul remplacement à la fois, sans autre image. |
| 1367 | This restores the original playlist entries from the verified copies. | Les entrées d’origine des listes seront restaurées à partir des copies vérifiées. |
| 1368 | The cover confirmations are not unique. Preview again. | Les confirmations des pochettes ne sont pas uniques. Affichez un nouvel aperçu. |
| 1369 | Verify the picture still matches the one written. | Vérifier que l’image correspond toujours à celle qui a été écrite. |
| 1370 | Wait for Kodi to finish any current scan. Scan one folder at a time. | Attendre la fin de l’analyse en cours dans Kodi. Analyser les dossiers un par un. |
| 1371 | Looks for every file of your backup copies (the mirror folders in Settings) in your library, and says what happened to each one that is missing, changed or empty. The check only reads. A file that BeatNeat still keeps in its recovery folder can be restored after a preview. A restore has its own Undo. | Cherche dans votre bibliothèque chaque fichier de vos sauvegardes (les dossiers miroirs dans Paramètres) et indique ce qui est arrivé à ceux qui sont manquants, modifiés ou vides. Le contrôle ne fait que lire. Un fichier que BeatNeat garde encore dans son dossier de récupération peut être restauré après un aperçu. Une restauration a sa propre annulation. |
| 1372 | Read each file again, and check that it is still as before the write and that nothing newer was decided about it. | Relire chaque fichier et vérifier qu’il est toujours comme avant l’écriture et qu’aucune décision plus récente n’a été prise à son sujet. |
| 1374 | No approval was given back; each file has its reason. | Aucune approbation n’a été rétablie. Le motif figure à côté de chaque fichier. |
| 1375 | In earlier versions, a Bulk Apply that stopped part-way put every file it had written back from its backup, but left the files' approvals marked as used: Review showed them as applied and no longer offered them. This tool finds those files and gives their approvals back. No file is written; Undo marks them as used again. | Dans les versions précédentes, une application par lot interrompue en cours de route restaurait chaque fichier déjà écrit depuis sa sauvegarde, mais laissait les approbations marquées comme utilisées : Vérification affichait ces fichiers comme appliqués et ne les proposait plus. Cet outil retrouve ces fichiers et rétablit leurs approbations. Aucun fichier n’est écrit. L’annulation les marque à nouveau comme utilisées. |
| 1376 | nothing qualifies now | aucun fichier ne remplit les conditions pour le moment |
| 1377 | 1 · Preview ready: {n} approval would be given back. Give back… asks once; no file is written.<br>2 · Preview ready: {n} approvals would be given back. Give back… asks once; no file is written.<br>1 000 000 · Preview ready: {n} approvals would be given back. Give back… asks once; no file is written. | 1 · Aperçu prêt. {n} approbation serait rétablie. « Rétablir… » demande une seule confirmation. Aucun fichier n’est écrit.<br>2 · Aperçu prêt. {n} approbations seraient rétablies. « Rétablir… » demande une seule confirmation. Aucun fichier n’est écrit.<br>1 000 000 · Aperçu prêt. {n} approbations seraient rétablies. « Rétablir… » demande une seule confirmation. Aucun fichier n’est écrit. |
| 1378 | Nothing to give back · {reason} | Aucune approbation à rétablir · {reason} |
| 1379 | Record how each approval was marked before, so Undo can put it back. | Consigner comment chaque approbation était marquée auparavant, pour que l’annulation puisse le rétablir. |
| 1380 | 1 · The {n} approval given back are marked as used again, and each file's record gets back exactly what it held before. No file is written.<br>2 · The {n} approvals given back are marked as used again, and each file's record gets back exactly what it held before. No file is written.<br>1 000 000 · The {n} approvals given back are marked as used again, and each file's record gets back exactly what it held before. No file is written. | 1 · L’approbation rétablie ({n}) sera à nouveau marquée comme utilisée. La fiche retrouvera exactement ses valeurs précédentes. Aucun fichier ne sera écrit.<br>2 · Les {n} approbations rétablies seront à nouveau marquées comme utilisées. Chaque fiche retrouvera exactement ses valeurs précédentes. Aucun fichier ne sera écrit.<br>1 000 000 · Les {n} approbations rétablies seront à nouveau marquées comme utilisées. Chaque fiche retrouvera exactement ses valeurs précédentes. Aucun fichier ne sera écrit. |
| 1381 | Select its approved proposal again and give the file its approved state. | Sélectionner à nouveau la proposition approuvée et rendre au fichier son état approuvé. |
| 1383 | Nothing to give back: tick the files to give back. | Aucune approbation à rétablir. Cochez les fichiers concernés. |
| 1384 | Whether an approval was given back is not known. Undo reverses it. | On ignore si une approbation a été rétablie. Vous pouvez annuler la modification. |
| 1385 | Check each file, its record and its decisions are still as the give-back left them; one that changed stays as it is. | Vérifier que chaque fichier, sa fiche et les décisions n’ont pas changé depuis le rétablissement. En cas de changement, les laisser en l’état. |
| 1386 | Mark each approval as it was before. | Marquer chaque approbation comme avant. |
| 1387 | The Library file is empty (0 bytes); the mirror copy has its bytes | Le fichier de la bibliothèque est vide (0 octet). La copie miroir contient les données. |
| 1388 | Removed as a poorer duplicate; the copy it kept is in the Library | Retiré comme doublon de qualité inférieure. La copie conservée se trouve dans la bibliothèque. |
| 1389 | The app saw this file, and no removal or move is recorded | L’application a vu ce fichier. Aucun retrait ni aucun déplacement n’a été enregistré. |
| 1390 | Its approved proposal is no longer stored. | La proposition approuvée n’est plus enregistrée. |
| 1391 | Its record or its approval changed since the preview, so its approval was not given back. | La fiche ou l’approbation a changé depuis l’aperçu. L’approbation n’a donc pas été rétablie. |
| 1392 | BeatNeat has no exact record of the file this approval was written for, so nothing proves that the file is unchanged. Approve it again in Review. | BeatNeat n’a pas de relevé exact du fichier pour lequel cette approbation a été écrite. Rien ne prouve donc que le fichier est inchangé. Approuvez-le à nouveau dans Vérification. |
| 1393 | The file changed since its write was put back. | Le fichier a changé depuis sa restauration. |
| 1394 | The file changed since the preview, so its approval was not given back. | Le fichier a changé depuis l’aperçu. Son approbation n’a donc pas été rétablie. |
| 1395 | Its audio has no fingerprint of its own, so its state before the write cannot be rebuilt exactly. Identify it again from the Library. | L’audio n’a pas d’empreinte propre. Son état avant l’écriture ne peut donc pas être reconstitué à l’identique. Identifiez-le à nouveau depuis la bibliothèque. |
| 1396 | The file was fingerprinted again since, with another result. | Le nouveau calcul de l’empreinte du fichier a donné un autre résultat. |
| 1397 | File no longer in the library: It was removed from the library (its record is marked unavailable). | Fichier absent de la bibliothèque. Il a été retiré et sa fiche indique qu’il est indisponible. |
| 1398 | The Bulk Apply that put it back kept its approval itself, so there is nothing to give back. | L’application en lot a conservé l’approbation en restaurant le fichier. Rien à rétablir. |
| 1399 | File no longer in the library: The file is not on disk any more. | Fichier absent de la bibliothèque. Il ne se trouve plus sur le disque. |
| 1400 | The file is no longer at the path its write was put back to, or left it since. | Le fichier n’est plus à l’emplacement de restauration ou a été déplacé entre-temps. |
| 1401 | A newer decision exists for this file, so its earlier approval is not brought back. | Une décision plus récente existe pour ce fichier. Son approbation antérieure n’est donc pas rétablie. |
| 1402 | The file cannot be read now, or its last scan could not read it. Scan it again first. | Le fichier est illisible ou l’était lors de la dernière analyse. Relancez d’abord l’analyse. |
| 1403 | File no longer in the library: Its record is no longer in the database. | Fichier absent de la bibliothèque. Sa fiche n’est plus dans la base de données. |
| 1404 | A repair of the file was undone too, and nothing proves that this Apply made and undid it. Approve it again in Review. | Une réparation du fichier a aussi été annulée, et rien ne prouve que cette application l’a effectuée puis annulée. Approuvez-le à nouveau dans Vérification. |
| 1405 | The research its approval came from is no longer stored. | La recherche à l’origine de l’approbation n’est plus enregistrée. |
| 1406 | The file was researched again since its write was put back; decide its new proposal in Review. | Une nouvelle recherche a eu lieu depuis la restauration. Examinez la nouvelle proposition dans Vérification. |
| 1407 | Its write was undone on request with Undo, not put back by a failed Apply. Approve it again in Review if you still want it. | L’écriture a été annulée sur demande. La restauration ne vient pas d’un échec d’application. Si vous le souhaitez toujours, approuvez à nouveau le fichier dans Vérification. |
| 1408 | The file was written, or a write of it was started, since its write was put back. | Depuis sa restauration, le fichier a été écrit ou une écriture a commencé. |
| 1409 | Move each copy back to its path and verify it. | Replacer chaque copie à son emplacement et la vérifier. |
| 1410 | nothing can be restored now | aucune restauration possible pour le moment |
| 1411 | 1 · Preview ready: {n} file would be restored. Apply… asks once before anything moves.<br>2 · Preview ready: {n} files would be restored. Apply… asks once before anything moves.<br>1 000 000 · Preview ready: {n} files would be restored. Apply… asks once before anything moves. | 1 · Aperçu prêt. {n} fichier serait restauré. « Appliquer… » demande une seule confirmation avant tout déplacement.<br>2 · Aperçu prêt. {n} fichiers seraient restaurés. « Appliquer… » demande une seule confirmation avant tout déplacement.<br>1 000 000 · Aperçu prêt. {n} fichiers seraient restaurés. « Appliquer… » demande une seule confirmation avant tout déplacement. |
| 1412 | Nothing to restore · {reason} | Rien à restaurer · {reason} |
| 1413 | Scan the restored folders and synchronize them with Plex. | Analyser les dossiers restaurés et les synchroniser avec Plex. |
| 1414 | Nothing to restore: tick files with a recovery copy. | Rien à restaurer. Cochez des fichiers disposant d’une copie de récupération. |
| 1415 | The sidecar choice changed. Preview it again before writing. | Le choix du fichier annexe a changé. Affichez un nouvel aperçu avant de l’écrire. |
| 1416 | Check that the scanned folder and destination still match the preview. | Vérifier que le dossier analysé et la destination correspondent toujours à l’aperçu. |
| 1417 | Preview a new sidecar before writing it. | Affichez l’aperçu du nouveau fichier annexe avant de l’écrire. |
| 1418 | The sidecar preview could not be read. Preview it again. | Impossible de lire l’aperçu du fichier annexe. Affichez à nouveau l’aperçu. |
| 1420 | Review the fields and destination. Writing this sidecar can be undone. | Vérifiez les champs et la destination. Vous pourrez annuler l’écriture du fichier annexe. |
| 1421 | Plex reads local NFO files from 1.43.5, but doesn't promise to import every field. BeatNeat writes the fields documented for this format. | À partir de la version 1.43.5, Plex lit les fichiers NFO locaux, sans garantir l’importation de tous les champs. BeatNeat écrit les champs documentés pour ce format. |
| 1422 | Use Undo here or in Activity to reverse this write. | Vous pouvez annuler cette écriture ici ou dans Activité. |
| 1423 | Sidecar Undo complete. The written file is in recovery. | Écriture du fichier annexe annulée. Le fichier écrit se trouve dans l’espace de récupération. |
| 1424 | The sidecar operation returned an unexpected response. | L’opération sur le fichier annexe a renvoyé une réponse inattendue. |
| 1425 | Write the exact XML and verify the resulting sidecar. | Écrire le contenu XML exact et vérifier le fichier annexe obtenu. |
| 1427 | Create this sidecar and verify the written file. | Créer ce fichier annexe et vérifier le fichier écrit. |
| 1428 | Merge {quantity} into {key} | Fusionner {quantity} avec {key} |
| 1429 | Not merged ({code}): {detail} | Fusion refusée ({code}) : {detail} |
| 1430 | re-file {tracks} by their tags | reclasser {tracks} d’après les tags |
| 1431 | remove the agent match | retirer la correspondance de l’agent |
| 1432 | Not repaired ({code}): {detail} | Réparation refusée ({code}) : {detail} |
| 1433 | then the title is set to {title} | puis définir le titre sur {title} |
| 1434 | spelling left for review ({code}): {detail} | orthographe à vérifier ({code}) : {detail} |
| 1435 | Keep separate: {reasons} | Garder séparés : {reasons} |
| 1436 | set the title to {title} | définir le titre sur {title} |
| 1437 | {title} ({key}) stays: {code} | {title} ({key}) est conservé : {code} |
| 1438 | 1. remove the online agent match (it names another act) | 1. retirer la correspondance de l’agent en ligne (elle indique un autre artiste) |
| 1439 | Read each group again from Plex and check it is as the preview found it. | Relire chaque groupe dans Plex et vérifier qu’il correspond toujours à l’aperçu. |
| 1440 | 1 · Preview ready: {n} group would merge in Plex. Apply… asks once first.<br>2 · Preview ready: {n} groups would merge in Plex. Apply… asks once first.<br>1 000 000 · Preview ready: {n} groups would merge in Plex. Apply… asks once first. | 1 · Aperçu prêt. {n} groupe serait fusionné dans Plex. Appliquer… vous demandera d’abord une confirmation.<br>2 · Aperçu prêt. {n} groupes seraient fusionnés dans Plex. Appliquer… vous demandera d’abord une confirmation.<br>1 000 000 · Aperçu prêt. {n} groupes seraient fusionnés dans Plex. Appliquer… vous demandera d’abord une confirmation. |
| 1443 | Read Plex again to verify each item, and record the repair so Undo can put it back. | Relire Plex pour vérifier chaque élément et consigner la réparation afin de pouvoir l’annuler. |
| 1444 | The confirmation lists the first {limit}; Results lists them all. | La confirmation indique les {limit} premières entrées. Consultez la liste complète dans Résultats. |
| 1445 | No checked duplicate item can be merged here. | Aucun des doublons cochés ne peut être fusionné ici. |
| 1446 | Read Plex again to check each merge, and record it in Activity. | Relire Plex pour contrôler chaque fusion et la consigner dans Activité. |
| 1448 | Read each artist's items again and check they are as the plan found them. | Relire les fiches de chaque artiste et vérifier qu’elles correspondent toujours au plan. |
| 1452 | 1 · Preview ready: {n} artist would change in Plex. Apply… asks once first.<br>2 · Preview ready: {n} artists would change in Plex. Apply… asks once first.<br>1 000 000 · Preview ready: {n} artists would change in Plex. Apply… asks once first. | 1 · Aperçu prêt. {n} artiste serait modifié dans Plex. Appliquer… vous demandera d’abord une confirmation.<br>2 · Aperçu prêt. {n} artistes seraient modifiés dans Plex. Appliquer… vous demandera d’abord une confirmation.<br>1 000 000 · Aperçu prêt. {n} artistes seraient modifiés dans Plex. Appliquer… vous demandera d’abord une confirmation. |
| 1454 | Re-file other acts' tracks by their tags. | Reclasser les morceaux d’autres artistes d’après leurs tags. |
| 1456 | No checked group can be consolidated. | Aucun groupe coché ne peut être regroupé. |
| 1457 | Record the Undo in Activity. | Consigner l’annulation dans Activité. |
| 1458 | Put back its title, lock and agent match, and verify it. | Rétablir son titre, son verrouillage et sa correspondance avec l’agent, puis vérifier le résultat. |
| 1459 | Read each item again and check it is as the repair left it. | Relire chaque élément et vérifier qu’il n’a pas changé depuis la réparation. |
| 1460 | Remove an agent match that names another act, then set and lock the title. | Retirer la correspondance de l’agent avec un autre artiste, puis définir et verrouiller le titre. |
| 1461 | File each batch's tracks under Various Artists through the Plex sync. | Classer les morceaux de chaque lot sous Various Artists via la synchronisation avec Plex. |
| 1462 | Read Plex again to check each track, and record each one in Activity. | Relire Plex pour contrôler chaque morceau et le consigner dans Activité. |
| 1463 | {tracks} of {albums} are filed under Various Artists in Plex, in {batches} with {pause} s between them. {note} | Classement de {tracks} de {albums} sous Various Artists dans Plex, en {batches} espacés de {pause} s. {note} |
| 1464 | Read each item again and check that it is as the check found it. | Relire chaque élément et vérifier qu’il est identique à celui du contrôle. |
| 1465 | No request sent. Check the selected changes and folder mappings. | Aucune demande envoyée. Vérifiez les modifications sélectionnées et les associations de dossiers. |
| 1466 | JRiver's changes join its waiting changes for an exact preview. | Les modifications de JRiver rejoignent sa liste d’attente pour un aperçu exact. |
| 1467 | Kodi's changes join its waiting changes for an exact preview. | Les modifications de Kodi rejoignent sa liste d’attente pour un aperçu exact. |
| 1468 | 1 · Left out {n} receipt without verified changes.<br>2 · Left out {n} receipts without verified changes.<br>1 000 000 · Left out {n} receipts without verified changes. | 1 · {n} justificatif sans modification vérifiée a été exclu.<br>2 · {n} justificatifs sans modification vérifiée ont été exclus.<br>1 000 000 · {n} justificatifs sans modification vérifiée ont été exclus. |
| 1469 | Navidrome reads the changes with its next scan. | Navidrome lira les modifications lors de sa prochaine analyse. |
| 1470 | No checked receipts match your server mappings. | Aucun justificatif coché ne correspond aux associations de vos serveurs. |
| 1471 | 1 · Left out {n} change outside the server mappings.<br>2 · Left out {n} changes outside the server mappings.<br>1 000 000 · Left out {n} changes outside the server mappings. | 1 · {n} modification sans association à un serveur a été exclue.<br>2 · {n} modifications sans association à un serveur ont été exclues.<br>1 000 000 · {n} modifications sans association à un serveur ont été exclues. |
| 1472 | 1 · Ready to send {n} refresh request to {targets}.<br>2 · Ready to send {n} refresh requests to {targets}.<br>1 000 000 · Ready to send {n} refresh requests to {targets}. | 1 · Prêt à envoyer {n} demande d’actualisation à {targets}.<br>2 · Prêt à envoyer {n} demandes d’actualisation à {targets}.<br>1 000 000 · Prêt à envoyer {n} demandes d’actualisation à {targets}. |
| 1473 | 1 · {count} of {total} changes match a server mapping across {n} local folder in the selected receipts. Music files stay as they are.<br>2 · {count} of {total} changes match a server mapping across {n} local folders in the selected receipts. Music files stay as they are.<br>1 000 000 · {count} of {total} changes match a server mapping across {n} local folders in the selected receipts. Music files stay as they are. | 1 · Les justificatifs sélectionnés couvrent {n} dossier local. Modifications associées à un serveur : {count} sur {total}. Les fichiers musicaux restent inchangés.<br>2 · Les justificatifs sélectionnés couvrent {n} dossiers locaux. Modifications associées à un serveur : {count} sur {total}. Les fichiers musicaux restent inchangés.<br>1 000 000 · Les justificatifs sélectionnés couvrent {n} dossiers locaux. Modifications associées à un serveur : {count} sur {total}. Les fichiers musicaux restent inchangés. |
| 1475 | Re-add the removed tracks at their original playlist positions. | Remettre les morceaux retirés à leur position d’origine dans la liste de lecture. |
| 1476 | Check the last recorded order and verify each restored position. | Contrôler le dernier ordre enregistré et vérifier chaque position restaurée. |
| 1482 | Choose the value this row uses. Your choice is saved at once; files change only after Preview and Apply. | Choisissez la valeur de cette ligne. Votre choix est enregistré aussitôt ; les fichiers ne changent qu’après « Aperçu » et « Appliquer ». |
| 1483 | Apply cancelled · nothing was written. | Application annulée · aucune écriture. |
| 1484 | Preview the chosen changes before applying them. | Vérifiez l’aperçu des modifications avant de les appliquer. |
| 1485 | Write the previewed changes; one confirmation follows. | Écrit les modifications de l’aperçu après une seule confirmation. |
| 1486 | Cancel did not finish: {detail} | L’annulation n’a pas abouti – {detail} |
| 1487 | Cancel after the current group (it asks first): nothing more is written. | Annule après le groupe actuel en vous demandant confirmation. Plus rien n’est écrit ensuite. |
| 1488 | Cancel after the current step (it asks first): nothing more is written. | Annule après l’étape actuelle en vous demandant confirmation. Plus rien n’est écrit ensuite. |
| 1489 | Cancelled · nothing was changed. | Action annulée · rien n’a changé. |
| 1490 | Cancelled · {message} | Action annulée · {message} |
| 1491 | Continue the exact confirmed changes. | Reprend uniquement les modifications confirmées. |
| 1492 | Continue at the next picture while confirmation is valid. | Reprend à l’image suivante tant que la confirmation est valide. |
| 1493 | The action did not finish: {detail} Nothing was written. | L’action n’a pas abouti – {detail} Aucune écriture. |
| 1494 | Apply did not finish: {detail} | L’application n’a pas abouti – {detail} |
| 1495 | Saving your choice did not finish: {detail} Nothing was written. | L’enregistrement de votre choix n’a pas abouti – {detail} Aucune écriture. |
| 1496 | The preview did not finish: {detail} Nothing was written. | L’aperçu n’a pas abouti – {detail} Aucune écriture. |
| 1497 | The step did not finish: {detail} | L’étape n’a pas abouti – {detail} |
| 1498 | Undo did not finish: {detail} | La restauration n’a pas abouti – {detail} |
| 1499 | The write did not finish: {detail} | L’écriture n’a pas abouti – {detail} |
| 1500 | This step can't hold part-way: Cancel ends it at its next safe point. | Cette étape ne peut pas être mise en pause. « Annuler » l’arrête dès que possible sans risque. |
| 1501 | There is no finished change to undo here. | Aucune modification terminée à annuler ici. |
| 1502 | Pause before the next picture. Continue checks the confirmation again. | Met en pause avant l’image suivante. « Reprendre » vérifie à nouveau la confirmation. |
| 1503 | The preview changed during confirmation · preview again. | L’aperçu a changé pendant la confirmation. Affichez-le à nouveau. |
| 1504 | Choose changes to preview first. | Choisissez d’abord les modifications à prévisualiser. |
| 1505 | Preview the chosen changes first; Apply stays off until a preview has run. | Affichez d’abord l’aperçu des modifications choisies pour activer « Appliquer ». |
| 1506 | Run the previewed request. Music files stay as they are. | Exécute la requête de l’aperçu sans modifier les fichiers audio. |
| 1507 | the choice changed: preview again | choix modifié – revoyez l’aperçu |
| 1508 | the filters changed: preview again | filtres modifiés – revoyez l’aperçu |
| 1509 | the options changed: preview again | options modifiées – revoyez l’aperçu |
| 1510 | The choice changed since the preview · preview again. | Votre choix a changé. Affichez à nouveau l’aperçu. |
| 1511 | The filters changed since the preview · preview again. | Les filtres ont changé. Affichez à nouveau l’aperçu. |
| 1512 | The options changed since the preview · preview again. | Les options ont changé. Affichez à nouveau l’aperçu. |
| 1513 | The selected Undo changed. Review the current result before undoing it. | La restauration choisie a changé. Vérifiez le résultat actuel avant d’annuler la modification. |
| 1514 | Undo cancelled · nothing changed. | Restauration annulée · rien n’a changé. |
| 1515 | {name} is still writing; a write is never cut off | « {name} » écrit encore. Une écriture n’est jamais interrompue |
| 1516 | File every split Various Artists album under Various Artists in Plex, in batches. It plans first and asks before Plex changes; media files never change. | Reclasse par lots tous les albums « Various Artists » scindés sous ce nom dans Plex. Vous confirmez après l’aperçu, avant toute modification dans Plex. Les fichiers restent intacts. |
| 1517 | Plex can show an artist under another spelling, file another act's tracks under it, or list one artist twice. This tool compares every Plex artist item with its tracks' tags, sets the artist's spelling as the item's title (locked), removes an agent match that names another act, re-files other acts' tracks, and merges duplicate items. Only Plex changes; media files never change. | Plex peut modifier l’orthographe d’un nom d’artiste, y classer les morceaux d’un autre artiste ou créer un doublon. Cet outil compare chaque fiche aux tags de ses morceaux, corrige et verrouille le nom, retire toute correspondance avec un autre artiste, reclasse les morceaux mal attribués et fusionne les doublons. Seul Plex est modifié. Les fichiers restent intacts. |
| 1518 | Allow a preview of replacement. The exact original bytes are saved for Undo. | Permet de prévisualiser un remplacement. Le contenu original est sauvegardé à l’octet près pour pouvoir annuler la modification. |
| 1519 | Give the places removed duplicate copies left in JRiver's static playlists to the kept copies, at the same positions, after an exact preview. | Remplace les doublons retirés des listes de lecture statiques de JRiver par les copies conservées, aux mêmes positions, après un aperçu exact. |
| 1520 | Use the saved album picture as the shared cover in its folder. For artist.jpg, choose Artist images &gt; Kodi artist picture. | Utilise l’image enregistrée de l’album comme pochette commune dans son dossier. Pour artist.jpg, choisissez Images d’artiste &gt; Kodi artist picture. |
| 1521 | Refresh cached covers for a replacement. For a new picture, Kodi must scan the folder. | Actualise le cache des pochettes après un remplacement. Pour une nouvelle image, Kodi doit analyser le dossier. |
| 1522 | Repair saved playlist entries that still point to a moved library file. | Répare les entrées de listes de lecture qui pointent encore vers l’ancien chemin d’un fichier déplacé. |
| 1523 | File whole folder albums of up to 50 tracks under Various Artists in Plex. It plans first and asks before Plex changes; media files never change. | Classe dans Plex les albums complets d’un dossier, jusqu’à 50 morceaux, sous « Various Artists ». Un aperçu et une confirmation précèdent toute modification dans Plex. Les fichiers restent intacts. |
| 1524 | Write one artist or album sidecar from a scanned track. Plex reads local NFO files from 1.43.5, but doesn't promise to import every field. BeatNeat writes the fields documented for this format. | Crée un fichier annexe pour un artiste ou un album à partir d’un morceau analysé. Depuis la version 1.43.5, Plex lit les fichiers NFO locaux sans garantir l’importation de chaque champ. BeatNeat écrit les champs documentés pour ce format. |
| 1525 | Preview a scratch playlist check and confirm it separately. | Affiche un aperçu du test avec une liste de lecture temporaire. Vous le confirmez séparément. |
| 1534 | Compare the current scope again before synchronizing. | Comparez à nouveau la sélection avant de synchroniser. |
| 1539 | Another Plex sync is active. Wait for its current request to end. | Une autre synchronisation Plex est active. Attendez la fin de la requête en cours. |
| 1541 | The preview or the write access changed meanwhile. Compare the scope again. | L’aperçu ou l’accès en écriture a changé entre-temps. Relancez la comparaison. |
| 1543 | Safe Mode blocks requests to Plex. | Le mode sans échec bloque les requêtes vers Plex. |
| 1546 | The Plex setup or the write access changed meanwhile. Compare the scope again. | La configuration de Plex ou l’accès en écriture a changé entre-temps. Relancez la comparaison. |
| 1601 | Create playlist in Plex | Créer la liste dans Plex |
| 1602 | Create it with the {tracks} songs that were found | Créer la liste avec les {tracks} morceaux trouvés |
| 1603 | The M3U file, songs and existing Plex playlists stay unchanged. | Le fichier M3U, les morceaux et les listes existantes dans Plex restent inchangés. |
| 1604 | Undo removes an unchanged new playlist. If you added songs, it keeps the list and removes only the entries BeatNeat confirmed it added. | L’annulation supprime la nouvelle liste si elle est intacte. Si vous avez ajouté des morceaux, BeatNeat conserve la liste et ne retire que les entrées dont il a pu confirmer l’ajout par ses soins. |
| 1605 | Remove this new Plex playlist? | Retirer cette nouvelle liste Plex ? |
| 1606 | Plex stopped before verification. Check the new playlist and use Undo if needed. | Plex s’est arrêté avant la vérification. Vérifiez la nouvelle liste et annulez si nécessaire. |
| 1607 | Tick the box to go on without the {lines} skipped lines. | Cochez la case pour continuer sans les {lines} lignes ignorées. |
| 1622 | Use this saved version for future comparisons? BeatNeat will check it again. Only the record changes. | Utiliser cette version pour les prochaines comparaisons ? BeatNeat la contrôlera à nouveau. Seule la référence change. |
| 1634 | Keep the list and close this change | Garder la liste et clore cette modification |
| 1635 | BeatNeat stops tracking this unfinished change. The playlist stays in Plex as it is now. You can't undo it here afterwards. | BeatNeat cesse de suivre cette modification inachevée. La liste de lecture reste telle quelle dans Plex. Vous ne pourrez plus annuler cette modification ici. |
| 1656 | Only the tags or the cover changed. That is normal after a save. BeatNeat can't tell a damaged tag from a changed one. | Seuls les tags ou la pochette ont changé. C’est normal après un enregistrement. BeatNeat ne peut pas distinguer un tag endommagé d’un tag modifié. |
| 1657 | Needs a look: the sound changed with a save | À vérifier : le son a changé lors de l’enregistrement |
| 1658 | Tags or cover changed | Tags ou pochette modifiés |
| 1659 | Sound changed on save | Son modifié à l’enregistrement |
| 1660 | 1 · The sound changed in {n} saved file<br>2 · The sound changed in {n} saved files<br>1 000 000 · The sound changed in {n} saved files | 1 · Le son a changé dans {n} fichier enregistré<br>2 · Le son a changé dans {n} fichiers enregistrés<br>1 000 000 · Le son a changé dans {n} fichiers enregistrés |
| 1661 | Use the present files from now on | Utiliser désormais les fichiers actuels |
| 1663 | BeatNeat will read each file again. Files that need a look keep their earlier records. Your music stays untouched. | BeatNeat relira chaque fichier. Les fichiers à vérifier gardent leur référence antérieure. Votre musique reste intacte. |
| 1667 | BeatNeat could not record the sound separately. It can compare the whole file. | BeatNeat n’a pas pu relever le son séparément. Il peut comparer le fichier entier. |
| 1668 | BeatNeat could not check this file again. The earlier finding still stands. | BeatNeat n’a pas pu recontrôler ce fichier. Le résultat précédent reste valable. |
| 1669 | 1 · {n} file is no longer in the Library.<br>2 · {n} files are no longer in the Library.<br>1 000 000 · {n} files are no longer in the Library. | 1 · {n} fichier n’est plus dans la bibliothèque.<br>2 · {n} fichiers ne sont plus dans la bibliothèque.<br>1 000 000 · {n} fichiers ne sont plus dans la bibliothèque. |
| 1670 | 1 · BeatNeat checked {n} changed file again at the end.<br>2 · BeatNeat checked {n} changed files again at the end.<br>1 000 000 · BeatNeat checked {n} changed files again at the end. | 1 · BeatNeat a recontrôlé {n} fichier modifié à la fin.<br>2 · BeatNeat a recontrôlé {n} fichiers modifiés à la fin.<br>1 000 000 · BeatNeat a recontrôlé {n} fichiers modifiés à la fin. |
| 1690 | The sound could be read before and can't be read now. | Le son était lisible auparavant et ne l’est plus. |
| 1691 | The file is smaller. BeatNeat can't separate the sound from the tags. | Le fichier est plus petit. BeatNeat ne peut pas séparer le son des tags. |
| 1692 | Sound unreadable | Son illisible |
| 1693 | Smaller file | Fichier plus petit |
| 1694 | 1 · {n} file needs a look<br>2 · {n} files need a look<br>1 000 000 · {n} files need a look | 1 · {n} fichier à vérifier<br>2 · {n} fichiers à vérifier<br>1 000 000 · {n} fichiers à vérifier |
| 1695 | The Library database is busy. Choose Continue to try again. | La base de données de la bibliothèque est occupée. Cliquez sur Reprendre pour réessayer. |
| 1696 | 1 · {n} file no longer matches the selection.<br>2 · {n} files no longer match the selection.<br>1 000 000 · {n} files no longer match the selection. | 1 · {n} fichier ne correspond plus à la sélection.<br>2 · {n} fichiers ne correspondent plus à la sélection.<br>1 000 000 · {n} fichiers ne correspondent plus à la sélection. |
| 1705 | The list is being saved. | La liste est en cours d’enregistrement. |
| 1706 | A check is running. Pause or cancel it first. | Un contrôle est en cours. Mettez-le en pause ou annulez-le d’abord. |
| 1707 | Continue or cancel the earlier check first. | Reprenez ou annulez d’abord le contrôle précédent. |
| 1708 | The page is still reading the saved results. | La page lit encore les résultats enregistrés. |
| 2100 | Add your music folder first. | Ajoutez d’abord votre dossier de musique. |
| 2234 | Stop asking about this song while Plex lists it under this artist. No file and nothing in Plex changes. | Ne pose plus la question pour ce morceau tant que Plex le range sous cet artiste. Aucun fichier ni rien dans Plex ne change. |
| 2235 | Keeping Plex's artist needs write access to the library. | Pour garder l’artiste de Plex, un accès en écriture à la bibliothèque est nécessaire. |
| 2237 | Not started · this song no longer needs you | Non démarré · ce morceau n’a plus besoin de vous |
| 2238 | Not started · Plex's artist is no longer kept for this song | Non démarré · l’artiste de Plex n’est plus conservé pour ce morceau |
| 2251 | Undo on this page, or later in Activity, puts the original back from the recovery folder. | L’annulation sur cette page, ou plus tard dans Activité, restaure l’original depuis le dossier de récupération. |
| 2700 | The older songs of this series stay as they are. All journal entries lists them. | Les morceaux modifiés plus tôt dans cette série restent tels quels. « Tout le journal » en donne la liste. |
| 2701 | Undo takes back only these {n}, the older ones are in All journal entries | L’annulation ne concerne que ces {n} éléments, les plus anciens sont dans « Tout le journal » |
| 2702 | 1 · {n} was undone before.<br>2 · {n} were undone before.<br>1 000 000 · {n} were undone before. | 1 · {n} modification avait déjà été annulée.<br>2 · {n} modifications avaient déjà été annulées.<br>1 000 000 · {n} modifications avaient déjà été annulées. |
| 2703 | 1 · Library shows {n} restored file after its next update.<br>2 · Library shows {n} restored files after its next update.<br>1 000 000 · Library shows {n} restored files after its next update. | 1 · Bibliothèque affichera {n} fichier restauré après sa prochaine mise à jour.<br>2 · Bibliothèque affichera {n} fichiers restaurés après sa prochaine mise à jour.<br>1 000 000 · Bibliothèque affichera {n} fichiers restaurés après sa prochaine mise à jour. |
| 2704 | The list of tracks has changed. Nothing was undone. Choose Undo again. | La liste des morceaux a changé. Rien n’a été annulé. Choisissez à nouveau « Annuler la modification ». |
| 2705 | It stays here and in Activity, also after a restart. | L’annulation reste possible ici et dans Activité, même après un redémarrage. |
| 2706 | 1 · {n} track was left as it is. {tracks}<br>2 · {n} tracks were left as they are. {tracks}<br>1 000 000 · {n} tracks were left as they are. {tracks} | 1 · {n} morceau est resté tel quel. {tracks}<br>2 · {n} morceaux sont restés tels quels. {tracks}<br>1 000 000 · {n} morceaux sont restés tels quels. {tracks} |
| 2707 | Undo stopped before this file. Choose Undo again. | L’annulation s’est arrêtée avant ce fichier. Choisissez de nouveau Annuler la modification. |
| 2710 | The check reads parts of each file and saves what it finds. No file changes. A file that changed since the last scan waits for the next scan. | Le contrôle lit des parties de chaque fichier et enregistre ce qu’il trouve. Aucun fichier n’est modifié. Un fichier qui a changé depuis la dernière analyse attend la prochaine. |
| 2711 | 1 · Cancelled after {n} file. Its verdict is saved, and no file changed.<br>2 · Cancelled after {n} files. Their verdicts are saved, and no file changed.<br>1 000 000 · Cancelled after {n} files. Their verdicts are saved, and no file changed. | 1 · Annulé après {n} fichier. Son résultat est enregistré et aucun fichier n’a été modifié.<br>2 · Annulé après {n} fichiers. Leurs résultats sont enregistrés et aucun fichier n’a été modifié.<br>1 000 000 · Annulé après {n} fichiers. Leurs résultats sont enregistrés et aucun fichier n’a été modifié. |
| 2712 | The file changed since the last scan. Scan it, then check again. | Le fichier a changé depuis la dernière analyse. Analysez-le, puis recontrôlez. |
| 2713 | 1 · {n} file could not be checked.<br>2 · {n} files could not be checked.<br>1 000 000 · {n} files could not be checked. | 1 · {n} fichier n’a pas pu être contrôlé.<br>2 · {n} fichiers n’ont pas pu être contrôlés.<br>1 000 000 · {n} fichiers n’ont pas pu être contrôlés. |
| 2714 | The check of this file ended with an error. | Le contrôle de ce fichier s’est terminé par une erreur. |
| 2715 | The background server does not answer. The check may go on there. Look in Activity. | Le serveur en arrière-plan ne répond pas. Le contrôle s’y poursuit peut-être. Consultez Activité. |
| 2716 | The file was not there. Scan its folder again. | Le fichier n’était pas là. Relancez l’analyse de son dossier. |
| 2717 | The library doesn't list this file now. It may be hidden, moved or deleted. Scan its folder again. | Ce fichier ne figure pas dans la bibliothèque actuellement. Il est peut-être masqué, déplacé ou supprimé. Relancez l’analyse de son dossier. |
| 2718 | 1 · {n} file was not reached.<br>2 · {n} files were not reached.<br>1 000 000 · {n} files were not reached. | 1 · {n} fichier n’a pas été traité.<br>2 · {n} fichiers n’ont pas été traités.<br>1 000 000 · {n} fichiers n’ont pas été traités. |
| 2719 | The check runs on the background server and goes on when you close this window. | Le contrôle s’exécute sur le serveur en arrière-plan et se poursuit si vous fermez cette fenêtre. |
| 2720 | Library says “check again” for them. Today's check judges some files differently. | Bibliothèque indique « Recontrôler » pour ces morceaux. Le contrôle actuel juge certains fichiers autrement. |
| 2721 | Repair files shows what a repair would change. | « Réparer les fichiers » montre ce qu’une réparation changerait. |
| 2722 | Its drive or network share did not answer. Check again when it is back. | Son lecteur ou son partage réseau n’a pas répondu. Recontrôlez quand il sera de nouveau accessible. |
| 2723 | The file could not be read. Another program may have it open, or its drive may be failing. | Impossible de lire le fichier. Un autre programme l’a peut-être ouvert, ou son lecteur est peut-être défaillant. |
| 2724 | Tags only: this AAC file was not checked for lossless gain. Measure it again for that. | Tags uniquement : ce fichier AAC n’a pas été contrôlé pour le gain sans perte. Mesurez-le à nouveau pour cela. |
| 2725 | Re-encode needs its own measurement. Measure again to use it, or choose another method. | Le réencodage nécessite sa propre mesure. Mesurez à nouveau pour l’utiliser, ou choisissez une autre méthode. |
| 2726 | The album folder can't be read. Check that it is there, then try again. Or level by track. | Impossible de lire le dossier de l’album. Vérifiez qu’il existe, puis réessayez. Ou normalisez par morceau. |
| 2727 | The Library misses a track or a track number of this album. Complete the album and measure it again, or level by track. | Il manque un morceau ou un numéro de piste de cet album dans la bibliothèque. Complétez l’album et mesurez-le à nouveau, ou normalisez par morceau. |
| 2728 | One gain for the album also needs a reading of “{file}”. The row of that track says why there is none. Or level by track. | Un gain commun à l’album nécessite aussi la mesure de « {file} ». La ligne de ce morceau indique pourquoi elle manque. Ou normalisez par morceau. |
| 2729 | This track has no album in its tags, so it can only be leveled by track. | Les tags de ce morceau n’indiquent aucun album. Seule la normalisation par morceau est donc possible. |
| 2730 | Select and measure every track in this album. | Sélectionnez et mesurez tous les morceaux de cet album. |
| 2731 | “{file}” and “{other}” are both track {number} of this album. Correct the track number or remove one of the files, scan the folder and measure again. Or level by track. | « {file} » et « {other} » portent tous deux le numéro de piste {number} dans cet album. Corrigez le numéro de piste ou retirez l’un des fichiers, analysez le dossier et mesurez à nouveau. Ou normalisez par morceau. |
| 2732 | One gain for an album needs 2 to 256 measured tracks. Measure the whole album, or level by track. | Un gain commun à l’album nécessite de 2 à 256 morceaux mesurés. Mesurez tout l’album ou normalisez par morceau. |
| 2736 | These readings were made for Re-encode. Measure again to use another method. | Ces mesures ont été faites pour le réencodage. Mesurez à nouveau pour utiliser une autre méthode. |
| 2737 | The file is no longer in the Library. | Le fichier n’est plus dans la bibliothèque. |
| 2738 | This track already has loudness tags. | Ce morceau a déjà des tags de volume. |
| 2739 | Their audio stays as it is: they get loudness tags instead. Ready lists them too. | Leur audio reste tel quel : ils reçoivent des tags de volume à la place. « Prêt » les affiche aussi. |
| 2744 | {gain}, not {wanted}: the peak would pass {peak} dBTP | {gain} au lieu de {wanted} : la crête dépasserait {peak} dBTP |
| 2745 | {gain}, less than the target needs: a peak would pass {peak} dBTP | {gain}, moins que ne l’exige la cible : une crête dépasserait {peak} dBTP |
| 2747 | Measure this track again for this choice. | Mesurez à nouveau ce morceau pour ce choix. |
| 2749 | Measure again to use this choice. | Mesurez à nouveau pour utiliser ce choix. |
| 2750 | No ticked track can be leveled now. Each one says why. | Aucun morceau coché ne peut être normalisé pour l’instant. Chacun indique pourquoi. |
| 2751 | Its change is no longer the one that was listed. Look at it again. | Sa modification n’est plus celle qui était affichée. Examinez-la à nouveau. |
| 2753 | It has loudness tags, so it was not measured. Measure again to include it. | Il a des tags de volume et n’a donc pas été mesuré. Mesurez à nouveau pour l’inclure. |
| 2756 | The Library doesn't know “{file}” in the album folder. Scan the folder and measure again, or level by track. | La bibliothèque ne connaît pas « {file} » dans le dossier de l’album. Analysez le dossier et mesurez à nouveau, ou normalisez par morceau. |
| 2757 | 1 · The Library doesn't know “{file}” and {n} more in the album folder. Scan the folder and measure again, or level by track.<br>2 · The Library doesn't know “{file}” and {n} more in the album folder. Scan the folder and measure again, or level by track.<br>1 000 000 · The Library doesn't know “{file}” and {n} more in the album folder. Scan the folder and measure again, or level by track. | 1 · La bibliothèque ne connaît pas « {file} » et {n} autre fichier du dossier de l’album. Analysez le dossier et mesurez à nouveau, ou normalisez par morceau.<br>2 · La bibliothèque ne connaît pas « {file} » et {n} autres fichiers du dossier de l’album. Analysez le dossier et mesurez à nouveau, ou normalisez par morceau.<br>1 000 000 · La bibliothèque ne connaît pas « {file} » et {n} autres fichiers du dossier de l’album. Analysez le dossier et mesurez à nouveau, ou normalisez par morceau. |
| 2758 | Its album shares one gain. Tick every track of the album. | Son album partage un même gain. Cochez tous les morceaux de l’album. |
| 2760 | Measuring was cancelled. No file changed. | Mesure annulée. Aucun fichier modifié. |
| 2761 | The file changed after it was measured. Measure it again. | Le fichier a changé après la mesure. Mesurez-le à nouveau. |
| 2762 | Measure first to see what would change. | Lancez d’abord une mesure pour voir ce qui changerait. |
| 2764 | 1 · {n} left out: {detail}<br>2 · {n} left out. The first one: {detail}<br>1 000 000 · {n} left out. The first one: {detail} | 1 · {n} exclu : {detail}<br>2 · {n} exclus. Le premier : {detail}<br>1 000 000 · {n} exclus. Le premier : {detail} |
| 2765 | 1 · {n} track is left out: {detail}<br>2 · {n} tracks are left out: {detail}<br>1 000 000 · {n} tracks are left out: {detail} | 1 · {n} morceau est exclu : {detail}<br>2 · {n} morceaux sont exclus : {detail}<br>1 000 000 · {n} morceaux sont exclus : {detail} |
| 2766 | BeatNeat can't write to the Library now. Try again in a moment. | BeatNeat ne peut pas écrire dans la bibliothèque pour le moment. Réessayez dans un instant. |
| 2767 | A newer measurement is not finished. | Une mesure plus récente n’est pas terminée. |
| 2768 | The background server doesn't answer. It may still go on with the work. BeatNeat asks again. | Le serveur en arrière-plan ne répond pas. Le travail s’y poursuit peut-être. BeatNeat l’interroge de nouveau. |
| 2769 | It could not be changed. | Il n’a pas pu être modifié. |
| 2770 | The readings could not be listed: {detail} | Impossible d’afficher les mesures : {detail} |
| 2771 | No file was changed. | Aucun fichier n’a été modifié. |
| 2772 | Cancelled. No file was changed. | Annulé. Aucun fichier n’a été modifié. |
| 2773 | Measuring reads your songs and keeps the readings. No file changes. | La mesure lit vos morceaux et conserve les résultats. Aucun fichier n’est modifié. |
| 2774 | You chose other tracks. Measure them, or go back to the tracks in the list. | Vous avez choisi d’autres morceaux. Mesurez-les ou revenez aux morceaux de la liste. |
| 2776 | The check of the files ended early. | Le contrôle des fichiers s’est arrêté avant la fin. |
| 2777 | Reads the chosen tracks. No file changes. | Lit les morceaux choisis. Aucun fichier n’est modifié. |
| 2784 | The change was undone. | La modification a été annulée. |
| 2789 | Measuring needs the mood add-on. Saved readings can still be reviewed and written. | La mesure nécessite le module d’analyse de l’ambiance. Vous pouvez toujours examiner et écrire les mesures enregistrées. |
| 2790 | This page is busy. Every measured track can be shown when it is done. | Cette page est occupée. Tous les morceaux mesurés pourront être affichés dès qu’elle aura terminé. |
| 2791 | 1 · Confirmed {n} track for playlists. No file was changed.<br>2 · Confirmed {n} tracks for playlists. No file was changed.<br>1 000 000 · Confirmed {n} tracks for playlists. No file was changed. | 1 · {n} morceau confirmé pour les listes de lecture. Aucun fichier n’a été modifié.<br>2 · {n} morceaux confirmés pour les listes de lecture. Aucun fichier n’a été modifié.<br>1 000 000 · {n} morceaux confirmés pour les listes de lecture. Aucun fichier n’a été modifié. |
| 2792 | 1 · {n} track was not confirmed. {tracks}<br>2 · {n} tracks were not confirmed. {tracks}<br>1 000 000 · {n} tracks were not confirmed. {tracks} | 1 · {n} morceau n’a pas été confirmé. {tracks}<br>2 · {n} morceaux n’ont pas été confirmés. {tracks}<br>1 000 000 · {n} morceaux n’ont pas été confirmés. {tracks} |
| 2793 | Confirming changes no file. | La confirmation ne modifie aucun fichier. |
| 2794 | Nothing sure left to confirm | Plus rien de sûr à confirmer |
| 2795 | Save this energy and feel for playlists. Unknown leaves one open. | Enregistre cette énergie et ce ressenti pour les listes de lecture. « Inconnue » laisse la valeur ouverte. |
| 2796 | Cancelled: the rest is as it was. | Annulé : le reste est inchangé. |
| 2797 | 1 · {n} track is as it was before confirming.<br>2 · {n} tracks are as they were before confirming.<br>1 000 000 · {n} tracks are as they were before confirming. | 1 · {n} morceau est revenu à son état d’avant la confirmation.<br>2 · {n} morceaux sont revenus à leur état d’avant la confirmation.<br>1 000 000 · {n} morceaux sont revenus à leur état d’avant la confirmation. |
| 2798 | 1 · The background server didn't answer for {n} track. The page reads again what is saved.<br>2 · The background server didn't answer for {n} tracks. The page reads again what is saved.<br>1 000 000 · The background server didn't answer for {n} tracks. The page reads again what is saved. | 1 · Le serveur en arrière-plan n’a pas répondu pour {n} morceau. La page relit ce qui est enregistré.<br>2 · Le serveur en arrière-plan n’a pas répondu pour {n} morceaux. La page relit ce qui est enregistré.<br>1 000 000 · Le serveur en arrière-plan n’a pas répondu pour {n} morceaux. La page relit ce qui est enregistré. |
| 2799 | 1 · {n} track is unsure and stays open. Choose a mood above to confirm it.<br>2 · {n} tracks are unsure and stay open. Choose a mood above to confirm them.<br>1 000 000 · {n} tracks are unsure and stay open. Choose a mood above to confirm them. | 1 · {n} morceau est incertain et reste ouvert. Choisissez une ambiance ci-dessus pour le confirmer.<br>2 · {n} morceaux sont incertains et restent ouverts. Choisissez une ambiance ci-dessus pour les confirmer.<br>1 000 000 · {n} morceaux sont incertains et restent ouverts. Choisissez une ambiance ci-dessus pour les confirmer. |
| 2800 | {sides}, both at least 80% sure or confirmed | {sides}, tous deux sûrs à 80 % au moins ou confirmés |
| 2801 | 1 · {n} chosen track is not measured. {tracks}<br>2 · {n} chosen tracks are not measured. {tracks}<br>1 000 000 · {n} chosen tracks are not measured. {tracks} | 1 · {n} morceau choisi n’est pas mesuré. {tracks}<br>2 · {n} morceaux choisis ne sont pas mesurés. {tracks}<br>1 000 000 · {n} morceaux choisis ne sont pas mesurés. {tracks} |
| 2802 | BeatNeat listens to 10 seconds from the middle of each track. Nothing leaves this computer. | BeatNeat écoute 10 secondes au milieu de chaque morceau. Rien ne quitte cet ordinateur. |
| 2805 | No mood tag is suggested: the separate mood check was not sure. | Aucun tag d’ambiance n’est suggéré : le contrôle séparé de l’ambiance n’était pas sûr. |
| 2806 | It is not in Library | Il n’est pas dans la bibliothèque |
| 2807 | The file is no longer there | Le fichier n’est plus présent |
| 2808 | Nothing was written. {reason} | Rien n’a été écrit. {reason} |
| 2809 | The suggestion changed after it was listed. | La suggestion a changé après son affichage. |
| 2810 | {n} of {total} picked can get their mood | Ambiance possible pour {n} des {total} morceaux choisis |
| 2811 | One Apply takes {limit} at most. The others stay picked for the next Apply. | Appliquer traite au plus {limit} morceaux à la fois. Les autres restent choisis pour la fois suivante. |
| 2812 | None of these has an empty mood tag and a sure suggestion. | Aucun de ces morceaux n’a à la fois un tag d’ambiance vide et une suggestion sûre. |
| 2813 | 1 · {n} has another suggestion and is left as it is<br>2 · {n} have another suggestion and are left as they are<br>1 000 000 · {n} have another suggestion and are left as they are | 1 · {n} a une autre suggestion et reste tel quel<br>2 · {n} ont une autre suggestion et restent tels quels<br>1 000 000 · {n} ont une autre suggestion et restent tels quels |
| 2814 | Playlist recipes can use what you confirm. No file changes. | Les recettes de listes de lecture peuvent utiliser ce que vous confirmez. Aucun fichier n’est modifié. |
| 2820 | The mood tag is empty and the measurement is sure of a mood | Le tag d’ambiance est vide et la mesure est sûre d’une ambiance |
| 2822 | Energy or feel is measured, and you have not confirmed it for playlists | L’énergie ou le ressenti est mesuré, et vous ne l’avez pas confirmé pour les listes de lecture |
| 2824 | The measurement was not sure, or could not read the file | La mesure n’était pas sûre ou n’a pas pu lire le fichier |
| 2825 | The background server never got this request. Nothing was changed. | Le serveur en arrière-plan n’a jamais reçu cette demande. Rien n’a été modifié. |
| 2828 | These files changed since the check, so nothing was planned. Check again. | Ces fichiers ont changé depuis le contrôle. Rien n’a donc été préparé. Recontrôlez. |
| 2841 | Move spare space so tags can be saved, or rewrite the sound without losing quality. | Déplacer l’espace libre pour enregistrer les tags ou réécrire le son sans perte de qualité. |
| 2842 | Remove an incomplete piece at the end of a song. | Retirer un passage incomplet à la fin du morceau. |
| 2843 | Correct the playing time shown by music players. | Corriger la durée affichée par les lecteurs. |
| 2845 | The file changed since the check. | Le fichier a changé depuis le contrôle. |
| 2846 | The file is no longer in the library. | Le fichier n’est plus dans la bibliothèque. |
| 2910 | {file}: changed since the check, left out | {file} : modifié depuis le contrôle, exclu |
| 2912 | {file}: no longer in the library, left out | {file} : plus dans la bibliothèque, exclu |
| 2915 | A size that still counts a removed video is corrected. | Une taille qui compte encore une vidéo retirée est corrigée. |
| 2916 | 1 · {n} file was not started.<br>2 · {n} files were not started.<br>1 000 000 · {n} files were not started. | 1 · {n} fichier n’a pas été commencé.<br>2 · {n} fichiers n’ont pas été commencés.<br>1 000 000 · {n} fichiers n’ont pas été commencés. |
| 2919 | 1 · {n} other file was left out: no chosen repair fits it.<br>2 · {n} other files were left out: no chosen repair fits them.<br>1 000 000 · {n} other files were left out: no chosen repair fits them. | 1 · {n} autre fichier a été exclu : aucune réparation choisie ne lui convient.<br>2 · {n} autres fichiers ont été exclus : aucune réparation choisie ne leur convient.<br>1 000 000 · {n} autres fichiers ont été exclus : aucune réparation choisie ne leur convient. |
| 2921 | 1 · Checked {n} file. Nothing was written.<br>2 · Checked {n} files. Nothing was written.<br>1 000 000 · Checked {n} files. Nothing was written. | 1 · {n} fichier contrôlé. Rien n’a été écrit.<br>2 · {n} fichiers contrôlés. Rien n’a été écrit.<br>1 000 000 · {n} fichiers contrôlés. Rien n’a été écrit. |
| 2922 | a temporary copy could not be made | impossible de créer une copie temporaire |
| 2923 | it isn't an ordinary file | ce n’est pas un fichier ordinaire |
| 2924 | it is no longer in the library | il n’est plus dans la bibliothèque |
| 2925 | it can't be repaired safely | il ne peut pas être réparé sans risque |
| 2935 | {repair}: {reason}. | {repair} : {reason}. |
| 2936 | Some players skip parts of this song. The repair corrects the playback checks without changing the sound. | Certains lecteurs sautent des passages. La réparation corrige les sommes de contrôle sans modifier le son. |
| 2940 | None of the chosen repairs fits this kind of file. | Aucune des réparations choisies ne convient à ce type de fichier. |
| 2943 | Players may show the wrong length. The repair corrects it without changing the sound. | Les lecteurs peuvent afficher une durée incorrecte. La réparation la corrige sans modifier le son. |
| 2944 | Players show the wrong length. The repair corrects it without changing the sound. | Les lecteurs affichent une durée incorrecte. La réparation la corrige sans modifier le son. |
| 2945 | The file still counts a part that was removed, such as a video, and some programs then refuse to write tags. The repair corrects that size. Nothing else changes. | Le fichier compte encore une partie qui a été retirée, comme une vidéo, et certains programmes refusent alors d’écrire les tags. La réparation corrige cette taille. Rien d’autre ne change. |
| 2946 | A forgotten block of padding stands before the audio, and some programs then refuse to write tags. The repair joins it to the tags. The audio stays as it is. | Un bloc de remplissage oublié se trouve avant l’audio, et certains programmes refusent alors d’écrire les tags. La réparation le rattache aux tags. L’audio reste tel quel. |
| 2947 | An old reading. Measure this song again to write its tags. | Ancienne mesure. Mesurez à nouveau ce morceau pour écrire ses tags. |
| 2949 | The places of the song gave no clear answer, so nothing is suggested. | Les passages du morceau n’ont pas donné de réponse nette. Rien n’est donc suggéré. |
| 2950 | Settings keeps the BPM and key tags as they are. Change their rules under Settings to measure here. | Vos paramètres laissent les tags de BPM et de tonalité tels quels. Modifiez leurs règles dans Paramètres pour mesurer ici. |
| 2951 | The file could not be read, or it changed after it was measured. The list says why. | Le fichier n’a pas pu être lu ou a changé après la mesure. La liste indique pourquoi. |
| 2952 | Its suggestion is no longer the one that was listed. Look at it again. | Sa suggestion n’est plus celle qui était affichée. Examinez-la à nouveau. |
| 2953 | No ticked track can be written now. Each one says why. | Aucun morceau coché ne peut recevoir de tags pour l’instant. Chacun indique pourquoi. |
| 2955 | The audio file changed since measurement. Measure it again. | Le fichier audio a changé depuis la mesure. Mesurez-le à nouveau. |
| 2956 | The tags or settings changed after measurement. Measure it again. | Les tags ou les paramètres ont changé après la mesure. Mesurez-le à nouveau. |
| 2957 | Settings never changes this tag from a measurement. | Vos paramètres ne modifient jamais ce tag d’après une mesure. |
| 2961 | 1 · {n} more ticked track waits for another Apply.<br>2 · {n} more ticked tracks wait for another Apply.<br>1 000 000 · {n} more ticked tracks wait for another Apply. | 1 · {n} autre morceau coché attend que vous choisissiez de nouveau Appliquer.<br>2 · {n} autres morceaux cochés attendent que vous choisissiez de nouveau Appliquer.<br>1 000 000 · {n} autres morceaux cochés attendent que vous choisissiez de nouveau Appliquer. |
| 2962 | Songs with their earlier tags again. Measure them again to write new ones. | Morceaux qui ont retrouvé leurs tags antérieurs. Mesurez-les à nouveau pour en écrire de nouveaux. |
| 2963 | The decoder skipped a faulty spot. | Le décodeur a sauté un passage défectueux. |
| 2964 | The chosen tags have values, and they stay as they are. | Les tags choisis ont une valeur et restent tels quels. |
| 2966 | Its tags were restored. Measure it again to write them. | Ses tags ont été restaurés. Mesurez-le à nouveau pour les écrire. |
| 2967 | Three 15-second places of each song vote. Weak or split votes stay blank. Audio stays on this computer. | Trois passages de 15 secondes votent pour chaque morceau. Si le vote est faible ou partagé, la valeur reste vide. L’audio reste sur cet ordinateur. |
| 3007 | Alias or typo | Alias ou faute de frappe |
| 3016 | 1 · Plex merged {n} artist.<br>2 · Plex merged {n} artists.<br>1 000 000 · Plex merged {n} artists. | 1 · Plex a fusionné {n} artiste.<br>2 · Plex a fusionné {n} artistes.<br>1 000 000 · Plex a fusionné {n} artistes. |
| 3018 | Fewer files change than this check showed: {names}. | Moins de fichiers changent que ne l’indiquait ce contrôle : {names}. |
| 3022 | 1 · {n} more file follows after the next check.<br>2 · {n} more files follow after the next check.<br>1 000 000 · {n} more files follow after the next check. | 1 · {n} autre fichier suivra après le prochain contrôle.<br>2 · {n} autres fichiers suivront après le prochain contrôle.<br>1 000 000 · {n} autres fichiers suivront après le prochain contrôle. |
| 3027 | 1 · {n} song keeps this name. Show in Library lists it.<br>2 · {n} songs keep this name. Show in Library lists them.<br>1 000 000 · {n} songs keep this name. Show in Library lists them. | 1 · {n} morceau garde ce nom. « Voir dans la bibliothèque » l’affiche.<br>2 · {n} morceaux gardent ce nom. « Voir dans la bibliothèque » les affiche.<br>1 000 000 · {n} morceaux gardent ce nom. « Voir dans la bibliothèque » les affiche. |
| 3033 | {names}. They stay apart, because “Merge the artists in Plex too” is off. | {names}. Ils restent séparés, car « Fusionner aussi les artistes dans Plex » est désactivé. |
| 3041 | Removed your choice for {name}. Nothing was written. | Votre choix pour {name} a été retiré. Rien n’a été écrit. |
| 3043 | The write took {n} of {total} files. | L’écriture a traité {n} des {total} fichiers. |
| 3045 | “{name}” is the spelling to use. Nothing was written. | « {name} » est l’orthographe à utiliser. Rien n’a été écrit. |
| 3047 | “{name}” is another name, not a spelling of {artist}. Only capitals, spaces, punctuation, “The” and “&amp;” can differ. | « {name} » est un autre nom, pas une orthographe de {artist}. Seuls les majuscules, les espaces, la ponctuation, « The » et « &amp; » peuvent différer. |
| 3052 | Your files use one spelling, but Plex lists the artist more than once. Turn on “Merge the artists in Plex too” to merge them. | Vos fichiers utilisent une seule orthographe, mais Plex affiche l’artiste plusieurs fois. Activez « Fusionner aussi les artistes dans Plex » pour les fusionner. |
| 3054 | Plex matches this name to more than one artist. Choose the spelling to use, or leave the artist unticked. | Plex associe ce nom à plusieurs artistes. Choisissez l’orthographe à utiliser ou laissez l’artiste décoché. |
| 3058 | End the check here. It shows what it read so far. | Arrêter le contrôle ici. Ce qu’il a lu jusqu’ici s’affiche. |
| 3059 | 1 · Only the first genre of {n} track was checked.<br>2 · Only the first genre of {n} tracks was checked.<br>1 000 000 · Only the first genre of {n} tracks was checked. | 1 · Seul le premier genre de {n} morceau a été contrôlé.<br>2 · Seul le premier genre de {n} morceaux a été contrôlé.<br>1 000 000 · Seul le premier genre de {n} morceaux a été contrôlé. |
| 3060 | A repair took these tracks. Check again to see what is left. | Une correction a traité ces morceaux. Recontrôlez pour voir ce qui reste. |
| 3062 | 1 · {n} track without a genre is left out by your genre settings.<br>2 · {n} tracks without a genre are left out by your genre settings.<br>1 000 000 · {n} tracks without a genre are left out by your genre settings. | 1 · {n} morceau sans genre est exclu par vos réglages de genre.<br>2 · {n} morceaux sans genre sont exclus par vos réglages de genre.<br>1 000 000 · {n} morceaux sans genre sont exclus par vos réglages de genre. |
| 3065 | Backups need {size}. The drive has {free} free. | Les sauvegardes nécessitent {size}. Le lecteur dispose de {free} libres. |
| 3067 | Read every genre first: it finds more to fix. | Lisez d’abord tous les genres pour trouver plus d’éléments à corriger. |
| 3073 | Plex keeps its value | Plex garde sa valeur |
| 3084 | Plex does not scan the folders this time, because not every change is sent. | Plex n’analyse pas les dossiers cette fois-ci, car certaines modifications ne sont pas envoyées. |
| 3096 | Nothing to send: tag updates to Plex are off in Settings. | Rien à envoyer : les mises à jour des tags vers Plex sont désactivées dans Paramètres. |
| 3099 | Continue compares again and goes on with what is left. | « Reprendre » compare à nouveau et continue avec ce qui reste. |
| 3111 | Plex has one cover per album. If the song changes albums, compare again before sending the cover. | Plex utilise une pochette par album. Si le morceau change d’album, relancez la comparaison avant d’envoyer la pochette. |
| 3114 | Tag updates to Plex are off (“Reconciliation” in Settings), so Plex keeps this value. | Les mises à jour des tags vers Plex sont désactivées (« Reconciliation » dans Paramètres). Plex garde donc cette valeur. |
| 3117 | Your file says Various Artists, but nobody confirmed that yet, so Plex keeps its own album artist. Research the track or confirm its tags in Review. | Votre fichier indique Various Artists, mais personne ne l’a encore confirmé. Plex garde donc son propre artiste de l’album. Lancez une recherche pour ce morceau ou confirmez ses tags dans Vérification. |
| 3126 | This folder holds an image and no tracks, so there is no cover to compare. | Ce dossier contient une image mais aucun morceau. Il n’y a donc aucune pochette à comparer. |
| 3127 | 1 · {n} without one clear album<br>2 · {n} without one clear album<br>1 000 000 · {n} without one clear album | 1 · {n} sans album clairement identifié<br>2 · {n} sans album clairement identifié<br>1 000 000 · {n} sans album clairement identifié |
| 3139 | 1 · {n} file is no longer there.<br>2 · {n} files are no longer there.<br>1 000 000 · {n} files are no longer there. | 1 · {n} fichier n’est plus présent.<br>2 · {n} fichiers ne sont plus présents.<br>1 000 000 · {n} fichiers ne sont plus présents. |
| 3140 | Nothing waits for the servers that answered | Rien n’est en attente pour les serveurs qui ont répondu |
| 3141 | The request was cancelled in Activity. | La demande a été annulée dans Activité. |
| 3142 | The list changed since the check. Check again. | La liste a changé depuis le contrôle. Recontrôlez. |
| 3144 | 1 · Repair {n} place…<br>2 · Repair {n} places…<br>1 000 000 · Repair {n} places… | 1 · Réparer {n} position…<br>2 · Réparer {n} positions…<br>1 000 000 · Réparer {n} positions… |
| 3147 | The repair takes all these places or none. | La réparation traite toutes ces positions ou aucune. |
| 3169 | Clean can't run now | Nettoyage impossible pour le moment |
| 3170 | Kodi's Clean started. Activity shows its progress, with Pause and Cancel. | Le nettoyage de Kodi a commencé. Activité affiche sa progression, avec « Mettre en pause » et « Annuler ». |
| 3176 | Choose the saved covers in Activity to undo them. | Pour les annuler, choisissez les pochettes enregistrées dans Activité. |
| 3183 | 1 · Repair {n} entry…<br>2 · Repair {n} entries…<br>1 000 000 · Repair {n} entries… | 1 · Réparer {n} entrée…<br>2 · Réparer {n} entrées…<br>1 000 000 · Réparer {n} entrées… |
| 3184 | The repair takes all these entries or none. | La réparation traite toutes ces entrées ou aucune. |
| 3188 | Folders without a song on disk | Dossiers sans morceau sur le disque |
| 3189 | Show the smaller folders | Afficher les dossiers plus petits |
| 3192 | {reason} Check the user name and the password of this Kodi in Settings. | {reason} Vérifiez le nom d’utilisateur et le mot de passe de cet appareil Kodi dans Paramètres. |
| 3193 | The refresh takes all these files or none. | L’actualisation traite tous ces fichiers ou aucun. |
| 3194 | The Kodi devices that answered keep no picture of this folder | Les appareils Kodi qui ont répondu ne gardent aucune image de ce dossier |
| 3195 | The pictures of {device} aren't listed: {reason} | Les images de {device} ne sont pas répertoriées : {reason} |
| 3196 | 1 · {n} song<br>2 · {n} songs<br>1 000 000 · {n} songs | 1 · {n} morceau<br>2 · {n} morceaux<br>1 000 000 · {n} morceaux |
| 3201 | There is nothing to undo: a refresh changes no data. | Il n’y a rien à annuler : une actualisation ne modifie aucune donnée. |
| 3202 | The job could not start. Nothing was sent. | L’opération n’a pas pu démarrer. Rien n’a été envoyé. |
| 3203 | Nothing could be checked | Rien n’a pu être contrôlé |
| 3205 | No clear answer from {names}. The list says why. | Pas de réponse claire de {names}. La liste indique pourquoi. |
| 3241 | Available when the current request finishes. | Disponible à la fin de la requête en cours. |
| 3246 | 1 · {n} folder scanned<br>2 · {n} folders scanned<br>1 000 000 · {n} folders scanned | 1 · {n} dossier analysé<br>2 · {n} dossiers analysés<br>1 000 000 · {n} dossiers analysés |
| 3247 | 1 · {n} song updated<br>2 · {n} songs updated<br>1 000 000 · {n} songs updated | 1 · {n} morceau mis à jour<br>2 · {n} morceaux mis à jour<br>1 000 000 · {n} morceaux mis à jour |
| 3248 | 1 · {n} cover refreshed<br>2 · {n} covers refreshed<br>1 000 000 · {n} covers refreshed | 1 · {n} pochette actualisée<br>2 · {n} pochettes actualisées<br>1 000 000 · {n} pochettes actualisées |
| 3249 | 1 · {n} extra library scan<br>2 · {n} extra library scans<br>1 000 000 · {n} extra library scans | 1 · {n} analyse supplémentaire de la bibliothèque<br>2 · {n} analyses supplémentaires de la bibliothèque<br>1 000 000 · {n} analyses supplémentaires de la bibliothèque |
| 3251 | 1 · {n} former folder scan<br>2 · {n} former folder scans<br>1 000 000 · {n} former folder scans | 1 · {n} analyse d’ancien dossier<br>2 · {n} analyses d’anciens dossiers<br>1 000 000 · {n} analyses d’anciens dossiers |
| 3254 | Activity keeps the operation. The first affected tracks and what to do are below. | Activité conserve l’opération. Les premiers morceaux concernés et la marche à suivre sont indiqués ci-dessous. |
| 3260 | 1 · {n} could not be fingerprinted and is left out. Deep research can use its tags.<br>2 · {n} could not be fingerprinted and are left out. Deep research can use their tags.<br>1 000 000 · {n} could not be fingerprinted and are left out. Deep research can use their tags. | 1 · {n} morceau, dont l’empreinte n’a pas pu être calculée, est exclu. La recherche approfondie peut utiliser ses tags.<br>2 · {n} morceaux, dont les empreintes n’ont pas pu être calculées, sont exclus. La recherche approfondie peut utiliser leurs tags.<br>1 000 000 · {n} morceaux, dont les empreintes n’ont pas pu être calculées, sont exclus. La recherche approfondie peut utiliser leurs tags. |
| 3262 | Plex scans every folder only when every change is ticked. | Plex n’analyse tous les dossiers que si toutes les modifications sont cochées. |
| 3263 | 1 · Plex scans only {n} folder this time, because not every change is sent.<br>2 · Plex scans only {n} folders this time, because not every change is sent.<br>1 000 000 · Plex scans only {n} folders this time, because not every change is sent. | 1 · Plex n’analyse que {n} dossier cette fois-ci, car certaines modifications ne sont pas envoyées.<br>2 · Plex n’analyse que {n} dossiers cette fois-ci, car certaines modifications ne sont pas envoyées.<br>1 000 000 · Plex n’analyse que {n} dossiers cette fois-ci, car certaines modifications ne sont pas envoyées. |
| 3280 | 1 · Refresh pictures of {n} file…<br>2 · Refresh pictures of {n} files…<br>1 000 000 · Refresh pictures of {n} files… | 1 · Actualiser les images de {n} fichier…<br>2 · Actualiser les images de {n} fichiers…<br>1 000 000 · Actualiser les images de {n} fichiers… |
| 3282 | 1 · Kodi forgot {n} picture. It reads the file again the next time it shows it.<br>2 · Kodi forgot {n} pictures. It reads the files again the next time it shows them.<br>1 000 000 · Kodi forgot {n} pictures. It reads the files again the next time it shows them. | 1 · Kodi a oublié {n} image. Il relira le fichier la prochaine fois qu’il l’affichera.<br>2 · Kodi a oublié {n} images. Il relira les fichiers la prochaine fois qu’il les affichera.<br>1 000 000 · Kodi a oublié {n} images. Il relira les fichiers la prochaine fois qu’il les affichera. |
| 3284 | 1 · {n} never checked<br>2 · {n} never checked<br>1 000 000 · {n} never checked | 1 · {n} jamais contrôlé<br>2 · {n} jamais contrôlés<br>1 000 000 · {n} jamais contrôlés |
| 3285 | BeatNeat hasn't asked {names} yet. | BeatNeat n’a pas encore interrogé {names}. |
| 3529 | Plex answered, but with another library or folder than the saved one. Look at them in Settings, then save. | Plex a répondu, mais avec une autre bibliothèque ou un autre dossier que celui enregistré. Vérifiez-les dans Paramètres, puis enregistrez. |
| 3530 | BeatNeat hasn't reached your Plex server with these settings yet. | BeatNeat n’a pas encore joint votre serveur Plex avec ces paramètres. |
| 3531 | Not all of it is done: a part could not be checked, or can't be put right here. | Tout n’est pas fait : une partie n’a pas pu être contrôlée ou ne peut pas être corrigée ici. |
| 3571 | There is no saved artist image to undo. | Aucune image d’artiste enregistrée à annuler. |
| 3572 | Choose an image with a stated reuse licence. | Choisissez une image avec licence de réutilisation. |
| 3573 | The artist image operation returned an unexpected response. | Réponse inattendue pour l’image d’artiste. |
| 3574 | The exact save preview could not be displayed. | Aperçu exact indisponible. |
| 3575 | The current image could not be displayed. | Impossible d’afficher l’image actuelle. |
| 3576 | The change stopped. Check the artist image receipt in Activity. | Modification arrêtée. Vérifiez le reçu dans Activité. |
| 3577 | The thumbnail did not match the requested artist image. | La miniature ne correspond pas à l’image demandée. |
| 3578 |  Some sources could not be reached. |  Certaines sources étaient inaccessibles. |
| 3579 | The thumbnail is unavailable. | Miniature indisponible. |
| 3580 | The selected sources returned no images for this artist. | Aucune image pour cet artiste dans les sources choisies. |
| 3730 | Choose the spreadsheet's encoding, then read its columns. | Choisissez l’encodage de la feuille puis lisez les colonnes. |
| 3731 | Preview changes to review the current and proposed tags. | Comparez les balises actuelles et proposées dans l’aperçu. |
| 3732 | The tag import could not finish. See Activity for the outcome. | Import inachevé. Consultez Activité pour le résultat. |
| 3733 | There are no changes ready to apply. | Aucune modification prête à appliquer. |
| 3734 | Nothing was imported. | Aucune importation. |
| 3735 | Ready to review and confirm. | Prêt à vérifier et confirmer. |
| 3736 | The summary could not be saved: {error} | Bilan non enregistré : {error} |
| 4176 | From the newest accuracy report in Analytics &gt; Quality &gt; Accuracy. | D’après le dernier rapport dans Statistiques &gt; Qualité &gt; Précision. |

#### Statistiques

| Nº | Anglais | Traduction proposée |
| ---: | --- | --- |
| 4167 | Growth and storage | Évolution et stockage |
| 4168 | Quality | Qualité |
| 4169 | Changes and services | Modifications et services |
| 4170 | Pages of {group} | Pages de {group} |
| 4171 | Every chart opens its tracks in Library. Nothing here changes files. | Chaque graphique ouvre ses titres dans la bibliothèque. Aucun fichier ne change ici. |
| 4172 | Choose a tab, then a page below it. The count beside the filters shows how many tracks match. | Choisissez un onglet, puis une page en dessous. Le nombre à côté des filtres indique les titres correspondants. |
| 4173 | Choose one of five tabs. Collection starts with Growth and storage. Quality has Health and Accuracy. Genre explorer sits beside Quality. Changes and services has Changes, Plex and Providers. Each tab remembers your last page until you close the window. Whole library marks figures that ignore the filters. Accuracy pauses the filters. | Choisissez un des cinq onglets. Collection commence par Évolution et stockage. Qualité contient État et Précision. L’explorateur de genres est à côté de Qualité. Modifications et services contient Modifications, Plex et Fournisseurs. Chaque onglet garde votre dernière page jusqu’à la fermeture de la fenêtre. « Toute la bibliothèque » indique les chiffres auxquels les filtres ne s’appliquent pas. Dans Précision, les filtres sont temporairement désactivés. |
| 4174 | The server runs reports in the background. You can pause, continue or cancel them. Find them in Analytics &gt; Quality &gt; Accuracy. Choose Run report now for a new one. | Le serveur crée les rapports en arrière-plan. Vous pouvez les suspendre, les reprendre ou les annuler. Retrouvez-les dans Statistiques &gt; Qualité &gt; Précision. Choisissez Lancer le rapport pour en créer un. |
| 4175 | Reading {page}… | Lecture de {page}… |
| 4238 | Whole library | Toute la bibliothèque |
| 4239 | 1 · {n} track<br>2 · {n} tracks<br>1 000 000 · {n} tracks | 1 · {n} morceau<br>2 · {n} morceaux<br>1 000 000 · {n} morceaux |
| 4240 | Filters are off because Accuracy measures your decisions in Review. | Les filtres sont désactivés car Précision mesure vos décisions dans Vérification. |
| 4241 | Choose Folders, Genres or Years above the tabs. The count beside them tells you how many tracks match. A track with two chosen genres counts once. Clear filters shows everything again. | Choisissez Dossiers, Genres ou Années au-dessus des onglets. Le nombre de morceaux retenus apparaît à côté. Un morceau de deux genres choisis compte une fois. Effacer les filtres réaffiche tout. |
| 4242 | Each page reads its figures in the background. When you change filters, the previous figures disappear until the new ones are ready. | Chaque page lit ses chiffres en arrière-plan. Quand vous changez les filtres, les anciens chiffres disparaissent en attendant les nouveaux. |

#### Paramètres

| Nº | Anglais | Traduction proposée |
| ---: | --- | --- |
| 1547 | This naming pattern needs a value the whole album shares, and none was settled. | Ce modèle nécessite une valeur commune à tout l’album. Aucune n’a été définie. |
| 1548 | {part} belongs in the file name, after the last {slash}. In a folder it would split every album. | {part} doit figurer dans le nom du fichier, après la dernière barre oblique {slash}. Dans un nom de dossier, cet élément répartirait chaque album entre plusieurs dossiers. |
| 1549 | This pattern puts a folder between the artist and the album. Artist pictures and notes go into the folder right above the album, so they would go there. | Ce modèle insère un dossier entre celui de l’artiste et celui de l’album. Les photos et les notes de l’artiste sont enregistrées juste au-dessus du dossier de l’album. Elles iraient donc dans ce dossier intermédiaire. |
| 1550 | The naming template cannot render a path within the {platform} length limit. | Le modèle de chemin ne permet pas de respecter la longueur maximale des chemins sous {platform}. |
| 1551 | Current path and filename will be kept; only reviewed tags/artwork can change. | Le chemin et le nom du fichier seront conservés. Seuls les tags et illustrations vérifiés pourront changer. |
| 1552 | A pattern without folders renames a file where it is. A pattern with folders also moves it, below its Library folder. Every change is shown in a preview first. | Un modèle sans dossier renomme le fichier sur place. Un modèle avec dossiers le déplace aussi dans son dossier de bibliothèque. Vous voyez d’abord chaque modification dans un aperçu. |
| 1553 | Songs you approve and apply are also renamed and moved into artist and album folders: every preview shows it, and you can change it in Settings &gt; Tags and names. | Lorsque vous approuvez des morceaux et appliquez les modifications, les fichiers sont aussi renommés et déplacés dans les dossiers des artistes et des albums. Chaque aperçu le montre. Vous pouvez modifier ce choix dans Paramètres &gt; Tags et noms. |
| 1554 | Songs you approve and apply are also renamed: every preview shows it, and you can change it in Settings &gt; Tags and names. | Lorsque vous approuvez des morceaux et appliquez les modifications, les fichiers sont aussi renommés. Chaque aperçu le montre. Vous pouvez modifier ce choix dans Paramètres &gt; Tags et noms. |
| 1555 | Songs you approve and apply are also renamed and moved into the folders of your own pattern: every preview shows it, and you can change it in Settings &gt; Tags and names. | Lorsque vous approuvez des morceaux et appliquez les modifications, les fichiers sont aussi renommés et déplacés dans les dossiers de votre modèle personnalisé. Chaque aperçu le montre. Vous pouvez modifier ce choix dans Paramètres &gt; Tags et noms. |
| 1627 | The background server is writing. Choose Take over writing… to make changes here. | Le serveur en arrière-plan écrit dans la base. Choisissez « Prendre la main sur l’écriture… » pour apporter des modifications ici. |
| 1628 | This window is read-only while the background server writes. Check the server or keep reading here. | Cette fenêtre reste en lecture seule tant que le serveur en arrière-plan écrit dans la base. Contrôlez le serveur ou continuez à consulter la bibliothèque ici. |
| 1629 | This window could not verify the server. Check that the server is running on this computer and try again, or keep reading here. | Cette fenêtre n’a pas pu vérifier le serveur. Vérifiez qu’il fonctionne sur cet ordinateur et réessayez, ou continuez à consulter la bibliothèque ici. |
| 1630 | An AI app's helper makes the changes now. Close the AI app that started it, or keep reading here. | Le programme auxiliaire d’une application d’IA effectue les modifications. Fermez l’application d’IA qui l’a lancé ou continuez à consulter la bibliothèque ici. |
| 1631 | Another BeatNeat window is making changes. Close the other window or work there. | Une autre fenêtre de BeatNeat effectue les modifications. Fermez cette autre fenêtre ou travaillez dans celle-ci. |
| 1632 | This window is read-only while the background server writes. You can keep reading here or stop the server where it runs. | Cette fenêtre reste en lecture seule tant que le serveur en arrière-plan écrit dans la base. Vous pouvez continuer à consulter la bibliothèque ici ou arrêter le serveur sur l’ordinateur où il fonctionne. |
| 1633 | This window is read-only while another BeatNeat process writes. You can keep reading here. Try again when the other process finishes. | Cette fenêtre reste en lecture seule tant qu’un autre processus BeatNeat écrit dans la base. Vous pouvez continuer à consulter la bibliothèque ici. Réessayez quand l’autre processus aura terminé. |
| 1681 | {part} belongs in a folder, before the last {slash}. | Placez {part} dans un nom de dossier, avant le dernier {slash}. |
| 1850 | Fill missing sort names | Compléter les noms de tri manquants |
| 1851 | Add missing sort names for the artist and album artist in Apply and Full Auto. | Ajouter les noms de tri manquants de l’artiste et de l’artiste de l’album lors de l’application des changements et en mode automatique. |
| 1852 | A player can list The Alders under A. Only empty fields with a matching MusicBrainz artist ID are filled. | Un lecteur peut classer The Alders à la lettre A. Seuls les champs vides avec un identifiant d’artiste MusicBrainz correspondant sont remplis. |
| 2120 | Save each song artist separately | Enregistrer séparément chaque artiste du morceau |
| 2121 | Navidrome, Kodi, Music Assistant and Emby read this list. Jellyfin reads it when its library option Prefer non-standard artists tag is on. | Navidrome, Kodi, Music Assistant et Emby lisent cette liste. Jellyfin la lit si vous activez l’option « Prefer non-standard artists tag » de la bibliothèque. |
| 2140 | Fill missing conductor | Compléter le chef d’orchestre manquant |
| 2141 | Use one confirmed conductor from the approved recording in manual Apply and Fill. | Reprendre un seul chef d’orchestre confirmé pour l’enregistrement approuvé lors de l’application manuelle et du remplissage. |
| 3587 | Preview how much smaller the database gets, then compress its largest records and write a smaller copy. Nothing is lost. | Estimez le gain, puis compressez les plus grandes entrées et écrivez une copie réduite sans perte. |
| 3588 | About {saving} smaller: the database goes from {before} to about {after}. | Gain estimé : {saving}. La base passe de {before} à environ {after}. |
| 3589 | About {duration} to compress, then a few minutes to write the smaller copy. | Environ {duration} de compression puis quelques minutes pour écrire la copie réduite. |
| 3590 | Database compression is off in Settings, so nothing is compressed. Turn it on (Database compression) to make the database smaller. | Compression de la base désactivée. Activez-la dans les paramètres pour réduire la base. |
| 3591 | The database is already stored compressed: nothing to gain. | Base déjà compressée. Aucun gain possible. |
| 3592 | Review what changes, then make the database smaller. | Vérifiez les modifications puis réduisez la base. |
| 3593 | Making the database smaller is off in Safe Mode. | Réduction de la base indisponible en mode sans échec. |
| 3594 | 1 · Cancelled. {count} record compressed so far ({saved} saved) stays compressed; nothing is lost.<br>2 · Cancelled. {count} records compressed so far ({saved} saved) stay compressed; nothing is lost.<br>1 000 000 · Cancelled. {count} records compressed so far ({saved} saved) stay compressed; nothing is lost. | 1 · Annulé. {count} entrée reste compressée (gain : {saved}). Aucune perte.<br>2 · Annulé. {count} entrées restent compressées (gain : {saved}). Aucune perte.<br>1 000 000 · Annulé. {count} entrées restent compressées (gain : {saved}). Aucune perte. |
| 3595 | 1 · Paused. {count} record compressed so far ({saved} saved); nothing is lost. Continue picks up where it left off.<br>2 · Paused. {count} records compressed so far ({saved} saved); nothing is lost. Continue picks up where it left off.<br>1 000 000 · Paused. {count} records compressed so far ({saved} saved); nothing is lost. Continue picks up where it left off. | 1 · Pause. {count} entrée compressée (gain : {saved}). Aucune perte. Choisissez Reprendre pour continuer ici.<br>2 · Pause. {count} entrées compressées (gain : {saved}). Aucune perte. Choisissez Reprendre pour continuer ici.<br>1 000 000 · Pause. {count} entrées compressées (gain : {saved}). Aucune perte. Choisissez Reprendre pour continuer ici. |
| 3596 | BeatNeat will write and check the smaller copy at the next launch. | BeatNeat écrira et vérifiera la copie réduite au prochain démarrage. |
| 3597 | Database maintenance could not finish | Maintenance de la base inachevée |
| 3598 | The preview could not be completed: {detail} | Aperçu impossible : {detail} |
| 3599 | Making the database smaller is off in Safe Mode | Réduction désactivée en mode sans échec |
| 4177 | Add-ons | Modules |
| 4178 | BeatNeat updates | Mises à jour de BeatNeat |
| 4179 | Back up… | Sauvegarder… |
| 4183 | {used} of {limit} | {used} sur {limit} |
| 4184 | 1 · Older than {n} day:<br>2 · Older than {n} days:<br>1 000 000 · Older than {n} days: | 1 · Plus de {n} jour :<br>2 · Plus de {n} jours :<br>1 000 000 · Plus de {n} jours : |
| 4187 | Files | Fichiers |
| 4188 | {free}% free, warns at {limit}% | {free} % libres, alerte à {limit} % |
| 4189 | Tag history: {size} in the database. | Historique des tags : {size} dans la base. |
| 4190 | 1 · {n} stays.<br>2 · {n} stay.<br>1 000 000 · {n} stay. | 1 · {n} reste.<br>2 · {n} restent.<br>1 000 000 · {n} restent. |
| 4191 | {amount} left | {amount} restants |
| 4192 | No limit | Sans limite |
| 4193 | 1 · Room for about {n} more file<br>2 · Room for about {n} more files<br>1 000 000 · Room for about {n} more files | 1 · Place pour environ {n} fichier de plus<br>2 · Place pour environ {n} fichiers de plus<br>1 000 000 · Place pour environ {n} fichiers de plus |
| 4194 | Space | Espace |
| 4196 | Recovery space | Espace de récupération |
| 4197 | Add or remove… | Ajouter ou retirer… |
| 4198 | Check now | Vérifier |
| 4199 | Clear | Effacer |
| 4200 | Counting recovery files | Comptage des fichiers de récupération |
| 4201 | Counting… | Comptage… |
| 4202 | Backup usage is unavailable | Utilisation indisponible |
| 4203 | Crash report | Rapport de plantage |
| 4204 | Database backup | Sauvegarde de la base |
| 4205 | Database backup in Updates and diagnostics | Sauvegarde de la base dans Mises à jour et diagnostic |
| 4209 | Export… | Exporter… |
| 4210 | Extra parts, such as speech and mood. | Options comme la parole et l’ambiance. |
| 4213 | The file limit comes first. | La limite de fichiers vient en premier. |
| 4215 | Import… | Importer… |
| 4217 | Copies of your music files are in Backups and recovery | Copies des fichiers musicaux dans Sauvegardes et récupération |
| 4218 | None on this computer. | Aucun sur cet ordinateur. |
| 4220 | Normal mode. After an unexpected shutdown, restart with --safe-mode. | Mode normal. Après un arrêt imprévu, redémarrez avec --safe-mode. |
| 4221 | Take your settings to another computer. Passwords and folder paths stay out. | Transférez vos paramètres sans les mots de passe ni les chemins des dossiers. |
| 4222 | 1 · {name} · {n} changed<br>2 · {name} · {n} changed<br>1 000 000 · {name} · {n} changed | 1 · {name} · {n} modification<br>2 · {name} · {n} modifications<br>1 000 000 · {name} · {n} modifications |
| 4223 | See the changed settings | Voir les paramètres modifiés |
| 4224 | Export portable profile… | Exporter le profil portable… |
| 4225 | Open the profile row above the groups for See the changed settings, Pinned settings, Saved profiles, reset, export and import. Switching groups keeps unsaved changes. | Ouvrez la ligne du profil au-dessus des groupes pour voir les paramètres modifiés ou épinglés, les profils enregistrés, la réinitialisation, l’exportation et l’importation. Changer de groupe conserve les modifications. |
| 4226 | Import profile… | Importer un profil… |
| 4227 | Release page | Page de la version |
| 4229 | Try again | Réessayer |
| 4230 | Settings saved just now | Paramètres enregistrés à l’instant |
| 4231 | Settings file | Fichier de paramètres |
| 4232 | View details | Voir les détails |
| 4233 | The space limit comes first. | La limite d’espace vient en premier. |
| 4236 | SQLite | SQLite |
| 4237 | Checks GitHub when you ask. No library data is sent. | Vérifie GitHub sur demande. Aucune donnée de la bibliothèque n’est envoyée. |

#### Installation

| Nº | Anglais | Traduction proposée |
| ---: | --- | --- |
| 1556 | Undo needs a Recovery folder for copies of your songs. | Pour annuler, BeatNeat a besoin d’un dossier de récupération avec des copies de vos morceaux. |
| 1557 | Choose a recovery folder outside the Library. | Choisissez un dossier de récupération en dehors de la bibliothèque. |
| 3609 | The folders changed. Reopen BeatNeat to check them. | Dossiers modifiés. Rouvrez BeatNeat pour les vérifier. |
| 3610 | Wait for the current step to finish before starting a move. | Attendez la fin de cette étape avant le déplacement. |
| 3611 | Ask to move back in Settings &gt; Updates and diagnostics. | Demandez le retour dans Paramètres &gt; Mises à jour et diagnostic. |
| 3612 | Done opens BeatNeat. Restart any server or AI apps you use. | Terminé ouvre BeatNeat. Relancez les serveurs et applications d’IA utilisés. |
| 3613 | Later leaves everything in place. You can ask again in Settings. | Plus tard laisse tout en place. Vous pourrez refaire la demande dans Paramètres. |
| 3614 | {close} clears this request. You can ask again in Settings &gt; Updates and diagnostics. | {close} efface cette demande. Renouvelez-la dans Paramètres &gt; Mises à jour et diagnostic. |
| 3615 | Waiting for a safe place to stop… | Attente d’un arrêt sûr… |
| 3616 | BeatNeat couldn't clear the request. It may appear again. | BeatNeat n’a pas pu effacer la demande. Elle peut réapparaître. |
| 3622 | One AI app still starts the old command. | Une application d’IA lance encore l’ancienne commande. |
| 3623 | {number} AI apps still start the old command. | {number} applications d’IA lancent encore l’ancienne commande. |
| 3624 | Switch to the beatneat command to reconnect. You can review the commands now or later in Settings &gt; AI providers &gt; AI apps. | Passez à la commande beatneat pour vous reconnecter. Vérifiez les commandes maintenant ou plus tard dans Paramètres &gt; Fournisseurs d’IA &gt; Applications d’IA. |
| 3625 | Check the library folders and try again. | Vérifiez les dossiers de la bibliothèque et réessayez. |
| 3626 | Close BeatNeat and its server and apps. Reopen BeatNeat to review the move. | Fermez BeatNeat, son serveur et ses applications. Rouvrez BeatNeat pour vérifier le déplacement. |
| 3627 | Wait for setup to finish, then try again. | Attendez la fin de l’installation et réessayez. |
| 3628 | Sign-in choices are unavailable in Safe Mode. | Choix de connexion indisponibles en mode sans échec. |
| 3629 | Finish the open setup dialog before reviewing your sign-in choices. | Terminez l’installation ouverte avant de vérifier les choix de connexion. |
| 3630 | BeatNeat couldn't finish updating the shortcuts and command. | BeatNeat n’a pas pu terminer la mise à jour des raccourcis et de la commande. |
| 3631 | BeatNeat couldn't verify your sign-in choices. | BeatNeat n’a pas pu vérifier vos choix de connexion. |
| 3632 | Try again in Settings &gt; Updates and diagnostics. | Réessayez dans Paramètres &gt; Mises à jour et diagnostic. |
| 3953 | Get an AcoustID approval code and approve it in your browser. | Obtenez un code d’autorisation AcoustID et validez-le dans votre navigateur. |
| 3958 | Could not connect to AcoustID. Try again. | Connexion à AcoustID impossible. Réessayez. |
| 3959 | Sign in to AcoustID in your browser and approve this code. | Connectez-vous à AcoustID dans le navigateur et approuvez ce code. |
| 3960 | Open the address below in your browser and approve this code. | Ouvrez l’adresse ci-dessous dans le navigateur et approuvez ce code. |
| 3961 | Paste your AcoustID user API key here. | Collez votre clé API utilisateur AcoustID ici. |

#### Menus, fenêtres et aide

| Nº | Anglais | Traduction proposée |
| ---: | --- | --- |
| 1558 | Tick “{choice}” to continue | Cochez « {choice} » pour continuer |
| 1559 | Check at least one track to continue | Cochez au moins un morceau pour continuer |
| 1560 | {job} ends at its next safe point and its progress{progress} is discarded. The next Start begins from the beginning. | « {job} » s’arrêtera dès que ce sera possible sans risque. La progression{progress} sera perdue. Au prochain lancement, la tâche reprendra depuis le début. |
| 1561 | {job} ends now and its progress{progress} is discarded. The next Start begins from the beginning. | « {job} » s’arrête maintenant. La progression{progress} sera perdue. Au prochain lancement, la tâche reprendra depuis le début. |
| 1562 | Start over discards the paused progress and goes over the whole scope again. | « Recommencer » supprime la progression en pause et reprend toute la tâche depuis le début. |
| 1563 | Both pictures must be visible before replacing a cover. Preview again. | Les deux images doivent être visibles pour remplacer la pochette. Rouvrez l’aperçu. |
| 1564 | Pick at least one cover to continue | Choisissez au moins une pochette pour continuer |
| 1565 | Use Keep to preserve the exact value already in a file. | Sélectionnez « Conserver » pour laisser la valeur du fichier exactement telle quelle. |
| 1566 | Approving writes nothing. | L’approbation seule ne modifie aucun fichier. |
| 1700 | Filename notes | Notes sur les noms de fichiers |
| 1701 | Close | Fermer |
| 1702 | Show all {count} notes | Afficher les {count} notes |
| 3745 | Another user or app may be running it. You can only watch. | Un autre utilisateur ou une autre application l’utilise peut-être. Vous pouvez seulement suivre son état. |
| 3746 | After an update, close this icon and open it again. | Après une mise à jour, fermez cette icône et rouvrez-la. |
| 3747 | If the server still runs the earlier version, restart it. | Si le serveur utilise encore l’ancienne version, redémarrez-le. |
| 3748 | Check interrupted work in BeatNeat | Vérifiez les tâches interrompues dans BeatNeat |
| 3749 | Can't reach the server | Serveur inaccessible |
| 3750 | The server stopped unexpectedly | Le serveur s’est arrêté de façon inattendue |
| 3751 | Use Task Scheduler to make changes | Utilisez le Planificateur de tâches pour les modifications |
| 3752 | Start it again from the terminal | Relancez-le depuis le terminal |
| 3761 | Another program has this address. | Un autre programme utilise cette adresse. |
| 3762 | Only status is available. | Seul l’état est disponible. |
| 3763 | Check the server before continuing. | Vérifiez le serveur avant de continuer. |
| 3764 | Open BeatNeat to check the recovery details. | Ouvrez BeatNeat pour vérifier les détails de récupération. |
| 3765 | The server is waiting for an update. | Le serveur attend une mise à jour. |
| 3766 | It may change your library. | Il peut modifier votre bibliothèque. |
| 3767 | Getting low | Espace limité |
| 3768 | Check disk space in Health | Vérifiez le disque dans État |
| 3790 | BeatNeat could not verify the local server. | BeatNeat n’a pas pu vérifier le serveur local. |
| 3791 | Choose Check now to retry. After an update, reopen this icon and check that both versions match. | Choisissez Contrôler maintenant pour réessayer. Après une mise à jour, rouvrez cette icône et vérifiez que les versions correspondent. |
| 3792 | The server stopped unexpectedly | Le serveur s’est arrêté de façon inattendue |
| 3793 | The last server process has exited. | Le dernier processus du serveur s’est terminé. |
| 3794 | Choose Start in BeatNeat status, then check again. | Choisissez Démarrer dans État de BeatNeat et vérifiez à nouveau. |
| 3795 | Stopped. Choose Start in BeatNeat status to check it again. | Arrêté. Choisissez Démarrer dans État de BeatNeat pour revérifier. |
| 3796 | Starting. Check again when the server is ready. | Démarrage. Revérifiez quand le serveur sera prêt. |
| 3797 | Stopping safely. Check again after the next start. | Arrêt en toute sécurité. Revérifiez au prochain démarrage. |
| 3798 | Open backups and choose when to make a copy. | Ouvrez les sauvegardes et choisissez quand faire une copie. |
| 3799 | 1 · Home asks for a backup every {days} day.<br>2 · Home asks for a backup every {days} days.<br>1 000 000 · Home asks for a backup every {days} days. | 1 · L’accueil demande une sauvegarde tous les {days} jour.<br>2 · L’accueil demande une sauvegarde tous les {days} jours.<br>1 000 000 · L’accueil demande une sauvegarde tous les {days} jours. |
| 3800 | Disk space · Getting low | Espace disque bientôt insuffisant |
| 3801 | Choose Check now to try the saved folders. | Choisissez Contrôler maintenant pour tester les dossiers enregistrés. |
| 3802 | The server needs a restart. | Le serveur doit redémarrer. |
| 3803 | Open BeatNeat and follow the update instructions. | Ouvrez BeatNeat et suivez les instructions de mise à jour. |
| 3804 | Health details are unavailable | Détails d’état indisponibles |
| 3805 | The server answered without these checks. | Le serveur a répondu sans ces vérifications. |
| 3806 | Choose Check now to retry. If this continues, check that both versions match. | Choisissez Contrôler maintenant. Si le problème persiste, vérifiez que les versions correspondent. |
| 3807 | The built-in application key is invalid. BeatNeat ignores it. | La clé d’application intégrée est invalide. BeatNeat l’ignore. |
| 3808 | Use your own application key in Settings &gt; Identification and research &gt; Online sources. | Utilisez votre clé d’application dans Paramètres &gt; Identification et recherche &gt; Sources en ligne. |
| 3809 | Did not answer · {age} | Pas de réponse · {age} |
| 3810 | Check Plex in BeatNeat. This icon only watches it. | Vérifiez Plex dans BeatNeat. Cette icône ne fait que le surveiller. |
| 3811 | Allow time for search to start, then choose Check now. | Attendez le début de la recherche et choisissez Contrôler maintenant. |
| 3812 | {count} of {total} checks need you. | {count} vérifications sur {total} nécessitent votre attention. |
| 3813 | 1 check needs you. | 1 vérification nécessite votre attention. |
| 3816 | Could not open the folder. | Impossible d’ouvrir le dossier. |
| 3817 | The diagnostics folder is unavailable. Choose Refresh to retry. | Dossier de diagnostic indisponible. Choisissez Actualiser pour réessayer. |
| 3818 |  Some entries could not be read. |  Certaines entrées sont illisibles. |
| 3879 | start {action} again here once this window writes | relancez {action} ici dès que cette fenêtre écrit |
| 3880 | only your last click continues once this window writes: {action} | seul le dernier clic reprend dès que cette fenêtre écrit : {action} |
| 3881 | Not started · the window you clicked in has closed; open it and {action} again | Non démarré · La fenêtre du clic est fermée. Rouvrez-la et recommencez : {action}. |
| 3882 | This window writes now · {action} again here | Cette fenêtre écrit maintenant · Recommencez ici : {action} |
| 3883 | Not started · the window you clicked {button} in has closed; open it and click {again} again | Non démarré · La fenêtre où vous avez cliqué sur {button} est fermée. Rouvrez-la et cliquez sur {again}. |
| 3884 | startup recovery is running; try again in a moment. | récupération au démarrage en cours. Réessayez dans un instant. |
| 3885 | this window is handing writing to the server; {verb} again in a moment. | cette fenêtre transfère l’écriture au serveur. Réessayez dans un instant : {verb}. |
| 3886 | startup recovery is running | récupération au démarrage en cours |
| 3887 | read-only (startup recovery failed) | lecture seule (échec de récupération) |
| 3888 | An interrupted change could not be closed | Impossible de terminer une modification interrompue |
| 3889 | Some files didn't follow their album | Certains fichiers n’ont pas suivi leur album |
| 3890 | The database writer changed. Review the action again. | Le programme qui écrit dans la base a changé. Revérifiez l’action. |
| 3891 | This window writes the library database. The background server on this computer runs read-only beside it. | Cette fenêtre écrit dans la base de la bibliothèque. Le serveur local en arrière-plan est en lecture seule. |
| 3892 | This window writes the library database. No read-only background server answers on this computer, so there is nothing to hand writing to. | Cette fenêtre écrit dans la base de la bibliothèque. Aucun serveur local en lecture seule ne répond pour prendre la main. |
| 3893 | This window checks for interrupted work before it writes. | Cette fenêtre vérifie les tâches interrompues avant d’écrire. |
| 3894 | This window is read-only: its check for interrupted work failed. | Cette fenêtre est en lecture seule : échec de la vérification des tâches interrompues. |
| 3895 | Take over writing · still cancelling the server's drain; try again once the server has answered | Prise en main · annulation de l’arrêt en cours. Réessayez après la réponse du serveur |
| 3896 | Still read-only · take over writing failed | Toujours en lecture seule · échec de la prise en main |
| 3897 | Drain not cancelled · cancelling the drain failed | Arrêt non annulé · échec de l’annulation |
| 3918 | Take over writing is not available | Prise en main de l’écriture indisponible |
| 3932 | Something is still running here | Une tâche est encore en cours ici |
| 3954 | Who writes | Qui écrit |
| 3955 | Estimating time left | Estimation du temps restant |
| 3956 | {left} left | Reste {left} |
