"""VRoid Avatar Builder for Baldur's Gate 3.

Turns a VRoid Studio .vrm into an avatar pack for the "VRoid Avatars" mod.
Everything is done from the "VRoid BG3" tab in the 3D view sidebar (press N).
"""

bl_info = {
    "name": "VRoid Avatar Builder for Baldur's Gate 3",
    "author": "VRoidBaldursGate",
    "version": (1, 0, 0),
    "blender": (4, 2, 0),
    "location": "3D View > Sidebar (N) > VRoid BG3",
    "description": "Convert VRoid (.vrm) avatars into Baldur's Gate 3 avatar packs",
    "category": "Import-Export",
}

import os
import traceback

import bpy
from bpy.props import (BoolProperty, CollectionProperty, EnumProperty, FloatProperty, IntProperty,
                       PointerProperty, StringProperty)

from . import gamedata, game, tools
from . import vrm as vrmlib

PKG = __package__

SLOT_ITEMS = [("", "Always visible", "Part of the avatar's base look")] + [
    (s, label, "Linked to the %s slot" % label) for s, label in (
        ("Helmet", "Head (Helmet)"), ("Breast", "Body Armour"), ("Cloak", "Cloak"), ("Gloves", "Hands (Gloves)"),
        ("Boots", "Feet (Boots)"), ("Underwear", "Underwear"), ("Amulet", "Amulet"), ("Ring", "Ring 1"),
        ("Ring2", "Ring 2"), ("VanityBody", "Camp Clothes"), ("VanityBoots", "Camp Shoes"))]
WHEN_ITEMS = [("Equipped", "Show when equipped", "Visible while the slot has an item"),
              ("Empty", "Show when empty", "Visible while the slot is empty (e.g. underwear, bare feet)")]
BODY_ITEMS = [(k, k + " - " + v[0], v[0]) for k, v in gamedata.BODY_TYPES.items()]


def prefs():
    return bpy.context.preferences.addons[PKG].preferences


def _default_out():
    return os.path.join(os.path.expanduser("~"), "Documents", "VRoid BG3 Avatars")


class VRBG3_Preferences(bpy.types.AddonPreferences):
    bl_idname = PKG

    game_dir: StringProperty(name="Baldur's Gate 3 folder", subtype="DIR_PATH",
                             description="Folder that contains Data and bin (found automatically for Steam)")
    divine: StringProperty(name="Divine.exe (LSLib)", subtype="FILE_PATH",
                           description="Downloaded automatically with the 'Download LSLib' button")
    out_dir: StringProperty(name="Output folder", subtype="DIR_PATH", default=_default_out())

    def draw(self, context):
        col = self.layout.column()
        col.prop(self, "game_dir")
        col.prop(self, "divine")
        col.prop(self, "out_dir")


class VRBG3_Material(bpy.types.PropertyGroup):
    name: StringProperty()
    slot: EnumProperty(name="Gear slot", items=SLOT_ITEMS, default="")
    show_when: EnumProperty(name="Show", items=WHEN_ITEMS, default="Equipped")


class VRBG3_Settings(bpy.types.PropertyGroup):
    vrm_path: StringProperty(name="VRM file", subtype="FILE_PATH")
    name: StringProperty(name="Avatar name")
    body_type: EnumProperty(name="Body type", items=BODY_ITEMS, default="HUM_F",
                            description="Must match the body type of the characters you will replace")
    keep_proportions: BoolProperty(
        name="Keep avatar proportions", default=True,
        description="Ships a skeleton with the avatar's own joint positions. Turn off if animations look wrong")
    conform: FloatProperty(name="Conform limb lengths", min=0.0, max=1.0, default=0.0, subtype="FACTOR",
                           description="0 = avatar's own limb lengths, 1 = the game body's limb lengths")
    height_mode: EnumProperty(name="Match height by", items=[
        ("TOTAL", "Total height", "Top of the head matches the game character"),
        ("SHOULDERS", "Shoulder height", "Shoulders match (keeps hands and weapons in place better)")])
    height_scale: FloatProperty(name="Extra scale", default=1.0, min=0.5, max=2.0)
    install: BoolProperty(name="Install into the game", default=True,
                          description="Copy the packs to the game's Mods folder and activate them")
    materials: CollectionProperty(type=VRBG3_Material)
    material_index: IntProperty()
    last_message: StringProperty()


def _report(op, level, msg):
    bpy.context.scene.vroid_bg3.last_message = msg
    op.report({level}, msg)


class VRBG3_OT_detect_game(bpy.types.Operator):
    bl_idname = "vroid_bg3.detect_game"
    bl_label = "Find Game"
    bl_description = "Locate the Steam install of Baldur's Gate 3"

    def execute(self, context):
        path = game.find_game()
        if not path:
            _report(self, "ERROR", "Baldur's Gate 3 was not found. Set the folder in the add-on preferences.")
            return {"CANCELLED"}
        prefs().game_dir = path
        _report(self, "INFO", "Found the game in " + path)
        return {"FINISHED"}


