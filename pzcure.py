#!/usr/bin/env python3
"""pzcure -- clear a character's zombie infection in a Project Zomboid players.db.

Only fixed-size fields (bytes and floats) are patched, so the blob length never
changes; the result is re-parsed before it is written back.  PlayerDB catches
any exception from IsoPlayer.load and then DELETEs the row, so a blob that is
one byte off silently costs you the character -- hence the paranoid checks.
"""
import argparse
import hashlib
import os
import shutil
import sqlite3
import struct
import sys
import textwrap
import time

import pzblob

# localPlayers.name is the character name; networkPlayers.username is the account,
# networkPlayers.name the character -- accept either for multiplayer.
# Perks cap at level 10.  xpMap holds cumulative XP, LEVEL_XP[n] is the total that
# earns level n -- checked against every character in a real save: 111 of 113 perk
# entries land in their bracket, the two outliers sit *below* it (B42 skill magazines
# and admin commands hand out a level without the XP).
MAX_LEVEL = 10
LEVEL_XP = [0, 75, 225, 525, 1275, 2775, 5775, 11775, 23775, 47775, 95775]
# IsoPlayer.save writes x,y,z as the first three floats after a 10-byte header; they
# mirror the row's x/y/z columns, which is what the check in cure() asserts.
POS = 10
# Every unconditional boolean a BodyPart carries.  bandaged/splint/infectedWound also
# gate a float each, which is why --heal leaves them set (see cure()).
WOUNDS = ("cut", "bitten", "scratched", "bandaged", "bleeding", "deepWounded",
          "fakeInfected", "infected", "infectedWound", "haveGlass", "stitched",
          "splint", "haveBullet")

TABLES = {"local": ("localPlayers", "name=?", 1),
          "multiplayer": ("networkPlayers", "username=? OR name=?", 2)}


def skill_arg(v):
    perk, _, lvl = v.partition("=")
    if not perk or not lvl.isdigit() or not 1 <= int(lvl) <= MAX_LEVEL:
        raise argparse.ArgumentTypeError("expected PERK=LEVEL with LEVEL 1..%d, got %r"
                                         % (MAX_LEVEL, v))
    return perk, int(lvl)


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


def _wrap(tag, items):
    print(textwrap.fill(", ".join(items) or "none", width=96,
                        initial_indent="  [%s] " % tag, subsequent_indent="         "))


def _wounds(p):
    w = ["%s(%.2f)" % (k, p["woundInfectionLevel"]) if k == "infectedWound" else k
         for k in WOUNDS if p[k]]
    return w + ["%s=%.1f" % (f, p[f]) for f in
                ("bleedingTime", "deepWoundTime", "burnTime", "fractureTime") if p[f]]


def status(blob, xyz):
    """Print everything the parser can see in the blob.  Writes nothing."""
    r = pzblob.locate(blob)
    here = struct.unpack_from(">3f", blob, POS)
    drift = max(abs(a - b) for a, b in zip(here, xyz))
    print("  [blob] %d bytes  sha256=%s" % (len(blob), hashlib.sha256(blob).hexdigest()))
    # Everything before Stats is descriptor + clothing + inventory.  A character who
    # died and dropped the lot has a few hundred bytes here where a live one has thousands.
    print("  [blob] Stats@%d -- %d bytes of descriptor+inventory ahead of it"
          % (r["stats@"], r["stats@"]))
    print("  [pos ] blob %.1f,%.1f,%.1f   row %.1f,%.1f,%.1f%s"
          % (here + xyz + ("" if drift < 0.01 else "   <<< MISMATCH",)))
    print("  [life] %.1f hours survived, %d zombie kills, %d survivor kills, displayName=%r"
          % (r["hoursSurvived"], r["zombieKills"], r["survivorKills"], r["displayName"]))
    print("  [inf ] ZombieInfection=%.4f ZombieFever=%.4f infectionTime=%.2f"
          "  mortalityDuration=%.2f reduceFakeInfection=%d"
          % (r["stats"]["ZombieInfection"][1], r["stats"]["ZombieFever"][1],
             r["infectionTime"], r["infectionMortalityDuration"], r["reduceFakeInfection"]))
    hurt = [(p, _wounds(p)) for p in r["parts"]]
    hurt = [(p, w) for p, w in hurt if w or p["health"] < 100.0]
    print("  [body] %s" % ("%d of %d parts hurt or wounded" % (len(hurt), len(r["parts"]))
                           if hurt else "all %d parts 100 hp, no wounds" % len(r["parts"])))
    for p, w in hurt:
        print("         %-12s hp=%5.1f  %s" % (p["name"], p["health"], ", ".join(w) or "-"))
    _wrap("stat", ["%s=%.2f" % (n, v) for n, (_, v) in sorted(r["stats"].items())
                   if abs(v) > 0.005])
    _wrap("perk", ["%s %d" % (n, lv) for n, (_, lv) in sorted(r["perks"].items()) if lv])


