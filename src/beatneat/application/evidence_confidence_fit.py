"""Fitting the evidence confidence on reviewers' decisions (0.8.37 part AC2).

Pure Python (the app ships no numerical library): an L2-regularised logistic regression solved
by Newton's method on sparse rows, an isotonic (pool adjacent violators) map of its outputs, and
the measures the evaluation reports (AUC, expected calibration error, the share of proposals a
threshold certifies at a precision). ``scripts/accuracy_eval.py fit-evidence`` uses them on the
decisions of a read-only database copy and writes the fitted model
(``application/evidence_confidence_model.py``).

A row is a mapping of feature names to values (absent: 0), so a model ignores features it does
not know and new features join at the next fit.
"""

from __future__ import annotations

import math
import random
from collections import defaultdict
from collections.abc import Mapping, Sequence
from itertools import pairwise
from typing import Final

type Row = Mapping[str, float]

BIAS: Final = "bias"


def _sigmoid(value: float) -> float:
    if value >= 0:
        return 1.0 / (1.0 + math.exp(-value))
    exponent = math.exp(value)
    return exponent / (1.0 + exponent)


def _solve(matrix: list[list[float]], vector: list[float]) -> list[float]:
    """Solve a symmetric positive definite system (Gaussian elimination with pivoting)."""

    size = len(vector)
    augmented = [[*row, vector[index]] for index, row in enumerate(matrix)]
    for column in range(size):
        pivot = max(range(column, size), key=lambda row: abs(augmented[row][column]))
        augmented[column], augmented[pivot] = augmented[pivot], augmented[column]
        lead = augmented[column][column]
        if abs(lead) < 1e-12:
            continue
        for row in range(column + 1, size):
            factor = augmented[row][column] / lead
            if factor:
                target, source = augmented[row], augmented[column]
                for index in range(column, size + 1):
                    target[index] -= factor * source[index]
    solution = [0.0] * size
    for row in range(size - 1, -1, -1):
        lead = augmented[row][row]
        if abs(lead) < 1e-12:
            continue
        total = augmented[row][size] - sum(
            augmented[row][index] * solution[index] for index in range(row + 1, size)
        )
        solution[row] = total / lead
    return solution


def fit_logistic(
    rows: Sequence[Row],
    labels: Sequence[int],
    *,
    features: Sequence[str],
    l2: float = 1.0,
    iterations: int = 25,
) -> dict[str, float]:
    """Weights per feature (``bias`` included) of an L2-regularised logistic regression."""

    names = [BIAS, *[name for name in features if name != BIAS]]
    index = {name: position for position, name in enumerate(names)}
    sparse = [
        [(0, 1.0)]
        + [
            (index[name], float(value))
            for name, value in row.items()
            if name in index and name != BIAS and value
        ]
        for row in rows
    ]
    weights = [0.0] * len(names)
    for _ in range(iterations):
        gradient = [l2 * weight for weight in weights]
        gradient[0] -= l2 * weights[0]  # the bias is not shrunk
        hessian = [[0.0] * len(names) for _ in names]
        for position in range(1, len(names)):
            hessian[position][position] = l2
        for entries, label in zip(sparse, labels, strict=True):
            margin = sum(weights[column] * value for column, value in entries)
            probability = _sigmoid(margin)
            error = probability - label
            curvature = probability * (1.0 - probability)
            for column, value in entries:
                gradient[column] += error * value
                row = hessian[column]
                scaled = curvature * value
                for other, other_value in entries:
                    row[other] += scaled * other_value
        step = _solve(hessian, gradient)
        weights = [weight - delta for weight, delta in zip(weights, step, strict=True)]
        if max(abs(delta) for delta in step) < 1e-6:
            break
    return {name: round(weight, 6) for name, weight in zip(names, weights, strict=True)}


def predict(weights: Mapping[str, float], row: Row) -> float:
    margin = weights.get(BIAS, 0.0) + sum(
        weights.get(name, 0.0) * float(value) for name, value in row.items() if name != BIAS
    )
    return _sigmoid(margin)


