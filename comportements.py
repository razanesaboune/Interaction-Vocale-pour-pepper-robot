"""
Comportements non verbaux de Pepper (NAOqi 2.5).

1. Détection et suivi de l'interlocuteur (ALBasicAwareness, ALPeoplePerception)
   Pepper repère les visages et garde la tête tournée vers la
   personne avec qui il parle. Il peut saluer une nouvelle personne.
   Quand plusieurs personnes sont là, celle vue dans la direction de la
   voix devient l'interlocuteur (engagePerson). Sa distance sert à lui
   demander de s'approcher si Pepper l'entend mal ; si plus personne
   n'est vu pendant 30 s, la conversation suivante repart de zéro.

2. Localisation de la source sonore (ALSoundLocalization)
   Quand notre détecteur de voix se déclenche, Pepper tourne la tête
   vers l'endroit d'où vient la voix (utile si personne n'est encore
   suivi, par exemple quelqu'un qui parle à côté de lui).
   On n'utilise PAS le stimulus « Sound » d'ALBasicAwareness, qui
   réagirait à n'importe quel bruit : seule une voix validée par
   detection_parole.py fait tourner la tête.

3. Gestes adaptés au contenu de la réponse
   Le texte de la réponse est analysé (mots-clés français) pour
   choisir une animation cohérente : salut, oui, non, je ne sais pas,
   remerciement, enthousiasme, explication... Le geste est lancé en
   même temps que la parole.

4. Voix
   - « pepper_claire » : voix intégrée de Pepper, réglée pour être
     plus naturelle et plus claire (moins aiguë, un peu plus lente).
   - « piper » : voix neuronale française fr_FR-siwis (très claire),
     générée sur le PC puis jouée par les haut-parleurs de Pepper.
     Nécessite : pip install piper-tts
"""

import os
import random
import re
import time
import unicodedata
import wave


# ==========================================
# PARAMÈTRES
# ==========================================

# Voix : "pepper_claire", "pepper_origine" ou "piper".
VOIX = "pepper_claire"

# Réglages de la voix intégrée de Pepper (mode "pepper_claire").
# pitchShift : 1.0 = voix naturelle (Pepper est réglé à 1.28 : aiguë).
VOIX_PEPPER_HAUTEUR = 1.0
VOIX_PEPPER_VITESSE = 90       # % (100 = normal)
VOIX_PEPPER_VOLUME = 0.8       # 0 à 1

# Voix Piper.
MODELE_PIPER = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "fr_FR-siwis-medium.onnx")
FICHIER_PIPER_LOCAL = "/tmp/pepper_reponse.wav"
FICHIER_PIPER_ROBOT = "/home/nao/pepper_reponse.wav"

# Suivi de l'interlocuteur.
#   "Head"         : seule la tête suit la personne (le plus sûr) ;
#   "BodyRotation" : Pepper tourne aussi sa base sur place.
MODE_SUIVI = "Head"

# « FullyEngaged » : reste concentré sur la personne suivie.
MODE_ENGAGEMENT = "FullyEngaged"

# Saluer une personne qui arrive devant Pepper.
# False : Pepper ne parle que lorsqu'on lui pose une question (il continue
# de suivre les visages du regard). True : il salue chaque nouvelle personne.
SALUER_NOUVELLE_PERSONNE = False
DELAI_ENTRE_SALUTS = 30.0      # secondes
PHRASE_SALUT = "Bonjour ! Je suis Pepper. Vous pouvez me parler."

# Choix de l'interlocuteur : si un visage est vu dans la direction d'où
# vient la voix, Pepper « s'engage » avec cette personne (ALBasicAwareness
# .engagePerson) : son regard suit CELLE QUI PARLE, pas une autre.
CHANGER_INTERLOCUTEUR = True
ECART_VOIX_VISAGE = 0.5        # rad (≈ 30°) : tolérance entre voix et visage
# Au-delà de cette distance, si Whisper n'est pas sûr, Pepper demande de
# s'approcher (la voix n'est que 1 à 7 dB au-dessus du ventilateur).
DISTANCE_CONVERSATION = 1.5    # m
# Personne vue pendant ce temps : le visiteur est parti, la conversation
# suivante repart de zéro (le profil du visiteur précédent est oublié).
NOUVEAU_VISITEUR_APRES = 30.0  # s

# Localisation sonore : confiance minimale et limites de la tête.
CONFIANCE_SON_MIN = 0.3
SENSIBILITE_SON = 0.95         # ALSoundLocalization (0 à 1, défaut NAOqi 0.9)
LIMITE_LACET = 1.8             # rad (gauche/droite)
LIMITE_TANGAGE = (-0.4, 0.3)   # rad (haut/bas)
VITESSE_TETE = 0.15

# Direction de la voix avec les 4 micros (gauche, droite, avant, arrière).
# On compare l'énergie que la VOIX ajoute sur chaque micro (le bruit de
# repos, mesuré à la calibration, est retiré : le ventilateur ne sonne
# pas pareil sur les 4 micros).
SEUIL_COTE_DB = 3.0            # écart gauche/droite pour décider d'un côté
SEUIL_OREILLE_DB = 6.0         # écart fort : on parle tout près d'une oreille
ANGLE_OREILLE = 1.2            # rad (≈ 70°) : tête tournée vers cette oreille
ECART_POUR_TOURNER = 0.5       # rad (≈ 30°) : sinon la tête ne bouge pas
TOURNER_CORPS = False          # True : Pepper pivote sur sa base si la voix
                               # vient de derrière (le robot SE DÉPLACE)

# Déplacements à la voix (« avance », « recule », « tourne à gauche »,
# « viens vers moi »…). Petites distances, vitesse réduite ; la protection
# anti-collision de NAOqi reste active (Pepper s'arrête devant un obstacle).
DEPLACEMENTS_VOCAUX = True
DISTANCE_PAR_DEFAUT = 0.3      # m pour « avance » / « recule »
DISTANCE_MAX = 1.0             # m, même si on demande plus
VITESSE_MAX = 0.2              # m/s (Pepper peut aller à 0.35)
DISTANCE_ARRET_PERSONNE = 0.8  # m : « viens vers moi » s'arrête à cette distance
# Marge anti-collision devant Pepper. Par défaut NAOqi garde 0,4 m : tout
# objet à moins de ~65 cm de son centre (la personne qui lui parle, une
# table) l'empêche de démarrer (vu sur le robot : MoveFailed « Safety »,
# obstacle à 0,5 m). La protection reste active, seule la marge change ;
# la valeur d'origine est remise à l'arrêt du programme.
DISTANCE_SECURITE = 0.15       # m
MOTS_MAX_COMMANDE = 8          # une question longue n'est pas un ordre
ROTATION_PAR_DEFAUT = 1.5708   # rad (90°) pour « tourne » sans précision
# « Suis-moi » (ALTracker, mode Move) : Pepper suit l'interlocuteur.
SUIVRE_DISTANCE = 0.9          # m gardés derrière la personne
SUIVRE_VITESSE = 0.25          # m/s
SUIVRE_DUREE_MAX = 60.0        # s : arrêt automatique
SUIVRE_PERDU_APRES = 3.0       # s sans voir la personne : arrêt

