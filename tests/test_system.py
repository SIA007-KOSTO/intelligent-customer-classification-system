import os
import sys
import collections
import subprocess
import tempfile
import time
import unittest
import urllib.request
from datetime import date, timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import app  # noqa: E402


def customer(**kw):
    base = {f: "" for f in app.CUSTOMER_FIELDS}
    base.update(company="Test Co", status="Active")
    base.update(kw)
    return base


def order(days_ago, amount, payment="Paid", currency="USD"):
    return {"order_date": (date.today() - timedelta(days=days_ago)).isoformat(),
            "amount": amount, "currency": currency, "payment_status": payment}


class ClassificationTests(unittest.TestCase):
    def test_strategic_vip(self):
        orders = [order(5, 60000), order(40, 50000), order(100, 45000),
                  order(180, 40000), order(300, 35000)]
        r = app.classify_customer(customer(), orders)
        self.assertEqual(r["customer_class"], "Strategic/VIP")
        self.assertGreaterEqual(r["score"], 75)
        self.assertIn("Recency", r["explanation"])

    def test_dormant_no_orders(self):
        r = app.classify_customer(customer(), [])
        self.assertEqual(r["customer_class"], "At-risk/Dormant")

    def test_old_customer_is_dormant(self):
        r = app.classify_customer(customer(), [order(500, 100000)])
        self.assertEqual(r["customer_class"], "At-risk/Dormant")

    def test_overdue_penalty_and_action(self):
        orders = [order(10, 30000, "Overdue"), order(60, 30000), order(150, 30000)]
        r = app.classify_customer(customer(), orders)
        self.assertIn("overdue", r["explanation"].lower())
        self.assertIn("overdue payment", r["recommended_action"].lower())

    def test_score_bounds(self):
        r = app.classify_customer(customer(status="Blocked", risk_flags="dispute"),
                                  [order(400, 100, "Overdue")])
        self.assertGreaterEqual(r["score"], 0)
        self.assertLessEqual(r["score"], 100)

    def test_currency_conversion(self):
        self.assertAlmostEqual(app.amount_usd(order(1, 1000, currency="CNY")), 140.0)


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "test.db")
        self.conn = app.init_db(self.db)

    def tearDown(self):
        self.conn.close()
        self.tmp.cleanup()

    def test_seed_data_and_demo_user(self):
        self.assertGreaterEqual(
            self.conn.execute("SELECT COUNT(*) c FROM customers").fetchone()["c"], 300)
        self.assertGreaterEqual(
            self.conn.execute("SELECT COUNT(*) c FROM orders").fetchone()["c"], 3000)
        user = self.conn.execute("SELECT * FROM users WHERE username='admin'").fetchone()
        self.assertTrue(app.check_password(user["password_hash"], "admin123"))
        self.assertFalse(app.check_password(user["password_hash"], "wrong"))

    def test_customer_crud_and_recalculate(self):
        cur = self.conn.execute(
            f"INSERT INTO customers({','.join(app.CUSTOMER_FIELDS)}) "
            f"VALUES({','.join('?' * len(app.CUSTOMER_FIELDS))})",
            ["New Test Ltd"] + [""] * (len(app.CUSTOMER_FIELDS) - 1))
        cid = cur.lastrowid
        self.conn.execute(
            "INSERT INTO orders(customer_id,direction,product,amount,currency,order_date,payment_status)"
            " VALUES(?,?,?,?,?,?,?)",
            (cid, "Export", "BOPP film", 25000, "USD", date.today().isoformat(), "Paid"))
        self.conn.commit()
        app.recalculate_all(self.conn)
        row = self.conn.execute(
            "SELECT * FROM classifications WHERE customer_id=?", (cid,)).fetchone()
        self.assertIsNotNone(row)
        self.assertIn(row["customer_class"], app.CLASSES)
        self.conn.execute("UPDATE customers SET country='Bangladesh' WHERE id=?", (cid,))
        self.conn.commit()
        self.assertEqual(self.conn.execute(
            "SELECT country FROM customers WHERE id=?", (cid,)).fetchone()["country"], "Bangladesh")
        self.conn.execute("DELETE FROM customers WHERE id=?", (cid,))
        self.conn.commit()
        self.assertEqual(self.conn.execute(
            "SELECT COUNT(*) c FROM orders WHERE customer_id=?", (cid,)).fetchone()["c"], 0)


