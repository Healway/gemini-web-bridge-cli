"""Modular v1.1 feature package for Gemini Web Bridge CLI.

Each capability lives in its own focused module so individual features can be
upgraded, tested, or replaced independently without bloating bridge/cli.py.
"""

from bridge.i18n import t

from .checkpoint import (
    CheckpointInfo,
    build_review_prompt,
    create_checkpoint,
    list_checkpoints,
    restore_checkpoint,
)
from .context_inject import MentionResult, collect_git_context, expand_prompt_mentions
from .custom_commands import CustomCommand, discover_custom_commands
from .goal_runner import (
    DONE_MARKER,
    GoalConfig,
    GoalState,
    GoalTurnRecord,
    latest_resumable_goal,
    list_goals,
    load_goal,
    parse_goal_args,
    run_goal_loop,
    run_verify_command,
    save_goal_state,
)
from .memory import (
    ProjectMemory,
    find_project_memory,
    init_project_memory,
    load_project_memory,
    wrap_prompt_with_memory,
)
from .plan_mode import PlanState, build_plan_execution_prompt, build_plan_prompt
from .router import FeatureRouter
from .updater import (
    APP_VERSION,
    MIN_EXTENSION_VERSION,
    UpdateActionResult,
    UpdateCheckResult,
    check_for_updates,
    is_extension_outdated,
    is_newer_version,
    parse_semver,
    read_cached_update_status,
    run_safe_update,
    start_background_update_check,
)

def get_v11_slash_commands():
    return [
        ("/goal", t("cmd.goal")),
        ("/plan", t("cmd.plan")),
        ("/review", t("cmd.review")),
        ("/checkpoint", t("cmd.checkpoint")),
        ("/init", t("cmd.init")),
        ("/memory", t("cmd.memory")),
        ("/commands", t("cmd.commands")),
        ("/reload", t("cmd.reload")),
        ("/update", t("cmd.update")),
    ]


V11_SLASH_COMMANDS = get_v11_slash_commands()

__all__ = [
    "APP_VERSION",
    "CheckpointInfo",
    "CustomCommand",
    "DONE_MARKER",
    "FeatureRouter",
    "GoalConfig",
    "GoalState",
    "GoalTurnRecord",
    "MIN_EXTENSION_VERSION",
    "MentionResult",
    "PlanState",
    "ProjectMemory",
    "UpdateActionResult",
    "UpdateCheckResult",
    "V11_SLASH_COMMANDS",
    "build_plan_execution_prompt",
    "build_plan_prompt",
    "build_review_prompt",
    "check_for_updates",
    "collect_git_context",
    "create_checkpoint",
    "discover_custom_commands",
    "expand_prompt_mentions",
    "find_project_memory",
    "get_v11_slash_commands",
    "init_project_memory",
    "is_extension_outdated",
    "is_newer_version",
    "latest_resumable_goal",
    "list_checkpoints",
    "list_goals",
    "load_goal",
    "load_project_memory",
    "parse_goal_args",
    "parse_semver",
    "read_cached_update_status",
    "restore_checkpoint",
    "run_goal_loop",
    "run_safe_update",
    "run_verify_command",
    "save_goal_state",
    "start_background_update_check",
    "wrap_prompt_with_memory",
]
