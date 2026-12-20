**Le volet des indices** s’ouvre à droite avec `E`, **Indices** ou **Voir tous les indices**
(au bas de la rubrique Pourquoi cette proposition ?) et se ferme avec `E` ou **Fermer**. Sous
son titre figurent les versions du moteur et des règles à l’origine de la proposition
(« Versions : Vérification de l’album d’origine, version 18 · Ensemble de règles, version 1 »).
Le volet contient **Correspondance** (parution, édition, fournisseur, source, pourcentage
et jauge de fiabilité identiques à ceux de la liste de vérification), **Informations** (indices favorables
et contradictoires), **Pochettes** (liens des fournisseurs, recherche d’images, galerie de
pochettes et actions associées) et **Enregistrer une décision pour ce morceau** (décisions de
vérification). La commande **Relancer la recherche** se trouve en haut. Le volet est fermé par
défaut pour laisser toute la largeur à la proposition. Pour le garder ouvert, cochez **Toujours
afficher les indices** dans le volet ou choisissez Always show evidence (Toujours afficher les
indices) dans **Paramètres > Identification et recherche > Vérification > Review evidence (Indices de vérification)**, `review_evidence_drawer`.

<a id="review-keys"></a>

**Raccourcis de Vérification.** Les trois décisions utilisent les touches indiquées sur leurs
boutons, `A`, `K` et `S`.

| Touche | Fonction |
|---|---|
| `A` | Approuver la proposition. Rien n’est écrit. |
| `K` | Garder tel quel. Les tags restent inchangés et le morceau attend sous **Conservées**. |
| `S` | Passer. La proposition attend sous **Passées** et la prochaine proposition qui demande une décision est sélectionnée. |
| `P` | Revenir à la proposition précédente. |
| `J` | Passer à la proposition suivante. |
| `U` | Annuler la décision. Une approbation qui n’a pas encore donné lieu à une écriture repasse en attente. |
| `E` | Ouvrir ou fermer le volet des indices. |
| `C` | Corriger les valeurs (**Modifier les valeurs proposées…**). |
| `/` | Rechercher dans la liste des propositions. |
| `Ctrl+Enter` | Appliquer les modifications approuvées. Par défaut, la fenêtre de confirmation s’ouvre. |

- **The K key in Review (La touche K dans Vérification)** (`review_k_key`, dans **Paramètres >
  Identification et recherche > Vérification**) vous
  permet de réaffecter `K` au retour à la proposition précédente, comme avant la version 0.8.58.
  **Garder tel quel** n’a alors plus de raccourci, mais reste disponible via son bouton, la barre
  des actions groupées et le menu contextuel.
- Les touches fonctionnent uniquement lorsque l’espace Vérification est affiché et jamais pendant la
  saisie dans un champ de texte.
- L’infobulle de chaque bouton indique sa touche (« Approuver (A) », « Passer (S) »).
  La rubrique Vérification de l’aide (`?`) répertorie toutes les touches par tâche (parcourir
  les propositions, décider, examiner de plus près et écrire). À la première ouverture de
  Vérification après la mise à jour, la barre d’activité affiche une seule fois « Appuyez sur ?
  pour voir les raccourcis clavier ».
- Si l’application immédiate est activée, `Ctrl+Enter` peut écrire les modifications approuvées sans vous redemander votre accord.
