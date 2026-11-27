"""
Discuter avec Pepper AU CLAVIER (sans robot, sans micro).
Même logique que pepper_autonome.py : dialogue.py + base ESIEE-IT.

Lancement (PowerShell, dans le dossier du projet) :
    pepper\\Scripts\\python.exe chat_texte.py

Commandes :
    /sources   afficher ou masquer les passages utilisés
    /nouveau   nouvelle conversation (oublie le profil)
    /quitter   quitter (ou Ctrl+C)
"""

import sys

from dialogue import Dialogue, corriger_transcription

try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stdin.reconfigure(encoding="utf-8")
except Exception:
    pass

GRIS, VERT, BLEU, FIN = "\033[90m", "\033[92m", "\033[96m", "\033[0m"


def main():
    afficher_sources = True
    journal = lambda *a: print(GRIS + " ".join(str(x) for x in a) + FIN) if afficher_sources else None

    print("Chargement de la base ESIEE-IT...")
    dialogue = Dialogue(journal=lambda *a: journal(*a))
    print("\nPepper est prêt. Écris ta question (/quitter pour sortir, "
          "/nouveau pour recommencer, /sources pour masquer les sources).\n")

    while True:
        try:
            question = input(VERT + "Vous : " + FIN).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not question:
            continue
        commande = question.lower()
        if commande in ("/quitter", "/q", "quit", "exit"):
            break
        if commande == "/nouveau":
            dialogue.reinitialiser()
            print(GRIS + "(nouvelle conversation)" + FIN)
            continue
        if commande == "/sources":
            afficher_sources = not afficher_sources
            print(GRIS + "(sources {})".format("affichées" if afficher_sources else "masquées") + FIN)
            continue

        try:
            res = dialogue.repondre(corriger_transcription(question))
        except Exception as e:
            print("Erreur (Ollama est-il lancé ?) :", e)
            continue
        print(BLEU + "Pepper : " + FIN + res["reponse"])
        print(GRIS + "({} mots, {:.1f} s)".format(len(res["reponse"].split()),
                                                 res["temps"]["total"]) + FIN + "\n")
    print("Au revoir !")


if __name__ == "__main__":
    main()
