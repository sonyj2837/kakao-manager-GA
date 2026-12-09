import csv
import hashlib
import hmac
import io
import json
import math
import os
import re
import secrets
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import psycopg2
from psycopg2.extras import RealDictCursor
import streamlit as st

try:
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    HAS_OPENPYXL = True
except ImportError:
    HAS_OPENPYXL = False

KST = timezone(timedelta(hours=9))


def now_kst() -> datetime:
    return datetime.now(KST)


def to_kst_str(val: Any) -> str:
    if isinstance(val, datetime):
        if val.tzinfo is None:
            dt = val.replace(tzinfo=timezone.utc).astimezone(KST)
        else:
            dt = val.astimezone(KST)
        return dt.strftime("%Y-%m-%d %H:%M:%S")
    return str(val) if val is not None else ""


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

DEFAULT_ROOMS = ["1번방", "2번방", "3번방", "4번방", "보룸", "전체방"]
SANCTION_REASON_OPTIONS = ["내풀", "도배", "시비", "욕설", "규칙위반", "강퇴", "직접입력"]
ROLE_LABELS = {
    "MP": "MP (총괄)",
    "MS": "MS (부총괄)",
    "staff": "일반 운영진",
}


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
        with conn.cursor() as cur:
            cur.execute("SET TIME ZONE 'Asia/Seoul';")
        yield conn
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def is_admin_role(role: str) -> bool:
    return role in ("MP", "MS", "admin")


def format_role_badge(role: str) -> str:
    if role == "admin":
        return "MP (기본관리자)"
    return ROLE_LABELS.get(role, role)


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
        week_key TEXT NOT NULL DEFAULT '미분류',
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

    ALTER TABLE sanction_logs
        ADD COLUMN IF NOT EXISTS week_key TEXT NOT NULL DEFAULT '미분류';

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

    CREATE TABLE IF NOT EXISTS app_settings (
        setting_key TEXT PRIMARY KEY,
        setting_value TEXT NOT NULL DEFAULT '',
        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    """
    with get_conn(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute(schema_sql)
            cur.execute("UPDATE app_users SET role = 'MP' WHERE role = 'admin'")
            cur.execute("SELECT id FROM app_users WHERE username = %s", ("admin",))
            if not cur.fetchone():
                cur.execute(
                    """
                    INSERT INTO app_users (username, password_hash, display_name, role, is_approved)
                    VALUES (%s, %s, %s, %s, TRUE)
                    """,
                    ("admin", hash_password("changeme123"), "총괄 관리자", "MP"),
                )
        conn.commit()


def get_setting(db_url: str, key: str, default: str = "") -> str:
    with get_conn(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT setting_value FROM app_settings WHERE setting_key = %s", (key,))
            row = cur.fetchone()
            return row["setting_value"] if row else default


def set_setting(db_url: str, key: str, value: str) -> None:
    with get_conn(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO app_settings (setting_key, setting_value, updated_at)
                VALUES (%s, %s, NOW())
                ON CONFLICT (setting_key)
                DO UPDATE SET setting_value = EXCLUDED.setting_value, updated_at = NOW()
                """,
                (key, value),
            )
        conn.commit()


def get_configured_rooms(db_url: str) -> List[str]:
    raw = get_setting(db_url, "room_list_json", "")
    if raw:
        try:
            loaded = json.loads(raw)
            if isinstance(loaded, list) and loaded:
                return [str(r).strip() for r in loaded if str(r).strip()]
        except Exception:
            pass
    return list(DEFAULT_ROOMS)


def save_configured_rooms(db_url: str, rooms: List[str]) -> None:
    cleaned: List[str] = []
    for r in rooms:
        item = r.strip()
        if item and item != "직접입력" and item not in cleaned:
            cleaned.append(item)
    if not cleaned:
        cleaned = list(DEFAULT_ROOMS)
    set_setting(db_url, "room_list_json", json.dumps(cleaned, ensure_ascii=False))


# ==========================================
# 2. 메모장 파싱 및 날짜/주차/시간 계산 (KST 기준)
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
    for fmt in ("%y.%m.%d", "%Y.%m.%d", "%y-%m-%d", "%Y-%m-%d"):
        try:
            return datetime.strptime(cleaned, fmt).replace(tzinfo=KST)
        except ValueError:
            continue
    return None


def parse_date_and_time(date_str: str, time_str: str = "") -> Optional[datetime]:
    dt = normalize_short_date(date_str)
    if not dt:
        return None
    t = time_str.strip()
    m = re.match(r"^(\d{1,2}):(\d{1,2})", t)
    if m:
        hour = min(int(m.group(1)), 23)
        minute = min(int(m.group(2)), 59)
        return dt.replace(hour=hour, minute=minute)
    return dt


