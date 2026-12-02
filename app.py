import random
from datetime import datetime, time, timedelta
from decimal import Decimal, ROUND_HALF_UP
from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

# -----------------------------
# 1. 기본 설정 및 상수
# -----------------------------
st.set_page_config(
    page_title="KBO 10구단 가상 주식 거래소",
    page_icon="⚾",
    layout="wide",
)

KST = ZoneInfo("Asia/Seoul")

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

INITIAL_PRICE = 5000          # 모든 구단 시작 주가: 5,000원
INITIAL_BALANCE = 100_000     # 신규 유저 기본 지급 자금: 100,000원
SELL_FEE_RATE = 0.05          # 매도 수수료: 일괄 5%
MIN_PRICE = 100               # 최소 하한 주가: 100원
UPDATE_INTERVAL_MIN = 3       # 시세 갱신 주기: 3분


# -----------------------------
# 2. 유틸리티 함수
# -----------------------------
def round_won(value: float | int) -> int:
    """일반 반올림(사사오입)으로 정수 원 단위 반환"""
    return int(Decimal(str(value)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def format_won(amount: int) -> str:
    """금액을 '원' 단위로 포맷팅"""
    return f"{amount:,}원"


def now_kst() -> datetime:
    """현재 한국 시간(KST) 반환"""
    return datetime.now(KST)


def is_buy_allowed(current_dt: datetime) -> tuple[bool, str]:
    """00:00 ~ 07:00 매수 제한 체크"""
    t = current_dt.time()
    if time(0, 0) <= t < time(7, 0):
        return False, "⏰ 00:00 ~ 07:00 동안은 주식 매수가 제한됩니다. (매도는 가능)"
    return True, "✅ 매수 가능 시간입니다."


# -----------------------------
# 3. 세션 상태 초기화 (DB 연동 전 인메모리 저장소)
# -----------------------------
def init_state():
    now = now_kst()
    if "prices" not in st.session_state:
        st.session_state.prices = {team: INITIAL_PRICE for team in KBO_TEAMS}

    if "prev_prices" not in st.session_state:
        st.session_state.prev_prices = {team: INITIAL_PRICE for team in KBO_TEAMS}

    if "price_history" not in st.session_state:
        st.session_state.price_history = [
            {"시간": now.strftime("%H:%M:%S"), **st.session_state.prices}
        ]

    if "last_updated" not in st.session_state:
        st.session_state.last_updated = now

    if "users" not in st.session_state:
        # {유저명: {"balance": int, "portfolio": {team: int}, "avg_price": {team: int}}}
        st.session_state.users = {}

    if "trade_logs" not in st.session_state:
        st.session_state.trade_logs = []

    if "room_stats" not in st.session_state:
        st.session_state.room_stats = {
            "member_count": 50,
            "message_count_3m": 30,
        }


def get_or_create_user(username: str) -> dict:
    clean_name = username.strip()
    if clean_name not in st.session_state.users:
        st.session_state.users[clean_name] = {
            "balance": INITIAL_BALANCE,
            "portfolio": {},
            "avg_price": {},
        }
    return st.session_state.users[clean_name]


# -----------------------------
# 4. 주가 갱신 및 매매 로직
# -----------------------------
def update_market_prices(member_count: int, message_count_3m: int, force: bool = False) -> bool:
    """3분 주기 또는 수동 갱신 시 주가 업데이트"""
    now = now_kst()
    elapsed = now - st.session_state.last_updated

    if not force and elapsed < timedelta(minutes=UPDATE_INTERVAL_MIN):
        return False

    st.session_state.prev_prices = st.session_state.prices.copy()

    # 오픈채팅 인원(기준 50명) 및 3분간 메시지량(기준 30건) 기반 시장 공통 변동률
    member_factor = (member_count - 50) * 0.0015
    activity_factor = ((message_count_3m - 30) / 30) * 0.01

    for team in KBO_TEAMS:
        old_price = st.session_state.prices[team]
        team_noise = random.uniform(-0.035, 0.035)
        total_rate = max(-0.08, min(0.08, member_factor + activity_factor + team_noise))
        new_price = max(MIN_PRICE, round_won(old_price * (1 + total_rate)))
        st.session_state.prices[team] = new_price

    st.session_state.last_updated = now
    st.session_state.price_history.append(
        {"시간": now.strftime("%H:%M:%S"), **st.session_state.prices}
    )
    if len(st.session_state.price_history) > 60:
        st.session_state.price_history = st.session_state.price_history[-60:]

    return True


def execute_buy(username: str, team: str, shares: int) -> tuple[bool, str]:
    now = now_kst()
    allowed, msg = is_buy_allowed(now)
    if not allowed:
        return False, msg

    if shares <= 0:
        return False, "매수 수량은 1주 이상이어야 합니다."

    user = get_or_create_user(username)
    price = st.session_state.prices[team]
    total_cost = price * shares

    if user["balance"] < total_cost:
        return (
            False,
            f"잔액이 부족합니다. (필요: {format_won(total_cost)} / 보유: {format_won(user['balance'])})",
        )

    # 평단가 갱신
    prev_shares = user["portfolio"].get(team, 0)
    prev_avg = user["avg_price"].get(team, 0)
    new_shares = prev_shares + shares
    new_avg = round_won(((prev_avg * prev_shares) + total_cost) / new_shares)

    user["balance"] -= total_cost
    user["portfolio"][team] = new_shares
    user["avg_price"][team] = new_avg

    log_msg = (
        f"[{now.strftime('%H:%M:%S')}] {username} | 매수 | {team} {shares}주 "
        f"(주당 {format_won(price)} / 총 {format_won(total_cost)})"
    )
    st.session_state.trade_logs.insert(0, log_msg)
    return True, f"✅ {team} {shares}주 매수 완료! (총 {format_won(total_cost)} 차감)"


def execute_sell(username: str, team: str, shares: int) -> tuple[bool, str]:
    now = now_kst()
    user = get_or_create_user(username)
    owned = user["portfolio"].get(team, 0)

    if shares <= 0 or shares > owned:
        return False, f"매도 가능 수량이 부족합니다. (현재 {team} 보유: {owned}주)"

    price = st.session_state.prices[team]
    gross_amount = price * shares
    fee = round_won(gross_amount * SELL_FEE_RATE)  # 수수료 5% 반올림
    net_amount = gross_amount - fee

    user["balance"] += net_amount
    remaining = owned - shares
    if remaining == 0:
        user["portfolio"].pop(team, None)
        user["avg_price"].pop(team, None)
    else:
        user["portfolio"][team] = remaining

    log_msg = (
        f"[{now.strftime('%H:%M:%S')}] {username} | 매도 | {team} {shares}주 "
        f"(총액 {format_won(gross_amount)} / 수수료 5% {format_won(fee)} / 정산 {format_won(net_amount)})"
    )
    st.session_state.trade_logs.insert(0, log_msg)
    return (
        True,
        f"✅ {team} {shares}주 매도 완료! | 총액: {format_won(gross_amount)}, "
        f"수수료(5%): {format_won(fee)}, 실수령액: {format_won(net_amount)}",
    )


# -----------------------------
# 5. 메인 UI 렌더링
# -----------------------------
def main():
    init_state()

    # 3분 경과 시 자동 주가 갱신 체크
    update_market_prices(
        st.session_state.room_stats["member_count"],
        st.session_state.room_stats["message_count_3m"],
        force=False,
    )

    now = now_kst()
    buy_ok, buy_status_msg = is_buy_allowed(now)

    st.title("⚾ KBO 10구단 가상 주식 거래소")
    st.caption(
        f"단위: 원(₩) 단일 통화 | 시작가: {format_won(INITIAL_PRICE)} | "
        f"매도 수수료: 5% (반올림) | 갱신 주기: {UPDATE_INTERVAL_MIN}분"
    )

    # 사이드바: 유저 선택 및 채팅방 데이터 시뮬레이터
    with st.sidebar:
        st.header("👤 트레이더 접속")
        username = st.text_input("닉네임 입력", value="관리자").strip() or "게스트"
        user = get_or_create_user(username)

        stock_eval = sum(
            st.session_state.prices[t] * cnt for t, cnt in user["portfolio"].items()
        )
        total_asset = user["balance"] + stock_eval

        st.metric("보유 현금", format_won(user["balance"]))
        st.metric("보유 주식 평가액", format_won(stock_eval))
        st.metric("총 자산", format_won(total_asset))

        st.divider()
        st.header("💬 오픈채팅방 활동량 연동")
        member_cnt = st.number_input(
            "현재 채팅방 인원수",
            min_value=1,
            max_value=5000,
            value=st.session_state.room_stats["member_count"],
        )
        msg_cnt = st.number_input(
            "최근 3분 메시지 수",
            min_value=0,
            max_value=10000,
            value=st.session_state.room_stats["message_count_3m"],
        )
        st.session_state.room_stats["member_count"] = member_cnt
        st.session_state.room_stats["message_count_3m"] = msg_cnt

        if st.button("🔄 지금 즉시 시세 갱신 (3분 변동)", use_container_width=True):
            update_market_prices(member_cnt, msg_cnt, force=True)
            st.rerun()

        next_update = st.session_state.last_updated + timedelta(minutes=UPDATE_INTERVAL_MIN)
        st.caption(f"마지막 갱신: {st.session_state.last_updated.strftime('%H:%M:%S')}")
        st.caption(f"다음 자동 갱신: {next_update.strftime('%H:%M:%S')}")

    # 상단 장 운영 상태 배너
    if buy_ok:
        st.success(f"{buy_status_msg} (현재 시각: {now.strftime('%H:%M:%S')})")
    else:
        st.warning(f"{buy_status_msg} (현재 시각: {now.strftime('%H:%M:%S')})")

    # KBO 10구단 시세 보드 (5열 x 2행)
    st.subheader("📊 KBO 10구단 실시간 주가")
    for row_start in range(0, len(KBO_TEAMS), 5):
        cols = st.columns(5)
        for idx, team in enumerate(KBO_TEAMS[row_start : row_start + 5]):
            curr = st.session_state.prices[team]
            prev = st.session_state.prev_prices[team]
            diff = curr - prev
            rate = ((curr - prev) / prev * 100) if prev else 0.0
            delta_str = f"{diff:+,}원 ({rate:+.2f}%)" if diff != 0 else "0원 (0.00%)"
            cols[idx].metric(label=team, value=format_won(curr), delta=delta_str)

    st.divider()

    # 매수 / 매도 주문 영역 & 내 포트폴리오
    col_order, col_pf = st.columns([1.1, 1.2])

    with col_order:
        st.subheader("💹 주식 주문")
        tab_buy, tab_sell = st.tabs(["매수", "매도"])

        with tab_buy:
            buy_team = st.selectbox("매수 구단 선택", KBO_TEAMS, key="buy_team")
            buy_price = st.session_state.prices[buy_team]
            max_buyable = user["balance"] // buy_price
            st.write(f"현재 주가: **{format_won(buy_price)}** (최대 매수 가능: **{max_buyable}주**)")

            buy_shares = st.number_input(
                "매수 수량 (주)", min_value=1, max_value=max(1, max_buyable), value=1, key="buy_shares"
            )
            est_cost = buy_price * buy_shares
            st.info(f"예상 결제 금액: **{format_won(est_cost)}**")

            if st.button("매수 주문 실행", type="primary", use_container_width=True, disabled=not buy_ok):
                ok, res_msg = execute_buy(username, buy_team, int(buy_shares))
                if ok:
                    st.success(res_msg)
                    st.rerun()
                else:
                    st.error(res_msg)

        with tab_sell:
            owned_teams = list(user["portfolio"].keys())
            if not owned_teams:
                st.info("보유 중인 주식이 없습니다.")
            else:
                sell_team = st.selectbox("매도 구단 선택", owned_teams, key="sell_team")
                owned_qty = user["portfolio"][sell_team]
                sell_price = st.session_state.prices[sell_team]
                st.write(f"현재 주가: **{format_won(sell_price)}** (보유 수량: **{owned_qty}주**)")

                sell_shares = st.number_input(
                    "매도 수량 (주)", min_value=1, max_value=owned_qty, value=1, key="sell_shares"
                )
                gross = sell_price * sell_shares
                fee = round_won(gross * SELL_FEE_RATE)
                net = gross - fee

                st.info(
                    f"매도 총액: **{format_won(gross)}** | "
                    f"수수료(5%): **-{format_won(fee)}** | "
                    f"실수령액: **{format_won(net)}**"
                )

                if st.button("매도 주문 실행", type="primary", use_container_width=True):
                    ok, res_msg = execute_sell(username, sell_team, int(sell_shares))
                    if ok:
                        st.success(res_msg)
                        st.rerun()
                    else:
                        st.error(res_msg)

    with col_pf:
        st.subheader(f"💼 {username}님의 보유 포트폴리오")
        if not user["portfolio"]:
            st.write("아직 보유한 구단 주식이 없습니다.")
        else:
            pf_rows = []
            for team, shares in user["portfolio"].items():
                avg_p = user["avg_price"].get(team, INITIAL_PRICE)
                cur_p = st.session_state.prices[team]
                eval_amt = cur_p * shares
                profit = (cur_p - avg_p) * shares
                profit_rate = ((cur_p - avg_p) / avg_p * 100) if avg_p else 0.0
                pf_rows.append(
                    {
                        "구단": team,
                        "보유 수량": f"{shares}주",
                        "평균 매수가": format_won(avg_p),
                        "현재가": format_won(cur_p),
                        "평가금액": format_won(eval_amt),
                        "평가손익": f"{profit:+,}원 ({profit_rate:+.2f}%)",
                    }
                )
            st.dataframe(pd.DataFrame(pf_rows), use_container_width=True, hide_index=True)

        st.subheader("🧾 최근 체결 내역")
        if not st.session_state.trade_logs:
            st.caption("아직 거래 내역이 없습니다.")
        else:
            for log in st.session_state.trade_logs[:10]:
                st.text(log)

    # 주가 추이 차트
    st.divider()
    st.subheader("📈 구단별 주가 변동 추이")
    hist_df = pd.DataFrame(st.session_state.price_history).set_index("시간")
    st.line_chart(hist_df)


if __name__ == "__main__":
    main()
