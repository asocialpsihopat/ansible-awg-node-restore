#!/usr/bin/env bash
# awg-provision.sh — установка AmneziaWG-сервера установщиком bivlked
# с оркестрацией перезагрузок из Ansible (ТЗ AWG-02, AWG-03).
#
# Почему перезагрузкой управляет Ansible, а не установщик:
# при `--yes` установщик сам вызывает `reboot` и завершается с кодом 1
# (request_reboot: update_state 2|3 → reboot → exit 1). В этот момент
# SSH-сессия плейбука обрывается посреди задачи, и Ansible не может ни
# дождаться загрузки штатным ansible.builtin.reboot, ни отличить ребут от
# ошибки. Поэтому скрипт запускает установщик с PATH-шимом `reboot`, который
# перезагрузку НЕ выполняет: установщик штатно фиксирует её требование в
# setup_state (2 — после шага 1, 3 — после шага 2) и выходит. Ansible
# перезагружает хост модулем reboot и вызывает скрипт снова; установщик
# продолжает с сохранённого шага (его собственный resume-механизм).
#
# Контракт (используется ролью amneziawg):
#   0  (RC_OK)      установка завершена: awg0.conf есть, сервис активен;
#   10 (RC_REBOOT)  требуется перезагрузка, счётчик перезагрузок увеличен;
#   1  (RC_FAIL)    ошибка: установщик упал без признака перезагрузки либо
#                   превышен лимит перезагрузок (AWG-03).
#
# Скрипт намеренно не «глотает» коды установщика: результат определяется по
# фактическому состоянию (setup_state + конфиг + сервис), а не по stdout.
set -euo pipefail

ENV_PATH="${ENV_PATH:-/etc/default/awg-provision}"
# shellcheck source=/dev/null
if [ -r "$ENV_PATH" ]; then
    . "$ENV_PATH"
fi

INSTALLER_PATH="${INSTALLER_PATH:-/root/awg/install_amneziawg.sh}"
CONFIG_PATH="${CONFIG_PATH:-/etc/amnezia/amneziawg/awg0.conf}"
SERVICE="${SERVICE:-awg-quick@awg0}"
SETUP_STATE="${SETUP_STATE:-/root/awg/setup_state}"
STATE_DIR="${STATE_DIR:-/root/awg}"
MAX_REBOOTS="${MAX_REBOOTS:-2}"
REBOOT_SHIM_DIR="${REBOOT_SHIM_DIR:-/usr/local/lib/awg-provision/no-reboot}"
LOG_FILE="${LOG_FILE:-/var/log/awg-provision.log}"
INSTALL_FLAGS="${INSTALL_FLAGS:---yes --mobile}"

readonly RC_OK=0
readonly RC_FAIL=1
readonly RC_REBOOT=10

log() {
    local status="$1"
    shift
    local msg="STATUS=${status} component=amneziawg $*"
    printf '%s\n' "$msg"
    if mkdir -p "$(dirname "$LOG_FILE")" 2>/dev/null; then
        printf '%s %s\n' "$(date '+%Y-%m-%dT%H:%M:%S%z')" "$msg" \
            >>"$LOG_FILE" 2>/dev/null || true
    fi
}

die() {
    log fail detail="$1"
    exit "$RC_FAIL"
}

# Содержимое setup_state (пусто — файла нет или он пуст).
setup_state() {
    if [ -r "$SETUP_STATE" ]; then
        head -n 1 "$SETUP_STATE" 2>/dev/null | tr -d '[:space:]' || true
    fi
}

# Установка считается завершённой только по фактам: конфиг + активный сервис.
installed() {
    [ -f "$CONFIG_PATH" ] && systemctl is-active --quiet "$SERVICE" 2>/dev/null
}

reboot_count() {
    if [ -r "$STATE_DIR/provision-reboots" ]; then
        cat "$STATE_DIR/provision-reboots" 2>/dev/null || echo 0
    else
        echo 0
    fi
}

main() {
    # Тестовый хук: molecule/pytest запускают скрипт без root (см. tests/).
    if [ "${AWG_PROVISION_ALLOW_NONROOT:-0}" != "1" ] && [ "$(id -u)" -ne 0 ]; then
        die "root-required"
    fi

    local state
    state="$(setup_state)"

    if installed && [ -z "$state" ]; then
        log ok detail=already-installed service="$SERVICE"
        exit "$RC_OK"
    fi

    [ -x "$INSTALLER_PATH" ] || die "installer-not-found path=${INSTALLER_PATH}"
    [ -d "$REBOOT_SHIM_DIR" ] || die "reboot-shim-missing path=${REBOOT_SHIM_DIR}"

    log ok detail=installer-start state="${state:-none}"
    # Обоснование `|| true`: код установщика не информативен (1 = «перезагрузитесь»
    # и 1 = «ошибка»). Итог определяется ниже по setup_state/конфигу/сервису —
    # это и есть root cause-разбор, а не подавление ошибки.
    # shellcheck disable=SC2086
    PATH="${REBOOT_SHIM_DIR}:${PATH}" bash "$INSTALLER_PATH" $INSTALL_FLAGS \
        >>"$LOG_FILE" 2>&1 || true

    state="$(setup_state)"

    if installed && [ -z "$state" ]; then
        rm -f "$STATE_DIR/provision-reboots"
        log ok detail=installed service="$SERVICE" log="$LOG_FILE"
        exit "$RC_OK"
    fi

    # Установщик просит перезагрузку: setup_state = 2 (после шага 1) или 3.
    if [ "$state" = "2" ] || [ "$state" = "3" ]; then
        local reboots
        reboots=$(( $(reboot_count) + 1 ))
        if [ "$reboots" -gt "$MAX_REBOOTS" ]; then
            log fail detail=too-many-reboots state="$state" \
                reboots="$reboots" max="$MAX_REBOOTS"
            exit "$RC_FAIL"
        fi
        printf '%s\n' "$reboots" >"$STATE_DIR/provision-reboots"
        log ok detail=reboot-required state="$state" \
            reboots="$reboots" max="$MAX_REBOOTS"
        exit "$RC_REBOOT"
    fi

    log fail detail=installer-failed state="${state:-none}" log="$LOG_FILE"
    exit "$RC_FAIL"
}

main "$@"
