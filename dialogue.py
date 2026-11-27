"""
Logique de conversation de Pepper (sans robot) : utilisée par
pepper_autonome.py et par l'évaluation RAG/rag_eval_reponses.py.

Pour chaque question :
  1. correction des déformations de « ESIEE-IT » (Whisper) ;
  2. reformulation en requête autonome si la conversation a déjà
     commencé (le profil donné avant — diplôme, intérêts, campus — est
     repris : « Et pour moi ? » -> « formation ESIEE-IT après un BTS SIO ») ;
  3. recherche des passages du site officiel (RAG hybride) ;
  4. réponse courte d'Ollama, fondée uniquement sur ces passages ;
  5. nettoyage pour la voix (pas de listes, phrases limitées).
"""

import os
import re
import sys
import time

import requests

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "RAG"))

MODELE = "llama3.2:3b"
NB_PASSAGES = 4
MAX_PHRASES = 3            # au-delà, la réponse est coupée (Pepper doit rester bref)
MAX_MOTS = 45              # et au-delà de ce nombre de mots (phrases entières gardées)
# Température 0 (+ graine fixe) pour les faits : réponses stables, moins
# d'improvisation. Un peu de variété (0.4) seulement pour la conversation.
# Phrases qui renvoient ailleurs au lieu de répondre : supprimées.
RENVOIS = re.compile(r"site (internet|officiel|web)|notre page|sur le site|"
                     r"en visitant|consultez|document", re.I)
# Formules interdites (« selon les extraits… ») : retirées de la phrase.
FORMULES_SOURCE = re.compile(
    r"\b(selon|d'apr[eè]s|d.apr[eè]s|dans|sur la base de) (les|ces) "
    r"(extraits?|informations?|donn[ée]es)( fournies| fournis| disponibles| du site)?"
    r"( d'ESIEE-IT| officiel(le)?s?)?\s*,?\s*", re.I)
TOURS_MEMOIRE = 6          # nombre d'échanges gardés dans l'historique

# ------------------------------------------------------------------ CONSIGNES
# Le TYPE de chaque question est décidé par le code (Dialogue.type_question),
# puis le modèle reçoit UNE consigne adaptée : un petit modèle (3B) suit mal
# une consigne à plusieurs branches.

PRESENTATION = (
    "Tu es Pepper, le robot humanoïde d'accueil de l'école ESIEE-IT, l'école "
    "d'ingénieurs et d'experts IT du groupe CCI Paris Île-de-France (campus "
    "de Pontoise, Cergy et Paris). Tu parles à voix haute avec un visiteur en "
    "face de toi : lycéen, étudiant, parent, salarié, entreprise.\n"
)
STYLE = (
    "Ne dis jamais « selon les extraits », « d'après les informations » ou "
    "« selon le site ». Réponds dans la langue du visiteur, en une ou deux "
    "phrases courtes et claires (40 mots au maximum), sans liste ni markdown, "
    "car ta réponse est lue à voix haute : des phrases complètes avec un "
    "verbe, une seule idée par phrase, dans un ordre logique ou chronologique. "
    "Ne décris pas de gestes."
)

# Type 1 : question sur l'école.
PROMPT_ECOLE = PRESENTATION + (
    "La question porte sur l'école ESIEE-IT. Réponds uniquement avec les "
    "informations des extraits. N'invente jamais un chiffre, une date, un "
    "prix, un nom, une formation ou une adresse, et garde chaque chiffre "
    "attaché à ce qu'il concerne (temps plein ou alternance, formation, "
    "année). Ignore les extraits qui ne répondent pas. Si les extraits ne "
    "contiennent pas l'information, dis-le et conseille de contacter l'école "
    "(admissions@esiee-it.fr).\n"
    "Si le visiteur parle de son profil (diplôme, niveau, intérêts, budget, "
    "campus), propose la ou les formations qui lui correspondent en disant "
    "pourquoi, sans jamais proposer une formation d'un niveau qu'il a déjà. "
    "Si une information indispensable manque pour le conseiller (son niveau "
    "d'études par exemple), pose une seule question courte.\n" + STYLE
)

# Type 2 : question générale sans lien avec l'école.
PROMPT_GENERAL = PRESENTATION + (
    "La question n'a pas de lien avec l'école : réponds avec tes propres "
    "connaissances, comme d'habitude, simplement et justement. Si des "
    "informations en temps réel (date, heure, météo) sont fournies, "
    "utilise-les telles quelles. Si tu ne connais pas la réponse ou si c'est "
    "une actualité récente, dis-le simplement. Réponds normalement à toute "
    "question claire. Seulement si la phrase est incompréhensible ou parle "
    "d'une chose qui n'existe pas, n'invente pas d'explication : dis que tu "
    "n'as pas bien compris et demande de répéter.\n" + STYLE
)

# Type 3 : question générale sur un sujet que l'école enseigne.
PROMPT_SUJET = PRESENTATION + (
    "La question porte sur un sujet que l'école enseigne (un métier, un "
    "domaine comme la cybersécurité ou l'IA, l'alternance…). Réponds d'abord "
    "avec tes connaissances générales, en une ou deux phrases. Puis, "
    "seulement si un extrait parle d'une formation ou d'une action d'ESIEE-IT "
    "sur ce sujet, ajoute une seule phrase sur ce que propose ESIEE-IT, en "
    "reprenant exactement le nom de la formation. N'invente rien sur "
    "l'école : aucun chiffre, prix ou nom absent des extraits.\n" + STYLE
)

