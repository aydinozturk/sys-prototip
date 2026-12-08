"""Çevrim dışı (gerçek zamandan hızlı) izleyici değerlendirmesi: CV ve IMM'i aynı veride karşılaştırır.

Aynı senaryo ve aynı rastgele tohumla radar taramaları bir kez üretilir (ASTERIX nicemlemesi
dahil), sonra her filtre aynı ölçüm dizisini işler. DDS/UDP yoktur; amaç algoritma kıyası.

  .venv\\Scripts\\python tools\\evaluate.py --seeds 1 2 3 4 5
  .venv\\Scripts\\python tools\\evaluate.py --seeds 1 --imm q_low=0.02 p_stay=0.9   # ayar taraması
"""
import argparse
import math
import pathlib
import random
import statistics as st
import sys
import time
from collections import defaultdict

import numpy as np
from scipy.optimize import linear_sum_assignment

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "services"))

import scenario_sim as sim  # noqa: E402
from cms import geo  # noqa: E402
from cms.tracking import TrackerCore  # noqa: E402

T0 = 1_800_000_000.0
MATCH_M = 500.0
NM = 1852.0
FAC_MANEUVER = (150.0, 230.0)
STEADY_S = 20.0


def gen_scans(seed: int, duration: float):
    rng = random.Random(seed)
    targets = sim.build_scenario(rng)
    scans, t = [], 0.0
    while t <= duration:
        for tg in targets:
            if sim.active(tg, t):
                sim.step(tg, t, sim.SCAN_PERIOD if t > 0 else 0.0)
        polar, _ = sim.radar_scan(targets, t, rng)
        q = [(round(r / NM * 256) * NM / 256, round(az / 360 * 65536) % 65536 * 360 / 65536) for r, az, _ in polar]
        truth = []
        for tg in targets:
            if sim.active(tg, t) and sim.detectable(tg):
                vx, vy = geo.velocity(tg.course, tg.speed_kn)
                truth.append((tg.tid, tg.kind, tg.x, tg.y, vx, vy))
        scans.append((t, q, truth))
        t += sim.SCAN_PERIOD
    return scans


def angdiff(a, b):
    return abs((a - b + 180) % 360 - 180)


def run(kind: str, scans, **over):
    trk = TrackerCore(kind, **over)
    pos_err, spd_err, crs_err = defaultdict(list), defaultdict(list), defaultdict(list)
    fac_pos, fac_crs = [], []
    missed = false = n_truth = 0
    last_id, id_changes, first_seen, first_trk = {}, defaultdict(int), {}, {}
    proc = []
    for t, polar, truth in scans:
        t0 = time.perf_counter()
        tracks = list(trk.process(polar, T0 + t))
        proc.append((time.perf_counter() - t0) * 1000)
        kin = [(trk.short_id(tr),) + TrackerCore.kinematics(tr)[:4] for tr in tracks]
        n_truth += len(truth)
        for tid, *_ in truth:
            first_seen.setdefault(tid, t)
        if truth and kin:
            C = np.array([[math.hypot(k[1] - g[2], k[3] - g[3]) for k in kin] for g in truth])
            ri, ci = linear_sum_assignment(np.minimum(C, MATCH_M * 10))
            pairs = [(truth[i], kin[j], C[i, j]) for i, j in zip(ri, ci) if C[i, j] < MATCH_M]
        else:
            pairs = []
        missed += len(truth) - len(pairs)
        false += len(kin) - len(pairs)
        for g, k, d in pairs:
            tid, kind_ = g[0], g[1]
            first_trk.setdefault(tid, t)
            pos_err[kind_].append(d)
            tc, ts_ = geo.course_speed(g[4], g[5])
            kc, ks = geo.course_speed(k[2], k[4])
            if t - first_trk[tid] >= STEADY_S:  # kararlı durum: iz başlatma geçişi hariç
                spd_err[kind_].append(abs(ks - ts_))
                if ts_ > 2:
                    crs_err[kind_].append(angdiff(kc, tc))
            if tid in last_id and last_id[tid] != k[0]:
                id_changes[tid] += 1
            last_id[tid] = k[0]
            if kind_ == "FAC" and FAC_MANEUVER[0] <= t <= FAC_MANEUVER[1]:
                fac_pos.append(d)
                fac_crs.append(angdiff(kc, tc))
    lat = {tid: first_trk[tid] - first_seen[tid] for tid in first_trk}
    return {
        "pos": pos_err, "spd": spd_err, "crs": crs_err, "fac_pos": fac_pos, "fac_crs": fac_crs,
        "missed": missed, "false": false, "n_truth": n_truth, "id_changes": sum(id_changes.values()),
        "init_s": lat, "proc_ms": proc,
    }


