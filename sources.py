"""Lecture des sources, toutes publiques et sans clé. Chaque source renvoie des annonces brutes.

Le robot s'annonce sous son vrai nom, ne lit que des pages que le robots.txt laisse ouvertes
(ou des API publiques) et s'arrête dès qu'un site répond 403 ou 429.
Appels aux pages carrières adaptés de storesignalhq/ats-job-boards (MIT), lecture des fiches
France Travail d'après MandalorianY/jobsfr (MIT). Voir licences/.
"""
import csv, json, os, re, threading, time
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urljoin
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from bs4 import BeautifulSoup

from filtre import CFG, COMMUNES, metier_ok, norm, proche, zone

PARIS = ZoneInfo("Europe/Paris")
UA = "offres-acheteur/2.0 (veille emploi personnelle; +https://github.com/%s)" % os.getenv("GITHUB_REPOSITORY", "")


class Bloque(Exception):
    pass


def aujourdhui():
    return datetime.now(PARIS).date()


def appel(url, pause=1.0):
    time.sleep(pause)
    try:
        with urlopen(Request(url, headers={"User-Agent": UA, "Accept-Language": "fr-FR,fr;q=0.9"}), timeout=25) as r:
            return r.read().decode("utf-8", "replace")
    except HTTPError as e:
        if e.code in (401, 403, 429):
            raise Bloque(f"HTTP {e.code}") from None
        raise


def jour(v):
    """Date ISO, RSS ou horodatage -> date de Paris, sinon None."""
    if not v:
        return None
    try:
        if isinstance(v, (int, float)):
            d = datetime.fromtimestamp(v / 1000 if v > 1e11 else v, PARIS)
        elif re.match(r"\w{3},", str(v)):
            d = parsedate_to_datetime(v)
        else:
            d = datetime.fromisoformat(re.sub(r"\s*UTC$", "+00:00", str(v).strip()).replace("Z", "+00:00"))
        return (d.astimezone(PARIS) if d.tzinfo else d).date()
    except (ValueError, TypeError, OverflowError):
        return None


MOIS = ["janvier", "fevrier", "mars", "avril", "mai", "juin", "juillet", "aout", "septembre", "octobre", "novembre", "decembre"]
AGE = re.compile(r"(?:il y a|plus de)\s+(?:plus de\s+)?(\d+|une?)\s*(minute|min|heure|h|jour|semaine|mois)")


def age(texte, ref=None):
    """« Publié il y a 3 jours », « hier », « 16 décembre » -> date."""
    ref, t = ref or aujourdhui(), norm(texte)
    if m := AGE.search(t):
        n = int(m[1]) if m[1].isdigit() else 1
        return ref - timedelta(days=n * {"jour": 1, "semaine": 7, "mois": 30}.get(m[2], 0))
    if re.search(r"aujourd hui|a l instant", t):
        return ref
    if re.search(r"\bhier\b", t):
        return ref - timedelta(days=1)
    if m := re.search(r"\b(\d{1,2})(?:er)? (%s)(?: (20\d\d))?\b" % "|".join(MOIS), t):
        try:
            d = ref.replace(year=int(m[3] or ref.year), month=MOIS.index(m[2]) + 1, day=int(m[1]))
            return d if d <= ref or m[3] else d.replace(year=d.year - 1)
        except ValueError:
            return None
    return None


# ---------- Lecture commune des pages de résultats ----------
CONTRAT = re.compile(r"\b(cdi|cdd|interim|freelance|independant|alternance|apprentissage|stage|profession liberale|fonctionnaire)\b")


