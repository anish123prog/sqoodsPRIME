import io
import os
import re
import json
import time
import random
import sqlite3
import hashlib
import urllib.parse
import urllib.request
from datetime import datetime
from PIL import Image
import streamlit as st
import streamlit.components.v1 as components
from google import genai
from google.genai import types
from google.genai.errors import APIError

st.set_page_config(page_title="SQOODS PRIME", page_icon=":material/bolt:", layout="centered")

MAX_IMAGE_SIDE = 1280
DB_PATH = "sqoods_prime.db"

STUDY_MODES = {
    "Friendly & Deep": (
        "Act like a warm, thoughtful, down-to-earth friend and everyday sounding board. "
        "Chat naturally about daily life, personal interests, family situations, and practical "
        "personal budgeting or money questions without sounding like a textbook or lecture. "
        "Give clear, practical, realistic help, ask gentle clarifying questions when useful, "
        "and keep the tone supportive and human."
    ),
    "Professor Rigor": (
        "Adopt a formal university professor persona. Do NOT use casual chatty filler, small talk, or emojis. "
        "Use rigorous academic terminology, formal definitions, LaTeX equations/derivations, "
        "boundary conditions, and theoretical justification."
    ),
    "Step-by-Step Tutor": (
        "Format your ENTIRE response as clearly numbered sequential steps (Step 1, Step 2, Step 3...). "
        "Explain why each step is taken, verify intermediate results, and end with one short check-yourself question."
    ),
    "Exam Cram & Mnemonics": (
        "Deliver ultra-concise, high-yield exam revision notes ONLY—do NOT write long paragraphs. "
        "Include bold key definitions, a dedicated **Mnemonic** section, a **Common Exam Traps** bullet list, "
        "and essential formulas."
    ),
}

MODE_TEMPERATURES = {
    "Friendly & Deep": 0.7,
    "Professor Rigor": 0.4,
    "Step-by-Step Tutor": 0.5,
    "Exam Cram & Mnemonics": 0.4,
}

# --- SPACIOUS EXECUTIVE UI POLISH + ROTATING THINKING RING ---
st.markdown(
    """
    <style>
        .block-container {
            padding-top: 2rem;
            padding-bottom: 5.5rem;
            max-width: 760px;
        }
        [data-testid="stSidebar"] .block-container {
            padding-top: 1.5rem;
            padding-bottom: 2rem;
        }
        .stChatMessage {
            border-radius: 14px;
            padding: 0.45rem 0.65rem;
            margin-bottom: 0.5rem;
        }
        div[data-testid="stVerticalBlock"] > div:has(> div[data-testid="stHorizontalBlock"]) {
            margin-bottom: 0.25rem;
        }
        .hero-greeting-box {
            padding: 2.25rem 1.25rem 1.75rem 1.25rem;
            text-align: center;
            border-radius: 18px;
            background: linear-gradient(135deg, rgba(37,99,235,0.08), rgba(14,165,233,0.05));
            border: 1px solid rgba(148,163,184,0.24);
            margin: 1rem 0 1.25rem 0;
        }
        .hero-greeting-title {
            font-size: 1.65rem;
            font-weight: 800;
            letter-spacing: 0.04em;
            line-height: 1.3;
            margin-bottom: 0.35rem;
        }
        .hero-greeting-sub {
            font-size: 0.92rem;
            opacity: 0.75;
        }
        @keyframes sqoods-spin {
            0% { transform: rotate(0deg); }
            100% { transform: rotate(360deg); }
        }
        @keyframes sqoods-pulse {
            0%, 100% { opacity: 0.78; }
            50% { opacity: 1; }
        }
        .sqoods-thinking-card {
            display: inline-flex;
            align-items: center;
            gap: 14px;
            padding: 12px 18px;
            border-radius: 14px;
            background: rgba(15, 23, 42, 0.04);
            border: 1px solid rgba(148, 163, 184, 0.28);
            margin: 6px 0 10px 0;
        }
        .sqoods-color-ring {
            width: 26px;
            height: 26px;
            border-radius: 50%;
            background: conic-gradient(
                from 0deg,
                #3b82f6,
                #06b6d4,
                #10b981,
                #f59e0b,
                #ec4899,
                #8b5cf6,
                #3b82f6
            );
            -webkit-mask: radial-gradient(farthest-side, transparent calc(100% - 4px), #000 0);
            mask: radial-gradient(farthest-side, transparent calc(100% - 4px), #000 0);
            animation: sqoods-spin 0.85s linear infinite;
            flex-shrink: 0;
        }
        .sqoods-thinking-text {
            font-size: 0.92rem;
            font-weight: 600;
            letter-spacing: 0.02em;
            animation: sqoods-pulse 1.5s ease-in-out infinite;
        }
        @media (max-width: 640px) {
            .block-container {
                padding-top: 1.25rem;
                padding-left: 1rem;
                padding-right: 1rem;
            }
            h1 {
                font-size: 1.5rem !important;
            }
            .hero-greeting-title {
                font-size: 1.3rem !important;
            }
        }
    </style>
    """,
    unsafe_allow_html=True,
)


# --- SECRET LOADER HELPER ---
def get_clean_secret(name: str, strip_spaces: bool = True) -> str:
    raw = None
    try:
        if name in st.secrets:
            raw = st.secrets[name]
    except Exception:
        pass
    if not raw:
        raw = os.environ.get(name, "")
    cleaned = str(raw).replace("\n", "").replace("\r", "").strip("'").strip('"')
    if strip_spaces:
        cleaned = cleaned.replace(" ", "")
    if "=" in cleaned:
        cleaned = cleaned.split("=")[-1]
    return cleaned.strip()


ADMIN_USER = get_clean_secret("ADMIN_USERNAME", strip_spaces=False).lower()
ADMIN_PASS = get_clean_secret("ADMIN_PASSWORD", strip_spaces=False)
OWNER_KEY = get_clean_secret("OWNER_KEY", strip_spaces=False)


# --- DATABASE (STREAMLIT STORAGE SQLITE) HELPERS ---
def get_conn():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            display_name TEXT NOT NULL DEFAULT '',
            password_hash TEXT NOT NULL,
            salt TEXT NOT NULL,
            last_login TEXT,
            is_active INTEGER NOT NULL DEFAULT 1,
            daily_count INTEGER NOT NULL DEFAULT 0,
            daily_date TEXT NOT NULL DEFAULT ''
        )
        """
    )
    for alter_sql in [
        "ALTER TABLE users ADD COLUMN display_name TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE users ADD COLUMN last_login TEXT",
        "ALTER TABLE users ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1",
        "ALTER TABLE users ADD COLUMN daily_count INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE users ADD COLUMN daily_date TEXT NOT NULL DEFAULT ''",
    ]:
        try:
            cur.execute(alter_sql)
        except sqlite3.OperationalError:
            pass

    cur.execute(
        """
        CREATE TABLE IF NOT EXISTS user_chats (
            username TEXT PRIMARY KEY,
            sessions_json TEXT NOT NULL,
            current_idx INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    conn.commit()
    conn.close()


def hash_password(password: str, salt: str) -> str:
    return hashlib.sha256(f"{salt}:{password}".encode("utf-8")).hexdigest()


def now_timestamp() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def today_str() -> str:
    return datetime.now().strftime("%Y-%m-%d")


def ensure_owner_account():
    """Auto-create or sync the owner account from Streamlit Secrets on startup."""
    if not ADMIN_USER or not ADMIN_PASS:
        return
    salt = os.urandom(16).hex()
    pw_hash = hash_password(ADMIN_PASS, salt)
    ts = now_timestamp()
    today = today_str()
    default_owner_name = ADMIN_USER.title()

    conn = get_conn()
    cur = conn.cursor()
    cur.execute("SELECT id, display_name FROM users WHERE username = ?", (ADMIN_USER,))
    row = cur.fetchone()
    if row:
        existing_name = (row["display_name"] or "").strip() or default_owner_name
        cur.execute(
            "UPDATE users SET password_hash = ?, salt = ?, is_active = 1, display_name = ? WHERE username = ?",
            (pw_hash, salt, existing_name, ADMIN_USER),
        )
    else:
        cur.execute(
            """
            INSERT INTO users (username, display_name, password_hash, salt, last_login, is_active, daily_count, daily_date)
            VALUES (?, ?, ?, ?, ?, 1, 0, ?)
            """,
            (ADMIN_USER, default_owner_name, pw_hash, salt, ts, today),
        )
        default_sessions = [{"title": "Chat 1", "pinned": False, "messages": []}]
        cur.execute(
            "INSERT OR IGNORE INTO user_chats (username, sessions_json, current_idx) VALUES (?, ?, 0)",
            (ADMIN_USER, json.dumps(default_sessions)),
        )
    conn.commit()
    conn.close()


def get_display_name(username: str) -> str:
    if not username:
        return ""
    if username == "dev_tester":
        return "Developer"
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("SELECT display_name FROM users WHERE username = ?", (username.lower(),))
    row = cur.fetchone()
    conn.close()
    if not row:
        return ""
    return (row["display_name"] or "").strip()


def set_display_name(username: str, new_name: str):
    clean_name = new_name.strip()[:32]
    if not clean_name:
        return
    if username == "dev_tester":
        st.session_state.dev_display_name = clean_name
        return
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        "UPDATE users SET display_name = ? WHERE username = ?",
        (clean_name, username.lower()),
    )
    conn.commit()
    conn.close()


