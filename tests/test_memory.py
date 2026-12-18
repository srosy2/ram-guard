from ram_guard import memory
from ram_guard.config import Settings

GB = 1024 ** 3


def snap(ram=50.0, swap=0.0, swap_total=2 * GB, psi=0.0):
    return memory.Snapshot(
        ram_percent=ram,
        ram_used=int(16 * GB * ram / 100),
        ram_total=16 * GB,
        swap_percent=swap,
        swap_used=int(swap_total * swap / 100),
        swap_total=swap_total,
        psi_some_avg10=psi,
    )


def test_no_reasons_when_memory_is_fine():
    assert memory.alert_reasons(snap(), Settings()) == []


def test_ram_threshold_is_respected():
    assert memory.alert_reasons(snap(ram=85), Settings(ram_threshold=90)) == []
    assert memory.alert_reasons(snap(ram=85), Settings(ram_threshold=80)) == ["RAM is 85% full"]


def test_swap_reason_and_switch():
    assert memory.alert_reasons(snap(ram=85, swap=100), Settings()) == ["Swap is 100% full"]
    assert memory.alert_reasons(snap(ram=85, swap=100), Settings(swap_enabled=False)) == []
    assert memory.alert_reasons(snap(ram=85, swap=100, swap_total=0), Settings()) == []


def test_full_swap_alone_is_not_a_warning():
    assert memory.alert_reasons(snap(ram=50, swap=100, psi=0.0), Settings()) == []


def test_full_swap_warns_when_system_is_stalled():
    reasons = memory.alert_reasons(snap(ram=50, swap=100, psi=5), Settings())
    assert reasons == ["Swap is 100% full"]


def test_hysteresis_keeps_warning_near_the_limit():
    settings = Settings()
    assert memory.alert_reasons(snap(ram=91), settings) == ["RAM is 91% full"]
    assert memory.alert_reasons(snap(ram=88), settings) == []
    assert memory.alert_reasons(snap(ram=88), settings, alerting=True) == ["RAM is 88% full"]
    assert memory.alert_reasons(snap(ram=84), settings, alerting=True) == []


def test_hysteresis_on_swap_gate():
    # RAM hovering around the 80% gate with full swap must not flap.
    assert memory.alert_reasons(snap(ram=79, swap=100), Settings()) == []
    assert memory.alert_reasons(snap(ram=79, swap=100), Settings(), alerting=True) == ["Swap is 100% full"]
    assert memory.alert_reasons(snap(ram=74, swap=100), Settings(), alerting=True) == []


def test_hysteresis_on_psi():
    assert memory.alert_reasons(snap(psi=10), Settings(), alerting=True) == ["System is stalled on memory 10% of the time"]
    assert memory.alert_reasons(snap(psi=7), Settings(), alerting=True) == []


def test_swap_gate_follows_lower_ram_threshold():
    assert memory.alert_reasons(snap(ram=77, swap=100), Settings()) == []
    assert "Swap is 100% full" in memory.alert_reasons(snap(ram=77, swap=100), Settings(ram_threshold=75))


def test_psi_reason_and_missing_psi():
    assert memory.alert_reasons(snap(psi=40), Settings()) == ["System is stalled on memory 40% of the time"]
    assert memory.alert_reasons(snap(psi=40), Settings(psi_enabled=False)) == []
    assert memory.alert_reasons(snap(psi=None), Settings()) == []


def test_several_reasons_at_once():
    reasons = memory.alert_reasons(snap(ram=95, swap=95, psi=50), Settings())
    assert len(reasons) == 3


def test_read_psi(tmp_path):
    path = tmp_path / "memory"
    path.write_text(
        "some avg10=12.34 avg60=5.00 avg300=1.00 total=123\n"
        "full avg10=3.00 avg60=1.00 avg300=0.50 total=45\n",
        encoding="ascii",
    )
    assert memory.read_psi(str(path)) == 12.34


def test_read_psi_missing_or_broken(tmp_path):
    assert memory.read_psi(str(tmp_path / "nope")) is None
    broken = tmp_path / "broken"
    broken.write_text("some avg10=abc\n", encoding="ascii")
    assert memory.read_psi(str(broken)) is None


def test_format_bytes():
    assert memory.format_bytes(512 * 1024 ** 2) == "512 MB"
    assert memory.format_bytes(int(1.5 * GB)) == "1.5 GB"


def test_summary_mentions_swap_only_when_present():
    assert "swap" in memory.summary(snap(swap=10))
    assert "swap" not in memory.summary(snap(swap_total=0))
