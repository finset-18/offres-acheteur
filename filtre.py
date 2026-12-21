"""Tri des annonces : métier, contrat, zone, type d'achats."""
import json, math, re, unicodedata
from pathlib import Path

ICI = Path(__file__).parent
CFG = json.loads((ICI / "config.json").read_text())
HUBS = {"Lille": (50.637, 3.063), "Arras": (50.291, 2.777), "Béthune": (50.530, 2.640)}


def norm(s):
    s = unicodedata.normalize("NFKD", str(s or "").replace("œ", "oe")).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    return re.sub(r"\bst\b", "saint", re.sub(r"\bste\b", "sainte", s))


COMMUNES = {}
for nom, pays, lat, lon, alt in json.loads((ICI / "communes.json").read_text()):
    COMMUNES[norm(nom), pays] = (lat, lon)
    for a in alt:
        COMMUNES.setdefault((norm(a), pays), (lat, lon))

METIER = re.compile(r"\b(acheteu\w*|buyers?|category manager|categorie manager|sourceur achats?|procurement|"
                    r"(responsable|consultante?|charge\w*|chef de projets?|manager|directeur|directrice|coordinat\w+|expert\w*|specialiste|pilote)\b.*\bachats?)\b")
EXCLU = re.compile(r"\b(alternan\w*|apprenti\w*|stages?|stagiaire|assistante?s?|vendeu\w*|commercia\w*|controleu\w*|comptable|"
                   r"immobilier\w*|depot vente|automobiles?|itinerant|top acheteurs|media buyer|vehicules? d occasion|developpeu\w*|sap)\b")


def metier_ok(titre):
    t = norm(titre)
    return bool(METIER.search(t)) and not EXCLU.search(t)


def contrat(brut):
    """Renvoie le contrat affiché, ou None si l'offre est à écarter."""
    t = norm(brut)
    if re.search(r"alternan|apprenti|stage|professionnalisation", t):
        return None
    if re.search(r"\bcdi\b|indetermine|permanent", t) and "interim" not in t:
        return "CDI"
    if re.search(r"\bcdd\b|determinee", t):
        return "CDD"
    if re.search(r"freelance|independant|liberal", t):
        return "Freelance"
    if "fonctionnaire" in t:
        return "Public"
    if re.search(r"interim|temporaire", t):
        return None
    return "Non précisé"


def crow(a, b):
    p = math.pi / 180
    h = math.sin((b[0] - a[0]) * p / 2) ** 2 + math.cos(a[0] * p) * math.cos(b[0] * p) * math.sin((b[1] - a[1]) * p / 2) ** 2
    return 12742 * math.asin(math.sqrt(h))


def route(pos):
    """Hub le plus proche et minutes de voiture estimées (calé sur des trajets connus)."""
    hub, km = min(((h, crow(pos, c)) for h, c in HUBS.items()), key=lambda x: x[1])
    return hub, 0 if km < 2.5 else 5 * round((13 + 0.72 * km) / 5)


# communes dont le nom existe aussi loin d'ici : sans département écrit, on ne tranche pas
AMBIGUES = {"montreuil", "saint martin", "saint nicolas", "beaumont", "saint leger", "villers", "sainte marie", "neuville"}


def zone(lieu, pos=None, pays="FR"):
    """(zone, depuis, minutes) ou None si hors secteur."""
    brut = str(lieu or "")
    dep = re.search(r"(?:-\s*|\(|^)(\d{2})(?:\d{3})?\)?(?:\s|$)", brut)
    dep = dep.group(1) if dep else ""
    ville = norm(re.sub(r"\(?\b\d{2,5}\b\)?", " ", brut.split(",")[0]))
    if pays == "FR":
        if dep == "75" or re.match(r"paris\b", ville):
            arr = re.search(r"\b(\d{1,2})\s?(?:er|e|eme)\b", norm(brut)) or re.search(r"750(\d\d)", brut)
            if not arr:
                return "Paris", "Gare du Nord", None
            m = CFG["paris_minutes"].get(str(int(arr.group(1))))
            return ("Paris", "Gare du Nord", m) if m else None
        if ville in CFG["banlieue_minutes"] and dep in ("", "93", "92"):
            return "Paris", "Gare du Nord", CFG["banlieue_minutes"][ville]
        if dep and dep not in ("59", "62", "80", "02"):
            return None
    if not pos and not dep and pays == "FR" and ville in AMBIGUES:
        return None
    if not pos:
        for morceau in [ville] + [norm(re.sub(r"\d+", " ", x)) for x in re.split(r"[,–(]| - ", brut)]:
            if (morceau, pays) in COMMUNES:
                pos = COMMUNES[morceau, pays]
                break
    if not pos:
        return ("Lille", "Lille", None) if pays == "FR" and ville in ("nord", "metropole lilloise") else None
    hub, mn = route(pos)
    if mn > CFG["trajet_max_minutes"]:
        return None
    return ("Belgique" if pays == "BE" else hub), hub, mn


def proche(ville, pays):
    """Emploi autour de Lille, Arras, Béthune ou en Belgique (Paris exclu : trop d'entreprises y recrutent)."""
    z = zone(ville, pays=pays) if ville else None
    return bool(z) and z[0] != "Paris"


TYPES = [("Énergie", r"energ|electricite et gaz|\bgaz\b"), ("Transport", r"transport|freight|fret|linehaul|logisti"),
         ("Achats publics", r"public|marches? publics"), ("Projets et travaux", r"projet|travaux|capex|chantier|sous traitance|\bepc\b"),
         ("Retail et produits", r"retail|textile|tissu|mode|decoration|chef de produit|negociateur|collection"),
         ("Direct et industriel", r"industri|matiere|packaging|composant|mecanique|electri|outillage|ingredient|production|piece|usine"),
         ("Indirect", r"indirect|facility|prestation|marketing|\bit\b|frais generaux|hors production|services generaux|intellectuel")]


def type_achat(titre):
    t = norm(titre)
    return next((n for n, r in TYPES if re.search(r, t)), "Généraliste")


def propre(titre):
    t = re.sub(r"\s*[-–(]*\s*\b[HF]\s*/\s*[HF](\s*/\s*[XN])?\b\s*\)?", "", str(titre)).strip(" -–")
    return re.sub(r"\s+", " ", t)


def cle(o):
    e = re.sub(r"\b(france|group|groupe|sarl|sas|sa)\b", "", norm(o["entreprise"])).strip()
    return " ".join(sorted(set(norm(propre(o["titre"])).split()))), e, norm(re.sub(r"\d+\w*", "", o["ville"]))