def splice_items(blob, donor, xyz):
    """Swap in the donor's descriptor+inventory prefix, keep this blob's Stats-onward
    half (skills, XP, hours, kills, body damage) and its current position."""
    r, d = pzblob.locate(blob), pzblob.locate(donor)
    # Worn items and the two hands are stored as indices into the inventory that is
    # about to be replaced.  If the destination wears or holds anything those indices
    # would point at the wrong item -- or past the end, and a load that throws costs
    # the character the whole row.  Only an empty-handed, unclothed blob is safe.
    if r["worn"] or r["primaryHand"] != -1 or r["secondaryHand"] != -1:
        sys.exit("  destination wears %d item(s) and holds %d/%d -- those are indices "
                 "into the inventory this would replace. Refusing."
                 % (len(r["worn"]), r["primaryHand"], r["secondaryHand"]))
    out = bytearray(donor[:d["stats@"]] + blob[r["stats@"]:])
    struct.pack_into(">3f", out, POS, *xyz)   # stay where the character is now
    out = bytes(out)

    r2 = pzblob.locate(out)
    assert r2["end"] == len(out), "spliced blob does not end where it should"
    assert r2["stats@"] == d["stats@"], "Stats did not land at the donor prefix length"
    assert out[r2["stats@"]:] == blob[r["stats@"]:], "the surviving half changed"
    # every offset past the splice has moved, so compare the values and not the (offset,
    # value) pairs the parser hands back
    levels = lambda res: {k: v[1] for k, v in res["perks"].items()}
    assert (r2["hoursSurvived"], r2["zombieKills"], levels(r2)) == \
           (r["hoursSurvived"], r["zombieKills"], levels(r)), "progress came from the donor"
    assert struct.unpack_from(">3f", out, POS) == struct.unpack(
        ">3f", struct.pack(">3f", *xyz)), "position did not survive the splice"
    print("  [items] prefix %d -> %d bytes; donor wore %d, held %d/%d -- all of it lands "
          "in the main inventory, unequipped"
          % (r["stats@"], d["stats@"], len(d["worn"]), d["primaryHand"], d["secondaryHand"]))
    return out


def set_health(blob):
    """Write 100.0 into every body part's health float and touch nothing else at all.

    No boolean is flipped and no byte is added or removed, so a sequential reader like
    BodyDamage.load cannot slide out of step -- the failure mode that costs the row.
    Wounds, bandages, wound infection and every timer are left exactly as they were.
    """
    r = pzblob.locate(blob)
    buf = bytearray(blob)
    for p in r["parts"]:
        struct.pack_into(">f", buf, p["health@"], 100.0)
    out = bytes(buf)

    assert len(out) == len(blob), "health patch must not resize the blob"
    # the strong check: every byte that differs has to sit inside one of the 17 health
    # floats.  Nothing else in the blob is allowed to have moved.
    spans = [range(p["health@"], p["health@"] + 4) for p in r["parts"]]
    for i in range(len(blob)):
        if blob[i] != out[i]:
            assert any(i in s for s in spans), "byte %d changed outside a health float" % i
    r2 = pzblob.locate(out)
    assert r2["end"] == len(out) == r["end"]
    assert all(p["health"] == 100.0 for p in r2["parts"]), "a body part is not at 100"
    for p0, p1 in zip(r["parts"], r2["parts"]):
        print("        %-12s hp %5.1f -> %5.1f%s"
              % (p0["name"], p0["health"], p1["health"],
                 "   (wounds kept: %s)" % ", ".join(_wounds(p1)) if _wounds(p1) else ""))
    return out


