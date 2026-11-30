"""Валидация GitHub Actions workflow (CI).

Регрессия: job-level `if` с контекстом `env` GitHub отвергает на этапе
парсинга ("Unrecognized named-value: 'env'") — весь workflow падает с
"Invalid workflow file", не создавая ни одной джобы. Локальный YAML при этом
остаётся синтаксически валидным, поэтому yamllint проблему не ловит.

Контекст `env` доступен только в step-level `if`, но не в job-level. Для
переключения джоб по флагу нужно использовать `vars` (поддерживается и в
GitHub, и в Forgejo Actions).
"""

from __future__ import annotations

from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"


def _load_workflow() -> dict:
    return yaml.safe_load(WORKFLOW.read_text())


def test_workflow_parses() -> None:
    """Workflow обязан парситься как YAML и содержать джобы."""
    data = _load_workflow()
    assert isinstance(data, dict)
    assert "jobs" in data and data["jobs"], "workflow без джобов"


def test_no_env_context_in_job_level_if() -> None:
    """job-level `if` не должен использовать контекст `env`.

    `env` в job.if не поддерживается GitHub и роняет весь workflow на
    парсинге. Флаг джобы переключается через `vars`.
    """
    data = _load_workflow()
    offenders = []
    for job_id, job in data["jobs"].items():
        condition = job.get("if")
        if isinstance(condition, str) and "env." in condition:
            offenders.append(f"{job_id}: {condition}")
    assert not offenders, "env-контекст в job-level if: " + "; ".join(offenders)