def rms(a):
    return math.sqrt(sum(x * x for x in a) / len(a)) if a else float("nan")


def summarize(name, results):
    agg = defaultdict(list)
    for r in results:
        for k in ("pos", "spd", "crs"):
            for kind, v in r[k].items():
                agg[(k, kind)] += v
        agg["fac_pos"] += r["fac_pos"]
        agg["fac_crs"] += r["fac_crs"]
        agg["proc"] += r["proc_ms"]
    tot_truth = sum(r["n_truth"] for r in results)
    row = {
        "filtre": name,
        "kaçırılan %": 100 * sum(r["missed"] for r in results) / tot_truth,
        "sahte iz/tarama": sum(r["false"] for r in results) / sum(len(r["proc_ms"]) for r in results),
        "ID değişimi": sum(r["id_changes"] for r in results) / len(results),
        "konum RMS m": rms([x for kk, v in agg.items() if isinstance(kk, tuple) and kk[0] == "pos" for x in v]),
        "hız RMS kn (kararlı)": rms([x for kk, v in agg.items() if isinstance(kk, tuple) and kk[0] == "spd" for x in v]),
        "rota RMS ° (kararlı)": rms([x for kk, v in agg.items() if isinstance(kk, tuple) and kk[0] == "crs" for x in v]),
        "balıkçı hız RMS kn (kararlı)": rms(agg[("spd", "FISHING")]),
        "ticari hız RMS kn (kararlı)": rms(agg[("spd", "MERCHANT")]),
        "ticari rota RMS ° (kararlı)": rms(agg[("crs", "MERCHANT")]),
        "FAC manevra konum RMS m": rms(agg["fac_pos"]),
        "FAC manevra rota RMS °": rms(agg["fac_crs"]),
        "füze konum RMS m": rms(agg[("pos", "ASM")]),
        "işlem ms p50": st.median(agg["proc"]),
        "işlem ms p95": sorted(agg["proc"])[int(0.95 * (len(agg["proc"]) - 1))],
    }
    return row


def parse_over(items):
    out = {}
    for it in items or []:
        k, v = it.split("=")
        out[k] = float(v)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3])
    ap.add_argument("--duration", type=float, default=sim.SCENARIO_LEN)
    ap.add_argument("--imm", nargs="*", help="IMM parametre üzerine yazma, ör. q_low=0.02")
    ap.add_argument("--cv", nargs="*", help="CV parametre üzerine yazma, ör. q_cv=1")
    ap.add_argument("--only", choices=["cv", "imm"])
    ap.add_argument("--markdown", action="store_true")
    args = ap.parse_args()

    data = {s: gen_scans(s, args.duration) for s in args.seeds}
    rows = []
    for name, kind, over in (("CV (q=%s)" % parse_over(args.cv).get("q_cv", 4.0), "cv", parse_over(args.cv)),
                             ("IMM (4 model)", "imm", parse_over(args.imm))):
        if args.only and args.only != kind:
            continue
        res = [run(kind, data[s], **over) for s in args.seeds]
        rows.append(summarize(name, res))
    keys = list(rows[0].keys())
    if args.markdown:
        print("| Metrik | " + " | ".join(r["filtre"] for r in rows) + " |")
        print("|---|" + "---|" * len(rows))
        for k in keys[1:]:
            print(f"| {k} | " + " | ".join(f"{r[k]:.2f}" for r in rows) + " |")
    else:
        for k in keys:
            print(f"{k:28s}" + "".join(f"{(r[k] if isinstance(r[k], str) else f'{r[k]:.2f}'):>18s}" for r in rows))


if __name__ == "__main__":
    main()
