"""Simulation tests for the runtime Script Extender mod.

Runs the real Lua files in two embedded Lua 5.4 states (server and client) with
a mocked `Ext`/`Osi` API and an in-memory network between them, then checks:
  * avatar discovery from a pack descriptor
  * assignment -> visual swap on the server, with client verification
  * fallback to the second swap method when the first one does not show meshes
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
    "Combos": {str(m): {"CharacterVisual": "cv-%d" % m, "Template": "tp-%d" % m} for m in range(4)},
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

CHAR = "S_Player_ShadowHeart_3ed74f06-3c60-42dc-83f6-f034cb47c679"
CHAR_ID = "3ed74f06-3c60-42dc-83f6-f034cb47c679"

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
Ext.Entity = { Get = function(u) return py.entity(u) end }
Ext.UI = { GetRoot = function() return py.ui_root() end }
Ext.IMGUI = nil
Osi = setmetatable({}, { __index = function(t, k) return function(...) return py.osi(k, ...) end end })
Osi.DB_Players = { Get = function() return py.db_players() end }
Osi.DB_Origins = { Get = function() return {} end }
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
        self.method_works = {"CacheTemplate": True, "VisualTemplate": True}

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

            def ui_root(_):
                return env.ui_root(lua)

            def osi(_, name, *args):
                if name == "GetEquippedItem":
                    return "item" if env.equipped.get(args[1]) else None
                if name == "GetHitpointsPercentage":
                    return 100
                return 0

            def db_players(_):
                return lua.table_from([lua.table_from([CHAR])])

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
    def server_entity_for(self, lua, uuid):
        env = self
        if self.server_entity is None:
            tmpl = lua.table_from({"CharacterVisualResourceID": "orig-cv", "EquipmentRace": "orig-race"})
            ent = lua.eval("{}")
            ent.ServerCharacter = lua.table_from({"CreateCacheTemplate": lambda self_: tmpl})
            ent.GameObjectVisual = lua.table_from({"RootTemplateId": "orig-template"})
            ent.CreateComponent = lambda self_, name: setattr(ent, name, lua.eval(
                "{ Visual = { Visuals = {'head','hair'}, Elements = {} } }"))
            ent.RemoveComponent = lambda self_, name: setattr(ent, name, None)
            ent.Replicate = lambda self_, name: env.logs.append("replicate " + name)
            self.server_entity = ent
            self.template = tmpl
        return self.server_entity

    def visible_prefix(self):
        e = self.server_entity
        if e is None:
            return False
        if self.template.CharacterVisualResourceID.startswith("cv-") and self.method_works["CacheTemplate"]:
            return True
        if str(e.GameObjectVisual.RootTemplateId).startswith("tp-") and self.method_works["VisualTemplate"]:
            return True
        return False

    def client_entity_for(self, lua, uuid):
        env = self
        name = "VRoid_Test_1234_Face" if self.visible_prefix() else "HUM_F_Head"

        def set_weight(self_, shape, w):
            env.weights[shape] = w
            return True

        renderable = lua.table_from({
            "Model": lua.table_from({"Name": name, "Id": name}),
            "BlendShape": lua.table_from({}),
            "SetBlendShapeWeight": set_weight,
            "ClearBlendShapeWeights": lambda self_, s: True,
        })
        visual = lua.table_from({
            "ObjectDescs": lua.table_from([lua.table_from({"Renderable": renderable})]),
            "Attachments": lua.table_from([]),
        })
        return lua.table_from({"Visual": lua.table_from({"Visual": visual})})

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

    def test_assign_and_verify(self):
        self.assign()
        st = self.state()[CHAR_ID]
        self.assertEqual(st["Method"], "CacheTemplate")
        self.assertTrue(st["Verified"])
        self.assertEqual(self.env.template.CharacterVisualResourceID, "cv-0")
        self.assertIn('"' + CHAR_ID + '": "Test_1234"', self.env.saved["VRoidAvatars/Settings.json"])

    def test_fallback_method(self):
        self.env.method_works["CacheTemplate"] = False
        self.assign(wait=15)
        st = self.state()[CHAR_ID]
        self.assertEqual(st["Method"], "VisualTemplate")
        self.assertTrue(st["Verified"])
        self.assertEqual(self.env.template.CharacterVisualResourceID, "orig-cv")  # reverted
        self.assertEqual(self.env.server_entity.GameObjectVisual.RootTemplateId, "tp-0")

    def test_equipment_changes_parts(self):
        self.assign()
        self.env.equipped["Breast"] = True
        self.env.fire_osiris("Equipped", "item", CHAR)
        self.env.run(4)
        self.assertEqual(self.env.template.CharacterVisualResourceID, "cv-1")
        self.env.equipped["Boots"] = True
        self.env.fire_osiris("Equipped", "item", CHAR)
        self.env.run(4)
        self.assertEqual(self.env.template.CharacterVisualResourceID, "cv-3")

    def test_revert(self):
        self.assign()
        req = {"Action": "Assign", "Uuid": CHAR, "AllSaves": False}
        self.env.channels["server"]["Request"](self.env.to_lua(self.env.server, req), 1)
        self.env.run(1)
        self.assertEqual(self.env.template.CharacterVisualResourceID, "orig-cv")
        self.assertIsNone(self.env.server_entity.AppearanceOverride)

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
