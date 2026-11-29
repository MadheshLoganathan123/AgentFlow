from services.orchestrator.checkpointer import (
    BaseCheckpointer,
    MemoryCheckpointer,
    default_checkpointer,
)
from services.orchestrator.job_discovery_workflow import JobDiscoveryAndMatchingWorkflow
from services.orchestrator.state import AgentFlowWorkflowState
from services.orchestrator.workflow import ProfileOnboardingWorkflow

__all__ = [
    "AgentFlowWorkflowState",
    "BaseCheckpointer",
    "MemoryCheckpointer",
    "default_checkpointer",
    "ProfileOnboardingWorkflow",
    "JobDiscoveryAndMatchingWorkflow",
    "ApplicationPreparationWorkflow",
]


def __getattr__(name: str):
    # Lazy import to break the circular dependency:
    #   orchestrator.__init__ -> application_prep_workflow
    #     -> services.api.services.* -> services.api (pkg init)
    #       -> services.api.main -> routers.packages -> orchestrator
    if name == "ApplicationPreparationWorkflow":
        from services.orchestrator.application_prep_workflow import (  # noqa: PLC0415
            ApplicationPreparationWorkflow,
        )
        return ApplicationPreparationWorkflow
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

