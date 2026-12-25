"""简单循环砍树：按住前进 → 按住挥斧 → （按住拾取），不识别路面、不控制视角。

给已经摆好一排树、只想让角色按固定节奏「走一段、砍一轮」的玩家：站位和镜头由玩家
自己负责，任务只循环执行三步。首轮不前进——开始时角色就在玩家摆好的位置，原地开砍；
从第二轮起每轮先前进再挥斧。自动拾取默认关闭，开启后每轮挥斧结束按住拾取键片刻。
体力检查有两个时机：每轮开始查一次 lingering 零体力；挥斧长按期间每 0.35 秒查一次
「没有力气…」提示，一出现立即松开、强制进食、再补按剩余时长（与应用内 `_hold_chop`
相同的恢复语义）。快捷栏没有食物或连吃几次仍读不出恢复时安全停止。路线不设终点，
靠停止按钮 / F11 结束，或把「循环轮数」设成有限值。
"""
from __future__ import annotations

from typing import Any, Mapping

from maapetit.agent.daily.exploration import DialogueDetector
from maapetit.agent.daily.runtime import Runtime
from maapetit.agent.game_view import display_profile
from maapetit.agent.img_types import Frame
from maapetit.agent.navigation.controller import ForegroundInput
from maapetit.agent.stamina import FoodVision
from maapetit.agent.tree_chopping.vision import TreeChoppingVision, ensure_axe_equipped
from .tree_chopping import (
    CHOP_HOLD_POLL_S,
    SWING_S,
    TreeChoppingResult,
    _has_low_stamina_signal,
    chop_plan_zh,
)
from .tree_chopping_controls import (
    ensure_stamina as _ensure_stamina,
    ensure_walk_mode as _ensure_walk_mode,
)


DEFAULT_WALK_S: float = 1.2
MIN_WALK_S: float = 0.1
MAX_WALK_S: float = 8.0  # ForegroundInput.wait 单次上限 8 秒，长按内部分段不触线
DEFAULT_SIMPLE_CHOP_HOLD_S: float = 1.5
DEFAULT_MAX_ROUNDS: int = 0  # 0 = 无限循环，直到手动停止
HOLD_CHUNK_S: float = 0.5  # 前进/拾取的分段长按：保持按住的同时保持停止响应


def _parse_walk_s(value: object) -> float:
    try:
        seconds = float(str(value).strip()) if value is not None and str(value).strip() else DEFAULT_WALK_S
    except ValueError:
        seconds = DEFAULT_WALK_S
    if seconds != seconds or seconds in (float("inf"), float("-inf")):
        return DEFAULT_WALK_S
    return min(MAX_WALK_S, max(MIN_WALK_S, seconds))


def _parse_max_rounds(value: object) -> int:
    try:
        rounds = int(str(value).strip()) if value is not None and str(value).strip() else DEFAULT_MAX_ROUNDS
    except ValueError:
        rounds = DEFAULT_MAX_ROUNDS
    return max(0, rounds)


def _hold_action(runtime: Runtime, adapter: ForegroundInput, name: str, total_s: float) -> None:
    """按住一个语义键 `total_s` 秒，分段等待以保持停止响应（键始终只按一次）。"""
    remaining = float(total_s)
    if remaining <= 0.0:
        return
    with adapter.pressed(name):
        while remaining > 1e-6:
            if runtime.stopped:
                return
            chunk = min(HOLD_CHUNK_S, remaining)
            adapter.wait(chunk, restore=False)
            remaining -= chunk


def _hold_attack(
    runtime: Runtime,
    adapter: ForegroundInput,
    vision: TreeChoppingVision,
    food_vision: FoodVision,
    dialogue_detector: DialogueDetector | None,
    *,
    total_s: float,
    auto_eat: bool,
) -> tuple[str | None, int]:
    """按住攻击键挥斧 `total_s` 秒，长按期间巡查体力；不足时松开→强吃→补按剩余时长。

    与应用内 `_hold_chop` 相同的恢复语义：体力耗尽的那次挥斧可能没有落地，补按的
    剩余时长会加一次挥斧的时间（`SWING_S`）。返回 `(stop_reason_or_None, 吃掉食物数)`。
    """
    remaining = float(total_s)
    recoveries = 0
    eaten_total = 0
    while remaining > 1e-6 and not runtime.stopped:
        held = 0.0
        low = False
        frame: Frame | None = None
        with adapter.pressed("primary_action"):
            while held < remaining - 1e-6 and not runtime.stopped:
                chunk = min(CHOP_HOLD_POLL_S, remaining - held)
                adapter.wait(chunk, restore=False)
                held += chunk
                frame = runtime.capture()
                if _has_low_stamina_signal(runtime, food_vision, frame):
                    low = True
                    break
        remaining = max(0.0, remaining - held)
        if not low:
            return (None, eaten_total)
        if runtime.stopped:
            return ("stopped", eaten_total)
        recoveries += 1
        runtime.log(f"挥斧 {held:.1f} 秒后体力不足，先补充体力再继续。", detail=True)
        ok, eaten, _frame = _ensure_stamina(
            runtime,
            adapter,
            vision,
            food_vision,
            frame,
            auto_eat=auto_eat,
            force_eat=True,
            attempts=recoveries - 1,
            dialogue_detector=dialogue_detector,
        )
        eaten_total += eaten
        if not ok:
            return ("no_stamina", eaten_total)
        remaining = min(float(total_s), remaining + SWING_S)
    return (None, eaten_total)


