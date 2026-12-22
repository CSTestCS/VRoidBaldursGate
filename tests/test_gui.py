"""Drives the program window like a user (needs a display; on Linux run under xvfb-run).

Uses the fake game install from test_builder.py. Message boxes are recorded instead
of shown. Usage: python tests/test_gui.py avatar.vrm [screenshot_dir]
"""
import json
import os
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "app"))

import test_builder as tb  # noqa: E402
from vroid_bg3 import gui, tools  # noqa: E402


def shot(path):
    if os.environ.get("DISPLAY") and path:
        subprocess.run(["import", "-window", "root", path], check=False)


def main(vrm, shots=None):
    root = tempfile.mkdtemp(prefix="vroidgui_")
    game_dir, divine, local = tb.make_fake_game(root)
    os.environ["LOCALAPPDATA"] = local
    tools.ensure_lslib = lambda log=print, progress=None: divine
    tools.install_script_extender = lambda bin_dir, progress=None: (
        open(os.path.join(bin_dir, "DWrite.dll"), "wb").close() or "test")
    boxes = []
    for kind in ("showinfo", "showerror", "showwarning"):
        setattr(gui.messagebox, kind, lambda title, msg, _k=kind: boxes.append((_k, msg)))
    gui.messagebox.askyesno = lambda title, msg: boxes.append(("ask", msg)) or True
    gui.save_settings({"game_dir": game_dir, "out_dir": os.path.join(root, "out")})

    app = gui.App()
    app.geometry("1330x960+0+0")
    app.update()
    assert "Found" in app.game_status.cget("text"), app.game_status.cget("text")
    # the user replaces Shadowheart only; her body type is filled in and locked
    assert "Shadowheart" in app.char_combo.cget("values"), app.char_combo.cget("values")
    app.character.set("Shadowheart")
    app._on_character()
    app.body.set(gui.BODY_LABELS[1])     # stale choice must be overridden by the character
    app._on_character()
    assert app.body.get().startswith("HUM_F "), app.body.get()
    assert str(app.body_combo.cget("state")) == "disabled"
    app.load_vrm(vrm)
    app.update()
    rows = app.tree.get_children()
    print("parts:", [(r, app.tree.item(r, "values")) for r in rows])
    assert rows
    # the user links the hair-back part to the helmet slot, shown while empty
    target = next((r for r in rows if "HairBack" in r), rows[-1])
    app.tree.selection_set(target)
    app.update()
    app.sel_slot.set(gui.SLOT_LABEL["Helmet"])
    app._on_edit()
    app.sel_when.set(gui.WHEN_LABEL["Empty"])
    app._on_edit()
    app.update()
    assert app.parts[target] == {"slot": "Helmet", "show_when": "Empty"}, app.parts[target]
    if shots:
        shot(os.path.join(shots, "1_ready.png"))

    # ---- 3D preview: gear toggles show exactly what the game will show
    assert app.preview is not None and app.preview.triangles > 1000, "no preview"
    tops = next(r for r in rows if r.startswith("Tops"))
    assert app.parts[tops]["slot"] == "Breast" and app.parts[tops]["show_when"] == "Equipped", app.parts[tops]

    def snapshot():
        app.render_preview()
        app.update()
        return app.preview.render(app.PREVIEW_W, app.PREVIEW_H, visible=app.visible_parts(), **app.view)

    app._set_gear(False)                       # nothing equipped
    vis = app.visible_parts()
    assert tops not in vis and target in vis, vis          # no armour: no top; no helmet: hair shown
    naked = snapshot()
    app.equipped["Breast"].set(True)
    app.equipped["Helmet"].set(True)
    vis = app.visible_parts()
    assert tops in vis and target not in vis, vis          # armour on: top; helmet on: hair hidden
    dressed = snapshot()
    assert target in app.preview_info.cget("text"), app.preview_info.cget("text")
    diff = sum(a != b for a, b in zip(naked.getdata(), dressed.getdata()))
    assert diff > 500, diff                                # the picture really changed
    if shots:
        shot(os.path.join(shots, "1b_helmet_and_armour.png"))
    app._set_gear(None)

    # clicking the shirt in the preview selects that part in the list
    ids = app.preview.render(app.PREVIEW_W, app.PREVIEW_H, visible=app.visible_parts(), pick=True, **app.view)
    k = 1 + [n for n, *_ in app.preview.parts].index(tops)
    xy = next((x, y) for y in range(0, app.PREVIEW_H, 4) for x in range(0, app.PREVIEW_W, 4)
              if ids.getpixel((x, y)) == k)
    app._drag_start(type("E", (), {"x": xy[0], "y": xy[1]})())
    app._drag_end(type("E", (), {"x": xy[0], "y": xy[1]})())
    app.update()
    assert app.tree.selection() == (tops,), app.tree.selection()
    assert app.sel_slot.get() == gui.SLOT_LABEL["Breast"], app.sel_slot.get()
    # dragging turns the model, buttons reset the view
    app._drag_start(type("E", (), {"x": 100, "y": 200})())
    app._drag_move(type("E", (), {"x": 260, "y": 200})())
    app._drag_end(type("E", (), {"x": 260, "y": 200})())
    app.update()
    assert abs(app.view["yaw"]) > 1.0, app.view
    if shots:
        app.render_preview()
        app.update()
        shot(os.path.join(shots, "1c_turned_selected.png"))
    app._set_view(0.0)
    assert gui.preview.part_visible({"slot": "Boots", "show_when": "Empty"}, {"Boots": False})
    assert not gui.preview.part_visible({"slot": "Boots", "show_when": "Empty"}, {"Boots": True})
    assert gui.preview.part_visible({"slot": "", "show_when": "Always"}, {})

    app.build()
    t0 = time.time()
    while app.busy and time.time() - t0 < 600:
        app.update()
        time.sleep(0.05)
    app.update()
    if shots:
        shot(os.path.join(shots, "2_built.png"))
    print("boxes:", boxes)
    assert not app.busy and boxes and boxes[-1][0] == "showinfo", boxes
    installed = gui.game.installed_avatars()
    assert len(installed) == 1 and installed[0]["Name"] == app.name_var.get(), installed
    labels = {p["Label"]: p for p in installed[0]["OptionalParts"]}
    assert labels[target]["DefaultSlot"] == "Helmet" and labels[target]["DefaultShowWhen"] == "Empty", labels
    assert os.path.isfile(os.path.join(game_dir, "bin", "DWrite.dll")), "Script Extender not installed"
    assert "installed" in app.game_status.cget("text")
    mods = os.listdir(os.path.join(local, "Larian Studios", "Baldur's Gate 3", "Mods"))
    assert "VRoidAvatars.pak" in mods, mods
    # only Shadowheart is assigned, in the in-game mod's settings
    assigned = gui.game.assignments()
    assert assigned == {tb.SHADOWHEART: installed[0]["Id"]}, assigned
    assert installed[0]["Character"] == "Shadowheart", installed[0].get("Character")
    assert "Shadowheart" in app.installed.get(0), app.installed.get(0)
    assert "automatically" in boxes[-1][1], boxes[-1]
    # the character list now comes from the game's own data
    chars = {c["Name"]: c for c in app.characters}
    assert chars["Karlach"]["BodyType"] == "TIF_FS" and chars["Shadowheart"]["BodyType"] == "HUM_F", chars
    assert "Generic" not in chars and app.character.get() == "Shadowheart"

    # "Check game / show game log": everything set up, but the game has not run the mod yet
    checks = app.show_diagnosis()
    app.update()
    text = "\n".join(("OK " if ok else "!! ") + t for ok, t in checks)
    print(text)
    assert all(ok for ok, t in checks if "has not run yet" not in t), text
    assert any("Shadowheart uses" in t for ok, t in checks), text
    assert any(not ok and "has not run yet" in t for ok, t in checks), text
    if shots:
        shot(os.path.join(shots, "3_check.png"))
    app._diag_window.destroy()
    # after playing, the in-game mod's log is shown
    server_log, _client_log = gui.game.game_log_paths()
    os.makedirs(os.path.dirname(server_log), exist_ok=True)
    with open(server_log, "w") as f:
        f.write("[VRoidAvatars] VRoid Avatars 1.2.0 running; applying avatars\n")
    checks, logs = app.diagnosis()
    assert any(ok and "mod ran" in t for ok, t in checks), checks
    assert "running; applying avatars" in logs

    # The game switched the avatar pack off (e.g. it was running during the build, or the
    # pack was made by version 1.2.2 or older and declared a dependency).
    import re
    from vroid_bg3 import lspk, lsx
    pak = installed[0]["Pak"]
    files = lspk.read_package(pak)
    meta_key = next(k for k in files if k.endswith("/meta.lsx"))
    assert b"ModuleShortDesc" not in files[meta_key], "new packs must not declare a dependency"
    old_meta = lsx.meta_lsx(meta_key.split("/")[1], "VRoid Avatar: x", installed[0]["ModUUID"], "d", "a",
                            [gui.builder.RUNTIME_MOD])
    files[meta_key] = old_meta
    new_bank = next(k for k in files if "/[PAK]_VRoid_" in k)
    old_bank = "Public/%s/Content/Assets/VRoid/%s/_merged.lsf" % (meta_key.split("/")[1], installed[0]["Id"])
    files[old_bank] = files.pop(new_bank)
    desc_key = next(k for k in files if k.endswith("/VRoidAvatar.json"))
    old_desc = json.loads(files[desc_key])
    assert old_desc["Generation"] == gui.builder.PACK_GENERATION
    old_desc.pop("Generation")
    files[desc_key] = json.dumps(old_desc).encode()
    lspk.write_package(pak, sorted(files.items()))
    ms_path = gui.game.modsettings_path()
    ms = open(ms_path, encoding="utf-8").read()
    ms = re.sub(r'<node id="ModuleShortDesc">(?:(?!</node>).)*%s.*?</node>' % installed[0]["ModUUID"], "", ms,
                flags=re.S)
    open(ms_path, "w", encoding="utf-8").write(ms)
    assert installed[0]["ModUUID"] not in (gui.game.active_mod_uuids() or set())
    assert [d["Id"] for d in gui.game.inactive_avatars()] == [installed[0]["Id"]]
    checks = app.show_diagnosis()
    assert any(not ok and "NOT active" in t for ok, t in checks), checks
    assert hasattr(app, "_fix_button")
    app._diag_window.destroy()
    # restarting the program (with the game closed) repairs both
    app.destroy()
    app = gui.App()
    t0 = time.time()
    while time.time() - t0 < 1.0:
        app.update()
        time.sleep(0.05)
    assert installed[0]["ModUUID"] in gui.game.active_mod_uuids(), "avatar pack not switched back on"
    files = lspk.read_package(pak)
    assert b"ModuleShortDesc" not in files[meta_key], "old dependency not removed"
    assert new_bank in files and old_bank not in files, "bank not moved into its [PAK]_ folder"
    ET_ok = __import__("xml.etree.ElementTree").etree.ElementTree.fromstring(files[meta_key])
    assert "Switched back on" in app.log_text.get("1.0", "end"), app.log_text.get("1.0", "end")
    assert "Updated older avatar pack" in app.log_text.get("1.0", "end")
    assert "Build again with this version" in app.log_text.get("1.0", "end")
    assert "OLDER VERSION" in app.installed.get(0)
    assert any(not ok and "older version" in t for ok, t in app.diagnosis()[0])
    assert all(ok for ok, t in app.diagnosis()[0]
               if "mod ran" not in t and "not run" not in t and "older version" not in t), app.diagnosis()[0]

    app.installed.selection_set(0)
    app.remove_selected()
    app.update()
    assert not gui.game.installed_avatars()
    ms = open(gui.game.modsettings_path(), encoding="utf-8").read()
    assert installed[0]["ModUUID"] not in ms
    assert gui.game.assignments() == {}, gui.game.assignments()
    app.destroy()
    assert gui.selftest([vrm]) == 0
    print("GUI OK", root)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else None)
