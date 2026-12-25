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
APP_TITLE = "망고샤베트 관리앱"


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


DEFAULT_DEADLINE_CONFIG = {
    "weekday": 2,  # 0=월, 1=화, 2=수, 3=목, 4=금, 5=토, 6=일
    "hour": 22,
    "minute": 0,
}

WEEKDAY_LABELS = {
    0: "월요일",
    1: "화요일",
    2: "수요일",
    3: "목요일",
    4: "금요일",
    5: "토요일",
    6: "일요일",
}


def get_next_deadline_kst(
    ref_dt: Optional[datetime] = None,
    weekday: int = 2,
    hour: int = 22,
    minute: int = 0,
) -> datetime:
    """한국 서울(KST) 기준 매주 설정된 요일/시/분 마감 시각을 반환합니다."""
    cur = (ref_dt or now_kst()).astimezone(KST)
    w = max(0, min(6, int(weekday)))
    h = max(0, min(23, int(hour)))
    m = max(0, min(59, int(minute)))
    days_until = (w - cur.weekday()) % 7
    target = cur.replace(hour=h, minute=m, second=0, microsecond=0) + timedelta(days=days_until)
    if target <= cur:
        target += timedelta(days=7)
    return target


def get_next_wednesday_22_kst(ref_dt: Optional[datetime] = None) -> datetime:
    """기존 호환 래퍼: 기본 수요일 22:00 KST 마감 시각을 반환합니다."""
    return get_next_deadline_kst(ref_dt=ref_dt, weekday=2, hour=22, minute=0)


def format_countdown_kst(target_dt: datetime, ref_dt: Optional[datetime] = None) -> Dict[str, Any]:
    cur = (ref_dt or now_kst()).astimezone(KST)
    diff = target_dt.astimezone(KST) - cur
    total_seconds = max(0, int(diff.total_seconds()))
    days = total_seconds // 86400
    hours = (total_seconds % 86400) // 3600
    minutes = (total_seconds % 3600) // 60
    seconds = total_seconds % 60
    return {
        "expired": total_seconds <= 0,
        "total_seconds": total_seconds,
        "days": days,
        "hours": hours,
        "minutes": minutes,
        "seconds": seconds,
        "label": f"{days}일 {hours:02d}시간 {minutes:02d}분 {seconds:02d}초",
    }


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

DEFAULT_ROOMS = ["거래방 1호점 (1300)", "소통방 (800)", "거래방 2호점 (200)", "피모 1호점 (1000)", "피모 2호점 (800)"]
DEFAULT_VOICEROOM_ROOMS = ["소통방 보룸", "거래방 1호점 보룸", "거래방 2호점 보룸", "피모 보룸"]
SANCTION_REASON_OPTIONS = ["내풀", "도배", "시비", "욕설", "규칙위반", "강퇴", "관리자 재량", "직접입력"]

ROOM_REASON_TABLES: Dict[str, List[Tuple[str, str]]] = {
    "소통방": [
        ("0. 오픈프로필 미설정 (3분 임시강퇴)", "임시강퇴"),
        ("1. 공지사항 미숙지 책임", "본인책임"),
        ("2. 컴프야/야구/스포츠 외 잡담 금지", "경3"),
        ("3. 타인/타팀/타덱 비하 금지", "경고/강퇴"),
        ("3-1. FA/이적설 확정 발언 금지", "경고/조치"),
        ("4. 거래 관련 얘기(시측/사기 등) 타방 유도", "조치"),
        ("5. 무지성 비틱", "강퇴"),
        ("6. 분탕", "즉시강퇴"),
        ("7. 욕설/비방/도배/분쟁 유발", "경고/강퇴"),
        ("7-1. 장문도배/임티도배/단타도배", "경5/영구강퇴"),
        ("7-2. 타 선수/팀/특정 인물 비하", "경고/강퇴"),
        ("7-3. 세이프봇 우회 욕설/불쾌 발언 (샤갈 등)", "제한"),
        ("7-4. 일베드립/섹드립/정치드립/패드립", "경3/경10/영구강퇴"),
        ("8. 타인 닉네임/프로필 사칭", "경고/강퇴"),
        ("9. 들낙 제한 (내풀 미요청)", "회당 경5"),
        ("10. 허위사실 유포/타회원 피해", "경고/강퇴"),
        ("11. 계정 구걸", "경7"),
        ("12. 방홍/틱라/클럽 등 홍보 금지", "영구강퇴"),
        ("13. 소리나는 이모티콘/비정상 멀티미디어", "경2/경5/영구강퇴"),
        ("14. 동일/흔한 닉네임 (.) 금지", "강퇴"),
        ("15. 비인가 투표/미니게임/폭죽 금지", "경5/경3"),
        ("16. 보이스룸 무단 개설/출입", "경3"),
        ("17. 무단 삭메 (가리기 미요청)", "경2"),
        ("18. 반모/음슴체/혼잣말 오해 유발", "경4"),
        ("19. 관리자 안내 정당한 사유 없이 불응", "이용제한"),
        ("20. 반복 규칙 위반", "무경고강퇴"),
        ("21. 운영 상황 규칙 추가/변경 미확인", "조치"),
        ("22. 변경 공지 미확인", "조치"),
        ("23. 관리자 안내 협조 불응", "조치"),
        ("24. 관리자 지도 불응", "조치"),
        ("25. 카카오 운영정책 위반", "조치"),
    ],
    "거래방1": [
        ("0. 오픈프로필 미설정 (3분 임시강퇴)", "임시강퇴"),
        ("1. 공지사항 미숙지 책임", "본인책임"),
        ("2. 사칭/중개사기 주의 미확인", "본인책임"),
        ("3. 중개인 신원 미확인", "본인책임"),
        ("4. 거래 이력/신뢰도 미확인", "본인책임"),
        ("5. 거래 내용 미확인 분쟁", "조치"),
        ("6. 사기 의심/피해 미신고", "조치"),
        ("7. 욕설/비방/도배/분쟁 유발", "경고/강퇴"),
        ("7-1. 장문도배/임티도배/단타도배", "경5/영구강퇴"),
        ("7-2. 타 선수/팀/특정 인물 비하", "경고/강퇴"),
        ("7-3. 세이프봇 우회 욕설/불쾌 발언 (샤갈 등)", "제한"),
        ("7-4. 일베드립/섹드립/정치드립/패드립", "경3/영구강퇴"),
        ("8. 타인 닉네임/프로필 사칭", "경고/강퇴"),
        ("9. 허위사실 유포/타회원 피해", "경고/강퇴"),
        ("10. 거래 과정 비매너", "제재"),
        ("10-1. 갠톡 폭언/가격올려치기/회수", "영구강퇴/제재"),
        ("11. 거래 무관 홍보/도배성 게시물", "영구강퇴"),
        ("12. 판매/구매 가격 미기재", "경2"),
        ("13. 사기 추적 명목 개인정보 불법 공유", "불법/제재"),
        ("14. 계정 구걸", "경7"),
        ("15. 거래글 쿨타임 3분 미준수", "경2"),
        ("16. 되팔이 규정 위반", "제재"),
        ("16-1. 이벤트/나눔 덱 되팔이", "영구강퇴"),
        ("17. 소리나는 이모티콘/비정상 멀티미디어", "경2/경5/영구강퇴"),
        ("18. 동일/흔한 닉네임 (.) 금지", "강퇴"),
        ("19. 비인가 투표/미니게임/폭죽 금지", "경5/경3"),
        ("20. 보이스룸 무단 개설/출입", "경3"),
        ("21. 무단 삭메 (가리기 미요청)", "경2"),
        ("22. 들낙 제한 (내풀 미요청)", "회당 경4"),
        ("23. 관리자 안내 불응", "이용제한"),
        ("24. 상호 반말 제한", "경4"),
        ("25. 운영 상황 규칙 추가/변경 미확인", "조치"),
        ("26. 변경 공지 미확인", "조치"),
        ("27. 관리자 안내 협조 불응", "조치"),
        ("28. 관리자 외 중개 행위", "영구강퇴"),
    ],
    "거래방2": [
        ("0. 오픈프로필 미설정 (3분 임시강퇴)", "임시강퇴"),
        ("1. 공지사항 미숙지 책임", "본인책임"),
        ("2. 사칭/중개사기 주의 미확인", "본인책임"),
        ("3. 중개인 신원 미확인", "본인책임"),
        ("4. 거래 이력/신뢰도 미확인", "본인책임"),
        ("5. 거래 내용 미확인 분쟁", "조치"),
        ("6. 사기 의심/피해 미신고", "조치"),
        ("7. 욕설/비방/도배/분쟁 유발", "경고/강퇴"),
        ("8. 타인 닉네임/프로필 사칭", "경고/강퇴"),
        ("9. 허위사실 유포/타회원 피해", "경고/강퇴"),
        ("10. 거래 과정 고의 피해/비매너", "제재"),
        ("11. 거래 무관 홍보/도배성 게시물", "제재"),
        ("12. 관리자 안내 불응", "이용제한"),
        ("13. 반복 규칙 위반", "무경고강퇴"),
        ("14. 운영 상황 규칙 추가/변경 미확인", "조치"),
        ("15. 변경 공지 미확인", "조치"),
        ("16. 관리자 안내 협조 불응", "조치"),
    ],
}

def get_reasons_for_selected_rooms(selected_rooms: List[str]) -> List[str]:
    joined = " ".join(selected_rooms)
    if "2호점" in joined:
        base = [label for label, _ in ROOM_REASON_TABLES["거래방2"]]
    elif "거래방" in joined or "1호점" in joined:
        base = [label for label, _ in ROOM_REASON_TABLES["거래방1"]]
    elif "소통방" in joined:
        base = [label for label, _ in ROOM_REASON_TABLES["소통방"]]
    else:
        base = list(SANCTION_REASON_OPTIONS)
    if "관리자 재량" not in base:
        base.append("관리자 재량")
    if "직접입력" not in base:
        base.append("직접입력")
    return base


