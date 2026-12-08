import csv
import hashlib
import hmac
import io
import json
import os
import re
import secrets
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

import psycopg2
from psycopg2.extras import RealDictCursor
import streamlit as st

RULE_KEYWORDS = (
    "점수기록 및 조치재심",
    "📌 기록 형식",
    "❗️마감선",
    "✅️ 세이프",
    "😭 실패시",
    "✴️ 가산점",
    "😁 성공시",
    "🟣점수기록의 경우🟣",
    "점수 기록용",
    "저장",
)

SAMPLE_SANCTION_TEXT = """*** 경고/강퇴 메모장 ***

점수기록 및 조치재심 또는 내풀기간 선정용

📌 기록 형식
이름/조치일/조치시간/방/사유

🟣점수기록의 경우🟣

❗️마감선은 매주 수요일 22시까지

✅️ 세이프 기준 ❕️주당 25명❕️
😭 실패시 감점 5점

✴️ 가산점 기준 ❕️주당 35명 이상❕️
😁 성공시 10명당 가점 5점"""

SAMPLE_VOICEROOM_TEXT = """*** 보룸 메모장 ***

점수 기록용

📌 기록 형식
이름/방/시작일~종료일/종료시간/얼마나 했는가

❗️마감선은 매주 수요일 22시까지

✅️ 세이프 기준 ❕️주당 40시간❕️
😭 실패시 감점 5점

✴️ 가산점 기준 ❕️주당 50시간 이상❕️
😁 성공시 10시간당 가점 5점"""


# ==========================================
# 1. 비밀번호 해시 & DB 연결 (psycopg2)
# ==========================================
def hash_password(password: str, salt: Optional[str] = None) -> str:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100_000)
    return f"{salt}${digest.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        salt, expected_hex = stored_hash.split("$", 1)
    except ValueError:
        return False
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100_000)
    return hmac.compare_digest(digest.hex(), expected_hex)


def get_db_url() -> str:
    if "DATABASE_URL" in st.secrets:
        return str(st.secrets["DATABASE_URL"]).strip()
    if os.environ.get("DATABASE_URL"):
        return os.environ["DATABASE_URL"].strip()
    return str(st.session_state.get("runtime_db_url", "")).strip()