def cartes(html, motif, base):
    """Une carte par offre : (id, adresse, titre, textes). La carte est le plus grand bloc qui ne contient qu'une offre."""
    soupe, vus = BeautifulSoup(html, "html.parser"), {}
    for a in soupe.find_all("a", href=motif):
        i = motif.search(a["href"])[1]
        bloc = a
        for p in a.parents:
            if p.name in ("body", "html", None) or len({motif.search(x["href"])[1] for x in p.find_all("a", href=motif)}) > 1:
                break
            bloc = p
        h = a.find(["h2", "h3", "h4"]) or bloc.find(["h2", "h3", "h4"])
        titre = re.sub(r"\s+", " ", (h or a).get_text(" ", strip=True))
        if i not in vus or len(titre) > len(vus[i][2]) and not h:
            vus[i] = (i, urljoin(base, a["href"].split("#")[0]), titre, [re.sub(r"\s+", " ", t) for t in bloc.stripped_strings])
    return list(vus.values())


def fiche_jsonld(html):
    """JobPosting schema.org d'une fiche d'offre."""
    for s in BeautifulSoup(html, "html.parser").find_all("script", type="application/ld+json"):
        try:
            d = json.loads(s.string or "", strict=False)
        except ValueError:
            continue
        for x in d if isinstance(d, list) else d.get("@graph", [d]) if isinstance(d, dict) else []:
            if isinstance(x, dict) and "JobPosting" in str(x.get("@type")):
                return x
    return None


TYPES = {"FULL_TIME": "", "PART_TIME": "", "CONTRACTOR": "Freelance", "TEMPORARY": "CDD", "INTERN": "Stage", "PER_DIEM": "Intérim"}


def depuis_jsonld(x):
    lieu = x.get("jobLocation") or {}
    lieu = (lieu[0] if lieu else {}) if isinstance(lieu, list) else lieu
    ad = lieu.get("address") or {}
    ad = ad if isinstance(ad, dict) else {"addressLocality": ad}
    ville, cp = str(ad.get("addressLocality") or "").strip(), str(ad.get("postalCode") or "")
    org = x.get("hiringOrganization") or {}
    t = x.get("employmentType") or ""
    t = " ".join(map(str, t)) if isinstance(t, list) else str(t)
    contrat = " ".join(TYPES.get(m, m) for m in t.split())
    sal, s = "", x.get("baseSalary")
    if isinstance(s, dict):
        v = s.get("value")
        v = v if isinstance(v, dict) else {"value": v}
        bornes = []
        for k in ("minValue", "maxValue", "value"):
            try:
                n = round(float(v.get(k)))
                if n > 0 and n not in bornes:
                    bornes.append(n)
            except (TypeError, ValueError):
                pass
        unite = {"YEAR": "/an", "MONTH": "/mois", "HOUR": "/heure", "DAY": "/jour"}.get(str(v.get("unitText") or s.get("unitText") or "").upper(), "")
        if bornes and unite:
            sal = " à ".join(f"{n:,}".replace(",", " ") for n in bornes[:2]) + " €" + unite
    return dict(entreprise=str(org.get("name") if isinstance(org, dict) else org or "").strip(),
                ville=f"{ville} - {cp[:2]}" if ville and re.match(r"\d{5}$", cp) else ville,
                contrat=contrat.strip(), salaire=sal, publiee=jour(x.get("datePosted")))


def completer(offres, etat, lire, maxi=80):
    """Ouvre la fiche des seules offres jamais vues, pour l'entreprise, la ville et la date exactes."""
    connues, res = etat.setdefault("fiches", {}), []
    for o in offres:
        if not metier_ok(o["titre"]):
            continue
        if o["id"] not in connues and maxi > 0:
            maxi -= 1
            try:
                plus = {k: v for k, v in (lire(o) or {}).items() if v and "non disponible" not in str(v)}
            except Bloque:
                maxi, plus = 0, None
            except (HTTPError, URLError, ValueError, TimeoutError, OSError):
                plus = None
            if plus is not None:
                if plus.get("publiee"):
                    plus["publiee"] = plus["publiee"].isoformat()
                connues[o["id"]] = {**plus, "vu": aujourdhui().isoformat()}
        f = dict(connues.get(o["id"], {}))
        if f:
            connues[o["id"]]["vu"] = aujourdhui().isoformat()
        f.pop("vu", None)
        if f.get("publiee"):
            f["publiee"] = jour(f["publiee"])
        res.append({**o, **f})
    return res


