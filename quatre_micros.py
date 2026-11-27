"""
Écoute avec les 4 micros de Pepper (gauche, droite, avant, arrière).

Avant, seul le micro AVANT était utilisé. Mesures sur le robot (bruit du
ventilateur, au repos) : gauche -39.6 dB, droite -35.7 dB, avant -33.8 dB,
arrière -38.7 dB : le micro avant est le plus bruyant, et une voix venant
de la droite lui arrive atténuée par la tête (« il ne m'entend pas à droite »).

Principe :
  1. Pepper envoie les 4 canaux entrelacés à 48 kHz (seul format possible
     pour 4 canaux) ; chaque canal est filtré puis ramené à 16 kHz.
  2. DÉTECTION de la parole (detection_parole.py) sur la MOYENNE des
     4 micros : une voix est captée quel que soit le côté.
  3. TRANSCRIPTION (Whisper) : pour chaque prise de parole, on choisit le
     micro où la voix dépasse le plus SON PROPRE bruit de fond (mesuré à
     la calibration), c'est-à-dire celui qui entend le mieux la personne.
"""

import numpy as np

NOMS_CANAUX = ["gauche", "droite", "avant", "arrière"]   # ordre NAOqi
FREQ_ENTREE = 48000
FREQ_SORTIE = 16000
FACTEUR = FREQ_ENTREE // FREQ_SORTIE                      # 3
DUREE_TAMPON_S = 30                                       # mémoire des 4 canaux


def filtre_passe_bas(n_coefs=97, coupure=7200.0, freq=FREQ_ENTREE):
    """Filtre anti-repliement (sinus cardinal fenêtré) avant de diviser par 3."""
    n = np.arange(n_coefs) - (n_coefs - 1) / 2
    h = np.sinc(2 * coupure / freq * n) * np.hamming(n_coefs)
    return (h / h.sum()).astype(np.float32)


class Decimateur(object):
    """48 kHz -> 16 kHz pour plusieurs canaux, morceau par morceau (sans
    coupure entre morceaux : on garde la fin du morceau précédent)."""

    def __init__(self, n_canaux):
        self.h = filtre_passe_bas()
        self.memoire = np.zeros((n_canaux, len(self.h) - 1), dtype=np.float32)
        self.phase = 0

    def traiter(self, x):
        """x : (n_canaux, n) à 48 kHz -> (n_canaux, ~n/3) à 16 kHz."""
        complet = np.concatenate([self.memoire, x], axis=1)
        filtre = np.stack([np.convolve(c, self.h, mode="valid") for c in complet])
        sortie = filtre[:, self.phase::FACTEUR]
        self.phase = (self.phase - x.shape[1]) % FACTEUR
        self.memoire = complet[:, -(len(self.h) - 1):]
        return sortie

    def reinitialiser(self):
        self.memoire[:] = 0
        self.phase = 0


class QuatreMicros(object):
    """Mélange pour la détection, mémoire des 4 canaux, choix du meilleur micro."""

    def __init__(self):
        self.decimateur = Decimateur(4)
        self.tampon = np.zeros((4, 0), dtype=np.float32)
        self.debut_tampon = 0          # position (échantillons) du début du tampon
        self.position = 0              # position de la fin du tampon
        self.bruit_canaux = None       # puissance de repos de chaque micro

    def ajouter(self, brut_entrelace):
        """Octets int16 entrelacés (4 canaux, 48 kHz) -> mélange mono 16 kHz."""
        x = np.frombuffer(brut_entrelace, dtype="<i2").astype(np.float32) / 32768.0
        x = x.reshape(-1, 4).T
        canaux = self.decimateur.traiter(x)
        self.tampon = np.concatenate([self.tampon, canaux], axis=1)
        self.position += canaux.shape[1]
        maximum = DUREE_TAMPON_S * FREQ_SORTIE
        if self.tampon.shape[1] > maximum:
            retire = self.tampon.shape[1] - maximum
            self.tampon = self.tampon[:, retire:]
            self.debut_tampon += retire
        return canaux.mean(axis=0)

    def reinitialiser(self):
        """À appeler en même temps que EcouteContinue.reinitialiser()."""
        self.decimateur.reinitialiser()
        self.tampon = np.zeros((4, 0), dtype=np.float32)
        self.debut_tampon = 0
        self.position = 0

    def calibrer(self):
        """Puissance de repos de chaque micro (après les secondes de silence)."""
        if self.tampon.shape[1]:
            self.bruit_canaux = np.mean(self.tampon ** 2, axis=1) + 1e-12
        return self.bruit_canaux

    def extraire(self, fin, longueur):
        """Les 4 canaux entre fin-longueur et fin (positions dans le flux)."""
        debut = max(fin - longueur, self.debut_tampon)
        a, b = debut - self.debut_tampon, fin - self.debut_tampon
        return self.tampon[:, max(a, 0):max(b, 0)]

    def meilleur_canal(self, fin, longueur):
        """(signal du meilleur micro, nom, écart voix/bruit en dB par micro)."""
        canaux = self.extraire(fin, longueur)
        if canaux.shape[1] == 0 or self.bruit_canaux is None:
            return None, None, None
        puissance = np.mean(canaux ** 2, axis=1) + 1e-12
        snr = 10 * np.log10(puissance / self.bruit_canaux)
        i = int(np.argmax(snr))
        return canaux[i].copy(), NOMS_CANAUX[i], snr
