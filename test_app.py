"""Tests du serveur : python -m unittest test_app  (aucun réseau, base temporaire)."""
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

import app


class TestServeur(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        app.DB = os.path.join(cls.tmp.name, "trading.db")
        app.CONFIG = os.path.join(cls.tmp.name, "config.json")
        cls.srv = app.creer_serveur(0)
        port = cls.srv.server_address[1]
        cls.srv6 = app.ecouter_ipv6(port)
        cls.base = "http://localhost:%d" % port
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        for s in (cls.srv, cls.srv6):
            if s:
                s.shutdown()
                s.server_close()
        cls.tmp.cleanup()

    def req(self, methode, chemin, corps=None, ctype="application/json"):
        data = None if corps is None else json.dumps(corps).encode()
        r = urllib.request.Request(self.base + chemin, data=data, method=methode)
        if corps is not None:
            r.add_header("Content-Type", ctype)
        try:
            with urllib.request.urlopen(r) as rep:
                return rep.status, json.loads(rep.read() or b"null")
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read() or b"null")

    def trade(self, **k):
        t = {"date": "2026-12-14", "symbole": "aapl", "actions": 2, "entree": 100, "stop": 99, "cible": 103, "note": "test"}
        t.update(k)
        return t

    def test_page(self):
        with urllib.request.urlopen(self.base + "/") as rep:
            self.assertIn(b"Mon tableau de bord trading", rep.read())

    def test_ajout_fermeture_suppression(self):
        code, t = self.req("POST", "/api/trades", self.trade())
        self.assertEqual(code, 201)
        self.assertEqual(t["symbole"], "AAPL")
        tid = t["id"]

        code, liste = self.req("GET", "/api/trades")
        self.assertIn(tid, [x["id"] for x in liste])

        code, _ = self.req("POST", "/api/trades/%d/fermer" % tid, {"sortie": 102.5})
        self.assertEqual(code, 200)
        ferme = [x for x in self.req("GET", "/api/trades")[1] if x["id"] == tid][0]
        self.assertEqual(ferme["sortie"], 102.5)
        code, _ = self.req("POST", "/api/trades/%d/fermer" % tid, {"sortie": 1})
        self.assertEqual(code, 400)  # déjà fermé

        code, _ = self.req("DELETE", "/api/trades/%d" % tid)
        self.assertEqual(code, 200)
        self.assertNotIn(tid, [x["id"] for x in self.req("GET", "/api/trades")[1]])
        self.assertEqual(self.req("DELETE", "/api/trades/%d" % tid)[0], 400)

    def test_ordre_du_journal(self):
        a = self.req("POST", "/api/trades", self.trade(date="2026-12-01"))[1]["id"]
        b = self.req("POST", "/api/trades", self.trade(date="2026-12-10"))[1]["id"]
        ids = [x["id"] for x in self.req("GET", "/api/trades")[1]]
        self.assertLess(ids.index(b), ids.index(a))  # le plus récent d'abord

    def test_refus(self):
        self.assertEqual(self.req("POST", "/api/trades", self.trade(stop=100))[0], 400)   # stop = entrée
        self.assertEqual(self.req("POST", "/api/trades", self.trade(stop=101))[0], 400)   # stop au-dessus
        self.assertEqual(self.req("POST", "/api/trades", self.trade(actions=1.5))[0], 400)
        self.assertEqual(self.req("POST", "/api/trades", self.trade(date="14/12/2026"))[0], 400)
        self.assertEqual(self.req("POST", "/api/trades", self.trade(), ctype="text/plain")[0], 400)

    def test_config(self):
        code, cfg = self.req("POST", "/api/config", {"perte_max_jour": 9, "debut": "09:50"})
        self.assertEqual((code, cfg["perte_max_jour"], cfg["debut"], cfg["budget"]), (200, 9, "09:50", 200))
        self.assertEqual(self.req("POST", "/api/config", {"fin": "25:00"})[0], 400)
        self.assertEqual(self.req("POST", "/api/config", {"mode": "reel"})[0], 400)

    def test_resume_scan(self):
        doc = {"as_of": "2026-12-11 close", "counts": {"fetched": 100, "illiquid": 40},
               "hits": [{"symbol": "A", "setups": ["oversold"], "price": 4.0, "rsi": 25, "volume": 9e9},
                        {"symbol": "B", "setups": ["bull_flag"], "price": 50.0, "rsi": 60, "volume": 10},
                        {"symbol": "C", "setups": ["breakout_20d"], "price": 150.0, "rsi": 70, "volume": 20},
                        {"symbol": "D", "setups": ["breakout_20d"], "price": 200.0, "rsi": 70, "volume": 30}]}
        res = app.resumer_scan(doc, {"B": "Bravo Inc."})
        self.assertEqual(res["resume"], {"lues": 100, "echangees": 60, "trouvees": 4, "abordables": 2, "montrees": 2})
        self.assertEqual([l["symbole"] for l in res["lignes"]], ["C", "B"])
        self.assertEqual(res["lignes"][1]["nom"], "Bravo Inc.")


