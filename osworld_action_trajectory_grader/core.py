"""Core trajectory milestone alignment and behavioral penalty grader."""
import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple


class TrajectoryGradingError(ValueError):
    """Raised when trajectory inputs or milestone specifications are invalid."""


POINTER_ACTIONS = frozenset({"click", "left_click", "right_click", "double_click", "move", "mouse_move", "drag"})
CLICK_ACTIONS = frozenset({"click", "left_click", "right_click", "double_click"})


@dataclass(frozen=True)
class TrajectoryStep:
    """Single GUI or CLI action executed by a computer-use agent."""

    step_index: int
    action_type: str
    target: str = ""
    x: Optional[float] = None
    y: Optional[float] = None
    text: str = ""
    command: str = ""
    success: bool = True
    error: str = ""
    state_tags: Tuple[str, ...] = ()
    latency_ms: float = 0.0

    def __post_init__(self) -> None:
        object.__setattr__(self, "action_type", str(self.action_type).strip().lower())
        object.__setattr__(self, "state_tags", tuple(str(t).strip() for t in self.state_tags if str(t).strip()))


@dataclass(frozen=True)
class Milestone:
    """Expected ordered state-transition milestone in a task trajectory."""

    milestone_id: str
    description: str
    required_tags: Tuple[str, ...] = ()
    required_action_types: Tuple[str, ...] = ()
    weight: float = 1.0
    required: bool = True

    def __post_init__(self) -> None:
        object.__setattr__(self, "required_tags", tuple(str(t).strip() for t in self.required_tags if str(t).strip()))
        object.__setattr__(
            self,
            "required_action_types",
            tuple(str(a).strip().lower() for a in self.required_action_types if str(a).strip()),
        )


@dataclass(frozen=True)
class GraderConfig:
    """Configurable grading weights, tolerances, and penalty rates."""

    step_budget: int = 20
    jitter_radius_px: float = 12.0
    max_repeat_retries: int = 1
    redundant_click_penalty: float = 4.0
    retry_penalty: float = 6.0
    jitter_penalty: float = 5.0
    budget_overrun_penalty_per_step: float = 3.0
    out_of_order_credit_ratio: float = 0.35
    pass_threshold: float = 70.0


@dataclass(frozen=True)
class PenaltyEvent:
    """Individual behavioral penalty applied during trajectory grading."""

    code: str
    step_indices: Tuple[int, ...]
    penalty: float
    detail: str

    def to_dict(self) -> Dict[str, Any]:
        return {
            "code": self.code,
            "step_indices": list(self.step_indices),
            "penalty": round(self.penalty, 3),
            "detail": self.detail,
        }


@dataclass(frozen=True)
class MilestoneResult:
    """Alignment result for a single milestone."""

    milestone_id: str
    achieved: bool
    in_order: bool
    step_index: Optional[int]
    weight: float
    earned_credit: float

    def to_dict(self) -> Dict[str, Any]:
        return {
            "milestone_id": self.milestone_id,
            "achieved": self.achieved,
            "in_order": self.in_order,
            "step_index": self.step_index,
            "weight": round(self.weight, 4),
            "earned_credit": round(self.earned_credit, 4),
        }


@dataclass(frozen=True)
class TrajectoryGradeReport:
    """Complete evaluation report for an OSWorld/CLI agent trajectory."""

    task_id: str
    total_steps: int
    step_budget: int
    raw_milestone_score: float
    total_penalty: float
    final_score: float
    passed: bool
    milestones_achieved: int
    milestones_total: int
    out_of_order_count: int
    redundant_clicks: int
    retry_loops: int
    jitter_events: int
    budget_overrun_steps: int
    milestone_results: Tuple[MilestoneResult, ...] = field(default_factory=tuple)
    penalties: Tuple[PenaltyEvent, ...] = field(default_factory=tuple)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "task_id": self.task_id,
            "total_steps": self.total_steps,
            "step_budget": self.step_budget,
            "raw_milestone_score": round(self.raw_milestone_score, 2),
            "total_penalty": round(self.total_penalty, 2),
            "final_score": round(self.final_score, 2),
            "passed": self.passed,
            "milestones_achieved": self.milestones_achieved,
            "milestones_total": self.milestones_total,
            "out_of_order_count": self.out_of_order_count,
            "redundant_clicks": self.redundant_clicks,
            "retry_loops": self.retry_loops,
            "jitter_events": self.jitter_events,
            "budget_overrun_steps": self.budget_overrun_steps,
            "milestone_results": [m.to_dict() for m in self.milestone_results],
            "penalties": [p.to_dict() for p in self.penalties],
        }


