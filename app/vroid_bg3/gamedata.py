"""Collects what an avatar needs from the player's own game files.

Nothing from the game is shipped with this app: the body skeleton and the
resource layouts (visual, material, texture, character visual, skeleton banks)
are read from the installed game, cached, and cloned when an avatar is built.
"""

import json
import os
import xml.etree.ElementTree as ET

from . import lsx

# Player body visuals (BG3 Modding Community wiki, "Body Meshes Reference").
BODY_TYPES = {
    "HUM_F": ("Human / Elf / Half-Elf / Drow - Body Type 1", "db6e5918-8514-4dcc-8363-e8fd3c50cce5"),
    "HUM_M": ("Human / Elf / Half-Elf / Drow - Body Type 2", "38cee76d-1a75-4419-9293-52e47fda65e9"),
    "HUM_FS": ("Human / Elf / Half-Elf / Drow - Body Type 3 (strong)", "9725b3db-6e40-054b-dc49-b8e479bc0cba"),
    "HUM_MS": ("Human / Elf / Half-Elf / Drow - Body Type 4 (strong)", "82ab6969-2889-4149-bd6f-c7922e320593"),
    "TIF_F": ("Tiefling - Body Type 1", "820ddd41-7946-f026-099f-7034983d50d2"),
    "TIF_M": ("Tiefling - Body Type 2", "9d618ae2-7993-5cea-bfea-887a010e2c2b"),
    "TIF_FS": ("Tiefling - Body Type 3 (strong)", "a89dc12f-f2d2-f66b-cb25-eebbaa429a25"),
    "TIF_MS": ("Tiefling - Body Type 4 (strong)", "19a26e1b-f24e-2ea4-5f48-24b15c49c10d"),
    "GTY_F": ("Githyanki - Female", "b7bfa2d3-4dad-d8a3-8639-9e3dddb97a00"),
    "GTY_M": ("Githyanki - Male", "e933d49d-9207-e9fc-819f-45db5b403a11"),
    "DWR_F": ("Dwarf - Female", "774a9359-3d67-4021-b32f-6c229d709741"),
    "DWR_M": ("Dwarf - Male", "a2883048-858d-2937-720d-795a83666532"),
    "HFL_F": ("Halfling - Female", "c50cc8ac-4e4c-9178-a19e-4969e6ccc55b"),
    "HFL_M": ("Halfling - Male", "3ddf6079-6af3-8391-6aa3-0d8582f4a396"),
    "GNO_F": ("Gnome - Female", "15c6cbdb-a29e-f1d6-79f4-0f9b69384789"),
    "GNO_M": ("Gnome - Male", "c59f89aa-584f-615d-84d9-1d89e98c3d30"),
    "DGB_F": ("Dragonborn - Female", "99911834-d7c2-481e-2eca-202587d6e3a8"),
    "DGB_M": ("Dragonborn - Male", "9e557ffd-9dd2-863b-876a-1648325850e5"),
    "HRC_F": ("Half-Orc - Female", "ecf0a1f3-1874-8f5c-dde4-40d57af42fe6"),
    "HRC_M": ("Half-Orc - Male", "0146aeba-f96d-9273-bb1c-0121453d9a8d"),
}

# Companions and other origin characters: (key, display name, character UUID, body type).
# The real list is read from the game's Origins.lsx when the game data is available
# (GameData.origins); this one is only used before that, e.g. when the program starts.
FALLBACK_ORIGINS = [
    ("Astarion", "Astarion", "c7c13742-bacd-460a-8f65-f864fe41f255", "HUM_M"),
    ("Gale", "Gale", "ad9af97d-75da-406a-ae13-7071c563f604", "HUM_M"),
    ("Karlach", "Karlach", "2c76687d-93a2-477b-8b18-8a14b549304c", "TIF_FS"),
    ("Laezel", "Lae'zel", "58a69333-40bf-8358-1d17-fff240d7fb12", "GTY_F"),
    ("ShadowHeart", "Shadowheart", "3ed74f06-3c60-42dc-83f6-f034cb47c679", "HUM_F"),
    ("Wyll", "Wyll", "c774d764-4a17-48dc-b470-32ace9ce447d", "HUM_M"),
]
ORIGIN_DISPLAY = {"ShadowHeart": "Shadowheart", "Laezel": "Lae'zel"}
NOT_A_CHARACTER = ("Generic", "DarkUrge", "Custom")   # these are the player's own character
RACE_PREFIX = {"human": "HUM", "elf": "HUM", "halfelf": "HUM", "drow": "HUM", "tiefling": "TIF",
               "githyanki": "GTY", "dwarf": "DWR", "halfling": "HFL", "gnome": "GNO", "dragonborn": "DGB",
               "halforc": "HRC"}
ORIGIN_PAKS = ("Shared.pak", "SharedDev.pak", "Gustav.pak", "GustavX.pak", "GustavDev.pak")

