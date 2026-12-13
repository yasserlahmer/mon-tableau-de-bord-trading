# Mon tableau de bord trading

Tableau de bord local, en français, pour **suivre et noter** du day trading en mode pratique (argent fictif) :
scan des actions, graphiques en bougies, plan d'entrée / stop / cible, journal, bilan et rappel de tout fermer à 15 h 55.

> **Ce n'est pas un conseil financier. L'application ne passe aucun ordre, jamais.**

## Télécharger (Windows)

**[MonTableauTrading.exe](https://github.com/yasserlahmer/mon-tableau-de-bord-trading/releases/latest/download/MonTableauTrading.exe)**
(dernière version, aucune installation de Python nécessaire).

Page de téléchargement : https://mon-tableau-de-bord-trading.vercel.app

Double-clique dessus : l'application s'ouvre dans sa propre fenêtre (fermer la fenêtre arrête l'application).
Windows peut afficher « Windows a protégé votre ordinateur » (le fichier n'est pas signé) :
clique « Informations complémentaires », puis « Exécuter quand même ».

Tes données (journal, règles, clés Alpaca) restent sur ton PC, dans `%LOCALAPPDATA%\MonTableauTrading`.

## Depuis le code source

Python 3.8+ seulement, aucune dépendance : `python app.py` (ou double-clic sur `lancer.bat`).
Tests : `python -m unittest test_app`. Construire le .exe : `construire_exe.bat` (demande PyInstaller).

Le guide complet est dans [LISEZMOI.md](LISEZMOI.md).

## Crédits

Les outils de scan, d'entrée, de sortie et de nouvelles viennent de
[day-trader-skill](https://github.com/Jakeschincariol/day-trader-skill) (licence MIT, copie dans `dts/`).
Données de marché : Yahoo Finance (gratuites, non officielles, peuvent avoir du retard).