@contextmanager
def get_conn(db_url: str):
    conn = psycopg2.connect(db_url, cursor_factory=RealDictCursor)
    conn.autocommit = False
    try:
        yield conn
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_url: str) -> None:
    schema_sql = """
    CREATE TABLE IF NOT EXISTS app_users (
        id SERIAL PRIMARY KEY,
        username TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        display_name TEXT NOT NULL,
        role TEXT NOT NULL DEFAULT 'staff',
        is_approved BOOLEAN NOT NULL DEFAULT TRUE,
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );

    ALTER TABLE app_users
        ADD COLUMN IF NOT EXISTS is_approved BOOLEAN NOT NULL DEFAULT TRUE;

    CREATE TABLE IF NOT EXISTS sanction_logs (
        id SERIAL PRIMARY KEY,
        category TEXT NOT NULL DEFAULT '경고/강퇴',
        user_name TEXT NOT NULL,
        action_date TEXT NOT NULL DEFAULT '',
        action_time TEXT NOT NULL DEFAULT '',
        room_name TEXT NOT NULL DEFAULT '',
        reason TEXT NOT NULL DEFAULT '',
        raw_text TEXT NOT NULL,
        created_by TEXT NOT NULL DEFAULT '',
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );

    CREATE TABLE IF NOT EXISTS voiceroom_logs (
        id SERIAL PRIMARY KEY,
        week_key TEXT NOT NULL DEFAULT '미분류',
        user_name TEXT NOT NULL,
        room_name TEXT NOT NULL DEFAULT '',
        period_text TEXT NOT NULL DEFAULT '',
        end_time TEXT NOT NULL DEFAULT '',
        duration_str TEXT NOT NULL DEFAULT '',
        duration_hours DOUBLE PRECISION NOT NULL DEFAULT 0.0,
        raw_text TEXT NOT NULL,
        created_by TEXT NOT NULL DEFAULT '',
        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    """
    with get_conn(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute(schema_sql)
            cur.execute("SELECT id FROM app_users WHERE username = %s", ("admin",))
            if not cur.fetchone():
                cur.execute(
                    """
                    INSERT INTO app_users (username, password_hash, display_name, role, is_approved)
                    VALUES (%s, %s, %s, %s, TRUE)
                    """,
                    ("admin", hash_password("changeme123"), "총괄 관리자", "admin"),
                )
        conn.commit()


# ==========================================
# 2. 메모장 파싱 및 시간 변환
# ==========================================
def parse_duration_to_hours(duration_str: str) -> float:
    s = duration_str.strip()
    m = re.match(r"^(\d+):(\d{1,2}):(\d{1,2})$", s)
    if m:
        hours, minutes, seconds = int(m.group(1)), int(m.group(2)), int(m.group(3))
        return round(hours + minutes / 60 + seconds / 3600, 4)

    m_hm = re.match(r"^(\d+):(\d{1,2})$", s)
    if m_hm:
        hours, minutes = int(m_hm.group(1)), int(m_hm.group(2))
        return round(hours + minutes / 60, 4)

    return 0.0


def normalize_short_date(date_str: str) -> Optional[datetime]:
    cleaned = date_str.strip().replace(" ", "")
    for fmt in ("%y.%m.%d", "%Y.%m.%d"):
        try:
            return datetime.strptime(cleaned, fmt)
        except ValueError:
            continue
    return None


def get_week_key_wed_deadline(dt: Optional[datetime]) -> str:
    if not dt:
        return "미분류"
    days_since_wed = (dt.weekday() - 2) % 7
    wed_date = dt - timedelta(days=days_since_wed)
    if dt.weekday() == 2 and dt.hour >= 22:
        wed_date += timedelta(days=7)
    week_start = wed_date - timedelta(days=6)
    return f"{week_start.strftime('%y.%m.%d')}~{wed_date.strftime('%y.%m.%d')}"


def is_rule_or_header_line(line: str) -> bool:
    s = line.strip()
    if not s:
        return True
    if re.fullmatch(r"\*+\s*(경고/강퇴 메모장|보룸 메모장)\s*\*+", s):
        return True
    if any(kw in s for kw in RULE_KEYWORDS):
        return True
    return False


def split_concatenated_entries(text: str) -> List[str]:
    pattern = re.compile(
        r"(?<!^)(?<!\n)(?=(?:[가-힣A-Za-z0-9_.\-❤️★☆\s]{1,20}?)/\d{2,4}\.\d{1,2}\.\d{1,2})"
    )
    parts = pattern.split(text)
    return [p.strip() for p in parts if p.strip()]


def parse_sanction_line(line: str) -> Optional[Dict[str, str]]:
    s = line.strip()
    if "/" in s:
        parts = [p.strip() for p in s.split("/")]
        if len(parts) >= 4:
            return {
                "category": "경고/강퇴",
                "user": parts[0].lstrip("@").strip(),
                "date": parts[1],
                "time": parts[2],
                "room": parts[3],
                "reason": "/".join(parts[4:]).strip() if len(parts) > 4 else "",
                "raw": s,
            }

    if "@" in s or "사유" in s:
        user_match = re.search(r"@([^\s/]+)", s)
        user = user_match.group(1) if user_match else s.split("사유")[0].strip()
        reason_match = re.search(r"(?:추방사유|사유)\s*[:\-]?\s*(.+)$", s)
        reason = reason_match.group(1).strip() if reason_match else s
        date_match = re.search(r"(\d{2,4}\.\d{1,2}\.\d{1,2})", s)
        date_str = date_match.group(1) if date_match else ""
        return {
            "category": "경고/강퇴",
            "user": user,
            "date": date_str,
            "time": "",
            "room": "",
            "reason": reason,
            "raw": s,
        }

    return None


def parse_voiceroom_line(line: str) -> Optional[Dict[str, Any]]:
    s = line.strip()
    if "/" not in s:
        return None

    parts = [p.strip() for p in s.split("/")]

    if len(parts) >= 5 and "~" in parts[2]:
        user, room, period, end_time, duration_str = (
            parts[0],
            parts[1],
            parts[2],
            parts[3],
            parts[4],
        )
        start_date_str = period.split("~")[0].strip()
        end_date_str = period.split("~")[-1].strip()
        start_dt = normalize_short_date(start_date_str)
        if re.fullmatch(r"\d{1,2}\.\d{1,2}", end_date_str) and start_dt:
            end_date_str = f"{start_dt.strftime('%y')}.{end_date_str}"
        end_dt = normalize_short_date(end_date_str)
        hours = parse_duration_to_hours(duration_str)
        return {
            "week_key": get_week_key_wed_deadline(end_dt or start_dt),
            "user": user,
            "room": room,
            "period": period,
            "end_time": end_time,
            "duration_str": duration_str,
            "duration_hours": hours,
            "raw": s,
        }

    if len(parts) == 4:
        user, date_str, end_time, duration_str = parts[0], parts[1], parts[2], parts[3]
        dt = normalize_short_date(date_str)
        hours = parse_duration_to_hours(duration_str)
        return {
            "week_key": get_week_key_wed_deadline(dt),
            "user": user,
            "room": "(미기재)",
            "period": date_str,
            "end_time": end_time,
            "duration_str": duration_str,
            "duration_hours": hours,
            "raw": s,
        }

    return None


def parse_memo_text(
    raw_text: str,
    default_section: str = "sanction",
) -> Tuple[List[Dict[str, str]], List[Dict[str, Any]], List[str]]:
    sanctions: List[Dict[str, str]] = []
    voicerooms: List[Dict[str, Any]] = []
    unparsed: List[str] = []
    current_section = default_section

    for raw_line in raw_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        if "보룸 메모장" in line:
            current_section = "voiceroom"
            continue
        if "경고/강퇴 메모장" in line:
            current_section = "sanction"
            continue

        if is_rule_or_header_line(line):
            continue

        for entry in split_concatenated_entries(line):
            if current_section == "voiceroom":
                vr = parse_voiceroom_line(entry)
                if vr:
                    voicerooms.append(vr)
                else:
                    sc = parse_sanction_line(entry)
                    (sanctions if sc else unparsed).append(sc or entry)
            else:
                sc = parse_sanction_line(entry)
                if sc:
                    sanctions.append(sc)
                else:
                    vr = parse_voiceroom_line(entry)
                    (voicerooms if vr else unparsed).append(vr or entry)

    return sanctions, voicerooms, unparsed


# ==========================================
# 3. DB CRUD (회원가입/승인, 생성, 조회, 수정, 삭제)
# ==========================================
def save_logs_to_db(
    db_url: str,
    sanctions: List[Dict[str, str]],
    voicerooms: List[Dict[str, Any]],
    created_by: str,
) -> Tuple[int, int]:
    inserted_s = 0
    inserted_v = 0
    with get_conn(db_url) as conn:
        with conn.cursor() as cur:
            for s in sanctions:
                cur.execute(
                    """
                    INSERT INTO sanction_logs
                        (category, user_name, action_date, action_time, room_name, reason, raw_text, created_by)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        s["category"],
                        s["user"],
                        s["date"],
                        s["time"],
                        s["room"],
                        s["reason"],
                        s["raw"],
                        created_by,
                    ),
                )
                inserted_s += 1

            for v in voicerooms:
                cur.execute(
                    """
                    INSERT INTO voiceroom_logs
                        (week_key, user_name, room_name, period_text, end_time, duration_str, duration_hours, raw_text, created_by)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        v["week_key"],
                        v["user"],
                        v["room"],
                        v["period"],
                        v["end_time"],
                        v["duration_str"],
                        v["duration_hours"],
                        v["raw"],
                        created_by,
                    ),
                )
                inserted_v += 1
        conn.commit()
    return inserted_s, inserted_v


