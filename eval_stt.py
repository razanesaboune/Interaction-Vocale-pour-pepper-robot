"""
Comparaison de variantes audio pour la reconnaissance vocale (Whisper),
sur les vraies prises enregistrées par pepper_autonome.py (enregistrements/).

Variantes testées pour chaque prise (4 canaux, 16 kHz) :
  meilleur        : micro où la voix dépasse le plus son bruit (mode actuel)
  avant           : micro avant seul (ancien mode)
  gauche          : micro gauche seul (le moins bruyant au repos)
  moyenne         : moyenne des 4 micros
  moyenne_filtre  : moyenne + réduction du bruit (filtre de Wiener)
  meilleur_filtre : meilleur micro + réduction du bruit

Le bruit est estimé sur le début de la prise (pré-enregistrement de 0,5 s
avant que la personne parle). Chaque variante est envoyée au serveur Whisper
(qui doit tourner) ; on compare le nombre de phrases comprises et la
confiance, et, si une référence est donnée (enregistrements/references.csv :
fichier;texte_reel), le taux d'erreur par mot (WER).

    pepper\\Scripts\\python.exe eval_stt.py
"""

import csv
import io
import os
import re
import sys
import unicodedata
import wave

import numpy as np
import requests

DOSSIER = "enregistrements"
URL = "http://127.0.0.1:5000/transcribe"
FREQ = 16000
SORTIE = os.path.join("mesures", "evaluation_stt.csv")


# ----------------------------------------------------------- audio
def lire_prise(chemin):
    with wave.open(chemin) as w:
        n_canaux = w.getnchannels()
        x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(np.float32) / 32768
    return x.reshape(-1, n_canaux).T                        # (4, n)


def puissance_bruit(c, duree=0.4):
    debut = c[:int(duree * FREQ)]
    return float(np.mean(debut ** 2)) + 1e-12


def meilleur_micro(canaux):
    snr = [np.mean(c ** 2) / puissance_bruit(c) for c in canaux]
    return canaux[int(np.argmax(snr))]


