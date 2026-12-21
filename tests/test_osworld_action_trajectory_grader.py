"""Unit tests for osworld-action-trajectory-grader."""
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from osworld_action_trajectory_grader import (
    GraderConfig,
    Milestone,
    TrajectoryGradingError,
    TrajectoryStep,
    grade_trajectory,
)
from osworld_action_trajectory_grader.cli import main as cli_main


class TestOSWorldActionTrajectoryGrader(unittest.TestCase):
    def test_clean_ordered_trajectory_passes_with_full_score(self) -> None:
        milestones = [
            Milestone("m1", "Launch browser", required_tags=("browser_open",), weight=0.5),
            Milestone("m2", "Submit form", required_tags=("form_submitted",), weight=0.5),
        ]
        steps = [
            TrajectoryStep(0, "click", target="chrome", x=40, y=50, state_tags=("browser_open",)),
            TrajectoryStep(1, "click", target="submit", x=400, y=500, state_tags=("form_submitted",)),
        ]
        report = grade_trajectory("task-1", steps, milestones, GraderConfig(step_budget=4))
        self.assertTrue(report.passed)
        self.assertEqual(report.final_score, 100.0)
        self.assertEqual(report.milestones_achieved, 2)
        self.assertEqual(report.total_penalty, 0.0)

    def test_detects_redundant_clicks_jitter_retries_and_budget_overrun(self) -> None:
        milestones = [Milestone("m1", "Done", required_tags=("done",), weight=1.0)]
        steps = [
            TrajectoryStep(0, "move", x=100.0, y=100.0),
            TrajectoryStep(1, "move", x=108.0, y=103.0),
            TrajectoryStep(2, "move", x=101.0, y=101.0),
            TrajectoryStep(3, "click", target="btn", x=200.0, y=200.0),
            TrajectoryStep(4, "click", target="btn", x=202.0, y=201.0),
            TrajectoryStep(5, "click", target="save", success=False),
            TrajectoryStep(6, "click", target="save", success=False),
            TrajectoryStep(7, "type", command="echo ok", state_tags=("done",)),
        ]
        cfg = GraderConfig(step_budget=5, max_repeat_retries=1, pass_threshold=80.0)
        report = grade_trajectory("task-noisy", steps, milestones, cfg)
        self.assertEqual(report.jitter_events, 1)
        self.assertEqual(report.redundant_clicks, 1)
        self.assertEqual(report.retry_loops, 1)
        self.assertEqual(report.budget_overrun_steps, 3)
        self.assertFalse(report.passed)

    def test_out_of_order_milestone_gets_partial_credit_and_fails(self) -> None:
        milestones = [
            Milestone("m1", "First", required_tags=("a",), weight=0.5),
            Milestone("m2", "Second", required_tags=("b",), weight=0.5),
        ]
        steps = [
            TrajectoryStep(0, "type", command="b", state_tags=("b",)),
            TrajectoryStep(1, "type", command="a", state_tags=("a",)),
        ]
        report = grade_trajectory("task-ooo", steps, milestones)
        self.assertEqual(report.out_of_order_count, 1)
        self.assertFalse(report.passed)
        self.assertLess(report.raw_milestone_score, 100.0)

    def test_invalid_inputs_raise_grading_error(self) -> None:
        with self.assertRaises(TrajectoryGradingError):
            grade_trajectory("", [], [Milestone("m1", "x")])
        with self.assertRaises(TrajectoryGradingError):
            grade_trajectory("t1", [], [])
        with self.assertRaises(TrajectoryGradingError):
            grade_trajectory("t1", [TrajectoryStep(0, "click", x=10.0, y=None)], [Milestone("m1", "x")])

    def test_cli_demo_and_input_file(self) -> None:
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli_main(["--demo"])
        self.assertEqual(rc, 0)
        demo_out = json.loads(buf.getvalue())
        self.assertTrue(demo_out["clean_trajectory"]["passed"])
        self.assertGreater(demo_out["noisy_trajectory"]["total_penalty"], 0.0)

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "trace.json"
            path.write_text(
                json.dumps(
                    {
                        "task_id": "cli-t1",
                        "steps": [{"step_index": 0, "action_type": "type", "command": "ls", "state_tags": ["listed"]}],
                        "milestones": [{"milestone_id": "m1", "description": "List", "required_tags": ["listed"]}],
                    }
                ),
                encoding="utf-8",
            )
            out = io.StringIO()
            with redirect_stdout(out):
                rc2 = cli_main(["--input", str(path)])
            self.assertEqual(rc2, 0)
            self.assertTrue(json.loads(out.getvalue())["passed"])