# ---------- France Travail : page publique, offres partenaires comprises (HelloWork, APEC...) ----------
FT = re.compile(r"/offres/recherche/detail/([A-Za-z0-9]+)")


def lire_france_travail(html, ref=None):
    res = []
    for i, url, titre, tx in cartes(html, FT, "https://candidat.francetravail.fr"):
        k = next((n for n, t in enumerate(tx) if re.match(r"\d{2,3} - \S", t)), None)
        lieu, ent = "", ""
        if k is not None:
            dep, v = tx[k].split(" - ", 1)
            lieu = f"{v.title() if v.isupper() else v} - {dep}"
            avant = tx[k - 1].strip(" -") if k else ""
            ent = "" if norm(avant) == norm(titre) else avant
        contrat = next((t for t in tx if CONTRAT.search(norm(t)) and len(t) < 40 and norm(t) != norm(titre)), "")
        res.append(dict(id="ft-" + i, titre=titre, entreprise=ent, ville=lieu, contrat=contrat, salaire="", note="",
                        publiee=next((d for t in tx if re.match(r"(publi|actualis)", norm(t)) and (d := age(t, ref))), None),
                        url=f"https://candidat.francetravail.fr/offres/recherche/detail/{i}"))
    return res


def fiche_france_travail(o):
    d = json.loads(appel("https://candidat.francetravail.fr/api-descriptifoffre/offre/" + o["id"][3:], .6))
    s = d.get("salaire")
    s = s if isinstance(s, str) else ""
    e = (d.get("etablissement") or {}).get("libelleEnseigne")
    return dict(entreprise=e if isinstance(e, str) else "", publiee=jour(d.get("datePublication") or d.get("dateCreation")),
                salaire=re.sub(r"(\d)\.0+\b", r"\1", re.sub(r"\s+", " ", s)) if re.search(r"\d", s) else "")


def france_travail(etat):
    res = {}
    for rome in ("M1101", "M1102"):
        for dep in CFG["departements"]:
            for p in range(0, 200, 20):
                html = appel(f"https://candidat.francetravail.fr/offres/recherche?rome={rome}&lieux={dep}D&offresPartenaires=true&range={p}-{p + 19}&tri=1")
                lot = [o for o in lire_france_travail(html) if o["id"] not in res]
                res.update((o["id"], o) for o in lot)
                if len(lot) < 15:
                    break
    if not res:
        raise RuntimeError("aucune annonce lue, la page a peut-être changé")
    return len(res), completer(res.values(), etat, fiche_france_travail)


# ---------- Jobijoba (France et Belgique) et Meteojob ----------
JJ = re.compile(r"/annonce/\d+/([0-9a-f]{32})")
MJ = re.compile(r"/jobs/(\d{6,})")


def _ville(textes, pays):
    """Première mention d'une ville connue dans la carte, quand la fiche ne la donne pas."""
    for t in textes:
        n = norm(re.sub(r"\(?\d{2,5}\)?", " ", t))
        if len(t) < 45 and (re.match(r"paris\b", n) or (n, pays) in COMMUNES):
            return re.sub(r"\s*\((\d{2})\)", r" - \1", t)
    return ""


def lire_cartes(html, motif, base, prefixe, pays="FR", ref=None):
    return [dict(id=prefixe + i, titre=t, entreprise="", ville=_ville([x for x in tx if x != t], pays), pays=pays, salaire="", note="", url=url,
                 contrat=next((x for x in tx if CONTRAT.search(norm(x)) and len(x) < 30 and norm(x) != norm(t)), ""),
                 publiee=next((d for x in tx if len(x) < 40 and (d := age(x, ref))), None))
            for i, url, t, tx in cartes(html, motif, base)]


def fiche_web(o):
    x = fiche_jsonld(appel(o["url"]))
    return depuis_jsonld(x) if x else {}