# Comportements d'écoute et de réflexion.
HOCHEMENT_TOUTES_LES = 3.0     # s : petit hochement pendant une longue phrase
ANIMATION_REFLEXION = True     # main au menton / regard pensif pendant le calcul

# Gestes.
GESTES_ACTIFS = True
GESTE_PAR_DEFAUT_MIN_MOTS = 6  # pas de geste sur les réponses très courtes


# ==========================================
# CHOIX DES GESTES
# ==========================================

G = "animations/Stand/Gestures/"
E = "animations/Stand/Emotions/"

# (motif sur le texte sans accents, animations possibles).
# La PREMIÈRE règle qui correspond est utilisée.
REGLES_GESTES = [
    (r"\b(bonjour|salut|coucou|bonsoir|enchante)\b",
     [G + "Hey_1", G + "Hey_6"]),
    (r"\b(au revoir|a bientot|a plus tard|bonne journee|bonne soiree)\b",
     [G + "Hey_3", G + "Hey_4"]),
    (r"\b(merci)\b",
     [G + "BowShort_1", G + "BowShort_2"]),
    (r"\b(je ne sais pas|je ne suis pas sur|aucune idee)\b",
     [G + "IDontKnow_1", G + "IDontKnow_2"]),
    (r"\b(desole|pardon|excuse)\b",
     [E + "Negative/Sorry_1"]),
    (r"\b(je ne comprends pas|pas compris|repeter)\b",
     [G + "DontUnderstand_1", G + "Confused_1"]),
    (r"^(non|pas du tout|jamais)\b",
     [G + "No_3", G + "No_8", G + "No_9"]),
    (r"^(oui|bien sur|d'accord|exactement|absolument|tout a fait)\b",
     [G + "Yes_1", G + "Yes_2", G + "Yes_3"]),
    (r"\b(super|genial|bravo|excellent|felicitations|formidable)\b",
     [G + "Enthusiastic_4", G + "Enthusiastic_5", G + "Great_1"]),
    (r"\b(peut-etre|probablement|il se peut)\b",
     [G + "Maybe_1"]),
    (r"\b(le ciel|en haut|les etoiles|l'espace)\b",
     [G + "ShowSky_1", G + "ShowSky_2"]),
    (r"\b(loin|lointain)\b",
     [G + "Far_1", G + "Far_2"]),
    (r"^(je suis|moi)\b",
     [G + "Me_1", G + "Me_2"]),
    (r"^(vous|tu)\b",
     [G + "You_1", G + "You_2"]),
    (r"\b(d'abord|premierement|ensuite|enfin|par exemple)\b",
     [G + "Explain_1", G + "Explain_2", G + "Explain_3"]),
]

GESTES_EXPLICATION = [G + "Explain_{}".format(i) for i in (1, 2, 3, 4, 5, 6, 7, 8, 10, 11)]
B = "animations/Stand/BodyTalk/"
GESTES_PAROLE = GESTES_EXPLICATION + [B + "Speaking/BodyTalk_{}".format(i) for i in range(1, 17)]

# Gestes PAR PHRASE, selon le rôle de la phrase dans la réponse
# (chemins vérifiés sur le robot : 395 animations « Stand » installées).
REGLES_PHRASE = [
    # Compter : « deux formations », « trois campus »…
    (r"\b(une seule|un seul)\b", [G + "CountOne_1"]),
    (r"\b(deux|2)\s+\w+", [G + "CountTwo_1"]),
    (r"\b(trois|3)\s+\w+", [G + "CountThree_1"]),
    (r"\b(quatre|4)\s+\w+", [G + "CountFour_1"]),
    (r"\b(plusieurs|nombreu(x|ses)|beaucoup de|toutes? (les|nos))\b",
     [G + "Everything_1", G + "Everything_2", G + "Everything_3", G + "CountMore_1"]),
    # Proposer quelque chose au visiteur.
    (r"\b(je vous (conseille|propose|recommande)|vous pouvez|vous pourriez|"
     r"je te (conseille|propose)|tu peux)\b",
     [G + "Give_1", G + "Give_2", G + "Give_3", G + "You_1", G + "You_4"]),
    # Choisir entre des options.
    (r"\b(ou bien|au choix|soit .+ soit|entre .+ et)\b", [G + "Choice_1"]),
    # Parler de soi / de l'école.
    (r"^(je suis|je m'appelle|nous (proposons|avons|sommes)|notre ecole|chez nous)\b",
     [G + "Me_1", G + "Me_2", G + "Me_4"]),
    # Donner un exemple, désigner.
    (r"\b(par exemple|comme|notamment|voici|c'est le|c'est la)\b",
     [G + "This_1", G + "This_3", G + "This_5", G + "This_9"]),
    # Lieu, distance.
    (r"\b(campus|situe|se trouve|a pontoise|a cergy|a paris|loin)\b",
     [G + "Far_1", G + "Far_2", G + "This_4"]),
    # Information à retenir, positive.
    (r"\b(gratuit|reconnu|accredite|prise? en charge|excellent|passionnant)\b",
     [G + "Enthusiastic_4", G + "Enthusiastic_5", E + "Positive/Proud_1"]),
    # Question posée au visiteur.
    (r"\?$", [G + "You_2", G + "You_3", G + "YouKnowWhat_1", G + "Please_1"]),
]

# Pendant que Pepper réfléchit (Whisper + Ollama).
GESTES_REFLEXION = ([G + "Thinking_{}".format(i) for i in (1, 3, 4, 6, 8)]
                    + [B + "Thinking/Remember_{}".format(i) for i in (1, 2, 3)])


def angle_normalise(angle):
    """Ramène un angle (rad) entre -pi et +pi : 258° -> -102°."""
    import math
    return math.atan2(math.sin(angle), math.cos(angle))


def sans_accents(texte):
    texte = unicodedata.normalize("NFD", texte.lower())
    return "".join(c for c in texte if unicodedata.category(c) != "Mn")


