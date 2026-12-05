import os
import sqlite3
import hashlib
from datetime import datetime
from flask import Flask, render_template_string, request, redirect, url_for, session, flash

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "student-expense-tracker-secret-key-2026")

DB_PATH = os.path.join(os.path.dirname(__file__), "database", "expense_web.db")
os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
DEFAULT_STUDENT_ESSENTIALS = [
    ("Room Rent", 3500.0, 1),
    ("Food", 2500.0, 1),
    ("Bus Pass", 800.0, 1),
    ("Recharge", 300.0, 1),
]

STUDENT_CATEGORIES = [
    ("Room Rent", 1),
    ("Food", 1),
    ("Bus Pass", 1),
    ("Recharge", 1),
    ("Books & Study", 1),
    ("Medical", 1),
    ("Entertainment", 0),
    ("Shopping", 0),
    ("Travel / Outing", 0),
    ("Other", 0),
]


def get_conn():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def hash_pw(pw: str) -> str:
    return hashlib.sha256(pw.encode("utf-8")).hexdigest()


def init_db():
    conn = get_conn()
    cur = conn.cursor()

    cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            email TEXT,
            password_hash TEXT NOT NULL,
            baseline_income REAL DEFAULT 9000.0,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS monthly_budgets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            month_year TEXT NOT NULL,
            income_amount REAL NOT NULL DEFAULT 9000.0,
            UNIQUE(user_id, month_year),
            FOREIGN KEY(user_id) REFERENCES users(id)
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS essential_templates (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            category TEXT NOT NULL,
            planned_amount REAL NOT NULL DEFAULT 0.0,
            is_active INTEGER NOT NULL DEFAULT 1,
            UNIQUE(user_id, category),
            FOREIGN KEY(user_id) REFERENCES users(id)
        )
    """)

    cur.execute("""
        CREATE TABLE IF NOT EXISTS expenses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            category TEXT NOT NULL,
            amount REAL NOT NULL,
            expense_date TEXT NOT NULL,
            is_essential INTEGER NOT NULL DEFAULT 0,
            notes TEXT DEFAULT '',
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
        payment_mode TEXT DEFAULT 'UPI',
        FOREIGN KEY(user_id) REFERENCES users(id)
    )
    """)
    try:
        cur.execute("ALTER TABLE expenses ADD COLUMN payment_mode TEXT DEFAULT 'UPI'")
    except Exception:
        pass

    conn.commit()
    conn.close()
init_db()

def seed_defaults(user_id: int, baseline_income: float = 9000.0):
    conn = get_conn()
    cur = conn.cursor()
    for cat, amt, active in DEFAULT_STUDENT_ESSENTIALS:
        cur.execute("""
            INSERT OR IGNORE INTO essential_templates (user_id, category, planned_amount, is_active)
            VALUES (?, ?, ?, ?)
        """, (user_id, cat, amt, active))

    ym = datetime.now().strftime("%Y-%m")
    cur.execute("""
        INSERT OR IGNORE INTO monthly_budgets (user_id, month_year, income_amount)
        VALUES (?, ?, ?)
    """, (user_id, ym, baseline_income))
    conn.commit()
    conn.close()


def get_budget_info(user_id: int, month_year: str):
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("SELECT baseline_income FROM users WHERE id = ?", (user_id,))
    u = cur.fetchone()
    baseline = float(u["baseline_income"]) if u else 9000.0

    cur.execute("SELECT income_amount FROM monthly_budgets WHERE user_id = ? AND month_year = ?", (user_id, month_year))
    b = cur.fetchone()
    conn.close()

    income = float(b["income_amount"]) if b else baseline
    return {"income": income, "baseline": baseline}


def get_expenses(user_id: int, month_year: str):
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("""
        SELECT id, title, category, amount, expense_date, is_essential, notes
        FROM expenses
        WHERE user_id = ? AND substr(expense_date, 1, 7) = ?
        ORDER BY expense_date DESC, id DESC
    """, (user_id, month_year))
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return rows


def get_essentials(user_id: int):
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("SELECT id, category, planned_amount, is_active FROM essential_templates WHERE user_id = ? ORDER BY id ASC", (user_id,))
    rows = [dict(r) for r in cur.fetchall()]
    conn.close()
    return rows


def build_summary(user_id: int, month_year: str):
    b = get_budget_info(user_id, month_year)
    income = b["income"]
    baseline = b["baseline"]
    templates = get_essentials(user_id)
    expenses = get_expenses(user_id, month_year)

    essential_spent = sum(e["amount"] for e in expenses if e["is_essential"] == 1)
    flexible_spent = sum(e["amount"] for e in expenses if e["is_essential"] == 0)
    total_spent = essential_spent + flexible_spent

    spent_by_cat = {}
    for e in expenses:
        cat_key = str(e["category"]).strip().lower()
        spent_by_cat[cat_key] = spent_by_cat.get(cat_key, 0.0) + float(e["amount"])

    planned_total = 0.0
    remaining_due = 0.0
    breakdown = []

    for t in templates:
        if not t["is_active"]:
            continue
        cat = t["category"]
        cat_key = str(cat).strip().lower()
        planned = float(t["planned_amount"])
        actual = spent_by_cat.get(cat_key, 0.0)
        rem = max(0.0, planned - actual)
        planned_total += planned
        remaining_due += rem
        breakdown.append({
            "category": cat,
            "planned": planned,
            "actual": actual,
            "remaining": rem,
            "status": "Paid" if rem == 0 else ("Partial" if actual > 0 else "Pending"),
        })

    remaining_cash = income - total_spent
    safe_buffer = income - essential_spent - remaining_due - flexible_spent

    if income < planned_total:
        mode = "CRITICAL TIGHT MONTH"
        badge_class = "badge-red"
        advice = (
            f"Income (₹{income:,.0f}) is below essentials target (₹{planned_total:,.0f}). "
            "Prioritize Room Rent, Food, Bus Pass, and Recharge first."
        )
    elif income < baseline:
        mode = "LOW-ALLOWANCE MODE"
        badge_class = "badge-amber"
        advice = (
            f"Income (₹{income:,.0f}) is ₹{baseline - income:,.0f} less than normal (₹{baseline:,.0f}). "
            f"Keep flexible spend within ₹{max(0.0, safe_buffer):,.0f}."
        )
    elif income > baseline:
        mode = "HIGH-ALLOWANCE SURPLUS"
        badge_class = "badge-green"
        advice = (
            f"You got ₹{income - baseline:,.0f} extra this month! Save surplus for tight months like ₹5,000."
        )
    else:
        mode = "STANDARD STUDENT BUDGET"
        badge_class = "badge-green"
        advice = f"Normal allowance active. Safe flexible buffer after essentials: ₹{max(0.0, safe_buffer):,.0f}."

    return {
        "month_year": month_year,
        "income": income,
        "baseline": baseline,
        "essential_spent": essential_spent,
        "flexible_spent": flexible_spent,
        "total_spent": total_spent,
        "planned_total": planned_total,
        "remaining_due": remaining_due,
        "remaining_cash": remaining_cash,
        "safe_buffer": safe_buffer,
        "mode": mode,
        "badge_class": badge_class,
        "advice": advice,
        "breakdown": breakdown,
    }


BASE_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Student Expense Tracker — Mobile & Web</title>
  <style>
    :root {
      --bg: #f3f4f6;
      --card: #ffffff;
      --text: #111827;
      --muted: #6b7280;
      --primary: #2563eb;
      --primary-hover: #1d4ed8;
      --border: #e5e7eb;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.45;
    }
    .container {
      max-width: 1120px;
      margin: 0 auto;
      padding: 14px;
    }
    .card {
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 16px;
      margin-bottom: 14px;
      box-shadow: 0 1px 2px rgba(0,0,0,0.04);
    }
    .top-bar {
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: center;
      gap: 10px;
    }
    h1, h2, h3 { margin: 0 0 6px 0; }
    .muted { color: var(--muted); font-size: 0.9rem; }
    .grid-kpis {
      display: grid;
      grid-template-columns: repeat(4, 1fr);
      gap: 12px;
      margin-bottom: 14px;
    }
    .grid-2 {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 14px;
    }
    .kpi-label { font-size: 0.85rem; color: var(--muted); }
    .kpi-value { font-size: 1.35rem; font-weight: 700; margin-top: 4px; }
    .form-inline {
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      align-items: center;
    }
    .form-grid {
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(160px, 1fr));
      gap: 10px;
      align-items: end;
    }
    label { display: block; font-size: 0.82rem; color: var(--muted); margin-bottom: 3px; }
    input, select, button {
      font: inherit;
      padding: 8px 10px;
      border-radius: 8px;
      border: 1px solid #d1d5db;
    }
    input[type="checkbox"] { width: auto; }
    button, .btn {
      background: var(--primary);
      color: #fff;
      border: none;
      cursor: pointer;
      font-weight: 600;
      text-decoration: none;
      display: inline-block;
      padding: 8px 12px;
      border-radius: 8px;
    }
    button:hover, .btn:hover { background: var(--primary-hover); }
    .btn-secondary { background: #e5e7eb; color: #111827; }
    .btn-secondary:hover { background: #d1d5db; }
    .btn-danger { background: #dc2626; padding: 5px 9px; font-size: 0.82rem; }
    .badge {
      padding: 5px 10px;
      border-radius: 999px;
      font-size: 0.78rem;
      font-weight: 700;
    }
    .badge-green { background: #d1fae5; color: #065f46; }
    .badge-amber { background: #fef3c7; color: #92400e; }
    .badge-red { background: #fee2e2; color: #991b1b; }
    .table-wrap { width: 100%; overflow-x: auto; }
    table { width: 100%; border-collapse: collapse; font-size: 0.9rem; }
    th, td { padding: 9px 8px; border-bottom: 1px solid var(--border); text-align: left; }
    th { background: #f9fafb; font-weight: 600; }
    .flash {
      padding: 10px 12px;
      border-radius: 8px;
      background: #dbeafe;
      color: #1e40af;
      margin-bottom: 12px;
      font-size: 0.9rem;
    }
    .auth-box { max-width: 420px; margin: 36px auto; }
    .auth-box input { width: 100%; margin-bottom: 10px; }
    .auth-box button { width: 100%; margin-top: 6px; }
    @media (max-width: 900px) {
      .grid-kpis { grid-template-columns: repeat(2, 1fr); }
      .grid-2 { grid-template-columns: 1fr; }
    }
    @media (max-width: 520px) {
      .grid-kpis { grid-template-columns: 1fr; }
    }
  </style>
</head>
<body>
  <div class="container">
    {% with messages = get_flashed_messages() %}
      {% if messages %}
        {% for m in messages %}
          <div class="flash">{{ m }}</div>
        {% endfor %}
      {% endif %}
    {% endwith %}
    {{ body | safe }}
  </div>
</body>
</html>
"""


