#!/usr/bin/env python3
"""Mon tableau de bord trading : petit serveur local (bibliothèque standard seulement).

    python app.py                     # ouvre http://localhost:8765
    python app.py --sans-navigateur   # sans ouvrir le navigateur
    python app.py --port 8800

Cette application suit et note des trades. Elle ne passe JAMAIS d'ordre.
"""
import argparse
import contextlib
import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ICI = os.path.dirname(os.path.abspath(__file__))
# Application Windows (.exe PyInstaller) : les fichiers livrés sont dans le paquet, les données de l'utilisateur
# dans %LOCALAPPDATA%\MonTableauTrading (une mise à jour du .exe ne les écrase jamais).
FIGE = getattr(sys, "frozen", False)
RES = getattr(sys, "_MEIPASS", ICI)
DONNEES = (os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "MonTableauTrading")
           if FIGE else ICI)
INDEX = os.path.join(RES, "index.html")
ICONE = os.path.join(RES, "icone.png")
DB = os.path.join(DONNEES, "trading.db")
CONFIG = os.path.join(DONNEES, "config.json")
SCAN_PY = os.path.join(RES, "dts", "trader-scanner", "scan.py")
UNIVERS = os.path.join(DONNEES, "trader", "universe.txt")
UNE_SEMAINE = 7 * 24 * 3600

CONFIG_DEFAUT = {
    "budget": 200, "perte_max_trade": 3, "perte_max_jour": 6, "trades_max_jour": 3,
    "reserve_pct": 10, "debut": "09:45", "fin": "15:30", "ferme_a": "15:55", "mode": "pratique",
}
NOMBRES = ("budget", "perte_max_trade", "perte_max_jour", "trades_max_jour", "reserve_pct")
HEURES = ("debut", "fin", "ferme_a")

PRIX_MIN, PRIX_MAX, MONTRES = 5.0, 150.0, 40


class Erreur(Exception):
    """Une erreur à montrer telle quelle à l'utilisateur (HTTP 400)."""


# ------------------------------------------------------------------ configuration

def lire_config():
    try:
        with open(CONFIG, encoding="utf-8") as fh:
            cfg = json.load(fh)
    except (OSError, ValueError):
        cfg = {}
    return dict(CONFIG_DEFAUT, **{k: v for k, v in cfg.items() if k in CONFIG_DEFAUT})


def valider_config(doc):
    if not isinstance(doc, dict):
        raise Erreur("Configuration invalide.")
    cfg = lire_config()
    for k in NOMBRES:
        if k in doc:
            v = nombre(doc[k], k)
            if v < 0:
                raise Erreur("« %s » ne peut pas être négatif." % k)
            cfg[k] = int(v) if k == "trades_max_jour" else v
    if cfg["reserve_pct"] > 100:
        raise Erreur("La réserve doit être entre 0 et 100 %.")
    for k in HEURES:
        if k in doc:
            if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", str(doc[k])):
                raise Erreur("« %s » doit être une heure HH:MM." % k)
            cfg[k] = str(doc[k])
    if "mode" in doc:
        if doc["mode"] != "pratique":
            raise Erreur("Seul le mode « pratique » existe : cette application ne passe aucun ordre.")
        cfg["mode"] = "pratique"
    return cfg


def ecrire_config(cfg):
    tmp = CONFIG + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    os.replace(tmp, CONFIG)  # écriture atomique : pas de config à moitié écrite


# ------------------------------------------------------------------ base de données

@contextlib.contextmanager
def connexion():
    """Connexion courte : valide (ou annule) puis ferme toujours."""
    con = sqlite3.connect(DB, timeout=10)
    con.row_factory = sqlite3.Row
    try:
        with con:
            yield con
    finally:
        con.close()


def init_db():
    with connexion() as con:
        con.executescript("""
            CREATE TABLE IF NOT EXISTS trades (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date TEXT NOT NULL,
                symbole TEXT NOT NULL,
                actions INTEGER NOT NULL,
                entree REAL NOT NULL,
                stop REAL NOT NULL,
                cible REAL,
                sortie REAL,
                note TEXT NOT NULL DEFAULT '',
                cree_a TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS scans (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                fait_a TEXT NOT NULL,
                resultat TEXT NOT NULL
            );
        """)


