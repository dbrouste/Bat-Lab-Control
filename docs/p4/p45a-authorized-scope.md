# P4.5a — mandat technique et scientifique borné

Référence : issue #112 ; blocage #111.

## Autorisation
Benchmark **V4 actuel seulement** sur les WAV et annotations réels des partitions calibration et validation déjà autorisées, en lecture seule. Ne pas inclure P3. La variante P4.5b et les phases suivantes ne sont pas autorisées.

## Critères d'exécution obligatoires
1. Ajouter une tâche P4.5a distincte au contrôleur, sans réutiliser le contrat « deux fichiers synthétiques » de P4.4e et sans élargir rétroactivement les tâches précédentes.
2. Figer l'identité exacte de V4, le SHA du code et les paramètres avant toute mesure ; refuser toute incohérence.
3. Contrôler la séparation des sessions, des groupes et des contenus entre calibration et validation ; embargo P3 strict, y compris lecture indirecte, parcours et hash.
4. Ne jamais écrire dans les WAV, annotations, manifestes ni code du détecteur ; écrire les résultats dans un nouveau répertoire externe, avec empreintes et provenance.
5. Rappel uniquement sur les références disponibles ; distinguer références partielles, négatifs exhaustivement revus et enregistrements inconnus. Aucune précision ou spécificité inventée.
6. Publier par partition et par session : détections appariées, rappel, erreur géométrique et fréquentielle, erreurs temporelles début/fin, événements par WAV négatif fiable, exclusions et incertitude. Ne pas sélectionner de paramètres sur validation.
7. Tests déterministes sans IA, contrôles fail-closed d'accès P3, contrôle d'intégrité, revue indépendante et vérification Windows runner avant fusion.
8. Conserver l'issue #111 ouverte jusqu'à ce que l'intégration du contrôleur soit testée et prête. Puis seulement fermer #111 et créer une unique requête de cadence sous control/p4-cadence-requests/.
9. Respecter la télémétrie des quotas, la réserve configurée et l'absence de travail Codex redondant. Ne pas relancer la même erreur indéfiniment.
10. Aucun changement V4, P3, annotations, aucune promotion scientifique, aucune tâche P4.5b–d.

## Statut
Mandat d'implémentation uniquement. Ce document ne constitue pas une preuve de benchmark exécuté ni une autorisation de fermer #111.