def get_week_key_wed_deadline(dt: Optional[datetime]) -> str:
    if not dt:
        return "미분류"
    kst_dt = dt.astimezone(KST) if dt.tzinfo else dt.replace(tzinfo=KST)
    days_since_wed = (kst_dt.weekday() - 2) % 7
    wed_date = kst_dt - timedelta(days=days_since_wed)
    if kst_dt.weekday() == 2 and kst_dt.hour >= 22:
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
            date_str = parts[1]
            time_str = parts[2]
            dt = parse_date_and_time(date_str, time_str)
            return {
                "week_key": get_week_key_wed_deadline(dt),
                "category": "경고/강퇴",
                "user": parts[0].lstrip("@").strip(),
                "date": date_str,
                "time": time_str,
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
        dt = parse_date_and_time(date_str)
        return {
            "week_key": get_week_key_wed_deadline(dt),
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
        end_dt = parse_date_and_time(end_date_str, end_time) or parse_date_and_time(start_date_str, end_time)
        hours = parse_duration_to_hours(duration_str)
        return {
            "week_key": get_week_key_wed_deadline(end_dt),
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
        dt = parse_date_and_time(date_str, end_time)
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
# 3. 중복 검사 유틸리티
# ==========================================
def find_duplicate_sanctions(
    sanctions: List[Dict[str, Any]],
    mode: str = "strict",
) -> List[Dict[str, Any]]:
    groups: Dict[Tuple[str, ...], List[Dict[str, Any]]] = {}
    for rec in sanctions:
        u = (rec.get("user") or "").strip().lower()
        d = (rec.get("date") or "").strip()
        t = (rec.get("time") or "").strip()
        r = (rec.get("room") or "").strip()
        key = (u, d, t, r) if mode == "strict" else (u, d, r)
        groups.setdefault(key, []).append(rec)

    dup_rows: List[Dict[str, Any]] = []
    group_idx = 0
    for key, items in groups.items():
        if len(items) > 1:
            group_idx += 1
            ordered = sorted(items, key=lambda x: int(x["id"]))
            for idx, item in enumerate(ordered):
                copied = {k: to_kst_str(v) if isinstance(v, datetime) else v for k, v in item.items()}
                copied["중복그룹"] = f"그룹 #{group_idx} ({len(items)}건)"
                copied["상태"] = "원본(유지 권장)" if idx == 0 else "중복(삭제 대상)"
                copied["삭제"] = idx > 0
                dup_rows.append(copied)
    return dup_rows


def find_duplicate_voicerooms(
    voicerooms: List[Dict[str, Any]],
    mode: str = "strict",
) -> List[Dict[str, Any]]:
    groups: Dict[Tuple[str, ...], List[Dict[str, Any]]] = {}
    for rec in voicerooms:
        u = (rec.get("user") or "").strip().lower()
        r = (rec.get("room") or "").strip()
        p = (rec.get("period") or "").strip()
        et = (rec.get("end_time") or "").strip()
        dur = (rec.get("duration_str") or "").strip()
        key = (u, r, p, et, dur) if mode == "strict" else (u, r, p)
        groups.setdefault(key, []).append(rec)

    dup_rows: List[Dict[str, Any]] = []
    group_idx = 0
    for key, items in groups.items():
        if len(items) > 1:
            group_idx += 1
            ordered = sorted(items, key=lambda x: int(x["id"]))
            for idx, item in enumerate(ordered):
                copied = {k: to_kst_str(v) if isinstance(v, datetime) else v for k, v in item.items()}
                copied["중복그룹"] = f"그룹 #{group_idx} ({len(items)}건)"
                copied["상태"] = "원본(유지 권장)" if idx == 0 else "중복(삭제 대상)"
                copied["삭제"] = idx > 0
                dup_rows.append(copied)
    return dup_rows


# ==========================================
# 4. DB CRUD (회원가입/승인/임명, 수동마감, 기록 CRUD)
# ==========================================
def save_sanctions_to_db(db_url: str, sanctions: List[Dict[str, str]], created_by: str, override_week: str = "") -> int:
    inserted = 0
    with get_conn(db_url) as conn:
        with conn.cursor() as cur:
            for s in sanctions:
                wk = override_week.strip() or s.get("week_key") or get_week_key_wed_deadline(
                    parse_date_and_time(s.get("date", ""), s.get("time", ""))
                )
                cur.execute(
                    """
                    INSERT INTO sanction_logs
                        (week_key, category, user_name, action_date, action_time, room_name, reason, raw_text, created_by)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        wk,
                        s.get("category", "경고/강퇴"),
                        s["user"],
                        s.get("date", ""),
                        s.get("time", ""),
                        s.get("room", ""),
                        s.get("reason", ""),
                        s.get("raw", ""),
                        created_by,
                    ),
                )
                inserted += 1
        conn.commit()
    return inserted


def save_voicerooms_to_db(db_url: str, voicerooms: List[Dict[str, Any]], created_by: str, override_week: str = "") -> int:
    inserted = 0
    with get_conn(db_url) as conn:
        with conn.cursor() as cur:
            for v in voicerooms:
                wk = override_week.strip() or v.get("week_key", "미분류")
                cur.execute(
                    """
                    INSERT INTO voiceroom_logs
                        (week_key, user_name, room_name, period_text, end_time, duration_str, duration_hours, raw_text, created_by)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """,
                    (
                        wk,
                        v["user"],
                        v.get("room", ""),
                        v.get("period", ""),
                        v.get("end_time", ""),
                        v.get("duration_str", ""),
                        float(v.get("duration_hours", 0.0)),
                        v.get("raw", ""),
                        created_by,
                    ),
                )
                inserted += 1
        conn.commit()
    return inserted


def load_logs_from_db(db_url: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    with get_conn(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, week_key, category, user_name AS "user", action_date AS date,
                       action_time AS time, room_name AS room, reason, raw_text AS raw,
                       created_by, created_at
                FROM sanction_logs
                ORDER BY id DESC
                """
            )
            sanctions = []
            for r in cur.fetchall():
                item = dict(r)
                item["created_at"] = to_kst_str(item.get("created_at"))
                if not item.get("week_key") or item["week_key"] == "미분류":
                    dt = parse_date_and_time(item.get("date", ""), item.get("time", ""))
                    if dt:
                        item["week_key"] = get_week_key_wed_deadline(dt)
                sanctions.append(item)

            cur.execute(
                """
                SELECT id, week_key, user_name AS "user", room_name AS room,
                       period_text AS period, end_time, duration_str, duration_hours,
                       raw_text AS raw, created_by, created_at
                FROM voiceroom_logs
                ORDER BY id DESC
                """
            )
            voicerooms = []
            for r in cur.fetchall():
                item = dict(r)
                item["created_at"] = to_kst_str(item.get("created_at"))
                voicerooms.append(item)
    return sanctions, voicerooms


def update_sanction_in_db(
    db_url: str,
    record_id: int,
    week_key: str,
    category: str,
    user_name: str,
    action_date: str,
    action_time: str,
    room_name: str,
    reason: str,
) -> None:
    rebuilt_raw = f"{user_name}/{action_date}/{action_time}/{room_name}/{reason}".strip("/")
    resolved_wk = week_key.strip()
    if not resolved_wk or resolved_wk == "미분류":
        resolved_wk = get_week_key_wed_deadline(parse_date_and_time(action_date, action_time))
    with get_conn(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE sanction_logs
                SET week_key = %s,
                    category = %s,
                    user_name = %s,
                    action_date = %s,
                    action_time = %s,
                    room_name = %s,
                    reason = %s,
                    raw_text = %s
                WHERE id = %s
                """,
                (
                    resolved_wk,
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
        return True, f"계정 '{username}' ({format_role_badge(role)})이 생성되었습니다."
    return True, "회원가입 신청이 완료되었습니다. MP/MS 승인 후 로그인할 수 있습니다."


def list_users_in_db(db_url: str) -> List[Dict[str, Any]]:
    with get_conn(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, username, display_name, role, is_approved, created_at
                FROM app_users
                ORDER BY is_approved ASC,
                         CASE role WHEN 'MP' THEN 1 WHEN 'MS' THEN 2 ELSE 3 END ASC,
                         id ASC
                """
            )
            users = []
            for r in cur.fetchall():
                item = dict(r)
                item["created_at"] = to_kst_str(item.get("created_at"))
                users.append(item)
            return users


def set_user_approval_in_db(db_url: str, user_id: int, approve: bool) -> None:
    with get_conn(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE app_users SET is_approved = %s WHERE id = %s", (approve, user_id))
        conn.commit()


def set_user_role_in_db(db_url: str, user_id: int, new_role: str) -> None:
    with get_conn(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE app_users SET role = %s WHERE id = %s AND username != 'admin'", (new_role, user_id))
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
                return None, "관리자(MP/MS) 승인 대기 중인 계정입니다. 승인 후 로그인해 주세요."
            return (
                {
                    "username": row["username"],
                    "name": row["display_name"],
                    "role": row["role"],
                },
                "",
            )


# ==========================================
# 5. CSV / Excel(XLSX) 내보내기 유틸리티
# ==========================================
def rows_to_csv_bytes(rows: List[dict]) -> bytes:
    if not rows:
        return b""
    clean_rows = []
    for r in rows:
        clean_rows.append({k: to_kst_str(v) if isinstance(v, datetime) else v for k, v in r.items()})
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=list(clean_rows[0].keys()))
    writer.writeheader()
    writer.writerows(clean_rows)
    return buf.getvalue().encode("utf-8-sig")


def sheets_to_xlsx_bytes(sheets: Dict[str, List[dict]]) -> bytes:
    if not HAS_OPENPYXL:
        return b""
    wb = openpyxl.Workbook()
    default_ws = wb.active
    wb.remove(default_ws)

    header_fill = PatternFill(start_color="2B3A4A", end_color="2B3A4A", fill_type="solid")
    header_font = Font(bold=True, color="FFFFFF")
    zebra_fill = PatternFill(start_color="F4F6F9", end_color="F4F6F9", fill_type="solid")

    for sheet_name, rows in sheets.items():
        safe_title = re.sub(r"[\\/*?:\[\]]", "_", sheet_name)[:31] or "Sheet"
        ws = wb.create_sheet(title=safe_title)
        if not rows:
            ws.append(["데이터가 없습니다."])
            continue

        clean_rows = [{k: to_kst_str(v) if isinstance(v, datetime) else v for k, v in r.items()} for r in rows]
        headers = list(clean_rows[0].keys())
        ws.append(headers)

        for col_idx in range(1, len(headers) + 1):
            cell = ws.cell(row=1, column=col_idx)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center", vertical="center")

        for row_idx, r in enumerate(clean_rows, start=2):
            ws.append([r.get(h, "") for h in headers])
            if row_idx % 2 == 1:
                for col_idx in range(1, len(headers) + 1):
                    ws.cell(row=row_idx, column=col_idx).fill = zebra_fill

        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions

        for col_idx, h in enumerate(headers, start=1):
            max_len = len(str(h))
            for r in clean_rows[:200]:
                val_len = len(str(r.get(h, "")))
                if val_len > max_len:
                    max_len = val_len
            col_letter = openpyxl.utils.get_column_letter(col_idx)
            ws.column_dimensions[col_letter].width = min(max(max_len + 4, 12), 45)

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def build_selectable_rows(records: List[Dict[str, Any]], include_delete: bool = True) -> List[Dict[str, Any]]:
    rows = []
    for rec in records:
        copied = {k: to_kst_str(v) if isinstance(v, datetime) else v for k, v in rec.items()}
        if include_delete:
            copied["삭제"] = False
        rows.append(copied)
    return rows


# ==========================================
# 6. 통과 여부 및 가산/감점 계산 로직
# ==========================================
def evaluate_pass_status(
    sanctions: List[Dict[str, Any]],
    voicerooms: List[Dict[str, Any]],
    sanction_safe: int = 25,
    sanction_bonus_start: int = 35,
    sanction_bonus_step: int = 10,
    sanction_bonus_pts: int = 5,
    sanction_penalty_pts: int = -5,
    vr_safe: float = 40.0,
    vr_bonus_start: float = 50.0,
    vr_bonus_step: float = 10.0,
    vr_bonus_pts: int = 5,
    vr_penalty_pts: int = -5,
) -> List[Dict[str, Any]]:
    users_map: Dict[str, Dict[str, Any]] = {}

    def ensure(name: str) -> Dict[str, Any]:
        key = (name or "").strip() or "(이름없음)"
        if key not in users_map:
            users_map[key] = {
                "사용자": key,
                "경고/강퇴 수": 0,
                "보룸 시간(h)": 0.0,
            }
        return users_map[key]

    for s in sanctions:
        ensure(s.get("user", ""))["경고/강퇴 수"] += 1

    for v in voicerooms:
        row = ensure(v.get("user", ""))
        row["보룸 시간(h)"] = round(row["보룸 시간(h)"] + float(v.get("duration_hours", 0.0)), 2)

    results: List[Dict[str, Any]] = []
    for u, data in sorted(users_map.items(), key=lambda x: x[0]):
        s_cnt = data["경고/강퇴 수"]
        v_hrs = data["보룸 시간(h)"]

        if s_cnt >= sanction_safe:
            s_pass = "✅ 통과"
            if s_cnt >= sanction_bonus_start:
                s_score = (math.floor((s_cnt - sanction_bonus_start) / sanction_bonus_step) + 1) * sanction_bonus_pts
            else:
                s_score = 0
        else:
            s_pass = f"❌ 미달 (-{sanction_safe - s_cnt}명)"
            s_score = sanction_penalty_pts

        if v_hrs >= vr_safe:
            v_pass = "✅ 통과"
            if v_hrs >= vr_bonus_start:
                v_score = (math.floor((v_hrs - vr_bonus_start) / vr_bonus_step) + 1) * vr_bonus_pts
            else:
                v_score = 0
        else:
            v_pass = f"❌ 미달 (-{round(vr_safe - v_hrs, 2)}h)"
            v_score = vr_penalty_pts

        if s_cnt >= sanction_safe and v_hrs >= vr_safe:
            overall = "🏆 모두 통과"
        elif s_cnt >= sanction_safe or v_hrs >= vr_safe:
            overall = "⭕ 택1 통과"
        else:
            overall = "❌ 미통과"

        results.append(
            {
                "사용자": u,
                "종합 판정": overall,
                "경고/강퇴 수": s_cnt,
                "경고 통과 여부": s_pass,
                "경고 점수": s_score,
                "보룸 시간(h)": v_hrs,
                "보룸 통과 여부": v_pass,
                "보룸 점수": v_score,
                "총점 변화": s_score + v_score,
            }
        )

    return results


# ==========================================
# 7. 로그인 & 회원가입 화면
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
        st.caption("회원가입 신청 후 MP 또는 MS 승인 완료 시 로그인할 수 있습니다.")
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


# ==========================================
# 8. 관리자창 전용 렌더링 (방 설정 / 중복 여부 / 회원가입 승인 / 관리자 설정 / 통합 추출)
# ==========================================
def render_admin_panel(
    db_url: str,
    db_sanctions: List[Dict[str, Any]],
    db_voicerooms: List[Dict[str, Any]],
    configured_rooms: List[str],
) -> None:
    st.subheader("🛠️ 관리자 전용 센터 (MP / MS)")

    admin_sub1, admin_sub2, admin_sub3, admin_sub4, admin_sub5 = st.tabs(
        [
            "🏠 방 설정",
            "🔍 중복 여부 검사",
            "✅ 회원가입 승인",
            "👑 관리자 설정",
            "📊 스프레드시트 추출",
        ]
    )

    # ------------------------------------------
    # 8-1. 방 설정
    # ------------------------------------------
    with admin_sub1:
        st.markdown("#### 🏠 방 목록 설정")
        st.caption("여기서 추가·삭제·수정한 방 목록이 경고/보룸 입력 체크박스에 즉시 반영됩니다.")

        c_add1, c_add2 = st.columns([3, 1])
        new_room_name = c_add1.text_input("새 방 이름 입력", placeholder="예: 5번방, 이벤트방, 대기방", key="admin_new_room_input")
        if c_add2.button("방 추가", type="primary", use_container_width=True, key="admin_add_room_btn"):
            clean_new = new_room_name.strip()
            if not clean_new:
                st.warning("추가할 방 이름을 입력하세요.")
            elif clean_new in configured_rooms:
                st.warning(f"'{clean_new}'은(는) 이미 등록되어 있습니다.")
            else:
                updated_rooms = configured_rooms + [clean_new]
                save_configured_rooms(db_url, updated_rooms)
                st.success(f"'{clean_new}' 방을 추가했습니다.")
                st.rerun()

        st.markdown("**현재 등록된 방 목록 (삭제 체크 또는 이름 직접 수정 후 저장)**")
        room_editor_data = [{"순서": i + 1, "방 이름": r, "삭제": False} for i, r in enumerate(configured_rooms)]
        edited_rooms_df = st.data_editor(
            room_editor_data,
            use_container_width=True,
            hide_index=True,
            disabled=["순서"],
            column_config={
                "방 이름": st.column_config.TextColumn("방 이름", required=True),
                "삭제": st.column_config.CheckboxColumn("삭제", default=False),
            },
            key="admin_rooms_editor",
        )

        rb1, rb2 = st.columns(2)
        if rb1.button("방 설정 저장 (수정/삭제 반영)", type="primary", use_container_width=True, key="admin_save_rooms_btn"):
            kept_rooms = [
                str(row["방 이름"]).strip()
                for row in edited_rooms_df
                if not row.get("삭제") and str(row.get("방 이름", "")).strip()
            ]
            if not kept_rooms:
                st.error("최소 1개 이상의 방이 필요합니다.")
            else:
                save_configured_rooms(db_url, kept_rooms)
                st.success("방 설정이 저장되었습니다.")
                st.rerun()

        if rb2.button("기본 방 목록으로 초기화", use_container_width=True, key="admin_reset_rooms_btn"):
            save_configured_rooms(db_url, DEFAULT_ROOMS)
            st.success("기본 방 목록(1번방~4번방, 보룸, 전체방)으로 초기화했습니다.")
            st.rerun()

    # ------------------------------------------
    # 8-2. 중복 여부 검사
    # ------------------------------------------
    with admin_sub2:
        st.markdown("#### 🔍 중복 기록 탐지 및 일괄 정리")
        dup_target = st.radio(
            "검사 대상 선택",
            ["경고/강퇴 중복 검사", "보룸 중복 검사"],
            horizontal=True,
            key="admin_dup_target",
        )
        dup_strictness = st.radio(
            "중복 판정 기준",
            [
                "정밀 일치 (이름 + 날짜/기간 + 시간 + 방 모두 동일)",
                "유사 일치 (이름 + 날짜/기간 + 방 동일)",
            ],
            horizontal=True,
            key="admin_dup_mode",
        )
        mode_key = "strict" if dup_strictness.startswith("정밀") else "loose"

        if dup_target == "경고/강퇴 중복 검사":
            dup_s_rows = find_duplicate_sanctions(db_sanctions, mode=mode_key)
            if not dup_s_rows:
                st.success("✅ 현재 경고/강퇴 기록에서 중복된 항목이 발견되지 않았습니다.")
            else:
                dup_only_cnt = sum(1 for r in dup_s_rows if r.get("삭제"))
                st.warning(f"⚠️ 총 {len(dup_s_rows)}건의 의심 기록(중복분 {dup_only_cnt}건)이 발견되었습니다. 최초 1건(원본)을 제외한 중복분이 자동 체크되어 있습니다.")

                s_dup_disabled = [k for k in dup_s_rows[0].keys() if k != "삭제"]
                edited_dup_s = st.data_editor(
                    dup_s_rows,
                    use_container_width=True,
                    hide_index=True,
                    disabled=s_dup_disabled,
                    column_config={"삭제": st.column_config.CheckboxColumn("삭제", default=False)},
                    key="admin_dup_s_editor",
                )
                del_dup_s_ids = [int(r["id"]) for r in edited_dup_s if r.get("삭제")]
                if st.button(
                    f"선택한 중복 경고/강퇴 {len(del_dup_s_ids)}건 일괄 삭제",
                    type="primary",
                    disabled=len(del_dup_s_ids) == 0,
                    use_container_width=True,
                    key="admin_del_dup_s_btn",
                ):
                    deleted = delete_sanctions_bulk_in_db(db_url, del_dup_s_ids)
                    st.success(f"중복 경고/강퇴 {deleted}건을 정리했습니다.")
                    st.rerun()
        else:
            dup_v_rows = find_duplicate_voicerooms(db_voicerooms, mode=mode_key)
            if not dup_v_rows:
                st.success("✅ 현재 보룸 기록에서 중복된 항목이 발견되지 않았습니다.")
            else:
                dup_v_only_cnt = sum(1 for r in dup_v_rows if r.get("삭제"))
                st.warning(f"⚠️ 총 {len(dup_v_rows)}건의 의심 기록(중복분 {dup_v_only_cnt}건)이 발견되었습니다. 최초 1건(원본)을 제외한 중복분이 자동 체크되어 있습니다.")

                v_dup_disabled = [k for k in dup_v_rows[0].keys() if k != "삭제"]
                edited_dup_v = st.data_editor(
                    dup_v_rows,
                    use_container_width=True,
                    hide_index=True,
                    disabled=v_dup_disabled,
                    column_config={"삭제": st.column_config.CheckboxColumn("삭제", default=False)},
                    key="admin_dup_v_editor",
                )
                del_dup_v_ids = [int(r["id"]) for r in edited_dup_v if r.get("삭제")]
                if st.button(
                    f"선택한 중복 보룸 {len(del_dup_v_ids)}건 일괄 삭제",
                    type="primary",
                    disabled=len(del_dup_v_ids) == 0,
                    use_container_width=True,
                    key="admin_del_dup_v_btn",
                ):
                    deleted = delete_voicerooms_bulk_in_db(db_url, del_dup_v_ids)
                    st.success(f"중복 보룸 {deleted}건을 정리했습니다.")
                    st.rerun()

    # ------------------------------------------
    # 8-3. 회원가입 승인
    # ------------------------------------------
    with admin_sub3:
        st.markdown("#### ✅ 신규 회원가입 승인 대기 목록")
        all_users = list_users_in_db(db_url)
        pending_users = [u for u in all_users if not u.get("is_approved", True)]

        if not pending_users:
            st.info("현재 승인 대기 중인 회원가입 신청이 없습니다.")
        else:
            st.warning(f"승인 대기 인원: **{len(pending_users)}명**")
            for pu in pending_users:
                created_str = to_kst_str(pu.get("created_at"))
                with st.container(border=True):
                    p1, p2, p3, p4 = st.columns([3, 2, 1, 1])
                    p1.markdown(f"**{pu['display_name']}** (`{pu['username']}`)")
                    p2.caption(f"신청일시(KST): {created_str}")
                    if p3.button("승인", type="primary", use_container_width=True, key=f"tab_approve_{pu['id']}"):
                        set_user_approval_in_db(db_url, pu["id"], True)
                        st.success(f"'{pu['display_name']}' 계정을 승인했습니다.")
                        st.rerun()
                    if p4.button("거절(삭제)", use_container_width=True, key=f"tab_reject_{pu['id']}"):
                        delete_user_in_db(db_url, pu["id"])
                        st.warning(f"'{pu['display_name']}' 신청을 거절(삭제)했습니다.")
                        st.rerun()

        st.divider()
        st.markdown("#### 👤 운영진 계정 직접 생성 (즉시 승인)")
        with st.form("admin_direct_create_user_form", clear_on_submit=True):
            cu1, cu2 = st.columns(2)
            new_user = cu1.text_input("새 아이디 (영문/숫자/_ 3~20자)", placeholder="예: staff01")
            new_name = cu2.text_input("닉네임 (표시 이름)", placeholder="예: 홍길동")
            cu3, cu4, cu5 = st.columns(3)
            new_pw = cu3.text_input("비밀번호 (6자 이상)", type="password")
            new_pw2 = cu4.text_input("비밀번호 확인", type="password")
            new_role = cu5.selectbox("초기 직책", ["staff", "MS", "MP"], format_func=format_role_badge)
            add_btn = st.form_submit_button("계정 즉시 생성", type="primary", use_container_width=True)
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

    # ------------------------------------------
    # 8-4. 관리자 설정
    # ------------------------------------------
    with admin_sub4:
        st.markdown("#### 👑 MP / MS 임명 및 관리자 권한 설정")
        all_users = list_users_in_db(db_url)
        approved_users = [u for u in all_users if u.get("is_approved", True)]

        mp_cnt = sum(1 for u in approved_users if u["role"] in ("MP", "admin"))
        ms_cnt = sum(1 for u in approved_users if u["role"] == "MS")
        staff_cnt = sum(1 for u in approved_users if u["role"] == "staff")

        ac1, ac2, ac3 = st.columns(3)
        ac1.metric("MP (총괄)", f"{mp_cnt}명")
        ac2.metric("MS (부총괄)", f"{ms_cnt}명")
        ac3.metric("일반 운영진", f"{staff_cnt}명")

        appoint_targets = [u for u in approved_users if u["username"] != "admin"]
        if appoint_targets:
            with st.container(border=True):
                st.markdown("**직책 임명 / 권한 변경**")
                r1, r2, r3 = st.columns([2, 2, 1])
                target_u_id = r1.selectbox(
                    "대상 운영진 선택",
                    options=[u["id"] for u in appoint_targets],
                    format_func=lambda uid: next(
                        f"{u['display_name']} ({u['username']}) - 현재: {format_role_badge(u['role'])}"
                        for u in appoint_targets
                        if u["id"] == uid
                    ),
                    key="admin_tab_appoint_user",
                )
                target_role_choice = r2.selectbox(
                    "변경할 직책",
                    options=["MP", "MS", "staff"],
                    format_func=format_role_badge,
                    key="admin_tab_appoint_role",
                )
                r3.write("")
                r3.write("")
                if r3.button("직책 적용", type="primary", use_container_width=True, key="admin_tab_apply_role"):
                    set_user_role_in_db(db_url, target_u_id, target_role_choice)
                    st.success(f"{format_role_badge(target_role_choice)} 직책으로 변경되었습니다.")
                    st.rerun()

        st.markdown("**전체 승인 회원 및 관리자 목록**")
        for u in approved_users:
            with st.container(border=True):
                uc1, uc2, uc3 = st.columns([3, 2, 1])
                uc1.markdown(f"**{u['display_name']}** (`{u['username']}`)")
                uc2.write(f"직책: **{format_role_badge(u['role'])}**")
                if u["username"] == "admin":
                    uc3.caption("기본 최고관리자")
                else:
                    if uc3.button("계정 삭제", use_container_width=True, key=f"admin_tab_del_user_{u['id']}"):
                        delete_user_in_db(db_url, u["id"])
                        st.warning(f"'{u['display_name']}' 계정을 삭제했습니다.")
                        st.rerun()

    # ------------------------------------------
    # 8-5. 스프레드시트 통합 추출 (Excel XLSX / CSV)
    # ------------------------------------------
    with admin_sub5:
        st.markdown("#### 📊 전체 데이터 스프레드시트 추출 (Excel / CSV)")
        st.caption("모든 시트(통과 여부 집계 · 경고/강퇴 전체 · 보룸 전체 · 운영진 목록)를 하나의 엑셀(.xlsx) 통합 문서 또는 개별 CSV로 추출할 수 있습니다.")

        all_pass_rows = evaluate_pass_status(db_sanctions, db_voicerooms)
        ts_label = now_kst().strftime("%Y%m%d_%H%M")

        if HAS_OPENPYXL:
            full_xlsx = sheets_to_xlsx_bytes(
                {
                    "통과여부_전체누적": all_pass_rows,
                    "경고_강퇴_전체": db_sanctions,
                    "보룸_전체": db_voicerooms,
                    "운영진_회원목록": [
                        {
                            "id": u["id"],
                            "아이디": u["username"],
                            "닉네임": u["display_name"],
                            "직책": format_role_badge(u["role"]),
                            "승인여부": "승인됨" if u.get("is_approved", True) else "대기중",
                            "가입일시(KST)": u.get("created_at", ""),
                        }
                        for u in list_users_in_db(db_url)
                    ],
                }
            )
            st.download_button(
                "📥 전체 통합 엑셀(.xlsx) 다운로드 (4개 시트 포함)",
                data=full_xlsx,
                file_name=f"운영진_메모장_전체통합_{ts_label}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                type="primary",
                use_container_width=True,
                key="admin_export_full_xlsx",
            )
        else:
            st.info("엑셀(.xlsx) 내보내기를 사용하려면 `requirements.txt`에 `openpyxl`을 추가해 주세요.")

        st.markdown("**항목별 CSV 개별 다운로드 (구글 스프레드시트/엑셀 호환)**")
        ex1, ex2, ex3 = st.columns(3)
        ex1.download_button(
            "경고/강퇴 전체 CSV",
            data=rows_to_csv_bytes(db_sanctions),
            file_name=f"경고강퇴_전체_{ts_label}.csv",
            mime="text/csv",
            use_container_width=True,
        )
        ex2.download_button(
            "보룸 전체 CSV",
            data=rows_to_csv_bytes(db_voicerooms),
            file_name=f"보룸_전체_{ts_label}.csv",
            mime="text/csv",
            use_container_width=True,
        )
        ex3.download_button(
            "통과 여부 집계 CSV",
            data=rows_to_csv_bytes(all_pass_rows),
            file_name=f"통과여부_집계_{ts_label}.csv",
            mime="text/csv",
            use_container_width=True,
        )


# ==========================================
# 9. 메인 앱
# ==========================================
def main():
    st.set_page_config(page_title="운영진 메모장 관리 시스템", layout="wide")
    db_url = get_db_url()

    if not render_auth_screen(db_url):
        return

    init_db(db_url)

    current_role = st.session_state.get("role", "staff")
    has_admin_perm = is_admin_role(current_role)
    active_round_label = get_setting(db_url, "active_round_label", "").strip()
    is_closed_flag = get_setting(db_url, "is_submission_closed", "false") == "true"
    configured_rooms = get_configured_rooms(db_url)
    room_options_with_custom = configured_rooms + ["직접입력"]
    current_kst = now_kst()

    with st.sidebar:
        st.success(f"접속 중: **{st.session_state['user_name']}** ({format_role_badge(current_role)})")
        st.caption(f"🇰🇷 한국 표준시(KST): **{current_kst.strftime('%Y-%m-%d %H:%M')}**")
        if st.button("로그아웃", use_container_width=True):
            for key in ("authenticated", "username", "user_name", "role"):
                st.session_state.pop(key, None)
            st.rerun()

        st.divider()
        st.subheader("⏱️ 현재 마감 주차 상태")
        if active_round_label:
            st.info(f"적용 회차: **{active_round_label}**")
        else:
            st.caption("적용 회차: 자동(매주 수요일 22:00 KST)")

        if is_closed_flag:
            st.error("🔒 현재 기록 마감 상태입니다.")
        else:
            st.success("🟢 기록 접수 중")

        if has_admin_perm:
            all_db_users = list_users_in_db(db_url)
            pending_cnt = sum(1 for u in all_db_users if not u.get("is_approved", True))
            if pending_cnt > 0:
                st.warning(f"🔔 회원가입 승인 대기: **{pending_cnt}명** (관리자창 탭 확인)")

            st.divider()
            st.subheader("🔒 수동 마감 관리 (MP/MS)")
            new_round_input = st.text_input(
                "현재 회차 라벨 지정 (비우면 자동 날짜 계산)",
                value=active_round_label,
                placeholder="예: 12월 2주차 수동마감",
            )
            c_m1, c_m2 = st.columns(2)
            if c_m1.button("회차 적용", use_container_width=True):
                set_setting(db_url, "active_round_label", new_round_input.strip())
                st.success("회차 라벨을 반영했습니다.")
                st.rerun()

            if not is_closed_flag:
                if c_m2.button("지금 수동 마감", type="primary", use_container_width=True):
                    set_setting(db_url, "is_submission_closed", "true")
                    st.rerun()
            else:
                if c_m2.button("마감 해제(재오픈)", use_container_width=True):
                    set_setting(db_url, "is_submission_closed", "false")
                    st.rerun()

            if st.button("다음 주차로 새 회차 시작 (KST 기준)", use_container_width=True):
                next_label = f"수동마감_{now_kst().strftime('%y.%m.%d_%H:%M')}"
                set_setting(db_url, "active_round_label", next_label)
                set_setting(db_url, "is_submission_closed", "false")
                st.success(f"새 회차({next_label})가 시작되었습니다.")
                st.rerun()

            st.divider()
            st.subheader("🗑️ DB 전체 초기화")
            if st.button("저장된 메모 기록 전체 삭제", use_container_width=True):
                clear_all_logs_in_db(db_url)
                st.success("DB의 기록을 모두 삭제했습니다.")
                st.rerun()

    st.title("📋 운영진 메모장 관리 시스템")
    if is_closed_flag:
        st.warning("🔒 현재 MP/MS에 의해 **수동 마감** 처리된 상태입니다. 일반 운영진의 신규 기록 입력이 제한됩니다.")

    db_sanctions, db_voicerooms = load_logs_from_db(db_url)

    base_tab_names = [
        "경고 기록 입력",
        "경고 전체 기록",
        "보룸 기록 입력",
        "보룸 전체 기록",
        "통과 여부",
    ]
    if has_admin_perm:
        tabs = st.tabs(base_tab_names + ["🛠️ 관리자창"])
        tab_s_in, tab_s_all, tab_v_in, tab_v_all, tab_pass, tab_admin = tabs
    else:
        tabs = st.tabs(base_tab_names)
        tab_s_in, tab_s_all, tab_v_in, tab_v_all, tab_pass = tabs
        tab_admin = None

    # ==========================================
    # 탭 1: 경고 기록 입력
    # ==========================================
    with tab_s_in:
        st.subheader("✍️ 경고/강퇴 기록 입력")

        if is_closed_flag and not has_admin_perm:
            st.error("마감되어 새로운 기록을 입력할 수 없습니다. MP/MS에게 문의하세요.")
        else:
            s_mode = st.radio(
                "입력 방식 선택",
                ["항목별 체크박스 입력(단건)", "메모장 일괄 붙여넣기"],
                horizontal=True,
                key="s_input_mode",
            )

            if s_mode == "항목별 체크박스 입력(단건)":
                st.caption("방과 사유는 체크박스로 선택하고, 필요한 경우만 직접입력란을 사용하세요. (기본 시간: 한국 표준시 KST)")
                with st.form("manual_sanction_form", clear_on_submit=True):
                    ms1, ms2, ms3 = st.columns(3)
                    m_s_user = ms1.text_input("이름 입력", placeholder="예: 홍길동")
                    m_s_date = ms2.text_input("조치일 입력 (KST)", value=now_kst().strftime("%y.%m.%d"))
                    m_s_time = ms3.text_input("조치시간 입력 (KST)", value=now_kst().strftime("%H:%M"))

                    st.markdown("**방 선택 (체크박스)**")
                    room_cols = st.columns(min(len(room_options_with_custom), 7))
                    checked_rooms = []
                    for idx, r_opt in enumerate(room_options_with_custom):
                        if room_cols[idx % len(room_cols)].checkbox(r_opt, key=f"s_room_chk_{idx}_{r_opt}"):
                            checked_rooms.append(r_opt)
                    custom_s_room = st.text_input("방 직접입력 ('직접입력' 체크 시 작성)", placeholder="예: 5번방")

                    st.markdown("**사유 선택 (체크박스 - 복수 선택 가능)**")
                    reason_cols = st.columns(len(SANCTION_REASON_OPTIONS))
                    checked_reasons = []
                    for idx, rsn_opt in enumerate(SANCTION_REASON_OPTIONS):
                        if reason_cols[idx].checkbox(rsn_opt, key=f"s_rsn_chk_{rsn_opt}"):
                            checked_reasons.append(rsn_opt)
                    custom_s_reason = st.text_input("사유 직접입력 ('직접입력' 체크 시 작성)", placeholder="예: 타방 홍보")

                    m_s_submit = st.form_submit_button("경고/강퇴 단건 저장", type="primary", use_container_width=True)

                if m_s_submit:
                    if not m_s_user.strip():
                        st.error("이름을 입력해 주세요.")
                    else:
                        final_rooms = [r for r in checked_rooms if r != "직접입력"]
                        if "직접입력" in checked_rooms and custom_s_room.strip():
                            final_rooms.append(custom_s_room.strip())
                        room_str = ", ".join(final_rooms) if final_rooms else custom_s_room.strip()

                        final_reasons = [r for r in checked_reasons if r != "직접입력"]
                        if "직접입력" in checked_reasons and custom_s_reason.strip():
                            final_reasons.append(custom_s_reason.strip())
                        reason_str = ", ".join(final_reasons) if final_reasons else custom_s_reason.strip()

                        dt = parse_date_and_time(m_s_date, m_s_time)
                        wk = active_round_label or get_week_key_wed_deadline(dt)
                        raw_line = "/".join(
                            [x.strip() for x in (m_s_user, m_s_date, m_s_time, room_str, reason_str) if x.strip()]
                        )
                        single_s = [
                            {
                                "week_key": wk,
                                "category": "경고/강퇴",
                                "user": m_s_user.strip(),
                                "date": m_s_date.strip(),
                                "time": m_s_time.strip(),
                                "room": room_str,
                                "reason": reason_str,
                                "raw": raw_line,
                            }
                        ]
                        save_sanctions_to_db(db_url, single_s, st.session_state["username"], override_week=active_round_label)
                        st.success(f"'{m_s_user.strip()}' 경고/강퇴 기록 1건을 저장했습니다.")
                        st.rerun()
            else:
                st.caption("형식: 이름/조치일/조치시간/방/사유 (여러 줄 또는 이어붙인 메모장 붙여넣기 지원)")
                sanction_text = st.text_area(
                    "경고/강퇴 메모장 내용 입력",
                    value=SAMPLE_SANCTION_TEXT,
                    height=240,
                    key="input_sanction_area",
                )
                parsed_s, _, unparsed_s = parse_memo_text(sanction_text, default_section="sanction")

                st.info(f"파싱 미리보기: **경고/강퇴 {len(parsed_s)}건** 인식됨 · 미분류 {len(unparsed_s)}줄")
                if parsed_s:
                    with st.expander("인식된 경고/강퇴 미리보기", expanded=True):
                        st.dataframe(parsed_s, use_container_width=True, hide_index=True)
                if unparsed_s:
                    with st.expander("미분류 줄 확인"):
                        st.write(unparsed_s)

                if st.button("경고/강퇴 기록 DB에 저장", type="primary", key="save_sanctions_btn"):
                    if not parsed_s:
                        st.warning("저장할 유효한 경고/강퇴 기록이 없습니다.")
                    else:
                        cnt = save_sanctions_to_db(
                            db_url, parsed_s, st.session_state["username"], override_week=active_round_label
                        )
                        st.success(f"Supabase에 경고/강퇴 {cnt}건을 저장했습니다.")
                        st.rerun()

    # ==========================================
    # 탭 2: 경고 전체 기록 (관리진 전용 삭제 권한)
    # ==========================================
    with tab_s_all:
        st.subheader(f"📁 경고/강퇴 전체 기록 ({len(db_sanctions)}건)")

        search_s_main = st.text_input(
            "🔍 경고/강퇴 통합 기록 검색 (이름, 방, 사유, 날짜, 작성자 등)",
            placeholder="검색어를 입력하세요...",
            key="search_s_main",
        )

        sf1, sf2, sf3 = st.columns(3)
        s_users = sorted({s["user"] for s in db_sanctions if s.get("user")})
        s_rooms = sorted({s["room"] for s in db_sanctions if s.get("room")})
        s_weeks = sorted({s.get("week_key", "미분류") for s in db_sanctions if s.get("week_key")})

        sel_s_week = sf1.selectbox("주차 필터", ["전체"] + s_weeks, key="filter_s_week")
        sel_s_user = sf2.selectbox("사용자 필터", ["전체"] + s_users, key="filter_s_user")
        sel_s_room = sf3.selectbox("방 필터", ["전체"] + s_rooms, key="filter_s_room")

        kw_s = search_s_main.strip().lower()
        filtered_s = [
            s
            for s in db_sanctions
            if (sel_s_week == "전체" or s.get("week_key") == sel_s_week)
            and (sel_s_user == "전체" or s.get("user") == sel_s_user)
            and (sel_s_room == "전체" or s.get("room") == sel_s_room)
            and (
                not kw_s
                or kw_s
                in f"{s.get('user', '')} {s.get('date', '')} {s.get('time', '')} {s.get('room', '')} {s.get('reason', '')} {s.get('raw', '')} {s.get('created_by', '')}".lower()
            )
        ]

        if filtered_s:
            ts_s = now_kst().strftime("%Y%m%d_%H%M")
            if has_admin_perm:
                st.caption(f"검색 결과: {len(filtered_s)}건 · 관리진(MP/MS) 권한으로 '삭제' 체크박스를 선택해 일괄 삭제할 수 있습니다.")
                s_editor_rows = build_selectable_rows(filtered_s, include_delete=True)
                s_disabled_cols = [k for k in s_editor_rows[0].keys() if k != "삭제"]
                edited_s_rows = st.data_editor(
                    s_editor_rows,
                    use_container_width=True,
                    hide_index=True,
                    disabled=s_disabled_cols,
                    column_config={"삭제": st.column_config.CheckboxColumn("삭제", default=False)},
                    key="sanction_all_editor",
                )
                selected_s_ids = [int(r["id"]) for r in edited_s_rows if r.get("삭제")]

                sb1, sb2, sb3 = st.columns([1.2, 1.4, 1.4])
                if sb1.button(
                    f"선택한 {len(selected_s_ids)}건 일괄 삭제",
                    type="primary",
                    disabled=len(selected_s_ids) == 0,
                    use_container_width=True,
                    key="bulk_del_s_all",
                ):
                    deleted = delete_sanctions_bulk_in_db(db_url, selected_s_ids)
                    st.success(f"경고/강퇴 {deleted}건을 일괄 삭제했습니다.")
                    st.rerun()

                sb2.download_button(
                    "📥 CSV 스프레드시트 다운로드",
                    data=rows_to_csv_bytes(filtered_s),
                    file_name=f"경고강퇴_목록_{ts_s}.csv",
                    mime="text/csv",
                    use_container_width=True,
                )
                if HAS_OPENPYXL:
                    sb3.download_button(
                        "📥 Excel(.xlsx) 다운로드",
                        data=sheets_to_xlsx_bytes({"경고_강퇴_기록": filtered_s}),
                        file_name=f"경고강퇴_목록_{ts_s}.xlsx",
                        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        use_container_width=True,
                    )
            else:
                st.caption(f"검색 결과: {len(filtered_s)}건 · 기록 삭제는 관리진(MP/MS)만 가능합니다.")
                st.dataframe(build_selectable_rows(filtered_s, include_delete=False), use_container_width=True, hide_index=True)

                sb_u1, sb_u2 = st.columns(2)
                sb_u1.download_button(
                    "📥 CSV 스프레드시트 다운로드",
                    data=rows_to_csv_bytes(filtered_s),
                    file_name=f"경고강퇴_목록_{ts_s}.csv",
                    mime="text/csv",
                    use_container_width=True,
                )
                if HAS_OPENPYXL:
                    sb_u2.download_button(
                        "📥 Excel(.xlsx) 다운로드",
                        data=sheets_to_xlsx_bytes({"경고_강퇴_기록": filtered_s}),
                        file_name=f"경고강퇴_목록_{ts_s}.xlsx",
                        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        use_container_width=True,
                    )

            st.markdown("#### ✏️ 경고/강퇴 단건 수정" + (" 또는 삭제 (관리진 전용)" if has_admin_perm else ""))
            s_by_id = {s["id"]: s for s in filtered_s}
            target_s_id = st.selectbox(
                "수정할 기록 선택",
                options=list(s_by_id.keys()),
                format_func=lambda rid: (
                    f"#{rid} | [{s_by_id[rid].get('week_key', '미분류')}] {s_by_id[rid]['user']} | "
                    f"{s_by_id[rid]['date']} | {s_by_id[rid]['room']} | {s_by_id[rid]['reason']}"
                ),
                key="edit_s_select",
            )
            cur_s = s_by_id[target_s_id]

            with st.form("edit_s_form"):
                e1, e2, e3, e4 = st.columns(4)
                u_week = e1.text_input("주차", value=cur_s.get("week_key", "미분류"))
                u_cat = e2.text_input("구분", value=cur_s.get("category", "경고/강퇴"))
                u_user = e3.text_input("사용자", value=cur_s.get("user", ""))
                u_room = e4.text_input("방", value=cur_s.get("room", ""))

                e5, e6, e7 = st.columns(3)
                u_date = e5.text_input("조치일", value=cur_s.get("date", ""))
                u_time = e6.text_input("조치시간", value=cur_s.get("time", ""))
                u_reason = e7.text_input("사유", value=cur_s.get("reason", ""))

                if has_admin_perm:
                    bc1, bc2 = st.columns(2)
                    save_s = bc1.form_submit_button("수정 저장", type="primary", use_container_width=True)
                    del_s = bc2.form_submit_button("기록 삭제 (관리진)", use_container_width=True)
                else:
                    save_s = st.form_submit_button("수정 저장", type="primary", use_container_width=True)
                    del_s = False

            if save_s:
                update_sanction_in_db(db_url, target_s_id, u_week, u_cat, u_user, u_date, u_time, u_room, u_reason)
                st.success(f"경고/강퇴 #{target_s_id} 수정 완료")
                st.rerun()
            if del_s and has_admin_perm:
                delete_sanction_in_db(db_url, target_s_id)
                st.success(f"경고/강퇴 #{target_s_id} 삭제 완료")
                st.rerun()
        else:
            st.info("표시할 경고/강퇴 기록이 없습니다.")

    # ==========================================
    # 탭 3: 보룸 기록 입력
    # ==========================================
    with tab_v_in:
        st.subheader("✍️ 보룸 기록 입력")

        if is_closed_flag and not has_admin_perm:
            st.error("마감되어 새로운 기록을 입력할 수 없습니다. MP/MS에게 문의하세요.")
        else:
            v_mode = st.radio(
                "입력 방식 선택",
                ["항목별 체크박스 입력(단건)", "메모장 일괄 붙여넣기"],
                horizontal=True,
                key="v_input_mode",
            )

            if v_mode == "항목별 체크박스 입력(단건)":
                st.caption("방을 체크박스로 선택하고 이름, 기간, 종료시간, 진행시간을 입력하세요. (기본 시간: 한국 표준시 KST)")
                with st.form("manual_voiceroom_form", clear_on_submit=True):
                    mv1, mv2, mv3 = st.columns(3)
                    m_v_user = mv1.text_input("이름 입력", placeholder="예: 홍길동")
                    m_v_period = mv2.text_input("기간(시작일~종료일) 입력", placeholder="예: 26.12.03~26.12.09")
                    m_v_end = mv3.text_input("종료시간 입력 (KST)", value=now_kst().strftime("%H:%M"))

                    st.markdown("**방 선택 (체크박스)**")
                    v_room_cols = st.columns(min(len(room_options_with_custom), 7))
                    v_checked_rooms = []
                    for idx, r_opt in enumerate(room_options_with_custom):
                        if v_room_cols[idx % len(v_room_cols)].checkbox(r_opt, key=f"v_room_chk_{idx}_{r_opt}"):
                            v_checked_rooms.append(r_opt)
                    custom_v_room = st.text_input("방 직접입력 ('직접입력' 체크 시 작성)", placeholder="예: 보룸2")

                    m_v_dur = st.text_input("진행시간(HH:MM:SS) 입력", placeholder="예: 45:20:00")

                    m_v_submit = st.form_submit_button("보룸 단건 저장", type="primary", use_container_width=True)

                if m_v_submit:
                    if not m_v_user.strip():
                        st.error("이름을 입력해 주세요.")
                    else:
                        final_v_rooms = [r for r in v_checked_rooms if r != "직접입력"]
                        if "직접입력" in v_checked_rooms and custom_v_room.strip():
                            final_v_rooms.append(custom_v_room.strip())
                        v_room_str = ", ".join(final_v_rooms) if final_v_rooms else (custom_v_room.strip() or "(미기재)")

                        end_date_str = m_v_period.split("~")[-1].strip() if "~" in m_v_period else m_v_period.strip()
                        start_date_str = m_v_period.split("~")[0].strip() if "~" in m_v_period else m_v_period.strip()
                        start_dt = normalize_short_date(start_date_str)
                        if re.fullmatch(r"\d{1,2}\.\d{1,2}", end_date_str) and start_dt:
                            end_date_str = f"{start_dt.strftime('%y')}.{end_date_str}"
                        end_dt = parse_date_and_time(end_date_str, m_v_end) or parse_date_and_time(start_date_str, m_v_end)
                        hours = parse_duration_to_hours(m_v_dur)
                        wk = active_round_label or get_week_key_wed_deadline(end_dt)
                        raw_line = "/".join(
                            [x.strip() for x in (m_v_user, v_room_str, m_v_period, m_v_end, m_v_dur) if x.strip()]
                        )
                        single_v = [
                            {
                                "week_key": wk,
                                "user": m_v_user.strip(),
                                "room": v_room_str,
                                "period": m_v_period.strip(),
                                "end_time": m_v_end.strip(),
                                "duration_str": m_v_dur.strip(),
                                "duration_hours": hours,
                                "raw": raw_line,
                            }
                        ]
                        save_voicerooms_to_db(db_url, single_v, st.session_state["username"], override_week=active_round_label)
                        st.success(f"'{m_v_user.strip()}' 보룸 기록 1건을 저장했습니다.")
                        st.rerun()
            else:
                st.caption("형식: 이름/방/시작일~종료일/종료시간/얼마나 했는가 (예: 홍길동/1번방/26.12.03~26.12.09/21:30/45:20:00)")
                voiceroom_text = st.text_area(
                    "보룸 메모장 내용 입력",
                    value=SAMPLE_VOICEROOM_TEXT,
                    height=240,
                    key="input_voiceroom_area",
                )
                _, parsed_v, unparsed_v = parse_memo_text(voiceroom_text, default_section="voiceroom")

                st.info(f"파싱 미리보기: **보룸 {len(parsed_v)}건** 인식됨 · 미분류 {len(unparsed_v)}줄")
                if parsed_v:
                    with st.expander("인식된 보룸 기록 미리보기", expanded=True):
                        st.dataframe(parsed_v, use_container_width=True, hide_index=True)
                if unparsed_v:
                    with st.expander("미분류 줄 확인"):
                        st.write(unparsed_v)

                if st.button("보룸 기록 DB에 저장", type="primary", key="save_voicerooms_btn"):
                    if not parsed_v:
                        st.warning("저장할 유효한 보룸 기록이 없습니다.")
                    else:
                        cnt = save_voicerooms_to_db(
                            db_url, parsed_v, st.session_state["username"], override_week=active_round_label
                        )
                        st.success(f"Supabase에 보룸 {cnt}건을 저장했습니다.")
                        st.rerun()

    # ==========================================
    # 탭 4: 보룸 전체 기록 (관리진 전용 삭제 권한)
    # ==========================================
    with tab_v_all:
        st.subheader(f"📁 보룸 전체 기록 ({len(db_voicerooms)}건)")

        search_v_main = st.text_input(
            "🔍 보룸 통합 기록 검색 (이름, 방, 기간, 진행시간, 작성자 등)",
            placeholder="검색어를 입력하세요...",
            key="search_v_main",
        )

        vf1, vf2, vf3 = st.columns(3)
        v_weeks = sorted({v.get("week_key", "미분류") for v in db_voicerooms if v.get("week_key")})
        v_users = sorted({v["user"] for v in db_voicerooms if v.get("user")})
        v_rooms = sorted({v["room"] for v in db_voicerooms if v.get("room")})

        sel_v_week = vf1.selectbox("주차 필터", ["전체"] + v_weeks, key="filter_v_week")
        sel_v_user = vf2.selectbox("사용자 필터", ["전체"] + v_users, key="filter_v_user")
        sel_v_room = vf3.selectbox("방 필터", ["전체"] + v_rooms, key="filter_v_room")

        kw_v = search_v_main.strip().lower()
        filtered_v = [
            v
            for v in db_voicerooms
            if (sel_v_week == "전체" or v.get("week_key") == sel_v_week)
            and (sel_v_user == "전체" or v.get("user") == sel_v_user)
            and (sel_v_room == "전체" or v.get("room") == sel_v_room)
            and (
                not kw_v
                or kw_v
                in f"{v.get('user', '')} {v.get('room', '')} {v.get('period', '')} {v.get('end_time', '')} {v.get('duration_str', '')} {v.get('raw', '')} {v.get('created_by', '')}".lower()
            )
        ]

        total_v_hours = round(sum(float(v.get("duration_hours", 0.0)) for v in filtered_v), 2)

        if filtered_v:
            ts_v = now_kst().strftime("%Y%m%d_%H%M")
            if has_admin_perm:
                st.caption(
                    f"검색 결과: {len(filtered_v)}건 (누적 {total_v_hours}시간) · 관리진(MP/MS) 권한으로 '삭제' 체크박스를 선택해 일괄 삭제할 수 있습니다."
                )
                v_editor_rows = build_selectable_rows(filtered_v, include_delete=True)
                v_disabled_cols = [k for k in v_editor_rows[0].keys() if k != "삭제"]
                edited_v_rows = st.data_editor(
                    v_editor_rows,
                    use_container_width=True,
                    hide_index=True,
                    disabled=v_disabled_cols,
                    column_config={"삭제": st.column_config.CheckboxColumn("삭제", default=False)},
                    key="voiceroom_all_editor",
                )
                selected_v_ids = [int(r["id"]) for r in edited_v_rows if r.get("삭제")]

                vb1, vb2, vb3 = st.columns([1.2, 1.4, 1.4])
                if vb1.button(
                    f"선택한 {len(selected_v_ids)}건 일괄 삭제",
                    type="primary",
                    disabled=len(selected_v_ids) == 0,
                    use_container_width=True,
                    key="bulk_del_v_all",
                ):
                    deleted = delete_voicerooms_bulk_in_db(db_url, selected_v_ids)
                    st.success(f"보룸 {deleted}건을 일괄 삭제했습니다.")
                    st.rerun()

                vb2.download_button(
                    "📥 CSV 스프레드시트 다운로드",
                    data=rows_to_csv_bytes(filtered_v),
                    file_name=f"보룸_목록_{ts_v}.csv",
                    mime="text/csv",
                    use_container_width=True,
                )
                if HAS_OPENPYXL:
                    vb3.download_button(
                        "📥 Excel(.xlsx) 다운로드",
                        data=sheets_to_xlsx_bytes({"보룸_기록": filtered_v}),
                        file_name=f"보룸_목록_{ts_v}.xlsx",
                        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        use_container_width=True,
                    )
            else:
                st.caption(f"검색 결과: {len(filtered_v)}건 (누적 {total_v_hours}시간) · 기록 삭제는 관리진(MP/MS)만 가능합니다.")
                st.dataframe(build_selectable_rows(filtered_v, include_delete=False), use_container_width=True, hide_index=True)

                vb_u1, vb_u2 = st.columns(2)
                vb_u1.download_button(
                    "📥 CSV 스프레드시트 다운로드",
                    data=rows_to_csv_bytes(filtered_v),
                    file_name=f"보룸_목록_{ts_v}.csv",
                    mime="text/csv",
                    use_container_width=True,
                )
                if HAS_OPENPYXL:
                    vb_u2.download_button(
                        "📥 Excel(.xlsx) 다운로드",
                        data=sheets_to_xlsx_bytes({"보룸_기록": filtered_v}),
                        file_name=f"보룸_목록_{ts_v}.xlsx",
                        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        use_container_width=True,
                    )

            st.markdown("#### ✏️ 보룸 단건 수정" + (" 또는 삭제 (관리진 전용)" if has_admin_perm else ""))
            v_by_id = {v["id"]: v for v in filtered_v}
            target_v_id = st.selectbox(
                "수정할 기록 선택",
                options=list(v_by_id.keys()),
                format_func=lambda rid: (
                    f"#{rid} | [{v_by_id[rid].get('week_key', '미분류')}] {v_by_id[rid]['user']} | "
                    f"{v_by_id[rid]['room']} | {v_by_id[rid]['period']} | {v_by_id[rid]['duration_str']}"
                ),
                key="edit_v_select",
            )
            cur_v = v_by_id[target_v_id]

            with st.form("edit_v_form"):
                v1, v2, v3 = st.columns(3)
                v_user = v1.text_input("사용자", value=cur_v.get("user", ""))
                v_room = v2.text_input("방", value=cur_v.get("room", ""))
                v_week = v3.text_input("주차", value=cur_v.get("week_key", "미분류"))

                v4, v5, v6 = st.columns(3)
                v_period = v4.text_input("기간", value=cur_v.get("period", ""))
                v_end = v5.text_input("종료시간", value=cur_v.get("end_time", ""))
                v_dur = v6.text_input("진행시간(HH:MM:SS)", value=cur_v.get("duration_str", ""))

                if has_admin_perm:
                    vbc1, vbc2 = st.columns(2)
                    save_v = vbc1.form_submit_button("수정 저장", type="primary", use_container_width=True)
                    del_v = vbc2.form_submit_button("기록 삭제 (관리진)", use_container_width=True)
                else:
                    save_v = st.form_submit_button("수정 저장", type="primary", use_container_width=True)
                    del_v = False

            if save_v:
                update_voiceroom_in_db(db_url, target_v_id, v_week, v_user, v_room, v_period, v_end, v_dur)
                st.success(f"보룸 #{target_v_id} 수정 완료")
                st.rerun()
            if del_v and has_admin_perm:
                delete_voiceroom_in_db(db_url, target_v_id)
                st.success(f"보룸 #{target_v_id} 삭제 완료")
                st.rerun()
        else:
            st.info("표시할 보룸 기록이 없습니다.")

    # ==========================================
    # 탭 5: 통과 여부 (CSV + Excel 내보내기)
    # ==========================================
    with tab_pass:
        st.subheader("✅ 주차별 세이프 기준 통과 여부 및 가산/감점 집계")

        all_weeks_combined = sorted(
            {s.get("week_key", "미분류") for s in db_sanctions if s.get("week_key")}
            | {v.get("week_key", "미분류") for v in db_voicerooms if v.get("week_key")},
            reverse=True,
        )

        p_col1, p_col2, p_col3 = st.columns([2, 1, 1])
        selected_pass_week = p_col1.selectbox(
            "집계 주차 선택 (매주 수요일 22:00 KST 마감 기준)",
            ["전체 누적"] + all_weeks_combined,
            key="pass_week_select",
        )
        s_safe_target = int(p_col2.number_input("경고/강퇴 세이프 기준(명)", min_value=1, value=25, step=1))
        v_safe_target = float(p_col3.number_input("보룸 세이프 기준(시간)", min_value=1.0, value=40.0, step=1.0))

        with st.expander("가산점 / 감점 세부 기준 설정"):
            c_a, c_b, c_c, c_d = st.columns(4)
            s_bonus_start = int(c_a.number_input("경고 가산점 시작(명)", min_value=1, value=35, step=1))
            s_bonus_step = int(c_b.number_input("경고 가산 단위(명당)", min_value=1, value=10, step=1))
            v_bonus_start = float(c_c.number_input("보룸 가산점 시작(시간)", min_value=1.0, value=50.0, step=1.0))
            v_bonus_step = float(c_d.number_input("보룸 가산 단위(시간당)", min_value=1.0, value=10.0, step=1.0))

        target_sanctions = [
            s for s in db_sanctions if selected_pass_week == "전체 누적" or s.get("week_key") == selected_pass_week
        ]
        target_voicerooms = [
            v for v in db_voicerooms if selected_pass_week == "전체 누적" or v.get("week_key") == selected_pass_week
        ]

        pass_rows = evaluate_pass_status(
            sanctions=target_sanctions,
            voicerooms=target_voicerooms,
            sanction_safe=s_safe_target,
            sanction_bonus_start=s_bonus_start,
            sanction_bonus_step=s_bonus_step,
            vr_safe=v_safe_target,
            vr_bonus_start=v_bonus_start,
            vr_bonus_step=v_bonus_step,
        )

        if pass_rows:
            both_pass_cnt = sum(1 for r in pass_rows if r["종합 판정"] == "🏆 모두 통과")
            one_pass_cnt = sum(1 for r in pass_rows if r["종합 판정"] == "⭕ 택1 통과")
            fail_cnt = sum(1 for r in pass_rows if r["종합 판정"] == "❌ 미통과")

            m1, m2, m3, m4 = st.columns(4)
            m1.metric("집계 대상 인원", f"{len(pass_rows)}명")
            m2.metric("🏆 모두 통과", f"{both_pass_cnt}명")
            m3.metric("⭕ 택1 통과", f"{one_pass_cnt}명")
            m4.metric("❌ 미통과", f"{fail_cnt}명")

            pf1, pf2 = st.columns([2, 1])
            status_filter = pf1.radio(
                "판정 결과 필터",
                ["전체", "🏆 모두 통과", "⭕ 택1 통과", "❌ 미통과"],
                horizontal=True,
                key="pass_status_radio",
            )
            pass_user_search = pf2.text_input("🔍 사용자 검색", placeholder="이름 입력...", key="pass_user_search")

            display_pass_rows = [
                r
                for r in pass_rows
                if (status_filter == "전체" or r["종합 판정"] == status_filter)
                and (not pass_user_search.strip() or pass_user_search.strip().lower() in r["사용자"].lower())
            ]

            st.dataframe(display_pass_rows, use_container_width=True, hide_index=True)

            dl1, dl2 = st.columns(2)
            dl1.download_button(
                "📥 통과 여부 CSV 스프레드시트 다운로드",
                data=rows_to_csv_bytes(display_pass_rows),
                file_name=f"통과여부_{selected_pass_week}.csv",
                mime="text/csv",
                use_container_width=True,
            )
            if HAS_OPENPYXL:
                dl2.download_button(
                    "📥 통과 여부 + 상세내역 Excel(.xlsx) 다운로드",
                    data=sheets_to_xlsx_bytes(
                        {
                            "통과여부_집계": display_pass_rows,
                            "해당주차_경고강퇴": target_sanctions,
                            "해당주차_보룸": target_voicerooms,
                        }
                    ),
                    file_name=f"통과여부_상세포함_{selected_pass_week}.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    use_container_width=True,
                )
        else:
            st.info("선택한 주차에 집계할 기록이 없습니다.")

    # ==========================================
    # 탭 6: 🛠️ 관리자창 (MP / MS 전용)
    # ==========================================
    if tab_admin is not None:
        with tab_admin:
            render_admin_panel(
                db_url=db_url,
                db_sanctions=db_sanctions,
                db_voicerooms=db_voicerooms,
                configured_rooms=configured_rooms,
            )


if __name__ == "__main__":
    main()
