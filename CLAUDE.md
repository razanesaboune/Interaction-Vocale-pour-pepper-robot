# Projet Pepper – notes pour Claude

Lis `README.md` pour l'architecture, les réglages et le dépannage.
L'utilisatrice parle français : réponds en français.

## Environnement
- Windows 11. Le code robot tourne dans **WSL** avec le venv `pepper_linux/` (Python 3.12, `qi` 3.1.5). Le venv Windows `pepper/` n'a pas `qi`.
- Robot Pepper NAOqi 2.5.10 sur `169.254.223.234:9559` (Ethernet direct, le PC est en `169.254.157.220`). L'IP change parfois. Pepper ne répond pas au ping : tester le port 9559.
- WSL est en réseau **mirrored** (`C:\Users\2002r\.wslconfig`) : depuis WSL, Whisper et Ollama sont sur `127.0.0.1`. Après `wsl --shutdown`, les interfaces mettent environ 30 s à revenir.
- Whisper : `pepper\Scripts\python.exe whisper_server.py` sur Windows, port 5000. L'env conda `whisper_cuda` ne fournit que les DLL CUDA ; il n'y a pas de python.exe dedans.
- Ollama : Windows, port 11434, `OLLAMA_HOST=0.0.0.0` enregistré, modèle `llama3.2:3b`.

## Commandes (depuis l'outil Bash ; le chemin contient un espace, garder les guillemets)
```bash
# Vérifier les services et le robot
wsl.exe -e bash -lc 'for p in 5000 11434; do (exec 3<>/dev/tcp/127.0.0.1/$p) 2>/dev/null && echo $p OUVERT || echo $p ferme; done; timeout 3 bash -c "exec 3<>/dev/tcp/169.254.223.234/9559" 2>/dev/null && echo ROBOT_OK || echo ROBOT_KO'

# Lancer le script principal (interactif : de préférence dans le terminal de l'utilisatrice)
wsl.exe -e bash -lc 'cd "/mnt/c/Users/2002r/Desktop/Projet Transverse" && pepper_linux/bin/python -u pepper_autonome.py'

# Tester le détecteur hors ligne
wsl.exe -e bash -lc 'cd "/mnt/c/Users/2002r/Desktop/Projet Transverse" && pepper_linux/bin/python -B detection_parole.py question.wav'
```
- Utiliser `python -B` pour les tests, pour ne pas laisser de `__pycache__`.
- Toujours un `timeout` sur les scripts qui se connectent au robot.