def nombre(v, champ):
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise Erreur("« %s » doit être un nombre." % champ)
    if x != x or x in (float("inf"), float("-inf")):
        raise Erreur("« %s » doit être un nombre." % champ)
    return x


def prix_optionnel(v, champ):
    if v is None or v == "":
        return None
    x = nombre(v, champ)
    if x <= 0:
        raise Erreur("« %s » doit être plus grand que 0." % champ)
    return x


def valider_trade(doc):
    if not isinstance(doc, dict):
        raise Erreur("Trade invalide.")
    date = str(doc.get("date", ""))
    try:
        datetime.strptime(date, "%Y-%m-%d")
    except ValueError:
        raise Erreur("La date doit être au format AAAA-MM-JJ.")
    symbole = str(doc.get("symbole", "")).strip().upper()
    if not re.fullmatch(r"[A-Z][A-Z0-9.\-]{0,9}", symbole):
        raise Erreur("Symbole invalide (ex. : AAPL).")
    actions = nombre(doc.get("actions"), "actions")
    if actions != int(actions) or actions < 1:
        raise Erreur("Le nombre d'actions doit être un entier d'au moins 1.")
    entree = prix_optionnel(doc.get("entree"), "entrée")
    stop = prix_optionnel(doc.get("stop"), "stop")
    if entree is None or stop is None:
        raise Erreur("L'entrée et le stop sont obligatoires.")
    if stop >= entree:
        raise Erreur("Le stop doit être sous le prix d'entrée.")
    note = str(doc.get("note", ""))[:2000]
    return {"date": date, "symbole": symbole, "actions": int(actions), "entree": entree, "stop": stop,
            "cible": prix_optionnel(doc.get("cible"), "cible"),
            "sortie": prix_optionnel(doc.get("sortie"), "sortie"), "note": note}


def liste_trades():
    with connexion() as con:
        rows = con.execute("SELECT * FROM trades ORDER BY date DESC, id DESC").fetchall()
    return [dict(r) for r in rows]


def ajouter_trade(doc):
    t = valider_trade(doc)
    with connexion() as con:
        cur = con.execute(
            "INSERT INTO trades (date, symbole, actions, entree, stop, cible, sortie, note, cree_a) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (t["date"], t["symbole"], t["actions"], t["entree"], t["stop"], t["cible"], t["sortie"],
             t["note"], maintenant()))
        t["id"] = cur.lastrowid
    return t


def fermer_trade(tid, doc):
    sortie = prix_optionnel((doc or {}).get("sortie"), "sortie")
    if sortie is None:
        raise Erreur("Indique le prix de sortie.")
    with connexion() as con:
        n = con.execute("UPDATE trades SET sortie = ? WHERE id = ? AND sortie IS NULL", (sortie, tid)).rowcount
    if not n:
        raise Erreur("Trade introuvable ou déjà fermé.")
    return {"id": tid, "sortie": sortie}


def supprimer_trade(tid):
    with connexion() as con:
        n = con.execute("DELETE FROM trades WHERE id = ?", (tid,)).rowcount
    if not n:
        raise Erreur("Trade introuvable.")
    return {"id": tid}


def maintenant():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ------------------------------------------------------------------ scan (dts/trader-scanner)

ETAT_SCAN = {"etat": "inactif", "message": "", "debut": None}
VERROU_SCAN = threading.Lock()


def lancer(args, delai):
    """Lance un script de dts/ avec le même Python, depuis le dossier de l'app."""
    env = None
    if FIGE:
        # Dans le .exe, pas de python.exe : l'application se relance elle-même avec le nom du script (voir --script).
        cmd = [sys.executable, "--script", os.path.relpath(args[0], RES).replace(os.sep, "/")] + args[1:]
        env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")  # la copie lancée est indépendante
    else:
        cmd = [sys.executable, "-I"] + args
    return subprocess.run(cmd, cwd=DONNEES, env=env, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=delai)


def noms_univers():
    noms = {}
    try:
        with open(UNIVERS, encoding="utf-8") as fh:
            for ln in fh:
                sym, _, nom = ln.strip().partition("|")
                if sym:
                    noms[sym] = nom
    except OSError:
        pass
    return noms