def _step_matches_milestone(step: TrajectoryStep, milestone: Milestone, observed_tags: set) -> bool:
    if not step.success:
        return False
    if milestone.required_action_types and step.action_type not in milestone.required_action_types:
        return False
    if milestone.required_tags:
        step_tag_set = set(step.state_tags)
        if not set(milestone.required_tags).issubset(step_tag_set):
            return False
    return True


def _coords_close(a: TrajectoryStep, b: TrajectoryStep, radius: float) -> bool:
    if a.x is None or a.y is None or b.x is None or b.y is None:
        return False
    return math.hypot(a.x - b.x, a.y - b.y) <= radius


def _detect_redundant_clicks(
    steps: Sequence[TrajectoryStep],
    cfg: GraderConfig,
    penalties: List[PenaltyEvent],
) -> int:
    count = 0
    for idx in range(1, len(steps)):
        prev = steps[idx - 1]
        curr = steps[idx]
        if prev.success and curr.success and prev.action_type in CLICK_ACTIONS and curr.action_type in CLICK_ACTIONS:
            same_target = bool(curr.target and curr.target == prev.target)
            close_xy = _coords_close(prev, curr, cfg.jitter_radius_px)
            no_new_state = not curr.state_tags or set(curr.state_tags).issubset(set(prev.state_tags))
            if (same_target or close_xy) and no_new_state and curr.action_type != "double_click":
                count += 1
                penalties.append(
                    PenaltyEvent(
                        code="REDUNDANT_CLICK",
                        step_indices=(prev.step_index, curr.step_index),
                        penalty=cfg.redundant_click_penalty,
                        detail=f"Redundant click at step {curr.step_index} without new state transition.",
                    )
                )
    return count


def _detect_coordinate_jitter(
    steps: Sequence[TrajectoryStep],
    cfg: GraderConfig,
    penalties: List[PenaltyEvent],
) -> int:
    events = 0
    i = 0
    while i + 2 < len(steps):
        s0, s1, s2 = steps[i], steps[i + 1], steps[i + 2]
        if (
            s0.action_type in POINTER_ACTIONS
            and s1.action_type in POINTER_ACTIONS
            and s2.action_type in POINTER_ACTIONS
            and None not in (s0.x, s0.y, s1.x, s1.y, s2.x, s2.y)
        ):
            d01 = math.hypot((s1.x or 0.0) - (s0.x or 0.0), (s1.y or 0.0) - (s0.y or 0.0))
            d12 = math.hypot((s2.x or 0.0) - (s1.x or 0.0), (s2.y or 0.0) - (s1.y or 0.0))
            d02 = math.hypot((s2.x or 0.0) - (s0.x or 0.0), (s2.y or 0.0) - (s0.y or 0.0))
            if 0.0 < d01 <= cfg.jitter_radius_px * 2.0 and 0.0 < d12 <= cfg.jitter_radius_px * 2.0 and d02 <= cfg.jitter_radius_px:
                events += 1
                penalties.append(
                    PenaltyEvent(
                        code="COORDINATE_JITTER",
                        step_indices=(s0.step_index, s1.step_index, s2.step_index),
                        penalty=cfg.jitter_penalty,
                        detail=f"Oscillating pointer coordinates across steps {s0.step_index}-{s2.step_index}.",
                    )
                )
                i += 3
                continue
        i += 1
    return events


def _detect_retry_loops(
    steps: Sequence[TrajectoryStep],
    cfg: GraderConfig,
    penalties: List[PenaltyEvent],
) -> int:
    loops = 0
    i = 0
    while i < len(steps):
        if steps[i].success:
            i += 1
            continue
        sig = (steps[i].action_type, steps[i].target or steps[i].command)
        j = i + 1
        while j < len(steps) and not steps[j].success and (steps[j].action_type, steps[j].target or steps[j].command) == sig:
            j += 1
        run_len = j - i
        if run_len > cfg.max_repeat_retries:
            excess = run_len - cfg.max_repeat_retries
            loops += 1
            penalties.append(
                PenaltyEvent(
                    code="FAILED_RETRY_LOOP",
                    step_indices=tuple(steps[k].step_index for k in range(i, j)),
                    penalty=cfg.retry_penalty * excess,
                    detail=f"Repeated failed action '{sig[0]}' ({sig[1]}) {run_len} times consecutively.",
                )
            )
        i = j
    return loops


