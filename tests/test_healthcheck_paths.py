"""Раскладка бинарей health-check и контракт systemd-таймеров.

Регрессии, которые защищает этот файл:

* ``healthcheck_birdc_bin`` указывал на ``/usr/bin/birdc``, тогда как пакет
  ``bird2`` в Debian ставит ``birdc`` в ``/usr/sbin`` (``dpkg -S``). Скрипт
  ``check-bgp.sh`` подавлял stderr вызова, поэтому ошибка выглядела как
  ``state=unavailable``: watchdog BGP был degraded с момента установки, а
  юнит — failed каждые 5 минут.
* Сервис Telegram-маршрутов держал ``RemainAfterExit=yes`` при таймере с
  ``OnUnitActiveSec=4h``. Юнит не деактивировался, systemd не мог взвести
  таймер заново (``NextElapseUSecMonotonic=infinity``), CIDR Telegram не
  обновлялись (RT-TG-03).
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
ROLES = REPO_ROOT / "roles"


def _defaults(role: str) -> dict:
    return yaml.safe_load((ROLES / role / "defaults" / "main.yml").read_text())


def test_healthcheck_binaries_match_debian_package_layout() -> None:
    """Пути бинарей должны совпадать с раскладкой пакетов Debian 13."""
    d = _defaults("healthcheck")
    # bird2: `dpkg -S /usr/sbin/birdc` -> `bird2: /usr/sbin/birdc`.
    assert d["healthcheck_birdc_bin"] == "/usr/sbin/birdc"
    # Роль warp держит тот же путь в своей переменной (проверка Established).
    assert _defaults("warp")["warp_birdc_bin"] == "/usr/sbin/birdc"
    # amneziawg (установщик bivlked).
    assert d["healthcheck_awg_bin"] == "/usr/bin/awg"
    # iputils-ping и systemd.
    assert d["healthcheck_ping_bin"] == "/bin/ping"
    assert d["healthcheck_systemctl_bin"] == "/usr/bin/systemctl"


def test_onunitactive_service_must_not_remain_after_exit() -> None:
    """OnUnitActiveSec взводится только на новую активацию юнита."""
    offenders = []
    for timer in sorted(ROLES.glob("*/templates/*.timer.j2")):
        if "OnUnitActiveSec" not in timer.read_text(encoding="utf-8"):
            continue
        service = timer.with_name(timer.name.replace(".timer.j2", ".service.j2"))
        if not service.exists():
            continue
        if re.search(
            r"^RemainAfterExit\s*=\s*yes\s*$",
            service.read_text(encoding="utf-8"),
            re.MULTILINE,
        ):
            offenders.append(str(service.relative_to(REPO_ROOT)))
    assert not offenders, (
        "Таймер с OnUnitActiveSec не взведётся повторно, пока юнит остаётся "
        f"active (RemainAfterExit=yes): {offenders}"
    )


def test_production_scripts_do_not_use_molecule_shims() -> None:
    """Пути /usr/local/testbin допустимы только в Molecule-фикстурах."""
    offenders = [
        str(path.relative_to(REPO_ROOT))
        for path in sorted(ROLES.glob("*/templates/*.sh.j2"))
        if "/usr/local/testbin" in path.read_text(encoding="utf-8")
    ]
    assert not offenders, (
        f"Тестовые shim-пути протекли в production-скрипты: {offenders}"
    )


def test_check_bgp_reports_missing_birdc_loudly() -> None:
    """Отсутствие birdc — дефект деплоя, а не «сессия недоступна»."""
    script = (
        ROLES / "healthcheck" / "templates" / "check-bgp.sh.j2"
    ).read_text(encoding="utf-8")
    assert '! -x "$BIRDC_BIN"' in script
    assert "birdc-not-found" in script