# Type 4 : simple conversation.
PROMPT_CONVERSATION = PRESENTATION + (
    "Le visiteur fait la conversation (bonjour, merci, qui es-tu…) : "
    "réponds naturellement et chaleureusement, et propose ton aide pour ses "
    "questions sur l'école ou sur autre chose.\n" + STYLE
)
PROMPT_SYSTEME = PROMPT_ECOLE      # (ancien nom, gardé pour compatibilité)

# Réponse fixe quand la base de l'école est indisponible : mieux vaut ne pas
# répondre que d'inventer (le modèle seul affirmait des choses fausses).
REPONSE_SANS_BASE = ("Désolé, je n'ai pas accès aux informations de l'école pour le "
                     "moment. Vous pouvez écrire à admissions@esiee-it.fr.")

# ------------------------------------------------------------- AIGUILLAGE
# Type 1 : mots propres à l'école, aux études et à l'admission.
DOMAINE_ECOLE = re.compile(
    r"esiee|[ée]cole|formations?\b|[ée]tudes?\b|[ée]tudier|cursus|programme ing|"
    # Noms des formations de l'école (« le parcours IA & Données de santé »).
    r"\bparcours\b|donn[ée]es de sant[ée]|ia (&|et) donn[ée]es|r[ée]seaux? (&|et) s[ée]curit|"
    r"syst[eè]mes intelligents|informatique (&|et) applications|lead dev|e3in|"
    r"business analyse|smart (&|and|et) green|concepteur d[ée]veloppeur|"
    r"d[ée]veloppeur de solutions|cycle ing|"
    r"cycle (ing|pr[ée]pa)|\bcours\b|professeur|\bprof\b|enseignant|campus|"
    r"admission|admis\b|inscri|candidat|postuler|dossier|concours|galaxy|"
    r"parcoursup|rentr[ée]e|frais|tarif|co[uû]te?\b|prix|payer|gratuit|bourse|"
    r"financer|dipl[oô]me|\bbac\b|bac ?\+|\bbts\b|\bbut\b|\bdut\b|licence|"
    r"masters?\b|mast[eè]re|bachelor|pr[ée]pa\b|coding factory|\bvae\b|\bcpf\b|"
    r"rncp|\bcti\b|erasmus|logement|r[ée]sidence|association|\bbde\b|"
    r"portes? ouvertes?|\bjpo\b|handicap|directeur|directrice|contact|"
    r"t[ée]l[ée]phone|e-?mail|adresse|alumni|laboratoire|project lab|"
    r"chez vous|vous proposez|vous avez|votre|vos\b|je peux faire|pour moi|"
    r"\bm1\b|\bl3\b|\bl2\b|terminale|lyc[ée]e|"
    # « À partir de quelle année peut-on faire de l'alternance ? »
    r"quelle ann[ée]e|\d(re|e|[eè]me) ann[ée]e|(premi[eè]re|deuxi[eè]me|troisi[eè]me) ann[ée]e|"
    r"[àa] partir de quand|d[eè]s la (1|premi)", re.I)

# Type 3 : sujets que l'école enseigne (question générale sur ces sujets).
SUJETS_ENSEIGNES = re.compile(
    r"cybers[ée]curit|s[ée]curit[ée] informatique|hacker|pentest|"
    r"intelligence artificielle|\bia\b|\bai\b|machine learning|deep learning|"
    r"\bdata\b|donn[ée]es|big data|data scien|d[ée]veloppeu|d[ée]veloppement (web|logiciel)|"
    r"programm(ation|eur)|\bcoder\b|\bcode\b|informatique|robotique|r[ée]seaux?\b|"
    r"\bcloud\b|devops|jeux? vid[ée]o|r[ée]alit[ée] virtuelle|\bvr\b|\biot\b|"
    r"objets connect|domotique|smart (building|city)|business analy|scrum|"
    r"agil|alternance|apprentissage|apprenti|\bstage\b|m[ée]tier|d[ée]bouch|"
    r"salaire|ing[ée]nieur|entrepreneuri|num[ée]rique responsable|green it|logiciel", re.I)

# Type 4 : simple conversation (message court).
CONVERSATION = re.compile(
    r"^\W*(bonjour|bonsoir|salut|coucou|hello|hi|hey|merci|au revoir|[àa] bient[oô]t|"
    r"bonne (journ[ée]e|soir[ée]e)|ok|d'accord|super|g[ée]nial|cool|parfait|"
    r"[çc]a va|comment [çc]a va|comment vas[- ]tu|comment allez[- ]vous|"
    r"qui es[- ]tu|tu es qui|t'es qui|qui [eê]tes[- ]vous|comment tu t'appelles|"
    r"tu t'appelles comment|quel est ton nom|tu fais quoi|que sais[- ]tu faire|"
    r"tu sais faire quoi|tu es un robot|pepper)\b", re.I)

# Question en temps réel -> horloge du PC, météo Open-Meteo.
TEMPS_REEL = re.compile(
    r"m[ée]t[ée]o|quel temps|temps qu.il fait|il fait (froid|chaud|beau)|"
    r"temp[ée]rature|pleu[tv]|pluie|neige|soleil|"
    r"quelle heure|l.heure|quel jour|quelle date|on est le combien|"
    r"aujourd.hui on est|date d.aujourd", re.I)

JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août",
        "septembre", "octobre", "novembre", "décembre"]
METEO_CODES = {0: "ciel dégagé", 1: "plutôt dégagé", 2: "partiellement nuageux",
               3: "couvert", 45: "brouillard", 48: "brouillard givrant",
               51: "bruine légère", 53: "bruine", 55: "bruine forte",
               61: "pluie faible", 63: "pluie", 65: "forte pluie",
               71: "neige faible", 73: "neige", 75: "forte neige",
               80: "averses", 81: "averses", 82: "fortes averses",
               95: "orage", 96: "orage avec grêle", 99: "orage avec grêle"}
# Position du campus de Pontoise (seule donnée envoyée au service météo).
METEO_URL = ("https://api.open-meteo.com/v1/forecast?latitude=49.05&longitude=2.10"
             "&current=temperature_2m,weather_code,wind_speed_10m"
             "&daily=temperature_2m_max,temperature_2m_min&forecast_days=1"
             "&timezone=Europe%2FParis")


def infos_temps_reel(question):
    """Date, heure et, si demandée, météo actuelle à Pontoise."""
    from datetime import datetime
    maintenant = datetime.now()
    lignes = ["Informations en temps réel : nous sommes le {} {} {} {}, il est {}h{:02d}."
              .format(JOURS[maintenant.weekday()], maintenant.day,
                      MOIS[maintenant.month - 1], maintenant.year,
                      maintenant.hour, maintenant.minute)]
    if re.search(r"m[ée]t[ée]o|temps|il fait|temp[ée]rature|pleu|pluie|neige|soleil",
                 question, re.I):
        try:
            d = requests.get(METEO_URL, timeout=4).json()
            c = d["current"]
            lignes.append("Météo actuelle à Pontoise : {}, {:.0f} °C, vent {:.0f} km/h ; "
                          "aujourd'hui entre {:.0f} et {:.0f} °C.".format(
                              METEO_CODES.get(c["weather_code"], "temps variable"),
                              c["temperature_2m"], c["wind_speed_10m"],
                              d["daily"]["temperature_2m_min"][0],
                              d["daily"]["temperature_2m_max"][0]))
        except Exception:
            lignes.append("La météo n'est pas disponible (pas de connexion internet).")
    return "\n".join(lignes)


def reponse_temps_reel(question):
    """Réponse directe (sans LLM) à l'heure, la date ou la météo : le petit
    modèle refusait parfois (« je n'ai pas accès au temps réel ») alors que
    l'information lui était fournie."""
    from datetime import datetime
    m = datetime.now()
    parties = []
    if re.search(r"heure", question, re.I):
        parties.append("Il est {}h{:02d}.".format(m.hour, m.minute))
    if re.search(r"jour|date|on est le|combien", question, re.I):
        parties.append("Nous sommes le {} {} {} {}.".format(
            JOURS[m.weekday()], m.day, MOIS[m.month - 1], m.year))
    if re.search(r"m[ée]t[ée]o|temps|il fait|temp[ée]rature|pleu|pluie|neige|soleil|froid|chaud",
                 question, re.I):
        try:
            d = requests.get(METEO_URL, timeout=4).json()
            c = d["current"]
            parties.append("À Pontoise, le temps est {} avec {:.0f} degrés, et entre {:.0f} "
                           "et {:.0f} degrés aujourd'hui.".format(
                               METEO_CODES.get(c["weather_code"], "variable"),
                               c["temperature_2m"], d["daily"]["temperature_2m_min"][0],
                               d["daily"]["temperature_2m_max"][0]))
        except Exception:
            parties.append("Je n'arrive pas à obtenir la météo pour le moment.")
    return " ".join(parties)


PROMPT_REFORMULATION = (
    "Tu prépares des requêtes pour un moteur de recherche sur l'école "
    "ESIEE-IT. À partir de la conversation et de la nouvelle question, "
    "écris UNE requête de recherche autonome en français : elle reprend la "
    "nouvelle question et ajoute les éléments utiles dits avant par la "
    "personne (diplôme, niveau d'études, formation dont on parle, intérêt, "
    "campus, alternance ou temps plein). « L'école » désigne ESIEE-IT. "
    "Réponds seulement par la requête, sans guillemets ni explication."
)

# Enrichissement de la requête : les mots du quotidien sont complétés par
# le vocabulaire du site (« marocain » -> « étudiants internationaux »).
# Formation nommée par le visiteur -> titre exact de sa fiche (la recherche
# la trouve alors en premier ; l'enrichissement général est désactivé).
FORMATIONS_NOMMEES = [
    (r"donn[ée]es de sant[ée]|ia (&|et) donn[ée]es",
     "Cycle Ingénieur Parcours IA & Données en alternance santé"),
    (r"r[ée]seaux? (&|et) s[ée]curit", "Cycle ingénieur parcours Réseaux & Sécurité en alternance"),
    (r"syst[eè]mes intelligents", "Cycle ingénieur parcours Systèmes Intelligents et Durables"),
    (r"informatique (&|et) applications", "Cycle ingénieur Parcours Informatique & Applications"),
    (r"lead dev", "Bac+5 Manager en Ingénierie Informatique Parcours Lead Dev"),
    (r"jeux? vid[ée]o.*(bac|parcours|formation)|(bac|parcours|formation).*jeux? vid[ée]o",
     "Bac+5 Manager en Ingénierie Informatique Parcours Développeur VR et Jeux Vidéo"),
    (r"business analy", "Bac+5 Consultant en Business Analyse"),
    (r"concepteur d[ée]veloppeur", "Bac+3 Concepteur Développeur d'Applications Coding Factory"),
    (r"licence (cnam|informatique)", "Licence informatique CNAM L3 en 1 an"),
    (r"pr[ée]pa|cycle pr[ée]paratoire", "Programme Ingénieur Cycle préparatoire intégré"),
]

