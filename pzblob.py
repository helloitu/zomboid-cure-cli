"""Parser for the Project Zomboid networkPlayers.data blob (worldVersion 249, B42).

Derived from decompiled IsoPlayer / IsoGameCharacter / BodyDamage / Stats save+load.
Only parses from the Stats block onward -- everything before it (descriptor, visual,
inventory) is skipped by brute-forcing the Stats offset and requiring the parse to
land exactly on the end of the blob.
"""
import struct

WV = 249
STAT_NAMES = ["Anger", "Boredom", "Discomfort", "Endurance", "Fatigue", "Fitness",
              "FoodSickness", "Hunger", "Idleness", "Intoxication", "Morale",
              "NicotineWithdrawal", "Pain", "Panic", "Poison", "Sanity", "Sickness",
              "Stress", "Temperature", "Thirst", "Unhappiness", "Wetness",
              "ZombieFever", "ZombieInfection"]
BODY_PARTS = ["Hand_L", "Hand_R", "ForeArm_L", "ForeArm_R", "UpperArm_L", "UpperArm_R",
              "Torso_Upper", "Torso_Lower", "Head", "Neck", "Groin", "UpperLeg_L",
              "UpperLeg_R", "LowerLeg_L", "LowerLeg_R", "Foot_L", "Foot_R"]


class Bad(Exception):
    pass


class R:
    """java.nio.ByteBuffer reader (big-endian)."""

    def __init__(self, b, o=0):
        self.b, self.o = b, o

    def _take(self, n):
        if n < 0 or self.o + n > len(self.b):
            raise Bad("overrun")
        v = self.b[self.o:self.o + n]
        self.o += n
        return v

    def u8(self):
        return self._take(1)[0]

    def boolean(self):
        v = self._take(1)[0]
        if v > 1:
            raise Bad("bool=%d" % v)
        return v

    def short(self):
        return struct.unpack(">h", self._take(2))[0]

    def i32(self):
        return struct.unpack(">i", self._take(4))[0]

    def i64(self):
        return struct.unpack(">q", self._take(8))[0]

    def f32(self):
        v = struct.unpack(">f", self._take(4))[0]
        if v != v or abs(v) == float("inf"):
            raise Bad("nan/inf float")
        return v

    def f64(self):
        return struct.unpack(">d", self._take(8))[0]

    def string(self):
        n = self.short()
        if n <= 0:
            return ""
        return self._take(n).decode("utf-8", "replace")

    def count(self, cap=100000):
        n = self.i32()
        if not 0 <= n <= cap:
            raise Bad("count=%d" % n)
        return n


def _body_part(r, name, out):
    p = {"name": name}
    for f in ("cut", "bitten", "scratched", "bandaged", "bleeding", "deepWounded",
              "fakeInfected", "infected"):
        p[f + "@"] = r.o
        p[f] = r.boolean()
    p["health@"] = r.o
    p["health"] = r.f32()
    if not 0.0 <= p["health"] <= 100.0:
        raise Bad("health=%r" % p["health"])
    if p["bandaged"]:
        p["bandageLife@"] = r.o
        p["bandageLife"] = r.f32()
    p["infectedWound@"] = r.o
    p["infectedWound"] = r.boolean()
    if p["infectedWound"]:
        p["woundInfectionLevel@"] = r.o
        p["woundInfectionLevel"] = r.f32()
    for f in ("cutTime", "biteTime", "scratchTime", "bleedingTime", "alcoholLevel",
              "additionalPain", "deepWoundTime"):
        p[f + "@"] = r.o
        p[f] = r.f32()
    for f in ("haveGlass", "getBandageXp", "stitched"):
        p[f + "@"] = r.o
        p[f] = r.boolean()
    p["stitchTime@"] = r.o
    p["stitchTime"] = r.f32()
    p["getStitchXp"] = r.boolean()
    p["getSplintXp"] = r.boolean()
    p["fractureTime@"] = r.o
    p["fractureTime"] = r.f32()
    p["splint@"] = r.o
    p["splint"] = r.boolean()
    if p["splint"]:
        p["splintFactor@"] = r.o
        p["splintFactor"] = r.f32()
    p["haveBullet@"] = r.o
    p["haveBullet"] = r.boolean()
    p["burnTime@"] = r.o
    p["burnTime"] = r.f32()
    p["needBurnWash@"] = r.o
    p["needBurnWash"] = r.boolean()
    p["lastTimeBurnWash"] = r.f32()
    p["splintItem"] = r.string()
    p["bandageType"] = r.string()
    p["cutTime2"] = r.f32()
    p["wetness"] = r.f32()
    p["stiffness"] = r.f32()
    if WV >= 227:
        p["comfrey"] = r.f32()
        p["garlic"] = r.f32()
        p["plantain"] = r.f32()
    out.append(p)


