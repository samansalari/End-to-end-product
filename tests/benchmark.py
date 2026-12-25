"""Reproducible local timing. Does not measure an LLM."""

import statistics
import sys
import time
from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "plugins/yap-to-product/scripts")
)
from yap import validate

for size in (10, 100, 500):
    plan = dict(
        site="https://example.atlassian.net",
        project="DEMO",
        tasks=[
            dict(
                id=f"t{i}",
                title="Task",
                criteria=["check"],
                needs=[f"t{i - 1}"] if i else [],
            )
            for i in range(size)
        ],
    )
    times = []
    for _ in range(40):
        start = time.perf_counter()
        validate(plan)
        times.append(1000 * (time.perf_counter() - start))
    print(size, "tasks, 40 validations, median ms", round(statistics.median(times), 3))
