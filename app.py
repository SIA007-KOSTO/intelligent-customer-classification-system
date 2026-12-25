#!/usr/bin/env python3
"""
Intelligent Customer Classification and Management System for Import and Export.

Python standard library only + SQLite. Run:  python app.py
Then open http://127.0.0.1:8000  (demo login: admin / admin123)

Two complementary, explainable classification methods are provided:

1. A transparent weighted scoring model (extended RFM) that assigns each
   customer a management-priority class (Strategic/VIP, Growth, Regular,
   At-risk/Dormant). Every score can be traced to visible factors.
2. Unsupervised K-means clustering on RFM behaviour (see the clustering
   section below and the /clustering page), implemented from scratch in
   pure Python: k-means++ seeding + Lloyd's algorithm, the same algorithm
   family as scikit-learn's KMeans, but with no third-party dependency,
   so the project runs in VS Code with no pip installs.
"""
import csv
import hashlib
import html
import io
import math
import os
import random
import secrets
import sqlite3
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlparse

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.environ.get("ICMS_DB", os.path.join(BASE_DIR, "data.db"))
# Deployment-ready configuration (see README "Deployment"):
#   HOST            bind address; default 127.0.0.1 for local VS Code use,
#                   set HOST=0.0.0.0 when deployed (Render/Railway/etc.)
#   PORT            port; default 8000, platforms inject their own PORT
#   ADMIN_PASSWORD  admin password; default is the local demo password.
#                   ALWAYS set a strong ADMIN_PASSWORD before deploying.
DEMO_USER = "admin"
DEMO_PASS = os.environ.get("ADMIN_PASSWORD") or "admin123"
SESSIONS = {}

# Rough demo conversion to USD for monetary scoring only (documented limitation).
FX_TO_USD = {"USD": 1.0, "CNY": 0.14, "EUR": 1.08, "AED": 0.27, "SAR": 0.27,
             "BDT": 0.0085, "PKR": 0.0036, "INR": 0.012}
CUSTOMER_TYPES = ["Importer", "Exporter", "Both"]
STATUSES = ["Active", "Lead", "Inactive", "Blocked"]
DIRECTIONS = ["Import", "Export"]
PAYMENT_STATUSES = ["Paid", "Partial", "Pending", "Overdue"]
CLASSES = ["Strategic/VIP", "Growth", "Regular", "At-risk/Dormant"]
WEIGHTS = {"recency": 0.25, "frequency": 0.20, "monetary": 0.25,
           "payment": 0.15, "growth": 0.15}
ACTIONS = {
    "Strategic/VIP": "Assign a senior account owner; schedule a quarterly review and priority quotation.",
    "Growth": "Follow up within 7 days with a tailored offer to increase order frequency.",
    "Regular": "Send a monthly product update and check for repeat-order needs.",
    "At-risk/Dormant": "Send a reactivation message within 3 days; ask about problems before offering discounts.",
}
CUSTOMER_FIELDS = ["company", "contact_name", "country", "email", "phone",
                   "customer_type", "industry", "products", "status",
                   "risk_flags", "next_follow_up", "notes"]


# ---------------------------------------------------------------- database
def connect(path=None):
    conn = sqlite3.connect(path or DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def hash_password(password, salt=None):
    salt = salt or secrets.token_hex(8)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 60_000)
    return f"{salt}${digest.hex()}"


def check_password(stored, password):
    try:
        salt, _ = stored.split("$", 1)
    except ValueError:
        return False
    return secrets.compare_digest(stored, hash_password(password, salt))


def init_db(path=None):
    conn = connect(path)
    conn.executescript("""
    CREATE TABLE IF NOT EXISTS users(
        id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'admin');
    CREATE TABLE IF NOT EXISTS customers(
        id INTEGER PRIMARY KEY, company TEXT NOT NULL, contact_name TEXT DEFAULT '',
        country TEXT DEFAULT '', email TEXT DEFAULT '', phone TEXT DEFAULT '',
        customer_type TEXT DEFAULT 'Importer', industry TEXT DEFAULT '',
        products TEXT DEFAULT '', status TEXT DEFAULT 'Active',
        risk_flags TEXT DEFAULT '', next_follow_up TEXT DEFAULT '',
        notes TEXT DEFAULT '', created_at TEXT DEFAULT CURRENT_TIMESTAMP);
    CREATE TABLE IF NOT EXISTS orders(
        id INTEGER PRIMARY KEY,
        customer_id INTEGER NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
        direction TEXT NOT NULL, product TEXT NOT NULL, amount REAL NOT NULL,
        currency TEXT NOT NULL DEFAULT 'USD', order_date TEXT NOT NULL,
        payment_status TEXT NOT NULL DEFAULT 'Pending', notes TEXT DEFAULT '',
        hs_code TEXT DEFAULT '', hs_description TEXT DEFAULT '');
    CREATE TABLE IF NOT EXISTS classifications(
        customer_id INTEGER PRIMARY KEY REFERENCES customers(id) ON DELETE CASCADE,
        score REAL NOT NULL, customer_class TEXT NOT NULL,
        explanation TEXT NOT NULL, recommended_action TEXT NOT NULL,
        calculated_at TEXT DEFAULT CURRENT_TIMESTAMP);
    """)
    # Migrate databases created before HS columns existed.
    order_columns = {r[1] for r in conn.execute("PRAGMA table_info(orders)")}
    for column in ("hs_code", "hs_description"):
        if column not in order_columns:
            conn.execute(f"ALTER TABLE orders ADD COLUMN {column} TEXT DEFAULT ''")
    if not conn.execute("SELECT 1 FROM users WHERE username=?", (DEMO_USER,)).fetchone():
        conn.execute("INSERT INTO users(username,password_hash) VALUES(?,?)",
                     (DEMO_USER, hash_password(DEMO_PASS)))
    elif os.environ.get("ADMIN_PASSWORD"):
        # Deployed instance: ADMIN_PASSWORD is the source of truth, so
        # rotating the environment variable rotates the login password.
        conn.execute("UPDATE users SET password_hash=? WHERE username=?",
                     (hash_password(DEMO_PASS), DEMO_USER))
    conn.commit()
    if conn.execute("SELECT COUNT(*) c FROM customers").fetchone()["c"] == 0:
        seed_demo_data(conn)
    recalculate_all(conn)
    return conn


# ------------------------------------------------- synthetic demo dataset
# Deterministic synthetic generation (documented in README.md, "Demo data").
#
# * 300 fictional customers and 3,000+ fictional import/export orders over
#   roughly the last two years (order dates are fixed day-offsets before the
#   run date, so recency is reproducible whenever the demo database is
#   first created).
# * A single random.Random(DEMO_DATA_SEED) drives every choice, in a fixed
#   order, so the same seed always produces the same companies, the same
#   customer/order counts and the same amounts (only the calendar dates
#   shift with "today").
# * Every company name starts with "Demo" and ends with a unique number
#   (001-300), every email is @demo.example, every phone is +000-000-XXXX,
#   and customer/order notes state that the data is fictional/synthetic.
#   No real company or personal data is used.
# * Customers are generated from behaviour ARCHETYPES (exact counts below)
#   so that RFM scoring and K-means clustering have meaningful structure
#   to find, instead of uniform random noise:
#     high_value_frequent_recent  many large recent orders, pays reliably
#     growing                     orders concentrated in the recent year,
#                                 order values rising over time
#     regular_moderate            steady moderate orders over two years
#     seasonal                    orders clustered in seasonal peaks
#     declining                   mostly older orders, values falling,
#                                 last order months ago
#     dormant                     few orders, none for over a year
#     new_lead                    0-2 small recent orders (many none)
#     large_infrequent_machinery  2-5 very large machinery orders
#     late_payer                  frequent/recent but Partial/Overdue
#                                 payments and a slow-payment risk flag
#   Each archetype fixes the ranges for order count, recency window,
#   order-value level/trend and payment-status probabilities.
DEMO_DATA_SEED = 20261219
DEMO_CUSTOMER_COUNT = 300
# Exact archetype counts; they sum to DEMO_CUSTOMER_COUNT.
DEMO_ARCHETYPES = {
    "high_value_frequent_recent": 36,
    "growing": 42,
    "regular_moderate": 66,
    "seasonal": 30,
    "declining": 36,
    "dormant": 33,
    "new_lead": 27,
    "large_infrequent_machinery": 15,
    "late_payer": 15,
}

