"""Candidate sampling and coverage planning (WP-5).

Builds a plan of (provision_unit_id, num_requested) pairs that oversamples
relative to the pool target to absorb validation/judge attrition, spreading
requests round-robin across eligible provision units so no single provision
dominates. For laws with few eligible units (e.g. PPRA), the per-unit cap is
raised automatically rather than silently falling short of the pool target.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from uscode_qa.provision_units import ProvisionUnit


@dataclass
class SamplingPlanItem:
    provision_unit_id: str
    num_requested: int


def build_sampling_plan(
    eligible_units: list[ProvisionUnit],
    target_pool_size: int,
    oversample_factor: float = 1.6,
    configured_max_per_unit: int = 3,
) -> list[SamplingPlanItem]:
    if not eligible_units:
        raise ValueError("No generation-eligible provision units available for sampling")

    unit_ids = [u.provision_unit_id for u in eligible_units]
    n = len(unit_ids)
    target_raw = max(target_pool_size, math.ceil(target_pool_size * oversample_factor))

    max_per_unit = configured_max_per_unit
    if math.ceil(target_raw / n) > max_per_unit:
        # Sparse law scope: relax the cap rather than under-shoot the pool target.
        max_per_unit = math.ceil(target_raw / n)

    counts = {uid: 0 for uid in unit_ids}
    total = 0
    i = 0
    guard = 0
    while total < target_raw and guard < n * max_per_unit * 2:
        uid = unit_ids[i % n]
        if counts[uid] < max_per_unit:
            counts[uid] += 1
            total += 1
        i += 1
        guard += 1

    return [SamplingPlanItem(provision_unit_id=uid, num_requested=c) for uid, c in counts.items() if c > 0]
