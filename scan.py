"""Un passage : lit les sources, trie, met à jour site/offres.json et site/maj.json."""
import json, os, re, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path

from filtre import CFG, cle, contrat, metier_ok, norm, propre, type_achat, zone
from sources import PARIS, SOURCES, aujourdhui

ICI = Path(__file__).parent
SITE = ICI / "site"


def e_norm(b):
    return norm(b["entreprise"] + " " + b["ville"])


def convertir(b, jour):
    """Annonce brute -> offre affichée, ou None si elle ne correspond pas."""
    if not metier_ok(b["titre"]) or not str(b["url"]).startswith("https://"):
        return None
    c = contrat(b["contrat"])
    z = zone(b["ville"], b.get("pos"), b.get("pays", "FR"))
    if z is None and b.get("dep") in ("59", "62") and not re.search(r"dunkerque|boulogne|maubeuge|calais|montreuil|avesn", e_norm(b)):
        z = ("Lille", "Lille", None) if b["dep"] == "59" else ("Arras", "Arras", None)
    pub = b["publiee"] or jour
    if c is None or z is None or (jour - pub).days > CFG["age_max_jours"]:
        return None
    e = norm(b["entreprise"])
    conseil = c == "Freelance" or "consultant" in norm(b["titre"]) or any(re.search(rf"\b{x}\b", e) for x in CFG["cabinets_conseil"])
    note = b["note"] or ("À la limite de l'heure de route" if z[2] == 60 else "")
    return dict(id=b["id"], titre=propre(b["titre"]), entreprise=b["entreprise"] or "Entreprise non précisée", ville=re.sub(r"\s*-\s*\d{2,3}$", "", b["ville"]),
                zone=z[0], depuis=z[1], minutes=z[2], contrat=c, type=type_achat(b["titre"]), salaire=b["salaire"],
                publiee=pub.isoformat(), vue=jour.isoformat(), conseil=conseil, note=note, url=b["url"])


def jumelle(o, liste):
    """Même offre vue ailleurs : même entreprise et titre très proche dans la même ville."""
    t, e, v = (set(x.split()) if n == 0 else x for n, x in enumerate(cle(o)))
    for i, x in liste.items():
        t2, e2, v2 = cle(x)
        if e and e2 and "non precisee" not in e and "confidentielle" not in e and (e == e2 or min(len(e), len(e2)) > 3 and (e in e2 or e2 in e)) and (v == v2 or not v or not v2):
            t2 = set(t2.split())
            if t and t2 and len(t & t2) / len(t | t2) >= .6:
                return i
    return None


# jours sans revoir l'offre avant de la considérer fermée ; Jobijoba et Meteojob ne montrent que leurs premières pages
OUBLI = {"ft": 3, "fo": 3, "et": 10, "jj": 12, "mj": 12, "at": 5}


def fusionner(anciennes, trouvees, jour, muettes=()):
    """Garde les anciennes, ajoute les nouvelles, retire les fermées et les trop vieilles.

    muettes : préfixes des sources en panne aujourd'hui, dont les offres ne sont pas pénalisées."""
    liste, nouvelles = {o["id"]: dict(o) for o in anciennes}, 0
    for o in trouvees:
        i = o["id"] if o["id"] in liste else jumelle(o, liste)
        if i:
            liste[i]["revue"], liste[i]["par"] = jour.isoformat(), o["id"].split("-")[0]
        else:
            liste[o["id"]] = {**o, "revue": jour.isoformat(), "par": o["id"].split("-")[0]}
            nouvelles += 1

    def ouverte(o):
        if (jour - date.fromisoformat(o["publiee"])).days > CFG["age_max_jours"]:
            return False
        p = o.get("par")
        return not p or p in muettes or (jour - date.fromisoformat(o["revue"])).days <= OUBLI[p]
    garde = [o for o in liste.values() if ouverte(o)]
    garde.sort(key=lambda o: (o["publiee"], o["id"]), reverse=True)
    return garde, nouvelles


PREFIXE = {"France Travail et partenaires": "ft", "Jobijoba France": "jj", "Jobijoba Belgique": "jj", "Meteojob": "mj", "Emploi territorial": "et",
           "Le Forem": "fo", "Pages carrières": "at"}


def main():
    jour, trouvees, bilan, muettes = aujourdhui(), [], [], set()
    fe = ICI / "etat.json"
    etat = json.loads(fe.read_text()) if fe.exists() else {}
    with ThreadPoolExecutor(len(SOURCES)) as ex:  # un fil par site : chaque site ne voit qu'une demande à la fois
        futurs = {nom: ex.submit(lire, etat) for nom, lire in SOURCES.items()}
    for nom, futur in futurs.items():
        try:
            n, brutes = futur.result()
            bonnes = [o for b in brutes if (o := convertir(b, jour))]
            trouvees += bonnes
            bilan.append(f"{nom} : {n} annonces lues, {len(bonnes)} retenues")
        except Exception as e:
            muettes.add(PREFIXE[nom])
            bilan.append(f"{nom} : ÉCHEC, {type(e).__name__} {str(e)[:200]}")
    ok = len(muettes) < len(set(PREFIXE.values()))
    if ok:
        f = SITE / "offres.json"
        offres, nouvelles = fusionner(json.loads(f.read_text()), trouvees, jour, muettes)
        f.write_text("[\n" + ",\n".join(json.dumps(o, ensure_ascii=False) for o in offres) + "\n]\n")
        (SITE / "maj.json").write_text(json.dumps({"maj": datetime.now(PARIS).isoformat(timespec="minutes")}) + "\n")
        limite = (jour - timedelta(days=60)).isoformat()
        etat["fiches"] = {k: v for k, v in etat.get("fiches", {}).items() if v["vu"] >= limite}
        fe.write_text(json.dumps(etat, ensure_ascii=False, separators=(",", ":")))
        if os.getenv("GITHUB_ACTIONS"):
            subprocess.run(["git", "add", "etat.json"], cwd=ICI, check=False)
        bilan.append(f"{nouvelles} nouvelles, {len(offres)} offres affichées")
    print("\n".join(bilan))
    if s := os.getenv("GITHUB_STEP_SUMMARY"):
        Path(s).write_text("\n".join("- " + b for b in bilan))
    if not ok:
        sys.exit("Aucune source n'a répondu : la liste n'a pas été touchée.")


if __name__ == "__main__":
    main()