# country -> (example city used in the fictional company name, local
# currency if it is one of the supported FX currencies, EXACT customer
# count). Counts sum to 300. Bangladesh is the largest market and China
# the second largest (the thesis trade context), followed by Pakistan,
# India and the UAE, then Saudi Arabia, Nepal, Sri Lanka and Vietnam,
# with other relevant markets represented as well. Exact quotas (rather
# than sampling weights) make the country distribution reproducible.
_DEMO_COUNTRIES = [
    ("Bangladesh", "Dhaka", "BDT", 48), ("China", "Guangzhou", "CNY", 42),
    ("Pakistan", "Karachi", "PKR", 30), ("India", "Mumbai", "INR", 27),
    ("UAE", "Dubai", "AED", 27), ("Saudi Arabia", "Riyadh", "SAR", 18),
    ("Nepal", "Kathmandu", None, 15), ("Sri Lanka", "Colombo", None, 15),
    ("Vietnam", "Ho Chi Minh City", None, 15), ("Qatar", "Doha", None, 9),
    ("Malaysia", "Kuala Lumpur", None, 9), ("Indonesia", "Jakarta", None, 9),
    ("Oman", "Muscat", None, 6), ("Thailand", "Bangkok", None, 6),
    ("Turkey", "Istanbul", None, 6), ("Egypt", "Cairo", None, 3),
    ("Germany", "Hamburg", "EUR", 3), ("United States", "Houston", "USD", 3),
    ("Kenya", "Nairobi", None, 3), ("Nigeria", "Lagos", None, 3),
    ("Netherlands", "Rotterdam", "EUR", 3),
]
# industry -> (word used in the fictional company name, products, base weight).
# The catalogue deliberately spans the product families a South Asia / China /
# Gulf general-trading company plausibly handles: the original packaging,
# textiles, machinery, electronics, furniture, agro, building-material and
# polymer lines, plus petroleum products, food products and chemicals, and a
# wider industrial-machinery range. Industry assignment is weighted by
# country and customer type (see _DEMO_COUNTRY_INDUSTRY_MULTIPLIERS and
# _DEMO_TYPE_INDUSTRY_MULTIPLIERS below) so that, for example, petroleum
# traders concentrate in Gulf markets, food and chemical importers in
# Bangladesh/Pakistan/India, and machinery/electronics exporters in China.
_DEMO_INDUSTRIES = [
    ("Packaging", "Packaging",
     ["BOPP film", "CPP film", "MPET film", "Packaging film rolls",
      "Laminated pouches", "Shrink film"], 16),
    ("Textiles", "Textile",
     ["Printed fabric", "Cotton yarn", "Textile dyes", "Denim fabric",
      "Home textiles", "Garment accessories"], 16),
    ("Industrial machinery", "Machinery",
     ["Injection molding machines", "Textile machinery",
      "Packaging machinery", "CNC machines", "Air compressors",
      "Generators", "Plastic extruders", "Textile loom",
      "Industrial compressor", "Spare parts set"], 7),
    ("Electronics", "Electronics",
     ["Electronics accessories", "Phone accessories", "LED lighting",
      "Consumer electronics", "Cables and connectors", "Small appliances"], 10),
    ("Furniture", "Furniture",
     ["Leisure furniture", "Garden furniture", "Office furniture",
      "Household goods", "Wooden furniture set", "Outdoor chairs"], 8),
    ("Agro products", "Agro",
     ["Jute products", "Spices", "Rice", "Tea", "Dried fruits",
      "Vegetable oil"], 8),
    ("Building materials", "Building Materials",
     ["Building panels", "Fittings", "Ceramic tiles", "Steel fittings",
      "Sanitary ware", "Aluminium profiles"], 8),
    ("Polymers", "Polymer",
     ["Polymer resin", "MPET film", "PVC compound", "Polyethylene granules",
      "Polypropylene granules", "Plastic masterbatch"], 10),
    ("Petroleum products", "Petroleum",
     ["Petroleum resin", "Bitumen", "Lubricants", "Base oil",
      "Paraffin wax", "Fuel oil"], 9),
    ("Food products", "Food",
     ["Rice", "Edible oil", "Spices", "Sugar", "Wheat flour",
      "Pulses and lentils"], 10),
    ("Chemicals", "Chemical",
     ["Industrial chemicals", "Fertilizer", "Caustic soda", "Soda ash",
      "PVC resin", "Hydrogen peroxide"], 10),
]
# country -> {industry: weight multiplier}. Only deviations from 1.0 are
# listed; unlisted countries/industries use the base weights above. The
# multipliers encode plausible trade patterns (Gulf petroleum trade, South
# Asian food/fertilizer/textile-chemical imports, Chinese machinery and
# electronics exports, and so on), not real company data.
_DEMO_COUNTRY_INDUSTRY_MULTIPLIERS = {
    "Bangladesh": {"Textiles": 1.6, "Food products": 1.5, "Chemicals": 1.5,
                   "Industrial machinery": 1.4, "Petroleum products": 1.2,
                   "Electronics": 0.7},
    "China": {"Industrial machinery": 1.6, "Electronics": 1.6,
              "Chemicals": 1.4, "Petroleum products": 1.1,
              "Food products": 0.7, "Agro products": 0.6},
    "Pakistan": {"Textiles": 1.5, "Food products": 1.3, "Chemicals": 1.3,
                 "Industrial machinery": 1.2},
    "India": {"Chemicals": 1.6, "Food products": 1.3,
              "Petroleum products": 1.2, "Textiles": 1.2,
              "Industrial machinery": 1.2},
    "UAE": {"Petroleum products": 3.0, "Chemicals": 1.5,
            "Food products": 1.2, "Textiles": 0.5, "Agro products": 0.5},
    "Saudi Arabia": {"Petroleum products": 3.0, "Chemicals": 1.5,
                     "Food products": 1.2, "Textiles": 0.5,
                     "Agro products": 0.5},
    "Qatar": {"Petroleum products": 3.0, "Chemicals": 1.4,
              "Food products": 1.1, "Textiles": 0.5, "Agro products": 0.5},
    "Oman": {"Petroleum products": 2.6, "Chemicals": 1.3,
             "Food products": 1.1, "Textiles": 0.6, "Agro products": 0.6},
    "Nepal": {"Food products": 1.6, "Textiles": 1.2,
              "Industrial machinery": 0.7, "Electronics": 0.8},
    "Sri Lanka": {"Food products": 1.6, "Textiles": 1.3,
                  "Petroleum products": 1.1, "Industrial machinery": 0.8},
    "Vietnam": {"Industrial machinery": 1.3, "Electronics": 1.4,
                "Food products": 1.2, "Textiles": 1.3},
    "Malaysia": {"Petroleum products": 1.6, "Food products": 1.2,
                 "Electronics": 1.2},
    "Indonesia": {"Petroleum products": 1.6, "Food products": 1.2,
                  "Textiles": 1.1},
    "Thailand": {"Food products": 1.3, "Petroleum products": 1.2,
                 "Electronics": 1.1},
    "Turkey": {"Textiles": 1.3, "Food products": 1.2, "Chemicals": 1.1},
    "Egypt": {"Food products": 1.3, "Textiles": 1.2, "Chemicals": 1.1},
    "Kenya": {"Food products": 1.3, "Petroleum products": 1.2},
    "Nigeria": {"Petroleum products": 2.4, "Food products": 1.2},
    "Germany": {"Industrial machinery": 1.5, "Chemicals": 1.4,
                "Food products": 0.6, "Furniture": 0.7},
    "United States": {"Industrial machinery": 1.4, "Chemicals": 1.3,
                      "Petroleum products": 1.2, "Food products": 0.7},
    "Netherlands": {"Chemicals": 1.4, "Petroleum products": 1.3,
                    "Food products": 0.8},
}
# customer_type -> {industry: weight multiplier}: importers more often buy
# bulk petroleum/food/chemical/machinery lines, exporters more often sell
# textiles, agro/food produce and electronics.
_DEMO_TYPE_INDUSTRY_MULTIPLIERS = {
    "Importer": {"Petroleum products": 1.25, "Food products": 1.2,
                 "Chemicals": 1.2, "Industrial machinery": 1.15},
    "Exporter": {"Textiles": 1.25, "Agro products": 1.25,
                 "Food products": 1.15, "Electronics": 1.15,
                 "Petroleum products": 0.7},
    "Both": {},
}
# ------------------------------------------------------- HS classification
# Indicative Harmonized System (HS) classification for every demo product:
# product -> (HS code, short HS description). Codes are given at 6-digit
# subheading level where the product name is specific enough, otherwise at
# 4-digit heading level. They follow the WCO HS headings (e.g. BOPP film
# 3920.20, injection molding machines 8477.10, petroleum bitumen 2713.20,
# rice 1006.30, fertilizer 3105.20). HS classification of a real shipment
# depends on exact specification/composition and national tariff lines, so
# these demo codes must be verified with a customs broker / the destination
# tariff before any real declaration.
PRODUCT_HS = {
    # Packaging (Chapter 39: plastics and articles thereof)
    "BOPP film": ("3920.20", "Plates, sheets and film of polymers of propylene"),
    "CPP film": ("3920.20", "Plates, sheets and film of polymers of propylene"),
    "MPET film": ("3920.62", "Plates, sheets and film of polyethylene terephthalate"),
    "Packaging film rolls": ("3920", "Other plates, sheets, film and strip of plastics"),
    "Laminated pouches": ("3923.21", "Sacks and bags of polymers of ethylene"),
    "Shrink film": ("3920", "Other plates, sheets, film and strip of plastics"),
    # Textiles
    "Printed fabric": ("5208", "Woven fabrics of cotton"),
    "Cotton yarn": ("5205", "Cotton yarn (not sewing thread)"),
    "Textile dyes": ("3204", "Synthetic organic colouring matter"),
    "Denim fabric": ("5209", "Woven fabrics of cotton, denim"),
    "Home textiles": ("6302", "Bed linen, table linen, toilet and kitchen linen"),
    "Garment accessories": ("6217", "Other made-up clothing accessories"),
    # Industrial machinery
    "Injection molding machines": ("8477.10", "Injection-moulding machines for rubber/plastics"),
    "Textile machinery": ("8445", "Machines for preparing/spinning textile fibres"),
    "Packaging machinery": ("8422.40", "Packing or wrapping machinery"),
    "CNC machines": ("8457", "Machining centres / CNC machine tools for metal"),
    "Air compressors": ("8414.80", "Air or other gas compressors"),
    "Generators": ("8502", "Electric generating sets"),
    "Plastic extruders": ("8477.20", "Extruders for rubber/plastics"),
    "Textile loom": ("8446", "Weaving machines (looms)"),
    "Industrial compressor": ("8414.80", "Air or other gas compressors"),
    "Spare parts set": ("8477.90", "Parts of rubber/plastics working machinery"),
    # Electronics
    "Electronics accessories": ("8543", "Electrical machines and apparatus, n.e.s."),
    "Phone accessories": ("8517.70", "Parts of telephone/communication apparatus"),
    "LED lighting": ("9405", "Lamps and lighting fittings"),
    "Consumer electronics": ("8528", "Monitors and projectors; television receivers"),
    "Cables and connectors": ("8544", "Insulated wire, cable and other conductors"),
    "Small appliances": ("8509", "Electro-mechanical domestic appliances"),
    # Furniture
    "Leisure furniture": ("9403", "Other furniture and parts thereof"),
    "Garden furniture": ("9403", "Other furniture and parts thereof"),
    "Office furniture": ("9403.30", "Wooden furniture for offices"),
    "Household goods": ("3924", "Tableware/household articles of plastics"),
    "Wooden furniture set": ("9403.60", "Other wooden furniture"),
    "Outdoor chairs": ("9401", "Seats and parts thereof"),
    # Agro products
    "Jute products": ("5310", "Woven fabrics of jute"),
    "Spices": ("0910", "Ginger, saffron, turmeric, thyme, bay leaves, curry and other spices"),
    "Rice": ("1006.30", "Semi-milled or wholly milled rice"),
    "Tea": ("0902", "Tea"),
    "Dried fruits": ("0813", "Dried fruit"),
    "Vegetable oil": ("1515", "Other fixed vegetable fats and oils"),
    # Building materials
    "Building panels": ("4410", "Particle board and similar board of wood"),
    "Fittings": ("8302", "Base-metal mountings, fittings and similar articles"),
    "Ceramic tiles": ("6907", "Ceramic flags, paving, hearth/wall tiles"),
    "Steel fittings": ("7307", "Tube or pipe fittings of iron or steel"),
    "Sanitary ware": ("6910", "Ceramic sinks, wash basins, baths and sanitary fixtures"),
    "Aluminium profiles": ("7604", "Aluminium bars, rods and profiles"),
    # Polymers
    "Polymer resin": ("3902", "Polymers of propylene or other olefins, primary forms"),
    "PVC compound": ("3904.22", "Plasticised poly(vinyl chloride), primary forms"),
    "Polyethylene granules": ("3901.20", "Polyethylene, primary forms"),
    "Polypropylene granules": ("3902.10", "Polypropylene, primary forms"),
    "Plastic masterbatch": ("3206", "Other colouring matter / masterbatch preparations"),
    # Petroleum products
    "Petroleum resin": ("3911.10", "Petroleum resins, primary forms"),
    "Bitumen": ("2713.20", "Petroleum bitumen"),
    "Lubricants": ("2710.19", "Petroleum oils and oils from bituminous minerals"),
    "Base oil": ("2710.19", "Petroleum oils and oils from bituminous minerals"),
    "Paraffin wax": ("2712.20", "Paraffin wax"),
    "Fuel oil": ("2710.19", "Petroleum oils and oils from bituminous minerals"),
    # Food products
    "Edible oil": ("1512.19", "Sunflower-seed or safflower oil"),
    "Sugar": ("1701.99", "Cane or beet sugar, refined"),
    "Wheat flour": ("1101.00", "Wheat or meslin flour"),
    "Pulses and lentils": ("0713.40", "Lentils, dried leguminous vegetables"),
    # Chemicals
    "Industrial chemicals": ("3824.99", "Chemical products and preparations, n.e.s."),
    "Fertilizer": ("3105.20", "Mineral/chemical fertilizers with N, P and K"),
    "Caustic soda": ("2815.11", "Sodium hydroxide (caustic soda), solid"),
    "Soda ash": ("2836.20", "Disodium carbonate (soda ash)"),
    "PVC resin": ("3904.10", "Poly(vinyl chloride), not mixed, primary forms"),
    "Hydrogen peroxide": ("2847.00", "Hydrogen peroxide"),
}


def hs_for_product(product):
    """(hs_code, hs_description) for a catalogue product, else ('', '').

    Matching is case-insensitive and ignores extra whitespace, so CSV rows
    such as 'bopp film' still classify. Unknown/free-text products return
    empty strings rather than a guessed code.
    """
    key = " ".join(str(product or "").strip().lower().split())
    for name, hs in PRODUCT_HS.items():
        if name.lower() == key:
            return hs
    return "", ""


def hs_chapter(hs_code):
    """Two-digit HS chapter of a code ('3920.20' -> '39'), or '' if invalid."""
    digits = "".join(ch for ch in str(hs_code or "") if ch.isdigit())
    return digits[:2] if len(digits) >= 2 else ""

_DEMO_COMPANY_SUFFIXES = ["Trading Co", "Imports Ltd", "Exporters", "Industries Ltd",
                          "General Trading LLC", "Trade Link", "Sourcing Ltd",
                          "Distribution Co"]
# archetype -> generation parameters:
#   orders: (min, max) order count; last: (min, max) days ago of the most
#   recent order; span: how far back (days) orders may reach;
#   median_usd: median order value in USD-equivalent (log-normal, sigma);
#   shape: date distribution; trend: value change over time;
#   payment: weights for Paid/Partial/Pending/Overdue.
_DEMO_ARCHETYPE_PARAMS = {
    "high_value_frequent_recent": dict(
        orders=(22, 34), last=(3, 35), span=720, median_usd=20000, sigma=0.45,
        shape="uniform", trend="flat", payment=(92, 5, 3, 0)),
    "growing": dict(
        orders=(8, 16), last=(3, 60), span=720, median_usd=8000, sigma=0.45,
        shape="recent", trend="growing", payment=(88, 7, 5, 0)),
    "regular_moderate": dict(
        orders=(9, 16), last=(10, 90), span=720, median_usd=6000, sigma=0.45,
        shape="uniform", trend="flat", payment=(90, 6, 4, 0)),
    "seasonal": dict(
        orders=(6, 12), last=(15, 200), span=720, median_usd=9000, sigma=0.45,
        shape="seasonal", trend="flat", payment=(88, 8, 4, 0)),
    "declining": dict(
        orders=(7, 14), last=(120, 420), span=725, median_usd=8000, sigma=0.45,
        shape="old", trend="declining", payment=(82, 10, 3, 5)),
    "dormant": dict(
        orders=(2, 7), last=(400, 680), span=725, median_usd=5500, sigma=0.5,
        shape="uniform", trend="flat", payment=(90, 5, 0, 5)),
    "new_lead": dict(
        orders=(0, 2), last=(5, 90), span=180, median_usd=3000, sigma=0.5,
        shape="uniform", trend="flat", payment=(40, 20, 40, 0)),
    "large_infrequent_machinery": dict(
        orders=(2, 5), last=(20, 300), span=720, median_usd=85000, sigma=0.4,
        shape="uniform", trend="flat", payment=(70, 25, 5, 0)),
    "late_payer": dict(
        orders=(8, 18), last=(10, 120), span=720, median_usd=10000, sigma=0.45,
        shape="uniform", trend="flat", payment=(45, 25, 10, 20)),
}


def _weighted_choice(rng, items, weights):
    return rng.choices(items, weights=weights, k=1)[0]


def _demo_order_offsets(rng, params, count):
    """Days-ago offsets for one customer's orders, per archetype shape.

    The most recent order is placed inside the archetype's recency window;
    the remaining orders follow the shape (uniform / biased recent /
    biased old / seasonal peaks) back over the archetype's span.
    """
    if count == 0:
        return []
    last = rng.randint(*params["last"])
    offsets = [last]
    span = max(params["span"], last + 30)
    for _ in range(count - 1):
        shape = params["shape"]
        if shape == "recent":       # biased towards the recent year
            offset = last + (span - last) * (rng.random() ** 1.8)
        elif shape == "old":        # biased towards the older period
            offset = last + (span - last) * (1 - rng.random() ** 1.8)
        elif shape == "seasonal":   # two seasonal peaks per year
            phase = rng.choice((20, 110, 200, 290))
            offset = phase + 365 * rng.choice((0, 1)) + rng.gauss(0, 28)
            offset = max(last, min(span, offset))
        else:                       # uniform over the span
            offset = rng.uniform(last, span)
        offsets.append(int(round(offset)))
    return sorted(offsets)


def generate_demo_dataset(today=None, seed=DEMO_DATA_SEED):
    """Generate the fictional demo dataset deterministically.

    Returns (customers, orders): customers is a list of tuples in
    CUSTOMER_FIELDS order; orders is a list of tuples
    (customer_index, direction, product, amount, currency, order_date,
    payment_status, notes). Pure function of (today, seed): the same seed
    always yields the same companies, counts and amounts, with dates as
    fixed offsets before `today`.
    """
    today = today or date.today()
    rng = random.Random(seed)
    archetypes = []
    for name, count in DEMO_ARCHETYPES.items():
        archetypes.extend([name] * count)
    rng.shuffle(archetypes)  # mix archetypes through the customer list

    country_info = {c[0]: c for c in _DEMO_COUNTRIES}
    countries = []
    for name, _city, _currency, count in _DEMO_COUNTRIES:
        countries.extend([name] * count)
    rng.shuffle(countries)  # exact quotas, randomly assigned to customers
    industries = [i[0] for i in _DEMO_INDUSTRIES]
    industry_info = {i[0]: i for i in _DEMO_INDUSTRIES}

    def industry_weights(country, customer_type):
        """Base industry weights adjusted for country and customer type,
        so product assignment follows plausible trade patterns."""
        country_mult = _DEMO_COUNTRY_INDUSTRY_MULTIPLIERS.get(country, {})
        type_mult = _DEMO_TYPE_INDUSTRY_MULTIPLIERS.get(customer_type, {})
        return [base * country_mult.get(name, 1.0) * type_mult.get(name, 1.0)
                for name, _word, _products, base in _DEMO_INDUSTRIES]

    customers, orders = [], []
    for index, (archetype, country) in enumerate(
            zip(archetypes, countries), start=1):
        params = _DEMO_ARCHETYPE_PARAMS[archetype]
        city, local_currency = country_info[country][1], country_info[country][2]
        customer_type = _weighted_choice(
            rng, CUSTOMER_TYPES, (55, 20, 25))
        if archetype == "large_infrequent_machinery":
            industry = "Industrial machinery"
        else:
            industry = _weighted_choice(
                rng, industries, industry_weights(country, customer_type))
        _, industry_word, products, _ = industry_info[industry]
        suffix = rng.choice(_DEMO_COMPANY_SUFFIXES)
        company = f"Demo {city} {industry_word} {suffix} {index:03d}"
        if archetype == "new_lead":
            status = "Lead"
        elif archetype == "dormant":
            status = _weighted_choice(rng, ["Inactive", "Active"], (75, 25))
        elif archetype == "declining":
            status = _weighted_choice(rng, ["Active", "Inactive"], (70, 30))
        elif archetype == "late_payer":
            status = _weighted_choice(rng, ["Active", "Blocked"], (90, 10))
        else:
            status = "Active"
        if archetype == "late_payer":
            risk_flags = "slow payment"
        elif rng.random() < 0.03:
            risk_flags = "slow payment"
        else:
            risk_flags = ""
        if archetype == "dormant" and rng.random() < 0.5:
            next_follow_up = ""
        elif archetype == "new_lead":
            next_follow_up = (today + timedelta(days=rng.randint(1, 14))).isoformat()
        elif archetype in ("declining", "late_payer"):
            next_follow_up = (today + timedelta(days=rng.randint(1, 21))).isoformat()
        else:
            next_follow_up = (today + timedelta(days=rng.randint(3, 45))).isoformat()
        customers.append((
            company, f"Demo Contact {index:03d}", country,
            f"demo{index:03d}@demo.example", f"+000-000-{index:04d}",
            customer_type, industry,
            ", ".join(rng.sample(products, 2)), status, risk_flags,
            next_follow_up,
            f"Fictional synthetic demo data (archetype: {archetype}). "
            "Not a real company."))

        count = rng.randint(*params["orders"])
        if archetype == "new_lead":
            # Many new leads have no orders yet (unclustered by design).
            count = _weighted_choice(rng, [0, 1, 2], (55, 30, 15))
        for offset in _demo_order_offsets(rng, params, count):
            # Order value: log-normal around the archetype median, with a
            # time trend for growing/declining archetypes.
            age_fraction = offset / 730.0
            if params["trend"] == "growing":
                trend_factor = 1.5 - 0.9 * age_fraction
            elif params["trend"] == "declining":
                trend_factor = 0.6 + 0.9 * age_fraction
            else:
                trend_factor = 1.0
            value_usd = math.exp(rng.gauss(
                math.log(params["median_usd"] * trend_factor), params["sigma"]))
            value_usd = max(500.0, min(400000.0, value_usd))
            # Currency: often the customer's local currency (when supported),
            # otherwise mostly USD with some EUR/CNY.
            if local_currency and rng.random() < 0.45:
                currency = local_currency
            else:
                currency = _weighted_choice(
                    rng, ["USD", "EUR", "CNY"], (80, 10, 10))
            amount = round(value_usd / FX_TO_USD[currency] / 10.0) * 10.0
            if customer_type == "Importer":
                direction = "Export" if rng.random() < 0.85 else "Import"
            elif customer_type == "Exporter":
                direction = "Import" if rng.random() < 0.85 else "Export"
            else:
                direction = rng.choice(DIRECTIONS)
            payment_weights = list(params["payment"])
            if offset < 21:
                # Very recent orders are often not settled yet.
                payment_weights = [w * f for w, f in
                                   zip(payment_weights, (0.45, 1.6, 2.2, 0.2))]
            payment = _weighted_choice(rng, PAYMENT_STATUSES, payment_weights)
            orders.append((
                index - 1, direction, rng.choice(products), amount, currency,
                (today - timedelta(days=offset)).isoformat(), payment,
                "Fictional synthetic demo order."))
    return customers, orders