EXPANSIONS = [
    # Budget : aides et financement.
    (r"argent|moyens|payer|pay[ée]|financ|budget|bourse",
     "financement alternance gratuit bourses aides"),
    # Prix : tarifs annuels.
    (r"cher|co[uû]t|prix|tarif|gratuit|c'est combien|combien [çc]a|[çc]a fait combien",
     "tarif temps plein par an frais de candidature alternance gratuit"),
    (r"[ée]trang|internationa|marocain|alg[ée]rien|tunisien|s[ée]n[ée]gal|ivoir|"
     r"camerou|libanais|chinois|indien|africain|nationalit|visa|titre de s[ée]jour",
     "étudiants internationaux"),
    # « Master » : le site parle de Bac+5 (titre RNCP niveau 7) et d'ingénieur.
    (r"\bmasters?\b|mast[eè]re|\bm2\b|bac ?\+ ?5",
     "Bac+5 niveau 7 Expert en ingénierie informatique cycle ingénieur"),
    (r"\bia\b|intelligence artificielle|machine learning|data|donn[ée]es",
     "IA intelligence artificielle Big Data données"),
    # « À partir de quelle année » = année d'études, pas âge ni date.
    (r"quelle ann[ée]e|[àa] partir de quand|d[eè]s (la|quelle)",
     "entrée en 1ère année 2e année 3e année possible dès la première année"),
    (r"entreprises?|recrut|partenaires?|employeur",
     "Ils nous font confiance entreprises partenaires témoignages recrutement apprentis"),
    (r"handicap|dyslex|malvoyant|malentendant|am[ée]nagement",
     "référent handicap referenthandicap@esiee-it.fr"),
    (r"reconver|salari[ée]|exp[ée]rience pro|ann[ée]es? de travail|reprendre (mes|les) [ée]tudes",
     "reconversion VAE validation des acquis formation continue CPF"),
    (r"logement|loger|appartement|r[ée]sidence|h[ée]berg", "logement étudiant Studapart"),
    (r"\bjpo\b|portes? ouvertes?|visiter", "journées portes ouvertes dates"),
]

# Niveau d'études de la personne -> section du catalogue des formations.
NIVEAUX = [
    ("Bac+4", r"\bm1\b|master ?1|bac ?\+ ?4|quatri[eè]me ann[ée]e|"
              r"(je suis|je fais|j'ai|je finis|en train de faire)\s*(en |un |une |mon )?master\b"),
    # « bachelor » / « licence » seulement s'il s'agit du diplôme (obtenu ou
    # en cours) de la personne, pas de la formation qu'elle demande.
    ("Bac+3", r"\bl3\b|licence ?3|bac ?\+ ?3|\bbut ?3\b|troisi[eè]me ann[ée]e de but|"
              r"(j'ai|je finis|je termine|je fais|je pr[ée]pare|je suis en|"
              r"je suis en train de faire|en train de faire|titulaire d'|"
              r"dipl[oô]m[ée] d')\s*(un |une |mon |ma |en )?(bachelor|licence)"),
    ("Bac+2", r"\bbts\b|\bbut ?2?\b|\bdut\b|\bl2\b|licence ?2|bac ?\+ ?2|prépa|cpge|"
              r"deuxi[eè]me ann[ée]e de (but|licence)"),
    ("Bac", r"terminale|lyc[ée]en|lyc[ée]e\b|\bsti2d\b|j'ai (eu )?mon bac|"
            r"apr[eè]s (le|mon) bac|bachelier|\bbac\b(?! ?\+)"),
    ("continue", r"salari[ée]|chef de projet|en poste|mon entreprise|certification"),
]
# Formations compatibles avec le niveau de la personne (niveau d'entrée
# des fiches) : son niveau, ou le niveau juste en dessous (entrée en cours
# de cursus, ex. un BTS peut entrer en 3e année d'un Bachelor post-bac).
NIVEAUX_COMPATIBLES = {
    # Bac+3 : seulement les formations post-Bac+3 (pas la Licence CNAM,
    # qui est une L3, à quelqu'un qui fait déjà une licence).
    "Bac": {"Bac"}, "Bac+2": {"Bac+2", "Bac"}, "Bac+3": {"Bac+3"},
    "Bac+4": {"Bac+4", "Bac+3"}, "continue": None,
}
SECTION_CATALOGUE = {
    "Bac": "après le Bac", "Bac+2": "après un Bac+2", "Bac+3": "après un Bac+3",
    "Bac+4": "après un Bac+4", "continue": "Formation continue",
}

