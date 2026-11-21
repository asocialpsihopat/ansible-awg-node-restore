"""Регрессия: плейбук должен работать в --check режиме (ТЗ раздел 7).

Дефект P1-8: read-only команды (getent, sysctl -n, ip rule/route show) в
check_mode пропускались, а следующий set_fact/when читал их пустой .stdout →
undefined и падение.

Тест статический: для каждой READ-ONLY задачи (`changed_when: false` +
command/shell), чей `register` читается ДРУГОЙ задачей (не собственным
until/when), требуется `check_mode: false` либо guard по `ansible_check_mode`.

Из области теста исключены:
- state-changing команды (provision/restore и т.p.) — они легитимно
  пропускаются в --check;
- register, читаемый только внутри своей же задачи (until/own when).
"""

from __future__ import annotations

from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
ROLE_TASKS = sorted((REPO_ROOT / "roles").glob("*/tasks/*.yml"))
CMD_MODULES = ("ansible.builtin.command", "ansible.builtin.shell", "command", "shell")


def _iter_tasks(node):
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _iter_tasks(value)
    elif isinstance(node, list):
        for item in node:
            yield from _iter_tasks(item)


CMD_MODULES = ("ansible.builtin.command", "ansible.builtin.shell", "command", "shell")
# Любой модуль задачи (для определения leaf-задач всех типов).
KNOWN_KEYS = CMD_MODULES + (
    "ansible.builtin.set_fact",
    "set_fact",
    "ansible.builtin.assert",
    "assert",
    "ansible.builtin.slurp",
    "slurp",
    "ansible.builtin.stat",
    "stat",
    "ansible.builtin.file",
    "file",
    "ansible.builtin.copy",
    "copy",
    "ansible.builtin.template",
    "template",
    "ansible.builtin.systemd",
    "systemd",
    "ansible.builtin.lineinfile",
    "lineinfile",
    "ansible.builtin.package",
    "package",
    "ansible.builtin.get_url",
    "get_url",
    "ansible.builtin.meta",
    "meta",
    "ansible.builtin.include_tasks",
    "include_tasks",
    "ansible.builtin.debug",
    "debug",
    "ansible.builtin.fail",
    "fail",
    "ansible.builtin.shell",
    "shell",
)


def _module(task: dict) -> str | None:
    for key in CMD_MODULES:
        if key in task:
            return key
    return None


def _is_task(task: dict) -> bool:
    """Leaf-задача: содержит ключ-модуль (а не только block/rescue/always)."""
    return any(key in task for key in KNOWN_KEYS)


def _collect_text(node) -> str:
    if isinstance(node, str):
        return node
    if isinstance(node, dict):
        return " ".join(_collect_text(v) for v in node.values())
    if isinstance(node, list):
        return " ".join(_collect_text(v) for v in node)
    return ""


def test_readonly_commands_are_check_mode_safe() -> None:
    offenders: list[str] = []
    checked = 0

    for path in ROLE_TASKS:
        data = yaml.safe_load(path.read_text())
        if not isinstance(data, list):
            continue
        #Все leaf-задачи (для поиска читателя register) и подмножество cmd-задач.
        leaf_tasks = [t for t in _iter_tasks(data) if isinstance(t, dict) and _is_task(t)]
        cmd_tasks = [t for t in leaf_tasks if _module(t)]
        for task in cmd_tasks:
            # Только read-only команды (changed_when: false) — state-changing
            # легитимно пропускаются в --check.
            if task.get("changed_when") is not False:
                continue
            register = task.get("register")
            if not register:
                continue
            # Читается ли register ДРУГОЙ задачей (не собственным блоком)?
            others_text = " ".join(
                _collect_text(t) for t in leaf_tasks if t is not task
            )
            if str(register) not in others_text:
                continue
            checked += 1
            guarded = "ansible_check_mode" in str(task.get("when", ""))
            no_check = task.get("check_mode") is False
            if not (guarded or no_check):
                offenders.append(
                    f"{path.relative_to(REPO_ROOT)}: {task.get('name')!r} "
                    f"(register {register} читается другой задачей, нет check_mode:false)"
                )

    assert checked > 0, "Тест ничего не проверил — изменилась структура задач"
    assert not offenders, "--check небезопасные read-only задачи (P1-8): " + "; ".join(
        offenders
    )
