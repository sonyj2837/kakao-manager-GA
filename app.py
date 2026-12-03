import hashlib
import json
import os
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

import pandas as pd
import requests
import streamlit as st

try:
    from supabase import Client, create_client
    SUPABASE_AVAILABLE = True
except Exception:
    SUPABASE_AVAILABLE = False

st.set_page_config(
    page_title="부방장 통합 운영 & 경제 시스템 (app.py)",
    page_icon="🛡️",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ==============================================================================
# 1. 스타일 & 모바일 최적화 사이드바 CSS
# ==============================================================================
st.markdown(
    """
    <style>
        .block-container {
            padding-top: 1.2rem;
            padding-bottom: 2.5rem;
            max-width: 1380px;
        }
        div[data-testid="stMetric"] {
            background: rgba(120, 120, 150, 0.08);
            border: 1px solid rgba(150, 150, 180, 0.22);
            padding: 12px 14px;
            border-radius: 12px;
        }
        section[data-testid="stSidebar"] .block-container {
            padding-top: 1rem;
        }
        @media (max-width: 768px) {
            .block-container {
                padding-left: 0.7rem;
                padding-right: 0.7rem;
            }
            div[data-testid="stMetric"] {
                padding: 8px 10px;
            }
        }
    </style>
    """,
    unsafe_allow_html=True,
)

# ==============================================================================
# 2. 초기 스키마 & 샘플 데이터
# ==============================================================================
DEFAULT_STOCKS = [
    {"ticker": "LG-TWINS", "name": "LG 트윈스", "price": 1200, "prev_price": 1200, "change_pct": 0.0, "volume": 0},
    {"ticker": "KIA-TIGERS", "name": "KIA 타이거즈", "price": 1150, "prev_price": 1150, "change_pct": 0.0, "volume": 0},
    {"ticker": "SAMSUNG-LIONS", "name": "삼성 라이온즈", "price": 1100, "prev_price": 1100, "change_pct": 0.0, "volume": 0},
    {"ticker": "HANWHA-EAGLES", "name": "한화 이글스", "price": 1000, "prev_price": 1000, "change_pct": 0.0, "volume": 0},
    {"ticker": "DOOSAN-BEARS", "name": "두산 베어스", "price": 1050, "prev_price": 1050, "change_pct": 0.0, "volume": 0},
    {"ticker": "KT-WIZ", "name": "KT 위즈", "price": 980, "prev_price": 980, "change_pct": 0.0, "volume": 0},
    {"ticker": "SSG-LANDERS", "name": "SSG 랜더스", "price": 1020, "prev_price": 1020, "change_pct": 0.0, "volume": 0},
    {"ticker": "LOTTE-GIANTS", "name": "롯데 자이언츠", "price": 960, "prev_price": 960, "change_pct": 0.0, "volume": 0},
    {"ticker": "NC-DINOS", "name": "NC 다이노스", "price": 970, "prev_price": 970, "change_pct": 0.0, "volume": 0},
    {"ticker": "KIWOOM-HEROES", "name": "키움 히어로즈", "price": 940, "prev_price": 940, "change_pct": 0.0, "volume": 0},
]

DEFAULT_SHOP_ITEMS = [
    {"id": "ITEM-01", "name": "주간 실적 가산권 (+15P)", "cost": 120, "stock": 20, "desc": "주간 통합 결산 수동 조정 점수 +15P 지급"},
    {"id": "ITEM-02", "name": "경고 1회 감면권", "cost": 250, "stock": 10, "desc": "누적 경고 1회 차감 (최신 유효 경고 기준)"},
    {"id": "ITEM-03", "name": "보이스룸 우선 배정권", "cost": 150, "stock": 15, "desc": "주말/피크 시간대 보이스룸 세션 우선 배정"},
    {"id": "ITEM-04", "name": "클랜/방 배너 커스텀 우선권", "cost": 300, "stock": 8, "desc": "공지/배너 문구 및 테마 우선 반영"},
]

DEFAULT_ALBA_TASKS = [
    {"id": "ALBA-101", "title": "오픈채팅 도배·홍보 클린 순찰 (60분)", "reward": 80, "slots": 3, "status": "모집중"},
    {"id": "ALBA-102", "title": "보이스룸 진행 및 참여 인원 체크", "reward": 100, "slots": 2, "status": "모집중"},
    {"id": "ALBA-103", "title": "신규 멤버 온보딩 안내 및 규칙 고지", "reward": 60, "slots": 4, "status": "모집중"},
    {"id": "ALBA-104", "title": "주말 클랜전/토너먼트 공지 및 대진표 정리", "reward": 120, "slots": 2, "status": "모집중"},
]


def _hash_pin(pin: str) -> str:
    return hashlib.sha256(pin.strip().encode("utf-8")).hexdigest()


def make_initial_db() -> Dict[str, Any]:
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    return {
        "meta": {
            "app_name": "부방장 통합 운영 & 경제 시스템",
            "updated_at": now_str,
            "current_week": datetime.now().strftime("%Y-W%W"),
            "current_month": datetime.now().strftime("%Y-%m"),
        },
        "settings": {
            "ntfy_topic": "",
            "ntfy_server": "https://ntfy.sh",
            "ntfy_enabled": False,
            "admin_pin_hash": _hash_pin("1234"),
            "min_voice_minutes_for_bonus": 60,
        },
        "moderators": {
            "매닝": {"role": "총괄 부방장", "points": 450, "bank_balance": 1200, "bank_loan": 0, "chat_score": 110, "manual_score": 20},
            "정종현": {"role": "운영 부방장", "points": 380, "bank_balance": 900, "bank_loan": 100, "chat_score": 95, "manual_score": 10},
            "서현": {"role": "이벤트/기록 부방장", "points": 410, "bank_balance": 1050, "bank_loan": 0, "chat_score": 125, "manual_score": 15},
            "민준": {"role": "보이스룸 부방장", "points": 340, "bank_balance": 700, "bank_loan": 0, "chat_score": 85, "manual_score": 5},
        },
        "activity_logs": [
            {
                "id": "ACT-1",
                "week": datetime.now().strftime("%Y-W%W"),
                "mod_name": "매닝",
                "mgmt_count": 14,
                "voice_minutes": 150,
                "chat_score": 110,
                "manual_score": 20,
                "note": "주간 순찰 및 보이스룸 운영",
                "created_at": now_str,
            },
            {
                "id": "ACT-2",
                "week": datetime.now().strftime("%Y-W%W"),
                "mod_name": "정종현",
                "mgmt_count": 11,
                "voice_minutes": 110,
                "chat_score": 95,
                "manual_score": 10,
                "note": "신규 유입 안내 및 로그 정리",
                "created_at": now_str,
            },
            {
                "id": "ACT-3",
                "week": datetime.now().strftime("%Y-W%W"),
                "mod_name": "서현",
                "mgmt_count": 13,
                "voice_minutes": 135,
                "chat_score": 125,
                "manual_score": 15,
                "note": "이벤트 집계 및 소통 지원",
                "created_at": now_str,
            },
        ],
        "disciplinary_logs": [
            {
                "id": "LOG-1",
                "target_user": "유저_014",
                "action_type": "경고",
                "reason": "반복 도배 및 비매너 채팅",
                "mod_name": "매닝",
                "active": True,
                "created_at": now_str,
            },
            {
                "id": "LOG-2",
                "target_user": "홍보계정_99",
                "action_type": "밴(영구강퇴)",
                "reason": "외부 광고 링크 유포 및 규정 위반",
                "mod_name": "정종현",
                "active": True,
                "created_at": now_str,
            },
        ],
        "weekly_settlements": [],
        "monthly_settlements": [],
        "shop_items": DEFAULT_SHOP_ITEMS.copy(),
        "shop_orders": [],
        "alba_tasks": DEFAULT_ALBA_TASKS.copy(),
        "alba_submissions": [],
        "suggestions": [
            {
                "id": "SUG-1",
                "author": "서현",
                "category": "정산/규칙",
                "title": "주간 보이스룸 120분 달성 시 추가 보너스 제안",
                "content": "주간 보이스룸 누적 120분 이상 달성 부방장에게 추가 30P를 지급하면 참여율이 더 오를 것 같습니다.",
                "status": "검토중",
                "admin_reply": "",
                "created_at": now_str,
            }
        ],
        "live_chat": [
            {
                "id": "CHAT-1",
                "sender": "매닝",
                "role": "총괄 부방장",
                "message": "오늘 주간 결산 및 경고/밴 로그 점검 부탁드립니다!",
                "created_at": now_str,
            }
        ],
        "bank_transactions": [
            {
                "id": "BNK-1",
                "mod_name": "매닝",
                "tx_type": "예금",
                "amount": 1200,
                "balance_after": 1200,
                "note": "초기 시드 예치",
                "created_at": now_str,
            }
        ],
        "stocks": [dict(s) for s in DEFAULT_STOCKS],
        "holdings": {
            "매닝": {"LG-TWINS": 5, "KIA-TIGERS": 3},
            "정종현": {"SAMSUNG-LIONS": 4},
            "서현": {"LG-TWINS": 4, "HANWHA-EAGLES": 2},
            "민준": {"DOOSAN-BEARS": 3},
        },
        "stock_orders": [],
    }


# ==============================================================================
# 3. Supabase 영속화 & 알림(ntfy) 헬퍼
# ==============================================================================
def _get_supabase_client() -> Optional[Client]:
    if not SUPABASE_AVAILABLE:
        return None
    url = os.getenv("SUPABASE_URL") or st.secrets.get("SUPABASE_URL", "")
    key = os.getenv("SUPABASE_KEY") or st.secrets.get("SUPABASE_KEY", "")
    if not url or not key:
        return None
    try:
        return create_client(url, key)
    except Exception:
        return None


def load_db_from_storage() -> Dict[str, Any]:
    client = _get_supabase_client()
    if client is not None:
        try:
            res = client.table("admin_system_state").select("payload").eq("id", "main").execute()
            if res.data and len(res.data) > 0:
                payload = res.data[0].get("payload")
                if isinstance(payload, str):
                    loaded = json.loads(payload)
                elif isinstance(payload, dict):
                    loaded = payload
                else:
                    loaded = None
                if isinstance(loaded, dict):
                    base = make_initial_db()
                    base.update(loaded)
                    return base
        except Exception as exc:
            st.session_state["storage_warning"] = f"Supabase 조회 중 폴백 모드 사용: {exc}"
    return make_initial_db()


def save_db(db: Dict[str, Any]) -> None:
    db["meta"]["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    st.session_state["db"] = db
    client = _get_supabase_client()
    if client is not None:
        try:
            client.table("admin_system_state").upsert(
                {"id": "main", "payload": db, "updated_at": db["meta"]["updated_at"]},
                on_conflict="id",
            ).execute()
        except Exception as exc:
            st.session_state["storage_warning"] = f"Supabase 저장 오류(세션 유지됨): {exc}"


def send_ntfy(db: Dict[str, Any], title: str, message: str, priority: str = "default") -> bool:
    cfg = db.get("settings", {})
    if not cfg.get("ntfy_enabled"):
        return False
    topic = (cfg.get("ntfy_topic") or "").strip()
    server = (cfg.get("ntfy_server") or "https://ntfy.sh").rstrip("/")
    if not topic:
        return False
    try:
        resp = requests.post(
            f"{server}/{topic}",
            data=message.encode("utf-8"),
            headers={
                "Title": title.encode("utf-8"),
                "Priority": priority,
                "Tags": "shield,chart_with_upwards_trend",
            },
            timeout=5,
        )
        return resp.status_code in (200, 201, 202)
    except Exception:
        return False


def ensure_session_state() -> Dict[str, Any]:
    if "db" not in st.session_state:
        st.session_state["db"] = load_db_from_storage()
    if "auth_mod" not in st.session_state:
        st.session_state["auth_mod"] = None
    if "is_admin" not in st.session_state:
        st.session_state["is_admin"] = False
    return st.session_state["db"]


# ==============================================================================
# 4. 도메인 계산 로직 (주간 통합 결산, 경고/밴, 은행, 주식 거래소)
# ==============================================================================
def compute_weekly_scores(db: Dict[str, Any], week_str: str) -> pd.DataFrame:
    mods = db.get("moderators", {})
    logs = [r for r in db.get("activity_logs", []) if r.get("week") == week_str]
    rows: List[Dict[str, Any]] = []

    for mod_name, info in mods.items():
        m_logs = [r for r in logs if r.get("mod_name") == mod_name]
        mgmt_count = sum(int(r.get("mgmt_count", 0)) for r in m_logs)
        voice_minutes = sum(int(r.get("voice_minutes", 0)) for r in m_logs)
        chat_score = sum(int(r.get("chat_score", 0)) for r in m_logs)
        manual_score = sum(int(r.get("manual_score", 0)) for r in m_logs)

        mgmt_points = mgmt_count * 10
        voice_points = voice_minutes // 10 * 5
        total_weekly_points = mgmt_points + voice_points + chat_score + manual_score

        rows.append(
            {
                "부방장": mod_name,
                "직책": info.get("role", "부방장"),
                "관리건수": mgmt_count,
                "관리점수": mgmt_points,
                "보이스룸(분)": voice_minutes,
                "보이스룸점수": voice_points,
                "소통점수": chat_score,
                "수동조정점수": manual_score,
                "주간합산점수": total_weekly_points,
                "보유포인트": int(info.get("points", 0)),
            }
        )

    if not rows:
        return pd.DataFrame(
            columns=[
                "부방장",
                "직책",
                "관리건수",
                "관리점수",
                "보이스룸(분)",
                "보이스룸점수",
                "소통점수",
                "수동조정점수",
                "주간합산점수",
                "보유포인트",
            ]
        )
    df = pd.DataFrame(rows).sort_values(by="주간합산점수", ascending=False).reset_index(drop=True)
    return df


def execute_weekly_settlement(db: Dict[str, Any], week_str: str, apply_points: bool = True) -> List[Dict[str, Any]]:
    df = compute_weekly_scores(db, week_str)
    settled_records: List[Dict[str, Any]] = []
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    for _, r in df.iterrows():
        mod_name = str(r["부방장"])
        pts = int(r["주간합산점수"])
        if apply_points and mod_name in db["moderators"]:
            db["moderators"][mod_name]["points"] = int(db["moderators"][mod_name].get("points", 0)) + pts
        settled_records.append(
            {
                "settlement_id": f"WK-{week_str}-{mod_name}",
                "week": week_str,
                "mod_name": mod_name,
                "mgmt_points": int(r["관리점수"]),
                "voice_points": int(r["보이스룸점수"]),
                "chat_score": int(r["소통점수"]),
                "manual_score": int(r["수동조정점수"]),
                "total_points": pts,
                "applied": apply_points,
                "settled_at": now_str,
            }
        )

    db["weekly_settlements"].extend(settled_records)
    save_db(db)
    send_ntfy(
        db,
        title=f"[{week_str}] 주간 통합 결산 완료",
        message=f"총 {len(settled_records)}명 부방장 주간 결산이 반영되었습니다.",
    )
    return settled_records


def execute_monthly_settlement(db: Dict[str, Any], month_str: str) -> Dict[str, Any]:
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    mods = db.get("moderators", {})
    total_points = sum(int(m.get("points", 0)) for m in mods.values())
    total_bank = sum(int(m.get("bank_balance", 0)) for m in mods.values())
    total_loans = sum(int(m.get("bank_loan", 0)) for m in mods.values())
    disc_count = len([d for d in db.get("disciplinary_logs", []) if d.get("created_at", "").startswith(month_str)])

    record = {
        "month": month_str,
        "mod_count": len(mods),
        "total_points": total_points,
        "total_bank_balance": total_bank,
        "total_bank_loans": total_loans,
        "monthly_disciplinary_count": disc_count,
        "settled_at": now_str,
    }
    db["monthly_settlements"].append(record)
    save_db(db)
    send_ntfy(
        db,
        title=f"[{month_str}] 월말 결산 완료",
        message=f"총 보유 포인트 {total_points}P / 은행 예금 {total_bank}P / 월간 경고·밴 {disc_count}건 집계 완료.",
    )
    return record


def update_stock_prices(db: Dict[str, Any], manual_shocks: Optional[Dict[str, float]] = None) -> None:
    manual_shocks = manual_shocks or {}
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    for st_item in db.get("stocks", []):
        ticker = st_item["ticker"]
        old_price = float(st_item["price"])
        shock_pct = float(manual_shocks.get(ticker, 0.0))
        new_price = max(100, int(round(old_price * (1.0 + shock_pct / 100.0))))
        change_pct = round(((new_price - old_price) / old_price) * 100.0, 2) if old_price > 0 else 0.0

        st_item["prev_price"] = int(old_price)
        st_item["price"] = new_price
        st_item["change_pct"] = change_pct
        st_item["updated_at"] = now_str

    save_db(db)


def place_stock_order(db: Dict[str, Any], mod_name: str, ticker: str, side: str, qty: int) -> tuple[bool, str]:
    if qty <= 0:
        return False, "수량은 1주 이상이어야 합니다."
    if mod_name not in db["moderators"]:
        return False, "등록된 부방장 계정이 아닙니다."

    stock = next((s for s in db["stocks"] if s["ticker"] == ticker), None)
    if stock is None:
        return False, "종목을 찾을 수 없습니다."

    price = int(stock["price"])
    total_cost = price * qty
    mod_points = int(db["moderators"][mod_name].get("points", 0))
    db.setdefault("holdings", {}).setdefault(mod_name, {})
    owned_qty = int(db["holdings"][mod_name].get(ticker, 0))
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    if side == "매수":
        if mod_points < total_cost:
            return False, f"보유 포인트가 부족합니다. (필요: {total_cost}P / 보유: {mod_points}P)"
        db["moderators"][mod_name]["points"] = mod_points - total_cost
        db["holdings"][mod_name][ticker] = owned_qty + qty
        stock["volume"] = int(stock.get("volume", 0)) + qty
    elif side == "매도":
        if owned_qty < qty:
            return False, f"보유 수량이 부족합니다. (보유: {owned_qty}주 / 매도 요청: {qty}주)"
        db["moderators"][mod_name]["points"] = mod_points + total_cost
        rem = owned_qty - qty
        if rem > 0:
            db["holdings"][mod_name][ticker] = rem
        else:
            db["holdings"][mod_name].pop(ticker, None)
        stock["volume"] = int(stock.get("volume", 0)) + qty
    else:
        return False, "잘못된 주문 구분입니다."

    order_rec = {
        "order_id": f"ORD-{len(db['stock_orders']) + 1:04d}",
        "mod_name": mod_name,
        "ticker": ticker,
        "stock_name": stock["name"],
        "side": side,
        "qty": qty,
        "price": price,
        "total_amount": total_cost,
        "created_at": now_str,
    }
    db["stock_orders"].append(order_rec)
    save_db(db)
    return True, f"[{stock['name']}] {side} {qty}주 체결 완료 ({total_cost}P)"


# ==============================================================================
# 5. 사이드바: 부방장 인증, 관리자 모드, ntfy 설정, 백업/복원
# ==============================================================================
db = ensure_session_state()

if st.session_state.get("storage_warning"):
    st.warning(st.session_state["storage_warning"])

with st.sidebar:
    st.title("🛡️ 부방장 운영 컨트롤")
    mod_names = list(db["moderators"].keys())
    selected_mod = st.selectbox("접속 부방장 선택", options=mod_names, index=0)
    pin_input = st.text_input("관리자/부방장 PIN", type="password", placeholder="기본 PIN: 1234")

    col_auth1, col_auth2 = st.columns(2)
    with col_auth1:
        if st.button("로그인", use_container_width=True):
            if _hash_pin(pin_input) == db["settings"]["admin_pin_hash"]:
                st.session_state["auth_mod"] = selected_mod
                st.session_state["is_admin"] = True
                st.success(f"{selected_mod} 인증 완료")
            else:
                st.error("PIN이 일치하지 않습니다.")
    with col_auth2:
        if st.button("로그아웃", use_container_width=True):
            st.session_state["auth_mod"] = None
            st.session_state["is_admin"] = False
            st.info("로그아웃됨")

    active_mod = st.session_state.get("auth_mod") or selected_mod
    is_admin = bool(st.session_state.get("is_admin"))
    mod_info = db["moderators"].get(active_mod, {})

    st.caption(f"현재 계정: **{active_mod}** ({mod_info.get('role', '부방장')}) | 권한: **{'관리자 인증됨' if is_admin else '열람 모드'}**")
    st.metric("보유 포인트", f"{int(mod_info.get('points', 0)):,} P")

    st.divider()
    st.subheader("🔔 ntfy 푸시 알림")
    ntfy_enabled = st.toggle("ntfy 알림 활성화", value=bool(db["settings"].get("ntfy_enabled", False)))
    ntfy_server = st.text_input("ntfy 서버", value=db["settings"].get("ntfy_server", "https://ntfy.sh"))
    ntfy_topic = st.text_input("ntfy 토픽", value=db["settings"].get("ntfy_topic", ""), placeholder="예: my-clan-admin-alerts")
    if st.button("알림 설정 저장 및 테스트", use_container_width=True):
        db["settings"]["ntfy_enabled"] = ntfy_enabled
        db["settings"]["ntfy_server"] = ntfy_server
        db["settings"]["ntfy_topic"] = ntfy_topic
        save_db(db)
        if ntfy_enabled and ntfy_topic.strip():
            ok = send_ntfy(db, "부방장 시스템 연결 테스트", f"{active_mod} 계정에서 ntfy 알림을 테스트했습니다.")
            st.success("ntfy 테스트 전송 성공!" if ok else "ntfy 전송 실패(토픽/네트워크 확인)")
        else:
            st.info("알림 설정이 저장되었습니다.")

    st.divider()
    st.subheader("💾 데이터 백업 / 복원")
    backup_json = json.dumps(db, ensure_ascii=False, indent=2)
    st.download_button(
        label="JSON 백업 파일 다운로드",
        data=backup_json.encode("utf-8"),
        file_name=f"admin_system_backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json",
        mime="application/json",
        use_container_width=True,
    )
    uploaded_backup = st.file_uploader("JSON 백업 파일 복원", type=["json"])
    if uploaded_backup is not None:
        if st.button("백업 데이터 덮어쓰기 복원", use_container_width=True):
            try:
                restored = json.loads(uploaded_backup.read().decode("utf-8"))
                if isinstance(restored, dict) and "moderators" in restored:
                    st.session_state["db"] = restored
                    save_db(restored)
                    st.success("백업 데이터 복원 완료!")
                    st.rerun()
                else:
                    st.error("유효한 백업 JSON 형식이 아닙니다.")
            except Exception as exc:
                st.error(f"복원 실패: {exc}")


# ==============================================================================
# 6. 메인 헤더 & 상단 KPI 요약
# ==============================================================================
st.title("🛡️ 관리자 통합 대시보드 & 커뮤니티 경제 시스템")
st.caption(f"최종 업데이트: {db['meta']['updated_at']} | 기준 주차: {db['meta']['current_week']} | 기준 월: {db['meta']['current_month']}")

total_mods = len(db["moderators"])
total_pts = sum(int(m.get("points", 0)) for m in db["moderators"].values())
active_warns = len([d for d in db["disciplinary_logs"] if d.get("action_type") == "경고"])
total_bans = len([d for d in db["disciplinary_logs"] if "밴" in str(d.get("action_type", "")) or "강퇴" in str(d.get("action_type", ""))])
total_voice_min = sum(int(r.get("voice_minutes", 0)) for r in db["activity_logs"])

k1, k2, k3, k4, k5 = st.columns(5)
k1.metric("등록 부방장", f"{total_mods}명")
k2.metric("전체 보유 포인트", f"{total_pts:,} P")
k3.metric("누적 경고 기록", f"{active_warns}건")
k4.metric("누적 밴/강퇴 기록", f"{total_bans}건")
k5.metric("누적 보이스룸 시간", f"{total_voice_min:,}분")

# ==============================================================================
# 7. 기능 탭 구성 (누락 없이 전 기능 포함)
# ==============================================================================
tabs = st.tabs(
    [
        "📊 관리자 통합 대시보드",
        "🗓️ 주간 통합 결산",
        "⚠️ 경고·밴 로그 & 실적",
        "🛒 포인트 상점",
        "💼 알바 예약·인증",
        "💡 건의함 & 💬 실시간 채팅",
        "🏦 가상 은행",
        "📈 KBO 주식 거래소",
        "📅 월말 결산",
    ]
)

# ------------------------------------------------------------------------------
# TAB 1: 관리자 통합 대시보드
# ------------------------------------------------------------------------------
with tabs[0]:
    st.subheader("부방장 운영 현황 요약")
    mod_overview = []
    for m_name, info in db["moderators"].items():
        m_acts = [r for r in db["activity_logs"] if r.get("mod_name") == m_name]
        m_warns = [d for d in db["disciplinary_logs"] if d.get("mod_name") == m_name]
        mod_overview.append(
            {
                "부방장": m_name,
                "직책": info.get("role", "부방장"),
                "보유포인트": int(info.get("points", 0)),
                "은행예금": int(info.get("bank_balance", 0)),
                "은행대출": int(info.get("bank_loan", 0)),
                "활동기록수": len(m_acts),
                "누적보이스룸(분)": sum(int(x.get("voice_minutes", 0)) for x in m_acts),
                "제재처리건수": len(m_warns),
            }
        )
    st.dataframe(pd.DataFrame(mod_overview), use_container_width=True, hide_index=True)

    st.markdown("#### 부방장 신규 등록 및 PIN 변경 (관리자)")
    c_add1, c_add2 = st.columns(2)
    with c_add1:
        with st.form("add_mod_form"):
            new_mod_name = st.text_input("신규 부방장 닉네임")
            new_mod_role = st.text_input("직책", value="부방장")
            new_mod_init_pts = st.number_input("초기 지급 포인트", min_value=0, max_value=100000, value=200, step=10)
            submitted_mod = st.form_submit_button("부방장 추가")
            if submitted_mod:
                if not is_admin:
                    st.error("사이드바에서 PIN 로그인 후 이용해 주세요.")
                elif not new_mod_name.strip():
                    st.error("닉네임을 입력해 주세요.")
                elif new_mod_name.strip() in db["moderators"]:
                    st.warning("이미 등록된 부방장입니다.")
                else:
                    db["moderators"][new_mod_name.strip()] = {
                        "role": new_mod_role.strip() or "부방장",
                        "points": int(new_mod_init_pts),
                        "bank_balance": 0,
                        "bank_loan": 0,
                        "chat_score": 0,
                        "manual_score": 0,
                    }
                    db["holdings"].setdefault(new_mod_name.strip(), {})
                    save_db(db)
                    st.success(f"{new_mod_name.strip()} 부방장이 등록되었습니다.")
                    st.rerun()

    with c_add2:
        with st.form("change_pin_form"):
            new_pin = st.text_input("새 관리자 PIN (4자 이상)", type="password")
            submitted_pin = st.form_submit_button("PIN 변경")
            if submitted_pin:
                if not is_admin:
                    st.error("사이드바에서 PIN 로그인 후 이용해 주세요.")
                elif len(new_pin.strip()) < 4:
                    st.error("PIN은 4자 이상 입력해 주세요.")
                else:
                    db["settings"]["admin_pin_hash"] = _hash_pin(new_pin.strip())
                    save_db(db)
                    st.success("관리자 PIN이 변경되었습니다.")


# ------------------------------------------------------------------------------
# TAB 2: 주간 통합 결산 (관리 실적 + 보이스룸 기록 자동 집계 + 소통/수동 조정 점수)
# ------------------------------------------------------------------------------
with tabs[1]:
    st.subheader("주간 통합 결산 시스템")
    st.caption("공식: 관리점수(건수×10) + 보이스룸점수(10분당 5점) + 소통점수 + 수동조정점수")

    sel_week = st.text_input("결산 대상 주차", value=db["meta"]["current_week"], key="weekly_target_week")
    wk_df = compute_weekly_scores(db, sel_week)
    st.dataframe(wk_df, use_container_width=True, hide_index=True)

    c_wk1, c_wk2 = st.columns([1, 2])
    with c_wk1:
        apply_pts_flag = st.checkbox("결산 시 부방장 보유 포인트에 즉시 합산", value=True)
        if st.button("주간 통합 결산 확정 실행", type="primary", use_container_width=True):
            if not is_admin:
                st.error("관리자 PIN 로그인 후 주간 결산을 실행할 수 있습니다.")
            else:
                recs = execute_weekly_settlement(db, sel_week, apply_points=apply_pts_flag)
                st.success(f"{sel_week} 주간 결산({len(recs)}건)이 완료되었습니다.")
                st.rerun()

    with c_wk2:
        if db["weekly_settlements"]:
            st.markdown("##### 최근 주간 결산 이력")
            st.dataframe(pd.DataFrame(db["weekly_settlements"]).tail(15), use_container_width=True, hide_index=True)


# ------------------------------------------------------------------------------
# TAB 3: 경고·밴 로그 & 보이스룸/관리 실적 입력
# ------------------------------------------------------------------------------
with tabs[2]:
    col_l, col_r = st.columns(2)

    with col_l:
        st.subheader("⚠️ 경고 · 밴(강퇴) 로그")
        with st.form("disc_log_form"):
            target_user = st.text_input("대상 유저 닉네임 / ID")
            action_type = st.selectbox("조치 유형", ["경고", "밴(영구강퇴)", "임시강퇴", "경고해제"])
            reason = st.text_input("사유 입력")
            disc_mod = st.selectbox("처리 부방장", options=list(db["moderators"].keys()), index=0)
            submitted_disc = st.form_submit_button("제재 로그 등록")
            if submitted_disc:
                if not target_user.strip() or not reason.strip():
                    st.error("대상과 사유를 모두 입력해 주세요.")
                else:
                    entry = {
                        "id": f"LOG-{len(db['disciplinary_logs']) + 1}",
                        "target_user": target_user.strip(),
                        "action_type": action_type,
                        "reason": reason.strip(),
                        "mod_name": disc_mod,
                        "active": action_type != "경고해제",
                        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    }
                    db["disciplinary_logs"].append(entry)
                    save_db(db)
                    send_ntfy(
                        db,
                        title=f"[{action_type}] {target_user.strip()}",
                        message=f"사유: {reason.strip()} (처리: {disc_mod})",
                        priority="high" if "밴" in action_type or "강퇴" in action_type else "default",
                    )
                    st.success("경고/밴 로그가 저장되었습니다.")
                    st.rerun()

        filter_type = st.selectbox("로그 필터", ["전체", "경고", "밴(영구강퇴)", "임시강퇴", "경고해제"])
        disc_rows = db["disciplinary_logs"]
        if filter_type != "전체":
            disc_rows = [r for r in disc_rows if r.get("action_type") == filter_type]
        st.dataframe(pd.DataFrame(disc_rows), use_container_width=True, hide_index=True)

    with col_r:
        st.subheader("🎙️ 관리 실적 · 보이스룸 · 소통/수동 점수 입력")
        with st.form("activity_log_form"):
            act_week = st.text_input("주차", value=db["meta"]["current_week"], key="act_week_input")
            act_mod = st.selectbox("부방장", options=list(db["moderators"].keys()), key="act_mod_select")
            mgmt_cnt = st.number_input("관리 실적 건수", min_value=0, max_value=500, value=1, step=1)
            voice_min = st.number_input("보이스룸 시간 (분)", min_value=0, max_value=3000, value=30, step=10)
            chat_sc = st.number_input("소통 점수", min_value=-200, max_value=1000, value=10, step=5)
            manual_sc = st.number_input("수동 조정 점수", min_value=-500, max_value=1000, value=0, step=5)
            act_note = st.text_input("비고 / 활동 메모")
            submitted_act = st.form_submit_button("실적 기록 저장")
            if submitted_act:
                rec = {
                    "id": f"ACT-{len(db['activity_logs']) + 1}",
                    "week": act_week.strip() or db["meta"]["current_week"],
                    "mod_name": act_mod,
                    "mgmt_count": int(mgmt_cnt),
                    "voice_minutes": int(voice_min),
                    "chat_score": int(chat_sc),
                    "manual_score": int(manual_sc),
                    "note": act_note.strip(),
                    "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                }
                db["activity_logs"].append(rec)
                save_db(db)
                st.success(f"{act_mod} 부방장 활동 실적이 저장되었습니다.")
                st.rerun()

        st.dataframe(pd.DataFrame(db["activity_logs"]).tail(15), use_container_width=True, hide_index=True)


# ------------------------------------------------------------------------------
# TAB 4: 포인트 상점
# ------------------------------------------------------------------------------
with tabs[3]:
    st.subheader("🛒 포인트 상점")
    shop_df = pd.DataFrame(db["shop_items"])
    st.dataframe(shop_df, use_container_width=True, hide_index=True)

    c_s1, c_s2 = st.columns(2)
    with c_s1:
        with st.form("buy_shop_item_form"):
            item_choices = {f"{it['name']} ({it['cost']}P / 재고 {it['stock']}개)": it["id"] for it in db["shop_items"]}
            sel_item_label = st.selectbox("구매할 아이템", options=list(item_choices.keys()))
            buy_qty = st.number_input("구매 수량", min_value=1, max_value=20, value=1, step=1)
            submitted_buy = st.form_submit_button("포인트로 구매")
            if submitted_buy:
                item_id = item_choices[sel_item_label]
                item = next((x for x in db["shop_items"] if x["id"] == item_id), None)
                cur_pts = int(db["moderators"][active_mod].get("points", 0))
                if item is None:
                    st.error("아이템을 찾을 수 없습니다.")
                elif int(item["stock"]) < int(buy_qty):
                    st.error("재고가 부족합니다.")
                elif cur_pts < int(item["cost"]) * int(buy_qty):
                    st.error("보유 포인트가 부족합니다.")
                else:
                    total_p = int(item["cost"]) * int(buy_qty)
                    db["moderators"][active_mod]["points"] = cur_pts - total_p
                    item["stock"] = int(item["stock"]) - int(buy_qty)
                    db["shop_orders"].append(
                        {
                            "order_id": f"SHP-{len(db['shop_orders']) + 1:04d}",
                            "mod_name": active_mod,
                            "item_name": item["name"],
                            "qty": int(buy_qty),
                            "total_points": total_p,
                            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        }
                    )
                    save_db(db)
                    st.success(f"'{item['name']}' {buy_qty}개 구매 완료! (-{total_p}P)")
                    st.rerun()

    with c_s2:
        with st.form("add_shop_item_form"):
            st.markdown("**상점 상품 추가 (관리자)**")
            new_it_name = st.text_input("상품명")
            new_it_cost = st.number_input("가격 (P)", min_value=10, max_value=50000, value=100, step=10)
            new_it_stock = st.number_input("초기 재고", min_value=1, max_value=500, value=10, step=1)
            new_it_desc = st.text_input("상품 설명")
            submitted_new_it = st.form_submit_button("상품 등록")
            if submitted_new_it:
                if not is_admin:
                    st.error("관리자 PIN 로그인 후 상품을 추가할 수 있습니다.")
                elif not new_it_name.strip():
                    st.error("상품명을 입력해 주세요.")
                else:
                    db["shop_items"].append(
                        {
                            "id": f"ITEM-{len(db['shop_items']) + 1:02d}",
                            "name": new_it_name.strip(),
                            "cost": int(new_it_cost),
                            "stock": int(new_it_stock),
                            "desc": new_it_desc.strip(),
                        }
                    )
                    save_db(db)
                    st.success("상점 상품이 등록되었습니다.")
                    st.rerun()

    if db["shop_orders"]:
        st.markdown("##### 최근 상점 구매 내역")
        st.dataframe(pd.DataFrame(db["shop_orders"]).tail(15), use_container_width=True, hide_index=True)


# ------------------------------------------------------------------------------
# TAB 5: 알바 예약 및 인증
# ------------------------------------------------------------------------------
with tabs[4]:
    st.subheader("💼 알바 예약 및 인증")
    st.dataframe(pd.DataFrame(db["alba_tasks"]), use_container_width=True, hide_index=True)

    c_a1, c_a2 = st.columns(2)
    with c_a1:
        with st.form("alba_submit_form"):
            alba_map = {f"{t['title']} (+{t['reward']}P)": t for t in db["alba_tasks"]}
            sel_alba_label = st.selectbox("알바 업무 선택", options=list(alba_map.keys()))
            proof_note = st.text_area("수행 인증 내용 / 스크린샷 설명", placeholder="수행 시간, 처리 내역 등을 입력하세요.")
            submitted_alba = st.form_submit_button("알바 예약 및 인증 제출")
            if submitted_alba:
                task_obj = alba_map[sel_alba_label]
                if not proof_note.strip():
                    st.error("인증 내용을 입력해 주세요.")
                else:
                    db["alba_submissions"].append(
                        {
                            "sub_id": f"ALB-{len(db['alba_submissions']) + 1:04d}",
                            "mod_name": active_mod,
                            "task_id": task_obj["id"],
                            "task_title": task_obj["title"],
                            "reward": int(task_obj["reward"]),
                            "proof": proof_note.strip(),
                            "status": "승인대기",
                            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        }
                    )
                    save_db(db)
                    st.success("알바 인증이 제출되었습니다. 관리자 승인을 기다려 주세요.")
                    st.rerun()

    with c_a2:
        st.markdown("**알바 인증 승인 / 반려 (관리자)**")
        pending_subs = [s for s in db["alba_submissions"] if s.get("status") == "승인대기"]
        if pending_subs:
            sub_choices = {f"{s['sub_id']} | {s['mod_name']} | {s['task_title']} (+{s['reward']}P)": s["sub_id"] for s in pending_subs}
            sel_sub_id = st.selectbox("승인 대기 건 선택", options=list(sub_choices.keys()))
            target_sub_id = sub_choices[sel_sub_id]
            b_ok, b_no = st.columns(2)
            with b_ok:
                if st.button("인증 승인 및 포인트 지급", use_container_width=True):
                    if not is_admin:
                        st.error("관리자 PIN 로그인 후 승인할 수 있습니다.")
                    else:
                        sub_item = next((x for x in db["alba_submissions"] if x["sub_id"] == target_sub_id), None)
                        if sub_item and sub_item["status"] == "승인대기":
                            sub_item["status"] = "승인완료"
                            m_name = sub_item["mod_name"]
                            db["moderators"][m_name]["points"] = int(db["moderators"][m_name].get("points", 0)) + int(sub_item["reward"])
                            save_db(db)
                            st.success(f"{m_name}님에게 {sub_item['reward']}P 지급 완료!")
                            st.rerun()
            with b_no:
                if st.button("인증 반려", use_container_width=True):
                    if not is_admin:
                        st.error("관리자 PIN 로그인 후 반려할 수 있습니다.")
                    else:
                        sub_item = next((x for x in db["alba_submissions"] if x["sub_id"] == target_sub_id), None)
                        if sub_item and sub_item["status"] == "승인대기":
                            sub_item["status"] = "반려"
                            save_db(db)
                            st.info("인증 건이 반려 처리되었습니다.")
                            st.rerun()
        else:
            st.info("현재 승인 대기 중인 알바 인증이 없습니다.")

    if db["alba_submissions"]:
        st.markdown("##### 전체 알바 신청·인증 내역")
        st.dataframe(pd.DataFrame(db["alba_submissions"]), use_container_width=True, hide_index=True)


# ------------------------------------------------------------------------------
# TAB 6: 건의함 & 실시간 채팅
# ------------------------------------------------------------------------------
with tabs[5]:
    col_sug, col_cht = st.columns(2)

    with col_sug:
        st.subheader("💡 건의함")
        with st.form("suggestion_form"):
            sug_cat = st.selectbox("분류", ["정산/규칙", "상점/경제", "이벤트/클랜", "시스템/기타"])
            sug_title = st.text_input("건의 제목")
            sug_content = st.text_area("건의 내용")
            submitted_sug = st.form_submit_button("건의 등록")
            if submitted_sug:
                if not sug_title.strip() or not sug_content.strip():
                    st.error("제목과 내용을 모두 입력해 주세요.")
                else:
                    db["suggestions"].append(
                        {
                            "id": f"SUG-{len(db['suggestions']) + 1}",
                            "author": active_mod,
                            "category": sug_cat,
                            "title": sug_title.strip(),
                            "content": sug_content.strip(),
                            "status": "접수됨",
                            "admin_reply": "",
                            "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        }
                    )
                    save_db(db)
                    st.success("건의가 등록되었습니다.")
                    st.rerun()

        st.dataframe(pd.DataFrame(db["suggestions"]), use_container_width=True, hide_index=True)

    with col_cht:
        st.subheader("💬 부방장 실시간 채팅")
        for msg in db["live_chat"][-25:]:
            st.markdown(f"**[{msg.get('created_at', '')[11:19]}] {msg.get('sender')} ({msg.get('role')})**: {msg.get('message')}")

        with st.form("live_chat_form", clear_on_submit=True):
            chat_msg = st.text_input("메시지 입력", placeholder="부방장 공지나 공유할 내용을 입력하세요...")
            submitted_chat = st.form_submit_button("전송")
            if submitted_chat and chat_msg.strip():
                db["live_chat"].append(
                    {
                        "id": f"CHAT-{len(db['live_chat']) + 1}",
                        "sender": active_mod,
                        "role": db["moderators"].get(active_mod, {}).get("role", "부방장"),
                        "message": chat_msg.strip(),
                        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    }
                )
                save_db(db)
                st.rerun()


# ------------------------------------------------------------------------------
# TAB 7: 가상 은행 (예금/출금/대출/상환)
# ------------------------------------------------------------------------------
with tabs[6]:
    st.subheader("🏦 부방장 가상 은행")
    b_info = db["moderators"].get(active_mod, {})
    cur_wallet = int(b_info.get("points", 0))
    cur_deposit = int(b_info.get("bank_balance", 0))
    cur_loan = int(b_info.get("bank_loan", 0))

    bc1, bc2, bc3 = st.columns(3)
    bc1.metric("지갑 포인트", f"{cur_wallet:,} P")
    bc2.metric("은행 예금 잔액", f"{cur_deposit:,} P")
    bc3.metric("현재 대출 잔액", f"{cur_loan:,} P")

    with st.form("bank_tx_form"):
        tx_type = st.selectbox("거래 종류", ["예금(지갑→은행)", "출금(은행→지갑)", "대출받기(최대 1,000P)", "대출상환"])
        tx_amount = st.number_input("금액 (P)", min_value=10, max_value=100000, value=100, step=10)
        tx_note = st.text_input("메모 (선택)")
        submitted_bank = st.form_submit_button("은행 거래 실행")
        if submitted_bank:
            amt = int(tx_amount)
            ok = False
            err_msg = ""
            if tx_type == "예금(지갑→은행)":
                if cur_wallet >= amt:
                    b_info["points"] = cur_wallet - amt
                    b_info["bank_balance"] = cur_deposit + amt
                    ok = True
                else:
                    err_msg = "지갑 포인트가 부족합니다."
            elif tx_type == "출금(은행→지갑)":
                if cur_deposit >= amt:
                    b_info["bank_balance"] = cur_deposit - amt
                    b_info["points"] = cur_wallet + amt
                    ok = True
                else:
                    err_msg = "예금 잔액이 부족합니다."
            elif tx_type == "대출받기(최대 1,000P)":
                if cur_loan + amt <= 1000:
                    b_info["bank_loan"] = cur_loan + amt
                    b_info["points"] = cur_wallet + amt
                    ok = True
                else:
                    err_msg = "대출 한도(1,000P)를 초과합니다."
            elif tx_type == "대출상환":
                repay_amt = min(amt, cur_loan)
                if repay_amt <= 0:
                    err_msg = "상환할 대출 잔액이 없습니다."
                elif cur_wallet < repay_amt:
                    err_msg = "상환할 지갑 포인트가 부족합니다."
                else:
                    b_info["points"] = cur_wallet - repay_amt
                    b_info["bank_loan"] = cur_loan - repay_amt
                    amt = repay_amt
                    ok = True

            if ok:
                db["bank_transactions"].append(
                    {
                        "id": f"BNK-{len(db['bank_transactions']) + 1}",
                        "mod_name": active_mod,
                        "tx_type": tx_type,
                        "amount": amt,
                        "balance_after": int(b_info.get("bank_balance", 0)),
                        "note": tx_note.strip(),
                        "created_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    }
                )
                save_db(db)
                st.success(f"{tx_type} {amt:,}P 처리 완료!")
                st.rerun()
            else:
                st.error(err_msg)

    if db["bank_transactions"]:
        st.markdown("##### 최근 은행 거래 내역")
        st.dataframe(pd.DataFrame(db["bank_transactions"]).tail(20), use_container_width=True, hide_index=True)


# ------------------------------------------------------------------------------
# TAB 8: KBO 10개 구단 가상 주식 거래소
# ------------------------------------------------------------------------------
with tabs[7]:
    st.subheader("📈 KBO 10개 구단 가상 주식 거래소")
    st.caption("포인트 기반 매수/매도 체결 및 구단별 변동률 반영 시스템")

    stock_df = pd.DataFrame(db["stocks"])
    st.dataframe(stock_df, use_container_width=True, hide_index=True)

    c_st1, c_st2 = st.columns(2)
    with c_st1:
        with st.form("stock_order_form"):
            st.markdown("**주식 매수 / 매도 주문**")
            stock_map = {f"{s['name']} ({s['ticker']}) - 현재가 {s['price']}P": s["ticker"] for s in db["stocks"]}
            sel_stock_label = st.selectbox("종목 선택", options=list(stock_map.keys()))
            order_side = st.radio("주문 구분", ["매수", "매도"], horizontal=True)
            order_qty = st.number_input("주문 수량 (주)", min_value=1, max_value=500, value=1, step=1)
            submitted_order = st.form_submit_button("주문 체결")
            if submitted_order:
                ok_ord, msg_ord = place_stock_order(db, active_mod, stock_map[sel_stock_label], order_side, int(order_qty))
                if ok_ord:
                    st.success(msg_ord)
                    st.rerun()
                else:
                    st.error(msg_ord)

    with c_st2:
        with st.form("stock_shock_form"):
            st.markdown("**시장 시세 변동 반영 (관리자)**")
            shock_target = st.selectbox("변동 대상 구단", options=[s["ticker"] for s in db["stocks"]])
            shock_pct = st.slider("변동률 (%)", min_value=-30.0, max_value=30.0, value=5.0, step=0.5)
            apply_all_random = st.checkbox("전 구단 -5%~+5% 일괄 시세 반영", value=False)
            submitted_shock = st.form_submit_button("시세 업데이트 실행")
            if submitted_shock:
                if not is_admin:
                    st.error("관리자 PIN 로그인 후 시세를 변동할 수 있습니다.")
                else:
                    shocks: Dict[str, float] = {}
                    if apply_all_random:
                        for idx, s in enumerate(db["stocks"]):
                            shocks[s["ticker"]] = round(((idx % 5) - 2) * 1.5, 2)
                    shocks[shock_target] = float(shock_pct)
                    update_stock_prices(db, shocks)
                    send_ntfy(
                        db,
                        title="[KBO 주식 거래소] 시세 업데이트",
                        message=f"{shock_target} {shock_pct:+.1f}% 반영 완료",
                    )
                    st.success("주식 시세가 업데이트되었습니다.")
                    st.rerun()

    st.markdown("##### 내 보유 종목 및 평가금액")
    my_holdings = db.get("holdings", {}).get(active_mod, {})
    price_lookup = {s["ticker"]: s for s in db["stocks"]}
    hold_rows = []
    total_eval = 0
    for tkr, q in my_holdings.items():
        if int(q) > 0 and tkr in price_lookup:
            p = int(price_lookup[tkr]["price"])
            eval_amt = p * int(q)
            total_eval += eval_amt
            hold_rows.append(
                {
                    "구단": price_lookup[tkr]["name"],
                    "티커": tkr,
                    "보유수량": int(q),
                    "현재가(P)": p,
                    "평가금액(P)": eval_amt,
                    "등락률(%)": price_lookup[tkr]["change_pct"],
                }
            )
    if hold_rows:
        st.dataframe(pd.DataFrame(hold_rows), use_container_width=True, hide_index=True)
    else:
        st.info("현재 보유 중인 주식이 없습니다.")
    st.metric(f"{active_mod} 총 주식 평가금액", f"{total_eval:,} P")

    if db["stock_orders"]:
        st.markdown("##### 최근 주식 체결 내역")
        st.dataframe(pd.DataFrame(db["stock_orders"]).tail(15), use_container_width=True, hide_index=True)


# ------------------------------------------------------------------------------
# TAB 9: 월말 결산
# ------------------------------------------------------------------------------
with tabs[8]:
    st.subheader("📅 월말 결산")
    sel_month = st.text_input("결산 대상 월 (YYYY-MM)", value=db["meta"]["current_month"], key="monthly_target_month")
    if st.button("월말 결산 스냅샷 생성", type="primary"):
        if not is_admin:
            st.error("관리자 PIN 로그인 후 월말 결산을 실행할 수 있습니다.")
        else:
            rec = execute_monthly_settlement(db, sel_month.strip() or db["meta"]["current_month"])
            st.success(f"{rec['month']} 월말 결산 스냅샷이 저장되었습니다.")
            st.rerun()

    if db["monthly_settlements"]:
        st.dataframe(pd.DataFrame(db["monthly_settlements"]), use_container_width=True, hide_index=True)
    else:
        st.info("아직 저장된 월말 결산 기록이 없습니다.")
