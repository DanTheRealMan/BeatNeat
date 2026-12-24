## Fichiers endommagés lors de l’application des modifications

Le réglage **Paramètres > Sauvegarde et récupération > Writes (Écritures) > When an approved file is damaged (Si un fichier approuvé est endommagé)**
détermine ce que fait la commande Appliquer si le contrôle d’intégrité a révélé des dommages sur un
fichier approuvé. Il vaut pour toutes les écritures lancées depuis Vérification, qu’il s’agisse d’un
seul morceau, d’une application par lot, du lot de la barre d’application ou du mode Album. Il vaut
aussi pour la commande Appliquer transmise au serveur d’automatisation quand la fenêtre est en
lecture seule ou lancée par l’API HTTP, via MCP ou en ligne de commande.

| Choix | Effet de la commande Appliquer |
|---|---|
| **Repair it first, then apply · Recommended (Réparer d’abord le fichier, puis appliquer · Recommandé)** (par défaut) | Si les outils de BeatNeat peuvent corriger tous les problèmes détectés, l’aperçu présente chaque réparation comme une étape distincte avant la modification des tags. Une seule confirmation vaut pour l’ensemble. BeatNeat répare le fichier, le contrôle à nouveau et n’écrit les tags que si le contrôle est concluant. |
| **Skip it (Ignorer le fichier)** | BeatNeat écarte chaque fichier endommagé et en indique la raison. Il écrit les autres fichiers comme d’habitude. |

Voici ce que corrige chaque réparation.

| Résultat du contrôle | Réparation | Ce qui change |
|---|---|---|
| La dernière trame MP3 est tronquée | **Réparer les dernières trames** | Seule la dernière trame, incomplète, est retirée (au plus 26 ms environ, qu’aucun lecteur ne peut décoder). Toutes les trames complètes et tous les tags sont conservés. |
| L’en-tête d’un MP3 indique une durée de lecture erronée | **Repair duration header (Réparer l’en-tête de durée)** | L’en-tête est corrigé. Toutes les trames audio sont conservées et BeatNeat vérifie que l’audio décodé est identique. |
| Des trames ou des blocs de métadonnées d’un fichier FLAC échouent aux contrôles | **FLAC repair (Réparation FLAC)** | BeatNeat corrige la chaîne de métadonnées ou réencode l’audio avec les mêmes échantillons. La commande Appliquer n’effectue cette réparation que si aucun échantillon n’est perdu et que l’audio correspond à la somme de contrôle enregistrée dans le fichier. |
| La taille du conteneur MP4 tient encore compte d’une piste vidéo supprimée (simple remarque, sans dommage pour le fichier). Tous les échantillons audio sont présents, mais le module d’écriture MP4 refuse le fichier. | **MP4 container repair (Réparation du conteneur MP4)** | Seul le champ de taille est corrigé. Tous les échantillons, tags et pochettes sont conservés et BeatNeat vérifie que l’audio décodé est identique. |

**BeatNeat revérifie les résultats des anciens contrôles.** Si le résultat enregistré pour un fichier
provient d’un ancien contrôle d’intégrité dont les critères ont changé, la commande Appliquer
commence par contrôler à nouveau le fichier en lecture seule. C’est le résultat actuel qui compte.

- Si BeatNeat ne peut pas revérifier un fichier (il a changé depuis l’analyse ou son support de
  stockage ne répond pas), il l’écarte avant toute réparation avec la mention **Check again first (Vérifier à nouveau d’abord)**,
  quel que soit le réglage. Il écrit les autres fichiers comme d’habitude. Utilisez
  [Revérifier les fichiers](tools.md#check-files-again), puis relancez l’application des modifications.
- Après votre confirmation, BeatNeat vérifie une dernière fois le résultat. S’il a changé entre-temps,
  BeatNeat ne répare pas le fichier et n’y écrit rien. Le motif indiqué vous invite à revérifier le
  fichier ou à demander un nouvel aperçu.

**Un fichier audio MPEG Layer II portant l’extension .mp3** n’est pas endommagé. Cependant, si
l’extension est .mp3, BeatNeat n’écrit les tags que si l’audio est au format MP3. Le réglage
**Paramètres > Sauvegarde et récupération > Writes (Écritures) > When an approved file is MPEG Layer II under .mp3 (Si un fichier approuvé au format MPEG Layer II porte l’extension .mp3)**
détermine ce que fait la commande Appliquer dans ce cas.

| Choix | Effet de la commande Appliquer |
|---|---|
| **Leave it out and name the conversion · Recommended (Écarter le fichier et indiquer la conversion nécessaire · Recommandé)** (par défaut) | BeatNeat écarte le fichier et en indique la raison. Convertissez-le vous-même avec l’outil de conversion MPEG Layer II (`library.mp2_in_mp3.preview`, puis `.execute`), puis relancez l’application des modifications. |
| **Convert it first, then apply (Convertir d’abord le fichier, puis appliquer)** | Avant la modification des tags, l’aperçu affiche une ligne **Convert first (lossy) (Convertir d’abord, avec perte)**, par exemple *MPEG Layer II 160 kbps to MP3 320 kbps CBR (de MPEG Layer II à 160 kbit/s vers MP3 à débit constant de 320 kbit/s)*. Après confirmation, BeatNeat convertit le fichier (il copie les tags et la pochette et conserve l’original dans l’espace de récupération géré), le contrôle à nouveau et écrit ses tags. |

- Pour que BeatNeat convertisse le fichier avant d’appliquer les modifications, il faut que
  **MPEG Layer II under .mp3 (MPEG Layer II avec l’extension .mp3)** soit réglé sur **Convert to a real MP3 · Recommended (Convertir en véritable MP3 · Recommandé)**,
  que ffmpeg dispose de l’encodeur MP3 (libmp3lame) et qu’un dossier de sauvegarde soit défini.
  Sinon, BeatNeat écarte le fichier et en indique la raison.
- La conversion réencode l’audio avec perte. Elle n’est donc jamais proposée par défaut.
- Avec le réglage par défaut **Sauvegarde complète du fichier · Recommandé**, vous pouvez annuler la modification des tags seule ou avec la conversion. Si vous ne pouvez pas annuler la modification des tags effectuée après la conversion, vous ne pouvez pas non plus annuler la conversion.
- La commande Appliquer ne renomme jamais le fichier en .mp2. Si la conversion échoue, le fichier
  reste tel quel.
