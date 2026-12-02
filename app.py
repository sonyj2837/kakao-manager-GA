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


def init_db():
    conn = get_conn()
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

        # 가상 주식 / 반자동 결산 / 은행 / 잭팟 / 로또 테이블
        cur.execute("""
        CREATE TABLE IF NOT EXISTS stock_market (
            id SERIAL PRIMARY KEY,
            name TEXT UNIQUE NOT NULL,
            current_price INTEGER NOT NULL DEFAULT 1000,
            min_price INTEGER NOT NULL DEFAULT 300,
            last_headcount INTEGER NOT NULL DEFAULT 0,
            last_chat_count INTEGER NOT NULL DEFAULT 0,
            last_delta INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL
        )
        """)
        cur.execute("""
        CREATE TABLE IF NOT EXISTS stock_holdings (
            member_id INTEGER REFERENCES members(id),
            stock_id INTEGER REFERENCES stock_market(id),
            shares INTEGER NOT NULL DEFAULT 0,
            avg_price INTEGER NOT NULL DEFAULT 1000,
            PRIMARY KEY (member_id, stock_id)
        )
        """)
        cur.execute("""
        CREATE TABLE IF NOT EXISTS semi_settlement_logs (
            id SERIAL PRIMARY KEY,
            stock_id INTEGER REFERENCES stock_market(id),
            auto_mod_count INTEGER DEFAULT 0,
            auto_vr_seconds INTEGER DEFAULT 0,
            auto_score INTEGER DEFAULT 0,
            headcount_now INTEGER DEFAULT 0,
            chat_count_input INTEGER DEFAULT 0,
            chat_score INTEGER DEFAULT 0,
            manual_score INTEGER DEFAULT 0,
            total_score INTEGER DEFAULT 0,
            price_before INTEGER DEFAULT 1000,
            price_after INTEGER DEFAULT 1000,
            settled_by TEXT NOT NULL,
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
        cur.execute("PRAGMA table_info(shop_items)")
        shop_cols = [c["name"] for c in cur.fetchall()]
        if "early_access_days" not in shop_cols:
            cur.execute("ALTER TABLE shop_items ADD COLUMN early_access_days INTEGER DEFAULT 0")
        if "released_at" not in shop_cols:
            cur.execute("ALTER TABLE shop_items ADD COLUMN released_at TEXT DEFAULT ''")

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
        cur.execute("PRAGMA table_info(mod_records)")
        mod_cols = [c["name"] for c in cur.fetchall()]
        for col_sql in [
            ("evidence_image", "ALTER TABLE mod_records ADD COLUMN evidence_image TEXT DEFAULT ''"),
            ("warning_count", "ALTER TABLE mod_records ADD COLUMN warning_count INTEGER DEFAULT 0"),
            ("action_detail", "ALTER TABLE mod_records ADD COLUMN action_detail TEXT DEFAULT ''"),
            ("timer_end_dt", "ALTER TABLE mod_records ADD COLUMN timer_end_dt TEXT DEFAULT ''"),
            ("timer_notified", "ALTER TABLE mod_records ADD COLUMN timer_notified INTEGER DEFAULT 0"),
        ]:
            if col_sql[0] not in mod_cols:
                cur.execute(col_sql[1])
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
        cur.execute("PRAGMA table_info(alba_jobs)")
        alba_cols = [c["name"] for c in cur.fetchall()]
        for acol, asql in [
            ("creator_grade", "ALTER TABLE alba_jobs ADD COLUMN creator_grade TEXT DEFAULT 'MP'"),
            ("self_pay_points", "ALTER TABLE alba_jobs ADD COLUMN self_pay_points INTEGER DEFAULT 0"),
            ("bank_pay_points", "ALTER TABLE alba_jobs ADD COLUMN bank_pay_points INTEGER DEFAULT 0"),
            ("approval_status", "ALTER TABLE alba_jobs ADD COLUMN approval_status TEXT DEFAULT '승인완료'"),
        ]:
            if acol not in alba_cols:
                cur.execute(asql)

        cur.execute("""
        CREATE TABLE IF NOT EXISTS stock_market (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE NOT NULL,
            current_price INTEGER NOT NULL DEFAULT 1000,
            min_price INTEGER NOT NULL DEFAULT 300,
            last_headcount INTEGER NOT NULL DEFAULT 0,
            last_chat_count INTEGER NOT NULL DEFAULT 0,
            last_delta INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL
        )
        """)
        cur.execute("""
        CREATE TABLE IF NOT EXISTS stock_holdings (
            member_id INTEGER,
            stock_id INTEGER,
            shares INTEGER NOT NULL DEFAULT 0,
            avg_price INTEGER NOT NULL DEFAULT 1000,
            PRIMARY KEY (member_id, stock_id)
        )
        """)
        cur.execute("""
        CREATE TABLE IF NOT EXISTS semi_settlement_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            stock_id INTEGER,
            auto_mod_count INTEGER DEFAULT 0,
            auto_vr_seconds INTEGER DEFAULT 0,
            auto_score INTEGER DEFAULT 0,
            headcount_now INTEGER DEFAULT 0,
            chat_count_input INTEGER DEFAULT 0,
            chat_score INTEGER DEFAULT 0,
            manual_score INTEGER DEFAULT 0,
            total_score INTEGER DEFAULT 0,
            price_before INTEGER DEFAULT 1000,
            price_after INTEGER DEFAULT 1000,
            settled_by TEXT NOT NULL,
            created_at TEXT NOT NULL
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

    # 기본 상점 아이템 시드 (없을 때만 추가)
    existing_names = {r["item_name"] for r in cur.execute("SELECT item_name FROM shop_items").fetchall()}
    for s_name, s_price, s_desc, s_stock, s_ea in DEFAULT_SHOP_ITEMS:
        if s_name not in existing_names:
            cur.execute(
                "INSERT INTO shop_items (item_name, price, description, stock, early_access_days, released_at) VALUES (?,?,?,?,?,?)",
                (s_name, s_price, s_desc, s_stock, s_ea, now_str),
            )

    # 기본 종목 시드 (초기 1,000원, 하한가 300원)
    if cur.execute("SELECT COUNT(*) AS cnt FROM stock_market").fetchone()["cnt" if use_pg else 0] == 0:
        for st_name in ["소통방 지수", "거래방 지수", "거방1 지수"]:
            cur.execute(
                "INSERT INTO stock_market (name, current_price, min_price, last_headcount, last_chat_count, last_delta, updated_at) VALUES (?,1000,300,0,0,0,?)",
                (st_name, now_str),
            )

    conn.commit()
    _release_conn(conn)


@st.cache_resource(show_spinner=False)
def _run_init_db_once(db_mode_key: str):
    init_db()
    return True


try:
    _run_init_db_once("pg" if is_postgres_configured() else "sq")
except Exception as _init_err:
    st.session_state["db_status_msg"] = f"DB 초기화 경고: {_init_err}"


# ==========================================
# 3. 동적 옵션 · 등급 · 결산 · 주식 · 은행 · 알림 헬퍼
# ==========================================
@st.cache_data(ttl=15, show_spinner=False)
def _cached_all_options(db_mode_key: str) -> dict[str, str]:
    conn = get_conn()
    rows = conn.execute("SELECT opt_key, opt_value FROM system_options").fetchall()
    _release_conn(conn)
    return {str(r["opt_key"]): str(r["opt_value"]) for r in rows}


@st.cache_data(ttl=30, show_spinner=False)
def _cached_vacation_rules(db_mode_key: str) -> list[dict]:
    conn = get_conn()
    rows = conn.execute("SELECT * FROM vacation_rule_items ORDER BY id ASC").fetchall()
    _release_conn(conn)
    return [dict(r) for r in rows]


@st.cache_data(ttl=10, show_spinner=False)
def _cached_members(db_mode_key: str, only_active: bool) -> list[dict]:
    conn = get_conn()
    q = "SELECT * FROM members" + (" WHERE status = '활동중'" if only_active else "") + " ORDER BY points DESC, nickname ASC"
    rows = conn.execute(q).fetchall()
    _release_conn(conn)
    return [dict(r) for r in rows]


@st.cache_data(ttl=20, show_spinner=False)
def _cached_tbl_settings(db_mode_key: str, table_name: str) -> dict:
    conn = get_conn()
    rows = conn.execute(f"SELECT key, value FROM {table_name}").fetchall()
    _release_conn(conn)
    s = {r["key"]: r["value"] for r in rows}
    return {"cutoff_weekday": int(s.get("cutoff_weekday", 2)), "cutoff_hour": int(s.get("cutoff_hour", 22)), "cutoff_minute": int(s.get("cutoff_minute", 0))}


def _clear_fast_caches():
    try:
        _cached_all_options.clear()
        _cached_members.clear()
        _cached_vacation_rules.clear()
        _cached_tbl_settings.clear()
    except Exception:
        pass


def get_opt_str(key: str, default: str) -> str:
    db_key = "pg" if is_postgres_configured() else "sq"
    opts = _cached_all_options(db_key)
    val = opts.get(key, "")
    return val if val.strip() else default


def set_opt_str(key: str, val: str):
    conn = get_conn()
    if is_postgres_configured():
        conn.execute(
            "INSERT INTO system_options (opt_key, opt_value) VALUES (%s, %s) ON CONFLICT(opt_key) DO UPDATE SET opt_value=EXCLUDED.opt_value",
            (key, str(val)),
        )
    else:
        conn.execute(
            "INSERT INTO system_options (opt_key, opt_value) VALUES (?, ?) ON CONFLICT(opt_key) DO UPDATE SET opt_value=excluded.opt_value",
            (key, str(val)),
        )
    conn.commit()
    _release_conn(conn)
    _clear_fast_caches()


def get_opt_int(key: str, default: int) -> int:
    try:
        return int(get_opt_str(key, str(default)))
    except Exception:
        return default


def get_option_list(opt_key: str, default_list: list[str]) -> list[str]:
    conn = get_conn()
    row = conn.execute("SELECT opt_value FROM system_options WHERE opt_key = ?", (opt_key,)).fetchone()
    _release_conn(conn)
    if not row or not row["opt_value"].strip():
        return default_list
    items = [x.strip() for x in row["opt_value"].splitlines() if x.strip()]
    return items if items else default_list


def save_option_list(opt_key: str, items: list[str]):
    cleaned = "\n".join([x.strip() for x in items if x.strip()])
    set_opt_str(opt_key, cleaned)


def get_grade_thresholds() -> list[tuple[int, str]]:
    m4 = get_opt_int("grade_m4", 300)
    m3 = get_opt_int("grade_m3", 200)
    m2 = get_opt_int("grade_m2", 100)
    return [(m4, "M4"), (m3, "M3"), (m2, "M2"), (0, "M1")]


def calculate_grade(points: int, current_grade: str) -> str:
    if current_grade in ["MP", "MS"]:
        return current_grade
    for threshold, grade in reversed(get_grade_thresholds()):
        if points >= threshold:
            return grade
    return "M1"


def is_manager_grade(user: dict | None) -> bool:
    if not user:
        return False
    return str(user.get("grade", "")).upper() in MANAGER_GRADES or str(user.get("username", "")) == "admin"


def get_stock_sell_fee_pct(grade: str) -> int:
    g = (grade or "M1").upper()
    defaults = {"MP": 5, "MS": 5, "M4": 8, "M3": 10, "M2": 12, "M1": 15}
    return get_opt_int(f"stock_fee_{g}", defaults.get(g, 10))


def get_grade_fee_discount_pct(grade: str) -> int:
    g = (grade or "M1").upper()
    mapping = {"M1": 0, "M2": 5, "M3": 10, "M4": 15, "MS": 20, "MP": 20}
    return mapping.get(g, 0)


def is_early_access_eligible(grade: str) -> bool:
    return (grade or "M1").upper() in ("M3", "M4", "MS", "MP")


def is_stock_buy_allowed(dt: datetime | None = None) -> tuple[bool, str]:
    cur_t = (dt or now_kst()).time()
    start_h = get_opt_int("buy_lock_start_h", 0)
    start_m = get_opt_int("buy_lock_start_m", 0)
    end_h = get_opt_int("buy_lock_end_h", 7)
    end_m = get_opt_int("buy_lock_end_m", 0)
    t_start = time(start_h, start_m)
    t_end = time(end_h, end_m)
    if t_start <= t_end:
        locked = t_start <= cur_t < t_end
    else:
        locked = cur_t >= t_start or cur_t < t_end
    if locked:
        return False, f"매수 제한 시간({t_start.strftime('%H:%M')}~{t_end.strftime('%H:%M')})입니다."
    return True, "매수 가능"


def calc_chat_settlement_score(chat_count: int) -> tuple[bool, int]:
    """소통: 챗수 500건 통과, 이후 500건당 10점"""
    base_req = max(1, get_opt_int("chat_pass_cnt", 500))
    step_cnt = max(1, get_opt_int("chat_step_cnt", 500))
    step_pts = get_opt_int("chat_step_pts", 10)
    passed = chat_count >= base_req
    if not passed:
        return False, 0
    extra = max(0, chat_count - base_req)
    bonus = (extra // step_cnt) * step_pts
    return True, bonus


def get_vacation_rules() -> list[dict]:
    db_key = "pg" if is_postgres_configured() else "sq"
    return _cached_vacation_rules(db_key)


def get_members(only_active=False):
    db_key = "pg" if is_postgres_configured() else "sq"
    return _cached_members(db_key, bool(only_active))


def get_member_by_nickname(nickname: str) -> dict | None:
    conn = get_conn()
    row = conn.execute("SELECT * FROM members WHERE nickname = ?", (nickname,)).fetchone()
    _release_conn(conn)
    return dict(row) if row else None


def adjust_member_points(member_id: int, delta_points: int, season: str = "시즌통합", week: str = "실시간", category: str = "포인트변동", memo: str = "") -> tuple[bool, str]:
    conn = get_conn()
    m = conn.execute("SELECT id, nickname, points, grade FROM members WHERE id = ?", (member_id,)).fetchone()
    if not m:
        _release_conn(conn)
        return False, "회원을 찾을 수 없습니다."
    if m["points"] + delta_points < 0:
        _release_conn(conn)
        return False, "보유 포인트가 부족합니다."
    now = now_kst().strftime("%Y-%m-%d %H:%M:%S")
    npts = m["points"] + int(delta_points)
    og = m["grade"] or "M1"
    ng = og if og in ["MP", "MS"] else calculate_grade(npts, og)
    conn.execute("UPDATE members SET points = ?, grade = ? WHERE id = ?", (npts, ng, member_id))
    conn.execute(
        "INSERT INTO logs (member_id, season, week, log_type, category, minutes, points_delta, vacation_delta, memo, created_at) VALUES (?,?,?,?,?,0,?,0,?,?)",
        (member_id, season, week, "포인트변동", category, int(delta_points), memo, now),
    )
    conn.commit()
    _release_conn(conn)
    _clear_fast_caches()
    return True, f"완료 ({npts}P)"


def record_performance(member_id: int, season: str, week: str, category: str, points: int, vacation_days: int, memo: str = ""):
    conn = get_conn()
    now = now_kst().strftime("%Y-%m-%d %H:%M:%S")
    m = conn.execute("SELECT points, grade FROM members WHERE id = ?", (member_id,)).fetchone()
    new_points = max(0, m["points"] + points)
    old_grade = m["grade"] or "M1"
    new_grade = old_grade if old_grade in ["MP", "MS"] else calculate_grade(new_points, old_grade)
    conn.execute("UPDATE members SET points = ?, grade = ?, vacation_days = vacation_days + ? WHERE id = ?", (new_points, new_grade, vacation_days, member_id))
    conn.execute(
        "INSERT INTO logs (member_id, season, week, log_type, category, minutes, points_delta, vacation_delta, memo, created_at) VALUES (?,?,?,'실적지급',?,0,?,?,?,?)",
        (member_id, season, week, category, points, vacation_days, memo, now),
    )
    conn.commit()
    _release_conn(conn)
    _clear_fast_caches()
    return f" 🎉 등급 변동: [{old_grade}] ➔ [{new_grade}]!" if new_grade != old_grade else ""


def get_logs(limit=100):
    conn = get_conn()
    rows = conn.execute("SELECT l.*, m.nickname, m.grade FROM logs l JOIN members m ON l.member_id = m.id ORDER BY l.id DESC LIMIT ?", (limit,)).fetchall()
    _release_conn(conn)
    return [dict(r) for r in rows]


def get_tbl_settings(table_name: str) -> dict:
    db_key = "pg" if is_postgres_configured() else "sq"
    return _cached_tbl_settings(db_key, table_name)


def save_tbl_setting(table_name: str, key: str, value: str):
    conn = get_conn()
    if is_postgres_configured():
        conn.execute(f"INSERT INTO {table_name} (key, value) VALUES (%s, %s) ON CONFLICT(key) DO UPDATE SET value=EXCLUDED.value", (key, str(value)))
    else:
        conn.execute(f"INSERT INTO {table_name} (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))
    conn.commit()
    _release_conn(conn)
    _clear_fast_caches()


def get_cutoff_date_str(dt: datetime, cw: int, ch: int, cm: int) -> str:
    wd = dt.weekday()
    ct = time(ch, cm, 0)
    if wd == cw:
        td = dt.date() if dt.time() <= ct else dt.date() + timedelta(days=7)
    else:
        td = dt.date() + timedelta(days=(cw - wd) % 7)
    return td.strftime("%Y-%m-%d")


def recalculate_cutoffs(record_table: str, dt_col: str, cw: int, ch: int, cm: int):
    conn = get_conn()
    for r in conn.execute(f"SELECT id, {dt_col} FROM {record_table}").fetchall():
        nc = get_cutoff_date_str(datetime.strptime(r[dt_col], "%Y-%m-%d %H:%M"), cw, ch, cm)
        conn.execute(f"UPDATE {record_table} SET cutoff_date = ? WHERE id = ?", (nc, r["id"]))
    conn.commit()
    _release_conn(conn)


def parse_date_str(raw_date: str) -> date:
    digits = re.sub(r"[^0-9]", "", raw_date.strip())
    if len(digits) == 6:
        return date(2000 + int(digits[:2]), int(digits[2:4]), int(digits[4:6]))
    if len(digits) == 8:
        return date(int(digits[:4]), int(digits[4:6]), int(digits[6:8]))
    raise ValueError(f"날짜 형식 오류: {raw_date}")


def parse_time_str(raw_time: str) -> time:
    m = re.match(r"^\s*(\d{1,2})\s*:\s*(\d{2})\s*$", raw_time)
    if not m:
        raise ValueError(f"시간 형식 오류: {raw_time}")
    return time(int(m.group(1)), int(m.group(2)))


def encode_uploaded_image(uploaded_file) -> str:
    if uploaded_file is None:
        return ""
    return "b64:" + base64.b64encode(uploaded_file.getvalue()).decode("utf-8")


def render_saved_image(val: str, caption: str = ""):
    if not val or not str(val).strip():
        return
    s = str(val).strip()
    if s.startswith("b64:"):
        st.image(base64.b64decode(s[4:]), caption=caption, width=260)
    else:
        st.image(s, caption=caption, width=260)


def normalize_room_name(raw: str, known_rooms: list[str]) -> str:
    s = re.sub(r"\s+", "", raw or "")
    if not s:
        return ""
    alias = {
        "거방1호점": "거방1",
        "1호점": "거방1",
        "거방": "거방1",
        "거래방": "거래방",
        "소통방": "소통방",
        "2호점": "2호점",
        "거방2호점": "2호점",
    }
    if s in alias:
        return alias[s]
    for kr in known_rooms:
        if re.sub(r"\s+", "", kr) == s:
            return kr
    return raw.strip()


def parse_korean_time_token(txt: str) -> time | None:
    m1 = re.search(r"(\d{1,2})\s*:\s*(\d{2})(?:\s*:\s*\d{2})?", txt)
    if m1:
        h, mi = int(m1.group(1)), int(m1.group(2))
        if 0 <= h <= 23 and 0 <= mi <= 59:
            return time(h, mi)
    m2 = re.search(r"(오전|오후)?\s*(\d{1,2})\s*시\s*(\d{1,2})\s*분?", txt)
    if m2:
        ampm, h, mi = m2.group(1), int(m2.group(2)), int(m2.group(3))
        if ampm == "오후" and h < 12:
            h += 12
        elif ampm == "오전" and h == 12:
            h = 0
        if 0 <= h <= 23 and 0 <= mi <= 59:
            return time(h, mi)
    return None


def parse_korean_date_token(txt: str, default_date: date) -> tuple[date, str]:
    m = re.search(r"(20\d{2}|\d{2})[.\-/](\d{1,2})[.\-/](\d{1,2})", txt)
    if m:
        y, mo, d = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if y < 100:
            y += 2000
        try:
            return date(y, mo, d), m.group(0)
        except ValueError:
            pass
    m6 = re.search(r"(?<!\d)(20\d{6}|\d{6})(?!\d)", txt)
    if m6:
        digits = m6.group(1)
        try:
            return parse_date_str(digits), digits
        except ValueError:
            pass
    m_kr = re.search(r"(?:(20\d{2}|\d{2})\s*년\s*)?(\d{1,2})\s*월\s*(\d{1,2})\s*일", txt)
    if m_kr:
        y = int(m_kr.group(1)) if m_kr.group(1) else default_date.year
        if y < 100:
            y += 2000
        try:
            return date(y, int(m_kr.group(2)), int(m_kr.group(3))), m_kr.group(0)
        except ValueError:
            pass
    return default_date, ""


def smart_parse_mod_paste(raw_text: str, known_rooms: list[str], default_staff: str) -> list[dict]:
    raw_lines = [l.strip() for l in raw_text.splitlines() if l.strip()]
    if not raw_lines:
        return []
    blocks: list[list[str]] = []
    cur: list[str] = []

    def is_new_record_start(line: str, prev_lines: list[str]) -> bool:
        if not prev_lines:
            return False
        if line.startswith("@"):
            return True
        if re.match(r"^[-•*]\s*닉\s*[:：]", line):
            return True
        if line.count("/") >= 3 and not line.startswith("사유") and not line.startswith("추방사유"):
            return True
        prev_joined = " ".join(prev_lines)
        has_prev_body = any(k in prev_joined for k in ("사유", "경고", "강퇴", "추방", "내풀", "영구", "클홍"))
        has_new_header = bool(re.search(r"(경고\s*\d*|강퇴|추방|영구|내풀)", line)) and not re.match(r"^(사유|추방사유|소통방|거방|거래방|2호점|\d{2,4}[.\-/])", line)
        if has_prev_body and has_new_header and len(prev_lines) >= 2:
            return True
        return False

    for line in raw_lines:
        if is_new_record_start(line, cur):
            blocks.append(cur)
            cur = [line]
        else:
            cur.append(line)
    if cur:
        blocks.append(cur)

    results: list[dict] = []
    today_d = today_kst()
    room_pattern = re.compile(r"(거방\s*1호점|거방\s*1|거방1|거방|거래방|소통방|2호점|거방2호점)")

    for blk in blocks:
        joined = " / ".join(blk)
        work = joined
        dt_date, date_tok = parse_korean_date_token(work, today_d)
        if date_tok:
            work = work.replace(date_tok, " ", 1)
        dt_time = parse_korean_time_token(work) or time(0, 0)
        room_found = ""
        rm_m = room_pattern.search(joined)
        if rm_m:
            room_found = normalize_room_name(rm_m.group(1), known_rooms)
        if not room_found:
            room_found = known_rooms[0] if known_rooms else "기타"

        if "내풀" in joined and ("추방" in joined or "강퇴" in joined):
            action_type, action_detail = "내풀", "추방 후 내풀"
        elif "내풀" in joined:
            action_type, action_detail = "내풀", "즉시풀기" if "즉시" in joined else "영구"
        elif "영구" in joined or "강퇴" in joined or "추방" in joined or "내보냈습니다" in joined:
            action_type, action_detail = "강퇴", "영구"
        else:
            wm = re.search(r"경고\s*(\d+)?\s*회?", joined)
            warn_cnt = int(wm.group(1)) if wm and wm.group(1) else 1
            action_type, action_detail = "경고", f"{warn_cnt}회"

        rsn_m = re.search(r"(?:추방\s*사유|사유)\s*[:：\-]?\s*([^/\n]+(?:\s*/\s*[^/\n]+)?)", joined)
        reason = ""
        if rsn_m:
            cand = re.sub(r"(20\d{2}|\d{2})[.\-/]\d{1,2}[.\-/]\d{1,2}.*$", "", rsn_m.group(1).strip()).strip()
            cand = room_pattern.sub("", cand).strip(" /:-")
            reason = cand
        if not reason:
            parts = [p.strip() for p in joined.split("/") if p.strip()]
            for p in reversed(parts):
                p_clean = room_pattern.sub("", p).strip()
                if p_clean and not re.fullmatch(r"[\d.:\s시분초~\-]+", p_clean):
                    reason = p_clean
                    break
        if not reason:
            reason = "기타"

        first_line = blk[0]
        if "@" in first_line:
            header_cut = re.split(r"(?:경고\s*\d*\s*회?|강퇴|추방|영구|내풀|추방사유|사유\s*[:：\-])", first_line)[0]
            targets = [m.strip() for m in header_cut.split("@") if m.strip()] or ["미상대상자"]
        else:
            nm_m = re.match(r"^[-•*]?\s*닉\s*[:：]\s*(.+)$", first_line)
            base_line = nm_m.group(1).strip() if nm_m else first_line
            cand_nick = base_line.split("/", 1)[0].strip() if ("/" in base_line and not re.match(r"^\d{2,4}[.\-/]", base_line)) else base_line
            cand_nick = re.split(r"(?:경고\s*\d*\s*회?|강퇴|추방|영구|내풀|추방사유|사유\s*[:：\-])", cand_nick)[0]
            cand_nick = room_pattern.sub("", cand_nick).lstrip("@").strip(" /:-") or "미상대상자"
            targets = [cand_nick]

        for tg in targets:
            results.append({
                "선택": True,
                "대상자": tg,
                "조치일": dt_date,
                "조치시간": dt_time.strftime("%H:%M"),
                "방": room_found,
                "조치유형": action_type,
                "횟수_기간": action_detail,
                "사유": reason,
                "담당자": default_staff,
            })
    return results


# ==========================================
# 4. ntfy 알림 & 승인 체크박스 발송
# ==========================================
def send_phone_push(title: str, message: str, event_key: str | None = None) -> tuple[bool, str]:
    if event_key:
        enabled = get_opt_str(f"notify_chk_{event_key}", "1") == "1"
        if not enabled:
            return False, f"알림 체크박스 해제됨 ({event_key})"

    ntfy_topic = get_opt_str("naepul_ntfy_topic", "").strip()
    webhook_url = get_opt_str("naepul_webhook_url", "").strip()
    sent_any = False
    errs = []

    if ntfy_topic:
        try:
            req = urllib.request.Request(
                f"https://ntfy.sh/{ntfy_topic}",
                data=message.encode("utf-8"),
                headers={"Title": title.encode("utf-8"), "Priority": "high", "Tags": "bell"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5):
                sent_any = True
        except Exception as e:
            errs.append(f"ntfy 오류: {e}")

    if webhook_url:
        try:
            payload = json.dumps({"content": f"**[{title}]**\n{message}"}).encode("utf-8")
            req = urllib.request.Request(
                webhook_url,
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=5):
                sent_any = True
        except Exception as e:
            errs.append(f"Webhook 오류: {e}")

    if not ntfy_topic and not webhook_url:
        return False, "ntfy 토픽 또는 Webhook URL이 설정되지 않았습니다."
    if sent_any:
        return True, "알림 전송 성공"
    return False, " / ".join(errs)


def fetch_ntfy_messages(limit: int = 15) -> tuple[list[dict], str]:
    ntfy_topic = get_opt_str("naepul_ntfy_topic", "").strip()
    if not ntfy_topic:
        return [], "ntfy 토픽이 설정되어 있지 않습니다."
    url = f"https://ntfy.sh/{ntfy_topic}/json?poll=1&since=24h"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "StreamlitManager/1.0"})
        with urllib.request.urlopen(req, timeout=6) as resp:
            raw_lines = resp.read().decode("utf-8", errors="replace").splitlines()
        msgs = []
        for line in raw_lines:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                if obj.get("event") == "message":
                    ts = obj.get("time", 0)
                    dt_str = datetime.fromtimestamp(ts, tz=KST).strftime("%Y-%m-%d %H:%M:%S") if ts else "-"
                    msgs.append({
                        "id": obj.get("id", ""),
                        "time": dt_str,
                        "title": obj.get("title") or "ntfy 메시지",
                        "message": obj.get("message") or "",
                    })
            except Exception:
                continue
        msgs.reverse()
        return msgs[:limit], "수신 완료"
    except Exception as e:
        return [], f"ntfy 수신 실패: {e}"


def check_and_send_naepul_timers():
    if get_opt_str("naepul_timer_enabled", "0") != "1":
        return []
    now_str = now_kst().strftime("%Y-%m-%d %H:%M:%S")
    conn = get_conn()
    due_rows = conn.execute(
        "SELECT id, target_name, room, action_type, action_detail, reason, timer_end_dt FROM mod_records WHERE timer_end_dt != '' AND timer_notified = 0 AND timer_end_dt <= ?",
        (now_str,),
    ).fetchall()
    _release_conn(conn)

    notified_list = []
    for r in due_rows:
        msg = f"대상: {r['target_name']} | 방: {r['room']}\n조치: {r['action_type']} ({r['action_detail']}) | 사유: {r['reason']}\n만료시각: {r['timer_end_dt']}"
        ok, _ = send_phone_push("⏰ 내풀 타이머 만료 알림", msg, event_key="timer")
        if ok:
            conn = get_conn()
            conn.execute("UPDATE mod_records SET timer_notified = 1 WHERE id = ?", (r["id"],))
            conn.commit()
            _release_conn(conn)
            notified_list.append(r["target_name"])
    return notified_list


def check_and_send_settlement_alert():
    if get_opt_str("settlement_alert_enabled", "0") != "1":
        return None
    s_wd = get_opt_int("settlement_weekday", 4)
    s_h = get_opt_int("settlement_hour", 21)
    s_m = get_opt_int("settlement_minute", 0)
    lead_min = max(0, get_opt_int("settlement_lead_minutes", 0))

    now_dt = now_kst()
    target_dt = datetime.combine(now_dt.date(), time(s_h, s_m, 0)) - timedelta(minutes=lead_min)
    alert_key = f"{now_dt.strftime('%Y-%m-%d')}_{s_wd}_{s_h:02d}:{s_m:02d}_lead{lead_min}"
    last_key = get_opt_str("settlement_last_fired_key", "")

    if now_dt.weekday() == s_wd and now_dt >= target_dt and last_key != alert_key:
        wd_txt = WEEKDAY_NAMES[s_wd]
        msg = f"설정된 결산 시각: 매주 {wd_txt} {s_h:02d}:{s_m:02d}\n현재 시각(KST): {now_dt.strftime('%Y-%m-%d %H:%M:%S')}\n사전 알림: {lead_min}분 전 기준"
        ok, _ = send_phone_push("📊 결산 시간 알림", msg, event_key="settlement")
        if ok:
            set_opt_str("settlement_last_fired_key", alert_key)
            return f"{wd_txt} {s_h:02d}:{s_m:02d} 결산 알림"
    return None


def log_activity(app_name: str, username: str, nickname: str, grade: str, action: str, detail: str = ""):
    conn = get_conn()
    now = now_kst().strftime("%Y-%m-%d %H:%M:%S")
    conn.execute(
        "INSERT INTO activity_logs (app_name, username, nickname, grade, action, detail, created_at) VALUES (?,?,?,?,?,?,?)",
        (app_name, username, nickname, grade, action, detail, now),
    )
    conn.commit()
    _release_conn(conn)


def register_user(username: str, password: str, nickname: str) -> tuple[bool, str]:
    uname, nick = username.strip(), nickname.strip()
    if not uname or not password or not nick:
        return False, "아이디, 비밀번호, 닉네임을 모두 입력해 주세요."
    if len(password) < 4:
        return False, "비밀번호는 4자 이상으로 설정해 주세요."
    conn = get_conn()
    now = now_kst().strftime("%Y-%m-%d %H:%M:%S")
    try:
        conn.execute(
            "INSERT INTO users (username, password_hash, nickname, approval_status, created_at) VALUES (?,?,?,'대기중',?)",
            (uname, hash_pw(password), nick, now),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        _release_conn(conn)
        return False, "이미 사용 중인 아이디 또는 닉네임입니다."
    _release_conn(conn)
    log_activity("auth", uname, nick, "-", "회원가입신청", "관리자 승인 대기")
    send_phone_push("🆕 회원가입 승인 요청", f"신청자: {nick} (@{uname})\n관리자 메뉴에서 승인해 주세요.", event_key="signup")
    return True, "회원가입 신청이 완료되었습니다! 관리자(MS/MP) 승인 후 로그인할 수 있습니다."


def authenticate_user(username: str, password: str) -> tuple[bool, str, dict | None]:
    uname = username.strip()
    conn = get_conn()
    row = conn.execute("SELECT * FROM users WHERE username = ?", (uname,)).fetchone()
    if not row or row["password_hash"] != hash_pw(password):
        _release_conn(conn)
        return False, "아이디 또는 비밀번호가 올바르지 않습니다.", None
    if row["approval_status"] == "대기중":
        _release_conn(conn)
        return False, "⏳ 관리자 승인 대기 중입니다.", None
    if row["approval_status"] == "거절됨":
        _release_conn(conn)
        return False, "❌ 가입이 거절된 계정입니다.", None
    m = conn.execute("SELECT * FROM members WHERE nickname = ?", (row["nickname"],)).fetchone()
    _release_conn(conn)
    if m and m["status"] == "해임":
        return False, "해임 처리된 계정입니다.", None
    return True, "로그인 성공", {
        "id": row["id"],
        "username": row["username"],
        "nickname": row["nickname"],
        "grade": m["grade"] if m else "M1",
        "role": m["role"] if m else "부방",
        "status": m["status"] if m else "활동중",
    }


def refresh_user_info(username: str) -> dict | None:
    conn = get_conn()
    row = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
    if not row or row["approval_status"] != "승인완료":
        _release_conn(conn)
        return None
    m = conn.execute("SELECT * FROM members WHERE nickname = ?", (row["nickname"],)).fetchone()
    _release_conn(conn)
    if m and m["status"] == "해임":
        return None
    return {
        "id": row["id"],
        "username": row["username"],
        "nickname": row["nickname"],
        "grade": m["grade"] if m else "M1",
        "role": m["role"] if m else "부방",
        "status": m["status"] if m else "활동중",
    }


def render_auth_gate(site_title: str) -> dict:
    if "auth_user" not in st.session_state:
        st.session_state.auth_user = None
    if st.session_state.auth_user:
        now_epoch = py_time.time()
        last_auth_chk = st.session_state.get("_last_auth_refresh", 0.0)
        if now_epoch - last_auth_chk > 30.0:
            st.session_state["_last_auth_refresh"] = now_epoch
            latest = refresh_user_info(st.session_state.auth_user["username"])
            st.session_state.auth_user = latest

    if not st.session_state.auth_user:
        st.title(f"🔒 {site_title}")
        t_in, t_up = st.tabs(["🔑 로그인", "📝 회원가입"])
        with t_in:
            with st.form("login_form"):
                un = st.text_input("아이디")
                pw = st.text_input("비밀번호", type="password")
                if st.form_submit_button("로그인", type="primary", use_container_width=True):
                    ok, msg, uinfo = authenticate_user(un, pw)
                    if ok and uinfo:
                        st.session_state.auth_user = uinfo
                        st.session_state["visited_unified"] = True
                        log_activity("unified_app", uinfo["username"], uinfo["nickname"], uinfo["grade"], "로그인", "사이트 접속")
                        st.rerun()
                    else:
                        st.error(msg)
        with t_up:
            st.caption("가입 신청 후 관리자(MS/MP)가 승인해야 로그인할 수 있습니다.")
            with st.form("signup_form"):
                nu = st.text_input("사용할 아이디 *")
                nn = st.text_input("활동 닉네임 * (기존 부방 닉네임과 동일하게 입력)")
                np1 = st.text_input("비밀번호 (4자 이상) *", type="password")
                np2 = st.text_input("비밀번호 확인 *", type="password")
                if st.form_submit_button("가입 신청하기", use_container_width=True):
                    if np1 != np2:
                        st.error("비밀번호가 서로 일치하지 않습니다.")
                    else:
                        ok, msg = register_user(nu, np1, nn)
                        st.success(msg) if ok else st.error(msg)
        st.stop()

    user = st.session_state.auth_user
    if not st.session_state.get("visited_unified"):
        st.session_state["visited_unified"] = True
        log_activity("unified_app", user["username"], user["nickname"], user["grade"], "앱접속", "사이트 열람")

    with st.sidebar:
        st.success(f"👤 **[{user['grade']}] {user['nickname']}**")
        if st.button("🚪 로그아웃", use_container_width=True):
            log_activity("unified_app", user["username"], user["nickname"], user["grade"], "로그아웃", "")
            st.session_state.auth_user = None
            st.session_state["visited_unified"] = False
            st.rerun()
    return user


# ==========================================
# 5. 메인 실행부 & 좌측 트리(ㄴ) 사이드바 메뉴
# ==========================================
if "--watch-timers" in sys.argv:
    print("⏰ 내풀 타이머 & 결산 알림 백그라운드 감시 시작 (30초 간격)...")
    while True:
        fired = check_and_send_naepul_timers()
        if fired:
            print(f"[{now_kst().strftime('%H:%M:%S')}] 내풀 알림 발송 완료: {fired}")
        s_fired = check_and_send_settlement_alert()
        if s_fired:
            print(f"[{now_kst().strftime('%H:%M:%S')}] 결산 알림 발송 완료: {s_fired}")
        py_time.sleep(30)

_now_ts = py_time.time()
if _now_ts - st.session_state.get("_last_bg_alert_chk", 0.0) >= 60.0:
    st.session_state["_last_bg_alert_chk"] = _now_ts
    _auto_fired = check_and_send_naepul_timers()
    if _auto_fired:
        st.toast(f"⏰ 내풀 타이머 만료 알림 발송: {', '.join(_auto_fired)}")
    _settle_fired = check_and_send_settlement_alert()
    if _settle_fired:
        st.toast(f"📊 {_settle_fired} 발송 완료")

SITE_TITLE = get_opt_str("site_title", "오픈채팅 부방 통합 관리")
current_user = render_auth_gate(SITE_TITLE)
is_mgr = is_manager_grade(current_user)
me_member = get_member_by_nickname(current_user["nickname"])

MENU_TREE = [
    ("🏆 순위 · 달력 · 휴가 · 상점 · 알바", [
        ("rank", "순위 / 등급"),
        ("calendar_view", "일정 · 휴가 · 마감 달력"),
        ("my_logs", "내 지급내역 & 인벤토리"),
        ("vacation", "정기휴가 신청"),
        ("shop", "포인트 상점 · 잭팟 · 로또"),
        ("alba", "알바 (생성 · 예약 · 인증)"),
    ]),
    ("📈 가상 주식 & 🏦 은행", [
        ("stock_market", "가상 주식 거래소 (3분 기준)"),
        ("bank_system", "부방 은행 (저축/적금/대출/선물)"),
    ]),
    ("💬 소통 · 건의 · ntfy", [
        ("site_chat", "사이트 채팅"),
        ("suggestions", "건의함"),
        ("ntfy_box", "ntfy 알림 수발신 & 설정"),
    ]),
    ("🛡️ 경고/강퇴 · 내풀 관리", [
        ("mod_input", "기록 입력 (개별/카톡)"),
        ("mod_score", "주간 점수 & 반영"),
        ("mod_search", "검색 / 재심 / 증거"),
        ("mod_timer", "내풀 타이머 현황"),
        ("mod_audit", "중복 검수 / CSV백업"),
    ]),
    ("🎙️ 보이스룸 관리", [
        ("vr_input", "보룸 기록 입력"),
        ("vr_score", "주간 시간 & 반영"),
        ("vr_history", "전체 이력 & CSV"),
    ]),
]

if is_mgr:
    MENU_TREE.append(
        ("📊 관리자 (MS/MP)", [
            ("adm_semi_settle", "반자동 결산 & 주가 반영"),
            ("adm_users", "가입 승인 & 부방 관리"),
            ("adm_opts", "전체 항목 · 점수 · 규칙 설정"),
            ("adm_vac", "정기휴가 편집 & 승인"),
            ("adm_shop", "상점 편집 · 주문 · 로또/잭팟"),
            ("adm_logs", "전체 앱 사용·접속 기록"),
            ("adm_perf", "실적 수동지급 & 취소"),
            ("adm_settle", "월말 결산 (리셋/이월)"),
            ("adm_db", "DB 백업 및 복원"),
        ])
    )

if "nav_key" not in st.session_state:
    st.session_state.nav_key = "rank"

with st.sidebar:
    db_msg = st.session_state.get("db_status_msg", "DB 상태 확인 중")
    if is_postgres_configured() and "실패" not in db_msg and "경고" not in db_msg:
        st.success(f"🟢 {db_msg}")
    elif is_postgres_configured():
        st.error(f"🔴 {db_msg}")
    else:
        st.warning(f"🟡 {db_msg}")

    for group_title, sub_items in MENU_TREE:
        st.markdown(f'<div class="nav-group-title">{group_title}</div>', unsafe_allow_html=True)
        for key, label in sub_items:
            is_selected = st.session_state.nav_key == key
            if st.button(
                f"ㄴ {label}",
                key=f"nav_btn_{key}",
                type="primary" if is_selected else "secondary",
                use_container_width=True,
            ):
                st.session_state.nav_key = key
                st.rerun()

nav = st.session_state.nav_key


# ==========================================
# SECTION 1: 순위 · 달력 · 내역 · 휴가 · 상점 · 알바
# ==========================================
if nav in ("rank", "calendar_view", "my_logs", "vacation", "shop", "alba"):
    st.title(f"🏆 {SITE_TITLE}")

    if nav == "rank":
        st.subheader("📊 순위 / 등급 & 승급 혜택")
        grades = get_grade_thresholds()
        carry_pct = get_opt_int("monthly_carryover_pct", 60)
        grade_info = " | ".join([f"**{g}**: {t}P↑" for t, g in grades])
        st.info(
            f"🎖️ **승급 기준:** {grade_info} *(MP/MS 임명 전용)*\n\n"
            f"✨ **주요 혜택 & 규칙:**\n"
            f"1️⃣ **주식 매도 수수료 등급별 차등:** M1({get_stock_sell_fee_pct('M1')}%) · M2({get_stock_sell_fee_pct('M2')}%) · M3({get_stock_sell_fee_pct('M3')}%) · M4({get_stock_sell_fee_pct('M4')}%) · MS/MP({get_stock_sell_fee_pct('MP')}%)\n"
            f"2️⃣ **월말 결산:** 잔여 포인트 기준 **10P당 1일** 휴가 환산 (+ 월말휴가 이월 부스트권 `+10% / +20% / +30%` 적용 가능)\n"
            f"3️⃣ **알바 재원 부담:** **MP**는 은행 제공 / **이외 등급**은 사례금의 **50% 본인부담**"
        )
        members = get_members()
        if members:
            st.dataframe(
                [{
                    "순위": f"{idx}위",
                    "등급 & 닉네임": f"[{m.get('grade','M1')}] {m['nickname']}",
                    "직책": m["role"],
                    "포인트": f"{m['points']}P",
                    "주식매도수수료": f"{get_stock_sell_fee_pct(m.get('grade','M1'))}%",
                    "잔여휴가": f"{m['vacation_days']}일",
                    "상태": m["status"],
                } for idx, m in enumerate(members, 1)],
                use_container_width=True,
                hide_index=True,
            )

    elif nav == "calendar_view":
        st.subheader("📅 일정 · 휴가 · 주간 마감 달력")
        td = today_kst()
        c_y, c_m = st.columns(2)
        sel_year = c_y.number_input("연도", min_value=2024, max_value=2035, value=td.year, step=1, key="cal_y")
        sel_month = c_m.selectbox("월", list(range(1, 13)), index=td.month - 1, format_func=lambda x: f"{x}월", key="cal_m")

        mod_cfg = get_tbl_settings("mod_settings")
        vr_cfg = get_tbl_settings("voice_settings")
        settle_wd = get_opt_int("settlement_weekday", 4)

        conn = get_conn()
        vac_rows = [dict(r) for r in conn.execute(
            "SELECT v.*, m.nickname FROM vacation_requests v JOIN members m ON v.member_id=m.id WHERE v.status != '거절됨' ORDER BY v.id DESC"
        ).fetchall()]
        _release_conn(conn)

        events_by_day: dict[str, list[str]] = {}
        cal_matrix = calendar.monthcalendar(int(sel_year), int(sel_month))
        for week in cal_matrix:
            for d_num in week:
                if d_num == 0:
                    continue
                d_obj = date(int(sel_year), int(sel_month), d_num)
                d_str = d_obj.strftime("%Y-%m-%d")
                evs = []
                if d_obj.weekday() == mod_cfg["cutoff_weekday"]:
                    evs.append("🛡️ 경고/내풀 마감")
                if d_obj.weekday() == vr_cfg["cutoff_weekday"]:
                    evs.append("🎙️ 보룸 마감")
                if d_obj.weekday() == settle_wd:
                    evs.append("📊 주간 결산")
                if d_num == calendar.monthrange(int(sel_year), int(sel_month))[1]:
                    evs.append("🔄 월말 결산 예정")
                if evs:
                    events_by_day[d_str] = evs

        for v in vac_rows:
            try:
                start_d = datetime.strptime(str(v["created_at"])[:10], "%Y-%m-%d").date()
                span = max(1, int(v.get("requested_days") or 1))
                for offset in range(span):
                    cur_d = start_d + timedelta(days=offset)
                    if cur_d.year == int(sel_year) and cur_d.month == int(sel_month):
                        ds = cur_d.strftime("%Y-%m-%d")
                        tag = "✅" if v["status"] == "승인완료" else "⏳"
                        events_by_day.setdefault(ds, []).append(f"{tag} 휴가: {v['nickname']} ({v['category']})")
            except Exception:
                pass

        html_rows = ['<table style="width:100%; border-collapse:collapse; table-layout:fixed; font-size:0.84rem;">']
        html_rows.append("<thead><tr>")
        for idx_w, w_lbl in enumerate(["월", "화", "수", "목", "금", "토", "일"]):
            color = "#ef4444" if idx_w == 6 else ("#3b82f6" if idx_w == 5 else "inherit")
            html_rows.append(f'<th style="border:1px solid rgba(128,128,128,0.3); padding:6px; text-align:center; color:{color};">{w_lbl}</th>')
        html_rows.append("</tr></thead><tbody>")

        for week in cal_matrix:
            html_rows.append("<tr>")
            for idx_w, d_num in enumerate(week):
                if d_num == 0:
                    html_rows.append('<td style="border:1px solid rgba(128,128,128,0.2); height:84px; background:rgba(128,128,128,0.04);"></td>')
                else:
                    d_obj = date(int(sel_year), int(sel_month), d_num)
                    d_str = d_obj.strftime("%Y-%m-%d")
                    is_today = (d_obj == td)
                    bg = "rgba(59,130,246,0.14)" if is_today else "transparent"
                    day_color = "#ef4444" if idx_w == 6 else ("#3b82f6" if idx_w == 5 else "inherit")
                    evs = events_by_day.get(d_str, [])
                    ev_html = "".join([f'<div style="font-size:0.74rem; line-height:1.25; margin-top:2px; padding:1px 3px; border-radius:4px; background:rgba(128,128,128,0.12); overflow:hidden; text-overflow:ellipsis; white-space:nowrap;">{e}</div>' for e in evs[:4]])
                    html_rows.append(
                        f'<td style="border:1px solid rgba(128,128,128,0.25); height:88px; vertical-align:top; padding:4px; background:{bg};">'
                        f'<div style="font-weight:700; color:{day_color};">{d_num}{" (오늘)" if is_today else ""}</div>{ev_html}</td>'
                    )
            html_rows.append("</tr>")
        html_rows.append("</tbody></table>")
        st.markdown("".join(html_rows), unsafe_allow_html=True)

    elif nav == "my_logs":
        st.subheader("📋 내 지급내역 & 보유 아이템(인벤토리)")
        members = get_members()
        if members:
            nicks = [m["nickname"] for m in members]
            def_i = nicks.index(current_user["nickname"]) if current_user["nickname"] in nicks else 0
            sn = st.selectbox("조회할 부방", nicks, index=def_i)
            tgt = next((m for m in members if m["nickname"] == sn), None)
            if tgt:
                c1, c2, c3 = st.columns(3)
                c1.metric("등급 / 직책", f"[{tgt.get('grade','M1')}] {tgt['role']}")
                c2.metric("보유 포인트", f"{tgt['points']}P")
                c3.metric("잔여 휴가", f"{tgt['vacation_days']}일")

                conn = get_conn()
                inv_rows = [dict(r) for r in conn.execute("SELECT * FROM member_inventory WHERE member_id=? ORDER BY id DESC", (tgt["id"],)).fetchall()]
                _release_conn(conn)

                st.markdown("#### 🎒 보유 쿠폰 · 생성권 · 부스트권")
                if inv_rows:
                    now_s = now_kst().strftime("%Y-%m-%d %H:%M:%S")
                    disp_inv = []
                    for iv in inv_rows:
                        exp = iv.get("expires_at") or ""
                        st_txt = iv["status"]
                        if st_txt == "미사용" and exp and exp < now_s:
                            st_txt = "만료됨(168h)"
                        disp_inv.append({
                            "아이템": iv["item_name"],
                            "종류": iv["item_kind"],
                            "수치": iv["value_num"],
                            "상태": st_txt,
                            "만료일시": exp or "-",
                            "획득일시": iv["created_at"],
                        })
                    st.dataframe(disp_inv, use_container_width=True, hide_index=True)
                else:
                    st.info("보유 중인 아이템이 없습니다.")

                st.markdown("#### 📜 포인트·휴가 지급/사용 내역")
                ulogs = [l for l in get_logs(100) if l["nickname"] == sn]
                if ulogs:
                    st.dataframe(
                        [{"시간": l["created_at"], "항목": l["category"], "포인트": f"{l['points_delta']:+d}P", "휴가": f"{l['vacation_delta']:+d}일", "메모": l["memo"]} for l in ulogs],
                        use_container_width=True,
                        hide_index=True,
                    )
                else:
                    st.info("기록된 지급 내역이 없습니다.")

    elif nav == "vacation":
        st.subheader("🏖️ 정기휴가 신청")
        rules = get_vacation_rules()
        members = get_members(only_active=True)
        if members and rules:
            m_opts = {f"[{m.get('grade','M1')}] {m['nickname']}": m["id"] for m in members}
            def_l = next((k for k in m_opts if current_user["nickname"] in k), list(m_opts.keys())[0])
            sel_m_id = m_opts[st.selectbox("신청자", list(m_opts.keys()), index=list(m_opts.keys()).index(def_l))]
            rule_map = {r["name"]: r for r in rules}
            sel_cat = st.selectbox("휴가 항목", list(rule_map.keys()))
            r_obj = rule_map[sel_cat]
            if r_obj["guide"]:
                st.info(r_obj["guide"])
            req_days = st.number_input("협의 요청 일수", 1, 30, max(1, r_obj["days"])) if r_obj["is_discretionary"] else r_obj["days"]
            pm = st.text_input("사유 및 메모")
            vac_file = st.file_uploader("📸 인증 사진 업로드 (선택)", type=["png", "jpg", "jpeg", "webp"], key="vac_img_up")
            if vac_file is not None:
                st.image(vac_file, caption="업로드 미리보기", width=220)
            pi = encode_uploaded_image(vac_file)
            if st.button("🏖️ 정기휴가 신청하기", type="primary", use_container_width=True):
                conn = get_conn()
                now_dt_kst = now_kst()
                cm = now_dt_kst.strftime("%Y-%m")
                now = now_dt_kst.strftime("%Y-%m-%d %H:%M:%S")
                lim = r_obj["monthly_limit"]
                if lim is not None:
                    cnt_row = conn.execute(
                        "SELECT COUNT(*) AS cnt FROM vacation_requests WHERE member_id=? AND category=? AND request_month=? AND status!='거절됨'",
                        (sel_m_id, sel_cat, cm),
                    ).fetchone()
                    cnt = cnt_row["cnt"] if isinstance(cnt_row, dict) else cnt_row[0]
                    if cnt >= lim:
                        _release_conn(conn)
                        st.error(f"이번 달 최대 신청 횟수({lim}회)를 초과했습니다!")
                        st.stop()
                conn.execute(
                    "INSERT INTO vacation_requests (member_id, category, requested_days, proof_memo, proof_image, status, request_month, created_at) VALUES (?,?,?,?,?,'대기중',?,?)",
                    (sel_m_id, sel_cat, req_days, pm, pi, cm, now),
                )
                conn.commit()
                _release_conn(conn)
                log_activity("kakao_user_app", current_user["username"], current_user["nickname"], current_user["grade"], "정기휴가신청", f"{sel_cat} ({req_days}일)")
                send_phone_push("🏖️ 정기휴가 승인 요청", f"신청자: {current_user['nickname']}\n항목: {sel_cat} ({req_days}일)\n사유: {pm}", event_key="vacation")
                st.success(f"'{sel_cat}' ({req_days}일) 신청 완료!")

    elif nav == "shop":
        st.subheader("🎁 포인트 상점 · 잭팟 · 로또")
        if not me_member:
            st.warning("부방 회원 정보를 찾을 수 없습니다.")
            st.stop()

        mid = me_member["id"]
        now_dt = now_kst()
        now_s = now_dt.strftime("%Y-%m-%d %H:%M:%S")

        t_shop, t_jackpot, t_lotto = st.tabs(["🛒 상점 & 쿠폰 적용 (최대 5장)", "🎲 눈치게임 공동 잭팟권 (10P)", "🎟️ 전 부방 로또 응모권 (5P)"])

        with t_shop:
            st.caption("• 10%/20% 할인쿠폰은 유효기간 **168시간**, 1회 결제당 **최대 5장**까지 적용 가능합니다.\n• 럭키박스(20P)는 **5~50P** 랜덤 지급, 알바 생성권(25P)은 인벤토리에 지급됩니다.")
            conn = get_conn()
            items = [dict(r) for r in conn.execute("SELECT * FROM shop_items ORDER BY price ASC").fetchall()]
            usable_coupons = [dict(r) for r in conn.execute(
                "SELECT * FROM member_inventory WHERE member_id=? AND item_kind='COUPON' AND status='미사용' AND expires_at >= ? ORDER BY id ASC",
                (mid, now_s),
            ).fetchall()]
            _release_conn(conn)

            coupon_map = {f"[#{c['id']}] {c['item_name']} (만료: {c['expires_at'][:16]})": c for c in usable_coupons}
            selected_coupon_labels = st.multiselect(
                "🎟️ 적용할 할인쿠폰 선택 (최대 5장)",
                options=list(coupon_map.keys()),
                max_selections=5,
                key="shop_sel_coupons",
            )
            chosen_coupons = [coupon_map[k] for k in selected_coupon_labels]

            for item in items:
                base_p = int(item["price"])
                total_disc_pct = min(80, sum(int(c.get("value_num") or 0) for c in chosen_coupons))
                final_p = max(0, math.floor(base_p * (100 - total_disc_pct) / 100.0))

                with st.container(border=True):
                    p_txt = f"`{final_p}P`" if final_p == base_p else f"~~`{base_p}P`~~ ➔ **`{final_p}P`** (-{total_disc_pct}%)"
                    st.markdown(f"**{item['item_name']}** — {p_txt} (재고 {item['stock']}개)")
                    if item.get("description"):
                        st.caption(item["description"])

                    if st.button("🎁 구매/사용하기", key=f"buy_v2_{item['id']}", use_container_width=True):
                        conn = get_conn()
                        m_row = conn.execute("SELECT * FROM members WHERE id=?", (mid,)).fetchone()
                        it_row = conn.execute("SELECT * FROM shop_items WHERE id=?", (item["id"],)).fetchone()
                        if not m_row or m_row["points"] < final_p:
                            _release_conn(conn)
                            st.error("포인트가 부족합니다!")
                        elif not it_row or it_row["stock"] <= 0:
                            _release_conn(conn)
                            st.error("재고가 소진되었습니다.")
                        else:
                            npts = m_row["points"] - final_p
                            ng = m_row["grade"] if m_row["grade"] in ["MP", "MS"] else calculate_grade(npts, m_row["grade"])
                            conn.execute("UPDATE members SET points=?, grade=? WHERE id=?", (npts, ng, mid))
                            conn.execute("UPDATE shop_items SET stock=stock-1 WHERE id=?", (it_row["id"],))
                            for c_item in chosen_coupons:
                                conn.execute("UPDATE member_inventory SET status='사용완료' WHERE id=?", (c_item["id"],))
                            conn.execute(
                                "INSERT INTO shop_orders (member_id, item_name, price, status, created_at) VALUES (?,?,?,'처리완료',?)",
                                (mid, it_row["item_name"], final_p, now_s),
                            )
                            conn.execute(
                                "INSERT INTO logs (member_id, season, week, log_type, category, minutes, points_delta, vacation_delta, memo, created_at) VALUES (?,'시즌통합','상점주차','상점구매','포인트상점',0,?,0,?,?)",
                                (mid, -final_p, f"{it_row['item_name']} 구매 (쿠폰 {len(chosen_coupons)}장 적용)", now_s),
                            )

                            extra_msg = ""
                            iname = it_row["item_name"]
                            if "럭키박스" in iname:
                                lucky_pts = random.randint(5, 50)
                                npts2 = npts + lucky_pts
                                ng2 = m_row["grade"] if m_row["grade"] in ["MP", "MS"] else calculate_grade(npts2, m_row["grade"])
                                conn.execute("UPDATE members SET points=?, grade=? WHERE id=?", (npts2, ng2, mid))
                                conn.execute(
                                    "INSERT INTO logs (member_id, season, week, log_type, category, minutes, points_delta, vacation_delta, memo, created_at) VALUES (?,'시즌통합','상점주차','럭키박스','포인트럭키박스',0,?,0,?,?)",
                                    (mid, lucky_pts, f"럭키박스 당첨 +{lucky_pts}P", now_s),
                                )
                                extra_msg = f" 🎉 럭키박스 개봉 결과: **+{lucky_pts}P** 획득!"
                            elif "10% 할인쿠폰" in iname:
                                exp_s = (now_dt + timedelta(hours=168)).strftime("%Y-%m-%d %H:%M:%S")
                                conn.execute("INSERT INTO member_inventory (member_id, item_name, item_kind, value_num, status, expires_at, created_at) VALUES (?,'10% 할인쿠폰','COUPON',10,'미사용',?,?)", (mid, exp_s, now_s))
                                extra_msg = f" (유효기간 168h: {exp_s[:16]}까지)"
                            elif "20% 할인쿠폰" in iname:
                                exp_s = (now_dt + timedelta(hours=168)).strftime("%Y-%m-%d %H:%M:%S")
                                conn.execute("INSERT INTO member_inventory (member_id, item_name, item_kind, value_num, status, expires_at, created_at) VALUES (?,'20% 할인쿠폰','COUPON',20,'미사용',?,?)", (mid, exp_s, now_s))
                                extra_msg = f" (유효기간 168h: {exp_s[:16]}까지)"
                            elif "알바 생성권" in iname:
                                conn.execute("INSERT INTO member_inventory (member_id, item_name, item_kind, value_num, status, expires_at, created_at) VALUES (?,'알바 생성권','ALBA_TICKET',1,'미사용','',?)", (mid, now_s))
                                extra_msg = " 인벤토리에 알바 생성권이 지급되었습니다."
                            elif "부스트권" in iname:
                                b_val = 30 if "+30%" in iname else (20 if "+20%" in iname else 10)
                                conn.execute("INSERT INTO member_inventory (member_id, item_name, item_kind, value_num, status, expires_at, created_at) VALUES (?,?, 'BOOST', ?, '미사용', '', ?)", (mid, iname, b_val, now_s))
                                extra_msg = f" 인벤토리에 +{b_val}% 부스트권이 지급되었습니다."
                            elif "잭팟권" in iname:
                                conn.execute("INSERT INTO jackpot_entries (draw_date, member_id, stake_points, status, payout_points, created_at) VALUES (?,?,10,'응모중',0,?)", (today_kst().strftime("%Y-%m-%d"), mid, now_s))
                                extra_msg = " 오늘 눈치게임 공동 잭팟에 응모되었습니다!"
                            elif "로또 응모권" in iname:
                                pick_n = int(st.session_state.get("lotto_pick_num", 1))
                                rnd_no = get_opt_int("lotto_round_no", 1)
                                conn.execute("INSERT INTO lotto_tickets (round_no, member_id, picked_number, rank_no, payout_points, created_at) VALUES (?,?,?,0,0,?)", (rnd_no, mid, pick_n, now_s))
                                extra_msg = f" {rnd_no}회차 로또 [{pick_n}번] 응모 완료!"

                            conn.commit()
                            _release_conn(conn)
                            _clear_fast_caches()
                            log_activity("shop", current_user["username"], current_user["nickname"], current_user["grade"], "상점구매", f"{iname} ({final_p}P)")
                            send_phone_push("🛒 상점 구매 알림", f"구매자: {current_user['nickname']}\n상품: {iname} ({final_p}P)", event_key="shop")
                            st.success(f"구매 완료!{extra_msg}")
                            st.rerun()

        with t_jackpot:
            st.info("🎲 **눈치게임 공동 잭팟권 (10P):** 오늘 마감 시점까지 구매자가 **단독 1명**이면 **50P 독식**, **2명 이상** 겹치면 소멸합니다. (마감 전까지 응모자 수는 비공개)")
            d_today = today_kst().strftime("%Y-%m-%d")
            conn = get_conn()
            my_jp = conn.execute("SELECT * FROM jackpot_entries WHERE draw_date=? AND member_id=?", (d_today, mid)).fetchall()
            _release_conn(conn)
            st.write(f"• 오늘 내 응모 건수: **{len(my_jp)}건**")
            if st.button("🎲 눈치게임 공동 잭팟권 응모 (10P)", type="primary", use_container_width=True):
                ok, msg = adjust_member_points(mid, -10, "시즌통합", "잭팟", "눈치게임잭팟", f"{d_today} 잭팟 응모")
                if not ok:
                    st.error(msg)
                else:
                    conn = get_conn()
                    conn.execute("INSERT INTO jackpot_entries (draw_date, member_id, stake_points, status, payout_points, created_at) VALUES (?, ?, 10, '응모중', 0, ?)", (d_today, mid, now_s))
                    conn.commit()
                    _release_conn(conn)
                    send_phone_push("🎲 잭팟 응모 발생", f"응모자: {current_user['nickname']} ({d_today})", event_key="jackpot")
                    st.success("오늘 잭팟 응모 완료!")
                    st.rerun()

        with t_lotto:
            rnd_no = get_opt_int("lotto_round_no", 1)
            st.info(f"🎟️ **현재 {rnd_no}회차 로또 (5P):** `1 ~ 100` 중 숫자 1개를 선택해 응모하세요. (등수 비율: 5위 20% · 4위 18% · 3위 12% · 2위 5% · 1위 1%)")
            pick_val = st.number_input("로또 번호 선택 (1~100)", min_value=1, max_value=100, value=int(st.session_state.get("lotto_pick_num", 7)), step=1, key="lotto_pick_num")
            conn = get_conn()
            my_tickets = [dict(r) for r in conn.execute("SELECT * FROM lotto_tickets WHERE round_no=? AND member_id=? ORDER BY id DESC", (rnd_no, mid)).fetchall()]
            _release_conn(conn)
            if my_tickets:
                st.write("내 응모 번호:", ", ".join([f"[{t['picked_number']}번]" + (f"({t['rank_no']}위 +{t['payout_points']}P)" if t["rank_no"] > 0 else "") for t in my_tickets]))
            if st.button(f"🎟️ [{pick_val}번] 로또 응모 (5P)", type="primary", use_container_width=True):
                ok, msg = adjust_member_points(mid, -5, "시즌통합", f"{rnd_no}회차", "로또응모", f"{rnd_no}회차 [{pick_val}번] 응모")
                if not ok:
                    st.error(msg)
                else:
                    conn = get_conn()
                    conn.execute("INSERT INTO lotto_tickets (round_no, member_id, picked_number, rank_no, payout_points, created_at) VALUES (?,?,?,0,0,?)", (rnd_no, mid, int(pick_val), now_s))
                    conn.commit()
                    _release_conn(conn)
                    send_phone_push("🎟️ 로또 응모", f"{current_user['nickname']}님이 {rnd_no}회차 [{pick_val}번] 응모", event_key="lotto")
                    st.success(f"{rnd_no}회차 [{pick_val}번] 응모 완료!")
                    st.rerun()

    elif nav == "alba":
        st.subheader("💼 알바 게시판 (생성권 건의 · 예약 · 인증 · 승인)")
        st.caption("• **알바 생성권(25P)** 보유 시 원하는 알바를 건의할 수 있습니다.\n• **MP** 등급 제작 알바는 사례금 **은행 제공**, 그 외 등급은 사례금의 **50% 본인부담**입니다.")

        if me_member:
            conn = get_conn()
            tickets = [dict(r) for r in conn.execute(
                "SELECT * FROM member_inventory WHERE member_id=? AND item_kind='ALBA_TICKET' AND status='미사용' ORDER BY id ASC",
                (me_member["id"],),
            ).fetchall()]
            _release_conn(conn)

            with st.expander("🎫 알바 생성권으로 새 알바 건의/등록하기", expanded=False):
                st.write(f"보유 중인 **알바 생성권**: `{len(tickets)}개` (관리자 MS/MP는 생성권 없이도 등록 가능)")
                with st.form("create_alba_form_v2", clear_on_submit=True):
                    a_title = st.text_input("알바 제목 *")
                    a_pts = st.number_input("사례금 (P)", min_value=2, max_value=10000, value=20, step=2)
                    a_desc = st.text_area("알바 설명 및 인증 기준")
                    is_mp_creator = (current_user.get("grade") or "M1").upper() == "MP"
                    self_need = 0 if is_mp_creator else math.ceil(int(a_pts) * 0.5)
                    bank_need = int(a_pts) - self_need
                    st.info(f"💰 사례금 분담 미리보기: 제작자 본인부담 **`{self_need}P`** / 은행 지원 **`{bank_need}P`**")

                    if st.form_submit_button("📌 알바 건의/등록", type="primary", use_container_width=True):
                        if not a_title.strip():
                            st.error("알바 제목을 입력해 주세요.")
                        elif not is_mgr and len(tickets) == 0:
                            st.error("알바 생성권이 없습니다. 상점에서 '알바 생성권(25P)'을 먼저 구매해 주세요.")
                        elif me_member["points"] < self_need:
                            st.error(f"본인부담 사례금({self_need}P)이 부족합니다.")
                        else:
                            now = now_kst().strftime("%Y-%m-%d %H:%M:%S")
                            conn = get_conn()
                            if self_need > 0:
                                npts = me_member["points"] - self_need
                                ng = me_member["grade"] if me_member["grade"] in ["MP", "MS"] else calculate_grade(npts, me_member["grade"])
                                conn.execute("UPDATE members SET points=?, grade=? WHERE id=?", (npts, ng, me_member["id"]))
                                conn.execute(
                                    "INSERT INTO logs (member_id, season, week, log_type, category, minutes, points_delta, vacation_delta, memo, created_at) VALUES (?,'시즌통합','알바','알바본인부담','알바구인',0,?,0,?,?)",
                                    (me_member["id"], -self_need, f"알바 사례금 50% 본인부담: {a_title.strip()}", now),
                                )
                            if not is_mgr and tickets:
                                conn.execute("UPDATE member_inventory SET status='사용완료' WHERE id=?", (tickets[0]["id"],))

                            app_st = "승인완료" if is_mgr else "승인대기"
                            job_st = "모집중" if is_mgr else "승인대기"
                            conn.execute(
                                "INSERT INTO alba_jobs (title, description, reward_points, creator_grade, self_pay_points, bank_pay_points, approval_status, status, created_by, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                                (a_title.strip(), a_desc.strip(), int(a_pts), current_user.get("grade") or "M1", self_need, bank_need, app_st, job_st, current_user["nickname"], now),
                            )
                            conn.commit()
                            _release_conn(conn)
                            _clear_fast_caches()
                            send_phone_push("💼 새 알바 건의/등록", f"[{a_title.strip()}] 사례금 {int(a_pts)}P (본인부담 {self_need}P)\n등록자: {current_user['nickname']}", event_key="alba")
                            st.success("알바가 접수되었습니다!")
                            st.rerun()

        conn = get_conn()
        jobs = [dict(r) for r in conn.execute("SELECT * FROM alba_jobs ORDER BY id DESC").fetchall()]
        _release_conn(conn)

        for job in jobs:
            jid = job["id"]
            app_st = job.get("approval_status") or "승인완료"
            status = job["status"]
            booked_by = job.get("booked_by") or ""
            if app_st == "승인대기" and not is_mgr and job["created_by"] != current_user["nickname"]:
                continue
            with st.container(border=True):
                st.markdown(f"### [{app_st} / {status}] {job['title']} — **`{job['reward_points']}P`**")
                st.caption(f"제작자: [{job.get('creator_grade','MP')}] {job['created_by']} | 본인부담: {job.get('self_pay_points',0)}P / 은행: {job.get('bank_pay_points',0)}P")
                if job.get("description"):
                    st.write(job["description"])

                if is_mgr and app_st == "승인대기":
                    ca1, ca2 = st.columns(2)
                    if ca1.button("✅ 건의 승인 (모집 시작)", key=f"alba_app_ok_{jid}", type="primary", use_container_width=True):
                        conn = get_conn()
                        conn.execute("UPDATE alba_jobs SET approval_status='승인완료', status='모집중' WHERE id=?", (jid,))
                        conn.commit()
                        _release_conn(conn)
                        st.rerun()
                    if ca2.button("❌ 건의 반려 (본인부담 환불)", key=f"alba_app_no_{jid}", use_container_width=True):
                        conn = get_conn()
                        sp = int(job.get("self_pay_points") or 0)
                        cm = conn.execute("SELECT id FROM members WHERE nickname=?", (job["created_by"],)).fetchone()
                        if cm and sp > 0:
                            conn.execute("UPDATE members SET points=points+? WHERE id=?", (sp, cm["id"]))
                        conn.execute("UPDATE alba_jobs SET approval_status='반려됨', status='종료' WHERE id=?", (jid,))
                        conn.commit()
                        _release_conn(conn)
                        _clear_fast_caches()
                        st.rerun()

                if status == "모집중":
                    if st.button("🙋 이 알바 예약하기", key=f"alba_book_{jid}", type="primary", use_container_width=True):
                        now = now_kst().strftime("%Y-%m-%d %H:%M:%S")
                        conn = get_conn()
                        conn.execute("UPDATE alba_jobs SET status='예약중', booked_by=?, booked_at=? WHERE id=? AND status='모집중'", (current_user["nickname"], now, jid))
                        conn.commit()
                        _release_conn(conn)
                        send_phone_push("🙋 알바 예약", f"{job['title']} ({job['reward_points']}P) - {current_user['nickname']}", event_key="alba")
                        st.rerun()
                elif status == "예약중" and (booked_by == current_user["nickname"] or is_mgr):
                    with st.form(f"alba_proof_form_{jid}"):
                        p_url = st.text_input("🔗 인증 링크", value=job.get("proof_url") or "")
                        p_memo = st.text_input("📝 작업 메모", value=job.get("proof_memo") or "")
                        p_file = st.file_uploader("📸 인증 사진", type=["png", "jpg", "jpeg", "webp"], key=f"alba_file_{jid}")
                        if st.form_submit_button("📤 인증 제출", type="primary", use_container_width=True):
                            img_val = encode_uploaded_image(p_file) if p_file is not None else (job.get("proof_image") or "")
                            now = now_kst().strftime("%Y-%m-%d %H:%M:%S")
                            conn = get_conn()
                            conn.execute("UPDATE alba_jobs SET status='인증제출', proof_url=?, proof_image=?, proof_memo=?, submitted_at=? WHERE id=?", (p_url.strip(), img_val, p_memo.strip(), now, jid))
                            conn.commit()
                            _release_conn(conn)
                            send_phone_push("📤 알바 인증 제출", f"{job['title']} - 제출자: {booked_by}", event_key="alba")
                            st.rerun()
                elif status == "인증제출" and is_mgr:
                    if st.button(f"✅ 완료 승인 & {job['reward_points']}P 지급", key=f"alba_ok_{jid}", type="primary", use_container_width=True):
                        conn = get_conn()
                        now = now_kst().strftime("%Y-%m-%d %H:%M:%S")
                        mem = conn.execute("SELECT id FROM members WHERE nickname=?", (booked_by,)).fetchone()
                        conn.execute("UPDATE alba_jobs SET status='승인완료', reviewed_by=?, reviewed_at=? WHERE id=?", (current_user["nickname"], now, jid))
                        conn.commit()
                        _release_conn(conn)
                        if mem:
                            record_performance(mem["id"], "시즌통합", "알바지급", f"알바완료: {job['title']}", int(job["reward_points"]), 0, f"알바 #{jid} 완료 ({booked_by})")
                        st.rerun()


# ==========================================
# SECTION 1B: 가상 주식 거래소 & 부방 은행
# ==========================================
elif nav in ("stock_market", "bank_system"):
    if not me_member:
        st.error("회원 정보를 불러올 수 없습니다.")
        st.stop()
    mid = me_member["id"]

    if nav == "stock_market":
        st.title("📈 가상 주식 거래소 (3분 기준 · 초기 1,000원 · 하한가 300원)")
        buy_ok, buy_msg = is_stock_buy_allowed()
        sell_fee_pct = get_stock_sell_fee_pct(current_user.get("grade", "M1"))
        st.info(
            f"• **내 포인트:** `{me_member['points']}P` | **내 등급 매도 수수료:** `{sell_fee_pct}%` | **최대 보유 주수:** `제한 없음`\n"
            f"• **갱신 주기:** `3분` | **1회 변동폭:** `제한 없음 (하한가 300원)` | **매수 가능 시간:** `07:00 ~ 23:59` ({buy_msg})"
        )

        conn = get_conn()
        stocks = [dict(r) for r in conn.execute("SELECT * FROM stock_market ORDER BY id ASC").fetchall()]
        holdings = {r["stock_id"]: dict(r) for r in conn.execute("SELECT * FROM stock_holdings WHERE member_id=?", (mid,)).fetchall()}
        _release_conn(conn)

        for st_row in stocks:
            sid = st_row["id"]
            h = holdings.get(sid, {"shares": 0, "avg_price": st_row["current_price"]})
            with st.container(border=True):
                c1, c2, c3 = st.columns(3)
                c1.metric(st_row["name"], f"{st_row['current_price']}P", delta=f"{st_row['last_delta']:+d}P")
                c2.metric("내 보유 주수", f"{h['shares']}주")
                c3.metric("직전 인원 / 챗수", f"{st_row['last_headcount']}명 / {st_row['last_chat_count']}건")

                qty = st.number_input("거래 수량 (주)", min_value=1, max_value=99999, value=1, step=1, key=f"st_qty_{sid}")
                b1, b2 = st.columns(2)
                if b1.button("🟢 매수", key=f"st_buy_{sid}", disabled=(not buy_ok), type="primary", use_container_width=True):
                    cost = int(qty) * int(st_row["current_price"])
                    if me_member["points"] < cost:
                        st.error("포인트가 부족합니다!")
                    else:
                        ok, msg = adjust_member_points(mid, -cost, "시즌통합", "주식", "주식매수", f"{st_row['name']} {qty}주 @{st_row['current_price']}P")
                        if ok:
                            conn = get_conn()
                            new_sh = int(h["shares"]) + int(qty)
                            if is_postgres_configured():
                                conn.execute(
                                    "INSERT INTO stock_holdings (member_id, stock_id, shares, avg_price) VALUES (%s,%s,%s,%s) ON CONFLICT(member_id, stock_id) DO UPDATE SET shares=EXCLUDED.shares, avg_price=EXCLUDED.avg_price",
                                    (mid, sid, new_sh, int(st_row["current_price"])),
                                )
                            else:
                                conn.execute(
                                    "INSERT INTO stock_holdings (member_id, stock_id, shares, avg_price) VALUES (?,?,?,?) ON CONFLICT(member_id, stock_id) DO UPDATE SET shares=excluded.shares, avg_price=excluded.avg_price",
                                    (mid, sid, new_sh, int(st_row["current_price"])),
                                )
                            conn.commit()
                            _release_conn(conn)
                            st.success(f"{st_row['name']} {qty}주 매수 완료!")
                            st.rerun()
                        else:
                            st.error(msg)

                if b2.button("🔴 매도", key=f"st_sell_{sid}", use_container_width=True):
                    if int(h["shares"]) < int(qty):
                        st.error("보유 주수가 부족합니다!")
                    else:
                        gross = int(qty) * int(st_row["current_price"])
                        fee = math.floor(gross * (sell_fee_pct / 100.0))
                        net = max(0, gross - fee)
                        ok, msg = adjust_member_points(mid, net, "시즌통합", "주식", "주식매도", f"{st_row['name']} {qty}주 매도 (수수료 {fee}P)")
                        if ok:
                            conn = get_conn()
                            rem_sh = int(h["shares"]) - int(qty)
                            conn.execute("UPDATE stock_holdings SET shares=? WHERE member_id=? AND stock_id=?", (rem_sh, mid, sid))
                            conn.commit()
                            _release_conn(conn)
                            st.success(f"{st_row['name']} {qty}주 매도 완료! (실수령 +{net}P, 수수료 -{fee}P)")
                            st.rerun()

    elif nav == "bank_system":
        st.title("🏦 부방 은행 (저축 · 적금 · 대출 · 포인트 선물)")
        wk_rate = max(3, min(5, get_opt_int("bank_weekly_rate_pct", 4)))
        conn = get_conn()
        acc = conn.execute("SELECT * FROM bank_accounts WHERE member_id=?", (mid,)).fetchone()
        if not acc:
            conn.execute("INSERT INTO bank_accounts (member_id, savings_balance, last_interest_at) VALUES (?,0,'')", (mid,))
            conn.commit()
            acc = conn.execute("SELECT * FROM bank_accounts WHERE member_id=?", (mid,)).fetchone()
        sav_bal = int(acc["savings_balance"])
        loans = [dict(r) for r in conn.execute("SELECT * FROM bank_loans WHERE member_id=? AND status='상환중' ORDER BY id DESC", (mid,)).fetchall()]
        plans = [dict(r) for r in conn.execute("SELECT * FROM savings_plans WHERE member_id=? ORDER BY id DESC", (mid,)).fetchall()]
        _release_conn(conn)

        c1, c2, c3 = st.columns(3)
        c1.metric("지갑 포인트", f"{me_member['points']}P")
        c2.metric("저축 잔고", f"{sav_bal}P")
        c3.metric("매주 이자율", f"{wk_rate}%")

        t_dep, t_plan, t_loan, t_gift = st.tabs(["💰 저축 / 인출", "📈 적금", "💳 대출", "🎁 포인트 선물"])

        with t_dep:
            amt = st.number_input("금액 (P)", min_value=1, max_value=100000, value=50, step=10, key="bnk_amt")
            b1, b2 = st.columns(2)
            if b1.button("📥 지갑 ➔ 저축 입금", type="primary", use_container_width=True):
                ok, msg = adjust_member_points(mid, -int(amt), "시즌통합", "은행", "은행저축", f"저축 입금 {amt}P")
                if ok:
                    conn = get_conn()
                    conn.execute("UPDATE bank_accounts SET savings_balance=savings_balance+? WHERE member_id=?", (int(amt), mid))
                    conn.commit()
                    _release_conn(conn)
                    st.success(f"{amt}P 저축 완료!")
                    st.rerun()
                else:
                    st.error(msg)
            if b2.button("📤 저축 ➔ 지갑 인출", use_container_width=True):
                if sav_bal < int(amt):
                    st.error("저축 잔고가 부족합니다.")
                else:
                    ok, msg = adjust_member_points(mid, int(amt), "시즌통합", "은행", "은행인출", f"저축 인출 {amt}P")
                    if ok:
                        conn = get_conn()
                        conn.execute("UPDATE bank_accounts SET savings_balance=savings_balance-? WHERE member_id=?", (int(amt), mid))
                        conn.commit()
                        _release_conn(conn)
                        st.success(f"{amt}P 인출 완료!")
                        st.rerun()

        with t_plan:
            w_amt = st.number_input("주간 납입액 (P)", min_value=10, max_value=10000, value=50, step=10, key="sav_w_amt")
            t_wks = st.selectbox("적금 기간 (주)", [2, 4, 8], index=1, key="sav_wks")
            if st.button("📈 적금 가입 (1회차 선납)", type="primary", use_container_width=True):
                ok, msg = adjust_member_points(mid, -int(w_amt), "시즌통합", "은행", "적금가입", f"{t_wks}주 적금 1회차 {w_amt}P")
                if ok:
                    conn = get_conn()
                    conn.execute(
                        "INSERT INTO savings_plans (member_id, weekly_amount, target_weeks, paid_weeks, interest_rate, status, created_at) VALUES (?,?,?,1,6,'진행중',?)",
                        (mid, int(w_amt), int(t_wks), now_kst().strftime("%Y-%m-%d %H:%M:%S")),
                    )
                    conn.commit()
                    _release_conn(conn)
                    st.success("적금 가입 완료!")
                    st.rerun()
                else:
                    st.error(msg)
            if plans:
                st.dataframe([{"회차": p["id"], "주간납입": f"{p['weekly_amount']}P", "진행": f"{p['paid_weeks']}/{p['target_weeks']}주", "상태": p["status"]} for p in plans], use_container_width=True, hide_index=True)

        with t_loan:
            l_amt = st.number_input("대출 신청 금액 (P)", min_value=10, max_value=5000, value=100, step=10, key="loan_amt")
            if st.button("💳 즉시 대출 실행", type="primary", use_container_width=True):
                ok, msg = adjust_member_points(mid, int(l_amt), "시즌통합", "은행", "은행대출", f"대출 {l_amt}P 실행")
                if ok:
                    conn = get_conn()
                    conn.execute(
                        "INSERT INTO bank_loans (member_id, principal, remaining, weekly_rate, status, created_at) VALUES (?,?,?,?, '상환중', ?)",
                        (mid, int(l_amt), int(l_amt), wk_rate, now_kst().strftime("%Y-%m-%d %H:%M:%S")),
                    )
                    conn.commit()
                    _release_conn(conn)
                    send_phone_push("💳 은행 대출 실행", f"신청자: {current_user['nickname']} ({l_amt}P)", event_key="loan")
                    st.success(f"{l_amt}P 대출 완료!")
                    st.rerun()
            for ln in loans:
                with st.container(border=True):
                    st.write(f"**대출 #{ln['id']}** — 잔액: `{ln['remaining']}P` (원금 {ln['principal']}P, 주간 {ln['weekly_rate']}%)")
                    if st.button("✅ 전액 상환하기", key=f"repay_{ln['id']}", use_container_width=True):
                        ok, msg = adjust_member_points(mid, -int(ln["remaining"]), "시즌통합", "은행", "대출상환", f"대출 #{ln['id']} 상환")
                        if ok:
                            conn = get_conn()
                            conn.execute("UPDATE bank_loans SET remaining=0, status='상환완료' WHERE id=?", (ln["id"],))
                            conn.commit()
                            _release_conn(conn)
                            st.success("대출 상환 완료!")
                            st.rerun()
                        else:
                            st.error(msg)

        with t_gift:
            others = [m for m in get_members(only_active=True) if m["id"] != mid]
            if others:
                g_map = {f"[{m.get('grade','M1')}] {m['nickname']}": m["id"] for m in others}
                target_gid = g_map[st.selectbox("선물 받을 부방", list(g_map.keys()), key="gift_to")]
                g_amt = st.number_input("선물 포인트 (P)", min_value=1, max_value=10000, value=10, step=1, key="gift_amt")
                if st.button("🎁 포인트 선물 보내기", type="primary", use_container_width=True):
                    ok, msg = adjust_member_points(mid, -int(g_amt), "시즌통합", "은행", "포인트선물발신", f"선물 발신 {g_amt}P")
                    if ok:
                        adjust_member_points(target_gid, int(g_amt), "시즌통합", "은행", "포인트선물수신", f"{current_user['nickname']}님으로부터 선물 +{g_amt}P")
                        send_phone_push("🎁 포인트 선물", f"{current_user['nickname']} ➔ {g_amt}P 선물", event_key="gift")
                        st.success(f"{g_amt}P 선물 완료!")
                        st.rerun()
                    else:
                        st.error(msg)


# ==========================================
# SECTION 2: 소통 · 건의 · ntfy
# ==========================================
elif nav in ("site_chat", "suggestions", "ntfy_box"):
    st.title(f"💬 {SITE_TITLE}")

    if nav == "site_chat":
        st.subheader("💬 사이트 내 채팅")
        if st.button("🔄 채팅 새로고침"):
            st.rerun()
        conn = get_conn()
        msgs = [dict(r) for r in conn.execute("SELECT * FROM site_chat_messages ORDER BY id DESC LIMIT 80").fetchall()]
        _release_conn(conn)
        msgs.reverse()
        with st.container(border=True):
            if not msgs:
                st.info("아직 채팅 메시지가 없습니다.")
            else:
                for m in msgs:
                    st.markdown(
                        f'<div class="chat-bubble"><div class="chat-meta"><b>[{m.get("grade","-")}] {m["nickname"]}</b> · {m["created_at"]}</div><div>{m["message"]}</div></div>',
                        unsafe_allow_html=True,
                    )
        with st.form("site_chat_form", clear_on_submit=True):
            chat_txt = st.text_input("메시지 입력")
            if st.form_submit_button("📨 전송", type="primary", use_container_width=True) and chat_txt.strip():
                conn = get_conn()
                conn.execute(
                    "INSERT INTO site_chat_messages (username, nickname, grade, message, created_at) VALUES (?,?,?,?,?)",
                    (current_user["username"], current_user["nickname"], current_user["grade"], chat_txt.strip(), now_kst().strftime("%Y-%m-%d %H:%M:%S")),
                )
                conn.commit()
                _release_conn(conn)
                st.rerun()

    elif nav == "suggestions":
        st.subheader("📬 건의함")
        with st.form("suggestion_form", clear_on_submit=True):
            s_cat = st.selectbox("건의 구분", ["기능건의", "규칙/점수건의", "불편/오류신고", "기타"])
            s_title = st.text_input("제목 *")
            s_content = st.text_area("상세 내용 *", height=120)
            if st.form_submit_button("📮 건의 제출하기", type="primary", use_container_width=True):
                if not s_title.strip() or not s_content.strip():
                    st.error("제목과 내용을 입력해 주세요.")
                else:
                    now = now_kst().strftime("%Y-%m-%d %H:%M:%S")
                    conn = get_conn()
                    conn.execute(
                        "INSERT INTO suggestion_box (author_username, author_nickname, author_grade, category, title, content, status, created_at, updated_at) VALUES (?,?,?,?,?,?,'접수됨',?,?)",
                        (current_user["username"], current_user["nickname"], current_user["grade"], s_cat, s_title.strip(), s_content.strip(), now, now),
                    )
                    conn.commit()
                    _release_conn(conn)
                    send_phone_push("📬 새 건의 접수", f"[{s_cat}] {s_title.strip()} ({current_user['nickname']})", event_key="suggestion")
                    st.success("건의가 접수되었습니다!")
                    st.rerun()

        conn = get_conn()
        s_rows = [dict(r) for r in conn.execute("SELECT * FROM suggestion_box ORDER BY id DESC").fetchall()]
        _release_conn(conn)
        for item in s_rows:
            with st.container(border=True):
                st.markdown(f"**[{item['status']}] [{item['category']}] {item['title']}**")
                st.caption(f"작성자: {item['author_nickname']} | {item['created_at']}")
                st.write(item["content"])
                if item.get("admin_reply"):
                    st.info(f"💬 **관리자 답변:** {item['admin_reply']}")

    elif nav == "ntfy_box":
        st.subheader("🔔 ntfy 알림 보내기 · 받기 · 승인 알림 체크박스 설정")
        t_send, t_recv, t_cfg = st.tabs(["📤 ntfy 알림 발송", "📥 ntfy 수신 확인", "⚙️ 토픽 & 승인 알림 체크박스"])

        with t_send:
            with st.form("ntfy_send_form", clear_on_submit=True):
                p_title = st.text_input("알림 제목", value="📢 부방 공지/결산 알림")
                p_body = st.text_area("알림 내용 *", height=100)
                if st.form_submit_button("🚀 ntfy로 보내기", type="primary", use_container_width=True) and p_body.strip():
                    ok, msg = send_phone_push(p_title.strip(), p_body.strip())
                    st.success(msg) if ok else st.error(msg)

        with t_recv:
            if st.button("🔄 최신 ntfy 메시지 불러오기", type="primary", use_container_width=True):
                st.rerun()
            msgs, status_msg = fetch_ntfy_messages(limit=20)
            st.caption(f"상태: {status_msg}")
            for m in msgs:
                with st.container(border=True):
                    st.markdown(f"**{m['title']}** ({m['time']})")
                    st.write(m["message"])

        with t_cfg:
            with st.form("user_ntfy_settlement_form"):
                ntfy_in = st.text_input("📱 ntfy.sh 토픽 이름", value=get_opt_str("naepul_ntfy_topic", ""))
                wh_in = st.text_input("🔗 Discord / Webhook URL (선택)", value=get_opt_str("naepul_webhook_url", ""))
                naepul_on = st.checkbox("내풀 타이머 알림 기능 사용하기", value=(get_opt_str("naepul_timer_enabled", "0") == "1"))

                st.markdown("#### 🔔 승인 요청 / 이벤트별 ntfy 알림 체크박스")
                c1, c2, c3 = st.columns(3)
                chk_vac = c1.checkbox("휴가 신청 승인요청", value=(get_opt_str("notify_chk_vacation", "1") == "1"))
                chk_shop = c2.checkbox("상점 구매/교환", value=(get_opt_str("notify_chk_shop", "1") == "1"))
                chk_alba = c3.checkbox("알바 건의/예약/인증", value=(get_opt_str("notify_chk_alba", "1") == "1"))
                c4, c5, c6 = st.columns(3)
                chk_loan = c4.checkbox("은행 대출 실행", value=(get_opt_str("notify_chk_loan", "1") == "1"))
                chk_gift = c5.checkbox("포인트 선물", value=(get_opt_str("notify_chk_gift", "1") == "1"))
                chk_settle = c6.checkbox("반자동/월말 결산 완료", value=(get_opt_str("notify_chk_settlement", "1") == "1"))

                if st.form_submit_button("💾 알림 설정 저장", type="primary", use_container_width=True):
                    set_opt_str("naepul_ntfy_topic", ntfy_in.strip())
                    set_opt_str("naepul_webhook_url", wh_in.strip())
                    set_opt_str("naepul_timer_enabled", "1" if naepul_on else "0")
                    for k_suf, val_b in [
                        ("vacation", chk_vac),
                        ("shop", chk_shop),
                        ("alba", chk_alba),
                        ("loan", chk_loan),
                        ("gift", chk_gift),
                        ("settlement", chk_settle),
                    ]:
                        set_opt_str(f"notify_chk_{k_suf}", "1" if val_b else "0")
                    st.success("알림 설정이 저장되었습니다!")
                    st.rerun()


# ==========================================
# SECTION 3: 경고/강퇴 · 내풀 관리
# ==========================================
elif nav in ("mod_input", "mod_score", "mod_search", "mod_timer", "mod_audit"):
    cfg = get_tbl_settings("mod_settings")
    wd_name = WEEKDAY_NAMES[cfg["cutoff_weekday"]]
    t_str = f"{cfg['cutoff_hour']:02d}:{cfg['cutoff_minute']:02d}"
    c_rooms = get_option_list("control_rooms", ["거래방", "거방1", "소통방", "2호점", "기타"])
    c_types = get_option_list("control_action_types", ["경고", "경고1회", "경고2회", "강퇴", "내풀", "재심", "기타"])
    c_reasons = get_option_list("control_reasons", ["내풀", "경고누적", "분탕", "미옾프", "거쿨", "가격미기재", "관리자재량", "기타"])
    rev_statuses = get_option_list("review_statuses", ["정상유지", "재심요청", "조치해제(감경)", "내풀대상", "무효(점수제외)"])

    mod_safe = get_opt_int("mod_safe_cnt", 25)
    mod_fail_pt = get_opt_int("mod_fail_pt", -5)
    mod_bonus_start = get_opt_int("mod_bonus_start", 35)
    mod_bonus_step = get_opt_int("mod_bonus_step", 10)
    mod_bonus_pt = get_opt_int("mod_bonus_pt", 5)

    st.title("🛡️ 경고/강퇴·내풀 관리")
    active_members = get_members(only_active=True)
    member_nicknames = [m["nickname"] for m in active_members]
    now_dt = now_kst()
    cur_cut = get_cutoff_date_str(now_dt, cfg["cutoff_weekday"], cfg["cutoff_hour"], cfg["cutoff_minute"])
    rec_staff = current_user["nickname"]
    df_all = read_sql_df("SELECT * FROM mod_records ORDER BY action_dt DESC, id DESC")

    def calc_mod_score(cnt: int) -> dict:
        if cnt < mod_safe:
            return {"status": "😭 미달(감점)", "score": mod_fail_pt, "next": f"세이프({mod_safe}명)까지 {mod_safe-cnt}건"}
        if cnt < mod_bonus_start:
            return {"status": "✅ 세이프", "score": 0, "next": f"가점({mod_bonus_start}명)까지 {mod_bonus_start-cnt}건"}
        bonus = mod_bonus_pt + ((cnt - mod_bonus_start) // max(1, mod_bonus_step)) * mod_bonus_pt
        nxt = mod_bonus_start + (((cnt - mod_bonus_start) // max(1, mod_bonus_step)) + 1) * mod_bonus_step
        return {"status": "✴️ 가산점", "score": bonus, "next": f"다음({nxt}명)까지 {nxt-cnt}건"}

    if nav == "mod_input":
        st.subheader("📝 경고/강퇴·내풀 기록 입력")
        with st.form("mod_single_form", clear_on_submit=True):
            t_name = st.text_input("대상자 닉네임 *")
            a1, a2 = st.columns(2)
            a_date = a1.date_input("조치일", value=today_kst())
            a_time = a2.time_input("조치시간", value=now_kst().time().replace(second=0, microsecond=0))
            a3, a4 = st.columns(2)
            room = a3.selectbox("방 선택", c_rooms)
            a_type = a4.selectbox("조치 유형", c_types)
            r_sel = st.selectbox("사유 선택", c_reasons)
            r_cust = st.text_input("사유 직접 입력 (선택)")
            note_in = st.text_input("비고 / 메모")
            if st.form_submit_button("💾 기록 저장", type="primary", use_container_width=True) and t_name.strip():
                fr = r_cust.strip() if r_cust.strip() else r_sel
                dt_obj = datetime.combine(a_date, a_time)
                c_str = get_cutoff_date_str(dt_obj, cfg["cutoff_weekday"], cfg["cutoff_hour"], cfg["cutoff_minute"])
                conn = get_conn()
                conn.execute(
                    "INSERT INTO mod_records (target_name, action_date, action_time, action_dt, cutoff_date, room, action_type, warning_count, action_detail, reason, staff_name, review_status, note, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (t_name.lstrip("@").strip(), a_date.strftime("%Y-%m-%d"), a_time.strftime("%H:%M"), dt_obj.strftime("%Y-%m-%d %H:%M"), c_str, room, a_type, 1 if "경고" in a_type else 0, "1회" if "경고" in a_type else "영구", fr, rec_staff, rev_statuses[0], note_in.strip(), now_kst().strftime("%Y-%m-%d %H:%M:%S")),
                )
                conn.commit()
                _release_conn(conn)
                st.success("저장 완료!")
                st.rerun()

    elif nav == "mod_score":
        st.subheader("📊 주간 점수 & 반영")
        if not df_all.empty:
            weeks = sorted(df_all["cutoff_date"].unique().tolist(), reverse=True)
            sel_w = st.selectbox("마감 주차", weeks)
            df_w = df_all[df_all["cutoff_date"] == sel_w]
            rows = []
            for stf in sorted(list(set(member_nicknames + df_w["staff_name"].unique().tolist()))):
                vc = int(((df_w["staff_name"] == stf) & (df_w["is_valid_score"] == 1)).sum())
                si = calc_mod_score(vc)
                rows.append({"부방": stf, "건수": vc, "상태": si["status"], "점수": si["score"], "목표": si["next"]})
            st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

    elif nav == "mod_search":
        st.subheader("🔍 검색 / 재심")
        if not df_all.empty:
            sq = st.text_input("대상자 또는 사유 검색")
            df_f = df_all[df_all["target_name"].str.contains(sq.strip(), case=False, na=False)] if sq.strip() else df_all
            st.dataframe(df_f[["id", "target_name", "action_dt", "room", "action_type", "reason", "staff_name"]], use_container_width=True, hide_index=True)

    elif nav == "mod_timer":
        st.subheader("⏰ 내풀 타이머 현황")
        st.info("내풀 타이머 설정은 **알림 수발신 & 설정** 탭에서 활성화할 수 있습니다.")

    elif nav == "mod_audit":
        st.subheader("🛡️ CSV 백업")
        if not df_all.empty:
            st.download_button("📊 CSV 다운로드", df_all.to_csv(index=False).encode("utf-8-sig"), "mod_records.csv", "text/csv", use_container_width=True)


# ==========================================
# SECTION 4: 보이스룸(보룸) 관리
# ==========================================
elif nav in ("vr_input", "vr_score", "vr_history"):
    cfg = get_tbl_settings("voice_settings")
    v_rooms = get_option_list("voiceroom_rooms", ["7ㅓ방", "1호점", "2호점", "소통방", "피모700방", "피모1000방", "기타"])
    vr_safe_h = get_opt_int("vr_safe_h", 40)
    vr_fail_pt = get_opt_int("vr_fail_pt", -5)
    vr_bonus_h = get_opt_int("vr_bonus_start_h", 50)
    vr_bonus_step_h = get_opt_int("vr_bonus_step_h", 10)
    vr_bonus_pt = get_opt_int("vr_bonus_pt", 5)

    st.title("🎙️ 보이스룸(보룸) 관리")
    df_all = read_sql_df("SELECT * FROM voice_records ORDER BY end_dt DESC, id DESC")

    def parse_dur(ds: str) -> tuple[int, str]:
        p = [x.strip() for x in ds.strip().split(":")]
        h, m, s = (int(p[0]), int(p[1]), int(p[2])) if len(p) == 3 else (int(p[0]), int(p[1]), 0)
        return h * 3600 + m * 60 + s, f"{h}:{m:02d}:{s:02d}"

    def calc_vr_score(sec: int) -> dict:
        s_safe, s_bon = vr_safe_h * 3600, vr_bonus_h * 3600
        if sec < s_safe:
            return {"status": "😭 미달", "score": vr_fail_pt}
        if sec < s_bon:
            return {"status": "✅ 세이프", "score": 0}
        eh = (sec - s_bon) // 3600
        bonus = vr_bonus_pt + (eh // max(1, vr_bonus_step_h)) * vr_bonus_pt
        return {"status": "✴️ 가산점", "score": bonus}

    if nav == "vr_input":
        st.subheader("📝 보룸 기록 입력")
        with st.form("vr_single_form", clear_on_submit=True):
            r_sel = st.selectbox("방 선택", v_rooms)
            d1, d2 = st.columns(2)
            sd = d1.date_input("시작일", value=today_kst())
            ed = d2.date_input("종료일", value=today_kst())
            d3, d4 = st.columns(2)
            et = d3.time_input("종료시간", value=now_kst().time().replace(second=0, microsecond=0))
            dur_in = d4.text_input("진행 시간 (시:분:초) *", placeholder="02:30:00")
            if st.form_submit_button("💾 보룸 기록 저장", type="primary", use_container_width=True) and dur_in.strip():
                ds, nd = parse_dur(dur_in)
                edt = datetime.combine(ed, et)
                c_str = get_cutoff_date_str(edt, cfg["cutoff_weekday"], cfg["cutoff_hour"], cfg["cutoff_minute"])
                conn = get_conn()
                conn.execute(
                    "INSERT INTO voice_records (staff_name, room, start_date, end_date, end_time, end_dt, cutoff_date, duration_str, duration_seconds, note, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (current_user["nickname"], r_sel, sd.strftime("%Y-%m-%d"), ed.strftime("%Y-%m-%d"), et.strftime("%H:%M"), edt.strftime("%Y-%m-%d %H:%M"), c_str, nd, ds, "", now_kst().strftime("%Y-%m-%d %H:%M:%S")),
                )
                conn.commit()
                _release_conn(conn)
                st.success("저장 완료!")
                st.rerun()

    elif nav == "vr_score":
        st.subheader("📊 주간 시간")
        if not df_all.empty:
            rows = []
            for stf in df_all["staff_name"].unique().tolist():
                t_sec = int(df_all[(df_all["staff_name"] == stf) & (df_all["is_valid_score"] == 1)]["duration_seconds"].sum())
                si = calc_vr_score(t_sec)
                rows.append({"부방": stf, "누적초": t_sec, "상태": si["status"], "점수": si["score"]})
            st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

    elif nav == "vr_history":
        st.subheader("📋 전체 이력")
        if not df_all.empty:
            st.dataframe(df_all[["id", "staff_name", "room", "end_dt", "duration_str"]], use_container_width=True, hide_index=True)


# ==========================================
# SECTION 5: 관리자 통합 대시보드 (MS/MP 전용)
# ==========================================
elif nav.startswith("adm_") and is_mgr:
    st.title("📊 관리자 통합 대시보드 (MS/MP 전용)")

    if nav == "adm_semi_settle":
        st.subheader("⚖️ 반자동 결산 & 주가 반영 (관리/보룸 자동 체크 + 소통 직접 수정)")
        base_pass = max(1, get_opt_int("chat_pass_cnt", 500))
        step_cnt = max(1, get_opt_int("chat_step_cnt", 500))
        step_pts = get_opt_int("chat_step_pts", 10)
        st.caption(f"소통 기준: **{base_pass}건** 통과, 이후 **{step_cnt}건당 +{step_pts}점** (변동폭 제한 없음 · 하한가 300원)")

        conn = get_conn()
        stocks = [dict(r) for r in conn.execute("SELECT * FROM stock_market ORDER BY id ASC").fetchall()]
        mod_cnt_all = conn.execute("SELECT COUNT(*) AS cnt FROM mod_records WHERE is_valid_score = 1").fetchone()["cnt"]
        vr_sec_all = conn.execute("SELECT COALESCE(SUM(duration_seconds), 0) AS s FROM voice_records WHERE is_valid_score = 1").fetchone()["s"]
        _release_conn(conn)

        auto_mod_pts = 1 if mod_cnt_all >= 10 else 0
        auto_vr_pts = 1 if int(vr_sec_all) >= 3600 else 0
        auto_total = auto_mod_pts + auto_vr_pts

        st.info(f"🤖 **자동 체크 실적:** 유효 경고/내풀 기록 `{mod_cnt_all}건` (`+{auto_mod_pts}점`) · 유효 보룸 누적 `{int(vr_sec_all)//3600}시간` (`+{auto_vr_pts}점`) ➔ **자동 합계 `+{auto_total}점`**")

        if stocks:
            s_map = {f"[{s['id']}] {s['name']} (현재 {s['current_price']}P)": s for s in stocks}
            sel_s = s_map[st.selectbox("결산 대상 종목 선택", list(s_map.keys()))]

            c1, c2 = st.columns(2)
            hc_now = c1.number_input("현재 방 인원수", min_value=0, max_value=10000, value=int(sel_s["last_headcount"]), step=1)
            chat_now = c2.number_input("소통(챗수) 직접 입력", min_value=0, max_value=500000, value=int(sel_s["last_chat_count"]), step=10)
            manual_adj = st.number_input("운영자 추가 보정 점수", min_value=-100, max_value=200, value=0, step=1)

            passed_chat, chat_pts = calc_chat_settlement_score(int(chat_now))
            total_score = int(auto_total) + int(chat_pts) + int(manual_adj)
            price_before = int(sel_s["current_price"])
            min_p = int(sel_s.get("min_price") or 300)
            price_after = max(min_p, price_before + total_score)

            st.markdown(
                f"### 📌 결산 미리보기\n"
                f"- 소통 기준({base_pass}건): **{'통과 ✅' if passed_chat else '미달 ❌'}** (챗수 점수: **`+{chat_pts}점`**)\n"
                f"- 총 반영 점수: **`{total_score:+d}점`** ➔ 예상 주가: **`{price_before}P` ➔ `{price_after}P`** (하한가 `{min_p}P`)"
            )

            if st.button("✅ 최종 결산 반영 (주가 업데이트)", type="primary", use_container_width=True):
                now = now_kst().strftime("%Y-%m-%d %H:%M:%S")
                delta_p = price_after - price_before
                conn = get_conn()
                conn.execute(
                    "UPDATE stock_market SET current_price=?, last_headcount=?, last_chat_count=?, last_delta=?, updated_at=? WHERE id=?",
                    (price_after, int(hc_now), int(chat_now), delta_p, now, sel_s["id"]),
                )
                conn.execute(
                    "INSERT INTO semi_settlement_logs (stock_id, auto_mod_count, auto_vr_seconds, auto_score, headcount_now, chat_count_input, chat_score, manual_score, total_score, price_before, price_after, settled_by, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (sel_s["id"], int(mod_cnt_all), int(vr_sec_all), int(auto_total), int(hc_now), int(chat_now), int(chat_pts), int(manual_adj), int(total_score), price_before, price_after, current_user["nickname"], now),
                )
                conn.commit()
                _release_conn(conn)
                send_phone_push("📈 반자동 결산 반영 완료", f"{sel_s['name']}: {price_before}P ➔ {price_after}P ({delta_p:+d}P)", event_key="settlement")
                st.success(f"결산 반영 완료! ({price_before}P ➔ {price_after}P)")
                st.rerun()

    elif nav == "adm_users":
        st.subheader("👥 회원가입 승인 & 부방 관리")
        conn = get_conn()
        ul = [dict(r) for r in conn.execute("SELECT * FROM users ORDER BY id DESC").fetchall()]
        _release_conn(conn)
        for u in ul:
            with st.container(border=True):
                st.markdown(f"**{u['nickname']}** (`@{u['username']}`) — 상태: **{u['approval_status']}**")
                if u["username"] != "admin":
                    b1, b2 = st.columns(2)
                    if b1.button("✅ 승인", key=f"ua_{u['id']}", disabled=(u["approval_status"] == "승인완료"), use_container_width=True):
                        conn = get_conn()
                        now = now_kst().strftime("%Y-%m-%d %H:%M:%S")
                        conn.execute("UPDATE users SET approval_status='승인완료', approved_at=? WHERE id=?", (now, u["id"]))
                        if not conn.execute("SELECT id FROM members WHERE nickname=?", (u["nickname"],)).fetchone():
                            conn.execute("INSERT INTO members (nickname, role, grade, points, vacation_days, status, joined_at) VALUES (?,'부방','M1',0,0,'활동중',?)", (u["nickname"], now))
                        conn.commit()
                        _release_conn(conn)
                        _clear_fast_caches()
                        st.rerun()
                    if b2.button("❌ 거절", key=f"ur_{u['id']}", disabled=(u["approval_status"] == "거절됨"), use_container_width=True):
                        conn = get_conn()
                        conn.execute("UPDATE users SET approval_status='거절됨' WHERE id=?", (u["id"],))
                        conn.commit()
                        _release_conn(conn)
                        st.rerun()

    elif nav == "adm_opts":
        st.subheader("⚙️ 결산 · 주식 수수료 · 매수시간 · 은행 이자 설정")
        with st.form("adm_rule_opts"):
            c1, c2, c3 = st.columns(3)
            cp_pass = c1.number_input("소통 통과 기준(건)", 1, 100000, get_opt_int("chat_pass_cnt", 500))
            cp_step = c2.number_input("소통 추가 단위(건)", 1, 100000, get_opt_int("chat_step_cnt", 500))
            cp_pts = c3.number_input("소통 추가 점수(점)", 1, 1000, get_opt_int("chat_step_pts", 10))

            st.markdown("#### 📈 등급별 주식 매도 수수료율 (%)")
            f1, f2, f3, f4, f5 = st.columns(5)
            fee_m1 = f1.number_input("M1 (%)", 0, 50, get_stock_sell_fee_pct("M1"))
            fee_m2 = f2.number_input("M2 (%)", 0, 50, get_stock_sell_fee_pct("M2"))
            fee_m3 = f3.number_input("M3 (%)", 0, 50, get_stock_sell_fee_pct("M3"))
            fee_m4 = f4.number_input("M4 (%)", 0, 50, get_stock_sell_fee_pct("M4"))
            fee_mp = f5.number_input("MS/MP (%)", 0, 50, get_stock_sell_fee_pct("MP"))

            st.markdown("#### 🕒 매수 제한 시간 & 은행 주간 이자율")
            t1, t2, t3 = st.columns(3)
            lock_s = t1.number_input("매수 제한 시작 시(0~23)", 0, 23, get_opt_int("buy_lock_start_h", 0))
            lock_e = t2.number_input("매수 제한 종료 시(0~23)", 0, 23, get_opt_int("buy_lock_end_h", 7))
            bnk_r = t3.number_input("은행 주간 이자율 (3~5%)", 3, 5, max(3, min(5, get_opt_int("bank_weekly_rate_pct", 4))))

            if st.form_submit_button("💾 설정 저장", type="primary", use_container_width=True):
                set_opt_str("chat_pass_cnt", str(int(cp_pass)))
                set_opt_str("chat_step_cnt", str(int(cp_step)))
                set_opt_str("chat_step_pts", str(int(cp_pts)))
                set_opt_str("stock_fee_M1", str(int(fee_m1)))
                set_opt_str("stock_fee_M2", str(int(fee_m2)))
                set_opt_str("stock_fee_M3", str(int(fee_m3)))
                set_opt_str("stock_fee_M4", str(int(fee_m4)))
                set_opt_str("stock_fee_MS", str(int(fee_mp)))
                set_opt_str("stock_fee_MP", str(int(fee_mp)))
                set_opt_str("buy_lock_start_h", str(int(lock_s)))
                set_opt_str("buy_lock_end_h", str(int(lock_e)))
                set_opt_str("bank_weekly_rate_pct", str(int(bnk_r)))
                st.success("설정이 저장되었습니다!")
                st.rerun()

    elif nav == "adm_vac":
        st.subheader("🏖️ 정기휴가 신청 승인")
        conn = get_conn()
        reqs = [dict(r) for r in conn.execute("SELECT v.*, m.nickname FROM vacation_requests v JOIN members m ON v.member_id=m.id ORDER BY v.id DESC").fetchall()]
        _release_conn(conn)
        for r in reqs:
            with st.container(border=True):
                st.markdown(f"**{r['nickname']}** — `{r['category']}` ({r['requested_days']}일) | 상태: **{r['status']}**")
                if r["status"] == "대기중":
                    b1, b2 = st.columns(2)
                    if b1.button("✅ 승인", key=f"aa_{r['id']}", use_container_width=True):
                        conn = get_conn()
                        conn.execute("UPDATE vacation_requests SET status='승인완료' WHERE id=?", (r["id"],))
                        conn.execute("UPDATE members SET vacation_days=vacation_days+? WHERE id=?", (r["requested_days"], r["member_id"]))
                        conn.commit()
                        _release_conn(conn)
                        _clear_fast_caches()
                        st.rerun()
                    if b2.button("❌ 거절", key=f"ar_{r['id']}", use_container_width=True):
                        conn = get_conn()
                        conn.execute("UPDATE vacation_requests SET status='거절됨' WHERE id=?", (r["id"],))
                        conn.commit()
                        _release_conn(conn)
                        st.rerun()

    elif nav == "adm_shop":
        st.subheader("🎁 상점 · 눈치게임 잭팟 정산 · 로또 추첨")
        t_j_settle, t_l_draw = st.tabs(["🎲 오늘 잭팟 마감 정산", "🎟️ 로또 번호 추첨 & 정산"])

        with t_j_settle:
            d_today = today_kst().strftime("%Y-%m-%d")
            conn = get_conn()
            j_rows = [dict(r) for r in conn.execute("SELECT j.*, m.nickname FROM jackpot_entries j JOIN members m ON j.member_id=m.id WHERE j.draw_date=? AND j.status='응모중'", (d_today,)).fetchall()]
            _release_conn(conn)
            st.write(f"오늘({d_today}) 미정산 응모 건수: `{len(j_rows)}건` (1건이면 단독 50P 지급, 2건 이상이면 전원 소멸)")
            if st.button("🎲 오늘 눈치게임 잭팟 마감 정산 실행", type="primary", use_container_width=True):
                conn = get_conn()
                if len(j_rows) == 1:
                    w = j_rows[0]
                    conn.execute("UPDATE jackpot_entries SET status='당첨(50P)', payout_points=50 WHERE id=?", (w["id"],))
                    conn.execute("UPDATE members SET points=points+50 WHERE id=?", (w["member_id"],))
                    conn.commit()
                    _release_conn(conn)
                    _clear_fast_caches()
                    send_phone_push("🎉 눈치게임 잭팟 단독 당첨!", f"당첨자: {w['nickname']} (+50P)", event_key="jackpot")
                    st.success(f"단독 당첨! {w['nickname']}님에게 50P 지급 완료!")
                else:
                    for jr in j_rows:
                        conn.execute("UPDATE jackpot_entries SET status='중복소멸', payout_points=0 WHERE id=?", (jr["id"],))
                    conn.commit()
                    _release_conn(conn)
                    st.info("2명 이상 응모 또는 응모자 없음으로 소멸 처리되었습니다.")
                st.rerun()

        with t_l_draw:
            rnd_no = get_opt_int("lotto_round_no", 1)
            win_num = st.number_input("1위 당첨 번호 (1~100)", min_value=1, max_value=100, value=random.randint(1, 100), step=1, key="adm_win_num")
            if st.button(f"🎟️ {rnd_no}회차 로또 정산 실행 (5위 20% ~ 1위 1%)", type="primary", use_container_width=True):
                conn = get_conn()
                tickets = [dict(r) for r in conn.execute("SELECT * FROM lotto_tickets WHERE round_no=?", (rnd_no,)).fetchall()]
                pool = max(100, len(tickets) * 5 * 10)
                ratio_map = {1: 0.01, 2: 0.05, 3: 0.12, 4: 0.18, 5: 0.20}
                for tk in tickets:
                    diff = abs(int(tk["picked_number"]) - int(win_num))
                    if diff == 0:
                        rk = 1
                    elif diff <= 2:
                        rk = 2
                    elif diff <= 5:
                        rk = 3
                    elif diff <= 10:
                        rk = 4
                    elif diff <= 20:
                        rk = 5
                    else:
                        rk = 0
                    pay = math.floor(pool * ratio_map[rk]) if rk in ratio_map else 0
                    conn.execute("UPDATE lotto_tickets SET rank_no=?, payout_points=? WHERE id=?", (rk, pay, tk["id"]))
                    if pay > 0:
                        conn.execute("UPDATE members SET points=points+? WHERE id=?", (pay, tk["member_id"]))
                conn.commit()
                _release_conn(conn)
                _clear_fast_caches()
                set_opt_str("lotto_round_no", str(rnd_no + 1))
                send_phone_push("🎟️ 로또 추첨 완료", f"{rnd_no}회차 당첨번호: {win_num}번 (다음 {rnd_no+1}회차 오픈)", event_key="lotto")
                st.success(f"{rnd_no}회차 정산 완료! 당첨번호 {win_num}번")
                st.rerun()

    elif nav == "adm_logs":
        st.subheader("🕵️ 전체 앱 사용·접속 기록")
        alogs = read_sql_df("SELECT * FROM activity_logs ORDER BY id DESC LIMIT 300")
        if not alogs.empty:
            st.dataframe(alogs, use_container_width=True, hide_index=True)

    elif nav == "adm_perf":
        st.subheader("⭐ 실적 수동 지급")
        am = get_members(only_active=True)
        if am:
            mo = {f"[{m.get('grade','M1')}] {m['nickname']} ({m['points']}P)": m["id"] for m in am}
            sl = st.selectbox("대상 부방", list(mo.keys()))
            with st.form("adm_perf"):
                pts = st.number_input("지급 포인트 (P)", -500, 500, 20)
                vac = st.number_input("지급 휴가 (일)", -30, 30, 0)
                mm = st.text_input("메모", value="관리자 수동 지급")
                if st.form_submit_button("반영하기", type="primary", use_container_width=True):
                    gm = record_performance(mo[sl], "시즌통합", "수동지급", "관리자지급", int(pts), int(vac), mm)
                    st.success(f"반영 완료!{gm}")
                    st.rerun()

    elif nav == "adm_settle":
        st.subheader("🔄 월말 결산 (10P당 1일 휴가 환산 + 이월 부스트권 반영)")
        st.warning("⚠️ 실행 시 활동중 부방 포인트가 0P로 초기화되고, 보유 중인 **월말휴가 이월 부스트권(+10%/+20%/+30%)** 반영 후 **10P당 1일**로 휴가가 환산됩니다.")
        if st.button("🚀 월말 결산 실행", type="primary", use_container_width=True):
            conn = get_conn()
            now = now_kst().strftime("%Y-%m-%d %H:%M:%S")
            for m in conn.execute("SELECT * FROM members WHERE status='활동중'").fetchall():
                if m["points"] > 0:
                    boost_row = conn.execute(
                        "SELECT id, value_num FROM member_inventory WHERE member_id=? AND item_kind='BOOST' AND status='미사용' ORDER BY value_num DESC LIMIT 1",
                        (m["id"],),
                    ).fetchone()
                    boost_pct = int(boost_row["value_num"]) if boost_row else 0
                    eff_pts = m["points"] * (1.0 + boost_pct / 100.0)
                    cv = math.floor(eff_pts / 10.0)
                    if boost_row:
                        conn.execute("UPDATE member_inventory SET status='사용완료' WHERE id=?", (boost_row["id"],))
                    rg = m["grade"] if m["grade"] in ["MP", "MS"] else "M1"
                    conn.execute("UPDATE members SET points=0, grade=?, vacation_days=vacation_days+? WHERE id=?", (rg, cv, m["id"]))
                    conn.execute(
                        "INSERT INTO logs (member_id, season, week, log_type, category, minutes, points_delta, vacation_delta, memo, created_at) VALUES (?,'시즌결산','월말결산','월간결산','휴가환산(10P=1일)',0,?,?,?,?)",
                        (m["id"], -m["points"], cv, f"월말결산: {m['points']}P (부스트 +{boost_pct}%) ➔ 휴가 +{cv}일", now),
                    )
            conn.commit()
            _release_conn(conn)
            _clear_fast_caches()
            send_phone_push("📊 월말 결산 완료", "10P당 1일 휴가 환산 및 포인트 초기화가 완료되었습니다.", event_key="settlement")
            st.success("월말 결산 완료!")

    elif nav == "adm_db":
        st.subheader("💾 DB 상태 및 백업")
        if is_postgres_configured():
            st.success("🟢 현재 Supabase PostgreSQL 연결 중입니다.")
        elif os.path.exists(DB_NAME):
            with open(DB_NAME, "rb") as f:
                st.download_button("📥 manager.db 백업 다운로드", f.read(), file_name=f"manager_backup_{today_kst().strftime('%Y%m%d')}.db", use_container_width=True)