def seed_demo_data(conn):
    """Insert the deterministic fictional demo dataset (see above)."""
    customers, orders = generate_demo_dataset()
    ids = []
    for customer in customers:
        cur = conn.execute(
            f"INSERT INTO customers({','.join(CUSTOMER_FIELDS)}) "
            f"VALUES({','.join('?' * len(CUSTOMER_FIELDS))})", customer)
        ids.append(cur.lastrowid)
    conn.executemany(
        "INSERT INTO orders(customer_id,direction,product,amount,currency,"
        "order_date,payment_status,notes,hs_code,hs_description) "
        "VALUES(?,?,?,?,?,?,?,?,?,?)",
        [(ids[idx], direction, product, amount, currency, order_date,
          payment, notes, *hs_for_product(product))
         for idx, direction, product, amount, currency, order_date,
         payment, notes in orders])
    conn.commit()


# ------------------------------------------------------- classification model
def amount_usd(order):
    return float(order["amount"]) * FX_TO_USD.get(str(order["currency"]).upper(), 1.0)


def classify_customer(customer, orders, today=None):
    """Transparent weighted scoring. Returns dict with score/class/reasons."""
    today = today or date.today()
    orders = sorted(orders, key=lambda o: o["order_date"], reverse=True)
    reasons = []
    if orders:
        last = date.fromisoformat(str(orders[0]["order_date"])[:10])
        days = max(0, (today - last).days)
        recency = 100 if days <= 30 else 80 if days <= 90 else 60 if days <= 180 else 35 if days <= 365 else 10
        reasons.append(f"Recency: last order {days} days ago -> {recency}/100 (weight 25%).")
    else:
        days, recency = None, 0
        reasons.append("Recency: no orders recorded -> 0/100 (weight 25%).")

    n = len(orders)
    # Frequency/monetary scales are calibrated for roughly two years of
    # order history (the demo/import horizon): with 3,000+ orders, a
    # 5-order customer is no longer "maximum frequency".
    frequency = (0 if n == 0 else 20 if n == 1 else 35 if n == 2 else
                 50 if n <= 4 else 65 if n <= 8 else 80 if n <= 14 else
                 90 if n <= 24 else 100)
    reasons.append(f"Frequency: {n} order(s) -> {frequency}/100 (weight 20%).")

    total = sum(amount_usd(o) for o in orders)
    monetary = (100 if total >= 500_000 else 85 if total >= 250_000 else 70 if total >= 120_000
                else 50 if total >= 60_000 else 30 if total >= 25_000 else 15 if total >= 8_000
                else 8 if total > 0 else 0)
    reasons.append(f"Monetary: total order value about USD {total:,.0f} -> {monetary}/100 (weight 25%).")

    if orders:
        pay_value = {"Paid": 1.0, "Partial": 0.5, "Pending": 0.3, "Overdue": 0.0}
        payment = round(100 * sum(pay_value.get(o["payment_status"], 0.3) for o in orders) / n)
    else:
        payment = 50
    reasons.append(f"Payment reliability: {payment}/100 from payment statuses (weight 15%).")

    recent = sum(amount_usd(o) for o in orders
                 if (today - date.fromisoformat(str(o["order_date"])[:10])).days <= 180)
    prior = sum(amount_usd(o) for o in orders
                if 180 < (today - date.fromisoformat(str(o["order_date"])[:10])).days <= 365)
    if not orders:
        growth = 0
    elif prior == 0 and recent > 0:
        growth = 80
    elif recent > prior:
        growth = 100
    elif recent == prior and recent > 0:
        growth = 70
    elif recent > 0:
        growth = 40
    else:
        growth = 10
    reasons.append(f"Growth/activity: last-180-days USD {recent:,.0f} vs previous-180-days USD {prior:,.0f} "
                   f"-> {growth}/100 (weight 15%).")

    score = (WEIGHTS["recency"] * recency + WEIGHTS["frequency"] * frequency +
             WEIGHTS["monetary"] * monetary + WEIGHTS["payment"] * payment +
             WEIGHTS["growth"] * growth)

    penalty = 0
    overdue = sum(1 for o in orders if o["payment_status"] == "Overdue")
    if overdue:
        penalty += min(15, 5 * overdue)
        reasons.append(f"Risk penalty: {overdue} overdue order(s) -> -{min(15, 5*overdue)} points.")
    flags = str(customer["risk_flags"] or "").lower()
    if any(w in flags for w in ("dispute", "fraud", "blocked", "bad debt")):
        penalty += 15
        reasons.append("Risk penalty: serious risk flag recorded -> -15 points.")
    elif flags.strip():
        penalty += 5
        reasons.append("Risk penalty: risk flag recorded -> -5 points.")
    if customer["status"] in ("Inactive", "Blocked"):
        penalty += 10
        reasons.append(f"Risk penalty: status is {customer['status']} -> -10 points.")
    score = round(max(0.0, min(100.0, score - penalty)), 1)

    if not orders or (days is not None and days > 365) or score < 35:
        klass = "At-risk/Dormant"
    elif score >= 75:
        klass = "Strategic/VIP"
    elif score >= 55:
        klass = "Growth"
    else:
        klass = "Regular"
    action = ACTIONS[klass]
    if overdue:
        action = "Contact about overdue payment first, then: " + action[0].lower() + action[1:]
    reasons.append(f"Final score {score}/100 -> class: {klass}.")
    return {"score": score, "customer_class": klass,
            "explanation": " ".join(reasons), "recommended_action": action,
            "components": {"recency": recency, "frequency": frequency,
                           "monetary": monetary, "payment": payment, "growth": growth}}


def recalculate_all(conn, today=None):
    """Recalculate every customer's score/class.

    Orders are bulk-loaded once and grouped by customer in memory (no
    per-customer query), so this stays fast with 300 customers / 3,000+
    orders; results are written with a single executemany upsert.
    """
    customers = conn.execute("SELECT * FROM customers").fetchall()
    orders_by_customer = {}
    for order in conn.execute(
            "SELECT * FROM orders ORDER BY customer_id, order_date"):
        orders_by_customer.setdefault(order["customer_id"], []).append(order)
    rows = []
    for customer in customers:
        result = classify_customer(
            customer, orders_by_customer.get(customer["id"], []), today=today)
        rows.append((customer["id"], result["score"], result["customer_class"],
                     result["explanation"], result["recommended_action"]))
    conn.executemany(
        "INSERT INTO classifications(customer_id,score,customer_class,"
        "explanation,recommended_action,calculated_at)"
        " VALUES(?,?,?,?,?,CURRENT_TIMESTAMP)"
        " ON CONFLICT(customer_id) DO UPDATE SET score=excluded.score,"
        " customer_class=excluded.customer_class,"
        " explanation=excluded.explanation,"
        " recommended_action=excluded.recommended_action,"
        " calculated_at=CURRENT_TIMESTAMP", rows)
    conn.commit()
    return len(customers)


# ------------------------------------------------- K-means RFM clustering
# Method summary (also shown on the /clustering page and in README.md):
#   * Features per customer WITH at least one order (RFM):
#       recency_days  = days from the most recent order to today
#       frequency     = number of orders
#       monetary_usd  = total order value converted to USD (amount_usd)
#     Customers without orders have no behavioural signal, so they are
#     excluded from clustering and reported separately as unclustered.
#   * Transform: log1p is applied to all three features. Monetary value
#     (thousands to hundreds of thousands of USD) and recency (days, with
#     long dormant tails) are strongly right-skewed, and frequency is a
#     small count; log1p compresses these skewed scales so that a few very
#     large/old values do not dominate Euclidean distance, while keeping
#     zero values defined. Each transformed feature is then z-score
#     standardised using the POPULATION standard deviation (dividing by n,
#     as scikit-learn's StandardScaler does), so the three features carry
#     equal weight. A feature with zero variance is mapped to all zeros.
#   * Algorithm: K-means with k-means++ seeding and Lloyd's iterations,
#     implemented in pure Python (equivalent algorithm to scikit-learn's
#     KMeans(init="k-means++"), avoiding a dependency that might fail to
#     install on the defense computer). Deterministic: random.Random(42)
#     seeding, 10 restarts (seeds 42..51), the run with the lowest inertia
#     (within-cluster sum of squared distances) is kept, max 100 iterations.
#   * Choosing k: k = 2..5 is evaluated (capped at k < n) with silhouette
#     score (higher is better), Davies-Bouldin index (lower is better) and
#     Calinski-Harabasz index (higher is better), all implemented below.
#     Selection rule (deterministic): pick the k with the highest
#     silhouette score (ties: lower Davies-Bouldin, then higher
#     Calinski-Harabasz, then smaller k); EXCEPT that if the best k is 2
#     but k = 3 has a silhouette score within 0.05 of it, k = 3 is chosen,
#     because three segments (e.g. high / moderate / low activity) are far
#     more interpretable and actionable for customer management than a
#     binary split, at a negligible cost in cluster cohesion. The rationale
#     for the actual data is reported with the result.
#   * Cluster numbering in evaluate_clustering()/cluster_customers() output
#     is 1-based and ordered by descending average monetary value, so
#     "Cluster 1" is always the highest-value segment. The low-level
#     kmeans() function returns raw 0-based labels.
CLUSTERING_SEED = 42
CLUSTERING_RESTARTS = 10
CLUSTERING_MAX_ITER = 100
CLUSTERING_K_VALUES = (2, 3, 4, 5)


def rfm_features(orders, today=None):
    """RFM features for one customer's orders, or None if there are none.

    orders: iterable of order rows/dicts with order_date, amount, currency.
    Returns {"recency_days": int, "frequency": int, "monetary_usd": float}.
    """
    orders = list(orders)
    if not orders:
        return None
    today = today or date.today()
    last = max(date.fromisoformat(str(o["order_date"])[:10]) for o in orders)
    return {
        "recency_days": max(0, (today - last).days),
        "frequency": len(orders),
        "monetary_usd": sum(amount_usd(o) for o in orders),
    }


def transform_rfm(features_list):
    """log1p + population z-score standardisation of RFM feature dicts.

    Returns (points, stats): points is a list of [recency, frequency,
    monetary] standardised vectors; stats records the mean/std used for
    each log-transformed feature (for the thesis method description).
    """
    raw = [[math.log1p(f["recency_days"]), math.log1p(f["frequency"]),
            math.log1p(f["monetary_usd"])] for f in features_list]
    if not raw:
        return [], []
    stats, points = [], [[] for _ in raw]
    for j, name in enumerate(("recency_days", "frequency", "monetary_usd")):
        column = [row[j] for row in raw]
        mean = sum(column) / len(column)
        # Population variance (divide by n), matching StandardScaler.
        variance = sum((v - mean) ** 2 for v in column) / len(column)
        std = math.sqrt(variance)
        stats.append({"feature": name, "log_mean": mean, "log_std": std})
        for i, value in enumerate(column):
            points[i].append(0.0 if std == 0 else (value - mean) / std)
    return points, stats


