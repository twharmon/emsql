"""Kills a process that writes, again and again, and checks what it left. See tests/crash."""
import os, random, shutil, subprocess, time

from . import Problem, remove

KILLS = 12


def run(seed, tools):
    r = random.Random(seed)
    path, before = tools.path(f"crash{seed}.db"), tools.path(f"crash{seed}-before.db")
    remove(path, before)
    mode = ["normal"] if seed % 2 else []
    for kill in range(1, KILLS + 1):
        writer = subprocess.Popen([tools.crash, "write", path, *mode], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        time.sleep(0.01 + r.random() * 0.4)
        writer.kill()
        out, err = writer.communicate()
        if err.strip():
            raise Problem(f"the writer failed: {err[-1000:]}")
        # The last line can be cut off.
        said = out.split("\n")[:-1]
        remove(before)
        for end in ("", "-wal"):
            if os.path.exists(path + end):
                shutil.copy(path + end, before + end)

        if not os.path.exists(path):
            continue
        check = subprocess.run([tools.crash, "verify", path], capture_output=True, text=True, timeout=60)
        kept = [f for f in (before, before + "-wal") if os.path.exists(f)]
        if check.returncode:
            raise Problem(f"after kill {kill}: {check.stderr[-1000:]}", kept)
        found, problems = map(int, check.stdout.split())
        # The commit after the last line may have been done as well.
        if problems or said and not int(said[-1]) <= found <= int(said[-1]) + 1:
            raise Problem(f"after kill {kill}: commit {said[-1] if said else '?'} was acknowledged, {found} is the last, and there are {problems} problems", kept)
    remove(path, before)
    return KILLS
