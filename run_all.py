"""Tüm servisleri ayrı süreçler olarak başlatır (dağıtık SYS'nin tek makinedeki eşleniği).

Kullanım:
  .venv\\Scripts\\python run_all.py              # HMI: http://127.0.0.1:8080
  .venv\\Scripts\\python run_all.py --no-hmi --duration 120
"""
import argparse
import os
import pathlib
import subprocess
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parent


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-hmi", action="store_true")
    ap.add_argument("--duration", type=float, default=0, help="saniye; 0 = Ctrl+C'ye kadar")
    ap.add_argument("--port", type=int, default=8080)
    args = ap.parse_args()

    env = dict(os.environ)
    sys.path.insert(0, str(ROOT))
    from cms.bus import dds_config_inline
    env.setdefault("CYCLONEDDS_URI", dds_config_inline())
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    py = sys.executable
    svc = ROOT / "services"
    cmds = [
        [py, str(svc / "sensor_gateway.py")],
        [py, str(svc / "tracker_service.py")],
    ]
    if not args.no_hmi:
        cmds.append([py, str(svc / "hmi_bridge.py"), "--port", str(args.port)])
    procs = [subprocess.Popen(c, env=env, cwd=ROOT) for c in cmds]
    time.sleep(2.0)  # DDS keşfi + soket bağlama
    procs.append(subprocess.Popen([py, str(svc / "scenario_sim.py")], env=env, cwd=ROOT))
    t0 = time.time()
    try:
        while True:
            time.sleep(0.5)
            if args.duration and time.time() - t0 > args.duration:
                break
            dead = [p for p in procs if p.poll() is not None]
            if dead:
                print(f"[run_all] bir servis durdu (kod {dead[0].returncode}); hepsi kapatılıyor", flush=True)
                break
    except KeyboardInterrupt:
        pass
    finally:
        for p in procs:
            if p.poll() is None:
                p.terminate()
        for p in procs:
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()


if __name__ == "__main__":
    main()
