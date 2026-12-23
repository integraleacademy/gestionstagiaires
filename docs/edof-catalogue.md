# Catalogue des sessions dans Intégrale EDOF

La page Sessions de Plateforme Gestion interroge le dernier relevé du catalogue. Ce relevé est distinct des demandes d’inscription CPF et des propositions aux stagiaires.

Le planificateur réutilise le navigateur Intégrale EDOF après la première lecture réussie des dossiers. Il lance une vérification chaque jour, week-end compris, à partir de 7 h et avant 19 h (heure de Paris), dès que la connexion est prête et hors du créneau prioritaire des déclarations. Une lecture partielle ou indisponible peut donner lieu à deux nouvelles lectures après 15 minutes puis une heure. Toute demande manuelle intercalée arrête ces reprises. Si la demande quotidienne expire avant son envoi, elle peut être remise en file au retour de la connexion vérifiée. Après un redémarrage, la dernière lecture de l’ancien navigateur ne suffit plus à indiquer une connexion active. Une demande manuelle ne déclenche aucune authentification. En dehors de la veille, utiliser la connexion manuelle existante de Gestion Stagiaires.

Les deux services échangent via HTTPS avec la clé de leur catalogue de sessions. Le serveur de planning vérifie le compte administrateur et le jeton CSRF pour les demandes manuelles et pour la configuration du traitement quotidien. La lecture seule est le réglage initial. Gestion Stagiaires reçoit une référence aléatoire et récupère la demande une seule fois auprès du serveur de planning. Aucune clé EFP, aucun cookie, aucun dossier nominatif ni aucune adresse de connexion EDOF ne sont transmis à Plateforme Gestion.

Le relevé chiffré contient les références de formation, d’action et de session, les dates, le type de parcours, le centre identifié et l’état visible. Il expire au bout de sept jours. Toute écriture exige un relevé de moins de trente minutes. Les demandes expirent en cinq minutes. Le verrou du fournisseur, le verrou du navigateur et la limitation du trafic restent communs à tous les traitements EDOF.

L’état des inscriptions est lu séparément pour chaque session. Le statut « Active » ne suffit pas. Si les données du catalogue et le libellé de la fiche ne précisent rien, le contrôle lit la commande disponible dans le menu propre à chaque session à venir ou en cours, jusqu’au dernier jour inclus. Les compteurs du planning portent uniquement sur les sessions à venir. « Fermer à l’inscription » confirme une ouverture, « Ouvrir à l’inscription » indique une fermeture. Le contrôle ne sélectionne aucune commande. Si l’information manque ou reste ambiguë, l’ouverture est à confirmer. Les compteurs de diagnostic ne contiennent aucune référence de session.

Pour les propositions CPF SSIAP 1 seul à partir de 2027, le tarif par défaut est de 1 230 € en l’absence de montant déjà indiqué sur le dossier ou la session. Le tarif publié dans le catalogue officiel se règle sur l’action de formation.

Une intervention concerne une seule session du catalogue. Avant envoi, le navigateur rouvre la fiche par les trois références et compare de nouveau les valeurs. Il ne valide qu’une requête de la session ciblée. Le succès exige une réponse favorable puis une relecture indépendante. En cas de doute, consulter le catalogue officiel et relancer une vérification. Il n’y a aucune répétition automatique d’une écriture. Les dossiers existants des stagiaires restent séparés du catalogue.

Pour créer une session, choisir une fiche modèle de la même action dans le même centre. Le contrôle doit être complet et récent. Le navigateur vérifie la liste de l’action, ouvre le formulaire de duplication, renseigne un nouvel identifiant et les dates du planning, conserve les coordonnées d’inscription et la garantie du modèle puis efface les précisions facultatives de la session précédente. L’ouverture aux inscriptions reste une opération séparée. Le succès exige de retrouver les deux fiches, avec le modèle inchangé. Une fiche incertaine exige un contrôle humain.

Pour contrôler l’intégration, exécuter `python -m pytest -q tests/test_edof_catalogue.py tests/test_edof_catalogue_create.py` avec Chromium. Le test utilise un portail simulé et intercepte toutes les requêtes. Les journaux `EDOF_CATALOGUE` indiquent les étapes et les compteurs sans contenu des fiches.

### Disponibilité sur Mon Compte Formation

Le service de production ouvre une fenêtre anonyme distincte au premier relevé demandé par le planning. Il consulte une fois chaque couple offre et action du catalogue encore en cours ou à venir. Il utilise uniquement le bouton « Choisir une session » et les dates proposées sur la fiche publique de l’établissement. Aucun compte de candidat, dossier, identifiant de connexion ou clic d’inscription n’intervient.

Le résultat du contrôle public est chiffré séparément et associé à la version du relevé EDOF. Une lecture sur une version différente attend la fin de la minute de regroupement entre deux lectures. Le contrôle est renouvelé lors de la consultation d’une nouvelle version ou après six heures. Un incident sur la fiche publique ne bloque aucune lecture EDOF et ne déclenche aucune création ni modification. Une liste incomplète ne suffit pas pour conclure à l’absence d’une date. Une date proposée ne garantit pas de place libre.

Les tests hors ligne sont dans `tests/test_edof_public_cpf.py`.
