# pzcure

Clears a character's zombie infection in a Project Zomboid **Build 42** `players.db`,
for both local saves and dedicated servers. No dependencies, Python 3.8+.

The character keeps everything else — position, XP, traits, inventory, kills, wounds.
Only the infection state is touched.

## Usage

```
python pzcure.py PLAYER {local|multiplayer} [--db PATH] [--skill PERK=LEVEL]
                 [--revive] [--heal] [--move DX,DY] [--status] [-n|--dry-run]
```

| argument | meaning |
|---|---|
| `PLAYER` | in `local`, the character name (`Myles Whalen`). In `multiplayer`, the account username (`EndoidaBaiano`) or the character name — either matches. |
| `local` / `multiplayer` | which table to read: `localPlayers` or `networkPlayers`. |
| `--db PATH` | path to `players.db` (default: `./players.db`). |
| `--skill PERK=LEVEL` | also set `PERK` to `LEVEL` 1..10 (repeatable), e.g. `--skill Axe=10`. XP is set to that level's own total, so the perk does not jump a level the next time it earns a point. A perk the character has never levelled is appended to the perk list; the name must be one PZ itself wrote into the XP map, so `MetalWelding` works and `Welding` is refused. There is no `Agility` perk — that group is `Sprinting`, `Lightfoot`, `Nimble`, `Sneak`. |
| `--revive` | also clear the row's `isDead` flag. A dead character keeps its whole row — position, XP, kills — and the server just refuses to load it and hands out a new one; clearing the flag is what brings it back. Pair it with `--heal`: the blob is whatever the last save wrote, which may be a body that dies again on the next tick. |
| `--heal` | also set every body part to 100 health and clear its wounds (cut, scratch, bite, bleed, deep wound, glass) and their timers. `Pain` is derived from the body parts, so it drains on its own once they are clean. It deliberately leaves `bandaged`, `infectedWound`, `splint`, `stitched`, `haveBullet` and `needBurnWash` alone — see the warning below. A bandage on a healed limb is harmless. |
| `--move DX,DY` | also shift the character by `DX,DY` tiles (1 tile = 1 metre) and update the row's `x`/`y` columns to match. **`y` grows southward**, so 300 m north is `--move 0,-300`. `z` is untouched: move a character who is upstairs and they arrive upstairs of wherever they land. |
| `--items-from DB` | restore this character's descriptor, clothing and inventory from their row in another `players.db`, keeping *this* row's progress — skills, XP, hours survived, kills, body damage and position all stay put. Refuses unless the destination is empty-handed and wearing nothing: worn items and the two hands are stored as **indices into the inventory** being replaced, so a character holding something would end up pointing at the wrong item, or past the end of the list. Everything arrives loose in the main inventory, unequipped — re-equip in game. Both rows must be the same `worldversion`, since nothing parses the prefix and a version mismatch would splice in bytes no one has checked. |
| `--status` | print what the blob actually says and exit — patches nothing, ignores every other flag. Shows the blob's position next to the row's `x`/`y`/`z` (a `MISMATCH` there means the two disagree and `--move` will refuse), hours survived, kills, the full infection state, every body part that is hurt or wounded, non-zero stats, perk levels, and the size of the descriptor+inventory region ahead of `Stats` — a character who died and dropped everything has a few hundred bytes there where a live one has thousands. |
| `-n`, `--dry-run` | parse, patch and verify in memory, write nothing. Run this first. |

```bash
# single-player save
python pzcure.py "Myles Whalen" local --db ~/Zomboid/Saves/Apocalypse/2026-07-29_22-08-58/players.db -n
python pzcure.py "Myles Whalen" local --db ~/Zomboid/Saves/Apocalypse/2026-07-29_22-08-58/players.db

# dedicated server
python pzcure.py EndoidaBaiano multiplayer --db ~/Zomboid/Saves/Multiplayer/servertest/players.db

# what does the save actually say about this character?
python pzcure.py EndoidaBaiano multiplayer --status

# died and dropped everything: keep this save's progress, take the gear from an older one
python pzcure.py EndoidaBaiano multiplayer --revive --heal --items-from old/players.db -n
```

`--status` prints `Stats@N`, the size of the descriptor+inventory region. That is the quick
way to spot a stripped character: a few hundred bytes where a kitted one has thousands. It
is also how you find a donor worth restoring from — check `Stats@` on your old copies and
pick the fat one.

`--status` also prints the blob's `sha256`, which is how you tell whether a server really
read the file you uploaded: note it before the upload, then log in, download `players.db`
again and run `--status` once more. Same hash, and the server loaded your patch — anything
still wrong is happening in the world, not in the file. Different hash, and the server
overwrote you: it was running during the upload. See the warning below.

