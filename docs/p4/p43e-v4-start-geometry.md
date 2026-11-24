# P4.3e — Diagnostic géométrique des erreurs de fréquence au début de V4

## Question scientifique

L'évaluation humaine P4.3d a relevé des défauts V4 sur **15/20**
contrôles positifs appariés, dont **12/20** avec le drapeau indépendant
`freq_start`. Nous voulons mesurer, sans refaire de détection, si ces
erreurs semblent concentrées au début, si elles peuvent s'expliquer par
une absence de recouvrement temporel, ou si les trajectoires suivent
des bandes de fréquence dont le rapport est *compatible* avec 2:1.

Les 20 contrôles proviennent de **5 WAV de calibration**. Leur sélection
est conditionnée par l'appariement V4–référence manuelle ; il ne s'agit
ni d'un corpus indépendant, ni d'une mesure du taux général d'échec.

## Entrées et preuves

Le script `scripts/p43e_v4_start_geometry.py` accepte **seulement**
`p43b-positive-paired-review-45084468299`, contrôlé par
`scripts/p43d_v4_review_report.py` : manifest immuable et empreintes,
20 identités `p42g_055` à `p42g_074`, 5 WAV de calibration, décision
humaine dernière révision avec statut V4 explicite, appariement manuel +
V4 par IDs exacts, statut V4 `draft` et marqueurs de trajectoire
réservée à la revue.

Les trajectoires sont lues dans les **JSON d'export figés** de P4.3b,
jamais dans les fichiers de travail que l'interface aurait pu modifier.
Leurs SHA-256 doivent correspondre au manifeste. Les WAV copiés sont
seulement hachés pour confirmer l'intégrité : **pas de lecture audio**.

## Mesures descriptives

Pour chacun des 20 couples, on mesure :
- départ et fin V4 **moins** départ/fin manuels, en millisecondes ;
- recouvrement de temps réel et fraction de durée manuelle observable ;
- décalage fréquentiel **signé** (V4 − manuel) sur les fractions
  0–24 %, 36–64 %, 76–100 % de la **durée de la référence manuelle** ;
- tailles des échantillons interpolés, qui deviennent nulles si V4 ne
  recouvre pas la zone ; **aucune extrapolation** n'est réalisée ;
- rapport fréquentiel médian V4/manuelle dans la zone de début ;
- indice de ratio proche de **1/2** ou **2** (tolérance relative 10 %) ;
- indice de décalage concentré au début : |démarrage| ≥ |milieu|+3 kHz
  lorsqu'au moins trois points sont effectivement comparables ;
- plus grand saut de fréquence adjacent, indicateur géométrique brut
  dépendant de l'échantillonnage, **pas** une preuve de changement de crête.

Ces indices ne sont **pas des diagnostics causaux**. En particulier un
rapport de 1/2 n'établit pas que la référence manuelle est une harmonique
ni que le V4 détecte la fondamentale : la preuve exige inspection du
spectrogramme et de l'énergie des crêtes. La case humaine `on_noise`
n'est pas inférée automatiquement à partir des courbes.

## Sorties

Un dossier `p43e-v4-start-geometry-<RUN_ID>` neuf, hors du projet,
sur le PC du runner :
- `paired_geometry.csv` : une ligne par paire, y compris les identifiants
  et mesures géométriques détaillées ;
- `summary.json` : effectifs et limites, groupement WAV anonymisé ;
- `summary.md` : rapport descriptif de lecture locale.

Les logs GitHub exposent **uniquement des comptages** ; les commentaires
humains, les noms de WAV et les différences spectrales par chirp
restent locaux. Ne pas traiter ce rapport comme un benchmark indépendant
ou une autorisation de changer V4.

Une première exécution doit être un **contrôle de cohérence** des
différences géométriques. La phase suivante peut analyser les preuves
acoustiques du WAV, sans promouvoir les résultats avant tests étendus
de calibration et vérification des `no_chirp`.

## Exécution

Ajouter un **nouveau** JSON à
`control/p43e-v4-start-geometry-requests/` sur `main` :

```json
{"schema_version":1,"mode":"p43e-readonly-start-geometry"}
```

Le workflow utilise un nouveau dossier, refuse les chemins sortant du
projet et garantit `production_merge_authorized=false`,
`detector_v4_changed=false`, `p3_independent_test_opened=false`.
