#!/usr/bin/env python3
"""pzcure -- clear a character's zombie infection in a Project Zomboid players.db.

Only fixed-size fields (bytes and floats) are patched, so the blob length never
changes; the result is re-parsed before it is written back.  PlayerDB catches
any exception from IsoPlayer.load and then DELETEs the row, so a blob that is
one byte off silently costs you the character -- hence the paranoid checks.
"""
import argparse
import os
import shutil
import sqlite3
import struct
import sys
import time

import pzblob

# localPlayers.name is the character name; networkPlayers.username is the account,
# networkPlayers.name the character -- accept either for multiplayer.
TABLES = {"local": ("localPlayers", "name=?", 1),
          "multiplayer": ("networkPlayers", "username=? OR name=?", 2)}


def report(tag, r):
    print("  [%s] %d bytes parsed  ZombieInfection=%.4f  ZombieFever=%.4f"
          "  infectionTime=%.2f  mortalityDuration=%.2f"
          % (tag, r["end"], r["stats"]["ZombieInfection"][1], r["stats"]["ZombieFever"][1],
             r["infectionTime"], r["infectionMortalityDuration"]))
    for p in r["parts"]:
        flags = [k for k in ("bitten", "scratched", "fakeInfected", "infected") if p[k]]
        if flags or p["biteTime"] or p["scratchTime"]:
            print("        %-12s hp=%5.1f %-40s biteTime=%.2f scratchTime=%.2f"
                  % (p["name"], p["health"], flags, p["biteTime"], p["scratchTime"]))


def cure(blob):
    """Return a cured copy of the blob, or raise if anything looks wrong."""
    buf = bytearray(blob)
    r = pzblob.locate(bytes(buf))
    report("before", r)

    # BodyPart: the infection flags and their timers (all fixed size).
    for p in r["parts"]:
        for f in ("bitten", "scratched", "fakeInfected", "infected"):
            buf[p[f + "@"]] = 0
        struct.pack_into(">f", buf, p["biteTime@"], 0.0)
        struct.pack_into(">f", buf, p["scratchTime@"], 0.0)

    # BodyDamage.loadMainFields: -1 is the "not infected" sentinel (RestoreToFullHealth).
    struct.pack_into(">f", buf, r["infectionTime@"], -1.0)
    struct.pack_into(">f", buf, r["infectionMortalityDuration@"], -1.0)
    buf[r["reduceFakeInfection@"]] = 0

    # Stats: the actual infection progress bar.
    struct.pack_into(">f", buf, r["stats"]["ZombieInfection"][0], 0.0)
    struct.pack_into(">f", buf, r["stats"]["ZombieFever"][0], 0.0)

    out = bytes(buf)
    assert len(out) == len(blob), "blob length changed"

    r2 = pzblob.locate(out)
    report("after ", r2)
    assert r2["end"] == len(out) == r["end"]
    assert r2["stats@"] == r["stats@"] and r2["bodyDamage@"] == r["bodyDamage@"]
    assert r2["stats"]["ZombieInfection"][1] == 0.0
    assert r2["stats"]["ZombieFever"][1] == 0.0
    assert r2["infectionTime"] == -1.0 and r2["infectionMortalityDuration"] == -1.0
    assert not any(p["infected"] or p["bitten"] or p["fakeInfected"] for p in r2["parts"])
    changed = sum(1 for i in range(len(blob)) if blob[i] != out[i])
    print("  [diff] %d of %d bytes changed" % (changed, len(blob)))
    return out


def main():
    ap = argparse.ArgumentParser(
        description="Clear a Project Zomboid character's zombie infection.",
        epilog="Stop the game/server first -- it rewrites players.db on its save tick.")
    ap.add_argument("player", help="character name, or Steam/account username in multiplayer")
    ap.add_argument("mode", choices=sorted(TABLES),
                    help="local reads localPlayers, multiplayer reads networkPlayers")
    ap.add_argument("--db", default="players.db", help="path to players.db (default: ./players.db)")
    ap.add_argument("-n", "--dry-run", action="store_true",
                    help="parse, patch and verify in memory, write nothing")
    args = ap.parse_args()

    if not os.path.isfile(args.db):
        sys.exit("no such file: %s" % args.db)
    table, where, nparams = TABLES[args.mode]

    conn = sqlite3.connect(args.db)
    try:
        rows = conn.execute("SELECT id, name, worldversion, data FROM %s WHERE %s"
                            % (table, where), (args.player,) * nparams).fetchall()
    except sqlite3.OperationalError as e:
        sys.exit("%s: %s (wrong mode for this save?)" % (args.db, e))

    if not rows:
        known = [n for (n,) in conn.execute("SELECT name FROM %s" % table)]
        sys.exit("%r not found in %s.%s. Known: %s"
                 % (args.player, args.db, table, ", ".join(known) or "(empty)"))

    for _, name, wv, _ in rows:
        if wv != pzblob.WV:
            sys.exit("%s is worldversion %d; this parser only knows %d. Refusing -- a "
                     "mis-parse would get the character deleted." % (name, wv, pzblob.WV))

    backed_up = False
    for rid, name, _, blob in rows:
        print("%s id=%d (%d bytes)" % (name, rid, len(blob)))
        out = cure(blob)
        if args.dry_run:
            continue
        if not backed_up:
            backup = "%s.%s.bak" % (args.db, time.strftime("%Y%m%d-%H%M%S"))
            shutil.copyfile(args.db, backup)
            print("  [db] backup -> %s" % backup)
            backed_up = True
        conn.execute("UPDATE %s SET data=? WHERE id=?" % table, (out, rid))
        conn.commit()
        check, = conn.execute("SELECT data FROM %s WHERE id=?" % table, (rid,)).fetchone()
        assert check == out, "blob did not survive the sqlite round-trip"
        pzblob.locate(check)
        print("  [db] written and re-parsed OK")
    conn.close()
    print("dry run -- nothing written" if args.dry_run else "done")


if __name__ == "__main__":
    main()
