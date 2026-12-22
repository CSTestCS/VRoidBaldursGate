"""Simulation tests for the runtime Script Extender mod.

Runs the real Lua files in two embedded Lua 5.4 states (server and client) with
a mocked `Ext`/`Osi` API and an in-memory network between them, then checks:
  * avatar discovery from a pack descriptor
  * assignment -> visual swap on the server, with client verification
  * fallback to the second swap method when the first one does not show meshes
  * only the assigned character changes, even when characters share a template
  * repair of characters that show an avatar they were not given
  * equipment changes switching outfit-part combinations
  * subtitle lines -> blend-shape weights on the avatar face
Requires: pip install lupa
"""
import json
import os
import sys
import unittest

from lupa import lua54

ROOT = os.path.join(os.path.dirname(__file__), "..", "runtime_mod", "VRoidAvatars", "Mods",
                    "VRoidAvatars", "ScriptExtender", "Lua")

AVATAR = {
    "Format": 1, "Id": "Test_1234", "Name": "Test", "BodyType": "HUM_F",
    "ModelPrefix": "VRoid_Test_1234",
    "OptionalParts": [
        {"Id": "Tops", "Label": "Tops", "DefaultSlot": "Breast", "DefaultShowWhen": "Equipped"},
        {"Id": "Shoes", "Label": "Shoes", "DefaultSlot": "Boots", "DefaultShowWhen": "Equipped"},
    ],
    "Combos": {str(m): {"Appearance": ["ap-base"] + (["ap-tops"] if m & 1 else []) + (["ap-shoes"] if m & 2 else [])}
               for m in range(4)},
    "Visuals": ["vis-avatar"],
    "Appearance": ["ap-base", "ap-shoes", "ap-tops"],
    "Slots": ["Beard", "Hair", "Head"],
    "Legacy": ["cv-%d" % m for m in range(4)] + ["tp-%d" % m for m in range(4)],
    "EquipmentRace": None,
    "Expressions": {
        "aa": [{"Shape": "Fcl_MTH_A", "Weight": 1}], "ih": [{"Shape": "Fcl_MTH_I", "Weight": 1}],
        "ou": [{"Shape": "Fcl_MTH_U", "Weight": 1}], "ee": [{"Shape": "Fcl_MTH_E", "Weight": 1}],
        "oh": [{"Shape": "Fcl_MTH_O", "Weight": 1}], "happy": [{"Shape": "Fcl_ALL_Joy", "Weight": 1}],
        "angry": [{"Shape": "Fcl_ALL_Angry", "Weight": 1}], "sad": [{"Shape": "Fcl_ALL_Sorrow", "Weight": 1}],
        "surprised": [{"Shape": "Fcl_ALL_Surprised", "Weight": 1}],
        "relaxed": [{"Shape": "Fcl_ALL_Fun", "Weight": 1}], "blink": [{"Shape": "Fcl_EYE_Close", "Weight": 1}],
    },
}

# character-creation appearance visuals: the character's own head and hair, the avatar's parts
APPEARANCE_SLOTS = {"head": "Head", "hair": "Hair", "earring": "Piercing",
                    "ap-base": "Head", "ap-tops": "Hair", "ap-shoes": "Beard"}

CHAR = "S_Player_ShadowHeart_3ed74f06-3c60-42dc-83f6-f034cb47c679"
CHAR_ID = "3ed74f06-3c60-42dc-83f6-f034cb47c679"
OTHER_ID = "0b54d2d6-1a3e-4c2a-9f15-2d3a3f1c0a11"   # an NPC of the same race and body type