def pages(urls, motif, base, prefixe, etat, pays="FR"):
    res, echecs = {}, 0
    for u in urls:
        try:
            for o in lire_cartes(appel(u), motif, base, prefixe, pays):
                res.setdefault(o["id"], o)
        except HTTPError:
            echecs += 1
    if not res:
        raise RuntimeError("aucune annonce lue, la page a peut-être changé")
    # sans ville lue dans la fiche, on ne peut pas situer l'offre : elle est écartée au tri
    return len(res), completer(res.values(), etat, fiche_web)


def jobijoba(etat):
    v = ("Lille", "Roubaix", "Tourcoing", "Villeneuve-d'Ascq", "Valenciennes", "Douai", "Cambrai", "Dunkerque", "Arras", "Lens", "Béthune", "Hazebrouck", "Paris")
    return pages(["https://www.jobijoba.com/fr/emploi/Acheteur/" + quote(x) for x in v], JJ, "https://www.jobijoba.com", "jj-", etat)


def jobijoba_be(etat):
    v = ("Hainaut", "Tournai", "Mouscron", "Courtrai", "Ath", "Ypres", "Comines")
    return pages([f"https://www.jobijoba.be/emploi/offres-emploi-Acheteur/{x}.html" for x in v], JJ, "https://www.jobijoba.be", "jj-", etat, "BE")


def meteojob(etat):
    v = ("Lille (59)", "Valenciennes (59)", "Dunkerque (59)", "Arras (62)", "Béthune (62)", "Paris (75)")
    return pages([f"https://www.meteojob.com/jobs?what={m}&where={quote(x)}" for x in v for m in ("Acheteur", "Acheteuse", "Responsable%20achats")],
                 MJ, "https://www.meteojob.com", "mj-", etat)


# ---------- Emploi territorial (mairies, départements, agglomérations) ----------
ET_ = re.compile(r"/offre/(o\d+)")
DEPS = {"nord": "59", "pas de calais": "62", "somme": "80", "aisne": "02", "paris": "75", "seine saint denis": "93"}


def lire_territorial(html, ref=None):
    res = []
    for i, url, titre, tx in cartes(html, ET_, "https://www.emploi-territorial.fr"):
        n = [norm(t) for t in tx]
        m = next((m for t in n if len(t) < 90 and t != norm(titre) and (m := re.search(r"\b(%s)( \d\d)?$" % "|".join(DEPS), t))), None)
        dep = DEPS[m[1]] if m else ""
        ent = next((t for t in tx if re.match(r"(mairie|ville|commune|departement|region|communaute|metropole|centre|syndicat|sdis|office|ccas|agglo)", norm(t))), "")
        ent = re.sub(r"\s*\([^)]*\)$", "", ent)
        ville = re.sub(r"^(mairie|ville|commune|centre hospitalier|communaute \w+( d agglomeration)?|syndicat \w+)\s+(de |d |du |des )?(la |le |l )?", "", norm(ent))
        res.append(dict(id="et-" + i, titre=titre, entreprise=ent, ville=f"{ville.title()} - {dep}" if dep else "", dep=dep, contrat="Fonctionnaire", salaire="",
                        note="Vérifier si le poste est ouvert aux contractuels", publiee=next((d for t in tx if "publi" in norm(t) or norm(t).startswith("il y a") if (d := age(t, ref))), None), url=url))
    return res


def territorial(etat):
    r = lire_territorial(appel("https://www.emploi-territorial.fr/rechercher?adv-search=acheteur"))
    if not r:
        raise RuntimeError("aucune annonce lue, la page a peut-être changé")
    return len(r), r


# ---------- Le Forem : données ouvertes de l'emploi en Wallonie ----------
def lire_forem(d):
    res = []
    for o in d.get("results") or []:
        def c(*noms):
            for n in noms:
                v = o.get(n)
                v = v[0] if isinstance(v, list) and v else v
                if v:
                    return v
            return ""
        pos = c("lieuxtravailgeo")
        pos = (pos["lat"], pos["lon"]) if isinstance(pos, dict) and "lat" in pos else None
        num = str(c("numerooffreforem", "referenceexterne"))
        if num:
            res.append(dict(id="fo-" + num, titre=str(c("titreoffre")), entreprise=str(c("nomemployeur")), ville=str(c("lieuxtravaillocalite")).title(), pos=pos,
                            pays="BE", contrat=str(c("typecontrat")), salaire="", publiee=jour(c("datedebutdiffusion")), note="",
                            url=str(c("url")) or "https://www.leforem.be/recherche-offres/offre-detail/" + quote(num)))
    return res