@app.route("/")
def index():
    if "user_id" not in session:
        return redirect(url_for("login"))
    return redirect(url_for("dashboard"))


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        pw = request.form.get("password", "").strip()
        conn = get_conn()
        cur = conn.cursor()
        cur.execute("SELECT id, username, baseline_income FROM users WHERE username = ? AND password_hash = ?", (username, hash_pw(pw)))
        user = cur.fetchone()
        conn.close()
        if user:
            seed_defaults(user["id"], float(user["baseline_income"]))
            session["user_id"] = user["id"]
            session["username"] = user["username"]
            return redirect(url_for("dashboard"))
        flash("Invalid username or password.")

    body = """
    <div class="card auth-box">
      <h2>Student Expense Tracker</h2>
      <p class="muted">Mobile & Web responsive tracker for variable monthly allowances</p>
      <form method="post">
        <label>Username</label>
        <input type="text" name="username" required />
        <label>Password</label>
        <input type="password" name="password" required />
        <button type="submit">Login</button>
      </form>
      <p class="muted" style="margin-top:12px;">New student? <a href="/register">Create an account</a></p>
    </div>
    """
    return render_template_string(BASE_HTML, body=body)


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        email = request.form.get("email", "").strip()
        pw = request.form.get("password", "").strip()
        try:
            baseline = float(request.form.get("baseline_income", "9000").strip())
            if baseline <= 0:
                raise ValueError
        except ValueError:
            flash("Enter a valid positive normal monthly allowance.")
            return redirect(url_for("register"))

        conn = get_conn()
        cur = conn.cursor()
        try:
            cur.execute(
                "INSERT INTO users (username, email, password_hash, baseline_income) VALUES (?, ?, ?, ?)",
                (username, email, hash_pw(pw), baseline),
            )
            uid = cur.lastrowid
            conn.commit()
            conn.close()
            seed_defaults(uid, baseline)
            flash("Account created! Please log in.")
            return redirect(url_for("login"))
        except sqlite3.IntegrityError:
            conn.close()
            flash("Username already exists.")

    body = """
    <div class="card auth-box">
      <h2>Create Student Account</h2>
      <p class="muted">Set your usual allowance (e.g., ₹9,000)</p>
      <form method="post">
        <label>Username</label>
        <input type="text" name="username" required />
        <label>Email (optional)</label>
        <input type="email" name="email" />
        <label>Normal Monthly Allowance (₹)</label>
        <input type="number" step="any" name="baseline_income" value="9000" required />
        <label>Password</label>
        <input type="password" name="password" required />
        <button type="submit">Register</button>
      </form>
      <p class="muted" style="margin-top:12px;">Already registered? <a href="/login">Login</a></p>
    </div>
    """
    return render_template_string(BASE_HTML, body=body)


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.route("/dashboard")
def dashboard():
    if "user_id" not in session:
        return redirect(url_for("login"))
    uid = session["user_id"]
    month = request.args.get("month", datetime.now().strftime("%Y-%m")).strip()
    summary = build_summary(uid, month)
    expenses = get_expenses(uid, month)

    cat_options = "".join(
        f'<option value="{c}" data-ess="{ess}">{c}</option>' for c, ess in STUDENT_CATEGORIES
    )
    ess_rows = "".join(
        f"<tr><td>{r['category']}</td><td>₹{r['planned']:,.0f}</td><td>₹{r['actual']:,.0f}</td><td>₹{r['remaining']:,.0f}</td><td>{r['status']}</td></tr>"
        for r in summary["breakdown"]
    )
    exp_rows = "".join(
        f"""<tr>
            <td>{e['expense_date']}</td>
            <td>{e['title']}</td>
            <td>{e['category']}</td>
            <td>{'Essential' if e['is_essential'] else 'Flexible'}</td>
            <td>₹{e['amount']:,.2f}</td>
            <td>
              <form method="post" action="/delete-expense/{e['id']}" style="display:inline;">
                <input type="hidden" name="month" value="{month}" />
                <button class="btn-danger" type="submit">Delete</button>
              </form>
            </td>
        </tr>"""
        for e in expenses
    ) or '<tr><td colspan="6" class="muted">No expenses added for this month yet.</td></tr>'

    default_date = f"{month}-01" if not datetime.now().strftime("%Y-%m-%d").startswith(month) else datetime.now().strftime("%Y-%m-%d")

    body = (
        '<div class="card top-bar">'
        '<div>'
        '<h2>Hi, ' + str(session['username']) + '</h2>'
        '<div class="muted">Adaptive Student Expense Tracker (Mobile & Desktop Web)</div>'
        '</div>'
        '<form method="get" action="/dashboard" class="form-inline">'
        '<label style="margin:0;">Month:</label>'
        '<input type="month" name="month" value="' + str(month) + '" />'
        '<button type="submit">Load</button>'
        '<a href="/essentials?month=' + str(month) + '" class="btn btn-secondary">Essentials Setup</a>'
        '<a href="/logout" class="btn btn-secondary">Logout</a>'
        '</form>'
        '</div>'
    )

    body += (
        '<div class="card">'
        '<div class="top-bar" style="margin-bottom:8px;">'
        '<form method="post" action="/update-income" class="form-inline">'
        '<input type="hidden" name="month" value="' + str(month) + '" />'
        '<div>'
        '<label>This Month Income (Rs.)</label>'
        '<input type="number" step="any" name="income" value="' + f"{summary['income']:.0f}" + '" required />'
        '</div>'
        '<div>'
        '<label>Normal Allowance (Rs.)</label>'
        '<input type="number" step="any" name="baseline" value="' + f"{summary['baseline']:.0f}" + '" required />'
        '</div>'
        '<div style="align-self:flex-end;">'
        '<button type="submit">Update Income</button>'
        '</div>'
        '</form>'
        '</div>'
        '</div>'
    )
    body += (
        '</div>'
        '</form>'
        '<span class="badge ' + str(summary['badge_class']) + '">' + str(summary['mode']) + '</span>'
        '</div>'
        '<div class="muted">' + str(summary['advice']) + '</div>'
        '</div>'
        '<div class="grid-kpis">'
        '<div class="card">'
        '<div class="kpi-label">This Month Income</div>'
        '<div class="kpi-value">Rs. ' + f"{summary['income']:.0f}" + '</div>'
        '</div>'
        '<div class="card">'
        '<div class="kpi-label">Essentials Paid / Target</div>'
        '<div class="kpi-value">Rs. ' + f"{summary['essential_spent']:.0f}" + ' / Rs. ' + f"{summary['planned_total']:.0f}" + '</div>'
        '</div>'
        '<div class="card">'
        '<div class="kpi-label">Remaining Essentials</div>'
    )
    body += (
        '<div class="kpi-label">Remaining Essentials Due</div>'
        '<div class="kpi-value">Rs. ' + f"{summary['remaining_due']:.0f}" + '</div>'
        '</div>'
    )
    body += (
        '<div class="card">'
        '<div class="kpi-label">Safe Flexible Buffer</div>'
        '<div class="kpi-value">Rs. ' + f"{summary['safe_buffer']:.0f}" + '</div>'
        '</div>'
        '</div>'
    )

    body += (
        '<div class="grid-2">'
        '<div class="card">'
        '<h3>Add Expense</h3>'
        '<form method="post" action="/add-expense" class="form-grid">'
        '<input type="hidden" name="month" value="' + str(month) + '" />'
        '<div>'
        '<label>Item / Title</label>'
        '<input type="text" name="title" placeholder="e.g., Mess / Bus Pass" required />'
        '</div>'
        '<div>'
        '<label>Category</label>'
        '<select name="category" id="catSelect" onchange="syncEssential()">'
        + str(cat_options) +
        '</select>'
        '</div>'
        '<div>'
        '<label>Amount (Rs.)</label>'
        '<input type="number" step="any" name="amount" required />'
        '</div>'
        '<div>'
        '<label>Payment Mode</label>'
        '<select name="payment_mode">'
        '<option value="UPI">UPI</option>'
        '<option value="Cash">Cash</option>'
        '<option value="Card">Card</option>'
        '<option value="Bank Transfer">Bank Transfer</option>'
        '</select>'
        '</div>'
        '<div>'
     '<label>Date</label>'
     f'<input type="date" name="expense_date" value="{default_date}" required />'
        '</div>'
        '<div>'
        '<label>&nbsp;</label>'
        '<button type="submit" class="btn">Add Expense</button>'
        '</div>'
        '</form>'
        '</div>'
        '</div>'
    )
    body += (
            '<div class="card" style="margin-top:16px;">'
            '<h3>Recent Expenses</h3>'
            '<table>'
            '<thead><tr><th>Date</th><th>Item</th><th>Category</th><th>Type</th><th>Amount</th><th>Action</th></tr></thead>'
            f'<tbody>{exp_rows}</tbody>'
            '</table>'
            '</div>'
        )

    body += (
            '<div class="card" style="margin-top:16px;">'
            '<h3>Essentials Breakdown</h3>'
            '<table>'
            '<thead><tr><th>Category</th><th>Planned</th><th>Actual</th><th>Remaining</th><th>Status</th></tr></thead>'
            f'<tbody>{ess_rows}</tbody>'
            '</table>'
            '</div>'
        )    
    return render_template_string(BASE_HTML, body=body)
