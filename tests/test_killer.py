import subprocess
import time

from ram_guard.killer import close_pids


def test_closes_a_process():
    child = subprocess.Popen(["sleep", "60"])
    closed, failed = close_pids([child.pid])
    assert closed == [child.pid]
    assert failed == []


def test_kills_a_process_that_ignores_sigterm():
    child = subprocess.Popen(["bash", "-c", "trap '' TERM; sleep 60"])
    time.sleep(0.2)
    start = time.time()
    closed, failed = close_pids([child.pid])
    assert closed == [child.pid]
    assert time.time() - start < 10


def test_missing_pid_is_not_an_error():
    child = subprocess.Popen(["true"])
    child.wait()
    closed, failed = close_pids([child.pid])
    assert failed == []