class DemoDatasetTests(unittest.TestCase):
    """Deterministic synthetic demo data: 300 customers, 3,000+ orders."""

    def test_generation_counts_and_determinism(self):
        fixed_today = date(2026, 12, 19)
        customers, orders = app.generate_demo_dataset(today=fixed_today)
        again_customers, again_orders = app.generate_demo_dataset(today=fixed_today)
        # Same seed -> identical companies, counts and amounts.
        self.assertEqual(customers, again_customers)
        self.assertEqual(orders, again_orders)
        self.assertEqual(len(customers), 300)
        self.assertGreaterEqual(len(orders), 3000)
        with_orders = {o[0] for o in orders}
        self.assertGreaterEqual(len(with_orders), 280)
        self.assertGreaterEqual(len(customers) - len(with_orders), 1)  # new leads
        # Clearly fictional.
        for customer in customers:
            self.assertTrue(customer[0].startswith("Demo "))
            self.assertTrue(customer[3].endswith("@demo.example"))
            self.assertIn("Fictional synthetic demo data", customer[-1])
        self.assertEqual(len({c[0] for c in customers}), 300)  # unique names
        # Archetype proportions are exact.
        archetypes = collections.Counter(
            c[-1].split("archetype: ")[1].split(")")[0] for c in customers)
        self.assertEqual(dict(archetypes), app.DEMO_ARCHETYPES)
        # Bangladesh largest, China second largest.
        countries = collections.Counter(c[2] for c in customers)
        self.assertEqual(countries.most_common(2),
                         [("Bangladesh", 48), ("China", 42)])
        for country in ("India", "Pakistan", "UAE", "Saudi Arabia",
                        "Nepal", "Sri Lanka", "Vietnam"):
            self.assertGreater(countries[country], 0)
        # Orders span roughly two years ending near today.
        order_dates = [date.fromisoformat(o[5]) for o in orders]
        self.assertGreaterEqual((max(order_dates) - min(order_dates)).days, 600)
        self.assertLessEqual((fixed_today - min(order_dates)).days, 730)
        self.assertLessEqual((fixed_today - max(order_dates)).days, 30)
        # Varied currencies / payment statuses / directions / industries.
        self.assertGreaterEqual(len({o[4] for o in orders}), 6)
        self.assertTrue({o[4] for o in orders} <= set(app.FX_TO_USD))
        self.assertEqual({o[6] for o in orders}, set(app.PAYMENT_STATUSES))
        self.assertEqual({o[1] for o in orders}, set(app.DIRECTIONS))
        self.assertEqual(len({c[6] for c in customers}), 11)

    def test_country_distribution(self):
        tmp = tempfile.TemporaryDirectory()
        try:
            conn = app.init_db(os.path.join(tmp.name, "demo.db"))
            try:
                top = app.country_distribution(conn, limit=10)
                full = app.country_distribution(conn, limit=None)
                total_orders = conn.execute(
                    "SELECT COUNT(*) c FROM orders").fetchone()["c"]
            finally:
                conn.close()
        finally:
            tmp.cleanup()
        self.assertEqual(len(top), 10)
        self.assertEqual((top[0]["country"], top[0]["customers"]),
                         ("Bangladesh", 48))
        self.assertEqual((top[1]["country"], top[1]["customers"]), ("China", 42))
        self.assertEqual(sum(c["customers"] for c in full), 300)
        self.assertEqual(sum(c["orders"] for c in full), total_orders)
        self.assertTrue(all(c["value_usd"] > 0 for c in top))


