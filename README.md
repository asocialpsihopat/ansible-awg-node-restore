# ansible-awg-node-restore

[![CI](https://github.com/asocialpsihopat/ansible-awg-node-restore/actions/workflows/ci.yml/badge.svg?branch=main&event=push)](https://github.com/asocialpsihopat/ansible-awg-node-restore/actions/workflows/ci.yml)
[![yamllint](https://img.shields.io/badge/yamllint-passing-blue)](https://github.com/adrienverge/yamllint)
[![ansible-lint](https://img.shields.io/badge/ansible--lint-passing-rose?logo=ansible&logoColor=white)](https://github.com/ansible/ansible-lint)
[![pre-commit](https://img.shields.io/badge/pre--commit-enabled-brightgreen?logo=pre-commit&logoColor=white)](https://github.com/pre-commit/pre-commit)
[![gitleaks](https://img.shields.io/badge/gitleaks-passing-blue)](https://github.com/gitleaks/gitleaks)

Полностью автоматизированный, идемпотентный Ansible-проект: развёртывание и
миграция VPN-сервера на **Debian 13 (trixie)**. Один плейбук `site.yml`
поднимает:

- **AmneziaWG-сервер `awg0`** — обфусцированный WireGuard-сервер для клиентов
  (установщик bivlked, восстановление из бэкапа с проверкой применённого
  конфига);
- **клиентский туннель `awg1`** — исходящий канал до зарубежного сервера;
- **Cloudflare WARP** (`warp`) — выход для российского трафика;
- **каскадную маршрутизацию**: РФ-трафик клиентов → WARP, НЕ-РФ → `awg1`,
  немедленный fallback при сбоях и немедленный возврат;
- **локальный DNS-резолвер `dnsmasq`** на адресе `awg0` (без изменения
  клиентских настроек DNS);
- **health-check'и** с автовосстановлением (watchdog'и WARP и `awg1`) и
  наблюдаемостью BGP;
- **маршрутизацию трафика Telegram через `awg1`** (отключаемая опция) —
  доступность Telegram-бота на сервере с ограниченным доступом;
- **дополнительный туннель для медиа-трафика** (отключаемая опция) —
  отдельный выходной адрес для трафика клиентов к медиа-сервисам, с
  автоматическим возвратом в базовый каскад при сбое;
- **Telegram-бот `awgram`** — управление сервером из Telegram.

Источник истины по требованиям — [`TZ-ansible-vpn.md`](TZ-ansible-vpn.md).
Правила разработки, карта секретов и протокол root cause —
[`CONTRIBUTING.md`](CONTRIBUTING.md).

## Структура

| Роль | Требования ТЗ | Назначение |
|---|---|---|
| `amneziawg` | AWG-01..06 | Установка bivlked, восстановление `awg0` из бэкапа, проверка применённого бэкапа (sha256) |
| `awg_client` | CL-01..05, RT-07 | Туннель `awg1` из входного конфига, порядок запуска после `awg1`, fail-closed клиентского трафика |
| `warp` | WR-01..04 | Cloudflare WARP (нативный WG, wgcf 2.2.32), BGP-фид antifilter в отдельной таблице |
| `telegram` | RT-TG-01..04 | Маршрутизация трафика Telegram через `awg1` (up/down подкоманды, drop-in ExecStartPost, timer 4h) |
| `dnsmasq` | DNS-01..05 | Локальный резолвер на адресе `awg0` (drop-in `/etc/dnsmasq.d/awg-dns.conf`), воспроизведение существующего конфига, порядок запуска после `awg0` |
| `media_egress` | — (опция) | Дополнительный туннель для медиа-трафика клиентов: отдельная таблица маршрутов, SNAT, правило политики; при сбое — фолбек в базовый каскад |
| `healthcheck` | HC-*, NF-03/07 | Watchdog'и WARP/`awg1` (+ медиа-туннеля при включённой опции) и наблюдаемость BGP с машиночитаемым статусом (`STATUS=...` в journald) |
| `awgram` | BOT-01..05 | Telegram-бот: upstream `install.sh` v0.13.4 (hardened), восстановление базы |

Порядок ролей в `site.yml` не менять: `amneziawg → telegram → awg_client → warp →
dnsmasq → media_egress → healthcheck → awgram`.
(`telegram` перед `awg_client` — drop-in для `awg-quick@awg1` должен быть создан до первого старта `awg1`;
`media_egress` перед `healthcheck` — watchdog использует параметры политики из `/etc/default/media-egress`.)

## Как развернуть

### 1. Артефакты пользователя

Ключи проектом **не генерируются**. Входные артефакты хранятся вне
репозитория (`~/secrets/ansible-vpn/`, права `0700`/`0600`) и подключаются
симлинками в `files/` — подробности и таблица артефактов:
[`files/README.md`](files/README.md).

```bash
ln -s ~/secrets/ansible-vpn/awg-backup.tar.gz files/awg-backup.tar.gz
ln -s ~/secrets/ansible-vpn/awg1.conf        files/awg1.conf
ln -s ~/secrets/ansible-vpn/awg2.conf        files/awg2.conf   # при media_egress_enabled
ln -s ~/secrets/ansible-vpn/awgram.db        files/awgram.db   # опционально
```

> **Миграция: имена интерфейсов в бэкапе.**
> `awg0.conf` из бэкапа применяется verbatim (AWG-04/05). Если на старом сервере
> NIC назывался иначе (например, `eth0`), а на новом — `ens3` (или иначе),
> правила `PostUp`/`PostDown` с `-o eth0`, `-i eth0` или `dev eth0` станут
> нерабочими (мёртвыми). Роль `amneziawg` после restore **предупреждает** об
> этом (WARNING в логе ansible), но конфиг **не меняет** — это инвариант
> verbatim-применения бэкапа. Влияние на каскад: при совпадении имён «мёртвое»
> правило оживёт и даст fail-open (утечка трафика при падении awg1); при
> несовпадении — fail-closed по случайности. Для гарантии fail-closed
> используется RT-07 (явный DROP в FORWARD, роль `awg_client`). На удалённом
> узле смена имени NIC ломает NAT каскада — см. TZ §7.

### 2. Vault-секреты

Структура `group_vars/all/vault.yml` — в
[`vault.yml.example`](group_vars/all/vault.yml.example): токен бота
(`awgram_telegram_bot_token`) и ID администратора (`awgram_admin_id`).
Входные артефакты (`awg1.conf`, бэкап `awg0`, база бота) в vault не кладутся —
они хранятся вне репозитория и подключаются симлинками (см. выше и
[`files/README.md`](files/README.md)).

**Создайте файл пароля vault (один раз, до создания `vault.yml`):**

```bash
echo 'your-vault-password' > ~/secrets/ansible-vpn/vault-pass
chmod 600 ~/secrets/ansible-vpn/vault-pass
```

Затем создайте зашифрованный `vault.yml`:

```bash
ansible-vault create --vault-password-file ~/secrets/ansible-vpn/vault-pass \
  group_vars/all/vault.yml
```

Восстановление `awg0` не требует эталона обфускации в vault: роль проверяет,
что `restore` применил `server/awg0.conf` из бэкапа без изменений (sha256).

### 3. Регистрация на antifilter.network (для BGP-фида WARP)

**Важно:** по умолчанию `warp_bird_feed_enabled=true`. Для работы BGP-фида
необходимо **вручную** зарегистрировать публичный IP сервера на
[https://antifilter.network/bgp](https://antifilter.network/bgp) (страница
защищена капчей, автоматизировать нельзя).

В форме регистрации заполняются три поля, и все три влияют на результат:

- **IP-адрес** — внешний (публичный) адрес настраиваемого сервера;
- **Номер автономной системы (ASN)** — `64999`;
- **Тип сетей** — из списка анонсов отметьте **только «адреса сетей
  российского сегмента»** (ничего больше).

Выбор типа сетей — часть настройки: если российский сегмент в подписке не
отмечен, сессия поднимется, но префиксов, подходящих под фильтр роли `warp`
(`warp_bird_community`), не будет — `imported` останется нулевым, а таблица 200
пустой.

> ⚠️ Поле IP страница подставляет сама — и подставляет адрес, с которого вы её
> открыли. Если смотрите страницу через собственный VPN, туда попадёт адрес
> выходного узла VPN, а не настраиваемого сервера. Впишите IP сервера вручную и
> перепроверьте перед отправкой.

В кабинете antifilter.network после добавления сервера появятся параметры,
которые нужно прописать в `group_vars/all/vault.yml`:
- `warp_bird_router_id` — **внешний (публичный) IP вашего сервера** (не `ansible_default_ipv4.address`)
- `warp_bird_neighbor_ip` — IP соседа BGP (обычно `45.148.244.55`)
- `warp_bird_password` — пароль BGP-сессии (если выдан, иначе пусто)

Если BGP-фид не нужен, задайте в inventory: `warp_bird_feed_enabled: false`.

### 4. Инвентарь

Скопируйте [`inventory.ini.example`](inventory.ini.example) в
`inventory.local.ini` (игнорируется git; именно этот путь указан в
`ansible.cfg`) и укажите реальный хост, `awg1_internal_ip` — внутренний адрес
удалённого AWG1-сервера (используется health-check'ом `awg1`) — и
`dnsmasq_add_subnet` (например, `46.8.100.195/24`; обязательная переменная,
из endpoint не вычисляется).

Для дополнительного медиа-туннеля (опция `media_egress_enabled`) в инвентаре
задаётся `media_egress_probe_ip` — **внутренний** адрес удалённой стороны
(критерий живости watchdog'а; публичный endpoint не подходит).

### 5. Запуск

```bash
ansible-galaxy collection install -r requirements.yml   # зависимости

ansible-playbook site.yml --vault-password-file ~/secrets/ansible-vpn/vault-pass  # первый прогон
ansible-playbook site.yml --vault-password-file ~/secrets/ansible-vpn/vault-pass  # второй: changed=0 (кроме таймеров)
```

Примечание: `changed=0` относится к **повторному** прогону на уже
сконфигурированном хосте. Первый прогон закономерно даёт `changed>0` (создаёт
интерфейсы, файлы, правила); отдельные задачи (старт таймеров, oneshot-юниты)
рапортуют `changed` и на повторном прогоне — это ожидаемо.

Ключевые настраиваемые переменные (все с комментариями в
`group_vars/all/main.yml`):

- `awg1_internal_ip` — из inventory, см. выше;
- `dnsmasq_add_subnet` — подсеть для `add-subnet` (обязательна, задаётся
  вместе с адресом `awg1`);
- `awg_telegram_route_enabled` — маршрутизация Telegram через `awg1`
  (по умолчанию `true`; на сервере без ограничений отключить в inventory);
- `media_egress_enabled` — маршрутизация медиа-трафика клиентов через
  дополнительный туннель (по умолчанию `false`); требует `files/awg2.conf` и
  `media_egress_probe_ip` в инвентаре.

Версии внешних установщиков пиннятся в `roles/*/defaults` (bivlked v6.3.5,
wgcf 2.2.32, awgram v0.13.4) и проверяются `tests/test_pinning.py`;
`releases/latest` не используется.

### 6. Дополнительный туннель для медиа-трафика (опция)

Опция `media_egress_enabled` (по умолчанию `false`) выделяет трафик клиентов
`awg0` к заданному списку медиа-префиксов в отдельный туннель. Остальной
трафик продолжает идти по базовому каскаду (WARP → `awg1`).

Как это устроено:

- конфиг `files/awg2.conf` трансформируется: удаляются `DNS` и прежние
  `Table`, добавляется `Table = off` (туннель не перехватывает default route
  сервера), добавляются `PostUp`/`PreDown` применения и снятия политики;
- префиксы вендорятся в `roles/media_egress/files/prefixes.txt` — деплой не
  зависит от внешней сети; обновление списка — осознанная правка и повторный
  прогон;
- трафик клиентов направляется правилом `iif awg0` в отдельную таблицу без
  `default`; SNAT подменяет источник на внутренний адрес туннеля (удалённая
  сторона принимает трафик только с адреса, закреплённого за пиром);
- пустая таблица означает автоматический фолбек: адреса, которых в ней нет,
  проходят к следующим правилам базового каскада;
- `check-media.sh` (роль `healthcheck`) каждую минуту проверяет туннель
  ping'ом внутреннего адреса удалённой стороны. При сбое маршруты снимаются
  (немедленный фолбек в базовый каскад), сервис перезапускается с
  экспоненциальной задержкой до 5 минут; попытки не прекращаются, поэтому
  перезагрузка удалённой стороны переживается автоматически. При
  восстановлении маршруты возвращаются автоматически;
- `awg-quick@awg2` включается в автозапуск и упорядочен после серверного
  интерфейса (`Wants`/`After` на `awg-quick@awg0`): правило `iif awg0`
  требует существующего интерфейса.

Что требуется на удалённой стороне (вне этого плейбука): пир с внутренним
адресом из `awg2.conf` в `AllowedIPs`, включённый forwarding и NAT в интернет.
Если трафик в туннеле есть, а ответа нет — проверьте, что живое состояние
интерфейса удалённой стороны совпадает с её конфигом (после правки конфига
без перезапуска сервер может молча дропать пакеты по cryptokey routing).

Диагностика на entry-сервере:

```bash
systemctl status awg-quick@awg2 awg-watchdog-media.timer
journalctl -u awg-watchdog-media -n 20 --no-pager
ip rule show | grep 41; ip route show table 41 | head
ip route get <медиа-IP> from <клиентский-IP> iif awg0
```

## Как запустить тесты

Требуется venv с ansible-core/molecule (`source .venv/bin/activate`);
линтеры — системные.

`pre-commit` запускайте **без активированного venv** (или с системным
`ansible-lint` в PATH): хуки используют системный ansible-lint, а
`ansible-core` из venv может отличаться по версии — смешение даёт
«Ansible CLI and python module versions do not match». Pytest-хук вызывает
`.venv/bin/pytest` явно, поэтому venv для него не нужен.

```bash
molecule test -s awg_client
molecule test -s warp
molecule test -s telegram           # Telegram-маршрутизация (up/down, timer 4h)
molecule test -s routing-telegram-off  # полная очистка при отключении опции
molecule test -s dnsmasq
molecule test -s media_egress        # опция медиа-туннеля: политика, фолбек, watchdog
molecule test -s healthcheck        # WARP/awg1/BGP-наблюдаемость (20 проверок)
molecule test -s awgram
```

```bash
pytest tests/                       # юнит-тесты (пиннинг, проверка restore, секреты, провижининг)
ansible-lint site.yml roles/        # профиль production
yamllint .
ansible-playbook site.yml --syntax-check
pre-commit run --all-files          # все ворота разом
```

Сценарии Molecule проверяют логику правил, а не работу туннелей: интерфейсы
имитируются dummy-устройствами, сетевые проверки — шимами и фикстурами.
Идемпотентность проверяется шагом `idempotence` (второй converge должен дать
`changed=0`).

## Ограничение: Molecule для роли amneziawg

Для роли `amneziawg` Molecule-сценарий **не создан** и полный прогон
невозможен: установка bivlked требует модулей ядра AmneziaWG и перезагрузок,
в контейнере это не воспроизводится. Покрытие роли — линтинг,
`--check`-режим на живом сервере (где применимо) и юнит-тесты критической
логики (`tests/test_restore_verification.py` — проверка того, что `restore`
применил серверный конфиг из бэкапа без изменений). Это задокументированное
ограничение ТЗ (раздел 7),
не пробел в тестах.

## Acceptance-чеклист (ТЗ, раздел 6)

| # | Критерий | Покрытие |
|---|---|---|
| 1 | Чистая установка: `awg show` показывает `awg0` и `awg1`; сервисы активны; выход через `awg1` работает (`curl --interface awg1 https://api.ipify.org` возвращает внешний IP удалённого узла) | вручную на VPS |
| 2 | `restore` применил `server/awg0.conf` без изменений (sha256); клиент подключается | автоматически (`tests/test_restore_verification.py`) + вручную п.1 |
| 3 | Норма маршрутизации: НЕ-РФ → `awg1` (зарубежный IP), РФ → WARP; fail-closed: остановка `awg-quick@awg1` → у клиента нет выхода; подъём `awg1` → выход восстановлен | вручную на VPS (`curl ifconfig.me`, `traceroute`; `systemctl stop/start awg-quick@awg1`) |
| 4 | Сбой WARP → немедленный fallback РФ-трафика на `awg1`; возврат при восстановлении | molecule `healthcheck` (симуляция) + вручную |
| 5 | Сбой AWG1 → watchdog с экспоненциальной задержкой, автоподъём | molecule `healthcheck` + вручную |
| 6 | Перезагрузка entry-сервера: всё восстанавливается без ручного вмешательства; `ss -lunp | grep <awg0 IP>:53` показывает слушающий сокет dnsmasq | вручную (reboot) |
| 7 | Идемпотентность: второй прогон → `changed=0` (кроме таймеров) | molecule (шаг idempotence) + вручную на VPS |
| 8 | Telegram-маршруты через `awg1`, восстановление после рестарта туннеля, полная очистка при отключении | molecule `telegram` + `routing-telegram-off` + вручную |
| 9 | dnsmasq: `dig @<awg0 IP>` отвечает, порт 53 только на `awg0`, запросы уходят через `awg1` — **в том числе после перезагрузки** (порядок запуска dnsmasq после `awg-quick@awg0`) | molecule `dnsmasq` (конфиг/сервис/сокет/после ребута) + вручную (`dig`, `tcpdump -ni awg1 port 53`, `ss -lunp`) |
| 10 | BGP: сессия `Established`, потеря сессии не роняет плейбук, `STATUS=degraded` | molecule `healthcheck` (шимы `birdc`) + вручную (`birdc show protocols`; `imported=0` и пустая `ip route show table 200` → проверить набор сетей в подписке) |

## Как воспроизвести проблемы

1. Логи плейбука: `ansible-playbook site.yml -vvv` (или `-e ansible_verbose=vv`).
2. Логи health-check на сервере: `journalctl -t awg-telegram-route -t warp-watchdog ...`
   — все скрипты пишут машиночитаемые строки `STATUS=ok|skip|fail component=...`.
3. Molecule-контейнер для ручной отладки: `molecule converge -s <роль>`,
   затем `molecule login -s <роль>`.
4. Ошибку в коде — исправлять по протоколу root cause
   ([`CONTRIBUTING.md`](CONTRIBUTING.md)): воспроизвести минимально, прочитать
   логи, исправить причину, добавить регрессионный тест.

## Разработка с помощью LLM

Разработка велась в OpenCode в сессиях, где чередовались режимы Plan и Build
(все модели — бесплатные варианты `:free`, фактическая стоимость ≈ 0):

- nvidia/nemotron-3-ultra-550b-a55b (~51%)
- deepseek-v4.1-flash-free (~13%)
- baidu/ernie-5.5-flash-preview (~10%)
- cohere/north-mini-code (~9%)
- glm-5.3-flash (~8%)
- deepseek-v4-pro-0813 (~4%)
- nvidia/nemotron-3.5-super-vl (~2%)
- deepseek-v4.1-flash (~1%)
- big-pickle (<1%)

Суммарно на разработку ушло ≈ 44 млн токенов (вход + выход); с учётом
кэш-чтений — ≈ 590 млн.

Помимо сессий разработки, часть LLM использовалась в сессиях анализа и
планирования (только Plan/Explore, без правок кода) — суммарно ещё ≈ 2.4 млн
токенов: deepseek-v4.1-flash-free (~50%), baidu/ernie-5.5-flash-preview (~35%),
nvidia/nemotron-3-ultra-550b-a55b (~15%).

Дата актуализации подсчёта: 1 декабря 2026 г.
