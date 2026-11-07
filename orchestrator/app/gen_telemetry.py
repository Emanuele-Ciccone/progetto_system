"""Synthetic Equatorque-like telemetry until real IoT data arrives. Run: uv run python -m app.gen_telemetry"""
import csv
import random
from datetime import datetime, timedelta

from app.config import TELEMETRY_CSV

MACHINES = ["EQ-001", "EQ-002"]
ROWS_PER_MACHINE = 2000


def main(seed: int = 42) -> None:
    rng = random.Random(seed)
    TELEMETRY_CSV.parent.mkdir(parents=True, exist_ok=True)
    start = datetime(2026, 11, 1, 6, 0)
    with TELEMETRY_CSV.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["timestamp", "machine_id", "head", "torque_nm", "angle_deg", "speed_cpm", "alarm"])
        for m in MACHINES:
            drift = 0.0
            for i in range(ROWS_PER_MACHINE):
                # EQ-002 develops slow torque drift on the second half: something for the agent to find
                if m == "EQ-002" and i > ROWS_PER_MACHINE // 2:
                    drift += 0.0015
                torque = rng.gauss(3.0 + drift, 0.15)
                alarm = ""
                if rng.random() < 0.004:
                    alarm = rng.choice(["CAP_MISSING", "HEAD_JAM", "LOW_AIR_PRESSURE"])
                if torque > 4.0:
                    alarm = alarm or "TORQUE_HIGH"
                w.writerow([
                    (start + timedelta(seconds=i * 0.5)).isoformat(timespec="seconds"),
                    m,
                    i % 12 + 1,
                    f"{torque:.3f}",
                    f"{rng.gauss(540, 8):.1f}",
                    120,
                    alarm,
                ])
    print(f"Wrote {len(MACHINES) * ROWS_PER_MACHINE} rows to {TELEMETRY_CSV}")


if __name__ == "__main__":
    main()
