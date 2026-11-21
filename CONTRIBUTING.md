# CONTRIBUTING

Правила разработки проекта `deploy-vpn`. Источник требований — `TZ-ansible-vpn.md`;
рабочая выжимка для агентов — `AGENTS.md`.

## Протокол root cause (обязательный)

При любой ошибке теста, плейбука или линтера:

1. **Воспроизвести минимально** (самый маленький случай, повторяющий ошибку).
2. **Прочитать реальные логи**: `ansible-playbook -vvv`, journald, `molecule` logs,
   вывод контейнера. Не «угадывать по имени ошибки».
3. **Сформулировать причину в терминах системы** (что именно и почему сломалось).
4. **Исправить причину.**
5. **Добавить регрессионный тест**, который падал бы до фикса.

Запрещено «затыкать» ошибки: `ignore_errors: true`, `failed_when: false`,
слепые ретраи, отключение линтеров. Исключение — только задокументированный
комментарий прямо в задаче/конфиге с обоснованием (пример: локальный хук
gitleaks в `.pre-commit-config.yaml` — обоснование в комментарии).

## Карта секретов (обновлять при каждом новом чувствительном пути!)

| Путь (в репо) | Что содержит | Где хранится реально | Защита |
|---|---|---|---|
| `group_vars/all/vault.yml` | Токен бота, admin ID | вне репо, `~/secrets/ansible-vpn/` → симлинк | ansible-vault, `.gitignore` |
| `files/awg-backup.tar.gz` | Бэкап awg0: клиентские ключи, параметры обфускации | `~/secrets/ansible-vpn/awg-backup.tar.gz` → симлинк | `.gitignore`, права `0600` |
| `files/awg1.conf` | Приватный ключ awg1 | `~/secrets/ansible-vpn/awg1.conf` → симлинк | `.gitignore`, права `0600` |
| `files/awgram.db` | База бота | `~/secrets/ansible-vpn/awgram.db` → симлинк | `.gitignore` |
| `vault-pass*` | Пароль ansible-vault | вне репо, вне симлинков | `.gitignore` |
| `inventory.local.ini` | Реальный адрес/пользователь VPS, `awg1_internal_ip`, `dnsmasq_add_subnet` | локально | `.gitignore` |
| `dnsmasq/dnsmasq.conf` (в secrets) | Эталон конфигурации резолвера старого VPS | `~/secrets/ansible-vpn/dnsmasq/dnsmasq.conf` | вне репо; роль шаблонизирует 6 директив, файл не копируется |
| `.venv/` | Окружение (не секрет, но мусор) | локально | `.gitignore` |

**Политика: почему артефакты не в vault.** В vault попадают только значения,
которые нужны как переменные плейбука (токен бота, admin ID). Крупные входные
артефакты — бэкап `awg0` и конфиг `awg1` — хранятся вне репозитория с правами
`0600` и подключаются симлинками. Причины: `ansible-vault` не убирает плейнтекст
с диска (для `restore` всё равно нужен расшифрованный архив), шифрование tar
раздувает репозиторий и даёт бинарные диффы, а от случайного коммита артефакты
защищены `.gitignore`, `git check-ignore` в `tests/test_secrets.py` и
pre-commit. Политика основана на эргономике и воспроизводимости, а не на оценке
чувствительности: бэкап `awg0` содержит больше ключей, чем `awg1.conf`.

**Правило:** при добавлении нового чувствительного пути — обновить `.gitignore`
И эту таблицу **в том же коммите**, затем `pytest tests/test_secrets.py`.

## Ворота качества (каждый коммит)

```bash
pre-commit run --all-files     # yamllint, ansible-lint, gitleaks, detect-secrets, pytest-секреты
molecule test -s <роль>        # затронутые роли
pytest tests/                  # юнит-тесты (пиннинг, проверка restore, секреты, провижининг)
ansible-playbook site.yml --syntax-check
```

`pre-commit` запускается с системным `ansible-lint` (не из активированного
venv): иначе версии ansible-core CLI и python-модуля расходятся и хук падает
без нарушений. Pytest-хук использует `.venv/bin/pytest` явно.

Версии внешних установщиков/бинарников (bivlked, wgcf, awgram) пиннятся в
`roles/*/defaults` вместе с sha256. Обновление — отдельный коммит с новой
версией и повторным acceptance; `releases/latest` запрещён (регрессия —
`tests/test_pinning.py`).

## История git и публикация

- Репозиторий планируется в **публичный** GitHub. Секрет в истории = скомпрометированный
  секрет; единственное честное лечение — **ротация ключа**, затем `git filter-repo`.
- При утечке: 1) ротация скомпрометированного материала; 2) `git filter-repo` (переписать
  историю); 3) force-push + уведомление клонов. Не «удалить файл новым коммитом».
- На GitHub после публикации включить: Settings → Secret scanning + Push protection.
- CI (`.github/workflows/ci.yml`) дремлет до публикации; Forgejo Actions читает тот же
  файл. На собственном runner'е Forgejo molecule-джоб по умолчанию выключать
  (`CI_SKIP_MOLECULE=true`), оставляя lint+secrets.

## Инструменты

- Системные (официальный репо Debian 13): `ansible-core` 2.19, `ansible-lint`, `yamllint`,
  `pre-commit`, `gitleaks`, `docker`.
- В проектном `.venv` (PyPI): `molecule`, `molecule-plugins[docker]`, `pytest-testinfra`
  — см. `requirements-dev.txt`.
- gitleaks из Debian (8.16) старше апстрима; периодически проверять
  `apt policy gitleaks` — для нашей задачи (ключи/токены в коммитах) достаточно.

## Коммиты

Осмысленные, по одному этапу работы (план в сессии разработки). Формат —
повелительное наклонение в тему коммита, например: `routing: идемпотентный
awg-routing.sh с защитой от петли`. Без `--no-verify` (ворота не обходить).