def _sq_distance(a, b):
    # Unrolled for the 3-D RFM case (the hot loop in K-means); the
    # arithmetic and summation order are identical to the generic form.
    if len(a) == 3:
        return (a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2
    return sum((x - y) ** 2 for x, y in zip(a, b))


def _assign_labels(points, centroids):
    """Nearest-centroid label per point (ties: lowest centroid index)."""
    labels = []
    for point in points:
        best_label, best_distance = 0, _sq_distance(point, centroids[0])
        for label in range(1, len(centroids)):
            distance = _sq_distance(point, centroids[label])
            if distance < best_distance:
                best_label, best_distance = label, distance
        labels.append(best_label)
    return labels


def _distance(a, b):
    return math.sqrt(_sq_distance(a, b))


def _kmeans_plus_plus(points, k, rng):
    """k-means++ seeding: first centre uniform, later centres sampled with
    probability proportional to squared distance from the nearest centre."""
    centroids = [list(points[rng.randrange(len(points))])]
    while len(centroids) < k:
        weights = []
        for point in points:
            weights.append(min(_sq_distance(point, c) for c in centroids))
        total = sum(weights)
        if total == 0:  # all points identical to existing centres
            centroids.append(list(points[rng.randrange(len(points))]))
            continue
        threshold = rng.random() * total
        cumulative = 0.0
        for point, weight in zip(points, weights):
            cumulative += weight
            if cumulative >= threshold:
                centroids.append(list(point))
                break
        else:  # floating-point guard
            centroids.append(list(points[-1]))
    return centroids


def _kmeans_single(points, k, rng, max_iter):
    """One Lloyd's-algorithm run from a k-means++ seeding."""
    centroids = _kmeans_plus_plus(points, k, rng)
    labels = [-1] * len(points)
    dimensions = len(points[0])
    n_iter = 0
    for n_iter in range(1, max_iter + 1):
        new_labels = _assign_labels(points, centroids)
        if new_labels == labels:
            break  # converged: assignments no longer change
        labels = new_labels
        # One pass accumulating per-cluster sums (same addition order as
        # summing each cluster's members in point order).
        sums = [[0.0] * dimensions for _ in range(k)]
        counts = [0] * k
        for point, label in zip(points, labels):
            counts[label] += 1
            cluster_sum = sums[label]
            for j in range(dimensions):
                cluster_sum[j] += point[j]
        new_centroids = []
        for c in range(k):
            if counts[c]:
                new_centroids.append([total / counts[c] for total in sums[c]])
            else:
                # Empty cluster: restart its centre at the point farthest
                # from its own assigned centre (deterministic tie-break:
                # smallest index), the standard repair for empty clusters.
                farthest = max(
                    range(len(points)),
                    key=lambda i: (_sq_distance(points[i], centroids[labels[i]]), -i))
                new_centroids.append(list(points[farthest]))
        shift = max(_distance(a, b) for a, b in zip(centroids, new_centroids))
        centroids = new_centroids
        if shift < 1e-9:
            labels = _assign_labels(points, centroids)
            break
    inertia = sum(_sq_distance(p, centroids[lab]) for p, lab in zip(points, labels))
    return {"labels": labels, "centroids": centroids,
            "inertia": inertia, "n_iter": n_iter, "k": k}


def kmeans(points, k, seed=CLUSTERING_SEED, n_init=CLUSTERING_RESTARTS,
           max_iter=CLUSTERING_MAX_ITER):
    """K-means clustering (k-means++ + Lloyd), pure Python, deterministic.

    points: list of equal-length numeric vectors. Runs n_init restarts with
    seeds seed, seed+1, ... and returns the lowest-inertia result as a dict
    with 0-based labels, centroids, inertia, n_iter and k.
    Raises ValueError unless 1 <= k <= len(points).
    """
    points = [list(map(float, p)) for p in points]
    if not points:
        raise ValueError("kmeans requires at least one point")
    if not 1 <= k <= len(points):
        raise ValueError(f"k must satisfy 1 <= k <= n (got k={k}, n={len(points)})")
    best = None
    for restart in range(max(1, n_init)):
        result = _kmeans_single(points, k, random.Random(seed + restart), max_iter)
        if best is None or result["inertia"] < best["inertia"]:
            best = result
    return best


def _clusters_of(points, labels):
    clusters = {}
    for point, label in zip(points, labels):
        clusters.setdefault(label, []).append(point)
    return clusters


def _pairwise_distances(points):
    """Symmetric pairwise Euclidean distance matrix."""
    n = len(points)
    distances = [[0.0] * n for _ in range(n)]
    for i in range(n):
        for j in range(i + 1, n):
            distances[i][j] = distances[j][i] = _distance(points[i], points[j])
    return distances


def silhouette_score(points, labels, distances=None):
    """Mean silhouette coefficient in [-1, 1]; higher is better.

    Returns 0.0 when undefined (fewer than 2 clusters, or every point its
    own cluster). Singleton clusters contribute 0, as in scikit-learn.
    A single pairwise distance matrix is precomputed (O(n^2), symmetric so
    only half the distances are calculated) and reused for every
    point/cluster; callers evaluating several k can pass one shared matrix
    via `distances`. This keeps the k=2..5 evaluation fast for ~300
    customers.
    """
    clusters = {}
    for index, label in enumerate(labels):
        clusters.setdefault(label, []).append(index)
    if len(clusters) < 2 or len(clusters) >= len(points):
        return 0.0
    if distances is None:
        distances = _pairwise_distances(points)
    total = 0.0
    for i in range(len(points)):
        own = clusters[labels[i]]
        if len(own) == 1:
            continue  # silhouette 0 for singleton clusters
        a = sum(distances[i][j] for j in own) / (len(own) - 1)
        b = min(sum(distances[i][j] for j in members) / len(members)
                for label, members in clusters.items() if label != labels[i])
        total += 0.0 if max(a, b) == 0 else (b - a) / max(a, b)
    return total / len(points)


def davies_bouldin(points, labels):
    """Davies-Bouldin index; lower is better (0 is ideal).

    Returns inf when there are fewer than 2 clusters.
    """
    clusters = _clusters_of(points, labels)
    if len(clusters) < 2:
        return float("inf")
    centroids, scatters = {}, {}
    for label, members in clusters.items():
        centroid = [sum(p[j] for p in members) / len(members)
                    for j in range(len(points[0]))]
        centroids[label] = centroid
        scatters[label] = (sum(_distance(p, centroid) for p in members)
                           / len(members))
    total = 0.0
    for label in clusters:
        worst = 0.0
        for other in clusters:
            if other == label:
                continue
            separation = _distance(centroids[label], centroids[other])
            if separation == 0:
                ratio = 0.0 if scatters[label] + scatters[other] == 0 else float("inf")
            else:
                ratio = (scatters[label] + scatters[other]) / separation
            worst = max(worst, ratio)
        total += worst
    return total / len(clusters)


def calinski_harabasz(points, labels):
    """Calinski-Harabasz index (variance ratio); higher is better.

    Returns 0.0 when undefined (k < 2 or k >= n); inf if within-cluster
    dispersion is zero but between-cluster dispersion is not.
    """
    clusters = _clusters_of(points, labels)
    n, k = len(points), len(clusters)
    if k < 2 or k >= n:
        return 0.0
    overall = [sum(p[j] for p in points) / n for j in range(len(points[0]))]
    between = within = 0.0
    for members in clusters.values():
        centroid = [sum(p[j] for p in members) / len(members)
                    for j in range(len(points[0]))]
        between += len(members) * _sq_distance(centroid, overall)
        within += sum(_sq_distance(p, centroid) for p in members)
    if within == 0:
        return float("inf") if between > 0 else 0.0
    return (between / (k - 1)) / (within / (n - k))


def _cluster_label(avg_recency, avg_frequency, avg_monetary, overall):
    """Deterministic interpretation label from a cluster profile compared
    with the overall (all clustered customers) averages."""
    high_value = avg_monetary >= overall["monetary_usd"]
    frequent = avg_frequency >= overall["frequency"]
    recent = avg_recency <= overall["recency_days"]
    if avg_recency > 365 or (avg_recency > 2 * overall["recency_days"]
                             and not high_value):
        return "Dormant-leaning / low-activity"
    if high_value and frequent and recent:
        return "High-value frequent recent"
    if high_value and recent:
        return "High-value recent"
    if frequent and recent:
        return "Frequent recent, moderate value"
    if not high_value and not frequent and not recent:
        return "Low-activity / infrequent"
    return "Moderate / developing"


def evaluate_clustering(customers_with_orders, today=None,
                        k_values=CLUSTERING_K_VALUES, seed=CLUSTERING_SEED):
    """Evaluate k and cluster customers who have orders.

    customers_with_orders: list of dicts with keys "company", "orders" and
    optionally "customer_id" and "score_class". Returns a dict with:
    metrics (one row per evaluated k), chosen_k, rationale, profiles,
    assignments (1-based cluster numbers, ordered by descending average
    monetary value), overall RFM means and transform stats. If fewer than
    3 customers have orders, chosen_k is None and no clustering is done.
    """
    entries = []
    for item in customers_with_orders:
        features = rfm_features(item["orders"], today=today)
        if features is not None:
            entries.append({**item, "rfm": features})
    n = len(entries)
    result = {"n_clustered": n, "metrics": [], "chosen_k": None,
              "rationale": "", "profiles": [], "assignments": [],
              "overall": None, "transform_stats": []}
    if n < 3:
        result["rationale"] = (f"Only {n} customer(s) have orders; at least 3 "
                               "are needed to evaluate k >= 2, so no "
                               "clustering was performed.")
        return result

    points, stats = transform_rfm([e["rfm"] for e in entries])
    result["transform_stats"] = stats
    overall = {key: sum(e["rfm"][key] for e in entries) / n
               for key in ("recency_days", "frequency", "monetary_usd")}
    result["overall"] = overall

    runs = {}
    distances = _pairwise_distances(points)  # shared by all silhouette scores
    for k in k_values:
        if not 2 <= k < n:  # cap: k must be smaller than n
            continue
        run = kmeans(points, k, seed=seed)
        runs[k] = run
        result["metrics"].append({
            "k": k,
            "silhouette": silhouette_score(points, run["labels"], distances),
            "davies_bouldin": davies_bouldin(points, run["labels"]),
            "calinski_harabasz": calinski_harabasz(points, run["labels"]),
            "inertia": run["inertia"],
        })
    if not result["metrics"]:
        result["rationale"] = "No valid k (need 2 <= k < n); no clustering performed."
        return result

    # Selection rule documented at the top of this section.
    ranked = sorted(result["metrics"],
                    key=lambda m: (-m["silhouette"], m["davies_bouldin"],
                                   -m["calinski_harabasz"], m["k"]))
    best = ranked[0]
    chosen, rationale = best["k"], (
        f"k={best['k']} has the highest silhouette score "
        f"({best['silhouette']:.3f}) among k={result['metrics'][0]['k']}.."
        f"{result['metrics'][-1]['k']}.")
    by_k = {m["k"]: m for m in result["metrics"]}
    if best["k"] == 2 and 3 in by_k and \
            by_k[3]["silhouette"] >= best["silhouette"] - 0.05:
        chosen = 3
        rationale = (
            f"k=2 has the highest silhouette score ({best['silhouette']:.3f}), "
            f"but k=3 is within 0.05 of it ({by_k[3]['silhouette']:.3f}), so "
            "k=3 is chosen under the documented rule: three behavioural "
            "segments are more interpretable and actionable for customer "
            "management than a binary split, at negligible cost in cohesion.")
    result["chosen_k"] = chosen
    result["rationale"] = rationale
    for metric in result["metrics"]:
        metric["chosen"] = metric["k"] == chosen

    # Profiles in original units; renumber clusters by descending average
    # monetary value so Cluster 1 is always the highest-value segment.
    labels = runs[chosen]["labels"]
    groups = {}
    for entry, label in zip(entries, labels):
        groups.setdefault(label, []).append(entry)
    profiles = []
    for label, members in groups.items():
        size = len(members)
        profiles.append({
            "raw_label": label, "size": size,
            "avg_recency_days": sum(m["rfm"]["recency_days"] for m in members) / size,
            "avg_frequency": sum(m["rfm"]["frequency"] for m in members) / size,
            "avg_monetary_usd": sum(m["rfm"]["monetary_usd"] for m in members) / size,
            "members": [m["company"] for m in members],
        })
    profiles.sort(key=lambda p: (-p["avg_monetary_usd"], -p["avg_frequency"],
                                 p["avg_recency_days"]))
    label_to_cluster = {}
    for index, profile in enumerate(profiles, start=1):
        profile["cluster"] = index
        profile["label"] = _cluster_label(
            profile["avg_recency_days"], profile["avg_frequency"],
            profile["avg_monetary_usd"], overall)
        label_to_cluster[profile.pop("raw_label")] = profile
    result["profiles"] = profiles

    for entry, label, point in zip(entries, labels, points):
        profile = label_to_cluster[label]
        result["assignments"].append({
            "customer_id": entry.get("customer_id"),
            "company": entry["company"],
            "cluster": profile["cluster"],
            "cluster_label": profile["label"],
            "score_class": entry.get("score_class"),
            "rfm": entry["rfm"],
            "point": point,
        })
    result["assignments"].sort(key=lambda a: (a["cluster"], a["company"]))
    return result


def cluster_customers(conn, today=None, seed=CLUSTERING_SEED):
    """Cluster all customers in the database who have at least one order.

    Returns the evaluate_clustering() dict plus "unclustered": customers
    without orders (excluded from clustering, listed separately). Orders
    are bulk-loaded once and grouped by customer (no per-customer query).
    """
    customers = conn.execute(
        "SELECT c.*, cl.customer_class FROM customers c "
        "LEFT JOIN classifications cl ON cl.customer_id=c.id "
        "ORDER BY c.company").fetchall()
    orders_by_customer = {}
    for order in conn.execute("SELECT * FROM orders ORDER BY customer_id"):
        orders_by_customer.setdefault(order["customer_id"], []).append(order)
    with_orders, unclustered = [], []
    for customer in customers:
        orders = orders_by_customer.get(customer["id"], [])
        entry = {"customer_id": customer["id"], "company": customer["company"],
                 "score_class": customer["customer_class"], "orders": orders}
        if orders:
            with_orders.append(entry)
        else:
            unclustered.append({"customer_id": customer["id"],
                                "company": customer["company"],
                                "score_class": customer["customer_class"]})
    result = evaluate_clustering(with_orders, today=today, seed=seed)
    result["unclustered"] = unclustered
    return result


def country_distribution(conn, limit=10):
    """Top countries by customer count, with order count and order value.

    Returns a list of dicts {country, customers, orders, value_usd}
    sorted by customers descending (then value), at most `limit` rows
    (limit=None for all). Value uses the documented approximate FX rates.
    """
    stats = {}
    for row in conn.execute(
            "SELECT country, COUNT(*) c FROM customers GROUP BY country"):
        stats[row["country"] or "(not set)"] = {
            "country": row["country"] or "(not set)",
            "customers": row["c"], "orders": 0, "value_usd": 0.0}
    for row in conn.execute(
            "SELECT c.country AS country, o.currency AS currency, "
            "COUNT(*) n, SUM(o.amount) total FROM orders o "
            "JOIN customers c ON c.id=o.customer_id "
            "GROUP BY c.country, o.currency"):
        entry = stats.setdefault(row["country"] or "(not set)", {
            "country": row["country"] or "(not set)",
            "customers": 0, "orders": 0, "value_usd": 0.0})
        entry["orders"] += row["n"]
        entry["value_usd"] += float(row["total"] or 0) * FX_TO_USD.get(
            str(row["currency"]).upper(), 1.0)
    ranked = sorted(stats.values(),
                    key=lambda e: (-e["customers"], -e["value_usd"], e["country"]))
    return ranked if limit is None else ranked[:limit]


def hs_chapter_distribution(conn, limit=10):
    """Orders and approx. USD value grouped by two-digit HS chapter.

    Returns [{chapter, orders, value_usd}] sorted by order count. Orders
    without an HS code are grouped under chapter '' (shown as 'No HS code').
    """
    stats = {}
    for row in conn.execute(
            "SELECT hs_code, currency, COUNT(*) n, SUM(amount) total "
            "FROM orders GROUP BY hs_code, currency"):
        chapter = hs_chapter(row["hs_code"])
        entry = stats.setdefault(chapter, {"chapter": chapter, "orders": 0,
                                           "value_usd": 0.0})
        entry["orders"] += row["n"]
        entry["value_usd"] += float(row["total"] or 0) * FX_TO_USD.get(
            str(row["currency"]).upper(), 1.0)
    ranked = sorted(stats.values(),
                    key=lambda e: (-e["orders"], -e["value_usd"], e["chapter"]))
    return ranked if limit is None else ranked[:limit]


def products_page(conn, chapter=""):
    """Body HTML for /products: product catalogue with HS codes, plus
    order counts/values from the database; optional HS-chapter filter."""
    order_stats = {}
    for row in conn.execute(
            "SELECT product, currency, COUNT(*) n, SUM(amount) total "
            "FROM orders GROUP BY product, currency"):
        entry = order_stats.setdefault(row["product"],
                                       {"orders": 0, "value_usd": 0.0})
        entry["orders"] += row["n"]
        entry["value_usd"] += float(row["total"] or 0) * FX_TO_USD.get(
            str(row["currency"]).upper(), 1.0)
    industry_of = {}
    for industry, _word, products, _weight in _DEMO_INDUSTRIES:
        for product in products:
            industry_of.setdefault(product, industry)
    catalogue = sorted(PRODUCT_HS.items(),
                       key=lambda item: (item[1][0], item[0]))
    if chapter:
        catalogue = [(name, hs) for name, hs in catalogue
                     if hs_chapter(hs[0]) == chapter]
    rows = ""
    for name, (code, description) in catalogue:
        stats = order_stats.get(name, {"orders": 0, "value_usd": 0.0})
        rows += (f"<tr><td><b>{esc(name)}</b></td>"
                 f"<td>{esc(industry_of.get(name, '-'))}</td>"
                 f"<td>{hs_badge(code, description)}</td>"
                 f"<td>{esc(description)}</td>"
                 f"<td class='num'>{stats['orders']}</td>"
                 f"<td class='num'>USD {stats['value_usd']:,.0f}</td></tr>")
    chapters = hs_chapter_distribution(conn, limit=None)
    chapter_rows = [(f"Chapter {c['chapter']}" if c["chapter"] else "No HS code",
                     c["orders"], f"{c['orders']} orders")
                    for c in chapters[:10]]
    chapter_links = " ".join(
        f"<a class='btn btn-secondary btn-small' href='/products?chapter={esc(c['chapter'])}'>"
        f"Ch. {esc(c['chapter'])}</a>" for c in chapters if c["chapter"])
    filter_note = (f"<p>Showing HS chapter <b>{esc(chapter)}</b> only. "
                   f"<a href='/products'>Show all products</a></p>"
                   if chapter else "")
    return f"""<h2>Products &amp; HS codes</h2>
    <p class="page-sub">Every catalogue product with its indicative Harmonized
    System (HS) classification. Verify the exact code against the destination
    tariff / a customs broker before a real declaration: classification
    depends on specification and national tariff lines.</p>
    <div class="grid-2">
    <div class="card"><h3>Orders by HS chapter (top 10)</h3>
    {bar_chart(chapter_rows, colour="#0e7c86")}</div>
    <div class="card"><h3>Filter by HS chapter</h3>
    <p class="muted">Chapters present in the current order data:</p>
    <p class="actions">{chapter_links}</p>{filter_note}
    <p class="muted">HS codes are stored on each order, shown on customer
    detail and dashboard order tables, and included in the orders CSV
    export/import (<code>hs_code</code>, <code>hs_description</code>).</p></div>
    </div>
    <div class="card"><h3>Product catalogue ({len(catalogue)} products)</h3>
    {table(['Product', 'Industry', 'HS code', 'HS description', 'Orders', 'Order value (approx. USD)'], rows, 'No products in this HS chapter.')}
    </div>"""


# ------------------------------------------------- CSV import (real data)
ORDER_CSV_FIELDS = ["company", "direction", "product", "hs_code",
                    "hs_description", "amount", "currency",
                    "order_date", "payment_status", "notes"]

def _norm_header(name):
    return str(name or "").strip().lower().replace(" ", "_")

def import_customers_csv(conn, csv_text):
    """Import customers; returns (imported, errors list). Validates each row."""
    reader = csv.DictReader(io.StringIO(csv_text or ""))
    if not reader.fieldnames:
        return 0, ["CSV is empty or has no header row."]
    fields = {_norm_header(f): f for f in reader.fieldnames if f}
    if "company" not in fields:
        return 0, ["Header row must contain a 'company' column. "
                   f"Found: {', '.join(reader.fieldnames)}"]
    existing = {r["company"].strip().lower() for r in
                conn.execute("SELECT company FROM customers")}
    imported, errors = 0, []
    for lineno, raw in enumerate(reader, start=2):
        row = {k: (raw.get(fields[k]) or "").strip() for k in fields}
        company = row.get("company", "")
        if not company:
            errors.append(f"Row {lineno}: skipped, company is empty."); continue
        if company.lower() in existing:
            errors.append(f"Row {lineno}: skipped, customer '{company}' already exists."); continue
        if row.get("customer_type") and row["customer_type"] not in CUSTOMER_TYPES:
            errors.append(f"Row {lineno}: customer_type '{row['customer_type']}' must be one of {CUSTOMER_TYPES}."); continue
        if row.get("status") and row["status"] not in STATUSES:
            errors.append(f"Row {lineno}: status '{row['status']}' must be one of {STATUSES}."); continue
        if row.get("email") and "@" not in row["email"]:
            errors.append(f"Row {lineno}: email '{row['email']}' does not look valid."); continue
        if row.get("next_follow_up"):
            try: date.fromisoformat(row["next_follow_up"][:10])
            except ValueError:
                errors.append(f"Row {lineno}: next_follow_up must be YYYY-MM-DD."); continue
        values = [row.get(f, "") or ("Importer" if f == "customer_type" else
                                      "Active" if f == "status" else "")
                  for f in CUSTOMER_FIELDS]
        conn.execute(f"INSERT INTO customers({','.join(CUSTOMER_FIELDS)}) "
                     f"VALUES({','.join('?'*len(CUSTOMER_FIELDS))})", values)
        existing.add(company.lower()); imported += 1
    conn.commit(); recalculate_all(conn)
    return imported, errors

def import_orders_csv(conn, csv_text):
    """Import orders/transactions; company must match an existing customer."""
    reader = csv.DictReader(io.StringIO(csv_text or ""))
    if not reader.fieldnames:
        return 0, ["CSV is empty or has no header row."]
    fields = {_norm_header(f): f for f in reader.fieldnames if f}
    required = ["company", "product", "amount", "order_date"]
    missing = [c for c in required if c not in fields]
    if missing:
        return 0, [f"Header row is missing required column(s): {', '.join(missing)}. "
                   f"Expected columns: {', '.join(ORDER_CSV_FIELDS)}"]
    by_company = {r["company"].strip().lower(): r["id"] for r in
                  conn.execute("SELECT id, company FROM customers")}
    imported, errors = 0, []
    for lineno, raw in enumerate(reader, start=2):
        row = {k: (raw.get(fields[k]) or "").strip() for k in fields}
        company = row.get("company", "")
        cid = by_company.get(company.lower())
        if not cid:
            errors.append(f"Row {lineno}: customer '{company}' not found — import customers first, spelling must match."); continue
        if not row.get("product"):
            errors.append(f"Row {lineno}: product is empty."); continue
        try:
            amount = float(str(row.get("amount", "")).replace(",", ""))
            if amount <= 0: raise ValueError
        except ValueError:
            errors.append(f"Row {lineno}: amount '{row.get('amount')}' must be a number greater than 0."); continue
        try:
            odate = date.fromisoformat(row["order_date"][:10])
        except (ValueError, KeyError):
            errors.append(f"Row {lineno}: order_date '{row.get('order_date')}' must be YYYY-MM-DD."); continue
        direction = row.get("direction") or "Export"
        if direction not in DIRECTIONS:
            errors.append(f"Row {lineno}: direction '{direction}' must be Import or Export."); continue
        payment = row.get("payment_status") or "Pending"
        if payment not in PAYMENT_STATUSES:
            errors.append(f"Row {lineno}: payment_status '{payment}' must be one of {PAYMENT_STATUSES}."); continue
        currency = (row.get("currency") or "USD").upper()
        if currency not in FX_TO_USD:
            errors.append(f"Row {lineno}: currency '{currency}' not supported; use one of {list(FX_TO_USD)}."); continue
        # HS columns are optional (backward compatible with older CSVs):
        # when absent/blank they are filled from the product catalogue.
        hs_code = (row.get("hs_code") or "").strip()
        hs_description = (row.get("hs_description") or "").strip()
        if hs_code:
            digits = hs_code.replace(".", "")
            if not digits.isdigit() or len(digits) not in (4, 6, 8, 10):
                errors.append(f"Row {lineno}: hs_code '{hs_code}' must be a 4- or 6-digit HS code (e.g. 3920 or 3920.20)."); continue
        else:
            hs_code, catalogue_description = hs_for_product(row["product"])
            hs_description = hs_description or catalogue_description
        conn.execute("INSERT INTO orders(customer_id,direction,product,amount,currency,order_date,payment_status,notes,hs_code,hs_description)"
                     " VALUES(?,?,?,?,?,?,?,?,?,?)",
                     (cid, direction, row["product"], amount, currency,
                      odate.isoformat(), payment, row.get("notes", ""),
                      hs_code, hs_description))
        imported += 1
    conn.commit(); recalculate_all(conn)
    return imported, errors

def clear_all_data(conn):
    """Delete all customers/orders/classifications (keep login user). Start empty."""
    conn.execute("DELETE FROM classifications")
    conn.execute("DELETE FROM orders")
    cur = conn.execute("DELETE FROM customers")
    conn.commit()
    return cur.rowcount

# ------------------------------------------------------------------- helpers
def esc(v):
    return html.escape("" if v is None else str(v), quote=True)


def options(values, current):
    return "".join(f'<option {"selected" if v == current else ""}>{esc(v)}</option>' for v in values)


CLASS_BADGE = {"Strategic/VIP": "badge-vip", "Growth": "badge-growth",
               "Regular": "badge-regular", "At-risk/Dormant": "badge-risk"}
PAYMENT_BADGE = {"Paid": "badge-growth", "Partial": "badge-regular",
                 "Pending": "badge-neutral", "Overdue": "badge-risk"}
STATUS_BADGE = {"Active": "badge-growth", "Lead": "badge-regular",
                "Inactive": "badge-neutral", "Blocked": "badge-risk"}


def class_badge(klass):
    return (f"<span class='badge {CLASS_BADGE.get(klass, 'badge-neutral')}'>"
            f"{esc(klass or '-')}</span>")


def payment_badge(status):
    return (f"<span class='badge {PAYMENT_BADGE.get(status, 'badge-neutral')}'>"
            f"{esc(status or '-')}</span>")


def status_badge(status):
    return (f"<span class='badge {STATUS_BADGE.get(status, 'badge-neutral')}'>"
            f"{esc(status or '-')}</span>")


def hs_badge(hs_code, hs_description=""):
    """HS code chip; title carries the HS description when known."""
    if not hs_code:
        return "<span class='muted'>-</span>"
    title = f" title='{esc(hs_description)}'" if hs_description else ""
    return f"<span class='badge badge-hs'{title}>HS {esc(hs_code)}</span>"


def score_bar(score):
    if score is None:
        return "<span class='muted'>-</span>"
    pct = max(0.0, min(100.0, float(score)))
    return (f"<span class='score'><span class='score-num'>{float(score):.1f}</span>"
            f"<span class='score-track'><span class='score-fill' "
            f"style='width:{pct:.0f}%'></span></span></span>")


def bar_chart(rows, colour="#1473b8"):
    """Pure-CSS horizontal bar chart.

    rows: list of (label, value, display_text) or (label, value,
    display_text, colour). No JavaScript or external library is used.
    """
    if not rows:
        return empty_state("No data to chart yet.")
    maximum = max((float(r[1]) for r in rows), default=0) or 1
    parts = []
    for row in rows:
        label, value, display = row[0], float(row[1]), row[2]
        bar_colour = row[3] if len(row) > 3 else colour
        width = max(1.5, 100.0 * value / maximum) if value else 0
        parts.append(
            f"<div class='bar-row'><span class='bar-label'>{esc(label)}</span>"
            f"<span class='bar-track'><span class='bar-fill' "
            f"style='width:{width:.1f}%;background:{bar_colour}'></span></span>"
            f"<span class='bar-value'>{esc(display)}</span></div>")
    return f"<div class='bars'>{''.join(parts)}</div>"


def empty_state(message):
    return f"<div class='empty'>{esc(message)}</div>"


def table(headers, rows_html, empty_message="No records found."):
    """Responsive table wrapper with a friendly empty state."""
    if not rows_html:
        return empty_state(empty_message)
    head = "".join(f"<th>{esc(h)}</th>" for h in headers)
    return (f"<div class='table-wrap'><table><thead><tr>{head}</tr></thead>"
            f"<tbody>{rows_html}</tbody></table></div>")


_CSS = """
:root{--navy:#0e2c47;--navy2:#123c5f;--accent:#1473b8;--accent2:#0e7c86;
--ink:#17242f;--muted:#5d6f7f;--line:#e1e9f0;--bg:#eef3f7;--card:#fff;
--vip:#6d4fc2;--growth:#178a50;--regular:#1473b8;--risk:#c0392b}
*{box-sizing:border-box}
body{font-family:system-ui,-apple-system,'Segoe UI',Roboto,Arial,sans-serif;
margin:0;background:var(--bg);color:var(--ink);font-size:15px;line-height:1.5}
a{color:var(--accent);text-decoration:none}a:hover{text-decoration:underline}
h2{font-size:26px;margin:0 0 6px;letter-spacing:-.02em}
h3{font-size:17px;margin:0 0 10px}
p{margin:8px 0}.muted{color:var(--muted)}.err{color:var(--risk);font-weight:600}
code{background:#eef3f7;padding:1px 6px;border-radius:5px;font-size:13px}
/* app shell: sidebar + topbar */
.shell{display:flex;min-height:100vh}
.sidebar{width:238px;flex:0 0 238px;background:linear-gradient(180deg,var(--navy),var(--navy2));
color:#dcebf7;padding:22px 16px;display:flex;flex-direction:column;gap:4px;
position:sticky;top:0;height:100vh}
.brand{font-size:18px;font-weight:800;color:#fff;line-height:1.3;margin-bottom:2px}
.brand-sub{font-size:12.5px;color:#9fc0da;margin-bottom:20px}
.side-link{display:block;color:#dcebf7;padding:9px 12px;border-radius:8px;
font-weight:600;font-size:14.5px}
.side-link:hover{background:#ffffff1c;text-decoration:none}
.side-link.active{background:#fff;color:var(--navy)}
.side-foot{margin-top:auto;font-size:12.5px;color:#9fc0da;border-top:1px solid #ffffff2a;padding-top:14px}
.side-foot a{color:#fff;font-weight:600}
.recalc button{width:100%;text-align:left;background:#ffffff1c;color:#dcebf7;
border:0;padding:9px 12px;border-radius:8px;font-weight:600;cursor:pointer;font-size:14.5px}
.recalc button:hover{background:#ffffff30}
.content{flex:1;min-width:0}
.topbar{background:#fff;border-bottom:1px solid var(--line);padding:14px 30px;
display:flex;justify-content:space-between;align-items:center;gap:16px}
.topbar .title{font-weight:700;color:var(--navy)}
.topbar .user{color:var(--muted);font-size:13.5px;white-space:nowrap}
main{max-width:1180px;margin:0 auto;padding:28px 30px 48px}
.page-sub{color:var(--muted);margin:0 0 20px}
/* cards, KPI, grid */
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;
padding:20px 22px;margin:16px 0;box-shadow:0 1px 3px #0e2c4712}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:16px;margin:16px 0}
.grid-2{display:grid;grid-template-columns:repeat(auto-fit,minmax(330px,1fr));gap:16px}
.grid-2 .card{margin:0}
.kpi{background:var(--card);border:1px solid var(--line);border-top:4px solid var(--accent);
border-radius:14px;padding:16px 18px;box-shadow:0 1px 3px #0e2c4712}
.kpi .label{color:var(--muted);font-size:12.5px;font-weight:700;
text-transform:uppercase;letter-spacing:.06em}
.kpi .big{font-size:34px;font-weight:800;color:var(--navy);line-height:1.15}
.kpi .sub{color:var(--muted);font-size:13px}
.kpi-vip{border-top-color:var(--vip)}.kpi-growth{border-top-color:var(--growth)}
.kpi-regular{border-top-color:var(--regular)}.kpi-risk{border-top-color:var(--risk)}
/* tables */
.table-wrap{overflow-x:auto;border:1px solid var(--line);border-radius:12px;background:#fff}
table{width:100%;border-collapse:collapse;background:#fff;font-size:14px}
th{background:#f2f7fb;color:var(--navy);text-align:left;padding:10px 12px;
font-size:12.5px;text-transform:uppercase;letter-spacing:.04em;white-space:nowrap}
td{padding:10px 12px;border-top:1px solid var(--line);vertical-align:top}
tbody tr:hover{background:#f7fbfe}
td.num,th.num{text-align:right}
.empty{border:1.5px dashed #c4d4e2;border-radius:12px;padding:26px;text-align:center;
color:var(--muted);background:#f8fbfd}
/* badges, score, bars */
.badge{display:inline-block;border-radius:999px;padding:2px 10px;font-weight:700;
font-size:12.5px;white-space:nowrap;background:#e8f1f8;color:var(--navy2)}
.badge-vip{background:#ece5fb;color:#4b3296}.badge-growth{background:#e2f4e9;color:#0f6b3c}
.badge-regular{background:#e3eff9;color:#0f5b96}.badge-risk{background:#fbe7e4;color:#9c2b1e}
.badge-neutral{background:#edf1f4;color:#52626f}
.badge-hs{background:#e6f4f4;color:#0b5f66;font-variant-numeric:tabular-nums}
.badge-cluster{background:#fff1d6;color:#8a5a00}
.score{display:inline-flex;align-items:center;gap:8px}
.score-num{font-weight:800;color:var(--navy);min-width:38px}
.score-track{display:inline-block;width:74px;height:8px;background:#e3ecf3;border-radius:99px;overflow:hidden}
.score-fill{display:block;height:100%;background:linear-gradient(90deg,var(--accent2),var(--accent));border-radius:99px}
.bars{display:flex;flex-direction:column;gap:9px;margin-top:6px}
.bar-row{display:grid;grid-template-columns:170px 1fr 92px;align-items:center;gap:12px;font-size:14px}
.bar-label{font-weight:600;color:var(--navy);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.bar-track{background:#e7eff5;border-radius:99px;height:16px;overflow:hidden}
.bar-fill{display:block;height:100%;border-radius:99px}
.bar-value{text-align:right;color:var(--muted);font-variant-numeric:tabular-nums;white-space:nowrap}
/* forms and buttons */
label{font-weight:650;display:block;margin-top:10px;font-size:14px}
input,select,textarea{padding:9px 11px;margin:5px 0 4px;width:100%;
border:1px solid #c9d8e4;border-radius:9px;font:inherit;background:#fff}
input:focus,select:focus,textarea:focus{outline:2px solid #1473b855;border-color:var(--accent)}
.form-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:0 20px}
button,.btn{background:var(--accent);color:#fff;border:0;padding:10px 18px;
border-radius:9px;cursor:pointer;text-decoration:none;display:inline-block;
font-weight:700;font-size:14.5px;margin-top:14px}
button:hover,.btn:hover{background:#0f5f97;text-decoration:none}
.btn-secondary{background:#e8f1f8;color:var(--navy2)}.btn-secondary:hover{background:#d7e7f3}
.btn-danger{background:var(--risk)}.btn-danger:hover{background:#a93226}
.btn-small{padding:5px 12px;font-size:13px;margin-top:0}
.actions{display:flex;gap:10px;flex-wrap:wrap;align-items:center}
.actions form{display:inline}.actions button{margin-top:0}
.pager{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin:14px 0;color:var(--muted)}
.pager .btn{margin-top:0;padding:7px 14px}
/* login */
.login-shell{min-height:100vh;display:flex;align-items:center;justify-content:center;
background:linear-gradient(135deg,var(--navy) 0%,var(--navy2) 55%,var(--accent2) 130%);padding:24px}
.login-card{background:#fff;border-radius:18px;padding:38px 40px;width:100%;max-width:430px;
box-shadow:0 24px 60px #0006}
.login-card h1{font-size:24px;margin:0 0 6px;color:var(--navy);letter-spacing:-.02em}
.login-card button{width:100%;padding:12px}
.login-demo{background:#f2f7fb;border-radius:10px;padding:10px 14px;margin-top:18px;
color:var(--muted);font-size:13.5px;text-align:center}
@media(max-width:860px){.shell{flex-direction:column}
.sidebar{width:auto;flex:none;height:auto;position:static}
main{padding:20px 16px 40px}.topbar{padding:12px 16px}
.bar-row{grid-template-columns:110px 1fr 76px}}
"""

_NAV = [("dashboard", "/", "Dashboard"), ("customers", "/customers", "Customers"),
        ("products", "/products", "Products / HS codes"),
        ("clustering", "/clustering", "Clustering (K-means)"),
        ("new", "/customers/new", "+ New customer"),
        ("import", "/import", "Import CSV"),
        ("export", "/export.csv", "Export customers CSV"),
        ("export-orders", "/export-orders.csv", "Export orders CSV")]


def layout(title, body, user=None, active=""):
    head = f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc(title)} - Intelligent Customer System</title><style>{_CSS}</style></head>"""
    if not user:  # login page: centred card on a gradient, no sidebar
        return f"{head}<body><div class='login-shell'>{body}</div></body></html>"
    links = "".join(
        f"<a class='side-link{' active' if key == active else ''}' href='{href}'>{label}</a>"
        for key, href, label in _NAV)
    return f"""{head}<body><div class="shell">
