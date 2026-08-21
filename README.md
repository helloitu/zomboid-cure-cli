# pzcure

Clears a character's zombie infection in a Project Zomboid **Build 42** `players.db`,
for both local saves and dedicated servers. No dependencies, Python 3.8+.

The character keeps everything else — position, XP, traits, inventory, kills, wounds.
Only the infection state is touched.

## Usage

```
python pzcure.py PLAYER {local|multiplayer} [--db PATH] [-n|--dry-run]
```

| argument | meaning |
|---|---|
| `PLAYER` | in `local`, the character name (`Myles Whalen`). In `multiplayer`, the account username (`EndoidaBaiano`) or the character name — either matches. |
| `local` / `multiplayer` | which table to read: `localPlayers` or `networkPlayers`. |
| `--db PATH` | path to `players.db` (default: `./players.db`). |
| `-n`, `--dry-run` | parse, patch and verify in memory, write nothing. Run this first. |

```bash
# single-player save
python pzcure.py "Myles Whalen" local --db ~/Zomboid/Saves/Apocalypse/2026-07-29_22-08-58/players.db -n
python pzcure.py "Myles Whalen" local --db ~/Zomboid/Saves/Apocalypse/2026-07-29_22-08-58/players.db

# dedicated server
python pzcure.py EndoidaBaiano multiplayer --db ~/Zomboid/Saves/Multiplayer/servertest/players.db
```

**Stop the game or server first.** Both rewrite `players.db` on their own save tick and
will overwrite your patch — or lose it — if they are running.

Where `players.db` lives:

- local: `<Zomboid>/Saves/<GameMode>/<save name>/players.db`
- server: `<Zomboid>/Saves/Multiplayer/<servername>/players.db`

`<Zomboid>` is `C:\Users\<you>\Zomboid` on Windows, `~/Zomboid` on Linux.

## What it changes

| field | new value |
|---|---|
| `Stats.ZombieInfection`, `Stats.ZombieFever` | `0.0` |
| `BodyDamage.infectionTime`, `infectionMortalityDuration` | `-1.0` (the "not infected" sentinel used by `RestoreToFullHealth`) |
| `BodyDamage.reduceFakeInfection` | `false` |
| per body part: `bitten`, `scratched`, `fakeInfected`, `infected` | `false` |
| per body part: `biteTime`, `scratchTime` | `0.0` |

Wound infection (`infectedWound` / `woundInfectionLevel`, the ordinary dirty-wound
kind) and body-part health are left alone — that is not the zombie virus.

## Why it is so careful

`PlayerDB.loadNetworkPlayer` wraps `IsoPlayer.load` in a `try/catch` and, on any
exception, runs `DELETE FROM networkPlayers WHERE username=?`. A blob that is one byte
off is not an error you get to see: the row is deleted and the player is silently
offered a fresh character.

So `pzcure` never pattern-searches for bytes to flip. `pzblob.py` parses the whole
save blob from the `Stats` block to the last byte, and the tool:

1. brute-forces the `Stats` offset and requires exactly one candidate whose parse ends
   precisely at `len(blob)`;
2. patches only fixed-size fields, so the length cannot change;
3. re-parses the patched blob and asserts every value it meant to set, plus that the
   layout offsets are unmoved;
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