class VRBG3_OT_download_lslib(bpy.types.Operator):
    bl_idname = "vroid_bg3.download_lslib"
    bl_label = "Download LSLib"
    bl_description = "Download Norbyte's LSLib (used to convert models and resources)"

    def execute(self, context):
        wm = context.window_manager
        wm.progress_begin(0, 100)
        try:
            exe, tag = tools.download_lslib(lambda f: wm.progress_update(int(f * 100)))
            prefs().divine = exe
            _report(self, "INFO", "LSLib %s ready" % tag)
        except Exception as e:
            _report(self, "ERROR", "Download failed: %s" % e)
            return {"CANCELLED"}
        finally:
            wm.progress_end()
        return {"FINISHED"}


class VRBG3_OT_install_se(bpy.types.Operator):
    bl_idname = "vroid_bg3.install_se"
    bl_label = "Install Script Extender"
    bl_description = "Download the BG3 Script Extender and put it into the game's bin folder"

    def execute(self, context):
        gdir = prefs().game_dir or game.find_game()
        if not gdir:
            _report(self, "ERROR", "Find the game folder first.")
            return {"CANCELLED"}
        try:
            tag = tools.install_script_extender(game.bin_dir(gdir))
            _report(self, "INFO", "Script Extender %s installed" % tag)
        except Exception as e:
            _report(self, "ERROR", str(e))
            return {"CANCELLED"}
        return {"FINISHED"}


class VRBG3_OT_install_runtime(bpy.types.Operator):
    bl_idname = "vroid_bg3.install_runtime"
    bl_label = "Install VRoid Avatars Mod"
    bl_description = "Copy the VRoid Avatars mod into the game's Mods folder and activate it"

    def execute(self, context):
        from . import build
        runtime = os.path.join(os.path.dirname(__file__), "runtime", "VRoidAvatars.pak")
        if not os.path.isfile(runtime):
            _report(self, "ERROR", "The add-on is missing runtime/VRoidAvatars.pak")
            return {"CANCELLED"}
        try:
            game.install_pak(runtime)
            msg = game.register_mods([build.RUNTIME_MOD])
            _report(self, "INFO", "VRoid Avatars installed. " + msg)
        except Exception as e:
            _report(self, "ERROR", str(e))
            return {"CANCELLED"}
        return {"FINISHED"}


class VRBG3_OT_get_dotnet(bpy.types.Operator):
    bl_idname = "vroid_bg3.get_dotnet"
    bl_label = "Get .NET 8"
    bl_description = "Open Microsoft's download page for the .NET 8 Desktop Runtime (needed by LSLib)"

    def execute(self, context):
        bpy.ops.wm.url_open(url=tools.DOTNET_URL)
        return {"FINISHED"}


class VRBG3_OT_read_vrm(bpy.types.Operator):
    bl_idname = "vroid_bg3.read_vrm"
    bl_label = "Read Outfit Parts"
    bl_description = "List the VRM's materials so they can be linked to equipment slots"

    def execute(self, context):
        s = context.scene.vroid_bg3
        path = bpy.path.abspath(s.vrm_path)
        try:
            info = vrmlib.VrmInfo(path)
        except Exception as e:
            _report(self, "ERROR", str(e))
            return {"CANCELLED"}
        old = {m.name: (m.slot, m.show_when) for m in s.materials}
        s.materials.clear()
        for name in info.material_names():
            item = s.materials.add()
            item.name = name
            if name in old:
                item.slot, item.show_when = old[name]
            else:
                guess = vrmlib.guess_slot(name)
                if guess and not any(k in name.lower() for k in vrmlib.ALWAYS_PARTS):
                    item.slot = guess
                    item.show_when = "Empty" if guess == "Underwear" else "Equipped"
        if not s.name:
            s.name = info.title
        _report(self, "INFO", "%s: %d materials, %d expressions" % (info.title, len(s.materials), len(info.expressions)))
        return {"FINISHED"}


class VRBG3_OT_build(bpy.types.Operator):
    bl_idname = "vroid_bg3.build"
    bl_label = "Build Avatar Pack"
    bl_description = "Convert the VRM into a Baldur's Gate 3 avatar pack"

    def execute(self, context):
        from . import build
        s = context.scene.vroid_bg3
        p = prefs()
        if not p.game_dir:
            p.game_dir = game.find_game()
        if not p.divine or not os.path.isfile(p.divine):
            p.divine = tools.find_divine()
        if not s.vrm_path:
            _report(self, "ERROR", "Choose a .vrm file first")
            return {"CANCELLED"}
        if not p.game_dir:
            _report(self, "ERROR", "Baldur's Gate 3 was not found; set it in the add-on preferences")
            return {"CANCELLED"}
        if not p.divine:
            _report(self, "ERROR", "Press 'Download LSLib' first")
            return {"CANCELLED"}
        if not s.materials:
            bpy.ops.vroid_bg3.read_vrm()
        os.makedirs(bpy.path.abspath(p.out_dir), exist_ok=True)
        opts = {
            "vrm": bpy.path.abspath(s.vrm_path), "body_type": s.body_type, "name": s.name,
            "out_dir": bpy.path.abspath(p.out_dir), "game_dir": bpy.path.abspath(p.game_dir),
            "divine": bpy.path.abspath(p.divine), "keep_proportions": s.keep_proportions,
            "conform": s.conform, "height_mode": s.height_mode, "height_scale": s.height_scale,
            "parts": {m.name: {"slot": m.slot, "show_when": m.show_when if m.slot else "Always"}
                      for m in s.materials},
            "install": s.install,
        }
        messages = []

        def log(msg):
            print("[VRoid BG3] " + msg)
            messages.append(msg)

        try:
            result = build.Builder(opts, log).run()
        except Exception as e:
            traceback.print_exc()
            _report(self, "ERROR", "Build failed: %s" % e)
            return {"CANCELLED"}
        _report(self, "INFO", result["message"])
        return {"FINISHED"}