def filtre_wiener(x, duree_bruit=0.4, n_fft=512, pas=128, plancher=0.12):
    """Réduction du bruit stationnaire (ventilateur) par filtre de Wiener.

    Le spectre du bruit est appris sur le début de la prise (avant la voix).
    Gain par fréquence = max(1 - bruit/signal, plancher), lissé dans le temps.
    """
    fenetre = np.hanning(n_fft).astype(np.float32)
    n_trames = 1 + (len(x) - n_fft) // pas
    if n_trames < 4:
        return x
    trames = np.stack([x[i * pas:i * pas + n_fft] * fenetre for i in range(n_trames)])
    spectre = np.fft.rfft(trames, axis=1)
    puissance = np.abs(spectre) ** 2
    n_bruit = max(1, int(duree_bruit * FREQ - n_fft) // pas + 1)
    bruit = np.mean(puissance[:n_bruit], axis=0) + 1e-12
    gain = np.maximum(1 - bruit / (puissance + 1e-12), plancher)
    # Lissage du gain dans le temps (moins de « bruit musical »).
    for i in range(1, len(gain)):
        gain[i] = 0.6 * gain[i] + 0.4 * gain[i - 1]
    trames_f = np.fft.irfft(spectre * gain, n=n_fft, axis=1) * fenetre
    y = np.zeros(len(x), dtype=np.float32)
    norme = np.zeros(len(x), dtype=np.float32)
    for i in range(n_trames):
        y[i * pas:i * pas + n_fft] += trames_f[i]
        norme[i * pas:i * pas + n_fft] += fenetre ** 2
    return y / np.maximum(norme, 1e-3)


VARIANTES = {
    "meilleur": lambda c: meilleur_micro(c),
    "avant": lambda c: c[2],
    "gauche": lambda c: c[0],
    "moyenne": lambda c: c.mean(axis=0),
    "moyenne_filtre": lambda c: filtre_wiener(c.mean(axis=0)),
    "meilleur_filtre": lambda c: filtre_wiener(meilleur_micro(c)),
}


def en_wav(signal):
    """Même amplification que pepper_autonome.py (crête à 0,9, gain ≤ x20)."""
    crete = float(np.max(np.abs(signal))) if len(signal) else 0.0
    if crete > 0:
        signal = signal * min(0.9 / crete, 20.0)
    tampon = io.BytesIO()
    with wave.open(tampon, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(FREQ)
        f.writeframes((np.clip(signal, -1, 1) * 32767).astype("<i2").tobytes())
    return tampon.getvalue()


def transcrire(signal, vocabulaire=None):
    donnees = {"vocabulaire": vocabulaire} if vocabulaire else None
    r = requests.post(URL, files={"audio": ("prise.wav", en_wav(signal), "audio/wav")},
                      data=donnees, timeout=120)
    r.raise_for_status()
    j = r.json()
    return j.get("text", "").strip(), j.get("confiance")


# -------------------------------------------------------------- WER
def mots(texte):
    t = unicodedata.normalize("NFD", texte.lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    return re.findall(r"[a-z0-9]+", t.replace("'", " "))


def wer(reference, hypothese):
    r, h = mots(reference), mots(hypothese)
    d = np.arange(len(h) + 1)
    for i in range(1, len(r) + 1):
        precedent, d[0] = d[0], i
        for j in range(1, len(h) + 1):
            courant = min(d[j] + 1, d[j - 1] + 1, precedent + (r[i - 1] != h[j - 1]))
            precedent, d[j] = d[j], courant
    return d[len(h)] / max(len(r), 1)


# ------------------------------------------------------------- main
def comparer_vocabulaire(fichiers, references):
    """Meilleur micro, avec 3 réglages de l'indice de vocabulaire Whisper."""
    reglages = ["complet", "contexte", "aucun"]
    fichiers = [f for f in fichiers if f in references]
    print("Comparaison du vocabulaire sur {} prises avec référence\n".format(len(fichiers)))
    erreurs = {r: [] for r in reglages}
    for nom in fichiers:
        signal = meilleur_micro(lire_prise(os.path.join(DOSSIER, nom)))
        print(nom, "| réf :", references[nom])
        for r in reglages:
            texte, conf = transcrire(signal, r)
            erreurs[r].append(wer(references[nom], texte))
            print("   {:<9s} {}".format(r, texte or "—"))
    print("\n{:<10s} {:>8s} {:>18s}".format("réglage", "WER", "phrases parfaites"))
    for r in reglages:
        e = erreurs[r]
        print("{:<10s} {:>7.1%} {:>12d}/{:<3d}".format(r, sum(e) / len(e),
                                                       sum(x == 0 for x in e), len(e)))


def main():
    fichiers = sorted(f for f in os.listdir(DOSSIER) if f.endswith(".wav"))
    references = {}
    chemin_ref = os.path.join(DOSSIER, "references.csv")
    if os.path.exists(chemin_ref):
        with open(chemin_ref, encoding="utf-8") as f:
            for ligne in csv.DictReader(f, delimiter=";"):
                if ligne.get("texte_reel", "").strip():
                    references[ligne["fichier"]] = ligne["texte_reel"].strip()
    print("{} prises, {} avec référence\n".format(len(fichiers), len(references)))
    if "--vocabulaire" in sys.argv:
        return comparer_vocabulaire(fichiers, references)

    resultats = []
    for nom in fichiers:
        canaux = lire_prise(os.path.join(DOSSIER, nom))
        ligne = {"fichier": nom, "reference": references.get(nom, "")}
        print(nom, ("| réf : " + ligne["reference"]) if ligne["reference"] else "")
        for v, f in VARIANTES.items():
            texte, conf = transcrire(f(canaux))
            ligne[v] = texte
            ligne[v + "_conf"] = conf
            print("   {:<16s} {:>6s}  {}".format(v, "" if conf is None else "{:.2f}".format(conf),
                                                 texte or "—"))
        resultats.append(ligne)

    print("\n" + "=" * 78)
    print("{:<16s} {:>10s} {:>16s} {:>10s}".format("variante", "comprises", "confiance moy.", "WER"))
    for v in VARIANTES:
        comprises = [r for r in resultats if r[v]]
        confs = [r[v + "_conf"] for r in comprises if r[v + "_conf"] is not None]
        avec_ref = [r for r in resultats if r["reference"]]
        w = (sum(wer(r["reference"], r[v]) for r in avec_ref) / len(avec_ref)) if avec_ref else None
        print("{:<16s} {:>6d}/{:<3d} {:>16s} {:>10s}".format(
            v, len(comprises), len(resultats),
            "{:.3f}".format(sum(confs) / len(confs)) if confs else "—",
            "{:.1%}".format(w) if w is not None else "—"))

    os.makedirs("mesures", exist_ok=True)
    colonnes = ["fichier", "reference"] + [c for v in VARIANTES for c in (v, v + "_conf")]
    with open(SORTIE, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=colonnes, delimiter=";")
        w.writeheader()
        w.writerows(resultats)
    print("\nDétail :", SORTIE)


if __name__ == "__main__":
    sys.exit(main())