def isotonic_fit(pairs: Sequence[tuple[float, int]]) -> list[tuple[float, float, float]]:
    """Pool adjacent violators: ``(low, high, value)`` blocks of a non-decreasing step map."""

    grouped: dict[float, list[float]] = defaultdict(lambda: [0.0, 0.0])
    for value, label in pairs:
        entry = grouped[round(float(value), 6)]
        entry[0] += float(label)
        entry[1] += 1.0
    blocks: list[list[float]] = []
    for value in sorted(grouped):
        total, weight = grouped[value]
        blocks.append([value, value, total, weight])
        while len(blocks) > 1 and blocks[-2][2] / blocks[-2][3] >= blocks[-1][2] / blocks[-1][3]:
            last = blocks.pop()
            blocks[-1][1] = last[1]
            blocks[-1][2] += last[2]
            blocks[-1][3] += last[3]
    return [(low, high, round(total / weight, 4)) for low, high, total, weight in blocks]


def isotonic_value(value: float, blocks: Sequence[tuple[float, float, float]]) -> float:
    """The calibrated value of ``value`` on an isotonic map: a block's value inside it, a linear
    blend between two neighbouring blocks in the gap between them (so a value a hair below a
    block, as another fold's model gives it, is not read as the block below), clamped at the
    ends. Non-decreasing in ``value``."""

    if not blocks:
        return value
    if value <= blocks[0][1]:
        return blocks[0][2]
    for (_low, high, block_value), (next_low, next_high, next_value) in pairwise(blocks):
        if value <= high:
            return block_value
        if value < next_low:
            share = (value - high) / (next_low - high) if next_low > high else 1.0
            return round(block_value + share * (next_value - block_value), 6)
        if value <= next_high:
            return next_value
    return blocks[-1][2]


def auc(pairs: Sequence[tuple[float, int]]) -> float | None:
    """Area under the ROC curve (ties count half)."""

    ordered = sorted(pairs, key=lambda pair: pair[0])
    positives = sum(label for _value, label in ordered)
    negatives = len(ordered) - positives
    if not positives or not negatives:
        return None
    rank_sum = 0.0
    position = 0
    while position < len(ordered):
        end = position
        while end + 1 < len(ordered) and ordered[end + 1][0] == ordered[position][0]:
            end += 1
        average_rank = (position + end) / 2 + 1
        rank_sum += average_rank * sum(label for _value, label in ordered[position : end + 1])
        position = end + 1
    return round((rank_sum - positives * (positives + 1) / 2) / (positives * negatives), 4)


def expected_calibration_error(pairs: Sequence[tuple[float, int]], *, bins: int = 10) -> float:
    totals: dict[int, list[float]] = defaultdict(lambda: [0.0, 0.0, 0.0])
    for value, label in pairs:
        slot = min(bins - 1, max(0, int(value * bins)))
        totals[slot][0] += value
        totals[slot][1] += label
        totals[slot][2] += 1
    if not pairs:
        return 0.0
    error = sum(abs(hits - confidence) for confidence, hits, _count in totals.values())
    return round(error / len(pairs), 4)


def precision_at(pairs: Sequence[tuple[float, int]], threshold: float) -> tuple[int, float | None]:
    """How many pairs score ``threshold`` or more, and the share of them that are right."""

    accepted = [label for value, label in pairs if value >= threshold]
    return len(accepted), (round(sum(accepted) / len(accepted), 4) if accepted else None)


def folds_of(count: int, folds: int, *, seed: int = 37) -> list[int]:
    """A fold number per row, shuffled reproducibly."""

    order = list(range(count))
    # A reproducible fold assignment for cross-validation, not a secret.
    random.Random(seed).shuffle(order)  # nosec B311
    assignment = [0] * count
    for position, row in enumerate(order):
        assignment[row] = position % folds
    return assignment
