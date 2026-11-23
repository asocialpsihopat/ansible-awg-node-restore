"""Testinfra-проверки роли awgram (DoD A.6, TST-03).

Роль — первичная установка upstream install.sh (v0.13.4, hardened).
В Molecule установка предзасеяна (setup.conf + фикстуры), поэтому
проверяются: no-op при повторном прогоне, права секретов upstream,
восстановление базы и отсутствие самодельного /etc/awgram.env.
"""

import pytest


def test_binary_deployed_executable(host):
    binary = host.file("/usr/local/bin/awgram")
    assert binary.exists
    assert binary.user == "root"
    assert binary.mode == 0o755
    # Фикстура — исполняемый шелл-скрипт.
    assert host.run("/usr/local/bin/awgram").rc == 0


def test_upstream_setup_conf_present(host):
    # Маркер установки upstream: повторный converge не вызывает install.sh.
    conf = host.file("/etc/awgram/setup.conf")
    assert conf.exists
    content = conf.content_string
    assert "MODE=hardened" in content
    assert "VERSION=v0.13.4" in content


def test_env_file_permissions_0600(host):
    # BOT-02: токен в /etc/awgram/env, 0600, только root.
    env = host.file("/etc/awgram/env")
    assert env.exists
    assert env.user == "root"
    assert env.mode == 0o600
    assert "AWGRAM_TOKEN=" in env.content_string


def test_config_file_permissions_0640(host):
    # upstream: config.toml 0640 root:awgram (читает сервисный пользователь).
    conf = host.file("/etc/awgram/config.toml")
    assert conf.exists
    assert conf.user == "root"
    assert conf.group == "awgram"
    assert conf.mode == 0o640


def test_no_legacy_env_file(host):
    # Самодельный /etc/awgram.env удалён: источник истины — /etc/awgram/env.
    assert not host.file("/etc/awgram.env").exists


def test_service_unit_from_upstream(host):
    unit = host.file("/etc/systemd/system/awgram.service")
    # В Molecule установщик не запускался (setup.conf предзасеян), поэтому
    # unit может отсутствовать — это ожидаемо. Если он есть, проверяем
    # контракт BOT-03: без зависимости от awg1.
    if unit.exists:
        content = unit.content_string
        assert "awg-quick@awg1" not in content
        assert "User=awgram" in content


def test_service_enabled_and_active(host):
    if host.file("/tmp/awgram_skip_service").exists:
        pytest.skip("awgram service management skipped in test environment")
    svc = host.service("awgram")
    assert svc.is_enabled
    assert svc.is_running


def test_db_restored_before_first_start(host):
    # BOT-04: files/awgram.db существовал — скопирован в data_dir.
    db = host.file("/var/lib/awgram/awgram.db")
    assert db.exists
    assert db.user == "awgram"
    assert db.mode == 0o600


def test_data_dir_owned_by_service_user(host):
    d = host.file("/var/lib/awgram")
    assert d.user == "awgram"
    assert d.group == "awgram"
    assert d.mode == 0o750


def test_manage_script_reachable_by_service_user(host):
    # Регрессия: ACL на manage-скрипт (rx) и его родительские каталоги
    # /root, /root/awg (x — проход) должны быть выставлены ДО install.sh,
    # иначе сервис (User=awgram) падает «manage_script не найден».
    script = host.file("/root/awg/manage_amneziawg.sh")
    assert script.exists
    # NB: после ACL stat().st_mode в group-битах отражает ACL-mask, поэтому
    # режим файла здесь не проверяем на конкретное значение (был бы 0750).
    # awgram читает скрипт сквозь /root (0700 root) — значит ACL применён.
    assert host.run("runuser -u awgram -- test -r /root/awg/manage_amneziawg.sh").rc == 0