def register_user(username: str, password: str) -> tuple[bool, str]:
    clean_user = username.strip().lower()
    if len(clean_user) < 3:
        return False, "Username must be at least 3 characters."
    if len(password) < 4:
        return False, "Password must be at least 4 characters."

    salt = os.urandom(16).hex()
    pw_hash = hash_password(password, salt)
    ts = now_timestamp()
    today = today_str()

    conn = get_conn()
    cur = conn.cursor()
    try:
        cur.execute(
            """
            INSERT INTO users (username, display_name, password_hash, salt, last_login, is_active, daily_count, daily_date)
            VALUES (?, '', ?, ?, ?, 1, 0, ?)
            """,
            (clean_user, pw_hash, salt, ts, today),
        )
        default_sessions = [{"title": "Chat 1", "pinned": False, "messages": []}]
        cur.execute(
            "INSERT OR IGNORE INTO user_chats (username, sessions_json, current_idx) VALUES (?, ?, 0)",
            (clean_user, json.dumps(default_sessions)),
        )
        conn.commit()
        return True, "Account created."
    except sqlite3.IntegrityError:
        return False, "Username already exists."
    finally:
        conn.close()


def authenticate_user(username: str, password: str) -> tuple[bool, str]:
    clean_user = username.strip().lower()
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        "SELECT password_hash, salt, is_active FROM users WHERE username = ?",
        (clean_user,),
    )
    row = cur.fetchone()

    if not row:
        conn.close()
        return False, "Account not found."

    if int(row["is_active"] if row["is_active"] is not None else 1) == 0:
        conn.close()
        return False, "This account has been disabled by the administrator."

    if hash_password(password, row["salt"]) == row["password_hash"]:
        cur.execute("UPDATE users SET last_login = ? WHERE username = ?", (now_timestamp(), clean_user))
        conn.commit()
        conn.close()
        return True, "Authenticated."

    conn.close()
    return False, "Invalid password."


def is_user_active(username: str) -> bool:
    if not username or username == "dev_tester":
        return True
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("SELECT is_active FROM users WHERE username = ?", (username.lower(),))
    row = cur.fetchone()
    conn.close()
    if not row:
        return True
    return int(row["is_active"] if row["is_active"] is not None else 1) == 1


def check_user_allowed(username: str, is_owner_user: bool) -> tuple[bool, str]:
    """Allow unlimited messages inside SQOODS PRIME for all active users."""
    if is_owner_user or username == "dev_tester":
        return True, ""

    if not is_user_active(username):
        return False, "Your account is currently disabled."

    return True, ""


def set_user_active_status(username: str, active: bool):
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        "UPDATE users SET is_active = ? WHERE username = ?",
        (1 if active else 0, username.lower()),
    )
    conn.commit()
    conn.close()


def count_user_total_messages(username: str) -> int:
    sessions, _ = load_user_chats(username)
    total = 0
    for s in sessions:
        total += len(s.get("messages", []))
    return total


def get_all_users_admin() -> list[dict]:
    """Fetch all registered users with status and total messages (admin only)."""
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        "SELECT username, display_name, last_login, is_active FROM users ORDER BY last_login DESC, id DESC"
    )
    rows = cur.fetchall()
    conn.close()

    results = []
    for r in rows:
        uname = r["username"]
        active_flag = int(r["is_active"] if r["is_active"] is not None else 1) == 1
        results.append({
            "username": uname,
            "name": (r["display_name"] or "-"),
            "status": "Active" if active_flag else "Disabled",
            "is_active": active_flag,
            "limit": "Unlimited",
            "total_msgs": count_user_total_messages(uname),
            "last_login": r["last_login"] or "Never",
        })
    return results


def serialize_sessions(sessions: list) -> list:
    serializable = []
    for s in sessions:
        s_msgs = []
        for m in s.get("messages", []):
            imgs_clean = []
            for img in m.get("images", []):
                imgs_clean.append({
                    "name": img.get("name", "Image"),
                    "mime_type": img.get("mime_type", "image/jpeg"),
                    "bytes_hex": img["bytes"].hex() if isinstance(img.get("bytes"), (bytes, bytearray)) else "",
                })
            s_msgs.append({
                "role": m["role"],
                "content": m.get("content", ""),
                "images": imgs_clean,
            })
        serializable.append({
            "title": s.get("title", "Chat"),
            "pinned": bool(s.get("pinned", False)),
            "messages": s_msgs,
        })
    return serializable


def deserialize_sessions(raw_sessions: list) -> list:
    restored = []
    for s in raw_sessions:
        r_msgs = []
        for m in s.get("messages", []):
            r_imgs = []
            for img in m.get("images", []):
                hex_str = img.get("bytes_hex", "")
                r_imgs.append({
                    "name": img.get("name", "Image"),
                    "mime_type": img.get("mime_type", "image/jpeg"),
                    "bytes": bytes.fromhex(hex_str) if hex_str else b"",
                })
            r_msgs.append({
                "role": m["role"],
                "content": m.get("content", ""),
                "images": r_imgs,
            })
        restored.append({
            "title": s.get("title", "Chat"),
            "pinned": bool(s.get("pinned", False)),
            "messages": r_msgs,
        })
    return restored if restored else [{"title": "Chat 1", "pinned": False, "messages": []}]


def save_user_chats(username: str, sessions: list, current_idx: int):
    if not username:
        return
    serializable_sessions = serialize_sessions(sessions)
    conn = get_conn()
    cur = conn.cursor()
    cur.execute(
        """
        INSERT INTO user_chats (username, sessions_json, current_idx)
        VALUES (?, ?, ?)
        ON CONFLICT(username) DO UPDATE SET
            sessions_json = excluded.sessions_json,
            current_idx = excluded.current_idx
        """,
        (username, json.dumps(serializable_sessions), current_idx),
    )
    conn.commit()
    conn.close()


def load_user_chats(username: str) -> tuple[list, int]:
    conn = get_conn()
    cur = conn.cursor()
    cur.execute("SELECT sessions_json, current_idx FROM user_chats WHERE username = ?", (username,))
    row = cur.fetchone()
    conn.close()

    if not row:
        return [{"title": "Chat 1", "pinned": False, "messages": []}], 0

    restored_sessions = deserialize_sessions(json.loads(row["sessions_json"]))
    idx = min(max(0, int(row["current_idx"])), len(restored_sessions) - 1)
    return restored_sessions, idx


def sort_sessions_keep_active(sessions: list, active_idx: int) -> tuple[list, int]:
    """Keep pinned chats at the top while preserving the active session index."""
    active_obj = sessions[active_idx]
    pinned = [s for s in sessions if s.get("pinned")]
    unpinned = [s for s in sessions if not s.get("pinned")]
    ordered = pinned + unpinned
    new_idx = ordered.index(active_obj)
    return ordered, new_idx


