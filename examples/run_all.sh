#!/usr/bin/env bash
# Execute every course notebook in order with nbclient — the smoke test
# for a given server. Env: HEAVYDB_* for the target; PYTHON for the
# interpreter carrying heavyai+jupyter.
set -u
cd "$(dirname "$0")"
PY="${PYTHON:-python3}"
export PYTHONPATH="$PWD:$PWD/.."
fail=0
for nb in [0-9]*.ipynb; do
    printf '%-40s ' "$nb"
    if "$PY" -c "
import sys, nbformat
from nbclient import NotebookClient
nb = nbformat.read('$nb', as_version=4)
c = NotebookClient(nb, timeout=300, kernel_name='python3',
                   resources={'metadata': {'path': '.'}})
try:
    c.execute(); print('PASS')
except Exception as e:
    print('FAIL'); print(str(e)[:800], file=sys.stderr); sys.exit(1)
"; then :; else fail=1; fi
done
exit $fail