def forem(etat):
    res = []
    for mot in ("acheteur", "acheteuse", "buyer", "achats"):
        res += lire_forem(json.loads(appel("https://leforem-digitalwallonia.opendatasoft.com/api/explore/v2.1/catalog/datasets/offres-d-emploi-forem/records?limit=100&where="
                                           + quote(f'search(titreoffre,"{mot}")'))))
    return len(res), res


# ---------- Pages carrières des entreprises, par leurs API publiques ----------
FRANCE = {"fr", "fra", "france"}
BELG = {"be", "bel", "belgium", "belgique", "belgie"}


def _pays(v):
    v = norm(v)
    return "FR" if v in FRANCE else "BE" if v in BELG else ""


def _libre(texte):
    """« Lille, Hauts-de-France, France » -> (ville, pays) ; sans pays écrit, on ne devine pas."""
    bouts = [b.strip() for b in re.split(r"[,;|/]| - ", str(texte or "")) if b.strip()]
    p = next((x for x in map(_pays, bouts) if x), "")
    return (bouts[0] if bouts else "", p)


def _js(u):
    return json.loads(appel(u, 0))


def _tx(n, tag):
    return next(((c.text or "").strip() for c in n if c.tag == tag or c.tag.endswith("}" + tag)), "")


def smartrecruiters(s):
    for mot in ("acheteur", "achats", "buyer"):
        for j in _js(f"https://api.smartrecruiters.com/v1/companies/{s}/postings?limit=100&q={mot}").get("content", []):
            l = j.get("location") or {}
            t = (j.get("typeOfEmployment") or {}).get("label", "")
            yield j["name"], l.get("city"), _pays(l.get("country")), f"https://jobs.smartrecruiters.com/{s}/{j['id']}", j.get("releasedDate"), t
        time.sleep(.4)


def recruitee(s):
    for j in _js(f"https://{s}.recruitee.com/api/offers/")["offers"]:
        yield j["title"], j.get("city"), _pays(j.get("country_code") or j.get("country")), j.get("careers_url"), j.get("published_at"), j.get("employment_type_code") or ""


def teamtailor(s):
    for j in ET.fromstring(appel(f"https://{s}.teamtailor.com/jobs.rss", 0)).iter("item"):
        lieux = [(_tx(l, "city"), _pays(_tx(l, "country"))) for l in j.iter() if l.tag.endswith("}location")] or [("", "")]
        for v, p in lieux:
            yield _tx(j, "title"), v, p, _tx(j, "link"), _tx(j, "pubDate"), ""


def lever(s):
    for j in _js(f"https://api.lever.co/v0/postings/{s}?mode=json"):
        c = j.get("categories") or {}
        v, p = _libre(c.get("location"))
        yield j["text"], v, _pays(j.get("country")) or p, j["hostedUrl"], j.get("createdAt"), c.get("commitment") or ""


def greenhouse(s):
    for j in _js(f"https://boards-api.greenhouse.io/v1/boards/{s}/jobs")["jobs"]:
        yield j["title"], *_libre((j.get("location") or {}).get("name")), j["absolute_url"], j.get("first_published") or j.get("updated_at"), ""


def ashby(s):
    for j in _js(f"https://api.ashbyhq.com/posting-api/job-board/{s}")["jobs"]:
        yield j["title"], *_libre(j.get("location")), j["jobUrl"], j.get("publishedAt"), j.get("employmentType") or ""


