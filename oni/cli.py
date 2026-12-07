"""Admin CLI: python -m oni.cli {pair,backup,restore,verify,token}"""
import argparse, os, secrets, sys
from .db import Database, Audit
from .devices import DeviceService
from .backup import create_backup, restore_backup, verify_backup

def main(argv=None):
    ap = argparse.ArgumentParser("oni"); sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pair"); p.add_argument("kind", choices=["desktop", "mobile"])
    sub.add_parser("token")
    b = sub.add_parser("backup"); b.add_argument("out")
    r = sub.add_parser("restore"); r.add_argument("file")
    v = sub.add_parser("verify"); v.add_argument("file")
    a = ap.parse_args(argv); dbp = os.environ.get("ONI_DB", "oni.db"); art = os.environ.get("ONI_ARTIFACTS", "artifacts")
    if a.cmd == "token": print(secrets.token_urlsafe(32)); return 0
    if a.cmd == "verify": print(verify_backup(a.file)["created"], "OK"); return 0
    if a.cmd == "restore": restore_backup(a.file, dbp, art); print("restored (previous DB kept as .pre-restore). Restart the server."); return 0
    db = Database(dbp)
    if a.cmd == "pair": print(DeviceService(db, Audit(db)).create_pairing(a.kind)["code"]); return 0
    if a.cmd == "backup": create_backup(db, a.out, art); print("written", a.out); return 0
if __name__ == "__main__": sys.exit(main())
