from ram_guard import trend

GB = 1024 ** 3
MB = 1024 ** 2


def test_history_keeps_only_the_window():
    history = trend.History(seconds=600)
    for second in range(0, 1201, 60):
        history.add(second, 50.0, second * MB)
    assert history.points[0][0] == 600
    assert history.span() == 600
    assert history.change() == 600 * MB


def test_history_describe():
    history = trend.History()
    assert history.describe() == ""
    history.add(0, 70, 10 * GB)
    history.add(600, 80, int(11.5 * GB))
    assert history.describe() == "+1.5 GB in 10 min"
    steady = trend.History()
    steady.add(0, 70, 10 * GB)
    steady.add(120, 70, 10 * GB + 10 * MB)
    assert steady.describe() == "steady for 2 min"
    falling = trend.History()
    falling.add(0, 80, 12 * GB)
    falling.add(300, 70, 11 * GB)
    assert falling.describe() == "−1.0 GB in 5 min"


def test_growth_needs_enough_time():
    growth = trend.Growth(window=300, min_span=30)
    growth.update([("a", 1 * GB)], 0)
    growth.update([("a", 1 * GB + 100 * MB)], 10)
    assert growth.rate("a") is None
    assert growth.rate("missing") is None


def test_growth_rate_and_alert():
    growth = trend.Growth(window=300, min_span=30)
    growth.update([("leak", 1 * GB), ("calm", 1 * GB)], 0)
    growth.update([("leak", 1 * GB + 300 * MB), ("calm", 1 * GB + 10 * MB)], 60)
    assert growth.rate("leak") == 300 * MB
    assert growth.growing("leak") == 300 * MB
    assert growth.growing("calm") is None
    assert trend.describe_rate(300 * MB) == "+300 MB/min"


def test_growth_forgets_closed_apps_and_old_samples():
    growth = trend.Growth(window=300, min_span=30)
    growth.update([("a", 1 * GB), ("b", 1 * GB)], 0)
    growth.update([("a", 2 * GB)], 400)
    assert "b" not in growth.samples
    assert len(growth.samples["a"]) == 1
