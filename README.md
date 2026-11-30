# Bat-Lab-Control — runner Windows

[Consulter l’avancement et le point de reprise](docs/roadmap.md).

Depot de pilotage **public** depuis le 28/11/2026. Tous les tests de pull requests
utilisent des runners GitHub-hosted sans secret ni chemin du laboratoire. Les
contributeurs externes exigent une approbation manuelle avant execution Actions.
Les instructions historiques ci-dessous decrivent l'installation initiale privee.

Le seul workflow personnel encore activable est `p4-ten-minute-loop.yml` : il
exige `main`, un evenement de confiance et `BATLAB_P4_AUTONOMY_ENABLED=true`.
Les anciens circuits sont archives avec `if: false` pendant le chantier #124.
`main` exige une PR a jour et les controles `controller-safety` et
`workflow-security` lies a GitHub Actions, y compris pour les administrateurs.
Ne jamais approuver une PR externe qui ajoute une execution sur runner personnel.
Ne pas rattacher ce runner a d'autres depots publics.

## 1. Creer le depot de controle

Creer `dbrouste/Bat-Lab-Control` en mode **Private** sur GitHub. Ajouter ces fichiers
aux memes chemins :

- `.github/workflows/remote-tests.yml`
- `scripts/run-tests.ps1`

Le workflow `remote-tests.yml` doit etre sur la branche par defaut (main).

## 2. Preparer Python sur le PC

Dans PowerShell (adapter le chemin) :

```powershell
cd 'C:\Users\damien\Documents\Python\Python-Toolbox\Bat-Chirp-Laboratory'
if (-not (Test-Path '.\.venv\Scripts\python.exe')) { py -3.13 -m venv .venv }
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip install -e . pytest
.\.venv\Scripts\python.exe -m pytest -q tests/test_shared_geometry.py
```

## 3. Configurer la variable GitHub

Dans le depot prive, ouvrir **Settings > Secrets and variables > Actions > Variables**.
Creer la variable de depot `BATLAB_REPO_PATH` avec pour valeur le chemin
absolu du clone de Bat-Chirp-Laboratory sur le PC, par exemple :

`C:\Users\damien\Documents\Python\Python-Toolbox\Bat-Chirp-Laboratory`

Ce n'est pas un secret d'authentification. Les fichiers WAV ne sont pas utilises
par les trois suites de cette premiere version.

## 4. Installer le runner sur Windows

Dans le depot prive, aller dans **Settings > Actions > Runners > New self-hosted runner**.
Choisir Windows x64, ouvrir PowerShell en administrateur et suivre les commandes
**affichees par GitHub**, dans `C:\actions-runner`.

Le token d'inscription est ephemere : ne pas le partager ou le committer.
Au prompt des labels supplementaires, indiquer `batlab`. Lors du test initial,
lancer `run.cmd` dans le repertoire du runner. Vous pourrez ensuite reconfigurer
le runner pour l'executer comme service Windows (voir remarque ci-dessous).

**Important pour le service Windows :** choisir l'option "service" pendant
`config.cmd` (Windows ne permet pas son ajout ulterieur sans reconfiguration).
Le compte du service doit disposer des droits sur le clone du laboratoire.
Un service sous NETWORK SERVICE n'a pas automatiquement acces au profil Windows
personnel. Privilegier un compte Windows dedie aux tests avec acces limite.

## 5. Executer depuis GitHub

Dans le depot prive : **Actions > Bat Lab - tests Windows distants > Run workflow**.
Choisir `smoke` pour le premier essai. Puis `geometry` ou `all`.

Le workflow ne fait ni `git pull`, ni modification des fichiers WAV, ni export
d'artefacts. Les sorties pytest apparaissent dans les logs GitHub. Une mise a
jour du clone local est une action distincte et explicite.

## Diagnostic

- **Queued** : runner hors ligne, labels incorrects, ou un autre job en cours.
- **Chemin introuvable** : valeur de `BATLAB_REPO_PATH`, permissions du service.
- **Python introuvable** : creer `.venv` dans le clone local.
- **Tests en echec** : lire les logs du job et reproduire avec pytest sur le PC.
- **Erreur actions/checkout** : verifier l'acces Internet du runner a GitHub.

Ne jamais executer du code de pull request non fiable sur ce runner.
Ne pas activer de declencheur `pull_request` sur ce depot de controle.
