from dataclasses import dataclass, field
from datetime import datetime, time
from decimal import Decimal, ROUND_HALF_UP
from typing import Dict, List
import random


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

INITIAL_PRICE = 5000      # 모든 구단 시작 주가: 5,000원
SELL_FEE_RATE = 0.05      # 매도 수수료: 일괄 5%
MIN_PRICE = 100           # 상장폐지 방지용 최소 주가: 100원


def round_won(value: float | int) -> int:
    """일반 반올림(사사오입)으로 정수 원 단위 반환"""
    return int(Decimal(str(value)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def format_won(amount: int) -> str:
    """금액을 '원' 단위로 포맷팅"""
    return f"{amount:,}원"


@dataclass
class KBOStockMarket:
    prices: Dict[str, int] = field(
        default_factory=lambda: {team: INITIAL_PRICE for team in KBO_TEAMS}
    )
    balances: Dict[str, int] = field(default_factory=dict)  # 유저별 보유 현금 (단위: 원)
    portfolios: Dict[str, Dict[str, int]] = field(default_factory=dict)  # {user_id: {team: shares}}
    history: List[dict] = field(default_factory=list)

    def can_buy(self, now: datetime) -> tuple[bool, str]:
        """00:00 ~ 07:00 매수 제한 체크"""
        current_t = now.time()
        if time(0, 0) <= current_t < time(7, 0):
            return False, "00:00 ~ 07:00 동안은 주식 매수가 제한됩니다."
        return True, "매수 가능"

    def migrate_point_to_won(self, user_id: str, old_points: float, ratio: int = 1000) -> int:
        """기존 포인트(p) 자산을 원 단위로 전환 후 반환 (기본 1p = 1,000원)"""
        converted_won = round_won(old_points * ratio)
        self.balances[user_id] = self.balances.get(user_id, 0) + converted_won
        return self.balances[user_id]

    def update_prices_3min(
        self,
        member_count: int,
        message_count_3m: int,
        base_member_count: int = 50,
        base_msg_3m: int = 30,
        timestamp: datetime | None = None,
    ) -> Dict[str, int]:
        """3분 주기 주가 업데이트 (채팅방 활성도 + 구단별 개별 변동폭 반올림 적용)"""
        now = timestamp or datetime.now()

        # 오픈채팅 인원 및 메시지량 기반 시장 공통 변동률
        member_factor = (member_count - base_member_count) * 0.0015
        activity_factor = ((message_count_3m - base_msg_3m) / max(base_msg_3m, 1)) * 0.01

        snapshot = {}
        for team in KBO_TEAMS:
            old_price = self.prices[team]
            # 구단별 개별 등락폭 (-3.5% ~ +3.5%)
            team_noise = random.uniform(-0.035, 0.035)
            total_rate = max(-0.08, min(0.08, member_factor + activity_factor + team_noise))

            new_price = max(MIN_PRICE, round_won(old_price * (1 + total_rate)))
            self.prices[team] = new_price
            snapshot[team] = {
                "old_price": old_price,
                "new_price": new_price,
                "diff": new_price - old_price,
                "rate_pct": round(total_rate * 100, 2),
            }

        self.history.append({"time": now.strftime("%Y-%m-%d %H:%M:%S"), "prices": snapshot})
        return self.prices

    def buy(self, user_id: str, team: str, shares: int, now: datetime | None = None) -> str:
        """구단 주식 매수"""
        if team not in self.prices:
            return f"존재하지 않는 구단입니다. ({', '.join(KBO_TEAMS)})"

        ts = now or datetime.now()
        allowed, reason = self.can_buy(ts)
        if not allowed:
            return reason

        if shares <= 0:
            return "매수 수량은 1주 이상이어야 합니다."

        price = self.prices[team]
        total_cost = price * shares
        balance = self.balances.get(user_id, 0)

        if balance < total_cost:
            return (
                f"잔액이 부족합니다. 필요 금액: {format_won(total_cost)}, "
                f"보유 잔액: {format_won(balance)}"
            )

        self.balances[user_id] = balance - total_cost
        user_pf = self.portfolios.setdefault(user_id, {})
        user_pf[team] = user_pf.get(team, 0) + shares

        return (
            f"[{user_id}] {team} {shares}주 매수 완료 "
            f"(주당 {format_won(price)} / 총 {format_won(total_cost)}) | "
            f"남은 잔액: {format_won(self.balances[user_id])}"
        )

    def sell(self, user_id: str, team: str, shares: int) -> str:
        """구단 주식 매도 (수수료 5%, 반올림 적용)"""
        if team not in self.prices:
            return f"존재하지 않는 구단입니다."

        user_pf = self.portfolios.get(user_id, {})
        owned = user_pf.get(team, 0)

        if shares <= 0 or shares > owned:
            return f"매도 가능 수량이 부족합니다. (현재 {team} 보유: {owned}주)"

        price = self.prices[team]
        gross_amount = price * shares
        fee = round_won(gross_amount * SELL_FEE_RATE)  # 수수료 5% 반올림
        net_amount = gross_amount - fee

        user_pf[team] = owned - shares
        if user_pf[team] == 0:
            del user_pf[team]

        self.balances[user_id] = self.balances.get(user_id, 0) + net_amount

        return (
            f"[{user_id}] {team} {shares}주 매도 완료 | "
            f"매도 총액: {format_won(gross_amount)}, "
            f"수수료(5%): {format_won(fee)}, "
            f"실수령액: {format_won(net_amount)} | "
            f"현재 잔액: {format_won(self.balances[user_id])}"
        )

    def get_market_board(self) -> str:
        """KBO 10구단 현재가 시세판 출력"""
        lines = ["=== KBO 10구단 현재 주가 ==="]
        for team, price in self.prices.items():
            diff = price - INITIAL_PRICE
            sign = "+" if diff > 0 else ""
            lines.append(f"- {team}: {format_won(price)} ({sign}{format_won(diff)})")
        return "\n".join(lines)