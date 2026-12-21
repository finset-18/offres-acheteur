"""Lecture des sites d'emploi. Chaque source renvoie des annonces brutes.

Lecture HelloWork et APEC reprise et adaptée de Job-Finder (Opaland, licence MIT,
voir licences/). HelloWork : seulement les pages publiques sans « ? », les seules
que son robots.txt laisse aux robots.
"""
import json, os, re, time
from datetime import date, datetime, timedelta
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

from filtre import CFG, norm

PARIS = ZoneInfo("Europe/Paris")
UA = "offres-acheteur/1.0 (veille emploi personnelle ; +https://github.com/%s)" % os.getenv("GITHUB_REPOSITORY", "")


def aujourdhui():
    return datetime.now(PARIS).date()


def appel(url, corps=None, entetes=None, pause=1.5):
    time.sleep(pause)
    h = {"User-Agent": UA, "Accept-Language": "fr-FR,fr;q=0.9", **(entetes or {})}
    if isinstance(corps, dict):
        corps, h["Content-Type"] = json.dumps(corps).encode(), "application/json"
    with urlopen(Request(url, data=corps, headers=h), timeout=30) as r:
        return r.read().decode("utf-8", "replace")


def jour(iso):
    try:
        d = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        return (d.astimezone(PARIS) if d.tzinfo else d).date()
    except ValueError:
        return None


# ---------- HelloWork ----------
OFFRE = re.compile(r"/fr-fr/emplois/(\d+)\.html")
AGE = re.compile(r"(?:il y a|plus de|moins de|moins d)\s+(?:(\d+)|une?)\s*(minute|heure|jour|semaine|mois)")
UNITE = {"minute": 0, "heure": 0, "jour": 1, "semaine": 7, "mois": 30}


def _carte(lien):
    noeud = lien
    for _ in range(14):
        p = noeud.parent
        if p is None or p.name in ("body", "html"):
            break
        if len({m.group(1) for a in p.find_all("a", href=OFFRE) if (m := OFFRE.search(a["href"]))}) > 1:
            break
        noeud = p
    return noeud


def lire_hellowork(html, ref=None):
    ref, vus = ref or aujourdhui(), {}
    for a in BeautifulSoup(html, "html.parser").find_all("a", href=OFFRE):
        i = OFFRE.search(a["href"]).group(1)
        m = re.match(r"voir\s+(?:l['’])?offre\s+de\s+(.+)", a.get("aria-label") or "", re.I | re.S)
        if i in vus or not m or ", chez " not in m.group(1):
            continue
        gauche, droite = m.group(1).split(", chez ", 1)
        if " à " not in gauche:
            continue
        titre, lieu = gauche.rsplit(" à ", 1)
        morceaux = re.split(r", pour une? ", droite, maxsplit=1)
        seg = [s.strip() for s in morceaux[1].split(",")] if len(morceaux) > 1 else [""]
        textes = [t.strip() for t in _carte(a).stripped_strings]
        pub = None
        for t in map(norm, textes):
            if g := AGE.search(t):
                pub = ref - timedelta(days=int(g.group(1) or 1) * UNITE[g.group(2)])
                break
            if t in ("hier", "aujourd hui"):
                pub = ref - timedelta(days=t == "hier")
                break
        sal = re.sub(r"\s+", " ", next((t for t in textes if "€" in t), ""))
        tele = next((s for s in seg if "télétravail" in s.lower()), "")
        vus[i] = dict(id=i, titre=titre.strip(), entreprise=morceaux[0].strip(), ville=lieu.strip(), contrat=seg[0],
                      salaire=sal, publiee=pub, note=tele, url=f"https://www.hellowork.com/fr-fr/emplois/{i}.html")
    return list(vus.values())


def hellowork():
    res, erreurs = [], []
    for p in CFG["hellowork_pages"]:
        try:
            res += lire_hellowork(appel(f"https://www.hellowork.com/fr-fr/emploi/{p}.html"))
        except HTTPError as e:
            erreurs.append(f"{p} : HTTP {e.code}")
            if e.code in (403, 429):  # le site refuse : on n'insiste pas
                break
    if not res:
        raise RuntimeError("; ".join(erreurs) or "aucune annonce lue, la page a peut-être changé")
    return res


def encore_ouverte(url):
    """False seulement si la fiche HelloWork dit clairement qu'elle est fermée."""
    try:
        return not re.search(r"offre n.est plus disponible", appel(url)[:400000], re.I)
    except HTTPError as e:
        return e.code not in (404, 410)


# ---------- APEC ----------
CONTRATS_APEC = {"101888": "CDI", "101887": "CDD", "597137": "Alternance", "597139": "Alternance"}