class PaginationTests(unittest.TestCase):
    def test_pagination_info(self):
        info = app.pagination_info(300, 1)
        self.assertEqual((info["first"], info["last"], info["total_pages"],
                          info["offset"]), (1, 25, 12, 0))
        info = app.pagination_info(300, 2)
        self.assertEqual((info["first"], info["last"], info["offset"]), (26, 50, 25))
        info = app.pagination_info(300, 12)
        self.assertEqual((info["first"], info["last"]), (276, 300))
        # Out-of-range / invalid pages are clamped, never crash.
        self.assertEqual(app.pagination_info(300, 999)["page"], 12)
        self.assertEqual(app.pagination_info(300, 0)["page"], 1)
        self.assertEqual(app.pagination_info(300, "not-a-page")["page"], 1)
        self.assertEqual(app.pagination_info(0, 5)["first"], 0)
        self.assertEqual(app.pagination_info(48, 2)["last"], 48)  # one country filter


class ClusteringTests(unittest.TestCase):
    # Two well-separated blobs in 3-D.
    POINTS = [[0.0, 0.0, 0.0], [0.1, 0.0, 0.1], [0.0, 0.1, 0.0],
              [10.0, 10.0, 10.0], [10.1, 10.0, 10.0], [10.0, 10.1, 10.1]]

    def test_kmeans_determinism(self):
        first = app.kmeans(self.POINTS, 2, seed=42)
        second = app.kmeans(self.POINTS, 2, seed=42)
        self.assertEqual(first["labels"], second["labels"])
        self.assertAlmostEqual(first["inertia"], second["inertia"])
        # The two blobs must be separated (labels differ across blobs).
        self.assertEqual(len(set(first["labels"][:3])), 1)
        self.assertEqual(len(set(first["labels"][3:])), 1)
        self.assertNotEqual(first["labels"][0], first["labels"][3])

    def test_k_bounds(self):
        with self.assertRaises(ValueError):
            app.kmeans(self.POINTS, 0)
        with self.assertRaises(ValueError):
            app.kmeans(self.POINTS, len(self.POINTS) + 1)
        with self.assertRaises(ValueError):
            app.kmeans([], 1)

    def test_metrics_sanity_well_separated(self):
        labels = app.kmeans(self.POINTS, 2, seed=42)["labels"]
        self.assertGreater(app.silhouette_score(self.POINTS, labels), 0.5)
        db = app.davies_bouldin(self.POINTS, labels)
        self.assertTrue(db == db and db != float("inf"))  # finite
        self.assertGreaterEqual(db, 0)
        self.assertGreater(app.calinski_harabasz(self.POINTS, labels), 0)

    def test_rfm_features_and_transform(self):
        self.assertIsNone(app.rfm_features([]))
        features = app.rfm_features([order(10, 1000), order(40, 2000)])
        self.assertEqual(features["recency_days"], 10)
        self.assertEqual(features["frequency"], 2)
        self.assertAlmostEqual(features["monetary_usd"], 3000.0)
        # Zero-variance feature maps to zeros instead of dividing by zero.
        points, _ = app.transform_rfm([features, dict(features)])
        self.assertEqual(points, [[0.0, 0.0, 0.0], [0.0, 0.0, 0.0]])

    def test_evaluate_on_demo_data(self):
        tmp = tempfile.TemporaryDirectory()
        try:
            conn = app.init_db(os.path.join(tmp.name, "demo.db"))
            try:
                result = app.cluster_customers(conn)
                rerun = app.cluster_customers(conn)
                total_customers = conn.execute(
                    "SELECT COUNT(*) c FROM customers").fetchone()["c"]
                customers_with_orders = conn.execute(
                    "SELECT COUNT(DISTINCT customer_id) c FROM orders").fetchone()["c"]
            finally:
                conn.close()
        finally:
            tmp.cleanup()
        self.assertIn(result["chosen_k"], (2, 3, 4, 5))
        self.assertEqual([m["k"] for m in result["metrics"]], [2, 3, 4, 5])
        # Assignments only for customers with orders; the rest unclustered.
        self.assertEqual(len(result["assignments"]), customers_with_orders)
        self.assertEqual(len(result["assignments"]) + len(result["unclustered"]),
                         total_customers)
        self.assertGreaterEqual(total_customers, 300)
        self.assertGreaterEqual(len(result["unclustered"]), 1)
        for assignment in result["assignments"]:
            self.assertGreaterEqual(assignment["rfm"]["frequency"], 1)
            self.assertIn(assignment["cluster"],
                          range(1, result["chosen_k"] + 1))
        self.assertEqual(sum(p["size"] for p in result["profiles"]),
                         len(result["assignments"]))
        # Deterministic: clustering again gives identical assignments.
        self.assertEqual(rerun["chosen_k"], result["chosen_k"])
        self.assertEqual(
            [(a["company"], a["cluster"]) for a in rerun["assignments"]],
            [(a["company"], a["cluster"]) for a in result["assignments"]])