<aside class="sidebar"><div class="brand">Intelligent Customer System</div>
<div class="brand-sub">Import / export classification &amp; management</div>
{links}
<form class="recalc" method="post" action="/recalculate">
<button type="submit">Recalculate classes</button></form>
<div class="side-foot">Signed in as <b>{esc(user)}</b><br>
Demo data is fictional.<br><a href="/logout">Logout</a></div></aside>
<div class="content"><div class="topbar">
<span class="title">{esc(title)}</span>
<span class="user">Extended RFM scoring + K-means segmentation</span></div>
<main>{body}</main></div></div></body></html>"""


def customer_form(c=None, action="/customers/new"):
    c = c or {f: "" for f in CUSTOMER_FIELDS}
    def val(f):
        return esc(c[f] if not isinstance(c, dict) else c.get(f, ""))
    return f"""<div class="card"><form method="post" action="{action}"><div class="form-grid">
<div><label>Company *</label><input name="company" required value="{val('company')}"></div>
<label>Contact name</label><input name="contact_name" value="{val('contact_name')}">
<label>Country / region</label><input name="country" value="{val('country')}">
<label>Email</label><input name="email" type="email" value="{val('email')}">
<label>Phone</label><input name="phone" value="{val('phone')}">
<label>Customer type</label><select name="customer_type">{options(CUSTOMER_TYPES, val('customer_type') or 'Importer')}</select>
<label>Industry</label><input name="industry" value="{val('industry')}">
<label>Products</label><input name="products" value="{val('products')}">
<label>Status</label><select name="status">{options(STATUSES, val('status') or 'Active')}</select>
<label>Risk flags (e.g. slow payment, dispute)</label><input name="risk_flags" value="{val('risk_flags')}">
<label>Next follow-up date</label><input name="next_follow_up" type="date" value="{val('next_follow_up')}">
<div><label>Notes</label><textarea name="notes" rows="3">{val('notes')}</textarea></div>
</div><button>Save customer</button></form></div>"""


def order_form(customer_id, o=None, action=None):
    o = o or {}
    def val(f, default=""):
        try:
            return esc(o[f])
        except Exception:
            return esc(o.get(f, default)) if isinstance(o, dict) else default
    action = action or f"/customers/{customer_id}/orders/new"
    return f"""<div class="card"><h3>{'Edit' if o else 'Add'} import/export order</h3>