MOCK = r"""
local py = ...
Ext = {}
Ext.Utils = { Print = function(s) py.log(s) end, PrintWarning = function(s) py.log(s) end,
              MonotonicTime = function() return py.now() end }
Ext.Json = { Parse = function(s) return py.json_parse(s) end,
             Stringify = function(v, o) return py.json_stringify(v) end }
Ext.IO = { LoadFile = function(p, ctx) return py.load_file(p, ctx) end,
           SaveFile = function(p, c) py.save_file(p, c) return true end }
local function event() return { Subscribe = function(self, fn) py.subscribe(self.__name, fn) end } end
Ext.Events = setmetatable({}, { __index = function(t, k) local e = event(); e.__name = k; rawset(t, k, e); return e end })
Ext.Mod = { GetLoadOrder = function() return { "avatar-mod-uuid" } end,
            GetMod = function(u) return { Info = { Directory = "VRoidAvatar_Test", Name = "x" } } end }
Ext.Vars = { RegisterModVariable = function() end, GetModVariables = function() return py.modvars end }
Ext.Osiris = { RegisterListener = function(name, arity, when, fn) py.osiris_listener(name, fn) end }
Ext.RegisterConsoleCommand = function() end
Ext.Timer = { WaitFor = function(ms, fn) py.timer(ms, fn) end }
Ext.IsServer = function() return py.is_server end
Ext.Net = { CreateChannel = function(mod, name) return py.channel(name) end }
Ext.Entity = { Get = function(u) return py.entity(u) end,
               GetAllEntitiesWithComponent = function(c) return py.all_entities(c) end }
Ext.Template = { GetRootTemplate = function(id) return py.root_template(id) end,
                 GetLocalTemplate = function(id) return nil end }
Ext.UI = { GetRoot = function() return py.ui_root() end }
Ext.StaticData = { Get = function(id, kind) return py.static_data(id, kind) end }
Ext.IMGUI = nil
Osi = setmetatable({}, { __index = function(t, k) return function(...) return py.osi(k, ...) end end })
Osi.DB_Players = { Get = function() return py.db_players() end }
Osi.DB_Origins = { Get = function() return py.db_origins() end }
Osi.DB_Avatars = { Get = function() return py.db_avatars() end }
Ext.Loca = { GetTranslatedString = function(h) return "Shadowheart" end }
local base = py.root
function Ext.Require(path)
    local chunk, err = loadfile(base .. "/" .. path)
    if not chunk then error(err) end
    chunk()
end
"""