def choisir_geste(texte):
    """Retourne le chemin d'une animation adaptée au texte, ou None."""

    if not GESTES_ACTIFS:
        return None

    t = sans_accents(texte).strip()

    for motif, animations in REGLES_GESTES:
        if re.search(motif, t):
            return random.choice(animations)

    # Geste d'explication neutre pour les réponses assez longues.
    if len(t.split()) >= GESTE_PAR_DEFAUT_MIN_MOTS:
        return random.choice(GESTES_EXPLICATION)

    return None


def decouper_phrases(texte):
    phrases = re.split(r"(?<=[.!?])\s+(?=[A-ZÀ-ÖØ-Ý0-9«])", texte.strip())
    return [p for p in phrases if p]


CMD_AVANCER = re.compile(r"\b(avance|avancez|va en avant|vas en avant|va tout droit|"
                         r"vas tout droit|marche|en avant)\b")
CMD_RECULER = re.compile(r"\b(recule|reculez|en arriere|marche arriere)\b")
CMD_GAUCHE = re.compile(r"\btourne[sz]?(-toi| toi)? (a|vers la|sur la) gauche\b")
CMD_DROITE = re.compile(r"\btourne[sz]?(-toi| toi)? (a|vers la|sur la) droite\b")
CMD_DEMI_TOUR = re.compile(r"\b(demi-tour|demi tour|retourne-toi|retourne toi)\b")
CMD_VENIR = re.compile(r"\b(viens|venez|approche(-toi| toi|z)?|rapproche(-toi| toi|z)?)\b")
CMD_TOURNER = re.compile(r"^(tourne[sz]?|pivote[sz]?)\b")
CMD_SUIVRE = re.compile(r"^(sui[st]|suivez|accompagne[sz]?)[- ]?(moi|nous)\b|^viens avec (moi|nous)\b"
                        r"|^suivons\b")
# Pendant « suis-moi » : ces mots arrêtent le suivi (pas le programme).
CMD_STOP_SUIVI = re.compile(r"\b(stop|arrete|arretez|reste|restez|attends|attendez|"
                            r"ne bouge plus|c'est bon|merci)\b")
NOMBRES = {"un": 1, "une": 1, "deux": 2, "trois": 3, "cinquante": 50, "vingt": 20,
           "trente": 30, "quarante": 40, "dix": 10, "demi": 0.5}


def _distance_demandee(t):
    """« avance de 50 centimètres » -> 0.5 ; « un mètre » -> 1.0 ; sinon None."""
    m = re.search(r"(\d+(?:[.,]\d+)?|" + "|".join(NOMBRES) + r")\s*"
                  r"(centimetres?|cm|metres?|m|pas)\b", t)
    if not m:
        return 0.15 if "un peu" in t else None
    brut = m.group(1).replace(",", ".")
    valeur = float(brut) if brut[0].isdigit() else NOMBRES[brut]
    unite = m.group(2)
    if unite.startswith(("centi", "cm")):
        return valeur / 100
    if unite == "pas":
        return valeur * 0.3
    return valeur


def commande_deplacement(texte):
    """Reconnaît un ordre de déplacement. Retourne (type, distance ou
    angle) ou None. Types : avancer, reculer, tourner, venir."""
    if not DEPLACEMENTS_VOCAUX:
        return None
    t = sans_accents(texte.lower()).replace("’", "'")
    if len(t.split()) > MOTS_MAX_COMMANDE:
        return None
    # L'ordre doit OUVRIR un morceau de la phrase : « Oui, elle est fermée,
    # avance ! » -> « avance » ; « Maintenant, suis-moi » -> « suis-moi ».
    # « Comment ça marche ? » ou « Ça avance ? » ne sont pas des ordres.
    for morceau in reversed([m for m in re.split(r"[,;.!?]+", t) if m.strip()]):
        commande = _commande_morceau(morceau.strip())
        if commande:
            return commande
    return None


# Mots sans importance en tête d'ordre (« OK, tourne », « maintenant avance »).
MOTS_DEBUT = (r"(maintenant|ok|okay|oui|alors|et alors|et|bon|allez|vas-y|d'accord|"
              r"bien|super|parfait|encore|aussi)")


def _commande_morceau(t):
    t = re.sub(r"^(" + MOTS_DEBUT + r"\W+)+", "", t)
    t = re.sub(r"^\W*(pepper\W*)?(s'il (te|vous) plait\W*)?(est-ce que )?"
               r"(tu peux|peux-tu|tu pourrais|pourrais-tu|vous pouvez|pouvez-vous)?\s*",
               "", t)
    t = re.sub(r"^(avancer|reculer|tourner|venir|approcher)\b",
               lambda m: {"avancer": "avance", "reculer": "recule", "tourner": "tourne",
                          "venir": "viens", "approcher": "approche"}[m.group(1)], t)
    t = re.sub(r"^(me|nous) (suivre|accompagner)\b", r"suis-\1", t)       # « tu peux me suivre »
    t = re.sub(r"^suis-me\b", "suis-moi", t)
    if re.match(r"^(tourne[rsz]?|pivote[rsz]?) (la|le|les|une|des|du|ma|sa)\b", t):
        return None                                   # « tourner la page »…
    t = re.sub(r"^(suivre|accompagner|pivoter)\b",
               lambda m: {"suivre": "suis", "accompagner": "accompagne",
                          "pivoter": "pivote"}[m.group(1)], t)
    if not re.match(r"(avance|va|vas|marche|en avant|recule|tourne|retourne|fais|suivons|"
                    r"fait|demi|viens|venez|approche|rapproche|pivote|sui|accompagne)", t):
        return None
    if CMD_SUIVRE.search(t):
        return ("suivre", None)
    if CMD_DEMI_TOUR.search(t):
        return ("tourner", 3.1416)
    if CMD_GAUCHE.search(t):
        return ("tourner", 1.5708)
    if CMD_DROITE.search(t):
        return ("tourner", -1.5708)
    if CMD_TOURNER.search(t):
        # « Tourne » seul : à gauche ; « de 45 degrés », « un peu » acceptés.
        m = re.search(r"(\d+)\s*(degres|°)", t)
        if m:
            angle = min(float(m.group(1)), 180.0) / 57.3
        elif "un peu" in t:
            angle = 0.785
        else:
            angle = ROTATION_PAR_DEFAUT
        return ("tourner", angle)
    if CMD_VENIR.search(t):
        return ("venir", None)
    if CMD_RECULER.search(t):
        return ("reculer", _distance_demandee(t) or DISTANCE_PAR_DEFAUT)
    if CMD_AVANCER.search(t):
        return ("avancer", _distance_demandee(t) or DISTANCE_PAR_DEFAUT)
    return None


