"""CampusFix database layer (SQLite)."""
import hashlib
import os
import secrets
import sqlite3
from datetime import datetime
from difflib import SequenceMatcher

DB_PATH = os.path.join(os.path.dirname(__file__), "campusfix.db")
UPLOAD_DIR = os.path.join(os.path.dirname(__file__), "uploads")

CATEGORIES = ["Electrical", "Plumbing", "Internet / Wi-Fi", "Classroom / Furniture",
              "Cleanliness", "Security", "Hostel", "Library", "Laboratory", "Other"]
PRIORITIES = ["Low", "Medium", "High", "Critical"]
STATUSES = ["Open", "In Progress", "Resolved", "Closed", "Rejected"]
ACTIVE_STATUSES = ["Open", "In Progress"]
SLA_HOURS = {"Critical": 24, "High": 72, "Medium": 168, "Low": 336}

PRIORITY_KEYWORDS = {
    "Critical": ["fire", "spark", "short circuit", "electric shock", "gas leak", "flood",
                 "collapse", "injury", "unsafe", "harassment", "theft"],
    "High": ["leak", "no water", "power cut", "broken", "not working", "blocked",
             "overflow", "stuck", "lift", "no electricity"],
    "Low": ["paint", "poster", "suggestion", "dusty", "minor", "stain"],
}


def now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


# ---------- security ----------
def _hash(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 100_000).hex()


