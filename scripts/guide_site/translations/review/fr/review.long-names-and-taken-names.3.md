Pendant l’application des modifications, la ligne de progression à côté de la barre Appliquer
et l’espace Activité indiquent l’étape en cours. Une fois l’étape terminée, son résultat
apparaît au bas du volet de décision.

Pendant la recherche, la ligne de progression de Vérification indique les dossiers vérifiés,
le pourcentage d’avancement et le temps restant. Elle propose **Pause (Mettre en pause)**
et **Cancel… (Annuler…)**.

- **Pause (Mettre en pause)** conserve la liste des dossiers vérifiés. **Continue (Reprendre)**
  reprend la recherche là où elle s’est arrêtée.
- **Cancel… (Annuler…)** vous demande confirmation avant de mettre fin à l’opération.
  Rien n’est écrit et l’approbation est conservée.

Les réglages **Use the playlist index (Utiliser l’index des listes de lecture)** et
**List every folder again after (Relire le contenu de chaque dossier après)** se trouvent à
côté du réglage des listes de lecture. **Network share: files read at once (Partage réseau, nombre de fichiers lus simultanément)**
détermine le nombre de dossiers vérifiés en parallèle.

**Recherche de nouvelles listes de lecture.** Le réglage voisin **Check for new playlists (Rechercher de nouvelles listes de lecture)**
détermine quand BeatNeat vérifie tous les dossiers de la bibliothèque.

- **In the background (En arrière-plan)**, le réglage par défaut, lance la vérification à
  la fin du démarrage, après chaque analyse terminée et toutes les 6 heures lorsqu’aucune
  autre tâche n’est en cours.
- **Before each Apply (Avant chaque application)** vérifie d’abord tous les dossiers à
  chaque application de modifications.
- **Once when BeatNeat opens (Une fois à l’ouverture de BeatNeat)** lance une vérification
  après le démarrage et une après chaque analyse terminée.
- **Only after scans and when asked (Uniquement après les analyses et sur demande)** lance
  une vérification après chaque analyse terminée et lorsque vous sélectionnez
  **Check for new playlists now (Rechercher de nouvelles listes de lecture maintenant)**.

Sauf avec **Before each Apply (Avant chaque application)**, la commande Appliquer ne vérifie
que les dossiers des morceaux à déplacer. Pour chaque morceau, elle vérifie son dossier et
tous les dossiers parents jusqu’au dossier de la bibliothèque. Pour le reste, elle utilise
la dernière vérification complète. L’aperçu indique de quand elle date (« Dernière vérification
des listes de lecture il y a 2 h »). Une liste que BeatNeat a lui-même modifiée depuis est relue,
où qu’elle se trouve.

- Si la dernière vérification remonte à plus de 24 heures ou qu’il n’y en a jamais eu,
  la commande Appliquer vérifie d’abord tous les dossiers.
- Si une vérification antérieure existe, la ligne de progression de Vérification propose
  alors **Skip (Passer)** (« utiliser les listes de lecture connues à 14:05 »). Activité consigne
  ce choix sur la ligne de l’opération.
- Les commandes de tâche de Bibliothèque proposent **Mettre en pause** et **Annuler…** pour
  la vérification en arrière-plan. Celle-ci s’interrompt lorsqu’une application de
  modifications ou une autre tâche est en cours, puis redémarre plus tard.
- La vérification en arrière-plan lit l’heure de modification de chaque dossier dans la
  liste du contenu de son dossier parent. Sur un partage réseau, cette méthode est environ
  quatre fois plus rapide. Si une modification n’apparaît pas encore dans la liste, elle
  sera détectée lors d’une vérification ultérieure, au plus tard à la prochaine lecture
  complète de tous les dossiers (hebdomadaire par défaut). La commande Appliquer interroge
  toujours directement les dossiers des morceaux à déplacer.