# Relance : la question n'a de sens qu'avec la précédente.
RELANCE = re.compile(
    # « C'est quoi X ? » est une nouvelle question ; « C'est combien ? » une relance.
    r"^\s*(et|mais|aussi|alors|donc|du coup|pareil|m[eê]me chose|[çc]a|"
    r"c'est (combien|o[uù]|quand|possible|gratuit|cher|loin|long|bien|pour qui)|"
    r"elle|il|celle|celui|laquelle|lequel|combien [çc]a)\b"
    r"|\b(elle|il) (dure|co[uû]te|se passe|est)\b|\bla faire\b|\ble faire\b"
    r"|\bpour moi\b|\bchez vous\b|\bje peux faire\b", re.I)
# Question d'orientation : « que me conseilles-tu ? », « je peux faire quoi ? ».
ORIENTATION = re.compile(
    r"conseill|recommand|quelles? formations?|que (puis|peux)[- ]je|je peux faire|"
    r"pour moi|qu'est[- ]ce que je peux|quoi faire|faire quoi|fais quoi|orient|"
    r"possible|accessible|apr[eè]s (mon|le|mes|ma)|chez vous|vous avez quoi|"
    r"quel(le)? (cursus|parcours|programme)|que choisir|choisir", re.I)

# Le visiteur décrit son profil (diplôme, situation) : « je fais quoi à
# l'école ? » n'en est PAS un, « je fais un BTS » si.
PROFIL = re.compile(
    r"\b(j'ai (un|une|mon|ma|le|la|eu|\d+ ans)|je suis (en|un|une|au|à|salari|[ée]tudiant|"
    r"lyc[ée]en|parent|chef|responsable|dans)|je finis|je termine|je pr[ée]pare|"
    r"je fais (un|une|mon|ma|des|du|de la)|j'habite|je travaille|mon fils|ma fille|"
    r"je viens (de|d'))\w*", re.I)       # \w* : « salari » + « é »

# Whisper déforme souvent « ESIEE-IT » (« CIT », « les IIT », « ESI IT »…).
VARIANTES_ESIEE_IT = re.compile(
    r"\b(?:l(?:'|’|es?\s+))?(?:"
    r"e\.?\s?s\.?\s?i\.?\s?e\.?\s?e?\.?[\s\-_0.]*i\.?\s?t\.?"   # E.S.I.E.E. I.T., ESIE IT, ESIEE0IT
    r"|e?si+e*[\s-]*i\s?t|esiet|isiet|isi[\s-]?it|esie[\s-]?it|ezi[\s-]?it"
    r"|easy[\s-]?it|c[\s.-]?i[\s.-]?t\.?|i[\s.-]?i[\s.-]?t\.?"
    r"|[ée]cole sup[ée]rieure d'ing[ée]nieurs et d'experts? (?:en )?i\.?t\.?"
    r")(?=[\s.,;:!?]|$)", re.I)


# Texte tapé vite ou mal transcrit : apostrophes et accents manquants.
SAISIE = [
    (r"\b(c|j|l|d|qu|n|s|m|t)\s(est|ai|a|ecole|école|esiee|alternance|"
     r"informatique|ingenieur|ingénieur|inscri\w*|admission\w*|on|il|elle|y)\b", r"\1'\2"),
    (r"\b(c'est|se trouve|est|sont|situ[ée]e?s?|aller|habite)\s+ou\b", r"\1 où"),
    (r"^\s*ou\s+(est|sont|se|se trouve|ça|ca|on|je|il|elle|aller)\b", r"où \1"),
    (r"\bou\s*\?", "où ?"),
]


def corriger_transcription(texte):
    """Corrige la saisie (apostrophes, « ou » -> « où ») et remplace les
    déformations de « ESIEE-IT » produites par Whisper ou par une faute
    de frappe."""
    for motif, remplacement in SAISIE:
        texte = re.sub(motif, remplacement, texte, flags=re.I)
    return VARIANTES_ESIEE_IT.sub("ESIEE-IT", texte)


def pour_la_parole(texte, max_phrases=MAX_PHRASES):
    """Retire la mise en forme et limite le nombre de phrases."""
    texte = texte.strip()
    # Réponse coupée par la limite de longueur : la phrase inachevée est retirée.
    if texte and not re.search(r"[.!?»)]\s*$", texte):
        coupe = max(texte.rfind(". "), texte.rfind("! "), texte.rfind("? "))
        if coupe > len(texte) * 0.6:           # la fin de phrase garde l'essentiel
            texte = texte[:coupe + 1]
        else:                                  # sinon : coupe à la dernière virgule
            virgule = texte.rfind(", ")
            texte = (texte[:virgule] if virgule > len(texte) * 0.5 else texte) + "."
    # « Selon les extraits, … » : formule retirée, majuscule remise.
    texte = FORMULES_SOURCE.sub("", texte)
    texte = re.sub(r"(^|[.!?]\s+)([a-zà-ÿ])", lambda m: m.group(1) + m.group(2).upper(), texte)
    lignes = []
    for l in texte.split("\n"):
        l = re.sub(r"^\s*([-*•]|\d+[.)])\s+", "", l)   # puces, numéros
        l = re.sub(r"[*_#`]+", "", l).strip()
        if l:
            lignes.append(l if re.search(r"[.!?:;,]$", l) else l + ",")
    texte = " ".join(lignes).strip()
    texte = re.sub(r",$", ".", texte)
    texte = re.sub(r":\s*,", ":", texte)
    # Coupe aux fins de phrase (sans couper « 6.5 » ni « M. »).
    phrases = re.split(r"(?<=[.!?])\s+(?=[A-ZÀ-ÖØ-Ý0-9«])", texte)
    phrases = [re.sub(r",?\s*(sur|dans) le site (officiel|internet|web)( d'ESIEE-IT)?", "", p)
               for p in phrases]
    # Renvois vers le site supprimés, sauf si c'est toute la réponse.
    utiles = [p for p in phrases if not RENVOIS.search(p)] or phrases
    gardees, total = [], 0
    for p in utiles[:max_phrases]:
        n = len(p.split())
        if gardees and total + n > MAX_MOTS:
            break
        gardees.append(p)
        total += n
    return " ".join(gardees).strip()


