"""File discovery and exclusion policy for safe, deterministic Code RAG ingestion."""

from __future__ import annotations

from pathlib import Path

import pathspec

DEFAULT_EXCLUDED_DIRS = {
    ".git",
    ".hg",
    ".svn",
    "node_modules",
    ".venv",
    "venv",
    "env",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    "dist",
    "build",
    "coverage",
    ".next",
    ".vite",
    ".devsquad_data",
}

SENSITIVE_FILENAME_PATTERNS = [
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "id_rsa*",
    "id_ed25519*",
    "*credentials*.json",
    "*secret*.yaml",
    "*secret*.yml",
]

BINARY_OR_LOCK_EXTENSIONS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".ico",
    ".pdf",
    ".zip",
    ".tar",
    ".gz",
    ".whl",
    ".so",
    ".dylib",
    ".dll",
    ".exe",
    ".pyc",
    ".pyo",
    ".db",
    ".sqlite",
    ".sqlite3",
    ".woff",
    ".woff2",
    ".ttf",
    ".lock",
}

EXCLUDED_LOCKFILES = {
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "uv.lock",
    "poetry.lock",
    "Cargo.lock",
}

LANGUAGE_BY_EXT = {
    ".py": "python",
    ".ts": "typescript",
    ".tsx": "tsx",
    ".js": "javascript",
    ".jsx": "javascript",
    ".md": "markdown",
    ".mdx": "markdown",
    ".json": "json",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".toml": "toml",
    ".sql": "sql",
    ".sh": "shell",
    ".html": "html",
    ".css": "css",
}


class IngestionExclusionPolicy:
    """Determines whether a repository file is safe and eligible for Code RAG indexing."""

    def __init__(self, repo_root: Path, *, max_file_bytes: int = 524_288) -> None:
        self.repo_root = repo_root.resolve()
        self.max_file_bytes = max_file_bytes
        self._sensitive_spec = pathspec.PathSpec.from_lines("gitignore", SENSITIVE_FILENAME_PATTERNS)
        gitignore_lines: list[str] = []
        gitignore_path = self.repo_root / ".gitignore"
        if gitignore_path.is_file():
            try:
                gitignore_lines = gitignore_path.read_text(encoding="utf-8", errors="ignore").splitlines()
            except OSError:
                gitignore_lines = []
        self._gitignore_spec = pathspec.PathSpec.from_lines("gitignore", gitignore_lines)

    def detect_language(self, rel_path: str) -> str:
        path_obj = Path(rel_path)
        ext = path_obj.suffix.lower()
        if ext in LANGUAGE_BY_EXT:
            return LANGUAGE_BY_EXT[ext]
        if path_obj.name.lower().startswith("dockerfile"):
            return "dockerfile"
        return "text"

    def is_allowed(self, file_path: Path) -> bool:
        try:
            resolved = file_path.resolve()
            rel = resolved.relative_to(self.repo_root)
        except ValueError:
            return False

        if file_path.is_symlink() or not resolved.is_file():
            return False

        parts = set(rel.parts)
        if parts & DEFAULT_EXCLUDED_DIRS:
            return False

        rel_posix = rel.as_posix()
        name = rel.name

        if name in EXCLUDED_LOCKFILES:
            return False

        # Allow .env.example as documentation, block real .env* and secrets
        if name != ".env.example" and (
            self._sensitive_spec.match_file(rel_posix) or self._sensitive_spec.match_file(name)
        ):
            return False

        if self._gitignore_spec.match_file(rel_posix):
            return False

        if rel.suffix.lower() in BINARY_OR_LOCK_EXTENSIONS:
            return False

        try:
            stat = resolved.stat()
            if stat.st_size == 0 or stat.st_size > self.max_file_bytes:
                return False
            with resolved.open("rb") as fh:
                sample = fh.read(2048)
                if b"\x00" in sample:
                    return False
        except OSError:
            return False

        return True

    def iter_eligible_files(self) -> list[tuple[str, Path]]:
        eligible: list[tuple[str, Path]] = []
        for candidate in sorted(self.repo_root.rglob("*")):
            if candidate.is_dir():
                continue
            if self.is_allowed(candidate):
                rel_posix = candidate.resolve().relative_to(self.repo_root).as_posix()
                eligible.append((rel_posix, candidate.resolve()))
        return eligible