def run_simple(
    runtime: Runtime,
    context,
    params: Mapping[str, Any],
    *,
    auto_pickup: bool,
    pickup_hold_s: float | None,
) -> bool:
    """入口：由 `TreeChoppingAction` 在 `route_style == "simple"` 时调用。

    `auto_pickup` / `pickup_hold_s` 由调用方按其他路线同样的流程解析（关拾取时
    `pickup_hold_s` 传 None）。
    """
    from maapetit.agent.telemetry import record_task_metrics

    record_task_metrics(route_style="simple")

    walk_s = _parse_walk_s(params.get("walk_s"))
    chop_hold_s = max(1.0, min(15.0, float(params.get("chop_hold_s") or DEFAULT_SIMPLE_CHOP_HOLD_S)))
    pickup_s = max(0.0, float(pickup_hold_s or 0.0))
    auto_eat = bool(params.get("auto_eat", True))
    max_rounds = _parse_max_rounds(params.get("max_rounds"))

    adapter = runtime._foreground_input()
    vision = TreeChoppingVision(profile=display_profile(context))
    food_vision = FoodVision(runtime=runtime)
    dialogue_detector = DialogueDetector(
        vertical_scale_fn=lambda: runtime.capture_vertical_scale,
        horizontal_scale_fn=lambda: runtime.capture_horizontal_scale,
    )

    pickup_note = f" → 拾取 {pickup_s:.1f}s" if pickup_s > 0.0 else "（不拾取）"
    runtime.log(
        f"简单循环：首轮原地开砍，之后每轮 前进 {walk_s:.1f}s → {chop_plan_zh(3, 1.7, chop_hold_s)}"
        f"{pickup_note}，{'无限循环（停止按钮 / F11 结束）' if max_rounds == 0 else f'共 {max_rounds} 轮'}。"
    )

    frame = runtime.capture()
    if not ensure_axe_equipped(runtime, adapter, vision, frame=frame):
        runtime.log("未能自动装备斧头，请手动握好镐斧后重新开始。")
        return False
    _ensure_walk_mode(runtime, adapter, runtime.capture())

    eaten_total = 0
    rounds = 0

    def _stop_on_stamina() -> bool:
        result = TreeChoppingResult.stamina_stop(food_vision, 0, rounds, eaten_total)
        runtime.log(f"简单循环停止：{result.stop_reason}（共 {rounds} 轮）。")
        record_task_metrics(route_style="simple", stop_reason=result.stop_reason, eats=eaten_total)
        return result.succeeded

    first_round = True  # 首轮不前进：开始时角色已在玩家摆好的位置，原地开砍
    while max_rounds == 0 or rounds < max_rounds:
        if runtime.stopped:
            break
        frame = runtime.capture()
        ok, eaten, _frame = _ensure_stamina(
            runtime,
            adapter,
            vision,
            food_vision,
            frame,
            auto_eat=auto_eat,
            dialogue_detector=dialogue_detector,
        )
        eaten_total += eaten
        if not ok:
            return _stop_on_stamina()
        if first_round:
            first_round = False
        else:
            _hold_action(runtime, adapter, "forward", walk_s)
        outcome, eaten = _hold_attack(
            runtime,
            adapter,
            vision,
            food_vision,
            dialogue_detector,
            total_s=chop_hold_s,
            auto_eat=auto_eat,
        )
        eaten_total += eaten
        if outcome == "no_stamina":
            return _stop_on_stamina()
        if outcome is not None:  # "stopped"
            break
        if pickup_s > 0.0:
            _hold_action(runtime, adapter, "interact", pickup_s)
        rounds += 1
        runtime.log(f"第 {rounds} 轮完成。", detail=True)

    runtime.log(f"简单循环结束：共 {rounds} 轮。")
    record_task_metrics(route_style="simple", stop_reason="stopped" if runtime.stopped else "done", eats=eaten_total)
    return True