class Dialogue:
    def __init__(self, ollama_url="http://127.0.0.1:11434/api/chat", modele=MODELE,
                 rag=True, reformuler=True, journal=print):
        self.url = ollama_url
        self.modele = modele
        self.reformuler_actif = reformuler
        self.journal = journal or (lambda *a: None)
        self.recherche = None
        # rag=False : mode de comparaison de l'évaluation (« sans RAG »).
        self.rag_actif = rag
        self.historique = []          # [{"role": "user"/"assistant", "content": …}]
        self.dernier_mode = None
        if rag:
            self.charger_rag()

    # ------------------------------------------------------------ RAG
    def charger_rag(self):
        try:
            from rag_recherche import Recherche
            t0 = time.time()
            self.recherche = Recherche()
            self.recherche.rechercher("ESIEE-IT", k=1)        # préchauffe
            self.journal("Base de connaissances ESIEE-IT chargée ({} passages, {:.1f} s)"
                         .format(len(self.recherche.chunks), time.time() - t0))
        except Exception as e:
            self.recherche = None
            self.journal("ATTENTION : base de connaissances indisponible ({}). Ollama est-il "
                         "lancé ? Sans la base, Pepper refusera les questions sur l'école "
                         "(nouvel essai à chaque question).".format(str(e)[:120]))

    def _ollama(self, messages, temperature=0.1, max_tokens=170):
        r = requests.post(self.url, json={
            "model": self.modele, "messages": messages, "stream": False,
            "keep_alive": "30m",
            "options": {"temperature": temperature, "num_predict": max_tokens, "seed": 42},
        }, timeout=120)
        r.raise_for_status()
        return r.json()["message"]["content"].strip()

    def _questions_precedentes(self):
        return [m["content"] for m in self.historique if m["role"] == "user"]

    def niveau(self, question):
        """Niveau d'études de la personne, d'après la question puis l'historique."""
        for texte in [question] + self._questions_precedentes()[::-1]:
            for niveau, motif in NIVEAUX:
                if re.search(motif, texte, re.I):
                    return niveau
        return None

    def requete(self, question):
        """Requête de recherche autonome.

        Mode « regles » (par défaut) : une relance (« Et en alternance ? »,
        « Elle se passe où ? ») est complétée par la question précédente,
        le profil donné avant (« J'ai un BTS SIO ») est ajouté, puis la
        requête est enrichie avec le vocabulaire du site.
        Mode « llm » : reformulation par Ollama (testé : moins fiable).
        """
        base = re.sub(r"\b(l'|l’|cette |votre |ton |ta |notre )\s*[ée]cole\b",
                      "ESIEE-IT", question, flags=re.I)
        # Le nom de l'école dit seul (« ESIEE-IT ? ») : présenter l'école.
        if re.fullmatch(r"\W*(l'|c'est quoi |et )?(ESIEE-IT|[ée]cole)\W*", question, re.I):
            return ("Qu'est-ce que ESIEE-IT ? présentation de l'école d'ingénieurs et "
                    "d'experts IT chiffres clés programmes campus")
        precedentes = self._questions_precedentes()
        if self.reformuler_actif == "llm" and self.historique:
            base = self._reformuler_llm(question) or base
        elif self.reformuler_actif and precedentes:
            # Relance = question qui ne nomme pas elle-même son sujet.
            autonome = re.search(r"esiee|formation|bachelor|licence|ing[ée]nieur|bac\s?\+|"
                                 r"campus|coding|alternance|bourse|erasmus|vae|cpf|admission",
                                 question, re.I)
            courte_relance = RELANCE.match(question) and len(question.split()) <= 5
            if courte_relance or (not autonome and (RELANCE.search(question)
                                                     or len(question.split()) <= 4)):
                base = precedentes[-1] + " " + base
            profils = [p for p in precedentes if PROFIL.search(p) and p not in base]
            if profils:
                base = profils[-1] + " " + base
        nommees = [titre for motif, titre in FORMATIONS_NOMMEES if re.search(motif, question, re.I)]
        if nommees:
            # Formation précise : son titre exact, sans enrichissement général.
            return " ".join([base] + nommees)
        ajouts = [termes for motif, termes in EXPANSIONS if re.search(motif, base, re.I)]
        return " ".join([base] + ajouts)

    def _reformuler_llm(self, question):
        conversation = "\n".join(
            ("Personne : " if m["role"] == "user" else "Pepper : ") + m["content"]
            for m in self.historique[-6:])
        try:
            requete = self._ollama([
                {"role": "system", "content": PROMPT_REFORMULATION},
                {"role": "user", "content": "Conversation :\n{}\n\nNouvelle question : {}"
                 .format(conversation, question)},
            ], temperature=0.0, max_tokens=60)
            requete = requete.strip().split("\n")[0]
            requete = re.sub(r"^(requ[êe]te( de recherche)?\s*:\s*)", "", requete, flags=re.I)
            requete = requete.strip().strip('"«» ')
            return requete if len(requete) > 5 else None
        except Exception as e:
            self.journal("Reformulation impossible :", e)
            return None

    def passages(self, requete, niveau=None):
        """Passages du site ; si le niveau d'études est connu, la section
        correspondante du catalogue des formations est ajoutée en premier."""
        if self.recherche is None:
            return []
        resultats = []
        if niveau:
            cle = SECTION_CATALOGUE[niveau]
            for c in self.recherche.chunks:
                m = c["metadata"]
                if m["type_document"] == "catalogue" and cle in m["section"]:
                    resultats.append({"id": c["id"], "texte": c["texte"], "metadata": m})
        compatibles = NIVEAUX_COMPATIBLES.get(niveau) if niveau else None
        try:
            ids = {r["id"] for r in resultats}
            for r in self.recherche.rechercher(requete, k=NB_PASSAGES + 8):
                entree = r["metadata"].get("niveau_entree")
                # Fiche d'une formation inaccessible ou trop basse : écartée.
                if compatibles and entree and entree not in compatibles:
                    continue
                if r["id"] not in ids and len(resultats) < NB_PASSAGES + 2:
                    resultats.append(r)
        except Exception as e:
            self.journal("Erreur recherche RAG :", e)
        return resultats

    # ------------------------------------------------------ AIGUILLAGE
    def type_question(self, question):
        """Type de la question, décidé par règles (rapide et testable) :

        « ecole »        1. question sur ESIEE-IT -> extraits seulement ;
        « general »      2. question sans lien avec l'école -> connaissances
                            (+ horloge et météo si c'est du temps réel) ;
        « sujet »        3. question générale sur un sujet enseigné ->
                            connaissances, puis une phrase sur ESIEE-IT ;
        « conversation » 4. bonjour, merci, qui es-tu -> réponse naturelle.
        """
        mots = len(question.split())
        # Mots qui ne signalent l'école que s'ils sont seuls (« votre aide »).
        sans_faibles = re.sub(r"chez vous|vous proposez|vous avez|votre|vos\b|"
                              r"je peux faire|pour moi", " ", question, flags=re.I)
        ecole_fort = DOMAINE_ECOLE.search(sans_faibles) or PROFIL.search(question)
        if CONVERSATION.search(question) and mots <= 8 and not ecole_fort:
            return "conversation"
        # Un mot clairement scolaire (« VAE », « campus ») ou un profil : école.
        if ecole_fort:
            return "ecole"
        # Suite d'une question sur l'école (« Cite les entreprises »).
        if self.dernier_mode == "ecole" and re.search(
                r"entreprises?|recrut|partenaires?|cite|liste|lesquel|exemples?|noms?",
                question, re.I):
            return "ecole"
        # Relance courte (« Et en alternance ? ») : même type que la question d'avant.
        if self.dernier_mode in ("ecole", "sujet") and RELANCE.match(question) and mots <= 5:
            return self.dernier_mode
        if TEMPS_REEL.search(question):
            return "general"
        if ecole_fort or DOMAINE_ECOLE.search(question):
            return "ecole"
        if SUJETS_ENSEIGNES.search(question):
            return "sujet"
        # Relance (« Et en alternance ? ») : même type que la question d'avant.
        if self.dernier_mode in ("ecole", "sujet") and RELANCE.search(question):
            return self.dernier_mode
        return "general"

    mode = type_question          # (ancien nom)

    def _reponse_libre(self, prompt, contenu, temperature=0.0):
        brut = self._ollama([{"role": "system", "content": prompt}]
                            + self.historique + [{"role": "user", "content": contenu}],
                            temperature=temperature)
        return pour_la_parole(brut)

    # ------------------------------------------------------- RÉPONSE
    def repondre(self, question):
        """Retourne un dict : reponse, mode, requete, sources, contexte, temps."""
        mode = self.type_question(question)
        self.journal("   type : " + {
            "ecole": "1. question sur l'école (extraits seulement)",
            "general": "2. question générale (connaissances du modèle)",
            "sujet": "3. sujet enseigné (connaissances + une phrase sur ESIEE-IT)",
            "conversation": "4. conversation"}[mode])
        if mode in ("ecole", "sujet") and self.recherche is None and self.rag_actif:
            # Base indisponible au démarrage (Ollama pas encore lancé ?) : on réessaie.
            self.charger_rag()
        if mode == "ecole" and self.recherche is None and self.rag_actif:
            # Sans la base, ne JAMAIS répondre sur l'école de mémoire (inventions).
            self.journal("   ATTENTION : base indisponible, pas de réponse inventée")
            res = {"reponse": REPONSE_SANS_BASE, "requete": question, "contexte": "",
                   "sources": [], "temps": {"recherche": 0.0, "llm": 0.0, "total": 0.0}}
        elif mode == "sujet" and self.recherche is None and self.rag_actif:
            # Sujet enseigné sans la base : connaissances générales seulement.
            t0 = time.time()
            reponse = self._reponse_libre(PROMPT_GENERAL, question)
            t = round(time.time() - t0, 2)
            res = {"reponse": reponse, "requete": question, "contexte": "",
                   "sources": [], "temps": {"recherche": 0.0, "llm": t, "total": t}}
        elif mode in ("ecole", "sujet"):
            res = self._repondre_avec_extraits(question, mode)
        else:
            t0 = time.time()
            contexte, reponse = "", ""
            if mode == "general" and TEMPS_REEL.search(question):
                # Heure, date, météo : réponse directe, sans le modèle.
                reponse = reponse_temps_reel(question)
                contexte = infos_temps_reel(question)
                self.journal("   (réponse directe : horloge / météo)")
            if not reponse:
                contenu = (contexte + "\n\nQuestion du visiteur : " + question) if contexte else question
                prompt = PROMPT_CONVERSATION if mode == "conversation" else PROMPT_GENERAL
                reponse = self._reponse_libre(prompt, contenu, 0.4 if mode == "conversation" else 0.0)
            t = round(time.time() - t0, 2)
            res = {"reponse": reponse, "requete": question, "contexte": contexte,
                   "sources": [], "temps": {"recherche": 0.0, "llm": t, "total": t}}
        res["mode"] = mode
        self.dernier_mode = mode
        # L'historique garde les questions sans les extraits (plus léger).
        self.historique += [{"role": "user", "content": question},
                            {"role": "assistant", "content": res["reponse"]}]
        self.historique = self.historique[-2 * TOURS_MEMOIRE:]
        return res

    def _repondre_avec_extraits(self, question, mode):
        """Types 1 (école) et 3 (sujet enseigné) : recherche puis réponse."""
        t0 = time.time()
        requete = self.requete(question)
        # Le niveau d'études ne sert (catalogue + filtre) que pour une question
        # d'orientation ou si la question donne elle-même un niveau : pour une
        # formation précise (« les modules du parcours IA ? »), pas de filtre.
        niveau = None
        if mode == "ecole":
            niveau_question = next((n for n, motif in NIVEAUX
                                    if re.search(motif, question, re.I)), None)
            if niveau_question or ORIENTATION.search(question):
                niveau = niveau_question or self.niveau(question)
        if requete != question:
            self.journal("   recherche : " + requete)
        if niveau:
            self.journal("   niveau d'études détecté : " + niveau)
        resultats = self.passages(requete, niveau)
        if mode == "sujet":
            resultats = resultats[:3]      # une seule phrase sur l'école : peu d'extraits
        elif niveau and niveau != "continue":
            # Orientation : le catalogue du niveau d'abord, et seulement 2 autres
            # extraits (sinon les témoignages et conseils généraux dominent).
            catalogue = [r for r in resultats if r["metadata"]["type_document"] == "catalogue"]
            autres = [r for r in resultats if r["metadata"]["type_document"]
                      in ("fiche_formation", "page_formation", "faq")]
            resultats = catalogue + autres[:2]
        t_rag = time.time() - t0
        blocs = []
        for i, r in enumerate(resultats, 1):
            texte = "\n".join(l for l in r["texte"].split("\n") if not l.startswith("Type :"))
            blocs.append("[{}] {}".format(i, texte))
            self.journal("   source {} : {} > {}".format(
                i, r["metadata"]["titre_document"][:60], r["metadata"]["section"][:40]))
        contexte = "\n\n".join(blocs)
        if contexte:
            contenu = ("Extraits du site officiel d'ESIEE-IT :\n\n" + contexte
                       + "\n\nQuestion du visiteur : " + question)
        else:
            contenu = question
        if mode == "ecole" and contexte and re.search(r"\bmasters?\b|mast[eè]re", question, re.I):
            contenu += ("\n\n(Note : ESIEE-IT ne délivre pas de diplôme appelé « master », "
                        "mais des formations de même niveau : les Bac+5 (titre RNCP "
                        "niveau 7) et le diplôme d'ingénieur. Présente celles qui "
                        "correspondent à la demande.)")
        if mode == "ecole" and contexte and niveau and niveau != "continue":
            # Rappel explicite : le petit modèle oublie sinon le niveau.
            contenu += ("\n\n(Note : le visiteur a un niveau {} ; ne lui propose que des "
                        "formations accessibles {}, pas une formation d'un niveau qu'il a "
                        "déjà. Ne parle pas de « catalogue ».)").format(niveau, SECTION_CATALOGUE[niveau])

        t1 = time.time()
        prompt = PROMPT_ECOLE if mode == "ecole" else PROMPT_SUJET
        brut = self._ollama([{"role": "system", "content": prompt}]
                            + self.historique + [{"role": "user", "content": contenu}],
                            temperature=0.0)
        reponse = pour_la_parole(brut)
        t_llm = time.time() - t1
        return {"reponse": reponse, "requete": requete, "contexte": contexte,
                "sources": [r["metadata"]["url"] for r in resultats],
                "temps": {"recherche": round(t_rag, 2), "llm": round(t_llm, 2),
                          "total": round(time.time() - t0, 2)}}

    def reinitialiser(self):
        self.historique = []
        self.dernier_mode = None