def resumer_scan(doc, noms):
    """Sortie JSON de scan.py daily -> ce que la page affiche."""
    hits = doc.get("hits") or []
    counts = doc.get("counts") or {}
    abordables = [h for h in hits if PRIX_MIN <= (h.get("price") or 0) <= PRIX_MAX]
    # Les plus échangées d'abord : scan.py trie déjà par prix x volume, on trie par volume comme demandé.
    abordables.sort(key=lambda h: -(h.get("volume") or 0))
    lignes = [{"symbole": h["symbol"], "nom": noms.get(h["symbol"], ""), "signaux": h.get("setups", []),
               "prix": h.get("price"), "rsi": h.get("rsi"), "volume": h.get("volume")}
              for h in abordables[:MONTRES]]
    lues = counts.get("fetched", 0)
    return {
        "fait_a": maintenant(), "cloture": doc.get("as_of"),
        "resume": {"lues": lues, "echangees": lues - counts.get("illiquid", 0),
                   "trouvees": len(hits), "abordables": len(abordables), "montrees": len(lignes)},
        "lignes": lignes,
    }


def travail_scan():
    try:
        vieux = not os.path.exists(UNIVERS) or time.time() - os.path.getmtime(UNIVERS) > UNE_SEMAINE
        if vieux:
            ETAT_SCAN["message"] = "Mise à jour de la liste des actions (une fois par semaine)…"
            p = lancer([SCAN_PY, "universe"], 300)
            if p.returncode != 0:
                raise Erreur("La liste des actions n'a pas pu être téléchargée : " + dernier_mot(p))
        ETAT_SCAN["message"] = "Lecture des graphiques (2 à 4 minutes)…"
        p = lancer([SCAN_PY, "daily", "--json"], 1800)
        try:
            doc = json.loads(p.stdout)
        except ValueError:
            raise Erreur("Le scan a échoué : " + dernier_mot(p))  # code 1 + JSON = aucun signal, ce n'est pas une erreur
        res = resumer_scan(doc, noms_univers())
        with connexion() as con:
            con.execute("INSERT INTO scans (fait_a, resultat) VALUES (?, ?)",
                        (res["fait_a"], json.dumps(res, ensure_ascii=False)))
            con.execute("DELETE FROM scans WHERE id NOT IN (SELECT id FROM scans ORDER BY id DESC LIMIT 20)")
        ETAT_SCAN.update(etat="fini", message="Scan terminé.")
    except subprocess.TimeoutExpired:
        ETAT_SCAN.update(etat="erreur", message="Le scan a pris trop de temps. Réessaie plus tard.")
    except Exception as e:  # le fil ne doit jamais mourir en silence
        ETAT_SCAN.update(etat="erreur", message=str(e))


def dernier_mot(p):
    texte = (p.stderr or p.stdout or "").strip().splitlines()
    return texte[-1] if texte else "code %s" % p.returncode


ENTRY_PY = os.path.join(RES, "dts", "trader-entry", "entry.py")
EXIT_PY = os.path.join(RES, "dts", "trader-exit", "exit.py")
NEWS_PY = os.path.join(RES, "dts", "trader-news", "news.py")


def json_de(args, delai=90):
    """Lance un script de dts/ et lit son JSON (le code 1 veut souvent dire « pas de signal », pas une erreur)."""
    try:
        p = lancer(args, delai)
    except subprocess.TimeoutExpired:
        raise Erreur("%s a pris trop de temps." % os.path.basename(args[0]))
    try:
        return json.loads(p.stdout)
    except ValueError:
        raise Erreur("%s : %s" % (os.path.basename(args[0]), dernier_mot(p)))