def is_study_or_info_turn(messages_list: list, assistant_idx: int) -> bool:
    """Show Simpler / Quiz Me / Key Points ONLY on genuine academic or study turns."""
    if assistant_idx < 0 or assistant_idx >= len(messages_list):
        return False

    assistant_text = (messages_list[assistant_idx].get("content") or "").strip()
    if len(assistant_text) < 80:
        return False

    user_prompt = ""
    has_images = False
    for j in range(assistant_idx - 1, -1, -1):
        if messages_list[j]["role"] == "user":
            user_prompt = (messages_list[j].get("content") or "").strip().lower()
            has_images = bool(messages_list[j].get("images"))
            break

    if has_images:
        return True

    clean_q = re.sub(r"[^\w\s']", " ", user_prompt).strip()
    if not clean_q:
        return False

    casual_or_personal_patterns = [
        r"\b(your|ur)\s+name\b",
        r"\bwhat\s+is\s+my\s+name\b",
        r"\bwho\s+(are|r)\s+(you|u)\b",
        r"\bwho\s+(made|created|built)\s+(you|u)\b",
        r"\bhow\s+(are|r)\s+(you|u)\b",
        r"^(hi|hello|hey|hii|yo|sup|thanks|thank you|bye|goodbye)\b",
        r"\b(family|mom|mother|dad|father|sister|brother|parents|relatives|home|relationship|friend)\b",
        r"\b(budget|saving|savings|salary|expense|expenses|pocket money|allowance|grocery|groceries|rent|emi|loan|invest|finance|financial|money)\b",
    ]
    for pat in casual_or_personal_patterns:
        if re.search(pat, clean_q):
            return False

    study_keywords = [
        r"\bdefine\b", r"\bdefinition\b", r"\bexplain\b", r"\bwhat\s+is\b",
        r"\bwhat\s+are\b", r"\bwhy\s+is\b", r"\bwhy\s+are\b", r"\bwhy\s+does\b",
        r"\bhow\s+does\b", r"\bdifference\s+between\b",
        r"\bcompare\b", r"\bformula\b", r"\bequation\b", r"\blaw\b",
        r"\bprinciple\b", r"\btheorem\b", r"\breaction\b", r"\bprocess\b",
        r"\bsolve\b", r"\bcalculate\b", r"\bderive\b", r"\bexample\b",
        r"\bsummary\b", r"\bnotes\b", r"\bchapter\b", r"\btopic\b",
        r"\bconcept\b", r"\bhcl\b", r"\bacid\b", r"\bbase\b",
    ]
    return any(re.search(k, clean_q) for k in study_keywords)


init_db()
ensure_owner_account()

# --- SESSION STATE INITIALIZATION ---
if "auth_user" not in st.session_state:
    st.session_state.auth_user = None
if "sessions" not in st.session_state:
    st.session_state.sessions = [{"title": "Chat 1", "pinned": False, "messages": []}]
if "current_session_idx" not in st.session_state:
    st.session_state.current_session_idx = 0
if "input_counter" not in st.session_state:
    st.session_state.input_counter = 0
if "renaming_idx" not in st.session_state:
    st.session_state.renaming_idx = None
if "show_restore" not in st.session_state:
    st.session_state.show_restore = False
if "edit_name_mode" not in st.session_state:
    st.session_state.edit_name_mode = False
if "dev_display_name" not in st.session_state:
    st.session_state.dev_display_name = "Developer"
if "admin_mode" not in st.session_state:
    st.session_state.admin_mode = False
if "study_mode" not in st.session_state or st.session_state.study_mode not in STUDY_MODES:
    st.session_state.study_mode = "Friendly & Deep"
if "chat_search_query" not in st.session_state:
    st.session_state.chat_search_query = ""
if "trigger_regenerate" not in st.session_state:
    st.session_state.trigger_regenerate = False
if "quick_followup" not in st.session_state:
    st.session_state.quick_followup = ""
if "greeting_idx" not in st.session_state:
    st.session_state.greeting_idx = random.choice([0, 1])

# --- OWNER SECRET URL SHORTCUT (?owner=YOUR_OWNER_KEY) ---
if not st.session_state.auth_user and OWNER_KEY and ADMIN_USER:
    provided_owner_key = str(st.query_params.get("owner", "")).strip()
    if provided_owner_key and provided_owner_key == OWNER_KEY:
        ensure_owner_account()
        st.session_state.auth_user = ADMIN_USER
        st.session_state.edit_name_mode = False
        st.session_state.admin_mode = False
        loaded_s, loaded_i = load_user_chats(ADMIN_USER)
        st.session_state.sessions = loaded_s
        st.session_state.current_session_idx = loaded_i
        st.query_params.clear()
        st.rerun()

# --- DEV QUERY-PARAM BYPASS (?dev=1) ---
if not st.session_state.auth_user and st.query_params.get("dev") == "1":
    st.session_state.auth_user = "dev_tester"
    st.session_state.edit_name_mode = False
    loaded_s, loaded_i = load_user_chats("dev_tester")
    st.session_state.sessions = loaded_s
    st.session_state.current_session_idx = loaded_i
    st.rerun()

# --- 1. MANDATORY STARTUP ACCOUNT GATE ---
if not st.session_state.auth_user:
    st.markdown(
        "<style>[data-testid='stSidebar'], [data-testid='stSidebarCollapseButton'] {display: none !important;}</style>",
        unsafe_allow_html=True,
    )
    st.title(":material/bolt: SQOODS PRIME")
    st.caption("Created by Anish Shaikh • Sign in or create an account to continue")
    st.markdown("<div style='height: 10px;'></div>", unsafe_allow_html=True)

    tab_in, tab_up = st.tabs([":material/login: Sign In", ":material/person_add: Register"])

    with tab_in:
        st.markdown("<div style='height: 8px;'></div>", unsafe_allow_html=True)
        with st.form("login_form", border=False):
            in_user = st.text_input("Username", key="start_login_user")
            in_pass = st.text_input("Password", type="password", key="start_login_pass")
            st.markdown("<div style='height: 8px;'></div>", unsafe_allow_html=True)
            submitted_in = st.form_submit_button(":material/login: Sign In", use_container_width=True, type="primary")
        if submitted_in:
            ok, msg = authenticate_user(in_user, in_pass)
            if ok:
                clean_u = in_user.strip().lower()
                st.session_state.auth_user = clean_u
                st.session_state.edit_name_mode = False
                st.session_state.admin_mode = False
                loaded_s, loaded_i = load_user_chats(clean_u)
                st.session_state.sessions = loaded_s
                st.session_state.current_session_idx = loaded_i
                st.rerun()
            else:
                st.error(msg)

    with tab_up:
        st.markdown("<div style='height: 8px;'></div>", unsafe_allow_html=True)
        with st.form("register_form", border=False):
            up_user = st.text_input("Choose a Username", key="start_reg_user")
            up_pass = st.text_input("Create Password", type="password", key="start_reg_pass")
            st.caption("By registering, you agree that chats may be reviewed by the app owner for moderation and quality.")
            st.markdown("<div style='height: 4px;'></div>", unsafe_allow_html=True)
            submitted_up = st.form_submit_button(":material/person_add: Create Account", use_container_width=True, type="primary")
        if submitted_up:
            ok, msg = register_user(up_user, up_pass)
            if ok:
                clean_u = up_user.strip().lower()
                st.session_state.auth_user = clean_u
                st.session_state.edit_name_mode = False
                st.session_state.admin_mode = False
                st.session_state.sessions = [{"title": "Chat 1", "pinned": False, "messages": []}]
                st.session_state.current_session_idx = 0
                st.rerun()
            else:
                st.error(msg)

    st.stop()

is_owner = bool(ADMIN_USER) and (st.session_state.auth_user == ADMIN_USER)

if not is_owner and not is_user_active(st.session_state.auth_user):
    st.error("Your account has been disabled by the administrator.")
    if st.button(":material/logout: Sign Out"):
        st.session_state.auth_user = None
        st.rerun()
    st.stop()

