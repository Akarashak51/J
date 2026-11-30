"""
run_all_tests.py
Runs every test file in this folder and prints one PASS / FAIL / SKIPPED line for each.

Usage:  python run_all_tests.py
"""

import glob
import os
import subprocess
import sys


def main() -> int:
    here = os.path.dirname(os.path.abspath(__file__))
    files = sorted(glob.glob(os.path.join(here, "test_*.py")))
    failed = 0
    for path in files:
        name = os.path.basename(path)
        done = subprocess.run([sys.executable, path], cwd=here, capture_output=True, text=True, timeout=300)
        output = (done.stdout + done.stderr).strip()
        last = output.splitlines()[-1] if output else ""
        if done.returncode == 0:
            print(f"PASS     {name}")
        elif "SKIPPED" in output:
            print(f"SKIPPED  {name}   ({last.strip()})")
        else:
            failed += 1
            print(f"FAIL     {name}")
            print("\n".join("         " + line for line in output.splitlines()[-15:]))
    print()
    print("ALL TESTS PASSED" if failed == 0 else f"{failed} TEST FILE(S) FAILED")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