# ---------- setup ----------
def init_db():
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    with get_conn() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            salt TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'student',
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS issues (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id),
            title TEXT NOT NULL,
            category TEXT NOT NULL,
            location TEXT NOT NULL,
            description TEXT NOT NULL,
            priority TEXT NOT NULL DEFAULT 'Medium',
            status TEXT NOT NULL DEFAULT 'Open',
            assigned_to TEXT,
            image_path TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            resolved_at TEXT
        );
        CREATE TABLE IF NOT EXISTS issue_updates (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            issue_id INTEGER NOT NULL REFERENCES issues(id) ON DELETE CASCADE,
            author_id INTEGER NOT NULL REFERENCES users(id),
            message TEXT,
            old_status TEXT,
            new_status TEXT,
            created_at TEXT NOT NULL
        );
        """)
    if not c_exists("SELECT 1 FROM users WHERE role='admin'"):
        create_user("Campus Admin", "admin@campus.edu", "admin123", role="admin")


def c_exists(sql, params=()):
    with get_conn() as c:
        return c.execute(sql, params).fetchone() is not None


# ---------- users ----------
def create_user(name, email, password, role="student"):
    salt = secrets.token_hex(16)
    try:
        with get_conn() as c:
            c.execute(
                "INSERT INTO users (name, email, password_hash, salt, role, created_at) "
                "VALUES (?,?,?,?,?,?)",
                (name.strip(), email.strip().lower(), _hash(password, salt), salt, role, now()))
        return True
    except sqlite3.IntegrityError:
        return False


def authenticate(email, password):
    with get_conn() as c:
        row = c.execute("SELECT * FROM users WHERE email=?", (email.strip().lower(),)).fetchone()
    if row and secrets.compare_digest(row["password_hash"], _hash(password, row["salt"])):
        return dict(row)
    return None


# ---------- smart helpers ----------
def suggest_priority(title: str, description: str) -> str:
    text = f"{title} {description}".lower()
    for level in ("Critical", "High", "Low"):
        if any(k in text for k in PRIORITY_KEYWORDS[level]):
            return level
    return "Medium"


def find_similar(category, location, title, limit=3):
    """Return active issues in the same category that look like duplicates."""
    with get_conn() as c:
        rows = c.execute(
            "SELECT id, title, location, status FROM issues "
            "WHERE category=? AND status IN ('Open','In Progress')", (category,)).fetchall()
    scored = []
    for r in rows:
        loc = SequenceMatcher(None, location.lower(), r["location"].lower()).ratio()
        ttl = SequenceMatcher(None, title.lower(), r["title"].lower()).ratio()
        score = 0.6 * loc + 0.4 * ttl
        if score >= 0.6:
            scored.append((score, dict(r)))
    scored.sort(key=lambda x: -x[0])
    return [r for _, r in scored[:limit]]


def is_overdue(row) -> bool:
    if row["status"] not in ACTIVE_STATUSES:
        return False
    created = datetime.strptime(row["created_at"], "%Y-%m-%d %H:%M:%S")
    return (datetime.now() - created).total_seconds() / 3600 > SLA_HOURS.get(row["priority"], 168)


# ---------- issues ----------
def create_issue(user_id, title, category, location, description, priority, image_path=None):
    ts = now()
    with get_conn() as c:
        cur = c.execute(
            "INSERT INTO issues (user_id,title,category,location,description,priority,"
            "image_path,created_at,updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (user_id, title.strip(), category, location.strip(), description.strip(),
             priority, image_path, ts, ts))
        issue_id = cur.lastrowid
        c.execute("INSERT INTO issue_updates (issue_id,author_id,message,old_status,new_status,created_at) "
                  "VALUES (?,?,?,?,?,?)", (issue_id, user_id, "Issue reported", None, "Open", ts))
    return issue_id


def get_issues(user_id=None, statuses=None, categories=None, priorities=None, search=None):
    sql = ("SELECT i.*, u.name AS reporter, u.email AS reporter_email FROM issues i "
           "JOIN users u ON u.id = i.user_id WHERE 1=1")
    params = []
    if user_id:
        sql += " AND i.user_id=?"; params.append(user_id)
    for col, vals in (("i.status", statuses), ("i.category", categories), ("i.priority", priorities)):
        if vals:
            sql += f" AND {col} IN ({','.join('?' * len(vals))})"; params += list(vals)
    if search:
        sql += " AND (i.title LIKE ? OR i.description LIKE ? OR i.location LIKE ?)"
        params += [f"%{search}%"] * 3
    sql += " ORDER BY i.created_at DESC"
    with get_conn() as c:
        return [dict(r) for r in c.execute(sql, params).fetchall()]


def get_issue(issue_id):
    with get_conn() as c:
        r = c.execute("SELECT i.*, u.name AS reporter FROM issues i JOIN users u ON u.id=i.user_id "
                      "WHERE i.id=?", (issue_id,)).fetchone()
    return dict(r) if r else None


def get_updates(issue_id):
    with get_conn() as c:
        return [dict(r) for r in c.execute(
            "SELECT t.*, u.name AS author, u.role FROM issue_updates t JOIN users u ON u.id=t.author_id "
            "WHERE t.issue_id=? ORDER BY t.created_at, t.id", (issue_id,)).fetchall()]


def add_comment(issue_id, author_id, message):
    with get_conn() as c:
        c.execute("INSERT INTO issue_updates (issue_id,author_id,message,created_at) VALUES (?,?,?,?)",
                  (issue_id, author_id, message.strip(), now()))


def update_issue(issue_id, admin_id, status, priority, assigned_to, note):
    issue = get_issue(issue_id)
    ts = now()
    resolved_at = ts if status in ("Resolved", "Closed") else None
    with get_conn() as c:
        c.execute("UPDATE issues SET status=?, priority=?, assigned_to=?, updated_at=?, resolved_at=? "
                  "WHERE id=?", (status, priority, assigned_to.strip() or None, ts, resolved_at, issue_id))
        changes = []
        if issue["status"] != status:
            changes.append(f"Status: {issue['status']} → {status}")
        if issue["priority"] != priority:
            changes.append(f"Priority: {issue['priority']} → {priority}")
        if (issue["assigned_to"] or "") != assigned_to.strip():
            changes.append(f"Assigned to: {assigned_to.strip() or 'nobody'}")
        message = " | ".join(changes + ([note.strip()] if note.strip() else []))
        if message:
            c.execute("INSERT INTO issue_updates (issue_id,author_id,message,old_status,new_status,created_at) "
                      "VALUES (?,?,?,?,?,?)",
                      (issue_id, admin_id, message, issue["status"], status, ts))


def delete_issue(issue_id):
    issue = get_issue(issue_id)
    with get_conn() as c:
        c.execute("DELETE FROM issues WHERE id=?", (issue_id,))
    if issue and issue["image_path"] and os.path.exists(issue["image_path"]):
        os.remove(issue["image_path"])


def save_upload(uploaded_file) -> str:
    ext = os.path.splitext(uploaded_file.name)[1].lower() or ".png"
    path = os.path.join(UPLOAD_DIR, f"{secrets.token_hex(8)}{ext}")
    with open(path, "wb") as f:
        f.write(uploaded_file.getbuffer())
    return path