<form method="post" action="{action}">
<label>Direction</label><select name="direction">{options(DIRECTIONS, val('direction', 'Export'))}</select>
<label>Product *</label><input name="product" required value="{val('product')}">
<label>Amount *</label><input name="amount" type="number" step="0.01" min="0" required value="{val('amount')}">
<label>Currency</label><select name="currency">{options(list(FX_TO_USD), val('currency', 'USD'))}</select>
<label>Order date *</label><input name="order_date" type="date" required value="{val('order_date', date.today().isoformat())}">
<label>Payment status</label><select name="payment_status">{options(PAYMENT_STATUSES, val('payment_status', 'Pending'))}</select>
<label>Notes</label><input name="notes" value="{val('notes')}">
<label>HS code (optional, auto-filled for catalogue products)</label><input name="hs_code" placeholder="e.g. 3920.20" value="{val('hs_code')}">
<label>HS description (optional)</label><input name="hs_description" value="{val('hs_description')}">
<button>Save order</button></form></div>"""


def clustering_page(conn):
    """Body HTML for /clustering: method, k evaluation, profiles, assignments."""
    result = cluster_customers(conn)
    method = f"""<div class="card"><h3>Method</h3>
    <p>Each customer <b>with at least one order</b> ({result['n_clustered']} customers)
    is represented by RFM behaviour: <b>Recency</b> (days since last order),
    <b>Frequency</b> (number of orders) and <b>Monetary</b> (total order value in USD).
    All three features are <code>log1p</code>-transformed (they are right-skewed, so
    this stops a few very large or very old values dominating the distance) and then
    z-score standardised (population standard deviation), giving each feature equal weight.</p>
    <p>Clustering is <b>K-means with k-means++ seeding</b> (Lloyd's algorithm), implemented
    in pure Python standard library with a fixed seed ({CLUSTERING_SEED}) and
    {CLUSTERING_RESTARTS} restarts, keeping the lowest-inertia run. This is the same
    algorithm family as scikit-learn's <code>KMeans(init="k-means++")</code>; implementing
    it directly avoids any pip-install dependency risk when running in VS Code.
    Results are fully reproducible: the same data always gives the same clusters.</p>
    <p><b>Score class vs. cluster:</b> the weighted score class
    (Strategic/VIP, Growth, Regular, At-risk/Dormant) is a <i>management-priority</i>
    judgement that also uses payment reliability, growth and risk penalties.
    A cluster is purely <i>behavioural similarity</i> in RFM space: customers in the
    same cluster buy in a similar pattern, whatever their payment behaviour.
    The two views complement each other; disagreement between them is informative,
    not an error.</p></div>"""
    if result["chosen_k"] is None:
        unclustered = "".join(f"<li>{esc(u['company'])}</li>" for u in result["unclustered"])
        return (f"<h2>Customer clustering (K-means on RFM)</h2>{method}"
                f"<div class='card'><p>{esc(result['rationale'])}</p>"
                f"<p>Customers without orders (unclustered):</p><ul>{unclustered}</ul></div>")

    metric_rows = "".join(
        f"<tr{' style=\"background:#e3eff9;font-weight:700\"' if m['chosen'] else ''}>"
        f"<td>{m['k']}{' (chosen)' if m['chosen'] else ''}</td>"
        f"<td>{m['silhouette']:.3f}</td><td>{m['davies_bouldin']:.3f}</td>"
        f"<td>{m['calinski_harabasz']:.1f}</td><td>{m['inertia']:.3f}</td></tr>"
        for m in result["metrics"])
    profile_rows = "".join(
        f"<tr><td><b>Cluster {p['cluster']}</b></td><td>{esc(p['label'])}</td>"
        f"<td>{p['size']}</td><td>{p['avg_recency_days']:.1f}</td>"
        f"<td>{p['avg_frequency']:.2f}</td><td>USD {p['avg_monetary_usd']:,.0f}</td>"
        f"<td>{'<br>'.join(esc(m) for m in p['members'][:12])}"
        f"{'<br><span class=muted>... and ' + str(len(p['members']) - 12) + ' more (see assignments below)</span>' if len(p['members']) > 12 else ''}</td></tr>"
        for p in result["profiles"])
    assignment_rows = "".join(
        f"<tr><td><a href='/customers/{a['customer_id']}'>{esc(a['company'])}</a></td>"
        f"<td>{a['rfm']['recency_days']}</td><td>{a['rfm']['frequency']}</td>"
        f"<td>USD {a['rfm']['monetary_usd']:,.0f}</td>"
        f"<td><span class='badge badge-cluster'>Cluster {a['cluster']}</span></td>"
        f"<td>{esc(a['cluster_label'])}</td>"
        f"<td>{class_badge(a['score_class'])}</td></tr>"
        for a in result["assignments"])
    if result["unclustered"]:
        unclustered_rows = "".join(
            f"<tr><td><a href='/customers/{u['customer_id']}'>{esc(u['company'])}</a></td>"
            f"<td>{class_badge(u['score_class'])}</td></tr>"
            for u in result["unclustered"])
        unclustered_html = f"""<div class="card"><h3>Unclustered (no orders yet)</h3>
        <p class="muted">These customers have no order history, so they have no RFM
        behaviour to cluster. They still receive a score class and follow-up action.</p>
        {table(['Company','Score class'], unclustered_rows)}</div>"""
    else:
        unclustered_html = ""
    overall = result["overall"]
    cluster_colours = ["#6d4fc2", "#1473b8", "#0e7c86", "#e08a00", "#c0392b"]
    cluster_chart = bar_chart(
        [(f"Cluster {p['cluster']}", p["size"],
          f"{p['size']} customers",
          cluster_colours[(p["cluster"] - 1) % len(cluster_colours)])
         for p in result["profiles"]])
    return f"""<h2>Customer clustering (K-means on RFM)</h2>
    <p class="page-sub">Behavioural segmentation of {result['n_clustered']} customers
    with orders into {result['chosen_k']} clusters; {len(result['unclustered'])}
    customer(s) without orders are unclustered.</p>{method}
    <div class="card"><h3>Choosing k</h3>
    <p>Silhouette: higher is better. Davies-Bouldin: lower is better.
    Calinski-Harabasz: higher is better. Inertia: within-cluster sum of squared
    distances (always falls as k grows, so it is not used alone to choose k).</p>
    {table(['k','Silhouette','Davies-Bouldin','Calinski-Harabasz','Inertia'], metric_rows)}
    <p><b>Chosen k = {result['chosen_k']}.</b> {esc(result['rationale'])}</p></div>
    <div class="card"><h3>Cluster profiles (original units)</h3>
    <p class="muted">Overall averages across clustered customers: recency
    {overall['recency_days']:.1f} days, frequency {overall['frequency']:.2f} orders,
    monetary USD {overall['monetary_usd']:,.0f}. Clusters are numbered by descending
    average monetary value; labels compare each profile with these overall averages.</p>
    <h3>Cluster sizes</h3>{cluster_chart}
    {table(['Cluster','Interpretation','Size','Avg recency (days)','Avg frequency','Avg monetary','Member companies'], profile_rows)}</div>
    <div class="card"><h3>Customer assignments: cluster vs. score class</h3>
    {table(['Company','Recency (days)','Frequency','Monetary','Cluster','Cluster interpretation','Score class'], assignment_rows)}</div>{unclustered_html}"""


CUSTOMERS_PER_PAGE = 25


def pagination_info(total_items, page, per_page=CUSTOMERS_PER_PAGE):
    """Clamp `page` and describe one page of a list.

    Returns dict with page, per_page, total_items, total_pages, offset,
    first and last (1-based positions shown; 0 when the list is empty).
    Invalid page values (non-numeric, < 1, beyond the end) are clamped.
    """
    total_items = max(0, int(total_items))
    per_page = max(1, int(per_page))
    total_pages = max(1, -(-total_items // per_page))
    try:
        page = int(page)
    except (TypeError, ValueError):
        page = 1
    page = min(max(1, page), total_pages)
    offset = (page - 1) * per_page
    return {"page": page, "per_page": per_page, "total_items": total_items,
            "total_pages": total_pages, "offset": offset,
            "first": offset + 1 if total_items else 0,
            "last": min(offset + per_page, total_items)}



def _order_hs(data):
    """HS code/description from a submitted order form, auto-filled from
    the product catalogue when the fields are left blank."""
    hs_code = (data.get("hs_code") or "").strip()
    hs_description = (data.get("hs_description") or "").strip()
    if not hs_code:
        hs_code, catalogue_description = hs_for_product(data.get("product", ""))
        hs_description = hs_description or catalogue_description
    return hs_code, hs_description

# --------------------------------------------------------------------- server
class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send_html(self, body, status=200, headers=None):
        data = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def redirect(self, path, headers=None):
        self.send_response(303)
        self.send_header("Location", path)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()

    def form(self):
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length).decode("utf-8", "replace")
        return {k: v[0] for k, v in parse_qs(raw).items()}

    def current_user(self):
        cookie = self.headers.get("Cookie", "")
        for part in cookie.split(";"):
            if part.strip().startswith("session="):
                return SESSIONS.get(part.strip()[8:])
        return None

    def require_login(self):
        if not self.current_user():
            self.redirect("/login")
            return False
        return True

    def do_GET(self):
        parsed = urlparse(self.path)
        path, qs = parsed.path, {k: v[0] for k, v in parse_qs(parsed.query).items()}
        conn = connect()
        try:
            if path == "/login":
                err = '<p class="err">Wrong username or password.</p>' if "error" in qs else ""
                demo_note = ("" if os.environ.get("ADMIN_PASSWORD") else
                             '<div class="login-demo">Demo account: '
                             '<b>admin</b> / <b>admin123</b></div>')
                return self.send_html(layout("Login", f"""<div class="login-card">
                <h1>Intelligent Customer System</h1>
                <p class="muted">Import / export customer classification
                &amp; management. Sign in to continue.</p>{err}
                <form method="post" action="/login"><label>Username</label>
                <input name="username" value="admin" required autocomplete="username">
                <label>Password</label>
                <input name="password" type="password" required autocomplete="current-password">
                <button>Login</button></form>{demo_note}</div>"""))
            if path == "/logout":
                return self.redirect("/login", {"Set-Cookie": "session=; Max-Age=0; Path=/"})
            if not self.require_login():
                return
            user = self.current_user()
            if path == "/":
                total = conn.execute("SELECT COUNT(*) c FROM customers").fetchone()["c"]
                orders = conn.execute("SELECT COUNT(*) c FROM orders").fetchone()["c"]
                dist = {r["customer_class"]: r["c"] for r in conn.execute(
                    "SELECT customer_class, COUNT(*) c FROM classifications GROUP BY customer_class")}
                total_value = sum(
                    float(r["total"] or 0) * FX_TO_USD.get(str(r["currency"]).upper(), 1.0)
                    for r in conn.execute(
                        "SELECT currency, SUM(amount) total FROM orders GROUP BY currency"))
                avg_score = conn.execute(
                    "SELECT AVG(score) a FROM classifications").fetchone()["a"] or 0.0
                recent = conn.execute(
                    "SELECT o.*, c.company FROM orders o JOIN customers c ON c.id=o.customer_id "
                    "ORDER BY o.order_date DESC, o.id DESC LIMIT 8").fetchall()
                follow = conn.execute(
                    "SELECT c.*, cl.customer_class, cl.score, cl.recommended_action FROM customers c "
                    "LEFT JOIN classifications cl ON cl.customer_id=c.id "
                    "WHERE c.next_follow_up != '' ORDER BY c.next_follow_up LIMIT 8").fetchall()
                class_colours = {"Strategic/VIP": "#6d4fc2", "Growth": "#178a50",
                                 "Regular": "#1473b8", "At-risk/Dormant": "#c0392b"}
                kpi_class = {"Strategic/VIP": "kpi-vip", "Growth": "kpi-growth",
                             "Regular": "kpi-regular", "At-risk/Dormant": "kpi-risk"}
                cards = "".join(
                    f'<div class="kpi {kpi_class[k]}"><div class="label">{esc(k)}</div>'
                    f'<div class="big">{dist.get(k, 0)}</div>'
                    f'<div class="sub">{(100.0 * dist.get(k, 0) / total if total else 0):.1f}% of customers</div></div>'
                    for k in CLASSES)
                class_chart = bar_chart(
                    [(k, dist.get(k, 0), f"{dist.get(k, 0)} customers", class_colours[k])
                     for k in CLASSES])
                countries = country_distribution(conn, limit=8)
                country_chart = bar_chart(
                    [(c["country"], c["customers"], f"{c['customers']} customers")
                     for c in countries])
                country_rows = "".join(
                    f"<tr><td><a href='/customers?{esc(urlencode({'country': c['country']}))}'>{esc(c['country'])}</a></td>"
                    f"<td class='num'>{c['customers']}</td><td class='num'>{c['orders']}</td>"
                    f"<td class='num'>USD {c['value_usd']:,.0f}</td></tr>" for c in countries)
                industries = conn.execute(
                    "SELECT industry, COUNT(*) c FROM customers "
                    "WHERE industry != '' GROUP BY industry ORDER BY c DESC").fetchall()
                industry_chart = bar_chart(
                    [(r["industry"], r["c"], f"{r['c']} customers", "#0e7c86")
                     for r in industries])
                hs_rows = [(f"Chapter {c['chapter']}" if c["chapter"] else "No HS code",
                            c["orders"], f"{c['orders']} orders", "#e08a00")
                           for c in hs_chapter_distribution(conn, limit=8)]
                rows = "".join(
                    f"<tr><td>{esc(r['order_date'])}</td>"
                    f"<td><a href='/customers/{r['customer_id']}'>{esc(r['company'])}</a></td>"
                    f"<td>{esc(r['direction'])}</td><td>{esc(r['product'])}</td>"
                    f"<td>{hs_badge(r['hs_code'], r['hs_description'])}</td>"
                    f"<td class='num'>{esc(r['currency'])} {r['amount']:,.0f}</td>"
                    f"<td>{payment_badge(r['payment_status'])}</td></tr>"
                    for r in recent)
                frows = "".join(
                    f"<tr><td>{esc(r['next_follow_up'])}</td><td><a href='/customers/{r['id']}'>"
                    f"{esc(r['company'])}</a></td><td>{class_badge(r['customer_class'])}</td>"
                    f"<td>{score_bar(r['score'])}</td>"
                    f"<td>{esc(r['recommended_action'] or '')}</td></tr>" for r in follow)
                return self.send_html(layout("Dashboard", f"""
                <h2>Dashboard</h2>
                <p class="page-sub">Customer health at a glance: score classes,
                markets, industries and HS chapters. Demo data is fictional.</p>
                <div class="grid">
                <div class="kpi"><div class="label">Customers</div><div class="big">{total}</div>
                <div class="sub">across {len(country_distribution(conn, limit=None))} countries</div></div>
                <div class="kpi"><div class="label">Orders</div><div class="big">{orders:,}</div>
                <div class="sub">import / export transactions</div></div>
                <div class="kpi"><div class="label">Order value</div>
                <div class="big">USD {total_value / 1e6:.1f}m</div>
                <div class="sub">approx., demo FX rates</div></div>
                <div class="kpi"><div class="label">Average score</div>
                <div class="big">{avg_score:.1f}</div>
                <div class="sub">extended RFM, 0-100</div></div>{cards}</div>
                <div class="grid-2">
                <div class="card"><h3>Customers by score class</h3>{class_chart}</div>
                <div class="card"><h3>Customers by country (top 8)</h3>{country_chart}</div>
                <div class="card"><h3>Customers by industry</h3>{industry_chart}</div>
                <div class="card"><h3>Orders by HS chapter (top 8)</h3>
                {bar_chart(hs_rows)}
                <p class="muted"><a href="/products">Product catalogue &amp; HS codes</a></p></div>
                </div>
                <div class="card"><h3>Recent orders</h3>
                {table(['Date','Customer','Direction','Product','HS code','Amount','Payment'], rows, 'No orders yet. Import orders or add one from a customer page.')}</div>
                <div class="card"><h3>Top countries (by customer count)</h3>
                <p class="muted">Order value converted at approximate demo FX rates.
                Click a country to filter the customer list.</p>
                {table(['Country','Customers','Orders','Order value (approx. USD)'], country_rows, 'No customers yet.')}</div>
                <div class="card"><h3>Upcoming follow-ups</h3>
                {table(['Date','Customer','Class','Score','Recommended action'], frows, 'No follow-ups scheduled.')}</div>""", user, active="dashboard"))
            if path == "/clustering":
                return self.send_html(layout("Clustering", clustering_page(conn), user,
                                             active="clustering"))
            if path == "/products":
                return self.send_html(layout(
                    "Products / HS codes",
                    products_page(conn, chapter=qs.get("chapter", "").strip()),
                    user, active="products"))
            if path == "/customers":
                q = qs.get("q", "").strip()
                where, params = [], []
                if q:
                    where.append("(c.company LIKE ? OR c.contact_name LIKE ? OR c.country LIKE ? OR c.products LIKE ?)")
                    params += [f"%{q}%"] * 4
                if qs.get("class"):
                    where.append("cl.customer_class=?"); params.append(qs["class"])
                if qs.get("type"):
                    where.append("c.customer_type=?"); params.append(qs["type"])
                if qs.get("country"):
                    where.append("c.country LIKE ?"); params.append(f"%{qs['country']}%")
                if qs.get("hs"):
                    where.append("EXISTS (SELECT 1 FROM orders o WHERE "
                                 "o.customer_id=c.id AND o.hs_code LIKE ?)")
                    params.append(f"{qs['hs'].strip()}%")
                sort = {"score": "cl.score DESC, c.company", "company": "c.company",
                        "country": "c.country, c.company"}.get(qs.get("sort"), "cl.score DESC, c.company")
                where_sql = "WHERE " + " AND ".join(where) if where else ""
                total_matching = conn.execute(
                    "SELECT COUNT(*) c FROM customers c "
                    "LEFT JOIN classifications cl ON cl.customer_id=c.id " + where_sql,
                    params).fetchone()["c"]
                page_info = pagination_info(total_matching, qs.get("page", 1))
                rows_data = conn.execute(
                    "SELECT c.*, cl.score, cl.customer_class FROM customers c "
                    "LEFT JOIN classifications cl ON cl.customer_id=c.id " + where_sql +
                    f" ORDER BY {sort} LIMIT ? OFFSET ?",
                    params + [page_info["per_page"], page_info["offset"]]).fetchall()
                rows = "".join(
                    f"<tr><td><a href='/customers/{r['id']}'><b>{esc(r['company'])}</b></a></td>"
                    f"<td>{esc(r['country'])}</td><td>{esc(r['customer_type'])}</td>"
                    f"<td>{esc(r['industry'])}</td><td>{esc(r['products'])}</td>"
                    f"<td>{status_badge(r['status'])}</td>"
                    f"<td>{score_bar(r['score'])}</td>"
                    f"<td>{class_badge(r['customer_class'])}</td></tr>" for r in rows_data)
                # Page links preserve the current search/filter/sort.
                link_params = {key: qs[key] for key in ("q", "class", "type", "country", "hs")
                               if qs.get(key)}
                link_params["sort"] = qs.get("sort", "score")
                def page_link(page, label):
                    query = urlencode({**link_params, "page": page})
                    return f"<a class='btn btn-secondary' href='/customers?{esc(query)}'>{label}</a>"
                nav_links = []
                if page_info["page"] > 1:
                    nav_links.append(page_link(1, "First"))
                    nav_links.append(page_link(page_info["page"] - 1, "Previous"))
                if page_info["page"] < page_info["total_pages"]:
                    nav_links.append(page_link(page_info["page"] + 1, "Next"))
                    nav_links.append(page_link(page_info["total_pages"], "Last"))
                pager = (f"<div class='pager'><span>Showing {page_info['first']}-{page_info['last']} of "
                         f"{page_info['total_items']} customer(s) &middot; "
                         f"Page {page_info['page']} of {page_info['total_pages']}</span>"
                         f"{' '.join(nav_links)}</div>")
                return self.send_html(layout("Customers", f"""<h2>Customers</h2>
                <p class="page-sub">Search, filter and sort the customer base.
                Scores and classes recalculate automatically after every change.</p>
                <div class="card"><form method="get"><div class="form-grid">
                <div><label>Search</label><input name="q" value="{esc(q)}" placeholder="company, contact, country, product"></div>
                <div><label>Class</label><select name="class"><option value="">All classes</option>{options(CLASSES, qs.get('class',''))}</select></div>
                <div><label>Type</label><select name="type"><option value="">All types</option>{options(CUSTOMER_TYPES, qs.get('type',''))}</select></div>
                <div><label>Country contains</label><input name="country" value="{esc(qs.get('country',''))}"></div>
                <div><label>HS code starts with</label><input name="hs" value="{esc(qs.get('hs',''))}" placeholder="e.g. 39 or 8477"></div>
                <div><label>Sort</label><select name="sort">{options(['score','company','country'], qs.get('sort','score'))}</select></div>
                </div><button>Search / filter</button>
                <a class="btn btn-secondary" href="/customers">Clear filters</a></form></div>
                {pager}
                {table(['Company','Country','Type','Industry','Products','Status','Score','Class'], rows, 'No customers match these filters. Try clearing the search.')}
                {pager}""", user, active="customers"))
            if path == "/customers/new":
                return self.send_html(layout("New customer", "<h2>New customer</h2><p class='page-sub'>Add a customer record; classification is calculated immediately.</p>" + customer_form(), user, active="new"))
            if path == "/import":
                sample = ",".join(CUSTOMER_FIELDS)
                osample = ",".join(ORDER_CSV_FIELDS)
                return self.send_html(layout("Import CSV", f"""<h2>Import your own data (CSV)</h2>
                <p class="page-sub">Bring authorised real data in three steps:
                clear the demo data if needed, import customers, then orders.</p>
                <div class="card"><p>Use this page with <b>real authorised data</b>: first import
                customers, then import orders/transactions. Classification and clustering
                recalculate automatically after each import. Sample templates are in the
                project folder: <code>sample_customers.csv</code> and <code>sample_orders.csv</code>.</p></div>
                <div class="card"><h3>1. Import customers</h3>
                <p>Header row required. Required column: <b>company</b>.
                Supported columns: <code>{esc(sample)}</code></p>
                <form method="post" action="/import"><label>Choose customers CSV file</label>
                <input type="file" accept=".csv" onchange="this.files[0].text().then(t=>document.getElementById('csv').value=t)">
                <label>Or paste CSV text</label><textarea id="csv" name="csv_text" rows="8" required></textarea>
                <button>Import customers</button></form></div>
                <div class="card"><h3>2. Import orders / transactions</h3>
                <p>Header row required. Required columns: <b>company, product, amount, order_date</b>
                (company must match an imported customer exactly). Optional
                <code>hs_code</code> / <code>hs_description</code> columns are
                stored when present and auto-filled from the product
                catalogue when absent, so older CSV files still import.
                Supported columns: <code>{esc(osample)}</code></p>
                <form method="post" action="/import/orders"><label>Choose orders CSV file</label>
                <input type="file" accept=".csv" onchange="this.files[0].text().then(t=>document.getElementById('ocsv').value=t)">
                <label>Or paste CSV text</label><textarea id="ocsv" name="csv_text" rows="8" required></textarea>
                <button>Import orders</button></form></div>
                <div class="card"><h3>Start empty (clear demo data)</h3>
                <p>Delete ALL customers, orders and classifications and start with an empty
                system for your own data. Login account is kept. This cannot be undone.</p>
                <form method="post" action="/data/clear"
                 onsubmit="return confirm('Delete ALL customers and orders? This cannot be undone.')">
                <button class="btn-danger">Clear all data / start empty</button></form></div>""", user, active="import"))
            if path == "/export.csv":
                out = io.StringIO()
                writer = csv.writer(out)
                writer.writerow(CUSTOMER_FIELDS + ["score", "customer_class"])
                for r in conn.execute("SELECT c.*, cl.score, cl.customer_class FROM customers c "
                                      "LEFT JOIN classifications cl ON cl.customer_id=c.id ORDER BY c.company"):
                    writer.writerow([r[f] for f in CUSTOMER_FIELDS] + [r["score"], r["customer_class"]])
                data = out.getvalue().encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/csv; charset=utf-8")
                self.send_header("Content-Disposition", "attachment; filename=customers.csv")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers(); self.wfile.write(data); return
            if path == "/export-orders.csv":
                out = io.StringIO()
                writer = csv.writer(out)
                writer.writerow(ORDER_CSV_FIELDS)
                for r in conn.execute(
                        "SELECT c.company, o.* FROM orders o "
                        "JOIN customers c ON c.id=o.customer_id "
                        "ORDER BY o.order_date, o.id"):
                    writer.writerow([r["company"], r["direction"], r["product"],
                                     r["hs_code"], r["hs_description"],
                                     r["amount"], r["currency"], r["order_date"],
                                     r["payment_status"], r["notes"]])
                data = out.getvalue().encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/csv; charset=utf-8")
                self.send_header("Content-Disposition", "attachment; filename=orders.csv")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers(); self.wfile.write(data); return
            parts = [p for p in path.split("/") if p]
            if len(parts) == 2 and parts[0] == "customers" and parts[1].isdigit():
                cid = int(parts[1])
                c = conn.execute("SELECT c.*, cl.score, cl.customer_class, cl.explanation, cl.recommended_action "
                                 "FROM customers c LEFT JOIN classifications cl ON cl.customer_id=c.id WHERE c.id=?",
                                 (cid,)).fetchone()
                if not c:
                    return self.send_html(layout("Not found", "<h2>Customer not found</h2>", user), 404)
                orders = conn.execute("SELECT * FROM orders WHERE customer_id=? ORDER BY order_date DESC", (cid,)).fetchall()
                orows = "".join(
                    f"<tr><td>{esc(o['order_date'])}</td><td>{esc(o['direction'])}</td>"
                    f"<td>{esc(o['product'])}<br><span class='muted'>{esc(o['hs_description'] or '')}</span></td>"
                    f"<td>{hs_badge(o['hs_code'], o['hs_description'])}</td>"
                    f"<td class='num'>{esc(o['currency'])} {o['amount']:,.2f}</td>"
                    f"<td>{payment_badge(o['payment_status'])}</td>"
                    f"<td><span class='actions'><a class='btn btn-secondary btn-small' href='/orders/{o['id']}/edit'>Edit</a>"
                    f"<form method='post' action='/orders/{o['id']}/delete' "
                    f"onsubmit=\"return confirm('Delete this order?')\">"
                    f"<button class='btn-danger btn-small'>Delete</button></form></span></td></tr>"
                    for o in orders)
                detail = "".join(f"<tr><th>{esc(f.replace('_',' ').title())}</th><td>{esc(c[f])}</td></tr>"
                                 for f in CUSTOMER_FIELDS)
                try:
                    clustering = cluster_customers(conn)
                    assignment = next((a for a in clustering["assignments"]
                                       if a["customer_id"] == cid), None)
                    if assignment:
                        cluster_html = (
                            f"<p><b>Behavioural cluster:</b> <span class='badge badge-cluster'>"
                            f"Cluster {assignment['cluster']}</span> "
                            f"{esc(assignment['cluster_label'])} "
                            f"(k={clustering['chosen_k']}; "
                            f"<a href='/clustering'>see clustering page</a>)</p>")
                    else:
                        cluster_html = ("<p><b>Behavioural cluster:</b> unclustered "
                                        "(no orders yet; <a href='/clustering'>"
                                        "see clustering page</a>)</p>")
                except Exception:
                    cluster_html = ""
                total_value = sum(amount_usd(o) for o in orders)
                product_hs = "".join(
                    f"<li>{esc(name.strip())} {hs_badge(*hs_for_product(name.strip()))}</li>"
                    for name in str(c['products'] or '').split(',') if name.strip())
                return self.send_html(layout(c["company"], f"""<h2>{esc(c['company'])}</h2>
                <p class="page-sub">{esc(c['country'])} &middot; {esc(c['customer_type'])}
                &middot; {esc(c['industry'])} &middot; {status_badge(c['status'])}</p>
                <div class="grid">
                <div class="kpi"><div class="label">Score class</div>
                <div style="margin-top:8px">{class_badge(c['customer_class'])}</div>
                <div class="sub">management priority</div></div>
                <div class="kpi"><div class="label">Score</div>
                <div class="big">{esc(c['score'] if c['score'] is not None else '-')}</div>
                <div class="sub">extended RFM, 0-100</div></div>
                <div class="kpi"><div class="label">Orders</div>
                <div class="big">{len(orders)}</div><div class="sub">transactions recorded</div></div>
                <div class="kpi"><div class="label">Order value</div>
                <div class="big">USD {total_value:,.0f}</div>
                <div class="sub">approx., demo FX rates</div></div></div>
                <div class="card"><h3>Why this class?</h3>
                <p>{score_bar(c['score'])}</p><p>{esc(c['explanation'] or '')}</p>
                <p><b>Recommended action:</b> {esc(c['recommended_action'] or '')}</p>
                {cluster_html}
                <div class="actions"><a class="btn" href="/customers/{cid}/edit">Edit customer</a>
                <form method="post" action="/customers/{cid}/delete"
                 onsubmit="return confirm('Delete this customer and all orders?')">
                <button class="btn-danger">Delete customer</button></form></div></div>
                <div class="grid-2"><div class="card"><h3>Customer record</h3>
                <div class="table-wrap"><table>{detail}</table></div></div>
                <div class="card"><h3>Products &amp; HS codes</h3>
                <ul>{product_hs or '<li class="muted">No products recorded.</li>'}</ul>
                <p class="muted">Indicative HS classification; verify before a
                real customs declaration. <a href="/products">Full catalogue</a></p></div></div>
                <div class="card"><h3>Import/export orders</h3>
                {table(['Date','Direction','Product','HS code','Amount','Payment','Actions'], orows, 'No orders yet for this customer. Add the first order below.')}</div>
                {order_form(cid)}""", user, active="customers"))
            if len(parts) == 3 and parts[0] == "customers" and parts[1].isdigit() and parts[2] == "edit":
                c = conn.execute("SELECT * FROM customers WHERE id=?", (int(parts[1]),)).fetchone()
                if not c:
                    return self.send_html(layout("Not found", "<h2>Customer not found</h2>", user), 404)
                return self.send_html(layout("Edit customer", "<h2>Edit customer</h2>" +
                                             customer_form(c, f"/customers/{parts[1]}/edit"), user))
            if len(parts) == 3 and parts[0] == "orders" and parts[1].isdigit() and parts[2] == "edit":
                o = conn.execute("SELECT * FROM orders WHERE id=?", (int(parts[1]),)).fetchone()
                if not o:
                    return self.send_html(layout("Not found", "<h2>Order not found</h2>", user), 404)
                return self.send_html(layout("Edit order", "<h2>Edit order</h2>" +
                                             order_form(o["customer_id"], o, f"/orders/{parts[1]}/edit"), user))
            return self.send_html(layout("Not found", "<h2>Page not found</h2>", user), 404)
        finally:
            conn.close()

    def do_POST(self):
        path = urlparse(self.path).path
        data = self.form()
        conn = connect()
        try:
            if path == "/login":
                row = conn.execute("SELECT * FROM users WHERE username=?", (data.get("username", ""),)).fetchone()
                if row and check_password(row["password_hash"], data.get("password", "")):
                    token = secrets.token_urlsafe(24)
                    SESSIONS[token] = row["username"]
                    return self.redirect("/", {"Set-Cookie": f"session={token}; HttpOnly; Path=/"})
                return self.redirect("/login?error=1")
            if not self.require_login():
                return
            if path == "/recalculate":
                recalculate_all(conn)
                return self.redirect("/customers")
            if path == "/customers/new":
                if not data.get("company", "").strip():
                    return self.send_html(layout("Error", "<p class='err'>Company is required.</p>", self.current_user()), 400)
                cur = conn.execute(f"INSERT INTO customers({','.join(CUSTOMER_FIELDS)}) "
                                   f"VALUES({','.join('?'*len(CUSTOMER_FIELDS))})",
                                   [data.get(f, "") for f in CUSTOMER_FIELDS])
                conn.commit(); recalculate_all(conn)
                return self.redirect(f"/customers/{cur.lastrowid}")
            if path in ("/import", "/import/orders"):
                if path == "/import":
                    count, errors = import_customers_csv(conn, data.get("csv_text", ""))
                    kind, link = "customer(s)", "/customers"
                else:
                    count, errors = import_orders_csv(conn, data.get("csv_text", ""))
                    kind, link = "order(s)", "/clustering"
                err_html = ""
                if errors:
                    err_html = ("<h3>Rows skipped / errors (" + str(len(errors)) + ")</h3><ul>" +
                                "".join(f"<li>{esc(e)}</li>" for e in errors[:50]) + "</ul>")
                return self.send_html(layout("Import result",
                    f"<div class='card'><h2>Imported {count} {kind}</h2>{err_html}"
                    f"<p>Classification and clustering have been recalculated.</p>"
                    f"<p><a class='btn' href='{link}'>View results</a> "
                    f"<a class='btn' href='/import'>Import more</a></p></div>", self.current_user()))
            if path == "/data/clear":
                removed = clear_all_data(conn)
                return self.send_html(layout("Data cleared",
                    f"<div class='card'><h2>All data cleared ({removed} customer(s) removed)</h2>"
                    f"<p>The system is now empty. Import your customers CSV, then your orders CSV.</p>"
                    f"<p><a class='btn' href='/import'>Go to import</a></p></div>", self.current_user()))
            parts = [p for p in path.split("/") if p]
            if len(parts) == 3 and parts[0] == "customers" and parts[1].isdigit() and parts[2] == "edit":
                conn.execute("UPDATE customers SET " + ",".join(f"{f}=?" for f in CUSTOMER_FIELDS) + " WHERE id=?",
                             [data.get(f, "") for f in CUSTOMER_FIELDS] + [int(parts[1])])
                conn.commit(); recalculate_all(conn)
                return self.redirect(f"/customers/{parts[1]}")
            if len(parts) == 3 and parts[0] == "customers" and parts[1].isdigit() and parts[2] == "delete":
                conn.execute("DELETE FROM customers WHERE id=?", (int(parts[1]),)); conn.commit()
                return self.redirect("/customers")
            if len(parts) == 4 and parts[0] == "customers" and parts[1].isdigit() and parts[2:] == ["orders", "new"]:
                hs_code, hs_desc = _order_hs(data)
                conn.execute("INSERT INTO orders(customer_id,direction,product,amount,currency,order_date,payment_status,notes,hs_code,hs_description)"
                             " VALUES(?,?,?,?,?,?,?,?,?,?)",
                             (int(parts[1]), data.get("direction", "Export"), data.get("product", ""),
                              float(data.get("amount") or 0), data.get("currency", "USD"),
                              data.get("order_date", date.today().isoformat()),
                              data.get("payment_status", "Pending"), data.get("notes", ""),
                              hs_code, hs_desc))
                conn.commit(); recalculate_all(conn)
                return self.redirect(f"/customers/{parts[1]}")
            if len(parts) == 3 and parts[0] == "orders" and parts[1].isdigit() and parts[2] in ("edit", "delete"):
                o = conn.execute("SELECT * FROM orders WHERE id=?", (int(parts[1]),)).fetchone()
                if not o:
                    return self.send_html(layout("Not found", "<h2>Order not found</h2>", self.current_user()), 404)
                if parts[2] == "delete":
                    conn.execute("DELETE FROM orders WHERE id=?", (int(parts[1]),))
                else:
                    hs_code, hs_desc = _order_hs(data)
                    conn.execute("UPDATE orders SET direction=?,product=?,amount=?,currency=?,order_date=?,"
                                 "payment_status=?,notes=?,hs_code=?,hs_description=? WHERE id=?",
                                 (data.get("direction", "Export"), data.get("product", ""),
                                  float(data.get("amount") or 0), data.get("currency", "USD"),
                                  data.get("order_date", ""), data.get("payment_status", "Pending"),
                                  data.get("notes", ""), hs_code, hs_desc, int(parts[1])))
                conn.commit(); recalculate_all(conn)
                return self.redirect(f"/customers/{o['customer_id']}")
            return self.send_html(layout("Not found", "<h2>Page not found</h2>", self.current_user()), 404)
        except (ValueError, sqlite3.Error) as exc:
            return self.send_html(layout("Error", f"<p class='err'>Could not save: {esc(exc)}</p>",
                                         self.current_user()), 400)
        finally:
            conn.close()


def main():
    init_db().close()
    # Local VS Code default is 127.0.0.1:8000; deployed platforms set
    # HOST=0.0.0.0 and inject PORT (see README "Deployment").
    host = os.environ.get("HOST", "127.0.0.1")
    port = int(os.environ.get("PORT", "8000"))
    server = ThreadingHTTPServer((host, port), Handler)
    print(f"Intelligent Customer System running at http://{host}:{port}")
    if os.environ.get("ADMIN_PASSWORD"):
        print(f"Login: {DEMO_USER} / (password from ADMIN_PASSWORD)")
    else:
        print(f"Demo login: {DEMO_USER} / {DEMO_PASS} "
              "(set ADMIN_PASSWORD before deploying)")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