class VRBG3_OT_open_output(bpy.types.Operator):
    bl_idname = "vroid_bg3.open_output"
    bl_label = "Open Output Folder"

    def execute(self, context):
        path = bpy.path.abspath(prefs().out_dir)
        os.makedirs(path, exist_ok=True)
        bpy.ops.wm.path_open(filepath=path)
        return {"FINISHED"}


class VRBG3_UL_materials(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row(align=True)
        row.label(text=item.name)
        row.prop(item, "slot", text="")
        sub = row.row()
        sub.enabled = item.slot != ""
        sub.prop(item, "show_when", text="")


class VRBG3_PT_panel(bpy.types.Panel):
    bl_label = "VRoid Avatar Builder"
    bl_idname = "VRBG3_PT_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "VRoid BG3"

    def draw(self, context):
        s = context.scene.vroid_bg3
        p = prefs()
        layout = self.layout

        box = layout.box()
        box.label(text="1. One-time setup", icon="PREFERENCES")
        row = box.row()
        row.label(text=("Game: " + p.game_dir) if p.game_dir else "Game: not found yet",
                  icon="CHECKMARK" if p.game_dir else "ERROR")
        row.operator("vroid_bg3.detect_game", text="", icon="VIEWZOOM")
        divine_ok = bool(p.divine and os.path.isfile(bpy.path.abspath(p.divine)))
        row = box.row()
        row.label(text="LSLib: ready" if divine_ok else "LSLib: not downloaded",
                  icon="CHECKMARK" if divine_ok else "ERROR")
        row.operator("vroid_bg3.download_lslib", text="Download" if not divine_ok else "Update")
        box.operator("vroid_bg3.get_dotnet", icon="URL")
        se_ok = bool(p.game_dir and game.script_extender_installed(bpy.path.abspath(p.game_dir)))
        row = box.row()
        row.label(text="Script Extender: installed" if se_ok else "Script Extender: missing",
                  icon="CHECKMARK" if se_ok else "ERROR")
        row.operator("vroid_bg3.install_se", text="Install")
        box.operator("vroid_bg3.install_runtime", icon="IMPORT")

        box = layout.box()
        box.label(text="2. Avatar", icon="OUTLINER_OB_ARMATURE")
        box.prop(s, "vrm_path")
        box.prop(s, "name")
        box.prop(s, "body_type")
        box.prop(s, "height_mode")
        box.prop(s, "height_scale")
        box.prop(s, "keep_proportions")
        box.prop(s, "conform")

        box = layout.box()
        box.label(text="3. Outfit parts and gear slots", icon="MATCLOTH")
        box.operator("vroid_bg3.read_vrm", icon="FILE_REFRESH")
        if s.materials:
            box.template_list("VRBG3_UL_materials", "", s, "materials", s, "material_index", rows=6)
            box.label(text="Parts linked to a slot can be changed later in game (F10).", icon="INFO")

        box = layout.box()
        box.label(text="4. Build", icon="PACKAGE")
        box.prop(s, "install")
        box.operator("vroid_bg3.build", icon="EXPORT")
        box.operator("vroid_bg3.open_output", icon="FILE_FOLDER")
        if s.last_message:
            for line in s.last_message.split("\n")[:6]:
                box.label(text=line[:90])


classes = (VRBG3_Preferences, VRBG3_Material, VRBG3_Settings, VRBG3_OT_detect_game, VRBG3_OT_download_lslib,
           VRBG3_OT_install_se, VRBG3_OT_install_runtime, VRBG3_OT_get_dotnet, VRBG3_OT_read_vrm,
           VRBG3_OT_build, VRBG3_OT_open_output, VRBG3_UL_materials, VRBG3_PT_panel)


def register():
    for c in classes:
        bpy.utils.register_class(c)
    bpy.types.Scene.vroid_bg3 = PointerProperty(type=VRBG3_Settings)


def unregister():
    del bpy.types.Scene.vroid_bg3
    for c in reversed(classes):
        bpy.utils.unregister_class(c)
