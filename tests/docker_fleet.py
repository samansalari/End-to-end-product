"""Exercise the real Docker boundary with a deterministic test worker."""

import json
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "plugins/yap-to-product/scripts"))
from fleet import ROLES, orchestrate
from yap import execute, validate

with tempfile.TemporaryDirectory() as tmp:
    d = Path(tmp)
    (d / "Dockerfile").write_text(
        'FROM yap-tests:local\nCOPY check.py /check.py\nENTRYPOINT ["python3","-B","/check.py"]\n'
    )
    (d / "check.py").write_text("""import os,sys,json,socket
data=json.load(sys.stdin)
assert os.getuid()==65534
assert os.statvfs('/').f_flag & os.ST_RDONLY
assert not os.path.exists('/var/run/docker.sock')
assert not any(k in os.environ for k in ['GITHUB_TOKEN','YAP_COOLIFY_TOKEN','GH_TOKEN'])
assert set(os.listdir('/sys/class/net'))=={'lo'}
print(json.dumps({'pass':True,'report':socket.gethostname()}))
""")
    image = subprocess.check_output(["docker", "build", "-q", tmp], text=True).strip()
    db = sqlite3.connect(":memory:")
    plan = json.loads((root / "example.json").read_text())
    execute(db, plan, "init", approval=validate(plan))
    results = orchestrate(
        db,
        plan,
        dict(
            images=dict.fromkeys(ROLES, image),
            tasks={"catalog": "fixture"},
            maxCalls=4,
            timeout=45,
            runId="test",
        ),
    )
    assert results["catalog"]["status"] == "review-required", results
    assert len({x["report"] for x in results["catalog"]["results"].values()}) == 4
    print("Four separate read-only, network-disabled worker containers verified")
