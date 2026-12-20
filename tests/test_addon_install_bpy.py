"""Installs dist/vroid_bg3_avatar_builder.zip as a Blender extension and drives it
through its operators (with the fake game from test_builder_bpy).

Usage: python tests/test_addon_install_bpy.py path/to/avatar.vrm
"""
import os
import sys
import tempfile

import bpy

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import test_builder_bpy as tb  # noqa: E402


class Layout:
    """Records draw calls; stands in for bpy.types.UILayout."""
    calls = []

    def __getattr__(self, name):
        def f(*a, **k):
            Layout.calls.append((name, a, k))
            if name == "operator":
                assert a[0].split(".")[0] == "vroid_bg3" and hasattr(bpy.ops.vroid_bg3, a[0].split(".")[1]), a[0]
            if name == "prop":
                assert hasattr(a[0], a[1]), a[1]
            return Layout()
        return f


def main(vrm):
    root = tempfile.mkdtemp(prefix="vroidaddon_")
    game_dir, divine, local = tb.make_fake_game(root)
    os.environ["LOCALAPPDATA"] = local
    tb.reset_scene()
    zip_path = os.path.join(HERE, "..", "dist", "vroid_bg3_avatar_builder.zip")
    res = bpy.ops.extensions.package_install_files(filepath=os.path.abspath(zip_path), repo="user_default",
                                                   enable_on_install=True)
    print("install:", res)
    pkg = [k for k in bpy.context.preferences.addons.keys() if k.endswith("vroid_bg3_builder")]
    assert pkg, "add-on not enabled: %s" % list(bpy.context.preferences.addons.keys())
    prefs = bpy.context.preferences.addons[pkg[0]].preferences
    prefs.game_dir = game_dir
    prefs.divine = divine
    prefs.out_dir = os.path.join(root, "out")
    s = bpy.context.scene.vroid_bg3
    s.vrm_path = vrm
    assert bpy.ops.vroid_bg3.read_vrm() == {"FINISHED"}
    print([(m.name, m.slot, m.show_when) for m in s.materials])
    assert any(m.slot == "Boots" for m in s.materials)
    # draw the panel with a recording layout
    panel_cls = bpy.types.VRBG3_PT_panel
    fake = type("P", (), {"layout": Layout()})()
    panel_cls.draw(fake, bpy.context)
    item = s.materials[0]
    bpy.types.VRBG3_UL_materials.draw_item(None, bpy.context, Layout(), s, item, 0, s, "material_index", 0)
    print("panel draw calls:", len(Layout.calls))
    s.name = "Addon Test"
    assert bpy.ops.vroid_bg3.build() == {"FINISHED"}, s.last_message
    print("build:", s.last_message)
    # the add-on carries the in-game mod; it must have been installed too
    mods = os.path.join(local, "Larian Studios", "Baldur's Gate 3", "Mods")
    print(sorted(os.listdir(mods)))
    assert "VRoidAvatars.pak" in os.listdir(mods)
    assert bpy.ops.vroid_bg3.install_runtime() == {"FINISHED"}
    print("OK")


if __name__ == "__main__":
    main(sys.argv[1])