def lire_apec(d):
    res = []
    for o in d.get("resultats") or []:
        n, t = str(o.get("numeroOffre") or "").strip(), str(o.get("intitule") or "").strip()
        if n and t:
            res.append(dict(id="apec-" + n, titre=t, entreprise=str(o.get("nomCommercial") or "").strip() or "Entreprise confidentielle",
                            ville=str(o.get("lieuTexte") or ""), contrat=CONTRATS_APEC.get(str(o.get("typeContrat")), ""),
                            salaire="" if "négocier" in str(o.get("salaireTexte")) else str(o.get("salaireTexte") or ""),
                            publiee=jour(o.get("datePublication")), note="",
                            url=f"https://www.apec.fr/candidat/recherche-emploi.html/emploi/detail-offre/{n}"))
    return res


def apec():
    res = []
    for mot in CFG["mots_cles"]:
        for lieux in (["59", "62"], ["80", "02"], ["75", "93"]):
            res += lire_apec(json.loads(appel("https://www.apec.fr/cms/webservices/rechercheOffre", {
                "activeFiltre": True, "motsCles": mot, "lieux": lieux, "pagination": {"range": 100, "startIndex": 0},
                "sorts": [{"type": "DATE", "direction": "DESCENDING"}]})))
    return res


# ---------- France Travail (API officielle, clé gratuite) ----------
def lire_france_travail(d):
    res = []
    for o in d.get("resultats") or []:
        l, e = o.get("lieuTravail") or {}, (o.get("entreprise") or {}).get("nom")
        pos = (l["latitude"], l["longitude"]) if l.get("latitude") and l.get("longitude") else None
        lib = str(l.get("libelle") or "")  # « 59 - LILLE »
        m = re.match(r"(\d{2})\s*-\s*(.+)", lib)
        res.append(dict(id="ft-" + str(o["id"]), titre=o.get("intitule", ""), entreprise=e or "Entreprise non précisée",
                        ville=f"{m.group(2).title()} - {m.group(1)}" if m else lib, pos=pos,
                        contrat=o.get("typeContratLibelle") or o.get("typeContrat") or "",
                        salaire=(o.get("salaire") or {}).get("libelle") or "", publiee=jour(o.get("dateCreation")), note="",
                        url=f"https://candidat.francetravail.fr/offres/recherche/detail/{o['id']}"))
    return res


def france_travail():
    cid, sec = os.getenv("FT_CLIENT_ID"), os.getenv("FT_CLIENT_SECRET")
    if not (cid and sec):
        return None
    j = json.loads(appel("https://entreprise.francetravail.fr/connexion/oauth2/access_token?realm=%2Fpartenaire",
                         urlencode({"grant_type": "client_credentials", "client_id": cid, "client_secret": sec,
                                    "scope": "api_offresdemploiv2 o2dsoffre"}).encode(),
                         {"Content-Type": "application/x-www-form-urlencoded"}))["access_token"]
    res = []
    for mot in CFG["mots_cles"]:
        for dep in CFG["departements"]:
            t = appel("https://api.francetravail.io/partenaire/offresdemploi/v2/offres/search?" +
                      urlencode({"motsCles": mot, "departement": dep, "range": "0-149", "sort": 1}),
                      entetes={"Authorization": "Bearer " + j}, pause=.3)
            res += lire_france_travail(json.loads(t)) if t.strip() else []
    return res


# ---------- Adzuna (API officielle, clé gratuite ; couvre aussi la Belgique) ----------
def lire_adzuna(d, pays):
    res = []
    for o in d.get("results") or []:
        aire = (o.get("location") or {}).get("area") or []
        pos = (o["latitude"], o["longitude"]) if o.get("latitude") and o.get("longitude") else None
        res.append(dict(id="adz-" + str(o["id"]), titre=re.sub(r"<[^>]+>", "", o.get("title") or ""),
                        entreprise=(o.get("company") or {}).get("display_name") or "Entreprise non précisée",
                        ville=aire[-1] if aire else "", pos=pos, pays=pays.upper(),
                        contrat={"permanent": "CDI", "contract": "CDD"}.get(o.get("contract_type"), ""),
                        salaire="", publiee=jour(o.get("created")), note="", url=o.get("redirect_url") or ""))
    return res


def adzuna():
    i, k = os.getenv("ADZUNA_APP_ID"), os.getenv("ADZUNA_APP_KEY")
    if not (i and k):
        return None
    res = []
    for pays, ou, km in (("fr", "Lille", 60), ("fr", "Arras", 50), ("fr", "Béthune", 50), ("fr", "Paris", 8), ("be", "Mouscron", 50)):
        for mot in ("acheteur", "buyer", "consultant achats") if pays == "fr" else ("acheteur", "buyer", "aankoper"):
            res += lire_adzuna(json.loads(appel(f"https://api.adzuna.com/v1/api/jobs/{pays}/search/1?" + urlencode(
                {"app_id": i, "app_key": k, "results_per_page": 50, "max_days_old": 45, "sort_by": "date", "what": mot, "where": ou, "distance": km}), pause=2.5)), pays)
    return res


SOURCES = {"HelloWork": hellowork, "APEC": apec, "France Travail": france_travail, "Adzuna": adzuna}
