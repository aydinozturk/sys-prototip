"""Statik web yayını için tam senaryonun tekrar oynatma kaydını üretir (hmi/replay.json).

Canlı sistemle aynı kodu kullanır (senaryo, radar modeli, ASTERIX nicemlemesi,
PictureBuilder = IMM izleyici + AIS korelasyonu + TEWA). DDS/UDP yoktur; çıktı,
HMI'nin WebSocket'ten aldığı "picture" mesajlarıyla aynı biçimdedir.

  .venv\\Scripts\\python tools\\record_replay.py --seed 7 --out hmi/replay.json
"""
import argparse
import json
import math
import pathlib
import random
import sys
import time

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "services"))

import scenario_sim as sim  # noqa: E402
from stonesoup.measures import Euclidean  # noqa: E402
from stonesoup.metricgenerator.ospametric import GOSPAMetric  # noqa: E402
from stonesoup.types.state import State  # noqa: E402

from cms import geo, model  # noqa: E402
from cms.picture import PictureBuilder  # noqa: E402

NM = 1852.0
T0 = 1_800_000_000.0
KEEP = ["track_id", "lat", "lon", "x_m", "y_m", "course_deg", "speed_kn", "pos_sigma_m", "domain", "identity",
        "mmsi", "cpa_m", "tcpa_s", "threat_score", "threat_level", "weapon_recommendation", "motion_model",
        "motion_prob"]


def r(v, n):
    return round(float(v), n)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--filter", default="imm", choices=["imm", "cv"])
    ap.add_argument("--duration", type=float, default=sim.SCENARIO_LEN)
    ap.add_argument("--out", default=str(ROOT / "hmi" / "replay.json"))
    args = ap.parse_args()

    rng = random.Random(args.seed)
    targets = sim.build_scenario(rng)
    pb = PictureBuilder(args.filter)
    gospa = GOSPAMetric(p=1, c=500.0, measure=Euclidean(mapping=(0, 2)))
    frames, t, scan = [], 0.0, 0
    while t <= args.duration:
        scan += 1
        dt_ = sim.SCAN_PERIOD if t > 0 else 0.0
        for tg in targets:
            if sim.active(tg, t):
                sim.step(tg, t, dt_)
        # AIS (simülatördeki ile aynı faz mantığı)
        for tg in targets:
            if tg.mmsi and sim.active(tg, t):
                if math.floor((t - tg.ais_phase) / sim.AIS_PERIOD) > math.floor((t - dt_ - tg.ais_phase) / sim.AIS_PERIOD) or scan == 1:
                    lat, lon = geo.enu_to_latlon(tg.x, tg.y)
                    pb.add_ais(model.AisReport(tg.mmsi, lat, lon, tg.speed_kn, tg.course, T0 + t))
        polar, _ = sim.radar_scan(targets, t, rng)
        q = [(round(rr / NM * 256) * NM / 256, round(az / 360 * 65536) % 65536 * 360 / 65536) for rr, az, _ in polar]
        t0 = time.perf_counter()
        tracks = pb.build(q, T0 + t)
        proc_ms = (time.perf_counter() - t0) * 1000

        truth = [tg for tg in targets if sim.active(tg, t)]
        ts = [State(np.array([[tg.x], [0], [tg.y], [0]])) for tg in truth if sim.detectable(tg)]
        ms = [State(np.array([[s.x_m], [0], [s.y_m], [0]])) for s in tracks]
        g, _ = gospa.compute_gospa_metric(ms, ts)
        gv = g.value
        frames.append({
            "t": round(t, 1), "scan": scan,
            "tracks": [{k: (r(getattr(s, k), 5 if k in ("lat", "lon") else 2) if isinstance(getattr(s, k), float)
                            else getattr(s, k)) for k in KEEP} for s in tracks],
            "plots": [[r(a, 5) for a in geo.enu_to_latlon(rr * math.sin(math.radians(az)), rr * math.cos(math.radians(az)))]
                      for rr, az in q],
            "truth": [{"id": tg.tid, "kind": tg.kind, "det": sim.detectable(tg),
                       "ll": [r(a, 5) for a in geo.enu_to_latlon(tg.x, tg.y)]} for tg in truth],
            "metrics": {"n_tracks": len(tracks), "n_truth_det": len(ts), "gospa": r(gv["distance"], 1),
                        "gospa_missed": r(gv["missed"], 1), "gospa_false": r(gv["false"], 1),
                        "proc_ms": r(proc_ms, 1), "filter": args.filter},
        })
        t += sim.SCAN_PERIOD
    meta = {"seed": args.seed, "filter": args.filter, "scan_period_s": sim.SCAN_PERIOD,
            "origin": [geo.ORIGIN_LAT, geo.ORIGIN_LON], "generated": time.strftime("%Y-%m-%d %H:%M")}
    out = pathlib.Path(args.out)
    out.write_text(json.dumps({"meta": meta, "frames": frames}, separators=(",", ":"), ensure_ascii=False),
                   encoding="utf-8")
    print(f"{len(frames)} kare -> {out} ({out.stat().st_size / 1e6:.2f} MB)")


if __name__ == "__main__":
    main()
