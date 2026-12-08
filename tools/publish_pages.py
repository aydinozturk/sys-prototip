"""Statik siteyi (hmi/index.html + hmi/replay.json + CNAME) gh-pages dalına yayınlar.

GitHub Pages bu daldan sunar (Settings > Pages > Branch: gh-pages /). İş akışı
(Actions) gerektirmez; ana dal geçmişine dokunmaz (geçici bir git worktree kullanır).

  .venv\\Scripts\\python tools\\publish_pages.py            # commit + push
  .venv\\Scripts\\python tools\\publish_pages.py --no-push  # yalnız yerel commit
"""
import argparse
import pathlib
import shutil
import subprocess
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
DOMAIN = "sys.aydinozturk.com"
BRANCH = "gh-pages"


def git(*args, cwd=ROOT, check=True):
    return subprocess.run(["git", *args], cwd=cwd, check=check, text=True, capture_output=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-push", action="store_true")
    args = ap.parse_args()

    src_rev = git("rev-parse", "--short", "HEAD").stdout.strip()
    tmp = pathlib.Path(tempfile.mkdtemp(prefix="pages-"))
    wt = tmp / "site"
    has_branch = git("rev-parse", "--verify", "--quiet", BRANCH, check=False).returncode == 0
    if has_branch:
        git("worktree", "add", str(wt), BRANCH)
    else:
        git("worktree", "add", "--detach", str(wt))
        git("checkout", "--orphan", BRANCH, cwd=wt)
        git("rm", "-rfq", ".", cwd=wt, check=False)
    try:
        for f in wt.iterdir():
            if f.name != ".git":
                shutil.rmtree(f) if f.is_dir() else f.unlink()
        shutil.copy(ROOT / "hmi" / "index.html", wt / "index.html")
        shutil.copy(ROOT / "hmi" / "replay.json", wt / "replay.json")
        (wt / "CNAME").write_text(DOMAIN + "\n", encoding="ascii")
        (wt / ".nojekyll").write_text("", encoding="ascii")
        git("add", "-A", cwd=wt)
        if git("diff", "--cached", "--quiet", cwd=wt, check=False).returncode == 0:
            print("değişiklik yok")
        else:
            git("commit", "-q", "-m", f"Site: main@{src_rev} kaydından yayın", cwd=wt)
            print(git("log", "--oneline", "-1", cwd=wt).stdout.strip())
        if not args.no_push:
            r = git("push", "-u", "origin", BRANCH, cwd=wt, check=False)
            print(r.stdout + r.stderr)
    finally:
        git("worktree", "remove", "--force", str(wt), check=False)
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
