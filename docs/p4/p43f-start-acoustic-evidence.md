# P4.3f — Indices acoustiques sur les erreurs au début de V4

## Pourquoi

Le bilan humain a identifié 12 défauts fréquentiels au début (sur 20
contrôles V4 appariés), et P4.3e a trouvé 11 décalages initialement
localisés parmi ces 12. Une différence entre deux courbes **ne prouve
pas** laquelle correspond réellement à la crête acoustique.

Nous comparons maintenant l'intensité **dans le WAV**, aux mêmes
instants, autour des fréquences prédites par les courbes manuelle et V4.
Ceci reste un diagnostic descriptif, et **ne requalifie aucune
annotation**.

## Protocole déterministe

- 20 cas explicitement revus, mêmes 5 WAV copiés du projet P4.3b
  `p43b-positive-paired-review-45084468299`
- vérification du fichier d'index, des IDs manuels/V4 exacts et de leurs
  empreintes SHA-256 ; refus de tout JSON/WAV modifié
- lecture audio **partielle**, uniquement autour des deux courbes
  appariées (maximum 2 secondes, normalement quelques millisecondes)
- STFT Hann 512 points, pas 64 échantillons, sans prolongement aux limites
- aux instants de la **première tranche 0–24 % de la durée manuelle**,
  interpolation sans extrapolation de fréquence
- pour chaque courbe, pic local dans ±1,5 kHz de sa fréquence au même
  instant, fond robuste médian 20–150 kHz
- si les courbes sont séparées de moins de 3 kHz, l'échantillon n'est
  **pas utilisé** pour départager leurs énergies (résolution trop proche)
- au moins 3 comparaisons distinctes : différence médiane de puissance
  crête locale de 3 dB pour classer **l'indice** comme manuel plus
  énergétique, V4 plus énergétique, ou énergie similaire
- toute insuffisance d'observations reçoit une catégorie explicite
  `insufficient_separated_start_samples` ; elle n'est jamais
  remplacée par « aucun défaut » ou « bruit »

**ATTENTION** : les fenêtres STFT étalent les signaux rapides dans le
temps et la fréquence. Un rapport 2:1 ou une crête plus forte n'identifie
pas nécessairement une harmonique ou une fondamentale. Deux courbes
peuvent être simultanément soutenues par le spectre ; ni cette mesure
ni les décisions humaines ne constituent une preuve de causalité.

## Résultats

Sortie locale sous
`Python-data/lab-scientific-experiments/p43f-v4-start-acoustic-<RUN_ID>` :
- `summary.json` : effectifs, répartition des indices, méthode, réserves
- `paired_acoustic_evidence.csv` : preuves par cas, à reprendre pour
  inspections ciblées sans repasser les 20 manuellement
- `summary.md` : rapport local simplifié

Les logs GitHub affichent seulement des comptes, pas les noms de
fichiers, les annotations, les commentaires ni les spectres individuels.

Une requête de travail ne peut s'exécuter qu'avec **un nouveau** JSON
dans `control/p43f-start-acoustic-requests/`, au format :

```json
{"schema_version":1,"mode":"p43f-acoustic-support-readonly"}
```

Le script ne relance aucun détecteur, n'affine aucun paramètre,
n'ouvre pas P3 et n'autorise pas de promotion en production. Une étude
d'ablation V4 nécessiterait un autre protocole, sur la calibration et
les fichiers `no_chirp`, avant de toucher au test indépendant.