**Stop the game or server first.** Both rewrite `players.db` on their own save tick and
will overwrite your patch — or lose it — if they are running. Uploading over a *running*
server is worse than useless: it keeps the file open, keeps serving the rows it already
has cached, and answers the next login from those — the patch is in the file and the game
never sees it. Stop, upload, start.

Where `players.db` lives:

- local: `<Zomboid>/Saves/<GameMode>/<save name>/players.db`
- server: `<Zomboid>/Saves/Multiplayer/<servername>/players.db`

`<Zomboid>` is `C:\Users\<you>\Zomboid` on Windows, `~/Zomboid` on Linux.

## What it changes

| field | new value |
|---|---|
| `Stats.ZombieInfection`, `Stats.ZombieFever` | `0.0` |
| row `isDead` (with `--revive`) | `0` |
| `BodyDamage.infectionTime`, `infectionMortalityDuration` | `-1.0` (the "not infected" sentinel used by `RestoreToFullHealth`) |
| `BodyDamage.reduceFakeInfection` | `false` |
| per body part: `bitten`, `scratched`, `fakeInfected`, `infected` | `false` |
| per body part: `biteTime`, `scratchTime` | `0.0` |
| per body part with `--heal`: `health` | `100.0` |
| per body part with `--heal`: `cut`, `bleeding`, `deepWounded`, `haveGlass` | `false` |
| per body part with `--heal`: `cutTime`, `bleedingTime`, `deepWoundTime`, `additionalPain` | `0.0` |

Wound infection (`infectedWound` / `woundInfectionLevel`, the ordinary dirty-wound
kind) is left alone — that is not the zombie virus. `--heal` zeroes its level but does
not clear the flag.

### Never clear a body-part boolean

`BodyDamage.load` is one sequential pass, and some of a `BodyPart`'s booleans decide
whether the bytes after them are read at all — `bandaged` gates `bandageLife`,
`infectedWound` gates `woundInfectionLevel`, `splint` gates `splintFactor`, and this
parser's picture of which others are conditional is a guess, not a decompile. Clear one
of those flags and every later read slides by four bytes until `ReadString` takes a
garbage length and the server throws

```
java.lang.IllegalArgumentException: newLimit > capacity: (27331 > 13601)
        zombie.GameWindow$StringUTF.load(GameWindow.java:1441)
        zombie.characters.BodyDamage.BodyDamage.load(BodyDamage.java:222)
        zombie.savefile.ServerPlayerDB.serverLoadNetworkCharacter(...)
```

Deleting the gated float along with the flag does not save you either: `pzblob.locate`
will happily confirm the result parses to EOF, because it is validating *this* parser's
model of the format rather than the game's. It is a check on arithmetic, not on truth.
So `--heal` only ever writes floats and never flips a boolean, and it asserts the blob
length is unchanged. If you extend it, verify with a field-level diff that no boolean
moved — a heal that changes only float values cannot desync a sequential reader.

## Why it is so careful

`PlayerDB.loadNetworkPlayer` wraps `IsoPlayer.load` in a `try/catch` and, on any
exception, runs `DELETE FROM networkPlayers WHERE username=?`. A blob that is one byte
off is not an error you get to see: the row is deleted and the player is silently
offered a fresh character.

So `pzcure` never pattern-searches for bytes to flip. `pzblob.py` parses the whole
save blob from the `Stats` block to the last byte, and the tool:

1. brute-forces the `Stats` offset and requires exactly one candidate whose parse ends
   precisely at `len(blob)`;
2. patches only fixed-size fields, so the length cannot change — the exceptions are
   `--skill` appending a perk entry and `--items-from` swapping the whole prefix, which
   re-locate the layout afterwards and verify it;
3. re-parses the patched blob and asserts every value it meant to set, plus that the
   layout offsets are unmoved — or, where they had to move, that the half it did not
   mean to touch is byte-identical;
4. copies `players.db` to `players.db.<timestamp>.bak` before the first write;
5. re-reads the row after `COMMIT` and parses it once more.

Any failure aborts before the database is touched.

## Limitations

- **worldversion 249 only** (B42). The blob layout is version-specific; the tool reads
  the row's `worldversion` and refuses anything else rather than risk a mis-parse.
  Older saves (247 and below) need the offsets in `pzblob.py` adjusted for that version.
- Every matching row is patched — in multiplayer that means every character of that
  username in the save.
- The character must have been saved at least once; a player still connected has their
  live state in memory, and it will overwrite the file on the next save.

Back up the save anyway. `-n` first.
