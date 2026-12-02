# Каталог `files/` — входные артефакты пользователя (ТЗ, раздел «Исходные артефакты»).

Реальные артефакты **в репозиторий не попадают** (`.gitignore`) и хранятся вне
репозитория в `~/secrets/ansible-vpn/`, подключаясь симлинками:

| Файл | Содержимое | Откуда |
|---|---|---|
| `awg-backup.tar.gz` | Бэкап `awg0` от установщика bivlked: клиентские ключи, **все параметры обфускации** (Jc, Jmin, Jmax, S1–S4, H1–H4, опц. I1–I5) | `~/secrets/ansible-vpn/awg-backup.tar.gz` |
| `awg1.conf` | **Сырой конфиг клиента `awg1` с приватным ключом** (из секретов). **При деплое трансформируется**: удаляется DNS, добавляется `Table = off`, добавляются PostUp/PreDown с base cascade (rule 100, table 100) + MASQUERADE + FORWARD для подсети клиентов. ВСЕ параметры обфускации (Jc..I5, HeaderProtectionKey, ContentPaddingAddition, RandomTrailers и любые будущие) сохраняются verbatim. | `~/secrets/ansible-vpn/awg1.conf` |
| `awg2.conf` | **Сырой конфиг клиента дополнительного туннеля** (опция `media_egress_enabled`), с приватным ключом и PSK. **При деплое трансформируется**: удаляются DNS и прежние `Table`, добавляется `Table = off`, добавляются PostUp/PreDown применения/снятия политики; параметры обфускации — verbatim. | `~/secrets/ansible-vpn/awg2.conf` |
| `awgram.db` | Опциональный бэкап SQLite-базы бота | `~/secrets/ansible-vpn/awgram.db` |

## Как подготовить артефакты (миграция со старого сервера)

1. На старом сервере снять бэкап штатной утилитой установщика bivlked
   (`manage_amneziawg.sh` → backup) и убедиться, что архив не пуст.
2. На **удалённом AWG1-сервере** получить сырой клиентский конфиг для нового entry-сервера:
   `manage_amneziawg.sh add-client <имя_клиента>` — это создаст конфиг с PrivateKey,
   Endpoint (host:port), DNS, БЕЗ `Table = off` и БЕЗ PostUp/PreDown.
   Этот сырой конфиг и нужен как `awg1.conf`.
3. Скопировать на контроллер:

   ```bash
   mkdir -p ~/secrets/ansible-vpn
   chmod 700 ~/secrets/ansible-vpn
   scp root@OLD_SERVER:/root/awg/backups/<backup>.tar.gz \
       ~/secrets/ansible-vpn/awg-backup.tar.gz
   scp root@REMOTE_AWG1_SERVER:/etc/amnezia/amneziawg/clients/<client>.conf \
       ~/secrets/ansible-vpn/awg1.conf
   chmod 600 ~/secrets/ansible-vpn/awg-backup.tar.gz \
             ~/secrets/ansible-vpn/awg1.conf
   ```

   > **Важно**: `awg1.conf` берётся с **удалённого AWG1-сервера** (сырой клиентский
   > конфиг), а НЕ с развёрнутого entry-сервера (там конфиг уже адаптирован:
   > удалён DNS, добавлен `Table = off`, PostUp/PreDown).

3. Создать симлинки (один раз):

   ```bash
   ln -s ~/secrets/ansible-vpn/awg-backup.tar.gz files/awg-backup.tar.gz
   ln -s ~/secrets/ansible-vpn/awg1.conf        files/awg1.conf
   ln -s ~/secrets/ansible-vpn/awg2.conf        files/awg2.conf   # при media_egress_enabled
   ln -s ~/secrets/ansible-vpn/awgram.db        files/awgram.db
   ```

Права на каталог `~/secrets/ansible-vpn/`: `0700`, на файлы: `0600`.
Плейбук проверяет наличие артефактов через `assert` и падает с понятным
сообщением, если симлинки не созданы.

`ansible-vault` для этих файлов **не требуется**: они не попадают в git.
Vault используется только для значений, которые нужны как переменные
(токен бота, admin ID) — см. `group_vars/all/vault.yml.example`.