def grade_trajectory(
    task_id: str,
    steps: Sequence[TrajectoryStep],
    milestones: Sequence[Milestone],
    config: Optional[GraderConfig] = None,
) -> TrajectoryGradeReport:
    """Grade an agent trajectory against ordered milestones and behavioral penalties."""
    if not task_id or not str(task_id).strip():
        raise TrajectoryGradingError("task_id must be a non-empty string.")
    if not milestones:
        raise TrajectoryGradingError("milestones must contain at least one Milestone.")
    cfg = config or GraderConfig()
    if cfg.step_budget <= 0:
        raise TrajectoryGradingError("GraderConfig.step_budget must be positive.")

    ordered_steps = sorted(steps, key=lambda s: s.step_index)
    for idx, step in enumerate(ordered_steps):
        if step.step_index < 0:
            raise TrajectoryGradingError(f"Negative step_index at position {idx}.")
        if (step.x is None) != (step.y is None):
            raise TrajectoryGradingError(f"Step {step.step_index} must specify both x and y or neither.")
        if step.weight if hasattr(step, "weight") else False:
            pass

    total_weight = sum(max(0.0, m.weight) for m in milestones)
    if total_weight <= 0.0:
        raise TrajectoryGradingError("Total milestone weight must be positive.")

    cursor = 0
    observed_tags: set = set()
    milestone_results: List[MilestoneResult] = []
    out_of_order_count = 0
    achieved_count = 0
    missing_required = False

    for m in milestones:
        if m.weight < 0:
            raise TrajectoryGradingError(f"Milestone '{m.milestone_id}' has negative weight.")
        matched_idx: Optional[int] = None
        in_order = False
        for pos in range(cursor, len(ordered_steps)):
            st = ordered_steps[pos]
            observed_tags.update(st.state_tags)
            if _step_matches_milestone(st, m, observed_tags):
                matched_idx = st.step_index
                in_order = True
                cursor = pos + 1
                break

        if matched_idx is None:
            for st in ordered_steps[:cursor]:
                if _step_matches_milestone(st, m, observed_tags):
                    matched_idx = st.step_index
                    in_order = False
                    out_of_order_count += 1
                    break

        achieved = matched_idx is not None
        if achieved:
            achieved_count += 1
            credit = m.weight if in_order else m.weight * cfg.out_of_order_credit_ratio
        else:
            credit = 0.0
            if m.required:
                missing_required = True

        milestone_results.append(
            MilestoneResult(
                milestone_id=m.milestone_id,
                achieved=achieved,
                in_order=in_order,
                step_index=matched_idx,
                weight=m.weight,
                earned_credit=credit,
            )
        )

    earned_weight = sum(mr.earned_credit for mr in milestone_results)
    raw_score = 100.0 * (earned_weight / total_weight)

    penalties: List[PenaltyEvent] = []
    redundant_clicks = _detect_redundant_clicks(ordered_steps, cfg, penalties)
    jitter_events = _detect_coordinate_jitter(ordered_steps, cfg, penalties)
    retry_loops = _detect_retry_loops(ordered_steps, cfg, penalties)

    overrun_steps = max(0, len(ordered_steps) - cfg.step_budget)
    if overrun_steps > 0:
        penalties.append(
            PenaltyEvent(
                code="BUDGET_OVERRUN",
                step_indices=tuple(s.step_index for s in ordered_steps[cfg.step_budget :]),
                penalty=overrun_steps * cfg.budget_overrun_penalty_per_step,
                detail=f"Exceeded step budget ({len(ordered_steps)} > {cfg.step_budget}).",
            )
        )

    total_penalty = sum(p.penalty for p in penalties)
    final_score = max(0.0, min(100.0, raw_score - total_penalty))
    passed = (
        not missing_required
        and out_of_order_count == 0
        and final_score >= cfg.pass_threshold
    )

    return TrajectoryGradeReport(
        task_id=task_id.strip(),
        total_steps=len(ordered_steps),
        step_budget=cfg.step_budget,
        raw_milestone_score=raw_score,
        total_penalty=total_penalty,
        final_score=final_score,
        passed=passed,
        milestones_achieved=achieved_count,
        milestones_total=len(milestones),
        out_of_order_count=out_of_order_count,
        redundant_clicks=redundant_clicks,
        retry_loops=retry_loops,
        jitter_events=jitter_events,
        budget_overrun_steps=overrun_steps,
        milestone_results=tuple(milestone_results),
        penalties=tuple(penalties),
    )
