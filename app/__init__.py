import os

# Before numpy is loaded, which looks at this only once. With more threads, its library (OpenBLAS 0.3.31) ends or stops the whole
# program on Windows when two threads of the app compute something large at the same time. One is as fast here: a scan
# and the search run side by side by themselves.
os.environ["OPENBLAS_NUM_THREADS"] = "1"