BANK_PAKS = ("Shared.pak", "SharedDev.pak")
MODEL_PAKS = ("Models.pak", "Shared.pak", "SharedDev.pak", "Gustav.pak", "GustavDev.pak")
BANK_REGIONS = ("VisualBank", "MaterialBank", "TextureBank", "CharacterVisualBank", "SkeletonBank")
CACHE_VERSION = 3


def known_characters(cache_dir):
    """Origin characters for the program's list: from the game (once read), else the built-in list."""
    path = os.path.join(cache_dir, "origins.json")
    try:
        with open(path, encoding="utf-8") as f:
            found = json.load(f)["Origins"]
        if found:
            return found
    except (OSError, ValueError, KeyError):
        pass
    return [{"Key": k, "Name": n, "Uuid": u, "BodyType": b} for k, n, u, b in FALLBACK_ORIGINS]


class GameDataError(Exception):
    pass


class GameData:
    def __init__(self, divine, game_dir, cache_dir, log=print):
        self.divine = divine
        self.data_dir = os.path.join(game_dir, "Data")
        self.cache = cache_dir
        self.log = log
        os.makedirs(cache_dir, exist_ok=True)
        self.index_path = os.path.join(cache_dir, "index.json")
        self.index = None

    # ------------------------------------------------------------------ banks
    def _pak(self, name):
        p = os.path.join(self.data_dir, name)
        return p if os.path.isfile(p) else None

    def _game_stamp(self):
        stamp = []
        for name in BANK_PAKS:
            p = self._pak(name)
            if p:
                st = os.stat(p)
                stamp.append([name, st.st_size, int(st.st_mtime)])
        return stamp

    def ensure_index(self):
        if self.index is not None:
            return self.index
        if os.path.isfile(self.index_path):
            with open(self.index_path, encoding="utf-8") as f:
                idx = json.load(f)
            if idx.get("Version") == CACHE_VERSION and idx.get("Stamp") == self._game_stamp():
                self.index = idx
                return idx
        self.index = self._build_index()
        with open(self.index_path, "w", encoding="utf-8") as f:
            json.dump(self.index, f)
        return self.index

    def _build_index(self):
        lsf_dir = os.path.join(self.cache, "lsf")
        lsx_dir = os.path.join(self.cache, "lsx")
        found_any = False
        for name in BANK_PAKS:
            pak = self._pak(name)
            if not pak:
                continue
            found_any = True
            self.log("Extracting resource banks from %s (first build only, takes a few minutes)..." % name)
            self.divine.extract(pak, os.path.join(lsf_dir, name), "*Content/*_merged.lsf")
        if not found_any:
            raise GameDataError("Shared.pak was not found in " + self.data_dir)
        self.log("Converting resource banks...")
        self.divine.run("-a", "convert-resources", "-s", lsf_dir, "-d", lsx_dir, "-i", "lsf", "-o", "lsx")

        idx = {"Version": CACHE_VERSION, "Stamp": self._game_stamp(), "Resources": {}, "Names": {},
               "CharacterVisualsByBase": {}}
        for base, _dirs, files in os.walk(lsx_dir):
            for fname in files:
                if not fname.lower().endswith(".lsx"):
                    continue
                path = os.path.join(base, fname)
                try:
                    self._index_file(path, idx)
                except ET.ParseError:
                    self.log("Skipping unreadable " + path)
        self.log("Indexed %d resources" % len(idx["Resources"]))
        return idx

    @staticmethod
    def _index_file(path, idx):
        region = None
        depth_stack = []
        for event, el in ET.iterparse(path, events=("start", "end")):
            if event == "start":
                if el.tag == "region":
                    region = el.get("id")
                if el.tag == "node":
                    depth_stack.append(el.get("id"))
                continue
            if el.tag == "node":
                depth_stack.pop()
                if region in BANK_REGIONS and el.get("id") == "Resource" and len(depth_stack) == 1:
                    rid = lsx.attr(el, "ID")
                    if rid:
                        idx["Resources"][rid] = [region, path]
                        name = lsx.attr(el, "Name")
                        if name:
                            idx["Names"].setdefault(region + ":" + name, rid)
                        if region == "CharacterVisualBank":
                            basev = lsx.attr(el, "BaseVisual")
                            if basev:
                                idx["CharacterVisualsByBase"].setdefault(basev, []).append(rid)
                    el.clear()
            elif el.tag == "region":
                region = None

    def resource(self, rid):
        """Full XML node of a resource, or None."""
        idx = self.ensure_index()
        entry = idx["Resources"].get(rid)
        if not entry:
            return None
        region, path = entry
        root = lsx.parse(path)
        for res in lsx.bank_resources(root, region):
            if lsx.attr(res, "ID") == rid:
                return res
        return None

    def find_by_name(self, region, name):
        return self.ensure_index()["Names"].get(region + ":" + name)

    def search_names(self, region, needle):
        needle = needle.lower()
        return [(k.split(":", 1)[1], v) for k, v in self.ensure_index()["Names"].items()
                if k.startswith(region + ":") and needle in k.lower()]

    # ------------------------------------------------------------------ files
    def extract_file(self, packaged_path, dest_dir):
        """Extract one file (by its path inside the game packages); returns the local path."""
        local = os.path.join(dest_dir, packaged_path.replace("/", os.sep))
        if os.path.isfile(local):
            return local
        expr = "*" + packaged_path.replace("\\", "/").split("/")[-1]
        for name in MODEL_PAKS:
            pak = self._pak(name)
            if not pak:
                continue
            listing = self.divine.list_package(pak, expr)
            for f in listing:
                if f.replace("\\", "/").lower().endswith(packaged_path.replace("\\", "/").lower()):
                    self.divine.extract(pak, dest_dir, "*" + packaged_path.replace("\\", "/").split("/", 1)[-1])
                    for cand in (local, os.path.join(dest_dir, f.replace("/", os.sep))):
                        if os.path.isfile(cand):
                            return cand
        raise GameDataError("Could not find %s in the game packages" % packaged_path)

    # ------------------------------------------------------------------ characters
    def origins(self):
        """Origin characters from the game's Origins.lsx files:
        list of {"Key", "Name", "Uuid", "BodyType"}; empty if they could not be read."""
        out_path = os.path.join(self.cache, "origins.json")
        stamp = []
        for name in ORIGIN_PAKS:
            p = self._pak(name)
            if p:
                st = os.stat(p)
                stamp.append([name, st.st_size, int(st.st_mtime)])
        if os.path.isfile(out_path):
            with open(out_path, encoding="utf-8") as f:
                data = json.load(f)
            if data.get("Stamp") == stamp:
                return data["Origins"]
        work = os.path.join(self.cache, "origins")
        races, origins = {}, []
        for name in ORIGIN_PAKS:
            pak = self._pak(name)
            if not pak:
                continue
            dest = os.path.join(work, name)
            for expr in ("*Origins/Origins.ls*", "*Races/Races.ls*"):
                try:
                    self.divine.extract(pak, dest, expr)
                except Exception as e:  # a pack without these files is fine
                    self.log("Note: %s: %s" % (name, str(e).splitlines()[0] if str(e) else e))
        for base, _dirs, files in os.walk(work):
            for fn in sorted(files):
                path = os.path.join(base, fn)
                if fn.lower().endswith(".lsf"):
                    lsx_path = path[:-4] + ".lsx"
                    try:
                        self.divine.convert_resource(path, lsx_path)
                    except Exception:
                        continue
                    path, fn = lsx_path, fn[:-4] + ".lsx"
                elif not fn.lower().endswith(".lsx"):
                    continue
                try:
                    root = lsx.parse(path)
                except ET.ParseError:
                    continue
                for node in root.iter("node"):
                    nid = node.get("id")
                    if nid == "Race":
                        races[lsx.attr(node, "UUID") or ""] = (lsx.attr(node, "Name") or "",
                                                              lsx.attr(node, "ParentGuid") or "")
                    elif nid == "Origin":
                        origins.append({a.get("id"): a.get("value") for a in node.findall("attribute")})

        def race_name(rid, depth=0):
            name, parent = races.get(rid, ("", ""))
            if parent and parent in races and depth < 4 and name.lower().replace("-", "").replace("_", "") \
                    not in RACE_PREFIX:
                return race_name(parent, depth + 1)
            return name

        result, seen = [], set()
        for o in origins:
            key, uid = o.get("Name") or "", (o.get("GlobalTemplate") or "").strip()
            if not key or not uid or key in NOT_A_CHARACTER or uid in seen:
                continue
            race = race_name(o.get("RaceUUID") or "").lower().replace("-", "").replace("_", "").replace(" ", "")
            prefix = RACE_PREFIX.get(race)
            if prefix is None:
                continue
            female = str(o.get("BodyType", "0")) == "1"
            strong = str(o.get("BodyShape", "0")) == "1"
            body = "%s_%s%s" % (prefix, "F" if female else "M", "S" if strong else "")
            if body not in BODY_TYPES:
                body = "%s_%s" % (prefix, "F" if female else "M")
            if body not in BODY_TYPES:
                continue
            seen.add(uid)
            result.append({"Key": key, "Name": ORIGIN_DISPLAY.get(key, key), "Uuid": uid, "BodyType": body})
        result.sort(key=lambda r: r["Name"].lower())
        if result:
            with open(out_path, "w", encoding="utf-8") as f:
                json.dump({"Stamp": stamp, "Origins": result}, f, indent=1)
        return result

    # ------------------------------------------------------------------ appearance
    def appearance_visuals(self):
        """The game's character-creation appearance visuals (the heads, hair, beards... a
        character's look is assembled from): (parsed file of the first source, [nodes])."""
        work = os.path.join(self.cache, "appearance")
        expr = "*CharacterCreation/CharacterCreationAppearanceVisuals.ls*"
        if not os.path.isdir(work):
            for name in ORIGIN_PAKS:
                pak = self._pak(name)
                if pak:
                    try:
                        self.divine.extract(pak, os.path.join(work, name), expr)
                    except Exception as e:  # a pack without the file is fine
                        self.log("Note: %s: %s" % (name, str(e).splitlines()[0] if str(e) else e))
        first, nodes = None, []
        for base, _dirs, files in sorted(os.walk(work)):
            for fn in sorted(files):
                path = os.path.join(base, fn)
                if fn.lower().endswith(".lsf"):
                    lsx_path = path[:-4] + ".lsx"
                    if not os.path.isfile(lsx_path):
                        try:
                            self.divine.convert_resource(path, lsx_path)
                        except Exception:
                            continue
                    path = lsx_path
                elif not fn.lower().endswith(".lsx") or os.path.isfile(path[:-4] + ".lsf"):
                    continue
                try:
                    root = lsx.parse(path)
                except ET.ParseError:
                    continue
                found = [n for n in root.iter("node") if lsx.attr(n, "SlotName") is not None
                         and lsx.attr(n, "VisualResource") is not None]
                if found and first is None:
                    first = root
                nodes += found
        return first, nodes

    # ------------------------------------------------------------------ body type
    def body_type(self, key):
        """Everything needed for one body type (cached as body.json + body.glb)."""
        if key not in BODY_TYPES:
            raise GameDataError("Unknown body type " + key)
        out_dir = os.path.join(self.cache, "body", key)
        info_path = os.path.join(out_dir, "body.json")
        if os.path.isfile(info_path):
            with open(info_path, encoding="utf-8") as f:
                info = json.load(f)
            if os.path.isfile(info.get("Glb", "")) and info.get("Version") == 2:
                return info
        os.makedirs(out_dir, exist_ok=True)
        body_id = BODY_TYPES[key][1]
        body = self.resource(body_id)
        if body is None:
            raise GameDataError("Body visual %s (%s) was not found in the game data" % (key, body_id))
        source = lsx.attr(body, "SourceFile")
        gr2 = self.extract_file(source, os.path.join(out_dir, "files"))
        glb = os.path.join(out_dir, key + "_body.glb")
        self.divine.gr2_to_glb(gr2, glb)

        materials = []
        for obj in lsx.children(body, "Objects"):
            mid = lsx.attr(obj, "MaterialID")
            if mid and mid not in materials:
                materials.append(mid)

        # A head of the same body type gives the real crown height and face bone layout.
        head_glb = ""
        prefix = key + "_NKD_Head"
        heads = sorted(self.search_names("VisualBank", prefix))
        head_visual = heads[0][1] if heads else ""
        if heads:
            head = self.resource(heads[0][1])
            try:
                hgr2 = self.extract_file(lsx.attr(head, "SourceFile"), os.path.join(out_dir, "files"))
                head_glb = os.path.join(out_dir, key + "_head.glb")
                self.divine.gr2_to_glb(hgr2, head_glb)
            except Exception as e:  # optional
                self.log("Head not available (%s); height will be estimated" % e)
                head_glb = ""

        # Hair visual: donor for alpha-tested materials
        hair_material = ""
        for _name, rid in sorted(self.search_names("VisualBank", key + "_Hair"))[:5]:
            hres = self.resource(rid)
            for obj in lsx.children(hres, "Objects") if hres is not None else []:
                hair_material = lsx.attr(obj, "MaterialID") or ""
                if hair_material:
                    break
            if hair_material:
                break

        cvs = self.ensure_index()["CharacterVisualsByBase"].get(body_id, [])
        info = {
            "Version": 2, "HeadVisual": head_visual,
            "Key": key, "BodyVisual": body_id, "SourceFile": source, "Glb": glb, "HeadGlb": head_glb,
            "SkeletonResource": lsx.attr(body, "SkeletonResource") or "",
            "Materials": materials, "HairMaterial": hair_material,
            "CharacterVisuals": cvs,
        }
        with open(info_path, "w", encoding="utf-8") as f:
            json.dump(info, f, indent=1)
        return info

    def donor_character_visual(self, info):
        """The simplest character visual built on this body (fewest slots)."""
        best, best_slots = None, 1 << 30
        for cid in info.get("CharacterVisuals", []):
            res = self.resource(cid)
            if res is None:
                continue
            n = len(lsx.children(res, "Slots"))
            if n < best_slots:
                best, best_slots = res, n
        return best
