from datetime import datetime, time, timedelta
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo
import random

import pandas as pd
import streamlit as st

# ==============================================================================
# 1. 기본 설정 및 상수 (이원화 재화: 관리/활동 'p' vs 주식 '원' / 1p <-> 1,000원 환전)
# ==============================================================================
st.set_page_config(
    page_title="야찐방 부방 관리자 앱",
    page_icon="🛡️",
    layout="wide",
)

KST = ZoneInfo("Asia/Seoul")

# 등급 체계: MP, MS, M1 ~ M4
RANKS = ["MP", "MS", "M1", "M2", "M3", "M4"]

# KBO 10구단 종목 (모두 5,000원 시작, 매도 수수료 일괄 5%, 1원 단위 사사오입 반올림)
KBO_TEAMS = [
    "LG 트윈스",
    "한화 이글스",
    "SSG 랜더스",
    "삼성 라이온즈",
    "NC 다이노스",
    "KT 위즈",
    "롯데 자이언츠",
    "KIA 타이거즈",
    "두산 베어스",
    "키움 히어로즈",
]

EXCHANGE_RATE = 1000          # 환전 비율: 1p <-> 1,000원
INITIAL_POINT = 100           # 기본 지급 포인트: 100p (활동/상점/휴가 재화)
INITIAL_WON = 100_000         # 기본 지급 주식 자금: 100,000원 (주식 전용 재화)
INITIAL_PRICE = 5000          # 구단별 시작 주가: 5,000원
SELL_FEE_RATE = 0.05          # 주식 매도 수수료: 일괄 5%
MIN_PRICE = 100               # 최소 주가: 100원
UPDATE_INTERVAL_MIN = 3       # 주가 변동 주기: 3분


