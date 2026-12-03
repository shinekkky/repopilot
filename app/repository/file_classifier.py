"""Deterministic repository file classification."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path


class FileCategory(StrEnum):
    """High-level repository file categories."""

    SOURCE_CODE = "source_code"
    TEST_CODE = "test_code"
    DOCUMENTATION = "documentation"
    CONFIGURATION = "configuration"
    BUILD_SCRIPT = "build_script"
    UNKNOWN = "unknown"


class Language(StrEnum):
    """Languages recognized by the repository scanner."""

    C = "c"
    CONFIG = "config"
    CPP = "cpp"
    GO = "go"
    JAVA = "java"
    JAVASCRIPT = "javascript"
    JSON = "json"
    MARKDOWN = "markdown"
    PYTHON = "python"
    RUST = "rust"
    TEXT = "text"
    TOML = "toml"
    TYPESCRIPT = "typescript"
    UNKNOWN = "unknown"
    YAML = "yaml"


@dataclass(frozen=True, slots=True)
class FileClassification:
    """Resolved category and language for a repository file."""

    category: FileCategory
    language: Language


_LANGUAGE_BY_SUFFIX: dict[str, Language] = {
    ".c": Language.C,
    ".cc": Language.CPP,
    ".cfg": Language.CONFIG,
    ".cpp": Language.CPP,
    ".cxx": Language.CPP,
    ".go": Language.GO,
    ".h": Language.C,
    ".hpp": Language.CPP,
    ".ini": Language.CONFIG,
    ".java": Language.JAVA,
    ".js": Language.JAVASCRIPT,
    ".json": Language.JSON,
    ".jsx": Language.JAVASCRIPT,
    ".md": Language.MARKDOWN,
    ".py": Language.PYTHON,
    ".pyi": Language.PYTHON,
    ".rs": Language.RUST,
    ".toml": Language.TOML,
    ".ts": Language.TYPESCRIPT,
    ".tsx": Language.TYPESCRIPT,
    ".txt": Language.TEXT,
    ".yaml": Language.YAML,
    ".yml": Language.YAML,
}

_TEST_DIRECTORIES = frozenset({"__tests__", "spec", "specs", "test", "tests"})
_TEST_FILE_PREFIXES = ("test_",)
_TEST_FILE_SUFFIXES = (
    "_test.go",
    "_test.py",
    "_test.rs",
    ".spec.js",
    ".spec.ts",
    ".spec.tsx",
    ".test.js",
    ".test.ts",
    ".test.tsx",
)
_BUILD_SCRIPT_NAMES = frozenset(
    {
        "build.py",
        "build.sh",
        "dockerfile",
        "makefile",
        "noxfile.py",
        "setup.py",
    }
)
_CONFIGURATION_SUFFIXES = frozenset({".cfg", ".ini", ".json", ".toml", ".yaml", ".yml"})
_DOCUMENTATION_SUFFIXES = frozenset({".md"})


def language_for_path(path: str | Path) -> Language:
    """Return the detected language for a path."""

    return _LANGUAGE_BY_SUFFIX.get(Path(path).suffix.casefold(), Language.UNKNOWN)


def classify_repository_file(relative_path: str | Path) -> FileClassification:
    """Classify a repository-relative path without reading file content."""

    path = Path(str(relative_path).replace("\\", "/"))
    normalized = path.as_posix().casefold()
    name = path.name.casefold()
    parts = {part.casefold() for part in path.parts[:-1]}
    suffix = path.suffix.casefold()
    language = _LANGUAGE_BY_SUFFIX.get(suffix, Language.UNKNOWN)

    if (
        parts.intersection(_TEST_DIRECTORIES)
        or name == "conftest.py"
        or name.startswith(_TEST_FILE_PREFIXES)
        or name.endswith(_TEST_FILE_SUFFIXES)
    ):
        return FileClassification(FileCategory.TEST_CODE, language)

    if name in _BUILD_SCRIPT_NAMES or name.endswith((".mk",)):
        return FileClassification(FileCategory.BUILD_SCRIPT, language)

    if suffix in _DOCUMENTATION_SUFFIXES or any(
        part in {"doc", "docs", "documentation"} for part in parts
    ):
        return FileClassification(FileCategory.DOCUMENTATION, language)

    if suffix in _CONFIGURATION_SUFFIXES:
        return FileClassification(FileCategory.CONFIGURATION, language)

    if language is not Language.UNKNOWN:
        return FileClassification(FileCategory.SOURCE_CODE, language)

    if "readme" in normalized:
        return FileClassification(FileCategory.DOCUMENTATION, language)

    return FileClassification(FileCategory.UNKNOWN, Language.UNKNOWN)
