from ram_guard import swap
from ram_guard.apps import vm_swap

GB = 1024 ** 3
MB = 1024 ** 2


def test_plan_needs_free_ram_for_swap_plus_margin():
    assert swap.plan(swap_used=2 * GB, available=3 * GB).possible
    tight = swap.plan(swap_used=2 * GB, available=2 * GB)
    assert not tight.possible
    assert tight.shortfall == swap.MARGIN


def test_plan_without_used_swap_is_not_possible():
    assert not swap.plan(swap_used=0, available=10 * GB).possible


def test_devices_and_script(tmp_path):
    swaps = tmp_path / "swaps"
    swaps.write_text(
        "Filename\t\t\t\tType\t\tSize\t\tUsed\t\tPriority\n"
        "/swapfile                               file\t\t2097148\t\t2090252\t\t-2\n"
        "/dev/zram0                              partition\t4000000\t\t100\t\t100\n"
        "/mnt/my\\040swap                         file\t\t1000\t\t0\t\t-3\n",
        encoding="utf-8",
    )
    found = swap.devices(str(swaps))
    assert [d.path for d in found] == ["/swapfile", "/dev/zram0", "/mnt/my swap"]
    script = swap.free_script(found)
    assert "swapoff /swapfile && swapon /swapfile" in script
    assert "swapoff /dev/zram0 && swapon -p 100 /dev/zram0" in script
    assert "swapon '/mnt/my swap'" in script
    assert swap.free_script(found[:1], prefix="sudo ") == "sudo swapoff /swapfile && sudo swapon /swapfile"


def test_devices_missing_file(tmp_path):
    assert swap.devices(str(tmp_path / "nope")) == []


def test_advice_only_for_small_full_swap():
    assert swap.advice(2 * GB, 100) is not None
    assert swap.advice(2 * GB, 50) is None
    assert swap.advice(8 * GB, 100) is None
    assert swap.advice(0, 0) is None


def test_vm_swap(tmp_path):
    (tmp_path / "42").mkdir()
    (tmp_path / "42" / "status").write_text("Name:\tchrome\nVmRSS:\t 1000 kB\nVmSwap:\t  2048 kB\n", encoding="utf-8")
    assert vm_swap(42, proc_root=str(tmp_path)) == 2 * MB
    assert vm_swap(43, proc_root=str(tmp_path)) == 0
