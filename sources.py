"""Lecture des sources officielles. Chaque source renvoie des annonces brutes.

Appels France Travail et Adzuna adaptés de Job-Finder (Opaland, licence MIT, voir licences/).
"""
import json, os, re, time
from datetime import datetime
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from filtre import CFG

PARIS = ZoneInfo("Europe/Paris")
UA = "offres-acheteur/1.0 (veille emploi personnelle ; +https://github.com/%s)" % os.getenv("GITHUB_REPOSITORY", "")


def aujourdhui():
    return datetime.now(PARIS).date()


def appel(url, corps=None, entetes=None, pause=1.5):
    time.sleep(pause)
    h = {"User-Agent": UA, "Accept-Language": "fr-FR,fr;q=0.9", **(entetes or {})}
    with urlopen(Request(url, data=corps, headers=h), timeout=30) as r:
        return r.read().decode("utf-8", "replace")


def jour(iso):
    try:
        d = datetime.fromisoformat(str(iso).replace("Z", "+00:00"))
        return (d.astimezone(PARIS) if d.tzinfo else d).date()
    except ValueError:
        return None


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


SOURCES = {"France Travail": france_travail, "Adzuna": adzuna}
