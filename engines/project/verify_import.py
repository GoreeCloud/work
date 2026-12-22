# SPDX-License-Identifier: AGPL-3.0-only
"""Verify pinned upstream file hashes and explicitly recorded Work patches."""
from pathlib import Path
import hashlib
ROOT=Path(__file__).resolve().parent
expected={}
for line in (ROOT/'UPSTREAM.sha256').read_text().splitlines():
    digest, name=line.split('  ', 1)
    if name in expected or not (ROOT/name).resolve().is_relative_to(ROOT):
        raise SystemExit(f'invalid manifest path: {name}')
    expected[name]=digest
patches={}
for line in (ROOT/'PATCHES.tsv').read_text().splitlines()[1:]:
    name, original, updated=line.split('\t')
    if name in patches or expected.get(name)!=original or original==updated:
        raise SystemExit(f'invalid patch record: {name}')
    patches[name]=updated
for name,digest in expected.items():
    actual=hashlib.sha256((ROOT/name).read_bytes()).hexdigest()
    if actual!=patches.get(name,digest):
        raise SystemExit(f'import drift: {name}')
print(f'Verified {len(expected)} files; {len(patches)} recorded patches')