class Env:
    def __init__(self):
        self.time = 0
        self.timers = []
        self.channels = {"server": {}, "client": {}}
        self.files = {"Mods/VRoidAvatar_Test/VRoidAvatar.json": json.dumps(AVATAR)}
        self.saved = {}
        self.logs = []
        self.equipped = {}
        self.osiris = {"server": {}}
        self.events = {"server": {}, "client": {}}
        self.weights = {}
        self.ui_text = None
        self.server_entity = None
        self.method_works = {"Appearance": True}
        self.cache_mode = "private"
        self.message_boxes = []
        self.db_avatars = [OTHER_ID]
        self.origins = {}        # uuid -> Origin component value ("Generic", "ShadowHeart", ...)
        self.avatar_tags = set()  # uuids with the Avatar tag component (main characters)
        self.entities = {}

    # ---- runtime setup
    def make_runtime(self, side):
        lua = lua54.LuaRuntime(unpack_returned_tuples=True)
        env = self
        is_server = side == "server"

        class Py:
            root = ROOT
            modvars = lua.table_from({})

            def log(_, s):
                env.logs.append("[%s] %s" % (side, s))

            def now(_):
                return env.time

            def json_parse(_, s):
                return env.to_lua(lua, json.loads(s))

            def json_stringify(_, v):
                return json.dumps(env.from_lua(v))

            def load_file(_, p, ctx=None):
                if p in env.files:
                    return env.files[p]
                return env.saved.get(p)

            def save_file(_, p, c):
                env.saved[p] = c

            def subscribe(_, name, fn):
                env.events[side].setdefault(name, []).append(fn)

            def osiris_listener(_, name, fn):
                if is_server:
                    env.osiris["server"].setdefault(name, []).append(fn)

            def timer(_, ms, fn):
                env.timers.append((env.time + ms, fn))

            def channel(_, name):
                return env.make_channel(lua, side, name)

            def entity(_, u):
                return env.server_entity_for(lua, u) if is_server else env.client_entity_for(lua, u)

            def all_entities(_, c):
                env.ensure_entities(lua)
                return lua.table_from(list(env.entities.values()))

            def root_template(_, id_):
                env.ensure_entities(lua)
                return env.root if id_ == env.root.Id else None

            def ui_root(_):
                return env.ui_root(lua)

            def static_data(_, id_, kind):
                slot = APPEARANCE_SLOTS.get(id_)
                return lua.table_from({"SlotName": slot}) if slot and kind == "CharacterCreationAppearanceVisual" else None

            def osi(_, name, *args):
                if name == "OpenMessageBox":
                    env.message_boxes.append(args[1])
                    return None
                if name == "GetEquippedItem":
                    return "item" if env.equipped.get(args[1]) else None
                if name == "GetHitpointsPercentage":
                    return 100
                return 0

            def db_players(_):
                return lua.table_from([lua.table_from([CHAR]), lua.table_from([OTHER_ID])])

            def db_origins(_):
                return lua.table_from([lua.table_from([CHAR])])

            def db_avatars(_):   # the player's own character (Tav) is the main character
                return lua.table_from([lua.table_from([u]) for u in env.db_avatars])

        Py.is_server = is_server
        lua.execute(MOCK, Py())
        boot = "BootstrapServer.lua" if is_server else "BootstrapClient.lua"
        lua.globals().Ext.Require(boot)
        return lua

    # ---- conversion helpers
    def to_lua(self, lua, v):
        if isinstance(v, dict):
            return lua.table_from({k: self.to_lua(lua, x) for k, x in v.items() if x is not None})
        if isinstance(v, list):
            return lua.table_from([self.to_lua(lua, x) for x in v])
        return v

    def from_lua(self, v):
        if lua54.lua_type(v) == "table":
            keys = list(v.keys())
            if keys and all(isinstance(k, int) for k in keys) and sorted(keys) == list(range(1, len(keys) + 1)):
                return [self.from_lua(v[k]) for k in sorted(keys)]
            return {str(k): self.from_lua(v[k]) for k in keys}
        if lua54.lua_type(v) == "function":
            return None
        return v

    # ---- network
    def make_channel(self, lua, side, name):
        env = self

        class Channel:
            def SetHandler(_, fn):
                env.channels[side][name] = fn

            def SendToServer(_, data):
                env.deliver("server", name, data)

            def Broadcast(_, data):
                env.deliver("client", name, data)

        return Channel()

    def deliver(self, to, name, data):
        payload = json.dumps(self.from_lua(data))
        self.timers.append((self.time, lambda: self._dispatch(to, name, payload)))

    def _dispatch(self, to, name, payload):
        fn = self.channels[to].get(name)
        if fn is not None:
            rt = self.server if to == "server" else self.client
            fn(self.to_lua(rt, json.loads(payload)), 1)

    # ---- entities
    # Two characters (Shadowheart and an NPC) that both use the same template, the
    # way many characters of one race and body type share a root template in BG3.
    def make_template(self, lua, id_, storage, cv="orig-cv", race="orig-race", name="root-hum-f"):
        return lua.table_from({"Id": id_, "TemplateName": name, "TemplateStorageType": storage,
                               "CharacterVisualResourceID": cv, "EquipmentRace": race})

    def ensure_entities(self, lua):
        if self.server_entity is not None:
            return
        env = self
        self.root = self.make_template(lua, "root-hum-f", "RootTemplate", name="")
        # cache_mode "private": CreateCacheTemplate makes a new copy (root templates)
        # cache_mode "shared": it returns a cache template other characters also use
        self.shared = self.make_template(lua, "shared-cache", "CacheTemplate")
        start = self.shared if self.cache_mode == "shared" else self.root
        self.entities = {}
        for uid in (CHAR_ID, OTHER_ID):
            ent = lua.eval("{}")
            sc = lua.table_from({"Template": start})

            def create_cache(sc_, sc=sc, uid=uid):
                t = sc.Template
                if env.cache_mode == "private" and t.TemplateStorageType == "RootTemplate":
                    t = env.make_template(lua, "private-" + uid, "CacheTemplate",
                                          t.CharacterVisualResourceID, t.EquipmentRace, t.Id)
                    sc.Template = t
                return t

            sc.CreateCacheTemplate = create_cache
            ent.ServerCharacter = sc
            ent.Uuid = lua.table_from({"EntityUuid": uid})
            ent.GameObjectVisual = lua.table_from({"RootTemplateId": "root-hum-f"})
            if uid in self.origins:
                ent.Origin = lua.table_from({"Origin": self.origins[uid]})
            if uid in self.avatar_tags:
                ent.Avatar = lua.table_from({})

            ent.CharacterCreationAppearance = lua.eval(
                "{ Visuals = {'head','hair','earring'}, Elements = {}, SkinColor = 'skin-1' }")

            def create_component(self_, name, ent=ent):
                ent[name] = lua.eval("{ Visual = { Visuals = {}, Elements = {} } }")

            def remove_component(self_, name, ent=ent):
                ent[name] = None

            ent.CreateComponent = create_component
            ent.RemoveComponent = remove_component
            ent.Replicate = lambda self_, name: env.logs.append("replicate " + name)
            self.entities[uid] = ent
        self.server_entity = self.entities[CHAR_ID]

    def server_entity_for(self, lua, uuid):
        self.ensure_entities(lua)
        return self.entities.get(uuid[-36:])

    def override(self, uid=CHAR_ID):
        e = self.entities[uid]
        if e.AppearanceOverride is None:
            return None
        return list(self.from_lua(e.AppearanceOverride.Visual.Visuals) or [])

    @property
    def template(self):
        return self.server_entity.ServerCharacter.Template

    def visible_prefix(self, uid=CHAR_ID):
        if self.server_entity is None:
            return False
        e = self.entities[uid]
        if e.AppearanceOverride is not None and "ap-base" in self.override(uid) and self.method_works["Appearance"]:
            return True
        return False

    def client_entity_for(self, lua, uuid):
        env = self
        visible = self.visible_prefix(uuid[-36:])
        key = (uuid[-36:], visible)
        cache = self.__dict__.setdefault("_client_entities", {})
        if key in cache:
            return cache[key]
        name = "VRoid_Test_1234_Face" if visible else "HUM_F_Head"

        def set_weight(self_, shape, w):
            env.weights[shape] = w
            return True

        renderable = lua.table_from({
            "Model": lua.table_from({"Name": name, "Id": name}),
            "BlendShape": lua.table_from({}),
            "SetBlendShapeWeight": set_weight,
            "ClearBlendShapeWeights": lambda self_, s: True,
        })
        def mesh_visual(guid, r):
            return lua.table_from({
                "VisualResource": lua.table_from({"Guid": guid}),
                "VisualFlags": lua.table_from(["CastShadow", "ShowMesh"]),
                "ObjectDescs": lua.table_from([lua.table_from({"Renderable": r})]),
                "Attachments": lua.table_from([]),
            })
        if visible:  # the game's rig (draws nothing) + the avatar + Tav's own head
            head = lua.table_from({"Model": lua.table_from({"Name": "HUM_F_Head", "Id": "HUM_F_Head"})})
            self.client_head = mesh_visual("vis-head", head)
            self.client_avatar = mesh_visual("vis-avatar", renderable)
            visual = lua.table_from({
                "VisualResource": lua.table_from({"Guid": "vis-rig"}),
                "VisualFlags": lua.table_from(["ShowMesh"]),
                "ObjectDescs": lua.table_from([]),
                "Attachments": lua.table_from([lua.table_from({"Visual": self.client_avatar}),
                                               lua.table_from({"Visual": self.client_head})]),
            })
        else:
            visual = mesh_visual("vis-body", renderable)
            self.client_body = visual
        ent = lua.table_from({"Visual": lua.table_from({"Visual": visual})})
        cache[key] = ent
        return ent

    def ui_root(self, lua):
        if self.ui_text is None:
            return None
        text = self.ui_text

        def el(name, typ, children, txt=None):
            props = {"Name": name, "Text": txt, "Visibility": "Visible"}
            t = lua.table_from({"Type": typ, "ChildrenCount": len(children)})
            t.GetProperty = lambda self_, p: props.get(p)
            t.Child = lambda self_, i: children[i]
            return t

        line = el("", "Noesis.TextBlock", [], text[1])
        speaker = el("", "Noesis.TextBlock", [], text[0])
        panel = el("DialogSubtitles", "Noesis.Grid", [speaker, line])
        return el("Root", "Noesis.Grid", [el("HUD", "Noesis.Grid", []), panel])

    # ---- driving
    def run(self, seconds, step=0.033):
        end = self.time + seconds * 1000
        while self.time < end:
            self.time += step * 1000
            due = [t for t in self.timers if t[0] <= self.time]
            self.timers = [t for t in self.timers if t[0] > self.time]
            for _, fn in due:
                fn()
            for side, rt in (("server", self.server), ("client", self.client)):
                for fn in self.events[side].get("Tick", []):
                    fn(rt.table_from({"Time": rt.table_from({"DeltaTime": step})}))

    def fire_osiris(self, name, *args):
        for fn in self.osiris["server"].get(name, []):
            fn(*args)


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.env = Env()
        self.env.server = self.env.make_runtime("server")
        self.env.client = self.env.make_runtime("client")
        for side in ("server", "client"):
            for fn in self.env.events[side].get("SessionLoaded", []):
                fn()

    def assign(self, wait=6):
        req = {"Action": "Assign", "Uuid": CHAR, "Avatar": "Test_1234", "AllSaves": True}
        self.env.channels["server"]["Request"](self.env.to_lua(self.env.server, req), 1)
        self.env.run(wait)

    def state(self):
        return self.env.from_lua(self.env.server.globals().VRA.Applied)

    def test_discovery(self):
        avatars = self.env.from_lua(self.env.client.globals().VRA.AvatarOrder)
        self.assertEqual(avatars, ["Test_1234"])

    def other(self):
        return self.env.entities[OTHER_ID]

    def assert_other_untouched(self):
        o = self.other()
        self.assertEqual(o.ServerCharacter.Template.CharacterVisualResourceID, "orig-cv")
        self.assertEqual(o.ServerCharacter.Template.EquipmentRace, "orig-race")
        self.assertEqual(o.GameObjectVisual.RootTemplateId, "root-hum-f")
        self.assertIsNone(o.AppearanceOverride)
        self.assertEqual(self.env.root.CharacterVisualResourceID, "orig-cv")
        self.assertFalse(self.env.visible_prefix(OTHER_ID))

    def assert_char_untouched(self, uid=CHAR_ID):
        e = self.env.entities[uid]
        self.assertEqual(e.GameObjectVisual.RootTemplateId, "root-hum-f")
        self.assertEqual(e.ServerCharacter.Template.CharacterVisualResourceID, "orig-cv")
        self.assertEqual(e.ServerCharacter.Template.EquipmentRace, "orig-race")

    def test_assign_and_verify(self):
        self.assign()
        st = self.state()[CHAR_ID]
        self.assertEqual(st["Method"], "Appearance")
        self.assertTrue(st["Verified"])
        self.assert_char_untouched()          # template and visual template never change
        # the avatar replaces her head and hair slots; her other appearance pieces and colours stay
        self.assertEqual(self.env.override(), ["earring", "ap-base"])
        self.assertEqual(self.env.server_entity.AppearanceOverride.Visual.SkinColor, "skin-1")
        self.assertIn('"' + CHAR_ID + '": "Test_1234"', self.env.saved["VRoidAvatars/Settings.json"])
        self.assert_other_untouched()

    def test_older_version_changes_are_undone(self):
        # what 1.7 and older did: swapped the character's visual template (recorded in the save)
        self.env.ensure_entities(self.env.server)
        self.env.server.globals().Ext.Vars.GetModVariables().Originals = self.env.to_lua(
            self.env.server, {CHAR_ID: {"RootTemplateId": "root-hum-f", "LastMethod": "VisualTemplate"}})
        self.env.server_entity.GameObjectVisual.RootTemplateId = "tp-0"
        self.assign()
        self.assert_char_untouched()
        self.assertEqual(self.state()[CHAR_ID]["Method"], "Appearance")
        self.assertTrue(any("own template" in l for l in self.env.logs))

    def test_shared_template_is_never_edited(self):
        self.env.cache_mode = "shared"
        self.assign()
        self.assertEqual(self.env.shared.CharacterVisualResourceID, "orig-cv")
        self.assertEqual(self.env.shared.EquipmentRace, "orig-race")
        self.assertEqual(self.env.template.Id, "shared-cache")   # no template copy made either
        self.assertTrue(self.state()[CHAR_ID]["Verified"])
        self.assert_other_untouched()

    def test_repair_after_shared_template_was_changed(self):
        # what an older version did: the avatar ended up on a template both characters use
        self.env.cache_mode = "shared"
        self.env.ensure_entities(self.env.server)
        self.env.shared.CharacterVisualResourceID = "cv-0"
        self.env.shared.EquipmentRace = "00000000-0000-0000-0000-000000000000"
        self.env.entities[OTHER_ID].GameObjectVisual.RootTemplateId = "tp-0"
        for fn in self.env.osiris["server"]["LevelGameplayStarted"]:
            fn("level", 0)
        self.env.run(3)
        self.assertEqual(self.env.shared.CharacterVisualResourceID, "orig-cv")
        self.assertEqual(self.env.shared.EquipmentRace, "orig-race")
        self.assertEqual(self.env.entities[OTHER_ID].GameObjectVisual.RootTemplateId, "root-hum-f")
        self.assert_other_untouched()

    def test_players_own_character_only(self):
        # the program assigned the avatar to "@Tav" (the player's own character)
        self.env.saved["VRoidAvatars/Settings.json"] = json.dumps({"GlobalAssignments": {"@Tav": "Test_1234"}})
        self.env.server.globals().VRA.LoadSettings()
        for fn in self.env.osiris["server"]["LevelGameplayStarted"]:
            fn("level", 0)
        self.env.run(6)
        self.assertIn("ap-base", self.env.override(OTHER_ID))
        self.assert_char_untouched(OTHER_ID)
        # Shadowheart (an origin) keeps her own look
        self.assert_char_untouched()
        self.assertIsNone(self.env.server_entity.AppearanceOverride)
        self.assertEqual(list(self.state().keys()), [OTHER_ID])

    def start_level(self, seconds=6):
        for fn in self.env.osiris["server"]["LevelGameplayStarted"]:
            fn("level", 0)
        self.env.run(seconds)

    def assign_to_tav(self):
        self.env.saved["VRoidAvatars/Settings.json"] = json.dumps({"GlobalAssignments": {"@Tav": "Test_1234"}})
        self.env.server.globals().VRA.LoadSettings()

    def test_tav_found_by_origin_component(self):
        # the game's own components identify Tav even when DB_Avatars is empty
        self.env.db_avatars = []
        self.env.origins = {CHAR_ID: "ShadowHeart", OTHER_ID: "Generic"}
        self.env.avatar_tags = {CHAR_ID, OTHER_ID}   # both main characters (e.g. multiplayer)
        self.assign_to_tav()
        self.start_level()
        self.assertIn("ap-base", self.env.override(OTHER_ID))
        self.assertIsNone(self.env.server_entity.AppearanceOverride)
        self.assertEqual(self.env.message_boxes, [])
        log = self.env.saved.get("VRoidAvatars/ServerLog.txt", "")
        self.assertIn("main character, origin Generic = your own character", log)
        self.assertIn("origin ShadowHeart", log)

    def test_hireling_is_not_tav(self):
        self.env.db_avatars = []
        self.env.origins = {CHAR_ID: "ShadowHeart", OTHER_ID: "Generic"}
        self.env.avatar_tags = set()                 # OTHER is a hireling: Generic, not a main character
        self.assign_to_tav()
        self.start_level()
        self.assertIsNone(self.env.entities[OTHER_ID].AppearanceOverride)
        # the player is told on screen, and the log explains it
        self.assertEqual(len(self.env.message_boxes), 1, self.env.message_boxes)
        self.assertIn("could not be identified", self.env.message_boxes[0])
        self.assertIn("F10", self.env.message_boxes[0])

    def test_log_file_written(self):
        self.start_level()
        server = self.env.saved.get("VRoidAvatars/ServerLog.txt", "")
        client = self.env.saved.get("VRoidAvatars/ClientLog.txt", "")
        self.assertIn("loaded (server)", server)
        self.assertIn("running; applying avatars", server)
        self.assertIn("No avatar is assigned", server)
        self.assertIn("loaded (client)", client)

    def test_equipment_changes_parts(self):
        self.assign()
        self.env.equipped["Breast"] = True
        self.env.fire_osiris("Equipped", "item", CHAR)
        self.env.run(4)
        self.assertEqual(self.env.override(), ["earring", "ap-base", "ap-tops"])
        self.env.equipped["Boots"] = True
        self.env.fire_osiris("Equipped", "item", CHAR)
        self.env.run(4)
        self.assertEqual(self.env.override(), ["earring", "ap-base", "ap-tops", "ap-shoes"])
        self.assert_char_untouched()
        self.assert_other_untouched()

    def flags(self, visual):
        return set(self.env.from_lua(visual.VisualFlags).values()) if hasattr(
            self.env.from_lua(visual.VisualFlags), "values") else set(self.env.from_lua(visual.VisualFlags))

    def test_original_meshes_hidden_rig_kept(self):
        self.assign()
        self.assertNotIn("ShowMesh", self.flags(self.env.client_head), "Tav's own head must be hidden")
        self.assertIn("CastShadow", self.flags(self.env.client_head))
        self.assertIn("ShowMesh", self.flags(self.env.client_avatar), "the avatar must stay visible")
        # unassign: the hidden meshes come back
        req = {"Action": "Assign", "Uuid": CHAR, "AllSaves": False}
        self.env.channels["server"]["Request"](self.env.to_lua(self.env.server, req), 1)
        self.env.run(1)
        self.assertIn("ShowMesh", self.flags(self.env.client_head), "Tav's head must come back")

    def test_revert(self):
        self.assign()
        req = {"Action": "Assign", "Uuid": CHAR, "AllSaves": False}
        self.env.channels["server"]["Request"](self.env.to_lua(self.env.server, req), 1)
        self.env.run(1)
        self.assert_char_untouched()
        self.assertIsNone(self.env.server_entity.AppearanceOverride)

    def test_revert_after_reload(self):
        # originals must survive a save/load, where in-memory state is lost
        self.assign()
        for fn in self.env.osiris["server"]["LevelGameplayStarted"]:
            fn("level", 0)
        self.env.run(3)
        self.assertEqual(self.env.override(), ["earring", "ap-base"])
        req = {"Action": "Assign", "Uuid": CHAR, "AllSaves": False}
        self.env.channels["server"]["Request"](self.env.to_lua(self.env.server, req), 1)
        self.env.run(1)
        self.assertIsNone(self.env.server_entity.AppearanceOverride)
        self.assert_char_untouched()

    def test_lip_sync_from_subtitles(self):
        self.assign()
        self.env.ui_text = ("Shadowheart", "Oh, we are all alone out here. Haha, how wonderful!")
        peak = {}
        for _ in range(60):
            self.env.run(0.05)
            for k, v in self.env.weights.items():
                peak[k] = max(peak.get(k, 0), v)
        self.assertGreater(peak.get("Fcl_MTH_A", 0), 0.3)
        self.assertGreater(peak.get("Fcl_MTH_O", 0), 0.3)
        self.assertGreater(peak.get("Fcl_ALL_Joy", 0), 0.2)

    def test_no_lip_sync_for_other_speaker(self):
        self.assign()
        self.env.ui_text = ("Lae'zel", "Tsk'va. We move.")
        peak = 0
        for _ in range(40):
            self.env.run(0.05)
            peak = max(peak, self.env.weights.get("Fcl_MTH_A", 0))
        self.assertLess(peak, 0.05)


if __name__ == "__main__":
    unittest.main(verbosity=2)
