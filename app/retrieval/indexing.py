"""Deterministic repository profiling (FR-008).

Produces languages, frameworks, manifests, validation commands and key directories,
each with the evidence (file path) it was derived from.
"""

from __future__ import annotations

import json
import re
import tomllib
from collections import Counter
from pathlib import PurePosixPath

from app.sandbox.policies import PolicyViolation, Workspace

EXT_LANG = {
    ".py": "Python", ".js": "JavaScript", ".jsx": "JavaScript", ".mjs": "JavaScript", ".cjs": "JavaScript",
    ".ts": "TypeScript", ".tsx": "TypeScript", ".go": "Go", ".rs": "Rust", ".java": "Java", ".kt": "Kotlin",
    ".rb": "Ruby", ".php": "PHP", ".cs": "C#", ".cpp": "C++", ".c": "C", ".h": "C", ".swift": "Swift",
    ".scala": "Scala", ".sql": "SQL", ".sh": "Shell", ".vue": "Vue", ".svelte": "Svelte",
}
SUPPORTED_LANGUAGES = {"Python", "JavaScript", "TypeScript"}
MANIFESTS = ["pyproject.toml", "requirements.txt", "requirements-dev.txt", "setup.py", "setup.cfg", "Pipfile",
             "poetry.lock", "package.json", "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "tsconfig.json",
             "go.mod", "Cargo.toml", "pom.xml", "build.gradle", "Gemfile", "composer.json", "Makefile",
             "tox.ini", "pytest.ini", "mypy.ini", ".ruff.toml", "ruff.toml", "jest.config.js", "vitest.config.ts",
             ".eslintrc.json", "eslint.config.js"]
PY_FRAMEWORKS = {"fastapi": "FastAPI", "django": "Django", "flask": "Flask", "sqlalchemy": "SQLAlchemy",
                 "pydantic": "Pydantic", "pytest": "pytest", "celery": "Celery", "langgraph": "LangGraph"}
JS_FRAMEWORKS = {"react": "React", "next": "Next.js", "express": "Express", "vue": "Vue", "@angular/core": "Angular",
                 "jest": "Jest", "vitest": "Vitest", "@nestjs/core": "NestJS", "svelte": "Svelte", "fastify": "Fastify"}
GUIDANCE_FILES = ["AGENTS.md", "CONTRIBUTING.md", "CLAUDE.md", ".github/copilot-instructions.md", "README.md"]


def _read(ws: Workspace, rel: str, limit: int = 200_000) -> str | None:
    try:
        return ws.read_text(rel, max_bytes=limit)
    except (PolicyViolation, OSError):
        return None


def _py_deps(ws: Workspace, files: set[str]) -> set[str]:
    deps: set[str] = set()
    if "pyproject.toml" in files and (txt := _read(ws, "pyproject.toml")):
        try:
            data = tomllib.loads(txt)
        except tomllib.TOMLDecodeError:
            data = {}
        proj = data.get("project", {})
        raw = list(proj.get("dependencies", []))
        for group in proj.get("optional-dependencies", {}).values():
            raw += group
        poetry = data.get("tool", {}).get("poetry", {})
        raw += list(poetry.get("dependencies", {})) + list(poetry.get("dev-dependencies", {}))
        for grp in poetry.get("group", {}).values():
            raw += list(grp.get("dependencies", {}))
        deps |= {re.split(r"[\s<>=!~\[;]", d, maxsplit=1)[0].lower() for d in raw if d}
    for req in ("requirements.txt", "requirements-dev.txt"):
        if req in files and (txt := _read(ws, req)):
            for line in txt.splitlines():
                line = line.strip()
                if line and not line.startswith(("#", "-")):
                    deps.add(re.split(r"[\s<>=!~\[;]", line, maxsplit=1)[0].lower())
    return deps


