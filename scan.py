"""Un passage : lit les sources, trie, met à jour site/offres.json et site/maj.json."""
import json, os, re, sys
from datetime import date, datetime
from pathlib import Path

from filtre import CFG, cle, contrat, metier_ok, norm, propre, type_achat, zone
from sources import PARIS, SOURCES, aujourdhui, encore_ouverte

SITE = Path(__file__).parent / "site"


def convertir(b, jour):
    """Annonce brute -> offre affichée, ou None si elle ne correspond pas."""
    if not metier_ok(b["titre"]) or not str(b["url"]).startswith("https://"):
        return None
    c = contrat(b["contrat"])
    z = zone(b["ville"], b.get("pos"), b.get("pays", "FR"))
    pub = b["publiee"] or jour
    if c is None or z is None or (jour - pub).days > CFG["age_max_jours"]:
        return None
    e = norm(b["entreprise"])
    conseil = c == "Freelance" or "consultant" in norm(b["titre"]) or any(re.search(rf"\b{x}\b", e) for x in CFG["cabinets_conseil"])
    note = b["note"] or ("À la limite de l'heure de route" if z[2] == 60 else "")
    return dict(id=b["id"], titre=propre(b["titre"]), entreprise=b["entreprise"], ville=re.sub(r"\s*-\s*\d{2,3}$", "", b["ville"]),
                zone=z[0], depuis=z[1], minutes=z[2], contrat=c, type=type_achat(b["titre"]), salaire=b["salaire"],
                publiee=pub.isoformat(), vue=jour.isoformat(), conseil=conseil, note=note, url=b["url"])


def fusionner(anciennes, trouvees, jour, ouverte=encore_ouverte, max_verif=12):
    """Garde les anciennes, ajoute les nouvelles, retire les fermées et les trop vieilles."""
    liste = {o["id"]: dict(o) for o in anciennes}
    cles = {cle(o): i for i, o in liste.items()}
    nouvelles = 0
    for o in trouvees:
        i = o["id"] if o["id"] in liste else cles.get(cle(o))
        if i:
            liste[i]["revue"] = jour.isoformat()
        else:
            liste[o["id"]] = {**o, "revue": jour.isoformat()}
            cles[cle(o)] = o["id"]
            nouvelles += 1
    a_voir = sorted((o for o in liste.values() if "hellowork.com" in o["url"] and o.get("revue", o["vue"]) < jour.isoformat()
                     and o.get("verif", "") < jour.isoformat()), key=lambda o: o.get("verif", ""))
    for o in a_voir[:max_verif]:
        try:
            if not ouverte(o["url"]):
                del liste[o["id"]]
                continue
        except Exception as e:  # réseau : on garde l'offre
            print("vérification impossible :", e)
            break
        o["verif"] = jour.isoformat()
    garde = [o for o in liste.values() if (jour - date.fromisoformat(o["publiee"])).days <= CFG["age_max_jours"]
             # sources sans page à vérifier : retirée après 7 jours sans la revoir
             and not (re.match(r"(apec|ft|adz)-", o["id"]) and (jour - date.fromisoformat(o.get("revue", o["vue"]))).days > 7)]
    garde.sort(key=lambda o: (o["publiee"], o["id"]), reverse=True)
    return garde, nouvelles


def main():
    jour, brutes, bilan, ok = aujourdhui(), [], [], 0
    for nom, lire in SOURCES.items():
        try:
            r = lire()
            if r is None:
                bilan.append(f"{nom} : pas de clé, source ignorée")
                continue
            ok += 1
            brutes += r
            bilan.append(f"{nom} : {len(r)} annonces lues")
        except Exception as e:
            bilan.append(f"{nom} : ÉCHEC, {type(e).__name__} {e}")
    trouvees = [o for b in brutes if (o := convertir(b, jour))]
    f = SITE / "offres.json"
    offres, nouvelles = fusionner(json.loads(f.read_text()), trouvees, jour) if ok else (None, 0)
    if ok:
        f.write_text("[\n" + ",\n".join(json.dumps(o, ensure_ascii=False) for o in offres) + "\n]\n")
        (SITE / "maj.json").write_text(json.dumps({"maj": datetime.now(PARIS).isoformat(timespec="minutes")}) + "\n")
        bilan.append(f"{len(trouvees)} correspondent, {nouvelles} nouvelles, {len(offres)} affichées")
    print("\n".join(bilan))
    if s := os.getenv("GITHUB_STEP_SUMMARY"):
        Path(s).write_text("\n".join("- " + b for b in bilan))
    if not ok:
        sys.exit("Aucune source n'a répondu : la liste n'a pas été touchée.")


if __name__ == "__main__":
    main()
