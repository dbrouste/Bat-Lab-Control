# Feuille de route opérationnelle

Cette page donne l’état des travaux du dépôt. Les issues conservent les décisions et les autorisations, les PR les changements, et Actions les vérifications. Les protocoles et les journaux des contrôleurs restent les références pour leur exécution.

## Point de reprise

État relevé le **30 novembre 2026** sur GitHub, à partir de `main` au commit [`2eb25b6`](https://github.com/dbrouste/Bat-Lab-Control/commit/2eb25b6495f3f596dcfb09072d805a5de9f726c2).

- **Tâche active** — FT-D01-REPRISE. Le développement de FT-D01 est bloqué. L’issue [Analyser #25](https://github.com/dbrouste/Bat-Acoustic-Analyser/issues/25) fixe sa priorité parmi les diagnostics P5.2.
- **Changements en cours** — Le contrôleur FT-D01 et son correctif d’inventaire hôte sont fusionnés. Une première génération a été signalée. Aucune PR FT-D01 n’a été trouvée dans la liste des PR ouvertes du dépôt cible. [Démarrage signalé dans #25](https://github.com/dbrouste/Bat-Acoustic-Analyser/issues/25#issuecomment-7264572776)
- **Vérifications réalisées** — Les [runs 46323593582](https://github.com/dbrouste/Bat-Lab-Control/actions/runs/46323593582) et [46353470210](https://github.com/dbrouste/Bat-Lab-Control/actions/runs/46353470210) se terminent avec le statut GitHub Actions `success` et affichent tous deux `FT-D01: BLOCKED_HUMAN`. Le dernier journal indique 86 tests, dont 15 ignorés.
- **Blocage** — La cause terminale et le stade exact de l’arrêt restent à confirmer dans l’état persistant. Le dernier commentaire de #25 précède l’arrêt.
- **Prochaine action** — Depuis l’environnement autorisé, lire la dernière entrée du journal de FT-D01 dans la base partagée `development.sqlite3`. Relever le stade, le motif et toute intention de publication, puis consigner le diagnostic dans le fil existant avant toute reprise. [Procédure de réconciliation](p5-ft-d01-controller.md#retry-and-reconciliation)

À chaque interruption ou changement de statut, remplace ce point de reprise avec l’identifiant actif, les changements en cours, les contrôles effectués, les blocages et la prochaine action concrète. Pour un run automatisé, appuie-toi sur l’état persistant du contrôleur, les logs et le fil GitHub existant.

## Tâches

Un résultat **vérifié** renvoie à une preuve consultable. Un résultat **à confirmer** indique le contrôle restant. Mets la ligne à jour avant de démarrer une autre tâche. L’ordre des lignes suit les dépendances de chaque chantier. La priorité entre les chantiers reste à confirmer.

| Identifiant | Objectif | Statut | Dépendances | Critère de fin | Résultat | Vérifications |
| --- | --- | --- | --- | --- | --- | --- |
| FT-D01-CTRL | Livrer la voie autonome et corriger les blocages techniques du contrôleur. | Terminé | Autorisation #130, quota et verrou partagés | Contrôleur et correctifs validés par tests, revue et contrôles requis, puis fusionnés. | **Vérifié** — voie livrée, diagnostic HTTP et contrôle hôte corrigés. | [#130](https://github.com/dbrouste/Bat-Lab-Control/issues/130), [PR #131](https://github.com/dbrouste/Bat-Lab-Control/pull/131), [PR #133](https://github.com/dbrouste/Bat-Lab-Control/pull/133), [PR #134 et preuves](https://github.com/dbrouste/Bat-Lab-Control/issues/130#issuecomment-7264455259) |
| FT-D01-REPRISE | Identifier la cause terminale et établir la reprise possible de FT-D01. | Bloqué | FT-D01-CTRL, accès autorisé au journal partagé | Stade, motif, tentative et éventuelle écriture distante réconciliés et consignés dans le fil existant. | **À confirmer** — état `BLOCKED_HUMAN` observé. | [Dernier run](https://github.com/dbrouste/Bat-Lab-Control/actions/runs/46353470210), [procédure](p5-ft-d01-controller.md#retry-and-reconciliation) |
| FT-D01-TEST | Obtenir un candidat validé pour l’affichage de la matrice exacte du tracker V4. | En attente | FT-D01-REPRISE, autorisations #130 et Analyser #25, admission selon les garde-fous existants | Matrice et axes comparés à l’oracle, comportement natif de l’interface et absence de mutation vérifiés sur synthétique, patch exact approuvé en revue. | **À confirmer** — première génération signalée, validation du candidat à établir. | [Analyser #25](https://github.com/dbrouste/Bat-Acoustic-Analyser/issues/25), [contrat FT-D01](p5-ft-d01-controller.md#scope-and-receipts) |
| FT-D01-PR | Livrer le patch validé dans l’analyseur. | En attente | FT-D01-TEST | PR distincte vers `develop`, CI DSP/UI vérifiée sur le commit exact, fusion selon la protection cible. | **À confirmer** — publication et intégration. | [Contrat de publication FT-D01](p5-ft-d01-controller.md#scope-and-receipts) |
| P4.5a | Mesurer la référence V4 figée sur le périmètre autorisé. | Terminé | Autorisation #112 et protocole borné | Run réel achevé et empreinte de résultat consignée. | **Vérifié** — résultat descriptif scellé, référencé par P4.5b. | [Run 46079218969](https://github.com/dbrouste/Bat-Lab-Control/actions/runs/46079218969), [protocole](p4/p45a-reference-benchmark.md), [référence P4.5b](p4/p45b-diagnostic.md) |
| P4.5b | Décrire les faux positifs V4 sur la calibration autorisée. | Terminé | P4.5a, autorisation #124 | Run unique terminé, agrégats vérifiés et reçu de fin confirmé. | **Vérifié** — diagnostic et contrôle du chemin sans rejeu. | [Run 46149867048](https://github.com/dbrouste/Bat-Lab-Control/actions/runs/46149867048), [clôture #124](https://github.com/dbrouste/Bat-Lab-Control/issues/124#issuecomment-7240309325) |
| P4.5c–d | Consigner la décision humaine sur la suite scientifique. | En attente d’une décision | P4.5b, nouvelle autorisation du propriétaire | Décision et périmètre établis dans le fil scientifique existant. | **À confirmer** — aucune autorisation d’exécution relevée. | [#124](https://github.com/dbrouste/Bat-Lab-Control/issues/124), [plan P4](https://github.com/dbrouste/Bat-Lab-Control/issues/35) |
| E02/E03 | Vérifier sur le runner la politique d’effort déjà intégrée. | À confirmer | PR #132, voie de validation autorisée | Compatibilité CLI/modèle documentée sur le runner. Si une mesure de consommation est faite, consigner son périmètre et ses résultats. | **Vérifié** — centralisation fusionnée et tests déterministes documentés. **À confirmer** — compatibilité en conditions réelles et économies de tokens. | [PR #132](https://github.com/dbrouste/Bat-Lab-Control/pull/132), [politique d’effort](codex-efficiency.md) |

## Besoins annexes et priorités à confirmer

- [#107](https://github.com/dbrouste/Bat-Lab-Control/issues/107) — le renouvellement de l’horloge hébergée a été [observé sur Actions](https://github.com/dbrouste/Bat-Lab-Control/issues/124#issuecomment-7240913880). La récurrence du cron natif et l’état des autres points de l’issue restent à confirmer.
- [#106](https://github.com/dbrouste/Bat-Lab-Control/issues/106) — Graphify reste une piste optionnelle. L’intégration effective et les économies réelles restent à confirmer.
- [#34](https://github.com/dbrouste/Bat-Lab-Control/issues/34) — nouvelles cohortes indépendantes. L’issue donne les critères scientifiques. La disponibilité des sessions admissibles et la priorité restent à confirmer.

## Publication sur GitHub

1. Mets à jour la ligne de la tâche et le point de reprise dans la PR du travail concerné ou dans une PR documentaire si seule la situation a changé. Depuis le README sur `main`, le lien **Consulter l’avancement et le point de reprise** mène à la feuille de route de référence. Pendant la revue, communique le lien de la PR pour rendre le nouvel état consultable à distance.
2. Utilise une branche et une PR à jour vers le `main` protégé de Bat-Lab-Control. La fusion suit les protections existantes, dont `controller-safety` et `workflow-security` sur GitHub Actions. Garde les revues prévues et les tests de PR sur les runners GitHub-hosted. [Règles du dépôt](../README.md) · [Protection et déploiement](p4/controller-completion.md)
3. Utilise les issues existantes pour les décisions, les blocages et les mises à jour des runs, en préservant le texte des autorisations épinglées par empreinte. Dans ce dépôt public, publie des preuves référencées et des agrégats autorisés. Garde les secrets, chemins privés, données brutes et résultats restreints dans leurs emplacements autorisés.