def round_won(value: float | int) -> int:
    """일반 반올림(사사오입)으로 정수 원 단위 반환"""
    return int(Decimal(str(value)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def format_won(amount: int) -> str:
    """주식 계좌/시세/수수료 표기 ('원')"""
    return f"{amount:,}원"


def format_p(amount: int) -> str:
    """관리/활동/상점/휴가 표기 ('p')"""
    return f"{amount:,}p"


def now_kst() -> datetime:
    return datetime.now(KST)


def is_buy_allowed(current_dt: datetime) -> tuple[bool, str]:
    """00:00 ~ 07:00 주식 매수 제한 체크"""
    t = current_dt.time()
    if time(0, 0) <= t < time(7, 0):
        return False, "⏰ 00:00 ~ 07:00 동안은 주식 매수가 제한됩니다. (매도·환전·관리 기능 가능)"
    return True, "✅ 주식 매수 가능 시간입니다."


# ==============================================================================
# 2. 상태 초기화 및 이원화 재화 / 환전 로직
# ==============================================================================
def init_state():
    now = now_kst()

    if "moderators" not in st.session_state:
        st.session_state.moderators = {
            "망고샤베트": {
                "rank": "M4",
                "point": 150,       # 일반 활동/상점/휴가 재화 (p)
                "won": 150_000,     # 주식 전용 재화 (원)
                "vacation_days": 3,
                "activity_logs": 24,
                "on_vacation": False,
            },
            "알겠서현": {
                "rank": "M3",
                "point": 120,
                "won": 120_000,
                "vacation_days": 2,
                "activity_logs": 19,
                "on_vacation": False,
            },
            "야친놈": {
                "rank": "M2",
                "point": 105,
                "won": 105_000,
                "vacation_days": 1,
                "activity_logs": 15,
                "on_vacation": False,
            },
            "공백": {
                "rank": "MS",
                "point": 100,
                "won": 100_000,
                "vacation_days": 1,
                "activity_logs": 11,
                "on_vacation": False,
            },
        }

    if "pending_approvals" not in st.session_state:
        st.session_state.pending_approvals = [
            {
                "id": "REQ-101",
                "applicant": "닌자종열",
                "target_rank": "M1",
                "note": "컴프야V26 방 부방 승급 및 인증 요청",
                "status": "대기중",
            },
            {
                "id": "REQ-102",
                "applicant": "기아 ㅎㅇㅌ",
                "target_rank": "M2",
                "note": "주말 활동 로그 정산 및 휴가 전환 신청",
                "status": "대기중",
            },
        ]

    if "alba_tasks" not in st.session_state:
        st.session_state.alba_tasks = [
            {
                "id": "ALBA-1",
                "title": "오픈채팅 공지 점검 및 신규 유입 환영",
                "reward_p": 15,
                "assignee": "미배정",
                "done": False,
            },
            {
                "id": "ALBA-2",
                "title": "내전/이벤트 대진표 및 결과 정리",
                "reward_p": 25,
                "assignee": "미배정",
                "done": False,
            },
        ]

    if "shop_items" not in st.session_state:
        st.session_state.shop_items = [
            {"name": "휴가권 +1일", "price_p": 30, "desc": "부방 휴가 일수 1일 추가"},
            {"name": "우선 알바 배정권", "price_p": 20, "desc": "원하는 알바 업무 우선 선택"},
            {"name": "프로필 특별 뱃지", "price_p": 50, "desc": "관리자 보드 전용 뱃지 부여"},
        ]

    if "ntfy_logs" not in st.session_state:
        st.session_state.ntfy_logs = [
            f"[{now.strftime('%H:%M:%S')}] [ntfy] 야찐방 관리자 앱 초기화 (재화 분리: p / 주식 원, 1p↔1,000원)"
        ]

    if "exchange_logs" not in st.session_state:
        st.session_state.exchange_logs = []

    # KBO 10구단 주식 상태 (주식 전용 재화: 원 / 시작가 5,000원 / 수수료 5% 반올림)
    if "stock_prices" not in st.session_state:
        st.session_state.stock_prices = {team: INITIAL_PRICE for team in KBO_TEAMS}

    if "stock_prev_prices" not in st.session_state:
        st.session_state.stock_prev_prices = {team: INITIAL_PRICE for team in KBO_TEAMS}

    if "stock_history" not in st.session_state:
        st.session_state.stock_history = [
            {"시간": now.strftime("%H:%M:%S"), **st.session_state.stock_prices}
        ]

    if "stock_last_updated" not in st.session_state:
        st.session_state.stock_last_updated = now

    if "portfolios" not in st.session_state:
        st.session_state.portfolios = {}

    if "trade_logs" not in st.session_state:
        st.session_state.trade_logs = []

    if "room_metrics" not in st.session_state:
        st.session_state.room_metrics = {"members": 50, "msg_3m": 30}


def push_ntfy(message: str):
    ts = now_kst().strftime("%H:%M:%S")
    st.session_state.ntfy_logs.insert(0, f"[{ts}] [ntfy] {message}")
    st.session_state.ntfy_logs = st.session_state.ntfy_logs[:30]


def ensure_user(name: str) -> dict:
    clean = name.strip()
    if clean not in st.session_state.moderators:
        st.session_state.moderators[clean] = {
            "rank": "MP",
            "point": INITIAL_POINT,
            "won": INITIAL_WON,
            "vacation_days": 0,
            "activity_logs": 0,
            "on_vacation": False,
        }
    return st.session_state.moderators[clean]


def exchange_p_to_won(user_name: str, p_amount: int) -> tuple[bool, str]:
    """포인트(p) -> 주식 자금(원) 환전 (1p = 1,000원)"""
    if p_amount <= 0:
        return False, "환전할 포인트는 1p 이상이어야 합니다."
    user = ensure_user(user_name)
    if user["point"] < p_amount:
        return False, f"보유 포인트가 부족합니다. (보유: {format_p(user['point'])})"

    won_gained = p_amount * EXCHANGE_RATE
    user["point"] -= p_amount
    user["won"] += won_gained

    ts = now_kst().strftime("%H:%M:%S")
    log = f"[{ts}] {user_name} | p → 원 환전 | -{format_p(p_amount)} → +{format_won(won_gained)}"
    st.session_state.exchange_logs.insert(0, log)
    push_ntfy(f"{user_name}: {format_p(p_amount)} → {format_won(won_gained)} 환전")
    return True, f"✅ {format_p(p_amount)} → {format_won(won_gained)} 환전 완료!"


def exchange_won_to_p(user_name: str, p_target: int) -> tuple[bool, str]:
    """주식 자금(원) -> 포인트(p) 환전 (1,000원 = 1p)"""
    if p_target <= 0:
        return False, "환전받을 포인트는 1p 이상이어야 합니다."
    user = ensure_user(user_name)
    won_needed = p_target * EXCHANGE_RATE
    if user["won"] < won_needed:
        return False, f"보유 주식 현금이 부족합니다. (필요: {format_won(won_needed)} / 보유: {format_won(user['won'])})"

    user["won"] -= won_needed
    user["point"] += p_target

    ts = now_kst().strftime("%H:%M:%S")
    log = f"[{ts}] {user_name} | 원 → p 환전 | -{format_won(won_needed)} → +{format_p(p_target)}"
    st.session_state.exchange_logs.insert(0, log)
    push_ntfy(f"{user_name}: {format_won(won_needed)} → {format_p(p_target)} 환전")
    return True, f"✅ {format_won(won_needed)} → {format_p(p_target)} 환전 완료!"


def update_kbo_prices(members: int, msg_3m: int, force: bool = False) -> bool:
    now = now_kst()
    if not force and (now - st.session_state.stock_last_updated) < timedelta(minutes=UPDATE_INTERVAL_MIN):
        return False

    st.session_state.stock_prev_prices = st.session_state.stock_prices.copy()
    market_shift = ((members - 50) * 0.0015) + (((msg_3m - 30) / 30) * 0.01)

    for team in KBO_TEAMS:
        old_p = st.session_state.stock_prices[team]
        noise = random.uniform(-0.035, 0.035)
        rate = max(-0.08, min(0.08, market_shift + noise))
        new_p = max(MIN_PRICE, round_won(old_p * (1 + rate)))
        st.session_state.stock_prices[team] = new_p

    st.session_state.stock_last_updated = now
    st.session_state.stock_history.append(
        {"시간": now.strftime("%H:%M:%S"), **st.session_state.stock_prices}
    )
    st.session_state.stock_history = st.session_state.stock_history[-60:]
    push_ntfy(f"KBO 10구단 주가 갱신 완료 (인원 {members}명 / 3분 메시지 {msg_3m}건)")
    return True


def buy_kbo_stock(user_name: str, team: str, shares: int) -> tuple[bool, str]:
    now = now_kst()
    allowed, msg = is_buy_allowed(now)
    if not allowed:
        return False, msg
    if shares <= 0:
        return False, "매수 수량은 1주 이상이어야 합니다."

    user = ensure_user(user_name)
    price = st.session_state.stock_prices[team]
    cost = price * shares

    if user["won"] < cost:
        return False, f"주식 계좌 잔액(원)이 부족합니다. 필요: {format_won(cost)} / 보유: {format_won(user['won'])}"

    pf = st.session_state.portfolios.setdefault(user_name, {})
    prev = pf.get(team, {"shares": 0, "avg_price": 0})
    new_shares = prev["shares"] + shares
    new_avg = round_won(((prev["avg_price"] * prev["shares"]) + cost) / new_shares)

    user["won"] -= cost
    pf[team] = {"shares": new_shares, "avg_price": new_avg}

    log = f"[{now.strftime('%H:%M:%S')}] {user_name} | 매수 | {team} {shares}주 ({format_won(price)} × {shares} = {format_won(cost)})"
    st.session_state.trade_logs.insert(0, log)
    push_ntfy(f"{user_name}님이 {team} {shares}주 매수 ({format_won(cost)})")
    return True, f"✅ {team} {shares}주 매수 완료 ({format_won(cost)} 차감)"


def sell_kbo_stock(user_name: str, team: str, shares: int) -> tuple[bool, str]:
    now = now_kst()
    user = ensure_user(user_name)
    pf = st.session_state.portfolios.setdefault(user_name, {})
    owned = pf.get(team, {"shares": 0, "avg_price": 0})["shares"]

    if shares <= 0 or shares > owned:
        return False, f"보유 수량이 부족합니다. (현재 {team} 보유: {owned}주)"

    price = st.session_state.stock_prices[team]
    gross = price * shares
    fee = round_won(gross * SELL_FEE_RATE)  # 매도 수수료 5% 사사오입 반올림
    net = gross - fee

    user["won"] += net
    rem = owned - shares
    if rem == 0:
        pf.pop(team, None)
    else:
        pf[team]["shares"] = rem

    log = (
        f"[{now.strftime('%H:%M:%S')}] {user_name} | 매도 | {team} {shares}주 "
        f"(총액 {format_won(gross)} / 수수료 5% {format_won(fee)} / 정산 {format_won(net)})"
    )
    st.session_state.trade_logs.insert(0, log)
    push_ntfy(f"{user_name}님이 {team} {shares}주 매도 (정산 {format_won(net)})")
    return True, f"✅ {team} {shares}주 매도 완료 | 수수료 5%: {format_won(fee)}, 실수령액: {format_won(net)}"


# ==============================================================================
# 3. 메인 UI 렌더링
# ==============================================================================
def main():
    init_state()
    update_kbo_prices(
        st.session_state.room_metrics["members"],
        st.session_state.room_metrics["msg_3m"],
        force=False,
    )

    now = now_kst()
    st.title("🛡️ 야찐방 부방 관리자 앱")
    st.caption(
        "재화 이원화: [일반 포인트(p): 활동·상점·휴가] / [주식 자금(원): KBO 10구단 거래] | "
        "양방향 환전: 1p ↔ 1,000원"
    )

    # 사이드바: 접속자 두 가지 재화 현황 및 빠른 환전소
    with st.sidebar:
        st.header("👤 접속 계정")
        active_user = st.text_input("관리자/부방 닉네임", value="망고샤베트").strip() or "관리자"
        user_data = ensure_user(active_user)

        user_pf = st.session_state.portfolios.get(active_user, {})
        stock_eval = sum(
            st.session_state.stock_prices[t] * info["shares"]
            for t, info in user_pf.items()
        )
        total_won = user_data["won"] + stock_eval

        st.metric("현재 등급", user_data["rank"])
        c_p, c_w = st.columns(2)
        c_p.metric("보유 포인트", format_p(user_data["point"]))
        c_w.metric("주식 현금", format_won(user_data["won"]))
        st.metric("주식 평가액 / 총 주식자산", f"{format_won(stock_eval)} / {format_won(total_won)}")
        st.metric("잔여 휴가", f"{user_data['vacation_days']}일")

        st.divider()
        st.subheader("💱 재화 환전소 (1p ↔ 1,000원)")
        ex_dir = st.radio(
            "환전 방향",
            ["p → 원 (주식 자금 충전)", "원 → p (활동 포인트 전환)"],
            key="side_ex_dir",
        )
        if ex_dir.startswith("p → 원"):
            max_p = max(1, user_data["point"])
            ex_p = st.number_input("사용할 포인트 (p)", min_value=1, max_value=max_p, value=1, key="ex_p_in")
            st.caption(f"수령 예정 주식 자금: **{format_won(int(ex_p) * EXCHANGE_RATE)}**")
            if st.button("p → 원 환전하기", use_container_width=True, disabled=user_data["point"] < 1):
                ok, msg = exchange_p_to_won(active_user, int(ex_p))
                (st.success if ok else st.error)(msg)
                if ok:
                    st.rerun()
        else:
            max_conv_p = max(1, user_data["won"] // EXCHANGE_RATE)
            ex_w_p = st.number_input(
                "전환받을 포인트 (p)",
                min_value=1,
                max_value=max_conv_p,
                value=1,
                key="ex_w_in",
            )
            st.caption(f"차감 예정 주식 현금: **{format_won(int(ex_w_p) * EXCHANGE_RATE)}**")
            if st.button(
                "원 → p 환전하기",
                use_container_width=True,
                disabled=user_data["won"] < EXCHANGE_RATE,
            ):
                ok, msg = exchange_won_to_p(active_user, int(ex_w_p))
                (st.success if ok else st.error)(msg)
                if ok:
                    st.rerun()

        st.divider()
        st.subheader("🔔 최근 ntfy 알림")
        for n_msg in st.session_state.ntfy_logs[:5]:
            st.caption(n_msg)

    # 메인 탭: 관리 기능(p 기반) + 환전 내역 + KBO 10구단 주식(원 기반)
    tabs = st.tabs(
        [
            "📋 부방 활동·등급·휴가 (p)",
            "✅ 인증 승인",
            "🛒 상점 (p 결제)",
            "💼 알바 관리 (p 보상)",
            "⚾ KBO 10구단 주식 (원)",
        ]
    )

    # --------------------------------------------------------------------------
    # 탭 1: 부방 활동 로그 · 등급 · 휴가 관리 (포인트 p 재화)
    # --------------------------------------------------------------------------
    with tabs[0]:
        st.subheader("부방 현황 (포인트 p / 주식 자금 원 분리 표시)")
        rows = []
        for name, info in st.session_state.moderators.items():
            pf = st.session_state.portfolios.get(name, {})
            ev = sum(st.session_state.stock_prices[t] * d["shares"] for t, d in pf.items())
            rows.append(
                {
                    "닉네임": name,
                    "등급": info["rank"],
                    "보유 포인트(p)": format_p(info["point"]),
                    "주식 현금(원)": format_won(info["won"]),
                    "주식 평가액(원)": format_won(ev),
                    "활동 로그": f"{info['activity_logs']}건",
                    "휴가 잔여": f"{info['vacation_days']}일",
                    "휴가중": "휴가중" if info["on_vacation"] else "정상",
                }
            )
        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

        c1, c2, c3 = st.columns(3)
        with c1:
            st.markdown("#### 📝 활동 로그 기록 & 포인트(p) 지급")
            target_m = st.selectbox("대상 부방", list(st.session_state.moderators.keys()), key="act_m")
            log_desc = st.text_input("활동 내역", placeholder="예: 오픈채팅 공지/정리 수행")
            reward_p = st.number_input("지급 포인트 (p)", min_value=0, step=5, value=10)
            if st.button("활동 로그 등록", use_container_width=True):
                m_obj = st.session_state.moderators[target_m]
                m_obj["activity_logs"] += 1
                m_obj["point"] += int(reward_p)
                desc_txt = log_desc.strip() or "정기 관리 활동"
                push_ntfy(f"{target_m} 활동 로그 등록 ({desc_txt}) / +{format_p(int(reward_p))}")
                st.success(f"{target_m} 활동 로그 등록 및 {format_p(int(reward_p))} 지급 완료!")
                st.rerun()

        with c2:
            st.markdown("#### 🏅 등급 조정 (MP / MS / M1~M4)")
            rank_m = st.selectbox("등급 변경 대상", list(st.session_state.moderators.keys()), key="rk_m")
            cur_rk = st.session_state.moderators[rank_m]["rank"]
            new_rk = st.selectbox(
                "새 등급",
                RANKS,
                index=RANKS.index(cur_rk) if cur_rk in RANKS else 0,
                key="new_rk_sel",
            )
            if st.button("등급 반영", use_container_width=True):
                st.session_state.moderators[rank_m]["rank"] = new_rk
                push_ntfy(f"{rank_m} 등급이 {new_rk}(으)로 변경되었습니다.")
                st.success(f"{rank_m} 등급 → {new_rk} 반영 완료")
                st.rerun()

        with c3:
            st.markdown("#### 🏖️ 휴가 관리 & 포인트(p) 전환")
            vac_m = st.selectbox("휴가 대상 부방", list(st.session_state.moderators.keys()), key="vac_m")
            vac_obj = st.session_state.moderators[vac_m]
            vac_days_add = st.number_input("휴가 일수 지급/차감", min_value=-10, max_value=30, value=1)
            vac_state = st.checkbox("현재 휴가 상태", value=vac_obj["on_vacation"])
            if st.button("휴가 상태 저장", use_container_width=True):
                vac_obj["vacation_days"] = max(0, vac_obj["vacation_days"] + int(vac_days_add))
                vac_obj["on_vacation"] = vac_state
                push_ntfy(f"{vac_m} 휴가 업데이트 (잔여 {vac_obj['vacation_days']}일, 휴가중={vac_state})")
                st.success("휴가 정보가 업데이트되었습니다.")
                st.rerun()

            if st.button("30p → 휴가 1일 전환", use_container_width=True):
                if vac_obj["point"] >= 30:
                    vac_obj["point"] -= 30
                    vac_obj["vacation_days"] += 1
                    push_ntfy(f"{vac_m}님이 30p를 사용해 휴가 1일을 전환했습니다.")
                    st.success("30p 차감 및 휴가 1일 추가 완료!")
                    st.rerun()
                else:
                    st.error("보유 포인트가 30p 미만입니다.")

        if st.session_state.exchange_logs:
            st.divider()
            st.markdown("#### 💱 최근 p ↔ 원 환전 내역")
            for ex_log in st.session_state.exchange_logs[:8]:
                st.text(ex_log)

    # --------------------------------------------------------------------------
    # 탭 2: 인증 승인
    # --------------------------------------------------------------------------
    with tabs[1]:
        st.subheader("부방 인증 및 승급 승인 대기열")
        for idx, req in enumerate(st.session_state.pending_approvals):
            with st.container(border=True):
                col_a, col_b = st.columns([3, 1])
                with col_a:
                    st.write(f"**[{req['id']}] {req['applicant']}** → 희망 등급: **{req['target_rank']}** | 상태: **{req['status']}**")
                    st.caption(req["note"])
                with col_b:
                    if req["status"] == "대기중":
                        b1, b2 = st.columns(2)
                        if b1.button("승인", key=f"app_ok_{idx}", type="primary"):
                            req["status"] = "승인됨"
                            u = ensure_user(req["applicant"])
                            u["rank"] = req["target_rank"]
                            push_ntfy(f"{req['applicant']} 인증/승급({req['target_rank']}) 승인 완료")
                            st.rerun()
                        if b2.button("반려", key=f"app_no_{idx}"):
                            req["status"] = "반려됨"
                            push_ntfy(f"{req['applicant']} 요청이 반려되었습니다.")
                            st.rerun()

    # --------------------------------------------------------------------------
    # 탭 3: 상점 (포인트 p 결제)
    # --------------------------------------------------------------------------
    with tabs[2]:
        st.subheader(f"관리자 상점 (결제 재화: 포인트 p | {active_user} 보유: {format_p(user_data['point'])})")
        s_cols = st.columns(len(st.session_state.shop_items))
        for i, item in enumerate(st.session_state.shop_items):
            with s_cols[i]:
                with st.container(border=True):
                    st.markdown(f"### {item['name']}")
                    st.write(item["desc"])
                    st.markdown(f"**가격: {format_p(item['price_p'])}**")
                    if st.button("구매하기", key=f"buy_shop_{i}", use_container_width=True):
                        if user_data["point"] >= item["price_p"]:
                            user_data["point"] -= item["price_p"]
                            if "휴가권" in item["name"]:
                                user_data["vacation_days"] += 1
                            push_ntfy(f"{active_user}님이 '{item['name']}'({format_p(item['price_p'])}) 구매")
                            st.success(f"'{item['name']}' 구매 완료!")
                            st.rerun()
                        else:
                            st.error("보유 포인트(p)가 부족합니다.")

    # --------------------------------------------------------------------------
    # 탭 4: 알바 관리 (포인트 p 보상)
    # --------------------------------------------------------------------------
    with tabs[3]:
        st.subheader("부방 알바 업무 관리 (보상: 포인트 p)")
        for idx, task in enumerate(st.session_state.alba_tasks):
            with st.container(border=True):
                t1, t2, t3 = st.columns([3, 1.5, 1.5])
                with t1:
                    st.markdown(f"**[{task['id']}] {task['title']}**")
                    st.caption(f"보상: {format_p(task['reward_p'])} | 담당자: {task['assignee']} | 상태: {'완료' if task['done'] else '진행중'}")
                with t2:
                    if not task["done"] and task["assignee"] == "미배정":
                        if st.button("알바 수락", key=f"take_alba_{idx}", use_container_width=True):
                            task["assignee"] = active_user
                            push_ntfy(f"{active_user}님이 알바 '{task['title']}' 수락")
                            st.rerun()
                with t3:
                    if not task["done"] and task["assignee"] != "미배정":
                        if st.button("완료 정산", key=f"done_alba_{idx}", type="primary", use_container_width=True):
                            task["done"] = True
                            assignee_obj = ensure_user(task["assignee"])
                            assignee_obj["point"] += task["reward_p"]
                            push_ntfy(f"알바 '{task['title']}' 완료! {task['assignee']}님께 {format_p(task['reward_p'])} 지급")
                            st.success(f"{task['assignee']}님께 {format_p(task['reward_p'])} 지급 완료")
                            st.rerun()

    # --------------------------------------------------------------------------
    # 탭 5: KBO 10구단 주식 (주식 전용 재화: 원 / 1p <-> 1,000원 환전 연동)
    # --------------------------------------------------------------------------
    with tabs[4]:
        buy_ok, buy_msg = is_buy_allowed(now)
        st.subheader("⚾ KBO 10구단 가상 주식 (주식 재화: 원)")
        st.caption(
            f"시작가: {format_won(INITIAL_PRICE)} | 매도 수수료: 5% (사사오입 반올림) | "
            f"갱신 주기: {UPDATE_INTERVAL_MIN}분 | 환전 비율: 1p ↔ 1,000원"
        )

        if buy_ok:
            st.success(f"{buy_msg} ({now.strftime('%H:%M:%S')})")
        else:
            st.warning(f"{buy_msg} ({now.strftime('%H:%M:%S')})")

        m_col1, m_col2, m_col3 = st.columns([1, 1, 1.2])
        with m_col1:
            mem_val = st.number_input(
                "채팅방 인원수", min_value=1, max_value=5000, value=st.session_state.room_metrics["members"]
            )
        with m_col2:
            msg_val = st.number_input(
                "최근 3분 메시지 수", min_value=0, max_value=10000, value=st.session_state.room_metrics["msg_3m"]
            )
        with m_col3:
            st.write("")
            st.write("")
            if st.button("🔄 지금 3분 시세 갱신", use_container_width=True):
                st.session_state.room_metrics["members"] = int(mem_val)
                st.session_state.room_metrics["msg_3m"] = int(msg_val)
                update_kbo_prices(int(mem_val), int(msg_val), force=True)
                st.rerun()

        st.session_state.room_metrics["members"] = int(mem_val)
        st.session_state.room_metrics["msg_3m"] = int(msg_val)

        # 10구단 현재가 카드 (5열 x 2행)
        for start in range(0, len(KBO_TEAMS), 5):
            cols = st.columns(5)
            for idx, team in enumerate(KBO_TEAMS[start : start + 5]):
                curr = st.session_state.stock_prices[team]
                prev = st.session_state.stock_prev_prices[team]
                diff = curr - prev
                pct = ((curr - prev) / prev * 100) if prev else 0.0
                delta_txt = f"{diff:+,}원 ({pct:+.2f}%)" if diff != 0 else "0원 (0.00%)"
                cols[idx].metric(team, format_won(curr), delta_txt)

        st.divider()
        ord_col, pf_col = st.columns([1.1, 1.2])

        with ord_col:
            st.markdown("#### 💹 매수 / 매도 주문")
            t_buy, t_sell = st.tabs(["매수", "매도"])

            with t_buy:
                b_team = st.selectbox("매수 구단", KBO_TEAMS, key="kbo_buy_team")
                b_price = st.session_state.stock_prices[b_team]
                max_qty = user_data["won"] // b_price
                b_qty = st.number_input("매수 수량(주)", min_value=1, max_value=max(1, max_qty), value=1, key="kbo_buy_qty")
                st.info(
                    f"결제 예정 금액: **{format_won(b_price * int(b_qty))}** "
                    f"(보유 주식 현금: {format_won(user_data['won'])} | 보유 포인트: {format_p(user_data['point'])})"
                )
                if st.button("매수 실행", type="primary", use_container_width=True, disabled=not buy_ok):
                    ok, res = buy_kbo_stock(active_user, b_team, int(b_qty))
                    (st.success if ok else st.error)(res)
                    if ok:
                        st.rerun()

            with t_sell:
                owned_map = st.session_state.portfolios.get(active_user, {})
                owned_list = [t for t, info in owned_map.items() if info["shares"] > 0]
                if not owned_list:
                    st.info("보유 중인 KBO 구단 주식이 없습니다.")
                else:
                    s_team = st.selectbox("매도 구단", owned_list, key="kbo_sell_team")
                    s_owned = owned_map[s_team]["shares"]
                    s_price = st.session_state.stock_prices[s_team]
                    s_qty = st.number_input("매도 수량(주)", min_value=1, max_value=s_owned, value=1, key="kbo_sell_qty")
                    gross = s_price * int(s_qty)
                    fee = round_won(gross * SELL_FEE_RATE)
                    net = gross - fee
                    st.info(
                        f"매도 총액: **{format_won(gross)}** | "
                        f"수수료(5%): **-{format_won(fee)}** | "
                        f"실수령액: **{format_won(net)}**"
                    )
                    if st.button("매도 실행", type="primary", use_container_width=True):
                        ok, res = sell_kbo_stock(active_user, s_team, int(s_qty))
                        (st.success if ok else st.error)(res)
                        if ok:
                            st.rerun()

        with pf_col:
            st.markdown(f"#### 📊 {active_user}님 보유 종목 및 체결 내역")
            owned_map = st.session_state.portfolios.get(active_user, {})
            pf_list = []
            for t, info in owned_map.items():
                if info["shares"] > 0:
                    cur = st.session_state.stock_prices[t]
                    avg = info["avg_price"]
                    sh = info["shares"]
                    pnl = (cur - avg) * sh
                    pf_list.append(
                        {
                            "구단": t,
                            "수량": f"{sh}주",
                            "평단가": format_won(avg),
                            "현재가": format_won(cur),
                            "평가금액": format_won(cur * sh),
                            "손익": f"{pnl:+,}원",
                        }
                    )
            if pf_list:
                st.dataframe(pd.DataFrame(pf_list), use_container_width=True, hide_index=True)
            else:
                st.caption("보유 종목이 없습니다.")

            for t_log in st.session_state.trade_logs[:8]:
                st.text(t_log)

        st.markdown("#### 📈 KBO 10구단 주가 추이")
        hist_df = pd.DataFrame(st.session_state.stock_history).set_index("시간")
        st.line_chart(hist_df)


if __name__ == "__main__":
    main()
