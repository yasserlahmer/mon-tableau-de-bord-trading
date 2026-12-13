# Mon tableau de bord trading

Une application web locale pour **suivre et noter** mes trades de pratique (budget fictif de 200 $).

> **Ce n'est pas un conseil financier.** L'application ne passe **aucun ordre** d'achat ou de vente,
> jamais. Elle lit des données publiques, calcule et garde un journal. C'est tout.

## Installation

**Option 1, la plus simple (Windows)** : télécharge
[MonTableauTrading.exe](https://github.com/yasserlahmer/mon-tableau-de-bord-trading/releases/latest/download/MonTableauTrading.exe)
et double-clique dessus. Rien d'autre à installer.
Si Windows affiche « Windows a protégé votre ordinateur » (le fichier n'est pas signé) :
« Informations complémentaires », puis « Exécuter quand même ».

**Option 2, depuis le code** : installer **Python 3.8 ou plus récent** (<https://www.python.org/downloads/>,
cocher « Add python.exe to PATH »). Aucune bibliothèque à installer avec `pip`.

## Lancement

- Le `.exe` : double-clic.
- Le code : **double-clic sur `lancer.bat`**, ou `python app.py` dans un terminal ouvert dans ce dossier.

L'application s'ouvre dans sa propre fenêtre (Edge ou Chrome en mode application, sur <http://localhost:8765>).
Pour arrêter : fermer cette fenêtre (avec `python app.py`, Ctrl+C marche aussi).
Options : `--port 8800` ou `--sans-navigateur`.

La page charge React, htm et D3 depuis un CDN (esm.sh) : il faut une connexion Internet.

## Où sont mes données ?

| | Avec le `.exe` | Depuis le code |
|---|---|---|
| Journal (`trading.db`) | `%LOCALAPPDATA%\MonTableauTrading` | le dossier de l'application |
| Règles (`config.json`) | idem | idem |
| Clés Alpaca (`alpaca.env`) | idem | idem |

Pour ouvrir le dossier du `.exe` : touche Windows + R, tape `%LOCALAPPDATA%\MonTableauTrading`, Entrée.
**Sauvegarde `trading.db` de temps en temps.** Ne partage jamais `alpaca.env`.

## La page

En haut, toujours visible : l'**horloge** (compte à rebours de la journée, orange après 15 h 30,
rouge 10 min avant 15 h 55). Clique une fois « Activer les rappels » : son + notification à 15 h 45 et à 15 h 55
(la page doit rester ouverte ; les jours fériés de la bourse ne sont pas connus).

| Onglet | Ce qu'il contient |
|---|---|
| **Cockpit** | Les 11 agents en bande, les chiffres clés (risque du jour, trades, statut, compte Alpaca, bilan), la liste « À surveiller » (scan), le **graphique en bougies** (5 min de la séance ou 6 mois en jours) avec l'entrée, le stop et la cible dessinés, le plan, le ticket pour noter un trade et les positions Alpaca. |
| **Journal** | Mon bilan (gain total, taux de réussite, R moyen, courbe du gain cumulé) et tous les trades : fermer un trade ouvert, supprimer (deux clics). |
| **Agents** | Les 11 skills avec leur état. Vert = à jour, rouge = limite du jour atteinte. Ma routine. |
| **Règles** | Budget et limites (enregistrés dans `config.json`), connexion du compte Alpaca Paper. |

**Le plan** : clique une action dans « À surveiller ». Trader entry cherche le signal (cassure du range 9 h 30 – 9 h 45),
Trader exit calcule le stop (milieu du range) et la cible (2R), Trader news montre les titres des 48 h,
et le ticket se remplit. Marché fermé ou pas encore de signal : rien n'est inventé, reclique après 9 h 45.

Le scan est **une liste de graphiques qui suivent une règle, pas une liste d'achats.**

## Compte Alpaca (Paper, lecture seule)

Sur Alpaca (compte Paper), carte « API Keys » à droite : « Generate New Keys ». Colle la clé et le secret dans
`alpaca.env` (voir « Où sont mes données ? »), enregistre, puis « Actualiser » dans l'onglet Règles.
L'application n'utilise que l'adresse Paper et ne fait que des lectures : aucun ordre ne peut partir.

## Fichiers du code

- `app.py` : le serveur local (n'écoute que sur cet ordinateur).
- `index.html` : la page (React sans étape de compilation).
- `config.json` : les règles par défaut.
- `lancer.bat` : lancement d'un double-clic. `construire_exe.bat` : construit le `.exe` (PyInstaller).
- `test_app.py` : tests (`python -m unittest test_app`).
- `dts/` : les outils de [day-trader-skill](https://github.com/Jakeschincariol/day-trader-skill) (licence MIT).
- `site/` : la page de téléchargement publiée sur Vercel.
