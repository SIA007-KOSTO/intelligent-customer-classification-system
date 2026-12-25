# Intelligent Customer Classification and Management System for Import and Export

A local web system for managing import/export customers and classifying them
in two complementary ways: (1) a transparent, explainable weighted scoring
model (an extension of RFM: Recency, Frequency, Monetary value, plus payment
reliability, growth/activity, and risk penalties), and (2) unsupervised
**K-means clustering** on RFM behaviour, implemented from scratch in pure
Python (see "K-means clustering" below).

**No installation of libraries is needed.** It uses only the Python standard
library and SQLite. You only need Python 3.9 or newer.

> The seed data is a **deterministic synthetic demo dataset**: 300 fictional
> customers and 3,441 fictional import/export orders over roughly two years
> (see "Demo data" below). Company names start with "Demo" and end with a
> number (001–300), emails use `@demo.example`, and notes state that the data
> is fictional/synthetic. No real company or personal data is included.
> Clear it (Import CSV page → "Clear all data") and import your own
> authorised data before any business use.

## Run it

### VS Code (recommended for the defense demo)
1. Install Python 3.9+ and the **Python extension** in VS Code.
2. Unzip the project, then in VS Code choose **File → Open Folder** and select the
   `intelligent-customer-system` folder (the folder containing `app.py`).
