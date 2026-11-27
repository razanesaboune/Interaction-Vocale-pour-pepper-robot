"""
Test de la direction de la voix avec les 4 micros de Pepper.

Pepper NE BOUGE PAS et NE PARLE PAS : le script affiche seulement, pour
chaque prise de parole, de quel côté la voix est entendue, avec deux
mesures :
  - « énergie »  : notre calcul (énergie ajoutée par la voix sur les micros
                   gauche, droite, avant, arrière) ;
  - « NAOqi »    : ALSoundLocalization (décalages temporels entre micros).

Protocole GUIDÉ (pour le rapport) : le script indique où se placer
(devant, gauche, droite, derrière, oreille gauche, oreille droite) ;
on dit 4 phrases par position. À la fin, il affiche le taux de bonnes
réponses par position pour les deux méthodes. Mesures dans
mesures_direction.csv.

Lancement (WSL) :
    pepper_linux/bin/python test_direction.py [IP_DU_ROBOT]
"""

import csv
import math
import os
import sys
import time

import qi

IP = sys.argv[1] if len(sys.argv) > 1 else "169.254.239.106"
FICHIER = "mesures/mesures_direction.csv"
SEUIL_VOIX = 1.6        # énergie totale > 1,6 x le repos : quelqu'un parle
SEUIL_COTE_DB = 3.0
PAROLES_PAR_POSITION = 4
POSITIONS = [
    ("devant", "Placez-vous DEVANT Pepper"),
    ("gauche", "Placez-vous à la GAUCHE DE PEPPER (côté de son bras gauche = VOTRE droite si vous lui faites face)"),
    ("droite", "Placez-vous à la DROITE DE PEPPER (côté de son bras droit = VOTRE gauche si vous lui faites face)"),
    ("derriere", "Placez-vous DERRIÈRE Pepper"),
    ("oreille_g", "Parlez tout près de son OREILLE GAUCHE (à 20 cm)"),
    ("oreille_d", "Parlez tout près de son OREILLE DROITE (à 20 cm)"),
]


def db(a, b):
    return 10 * math.log10(max(a, 1e-6) / max(b, 1e-6))