class TestCsvImportRealData(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self.tmp.close(); os.unlink(self.tmp.name)
        self.conn = app.init_db(self.tmp.name)
    def tearDown(self):
        self.conn.close(); os.unlink(self.tmp.name)
    def test_clear_then_import_customers_and_orders(self):
        removed = app.clear_all_data(self.conn)
        self.assertGreaterEqual(removed, 300)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) c FROM customers").fetchone()["c"], 0)
        n, errs = app.import_customers_csv(self.conn,
            "company,country,customer_type,status\nAcme Trade,Bangladesh,Importer,Active\nBad Type Co,India,Wrong,Active\n,India,Importer,Active\n")
        self.assertEqual(n, 1); self.assertEqual(len(errs), 2)
        n, errs = app.import_orders_csv(self.conn,
            "company,direction,product,amount,currency,order_date,payment_status\n"
            "Acme Trade,Export,Film,10000,USD,2026-12-01,Paid\n"
            "Unknown Co,Export,Film,5000,USD,2026-12-01,Paid\n"
            "Acme Trade,Export,Film,abc,USD,2026-12-01,Paid\n"
            "Acme Trade,Export,Film,5000,USD,01/12/2026,Paid\n")
        self.assertEqual(n, 1); self.assertEqual(len(errs), 3)
        # classification exists after import; clustering handles small n
        row = self.conn.execute("SELECT customer_class FROM classifications").fetchone()
        self.assertIsNotNone(row)
        res = app.cluster_customers(self.conn)
        self.assertEqual(res["n_clustered"], 1)


