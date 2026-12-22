# dash-scan: measuring what a dash page reads

These tools produced the numbers in `docs/dash-scan-plan.md`. They are safe to run against a live home.

- `rosandbox.c` is a seccomp wrapper. Every write syscall (open for write, unlink, rename, mkdir and the like) fails with `EROFS`, so a measurement cannot change the home even when a GET path tries to write.
  - Build: `cc -O2 -o rosandbox rosandbox.c`
- `measure.py` times `data.board` (`board N`) or GETs through Starlette's TestClient (`get N /,/b/main`). It opens every SQLite database read-only and immutable.
- `count.py` counts the home's projects, packets and steps, and which filesystem each lives on.

To run a measurement:

```
P=packages/python/bin/python
./rosandbox $P tools/dash-scan/measure.py get 2 /,/attention.json > scan.log 2>&1
strace -f -c -e trace=%file -o st.txt ./rosandbox $P tools/dash-scan/measure.py get 1 /
```

To get the cost of a warm request, subtract a 1-request run from a 2-request run.