def workable(s):
    for j in _js(f"https://apply.workable.com/api/v1/widget/accounts/{s}")["jobs"]:
        yield j["title"], j.get("city"), _pays(j.get("country")), j.get("url") or j.get("shortlink"), j.get("published_on"), j.get("employment_type") or ""


def personio(s):
    for j in ET.fromstring(appel(f"https://{s}.jobs.personio.de/xml", 0)).iter("position"):
        yield _tx(j, "name"), *_libre(_tx(j, "office")), f"https://{s}.jobs.personio.de/job/{_tx(j, 'id')}", _tx(j, "createdAt"), _tx(j, "employmentType")


ATS = {f.__name__: f for f in (smartrecruiters, recruitee, teamtailor, lever, greenhouse, ashby, workable, personio)}
CONTRAT_ATS = re.compile(r"intern|stage|trainee|apprenti|alternan|temporary|fixed.?term|cdd|cdi|permanent|freelance|contractor", re.I)


def _systeme(nom, liste, etat, tranche, budget, sortie, bilan):
    """Relit à chaque passage les entreprises qui recrutent près d'ici, puis avance d'une tranche dans la liste complète."""
    fin, e = time.time() + budget, etat.setdefault("ats", {}).setdefault(nom, {"rang": 0, "suivies": []})
    noms = dict(liste)
    slugs = [s for s, _ in liste]
    a_lire = [s for s in e["suivies"] if s in noms]
    mi_temps = time.time() + budget / 2
    lus, debut, avance = 0, e["rang"], 0
    suite = [slugs[(e["rang"] + n) % len(slugs)] for n in range(min(tranche, len(slugs)))]
    for n, s in [(0, s) for s in a_lire] + [(n, s) for n, s in enumerate(suite, 1)]:
        if n and s in a_lire:  # déjà lue dans la première partie
            avance = n
            continue
        if time.time() > fin:
            break
        if not n and time.time() > mi_temps:
            continue
        avance = max(avance, n)
        try:
            garder = False
            for titre, ville, pays, url, pub, c in ATS[nom](quote(s, safe="")):
                if not (titre and pays and url):
                    continue
                bon = metier_ok(titre)
                garder = garder or proche(ville, pays) or bon and zone(ville, pays=pays) is not None
                if bon:
                    m = CONTRAT_ATS.search(str(c))
                    c = {"intern": "Stage", "trainee": "Stage", "temporary": "CDD", "contractor": "Freelance"}.get(m[0].lower(), m[0]) if m else ""
                    sortie.append(dict(id=f"at-{nom}-{url.rstrip('/').split('/')[-1][:60]}", titre=titre, entreprise=noms[s] or s, ville=str(ville or ""), pays=pays,
                                       contrat=c, salaire="", publiee=jour(pub), note="", url=url))
            if garder and s not in e["suivies"]:
                e["suivies"].append(s)
            lus += 1
        except Bloque as x:
            if "429" in str(x) or nom in ("smartrecruiters", "lever", "greenhouse", "ashby", "workable"):
                bilan.append(f"{nom} arrêté ({x})")
                break
        except (HTTPError, URLError, ValueError, KeyError, TypeError, ET.ParseError, TimeoutError, OSError):
            pass
        time.sleep(1)
    e["rang"] = (debut + avance) % len(slugs)
    bilan.append(f"{nom} {lus}")


def entreprises(etat):
    listes = {}
    with open(Path(__file__).parent / "entreprises.csv", encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            listes.setdefault(r["ats"], []).append((r["slug"], r["nom"]))
    sortie, bilan = [], []
    with ThreadPoolExecutor(8) as ex:
        list(ex.map(lambda n: _systeme(n, listes[n], etat, 400, CFG["budget_entreprises_s"], sortie, bilan), listes))
    return f"{len(sortie)} (pages lues : {', '.join(sorted(bilan))})", sortie


SOURCES = {"France Travail et partenaires": france_travail, "Jobijoba France": jobijoba, "Jobijoba Belgique": jobijoba_be, "Meteojob": meteojob,
           "Emploi territorial": territorial, "Le Forem": forem, "Pages carrières": entreprises}