def load_logs_from_db(db_url: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    with get_conn(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, category, user_name AS "user", action_date AS date,
                       action_time AS time, room_name AS room, reason, raw_text AS raw,
                       created_by, created_at
                FROM sanction_logs
                ORDER BY id DESC
                """
            )
            sanctions = [dict(r) for r in cur.fetchall()]

            cur.execute(
                """
                SELECT id, week_key, user_name AS "user", room_name AS room,
                       period_text AS period, end_time, duration_str, duration_hours,
                       raw_text AS raw, created_by, created_at
                FROM voiceroom_logs
                ORDER BY id DESC
                """
            )
            voicerooms = [dict(r) for r in cur.fetchall()]
    return sanctions, voicerooms


def update_sanction_in_db(
    db_url: str,
    record_id: int,
    category: str,
    user_name: str,
    action_date: str,
    action_time: str,
    room_name: str,
    reason: str,
) -> None:
    rebuilt_raw = f"{user_name}/{action_date}/{action_time}/{room_name}/{reason}".strip("/")
    with get_conn(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE sanction_logs
                SET category = %s,
                    user_name = %s,
                    action_date = %s,
                    action_time = %s,
                    room_name = %s,
                    reason = %s,
                    raw_text = %s
                WHERE id = %s
                """,
                (
                    category.strip(),
                    user_name.strip(),
                    action_date.strip(),
                    action_time.strip(),
                    room_name.strip(),
                    reason.strip(),
                    rebuilt_raw,
                    record_id,
                ),
            )
        conn.commit()


def delete_sanction_in_db(db_url: str, record_id: int) -> None:
    with get_conn(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM sanction_logs WHERE id = %s", (record_id,))
        conn.commit()


def delete_sanctions_bulk_in_db(db_url: str, record_ids: List[int]) -> int:
    if not record_ids:
        return 0
    with get_conn(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM sanction_logs WHERE id = ANY(%s)", (record_ids,))
            deleted = cur.rowcount
        conn.commit()
    return deleted


def update_voiceroom_in_db(
    db_url: str,
    record_id: int,
    week_key: str,
    user_name: str,
    room_name: str,
    period_text: str,
    end_time: str,
    duration_str: str,
) -> None:
    hours = parse_duration_to_hours(duration_str)
    rebuilt_raw = f"{user_name}/{room_name}/{period_text}/{end_time}/{duration_str}".strip("/")
    with get_conn(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE voiceroom_logs
                SET week_key = %s,
                    user_name = %s,
                    room_name = %s,
                    period_text = %s,
                    end_time = %s,
                    duration_str = %s,
                    duration_hours = %s,
                    raw_text = %s
                WHERE id = %s
                """,
                (
                    week_key.strip() or "미분류",
                    user_name.strip(),
                    room_name.strip(),
                    period_text.strip(),
                    end_time.strip(),
                    duration_str.strip(),
                    hours,
                    rebuilt_raw,
                    record_id,
                ),
            )
        conn.commit()


def delete_voiceroom_in_db(db_url: str, record_id: int) -> None:
    with get_conn(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM voiceroom_logs WHERE id = %s", (record_id,))
        conn.commit()


def delete_voicerooms_bulk_in_db(db_url: str, record_ids: List[int]) -> int:
    if not record_ids:
        return 0
    with get_conn(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM voiceroom_logs WHERE id = ANY(%s)", (record_ids,))
            deleted = cur.rowcount
        conn.commit()
    return deleted


def clear_all_logs_in_db(db_url: str) -> None:
    with get_conn(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute("TRUNCATE TABLE sanction_logs, voiceroom_logs RESTART IDENTITY;")
        conn.commit()


def register_user_in_db(
    db_url: str,
    username: str,
    password: str,
    password_confirm: str,
    display_name: str,
    role: str = "staff",
    is_approved: bool = False,
) -> Tuple[bool, str]:
    username = username.strip()
    display_name = display_name.strip()

    if not re.fullmatch(r"[A-Za-z0-9_.-]{3,20}", username):
        return False, "아이디는 영문·숫자·밑줄(_) 조합 3~20자로 입력하세요."
    if not display_name:
        return False, "닉네임(표시 이름)을 입력하세요."
    if len(password) < 6:
        return False, "비밀번호는 6자 이상으로 설정하세요."
    if password != password_confirm:
        return False, "비밀번호 확인이 일치하지 않습니다."

    with get_conn(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM app_users WHERE username = %s", (username,))
            if cur.fetchone():
                return False, "이미 사용 중인 아이디입니다."
            cur.execute(
                """
                INSERT INTO app_users (username, password_hash, display_name, role, is_approved)
                VALUES (%s, %s, %s, %s, %s)
                """,
                (username, hash_password(password), display_name, role, is_approved),
            )
        conn.commit()

    if is_approved:
        return True, f"계정 '{username}'이 생성되었습니다."
    return True, "회원가입 신청이 완료되었습니다. 관리자 승인 후 로그인할 수 있습니다."


def list_users_in_db(db_url: str) -> List[Dict[str, Any]]:
    with get_conn(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, username, display_name, role, is_approved, created_at
                FROM app_users
                ORDER BY is_approved ASC, id ASC
                """
            )
            return [dict(r) for r in cur.fetchall()]


def set_user_approval_in_db(db_url: str, user_id: int, approve: bool) -> None:
    with get_conn(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE app_users SET is_approved = %s WHERE id = %s", (approve, user_id))
        conn.commit()


def delete_user_in_db(db_url: str, user_id: int) -> None:
    with get_conn(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM app_users WHERE id = %s AND username != 'admin'", (user_id,))
        conn.commit()


def authenticate_user_db(db_url: str, username: str, password: str) -> Tuple[Optional[Dict[str, Any]], str]:
    with get_conn(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT username, password_hash, display_name, role, is_approved
                FROM app_users
                WHERE username = %s
                """,
                (username.strip(),),
            )
            row = cur.fetchone()
            if not row or not verify_password(password, row["password_hash"]):
                return None, "아이디 또는 비밀번호가 올바르지 않습니다."
            if not row.get("is_approved", True):
                return None, "관리자 승인 대기 중인 계정입니다. 승인 후 로그인해 주세요."
            return (
                {
                    "username": row["username"],
                    "name": row["display_name"],
                    "role": row["role"],
                },
                "",
            )


def build_user_counts(sanctions: List[Dict[str, Any]], voicerooms: List[Dict[str, Any]]) -> List[dict]:
    users_map: Dict[str, dict] = {}

    def ensure_user(u: str) -> dict:
        key = (u or "").strip() or "(이름없음)"
        if key not in users_map:
            users_map[key] = {
                "사용자": key,
                "경고/강퇴 횟수": 0,
                "보룸 횟수": 0,
                "총 기록 수": 0,
                "보룸 누적시간(h)": 0.0,
            }
        return users_map[key]

    for s in sanctions:
        row = ensure_user(s.get("user", ""))
        row["경고/강퇴 횟수"] += 1
        row["총 기록 수"] += 1

    for v in voicerooms:
        row = ensure_user(v.get("user", ""))
        row["보룸 횟수"] += 1
        row["총 기록 수"] += 1
        row["보룸 누적시간(h)"] = round(row["보룸 누적시간(h)"] + float(v.get("duration_hours", 0.0)), 2)

    return sorted(users_map.values(), key=lambda x: (-x["총 기록 수"], x["사용자"]))


def rows_to_csv_bytes(rows: List[dict]) -> bytes:
    if not rows:
        return b""
    clean_rows = []
    for r in rows:
        clean_rows.append({k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in r.items()})
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=list(clean_rows[0].keys()))
    writer.writeheader()
    writer.writerows(clean_rows)
    return buf.getvalue().encode("utf-8-sig")


def build_selectable_rows(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    rows = []
    for rec in records:
        copied = {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in rec.items()}
        copied["삭제"] = False
        rows.append(copied)
    return rows


# ==========================================
# 4. 로그인 & 회원가입 화면
# ==========================================
def render_auth_screen(db_url: str) -> bool:
    if st.session_state.get("authenticated"):
        return True

    st.title("🔐 Supabase 연동 메모장 시스템")

    if not db_url:
        st.warning("Supabase `DATABASE_URL`이 설정되지 않았습니다. `.streamlit/secrets.toml`에 넣거나 아래에 임시 입력해 주세요.")
        temp_url = st.text_input("Supabase PostgreSQL 연결 문자열", type="password", placeholder="postgresql://postgres....")
        if st.button("연결 URL 적용"):
            st.session_state["runtime_db_url"] = temp_url.strip()
            st.rerun()
        return False

    try:
        init_db(db_url)
    except Exception as exc:
        st.error(f"Supabase 연결 또는 테이블 초기화 실패: {exc}")
        return False

    login_tab, signup_tab = st.tabs(["🔑 로그인", "📝 회원가입"])

    with login_tab:
        with st.form("login_form"):
            username = st.text_input("아이디", placeholder="예: admin")
            password = st.text_input("비밀번호", type="password")
            submitted = st.form_submit_button("로그인", use_container_width=True)

        if submitted:
            user, err_msg = authenticate_user_db(db_url, username, password)
            if user:
                st.session_state["authenticated"] = True
                st.session_state["username"] = user["username"]
                st.session_state["user_name"] = user["name"]
                st.session_state["role"] = user["role"]
                st.rerun()
            else:
                st.error(err_msg)

    with signup_tab:
        st.caption("회원가입 신청 후 관리자 승인(`admin` 계정)이 완료되면 로그인할 수 있습니다.")
        with st.form("signup_form"):
            reg_username = st.text_input("아이디 (영문/숫자/_ 3~20자)")
            reg_display_name = st.text_input("닉네임 (표시 이름)")
            reg_password = st.text_input("비밀번호 (6자 이상)", type="password")
            reg_password_confirm = st.text_input("비밀번호 확인", type="password")
            reg_submitted = st.form_submit_button("회원가입 신청", type="primary", use_container_width=True)

        if reg_submitted:
            ok, msg = register_user_in_db(
                db_url=db_url,
                username=reg_username,
                password=reg_password,
                password_confirm=reg_password_confirm,
                display_name=reg_display_name,
                role="staff",
                is_approved=False,
            )
            if ok:
                st.success(msg)
            else:
                st.error(msg)

    return False


def main():
    st.set_page_config(page_title="Supabase 메모장 파서 · 수정/일괄삭제 · 개수 추리기", layout="wide")
    db_url = get_db_url()

    if not render_auth_screen(db_url):
        return

    init_db(db_url)

    with st.sidebar:
        st.success(f"접속 중: **{st.session_state['user_name']}** ({st.session_state['role']})")
        if st.button("로그아웃", use_container_width=True):
            for key in ("authenticated", "username", "user_name", "role"):
                st.session_state.pop(key, None)
            st.rerun()

        if st.session_state.get("role") == "admin":
            st.divider()
            st.subheader("👥 회원 승인 및 계정 관리")
            all_db_users = list_users_in_db(db_url)
            pending_users = [u for u in all_db_users if not u.get("is_approved", True)]
            if pending_users:
                st.warning(f"승인 대기 회원: {len(pending_users)}명")
                for pu in pending_users:
                    col_a, col_b, col_c = st.columns([2, 1, 1])
                    col_a.write(f"**{pu['display_name']}** (`{pu['username']}`)")
                    if col_b.button("승인", key=f"approve_{pu['id']}"):
                        set_user_approval_in_db(db_url, pu["id"], True)
                        st.rerun()
                    if col_c.button("거절", key=f"reject_{pu['id']}"):
                        delete_user_in_db(db_url, pu["id"])
                        st.rerun()
            else:
                st.caption("승인 대기 중인 회원이 없습니다.")

            with st.expander("전체 회원 목록 / 삭제"):
                for u in all_db_users:
                    status_label = "승인됨" if u.get("is_approved", True) else "대기중"
                    u_c1, u_c2 = st.columns([3, 1])
                    u_c1.write(f"{u['display_name']} (`{u['username']}`) · {u['role']} · {status_label}")
                    if u["username"] != "admin":
                        if u_c2.button("삭제", key=f"del_user_{u['id']}"):
                            delete_user_in_db(db_url, u["id"])
                            st.rerun()

            st.divider()
            st.subheader("👤 운영진 바로 생성 (즉시 승인)")
            with st.form("add_user_form"):
                new_user = st.text_input("새 아이디")
                new_pw = st.text_input("새 비밀번호(6자 이상)", type="password")
                new_pw2 = st.text_input("새 비밀번호 확인", type="password")
                new_name = st.text_input("표시 이름")
                new_role = st.selectbox("권한", ["staff", "admin"])
                add_btn = st.form_submit_button("계정 즉시 생성", use_container_width=True)
            if add_btn:
                ok, msg = register_user_in_db(
                    db_url,
                    new_user,
                    new_pw,
                    new_pw2,
                    new_name,
                    new_role,
                    is_approved=True,
                )
                (st.success if ok else st.error)(msg)
                if ok:
                    st.rerun()

            st.divider()
            st.subheader("🗑️ DB 전체 초기화")
            if st.button("저장된 메모 기록 전체 삭제", use_container_width=True):
                clear_all_logs_in_db(db_url)
                st.success("DB의 기록을 모두 삭제했습니다.")
                st.rerun()

    st.title("📋 메모장 파서 · Supabase 저장 · 수정/일괄삭제 · 개수 추리기")

    # 1. 분리된 메모장 입력 및 DB 저장
    with st.expander("✍️ 경고/강퇴 메모장 & 보룸 메모장 입력 및 Supabase 저장", expanded=False):
        col_s, col_v = st.columns(2)
        with col_s:
            sanction_text = st.text_area("경고/강퇴 메모장", value=SAMPLE_SANCTION_TEXT, height=220)
        with col_v:
            voiceroom_text = st.text_area("보룸 메모장", value=SAMPLE_VOICEROOM_TEXT, height=220)

        parsed_s, _, unparsed_s = parse_memo_text(sanction_text, default_section="sanction")
        _, parsed_v, unparsed_v = parse_memo_text(voiceroom_text, default_section="voiceroom")
        unparsed = unparsed_s + unparsed_v

        st.caption(
            f"미리보기 파싱 결과: 경고/강퇴 {len(parsed_s)}건 · 보룸 {len(parsed_v)}건 · 미분류 {len(unparsed)}건"
        )
        if st.button("파싱 결과를 Supabase DB에 저장", type="primary"):
            s_cnt, v_cnt = save_logs_to_db(db_url, parsed_s, parsed_v, st.session_state["username"])
            st.success(f"Supabase에 저장 완료: 경고/강퇴 {s_cnt}건, 보룸 {v_cnt}건")
            st.rerun()

    # 2. DB 데이터 조회 및 개수 추리기
    db_sanctions, db_voicerooms = load_logs_from_db(db_url)
    total_db_count = len(db_sanctions) + len(db_voicerooms)

    c1, c2, c3 = st.columns(3)
    c1.metric("DB 전체 기록 수", f"{total_db_count}건")
    c2.metric("DB 경고/강퇴 수", f"{len(db_sanctions)}건")
    c3.metric("DB 보룸 수", f"{len(db_voicerooms)}건")

    st.divider()
    st.subheader("🔎 조건별 개수 추리기 (DB 기준)")

    f1, f2, f3, f4 = st.columns(4)
    all_users = sorted({s["user"] for s in db_sanctions if s.get("user")} | {v["user"] for v in db_voicerooms if v.get("user")})
    all_rooms = sorted({s["room"] for s in db_sanctions if s.get("room")} | {v["room"] for v in db_voicerooms if v.get("room")})
    all_weeks = sorted({v["week_key"] for v in db_voicerooms if v.get("week_key")})

    selected_type = f1.selectbox("기록 구분", ["전체", "경고/강퇴", "보룸"])
    selected_user = f2.selectbox("사용자", ["전체"] + all_users)
    selected_room = f3.selectbox("방", ["전체"] + all_rooms)
    keyword = f4.text_input("사유/원문 검색어", placeholder="예: 내풀, 시비, 48:00:00")

    week_filter = "전체"
    if selected_type in ("전체", "보룸") and all_weeks:
        week_filter = st.selectbox("보룸 주차(수요일 22시 마감 기준)", ["전체"] + all_weeks)

    filtered_sanctions = [
        s
        for s in db_sanctions
        if selected_type in ("전체", "경고/강퇴")
        and (selected_user == "전체" or s.get("user") == selected_user)
        and (selected_room == "전체" or s.get("room") == selected_room)
        and (
            not keyword.strip()
            or keyword.strip().lower()
            in f"{s.get('user', '')} {s.get('room', '')} {s.get('reason', '')} {s.get('raw', '')}".lower()
        )
    ]

    filtered_voicerooms = [
        v
        for v in db_voicerooms
        if selected_type in ("전체", "보룸")
        and (selected_user == "전체" or v.get("user") == selected_user)
        and (selected_room == "전체" or v.get("room") == selected_room)
        and (week_filter == "전체" or v.get("week_key") == week_filter)
        and (
            not keyword.strip()
            or keyword.strip().lower()
            in f"{v.get('user', '')} {v.get('room', '')} {v.get('period', '')} {v.get('duration_str', '')} {v.get('raw', '')}".lower()
        )
    ]

    matched_total = len(filtered_sanctions) + len(filtered_voicerooms)
    st.info(
        f"**추려진 개수: 총 {matched_total}건** "
        f"(경고/강퇴 {len(filtered_sanctions)}건 · 보룸 {len(filtered_voicerooms)}건)"
    )

    user_summary_rows = build_user_counts(filtered_sanctions, filtered_voicerooms)

    tab1, tab2, tab3 = st.tabs(
        [
            f"사용자별 개수 ({len(user_summary_rows)}명)",
            f"경고/강퇴 조회·수정·일괄삭제 ({len(filtered_sanctions)}건)",
            f"보룸 조회·수정·일괄삭제 ({len(filtered_voicerooms)}건)",
        ]
    )

    with tab1:
        st.dataframe(user_summary_rows, use_container_width=True)
        if user_summary_rows:
            st.download_button(
                "사용자별 개수 CSV 다운로드",
                data=rows_to_csv_bytes(user_summary_rows),
                file_name="supabase_user_counts.csv",
                mime="text/csv",
            )

    # 3. 경고/강퇴 조회 · 일괄삭제 · 단건 수정/삭제
    with tab2:
        if filtered_sanctions:
            st.caption("왼쪽 '삭제' 체크박스를 선택한 뒤 아래 일괄 삭제 버튼을 누르세요.")
            s_editor_rows = build_selectable_rows(filtered_sanctions)
            s_disabled_cols = [k for k in s_editor_rows[0].keys() if k != "삭제"]
            edited_s_rows = st.data_editor(
                s_editor_rows,
                use_container_width=True,
                hide_index=True,
                disabled=s_disabled_cols,
                column_config={
                    "삭제": st.column_config.CheckboxColumn("삭제", default=False),
                },
                key="sanction_bulk_editor",
            )
            selected_s_ids = [int(r["id"]) for r in edited_s_rows if r.get("삭제")]

            b_col1, b_col2 = st.columns([1, 3])
            if b_col1.button(
                f"선택한 경고/강퇴 {len(selected_s_ids)}건 일괄 삭제",
                type="primary",
                disabled=len(selected_s_ids) == 0,
                use_container_width=True,
                key="bulk_del_sanctions_btn",
            ):
                deleted_cnt = delete_sanctions_bulk_in_db(db_url, selected_s_ids)
                st.success(f"경고/강퇴 기록 {deleted_cnt}건을 일괄 삭제했습니다.")
                st.rerun()

            b_col2.download_button(
                "경고/강퇴 CSV 다운로드",
                data=rows_to_csv_bytes(filtered_sanctions),
                file_name="supabase_sanctions.csv",
                mime="text/csv",
            )

            st.markdown("#### ✏️ 경고/강퇴 단건 수정 또는 삭제")
            s_by_id = {s["id"]: s for s in filtered_sanctions}
            target_s_id = st.selectbox(
                "수정/삭제할 경고·강퇴 기록 ID 선택",
                options=list(s_by_id.keys()),
                format_func=lambda rid: (
                    f"#{rid} | {s_by_id[rid]['user']} | {s_by_id[rid]['date']} | "
                    f"{s_by_id[rid]['room']} | {s_by_id[rid]['reason']}"
                ),
                key="select_sanction_id",
            )
            cur_s = s_by_id[target_s_id]

            with st.form("edit_sanction_form"):
                e1, e2, e3 = st.columns(3)
                u_category = e1.text_input("구분", value=cur_s.get("category", "경고/강퇴"))
                u_user = e2.text_input("사용자", value=cur_s.get("user", ""))
                u_room = e3.text_input("방", value=cur_s.get("room", ""))

                e4, e5, e6 = st.columns(3)
                u_date = e4.text_input("조치일", value=cur_s.get("date", ""))
                u_time = e5.text_input("조치시간", value=cur_s.get("time", ""))
                u_reason = e6.text_input("사유", value=cur_s.get("reason", ""))

                btn_col1, btn_col2 = st.columns(2)
                save_s_btn = btn_col1.form_submit_button("수정 저장", type="primary", use_container_width=True)
                del_s_btn = btn_col2.form_submit_button("기록 삭제", use_container_width=True)

            if save_s_btn:
                update_sanction_in_db(db_url, target_s_id, u_category, u_user, u_date, u_time, u_room, u_reason)
                st.success(f"경고/강퇴 #{target_s_id} 기록을 수정했습니다.")
                st.rerun()

            if del_s_btn:
                delete_sanction_in_db(db_url, target_s_id)
                st.success(f"경고/강퇴 #{target_s_id} 기록을 삭제했습니다.")
                st.rerun()
        else:
            st.write("조건에 맞는 경고/강퇴 기록이 없습니다.")

    # 4. 보룸 조회 · 일괄삭제 · 단건 수정/삭제
    with tab3:
        if filtered_voicerooms:
            st.caption("왼쪽 '삭제' 체크박스를 선택한 뒤 아래 일괄 삭제 버튼을 누르세요.")
            v_editor_rows = build_selectable_rows(filtered_voicerooms)
            v_disabled_cols = [k for k in v_editor_rows[0].keys() if k != "삭제"]
            edited_v_rows = st.data_editor(
                v_editor_rows,
                use_container_width=True,
                hide_index=True,
                disabled=v_disabled_cols,
                column_config={
                    "삭제": st.column_config.CheckboxColumn("삭제", default=False),
                },
                key="voiceroom_bulk_editor",
            )
            selected_v_ids = [int(r["id"]) for r in edited_v_rows if r.get("삭제")]

            vb_col1, vb_col2 = st.columns([1, 3])
            if vb_col1.button(
                f"선택한 보룸 {len(selected_v_ids)}건 일괄 삭제",
                type="primary",
                disabled=len(selected_v_ids) == 0,
                use_container_width=True,
                key="bulk_del_voicerooms_btn",
            ):
                deleted_cnt = delete_voicerooms_bulk_in_db(db_url, selected_v_ids)
                st.success(f"보룸 기록 {deleted_cnt}건을 일괄 삭제했습니다.")
                st.rerun()

            vb_col2.download_button(
                "보룸 CSV 다운로드",
                data=rows_to_csv_bytes(filtered_voicerooms),
                file_name="supabase_voiceroom.csv",
                mime="text/csv",
            )

            st.markdown("#### ✏️ 보룸 단건 수정 또는 삭제")
            v_by_id = {v["id"]: v for v in filtered_voicerooms}
            target_v_id = st.selectbox(
                "수정/삭제할 보룸 기록 ID 선택",
                options=list(v_by_id.keys()),
                format_func=lambda rid: (
                    f"#{rid} | {v_by_id[rid]['user']} | {v_by_id[rid]['room']} | "
                    f"{v_by_id[rid]['period']} | {v_by_id[rid]['duration_str']}"
                ),
                key="select_voiceroom_id",
            )
            cur_v = v_by_id[target_v_id]

            with st.form("edit_voiceroom_form"):
                v1, v2, v3 = st.columns(3)
                v_user = v1.text_input("사용자", value=cur_v.get("user", ""))
                v_room = v2.text_input("방", value=cur_v.get("room", ""))
                v_week = v3.text_input("주차", value=cur_v.get("week_key", "미분류"))

                v4, v5, v6 = st.columns(3)
                v_period = v4.text_input("기간", value=cur_v.get("period", ""))
                v_end = v5.text_input("종료시간", value=cur_v.get("end_time", ""))
                v_dur = v6.text_input("진행시간(HH:MM:SS)", value=cur_v.get("duration_str", ""))

                v_btn1, v_btn2 = st.columns(2)
                save_v_btn = v_btn1.form_submit_button("수정 저장", type="primary", use_container_width=True)
                del_v_btn = v_btn2.form_submit_button("기록 삭제", use_container_width=True)

            if save_v_btn:
                update_voiceroom_in_db(db_url, target_v_id, v_week, v_user, v_room, v_period, v_end, v_dur)
                st.success(f"보룸 #{target_v_id} 기록을 수정했습니다.")
                st.rerun()

            if del_v_btn:
                delete_voiceroom_in_db(db_url, target_v_id)
                st.success(f"보룸 #{target_v_id} 기록을 삭제했습니다.")
                st.rerun()
        else:
            st.write("조건에 맞는 보룸 기록이 없습니다.")

    export_payload = {
        "exported_by": st.session_state["username"],
        "matched_count": matched_total,
        "user_counts": user_summary_rows,
        "sanctions": [
            {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in r.items()}
            for r in filtered_sanctions
        ],
        "voicerooms": [
            {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in r.items()}
            for r in filtered_voicerooms
        ],
    }
    st.download_button(
        "필터 결과 JSON 다운로드",
        data=json.dumps(export_payload, ensure_ascii=False, indent=2).encode("utf-8"),
        file_name="supabase_filtered_result.json",
        mime="application/json",
    )


if __name__ == "__main__":
    main()