# --- 2. POST-LOGIN DISPLAY NAME PROMPT ---
user_display_name = (
    st.session_state.dev_display_name
    if st.session_state.auth_user == "dev_tester"
    else get_display_name(st.session_state.auth_user)
)
if not user_display_name:
    st.markdown(
        "<style>[data-testid='stSidebar'], [data-testid='stSidebarCollapseButton'] {display: none !important;}</style>",
        unsafe_allow_html=True,
    )
    st.title(":material/bolt: SQOODS PRIME")
    st.subheader("Welcome! What should we call you?")
    st.caption(f"Signed in as `{st.session_state.auth_user}` • Enter your preferred display name for personalized greetings.")

    with st.form("display_name_form", border=True):
        chosen_name = st.text_input(
            "Your Name",
            placeholder="e.g., Anish, Riya, Alex...",
            max_chars=32,
        )
        save_name_btn = st.form_submit_button(":material/arrow_forward: Continue to SQOODS PRIME", use_container_width=True, type="primary")
    if save_name_btn:
        if len(chosen_name.strip()) < 2:
            st.warning("Please enter at least 2 characters for your name.")
        else:
            set_display_name(st.session_state.auth_user, chosen_name)
            st.rerun()
    st.stop()

# --- 3. SIDEBAR ---
st.sidebar.title(":material/bolt: SQOODS PRIME")
st.sidebar.caption(f":material/account_circle: {user_display_name}" + (" (Owner)" if is_owner else ""))
st.sidebar.caption(f"`{st.session_state.auth_user}`")

if st.sidebar.button(":material/edit: Edit Name", key="sidebar_edit_name_btn", use_container_width=True):
    st.session_state.edit_name_mode = not st.session_state.edit_name_mode
    st.rerun()

if st.session_state.edit_name_mode:
    with st.sidebar.form("sidebar_edit_name_form", clear_on_submit=False):
        updated_name = st.text_input(
            "Display Name",
            value=user_display_name,
            max_chars=32,
            label_visibility="collapsed",
        )
        en_c1, en_c2 = st.columns(2, gap="small")
        with en_c1:
            save_en = st.form_submit_button(":material/check: Save", use_container_width=True, type="primary")
        with en_c2:
            cancel_en = st.form_submit_button(":material/close:", use_container_width=True)

    if save_en:
        if len(updated_name.strip()) < 2:
            st.sidebar.warning("Enter at least 2 characters.")
        else:
            set_display_name(st.session_state.auth_user, updated_name)
            st.session_state.edit_name_mode = False
            st.rerun()
    if cancel_en:
        st.session_state.edit_name_mode = False
        st.rerun()

if not is_owner and st.session_state.auth_user != "dev_tester":
    st.sidebar.caption(":material/all_inclusive: Messages: Unlimited")

st.sidebar.markdown("<div style='height: 8px;'></div>", unsafe_allow_html=True)

if is_owner:
    admin_btn_label = ":material/chat: Back to My Chat" if st.session_state.admin_mode else ":material/admin_panel_settings: Admin Users & Chats"
    if st.sidebar.button(admin_btn_label, use_container_width=True, type="primary" if not st.session_state.admin_mode else "secondary"):
        st.session_state.admin_mode = not st.session_state.admin_mode
        st.rerun()
    st.sidebar.markdown("<div style='height: 6px;'></div>", unsafe_allow_html=True)

top_s1, top_s2 = st.sidebar.columns(2, gap="small")
with top_s1:
    if st.button(":material/add:", use_container_width=True, help="New Chat"):
        st.session_state.admin_mode = False
        st.session_state.greeting_idx = 1 - st.session_state.greeting_idx
        st.session_state.sessions.append({"title": f"Chat {len(st.session_state.sessions) + 1}", "pinned": False, "messages": []})
        st.session_state.current_session_idx = len(st.session_state.sessions) - 1
        st.session_state.sessions, st.session_state.current_session_idx = sort_sessions_keep_active(
            st.session_state.sessions, st.session_state.current_session_idx
        )
        save_user_chats(st.session_state.auth_user, st.session_state.sessions, st.session_state.current_session_idx)
        st.rerun()

with top_s2:
    if st.button(":material/logout:", use_container_width=True, help="Sign Out"):
        save_user_chats(
            st.session_state.auth_user,
            st.session_state.sessions,
            st.session_state.current_session_idx,
        )
        st.session_state.auth_user = None
        st.session_state.edit_name_mode = False
        st.session_state.admin_mode = False
        st.session_state.sessions = [{"title": "Chat 1", "pinned": False, "messages": []}]
        st.session_state.current_session_idx = 0
        st.session_state.renaming_idx = None
        st.session_state.show_restore = False
        st.rerun()

st.sidebar.markdown("<div style='height: 4px;'></div>", unsafe_allow_html=True)
util_s1, util_s2, util_s3 = st.sidebar.columns(3, gap="small")
with util_s1:
    backup_payload = json.dumps({
        "user": st.session_state.auth_user,
        "sessions": serialize_sessions(st.session_state.sessions),
    })
    st.download_button(
        label=":material/cloud_download:",
        data=backup_payload,
        file_name=f"sqoods_{st.session_state.auth_user}_backup.json",
        mime="application/json",
        help="Backup Chats",
        use_container_width=True,
    )

with util_s2:
    if st.button(":material/cloud_upload:", use_container_width=True, help="Restore Backup"):
        st.session_state.show_restore = not st.session_state.show_restore
        st.rerun()

with util_s3:
    if st.button(":material/delete_sweep:", use_container_width=True, help="Clear All Chats"):
        st.session_state.sessions = [{"title": "Chat 1", "pinned": False, "messages": []}]
        st.session_state.current_session_idx = 0
        st.session_state.renaming_idx = None
        save_user_chats(st.session_state.auth_user, st.session_state.sessions, st.session_state.current_session_idx)
        st.rerun()

if st.session_state.show_restore:
    st.sidebar.markdown("<div style='height: 6px;'></div>", unsafe_allow_html=True)
    backup_file = st.sidebar.file_uploader("JSON", type=["json"], label_visibility="collapsed", key="restore_uploader")
    if backup_file is not None:
        try:
            parsed = json.loads(backup_file.getvalue().decode("utf-8"))
            restored = deserialize_sessions(parsed.get("sessions", []))
            st.session_state.sessions = restored
            st.session_state.current_session_idx = 0
            st.session_state.show_restore = False
            save_user_chats(st.session_state.auth_user, st.session_state.sessions, st.session_state.current_session_idx)
            st.rerun()
        except Exception:
            st.sidebar.error("Invalid backup file.")

st.sidebar.divider()

st.sidebar.text_input(
    "Search chats",
    placeholder="Filter chats...",
    key="chat_search_query",
    label_visibility="collapsed",
)
search_term = st.session_state.chat_search_query.strip().lower()

visible_indices = []
for real_idx, s in enumerate(st.session_state.sessions):
    if not search_term:
        visible_indices.append(real_idx)
    else:
        title_match = search_term in (s.get("title") or "").lower()
        body_match = any(search_term in (m.get("content") or "").lower() for m in s.get("messages", []))
        if title_match or body_match:
            visible_indices.append(real_idx)

if not visible_indices:
    st.sidebar.caption("No matching chats found.")

