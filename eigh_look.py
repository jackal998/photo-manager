import sys, threading, time, faulthandler
import numpy as np
faulthandler.enable()
mode = sys.argv[1]; until = time.monotonic() + 60; lock = threading.Lock(); n = [0]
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
ts = [threading.Thread(target=eigh) for _ in range(3)] + [threading.Thread(target=products) for _ in range(2 if mode == "in turn" else 0)]
[t.start() for t in ts]; [t.join() for t in ts]; print(mode, "ended well,", n[0])
