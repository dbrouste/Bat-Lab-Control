# Campagne autonome 5 puis 10 cycles

Ce workflow de campagne est **distinct** du run individuel d'entretien. Il
n'élargit jamais la limite de 5 cycles appliquée par `run-autonomous.py`.

## Principe

- Phase `trial-5` : jusqu'à 5 correctifs autonomes, sur des clones frais
  de `develop`, avec tests complets, revue indépendante et fusion par PR.
- Passage à la phase suivante **seulement** si les 5 cycles ont chacun
  abouti à une fusion valide : `status=max_cycles_reached`,
  `merged_cycles=5`, `rejected_cycles=0`, 5 PR référencées.
- Phase `extend-1` : 5 autres cycles sous les mêmes barrières.
- Phase `extend-2` : les 5 derniers cycles, uniquement si les cinq
  précédents ont eux aussi été fusionnés.
- Bilan : 5 cycles initiaux, puis **10 cycles supplémentaires** (en deux
  lots de cinq). Le budget maximum de la campagne est donc 15 cycles,
  **jamais 10 simultanés**.

Une proposition rejetée, un arrêt pour absence d'idée sûre, un défaut de
baseline ou un échec de workflow **bloque la promotion au lot suivant**.

## Quarantaine des propositions incompatibles

Après la campagne du 20 novembre, trois tentatives d'écriture atomique de
`campaign_summary.json` ont échoué sur le test existant
`tests/test_autonomy_report_iterables.py` avec `KeyError`.
Cette famille précise de modifications par fichier temporaire / remplacement
atomique est maintenant bloquée au planificateur, y compris les formulations
« atomic », « atomically », « temporary file » et « tempfile ».
L'écriture HTML atomique demeure également en quarantaine.
Le classificateur examine à la fois **l'objectif** et sa **justification** :
une demande `Preserve existing campaign_summary.json on write failure`
est aussi bloquée si la justification propose un fichier temporaire et un
remplacement atomique. Les correctifs indépendants portant sur l'ordre de
validation des lignes CSV restent autorisés.

Un filtre conservateur de mots-clés normalisés évite de reproposer durant
une même campagne une correction déjà rejetée sous un autre ordre de mots.
Les corrections indépendantes (validation CSV, décalage d'écriture du résumé
après le CSV, affichage HTML, etc.) restent permises. Aucune assertion
des tests existants n'est supprimée, ignorée ou assouplie.

La campagne conserve ses garde-fous stricts : pour passer à un autre lot,
elle doit obtenir 5/5 fusions valides. Si la recherche ne produit plus
d'améliorations sûres, le contrôleur s'arrête plutôt que d'inventer
une modification pour atteindre le quota.
Aucun contrôle scientifique ou de sécurité n'est assoupli pour atteindre
le nombre demandé.

## Déclenchement unique et vérifiable

Le workflow `autonomy-campaign.yml` (plafond global de 420 minutes,
chaque lot restant limité à 120 minutes) est lancé soit manuellement
(`workflow_dispatch` avec `staged=true`), soit par l'ajout d'un nouveau
fichier JSON sous `control/campaign-requests/` sur la branche `main`
du dépôt privé. La seconde voie active la campagne `trial-5`,
`extend-1`, `extend-2` de façon conditionnelle.

Les runs ordinaires gardent leur propre workflow, toujours limité à
5 cycles après modification de `control/autonomy-policy.json`.

## Vérifications périodiques

Pendant chaque lot, `scripts/run-campaign.ps1` vérifie toutes les 15
secondes si le sous-processus est terminé, et publie une ligne
`AUTONOMY_30MIN_CHECK` toutes les 30 minutes lorsqu'il fonctionne
toujours. À la fin de chaque lot, le script contrôle les résultats
structurés, les nombres de fusions et rejets, et inscrit le bilan dans
GitHub Actions Job Summary. Les logs complets du lot restent dans
`RUNNER_TEMP` sur le PC et ne sont pas envoyés comme artefacts GitHub.

**Ce sont des contrôles exécutés par le workflow sur le runner**, pas une
promesse de surveillance permanente par une conversation ChatGPT.
Lorsqu'un lot est refusé, le workflow s'arrête en échec avec la cause ;
il n'enchaîne pas aveuglément les campagnes en boucle.

## Arrêt de sécurité

Mettre `"enabled": false` dans `control/autonomy-policy.json`
pour interdire les nouveaux lots, puis annuler le run déjà en cours
dans l'onglet Actions si nécessaire. Chaque lot lit la politique
de la version de Bat-Lab-Control qui a déclenché son run : une
modification de la politique après le démarrage ne stoppe **pas**
automatiquement le lot en cours. L'annulation GitHub reste le coupe-circuit
immédiat.

**Limite scientifique :** ce workflow ne valide que les petits correctifs
techniques permis par l'allowlist actuelle. Les modifications du détecteur,
des annotations, du corpus et des métriques scientifiques restent exclues.
