from pathlib import Path
from typing import Any


def loop_stats(log: Path) -> dict[str, float]:
    """Summarizes the PM records of a dataflash log: loop rate, late loops and longest loop"""
    from pymavlink import mavutil  # pylint: disable=import-outside-toplevel

    reader = mavutil.mavlink_connection(str(log))
    records: list[dict[str, Any]] = []
    while (record := reader.recv_match(type="PM", blocking=False)) is not None:
        records.append(record.to_dict())
    if not records:
        raise RuntimeError(f"{log} has no PM records")
    loops = sum(record["NL"] for record in records)
    return {
        "loop_rate_hz_min": min(record["LR"] for record in records),
        "long_loops_pct": 100 * sum(record["NLon"] for record in records) / loops,
        # The first record covers the arming and the start of the log, which block the loop for hundreds of ms
        "max_loop_us_after_first": max((record["MaxT"] for record in records[1:]), default=0),
        # ErrL is the line of the last internal error, 0 when there was none
        "errors": sum(record["ErrL"] for record in records),
    }


def health_stats(log: Path, settle_s: float = 3) -> dict[str, Any]:
    """Counts what the firmware logged about its sensors: the barometer errors (BARO unhealthy, the failsafe it
    starts, the depth sensor error text) and the BARO records that were unhealthy after the start settled"""
    from pymavlink import mavutil  # pylint: disable=import-outside-toplevel

    reader = mavutil.mavlink_connection(str(log))
    baro_errors = 0
    first: dict[int, float] = {}
    unhealthy: dict[int, int] = {}
    while (record := reader.recv_match(type=["BARO", "ERR"], blocking=False)) is not None:
        fields = record.to_dict()
        if record.get_type() == "BARO":
            seconds = fields["TimeUS"] / 1e6
            first.setdefault(fields["I"], seconds)
            # 4.5.3 names the health field Health, 4.7 names it H
            healthy = fields.get("Health", fields.get("H"))
            unhealthy[fields["I"]] = unhealthy.get(fields["I"], 0) + (
                seconds - first[fields["I"]] >= settle_s and not healthy
            )
        else:
            # BARO (18) code 4 is an unhealthy barometer, FAILSAFE_SENSORS (26) code 3 is the failsafe it starts
            baro_errors += (fields["Subsys"], fields["ECode"]) in ((18, 4), (26, 3))
    if not first:
        raise RuntimeError(f"{log} has no BARO records")
    return {"baro_errors": baro_errors, "unhealthy_baro_records": unhealthy}