## Points d'attention
- Le streaming audio (`ALAudioDevice` → `processRemote`) exige que Pepper se connecte au script : `session.listen("tcp://0.0.0.0:9600")` + une règle de pare-feu Hyper-V sur le port 9600 (commande dans le README, à lancer par l'utilisatrice en PowerShell admin). Symptôme si elle manque : `Can't find service`.
- Les commandes admin (UAC) et `pip install` ont été refusées par le mode auto : demander à l'utilisatrice de les lancer.
- Le bruit dominant est le ventilateur de Pepper (vers 415 Hz, environ -30 dB, presque aussi fort qu'une voix). Ne pas revenir à un simple seuil d'énergie (voir le docstring de `detection_parole.py`).
- Ne pas faire bouger ou parler le robot pour un test sans prévenir l'utilisatrice.
- L'ancienne version `pepper_test_vocal.py` (toucher la tête) a été supprimée ; elle reste dans l'historique git.
- **4 micros** (`quatre_micros.py`, `MODE_MICROS = "quatre"` dans `pepper_autonome.py` ; `"avant"` = ancien mode) :
  - flux à 48 kHz, 4 canaux entrelacés (G, D, Av, Ar), ramené à 16 kHz par un filtre ;
  - détection sur la moyenne des 4 micros ;
  - Whisper reçoit le micro dont la voix dépasse le plus son propre bruit, grâce à `EcouteContinue.fin_derniere_prise` qui aligne les positions.
  - Le micro avant est le plus bruyant : −33,8 dB, contre −39,6 dB pour le gauche.
- Non verbal (`comportements.py`) :
  - **direction de la voix avec les 4 micros** : `ALAudioDevice.get{Left,Right,Front,Rear}MicEnergy` moins le bruit de repos de chaque micro, mesuré à la calibration (le ventilateur n'est pas symétrique : G 417, D 649, Av 638, Ar 427). Fusion avec `ALSoundLocalization` ; si la voix est près d'une oreille (écart ≥ 6 dB), la tête tourne de 70° de ce côté ;
  - le suivi du visage est mis en pause (`pauseAwareness`) pendant la réponse ;
  - hochements de tête pendant l'écoute, geste de réflexion (Thinking/Remember) pendant le calcul ;
  - un geste par phrase (`choisir_gestes_phrases`), chemins vérifiés sur le robot ;
  - `TOURNER_CORPS = False` par défaut (le robot pivoterait).
  - Tests sans mouvement : `test_direction.py IP` (écrit dans `mesures/`) et `test_micros.py IP` (diagnostic matériel des 4 micros, à faire en grattant le dessus de la tête ; les micros sont SUR LE DESSUS de la tête, les oreilles sont des haut-parleurs).
  - `ENREGISTRER_AUDIO = True` : chaque prise (4 canaux) va dans `enregistrements/` avec sa transcription (dossier exclu de git) ; `phrases_test_stt.txt` = phrases à lire pour mesurer le taux d'erreur.

## RAG (dossier `RAG/`, voir `RAG/RAPPORT_RAG.md`)
- Tourne sous **Windows** avec `pepper\Scripts\python.exe` (selenium, chromadb, bs4 installés) ; Ollama `embeddinggemma` sur `127.0.0.1:11434`.
- Chaîne : `rag_scraper_selenium.py` (site -> `data/html_cache/`, ~30 min) puis `rag_pipeline.py` (nettoyage -> `data/kb/`, chunking, ChromaDB `esiee_it_kb`, évaluation sur `eval/questions.json`, ~3 min). `--depuis-cache` re-extrait sans re-télécharger.
- `data/documents.json` = version brute d'origine, ne pas l'écraser ; la version nettoyée est `data/kb/`.
- Recherche : `rag_recherche.Recherche().rechercher(q, k, mode="hybride")`. Réglages testés (préfixe « question answering », RRF k=20, fiche formation dans chaque chunk) : hit@5 0,909, MRR 0,778 sur 254 questions.
- Branché via `dialogue.py` (racine), utilisé par `pepper_autonome.py` et par `RAG/rag_eval_reponses.py` :
  - correction « ESIEE-IT » ;
  - requête enrichie par règles (relance + profil + vocabulaire) ; la reformulation par LLM a été testée et est moins fiable ;
  - niveau d'études détecté → section du catalogue + filtre `niveau_entree` ;
  - réponse de 3 phrases maximum, sans renvoi au site ;
  - **4 types de question** (`Dialogue.type_question`), décidés par regex et non par le LLM, qui est trop petit pour bien se classer lui-même. Chaque type a sa consigne :
    1. `ecole` → extraits seulement (`PROMPT_ECOLE`) ;
    2. `general` → connaissances du modèle, plus l'horloge et la météo Open-Meteo de Pontoise pour le temps réel ;
    3. `sujet` (sujet enseigné : cyber, IA, alternance, métiers…) → connaissances, puis une phrase sur ESIEE-IT à partir de 3 extraits ;
    4. `conversation` → réponse naturelle.
  - Réponses limitées à 3 phrases et 60 mots ; « selon les extraits » est retiré automatiquement.
- Chat au clavier sans robot : `pepper\Scripts\python.exe chat_texte.py`.
- Évaluation des réponses : `RAG/eval/conversations.json` (30 profils, 42 tours) ; `python rag_eval_reponses.py [--comparer]`. Résultat : 86-93 % de réponses parfaites (sans RAG : 45 %), environ 2 s par réponse. Limite : llama3.2:3b. Le GPU de 6 Go est plein avec Whisper, donc pas de modèle 7B.

## État (2026-11-27)
- Testé sur le robot : conversation, 4 types de questions, gestes, direction de la voix. Point faible : la reconnaissance vocale (voix 1 à 7 dB au-dessus du ventilateur).
- Prochaines étapes : `test_micros.py`, enregistrement des 12 phrases de `phrases_test_stt.txt`, puis comparaison micro/filtre/modèle Whisper ; mesure de la latence, questionnaire Godspeed, rapport global, vidéo.
- Piper (`VOIX = "piper"`) non installé ; le modèle `fr_FR-siwis-medium.onnx` a été supprimé (à retélécharger si besoin).
- Dernier envoi sur GitHub : voir `git log`.