@app.route("/update-income", methods=["POST"])
def update_income():
    if "user_id" not in session:
        return redirect(url_for("login"))
    uid = session["user_id"]
    month = request.form.get("month", datetime.now().strftime("%Y-%m"))
    income = float(request.form.get("income", "0"))
    baseline = float(request.form.get("baseline", "9000"))

    conn = get_conn()
    cur = conn.cursor()
    cur.execute("INSERT INTO monthly_budgets (user_id, month_year, income_amount) VALUES (?, ?, ?) ON CONFLICT(user_id, month_year) DO UPDATE SET income_amount = excluded.income_amount", (uid, month, income))
    cur.execute("UPDATE users SET baseline_income = ? WHERE id = ?", (baseline, uid))
    conn.commit()
    conn.close()
    flash("Monthly income updated.")
    return redirect(url_for("dashboard", month=month))


@app.route("/essentials", methods=["GET", "POST"])
def essentials():
    if "user_id" not in session:
        return redirect(url_for("login"))
    uid = session["user_id"]
    month = request.args.get("month") or request.form.get("month") or datetime.now().strftime("%Y-%m")

    if request.method == "POST":
        templates = get_essentials(uid)
        conn = get_conn()
        cur = conn.cursor()
        for t in templates:
            cat = t["category"]
            active = 1 if request.form.get(f"active_{t['id']}") == "on" else 0
            amt = float(request.form.get(f"amt_{t['id']}", "0") or 0)
            cur.execute("INSERT INTO essential_templates (user_id, category, planned_amount, is_active) VALUES (?, ?, ?, ?) ON CONFLICT(user_id, category) DO UPDATE SET planned_amount = excluded.planned_amount, is_active = excluded.is_active", (uid, cat, amt, active))

        new_cat = request.form.get("new_cat", "").strip()
        new_amt_raw = request.form.get("new_amt", "").strip()
        if new_cat and new_amt_raw:
            cur.execute("INSERT INTO essential_templates (user_id, category, planned_amount, is_active) VALUES (?, ?, ?, 1) ON CONFLICT(user_id, category) DO UPDATE SET planned_amount = excluded.planned_amount, is_active = 1", (uid, new_cat, float(new_amt_raw)))

        conn.commit()
        conn.close()
        flash("Essential targets saved.")
        return redirect(url_for("dashboard", month=month))

    templates = get_essentials(uid)
    rows_html = ""
    body = (
        '<div class="card auth-box" style="max-width:520px;">'
        '<h2>Monthly Essential Targets</h2>'
        '<p class="muted">Room Rent, Food, Bus Pass, Recharge - protected first during low-income months.</p>'
        '<form method="post">'
        '<input type="hidden" name="month" value="' + str(month) + '" />'
        '<table>'
        '<thead><tr><th>Essential Item</th><th>Monthly Target (Rs.)</th></tr></thead>'
        '<tbody>' + rows_html + '</tbody>'
        '</table>'
        '<div style="margin-top:12px;">'
        '<label>Add New Essential Category</label>'
        '<input type="text" name="new_cat" placeholder="e.g., Laundry" />'
        '<label>Target Amount (Rs.)</label>'
        '<input type="number" step="any" name="new_amt" placeholder="e.g., 400" />'
        '</div>'
        '<button type="submit">Save Essentials</button>'
        '<a href="/dashboard?month=' + str(month) + '" class="btn btn-secondary" style="width:100%;text-align:center;margin-top:8px;">Back to Dashboard</a>'
        '</form>'
        '</div>'
    )
    
    return render_template_string(BASE_HTML, body=body)