def parse(buf, off):
    """Parse Stats -> end of blob. Returns values plus the byte offsets we patch."""
    r = R(buf, off)
    res = {"stats@": r.o, "stats": {}}
    for n in STAT_NAMES:
        res["stats"][n] = (r.o, r.f32())

    # ---- BodyDamage.load
    res["bodyDamage@"] = r.o
    parts = []
    for n in BODY_PARTS:
        _body_part(r, n, parts)
    res["parts"] = parts

    # BodyDamage.loadMainFields
    res["catchACold"] = r.f32()
    res["hasACold"] = r.boolean()
    res["coldStrength"] = r.f32()
    res["timeToSneezeOrCough"] = r.i32()
    res["reduceFakeInfection@"] = r.o
    res["reduceFakeInfection"] = r.boolean()
    res["healthFromFoodTimer"] = r.f32()
    res["painReduction"] = r.f32()
    res["coldReduction"] = r.f32()
    res["infectionTime@"] = r.o
    res["infectionTime"] = r.f32()
    res["infectionMortalityDuration@"] = r.o
    res["infectionMortalityDuration"] = r.f32()
    res["coldDamageStage"] = r.f32()

    if r.boolean():                       # Thermoregulator
        for _ in range(9):
            r.f32()
        for _ in range(r.count(64)):
            r.i32()
            for _ in range(9):
                r.f32()

    # ---- IsoGameCharacter.XP.load
    for _ in range(r.count()):            # characterTraits
        r.string()
    r.f32(); r.i32(); r.i32()             # totalXp, level, lastlevel
    res["xp"] = {}
    for _ in range(r.count()):            # xpMap
        n = r.string()
        res["xp"][n] = (r.o, r.f32())
    res["perks@"] = r.o                   # perkList: count, then name+level pairs
    res["perks"] = {}
    for _ in range(r.count()):
        n = r.string()
        res["perks"][n] = (r.o, r.i32())
    res["perksEnd"] = r.o
    for _ in range(r.count()):            # xpMapMultiplier
        r.string(); r.f32(); r.u8(); r.u8()

    r.i32(); r.i32()                      # left/right hand item index
    r.boolean()                           # onFire
    for _ in range(8):                    # depress/beta/pain/sleepingTablet effects
        r.f32()
    for _ in range(r.count()):            # readBooks
        r.string(); r.i32()
    r.f32()                               # reduceInfectionPower
    for _ in range(r.count()):            # knownRecipes
        r.string()
    r.i32()                               # lastHourSleeped
    for _ in range(3):                    # smoke / beard / hair timers
        r.f32()
    for _ in range(15):                   # cheat booleans (wv>=230 -> all present)
        r.boolean()
    for _ in range(r.count()):            # readLiterature
        r.string(); r.i32()
    for _ in range(r.count()):            # readPrintMedia
        r.string()
    r.i64()                               # lastAnimalPet
    for _ in range(r.count()):            # PlayerCheats
        r.u8()

    # ---- IsoPlayer.load
    res["hoursSurvived"] = r.f64()
    res["zombieKills"] = r.i32()
    # Worn items and the two hands are stored as indices *into the inventory*, which
    # lives back in the unparsed prefix -- so they are what couples the two halves.
    res["worn"] = []
    for _ in range(r.u8()):
        loc = r.string()
        res["worn"].append((loc, r.short()))
    res["primaryHand"] = r.short()
    res["secondaryHand"] = r.short()
    res["survivorKills"] = r.i32()
    for _ in range(5):                    # Nutrition
        r.f32()
    r.boolean()                           # allChatMuted
    r.string()                            # tagPrefix
    for _ in range(3):
        r.f32()                           # tag colour
    res["displayName"] = r.string()
    r.boolean(); r.boolean(); r.boolean()  # showTag, factionPvp, autoDrink
    r.u8()                                # extraInfoFlags
    if r.boolean():                       # vehicle
        r.f32(); r.f32(); r.u8(); r.boolean()
    for _ in range(r.count()):            # mechanicsItem
        r.i64(); r.i64()
    for _ in range(r.count()):            # Fitness.stiffnessIncMap
        r.string(); r.f32()
    for _ in range(r.count()):            # stiffnessTimerMap
        r.string(); r.i32()
    for _ in range(r.count()):            # regularityMap
        r.string(); r.f32()
    for _ in range(r.count()):            # bodypartToIncStiffness
        r.string()
    for _ in range(r.count()):            # exeTimer
        r.string(); r.i64()
    nb = r.short()                        # alreadyReadBook
    if nb < 0:
        raise Bad("alreadyReadBook=%d" % nb)
    for _ in range(nb):
        r.short()
    nm = r.short()                        # knownMediaLines
    if nm < 0:
        raise Bad("knownMediaLines=%d" % nm)
    for _ in range(nm):
        r.string()
    r.u8()                                # voiceType
    for _ in range(r.count()):            # craftHistory
        klen = r.count(1024)
        r._take(klen * 2)
        r.i32(); r.f64()

    res["end"] = r.o
    return res


def locate(buf):
    """Brute-force the Stats offset: the only one whose parse ends exactly at EOF."""
    hits = []
    for off in range(len(buf)):
        try:
            res = parse(buf, off)
        except (Bad, struct.error, IndexError):
            continue
        if res["end"] == len(buf):
            hits.append(res)
    if len(hits) != 1:
        raise Bad("expected exactly 1 layout match, got %d" % len(hits))
    return hits[0]
