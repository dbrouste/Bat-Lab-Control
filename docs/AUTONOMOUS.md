# Mode autonome — Bat-Lab-Control (V1)

Le contrôleur privé lance un **agent de maintenance limité** pour le dépôt public
`dbrouste/Bat-Chirp-Laboratory` sur **develop uniquement**. Il peut choisir
une correction simple, la développer avec Codex, ajouter un test inédit,
exécuter la suite pytest complète, demander une revue Codex indépendante,
créer une PR puis fusionner celle-ci automatiquement si toutes les barrières
sont franchies. Il reprend avec un checkout récent de develop.

**La V1 n'autorise PAS l'autofusion d'idées scientifiques** : pas de modification
du corpus, des annotations humaines, des benchmarks scientifiques, du score
géométrique ni de `main`. La branche scientifique du laboratoire utilise
encore son agent expérimental avec validation séparée de calibration.

## Préparation (une seule fois)

1. Le dépôt **privé** `Bat-Lab-Control` possède déjà un runner Windows
   self-hosted étiqueté `batlab`. Le compte de service doit avoir accès à
   `codex` (CLI + authentification), à `git` et au Python
   `BATLAB_REPO_PATH\.venv\Scripts\python.exe`.
2. Dans **Bat-Lab-Control → Settings → Secrets and variables → Actions**,
   conserver `BATLAB_REPO_PATH` comme chemin du clone du laboratoire.
3. Le secret existant `BATLAB_PUSH_TOKEN` doit être un fine-grained PAT
   restreint à **Bat-Chirp-Laboratory**, avec **Contents: Read and write**
   ET **Pull requests: Read and write**. Le premier pilote ne demandait
   que Contents; il faut donc vérifier/étendre les permissions du token.
   Ne jamais coller le PAT dans une conversation ou un log.
4. Recommandation sécurité : exécuter le runner sous un compte Windows
   distinct, sans accès aux WAV/JSON du corpus, aux autres projets, ni
   aux secrets personnels. `codex exec --sandbox workspace-write` n'est
   pas une barrière équivalente à une VM.

## Déclenchement

Dans **Actions → Bat Lab - autonomous maintenance → Run workflow**.
La planification tourne aussi à **06:00 et 18:00**, fuseau Nouméa
(UTC+11), sous réserve du décalage de GitHub Actions, tant que le runner
est disponible. Ce programme est modifiable dans `.github/workflows/autonomous.yml`.

Arrêt : mettre `control/autonomy-policy.json` à `"enabled": false`
sur **main** du dépôt privé. Cela arrête les futurs démarrages ; pour
arrêter une exécution déjà en cours, annuler le run dans GitHub Actions.
Aucune action n'est exécutée en arrière-plan par cette conversation.

## Barrières non négociables

- 5 cycles/run maximum (réglage provisoire : **1 cycle** pour la phase de validation),
  2 corrections après un premier essai, 120 min de budget interne ; les limites
  maximales restent codées dans le contrôleur.
- Checkout neuf de `develop` dans le répertoire temporaire du runner ;
  le clone local existant et les WAV/JSON originaux ne sont pas modifiés.
- Modifications de code permises : `laboratory/report.py` et les
  seuls helpers `connect_db` / `save_reports` de
  `laboratory/local_campaign.py`. Le reste de ce module est comparé par
  AST à la baseline (imports, constantes, score, protocole figés), plus **nouveaux** tests
  `tests/test_autonomy_*.py`. Modification/suppression d'un test existant
  refusée. Maximum 5 fichiers, 300 lignes ajoutées et 100 supprimées.
- Baseline pytest **verte** avant toute modification ; nouveau passage
  intégral après correction, revue Codex indépendante examinant explicitement
  les **nouveaux tests non suivis** (absents de `git diff`), vérification
  des empreintes avant/après tests et revue, refus si develop a changé.
  Un refus de revue conserve son motif et déclenche au plus deux corrections
  supplémentaires, chacune suivie de tous les contrôles ; jamais de fusion
  sans approbation indépendante.
- Codex et pytest ne reçoivent pas les variables `BATLAB_*`, les secrets
  de publication ou le contexte GitHub. Token de publication uniquement
  pour GitHub, après les tests et la revue.
- Fusion uniquement sous forme de PR vers `develop` avec SHA de tête
  confirmé. Une erreur, un conflit ou un refus de revue stoppe le cycle ;
  aucune fusion de secours n'est effectuée.

