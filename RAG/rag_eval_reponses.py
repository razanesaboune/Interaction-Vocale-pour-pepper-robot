"""
Évaluation des RÉPONSES de Pepper (chaîne complète : reformulation,
recherche, Ollama, nettoyage pour la voix), sans robot.

Conversations : eval/conversations.json (profils variés, plusieurs tours).
Pour chaque réponse :
  - exacte    : contient les informations attendues ;
  - fidèle    : chaque nombre cité figure dans les passages fournis ou la
                conversation (détecte les chiffres inventés) ;
  - concise   : au plus « max_mots » mots (Pepper parle à voix haute) ;
  - propre    : aucun mot interdit (renvoi vers un document, lien, liste…).

    python rag_eval_reponses.py                     # configuration complète
    python rag_eval_reponses.py --comparer          # sans RAG / RAG seul / reformulation LLM / règles
"""

import json
import re
import sys
from collections import Counter
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))
from dialogue import Dialogue, corriger_transcription  # noqa: E402
from rag_commun import EVAL_DIR, KB_DIR, normaliser_texte  # noqa: E402

FICHIER = EVAL_DIR / "conversations.json"
SORTIE = KB_DIR / "evaluation_reponses.json"


def norm(t):
    return normaliser_texte(t).replace("’", " ")


def nombres(texte):
    """Nombres d'au moins 2 chiffres (« 6 800 », « 2026 », « 75 »)."""
    trouves = re.findall(r"\d[\d  .,]*\d|\d{2,}", texte)
    return {re.sub(r"[  .,]", "", n) for n in trouves if len(re.sub(r"\D", "", n)) >= 2}


def evaluer_tour(tour, res, conversation_texte, cfg):
    rep = norm(res["reponse"])
    manquants = [g for g in tour.get("attendu", [])
                 if not any(norm(a) in rep for a in g)]
    interdits = [m for m in cfg["interdit_global"] + tour.get("interdit", [])
                 if norm(m) in rep]
    base = re.sub(r"[  .,]", "", res["contexte"] + " " + conversation_texte)
    # En culture générale il n'y a pas de source : pas de contrôle des nombres.
    inventes = ([] if res.get("mode") in ("general", "conversation", "sujet")
                else [n for n in nombres(res["reponse"]) if n not in base])
    bon_mode = tour.get("mode") in (None, res.get("mode"))
    mots = len(res["reponse"].split())
    return {
        "exacte": not manquants and bon_mode, "fidele": not inventes,
        "mode": res.get("mode"), "mode_attendu": tour.get("mode"),
        "concise": mots <= cfg["max_mots"], "propre": not interdits,
        "mots": mots, "manquants": manquants, "nombres_inventes": inventes,
        "interdits": interdits,
    }


def lancer(cfg, rag=True, reformuler=True, afficher=True):
    dialogue = Dialogue(rag=rag, reformuler=reformuler, journal=None)
    lignes = []
    for conv in cfg["conversations"]:
        dialogue.reinitialiser()
        historique = ""
        if afficher:
            print(f"\n### {conv['profil']}")
        for tour in conv["tours"]:
            question = corriger_transcription(tour["question"])
            res = dialogue.repondre(question)
            historique += " " + question
            ev = evaluer_tour(tour, res, historique, cfg)
            historique += " " + res["reponse"]
            lignes.append({"profil": conv["profil"], "question": tour["question"],
                           "requete": res["requete"], "reponse": res["reponse"],
                           "temps": res["temps"]["total"], **ev})
            if afficher:
                drap = "".join(["✓" if ev["exacte"] else "✗", "F" if ev["fidele"] else "!",
                                "C" if ev["concise"] else "L"])
                print(f"[{drap}] Q : {tour['question']}   ({res.get('mode')})")
                if res["requete"] != question:
                    print(f"       recherche : {res['requete']}")
                print(f"       R ({ev['mots']} mots, {res['temps']['total']:.1f} s) : {res['reponse']}")
                if ev["manquants"]:
                    print(f"       manque : {ev['manquants']}")
                if ev["mode_attendu"] and ev["mode"] != ev["mode_attendu"]:
                    print(f"       mauvais aiguillage : {ev['mode']} au lieu de {ev['mode_attendu']}")
                if ev["nombres_inventes"]:
                    print(f"       nombres non trouvés dans les sources : {ev['nombres_inventes']}")
    return lignes


def resume(lignes):
    n = len(lignes)
    r = {k: round(sum(l[k] for l in lignes) / n, 3) for k in ("exacte", "fidele", "concise", "propre")}
    r["parfaite"] = round(sum(l["exacte"] and l["fidele"] and l["concise"] and l["propre"]
                              for l in lignes) / n, 3)
    r["mots_moyen"] = round(sum(l["mots"] for l in lignes) / n, 1)
    r["temps_moyen_s"] = round(sum(l["temps"] for l in lignes) / n, 2)
    r["tours"] = n
    return r


def main():
    cfg = json.loads(FICHIER.read_text(encoding="utf-8"))
    configs = ([("sans RAG", False, False), ("RAG seul", True, False),
                ("RAG + reformul. LLM", True, "llm"), ("RAG + règles", True, True)]
               if "--comparer" in sys.argv else [("RAG + règles", True, True)])
    sortie = {}
    for nom, rag, ref in configs:
        print(f"\n{'=' * 70}\n{nom}\n{'=' * 70}")
        lignes = lancer(cfg, rag, ref, afficher=(nom == configs[-1][0]))
        sortie[nom] = {"resume": resume(lignes), "details": lignes}
    print("\n" + "=" * 70)
    print(f"{'configuration':22s} exacte fidèle concise propre parfaite  mots  temps")
    for nom, s in sortie.items():
        r = s["resume"]
        print(f"{nom:22s} {r['exacte']:.2f}   {r['fidele']:.2f}   {r['concise']:.2f}    "
              f"{r['propre']:.2f}   {r['parfaite']:.2f}    {r['mots_moyen']:4.1f}  {r['temps_moyen_s']:.1f} s")
    SORTIE.write_text(json.dumps(sortie, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