def cure(blob, skills=(), heal=False, move=None, xyz=None):
    """Return a cured copy of the blob, or raise if anything looks wrong."""
    buf = bytearray(blob)
    r = pzblob.locate(bytes(buf))
    report("before", r)

    # A perk the character never levelled has no perkList entry, so it has to be
    # appended -- the one edit here that changes the blob length.  Only names PZ itself
    # wrote into the xpMap are accepted: PerkFactory.getPerk returns null for a typo and
    # the NPE on load costs the character.
    skills = dict(skills)
    missing = [p for p in skills if p not in r["perks"]]
    for perk in missing:
        if perk not in r["xp"]:
            sys.exit("  unknown perk %r for this character (has: %s)"
                     % (perk, ", ".join(sorted(set(r["perks"]) | set(r["xp"])))))
    add = b""
    if missing:
        add = b"".join(struct.pack(">h", len(p)) + p.encode() + struct.pack(">i", skills[p])
                       for p in missing)
        print("  [skill] new perkList entries: %s" % ", ".join(missing))
        buf = bytearray(buf[:r["perks@"]] + struct.pack(">i", len(r["perks"]) + len(missing))
                        + buf[r["perks@"] + 4:r["perksEnd"]] + add + buf[r["perksEnd"]:])
        r = pzblob.locate(bytes(buf))     # every offset past perkList has moved

    # XP is set to exactly the level's own total, never left where it was: XP above the
    # next bracket makes the perk level up again the moment it earns a point in game.
    for perk, lvl in skills.items():
        print("  [skill] %s %d -> %d  (xp %.1f -> %.1f)"
              % (perk, r["perks"][perk][1], lvl, r["xp"][perk][1], LEVEL_XP[lvl]))
        struct.pack_into(">i", buf, r["perks"][perk][0], lvl)
        struct.pack_into(">f", buf, r["xp"][perk][0], float(LEVEL_XP[lvl]))

    if heal:
        for p in r["parts"]:
            struct.pack_into(">f", buf, p["health@"], 100.0)
            for f in ("cut", "bitten", "scratched", "bleeding", "deepWounded",
                      "fakeInfected", "infected", "haveGlass"):
                buf[p[f + "@"]] = 0
            for f in ("cutTime", "biteTime", "scratchTime", "bleedingTime",
                      "additionalPain", "deepWoundTime"):
                struct.pack_into(">f", buf, p[f + "@"], 0.0)
            if p["infectedWound"]:
                # ponytail: the flag stays set -- clearing it would drop the float that
                # follows it and resize the part.  Level 0 is a clean wound; it only
                # creeps back if the wound is left dirty in game.
                struct.pack_into(">f", buf, p["woundInfectionLevel@"], 0.0)
        # DO NOT clear bandaged / infectedWound / splint, and do not clear stitched,
        # haveBullet or needBurnWash either.  A boolean here can gate whether the game
        # reads the bytes that follow it, and BodyDamage.load is a single sequential
        # pass: flip one and every later read slides, until ReadString takes a garbage
        # length and the server throws
        #   IllegalArgumentException: newLimit > capacity
        # which costs the character.  This parser's picture of which flags are
        # conditional is a guess; only fields that are always present get touched, and
        # --heal must never change the blob's length.

    if move:
        here = struct.unpack_from(">3f", buf, POS)
        assert max(abs(a - b) for a, b in zip(here, xyz)) < 0.01, (
            "blob position %r does not match the row %r -- refusing to move" % (here, xyz))
        print("  [move] x %.1f -> %.1f   y %.1f -> %.1f"
              % (here[0], here[0] + move[0], here[1], here[1] + move[1]))
        struct.pack_into(">2f", buf, POS, here[0] + move[0], here[1] + move[1])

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
    assert len(out) == len(blob) + len(add), "blob length changed unexpectedly"
    assert not heal or len(out) == len(blob) + len(add), "--heal must not resize the blob"

    r2 = pzblob.locate(out)
    report("after ", r2)
    assert r2["end"] == len(out) == r["end"]
    for perk, lvl in skills.items():
        assert r2["perks"][perk] == (r["perks"][perk][0], lvl)
        assert r2["xp"][perk] == (r["xp"][perk][0], float(LEVEL_XP[lvl]))
    if heal:
        assert all(p["health"] == 100.0 for p in r2["parts"]), "a body part is not at 100"
        assert not any(p["cut"] or p["scratched"] or p["bleeding"] or p["deepWounded"]
                       or p["haveGlass"] for p in r2["parts"]), "a wound flag survived"
        assert not any(p[f] for p in r2["parts"] for f in
                       ("cutTime", "biteTime", "scratchTime", "bleedingTime",
                        "deepWoundTime")), "a wound timer survived"
    if move:
        assert struct.unpack_from(">2f", out, POS) == struct.unpack(
            ">2f", struct.pack(">2f", xyz[0] + move[0], xyz[1] + move[1]))
    assert r2["stats@"] == r["stats@"] and r2["bodyDamage@"] == r["bodyDamage@"]
    assert r2["stats"]["ZombieInfection"][1] == 0.0
    assert r2["stats"]["ZombieFever"][1] == 0.0
    assert r2["infectionTime"] == -1.0 and r2["infectionMortalityDuration"] == -1.0
    assert not any(p["infected"] or p["bitten"] or p["fakeInfected"] for p in r2["parts"])
    # --skill can append, so compare only the overlap
    n = min(len(blob), len(out))
    changed = sum(1 for i in range(n) if blob[i] != out[i])
    print("  [diff] %d of %d bytes changed%s"
          % (changed, n, ", +%d appended" % len(add) if add else ""))
    return out


