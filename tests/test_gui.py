"""Drives the program window like a user (needs a display; on Linux run under xvfb-run).

Uses the fake game install from test_builder.py. Message boxes are recorded instead
of shown. Usage: python tests/test_gui.py avatar.vrm [screenshot_dir]
"""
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
    app.geometry("900x900+0+0")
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
