from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class ComposeProject:
    root: Path
    context: str | None = None

    @property
    def config_dir(self) -> Path:
        return self.root / ".local" / "docker"

    @property
    def env_file(self) -> Path:
        return self.config_dir / "compose.env"

    def command(self, *arguments: str) -> list[str]:
        if not self.env_file.exists():
            raise SystemExit("Сначала выполните init")
        docker = ["docker"]
        if self.context:
            docker += ["--context", self.context]
        return [
            *docker,
            "compose",
            "--env-file",
            str(self.env_file),
            "-f",
            str(self.root / "compose.yaml"),
            *arguments,
        ]