for idx in visible_indices:
    session = st.session_state.sessions[idx]
    is_active = (idx == st.session_state.current_session_idx) and not st.session_state.admin_mode
    is_pinned = bool(session.get("pinned", False))

    if st.session_state.renaming_idx == idx:
        r_col1, r_col2 = st.sidebar.columns([4.5, 1], gap="small")
        with r_col1:
            new_title = st.text_input(
                "Title",
                value=session["title"],
                key=f"rename_input_{idx}",
                label_visibility="collapsed",
            )
        with r_col2:
            if st.button(":material/check:", key=f"save_rename_{idx}", help="Save", use_container_width=True):
                clean_title = new_title.strip()
                if clean_title:
                    session["title"] = clean_title[:40]
                    save_user_chats(st.session_state.auth_user, st.session_state.sessions, st.session_state.current_session_idx)
                st.session_state.renaming_idx = None
                st.rerun()
    else:
        c_main, c_menu = st.sidebar.columns([5.2, 1], gap="small")
        lead_icon = ":material/keep:" if is_pinned else (":material/chat:" if is_active else ":material/chat_bubble_outline:")
        with c_main:
            if st.button(f"{lead_icon} {session['title']}", key=f"chat_btn_{idx}", use_container_width=True):
                st.session_state.admin_mode = False
                st.session_state.current_session_idx = idx
                save_user_chats(st.session_state.auth_user, st.session_state.sessions, st.session_state.current_session_idx)
                st.rerun()

        with c_menu:
            with st.popover(":material/more_horiz:", use_container_width=True):
                if st.button(
                    ":material/keep_off: Unpin" if is_pinned else ":material/keep: Pin",
                    key=f"pop_pin_{idx}",
                    use_container_width=True,
                ):
                    session["pinned"] = not is_pinned
                    st.session_state.sessions, st.session_state.current_session_idx = sort_sessions_keep_active(
                        st.session_state.sessions, st.session_state.current_session_idx
                    )
                    save_user_chats(st.session_state.auth_user, st.session_state.sessions, st.session_state.current_session_idx)
                    st.rerun()

                if st.button(":material/edit: Rename", key=f"pop_edit_{idx}", use_container_width=True):
                    st.session_state.renaming_idx = idx
                    st.rerun()

                if st.button(":material/delete: Delete", key=f"pop_del_{idx}", use_container_width=True):
                    st.session_state.sessions.pop(idx)
                    if len(st.session_state.sessions) == 0:
                        st.session_state.sessions = [{"title": "Chat 1", "pinned": False, "messages": []}]
                        st.session_state.current_session_idx = 0
                    elif st.session_state.current_session_idx >= len(st.session_state.sessions):
                        st.session_state.current_session_idx = len(st.session_state.sessions) - 1
                    save_user_chats(st.session_state.auth_user, st.session_state.sessions, st.session_state.current_session_idx)
                    st.rerun()


def build_notes_markdown(session_data: dict, owner_label: str = "SQOODS PRIME") -> str:
    """Format a chat session as downloadable Markdown notes."""
    lines = [f"# {session_data['title']} — {owner_label}\n"]
    for msg in session_data["messages"]:
        who = "User" if msg["role"] == "user" else "SQOODS PRIME"
        lines.append(f"### {who}\n{msg.get('content', '')}\n")
    return "\n".join(lines)


# --- OWNER-ONLY ADMIN DASHBOARD VIEW ---
if is_owner and st.session_state.admin_mode:
    st.title(":material/admin_panel_settings: Owner Activity Monitor")
    st.caption("Private view — visible only to your admin account.")

    all_users = get_all_users_admin()
    if not all_users:
        st.info("No registered users yet.")
        st.stop()

    st.subheader(f"Registered Users ({len(all_users)})")
    table_rows = [
        {
            "username": u["username"],
            "name": u["name"],
            "status": u["status"],
            "limit": u["limit"],
            "total_msgs": u["total_msgs"],
            "last_login": u["last_login"],
        }
        for u in all_users
    ]
    st.dataframe(table_rows, use_container_width=True, hide_index=True)

    st.divider()
    st.subheader("Manage Account & Inspect Chats")
    user_names = [u["username"] for u in all_users]
    selected_target = st.selectbox("Select user", user_names)

    if selected_target:
        target_info = next((u for u in all_users if u["username"] == selected_target), None)
        if selected_target != ADMIN_USER and target_info:
            if target_info["is_active"]:
                if st.button(":material/block: Disable User Account", key="disable_user_btn"):
                    set_user_active_status(selected_target, False)
                    st.rerun()
            else:
                if st.button(":material/check_circle: Enable User Account", key="enable_user_btn", type="primary"):
                    set_user_active_status(selected_target, True)
                    st.rerun()

        target_sessions, _ = load_user_chats(selected_target)
        session_titles = [f"{idx + 1}. {s['title']} ({len(s.get('messages', []))} msgs)" for idx, s in enumerate(target_sessions)]
        chosen_s_label = st.selectbox("Select chat session", session_titles)
        chosen_s_idx = session_titles.index(chosen_s_label)
        chosen_session = target_sessions[chosen_s_idx]
        chosen_msgs = chosen_session.get("messages", [])

        if chosen_msgs:
            st.download_button(
                label=":material/download: Export User Chat (.md)",
                data=build_notes_markdown(chosen_session, owner_label=f"User: {selected_target}"),
                file_name=f"{selected_target}_chat_{chosen_s_idx + 1}.md",
                mime="text/markdown",
            )

        if not chosen_msgs:
            st.info("This chat session is empty.")
        else:
            for msg in chosen_msgs:
                with st.chat_message(msg["role"]):
                    if msg.get("images"):
                        valid_imgs = [img for img in msg["images"] if img.get("bytes")]
                        if valid_imgs:
                            cols = st.columns(min(len(valid_imgs), 3), gap="medium")
                            for j, img_data in enumerate(valid_imgs):
                                with cols[j % len(cols)]:
                                    st.image(img_data["bytes"], use_container_width=True)
                    if msg.get("content"):
                        st.markdown(msg["content"])
    st.stop()

# --- 4. API KEY, TAVILY LIVE SEARCH & MODEL ROUTING SETUP ---
api_key = get_clean_secret("GEMINI_API_KEY", strip_spaces=True)

if not api_key:
    st.error("GEMINI_API_KEY missing in Streamlit Secrets.")
    st.stop()

client = genai.Client(api_key=api_key, http_options={"api_version": "v1beta"})

# Prioritize gemini-3.5-flash-lite (500 RPD free tier) before gemini-3.8-flash (20 RPD free tier)
STANDARD_MODELS = ["gemini-3.5-flash-lite", "gemini-3.8-flash"]

BASE_SYSTEM_PROMPT = f"""
You are SQOODS PRIME, a helpful, warm AI assistant created by Anish Shaikh.
- User Profile: You are speaking with {user_display_name}.
- Identity: If asked your name, state you are SQOODS PRIME. If asked who created you, credit Anish Shaikh.
- Grounding Honesty: Never claim you have "no internet connection", "no live internet pipe", or cannot access real-time data because of a disconnected interface. When live web search snippets are attached in the user message, use those exact live facts, dates, and figures to answer naturally without adding a "Sources:" list or source links. If live search snippets are not present, answer from your knowledge and state plainly that live search data was unavailable for that query.
- Everyday & Finance Tone: For casual chat, family life, or everyday money/budgeting questions, keep answers clear, empathetic, and practical without lecturing. For complex technical or study questions, break down the reasoning clearly.
- Vision & Images: When users attach images, diagrams, or handwritten problems, inspect them carefully and explain every step clearly without disclaimers about lacking eyes or needing OCR.
"""