def plan_pour(symbole, now=None):
    """Clic sur un symbole : signal d'entrée (trader-entry), stop et cible (trader-exit), nouvelles (trader-news).
    Ne passe aucun ordre. `now` (« AAAA-MM-JJ HH:MM », heure de New York) sert aux tests."""
    symbole = str(symbole or "").strip().upper()
    if not re.fullmatch(r"[A-Z][A-Z0-9.\-]{0,9}", symbole):
        raise Erreur("Symbole invalide.")
    horloge = ["--now", now] if now else []
    res = {"symbole": symbole, "mode": "attente", "entree": None, "plan": None, "nouvelles": None, "erreurs": []}

    def nouvelles():
        try:
            doc = json_de([NEWS_PY, "--tickers", symbole, "--all", "--hours", "48", "--no-sec", "--dry-run", "--json"])
            items = [{k: it.get(k) for k in ("title", "link", "time", "tags", "source")}
                     for it in doc.get("items") or [] if it.get("ticker") == symbole]
            res["nouvelles"] = {"mouvement": next((m for m in doc.get("moves") or [] if m.get("ticker") == symbole), None),
                                "items": items[:6], "total": len(items)}
        except Erreur as e:
            res["erreurs"].append("Nouvelles : %s" % e)

    fil = threading.Thread(target=nouvelles)  # les nouvelles en parallèle : un clic, une seule attente
    fil.start()
    try:
        e = json_de([ENTRY_PY, "check", symbole, "--json"] + horloge)
        orr = e.get("opening_range") or {}
        trig = e.get("trigger") or {}
        res["entree"] = {"statut": e.get("status"), "raison": e.get("reason"), "date": e.get("date"),
                         "heure": trig.get("time"), "prix": trig.get("price"), "prix_ref": e.get("prev_close"),
                         "range_haut": orr.get("high"), "range_bas": orr.get("low"),
                         "prochaine_ouverture": e.get("next_open")}
        if e.get("status") == "triggered" and trig.get("price"):
            res["mode"], prix = "declenche", trig["price"]
        elif orr.get("complete") and e.get("status") == "waiting":
            res["mode"], prix = "a_lavance", orr["high"]  # plan prêt : entrée si une bougie clôture au-dessus du range
        else:
            prix = None
        if prix:
            x = json_de([EXIT_PY, "plan", "--symbol", symbole, "--entry", str(prix), "--setup", "orb",
                         "--or-high", str(orr["high"]), "--or-low", str(orr["low"]), "--date", e["date"], "--json"]
                        + horloge)
            if x.get("stop") is None:
                raise Erreur("trader-exit a refusé le plan : %s" % (x.get("reason") or x.get("error") or "raison inconnue"))
            res["plan"] = {"entree": x["entry"], "stop": x["stop"], "cible": x["target"],
                           "risque_par_action": x.get("risk_per_share"), "stop_label": x.get("stop_label"),
                           "cible_label": x.get("target_label"), "ferme_a": x.get("flat_by"),
                           "avertissements": x.get("warnings") or []}
    except Erreur as err:
        res["erreurs"].append("Plan : %s" % err)
    fil.join()
    return res


# ------------------------------------------------------------------ graphiques (bougies Yahoo, lues par le serveur)

YAHOO_HOTES = ("https://query2.finance.yahoo.com", "https://query1.finance.yahoo.com")
VUES = {"5m": ("1d", "5m"), "jour": ("6mo", "1d")}
CACHE_GRAPH = {}  # (symbole, vue) -> (instant, réponse) : Yahoo est gratuit, on ne le harcèle pas
CACHE_SEC = 60


def bougies(symbole, vue):
    symbole = str(symbole or "").strip().upper()
    if not re.fullmatch(r"[A-Z][A-Z0-9.\-]{0,9}", symbole):
        raise Erreur("Symbole invalide.")
    if vue not in VUES:
        raise Erreur("Vue inconnue.")
    cle = (symbole, vue)
    if cle in CACHE_GRAPH and time.time() - CACHE_GRAPH[cle][0] < CACHE_SEC:
        return CACHE_GRAPH[cle][1]
    rng, itv = VUES[vue]
    chemin = "/v8/finance/chart/%s?range=%s&interval=%s" % (symbole.replace(".", "-"), rng, itv)
    doc, derniere = None, None
    for hote in YAHOO_HOTES:  # query2 d'abord, query1 en secours (comme les scripts de dts/)
        try:
            req = urllib.request.Request(hote + chemin, headers={"User-Agent": "Mozilla/5.0 (tableau-de-bord-trading)"})
            with urllib.request.urlopen(req, timeout=15) as r:
                doc = json.loads(r.read().decode("utf-8"))
            break
        except (urllib.error.URLError, OSError, ValueError) as e:
            derniere = e
    if doc is None:
        raise Erreur("Yahoo injoignable : %s" % getattr(derniere, "reason", derniere))
    try:
        res = doc["chart"]["result"][0]
        q = res["indicators"]["quote"][0]
        ts = res.get("timestamp") or []
    except (KeyError, IndexError, TypeError):
        raise Erreur("Pas de graphique pour %s." % symbole)
    lignes = [{"t": t, "o": o, "h": h, "l": l, "c": c, "v": v}
              for t, o, h, l, c, v in zip(ts, q.get("open", []), q.get("high", []), q.get("low", []),
                                          q.get("close", []), q.get("volume", []))
              if None not in (o, h, l, c)]  # Yahoo laisse des trous (null) : on les saute
    meta = res.get("meta") or {}
    out = {"symbole": symbole, "vue": vue, "bougies": lignes, "prix": meta.get("regularMarketPrice"),
           "veille": meta.get("chartPreviousClose") if vue == "jour" else meta.get("previousClose") or meta.get("chartPreviousClose")}
    CACHE_GRAPH[cle] = (time.time(), out)
    return out


