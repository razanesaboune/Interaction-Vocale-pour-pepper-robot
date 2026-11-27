"""
Diagnostic matériel des 4 micros de Pepper.

Pepper NE BOUGE PAS et NE PARLE PAS. Pour chaque zone du dessus de sa tête
(avant, gauche, droite, arrière), on gratte doucement avec le doigt pendant
4 secondes : le micro le plus proche doit monter FORTEMENT (au moins +10 dB
au-dessus de son bruit de repos). Un micro qui ne monte jamais, ou dont le
bruit de repos est anormal (silence total, saturation), est défaillant.

Lancement (WSL, pepper_autonome.py arrêté) :
    pepper_linux/bin/python test_micros.py [IP_DU_ROBOT]
"""

import sys
import time

import numpy as np
import qi

IP = sys.argv[1] if len(sys.argv) > 1 else "169.254.239.106"
NOMS = ["gauche", "droite", "avant", "arrière"]          # ordre des canaux NAOqi
ZONES = ["AVANT", "GAUCHE", "DROITE", "ARRIÈRE"]
NOM_SERVICE = "DiagnosticMicros"


class Recepteur(object):
    def __init__(self):
        self.morceaux = []
        self.actif = False

    def processRemote(self, nb_canaux, nb_ech, ts, buf):
        if self.actif:
            self.morceaux.append(bytes(buf))

    def enregistrer(self, duree):
        self.morceaux = []
        self.actif = True
        time.sleep(duree)
        self.actif = False
        x = np.frombuffer(b"".join(self.morceaux), dtype="<i2").astype(np.float32) / 32768
        return x.reshape(-1, 4).T                          # (4, n) à 48 kHz


def niveaux_db(x, trame=4800):
    """Niveau (dB) de chaque canal, trame par trame (0,1 s)."""
    n = x.shape[1] // trame
    t = x[:, :n * trame].reshape(4, n, trame)
    return 10 * np.log10(np.mean(t ** 2, axis=2) + 1e-12)


def main():
    s = qi.Session()
    s.listen("tcp://0.0.0.0:9600")
    s.connect("tcp://{}:9559".format(IP))
    audio = s.service("ALAudioDevice")
    rec = Recepteur()
    try:
        audio.unsubscribe(NOM_SERVICE)
    except Exception:
        pass
    sid = s.registerService(NOM_SERVICE, rec)
    audio.setClientPreferences(NOM_SERVICE, 48000, 0, 0)  # les 4 micros
    audio.subscribe(NOM_SERVICE)
    try:
        print("1) Silence pendant 3 secondes (bruit de repos)...")
        repos = np.median(niveaux_db(rec.enregistrer(3)), axis=1)
        print("   Bruit de repos (dB) : " + ", ".join(
            "{} {:.1f}".format(n, r) for n, r in zip(NOMS, repos)))
        for nom, r in zip(NOMS, repos):
            if r < -70:
                print("   !! micro {} : presque aucun signal (micro muet ?)".format(nom))
            elif r > -10:
                print("   !! micro {} : niveau saturé (anormal)".format(nom))

        montees = {}
        for zone in ZONES:
            input("\n2) Appuyez sur Entrée, puis GRATTEZ DOUCEMENT le dessus de la tête, "
                  "côté {} (4 secondes)...".format(zone))
            niv = niveaux_db(rec.enregistrer(4))
            montee = np.percentile(niv, 95, axis=1) - repos   # pic au-dessus du repos
            montees[zone] = montee
            print("   Montée au-dessus du repos : " + ", ".join(
                "{} {:+.1f} dB".format(n, m) for n, m in zip(NOMS, montee)))
            print("   -> micro le plus proche : {}".format(NOMS[int(np.argmax(montee))]))

        print("\n=== Verdict ===")
        maximum = np.max(np.array(list(montees.values())), axis=0)
        for nom, m in zip(NOMS, maximum):
            etat = "fonctionne" if m >= 10 else ("faible, à surveiller" if m >= 4 else "DÉFAILLANT ?")
            print("micro {:<8s} : montée maximale {:+5.1f} dB -> {}".format(nom, m, etat))
    finally:
        audio.unsubscribe(NOM_SERVICE)
        s.unregisterService(sid)


if __name__ == "__main__":
    main()