def main():
    ap = argparse.ArgumentParser(
        description="Clear a Project Zomboid character's zombie infection.",
        epilog="Stop the game/server first -- it rewrites players.db on its save tick.")
    ap.add_argument("player", help="character name, or Steam/account username in multiplayer")
    ap.add_argument("mode", choices=sorted(TABLES),
                    help="local reads localPlayers, multiplayer reads networkPlayers")
    ap.add_argument("--db", default="players.db", help="path to players.db (default: ./players.db)")
    ap.add_argument("--skill", metavar="PERK=LEVEL", action="append", default=[],
                    type=skill_arg, help="also set PERK to LEVEL 1..%d (repeatable), "
                    "e.g. --skill Axe=10" % MAX_LEVEL)
    ap.add_argument("--revive", action="store_true",
                    help="also clear the row's isDead flag, so the character loads again")
    ap.add_argument("--heal", action="store_true",
                    help="also set every body part to 100 health and clear its wounds")
    ap.add_argument("--move", metavar="DX,DY",
                    type=lambda v: tuple(float(n) for n in v.split(",")),
                    help="also shift the character by DX,DY tiles (y grows south, north is -DY)")
    ap.add_argument("--health-only", action="store_true",
                    help="set every body part to 100 health and change NOTHING else -- no "
                         "infection clear, no wound clear, no boolean touched. Combine with "
                         "--revive and --items-from; refuses --heal/--skill/--move")
    ap.add_argument("--items-from", metavar="DB",
                    help="restore this character's descriptor, clothing and inventory from "
                         "their row in another players.db, keeping all progress in this one")
    ap.add_argument("--status", action="store_true",
                    help="just print what the blob says (position, health, wounds, stats, "
                         "perks, sha256) and exit -- patches nothing")
    ap.add_argument("-n", "--dry-run", action="store_true",
                    help="parse, patch and verify in memory, write nothing")
    args = ap.parse_args()

    if args.health_only and (args.heal or args.skill or args.move):
        sys.exit("--health-only writes only the health floats; drop --heal/--skill/--move")
    if not os.path.isfile(args.db):
        sys.exit("no such file: %s" % args.db)
    table, where, nparams = TABLES[args.mode]

    conn = sqlite3.connect(args.db)
    try:
        rows = conn.execute("SELECT id, name, worldversion, data, x, y, z, isDead FROM %s WHERE %s"
                            % (table, where), (args.player,) * nparams).fetchall()
    except sqlite3.OperationalError as e:
        sys.exit("%s: %s (wrong mode for this save?)" % (args.db, e))

    if not rows:
        known = [n for (n,) in conn.execute("SELECT name FROM %s" % table)]
        sys.exit("%r not found in %s.%s. Known: %s"
                 % (args.player, args.db, table, ", ".join(known) or "(empty)"))

    for _, name, wv, _, _, _, _, _ in rows:
        if wv != pzblob.WV:
            sys.exit("%s is worldversion %d; this parser only knows %d. Refusing -- a "
                     "mis-parse would get the character deleted." % (name, wv, pzblob.WV))

    donor = None
    if args.items_from:
        if not os.path.isfile(args.items_from):
            sys.exit("no such file: %s" % args.items_from)
        dconn = sqlite3.connect("file:%s?mode=ro" % args.items_from, uri=True)
        drows = dconn.execute("SELECT data, worldversion FROM %s WHERE %s" % (table, where),
                              (args.player,) * nparams).fetchall()
        dconn.close()
        if len(drows) != 1:
            sys.exit("--items-from: expected exactly one %r row in %s, got %d"
                     % (args.player, args.items_from, len(drows)))
        donor, dwv = bytes(drows[0][0]), drows[0][1]
        # the prefix layout is version-specific too, and nothing parses it -- a donor
        # from another version would splice in bytes no one has checked
        if dwv != pzblob.WV:
            sys.exit("--items-from: %s is worldversion %d, this one is %d. Refusing."
                     % (args.items_from, dwv, pzblob.WV))

    backed_up = False
    for rid, name, _, blob, x, y, z, dead in rows:
        print("%s id=%d (%d bytes) at %.1f,%.1f,%.1f  isDead=%s"
              % (name, rid, len(blob), x, y, z, dead))
        if args.status:
            status(blob, (x, y, z))
            continue
        if args.revive and not dead:
            print("  [revive] already alive, nothing to clear")
        if donor:
            blob = splice_items(blob, donor, (x, y, z))
        out = set_health(blob) if args.health_only else \
            cure(blob, args.skill, args.heal, args.move, (x, y, z))
        if args.dry_run:
            continue
        if not backed_up:
            backup = "%s.%s.bak" % (args.db, time.strftime("%Y%m%d-%H%M%S"))
            shutil.copyfile(args.db, backup)
            print("  [db] backup -> %s" % backup)
            backed_up = True
        sets, params = ["data=?"], [out]
        if args.move:                     # the row's own columns are what spawns you
            sets += ["x=?", "y=?"]
            params += list(struct.unpack_from(">2f", out, POS))
        if args.revive:
            sets.append("isDead=0")
        conn.execute("UPDATE %s SET %s WHERE id=?" % (table, ", ".join(sets)),
                     params + [rid])
        conn.commit()
        check, dead2 = conn.execute("SELECT data, isDead FROM %s WHERE id=?" % table,
                                    (rid,)).fetchone()
        assert check == out, "blob did not survive the sqlite round-trip"
        assert not (args.revive and dead2), "isDead is still set"
        pzblob.locate(check)
        print("  [db] written and re-parsed OK")
    conn.close()

    # A running server keeps players.db open and reuses its cached pages unless the
    # header's change counter differs from the one it saw last.  Our write lands one
    # step past the copy that was downloaded -- exactly the value a server that saved
    # once in the meantime already holds -- so the patch can sit in the file unseen.
    # Jump it far enough that no cached value can collide.
    if backed_up:
        with open(args.db, "r+b") as f:
            f.seek(24)
            cc = struct.unpack(">I", f.read(4))[0] + 1000
            for off in (24, 92):          # change counter, version-valid-for
                f.seek(off)
                f.write(struct.pack(">I", cc))
        ok, = sqlite3.connect(args.db).execute("PRAGMA integrity_check").fetchone()
        assert ok == "ok", "integrity_check after the header bump: %s" % ok
        print("  [db] change counter -> %d, integrity_check ok" % cc)

    if args.status:
        print("status only -- nothing written")
    elif args.dry_run:
        print("dry run -- nothing written")
    else:
        print("done")


if __name__ == "__main__":
    main()
