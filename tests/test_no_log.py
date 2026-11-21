"""Регрессия NF-02: приватные ключи не должны попадать в лог при -vvv.

Ansible печатает результат `slurp` (base64 содержимого) и значения `set_fact`
на уровне -vvv. Поэтому каждая задача, которая читает файл с приватным
ключом (`awg1.conf`, профиль wgcf) или присваивает факт с приватным ключом,
обязана иметь `no_log: true`.

Тест статический (парсит YAML задач), чтобы ловить регресс ещё до запуска
плейбука. Покрывает реальный дефект, закрытый коммитом 65ece2a лишь частично
(там `no_log` добавлен только на контроллерный slurp исходного awg1.conf).
"""

from __future__ import annotations

from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent

# Файлы задач, в которых обрабатываются секреты awg1/WARP.
TASK_FILES = (
    "roles/awg_client/tasks/main.yml",
    "roles/warp/tasks/main.yml",
)

# Признаки «секретного» slurp: src/register/content указывают на приватный ключ.
SECRET_SLURP_MARKERS = ("awg1.conf", "wgcf_profile", "awg_client_conf_dest")


def _iter_tasks(node) -> list[dict]:
    """Рекурсивно собрать все задачи (dict с name/module) из YAML-структуры.

    Задачи могут быть вложены в `block`/`always`/`rescue`, поэтому обходим
    дерево целиком, а не только верхний уровень.
    """
    tasks: list[dict] = []
    if isinstance(node, dict):
        # Узел-задача: есть ключ `name` и ровно один ключ-модуль кроме мета-полей.
        if "name" in node and any(
            k in node for k in ("ansible.builtin.slurp", "slurp", "ansible.builtin.set_fact", "set_fact")
        ):
            tasks.append(node)
        for value in node.values():
            tasks.extend(_iter_tasks(value))
    elif isinstance(node, list):
        for item in node:
            tasks.extend(_iter_tasks(item))
    return tasks


def _module_body(task: dict) -> tuple[str | None, dict]:
    """Вернуть (имя модуля, тело модуля) для задачи."""
    for key in ("ansible.builtin.slurp", "slurp"):
        if key in task:
            return "slurp", task[key]
    for key in ("ansible.builtin.set_fact", "set_fact"):
        if key in task:
            return "set_fact", task[key]
    return None, {}


def test_secret_slurp_and_set_fact_have_no_log() -> None:
    """Каждый slurp секретного файла и set_fact с приватным ключом — no_log: true."""
    offenders: list[str] = []
    checked = 0

    for rel in TASK_FILES:
        data = yaml.safe_load((REPO_ROOT / rel).read_text())
        for task in _iter_tasks(data):
            module, body = _module_body(task)
            if module == "slurp":
                blob = f"{body} {task.get('register', '')}"
                if any(marker in blob for marker in SECRET_SLURP_MARKERS):
                    checked += 1
                    if task.get("no_log") is not True:
                        offenders.append(f"{rel}: {task.get('name')!r} (slurp без no_log)")
            elif module == "set_fact":
                keys = body if isinstance(body, dict) else {}
                sets_secret = any("private_key" in str(key) for key in keys)
                if sets_secret:
                    checked += 1
                    if task.get("no_log") is not True:
                        offenders.append(f"{rel}: {task.get('name')!r} (set_fact секрета без no_log)")

    assert checked > 0, "Тест ничего не проверил — изменилась структура задач, обновите маркеры"
    assert not offenders, "Секреты в логах (NF-02): " + "; ".join(offenders)
