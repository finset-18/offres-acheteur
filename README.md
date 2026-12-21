# Offres acheteur

Cherche toutes les heures les postes d'acheteur (CDI, CDD, conseil) à une heure de route maximum de Lille, Arras ou Béthune, Belgique comprise, et à Paris à 20 minutes maximum de la Gare du Nord. Le site est hébergé sur Netlify et lit la liste directement dans ce dépôt, sans redéploiement.

## Sources

Toutes publiques, sans clé ni compte :

- France Travail, page publique par code métier (M1101 et M1102), avec les offres de ses partenaires comme HelloWork et l'APEC
- Jobijoba France et Belgique, Meteojob, Emploi territorial
- Le Forem, données ouvertes de l'emploi en Wallonie
- plus de 21 000 pages carrières d'entreprises, par leurs API publiques, relues par tranches ; celles qui recrutent dans le secteur sont relues à chaque passage

Le robot donne son vrai nom, respecte les robots.txt et s'arrête quand un site refuse. Le bilan de chaque passage est dans l'onglet Actions.

## Régler la recherche

Le trajet maximum et les minutes par arrondissement sont dans `config.json`. Les temps de trajet sont des estimations.

## Crédits

- Liste des pages carrières : « StoreSignal ATS job boards directory », [storesignalhq/ats-job-boards](https://github.com/storesignalhq/ats-job-boards) (CC BY 4.0, réduite à 8 systèmes) ; lecture adaptée de son `fetch_jobs.py` (MIT)
- Lecture des fiches France Travail d'après [MandalorianY/jobsfr](https://github.com/MandalorianY/jobsfr) (MIT)
- Première version adaptée de [Job-Finder](https://github.com/Opaland/Job-Finder) (MIT)
- Offres belges : données ouvertes du [Forem](https://www.leforem.be/open-data.html) ; villes : [GeoNames](https://www.geonames.org) (CC BY 4.0)