def fetch_free_web_context(query: str, max_results: int = 5) -> tuple[str, bool]:
    """Fetch live web snippets using Tavily (TAVILY_API_KEY) with optional ddgs fallback."""
    tavily_key = get_clean_secret("TAVILY_API_KEY", strip_spaces=True)
    snippets = []

    # 1. Tavily Search API (1,000 free monthly credits)
    if tavily_key:
        try:
            payload = json.dumps({
                "api_key": tavily_key,
                "query": query,
                "search_depth": "basic",
                "max_results": max_results,
            }).encode("utf-8")
            req = urllib.request.Request(
                "https://api.tavily.com/search",
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                for r in data.get("results", []):
                    title = (r.get("title") or "").strip()
                    content = (r.get("content") or "").strip()
                    if title or content:
                        snippets.append(f"- {title}: {content}")
        except Exception:
            pass

    # 2. Optional zero-key fallback if ddgs is installed
    if not snippets:
        try:
            from ddgs import DDGS
            results = DDGS().text(query, max_results=max_results)
            for r in results or []:
                title = (r.get("title") or "").strip()
                body = (r.get("body") or "").strip()
                if title or body:
                    snippets.append(f"- {title}: {body}")
        except Exception:
            pass

    if not snippets:
        return "", False

    today_label = datetime.now().strftime("%A, %B %d, %Y")
    context_block = (
        f"Live web search results retrieved on {today_label}:\n"
        + "\n".join(snippets)
        + "\n\nAnswer naturally using these facts. Do not include a 'Sources:' section or list of links."
    )
    return context_block, True


def attach_live_search_if_enabled(prompt_text: str, search_enabled: bool) -> tuple[str, bool]:
    """Enrich prompt with live Tavily web results when Search toggle is ON."""
    if not search_enabled or not prompt_text.strip():
        return prompt_text, False
    live_block, found = fetch_free_web_context(prompt_text.strip())
    if found and live_block:
        return f"{prompt_text}\n\n{live_block}", False
    return prompt_text, True


def get_effective_system_prompt(mode_name: str) -> str:
    mode_directive = STUDY_MODES.get(mode_name, STUDY_MODES["Friendly & Deep"])
    return (
        f"{BASE_SYSTEM_PROMPT}\n"
        f"MANDATORY STYLE & FORMAT ({mode_name.upper()}):\n"
        f"{mode_directive}\n"
        f"Strictly follow this {mode_name} style even if earlier messages in the conversation used a different style."
    )


def build_gen_config(model_name: str, sys_prompt: str, budget: int, mode_name: str) -> types.GenerateContentConfig:
    is_35_lite = "3.5-flash-lite" in model_name
    use_thinking = ("3.8" in model_name) or is_35_lite
    kwargs = {
        "system_instruction": sys_prompt,
        "thinking_config": types.ThinkingConfig(thinking_budget=budget) if use_thinking else None,
    }
    if not is_35_lite:
        kwargs["temperature"] = MODE_TEMPERATURES.get(mode_name, 0.6)
    return types.GenerateContentConfig(**kwargs)


def prepare_image_part(img_item: dict) -> types.Part:
    """Resize large images to save tokens and convert into a Gemini Part object."""
    img_bytes = img_item["bytes"]
    mime_type = img_item.get("mime_type", "image/jpeg")
    try:
        pil_img = Image.open(io.BytesIO(img_bytes))
        width, height = pil_img.size
        longest_side = max(width, height)
        if longest_side > MAX_IMAGE_SIDE:
            scale = MAX_IMAGE_SIDE / float(longest_side)
            new_size = (max(1, int(width * scale)), max(1, int(height * scale)))
            pil_img = pil_img.resize(new_size, Image.Resampling.LANCZOS)

        fmt = (pil_img.format or "JPEG").upper()
        if fmt == "JPG":
            fmt = "JPEG"
        if fmt not in ("JPEG", "PNG", "WEBP"):
            fmt = "JPEG"
        if fmt == "JPEG" and pil_img.mode not in ("RGB", "L"):
            pil_img = pil_img.convert("RGB")

        buf = io.BytesIO()
        pil_img.save(buf, format=fmt, quality=85 if fmt == "JPEG" else None)
        return types.Part.from_bytes(data=buf.getvalue(), mime_type=f"image/{fmt.lower()}")
    except Exception:
        return types.Part.from_bytes(data=img_bytes, mime_type=mime_type)


def build_token_efficient_contents(messages: list, effective_prompt: str) -> list:
    """Compress older messages into a compact digest and keep recent turns full-fidelity."""
    recent_window = 8
    older_messages = messages[:-recent_window] if len(messages) > recent_window else []
    recent_messages = messages[-recent_window:]
    base_offset = len(messages) - len(recent_messages)

    gemini_contents = []

    if older_messages:
        digest_lines = []
        for m in older_messages[-12:]:
            snippet = (m.get("content") or "").replace("\n", " ").strip()
            if snippet:
                role_tag = "User" if m["role"] == "user" else "Assistant"
                digest_lines.append(f"- {role_tag}: {snippet[:140]}")
        if digest_lines and recent_messages:
            digest_text = "Earlier conversation context summary:\n" + "\n".join(digest_lines)
            gemini_contents.append(
                types.Content(role="user", parts=[types.Part.from_text(text=digest_text)])
            )
            gemini_contents.append(
                types.Content(role="model", parts=[types.Part.from_text(text="Understood.")])
            )

    for rel_idx, msg in enumerate(recent_messages):
        abs_idx = base_offset + rel_idx
        role = "user" if msg["role"] == "user" else "model"
        parts = []

        if msg["role"] == "user" and abs_idx == len(messages) - 1:
            if msg.get("images"):
                for img_item in msg["images"]:
                    if img_item.get("bytes"):
                        parts.append(prepare_image_part(img_item))
            parts.append(types.Part.from_text(text=effective_prompt))
        else:
            text_val = msg.get("content") or ("[Attached image]" if msg.get("images") else "")
            if text_val:
                parts.append(types.Part.from_text(text=text_val))

        if parts:
            gemini_contents.append(types.Content(role=role, parts=parts))

    return gemini_contents


def render_rotating_thinking(placeholder, label: str = "SQOODS PRIME is reasoning..."):
    placeholder.markdown(
        f"""
        <div class="sqoods-thinking-card">
            <div class="sqoods-color-ring"></div>
            <div class="sqoods-thinking-text">{label}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def generate_with_resilience(contents_payload, mode_name: str = "Friendly & Deep", max_retries: int = 3):
    """Fallback generator across STANDARD_MODELS."""
    base_delay = 2
    sys_prompt = get_effective_system_prompt(mode_name)
    budget = 8192 if mode_name == "Professor Rigor" else 4096

    last_error = None
    for model_name in STANDARD_MODELS:
        config = build_gen_config(model_name, sys_prompt, budget, mode_name)
        for attempt in range(max_retries):
            try:
                return client.models.generate_content(
                    model=model_name,
                    contents=contents_payload,
                    config=config,
                )
            except APIError as e:
                last_error = e
                if e.code == 429:
                    if attempt < max_retries - 1:
                        time.sleep((base_delay * (2 ** attempt)) + random.uniform(0, 1))
                        continue
                    break
                elif e.code == 503:
                    if attempt < max_retries - 1:
                        time.sleep(1.2 * (attempt + 1))
                        continue
                    break
                else:
                    raise
            except Exception as err:
                last_error = err
                err_str = str(err)
                if any(k in err_str for k in ("429", "RESOURCE_EXHAUSTED", "503", "UNAVAILABLE", "404")):
                    break
                raise

    raise last_error


def stream_and_render_reply(contents_payload, mode_name: str, search_missed: bool = False) -> str:
    """Display the rotating color ring while reasoning and stream words live."""
    thinking_slot = st.empty()
    render_rotating_thinking(thinking_slot, f"SQOODS PRIME is thinking ({mode_name})...")
    reply_slot = st.empty()
    full_reply = ""

    sys_prompt = get_effective_system_prompt(mode_name)
    budget = 8192 if mode_name == "Professor Rigor" else 4096

    for idx_plan, model_name in enumerate(STANDARD_MODELS):
        config = build_gen_config(model_name, sys_prompt, budget, mode_name)
        try:
            stream = client.models.generate_content_stream(
                model=model_name,
                contents=contents_payload,
                config=config,
            )
            for chunk in stream:
                if chunk.text:
                    if not full_reply:
                        thinking_slot.empty()
                    full_reply += chunk.text
                    reply_slot.markdown(full_reply + " ▌")
            if full_reply:
                break
        except Exception as err:
            err_str = str(err)
            is_retryable = any(k in err_str for k in ("429", "RESOURCE_EXHAUSTED", "503", "UNAVAILABLE", "404"))
            if is_retryable and idx_plan < len(STANDARD_MODELS) - 1:
                continue
            if not full_reply:
                try:
                    response = generate_with_resilience(contents_payload, mode_name=mode_name)
                    full_reply = response.text
                except Exception:
                    thinking_slot.empty()
                    raise

    thinking_slot.empty()
    if not full_reply:
        response = generate_with_resilience(contents_payload, mode_name=mode_name)
        full_reply = response.text

    if full_reply and search_missed:
        full_reply = f"{full_reply.rstrip()}\n\n*(Live search returned no results; answered in standard mode.)*"

    reply_slot.markdown(full_reply)
    return full_reply


# --- 5. TOP HEADER BAR WITH STUDY MODE DROPDOWN, SEARCH TOGGLE & EXPORT ---
title_col, mode_col, search_col, dl_col = st.columns([3.8, 2.5, 0.95, 0.75], gap="small", vertical_alignment="center")
with title_col:
    st.title(":material/bolt: SQOODS PRIME")

with mode_col:
    mode_options = list(STUDY_MODES.keys())
    current_mode_idx = (
        mode_options.index(st.session_state.study_mode)
        if st.session_state.study_mode in mode_options
        else 0
    )
    active_study_mode = st.selectbox(
        "Mode",
        mode_options,
        index=current_mode_idx,
        key="study_mode",
        label_visibility="collapsed",
        help="Switch Response Mode",
    )

with search_col:
    use_search = st.toggle(
        ":material/search:",
        value=True,
        help="Toggle Live Web Search (Tavily)",
    )

current_session = st.session_state.sessions[st.session_state.current_session_idx]
messages = current_session["messages"]

with dl_col:
    if messages:
        st.download_button(
            label=":material/download:",
            data=build_notes_markdown(current_session),
            file_name="sqoods_prime_notes.md",
            mime="text/markdown",
            help="Export Notes",
            use_container_width=True,
        )

st.markdown("<div style='height: 10px;'></div>", unsafe_allow_html=True)

# --- PERSONALIZED HERO GREETING ON EMPTY CHAT ---
if not messages:
    upper_name = user_display_name.upper()
    greetings = [
        f"WHATS YOUR VIBE... {upper_name}",
        f"THE MIC IS YOURS... {upper_name}",
    ]
    chosen_greeting = greetings[st.session_state.greeting_idx % len(greetings)]
    st.markdown(
        f"""
        <div class="hero-greeting-box">
            <div class="hero-greeting-title">{chosen_greeting}</div>
            <div class="hero-greeting-sub">Chat about anything, upload a photo, or tap the mic below to begin.</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

# --- 6. SPACIOUS CHATBOX WITH CRISP INLINE SVG TOOLBAR ---
SVG_COPY = '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>'
SVG_CHECK = '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="#16a34a" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg>'
SVG_SHARE = '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><circle cx="18" cy="5" r="3"/><circle cx="6" cy="12" r="3"/><circle cx="18" cy="19" r="3"/><line x1="8.59" y1="13.51" x2="15.42" y2="17.49"/><line x1="15.41" y1="6.51" x2="8.59" y2="10.49"/></svg>'
SVG_WA = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 11.5a8.38 8.38 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.38 8.38 0 0 1-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.38 8.38 0 0 1 3.8-.9h.5a8.48 8.48 0 0 1 8 8v.5z"/></svg>'
SVG_MAIL = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="2" y="4" width="20" height="16" rx="2"/><path d="m22 7-8.97 5.7a1.94 1.94 0 0 1-2.06 0L2 7"/></svg>'
SVG_SPEAK = '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polygon points="11 5 6 9 2 9 2 15 6 15 11 19 11 5"/><path d="M15.54 8.46a5 5 0 0 1 0 7.07"/><path d="M19.07 4.93a10 10 0 0 1 0 14.14"/></svg>'
SVG_STOP = '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="5" y="5" width="14" height="14" rx="2"/></svg>'
SVG_MIC = '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/><line x1="12" y1="19" x2="12" y2="22"/></svg>'
SVG_MIC_ACTIVE = '<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="#dc2626" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z"/><path d="M19 10v2a7 7 0 0 1-14 0v-2"/><line x1="12" y1="19" x2="12" y2="22"/></svg>'

for i, message in enumerate(messages):
    with st.chat_message(message["role"]):
        if message.get("images"):
            valid_imgs = [img for img in message["images"] if img.get("bytes")]
            if valid_imgs:
                img_cols = st.columns(min(len(valid_imgs), 3), gap="medium")
                for idx_img, img_data in enumerate(valid_imgs):
                    with img_cols[idx_img % len(img_cols)]:
                        st.image(img_data["bytes"], use_container_width=True)

        if message.get("content"):
            st.markdown(message["content"])

        if message["role"] == "assistant" and message.get("content"):
            js_safe_text = json.dumps(message["content"])
            encoded_text = urllib.parse.quote(message["content"])
            wa_url = f"https://api.whatsapp.com/send?text={encoded_text}"
            gmail_url = f"mailto:?subject=SQOODS%20PRIME&body={encoded_text}"

            toolbar_html = f"""
            <div style="display:flex; flex-wrap:wrap; gap:8px; align-items:center; margin-top:6px;">
                <button id="copy-btn-{i}" onclick="copyText_{i}()" title="Copy"
                    style="width:34px; height:34px; display:inline-flex; align-items:center; justify-content:center; background:#f8fafc; color:#334155; border:1px solid #cbd5e1; border-radius:9px; cursor:pointer; padding:0;">
                    {SVG_COPY}
                </button>
                <button onclick="toggleShare_{i}()" title="Share"
                    style="width:34px; height:34px; display:inline-flex; align-items:center; justify-content:center; background:#f8fafc; color:#334155; border:1px solid #cbd5e1; border-radius:9px; cursor:pointer; padding:0;">
                    {SVG_SHARE}
                </button>
                <div id="share-menu-{i}" style="display:none; gap:8px; align-items:center;">
                    <a href="{wa_url}" target="_blank" onclick="closeShare_{i}()" title="WhatsApp"
                        style="width:34px; height:34px; display:inline-flex; align-items:center; justify-content:center; text-decoration:none; background:#16a34a; color:white; border-radius:9px;">
                        {SVG_WA}
                    </a>
                    <a href="{gmail_url}" target="_blank" onclick="closeShare_{i}()" title="Email"
                        style="width:34px; height:34px; display:inline-flex; align-items:center; justify-content:center; text-decoration:none; background:#2563eb; color:white; border-radius:9px;">
                        {SVG_MAIL}
                    </a>
                </div>
                <button onclick="speakText_{i}()" title="Read Aloud"
                    style="width:34px; height:34px; display:inline-flex; align-items:center; justify-content:center; background:#f8fafc; color:#334155; border:1px solid #cbd5e1; border-radius:9px; cursor:pointer; padding:0;">
                    {SVG_SPEAK}
                </button>
                <button onclick="window.speechSynthesis.cancel();" title="Stop"
                    style="width:34px; height:34px; display:inline-flex; align-items:center; justify-content:center; background:#f8fafc; color:#334155; border:1px solid #cbd5e1; border-radius:9px; cursor:pointer; padding:0;">
                    {SVG_STOP}
                </button>
            </div>
            <script>
                const msgText_{i} = {js_safe_text};
                const svgCopy_{i} = {json.dumps(SVG_COPY)};
                const svgCheck_{i} = {json.dumps(SVG_CHECK)};

                function cleanSpeechText(raw) {{
                    return raw
                        .replace(/```[\\s\\S]*?```/g, " ")
                        .replace(/`([^`]+)`/g, "$1")
                        .replace(/[#*_~>\\-]+/g, " ")
                        .replace(/\\s+/g, " ")
                        .trim();
                }}

                function copyText_{i}() {{
                    navigator.clipboard.writeText(msgText_{i}).then(() => {{
                        const btn = document.getElementById("copy-btn-{i}");
                        btn.innerHTML = svgCheck_{i};
                        setTimeout(() => {{ btn.innerHTML = svgCopy_{i}; }}, 1800);
                    }});
                }}

                function toggleShare_{i}() {{
                    const menu = document.getElementById("share-menu-{i}");
                    menu.style.display = (menu.style.display === "none" || !menu.style.display) ? "inline-flex" : "none";
                }}

                function closeShare_{i}() {{
                    const menu = document.getElementById("share-menu-{i}");
                    if (menu) menu.style.display = "none";
                }}

                function speakText_{i}() {{
                    if (!("speechSynthesis" in window)) return;
                    window.speechSynthesis.cancel();

                    const cleaned = cleanSpeechText(msgText_{i});
                    if (!cleaned) return;

                    const chunks = cleaned.match(/[^.!?]+[.!?]*|[^.!?]+$/g) || [cleaned];
                    let idx = 0;

                    function playNext() {{
                        if (idx >= chunks.length) return;
                        const part = chunks[idx++].trim();
                        if (!part) {{
                            playNext();
                            return;
                        }}
                        const utterance = new SpeechSynthesisUtterance(part);
                        utterance.lang = "en-IN";
                        utterance.rate = 1.0;
                        utterance.onend = playNext;
                        utterance.onerror = playNext;
                        window.speechSynthesis.speak(utterance);
                    }}

                    setTimeout(playNext, 60);
                }}
            </script>
            """
            components.html(toolbar_html, height=46)

            if i == len(messages) - 1:
                if is_study_or_info_turn(messages, i):
                    fc1, fc2, fc3, fc4, _ = st.columns([1, 1, 1, 1, 4], gap="small")
                    with fc1:
                        if st.button(":material/refresh:", key=f"regen_btn_{i}", help="Retry response", use_container_width=True):
                            st.session_state.trigger_regenerate = True
                            st.rerun()
                    with fc2:
                        if st.button(":material/lightbulb:", key=f"simp_btn_{i}", help="Explain simpler", use_container_width=True):
                            st.session_state.quick_followup = "Explain that again much more simply with an everyday analogy."
                            st.rerun()
                    with fc3:
                        if st.button(":material/quiz:", key=f"quiz_btn_{i}", help="Quiz me", use_container_width=True):
                            st.session_state.quick_followup = "Give me 3 multiple-choice questions on this topic and wait for my answers."
                            st.rerun()
                    with fc4:
                        if st.button(":material/checklist:", key=f"pts_btn_{i}", help="Key points", use_container_width=True):
                            st.session_state.quick_followup = "Summarize the key formulas, definitions, and exam traps in 5 crisp bullets."
                            st.rerun()
                else:
                    fc1, _ = st.columns([1, 7], gap="small")
                    with fc1:
                        if st.button(":material/refresh:", key=f"regen_btn_{i}", help="Retry response", use_container_width=True):
                            st.session_state.trigger_regenerate = True
                            st.rerun()

voice_html = f"""
<div style="display:flex; align-items:center; gap:8px; margin-bottom:4px; font-family:sans-serif;">
    <button id="mic-btn" onclick="toggleMic()" title="Voice Input"
        style="width:34px; height:34px; display:inline-flex; align-items:center; justify-content:center; background:#f8fafc; color:#334155; border:1px solid #cbd5e1; border-radius:9px; cursor:pointer; padding:0; flex-shrink:0;">
        {SVG_MIC}
    </button>
    <span id="voice-preview" onclick="copyVoice()" title="Click to copy"
        style="font-size:12.5px; color:#475569; cursor:pointer; white-space:nowrap; overflow:hidden; text-overflow:ellipsis; max-width:560px;"></span>
</div>
<script>
    const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
    let rec = null;
    let listening = false;
    let lastTranscript = "";

    function toggleMic() {{
        const btn = document.getElementById("mic-btn");
        const prev = document.getElementById("voice-preview");
        if (!SpeechRec) {{
            prev.innerText = "Speech recognition not supported in this browser.";
            return;
        }}
        if (listening && rec) {{
            rec.stop();
            listening = false;
            btn.innerHTML = {json.dumps(SVG_MIC)};
            return;
        }}
        rec = new SpeechRec();
        rec.lang = "en-IN";
        rec.interimResults = true;
        rec.maxAlternatives = 1;
        listening = true;
        btn.innerHTML = {json.dumps(SVG_MIC_ACTIVE)};
        prev.innerText = "Listening...";

        rec.onresult = (event) => {{
            let transcript = "";
            for (let i = 0; i < event.results.length; i++) {{
                transcript += event.results[i][0].transcript;
            }}
            lastTranscript = transcript.trim();
            prev.innerText = lastTranscript ? lastTranscript + " (click to copy)" : "Listening...";
        }};

        rec.onerror = () => {{
            listening = false;
            btn.innerHTML = {json.dumps(SVG_MIC)};
            prev.innerText = "Mic permission denied or unavailable.";
        }};

        rec.onend = () => {{
            listening = false;
            btn.innerHTML = {json.dumps(SVG_MIC)};
            if (lastTranscript) {{
                navigator.clipboard.writeText(lastTranscript).catch(() => {{}});
                prev.innerText = lastTranscript + " (copied)";
            }}
        }};

        rec.start();
    }}

    function copyVoice() {{
        if (!lastTranscript) return;
        navigator.clipboard.writeText(lastTranscript).then(() => {{
            document.getElementById("voice-preview").innerText = lastTranscript + " (copied)";
        }});
    }}
</script>
"""
components.html(voice_html, height=44)

if st.session_state.trigger_regenerate:
    st.session_state.trigger_regenerate = False
    if messages and messages[-1]["role"] == "assistant":
        allowed, limit_msg = check_user_allowed(st.session_state.auth_user, is_owner)
        if not allowed:
            st.warning(limit_msg)
        else:
            messages.pop()
            last_user_text = ""
            for m in reversed(messages):
                if m["role"] == "user":
                    last_user_text = m.get("content") or "Examine the attached images carefully and explain or solve the content clearly."
                    break
            with st.chat_message("assistant"):
                try:
                    enriched_prompt, search_missed = attach_live_search_if_enabled(last_user_text, use_search)
                    gemini_contents = build_token_efficient_contents(messages, enriched_prompt)
                    bot_reply = stream_and_render_reply(
                        gemini_contents,
                        mode_name=active_study_mode,
                        search_missed=search_missed,
                    )
                    messages.append({"role": "assistant", "content": bot_reply})
                    save_user_chats(
                        st.session_state.auth_user,
                        st.session_state.sessions,
                        st.session_state.current_session_idx,
                    )
                    st.rerun()
                except APIError as e:
                    if e.code == 429:
                        st.warning(f"Rate limit / quota hit: {e.message}")
                    else:
                        st.error(f"Error ({e.code}): {e.message}")
                except Exception as e:
                    err_text = str(e)
                    if "429" in err_text or "RESOURCE_EXHAUSTED" in err_text:
                        st.warning(f"Rate limit / quota hit: {err_text}")
                    else:
                        st.error(f"Error: {e}")

chat_payload = st.chat_input(
    f"Message SQOODS PRIME, {user_display_name}...",
    accept_file="multiple",
    file_type=["png", "jpg", "jpeg", "webp"],
    key=f"chat_input_{st.session_state.input_counter}",
)

queued_followup = st.session_state.quick_followup.strip()
if queued_followup:
    st.session_state.quick_followup = ""

raw_text = queued_followup if queued_followup else ((chat_payload.text or "").strip() if chat_payload else "")
uploaded_files = [] if queued_followup else (list(chat_payload.files or []) if chat_payload else [])

if raw_text or uploaded_files:
    allowed, limit_msg = check_user_allowed(st.session_state.auth_user, is_owner)
    if not allowed:
        st.warning(limit_msg)
        st.stop()

    stored_images = []
    for f in uploaded_files:
        stored_images.append({
            "name": f.name,
            "bytes": f.getvalue(),
            "mime_type": f.type or "image/jpeg",
        })

    display_text = raw_text if raw_text else "Analyze attached images."
    base_prompt = (
        raw_text
        if raw_text
        else "Examine the attached images carefully and explain or solve the content clearly."
    )

    if current_session["title"].startswith("Chat ") and len(messages) == 0:
        title_source = raw_text if raw_text else "Image Query"
        current_session["title"] = title_source[:24] + ("..." if len(title_source) > 24 else "")

    messages.append({
        "role": "user",
        "content": display_text,
        "images": stored_images,
    })

    with st.chat_message("user"):
        if stored_images:
            img_cols = st.columns(min(len(stored_images), 3), gap="medium")
            for idx_img, img_data in enumerate(stored_images):
                with img_cols[idx_img % len(img_cols)]:
                    st.image(img_data["bytes"], use_container_width=True)
        st.markdown(display_text)

    with st.chat_message("assistant"):
        try:
            effective_prompt, search_missed = attach_live_search_if_enabled(
                base_prompt,
                use_search and bool(raw_text),
            )
            gemini_contents = build_token_efficient_contents(messages, effective_prompt)
            bot_reply = stream_and_render_reply(
                gemini_contents,
                mode_name=active_study_mode,
                search_missed=search_missed,
            )
            messages.append({"role": "assistant", "content": bot_reply})
            save_user_chats(
                st.session_state.auth_user,
                st.session_state.sessions,
                st.session_state.current_session_idx,
            )
            st.session_state.input_counter += 1
            st.rerun()
        except APIError as e:
            if e.code == 429:
                st.warning(f"Rate limit / quota hit: {e.message}")
            else:
                st.error(f"Error ({e.code}): {e.message}")
        except Exception as e:
            err_text = str(e)
            if "429" in err_text or "RESOURCE_EXHAUSTED" in err_text:
                st.warning(f"Rate limit / quota hit: {err_text}")
            else:
                st.error(f"Error: {e}")
