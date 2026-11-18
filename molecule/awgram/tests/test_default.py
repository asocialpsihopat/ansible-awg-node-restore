"""Testinfra-проверки роли awgram (DoD A.6, TST-03)."""

import pytest


def test_binary_deployed_executable(host):
    binary = host.file("/usr/local/bin/awgram")
    assert binary.exists
    assert binary.user == "root"
    assert binary.mode == 0o755
    # Фикстура — исполняемый шелл-скрипт (get_url сохранил права).
    assert host.run("/usr/local/bin/awgram").rc == 0


def test_env_file_permissions_0640(host):
    # BOT-02: /etc/awgram.env существует с правами 0640 (root:awgram).
    env = host.file("/etc/awgram.env")
    assert env.exists
    assert env.user == "root"
    assert env.group == "awgram"
    assert env.mode == 0o640


def test_env_file_contains_vault_secrets(host):
    # Тестовые фикстуры из molecule host_vars (не настоящие токены).
    env = host.file("/etc/awgram.env").content_string
    assert "TELEGRAM_BOT_TOKEN=FIXTURE-BOT-TOKEN-PLACEHOLDER" in env
    assert "ADMIN_ID=42" in env


def test_service_unit_after_awg0_not_awg1(host):
    # BOT-03: бот управляет awg0, awg1 не требуется.
    unit = host.file("/etc/systemd/system/awgram.service").content_string
    assert "After=awg-quick@awg0.service" in unit
    assert "awg-quick@awg1" not in unit


def test_service_enabled_and_active(host):
    # Skip this test if awgram service management is disabled (test environment).
    if host.file("/tmp/awgram_skip_service").exists:
        pytest.skip("awgram service management skipped in test environment")
    svc = host.service("awgram")
    assert svc.is_enabled
    assert svc.is_running


def test_db_restored_before_first_start(host):
    # BOT-04: files/awgram.db существовал — скопирован в data_dir до запуска.
    # Не скипается по маркеру: копирование базы выполняется и при
    # awgram_skip_service=true (сервис не стартует, но база — до первого запуска).
    db = host.file("/var/lib/awgram/awgram.db")
    assert db.exists
    assert db.user == "awgram"
    assert db.mode == 0o600


def test_data_dir_owned_by_service_user(host):
    d = host.file("/var/lib/awgram")
    assert d.user == "awgram"
    assert d.group == "awgram"
    assert d.mode == 0o750