def get_configured_voiceroom_rooms(db_url: str) -> List[str]:
    raw = get_setting(db_url, "voiceroom_room_list_json", "")
    if raw:
        try:
            loaded = json.loads(raw)
            if isinstance(loaded, list) and loaded:
                return [str(r).strip() for r in loaded if str(r).strip()]
        except Exception:
            pass
    return list(DEFAULT_VOICEROOM_ROOMS)


def save_configured_voiceroom_rooms(db_url: str, rooms: List[str]) -> None:
    cleaned: List[str] = []
    for r in rooms:
        item = r.strip()
        if item and item != "직접입력" and item not in cleaned:
            cleaned.append(item)
    if not cleaned:
        cleaned = list(DEFAULT_VOICEROOM_ROOMS)
    set_setting(db_url, "voiceroom_room_list_json", json.dumps(cleaned, ensure_ascii=False))
ROLE_LABELS = {
    "MP": "MP (총괄관리자)",
    "MS": "MS (부총괄관리자)",
    "staff": "일반 운영진",
}

DEFAULT_CUTLINE_CONFIG = {
    "sanction_safe": 25,
    "sanction_bonus_start": 35,
    "sanction_bonus_step": 10,
    "sanction_bonus_pts": 5,
    "sanction_penalty_pts": -5,
    "vr_safe": 40.0,
    "vr_bonus_start": 50.0,
    "vr_bonus_step": 10.0,
    "vr_bonus_pts": 5,
    "vr_penalty_pts": -5,
}


# ==========================================
# 1. 비밀번호 해시 & DB 연결 (psycopg2, KST)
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



@st.cache_resource
def _get_db_pool(db_url: str):
    try:
        from psycopg2.pool import ThreadedConnectionPool
        return ThreadedConnectionPool(minconn=1, maxconn=6, dsn=db_url)
    except Exception:
        return None


def _invalidate_read_caches() -> None:
    try:
        load_logs_cached.clear()
    except Exception:
        pass
    try:
        get_pending_user_count_cached.clear()
    except Exception:
        pass
    try:
        get_setting_cached.clear()
        get_configured_rooms_cached.clear()
        get_configured_voiceroom_rooms_cached.clear()
        get_deadline_config_cached.clear()
        get_cutline_config_cached.clear()
    except Exception:
        pass

@contextmanager
def get_conn(db_url: str):
    pool = _get_db_pool(db_url)
    conn = None
    from_pool = False
    if pool is not None:
        try:
            conn = pool.getconn()
            conn.cursor_factory = RealDictCursor
            from_pool = True
        except Exception:
            conn = None
    if conn is None:
        conn = psycopg2.connect(db_url, cursor_factory=RealDictCursor, connect_timeout=5, keepalives=1, keepalives_idle=30, keepalives_interval=10, keepalives_count=3)
    conn.autocommit = False
    try:
        with conn.cursor() as cur:
            cur.execute("SET TIME ZONE 'Asia/Seoul';")
        yield conn
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        if from_pool and pool is not None:
            try:
                pool.putconn(conn)
            except Exception:
                try:
                    conn.close()
                except Exception:
                    pass
        else:
            try:
                conn.close()
            except Exception:
                pass


def is_mp_role(role: str) -> bool:
    """임명 및 승인 권한이 있는 총괄관리자(MP) 여부"""
    return role in ("MP", "admin")


def is_admin_role(role: str) -> bool:
    """관리자(MP / MS) 여부"""
    return role in ("MP", "MS", "admin")


def format_role_badge(role: str) -> str:
    if role == "admin":
        return "MP (총괄관리자)"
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



    CREATE TABLE IF NOT EXISTS login_logs (
        id SERIAL PRIMARY KEY,
        username TEXT NOT NULL,
        display_name TEXT NOT NULL DEFAULT '',
        role TEXT NOT NULL DEFAULT '',
        event_type TEXT NOT NULL DEFAULT '로그인',
        detail TEXT NOT NULL DEFAULT '',
        logged_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    """
    with get_conn(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute(schema_sql)
            cur.execute("UPDATE app_users SET role = 'MP' WHERE role = 'admin'")
            admin_pw_hash = hash_password("1234")
            cur.execute("SELECT id FROM app_users WHERE username = %s", ("admin",))
            if not cur.fetchone():
                cur.execute(
                    """
                    INSERT INTO app_users (username, password_hash, display_name, role, is_approved)
                    VALUES (%s, %s, %s, %s, TRUE)
                    """,
                    ("admin", admin_pw_hash, "총괄관리자(MP)", "MP"),
                )
            else:
                cur.execute(
                    """
                    UPDATE app_users
                    SET role = 'MP', is_approved = TRUE
                    WHERE username = %s AND (role != 'MP' OR is_approved IS NOT TRUE)
                    """,
                    ("admin",),
                )
        conn.commit()
    _invalidate_read_caches()


def write_login_log(
    db_url: str,
    username: str,
    display_name: str = "",
    role: str = "",
    event_type: str = "로그인",
    detail: str = "",
) -> None:
    try:
        with get_conn(db_url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO login_logs (username, display_name, role, event_type, detail, logged_at)
                    VALUES (%s, %s, %s, %s, %s, NOW())
                    """,
                    (
                        (username or "").strip() or "(미입력)",
                        (display_name or "").strip(),
                        (role or "").strip(),
                        event_type,
                        detail,
                    ),
                )
            conn.commit()
    except Exception:
        pass


