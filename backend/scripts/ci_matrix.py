"""Выбирает CI-матрицы пакетов и Docker-образов по изменённым путям репозитория."""

from __future__ import annotations

import argparse
import json
import os
import re
import tomllib
from collections.abc import Iterable, Mapping
from functools import lru_cache
from pathlib import Path

SERVICES = (
    "identity-service",
    "catalog-service",
    "support-service",
    "inventory-service",
    "payment-service",
    "order-service",
    "storefront-service",
)
BACKEND = Path(__file__).resolve().parents[1]
LIBRARIES = tuple(
    sorted(path.parent.name for path in (BACKEND / "libs").glob("*/pyproject.toml"))
)
MEMBERS = (*LIBRARIES, *SERVICES)

PACKAGE_PATHS = {
    **{f"backend/libs/{library}/": library for library in LIBRARIES},
    **{f"backend/services/{service}/": service for service in SERVICES},
}


@lru_cache(maxsize=1)
def _dependents() -> dict[str, set[str]]:
    dependents: dict[str, set[str]] = {member: set() for member in MEMBERS}
    for prefix, member in PACKAGE_PATHS.items():
        path = BACKEND.parent / prefix / "pyproject.toml"
        config = tomllib.loads(path.read_text(encoding="utf-8"))
        project = config["project"]
        requirements = [
            *project.get("dependencies", []),
            *(
                item
                for group in project.get("optional-dependencies", {}).values()
                for item in group
            ),
            *(
                item
                for group in config.get("dependency-groups", {}).values()
                for item in group
                if isinstance(item, str)
            ),
        ]
        for requirement in requirements:
            name = re.split(r"[\s\[<>=!~;@]", requirement, maxsplit=1)[0]
            if name in dependents:
                dependents[name].add(member)
    return dependents


def _expand_dependents(affected: set[str]) -> set[str]:
    pending = list(affected)
    dependents = _dependents()
    while pending:
        direct = dependents[pending.pop()] - affected
        affected.update(direct)
        pending.extend(direct)
    return affected


SHARED_INFRASTRUCTURE_FILES = {
    ".github/workflows/ci.yml",
    "backend/Makefile",
    "backend/pyproject.toml",
    "backend/uv.lock",
    "backend/scripts/ci_matrix.py",
}


def select_targets(changed_paths: Iterable[str]) -> dict[str, object]:
    """Возвращает затронутые цели: пакеты, образы и architecture-check."""
    paths = tuple(changed_paths)
    has_backend_changes = any(path.startswith("backend/") for path in paths)

    members: tuple[str, ...]
    if any(_is_shared_infrastructure(path) for path in paths):
        members = MEMBERS
    else:
        affected_members = {
            member
            for path in paths
            for prefix, member in PACKAGE_PATHS.items()
            if path.startswith(prefix)
        }
        affected_members = _expand_dependents(affected_members)
        members = tuple(member for member in MEMBERS if member in affected_members)

    return {
        "members": list(members),
        "services": [member for member in SERVICES if member in members],
        "has_backend_changes": has_backend_changes,
    }


def _is_shared_infrastructure(path: str) -> bool:
    return (
        path in SHARED_INFRASTRUCTURE_FILES
        or path.startswith("backend/docker-compose")
        and path.endswith((".yml", ".yaml"))
    )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--paths-json",
        default=os.environ.get("CHANGED_FILES", "[]"),
        help="JSON array of changed repository-relative paths",
    )
    parser.add_argument("--github-output", type=Path)
    args = parser.parse_args()

    paths = json.loads(args.paths_json)
    if not isinstance(paths, list) or not all(isinstance(path, str) for path in paths):
        parser.error("--paths-json must be a JSON array of strings")

    targets = select_targets(paths)
    result = json.dumps(targets, separators=(",", ":"))
    print(result)

    if args.github_output:
        _write_github_outputs(args.github_output, targets)

    return 0


def _write_github_outputs(output_path: Path, targets: Mapping[str, object]) -> None:
    output_path.write_text(
        "\n".join(
            (
                f"members={json.dumps(targets['members'])}",
                f"services={json.dumps(targets['services'])}",
                f"has_backend_changes={str(targets['has_backend_changes']).lower()}",
            )
        )
        + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    raise SystemExit(main())
