**Un seul morceau.**

1. Approuvez la proposition et choisissez **Appliquer**.
2. Avant les modifications des tags, la fenêtre de confirmation affiche une ligne **Repair first (Réparer d’abord)**,
   par exemple *Repair: trim 1 truncated final frame (412 bytes) (Réparation – retirer la dernière trame tronquée, soit 412 octets)*.
   Cette fenêtre s’ouvre toujours en cas de réparation, même si le réglage **Apply confirmation (Confirmation de l’application)**
   prévoit d’appliquer immédiatement les modifications.
3. Après confirmation, la réparation fait l’objet d’une transaction distincte et vérifiée, avec
   sauvegarde, relecture et possibilité d’annulation dans Activité. BeatNeat contrôle à nouveau le
   fichier et n’écrit ses tags que si le contrôle est concluant.

**Fichiers ignorés.** Dans les cas suivants, BeatNeat ignore le fichier, en indique la raison et
le laisse intact.

- Aucune réparation ne peut corriger ce type de dommage, par exemple si le téléchargement
  d’un MP4 s’est interrompu avant la fin.
- Vous avez choisi **Skip it (Ignorer le fichier)**.
- Une condition nécessaire à la réparation n’est pas remplie. Il manque un dossier de sauvegarde
  ou de l’espace dans les limites fixées pour la récupération. Il peut aussi manquer ffmpeg,
  nécessaire pour réparer l’en-tête de durée, un fichier FLAC ou un conteneur MP4.
- La réparation du fichier FLAC entraînerait la perte des échantillons que le décodeur écarte déjà
  (si vous acceptez cette perte, lancez vous-même la réparation depuis Outils).
- L’audio d’un fichier FLAC à réencoder ne correspond pas à la somme de contrôle qu’il contient, ou le
  fichier n’en a pas : une partie de l’audio est peut-être déjà endommagée. Écoutez-le d’abord, puis
  lancez vous-même la réparation depuis les Outils.
- La réparation échoue ou le contrôle qui suit détecte encore des dommages. BeatNeat commence par
  annuler toutes les réparations effectuées sur ce fichier.

**Lots.** Dans un lot, BeatNeat répare un fichier à la fois avant d’écrire les tags, sans quitter
l’opération en cours. Vous pouvez suivre la progression et utiliser **Mettre en pause**,
**Reprendre** et **Annuler…**.

- **Mettre en pause** suspend le traitement avant le fichier suivant.
- **Reprendre** poursuit le traitement des fichiers que vous avez confirmés. Cette commande ne
  confirme jamais rien de plus.
- **Annuler…** demande d’abord confirmation, puis arrête les réparations avant le fichier suivant.
  Aucun tag n’est écrit. Si une réparation était en cours, BeatNeat rétablit le fichier concerné.
  Les fichiers réparés auparavant le restent. Vous pouvez annuler chaque réparation dans Activité.
  Choisissez de nouveau Appliquer pour obtenir un nouvel aperçu.
- Si la réparation d’un fichier échoue, BeatNeat l’écarte, en indique la raison et écrit les autres
  fichiers.
- Le mode Album exige tous les morceaux. Le refus d’une seule réparation arrête donc le
  traitement de l’album et entraîne l’annulation de toutes les réparations. Le mode Album signale
  les morceaux que la commande Appliquer ignorerait pour que vous les examiniez individuellement
  dans Vérification.

**Annulation.** La page Activité répertorie séparément la modification des tags et chaque réparation. Avec le réglage par défaut **Sauvegarde complète du fichier · Recommandé**, vous pouvez annuler uniquement la modification des tags ou choisir **Annuler la modification et la réparation…** pour annuler d’abord la modification des tags, puis chaque réparation, de la plus récente à la plus ancienne. Quelle que soit la stratégie de sauvegarde, BeatNeat conserve ce dont il a besoin pour annuler la réparation. Si vous ne pouvez pas annuler une modification ultérieure du même morceau, vous ne pouvez pas non plus annuler la réparation.

Le mode automatique conserve ses propres réglages, **Truncated final MP3 frame (Dernière trame MP3 tronquée)**
et **Wrong duration header (En-tête de durée erroné)**. Il ne lance jamais la réparation FLAC.
La commande Tout approuver et l’approbation de plusieurs lignes laissent toujours de côté les
fichiers sources endommagés pour que vous décidiez au cas par cas.