class TestPlan(unittest.TestCase):
    """plan_pour sans réseau : on remplace les scripts de dts/ par des réponses fixes."""

    def lancer_plan(self, entree):
        vrai = app.json_de
        appels = []

        def faux(args, delai=90):
            appels.append(os.path.basename(args[0]))
            if args[0] == app.NEWS_PY:
                return {"moves": [], "items": [{"ticker": "NFLX", "title": "t", "tags": ["earnings"]}]}
            if args[0] == app.ENTRY_PY:
                return entree
            return {"entry": float(args[args.index("--entry") + 1]), "stop": 59.55, "target": 61.68, "flat_by": "15:55"}
        app.json_de = faux
        try:
            return app.plan_pour("nflx"), appels
        finally:
            app.json_de = vrai

    ORR = {"high": 60.23, "low": 58.88, "complete": True}

    def test_declenche(self):
        r, appels = self.lancer_plan({"status": "triggered", "date": "2026-12-11", "opening_range": self.ORR,
                                      "trigger": {"price": 60.26, "time": "10:25 AM"}})
        self.assertEqual((r["mode"], r["plan"]["entree"], r["plan"]["stop"]), ("declenche", 60.26, 59.55))
        self.assertEqual(r["nouvelles"]["items"][0]["tags"], ["earnings"])

    def test_a_lavance(self):
        r, _ = self.lancer_plan({"status": "waiting", "date": "2026-12-11", "opening_range": self.ORR})
        self.assertEqual((r["mode"], r["plan"]["entree"]), ("a_lavance", 60.23))

    def test_marche_ferme_pas_de_stop_invente(self):
        r, appels = self.lancer_plan({"status": "no-data", "date": "2026-12-12", "opening_range": None})
        self.assertEqual((r["mode"], r["plan"]), ("attente", None))
        self.assertNotIn("exit.py", appels)

    def test_symbole_invalide(self):
        with self.assertRaises(app.Erreur):
            app.plan_pour("../x")


class TestAlpaca(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.vrai_env, self.vrai_urlopen = app.ALPACA_ENV, app.urllib.request.urlopen
        app.ALPACA_ENV = os.path.join(self.tmp.name, "alpaca.env")
        self.requetes = []

    def tearDown(self):
        app.ALPACA_ENV, app.urllib.request.urlopen = self.vrai_env, self.vrai_urlopen
        self.tmp.cleanup()

    def cles(self, texte):
        with open(app.ALPACA_ENV, "w", encoding="utf-8") as fh:
            fh.write(texte)

    def test_sans_cles(self):
        self.assertFalse(app.etat_alpaca()["configure"])
        self.cles("APCA_API_KEY_ID=colle-ta-cle-ici\nAPCA_API_SECRET_KEY=colle-ton-secret-ici\n")
        self.assertFalse(app.etat_alpaca()["configure"])  # modèle pas encore rempli

    def test_compte_et_positions_en_get_paper_seulement(self):
        self.cles("# commentaire\nAPCA_API_KEY_ID=PKTEST\nAPCA_API_SECRET_KEY='secret'\n")
        reponses = {
            "/account": {"equity": "100012.5", "last_equity": "100000", "cash": "99000", "buying_power": "200000",
                         "account_number": "PA1", "status": "ACTIVE"},
            "/positions": [{"symbol": "NFLX", "qty": "2", "side": "long", "avg_entry_price": "60.26",
                            "current_price": "61.89", "market_value": "123.78", "unrealized_pl": "3.26",
                            "unrealized_intraday_pl": "3.26"}],
        }
        test = self

        class Rep:
            def __init__(self, doc): self.doc = doc
            def __enter__(self): return self
            def __exit__(self, *a): pass
            def read(self): return json.dumps(self.doc).encode()

        def faux(req, timeout=None):
            test.requetes.append((req.get_method(), req.full_url, req.get_header("Apca-api-key-id")))
            return Rep(reponses[req.full_url.replace(app.ALPACA_PAPER, "")])
        app.urllib.request.urlopen = faux
        r = app.etat_alpaca()
        self.assertAlmostEqual(r["compte"]["gain_jour"], 12.5)
        self.assertEqual(r["positions"][0]["symbole"], "NFLX")
        self.assertNotIn("PKTEST", json.dumps(r))  # la clé ne part jamais vers la page
        for methode, url, cle in self.requetes:
            self.assertEqual(methode, "GET")
            self.assertTrue(url.startswith("https://paper-api.alpaca.markets/v2/"))
            self.assertEqual(cle, "PKTEST")

    def test_aucune_fonction_d_ordre(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "app.py"), encoding="utf-8") as fh:
            source = fh.read()
        self.assertNotIn("/orders", source)
        self.assertNotIn('method="POST"', source)
        self.assertNotIn("api.alpaca.markets", source.replace("paper-api.alpaca.markets", ""))


if __name__ == "__main__":
    unittest.main()
