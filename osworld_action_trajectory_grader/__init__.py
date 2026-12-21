"""OSWorld Action Trajectory Grader for computer-use and CLI agent benchmarks."""
from .core import (
    GraderConfig,
    Milestone,
    MilestoneResult,
    PenaltyEvent,
    TrajectoryGradeReport,
    TrajectoryGradingError,
    TrajectoryStep,
    grade_trajectory,
)

__version__ = "0.1.0"
__all__ = [
    "GraderConfig",
    "Milestone",
    "MilestoneResult",
    "PenaltyEvent",
    "TrajectoryGradeReport",
    "TrajectoryGradingError",
    "TrajectoryStep",
    "grade_trajectory",
]