# ------------------------------------------------------------------ Alpaca Paper, LECTURE SEULE

# Adresse paper écrite en dur : l'adresse du compte réel ne peut pas être utilisée.
ALPACA_PAPER = "https://paper-api.alpaca.markets/v2"
ALPACA_ENV = os.path.join(DONNEES, "alpaca.env")
MODELE_ENV = """# Colle ici tes cles du compte PAPER d'Alpaca (app.alpaca.markets > Paper Trading > API Keys).
# Ne partage jamais ce fichier. L'application lit seulement ton compte : aucun ordre n'est envoye.
APCA_API_KEY_ID=colle-ta-cle-ici
APCA_API_SECRET_KEY=colle-ton-secret-ici
"""


def cles_alpaca():
    """Lit APCA_API_KEY_ID et APCA_API_SECRET_KEY dans alpaca.env (jamais envoyées à la page)."""
    cles = {}
    try:
        with open(ALPACA_ENV, encoding="utf-8-sig") as fh:
            for ln in fh:
                k, sep, v = ln.strip().partition("=")
                if sep and not k.startswith("#"):
                    cles[k.strip()] = v.strip().strip('"').strip("'")
    except OSError:
        return None
    cle, secret = cles.get("APCA_API_KEY_ID", ""), cles.get("APCA_API_SECRET_KEY", "")
    if not cle or not secret or cle.startswith("colle"):
        return None
    return cle, secret