def main():
    os.makedirs(os.path.dirname(FICHIER), exist_ok=True)
    s = qi.Session()
    s.connect("tcp://{}:9559".format(IP))
    audio = s.service("ALAudioDevice")
    memoire = s.service("ALMemory")
    loc = s.service("ALSoundLocalization")
    try:
        audio.enableEnergyComputation()
    except Exception:
        pass
    loc.subscribe("TestDirection")

    def mesurer():
        return (audio.getLeftMicEnergy(), audio.getRightMicEnergy(),
                audio.getFrontMicEnergy(), audio.getRearMicEnergy())

    print("Calibration : silence pendant 3 secondes...")
    mesures = []
    fin = time.time() + 3
    while time.time() < fin:
        mesures.append(mesurer())
        time.sleep(0.05)
    repos = [sum(m[i] for m in mesures) / len(mesures) for i in range(4)]
    print("Repos (G, D, Av, Ar) :", ", ".join("{:.0f}".format(v) for v in repos))

    # Protocole guidé : chaque position, PAROLES_PAR_POSITION prises.
    resultats = []
    dernier_son = memoire.getData("ALSoundLocalization/SoundLocated")
    nouveau = not os.path.exists(FICHIER)
    with open(FICHIER, "a", newline="", encoding="utf-8") as f:
        ecrivain = csv.writer(f, delimiter=";")
        if nouveau:
            ecrivain.writerow(["heure", "position_attendue", "ecart_gd_db", "ecart_avar_db",
                               "cote_energie", "angle_energie_deg", "angle_naoqi_deg",
                               "confiance_naoqi"])
        try:
            for position, consigne in POSITIONS:
                input("\n>>> {} (à environ 1 m, sauf pour les oreilles), puis appuyez "
                      "sur Entrée et dites {} phrases, en marquant une pause entre "
                      "chacune.".format(consigne, PAROLES_PAR_POSITION))
                n = 0
                while n < PAROLES_PAR_POSITION:
                    m = mesurer()
                    if sum(m) < SEUIL_VOIX * sum(repos):
                        time.sleep(0.05)
                        continue
                    voix, silence = [m], 0
                    while silence < 6:
                        time.sleep(0.05)
                        m = mesurer()
                        voix.append(m)
                        silence = silence + 1 if sum(m) < SEUIL_VOIX * sum(repos) else 0
                    if len(voix) < 10:          # moins de 0,5 s : bruit bref, ignoré
                        continue
                    n += 1
                    moy = [sum(v[i] for v in voix) / len(voix) for i in range(4)]
                    g, d, av, ar = [max(moy[i] - repos[i], 1.0) for i in range(4)]
                    ecart_gd, ecart_aa = db(g, d), db(av, ar)
                    angle_e = math.degrees(math.atan2(ecart_gd, ecart_aa))
                    cote = cote_energie(ecart_gd, ecart_aa)
                    son = memoire.getData("ALSoundLocalization/SoundLocated")
                    angle_n = conf_n = ""
                    if son and son != dernier_son:
                        dernier_son = son
                        a = son[2][5] + son[1][0]
                        # Ramené entre -180° et +180° (258° -> -102°).
                        angle_n = round(math.degrees(math.atan2(math.sin(a), math.cos(a))))
                        conf_n = round(son[1][2], 2)
                    print("  {}/{}  énergie : {:>8s} (G/D {:+5.1f} dB, Av/Ar {:+5.1f} dB)"
                          " | NAOqi : {}".format(n, PAROLES_PAR_POSITION, cote, ecart_gd, ecart_aa,
                                                 "{}° (conf {})".format(angle_n, conf_n)
                                                 if angle_n != "" else "—"))
                    ecrivain.writerow([time.strftime("%H:%M:%S"), position,
                                       round(ecart_gd, 1), round(ecart_aa, 1), cote,
                                       round(angle_e), angle_n, conf_n])
                    f.flush()
                    resultats.append((position, ecart_gd, ecart_aa, cote, angle_n))
        except KeyboardInterrupt:
            print("\nInterrompu.")
        finally:
            loc.unsubscribe("TestDirection")
    resume(resultats)


def cote_energie(ecart_gd, ecart_aa):
    if abs(ecart_gd) < SEUIL_COTE_DB and ecart_aa > -SEUIL_COTE_DB:
        return "devant"
    if ecart_aa < -SEUIL_COTE_DB and abs(ecart_gd) < SEUIL_COTE_DB:
        return "derriere"
    return "gauche" if ecart_gd > 0 else "droite"


def cote_naoqi(angle):
    if angle == "":
        return None
    if abs(angle) <= 30:
        return "devant"
    if abs(angle) >= 135:
        return "derriere"
    return "gauche" if angle > 0 else "droite"


def resume(resultats):
    """Taux de bonnes réponses par position, pour chaque méthode."""
    attendu = {"devant": "devant", "gauche": "gauche", "droite": "droite",
               "derriere": "derriere", "oreille_g": "gauche", "oreille_d": "droite"}
    print("\n" + "=" * 72)
    print("{:<10s} {:>4s}  {:>16s}  {:>16s}  {:>9s} {:>9s}".format(
        "position", "n", "énergie (micros)", "NAOqi", "G/D moyen", "Av/Ar moy."))
    for position, _ in POSITIONS:
        lignes = [r for r in resultats if r[0] == position]
        if not lignes:
            continue
        ok_e = sum(r[3] == attendu[position] for r in lignes)
        avec_n = [r for r in lignes if r[4] != ""]
        ok_n = sum(cote_naoqi(r[4]) == attendu[position] for r in avec_n)
        print("{:<10s} {:>4d}  {:>9d}/{:<6d}  {:>9d}/{:<6d}  {:>+8.1f}  {:>+8.1f}".format(
            position, len(lignes), ok_e, len(lignes), ok_n, len(avec_n),
            sum(r[1] for r in lignes) / len(lignes), sum(r[2] for r in lignes) / len(lignes)))
    print("Mesures enregistrées dans", FICHIER)


if __name__ == "__main__":
    main()