class ProductMixAndHsTests(unittest.TestCase):
    """Expanded product catalogue with HS codes for every product."""

    def test_new_product_categories_present(self):
        customers, orders = app.generate_demo_dataset(today=date(2026, 12, 19))
        industries = {c[6] for c in customers}
        for industry in ("Petroleum products", "Food products", "Chemicals",
                         "Industrial machinery", "Packaging", "Textiles",
                         "Polymers", "Agro products"):
            self.assertIn(industry, industries)
        ordered = {o[2] for o in orders}
        for product in ("Petroleum resin", "Bitumen", "Lubricants",
                        "Base oil", "Paraffin wax", "Rice", "Edible oil",
                        "Spices", "Sugar", "Wheat flour",
                        "Industrial chemicals", "Fertilizer", "Caustic soda",
                        "Soda ash", "PVC resin", "Injection molding machines",
                        "Textile machinery", "Packaging machinery",
                        "CNC machines", "Air compressors", "Generators",
                        "Plastic extruders", "BOPP film"):
            self.assertIn(product, ordered)

    def test_every_catalogue_product_has_hs_code(self):
        for _industry, _word, products, _weight in app._DEMO_INDUSTRIES:
            for product in products:
                code, description = app.hs_for_product(product)
                self.assertTrue(code, product)
                self.assertTrue(description, product)
                digits = code.replace(".", "")
                self.assertTrue(digits.isdigit() and len(digits) in (4, 6),
                                (product, code))
        self.assertEqual(app.hs_for_product("BOPP film")[0], "3920.20")
        self.assertTrue(app.hs_for_product(
            "Injection molding machines")[0].startswith("8477"))
        self.assertTrue(app.hs_for_product("Bitumen")[0].startswith("2713"))
        self.assertTrue(app.hs_for_product("Rice")[0].startswith("1006"))
        self.assertTrue(app.hs_for_product("Fertilizer")[0].startswith("3105"))
        self.assertEqual(app.hs_for_product("No such product"), ("", ""))
        self.assertEqual(app.hs_chapter("3920.20"), "39")

    def test_seeded_orders_carry_hs_and_chapter_report(self):
        tmp = tempfile.TemporaryDirectory()
        try:
            conn = app.init_db(os.path.join(tmp.name, "demo.db"))
            try:
                missing = conn.execute(
                    "SELECT COUNT(*) c FROM orders WHERE hs_code=''").fetchone()["c"]
                chapters = app.hs_chapter_distribution(conn, limit=None)
                total = conn.execute(
                    "SELECT COUNT(*) c FROM orders").fetchone()["c"]
            finally:
                conn.close()
        finally:
            tmp.cleanup()
        self.assertEqual(missing, 0)
        self.assertEqual(sum(c["orders"] for c in chapters), total)
        self.assertTrue(all(len(c["chapter"]) == 2 for c in chapters))

    def test_orders_csv_hs_columns_backward_compatible(self):
        tmp = tempfile.TemporaryDirectory()
        try:
            conn = app.init_db(os.path.join(tmp.name, "demo.db"))
            try:
                app.clear_all_data(conn)
                app.import_customers_csv(
                    conn, "company,country\nHS Test Co,Bangladesh\n")
                n, errs = app.import_orders_csv(
                    conn,
                    "company,direction,product,amount,currency,order_date,payment_status\n"
                    "HS Test Co,Export,BOPP film,10000,USD,2026-12-01,Paid\n")
                self.assertEqual((n, errs), (1, []))
                n, errs = app.import_orders_csv(
                    conn,
                    "company,direction,product,hs_code,hs_description,amount,currency,order_date,payment_status\n"
                    "HS Test Co,Import,Custom blend,3824.99,Chemical preparations,5000,USD,2026-12-02,Paid\n"
                    "HS Test Co,Import,Bad code,XYZ,Nope,5000,USD,2026-12-02,Paid\n")
                self.assertEqual(n, 1)
                self.assertEqual(len(errs), 1)
                rows = conn.execute(
                    "SELECT product, hs_code FROM orders ORDER BY id").fetchall()
                self.assertEqual([(r["product"], r["hs_code"]) for r in rows],
                                 [("BOPP film", "3920.20"),
                                  ("Custom blend", "3824.99")])
            finally:
                conn.close()
        finally:
            tmp.cleanup()


class DeploymentConfigTests(unittest.TestCase):
    """HOST/PORT/ADMIN_PASSWORD environment configuration (no deployment)."""

    def test_deployment_files_exist(self):
        root = os.path.join(os.path.dirname(__file__), "..")
        with open(os.path.join(root, "Procfile")) as fh:
            self.assertIn("python app.py", fh.read())
        with open(os.path.join(root, "requirements.txt")) as fh:
            requirements = fh.read()
        self.assertFalse([line for line in requirements.splitlines()
                          if line.strip() and not line.strip().startswith("#")])

    def test_admin_password_from_environment(self):
        root = os.path.join(os.path.dirname(__file__), "..")
        env = dict(os.environ, ADMIN_PASSWORD="test-secret-123")
        out = subprocess.run(
            [sys.executable, "-c", "import app; print(app.DEMO_PASS)"],
            cwd=root, env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual(out.stdout.strip(), "test-secret-123")

    def test_server_binds_host_and_port_from_environment(self):
        root = os.path.join(os.path.dirname(__file__), "..")
        tmp = tempfile.TemporaryDirectory()
        env = dict(os.environ, HOST="127.0.0.1", PORT="18765",
                   ICMS_DB=os.path.join(tmp.name, "deploy.db"),
                   ADMIN_PASSWORD="deploy-test-pass")
        proc = subprocess.Popen([sys.executable, "app.py"], cwd=root, env=env,
                                stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True)
        try:
            deadline = time.time() + 20
            body = ""
            while time.time() < deadline:
                try:
                    with urllib.request.urlopen(
                            "http://127.0.0.1:18765/login", timeout=2) as resp:
                        body = resp.read().decode()
                    break
                except Exception:
                    time.sleep(0.3)
            self.assertIn("Intelligent Customer System", body)
        finally:
            proc.terminate()
            proc.wait(timeout=10)
            tmp.cleanup()

if __name__ == "__main__":
    unittest.main(verbosity=2)
