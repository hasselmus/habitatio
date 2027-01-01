"""Suggest radar thresholds from an empty-room and a someone-still measurement."""

import math

MARGIN = 4  # Above the strongest empty-room signal.
LOWEST = 10
MAX_DELAY = 120
MIN_SAMPLES = 60
STILL_GATES = range(2, 9)  # The radar has no adjustable still detection in gates 0-1.


def still_setting(gate: int) -> str:
    return f"gate_{gate}_still_threshold"


def move_setting(gate: int) -> str:
    return f"gate_{gate}_move_threshold"


def in_range(gate: int, setting: float) -> bool:
    """The range setting counts 0.75 m steps, while gates are numbered from 0.

    The radar's protocol document says that 2 reaches 1.5 m, which is gates 0 and 1.
    """
    return gate < setting


def replay(rows: list[tuple], settings: dict[str, float]) -> tuple[int, float]:
    """Detections, and the longest time in seconds without one."""
    hits = 0
    gap = 0.0
    last = rows[0][0]
    for ts, moving, still in rows:
        gap = max(gap, ts - last)
        if any(
            still[gate] > settings[still_setting(gate)]
            for gate in STILL_GATES
            if in_range(gate, settings["max_still_gate"])
        ) or any(
            moving[gate] > settings[move_setting(gate)]
            for gate in range(9)
            if in_range(gate, settings["max_move_gate"])
        ):
            hits += 1
            last = ts
    return hits, gap


def suggest(
    empty: list[tuple], still: list[tuple], raw_settings: dict[str, str]
) -> dict:
    """Compare both measurements. Changes map setting names to (old, new)."""
    if min(len(empty), len(still)) < MIN_SAMPLES:
        return {
            "error": "Too few readings with gate details "
            f"({len(empty)} empty, {len(still)} still). Measure again."
        }
    try:
        current = {
            name: float(raw_settings[name])
            for name in (
                "vacancy_delay",
                "max_still_gate",
                "max_move_gate",
                *(still_setting(gate) for gate in STILL_GATES),
                *(move_setting(gate) for gate in range(9)),
            )
        }
    except (KeyError, ValueError):
        return {"error": "The sensor has not reported its current settings."}

    proposed = dict(current)
    gates = []
    for gate in STILL_GATES:
        name = still_setting(gate)
        quiet = max(row[2][gate] for row in empty)
        signals = sorted(row[2][gate] for row in still)
        typical, strongest = signals[len(signals) // 2], signals[-1]
        target = min(max(quiet + MARGIN, LOWEST), 100)
        used = in_range(gate, current["max_still_gate"])
        # Lower only where a person is actually visible above the room itself.
        if used and (quiet >= current[name] or strongest > target < current[name]):
            proposed[name] = target
        gates.append(
            {
                "gate": gate,
                "empty": quiet,
                "typical": typical,
                "strongest": strongest,
                "now": current[name],
                "suggested": proposed[name] if used else None,
            }
        )
    before = [replay(empty, current)[0], replay(still, current)[1]]
    false = replay(empty, proposed)[0]
    gap = replay(still, proposed)[1]
    if gap * 1.5 > proposed["vacancy_delay"]:
        proposed["vacancy_delay"] = max(
            current["vacancy_delay"], min(math.ceil(gap * 1.5), MAX_DELAY)
        )
    return {
        "gates": gates,
        "before": {"false": before[0], "gap": before[1]},
        "after": {"false": false, "gap": gap},
        "enough": gap * 1.5 <= proposed["vacancy_delay"] and false == 0,
        "changes": {
            name: [current[name], value]
            for name, value in proposed.items()
            if value != current[name]
        },
    }
