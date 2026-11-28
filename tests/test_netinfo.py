from azaan import netinfo


def fake_net(monkeypatch, ifaces, default):
    monkeypatch.setattr(netinfo, "interfaces", lambda: list(ifaces))
    monkeypatch.setattr(netinfo, "interface_address", lambda name: ifaces[name])
    monkeypatch.setattr(netinfo, "default_route_address", lambda: default)


def test_addresses_main_first_without_loopback_and_virtual(monkeypatch):
    fake_net(monkeypatch, {"lo": "127.0.0.1", "eth0": "192.168.1.20", "wlan0": "192.168.1.30",
                           "docker0": "172.17.0.1", "tailscale0": "100.101.102.103", "wlan1": None}, "192.168.1.30")
    rows = netinfo.local_addresses()
    assert [r["address"] for r in rows] == ["192.168.1.30", "192.168.1.20", "100.101.102.103"]
    assert rows[0] == {"interface": "wlan0", "address": "192.168.1.30", "kind": "lan"}
    assert rows[2]["kind"] == "vpn"


def test_default_route_address_alone_and_offline(monkeypatch):
    fake_net(monkeypatch, {"lo": "127.0.0.1"}, "10.0.0.5")  # interfaces not readable: the route still tells
    assert netinfo.local_addresses() == [{"interface": "", "address": "10.0.0.5", "kind": "lan"}]
    fake_net(monkeypatch, {"lo": "127.0.0.1"}, None)  # no network at all
    assert netinfo.local_addresses() == []


def test_kinds():
    assert netinfo.kind("192.168.0.2") == netinfo.kind("10.1.2.3") == netinfo.kind("172.20.0.1") == "lan"
    assert netinfo.kind("100.64.0.1") == "vpn" and netinfo.kind("169.254.3.4") == "link-local"
    assert netinfo.kind("8.8.8.8") == "public" and netinfo.kind("127.0.0.1") == "loopback"


def test_real_machine_does_not_crash():
    for r in netinfo.local_addresses():
        assert r["kind"] != "loopback"