def choisir_gestes_phrases(texte):
    """Un geste par phrase, selon son rôle.

    Première phrase : les règles générales (salut, oui, non, je ne sais
    pas…) ont priorité. Ensuite : compter, proposer, désigner, lieu,
    information positive, question au visiteur. Sinon : geste de parole
    neutre (Explain / BodyTalk), jamais deux fois le même de suite.
    """
    if not GESTES_ACTIFS:
        return [(p, None) for p in decouper_phrases(texte)]
    resultat, precedent = [], None
    for i, phrase in enumerate(decouper_phrases(texte)):
        t = sans_accents(phrase).strip()
        candidats = None
        if i == 0:
            for motif, animations in REGLES_GESTES:
                if re.search(motif, t):
                    candidats = animations
                    break
        if candidats is None:
            for motif, animations in REGLES_PHRASE:
                if re.search(motif, t):
                    candidats = animations
                    break
        if candidats is None and len(t.split()) >= 4:
            candidats = GESTES_PAROLE
        geste = None
        if candidats:
            choix = [a for a in candidats if a != precedent] or candidats
            geste = random.choice(choix)
            precedent = geste
        resultat.append((phrase, geste))
    return resultat


def texte_anime(phrases_gestes):
    """« ^start(geste) phrase » pour chaque phrase ; on attend la fin du
    dernier geste avant de rendre la main."""
    morceaux, dernier = [], None
    for phrase, geste in phrases_gestes:
        if geste:
            morceaux.append("^start({}) {}".format(geste, phrase))
            dernier = geste
        else:
            morceaux.append(phrase)
    texte = " ".join(morceaux)
    if dernier:
        texte += " ^wait({})".format(dernier)
    return texte


# ==========================================
# CLASSE PRINCIPALE
# ==========================================

