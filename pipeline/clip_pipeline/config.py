import json
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path


@dataclass
class Project:
    """Loaded settings plus the folders the pipeline writes to."""

    settings: dict
    root: Path

    @property
    def slug(self) -> str:
        name = self.settings["campaign"]["name"]
        return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:60]

    @property
    def work(self) -> Path:
        path = self.root / "work" / self.slug
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def source_dir(self) -> Path:
        path = self.work / "source"
        path.mkdir(exist_ok=True)
        return path

    @property
    def clips_dir(self) -> Path:
        path = self.work / "clips"
        path.mkdir(exist_ok=True)
        return path

    @property
    def state_file(self) -> Path:
        return self.work / "clips.json"

    def section(self, name: str) -> dict:
        return self.settings.get(name, {})

    def load_clips(self) -> list:
        if not self.state_file.exists():
            return []
        return json.loads(self.state_file.read_text(encoding="utf-8"))

    def save_clips(self, clips: list) -> None:
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(clips, indent=2), encoding="utf-8")
        tmp.replace(self.state_file)


def load(path: str) -> Project:
    config_path = Path(path).resolve()
    if not config_path.exists():
        raise SystemExit(
            f"No settings file at {config_path}. "
            "Copy config.example.toml to config.toml first."
        )
    settings = tomllib.loads(config_path.read_text(encoding="utf-8"))
    return Project(settings=settings, root=config_path.parent)