**Prudence :** ce sont des garde-fous logiciels, pas une preuve absolue
que la maintenance ne peut affecter aucun résultat. Élargir le périmètre
aux algorithmes ou modifier les protocoles scientifiques exige un autre
contrat de benchmark avec contrôle indépendant des faux positifs
sur les WAV explicitement `no_chirp`.

## Tests du contrôleur

```powershell
python -m unittest discover -s tests -p test_autonomy_controller.py -v
```

Les journaux `AUTONOMY_ATTEMPT_N_ERROR`, `AUTONOMY_RESULT`, le résumé du workflow et les PR
documentent chaque décision. Les rapports complets restent dans le
répertoire temporaire local du runner (aucun artefact GitHub, compte tenu
de la limite de stockage). Les runs suivants relisent `develop` :
ils ne modifient pas silencieusement un patch refusé.

## Robustesse du planificateur

Si le modèle renvoie un plan mal formé, le contrôleur **ne développe rien**
sur la base de cette réponse. Il lui redemande au maximum deux fois un
JSON conforme (champs `goal` et `reason`, texte court). Une réponse
entièrement enveloppée dans un bloc `json` est également acceptée.
Les erreurs de format sont indiquées dans les logs sous
`AUTONOMY_PLANNER_RETRY_N`, et le rapport enregistre
`planner_format_errors` ainsi que `planner_attempts`. Après trois
réponses invalides, le cycle reste bloqué et aucune fusion ne se produit.

## Retour d'erreur des tests dans les corrections Codex

En cas d'échec de pytest, le contrôleur conserve le journal complet dans
`candidate-tests-N.log` sur le runner. Il extrait uniquement les lignes
principales `FAILED`, `ERROR`, `E` et exceptions (en masquant les chemins
absolus Windows) pour alimenter le prochain essai Codex. Les détails
sont limités en longueur ; ils apparaissent également sous
`AUTONOMY_ATTEMPT_N_ERROR` dans le journal du workflow.

Il reste au maximum deux tentatives correctives supplémentaires. Si les
tests échouent encore, la correction est refusée et le run s'arrête.
Les changements des cycles déjà fusionnés restent dans `develop`.
Le contrôleur n'affaiblit pas les assertions et ne fusionne jamais
un patch dont les tests échouent.

## Rejet sûr d'une proposition et poursuite des autres cycles

Lorsqu'une correction a épuisé ses deux tentatives supplémentaires
**uniquement parce que les tests du candidat échouent ou que le relecteur
indépendant la refuse**, cette proposition est rejetée et **aucune PR n'est
fusionnée**. L'orchestrateur peut passer au cycle suivant, depuis un
**nouveau checkout de `develop`**, avec baseline pytest complète.
Il évite de reproposer le même objectif rejeté pendant ce run.

Une violation de périmètre, des fichiers ou branches altérés, un test de
baseline échoué, ou une erreur inattendue **arrête toujours le run en erreur**.
Les règles de validation ne sont ni affaiblies ni ignorées.

**Quarantaine temporaire :** l'écriture HTML atomique par fichier temporaire
est exclue des idées de maintenance automatiques. Les tests de régression
`test_review_worker_regressions.py` substituent une écriture en mémoire à
`Path.write_text`; une opération réelle `os.replace` n'y est pas
compatible. Toute révision de ce comportement nécessite une adaptation
explicite des fixtures et une revue indépendante, non une suppression des tests.

Un run ayant fusionné des changements puis rejeté un autre candidat est
rapporté `partial_success`, avec compteurs `merged_cycles` et
`rejected_cycles`, **sans présenter le changement rejeté comme une réussite**.
Si aucun candidat n'a été accepté et que tous les cycles ont échoué, le run
reste en erreur (`no_accepted_candidates`). Le choix explicite
`No further safe maintenance changes` est toujours autorisé.

## Limites de la V1

L'agent ne pilote pas encore la recherche d'harmoniques, la suppression
d'échos, le score géométrique ni la calibration globale. La sélection
des idées est bornée aux maintenances des deux modules autorisés ; les
pistes scientifiques restent en attente de leurs benchmarks spécialisés.
Le premier déclenchement sur le PC doit confirmer le fonctionnement
réel de Codex et des permissions GitHub. Il n'est pas encore confirmé.
