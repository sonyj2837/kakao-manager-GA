import base64
import calendar
import hashlib
import json
import math
import os
import random
import re
import sqlite3
import sys
import time as py_time
import urllib.request
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

try:
    import psycopg2
    from psycopg2.extras import RealDictCursor
except ImportError:
    psycopg2 = None
    RealDictCursor = None

KST = ZoneInfo("Asia/Seoul")


def now_kst() -> datetime:
    return datetime.now(KST).replace(tzinfo=None)


def today_kst() -> date:
    return now_kst().date()


def hash_pw(pw: str) -> str:
    return hashlib.sha256(pw.encode("utf-8")).hexdigest()


# ==========================================
# 1. 페이지 설정 & 모바일 좌측 트리 메뉴 CSS
# ==========================================
st.set_page_config(
    page_title="부방 통합 관리 시스템",
    page_icon="🛡️",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(
    """
    <style>
    .stButton > button {
        min-height: 44px;
        border-radius: 10px;
        font-weight: 600;
    }

    section[data-testid="stSidebar"] {
        width: 270px !important;
    }
    section[data-testid="stSidebar"] .block-container {
        padding-top: 1.2rem !important;
        padding-left: 0.75rem !important;
        padding-right: 0.75rem !important;
    }

    .nav-group-title {
        font-size: 0.96rem;
        font-weight: 700;
        color: #1f2937;
        margin-top: 12px;
        margin-bottom: 4px;
        padding: 4px 6px;
        border-left: 3px solid #3b82f6;
        background-color: rgba(59, 130, 246, 0.06);
        border-radius: 0 6px 6px 0;
    }
    @media (prefers-color-scheme: dark) {
        .nav-group-title {
            color: #f3f4f6;
            background-color: rgba(59, 130, 246, 0.15);
        }
    }

    section[data-testid="stSidebar"] div[data-testid="stVerticalBlock"] > div {
        gap: 0.25rem !important;
    }
    section[data-testid="stSidebar"] .stButton > button {
        min-height: 38px !important;
        padding: 4px 10px !important;
        justify-content: flex-start !important;
        text-align: left !important;
        font-size: 0.88rem !important;
        font-weight: 500 !important;
        border-radius: 8px !important;
    }

    .chat-bubble {
        padding: 10px 12px;
        border-radius: 10px;
        margin-bottom: 8px;
        border: 1px solid rgba(128, 128, 128, 0.25);
        background-color: rgba(128, 128, 128, 0.06);
    }
    .chat-meta {
        font-size: 0.78rem;
        opacity: 0.75;
        margin-bottom: 4px;
    }

    @media (max-width: 768px) {
        .block-container {
            padding-top: 2.2rem !important;
            padding-left: 0.85rem !important;
            padding-right: 0.85rem !important;
            padding-bottom: 2rem !important;
        }
        h1 {
            font-size: 1.4rem !important;
        }
        h2, h3 {
            font-size: 1.12rem !important;
        }
    }
    </style>
    """,
    unsafe_allow_html=True,
)

# ==========================================
# 2. 데이터베이스 연결 (Supabase Postgres / SQLite)
# ==========================================
DB_NAME = os.path.join(os.path.dirname(os.path.abspath(__file__)), "manager.db")
MANAGER_GRADES = ("MS", "MP")
WEEKDAY_NAMES = ["월요일", "화요일", "수요일", "목요일", "금요일", "토요일", "일요일"]

DEFAULT_VACATION_RULES = [
    ("중간/기말고사 (7일)", 7, None, 0, "📌 [안내] 중간/기말고사 일정표 또는 가정통신문 사진(캡처)을 인증란에 첨부해 주세요."),
    ("모의고사 (5일)", 5, None, 0, "📌 [안내] 모의고사 응시 확인서 또는 학년/성적 관련 인증 자료를 첨부해 주세요."),
    ("연휴 - 추석/설날 (3일)", 3, None, 0, "📌 [안내] 명절 연휴 기간 정기 휴가입니다. 별도의 증빙 사진 없이 신청 가능합니다."),
    ("공휴일 (2일 - 월 1회)", 2, 1, 0, "📌 [안내] 국가지정공휴일에 한해 인정되며, 월 최대 1회만 신청할 수 있습니다."),
    ("교내/사내행사 1박 이상 (2일 - 월 1회)", 2, 1, 0, "📌 [안내] 수학여행 등 1박 이상 머무는 행사의 가정통신문 또는 예약 증빙 자료를 첨부해 주세요."),
    ("생일 (1일)", 1, None, 0, "📌 [안내] 생일자 본인을 위한 1일 휴가입니다. 별도의 인증 절차가 요구되지 않습니다."),
    ("가족행사 (1일 - 월 1회)", 1, 1, 0, "📌 [안내] 가족 행사(결혼식, 제사 등) 관련 안내장이나 확인 가능한 메모를 남겨주세요."),
    ("교내/사내행사 당일치기 (1일 - 월 2회)", 1, 2, 0, "📌 [안내] 현장체험학습 등 당일치기 행사의 가정통신문을 첨부해 주세요."),
    ("관리자재량 - 부상 (월 2회)", 0, 2, 1, "📌 [안내] 진단서 또는 자택 재활 증명 사진을 첨부하고 총괄부방/방장과 협의해 주세요."),
    ("관리자재량 - 가족사 (제한없음)", 0, None, 1, "📌 [안내] 관련 내용을 기재해 주시면 관리자 협의 후 지급됩니다."),
]

DEFAULT_SHOP_ITEMS = [
    ("포인트 럭키박스", 20, "개봉 시 5p ~ 50p 랜덤 지급", 999, 0),
    ("알바 생성권", 25, "원하는 알바 기획 후 건의 -> 방장 승인 시 모집 게시 (MP 은행제공 / 타등급 50% 본인부담)", 999, 0),
    ("10% 할인쿠폰", 15, "상점 전 품목 결제 시 10% 할인 (1회 최대 5건, 유효기간 168h)", 999, 0),
    ("20% 할인쿠폰", 30, "상점 전 품목 결제 시 20% 할인 (1회 최대 5건, 유효기간 168h)", 999, 0),
    ("월말휴가 이월 +10% 부스트권", 15, "월말 휴가 환산 시 이월 비율 +10% 부스트 (10P당 1일)", 999, 0),
    ("월말휴가 이월 +20% 부스트권", 25, "월말 휴가 환산 시 이월 비율 +20% 부스트 (10P당 1일)", 999, 0),
    ("월말휴가 이월 +30% 부스트권", 35, "월말 휴가 환산 시 이월 비율 +30% 부스트 (10P당 1일)", 999, 0),
    ("눈치게임 공동 잭팟권", 10, "일 마감 시 구매자가 단독 1명이면 50p 독식, 2명 이상이면 소멸", 999, 0),
    ("전 부방 로또 응모권", 5, "1~100 중 1개 선택 (5위 20%, 4위 18%, 3위 12%, 2위 5%, 1위 1%)", 999, 0),
]


def get_database_url() -> str:
    try:
        if "DATABASE_URL" in st.secrets and str(st.secrets["DATABASE_URL"]).strip():
            return str(st.secrets["DATABASE_URL"]).strip()
    except Exception:
        pass
    return os.environ.get("DATABASE_URL", "").strip()


def is_postgres_configured() -> bool:
    return bool(get_database_url())


class PgCursorWrapper:
    def __init__(self, cur):
        self._cur = cur

    def execute(self, sql: str, params: tuple | list = ()):
        self._cur.execute(_convert_sql_to_pg(sql), params)
        return self

    def executemany(self, sql: str, seq_of_params):
        pg_sql = _convert_sql_to_pg(sql)
        for p in seq_of_params:
            self._cur.execute(pg_sql, p)
        return self

    def fetchone(self):
        return self._cur.fetchone()

    def fetchall(self):
        return self._cur.fetchall()

    @property
    def rowcount(self):
        return self._cur.rowcount


class PgConnWrapper:
    def __init__(self, raw_conn):
        self._conn = raw_conn

    def cursor(self):
        return PgCursorWrapper(self._conn.cursor(cursor_factory=RealDictCursor))

    def execute(self, sql: str, params: tuple | list = ()):
        cur = self.cursor()
        return cur.execute(sql, params)

    def executemany(self, sql: str, seq_of_params):
        cur = self.cursor()
        return cur.executemany(sql, seq_of_params)

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()


def _convert_sql_to_pg(sql: str) -> str:
    s = sql.replace("?", "%s")
    s = re.sub(r"\bINSERT\s+OR\s+IGNORE\s+INTO\b", "INSERT INTO", s, flags=re.IGNORECASE)
    if re.search(r"\bINSERT\s+INTO\b", s, flags=re.IGNORECASE) and "ON CONFLICT" not in s.upper():
        s = s.rstrip().rstrip(";") + " ON CONFLICT DO NOTHING"
    return s


@st.cache_resource(show_spinner=False)
def _get_cached_pg_conn(url: str):
    raw = psycopg2.connect(url, sslmode="require")
    raw.autocommit = False
    return PgConnWrapper(raw)


def _invalidate_cached_pg_conn():
    try:
        _get_cached_pg_conn.clear()
    except Exception:
        pass


def _release_conn(conn):
    if conn is None:
        return
    if isinstance(conn, PgConnWrapper):
        try:
            if conn._conn.info.transaction_status != psycopg2.extensions.TRANSACTION_STATUS_IDLE:
                conn._conn.rollback()
        except Exception:
            pass
        return
    try:
        conn.close()
    except Exception:
        pass


def get_conn():
    url = get_database_url()
    if url:
        if psycopg2 is None:
            st.session_state["db_status_msg"] = "psycopg2-binary 미설치"
            raise RuntimeError("psycopg2-binary가 설치되어 있지 않습니다. requirements.txt에 추가해 주세요.")
        try:
            wrapper = _get_cached_pg_conn(url)
            try:
                if wrapper._conn.closed:
                    _invalidate_cached_pg_conn()
                    wrapper = _get_cached_pg_conn(url)
                elif wrapper._conn.info.transaction_status != psycopg2.extensions.TRANSACTION_STATUS_IDLE:
                    wrapper._conn.rollback()
            except Exception:
                _invalidate_cached_pg_conn()
                wrapper = _get_cached_pg_conn(url)
            st.session_state["db_status_msg"] = "Supabase DB 연결됨"
            return wrapper
        except Exception as e:
            _invalidate_cached_pg_conn()
            st.session_state["db_status_msg"] = f"Supabase 연결 실패: {e}"
            raise
    st.session_state["db_status_msg"] = "로컬 SQLite 모드 (재시작 시 초기화 주의)"
    conn = sqlite3.connect(DB_NAME, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def read_sql_df(sql: str, params: tuple | list = ()) -> pd.DataFrame:
    conn = get_conn()
    try:
        if is_postgres_configured():
            cur = conn.cursor()
            cur.execute(sql, params)
            rows = cur.fetchall()
            return pd.DataFrame([dict(r) for r in rows]) if rows else pd.DataFrame()
        return pd.read_sql_query(sql, conn, params=params)
    finally:
        _release_conn(conn)


def ensure_aux_tables(conn=None):
    own_conn = conn is None
    if own_conn:
        conn = get_conn()
    cur = conn.cursor()
    use_pg = is_postgres_configured()
    now_str = now_kst().strftime("%Y-%m-%d %H:%M:%S")

    if use_pg:
        cur.execute("""
        CREATE TABLE IF NOT EXISTS member_inventory (
            id SERIAL PRIMARY KEY,
            member_id INTEGER REFERENCES members(id),
            item_name TEXT NOT NULL,
            item_kind TEXT NOT NULL,
            value_num INTEGER DEFAULT 0,
            status TEXT DEFAULT '미사용',
            expires_at TEXT DEFAULT '',
            created_at TEXT NOT NULL
        )
        """)
        cur.execute("""
        CREATE TABLE IF NOT EXISTS bank_accounts (
            member_id INTEGER PRIMARY KEY REFERENCES members(id),
            savings_balance INTEGER NOT NULL DEFAULT 0,
            last_interest_at TEXT DEFAULT ''
        )
        """)
        cur.execute("""
        CREATE TABLE IF NOT EXISTS savings_plans (
            id SERIAL PRIMARY KEY,
            member_id INTEGER REFERENCES members(id),
            weekly_amount INTEGER NOT NULL,
            target_weeks INTEGER NOT NULL DEFAULT 4,
            paid_weeks INTEGER NOT NULL DEFAULT 1,
            interest_rate INTEGER NOT NULL DEFAULT 5,
            status TEXT DEFAULT '진행중',
            created_at TEXT NOT NULL
        )
        """)
        cur.execute("""
        CREATE TABLE IF NOT EXISTS bank_loans (
            id SERIAL PRIMARY KEY,
            member_id INTEGER REFERENCES members(id),
            principal INTEGER NOT NULL,
            remaining INTEGER NOT NULL,
            weekly_rate INTEGER NOT NULL DEFAULT 5,
            status TEXT DEFAULT '상환중',
            created_at TEXT NOT NULL
        )
        """)
        cur.execute("""
        CREATE TABLE IF NOT EXISTS jackpot_entries (
            id SERIAL PRIMARY KEY,
            draw_date TEXT NOT NULL,
            member_id INTEGER REFERENCES members(id),
            stake_points INTEGER NOT NULL DEFAULT 10,
            status TEXT DEFAULT '응모중',
            payout_points INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        )
        """)
        cur.execute("""
        CREATE TABLE IF NOT EXISTS lotto_tickets (
            id SERIAL PRIMARY KEY,
            round_no INTEGER NOT NULL DEFAULT 1,
            member_id INTEGER REFERENCES members(id),
            picked_number INTEGER NOT NULL,
            rank_no INTEGER DEFAULT 0,
            payout_points INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        )
        """)
        cur.execute("""
        CREATE TABLE IF NOT EXISTS semi_settlement_logs (
            id SERIAL PRIMARY KEY,
            auto_mod_count INTEGER DEFAULT 0,
            auto_vr_seconds INTEGER DEFAULT 0,
            auto_score INTEGER DEFAULT 0,
            headcount_now INTEGER DEFAULT 0,
            chat_count_input INTEGER DEFAULT 0,
            chat_score INTEGER DEFAULT 0,
            manual_score INTEGER DEFAULT 0,
            total_score INTEGER DEFAULT 0,
            settled_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """)
    else:
        cur.execute("""
        CREATE TABLE IF NOT EXISTS member_inventory (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            member_id INTEGER,
            item_name TEXT NOT NULL,
            item_kind TEXT NOT NULL,
            value_num INTEGER DEFAULT 0,
            status TEXT DEFAULT '미사용',
            expires_at TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            FOREIGN KEY(member_id) REFERENCES members(id)
        )
        """)
        cur.execute("""
        CREATE TABLE IF NOT EXISTS bank_accounts (
            member_id INTEGER PRIMARY KEY,
            savings_balance INTEGER NOT NULL DEFAULT 0,
            last_interest_at TEXT DEFAULT ''
        )
        """)
        cur.execute("""
        CREATE TABLE IF NOT EXISTS savings_plans (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            member_id INTEGER,
            weekly_amount INTEGER NOT NULL,
            target_weeks INTEGER NOT NULL DEFAULT 4,
            paid_weeks INTEGER NOT NULL DEFAULT 1,
            interest_rate INTEGER NOT NULL DEFAULT 5,
            status TEXT DEFAULT '진행중',
            created_at TEXT NOT NULL
        )
        """)
        cur.execute("""
        CREATE TABLE IF NOT EXISTS bank_loans (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            member_id INTEGER,
            principal INTEGER NOT NULL,
            remaining INTEGER NOT NULL,
            weekly_rate INTEGER NOT NULL DEFAULT 5,
            status TEXT DEFAULT '상환중',
            created_at TEXT NOT NULL
        )
        """)
        cur.execute("""
        CREATE TABLE IF NOT EXISTS jackpot_entries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            draw_date TEXT NOT NULL,
            member_id INTEGER,
            stake_points INTEGER NOT NULL DEFAULT 10,
            status TEXT DEFAULT '응모중',
            payout_points INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        )
        """)
        cur.execute("""
        CREATE TABLE IF NOT EXISTS lotto_tickets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            round_no INTEGER NOT NULL DEFAULT 1,
            member_id INTEGER,
            picked_number INTEGER NOT NULL,
            rank_no INTEGER DEFAULT 0,
            payout_points INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        )
        """)
        cur.execute("""
        CREATE TABLE IF NOT EXISTS semi_settlement_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            auto_mod_count INTEGER DEFAULT 0,
            auto_vr_seconds INTEGER DEFAULT 0,
            auto_score INTEGER DEFAULT 0,
            headcount_now INTEGER DEFAULT 0,
            chat_count_input INTEGER DEFAULT 0,
            chat_score INTEGER DEFAULT 0,
            manual_score INTEGER DEFAULT 0,
            total_score INTEGER DEFAULT 0,
            settled_by TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """)

    existing_rows = cur.execute("SELECT item_name FROM shop_items").fetchall()
    existing_names = {r["item_name"] for r in existing_rows}
    for s_name, s_price, s_desc, s_stock, s_ea in DEFAULT_SHOP_ITEMS:
        if s_name not in existing_names:
            cur.execute(
                "INSERT INTO shop_items (item_name, price, description, stock, early_access_days, released_at) VALUES (?,?,?,?,?,?)",
                (s_name, s_price, s_desc, s_stock, s_ea, now_str),
            )

    if own_conn:
        conn.commit()
        _release_conn(conn)


def init_db():
    conn = get_conn()
    try:
        cur = conn.cursor()
        use_pg = is_postgres_configured()
        now_str = now_kst().strftime("%Y-%m-%d %H:%M:%S")

        if use_pg:
            cur.execute("CREATE TABLE IF NOT EXISTS admins (username TEXT PRIMARY KEY, password_hash TEXT NOT NULL)")
            cur.execute("SELECT COUNT(*) AS cnt FROM admins")
            if cur.fetchone()["cnt"] == 0:
                cur.execute("INSERT INTO admins (username, password_hash) VALUES (%s, %s)", ("admin", hash_pw("1234")))

            cur.execute("""
            CREATE TABLE IF NOT EXISTS members (
                id SERIAL PRIMARY KEY,
                nickname TEXT UNIQUE NOT NULL,
                role TEXT DEFAULT '부방',
                grade TEXT DEFAULT 'M1',
                points INTEGER DEFAULT 0,
                vacation_days INTEGER DEFAULT 0,
                status TEXT DEFAULT '활동중',
                joined_at TEXT
            )
            """)

            cur.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id SERIAL PRIMARY KEY,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                nickname TEXT UNIQUE NOT NULL,
                approval_status TEXT DEFAULT '대기중',
                created_at TEXT NOT NULL,
                approved_at TEXT DEFAULT ''
            )
            """)

            cur.execute(
                "INSERT INTO users (username, password_hash, nickname, approval_status, created_at, approved_at) VALUES (%s, %s, %s, '승인완료', %s, %s) ON CONFLICT (username) DO NOTHING",
                ("admin", hash_pw("1234"), "총괄관리자", now_str, now_str),
            )
            cur.execute(
                "INSERT INTO members (nickname, role, grade, points, vacation_days, status, joined_at) VALUES ('총괄관리자', '총괄', 'MP', 0, 0, '활동중', %s) ON CONFLICT (nickname) DO NOTHING",
                (now_str,),
            )

            cur.execute("CREATE TABLE IF NOT EXISTS system_options (opt_key TEXT PRIMARY KEY, opt_value TEXT NOT NULL)")

            cur.execute("""
            CREATE TABLE IF NOT EXISTS vacation_rule_items (
                id SERIAL PRIMARY KEY,
                name TEXT UNIQUE NOT NULL,
                days INTEGER NOT NULL DEFAULT 1,
                monthly_limit INTEGER,
                is_discretionary INTEGER DEFAULT 0,
                guide TEXT DEFAULT ''
            )
            """)
            cur.execute("SELECT COUNT(*) AS cnt FROM vacation_rule_items")
            if cur.fetchone()["cnt"] == 0:
                for item in DEFAULT_VACATION_RULES:
                    cur.execute(
                        "INSERT INTO vacation_rule_items (name, days, monthly_limit, is_discretionary, guide) VALUES (%s,%s,%s,%s,%s) ON CONFLICT (name) DO NOTHING",
                        item,
                    )

            cur.execute("""
            CREATE TABLE IF NOT EXISTS activity_logs (
                id SERIAL PRIMARY KEY,
                app_name TEXT NOT NULL,
                username TEXT NOT NULL,
                nickname TEXT NOT NULL,
                grade TEXT DEFAULT '-',
                action TEXT NOT NULL,
                detail TEXT DEFAULT '',
                created_at TEXT NOT NULL
            )
            """)

            cur.execute("""
            CREATE TABLE IF NOT EXISTS logs (
                id SERIAL PRIMARY KEY,
                member_id INTEGER REFERENCES members(id),
                season TEXT,
                week TEXT,
                log_type TEXT,
                category TEXT,
                minutes INTEGER DEFAULT 0,
                points_delta INTEGER NOT NULL,
                vacation_delta INTEGER DEFAULT 0,
                memo TEXT,
                created_at TEXT
            )
            """)

            cur.execute("""
            CREATE TABLE IF NOT EXISTS shop_items (
                id SERIAL PRIMARY KEY,
                item_name TEXT NOT NULL,
                price INTEGER NOT NULL,
                description TEXT,
                stock INTEGER DEFAULT 99,
                early_access_days INTEGER DEFAULT 0,
                released_at TEXT DEFAULT ''
            )
            """)
            cur.execute("ALTER TABLE shop_items ADD COLUMN IF NOT EXISTS early_access_days INTEGER DEFAULT 0")
            cur.execute("ALTER TABLE shop_items ADD COLUMN IF NOT EXISTS released_at TEXT DEFAULT ''")

            cur.execute("""
            CREATE TABLE IF NOT EXISTS shop_orders (
                id SERIAL PRIMARY KEY,
                member_id INTEGER REFERENCES members(id),
                item_name TEXT,
                price INTEGER,
                status TEXT DEFAULT '대기중',
                created_at TEXT
            )
            """)

            cur.execute("""
            CREATE TABLE IF NOT EXISTS vacation_requests (
                id SERIAL PRIMARY KEY,
                member_id INTEGER REFERENCES members(id),
                category TEXT NOT NULL,
                requested_days INTEGER NOT NULL,
                proof_memo TEXT,
                proof_image TEXT,
                status TEXT DEFAULT '대기중',
                request_month TEXT,
                created_at TEXT
            )
            """)

            cur.execute("""
            CREATE TABLE IF NOT EXISTS mod_records (
                id SERIAL PRIMARY KEY,
                target_name TEXT NOT NULL,
                action_date TEXT NOT NULL,
                action_time TEXT NOT NULL,
                action_dt TEXT NOT NULL,
                cutoff_date TEXT NOT NULL,
                room TEXT NOT NULL,
                action_type TEXT NOT NULL,
                reason TEXT NOT NULL,
                staff_name TEXT NOT NULL,
                is_valid_score INTEGER DEFAULT 1,
                review_status TEXT DEFAULT '정상유지',
                note TEXT DEFAULT '',
                warning_count INTEGER DEFAULT 0,
                action_detail TEXT DEFAULT '',
                evidence_image TEXT DEFAULT '',
                timer_end_dt TEXT DEFAULT '',
                timer_notified INTEGER DEFAULT 0,
                created_at TEXT NOT NULL
            )
            """)
            cur.execute("CREATE TABLE IF NOT EXISTS mod_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            cur.execute("""
            CREATE TABLE IF NOT EXISTS mod_score_sync_log (
                id SERIAL PRIMARY KEY,
                week_cutoff TEXT NOT NULL,
                staff_name TEXT NOT NULL,
                member_id INTEGER,
                valid_count INTEGER NOT NULL,
                score_delta INTEGER NOT NULL,
                status TEXT NOT NULL,
                message TEXT DEFAULT '',
                synced_at TEXT NOT NULL,
                UNIQUE(week_cutoff, staff_name)
            )
            """)
            for k, v in {"cutoff_weekday": "2", "cutoff_hour": "22", "cutoff_minute": "0"}.items():
                cur.execute("INSERT INTO mod_settings (key, value) VALUES (%s, %s) ON CONFLICT (key) DO NOTHING", (k, v))

            cur.execute("""
            CREATE TABLE IF NOT EXISTS voice_records (
                id SERIAL PRIMARY KEY,
                staff_name TEXT NOT NULL,
                room TEXT NOT NULL,
                start_date TEXT NOT NULL,
                end_date TEXT NOT NULL,
                end_time TEXT NOT NULL,
                end_dt TEXT NOT NULL,
                cutoff_date TEXT NOT NULL,
                duration_str TEXT NOT NULL,
                duration_seconds INTEGER NOT NULL,
                is_valid_score INTEGER DEFAULT 1,
                note TEXT DEFAULT '',
                created_at TEXT NOT NULL
            )
            """)
            cur.execute("CREATE TABLE IF NOT EXISTS voice_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            cur.execute("""
            CREATE TABLE IF NOT EXISTS voice_score_sync_log (
                id SERIAL PRIMARY KEY,
                week_cutoff TEXT NOT NULL,
                staff_name TEXT NOT NULL,
                member_id INTEGER,
                total_seconds INTEGER NOT NULL,
                score_delta INTEGER NOT NULL,
                status TEXT NOT NULL,
                message TEXT DEFAULT '',
                synced_at TEXT NOT NULL,
                UNIQUE(week_cutoff, staff_name)
            )
            """)
            for k, v in {"cutoff_weekday": "2", "cutoff_hour": "22", "cutoff_minute": "0"}.items():
                cur.execute("INSERT INTO voice_settings (key, value) VALUES (%s, %s) ON CONFLICT (key) DO NOTHING", (k, v))

            cur.execute("""
            CREATE TABLE IF NOT EXISTS suggestion_box (
                id SERIAL PRIMARY KEY,
                author_username TEXT NOT NULL,
                author_nickname TEXT NOT NULL,
                author_grade TEXT DEFAULT '-',
                category TEXT DEFAULT '일반건의',
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                status TEXT DEFAULT '접수됨',
                admin_reply TEXT DEFAULT '',
                replied_by TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT DEFAULT ''
            )
            """)

            cur.execute("""
            CREATE TABLE IF NOT EXISTS site_chat_messages (
                id SERIAL PRIMARY KEY,
                username TEXT NOT NULL,
                nickname TEXT NOT NULL,
                grade TEXT DEFAULT '-',
                message TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """)

            cur.execute("""
            CREATE TABLE IF NOT EXISTS alba_jobs (
                id SERIAL PRIMARY KEY,
                title TEXT NOT NULL,
                description TEXT DEFAULT '',
                reward_points INTEGER NOT NULL DEFAULT 10,
                creator_grade TEXT DEFAULT 'MP',
                self_pay_points INTEGER DEFAULT 0,
                bank_pay_points INTEGER DEFAULT 0,
                approval_status TEXT DEFAULT '승인완료',
                status TEXT DEFAULT '모집중',
                booked_by TEXT DEFAULT '',
                booked_at TEXT DEFAULT '',
                proof_url TEXT DEFAULT '',
                proof_image TEXT DEFAULT '',
                proof_memo TEXT DEFAULT '',
                submitted_at TEXT DEFAULT '',
                reviewed_by TEXT DEFAULT '',
                reviewed_at TEXT DEFAULT '',
                created_by TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """)
            cur.execute("ALTER TABLE alba_jobs ADD COLUMN IF NOT EXISTS creator_grade TEXT DEFAULT 'MP'")
            cur.execute("ALTER TABLE alba_jobs ADD COLUMN IF NOT EXISTS self_pay_points INTEGER DEFAULT 0")
            cur.execute("ALTER TABLE alba_jobs ADD COLUMN IF NOT EXISTS bank_pay_points INTEGER DEFAULT 0")
            cur.execute("ALTER TABLE alba_jobs ADD COLUMN IF NOT EXISTS approval_status TEXT DEFAULT '승인완료'")

        else:
            cur.execute("CREATE TABLE IF NOT EXISTS admins (username TEXT PRIMARY KEY, password_hash TEXT NOT NULL)")
            cur.execute("SELECT COUNT(*) FROM admins")
            if cur.fetchone()[0] == 0:
                cur.execute("INSERT INTO admins (username, password_hash) VALUES (?, ?)", ("admin", hash_pw("1234")))

            cur.execute("""
            CREATE TABLE IF NOT EXISTS members (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nickname TEXT UNIQUE NOT NULL,
                role TEXT DEFAULT '부방',
                grade TEXT DEFAULT 'M1',
                points INTEGER DEFAULT 0,
                vacation_days INTEGER DEFAULT 0,
                status TEXT DEFAULT '활동중',
                joined_at TEXT
            )
            """)

            cur.execute("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                nickname TEXT UNIQUE NOT NULL,
                approval_status TEXT DEFAULT '대기중',
                created_at TEXT NOT NULL,
                approved_at TEXT DEFAULT ''
            )
            """)

            if not cur.execute("SELECT id FROM users WHERE username = 'admin'").fetchone():
                cur.execute(
                    "INSERT OR IGNORE INTO users (username, password_hash, nickname, approval_status, created_at, approved_at) VALUES (?, ?, ?, '승인완료', ?, ?)",
                    ("admin", hash_pw("1234"), "총괄관리자", now_str, now_str),
                )
            if not cur.execute("SELECT id FROM members WHERE nickname = '총괄관리자'").fetchone():
                cur.execute(
                    "INSERT OR IGNORE INTO members (nickname, role, grade, points, vacation_days, status, joined_at) VALUES ('총괄관리자', '총괄', 'MP', 0, 0, '활동중', ?)",
                    (now_str,),
                )

            cur.execute("CREATE TABLE IF NOT EXISTS system_options (opt_key TEXT PRIMARY KEY, opt_value TEXT NOT NULL)")

            cur.execute("""
            CREATE TABLE IF NOT EXISTS vacation_rule_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL,
                days INTEGER NOT NULL DEFAULT 1,
                monthly_limit INTEGER,
                is_discretionary INTEGER DEFAULT 0,
                guide TEXT DEFAULT ''
            )
            """)
            if cur.execute("SELECT COUNT(*) FROM vacation_rule_items").fetchone()[0] == 0:
                cur.executemany(
                    "INSERT INTO vacation_rule_items (name, days, monthly_limit, is_discretionary, guide) VALUES (?,?,?,?,?)",
                    DEFAULT_VACATION_RULES,
                )

            cur.execute("""
            CREATE TABLE IF NOT EXISTS activity_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                app_name TEXT NOT NULL,
                username TEXT NOT NULL,
                nickname TEXT NOT NULL,
                grade TEXT DEFAULT '-',
                action TEXT NOT NULL,
                detail TEXT DEFAULT '',
                created_at TEXT NOT NULL
            )
            """)

            cur.execute("""
            CREATE TABLE IF NOT EXISTS logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                member_id INTEGER,
                season TEXT,
                week TEXT,
                log_type TEXT,
                category TEXT,
                minutes INTEGER DEFAULT 0,
                points_delta INTEGER NOT NULL,
                vacation_delta INTEGER DEFAULT 0,
                memo TEXT,
                created_at TEXT,
                FOREIGN KEY(member_id) REFERENCES members(id)
            )
            """)

            cur.execute("""
            CREATE TABLE IF NOT EXISTS shop_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                item_name TEXT NOT NULL,
                price INTEGER NOT NULL,
                description TEXT,
                stock INTEGER DEFAULT 99,
                early_access_days INTEGER DEFAULT 0,
                released_at TEXT DEFAULT ''
            )
            """)

            cur.execute("""
            CREATE TABLE IF NOT EXISTS shop_orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                member_id INTEGER,
                item_name TEXT,
                price INTEGER,
                status TEXT DEFAULT '대기중',
                created_at TEXT,
                FOREIGN KEY(member_id) REFERENCES members(id)
            )
            """)

            cur.execute("""
            CREATE TABLE IF NOT EXISTS vacation_requests (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                member_id INTEGER,
                category TEXT NOT NULL,
                requested_days INTEGER NOT NULL,
                proof_memo TEXT,
                proof_image TEXT,
                status TEXT DEFAULT '대기중',
                request_month TEXT,
                created_at TEXT,
                FOREIGN KEY(member_id) REFERENCES members(id)
            )
            """)

            cur.execute("""
            CREATE TABLE IF NOT EXISTS mod_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                target_name TEXT NOT NULL,
                action_date TEXT NOT NULL,
                action_time TEXT NOT NULL,
                action_dt TEXT NOT NULL,
                cutoff_date TEXT NOT NULL,
                room TEXT NOT NULL,
                action_type TEXT NOT NULL,
                reason TEXT NOT NULL,
                staff_name TEXT NOT NULL,
                is_valid_score INTEGER DEFAULT 1,
                review_status TEXT DEFAULT '정상유지',
                note TEXT DEFAULT '',
                warning_count INTEGER DEFAULT 0,
                action_detail TEXT DEFAULT '',
                evidence_image TEXT DEFAULT '',
                timer_end_dt TEXT DEFAULT '',
                timer_notified INTEGER DEFAULT 0,
                created_at TEXT NOT NULL
            )
            """)
            cur.execute("CREATE TABLE IF NOT EXISTS mod_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            cur.execute("""
            CREATE TABLE IF NOT EXISTS mod_score_sync_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                week_cutoff TEXT NOT NULL,
                staff_name TEXT NOT NULL,
                member_id INTEGER,
                valid_count INTEGER NOT NULL,
                score_delta INTEGER NOT NULL,
                status TEXT NOT NULL,
                message TEXT DEFAULT '',
                synced_at TEXT NOT NULL,
                UNIQUE(week_cutoff, staff_name)
            )
            """)
            for k, v in {"cutoff_weekday": "2", "cutoff_hour": "22", "cutoff_minute": "0"}.items():
                cur.execute("INSERT OR IGNORE INTO mod_settings (key, value) VALUES (?, ?)", (k, v))

            cur.execute("""
            CREATE TABLE IF NOT EXISTS voice_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                staff_name TEXT NOT NULL,
                room TEXT NOT NULL,
                start_date TEXT NOT NULL,
                end_date TEXT NOT NULL,
                end_time TEXT NOT NULL,
                end_dt TEXT NOT NULL,
                cutoff_date TEXT NOT NULL,
                duration_str TEXT NOT NULL,
                duration_seconds INTEGER NOT NULL,
                is_valid_score INTEGER DEFAULT 1,
                note TEXT DEFAULT '',
                created_at TEXT NOT NULL
            )
            """)
            cur.execute("CREATE TABLE IF NOT EXISTS voice_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            cur.execute("""
            CREATE TABLE IF NOT EXISTS voice_score_sync_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                week_cutoff TEXT NOT NULL,
                staff_name TEXT NOT NULL,
                member_id INTEGER,
                total_seconds INTEGER NOT NULL,
                score_delta INTEGER NOT NULL,
                status TEXT NOT NULL,
                message TEXT DEFAULT '',
                synced_at TEXT NOT NULL,
                UNIQUE(week_cutoff, staff_name)
            )
            """)
            for k, v in {"cutoff_weekday": "2", "cutoff_hour": "22", "cutoff_minute": "0"}.items():
                cur.execute("INSERT OR IGNORE INTO voice_settings (key, value) VALUES (?, ?)", (k, v))

            cur.execute("""
            CREATE TABLE IF NOT EXISTS suggestion_box (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                author_username TEXT NOT NULL,
                author_nickname TEXT NOT NULL,
                author_grade TEXT DEFAULT '-',
                category TEXT DEFAULT '일반건의',
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                status TEXT DEFAULT '접수됨',
                admin_reply TEXT DEFAULT '',
                replied_by TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT DEFAULT ''
            )
            """)

            cur.execute("""
            CREATE TABLE IF NOT EXISTS site_chat_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL,
                nickname TEXT NOT NULL,
                grade TEXT DEFAULT '-',
                message TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """)

            cur.execute("""
            CREATE TABLE IF NOT EXISTS alba_jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                description TEXT DEFAULT '',
                reward_points INTEGER NOT NULL DEFAULT 10,
                creator_grade TEXT DEFAULT 'MP',
                self_pay_points INTEGER DEFAULT 0,
                bank_pay_points INTEGER DEFAULT 0,
                approval_status TEXT DEFAULT '승인완료',
                status TEXT DEFAULT '모집중',
                booked_by TEXT DEFAULT '',
                booked_at TEXT DEFAULT '',
                proof_url TEXT DEFAULT '',
                proof_image TEXT DEFAULT '',
                proof_memo TEXT DEFAULT '',
                submitted_at TEXT DEFAULT '',
                reviewed_by TEXT DEFAULT '',
                reviewed_at TEXT DEFAULT '',
                created_by TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """)

        ensure_aux_tables(conn)
        conn.commit()
    finally:
        _release_conn(conn)
