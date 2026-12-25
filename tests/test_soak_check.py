"""The verdict of test-harness/soak_check.py"""
import importlib.util
from pathlib import Path

spec = importlib.util.spec_from_file_location("soak_check", Path(__file__).parent.parent / "test-harness/soak_check.py")
soak = importlib.util.module_from_spec(spec)
spec.loader.exec_module(soak)


def test_loss_growth_and_slow_machine():
    total = [(0, 100), (10, 300), (20, 500), (30, 200)]  # restarted between 20 and 30
    assert soak.stream_loss([(0, 99), (10, 200), (20, 190), (30, 200)], total) == (600, 10)
    assert soak.rise([(0, 5), (10, 36), (20, 0), (30, 14)]) == 45  # 31, restart, 14
    assert soak.growth([(t, 100) for t in range(40)]) == 0
    assert soak.growth([(t, 100 + t) for t in range(40)]) == 20
    assert not soak.machine_was_busy([(0, 0), (60, 1200)], 0, 60)  # the stream went on: the agent paused
    assert soak.machine_was_busy([(0, 0), (60, 200)], 0, 60)
