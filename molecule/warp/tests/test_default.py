"""Testinfra-проверки роли warp (WR-01/WR-02).

Внешний API Cloudflare и реальный WireGuard в контейнере не участвуют:
профиль wgcf предзасеян, сервисы замоканы. Проверяются: содержимое
warp.conf (MTU/IPv4-only/без DNS/NAT/RF-rule), синтаксис bird.conf реальным
`bird -p`, kernel table 200, onlink=false, community-фильтр и sysctl каскада.
"""

import re


def test_warp_conf_deployed_600(host):
    conf = host.file("/etc/amnezia/amneziawg/warp.conf")
    assert conf.exists
    assert conf.user == "root"
    assert conf.group == "root"
    assert conf.mode == 0o600


def test_warp_conf_wr01_parameters(host):
    content = host.file("/etc/amnezia/amneziawg/warp.conf").content_string
    # MTU и Table = off — против «тихого» default через WARP.
    assert "MTU = 1280" in content
    assert "Table = off" in content
    # Только IPv4 из профиля: IPv6 и DNS не переносятся (гайд WARP-RU).
    assert re.search(r"^Address = 172\.16\.0\.2/32$", content, re.M)
    assert "DNS =" not in content
    assert "::/0" not in content
    assert "AllowedIPs = 0.0.0.0/0" in content
    assert "Endpoint = engage.cloudflareclient.com:2408" in content


def test_warp_conf_nat_and_forward(host):
    content = host.file("/etc/amnezia/amneziawg/warp.conf").content_string
    # NAT только для клиентской подсети (не для трафика хоста).
    assert (
        "iptables -t nat -A POSTROUTING -s 10.13.1.0/24 -o %i -j MASQUERADE"
        in content
    )
    assert "FORWARD -i awg0 -o %i -j ACCEPT" in content
    assert "RELATED,ESTABLISHED" in content
    # -C перед -A: повторное поднятие интерфейса не плодит дубликаты.
    assert "iptables -t nat -C POSTROUTING" in content


def test_warp_conf_rf_rule(host):
    content = host.file("/etc/amnezia/amneziawg/warp.conf").content_string
    # RF-rule: ip rule add iif awg0 lookup 200 priority 50
    assert "ip rule add iif awg0 lookup 200 priority 50" in content
    assert "ip rule del iif awg0 lookup 200" in content


def test_bird_conf_rendered(host):
    conf = host.file("/etc/bird/bird.conf")
    assert conf.exists
    content = conf.content_string
    assert "router id 203.0.113.10;" in content
    assert "local as 64999;" in content
    assert "neighbor 203.0.113.129 as 65444;" in content
    assert "hold time 240;" in content
    assert "multhop" not in content  # опечатка-ловушка
    assert "multihop;" in content
    assert "import limit 50000 action block;" in content


def test_bird_conf_writes_to_kernel_table(host):
    content = host.file("/etc/bird/bird.conf").content_string
    # P0-регрессия: kernel table 200 (routing_rf_table), не 10003.
    assert "kernel table 200;" in content
    assert 'ifname = "warp";' in content
    # Отличие от гайда: маршруты не помечаются RTNH_F_ONLINK.
    assert "onlink = false;" in content


def test_bird_conf_ru_filter(host):
    content = host.file("/etc/bird/bird.conf").content_string
    assert "define COUNTRY_RU = (65445, 643);" in content
    assert "if net = 0.0.0.0/0 then reject;" in content
    assert "if 203.0.113.129 ~ net then reject;" in content
    # Принимать весь интернет по community нельзя.
    assert "then accept;" in content


def test_bird_conf_syntax_valid(host):
    # Реальный парсер BIRD: конфиг обязан быть валидным до запуска демона.
    result = host.run("bird -p -c /etc/bird/bird.conf")
    assert result.rc == 0, result.stderr


def test_bird_conf_mode_with_password(host):
    # Пароль BGP-сессии не должен быть world-readable.
    conf = host.file("/etc/bird/bird.conf")
    assert conf.mode == 0o640
    assert conf.group == "bird"


def test_services_enabled_and_active(host):
    for svc_name in ("awg-quick@warp", "bird"):
        svc = host.service(svc_name)
        assert svc.is_enabled, f"{svc_name} не включён"
        assert svc.is_running, f"{svc_name} не активен"


def test_sysctl_cascade(host):
    assert host.sysctl("net.ipv4.ip_forward") == 1
    assert host.sysctl("net.ipv4.conf.all.rp_filter") == 2
    assert host.sysctl("net.ipv4.conf.default.rp_filter") == 2


def test_old_register_script_removed(host):
    # Самодельная регистрация заменена wgcf (WR-01); старый скрипт не остаётся.
    assert not host.file("/usr/local/sbin/warp-register.sh").exists
