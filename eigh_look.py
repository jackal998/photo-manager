import sys, threading, time, faulthandler
import numpy as np
faulthandler.enable()
mode = sys.argv[1]; until = time.monotonic() + 30; lock = threading.Lock(); n = [0]
def eigh():
    d = np.random.default_rng(); 
    while time.monotonic() < until:
        v = d.normal(size=(4 + int(d.integers(0, 900)), 768)).astype(np.float32); own = v - v.mean(axis=0)
        a = (own.T @ own / len(own)).astype(np.float64)
        if mode == "together": np.linalg.eigh(a)
        else:
            with lock: np.linalg.eigh(a)
        n[0] += 1
def products():
    d = np.random.default_rng(); a = d.normal(size=(4000, 768)).astype(np.float32)
    while time.monotonic() < until: a @ a[0]; a.T @ a
def small():
    d = np.random.default_rng(); k = d.normal(size=(300, 6)); w = d.normal(size=(300, 2)); q = np.eye(4, dtype=np.float32) * 2
    while time.monotonic() < until: np.linalg.lstsq(k, w, rcond=None); np.linalg.solve(q, q[0])
ts = [threading.Thread(target=small) for _ in range(4 if mode == "with a scan" else 0)] + [threading.Thread(target=eigh) for _ in range(0 if mode == "only products" else 1 if mode == "one and products" else 3)] + [threading.Thread(target=products) for _ in range(2 if mode != "together" else 0)]
[t.start() for t in ts]; [t.join() for t in ts]; print(mode, "ended well,", n[0])
