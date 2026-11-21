"""Регрессия DoD A.1: проверка пиров awg0 должна быть содержательной.

Дефект: assert проверял только `amneziawg_show.stdout | length > 0`. Команда
`awg show awg0` на исправном, но пустом интерфейсе печатает строку
"interface: awg0" без пиров, поэтому старый assert ложно проходил.

Тест воспроизводит логику парсинга (наличие строки `peer:`) на трёх образцах
реального формата `aw show`, без запуска Ansible и без прав root.
"""

from __future__ import annotations

import re

EMPTY_INTERFACE = """\
interface: awg0
  public key: <key>
  private key: (hidden)
  listening port: 51820
"""

WITH_PEERS = """\
interface: awg0
  public key: <key>
  private key: (hidden)
  listening port: 51820

peer: <peer-pubkey-1>
  endpoint: 203.0.113.10:51820
  allowed ips: 10.13.1.2/32
  latest handshake: 1 minute ago
  transfer: 1 KiB received, 2 KiB sent

peer: <peer-pubkey-2>
  endpoint: 203.0.113.11:51820
  allowed ips: 10.13.1.3/32
"""

EMPTY_OUTPUT = ""

# Та же проверка, что и в assert роли (roles/amneziawg/tasks/main.yml).
PEER_RE = re.compile(r"^peer:", re.MULTILINE)


def _has_peers(stdout: str) -> bool:
    return PEER_RE.search(stdout) is not None


def test_empty_interface_has_no_peers() -> None:
    """Исправный, но пустой awg0 (только interface:) — пиров нет."""
    assert _has_peers(EMPTY_INTERFACE) is False
    # Подтверждаем суть дефекта: старый критерий (length>0) тут ложно истинен.
    assert len(EMPTY_INTERFACE) > 0


def test_with_peers_detected() -> None:
    """Интерфейс с пирами — строка peer: присутствует."""
    assert _has_peers(WITH_PEERS) is True


def test_empty_output_has_no_peers() -> None:
    """Пустой вывод (интерфейс не поднят) — пиров нет."""
    assert _has_peers(EMPTY_OUTPUT) is False