def delete_login_logs_bulk_in_db(db_url: str, record_ids: List[int]) -> int:
    if not record_ids:
        return 0
    with get_conn(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM login_logs WHERE id = ANY(%s)", (record_ids,))
            deleted = cur.rowcount
        conn.commit()
    return deleted


def delete_users_bulk_in_db(db_url: str, user_ids: List[int]) -> int:
    if not user_ids:
        return 0
    with get_conn(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM app_users WHERE id = ANY(%s) AND username != 'admin'", (user_ids,))
            deleted = cur.rowcount
        conn.commit()
    _invalidate_read_caches()
    return deleted


def list_login_logs_in_db(db_url: str, limit: int = 200) -> List[Dict[str, Any]]:
    with get_conn(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT id, username, display_name, role, event_type, detail, logged_at
                FROM login_logs
                ORDER BY id DESC
                LIMIT %s
                """,
                (limit,),
            )
            rows = []
            for r in cur.fetchall():
                item = dict(r)
                item["시각(KST)"] = to_kst_str(item.pop("logged_at"))
                item["직책"] = format_role_badge(item.get("role", "")) if item.get("role") else "-"
                rows.append(item)
            return rows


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
    _invalidate_read_caches()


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


def get_cutline_config(db_url: str) -> Dict[str, Any]:
    cfg = dict(DEFAULT_CUTLINE_CONFIG)
    raw = get_setting(db_url, "cutline_config_json", "")
    if raw:
        try:
            loaded = json.loads(raw)
            if isinstance(loaded, dict):
                cfg.update(loaded)
        except Exception:
            pass
    return cfg


def save_cutline_config(db_url: str, cfg: Dict[str, Any]) -> None:
    merged = dict(DEFAULT_CUTLINE_CONFIG)
    merged.update(cfg)
    set_setting(db_url, "cutline_config_json", json.dumps(merged, ensure_ascii=False))


def get_deadline_config(db_url: str) -> Dict[str, int]:
    cfg = dict(DEFAULT_DEADLINE_CONFIG)
    raw = get_setting(db_url, "deadline_config_json", "")
    if raw:
        try:
            loaded = json.loads(raw)
            if isinstance(loaded, dict):
                cfg["weekday"] = max(0, min(6, int(loaded.get("weekday", cfg["weekday"]))))
                cfg["hour"] = max(0, min(23, int(loaded.get("hour", cfg["hour"]))))
                cfg["minute"] = max(0, min(59, int(loaded.get("minute", cfg["minute"]))))
        except Exception:
            pass
    return cfg


def save_deadline_config(db_url: str, weekday: int, hour: int, minute: int) -> None:
    payload = {
        "weekday": max(0, min(6, int(weekday))),
        "hour": max(0, min(23, int(hour))),
        "minute": max(0, min(59, int(minute))),
    }
    set_setting(db_url, "deadline_config_json", json.dumps(payload, ensure_ascii=False))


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


def get_week_key_wed_deadline(
    dt: Optional[datetime],
    deadline_cfg: Optional[Dict[str, int]] = None,
) -> str:
    if not dt:
        return "미분류"
    dl = deadline_cfg or DEFAULT_DEADLINE_CONFIG
    target_wd = max(0, min(6, int(dl.get("weekday", 2))))
    target_hr = max(0, min(23, int(dl.get("hour", 22))))
    target_mn = max(0, min(59, int(dl.get("minute", 0))))

    kst_dt = dt.astimezone(KST) if dt.tzinfo else dt.replace(tzinfo=KST)
    days_since = (kst_dt.weekday() - target_wd) % 7
    cycle_date = kst_dt - timedelta(days=days_since)
    cur_hm = (kst_dt.hour, kst_dt.minute)
    if kst_dt.weekday() == target_wd and cur_hm >= (target_hr, target_mn):
        cycle_date += timedelta(days=7)
    week_start = cycle_date - timedelta(days=6)
    return f"{week_start.strftime('%y.%m.%d')}~{cycle_date.strftime('%y.%m.%d')}"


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
# 3. DB CRUD (회원가입/승인/임명, 로그인기록, 기록 CRUD)
# ==========================================

def resolve_current_author_nickname(db_url: str) -> str:
    username = (st.session_state.get("username") or "").strip()
    fallback = (st.session_state.get("user_name") or "").strip()
    if not db_url or not username:
        return fallback
    try:
        with get_conn(db_url) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT display_name FROM app_users WHERE username = %s", (username,))
                row = cur.fetchone()
                if row and (row.get("display_name") or "").strip():
                    nick = row["display_name"].strip()
                    st.session_state["user_name"] = nick
                    return nick
    except Exception:
        pass
    return fallback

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
    _invalidate_read_caches()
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
    _invalidate_read_caches()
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

            cur.execute("SELECT username, display_name FROM app_users")
            user_map = {}
            nick_to_user_map = {}
            for ur in cur.fetchall():
                uname = (ur.get("username") or "").strip()
                dname = (ur.get("display_name") or "").strip()
                if uname:
                    user_map[uname.lower()] = dname or uname
                if dname:
                    nick_to_user_map[dname.lower()] = dname

            def _normalize_author(raw_author: str) -> str:
                a = (raw_author or "").strip()
                if not a:
                    return ""
                low = a.lower()
                if low in user_map:
                    return user_map[low]
                if low in nick_to_user_map:
                    return nick_to_user_map[low]
                return a

            for item in sanctions:
                norm_a = _normalize_author(item.get("created_by", ""))
                if norm_a:
                    item["created_by"] = norm_a
            for item in voicerooms:
                norm_a = _normalize_author(item.get("created_by", ""))
                if norm_a:
                    item["created_by"] = norm_a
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
    _invalidate_read_caches()


def delete_sanction_in_db(db_url: str, record_id: int) -> None:
    with get_conn(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM sanction_logs WHERE id = %s", (record_id,))
        conn.commit()
    _invalidate_read_caches()


def delete_sanctions_bulk_in_db(db_url: str, record_ids: List[int]) -> int:
    if not record_ids:
        return 0
    with get_conn(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM sanction_logs WHERE id = ANY(%s)", (record_ids,))
            deleted = cur.rowcount
        conn.commit()
    _invalidate_read_caches()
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
    _invalidate_read_caches()


def delete_voiceroom_in_db(db_url: str, record_id: int) -> None:
    with get_conn(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM voiceroom_logs WHERE id = %s", (record_id,))
        conn.commit()
    _invalidate_read_caches()


def delete_voicerooms_bulk_in_db(db_url: str, record_ids: List[int]) -> int:
    if not record_ids:
        return 0
    with get_conn(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM voiceroom_logs WHERE id = ANY(%s)", (record_ids,))
            deleted = cur.rowcount
        conn.commit()
    _invalidate_read_caches()
    return deleted



def clear_all_logs_in_db(db_url: str) -> None:
    with get_conn(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute("TRUNCATE TABLE sanction_logs, voiceroom_logs RESTART IDENTITY;")
        conn.commit()
    _invalidate_read_caches()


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
    _invalidate_read_caches()

    if is_approved:
        return True, f"계정 '{username}' ({format_role_badge(role)})이 생성되었습니다."
    return True, "회원가입 신청이 완료되었습니다. 총괄관리자(MP) 승인 후 로그인할 수 있습니다."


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


def set_user_approval_in_db(db_url: str, user_id: int, approve: bool, appointed_role: Optional[str] = None) -> None:
    with get_conn(db_url) as conn:
        with conn.cursor() as cur:
            if appointed_role:
                cur.execute(
                    "UPDATE app_users SET is_approved = %s, role = %s WHERE id = %s AND username != 'admin'",
                    (approve, appointed_role, user_id),
                )
            else:
                cur.execute("UPDATE app_users SET is_approved = %s WHERE id = %s", (approve, user_id))
        conn.commit()
    _invalidate_read_caches()


def set_user_role_in_db(db_url: str, user_id: int, new_role: str) -> None:
    with get_conn(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE app_users SET role = %s WHERE id = %s AND username != 'admin'", (new_role, user_id))
        conn.commit()
    _invalidate_read_caches()


def delete_user_in_db(db_url: str, user_id: int) -> None:
    with get_conn(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM app_users WHERE id = %s AND username != 'admin'", (user_id,))
        conn.commit()
    _invalidate_read_caches()

def update_user_credentials_in_db(
    db_url: str,
    target_username: str,
    new_username: Optional[str] = None,
    new_password: Optional[str] = None,
    new_password_confirm: Optional[str] = None,
    current_password: Optional[str] = None,
    is_mp_override: bool = False,
) -> Tuple[bool, str, str]:
    """
    계정의 아이디/비밀번호를 변경합니다.
    반환값: (성공여부, 메시지, 최종_아이디)
    """
    clean_target = (target_username or "").strip()
    clean_new_user = (new_username or "").strip()
    if not clean_new_user:
        clean_new_user = clean_target

    if clean_new_user != clean_target:
        if clean_target == "admin":
            return False, "기본 최고관리자('admin') 계정의 아이디는 변경할 수 없습니다.", clean_target
        if not re.fullmatch(r"[A-Za-z0-9_.-]{3,20}", clean_new_user):
            return False, "새 아이디는 영문·숫자·밑줄(_) 조합 3~20자로 입력하세요.", clean_target

    changing_pw = bool(new_password)
    if changing_pw:
        if len(new_password) < 4:
            return False, "새 비밀번호는 4자 이상으로 설정하세요.", clean_target
        if new_password != new_password_confirm:
            return False, "새 비밀번호 확인이 일치하지 않습니다.", clean_target

    if clean_new_user == clean_target and not changing_pw:
        return False, "변경할 아이디 또는 새 비밀번호를 입력해 주세요.", clean_target

    with get_conn(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, username, password_hash, display_name, role FROM app_users WHERE username = %s",
                (clean_target,),
            )
            row = cur.fetchone()
            if not row:
                return False, "해당 계정을 찾을 수 없습니다.", clean_target

            if not is_mp_override:
                if not current_password or not verify_password(current_password, row["password_hash"]):
                    return False, "현재 비밀번호가 일치하지 않습니다.", clean_target

            if clean_new_user != clean_target:
                cur.execute(
                    "SELECT id FROM app_users WHERE username = %s AND id != %s",
                    (clean_new_user, row["id"]),
                )
                if cur.fetchone():
                    return False, f"'{clean_new_user}'은(는) 이미 사용 중인 아이디입니다.", clean_target

            if changing_pw and clean_new_user != clean_target:
                cur.execute(
                    "UPDATE app_users SET username = %s, password_hash = %s WHERE id = %s",
                    (clean_new_user, hash_password(new_password), row["id"]),
                )
            elif changing_pw:
                cur.execute(
                    "UPDATE app_users SET password_hash = %s WHERE id = %s",
                    (hash_password(new_password), row["id"]),
                )
            else:
                cur.execute(
                    "UPDATE app_users SET username = %s WHERE id = %s",
                    (clean_new_user, row["id"]),
                )
        conn.commit()

    _invalidate_read_caches()
    detail_parts = []
    if clean_new_user != clean_target:
        detail_parts.append(f"아이디: {clean_target} -> {clean_new_user}")
    if changing_pw:
        detail_parts.append("비밀번호 변경")
    write_login_log(
        db_url,
        clean_new_user,
        row.get("display_name", ""),
        row.get("role", ""),
        "계정정보 변경",
        f"{'총괄관리자 변경' if is_mp_override else '본인 변경'} ({', '.join(detail_parts)})",
    )
    return True, "계정 정보가 변경되었습니다.", clean_new_user



def authenticate_user_db(db_url: str, username: str, password: str) -> Tuple[Optional[Dict[str, Any]], str]:
    clean_u = username.strip()
    with get_conn(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT username, password_hash, display_name, role, is_approved
                FROM app_users
                WHERE username = %s
                """,
                (clean_u,),
            )
            row = cur.fetchone()
            if not row or not verify_password(password, row["password_hash"]):
                write_login_log(db_url, clean_u, "", "", "로그인 실패", "아이디 또는 비밀번호 불일치")
                return None, "아이디 또는 비밀번호가 올바르지 않습니다."
            if not row.get("is_approved", True):
                write_login_log(
                    db_url,
                    row["username"],
                    row["display_name"],
                    row["role"],
                    "로그인 차단",
                    "승인 대기 계정",
                )
                return None, "총괄관리자(MP) 승인 대기 중인 계정입니다. 승인 후 로그인해 주세요."

            write_login_log(
                db_url,
                row["username"],
                row["display_name"],
                row["role"],
                "로그인 성공",
                "KST 접속",
            )
            return (
                {
                    "username": row["username"],
                    "name": row["display_name"],
                    "role": row["role"],
                },
                "",
            )


# ==========================================
# 4. CSV / Excel(XLSX) 내보내기 유틸리티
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
# 5. 통과 여부 및 가산/감점 계산 로직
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
                "작성자": key,
                "경고/강퇴 수": 0,
                "보룸 시간(h)": 0.0,
            }
        return users_map[key]

    for s in sanctions:
        author = (s.get("created_by") or "").strip() or (s.get("user") or "").strip()
        ensure(author)["경고/강퇴 수"] += 1

    for v in voicerooms:
        author = (v.get("created_by") or "").strip() or (v.get("user") or "").strip()
        row = ensure(author)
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
                "작성자": u,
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
# 6. 로그인 & 회원가입 화면 (KST)
# ==========================================
def render_auth_screen(db_url: str) -> bool:
    if st.session_state.get("authenticated"):
        return True

    st.title(f"🥭 {APP_TITLE}")
    st.caption(f"🇰🇷 기준 시각: **{now_kst().strftime('%Y-%m-%d %H:%M:%S')} (한국 서울 KST)**")

    if not db_url:
        st.warning("Supabase `DATABASE_URL`이 설정되지 않았습니다. `.streamlit/secrets.toml`에 넣거나 아래에 임시 입력해 주세요.")
        temp_url = st.text_input("Supabase PostgreSQL 연결 문자열", type="password", placeholder="postgresql://postgres....")
        if st.button("연결 URL 적용"):
            st.session_state["runtime_db_url"] = temp_url.strip()
            st.rerun()
        return False

    try:
        ensure_db_initialized(db_url)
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
        st.caption("회원가입 신청 후 총괄관리자(MP) 승인 완료 시 로그인할 수 있습니다.")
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
# 7. 홈 화면 (마감일 카운트다운 KST)
# ==========================================
def render_home_view(
    db_url: str,
    db_sanctions: List[Dict[str, Any]],
    db_voicerooms: List[Dict[str, Any]],
    active_round_label: str,
    is_closed_flag: bool,
    has_admin_perm: bool,
    deadline_cfg: Optional[Dict[str, int]] = None,
) -> None:
    dl_cfg = deadline_cfg or DEFAULT_DEADLINE_CONFIG
    wd_label = WEEKDAY_LABELS.get(int(dl_cfg.get("weekday", 2)), "수요일")
    hr_val = int(dl_cfg.get("hour", 22))
    mn_val = int(dl_cfg.get("minute", 0))

    st.subheader("🏠 홈 · 요약 및 통과여부 (한국 서울 KST)")

    s1, s2, s3, s4 = st.columns(4)
    s1.metric("경고/강퇴 누적 건수", f"{len(db_sanctions)}건")
    total_vr_hrs = round(sum(float(v.get("duration_hours", 0.0)) for v in db_voicerooms), 2)
    s2.metric("보룸 누적 시간", f"{total_vr_hrs}h")
    s3.metric("적용 회차", active_round_label or f"자동({wd_label} {hr_val:02d}:{mn_val:02d} KST)")
    s4.metric("접수 상태", "🔒 마감됨" if is_closed_flag else "🟢 접수 중")

    st.divider()
    st.markdown("### 🏅 주차별 통과여부 집계")
    cfg = get_cutline_config_cached(db_url)
    all_weeks = sorted(
        {s.get("week_key", "미분류") for s in db_sanctions if s.get("week_key")}
        | {v.get("week_key", "미분류") for v in db_voicerooms if v.get("week_key")},
        reverse=True,
    )
    sel_pass_week = st.selectbox("집계 주차 선택", ["전체 누적"] + all_weeks, key="home_pass_week")
    t_sanctions = [s for s in db_sanctions if sel_pass_week == "전체 누적" or s.get("week_key") == sel_pass_week]
    t_voicerooms = [v for v in db_voicerooms if sel_pass_week == "전체 누적" or v.get("week_key") == sel_pass_week]

    pass_rows = evaluate_pass_status(
        sanctions=t_sanctions,
        voicerooms=t_voicerooms,
        sanction_safe=int(cfg["sanction_safe"]),
        sanction_bonus_start=int(cfg["sanction_bonus_start"]),
        sanction_bonus_step=int(cfg["sanction_bonus_step"]),
        sanction_bonus_pts=int(cfg["sanction_bonus_pts"]),
        sanction_penalty_pts=int(cfg["sanction_penalty_pts"]),
        vr_safe=float(cfg["vr_safe"]),
        vr_bonus_start=float(cfg["vr_bonus_start"]),
        vr_bonus_step=float(cfg["vr_bonus_step"]),
        vr_bonus_pts=int(cfg["vr_bonus_pts"]),
        vr_penalty_pts=int(cfg["vr_penalty_pts"]),
    )

    if pass_rows:
        st.dataframe(pass_rows, use_container_width=True, hide_index=True)
        ts = now_kst().strftime("%Y%m%d_%H%M")
        pc1, pc2 = st.columns(2)
        pc1.download_button(
            "📥 통과여부 CSV 다운로드",
            data=rows_to_csv_bytes(pass_rows),
            file_name=f"망고샤베트_통과여부_{sel_pass_week}_{ts}.csv",
            mime="text/csv",
            use_container_width=True,
            key="home_dl_pass_csv",
        )
        if HAS_OPENPYXL:
            pc2.download_button(
                "📥 통과여부 Excel(.xlsx) 다운로드",
                data=sheets_to_xlsx_bytes({"통과여부": pass_rows}),
                file_name=f"망고샤베트_통과여부_{sel_pass_week}_{ts}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                use_container_width=True,
                key="home_dl_pass_xlsx",
            )
    else:
        st.info("집계할 기록이 없습니다.")

    st.divider()
    st.markdown("### 🗂️ 최근 기록 요약 (작성자 기준)")
    ht1, ht2 = st.tabs(["경고/강퇴 기록", "보룸 기록"])
    with ht1:
        if t_sanctions:
            home_s_rows = [
                {
                    "주차": s.get("week_key", "미분류"),
                    "작성자": s.get("created_by", ""),
                    "대상자": s.get("user", ""),
                    "조치일": s.get("date", ""),
                    "조치시간": s.get("time", ""),
                    "방": s.get("room", ""),
                    "사유": s.get("reason", ""),
                }
                for s in t_sanctions[:50]
            ]
            st.dataframe(home_s_rows, use_container_width=True, hide_index=True)
        else:
            st.info("표시할 경고/강퇴 기록이 없습니다.")
    with ht2:
        if t_voicerooms:
            home_v_rows = [
                {
                    "주차": v.get("week_key", "미분류"),
                    "작성자": v.get("created_by", ""),
                    "대상자": v.get("user", ""),
                    "방": v.get("room", ""),
                    "기간": v.get("period", ""),
                    "진행시간": v.get("duration_str", ""),
                    "시간(h)": v.get("duration_hours", 0.0),
                }
                for v in t_voicerooms[:50]
            ]
            st.dataframe(home_v_rows, use_container_width=True, hide_index=True)
        else:
            st.info("표시할 보룸 기록이 없습니다.")

    if has_admin_perm:
        st.caption("💡 방 목록 설정 및 커트라인/결산 마감 시간은 **좌측 메뉴 → 어드민**에서 관리할 수 있습니다.")


# ==========================================
# 8. 관리(경고/강퇴) / 보룸 화면: 추출 / 입력 / 기록
# ==========================================
def render_sanction_section(
    db_url: str,
    db_sanctions: List[Dict[str, Any]],
    room_options_with_custom: List[str],
    active_round_label: str,
    is_closed_flag: bool,
    has_admin_perm: bool,
) -> None:
    st.subheader("🚨 관리 (경고/강퇴)")
    sub_input, sub_records, sub_extract = st.tabs(["✍️ 입력", "📁 기록", "📤 추출"])

    with sub_extract:
        st.markdown("#### 📤 경고/강퇴 데이터 추출")
        s_weeks = sorted({s.get("week_key", "미분류") for s in db_sanctions if s.get("week_key")})
        sel_w = st.selectbox("추출 대상 주차", ["전체"] + s_weeks, key="extract_s_week")
        export_rows = [s for s in db_sanctions if sel_w == "전체" or s.get("week_key") == sel_w]
        st.info(f"추출 대상 건수: **{len(export_rows)}건** (KST 기준)")
        if export_rows:
            st.dataframe(build_selectable_rows(export_rows, include_delete=False), use_container_width=True, hide_index=True)
            ts = now_kst().strftime("%Y%m%d_%H%M")
            ec1, ec2 = st.columns(2)
            ec1.download_button(
                "📥 CSV 다운로드",
                data=rows_to_csv_bytes(export_rows),
                file_name=f"망고샤베트_경고강퇴_{sel_w}_{ts}.csv",
                mime="text/csv",
                use_container_width=True,
                key="dl_s_csv",
            )
            if HAS_OPENPYXL:
                ec2.download_button(
                    "📥 Excel(.xlsx) 다운로드",
                    data=sheets_to_xlsx_bytes({"경고_강퇴_추출": export_rows}),
                    file_name=f"망고샤베트_경고강퇴_{sel_w}_{ts}.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    use_container_width=True,
                    key="dl_s_xlsx",
                )
        else:
            st.info("추출할 경고/강퇴 기록이 없습니다.")

    with sub_input:
        st.markdown("#### ✍️ 경고/강퇴 기록 입력")
        if is_closed_flag and not has_admin_perm:
            st.error("마감되어 새로운 기록을 입력할 수 없습니다. 관리자에게 문의하세요.")
        else:
            s_mode = st.radio(
                "입력 방식 선택",
                ["항목별 체크박스 입력(단건)", "메모장 일괄 붙여넣기"],
                horizontal=True,
                key="s_input_mode",
            )

            if s_mode == "항목별 체크박스 입력(단건)":
                st.caption("방을 먼저 체크하면 해당 방 경고 기준표에 맞춰 사유가 자동 변경됩니다. (기본 시간: 한국 서울 KST)")
                st.markdown("**방 선택 (체크박스)**")
                room_cols = st.columns(min(len(room_options_with_custom), 7))
                checked_rooms = []
                for idx, r_opt in enumerate(room_options_with_custom):
                    if room_cols[idx % len(room_cols)].checkbox(r_opt, key=f"s_room_chk_{idx}_{r_opt}"):
                        checked_rooms.append(r_opt)

                dynamic_reasons = get_reasons_for_selected_rooms(checked_rooms)
                joined_chk = " ".join(checked_rooms)
                if "2호점" in joined_chk:
                    active_room_rule = "거래방 2호점"
                elif "거래방" in joined_chk or "1호점" in joined_chk:
                    active_room_rule = "거래방 1호점"
                elif "소통방" in joined_chk:
                    active_room_rule = "소통방"
                else:
                    active_room_rule = "기본"
                st.caption(f"적용 기준표: **{active_room_rule}** · 🚨 경고 10 → 영구추방")

                with st.form("manual_sanction_form", clear_on_submit=True):
                    ms1, ms2, ms3 = st.columns(3)
                    m_s_user = ms1.text_input("이름 입력", placeholder="예: 홍길동")
                    m_s_date = ms2.text_input("조치일 입력 (KST)", value=now_kst().strftime("%y.%m.%d"))
                    m_s_time = ms3.text_input("조치시간 입력 (KST)", value=now_kst().strftime("%H:%M"))

                    custom_s_room = st.text_input("방 직접입력 ('직접입력' 체크 시 작성)", placeholder="예: 5번방")

                    st.markdown("**사유 선택 (체크박스 - 복수 선택 가능)**")
                    checked_reasons = []
                    for idx, rsn_opt in enumerate(dynamic_reasons):
                        if st.checkbox(rsn_opt, key=f"s_rsn_chk_{active_room_rule}_{idx}_{rsn_opt}"):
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

                        rule_map = {lbl: lvl for lbl, lvl in ROOM_REASON_TABLES.get(
                            "거래방2" if active_room_rule == "거래방 2호점" else ("거래방1" if active_room_rule == "거래방 1호점" else "소통방"),
                            [],
                        )}
                        def _extract_warn_count(lvl_text: str) -> int:
                            nums = [int(n) for n in re.findall(r"경(\d+)", lvl_text or "")]
                            return max(nums) if nums else 0

                        final_reasons = []
                        total_warn_cnt = 0
                        for r in checked_reasons:
                            if r == "직접입력":
                                continue
                            lvl = rule_map.get(r, "")
                            total_warn_cnt += _extract_warn_count(lvl)
                            final_reasons.append(f"{r} ({lvl})" if lvl else r)
                        if "직접입력" in checked_reasons and custom_s_reason.strip():
                            final_reasons.append(custom_s_reason.strip())
                        reason_str = ", ".join(final_reasons) if final_reasons else custom_s_reason.strip()
                        if total_warn_cnt > 0:
                            reason_str = f"{reason_str} [경고 {total_warn_cnt}회]" if reason_str else f"[경고 {total_warn_cnt}회]"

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
                        save_sanctions_to_db(db_url, single_s, resolve_current_author_nickname(db_url), override_week=active_round_label)
                        st.success(f"'{m_s_user.strip()}' 경고/강퇴 기록 1건을 저장했습니다.")
                        st.rerun()
            else:
                st.caption("형식: 이름/조치일/조치시간/방/사유")
                sanction_text = st.text_area(
                    "경고/강퇴 메모장 내용 입력",
                    value="",
                    placeholder="이름/조치일/조치시간/방/사유",
                    height=220,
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
                            db_url, parsed_s, resolve_current_author_nickname(db_url), override_week=active_round_label
                        )
                        st.success(f"Supabase에 경고/강퇴 {cnt}건을 저장했습니다.")
                        st.rerun()

    with sub_records:
        st.markdown(f"#### 📁 경고/강퇴 기록 ({len(db_sanctions)}건)")
        search_s_main = st.text_input(
            "🔍 검색 (이름, 방, 사유, 날짜, 작성자 등)",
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

        cur_nickname = resolve_current_author_nickname(db_url)
        cur_username = (st.session_state.get("username") or "").strip()

        def _is_my_sanction(rec: Dict[str, Any]) -> bool:
            author = (rec.get("created_by") or "").strip()
            return bool(author) and author in (cur_nickname, cur_username)

        if filtered_s:
            editable_s = filtered_s if has_admin_perm else [s for s in filtered_s if _is_my_sanction(s)]
            if has_admin_perm:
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
                if st.button(
                    f"선택한 {len(selected_s_ids)}건 일괄 삭제",
                    type="primary",
                    disabled=len(selected_s_ids) == 0,
                    key="bulk_del_s_all",
                ):
                    deleted = delete_sanctions_bulk_in_db(db_url, selected_s_ids)
                    st.success(f"경고/강퇴 {deleted}건을 일괄 삭제했습니다.")
                    st.rerun()
            else:
                st.dataframe(build_selectable_rows(filtered_s, include_delete=False), use_container_width=True, hide_index=True)

            st.markdown("##### ✏️ 단건 수정 / 삭제 (작성자 본인" + (" 및 관리자" if has_admin_perm else "") + ")")
            if editable_s:
                s_by_id = {s["id"]: s for s in editable_s}
                target_s_id = st.selectbox(
                    "수정/삭제할 기록 선택",
                    options=list(s_by_id.keys()),
                    format_func=lambda rid: (
                        f"#{rid} | [{s_by_id[rid].get('week_key', '미분류')}] {s_by_id[rid]['user']} | "
                        f"{s_by_id[rid]['date']} | {s_by_id[rid]['room']} | {s_by_id[rid]['reason']} "
                        f"(작성자: {s_by_id[rid].get('created_by', '')})"
                    ),
                    key="edit_s_select",
                )
                cur_s = s_by_id[target_s_id]
                can_edit_this = has_admin_perm or _is_my_sanction(cur_s)

                with st.form("edit_s_form"):
                    e1, e2, e3, e4 = st.columns(4)
                    u_week = e1.text_input("주차", value=cur_s.get("week_key", "미분류"))
                    u_cat = e2.text_input("구분", value=cur_s.get("category", "경고/강퇴"))
                    u_user = e3.text_input("대상자", value=cur_s.get("user", ""))
                    u_room = e4.text_input("방", value=cur_s.get("room", ""))

                    e5, e6, e7 = st.columns(3)
                    u_date = e5.text_input("조치일", value=cur_s.get("date", ""))
                    u_time = e6.text_input("조치시간", value=cur_s.get("time", ""))
                    u_reason = e7.text_input("사유", value=cur_s.get("reason", ""))

                    bc1, bc2 = st.columns(2)
                    save_s = bc1.form_submit_button("수정 저장", type="primary", use_container_width=True, disabled=not can_edit_this)
                    del_s = bc2.form_submit_button("기록 삭제", use_container_width=True, disabled=not can_edit_this)

                if save_s and can_edit_this:
                    update_sanction_in_db(db_url, target_s_id, u_week, u_cat, u_user, u_date, u_time, u_room, u_reason)
                    st.success(f"경고/강퇴 #{target_s_id} 수정 완료")
                    st.rerun()
                if del_s and can_edit_this:
                    delete_sanction_in_db(db_url, target_s_id)
                    st.success(f"경고/강퇴 #{target_s_id} 삭제 완료")
                    st.rerun()
            else:
                st.info("본인이 작성한 경고/강퇴 기록만 수정하거나 삭제할 수 있습니다.")
        else:
            st.info("표시할 경고/강퇴 기록이 없습니다.")


def render_voiceroom_section(
    db_url: str,
    db_voicerooms: List[Dict[str, Any]],
    vr_room_options_with_custom: List[str],
    active_round_label: str,
    is_closed_flag: bool,
    has_admin_perm: bool,
) -> None:
    st.subheader("🎙️ 보룸")
    sub_input, sub_records, sub_extract = st.tabs(["✍️ 입력", "📁 기록", "📤 추출"])

    with sub_extract:
        st.markdown("#### 📤 보룸 데이터 추출")
        v_weeks = sorted({v.get("week_key", "미분류") for v in db_voicerooms if v.get("week_key")})
        sel_w = st.selectbox("추출 대상 주차", ["전체"] + v_weeks, key="extract_v_week")
        export_rows = [v for v in db_voicerooms if sel_w == "전체" or v.get("week_key") == sel_w]
        total_hrs = round(sum(float(v.get("duration_hours", 0.0)) for v in export_rows), 2)
        st.info(f"추출 대상 건수: **{len(export_rows)}건** · 누적 **{total_hrs}시간** (KST 기준)")
        if export_rows:
            st.dataframe(build_selectable_rows(export_rows, include_delete=False), use_container_width=True, hide_index=True)
            ts = now_kst().strftime("%Y%m%d_%H%M")
            ec1, ec2 = st.columns(2)
            ec1.download_button(
                "📥 CSV 다운로드",
                data=rows_to_csv_bytes(export_rows),
                file_name=f"망고샤베트_보룸_{sel_w}_{ts}.csv",
                mime="text/csv",
                use_container_width=True,
                key="dl_v_csv",
            )
            if HAS_OPENPYXL:
                ec2.download_button(
                    "📥 Excel(.xlsx) 다운로드",
                    data=sheets_to_xlsx_bytes({"보룸_추출": export_rows}),
                    file_name=f"망고샤베트_보룸_{sel_w}_{ts}.xlsx",
                    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    use_container_width=True,
                    key="dl_v_xlsx",
                )
        else:
            st.info("추출할 보룸 기록이 없습니다.")

    with sub_input:
        st.markdown("#### ✍️ 보룸 기록 입력")
        if is_closed_flag and not has_admin_perm:
            st.error("마감되어 새로운 기록을 입력할 수 없습니다. 관리자에게 문의하세요.")
        else:
            v_mode = st.radio(
                "입력 방식 선택",
                ["항목별 체크박스 입력(단건)", "메모장 일괄 붙여넣기"],
                horizontal=True,
                key="v_input_mode",
            )

            if v_mode == "항목별 체크박스 입력(단건)":
                st.caption("방을 체크박스로 선택하고 이름, 기간, 진행시간을 입력하세요.")
                with st.form("manual_voiceroom_form", clear_on_submit=True):
                    mv1, mv2 = st.columns(2)
                    m_v_user = mv1.text_input("이름 입력", placeholder="예: 홍길동")
                    m_v_period = mv2.text_input("기간(시작일~종료일) 입력", placeholder="예: 26.12.03~26.12.09")
                    m_v_end = ""

                    st.markdown("**방 선택 (체크박스)**")
                    v_room_cols = st.columns(min(len(vr_room_options_with_custom), 7))
                    v_checked_rooms = []
                    for idx, r_opt in enumerate(vr_room_options_with_custom):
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
                        save_voicerooms_to_db(db_url, single_v, resolve_current_author_nickname(db_url), override_week=active_round_label)
                        st.success(f"'{m_v_user.strip()}' 보룸 기록 1건을 저장했습니다.")
                        st.rerun()
            else:
                st.caption("형식: 이름/방/시작일~종료일/종료시간/얼마나 했는가")
                voiceroom_text = st.text_area(
                    "보룸 메모장 내용 입력",
                    value="",
                    placeholder="이름/방/시작일~종료일/종료시간/얼마나 했는가",
                    height=220,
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
                            db_url, parsed_v, resolve_current_author_nickname(db_url), override_week=active_round_label
                        )
                        st.success(f"Supabase에 보룸 {cnt}건을 저장했습니다.")
                        st.rerun()

    with sub_records:
        st.markdown(f"#### 📁 보룸 기록 ({len(db_voicerooms)}건)")
        search_v_main = st.text_input(
            "🔍 검색 (이름, 방, 기간, 진행시간, 작성자 등)",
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
            st.caption(f"검색 결과: {len(filtered_v)}건 (누적 {total_v_hours}시간)")
            if has_admin_perm:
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
                if st.button(
                    f"선택한 {len(selected_v_ids)}건 일괄 삭제",
                    type="primary",
                    disabled=len(selected_v_ids) == 0,
                    key="bulk_del_v_all",
                ):
                    deleted = delete_voicerooms_bulk_in_db(db_url, selected_v_ids)
                    st.success(f"보룸 {deleted}건을 일괄 삭제했습니다.")
                    st.rerun()
            else:
                st.dataframe(build_selectable_rows(filtered_v, include_delete=False), use_container_width=True, hide_index=True)

            st.markdown("##### ✏️ 단건 수정" + (" / 삭제 (관리자 전용)" if has_admin_perm else ""))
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

                v4, v5 = st.columns(2)
                v_period = v4.text_input("기간", value=cur_v.get("period", ""))
                v_dur = v5.text_input("진행시간(HH:MM:SS)", value=cur_v.get("duration_str", ""))
                v_end = cur_v.get("end_time", "")

                if has_admin_perm:
                    vbc1, vbc2 = st.columns(2)
                    save_v = vbc1.form_submit_button("수정 저장", type="primary", use_container_width=True)
                    del_v = vbc2.form_submit_button("기록 삭제 (관리자)", use_container_width=True)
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
# 9. 어드민 전용 화면: 관리자승인 / 로그인기록 / 방, 커트라인 설정 / 통과여부
# ==========================================
def render_admin_view(
    db_url: str,
    current_role: str,
    db_sanctions: List[Dict[str, Any]],
    db_voicerooms: List[Dict[str, Any]],
    configured_rooms: List[str],
    configured_vr_rooms: List[str],
) -> None:
    can_appoint_approve = is_mp_role(current_role)
    st.subheader("🛡️ 어드민 전용 센터 (관리자 전용)")
    st.caption(
        f"현재 직책: **{format_role_badge(current_role)}** · "
        + (
            "총괄관리자(MP) 권한으로 가입 승인 및 직책 임명이 가능합니다."
            if can_appoint_approve
            else "임명/승인은 총괄관리자(MP)만 실행할 수 있습니다."
        )
    )

    adm_approval, adm_login, adm_settings = st.tabs(
        [
            "✅ 관리자승인",
            "🕒 로그인기록",
            "🏠 방, 커트라인 설정",
        ]
    )

    with adm_approval:
        st.markdown("#### ✅ 가입 승인 및 직책 임명 (총괄관리자 MP 전용)")
        all_users = list_users_in_db(db_url)
        pending_users = [u for u in all_users if not u.get("is_approved", True)]
        approved_users = [u for u in all_users if u.get("is_approved", True)]

        if not can_appoint_approve:
            st.warning("가입 승인 및 직책 임명/변경은 **총괄관리자(MP)**만 수행할 수 있습니다.")

        if pending_users:
            st.warning(f"승인 대기 인원: **{len(pending_users)}명**")
            for pu in pending_users:
                with st.container(border=True):
                    p1, p2, p3, p4 = st.columns([2.5, 2, 1.5, 1])
                    p1.markdown(f"**{pu['display_name']}** (`{pu['username']}`)")
                    p2.caption(f"신청일시(KST): {pu.get('created_at', '')}")
                    assign_role = p3.selectbox(
                        "승인 시 부여 직책",
                        options=["staff", "MS", "MP"],
                        format_func=format_role_badge,
                        key=f"pending_role_{pu['id']}",
                        disabled=not can_appoint_approve,
                    )
                    b_col1, b_col2 = p4.columns(2)
                    if b_col1.button(
                        "승인",
                        type="primary",
                        use_container_width=True,
                        disabled=not can_appoint_approve,
                        key=f"approve_btn_{pu['id']}",
                    ):
                        set_user_approval_in_db(db_url, pu["id"], True, appointed_role=assign_role)
                        st.success(f"'{pu['display_name']}'님을 {format_role_badge(assign_role)}로 승인했습니다.")
                        st.rerun()
                    if b_col2.button(
                        "거절",
                        use_container_width=True,
                        disabled=not can_appoint_approve,
                        key=f"reject_btn_{pu['id']}",
                    ):
                        delete_user_in_db(db_url, pu["id"])
                        st.warning(f"'{pu['display_name']}'님의 가입 신청을 거절(삭제)했습니다.")
                        st.rerun()
        else:
            st.info("승인 대기 중인 회원가입 신청이 없습니다.")

        st.divider()
        st.markdown("#### 👑 기존 운영진 직책 임명 / 변경")
        appoint_targets = [u for u in approved_users if u["username"] != "admin"]
        if appoint_targets:
            with st.container(border=True):
                r1, r2, r3 = st.columns([2.5, 2, 1])
                target_u_id = r1.selectbox(
                    "대상 선택",
                    options=[u["id"] for u in appoint_targets],
                    format_func=lambda uid: next(
                        f"{u['display_name']} ({u['username']}) — 현재: {format_role_badge(u['role'])}"
                        for u in appoint_targets
                        if u["id"] == uid
                    ),
                    disabled=not can_appoint_approve,
                    key="appoint_target_select",
                )
                target_role = r2.selectbox(
                    "임명할 직책",
                    options=["MP", "MS", "staff"],
                    format_func=format_role_badge,
                    disabled=not can_appoint_approve,
                    key="appoint_role_select",
                )
                r3.write("")
                r3.write("")
                if r3.button(
                    "임명 적용",
                    type="primary",
                    use_container_width=True,
                    disabled=not can_appoint_approve,
                    key="appoint_apply_btn",
                ):
                    set_user_role_in_db(db_url, target_u_id, target_role)
                    st.success(f"직책이 {format_role_badge(target_role)}(으)로 변경되었습니다.")
                    st.rerun()


        st.divider()
        st.markdown("#### 🔐 회원 아이디 / 비밀번호 변경 (총괄관리자 MP 전용)")
        if all_users:
            with st.container(border=True):
                with st.form("mp_change_cred_form", clear_on_submit=True):
                    cred_target_user = st.selectbox(
                        "변경할 계정 선택",
                        options=[u["username"] for u in all_users],
                        format_func=lambda un: next(
                            f"{u['display_name']} ({u['username']}) — {format_role_badge(u['role'])}"
                            for u in all_users
                            if u["username"] == un
                        ),
                        disabled=not can_appoint_approve,
                        key="mp_cred_target_select",
                    )
                    cc1, cc2 = st.columns(2)
                    mp_new_username = cc1.text_input(
                        "새 아이디 (비워두면 유지, admin은 변경 불가)",
                        placeholder="예: new_id",
                        disabled=not can_appoint_approve,
                    )
                    mp_new_pw = cc2.text_input(
                        "새 비밀번호 (비워두면 유지, 4자 이상)",
                        type="password",
                        disabled=not can_appoint_approve,
                    )
                    mp_new_pw_cf = st.text_input(
                        "새 비밀번호 확인",
                        type="password",
                        disabled=not can_appoint_approve,
                    )
                    mp_cred_submit = st.form_submit_button(
                        "선택 계정 아이디/비밀번호 변경",
                        type="primary",
                        use_container_width=True,
                        disabled=not can_appoint_approve,
                    )

                if mp_cred_submit and can_appoint_approve:
                    ok, msg, updated_un = update_user_credentials_in_db(
                        db_url=db_url,
                        target_username=cred_target_user,
                        new_username=mp_new_username,
                        new_password=mp_new_pw,
                        new_password_confirm=mp_new_pw_cf,
                        is_mp_override=True,
                    )
                    if ok:
                        if cred_target_user == st.session_state.get("username"):
                            st.session_state["username"] = updated_un
                        st.success(msg)
                        st.rerun()
                    else:
                        st.error(msg)

        st.markdown("#### 👥 등록된 회원 목록")
        user_table_rows = [
            {
                "ID": u["id"],
                "아이디": u["username"],
                "닉네임": u["display_name"],
                "직책": format_role_badge(u["role"]),
                "상태": "승인됨" if u.get("is_approved", True) else "승인대기",
                "가입일시(KST)": u.get("created_at", ""),
            }
            for u in all_users
        ]
        if can_appoint_approve and user_table_rows:
            user_editor_rows = build_selectable_rows(user_table_rows, include_delete=True)
            user_disabled_cols = [k for k in user_editor_rows[0].keys() if k != "삭제"]
            edited_user_rows = st.data_editor(
                user_editor_rows,
                use_container_width=True,
                hide_index=True,
                disabled=user_disabled_cols,
                column_config={"삭제": st.column_config.CheckboxColumn("삭제", default=False)},
                key="admin_users_editor",
            )
            selected_user_ids = [
                int(r["ID"]) for r in edited_user_rows if r.get("삭제") and r.get("아이디") != "admin"
            ]
            if st.button(
                f"선택한 회원 {len(selected_user_ids)}명 일괄 삭제",
                type="primary",
                disabled=len(selected_user_ids) == 0,
                key="bulk_del_users_btn",
            ):
                deleted_users = delete_users_bulk_in_db(db_url, selected_user_ids)
                st.success(f"회원 {deleted_users}명을 일괄 삭제했습니다.")
                st.rerun()
        else:
            st.dataframe(user_table_rows, use_container_width=True, hide_index=True)

    with adm_login:
        st.markdown("#### 🕒 로그인 기록 (한국 서울 KST)")
        login_rows = list_login_logs_in_db(db_url, limit=200)
        q_login = st.text_input("🔍 로그인 기록 검색 (아이디, 닉네임, 이벤트)", key="search_login_logs").strip().lower()
        filtered_login = [
            r
            for r in login_rows
            if not q_login
            or q_login in f"{r.get('username', '')} {r.get('display_name', '')} {r.get('event_type', '')} {r.get('detail', '')}".lower()
        ]
        if filtered_login:
            if can_appoint_approve:
                login_editor_rows = build_selectable_rows(filtered_login, include_delete=True)
                login_disabled_cols = [k for k in login_editor_rows[0].keys() if k != "삭제"]
                edited_login_rows = st.data_editor(
                    login_editor_rows,
                    use_container_width=True,
                    hide_index=True,
                    disabled=login_disabled_cols,
                    column_config={"삭제": st.column_config.CheckboxColumn("삭제", default=False)},
                    key="admin_login_logs_editor",
                )
                selected_login_ids = [int(r["id"]) for r in edited_login_rows if r.get("삭제")]
                if st.button(
                    f"선택한 로그인 기록 {len(selected_login_ids)}건 일괄 삭제",
                    type="primary",
                    disabled=len(selected_login_ids) == 0,
                    key="bulk_del_login_logs_btn",
                ):
                    deleted_cnt = delete_login_logs_bulk_in_db(db_url, selected_login_ids)
                    st.success(f"로그인 기록 {deleted_cnt}건을 일괄 삭제했습니다.")
                    st.rerun()
            else:
                st.dataframe(filtered_login, use_container_width=True, hide_index=True)
            st.download_button(
                "📥 로그인 기록 CSV 다운로드",
                data=rows_to_csv_bytes(filtered_login),
                file_name=f"망고샤베트_로그인기록_KST_{now_kst().strftime('%Y%m%d_%H%M')}.csv",
                mime="text/csv",
                key="dl_login_csv",
            )
        else:
            st.info("표시할 로그인 기록이 없습니다.")

    with adm_settings:
        st.markdown("#### 🏠 방 목록 설정 (관리자 전용)")
        c_add1, c_add2 = st.columns([3, 1])
        new_room_name = c_add1.text_input("새 방 이름 추가", placeholder="예: 5번방, 대기방", key="adm_new_room")
        if c_add2.button("방 추가", type="primary", use_container_width=True, key="adm_add_room_btn"):
            clean_r = new_room_name.strip()
            if not clean_r:
                st.warning("방 이름을 입력하세요.")
            elif clean_r in configured_rooms:
                st.warning(f"'{clean_r}'은(는) 이미 등록되어 있습니다.")
            else:
                save_configured_rooms(db_url, configured_rooms + [clean_r])
                st.success(f"'{clean_r}' 방을 추가했습니다.")
                st.rerun()

        room_editor_rows = [{"순서": i + 1, "방 이름": r, "삭제": False} for i, r in enumerate(configured_rooms)]
        edited_rooms = st.data_editor(
            room_editor_rows,
            use_container_width=True,
            hide_index=True,
            disabled=["순서"],
            column_config={
                "방 이름": st.column_config.TextColumn("방 이름", required=True),
                "삭제": st.column_config.CheckboxColumn("삭제", default=False),
            },
            key="adm_rooms_editor",
        )
        rb1, rb2 = st.columns(2)
        if rb1.button("방 목록 저장", type="primary", use_container_width=True, key="adm_save_rooms_btn"):
            kept = [
                str(row["방 이름"]).strip()
                for row in edited_rooms
                if not row.get("삭제") and str(row.get("방 이름", "")).strip()
            ]
            if not kept:
                st.error("최소 1개 이상의 방이 필요합니다.")
            else:
                save_configured_rooms(db_url, kept)
                st.success("방 목록이 저장되었습니다.")
                st.rerun()
        if rb2.button("기본 방 목록으로 초기화", use_container_width=True, key="adm_reset_rooms_btn"):
            save_configured_rooms(db_url, DEFAULT_ROOMS)
            st.success("기본 방 목록으로 초기화했습니다.")
            st.rerun()

        st.divider()
        st.markdown("#### 🎙️ 보룸 전용 방 목록 설정 (관리자 전용)")
        vc_add1, vc_add2 = st.columns([3, 1])
        new_vr_room_name = vc_add1.text_input("새 보룸 방 이름 추가", placeholder="예: 소통방 보룸2", key="adm_new_vr_room")
        if vc_add2.button("보룸 방 추가", type="primary", use_container_width=True, key="adm_add_vr_room_btn"):
            clean_vr = new_vr_room_name.strip()
            if not clean_vr:
                st.warning("보룸 방 이름을 입력하세요.")
            elif clean_vr in configured_vr_rooms:
                st.warning(f"'{clean_vr}'은(는) 이미 등록되어 있습니다.")
            else:
                save_configured_voiceroom_rooms(db_url, configured_vr_rooms + [clean_vr])
                st.success(f"'{clean_vr}' 보룸 방을 추가했습니다.")
                st.rerun()

        vr_room_editor_rows = [{"순서": i + 1, "보룸 방 이름": r, "삭제": False} for i, r in enumerate(configured_vr_rooms)]
        edited_vr_rooms = st.data_editor(
            vr_room_editor_rows,
            use_container_width=True,
            hide_index=True,
            disabled=["순서"],
            column_config={
                "보룸 방 이름": st.column_config.TextColumn("보룸 방 이름", required=True),
                "삭제": st.column_config.CheckboxColumn("삭제", default=False),
            },
            key="adm_vr_rooms_editor",
        )
        vrb1, vrb2 = st.columns(2)
        if vrb1.button("보룸 방 목록 저장", type="primary", use_container_width=True, key="adm_save_vr_rooms_btn"):
            kept_vr = [
                str(row["보룸 방 이름"]).strip()
                for row in edited_vr_rooms
                if not row.get("삭제") and str(row.get("보룸 방 이름", "")).strip()
            ]
            if not kept_vr:
                st.error("최소 1개 이상의 보룸 방이 필요합니다.")
            else:
                save_configured_voiceroom_rooms(db_url, kept_vr)
                st.success("보룸 방 목록이 저장되었습니다.")
                st.rerun()
        if vrb2.button("기본 보룸 방 목록으로 초기화", use_container_width=True, key="adm_reset_vr_rooms_btn"):
            save_configured_voiceroom_rooms(db_url, DEFAULT_VOICEROOM_ROOMS)
            st.success("기본 보룸 방 목록으로 초기화했습니다.")
            st.rerun()

        st.divider()
        st.markdown("#### 🎯 세이프 커트라인 및 가산/감점 설정 (관리자 전용)")
        cur_cfg = get_cutline_config(db_url)
        with st.form("cutline_config_form"):
            cc1, cc2 = st.columns(2)
            s_safe = int(cc1.number_input("경고/강퇴 세이프 커트라인(명)", min_value=1, value=int(cur_cfg["sanction_safe"]), step=1))
            v_safe = float(cc2.number_input("보룸 세이프 커트라인(시간)", min_value=1.0, value=float(cur_cfg["vr_safe"]), step=1.0))

            cc3, cc4 = st.columns(2)
            s_b_start = int(cc3.number_input("경고 가산점 시작(명)", min_value=1, value=int(cur_cfg["sanction_bonus_start"]), step=1))
            s_b_step = int(cc4.number_input("경고 가산 단위(명당)", min_value=1, value=int(cur_cfg["sanction_bonus_step"]), step=1))

            cc5, cc6 = st.columns(2)
            v_b_start = float(cc5.number_input("보룸 가산점 시작(시간)", min_value=1.0, value=float(cur_cfg["vr_bonus_start"]), step=1.0))
            v_b_step = float(cc6.number_input("보룸 가산 단위(시간당)", min_value=1.0, value=float(cur_cfg["vr_bonus_step"]), step=1.0))

            save_cut_btn = st.form_submit_button("커트라인 설정 저장", type="primary", use_container_width=True)

        if save_cut_btn:
            save_cutline_config(
                db_url,
                {
                    "sanction_safe": s_safe,
                    "vr_safe": v_safe,
                    "sanction_bonus_start": s_b_start,
                    "sanction_bonus_step": s_b_step,
                    "vr_bonus_start": v_b_start,
                    "vr_bonus_step": v_b_step,
                },
            )
            st.success("커트라인 설정이 저장되었습니다.")
            st.rerun()

        st.divider()
        st.markdown("#### ⏰ 주간 결산 마감 시간 조정 (관리자 전용 · KST)")
        cur_dl = get_deadline_config(db_url)
        with st.form("deadline_config_form"):
            dc1, dc2, dc3 = st.columns(3)
            dl_weekday = int(
                dc1.selectbox(
                    "결산 마감 요일",
                    options=list(WEEKDAY_LABELS.keys()),
                    index=int(cur_dl.get("weekday", 2)),
                    format_func=lambda idx: WEEKDAY_LABELS[idx],
                )
            )
            dl_hour = int(
                dc2.number_input(
                    "결산 마감 시(0~23)",
                    min_value=0,
                    max_value=23,
                    value=int(cur_dl.get("hour", 22)),
                    step=1,
                )
            )
            dl_minute = int(
                dc3.number_input(
                    "결산 마감 분(0~59)",
                    min_value=0,
                    max_value=59,
                    value=int(cur_dl.get("minute", 0)),
                    step=1,
                )
            )
            save_dl_btn = st.form_submit_button("결산 시간 저장", type="primary", use_container_width=True)

        if save_dl_btn:
            save_deadline_config(db_url, dl_weekday, dl_hour, dl_minute)
            st.success(
                f"결산 마감 시간이 매주 {WEEKDAY_LABELS[dl_weekday]} {dl_hour:02d}:{dl_minute:02d} KST로 저장되었습니다."
            )
            st.rerun()

# ==========================================
# 10. 메인 앱
# ==========================================

@st.cache_resource
def _init_db_once(db_url: str) -> bool:
    init_db(db_url)
    return True


def ensure_db_initialized(db_url: str) -> None:
    if not db_url:
        return
    if st.session_state.get("_db_inited_url") == db_url:
        return
    _init_db_once(db_url)
    st.session_state["_db_inited_url"] = db_url


@st.cache_data(ttl=30, show_spinner=False)
def get_configured_rooms_cached(db_url: str) -> List[str]:
    return get_configured_rooms(db_url)


@st.cache_data(ttl=30, show_spinner=False)
def get_configured_voiceroom_rooms_cached(db_url: str) -> List[str]:
    return get_configured_voiceroom_rooms(db_url)


@st.cache_data(ttl=30, show_spinner=False)
def get_deadline_config_cached(db_url: str) -> Dict[str, int]:
    return get_deadline_config(db_url)


@st.cache_data(ttl=30, show_spinner=False)
def get_cutline_config_cached(db_url: str) -> Dict[str, Any]:
    return get_cutline_config(db_url)

@st.cache_data(ttl=15, show_spinner=False)
def get_setting_cached(db_url: str, key: str, default: str = "") -> str:
    return get_setting(db_url, key, default)


@st.cache_data(ttl=10, show_spinner=False)
def get_pending_user_count_cached(db_url: str) -> int:
    with get_conn(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS cnt FROM app_users WHERE COALESCE(is_approved, TRUE) = FALSE")
            row = cur.fetchone()
            return int(row["cnt"]) if row else 0


@st.cache_data(ttl=10, show_spinner=False)
def load_logs_cached(db_url: str):
    return load_logs_from_db(db_url)


def main():
    st.set_page_config(page_title=APP_TITLE, layout="wide")
    db_url = get_db_url()

    if not render_auth_screen(db_url):
        return

    ensure_db_initialized(db_url)

    resolved_nick = resolve_current_author_nickname(db_url)
    if resolved_nick:
        st.session_state["user_name"] = resolved_nick
    current_role = st.session_state.get("role", "staff")
    has_admin_perm = is_admin_role(current_role)
    active_round_label = get_setting_cached(db_url, "active_round_label", "").strip()
    is_closed_flag = get_setting_cached(db_url, "is_submission_closed", "false") == "true"
    configured_rooms = get_configured_rooms_cached(db_url)
    configured_vr_rooms = get_configured_voiceroom_rooms_cached(db_url)
    room_options_with_custom = configured_rooms + ["직접입력"]
    vr_room_options_with_custom = configured_vr_rooms + ["직접입력"]
    deadline_cfg = get_deadline_config_cached(db_url)
    current_kst = now_kst()

    nav_options = ["홈", "관리", "보룸"] + (["어드민"] if has_admin_perm else [])
    if st.session_state.get("selected_menu") not in nav_options:
        st.session_state["selected_menu"] = "홈"

    menu_icons = {
        "홈": "홈",
        "관리": "관리",
        "보룸": "보룸",
        "어드민": "어드민",
    }

    with st.sidebar:
        st.success(f"접속 중: **{st.session_state['user_name']}** ({format_role_badge(current_role)})")
        st.caption(f"🇰🇷 한국 서울(KST): **{current_kst.strftime('%Y-%m-%d %H:%M:%S')}**")

        if st.button("로그아웃", use_container_width=True, key="sidebar_logout_btn"):
            write_login_log(
                db_url,
                st.session_state.get("username", ""),
                st.session_state.get("user_name", ""),
                current_role,
                "로그아웃",
                "KST 로그아웃",
            )
            for key in ("authenticated", "username", "user_name", "role", "selected_menu"):
                st.session_state.pop(key, None)
            st.rerun()
        with st.expander("🔐 내 아이디 / 비밀번호 변경"):
            my_cur_username = st.session_state.get("username", "")
            with st.form("self_change_cred_form", clear_on_submit=True):
                self_cur_pw = st.text_input("현재 비밀번호 (필수)", type="password")
                self_new_username = st.text_input(
                    "새 아이디 (비워두면 유지)",
                    value=my_cur_username,
                    disabled=(my_cur_username == "admin"),
                )
                self_new_pw = st.text_input("새 비밀번호 (비워두면 유지)", type="password")
                self_new_pw_cf = st.text_input("새 비밀번호 확인", type="password")
                self_submit = st.form_submit_button("내 계정 변경", type="primary", use_container_width=True)

            if self_submit:
                ok, msg, updated_un = update_user_credentials_in_db(
                    db_url=db_url,
                    target_username=my_cur_username,
                    new_username=self_new_username,
                    new_password=self_new_pw,
                    new_password_confirm=self_new_pw_cf,
                    current_password=self_cur_pw,
                    is_mp_override=False,
                )
                if ok:
                    st.session_state["username"] = updated_un
                    st.success(msg)
                    st.rerun()
                else:
                    st.error(msg)


        st.divider()
        st.markdown("**메뉴**")
        for m_opt in nav_options:
            is_cur = st.session_state.get("selected_menu") == m_opt
            if st.button(
                menu_icons.get(m_opt, m_opt),
                use_container_width=True,
                type="primary" if is_cur else "secondary",
                key=f"sidebar_nav_btn_{m_opt}",
            ):
                st.session_state["selected_menu"] = m_opt
                st.rerun()

        selected_menu = st.session_state.get("selected_menu", "홈")

        if has_admin_perm:
            pending_cnt = get_pending_user_count_cached(db_url)
            if pending_cnt > 0:
                st.warning(f"🔔 승인 대기: **{pending_cnt}명** (어드민 → 관리자승인)")

            st.divider()
            st.subheader("🔒 마감 상태 제어 (KST)")
            new_round_input = st.text_input(
                "회차 라벨 (비우면 자동 계산)",
                value=active_round_label,
                key="sidebar_round_input",
            )
            c_m1, c_m2 = st.columns(2)
            if c_m1.button("회차 적용", use_container_width=True, key="sidebar_round_apply"):
                set_setting(db_url, "active_round_label", new_round_input.strip())
                st.rerun()
            if not is_closed_flag:
                if c_m2.button("수동 마감", type="primary", use_container_width=True, key="sidebar_close_btn"):
                    set_setting(db_url, "is_submission_closed", "true")
                    st.rerun()
            else:
                if c_m2.button("마감 해제", use_container_width=True, key="sidebar_open_btn"):
                    set_setting(db_url, "is_submission_closed", "false")
                    st.rerun()

            if st.button("저장된 메모 기록 전체 삭제", use_container_width=True, key="sidebar_clear_logs_btn"):
                clear_all_logs_in_db(db_url)
                st.success("기록을 전체 삭제했습니다.")
                st.rerun()

    st.title(f"🥭 {APP_TITLE}")
    if is_closed_flag:
        st.warning("🔒 현재 **수동 마감** 상태입니다. 일반 운영진의 신규 입력이 제한됩니다.")

    db_sanctions, db_voicerooms = load_logs_cached(db_url)

    if selected_menu == "홈":
        render_home_view(
            db_url=db_url,
            db_sanctions=db_sanctions,
            db_voicerooms=db_voicerooms,
            active_round_label=active_round_label,
            is_closed_flag=is_closed_flag,
            has_admin_perm=has_admin_perm,
            deadline_cfg=deadline_cfg,
        )
    elif selected_menu == "관리":
        render_sanction_section(
            db_url=db_url,
            db_sanctions=db_sanctions,
            room_options_with_custom=room_options_with_custom,
            active_round_label=active_round_label,
            is_closed_flag=is_closed_flag,
            has_admin_perm=has_admin_perm,
        )
    elif selected_menu == "보룸":
        render_voiceroom_section(
            db_url=db_url,
            db_voicerooms=db_voicerooms,
            vr_room_options_with_custom=vr_room_options_with_custom,
            active_round_label=active_round_label,
            is_closed_flag=is_closed_flag,
            has_admin_perm=has_admin_perm,
        )
    elif selected_menu == "어드민":
        if not has_admin_perm:
            st.error("어드민 메뉴는 관리자(MP/MS)만 접근할 수 있습니다.")
            return
        render_admin_view(
            db_url=db_url,
            current_role=current_role,
            db_sanctions=db_sanctions,
            db_voicerooms=db_voicerooms,
            configured_rooms=configured_rooms,
            configured_vr_rooms=configured_vr_rooms,
        )


if __name__ == "__main__":
    main()