@app.route("/add-expense", methods=["POST"])
def add_expense_route():
    if "user_id" not in session:
        return redirect(url_for("login"))
    uid = session["user_id"]
    month = request.form.get("month", datetime.now().strftime("%Y-%m"))
    title = request.form.get("title", "").strip()
    category = request.form.get("category", "Food").strip()
    amount = float(request.form.get("amount", "0"))
    expense_date = request.form.get("expense_date", datetime.now().strftime("%Y-%m-%d")).strip()
    notes = request.form.get("notes", "").strip()
    is_essential = 1 if request.form.get("is_essential") == "on" else 0
    payment_mode = request.form.get("payment_mode", "UPI").strip() or "UPI"
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        "SELECT 1 FROM essential_templates WHERE user_id = ? AND LOWER(TRIM(category)) = LOWER(TRIM(?)) AND is_active = 1",
        (uid, category),
    )
    ess_match = cur.fetchone()
    conn.close()

    cat_map = {c.strip().lower(): ess for c, ess in STUDENT_CATEGORIES}
    if ess_match:
        is_essential = 1
    elif category.lower() in cat_map:
        is_essential = 1 if cat_map[category.lower()] else 0

    if title and amount > 0:
            conn = get_conn()
            cur = conn.cursor()
            cur.execute(
                "INSERT INTO expenses (user_id, title, category, amount, expense_date, is_essential, notes, payment_mode) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (uid, title, category, amount, expense_date, is_essential, notes, payment_mode),
            )
    conn.commit()
    conn.close()
    flash("Expense added.")
    return redirect(url_for("dashboard", month=month))


@app.route("/delete-expense/<int:expense_id>", methods=["POST"])
def delete_expense_route(expense_id: int):
    if "user_id" not in session:
        return redirect(url_for("login"))
    uid = session["user_id"]
    month = request.form.get("month", datetime.now().strftime("%Y-%m"))
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("DELETE FROM expenses WHERE id = ? AND user_id = ?", (expense_id, uid))
    conn.commit()
    conn.close()
    flash("Expense deleted.")
    return redirect(url_for("dashboard", month=month))


if __name__ == "__main__":
    init_db()
    port = int(os.environ.get("PORT", "5000"))
    app.run(host="0.0.0.0", port=port, debug=False)