def profile_repository(ws: Workspace, repo_config: dict | None = None) -> dict:
    repo_config = repo_config or {}
    files = list(ws.iter_files())
    fileset = set(files)
    langs = Counter()
    for f in files:
        lang = EXT_LANG.get(PurePosixPath(f).suffix.lower())
        if lang:
            langs[lang] += 1
    manifests = [m for m in MANIFESTS if m in fileset]
    evidence: list[dict] = [{"fact": f"manifest:{m}", "path": m} for m in manifests]

    frameworks: set[str] = set()
    py_deps = _py_deps(ws, fileset)
    for dep, name in PY_FRAMEWORKS.items():
        if dep in py_deps:
            frameworks.add(name)
            evidence.append({"fact": f"framework:{name}", "path": "pyproject.toml/requirements"})

    pkg: dict = {}
    if "package.json" in fileset and (txt := _read(ws, "package.json")):
        try:
            pkg = json.loads(txt)
        except ValueError:
            pkg = {}
    js_deps = set(pkg.get("dependencies", {}) or {}) | set(pkg.get("devDependencies", {}) or {})
    for dep, name in JS_FRAMEWORKS.items():
        if dep in js_deps:
            frameworks.add(name)
            evidence.append({"fact": f"framework:{name}", "path": "package.json"})

    test_files = [f for f in files if _is_test_file(f)]
    commands = detect_commands(fileset, py_deps, pkg, test_files)
    # Validated customer configuration overrides detection.
    for kind in ("test", "lint", "typecheck"):
        if isinstance(repo_config.get("commands", {}).get(kind), list):
            commands[kind] = repo_config["commands"][kind]

    top_dirs = Counter(f.split("/", 1)[0] for f in files if "/" in f)
    primary = langs.most_common(1)[0][0] if langs else None
    return {
        "languages": dict(langs.most_common()),
        "primary_language": primary,
        "supported": primary in SUPPORTED_LANGUAGES,
        "frameworks": sorted(frameworks),
        "manifests": manifests,
        "package_manager": _package_manager(fileset),
        "commands": commands,
        "key_directories": [d for d, _ in top_dirs.most_common(12)],
        "test_directories": sorted({f.rsplit("/", 1)[0] for f in test_files if "/" in f})[:20],
        "test_file_count": len(test_files),
        "file_count": len(files),
        "guidance_files": [g for g in GUIDANCE_FILES if g in fileset],  # untrusted, convention hints only
        "evidence": evidence,
    }


def _is_test_file(path: str) -> bool:
    name = PurePosixPath(path).name
    return bool(
        re.match(r"^test_.*\.py$|^.*_test\.py$|^.*\.(test|spec)\.[jt]sx?$|^.*_test\.go$", name)
        or "/tests/" in f"/{path}" or "/__tests__/" in f"/{path}"
    ) and PurePosixPath(path).suffix in {".py", ".js", ".jsx", ".ts", ".tsx", ".go"}


def _package_manager(fileset: set[str]) -> str | None:
    if "pnpm-lock.yaml" in fileset:
        return "pnpm"
    if "yarn.lock" in fileset:
        return "yarn"
    if "package.json" in fileset:
        return "npm"
    if "poetry.lock" in fileset:
        return "poetry"
    if fileset & {"pyproject.toml", "requirements.txt", "setup.py"}:
        return "pip"
    return None


def detect_commands(fileset: set[str], py_deps: set[str], pkg: dict, test_files: list[str]) -> dict:
    cmds: dict[str, list[str] | None] = {"test": None, "lint": None, "typecheck": None}
    has_py_tests = any(f.endswith(".py") for f in test_files)
    if "pytest" in py_deps or "pytest.ini" in fileset or (has_py_tests and fileset & {"pyproject.toml", "setup.py",
                                                                                         "requirements.txt"}):
        cmds["test"] = ["python", "-m", "pytest", "-q"]
    elif has_py_tests:
        cmds["test"] = ["python", "-m", "unittest", "discover"]
    if "ruff" in py_deps or fileset & {"ruff.toml", ".ruff.toml"}:
        cmds["lint"] = ["ruff", "check", "."]
    if "mypy" in py_deps or "mypy.ini" in fileset:
        cmds["typecheck"] = ["mypy", "."]
    scripts = (pkg or {}).get("scripts", {}) or {}
    runner = _package_manager(fileset) or "npm"
    if runner == "poetry" or runner == "pip":
        runner = "npm"
    if "test" in scripts and not cmds["test"] and "no test specified" not in str(scripts["test"]):
        cmds["test"] = [runner, "test"] if runner != "yarn" else ["yarn", "test"]
    if "lint" in scripts and not cmds["lint"]:
        cmds["lint"] = [runner, "run", "lint"]
    for key in ("typecheck", "type-check", "tsc"):
        if key in scripts and not cmds["typecheck"]:
            cmds["typecheck"] = [runner, "run", key]
    if not cmds["typecheck"] and "tsconfig.json" in fileset:
        cmds["typecheck"] = ["npx", "tsc", "--noEmit"]
    return cmds