3. Open `app.py`, then press **F5** (or Run → Start Debugging) and choose
   **"Run Intelligent Customer System"**. A ready-made configuration is included
   in `.vscode/launch.json`.
   - If VS Code asks for a debugger type, choose **Python Debugger**.
   - Simpler alternative: open the integrated terminal with **Terminal → New Terminal**
     (Ctrl+`) and run `py app.py` on Windows or `python3 app.py` on Mac/Linux.
4. When the terminal shows the server is running, open http://127.0.0.1:8000
   in your browser and log in with `admin` / `admin123`.
5. Stop the server with the red stop button in VS Code, or `Ctrl+C` in the terminal.

### Windows
1. Install Python from https://www.python.org/downloads/ (tick "Add Python to PATH").
2. Unzip this project, open the folder, and open a terminal there
   (Shift + right-click → "Open PowerShell window here", or open Command Prompt and `cd` to the folder).
3. Run:

```bat
py app.py
```

If `py` does not work, try:

```bat
python app.py
```

### Mac / Linux
Open a terminal in this folder and run:

```bash
python3 app.py
```

### Then open the system
Open your browser at:

```
http://127.0.0.1:8000
```

**Demo login:** username `admin`, password `admin123`

Stop the server with `Ctrl+C` in the terminal.

To use a different port: `PORT=8001 python3 app.py` (Mac/Linux), or on Windows
PowerShell: `$env:PORT=8001; py app.py`.

## Features
- Login with a demo account (password stored as a salted PBKDF2 hash)
- Dashboard: KPI cards (customers, orders, order value, average score,
  class counts), pure-CSS bar charts for score class, country, industry
  and HS chapter, top countries, recent orders with HS codes, and
  upcoming follow-ups
- **Products / HS codes page**: the full product catalogue with indicative
  Harmonized System (HS) code and description per product, order counts
  and values, orders-by-HS-chapter chart, and HS-chapter filtering.
  HS codes are also shown on dashboard/customer-detail order tables,
  can be filtered on the customer list (`HS code starts with`), and are
  stored per order
- Customer management (create, view, edit, delete): company, contact, country/region,
  email, phone, customer type (Importer / Exporter / Both), industry, products,
  status, risk flags, next follow-up date, notes
- Import/export order records linked to each customer: direction, product, amount,
  currency, date, payment status
- Intelligent classification into **Strategic/VIP, Growth, Regular, At-risk/Dormant**
  with a 0–100 score, a written explanation of every factor, and a recommended
  follow-up action for each customer
- **Clustering page**: K-means segmentation of customers by RFM behaviour,
  with a k = 2..5 evaluation table (silhouette, Davies-Bouldin,
  Calinski-Harabasz, inertia), cluster profiles, and each customer's cluster
  shown next to their score class (also shown on the customer detail page)
- Search, filter (class / type / country), and sort customers, paginated
  25 per page (page links preserve the search/filter/sort)
- One-click classification recalculation
- CSV import and export of customers

## Demo data (deterministic synthetic dataset)

On first run (empty database) the system generates the demo dataset in code
(`generate_demo_dataset` / `seed_demo_data` in `app.py`):

- **Size:** exactly **300 customers** and **3,441 orders**; 286 customers have
  orders and 14 (new leads) have none. Order dates are fixed day-offsets
  before the run date, spanning roughly the last two years (oldest order
  about 725 days before first run, most recent within a few days), so
  recency values are reproducible whenever the demo database is created.
- **Deterministic:** a single `random.Random(20261219)` (seed
  `DEMO_DATA_SEED = 20261219`) drives every choice in a fixed order. The same
  seed always produces the same companies, customer/order counts and amounts;
  only the calendar dates shift with "today".
- **Clearly fictional:** every company is named like
  `Demo Jakarta Packaging Distribution Co 001`, contacts are `Demo Contact 001`,
  emails are `demo001@demo.example`, phones are `+000-000-0001`, and
  customer/order notes state "Fictional synthetic demo data". The archetype
  used for each customer is recorded in its notes.
- **Behaviour archetypes** (exact counts), so RFM scoring and K-means
  clustering have meaningful structure instead of uniform noise. Each
  archetype fixes ranges for order count, recency window, order-value
  level/trend (log-normal around a median) and payment-status probabilities;
  very recent orders are more likely to be Pending/Partial:

  | Archetype | Customers | Behaviour |
  |---|---:|---|
  | High-value frequent recent | 36 | 22–34 large orders, last order within ~5 weeks, reliable payment |
  | Growing | 42 | 8–16 orders concentrated in the recent year, values rising |
  | Regular moderate | 66 | 9–16 steady moderate orders over two years |
  | Seasonal | 30 | 6–12 orders clustered in seasonal peaks |
  | Declining | 36 | 7–14 mostly older orders, values falling, last order 4–14 months ago |
  | Dormant | 33 | 2–7 orders, none for over a year |
  | New lead | 27 | 0–2 small recent orders (many none; status Lead) |
  | Large infrequent machinery | 15 | 2–5 very large machinery orders |
  | Late payer | 15 | 8–18 orders but frequent Partial/Overdue payment, slow-payment flag |

- **Countries** (exact quotas, randomly assigned): **Bangladesh 48** (largest)
  and **China 42** (second largest), Pakistan 30, India 27, UAE 27,
  Saudi Arabia 18, Nepal 15, Sri Lanka 15, Vietnam 15, Qatar 9, Malaysia 9,
  Indonesia 9, Oman 6, Thailand 6, Turkey 6, and Egypt, Germany, United
  States, Kenya, Nigeria and Netherlands 3 each (300 total). The dashboard
  shows the top 10 countries by customer count with order counts and
  approximate USD order value; clicking a country filters the customer list.
- **Variety:** industries are Packaging, Textiles, Industrial machinery,
  Electronics, Furniture, Agro products, Building materials, Polymers,
  **Petroleum products** (petroleum resin, bitumen, lubricants, base oil,
  paraffin wax, fuel oil), **Food products** (rice, edible oil, spices,
  sugar, wheat flour, pulses and lentils) and **Chemicals** (industrial
  chemicals, fertilizer, caustic soda, soda ash, PVC resin, hydrogen
  peroxide). Industrial machinery covers injection molding machines,
  textile machinery, packaging machinery, CNC machines, air compressors,
  generators, plastic extruders, textile looms, industrial compressors and
  spare parts sets. Industry assignment is weighted by country and
  customer type so it follows plausible trade patterns (e.g. petroleum
  traders concentrated in Gulf markets; food/chemical importers in
  Bangladesh/Pakistan/India; machinery/electronics in China). Customer
  types are Importer / Exporter / Both (direction follows the type);
  currencies are USD, CNY, EUR, AED, SAR, BDT, PKR and INR (often the
  customer's local currency, converted back to USD-equivalent for scoring
  at the documented approximate FX rates); payment statuses are
  Paid / Partial / Pending / Overdue.
- **HS codes:** every catalogue product has an indicative Harmonized
  System (HS) code and description in `PRODUCT_HS` in `app.py`
  (6-digit subheading where the product is specific, otherwise 4-digit
  heading; e.g. BOPP film 3920.20, injection molding machines 8477.10,
  bitumen 2713.20, rice 1006.30, fertilizer 3105.20, petroleum resin
  3911.10, lubricants/base oil 2710.19, paraffin wax 2712.20, edible oil
  1512.19, spices 0910, sugar 1701.99, wheat flour 1101.00, caustic soda
  2815.11, soda ash 2836.20, PVC resin 3904.10, textile machinery 8445,
  packaging machinery 8422.40, CNC machines 8457, air compressors
  8414.80, generators 8502, plastic extruders 8477.20). Seeded orders
  carry `hs_code`/`hs_description`; manual order entry and CSV import
  auto-fill them for catalogue products. **Verify HS codes with a customs
  broker / destination tariff before any real declaration** — exact
  classification depends on specification and national tariff lines.
- **Real data:** this dataset is only for demonstration and thesis
  evaluation. To use real data, open **Import CSV**, click
  **Clear all data / start empty**, then import your own authorised
  customers and orders CSVs (see the last section). Only use data you are
  authorised to use, and report aggregates/anonymised profiles in the thesis.

## How the classification works (explainable, not black-box)
Each customer is scored 0–100 from five visible factors:

| Factor | Weight | Idea |
|---|---|---|
| Recency | 25% | Days since the last order; recent is better |
| Frequency | 20% | Number of orders; repeat buyers score higher |
| Monetary | 25% | Total order value (converted to approx. USD) |
| Payment reliability | 15% | Paid orders score best; overdue scores zero |
| Growth/activity | 15% | Last-180-days value compared with the previous 180 days |

The frequency and monetary sub-scales are calibrated for roughly two years
of order history: frequency scores 20/35/50/65/80/90/100 for
1 / 2 / 3–4 / 5–8 / 9–14 / 15–24 / 25+ orders, and monetary scores
8/15/30/50/70/85/100 for total values above USD 0 / 8k / 25k / 60k / 120k /
250k / 500k. (With 3,000+ orders, a 5-order customer is no longer "maximum
frequency", so the original small-demo thresholds would classify almost
every active customer as Strategic/VIP.)

Risk penalties are then subtracted (overdue orders, risk flags, inactive/blocked
status). Classes: **≥75 Strategic/VIP, ≥55 Growth, ≥35 Regular, below 35 (or no
orders / no order for over a year) At-risk/Dormant**.

This is rule-based "intelligent" scoring. It does **not** claim machine-learning
accuracy; its strength is that a manager (or a thesis examiner) can see exactly
why each customer received its class. It answers: *"How much management
priority does this customer deserve?"* (including payment and risk).

## K-means clustering (behavioural segmentation)

The **Clustering** page (top navigation) segments customers by buying
behaviour. It answers a different question: *"Which customers behave
similarly?"*

1. **Features (RFM)** — for each customer **with at least one order**:
   recency (days since last order), frequency (number of orders), and
   monetary value (total order value converted to approx. USD). Customers
   without orders have no behaviour to cluster, so they are excluded and
   listed separately as *unclustered* (they still get a score class).
2. **Transform** — `log1p` is applied to all three features (monetary value
   and recency are strongly right-skewed; this stops a few very large/old
   values dominating the distance), then each feature is z-score
   standardised using the population standard deviation (as scikit-learn's
   `StandardScaler` does), so the three features carry equal weight. A
   zero-variance feature is mapped to zeros.
3. **Algorithm** — K-means with **k-means++ seeding** and Lloyd's iterations,
   implemented in pure Python standard library in `app.py`
   (`rfm_features`, `transform_rfm`, `kmeans`, `silhouette_score`,
   `davies_bouldin`, `calinski_harabasz`, `evaluate_clustering`,
   `cluster_customers`). This is the same algorithm family as scikit-learn's
   `KMeans(init="k-means++")`; implementing it directly avoids dependency /
   pip-install risk on the defense computer — the project runs in VS Code
   with **no installs at all**. Seeding is deterministic
   (`random.Random(42)`, 10 restarts with seeds 42–51, lowest inertia kept,
   max 100 iterations, empty clusters repaired by restarting the centre at
   the farthest point), so the same data always produces the same clusters.
4. **Choosing k** — k = 2..5 (capped at k < n) is evaluated with the
   silhouette score (higher is better), Davies-Bouldin index (lower is
   better) and Calinski-Harabasz index (higher is better), all implemented
   in pure Python. Rule: choose the k with the highest silhouette score
   (ties: lower Davies-Bouldin, then higher Calinski-Harabasz, then smaller
   k); **except** that if the best k is 2 but k = 3's silhouette is within
   0.05 of it, k = 3 is chosen, because three segments (e.g. high / moderate
   / low activity) are far more interpretable and actionable for customer
   management than a binary split, at negligible cost in cluster cohesion.
   The page shows the full metrics table and the rationale for the actual data.
5. **Profiles** — clusters are numbered by descending average monetary value
   (Cluster 1 = highest-value segment) and labelled by comparing each
   cluster's average recency/frequency/monetary with the overall averages
   (e.g. "High-value frequent recent", "Moderate / developing",
   "Low-activity / infrequent", "Dormant-leaning / low-activity").

Because demo order dates are seeded as fixed offsets relative to *today*,
recency values (and therefore the exact clustering numbers) are reproducible
whenever the demo database is first created. The demo data is fictional
synthetic data (seed 20261219; see "Demo data"); no real company data is
included.

## Run the tests

```bash
python3 -m unittest discover -s tests -v
```

Windows: `py -m unittest discover -s tests -v`

## Project structure
```
intelligent-customer-system/
├── app.py            # whole application: server, database, scoring,
│                     # K-means clustering, pages
├── README.md         # this file
├── .vscode/
│   └── launch.json   # VS Code F5 run configuration
├── sample_customers.csv  # CSV import template (customers)
├── sample_orders.csv     # CSV import template (orders, incl. HS columns)
├── Procfile              # deployment start command (web: python app.py)
├── requirements.txt      # intentionally empty: standard library only
├── data/                 # UN Comtrade aggregate trade statistics (thesis context)
├── tests/
│   └── test_system.py
└── data.db           # created automatically on first run (SQLite)
```

## Data and reset
All data is stored in `data.db` in this folder. To reset to the fictional
synthetic demo data (300 customers / 3,441 orders), stop the server, delete
`data.db`, and run `app.py` again. To start empty for real authorised data
instead, use **Import CSV → Clear all data / start empty** (the login account
is kept).

## Troubleshooting
- **"python is not recognized" (Windows):** reinstall Python and tick
  "Add Python to PATH", or use the `py` command.
- **Port already in use:** another program is using port 8000. Run with a
  different port (see above) and open that port in the browser.
- **Browser cannot connect:** make sure the terminal still shows
  "running at http://127.0.0.1:8000" and that you typed `127.0.0.1`, not a
  search box query.
- **Forgot the demo password:** it is `admin123`. If you changed the database,
  delete `data.db` to reset (this also resets demo data).
- **CSV import fails:** the first row must be a header containing at least
  `company`. Export a CSV first to see the exact format.

## Architecture (proposal layers) and tool equivalence

The system follows the four layers in the project proposal/PPT:

| Layer | In this system |
|---|---|
| UI | Customer search, customer profiles, segment labels, dashboard and basic reports (CSV export) |
| Application logic | Input validation, order aggregation per customer, classification workflow/recalculation, CSV import/export |
| Analytics | RFM feature engineering, extended-RFM scoring, K-means clustering, silhouette / Davies–Bouldin / Calinski–Harabasz evaluation |
| Data layer | Customer records and transaction (order) records in SQLite, login-protected (permission-aware) storage |

The proposal named Python/pandas/scikit-learn/SQLite/Flask-or-Streamlit. This
implementation keeps Python + SQLite and replaces pandas/scikit-learn/Flask with
standard-library equivalents (csv + sqlite3 aggregation; pure-Python
k-means++ K-means, the same algorithm family as scikit-learn's `KMeans`;
`http.server` pages) so it runs in VS Code on Windows with **zero pip
installs**. The research method — RFM features, log transform, standardisation,
k-means++ seeding, index-based choice of k — is unchanged.

Student: SIA-何旭 (L236271016), 2023级计算机班（留）, School of Artificial
Intelligence, Taizhou University. Supervisor: Ruan Li.

## Test with your own authorised data in VS Code (Windows)

1. Run the system in VS Code (F5, see top of this README), log in
   `admin` / `admin123`, open **Import CSV**.
2. Click **Clear all data / start empty** to remove the fictional demo data
   (login account is kept).
3. Prepare `customers.csv` using `sample_customers.csv` in this folder as the
   template. Columns:
   `company` (required, unique), `contact_name`, `country`, `email`, `phone`,
   `customer_type` (Importer/Exporter/Both), `industry`, `products`,
   `status` (Active/Lead/Inactive/Blocked), `risk_flags`,
   `next_follow_up` (YYYY-MM-DD), `notes`.
4. On the Import page, choose your customers file under **1. Import
   customers** and submit. The result page reports how many rows were imported
   and lists every skipped row with the reason (duplicate company, invalid
   type/status/email/date).
5. Prepare `orders.csv` using `sample_orders.csv`. Columns:
   `company` (required, must match an imported customer exactly),
   `direction` (Import/Export), `product` (required), `hs_code` and
   `hs_description` (optional: stored when present, auto-filled from the
   product catalogue when absent, so older CSVs without them still
   import), `amount` (required, number > 0), `currency`
   (USD/CNY/EUR/AED/SAR/BDT/PKR/INR), `order_date` (required,
   YYYY-MM-DD), `payment_status` (Paid/Partial/Pending/Overdue), `notes`.
   The sidebar **Export orders CSV** downloads the same columns.
6. Import it under **2. Import orders / transactions**. Skipped rows are
   reported with reasons (unknown customer, bad amount/date/direction/
   payment status/currency).
7. Open **Customers** to see recalculated scores/classes, and **Clustering**
   to see K-means re-run on your imported data (metrics, chosen k, profiles,
   assignments). Use **Recalculate classes** any time after manual edits.
8. Only use data you are authorised to use. Keep personal/commercially
   sensitive fields out of the thesis; report aggregates and anonymised
   profiles.

## Deployment (optional, not required for the defence demo)

The system is deployment-ready but **does not need to be deployed** for
VS Code use. Configuration is by environment variable:

| Variable | Default (local) | Deployed value |
|---|---|---|
| `HOST` | `127.0.0.1` | `0.0.0.0` |
| `PORT` | `8000` | injected by the platform |
| `ADMIN_PASSWORD` | `admin123` (demo only) | a strong secret password |
| `ICMS_DB` | `data.db` beside `app.py` | path on a persistent disk |

`Procfile` contains `web: python app.py`; `requirements.txt` is
intentionally empty of packages (standard library only), so platforms
that run `pip install -r requirements.txt` install nothing.

### Render
1. Push this folder to a Git repository and create a **Web Service**.
2. Build command: *(leave empty, or `pip install -r requirements.txt`)*.
3. Start command: `python app.py` (the `Procfile` is also detected).
4. Environment variables: `HOST=0.0.0.0`, `ADMIN_PASSWORD=<strong secret>`
   (Render injects `PORT` automatically). Add a persistent disk and set
   `ICMS_DB` to a path on it, otherwise `data.db` resets on redeploy.

### Railway
1. Create a project from the repository; Railway detects the `Procfile`.
2. Variables: `HOST=0.0.0.0`, `ADMIN_PASSWORD=<strong secret>`
   (`PORT` is injected). Attach a volume and point `ICMS_DB` at it for
   persistent data.

### PythonAnywhere
PythonAnywhere's standard web apps require a WSGI application, while this
prototype is a standalone `http.server` program, so it is **not** a
drop-in PythonAnywhere web app. Options: run it on Render/Railway/a VPS
as above, or use a PythonAnywhere paid account's always-on task/console
only for private testing. Do not expose it publicly without the security
checklist below.

### Security checklist before any public deployment
- [ ] Set a strong `ADMIN_PASSWORD` (never deploy with `admin123`);
      the login page hides the demo hint when it is set, and rotating
      the variable rotates the password on restart.
- [ ] Serve only over **HTTPS** (Render/Railway provide this; put a
      reverse proxy with TLS in front on a VPS).
- [ ] **Demo data warning:** a fresh database seeds 300 fictional demo
      customers. Clear it (Import CSV → Clear all data) before entering
      real data, and never publish real customer data on a public demo.
- [ ] Back up `data.db` regularly (copy the file) and keep backups
      private; use a persistent disk/volume so data survives redeploys.
- [ ] Remember the prototype limits: one admin account, no role-based
      permissions, no audit log, in-memory sessions (restart logs
      everyone out). Add real authentication/roles before business use.
- [ ] Verify HS codes with a customs broker before real declarations.
