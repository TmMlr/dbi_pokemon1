"""Descriptive statistics for repeated requests, not independent experiment runs.

Used by bench_service.Workbench.analyze for each operation of a k6 suite.
"""

import math
import statistics

# Two-sided Student t(.975), degrees of freedom 1 through 30.
# fmt: off
T95 = (
    12.706205, 4.302653, 3.182446, 2.776445, 2.570582, 2.446912,
    2.364624, 2.306004, 2.262157, 2.228139, 2.200985, 2.178813,
    2.160369, 2.144787, 2.131450, 2.119905, 2.109816, 2.100922,
    2.093024, 2.085963, 2.079614, 2.073873, 2.068658, 2.063899,
    2.059539, 2.055529, 2.051831, 2.048407, 2.045230, 2.042272,
)
# fmt: on


def sample_statistics(values, confidence=True):
    """Summarize timings; the t-interval is only meaningful for sequential requests."""
    if any(
        type(x) not in (int, float) or not math.isfinite(x) or x < 0 for x in values
    ):
        raise ValueError("Timings must be finite nonnegative numbers")
    data = sorted(values)
    result = dict.fromkeys(
        (
            "mean",
            "median",
            "p95",
            "p99",
            "min",
            "max",
            "standardDeviation",
            "coefficientOfVariation",
            "confidence95",
        )
    )
    result["n"] = len(data)
    if not data:
        return result

    def percentile(p):
        position = (len(data) - 1) * p
        lower = math.floor(position)
        return data[lower] + (data[math.ceil(position)] - data[lower]) * (
            position - lower
        )

    mean = statistics.mean(data)
    sd = statistics.stdev(data) if len(data) > 1 else None
    result.update(
        mean=mean,
        median=percentile(0.5),
        p95=percentile(0.95),
        p99=percentile(0.99),
        min=data[0],
        max=data[-1],
        standardDeviation=sd,
        coefficientOfVariation=100 * sd / mean if sd is not None and mean else None,
    )
    if confidence and sd is not None:
        df = len(data) - 1
        z = 1.959963984540054
        critical = (
            T95[df - 1]
            if df <= 30
            else z
            + (z**3 + z) / (4 * df)
            + (5 * z**5 + 16 * z**3 + 3 * z) / (96 * df**2)
        )
        margin = critical * sd / math.sqrt(len(data))
        result["confidence95"] = {
            "lower": mean - margin,
            "upper": mean + margin,
            "margin": margin,
        }
    return result
