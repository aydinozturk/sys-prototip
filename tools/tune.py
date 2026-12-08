"""IMM parametre ızgara taraması (tools/evaluate.py fonksiyonlarını kullanır)."""
import itertools
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import evaluate as ev  # noqa: E402

SEEDS = [11, 12]
GRID = {"q_low": [0.02, 0.1], "q_high": [3.0, 10.0], "p_stay": [0.9, 0.97], "turn_deg_s": [3.0, 6.0]}

data = {s: ev.gen_scans(s, ev.sim.SCENARIO_LEN) for s in SEEDS}
cols = ["ticari hız RMS kn (kararlı)", "ticari rota RMS ° (kararlı)", "balıkçı hız RMS kn (kararlı)",
        "FAC manevra konum RMS m", "FAC manevra rota RMS °", "füze konum RMS m", "konum RMS m",
        "kaçırılan %", "ID değişimi", "işlem ms p50"]
print("ayar\t" + "\t".join(cols), flush=True)
base = ev.summarize("cv", [ev.run("cv", data[s]) for s in SEEDS])
print("CV q=4\t" + "\t".join(f"{base[c]:.2f}" for c in cols), flush=True)
for vals in itertools.product(*GRID.values()):
    over = dict(zip(GRID.keys(), vals))
    r = ev.summarize("imm", [ev.run("imm", data[s], **over) for s in SEEDS])
    print(" ".join(f"{k}={v}" for k, v in over.items()) + "\t" + "\t".join(f"{r[c]:.2f}" for c in cols), flush=True)