class Comportements(object):

    def __init__(self, session, ip_robot, nom="PepperAutonome"):
        self.session = session
        self.ip_robot = ip_robot
        self.nom = nom

        self.tts = session.service("ALTextToSpeech")
        self.animated_speech = session.service("ALAnimatedSpeech")
        self.animation_player = session.service("ALAnimationPlayer")
        self.memory = session.service("ALMemory")
        self.motion = session.service("ALMotion")
        self.awareness = session.service("ALBasicAwareness")
        self.son_loc = session.service("ALSoundLocalization")
        self.audio_device = session.service("ALAudioDevice")

        self.dernier_son = None
        self.derniere_personne = -1
        self.dernier_salut = 0.0
        self.voix_piper = None

        # 4 micros : bruit de repos par micro, mesures pendant la parole.
        self.repos_micros = None
        self._mesures_calibration = []
        self._mesures_voix = []
        self._derniere_mesure = 0.0
        self._debut_parole = 0.0
        self._dernier_hochement = 0.0
        # Dernière localisation déjà « consommée » : une localisation plus
        # récente concerne la phrase en cours (NAOqi la donne dès les
        # premiers mots, donc AVANT que notre détecteur se déclenche).
        self._son_reference = None
        self.suivi_en_pause = False
        self.animation_reflexion = None
        # Interlocuteur de la dernière question : {id, distance, angle, regarde}.
        self.interlocuteur = None
        self.derniere_direction = None          # direction de la dernière voix (rad)
        self._derniere_presence = time.time()
        self._visiteur_parti = False
        # « Suis-moi » : heure de début (None = pas de suivi en cours).
        self._suivi_debut = None
        self._suivi_vu = 0.0
        try:
            self.tracker = session.service("ALTracker")
        except Exception:
            self.tracker = None

    # ------------------------------------------
    # DÉMARRAGE / ARRÊT
    # ------------------------------------------

    def demarrer(self):
        self._configurer_voix()
        self._demarrer_suivi()
        self._demarrer_localisation()
        try:
            self.audio_device.enableEnergyComputation()
        except Exception:
            pass

    def arreter(self):
        if self.en_suivi:
            self.arreter_suivi()
        try:
            self.awareness.stopAwareness()
        except Exception:
            pass
        # Marge anti-collision d'origine (0,4 m) remise.
        if getattr(self, "_securite_origine", None) is not None:
            try:
                self.motion.setOrthogonalSecurityDistance(self._securite_origine)
            except Exception:
                pass
        try:
            self.son_loc.unsubscribe(self.nom)
        except Exception:
            pass
        # Remettre la voix d'origine de Pepper.
        if VOIX != "pepper_origine":
            try:
                self.tts.resetSpeed()
                self.tts.setParameter("pitchShift", 1.28)
            except Exception:
                pass

    # ------------------------------------------
    # 1. SUIVI DE L'INTERLOCUTEUR
    # ------------------------------------------

    def _demarrer_suivi(self):
        try:
            a = self.awareness
            # On suit les personnes ; le son est géré par nous
            # (seulement une vraie voix), le mouvement est ignoré
            # pour éviter que Pepper tourne la tête au moindre passage.
            a.setStimulusDetectionEnabled("People", True)
            a.setStimulusDetectionEnabled("Touch", True)
            a.setStimulusDetectionEnabled("Sound", False)
            a.setStimulusDetectionEnabled("Movement", False)
            a.setEngagementMode(MODE_ENGAGEMENT)
            a.setTrackingMode(MODE_SUIVI)
            a.startAwareness()
            print("Suivi de l'interlocuteur activé ({}, {}).".format(
                MODE_ENGAGEMENT, MODE_SUIVI))
        except Exception as e:
            print("Erreur suivi interlocuteur :", e)

    def _liste_personnes(self):
        try:
            return list(self.memory.getData("PeoplePerception/PeopleList") or [])
        except Exception:
            return []

    def personne_suivie(self):
        """Identifiant de la personne suivie, ou -1.

        ALBasicAwareness/HumanTracked garde parfois un ANCIEN identifiant
        (vu sur le robot : 40476 alors que seule la personne 40508 était
        visible) : on vérifie que la personne est encore vue.
        """
        try:
            valeur = self.memory.getData("ALBasicAwareness/HumanTracked")
            pid = int(valeur) if valeur is not None else -1
        except Exception:
            return -1
        return pid if pid >= 0 and pid in self._liste_personnes() else -1

    def personnes_visibles(self):
        """Personnes vues par Pepper : liste de dict (id, distance en m,
        angle en rad par rapport au torse, + = gauche, regarde Pepper)."""
        import math
        personnes = []
        for pid in self._liste_personnes():
            cle = "PeoplePerception/Person/{}/".format(pid)
            try:
                x, y, _ = self.memory.getData(cle + "PositionInTorsoFrame")
                distance = float(self.memory.getData(cle + "Distance"))
            except Exception:
                continue
            try:
                regarde = bool(self.memory.getData(cle + "IsLookingAtRobot"))
            except Exception:
                regarde = None
            personnes.append({"id": pid, "distance": distance,
                              "angle": math.atan2(y, x), "regarde": regarde})
        return personnes

    def surveiller_presence(self):
        """À appeler régulièrement pendant l'attente : note si quelqu'un est
        devant Pepper (pour savoir quand le visiteur est parti)."""
        if self._liste_personnes():
            self._derniere_presence = time.time()
        elif time.time() - self._derniere_presence >= NOUVEAU_VISITEUR_APRES:
            self._visiteur_parti = True

    def nouveau_visiteur(self):
        """True une seule fois si personne n'a été vu pendant
        NOUVEAU_VISITEUR_APRES secondes depuis la dernière question."""
        parti, self._visiteur_parti = self._visiteur_parti, False
        self._derniere_presence = time.time()
        return parti

    def choisir_interlocuteur(self, direction=None):
        """Personne qui vient de parler : celle vue dans la direction de la
        voix (± ECART_VOIX_VISAGE), sinon la personne suivie, sinon la plus
        proche. Pepper s'engage avec elle si elle n'était pas suivie.
        Retourne la description pour le terminal (ou "")."""
        personnes = self.personnes_visibles()
        self.interlocuteur = None
        if not personnes:
            return ""
        suivie = self.personne_suivie()
        choix = None
        if direction is not None:
            proches = [p for p in personnes
                       if abs(angle_normalise(p["angle"] - direction)) <= ECART_VOIX_VISAGE]
            if proches:
                choix = min(proches, key=lambda p: abs(angle_normalise(p["angle"] - direction)))
        if choix is None:
            choix = next((p for p in personnes if p["id"] == suivie),
                         min(personnes, key=lambda p: p["distance"]))
        self.interlocuteur = choix
        change = ""
        if (CHANGER_INTERLOCUTEUR and choix["id"] != suivie and direction is not None
                and not self.en_suivi):
            try:
                self.awareness.engagePerson(choix["id"])
                change = ", Pepper la regarde"
            except Exception as e:
                print("Erreur engagePerson :", e)
        return "interlocuteur #{} à {:.1f} m, {:.0f}° {}{}{}".format(
            choix["id"], choix["distance"], abs(choix["angle"]) * 57.3,
            "à gauche" if choix["angle"] > 0 else "à droite",
            {True: ", regarde Pepper", False: ", ne regarde pas Pepper"}.get(choix["regarde"], ""),
            change)

    def interlocuteur_loin(self):
        """Distance de l'interlocuteur s'il est trop loin pour être bien
        entendu, sinon None."""
        p = self.interlocuteur
        if p and p["distance"] > DISTANCE_CONVERSATION:
            return p["distance"]
        return None

    def nouvelle_personne_a_saluer(self):
        """True si une nouvelle personne vient d'être repérée."""

        if not SALUER_NOUVELLE_PERSONNE:
            return False

        pid = self.personne_suivie()
        nouvelle = (pid >= 0 and pid != self.derniere_personne)
        self.derniere_personne = pid

        if nouvelle and time.time() - self.dernier_salut > DELAI_ENTRE_SALUTS:
            self.dernier_salut = time.time()
            return True

        return False

    # ------------------------------------------
    # 2. LOCALISATION DE LA SOURCE SONORE
    # ------------------------------------------

    def _demarrer_localisation(self):
        try:
            self.son_loc.subscribe(self.nom)
            self.dernier_son = self._lire_son()
            try:
                # Plus sensible (0.9 par défaut) : localise aussi une voix
                # faible ; les faux événements sont filtrés par la confiance.
                self.son_loc.setParameter("Sensitivity", SENSIBILITE_SON)
            except Exception:
                pass
            print("Localisation sonore activée.")
        except Exception as e:
            print("Erreur localisation sonore :", e)

    def _lire_son(self):
        try:
            return self.memory.getData("ALSoundLocalization/SoundLocated")
        except Exception:
            return None

    def regarder_source_sonore(self):
        """
        Tourne la tête vers la dernière source sonore localisée.
        À appeler quand une voix vient d'être détectée.
        Retourne l'angle (degrés, + = gauche) ou None.
        """

        donnees = self._lire_son()

        # Format NAOqi 2.5 :
        # [[sec, usec], [azimut, élévation, confiance, énergie],
        #  [position tête / torse (x, y, z, wx, wy, wz)], [...]]
        # Seulement une localisation NOUVELLE depuis la fin de l'échange
        # précédent : sinon Pepper tournerait la tête vers un vieux bruit.
        if not donnees or donnees == self.dernier_son or donnees == self._son_reference:
            return None
        self.dernier_son = donnees

        try:
            azimut, elevation, confiance, _ = donnees[1]
            tete = donnees[2]
        except Exception:
            return None

        if confiance < CONFIANCE_SON_MIN:
            return None

        # Si une personne est déjà suivie, le suivi s'occupe de la tête.
        if self.personne_suivie() >= 0:
            return None

        # Angles mesurés par rapport à la tête au moment du son.
        lacet = max(-LIMITE_LACET, min(LIMITE_LACET, angle_normalise(tete[5] + azimut)))
        tangage = max(LIMITE_TANGAGE[0], min(LIMITE_TANGAGE[1], tete[4] - elevation))

        try:
            self.motion.setAngles(["HeadYaw", "HeadPitch"],
                                  [lacet, tangage], VITESSE_TETE)
        except Exception as e:
            print("Erreur mouvement tête :", e)
            return None

        return round(lacet * 57.3)

    # ------------------------------------------
    # 2 bis. DIRECTION DE LA VOIX AVEC LES 4 MICROS
    # ------------------------------------------

    def mesurer_micros(self):
        """Énergie des 4 micros : (gauche, droite, avant, arrière)."""
        d = self.audio_device
        try:
            return (d.getLeftMicEnergy(), d.getRightMicEnergy(),
                    d.getFrontMicEnergy(), d.getRearMicEnergy())
        except Exception:
            return None

    def mesure_calibration(self):
        """À appeler pendant la calibration (silence) : bruit de repos."""
        m = self.mesurer_micros()
        if m:
            self._mesures_calibration.append(m)

    def terminer_calibration(self):
        if self._mesures_calibration:
            n = len(self._mesures_calibration)
            self.repos_micros = tuple(sum(m[i] for m in self._mesures_calibration) / n
                                      for i in range(4))
            print("Bruit de repos des 4 micros (G, D, Av, Ar) : {}".format(
                ", ".join("{:.0f}".format(v) for v in self.repos_micros)))
        self.oublier_son()

    @staticmethod
    def _db(a, b):
        import math
        return 10 * math.log10(max(a, 1e-6) / max(b, 1e-6))

    def direction_voix(self):
        """Direction de la voix d'après les 4 micros, ou None.

        Retourne (angle en rad, + = gauche, écart gauche/droite en dB,
        écart avant/arrière en dB). On n'utilise que l'énergie AJOUTÉE par
        la voix au bruit de repos de chaque micro.
        """
        import math
        if not self._mesures_voix:
            return None
        repos = self.repos_micros or (0.0, 0.0, 0.0, 0.0)
        n = len(self._mesures_voix)
        moy = [sum(m[i] for m in self._mesures_voix) / n for i in range(4)]
        g, d, av, ar = [max(moy[i] - repos[i], 1.0) for i in range(4)]
        if max(g, d, av, ar) < 50:          # la voix n'a presque rien ajouté
            return None
        ecart_gd = self._db(g, d)            # > 0 : plus fort à gauche
        ecart_aa = self._db(av, ar)          # > 0 : plus fort devant
        angle = math.atan2(ecart_gd, ecart_aa)
        return angle, ecart_gd, ecart_aa

    def oublier_son(self):
        """Les localisations déjà reçues ne concernent pas la prochaine phrase
        (bruit ignoré, réponse de Pepper, calibration)."""
        self._son_reference = self._lire_son()

    def debut_ecoute(self):
        """Une voix commence : on remet les mesures à zéro."""
        self._mesures_voix = []
        self._debut_parole = self._dernier_hochement = time.time()
        m = self.mesurer_micros()
        if m:
            self._mesures_voix.append(m)

    def pendant_ecoute(self):
        """À appeler pendant que la personne parle (à chaque morceau de son)."""
        maintenant = time.time()
        if maintenant - self._derniere_mesure >= 0.1:
            self._derniere_mesure = maintenant
            m = self.mesurer_micros()
            if m:
                self._mesures_voix.append(m)
        # Petit hochement de tête : « je vous écoute ».
        if maintenant - self._dernier_hochement >= HOCHEMENT_TOUTES_LES:
            self._dernier_hochement = maintenant
            self.hochement(amplitude=0.08)

    def hochement(self, amplitude=0.12):
        """Hochement de tête discret (non bloquant), relatif à la position actuelle."""
        try:
            self.motion.angleInterpolation("HeadPitch", [amplitude, 0.0],
                                           [0.3, 0.6], False, _async=True)
        except Exception:
            pass

    def fin_ecoute(self, snr_micros=None):
        """La personne a fini de parler : direction de la voix, regard, hochement.

        1. ALSoundLocalization (NAOqi) compare les DÉCALAGES D'ARRIVÉE du son
           sur les 4 micros. Mesuré sur le robot (test_direction.py, 31
           prises) : oreilles 8/8, droite 3/4, devant 6/8, derrière 0/4.
        2. Si NAOqi n'a rien localisé : le flux des 4 micros (quatre_micros.py)
           dit quel micro entend le mieux la voix (snr_micros = dB au-dessus
           du bruit, ordre G, D, Av, Ar). Si le micro gauche ou droit entend
           nettement mieux que l'autre, la personne est de ce côté.
        (getXMicEnergy, trop lissé, n'est plus qu'affiché.)
        Retourne une description pour le terminal.
        """
        energie = self.direction_voix()
        loc = None
        donnees = self._lire_son()
        if donnees and donnees != self._son_reference:
            try:
                azimut, _, confiance, _ = donnees[1]
                if confiance >= CONFIANCE_SON_MIN:
                    # Par rapport au torse, ramené entre -180° et +180°
                    # (NAOqi donne parfois 258° au lieu de -102°).
                    loc = angle_normalise(donnees[2][5] + azimut)
            except Exception:
                loc = None

        self._son_reference = donnees
        if energie:
            description = "énergie micros G/D {:+.1f} dB, Av/Ar {:+.1f} dB".format(
                energie[1], energie[2])
        else:
            description = "énergie des micros trop faible"
        cible = loc
        source = "localisation NAOqi (4 micros)"
        if cible is None and snr_micros is not None:
            ecart = float(snr_micros[0] - snr_micros[1])      # gauche - droite
            if abs(ecart) >= SEUIL_COTE_DB:
                cible = ANGLE_OREILLE if ecart > 0 else -ANGLE_OREILLE
                source = "micro {} plus proche ({:+.1f} dB)".format(
                    "gauche" if ecart > 0 else "droit", ecart)
        if cible is None:
            description = "direction inconnue — " + description

        self.derniere_direction = cible
        # Qui parle ? Un visage vu dans la direction de la voix est choisi
        # comme interlocuteur : le suivi du visage tourne alors la tête.
        personne = self.choisir_interlocuteur(cible)
        if personne:
            description += "\n           " + personne
        visage_vers_voix = (cible is not None and self.interlocuteur is not None
                            and abs(angle_normalise(self.interlocuteur["angle"] - cible))
                            <= ECART_VOIX_VISAGE)

        self.hochement()                              # « j'ai compris »
        if cible is None:
            return description

        cote = "devant" if abs(cible) < 0.35 else ("à gauche" if cible > 0 else "à droite")
        if abs(cible) > 2.0:
            cote = "derrière"
        texte = "voix {} ({:.0f}°, {}) — {}".format(cote, abs(cible) * 57.3, source, description)
        if not visage_vers_voix and not self.en_suivi:
            # Personne n'est vu de ce côté : la tête se tourne vers la voix
            # (pas pendant « suis-moi » : ALTracker dirige la tête).
            self.tourner_vers(cible)
        return texte

    def tourner_vers(self, angle):
        """Tourne la tête (et, si autorisé, le corps) vers l'angle donné."""
        try:
            lacet_actuel = self.motion.getAngles("HeadYaw", True)[0]
        except Exception:
            lacet_actuel = 0.0
        if abs(angle - lacet_actuel) < ECART_POUR_TOURNER:
            return
        # Le suivi automatique ramènerait la tête : on le met en pause le
        # temps de la réponse (il reprend ensuite et retrouve le visage).
        try:
            self.awareness.pauseAwareness()
            self.suivi_en_pause = True
        except Exception:
            pass
        try:
            if TOURNER_CORPS and abs(angle) > LIMITE_LACET:
                self.motion.moveTo(0.0, 0.0, angle, _async=True)
                self.motion.setAngles(["HeadYaw", "HeadPitch"], [0.0, -0.1], VITESSE_TETE)
            else:
                lacet = max(-LIMITE_LACET, min(LIMITE_LACET, angle))
                self.motion.setAngles(["HeadYaw", "HeadPitch"], [lacet, -0.1], VITESSE_TETE)
        except Exception as e:
            print("Erreur mouvement tête :", e)

    def deplacer(self, commande):
        """Exécute un ordre de commande_deplacement(). Retourne (phrase à
        dire avant de bouger, fonction qui bouge et décrit le résultat)."""
        import math
        genre, valeur = commande
        x = theta = 0.0
        if genre == "suivre":
            p = self.interlocuteur
            if p is None:
                return "Je ne vous vois pas. Mettez-vous devant moi, puis redites-le.", None
            if self.tracker is None:
                return "Je ne peux pas vous suivre pour le moment.", None
            return ("D'accord, je vous suis. Dites stop pour que je m'arrête.",
                    lambda: self.commencer_suivi(p["id"]))
        if genre == "avancer":
            x = min(valeur, DISTANCE_MAX)
            phrase = "J'avance."
        elif genre == "reculer":
            x = -min(valeur, DISTANCE_MAX)
            phrase = "Je recule."
        elif genre == "tourner":
            theta = valeur
            phrase = "Je me tourne."
        else:                                           # venir
            p = self.interlocuteur
            if p is None:
                # Pas de visage vu : Pepper va vers la VOIX (direction connue
                # par la localisation sonore), d'une distance par défaut.
                d = self.derniere_direction
                if d is None:
                    return "Je ne vous vois pas. Mettez-vous devant moi, s'il vous plaît.", None
                p = {"angle": d, "distance": DISTANCE_ARRET_PERSONNE + DISTANCE_PAR_DEFAUT}
            if p["distance"] <= DISTANCE_ARRET_PERSONNE + 0.1:
                return "Je suis déjà tout près de vous.", None
            theta = p["angle"] if abs(p["angle"]) > 0.2 else 0.0
            x = min(p["distance"] - DISTANCE_ARRET_PERSONNE, DISTANCE_MAX)
            phrase = "J'arrive."

        def bouger():
            """Retourne (description pour le terminal, phrase à dire si
            Pepper n'a pas pu bouger, ou None)."""
            m = self.motion
            try:
                m.setExternalCollisionProtectionEnabled("Move", True)
            except Exception:
                pass
            self._regler_securite()
            try:
                # Vidé avant : on saura si CE déplacement a été refusé.
                self.memory.insertData("ALMotion/MoveFailed", "")
            except Exception:
                pass
            try:
                avant = m.getRobotPosition(True)
                if theta:
                    m.moveTo(0.0, 0.0, theta)
                if x:
                    m.moveTo(x, 0.0, 0.0, [["MaxVelXY", VITESSE_MAX]])
                apres = m.getRobotPosition(True)
            except Exception as e:
                return "erreur de déplacement : {}".format(e), None
            fait = math.hypot(apres[0] - avant[0], apres[1] - avant[1])
            tourne = angle_normalise(apres[2] - avant[2]) * 57.3
            texte = "demandé {:+.2f} m / {:+.0f}°, fait {:.2f} m / {:+.0f}°".format(
                x, theta * 57.3, fait, tourne)
            try:
                echec = self.memory.getData("ALMotion/MoveFailed")
            except Exception:
                echec = None
            bouge = fait > 0.5 * abs(x) or abs(tourne) > 0.5 * abs(theta) * 57.3
            # Mouvement fait (au moins 80 %) : un obstacle vu à la fin n'est
            # pas un échec (vu : « fait 0.30 m », puis Safety « arrêté en route »).
            complet = ((not x or fait >= 0.8 * abs(x))
                       and (not theta or abs(tourne) >= 0.8 * abs(theta) * 57.3))
            if complet:
                if echec:
                    texte += " (obstacle vu à la fin : {})".format(echec)
                return texte, None
            # Rien n'a bougé, roues sans raideur : trappe de recharge ouverte
            # (NAOqi coupe alors les roues) ou mouvement interrompu. Au repos
            # les roues sont aussi à 0 : ce n'est un indice qu'APRÈS un échec.
            try:
                roues = m.getStiffnesses(["WheelFL", "WheelFR", "WheelB"])
            except Exception:
                roues = None
            if not bouge and not echec and roues is not None and max(roues) < 0.5:
                return (texte + " — rien n'a bougé, roues à {} (trappe de recharge "
                        "ouverte ?)".format([round(r, 1) for r in roues]),
                        "Je n'ai pas réussi à bouger. Redemandez-moi ; si cela "
                        "recommence, vérifiez la trappe de recharge derrière ma base.")
            if echec:
                # [cause, 0 = pas démarré / 1 = arrêté en route, [x, y, z]]
                try:
                    cause, etat, pos = echec
                    texte += " — REFUSÉ par NAOqi ({}, {}), obstacle à x={:.2f} m, y={:+.2f} m".format(
                        cause, "pas démarré" if etat == 0 else "arrêté en route", pos[0], pos[1])
                except Exception:
                    texte += " — REFUSÉ par NAOqi : {}".format(echec)
                return texte, ("Il y a un obstacle trop près de moi, je ne peux pas bouger. "
                               "Pouvez-vous me laisser un peu de place ?")
            if abs(x) > 0.05 and fait < 0.5 * abs(x):
                texte += " (n'a presque pas bougé : trappe de recharge ouverte ?)"
                return texte, "Je n'arrive pas à bouger."
            return texte, None

        return phrase, bouger

    # ------------------------------------------
    # « SUIS-MOI »
    # ------------------------------------------

    @property
    def en_suivi(self):
        return self._suivi_debut is not None

    def commencer_suivi(self, pid):
        """Pepper suit la personne pid en roulant (ALTracker, mode Move).
        Retourne (description, phrase si échec)."""
        t = self.tracker
        self._regler_securite()
        try:
            self.motion.setExternalCollisionProtectionEnabled("Move", True)
        except Exception:
            pass
        # (Pas de test des roues ici : au repos elles sont à 0 même trappe
        # fermée ; NAOqi les alimente au démarrage du mouvement.)
        try:
            # Le suivi automatique du regard gênerait ALTracker.
            self.awareness.pauseAwareness()
            self.suivi_en_pause = True
        except Exception:
            pass
        try:
            t.stopTracker()
            t.unregisterAllTargets()
            t.registerTarget("People", [pid])
            # Pepper reste à SUIVRE_DISTANCE derrière la personne
            # (tolérances : 10 cm, 10 cm, 0,3 rad).
            t.setRelativePosition([-SUIVRE_DISTANCE, 0.0, 0.0, 0.1, 0.1, 0.3])
            t.setMoveConfig([["MaxVelXY", SUIVRE_VITESSE]])
            t.setMode("Move")
            t.track("People")
        except Exception as e:
            self.arreter_suivi()
            return "erreur ALTracker : {}".format(e), "Je n'arrive pas à vous suivre."
        self._suivi_debut = self._suivi_vu = time.time()
        return "suivi de la personne #{} à {:.1f} m (arrêt : « stop », {:.0f} s max)".format(
            pid, SUIVRE_DISTANCE, SUIVRE_DUREE_MAX), None

    def arreter_suivi(self):
        if self.tracker is not None:
            for appel in (lambda: self.tracker.stopTracker(),
                          lambda: self.tracker.unregisterAllTargets(),
                          lambda: self.tracker.setMode("Head")):
                try:
                    appel()
                except Exception:
                    pass
        try:
            self.motion.stopMove()
        except Exception:
            pass
        duree = time.time() - self._suivi_debut if self._suivi_debut else 0.0
        self._suivi_debut = None
        if self.suivi_en_pause:
            try:
                self.awareness.resumeAwareness()
            except Exception:
                pass
            self.suivi_en_pause = False
        return duree

    def verifier_suivi(self):
        """À appeler régulièrement : arrête le suivi s'il dure trop ou si la
        personne est perdue. Retourne la phrase à dire, ou None."""
        if not self.en_suivi:
            return None
        maintenant = time.time()
        try:
            perdu = self.tracker.isTargetLost()
        except Exception:
            perdu = False
        if not perdu:
            self._suivi_vu = maintenant
        if maintenant - self._suivi_vu >= SUIVRE_PERDU_APRES:
            duree = self.arreter_suivi()
            print("Suivi arrêté : personne perdue de vue (après {:.0f} s).".format(duree))
            return "Je vous ai perdu de vue. Je m'arrête ici."
        if maintenant - self._suivi_debut >= SUIVRE_DUREE_MAX:
            self.arreter_suivi()
            print("Suivi arrêté : durée maximale ({:.0f} s).".format(SUIVRE_DUREE_MAX))
            return "Je m'arrête ici."
        return None

    def _regler_securite(self):
        if getattr(self, "_securite_origine", None) is None:
            try:
                self._securite_origine = self.motion.getOrthogonalSecurityDistance()
                self.motion.setOrthogonalSecurityDistance(DISTANCE_SECURITE)
            except Exception as e:
                print("Erreur distance de sécurité :", e)

    def reflechir(self):
        """Geste de réflexion (main au menton…) pendant Whisper + Ollama."""
        if not ANIMATION_REFLEXION:
            return
        try:
            self.animation_reflexion = self.animation_player.run(
                random.choice(GESTES_REFLEXION), _async=True)
        except Exception:
            self.animation_reflexion = None

    def _finir_reflexion(self):
        f = self.animation_reflexion
        self.animation_reflexion = None
        if f is None:
            return
        try:
            if not f.isFinished():
                f.cancel()
                f.wait(1500)
        except Exception:
            pass

    def apres_reponse(self):
        """Fin de l'échange : le suivi automatique du visage reprend."""
        self._finir_reflexion()
        self.oublier_son()
        if self.suivi_en_pause and not self.en_suivi:
            try:
                self.awareness.resumeAwareness()
            except Exception:
                pass
            self.suivi_en_pause = False

    # ------------------------------------------
    # 3 + 4. PAROLE AVEC GESTES
    # ------------------------------------------

    def _configurer_voix(self):
        global VOIX

        if VOIX == "piper":
            try:
                from piper import PiperVoice
                self.voix_piper = PiperVoice.load(MODELE_PIPER)
                self.audio_player = self.session.service("ALAudioPlayer")
                print("Voix Piper (fr_FR-siwis) chargée.")
                return
            except Exception as e:
                print("Voix Piper indisponible ({}) : voix de Pepper "
                      "réglée à la place.".format(e))
                VOIX = "pepper_claire"

        if VOIX == "pepper_claire":
            try:
                self.tts.setParameter("pitchShift", VOIX_PEPPER_HAUTEUR)
                self.tts.setParameter("speed", VOIX_PEPPER_VITESSE)
                self.tts.setParameter("doubleVoice", 0.0)
                self.tts.setVolume(VOIX_PEPPER_VOLUME)
                print("Voix de Pepper réglée (hauteur {}, vitesse {} %).".format(
                    VOIX_PEPPER_HAUTEUR, VOIX_PEPPER_VITESSE))
            except Exception as e:
                print("Erreur réglage voix :", e)

    def parler(self, texte):
        """Prononce le texte avec un geste adapté à CHAQUE phrase (bloquant)."""

        self._finir_reflexion()
        phrases_gestes = choisir_gestes_phrases(texte)
        gestes = [g.split("/")[-1] for _, g in phrases_gestes if g]
        if gestes:
            print("Gestes :", " → ".join(gestes))

        if self.voix_piper is not None:
            premier = next((g for _, g in phrases_gestes if g), None)
            self._parler_piper(texte, premier)
            return

        # Nos gestes sont placés phrase par phrase : on désactive les gestes
        # automatiques de NAOqi pour éviter qu'ils se superposent.
        mode = "disabled" if gestes else "contextual"
        try:
            self.animated_speech.say(texte_anime(phrases_gestes),
                                     {"bodyLanguageMode": mode})
        except Exception as e:
            print("Erreur parole animée ({}), parole simple.".format(e))
            self.tts.say(texte)

    def _parler_piper(self, texte, geste):
        import paramiko

        # 1. Synthèse sur le PC.
        with wave.open(FICHIER_PIPER_LOCAL, "wb") as f:
            if hasattr(self.voix_piper, "synthesize_wav"):
                self.voix_piper.synthesize_wav(texte, f)      # piper-tts >= 1.3
            else:
                self.voix_piper.synthesize(texte, f)          # piper-tts 1.2

        # 2. Envoi sur Pepper.
        ssh = paramiko.SSHClient()
        ssh.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            ssh.connect(self.ip_robot, username="nao", timeout=10)
            sftp = ssh.open_sftp()
            try:
                sftp.put(FICHIER_PIPER_LOCAL, FICHIER_PIPER_ROBOT)
            finally:
                sftp.close()
        finally:
            ssh.close()

        # 3. Geste + lecture en même temps.
        if geste:
            try:
                self.animation_player.run(geste, _async=True)
            except Exception:
                pass

        self.audio_player.playFile(FICHIER_PIPER_ROBOT)
