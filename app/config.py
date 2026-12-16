from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


BASE_DIR = Path(__file__).resolve().parent.parent
APP_NAME = "本地 AI 协作台"
APP_VERSION = "0.4.1"
HOST = os.environ.get("AI_COLLAB_HOST", "127.0.0.1")
PORT = int(os.environ.get("AI_COLLAB_PORT", "8787"))


@dataclass(frozen=True)
class StoragePaths:
    data_dir: Path
    db_path: Path
    artifacts_dir: Path
    runs_dir: Path
    backups_dir: Path

    def ensure(self) -> "StoragePaths":
        for path in (self.data_dir, self.artifacts_dir, self.runs_dir, self.backups_dir):
            path.mkdir(parents=True, exist_ok=True)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        return self


def get_storage_paths() -> StoragePaths:
    """Resolve local storage paths. Tests can override AI_COLLAB_DATA_DIR."""
    env_data = os.environ.get("AI_COLLAB_DATA_DIR")
    data_dir = Path(env_data).resolve() if env_data else (BASE_DIR / "data")
    return StoragePaths(
        data_dir=data_dir,
        db_path=data_dir / "platform.db",
        artifacts_dir=data_dir / "artifacts",
        runs_dir=data_dir / "runs",
        backups_dir=data_dir / "backups",
    ).ensure()
