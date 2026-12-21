"""CLI entrypoint for osworld-action-trajectory-grader."""
import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from .core import (
    GraderConfig,
    Milestone,
    TrajectoryGradingError,
    TrajectoryStep,
    grade_trajectory,
)


def _run_demo() -> Dict[str, Any]:
    milestones = [
        Milestone("open_editor", "Focus editor", required_tags=("editor_ready",), weight=0.4),
        Milestone("save_config", "Write config file", required_tags=("file_saved",), weight=0.6),
    ]
    clean_steps = [
        TrajectoryStep(0, "click", target="vscode_icon", x=48, y=210, state_tags=("editor_ready",)),
        TrajectoryStep(1, "type", command=":w config.yaml", state_tags=("file_saved",)),
    ]
    noisy_steps = [
        TrajectoryStep(0, "click", target="vscode_icon", x=48, y=210, state_tags=()),
        TrajectoryStep(1, "click", target="vscode_icon", x=50, y=212, state_tags=("editor_ready",)),
        TrajectoryStep(2, "click", target="save_btn", x=300, y=40, success=False, error="disabled"),
        TrajectoryStep(3, "click", target="save_btn", x=300, y=40, success=False, error="disabled"),
        TrajectoryStep(4, "type", command=":w config.yaml", state_tags=("file_saved",)),
    ]
    cfg = GraderConfig(step_budget=4)
    return {
        "demo": True,
        "clean_trajectory": grade_trajectory("demo-clean", clean_steps, milestones, cfg).to_dict(),
        "noisy_trajectory": grade_trajectory("demo-noisy", noisy_steps, milestones, cfg).to_dict(),
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="osworld-action-trajectory-grader",
        description="Grade GUI and CLI agent action trajectories against ordered milestones.",
    )
    parser.add_argument("--demo", action="store_true", help="Run built-in clean vs noisy trajectory demo")
    parser.add_argument("--input", type=str, help="Path to JSON file containing task_id, steps, and milestones")
    args = parser.parse_args(argv)

    if args.demo:
        print(json.dumps(_run_demo(), indent=2))
        return 0

    if not args.input:
        parser.error("Provide --input <trajectory.json> or --demo")

    try:
        raw: Dict[str, Any] = json.loads(Path(args.input).read_text(encoding="utf-8"))
        steps = [
            TrajectoryStep(
                step_index=int(s["step_index"]),
                action_type=str(s["action_type"]),
                target=str(s.get("target", "")),
                x=s.get("x"),
                y=s.get("y"),
                text=str(s.get("text", "")),
                command=str(s.get("command", "")),
                success=bool(s.get("success", True)),
                error=str(s.get("error", "")),
                state_tags=tuple(s.get("state_tags", ())),
                latency_ms=float(s.get("latency_ms", 0.0)),
            )
            for s in raw["steps"]
        ]
        milestones = [
            Milestone(
                milestone_id=str(m["milestone_id"]),
                description=str(m.get("description", "")),
                required_tags=tuple(m.get("required_tags", ())),
                required_action_types=tuple(m.get("required_action_types", ())),
                weight=float(m.get("weight", 1.0)),
                required=bool(m.get("required", True)),
            )
            for m in raw["milestones"]
        ]
        cfg_raw = raw.get("config", {})
        cfg = GraderConfig(
            step_budget=int(cfg_raw.get("step_budget", 20)),
            jitter_radius_px=float(cfg_raw.get("jitter_radius_px", 12.0)),
            max_repeat_retries=int(cfg_raw.get("max_repeat_retries", 1)),
            pass_threshold=float(cfg_raw.get("pass_threshold", 70.0)),
        )
        report = grade_trajectory(str(raw["task_id"]), steps, milestones, cfg)
    except (OSError, KeyError, TypeError, ValueError, TrajectoryGradingError) as exc:
        print(json.dumps({"error": str(exc)}, indent=2), file=sys.stderr)
        return 1

    print(json.dumps(report.to_dict(), indent=2))
    return 0 if report.passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