def alpaca_get(chemin, cles):
    """Seule fonction qui parle à Alpaca : une requête GET (lecture). Aucun ordre ne peut partir d'ici."""
    req = urllib.request.Request(ALPACA_PAPER + chemin, method="GET", headers={
        "APCA-API-KEY-ID": cles[0], "APCA-API-SECRET-KEY": cles[1], "Accept": "application/json",
        "User-Agent": "tableau-de-bord-trading"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise Erreur("Alpaca refuse les clés. Vérifie-les dans alpaca.env (clés du compte Paper).")
        if e.code >= 500:
            raise Erreur("Alpaca est indisponible pour le moment (HTTP %d, souvent une maintenance). Réessaie plus tard." % e.code)
        raise Erreur("Alpaca a répondu HTTP %d." % e.code)
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise Erreur("Alpaca injoignable : %s" % getattr(e, "reason", e))


def f_(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def etat_alpaca():
    cles = cles_alpaca()
    if not cles:
        return {"configure": False, "fichier": ALPACA_ENV}
    a = alpaca_get("/account", cles)
    pos = alpaca_get("/positions", cles)
    equity, avant = f_(a.get("equity")), f_(a.get("last_equity"))
    return {
        "configure": True, "lu_a": maintenant(), "numero": a.get("account_number"), "statut": a.get("status"),
        "compte": {"valeur": equity, "cash": f_(a.get("cash")), "pouvoir_achat": f_(a.get("buying_power")),
                   "gain_jour": None if equity is None or avant is None else equity - avant,
                   "bloque": bool(a.get("trading_blocked") or a.get("account_blocked"))},
        "positions": [{"symbole": p.get("symbol"), "actions": f_(p.get("qty")), "cote": p.get("side"),
                       "prix_moyen": f_(p.get("avg_entry_price")), "prix": f_(p.get("current_price")),
                       "valeur": f_(p.get("market_value")), "gain": f_(p.get("unrealized_pl")),
                       "gain_jour": f_(p.get("unrealized_intraday_pl"))} for p in pos or []],
    }


def demarrer_scan():
    with VERROU_SCAN:
        if ETAT_SCAN["etat"] == "en_cours":
            return etat_scan()
        ETAT_SCAN.update(etat="en_cours", message="Démarrage…", debut=maintenant())
        threading.Thread(target=travail_scan, daemon=True).start()
    return etat_scan()


def dernier_scan():
    with connexion() as con:
        r = con.execute("SELECT resultat FROM scans ORDER BY id DESC LIMIT 1").fetchone()
    return json.loads(r["resultat"]) if r else None


def etat_scan():
    return dict(ETAT_SCAN, dernier=dernier_scan())


# ------------------------------------------------------------------ HTTP

HOTES = ("localhost", "127.0.0.1")


class Gestion(BaseHTTPRequestHandler):
    server_version = "TableauTrading/1.0"

    def log_message(self, fmt, *args):
        pass  # console calme

    def hote_ok(self):
        # Bloque le « DNS rebinding » : on ne répond qu'à localhost.
        hote = (self.headers.get("Host") or "").rsplit(":", 1)[0]
        return hote in HOTES

    def envoyer(self, code, corps, type_="application/json; charset=utf-8"):
        data = corps if isinstance(corps, bytes) else json.dumps(corps, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", type_)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def corps_json(self):
        # Exiger JSON empêche un autre site d'envoyer un formulaire à notre serveur (pas de CORS).
        if not (self.headers.get("Content-Type") or "").startswith("application/json"):
            raise Erreur("Content-Type application/json requis.")
        n = int(self.headers.get("Content-Length") or 0)
        if n > 100000:
            raise Erreur("Requête trop grosse.")
        try:
            return json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            raise Erreur("JSON invalide.")

    def traiter(self, methode):
        if not self.hote_ok():
            return self.envoyer(403, {"erreur": "Accès refusé."})
        chemin = self.path.split("?", 1)[0]
        try:
            if methode == "GET" and chemin in ("/", "/index.html"):
                with open(INDEX, "rb") as fh:
                    return self.envoyer(200, fh.read(), "text/html; charset=utf-8")
            if methode == "GET" and chemin == "/icone.png":
                with open(ICONE, "rb") as fh:
                    return self.envoyer(200, fh.read(), "image/png")
            if chemin == "/api/config":
                if methode == "GET":
                    return self.envoyer(200, lire_config())
                if methode == "POST":
                    cfg = valider_config(self.corps_json())
                    ecrire_config(cfg)
                    return self.envoyer(200, cfg)
            if chemin == "/api/trades":
                if methode == "GET":
                    return self.envoyer(200, liste_trades())
                if methode == "POST":
                    return self.envoyer(201, ajouter_trade(self.corps_json()))
            m = re.fullmatch(r"/api/trades/(\d+)(/fermer)?", chemin)
            if m:
                tid = int(m.group(1))
                if methode == "POST" and m.group(2):
                    return self.envoyer(200, fermer_trade(tid, self.corps_json()))
                if methode == "DELETE" and not m.group(2):
                    return self.envoyer(200, supprimer_trade(tid))
            if chemin == "/api/graph" and methode == "GET":
                q = urllib.parse.parse_qs(self.path.partition("?")[2])
                return self.envoyer(200, bougies((q.get("symbole") or [""])[0], (q.get("vue") or ["5m"])[0]))
            if chemin == "/api/alpaca" and methode == "GET":
                return self.envoyer(200, etat_alpaca())
            if chemin == "/api/plan" and methode == "POST":
                doc = self.corps_json()
                return self.envoyer(200, plan_pour(doc.get("symbole") if isinstance(doc, dict) else None))
            if chemin == "/api/scan":
                if methode == "GET":
                    return self.envoyer(200, etat_scan())
                if methode == "POST":
                    self.corps_json()
                    return self.envoyer(202, demarrer_scan())
            return self.envoyer(404, {"erreur": "Introuvable."})
        except Erreur as e:
            return self.envoyer(400, {"erreur": str(e)})
        except Exception as e:
            return self.envoyer(500, {"erreur": "Erreur du serveur : %s" % e})

    def do_GET(self):
        self.traiter("GET")

    def do_POST(self):
        self.traiter("POST")

    def do_DELETE(self):
        self.traiter("DELETE")


class Serveur(ThreadingHTTPServer):
    # Sous Windows, SO_REUSEADDR laisse deux serveurs écouter le même port : on le refuse.
    allow_reuse_address = os.name != "nt"


class Serveur6(Serveur):
    address_family = socket.AF_INET6


def creer_serveur(port):
    init_db()
    if not os.path.exists(CONFIG):
        ecrire_config(CONFIG_DEFAUT)
    return Serveur(("127.0.0.1", port), Gestion)


def ecouter_ipv6(port):
    """Windows essaie d'abord ::1 pour « localhost » : sans ce second serveur, chaque requête attend ~2 s."""
    try:
        srv6 = Serveur6(("::1", port), Gestion)
    except OSError:
        return None
    threading.Thread(target=srv6.serve_forever, daemon=True).start()
    return srv6


SCRIPTS_PERMIS = ("dts/trader-scanner/scan.py", "dts/trader-entry/entry.py",
                  "dts/trader-exit/exit.py", "dts/trader-news/news.py")


def lancer_script(argv):
    """Mode .exe : « MonTableauTrading.exe --script dts/…/x.py args » exécute un script livré comme python le ferait."""
    import runpy
    if not argv or argv[0] not in SCRIPTS_PERMIS:
        print("Script refusé : %s" % (argv[:1] or ["(aucun)"])[0], file=sys.stderr)  # seulement les 4 scripts livrés
        return 2
    chemin = os.path.join(RES, *argv[0].split("/"))
    sys.argv = [chemin] + argv[1:]
    try:
        runpy.run_path(chemin, run_name="__main__")
    except SystemExit as e:
        return e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    return 0


def preparer_donnees():
    os.makedirs(DONNEES, exist_ok=True)
    if not os.path.exists(ALPACA_ENV):
        with open(ALPACA_ENV, "w", encoding="utf-8") as fh:
            fh.write(MODELE_ENV)


def ouvrir_fenetre(url):
    """Ouvre la page dans sa propre fenêtre d'application (Edge ou Chrome en mode --app).
    Renvoie le processus, qui se termine quand on ferme la fenêtre ; None si repli sur le navigateur."""
    racines = [os.environ.get(v, "") for v in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
    for rel in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"):
        for r in racines:
            exe = os.path.join(r, rel)
            if r and os.path.exists(exe):
                # profil à part : la fenêtre a son propre processus, donc on sait quand elle se ferme
                return subprocess.Popen([exe, "--app=" + url, "--user-data-dir=" + os.path.join(DONNEES, "fenetre"),
                                         "--no-first-run", "--no-default-browser-check", "--window-size=1440,900"])
    webbrowser.open(url)
    return None


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["--script"]:
        return lancer_script(argv[1:])
    ap = argparse.ArgumentParser(description="Mon tableau de bord trading (local).")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--sans-navigateur", action="store_true")
    a = ap.parse_args(argv)
    if sys.stdout is None:   # .exe sans console : print() n'aurait nulle part où écrire
        sys.stdout = sys.stderr = open(os.devnull, "w")
    preparer_donnees()
    try:
        srv = creer_serveur(a.port)
    except OSError:
        print("Le port %d est déjà utilisé : l'application tourne déjà, j'ouvre sa fenêtre." % a.port)
        if not a.sans_navigateur:
            ouvrir_fenetre("http://localhost:%d" % a.port)
        return 1
    ecouter_ipv6(a.port)
    url = "http://localhost:%d" % a.port
    print("Mon tableau de bord trading : %s" % url)
    print("Mode pratique : aucun ordre n'est jamais passé. Ctrl+C pour arrêter.")
    if not a.sans_navigateur:
        def fenetre():
            debut = time.monotonic()
            proc = ouvrir_fenetre(url)
            # Fermer la fenêtre arrête l'app. Si Edge rend la main tout de suite (fenêtre déjà ouverte
            # ailleurs), on ne sait pas quand elle se ferme : le serveur reste alors allumé.
            if proc and proc.wait() is not None and time.monotonic() - debut > 5:
                srv.shutdown()
        threading.Thread(target=fenetre, daemon=True).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("Arrêt.")
    finally:
        srv.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
