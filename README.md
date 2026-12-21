# Offres acheteur

Cherche toutes les heures les postes d'acheteur (CDI, CDD, conseil) à une heure de route maximum de Lille, Arras ou Béthune, Belgique comprise, et à Paris à 20 minutes maximum de la Gare du Nord. Le site est hébergé sur Netlify et lit la liste directement dans ce dépôt, sans redéploiement.

## Sources

HelloWork et l'APEC marchent sans clé. Deux sources officielles et gratuites s'activent en ajoutant leurs clés dans Settings, Secrets and variables, Actions :

- France Travail (francetravail.io, API « Offres d'emploi v2 ») : `FT_CLIENT_ID` et `FT_CLIENT_SECRET`
- Adzuna (developer.adzuna.com), qui ajoute la Belgique : `ADZUNA_APP_ID` et `ADZUNA_APP_KEY`

## Régler la recherche

Les mots-clés, les pages lues, le trajet maximum et les minutes par arrondissement sont dans `config.json`. Les temps de trajet sont des estimations.

## Crédits

Lecture de HelloWork et de l'APEC adaptée de [Job-Finder](https://github.com/Opaland/Job-Finder) (licence MIT, copie dans `licences/`). Coordonnées des villes : [GeoNames](https://www.geonames.org) (CC BY 4.0).
