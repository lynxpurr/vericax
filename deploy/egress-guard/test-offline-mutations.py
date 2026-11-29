#!/usr/bin/env python3
"""Negative control for deploy/egress-guard/test-offline.sh: copy the directory to a temporary
place, put a known bug back, and the test must fail. Prints one line per mutation."""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SRC = Path(__file__).resolve().parent      # the directory this script lives in

MUTATIONS = {
    "the printf list of the refresh script (second real install)":
        ("vericax-egress-refresh",
         'list=""\nfor address in "${elements[@]}"; do\n  list+="${list:+, }$address timeout $LIFETIME"\ndone\n',
         'list=$(printf \'%s timeout %s, \' "${elements[@]}" "$LIFETIME"); list="${list%, }"\n'),
    "the one-word table name of the guard script (first real install)":
        ("vericax-egress-guard",
         'FAMILY=inet\nTABLE=vericax_egress\n',
         'TABLE="inet vericax_egress"\nFAMILY=""\n'),
    "install.sh no longer creates its target directories":
        ("install.sh", 'install -d -m 0755 "$ETC" "$DOC" "$SBIN" "$UNITS"\n', 'install -d -m 0755 "$ETC" "$DOC"\n'),
    "a wrong interface in the rules file":
        ("vericax-egress.nft", 'iifname "@BRIDGE@" ip daddr @gateways tcp dport 443 accept\n',
         'iifname "@BRIDGE@" ip daddr @gateways tcp dport 8443 accept\n'),
}

bad = 0
for name, (file, old, new) in MUTATIONS.items():
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp) / "g"
        shutil.copytree(SRC, work)
        text = (work / file).read_text()
        if text.count(old) != 1:
            print(f"SKIP  {name}: anchor not found in {file}")
            bad += 1
            continue
        (work / file).write_text(text.replace(old, new))
        code = subprocess.run(["bash", str(work / "test-offline.sh")], capture_output=True, text=True).returncode
        print(f"{'ok  ' if code != 0 else 'BAD '} with {name}: the test exits {code}")
        bad += code == 0
sys.exit(1 if bad else 0)
