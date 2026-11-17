# Каталог `files/` — входные артефакты пользователя (ТЗ, раздел «Исходные артефакты»).

Реальные артефакты **в репозиторий не попадают** (`.gitignore`) и хранятся вне
репозитория в `~/secrets/ansible-vpn/`, подключаясь симлинками:

| Файл | Содержимое | Откуда |
|---|---|---|
| `awg-backup.tar.gz` | Бэкап `awg0` от установщика bivlked: клиентские ключи, **все параметры обфускации** (Jc, Jmin, Jmax, S1–S4, H1–H4, опц. I1–I5) | `~/secrets/ansible-vpn/awg-backup.tar.gz` |
| `awg1.conf` | Статический конфиг клиента `awg1` с приватным ключом | `~/secrets/ansible-vpn/awg1.conf` |
| `awgram.db` | Опциональный бэкап SQLite-базы бота | `~/secrets/ansible-vpn/awgram.db` |

Создание симлинков (один раз):

```bash
ln -s ~/secrets/ansible-vpn/awg-backup.tar.gz files/awg-backup.tar.gz
ln -s ~/secrets/ansible-vpn/awg1.conf files/awg1.conf
ln -s ~/secrets/ansible-vpn/awgram.db  files/awgram.db
```

Права на каталог `~/secrets/ansible-vpn/`: `0700`, на файлы: `0600`.
Плейбук проверяет наличие артефактов через `assert` и падает с понятным
сообщением, если симлинки не созданы.
