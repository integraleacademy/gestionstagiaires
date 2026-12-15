# Catalogue des sessions dans Intégrale EDOF

La page Sessions de Plateforme Gestion interroge le dernier relevé du catalogue. Ce relevé est distinct des demandes d’inscription CPF et des propositions aux stagiaires.

Le planificateur réutilise le navigateur Intégrale EDOF après la première lecture réussie des dossiers. Il lance au plus un contrôle automatique par jour, pendant la veille, en dehors du créneau prioritaire des déclarations. Si la demande quotidienne expire avant son envoi, elle peut être remise en file au retour de la connexion vérifiée. Après un redémarrage, la dernière lecture de l’ancien navigateur ne suffit plus à indiquer une connexion active. Une demande manuelle ne déclenche aucune authentification. En dehors de la veille, utiliser la connexion manuelle existante de Gestion Stagiaires.

Les deux services échangent via HTTPS avec la clé de leur catalogue de sessions. Pour soumettre une opération, le serveur de planning vérifie le compte administrateur et le jeton CSRF. Gestion Stagiaires reçoit une référence aléatoire et récupère la demande une seule fois auprès du serveur de planning. Aucune clé EFP, aucun cookie, aucun dossier nominatif ni aucune adresse de connexion EDOF ne sont transmis à Plateforme Gestion.

Le relevé chiffré contient les références de formation, d’action et de session, les dates, le type de parcours, le centre identifié et l’état visible. Il expire au bout de sept jours. Toute écriture exige un relevé de moins de trente minutes. Les demandes expirent en cinq minutes. Le verrou du fournisseur, le verrou du navigateur et la limitation du trafic restent communs à tous les traitements EDOF.

Une intervention concerne une seule session du catalogue. Avant envoi, le navigateur rouvre la fiche par les trois références et compare de nouveau les valeurs. Il ne valide qu’une requête de la session ciblée. Le succès exige une réponse favorable puis une relecture indépendante. En cas de doute, consulter le catalogue officiel et relancer une vérification. Il n’y a aucune répétition automatique d’une écriture. Les dossiers existants des stagiaires restent séparés du catalogue.

Pour contrôler l’intégration, exécuter `python -m pytest -q tests/test_edof_catalogue.py` avec Chromium. Le test utilise un portail simulé et intercepte toutes les requêtes. Les journaux `EDOF_CATALOGUE` indiquent les étapes et les compteurs sans contenu des fiches.
