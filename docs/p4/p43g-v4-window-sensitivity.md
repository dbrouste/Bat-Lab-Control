# P4.3g — Robustesse de l'indice acoustique selon la STFT

P4.3f a observé une énergie locale plus élevée autour de V4 dans **11/12**
débuts fréquentiels signalés par la revue humaine, avec une STFT Hann
de 512 points. C'est surprenant et **n'autorise pas** à conclure que
V4 est sur la fondamentale, que la référence manuelle est fausse, ni
que le V4 est meilleur.

Pour vérifier si le sens de cet indice dépend principalement de la
résolution temps/fréquence, P4.3g refait **exactement la même mesure**
sur les mêmes données avec trois tailles de fenêtres :
- 256 points, hop 32 (priorité au temps) ;
- 512 points, hop 64 (configuration de P4.3f, référence) ;
- 1024 points, hop 128 (priorité à la fréquence).

Aucune recherche de meilleur seuil, fenêtre ou classifieur ne doit être
effectuée à partir de ces 20 exemples. Les différences proches de
moins de 3 kHz ne sont pas départagées. Si les trois résultats
s'accordent, cela augmente la robustesse **des indices**, mais ne
prouve toujours pas la justesse de la composante suivie. Si elles
ne s'accordent pas, la sensibilité est clairement documentée.

## Garanties

- 20 cas appariés P4.3b, 5 WAV uniquement de calibration ;
- décisions humaines de P4.3c : dernières révisions, **lecture seule** ;
- audio et JSON P4.3b : contrôle des empreintes SHA-256, sources originales
  jamais réécrites ;
- réutilisation de la mesure P4.3f comme référence inchangée à 512 pts ;
- aucun lancement de détecteur, aucune optimisation ou changement de V4,
  P3 indépendant toujours fermé ;
- résultats par chirp conservés uniquement en local.

Sortie : `p43g-v4-window-sensitivity-<RUN_ID>`, avec
`summary.json`, `window_sensitivity.csv` et `summary.md`.
Les logs affichent uniquement les comptes par fenêtre et la concordance.

Exécution par ajout d'un nouveau JSON sur `main` dans
`control/p43g-window-sensitivity-requests/` :
```json
{"schema_version":1,"mode":"p43g-readonly-window-sensitivity"}
```

Une étude des morphologies ou une correction de l'initialisation V4 ne
pourra être envisagée qu'après interprétation de ce contrôle, puis
évaluation sur des cas de calibration indépendants des 20 revus et
sur les WAV explicitement étiquetés `no_chirp`.
