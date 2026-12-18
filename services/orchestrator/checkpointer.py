import json
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional


class BaseCheckpointer(ABC):
    """Abstract interface for storing and resuming LangGraph workflow checkpoints."""

    @abstractmethod
    def save_checkpoint(self, workflow_id: str, state: Dict[str, Any], stage: str) -> None:
        """Persist state checkpoint for a workflow."""
        pass

    @abstractmethod
    def load_checkpoint(self, workflow_id: str) -> Optional[Dict[str, Any]]:
        """Retrieve the latest checkpoint for a workflow."""
        pass


class MemoryCheckpointer(BaseCheckpointer):
    """In-memory checkpointer suitable for development and tests."""

    def __init__(self):
        self._checkpoints: Dict[str, Dict[str, Any]] = {}

    def save_checkpoint(self, workflow_id: str, state: Dict[str, Any], stage: str) -> None:
        self._checkpoints[workflow_id] = {
            "workflow_id": workflow_id,
            "stage": stage,
            "state": dict(state),
            "saved_at": datetime.now(timezone.utc).isoformat(),
        }

    def load_checkpoint(self, workflow_id: str) -> Optional[Dict[str, Any]]:
        record = self._checkpoints.get(workflow_id)
        if record:
            return record["state"]
        return None

    def clear(self) -> None:
        self._checkpoints.clear()


class JsonFileCheckpointer(BaseCheckpointer):
    """
    Disk-backed JSON checkpointer for process-restart workflow recovery
    without requiring an external broker or database daemon.
    """

    def __init__(self, checkpoint_dir: str | Path):
        self.checkpoint_dir = Path(checkpoint_dir)
        self.checkpoint_dir.mkdir(parents=True, exist_ok=True)

    def _path_for(self, workflow_id: str) -> Path:
        safe_id = "".join(c if c.isalnum() or c in "-_" else "_" for c in workflow_id)
        return self.checkpoint_dir / f"{safe_id}.json"

    def save_checkpoint(self, workflow_id: str, state: Dict[str, Any], stage: str) -> None:
        target = self._path_for(workflow_id)
        tmp = target.with_suffix(".tmp")
        safe_state = {k: v for k, v in dict(state).items() if k != "raw_resume_bytes"}
        envelope = {
            "workflow_id": workflow_id,
            "stage": stage,
            "state": safe_state,
            "saved_at": datetime.now(timezone.utc).isoformat(),
        }
        tmp.write_text(json.dumps(envelope, default=str), encoding="utf-8")
        tmp.replace(target)

    def load_checkpoint(self, workflow_id: str) -> Optional[Dict[str, Any]]:
        target = self._path_for(workflow_id)
        if not target.exists():
            return None
        record = json.loads(target.read_text(encoding="utf-8"))
        return dict(record.get("state") or {})


default_checkpointer = MemoryCheckpointer()
