"""VRoid Avatar Maker for Baldur's Gate 3: the program window.

Pick a .vrm, choose the body type and which outfit parts follow which gear slots,
press "Build and install". Everything else (LSLib, the .NET runtime it needs, the
Script Extender, the VRoid Avatars mod, activating the mods) is done automatically.
"""

import base64
import io
import json
import math
import os
import queue
import sys
import threading
import traceback
import webbrowser

import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from . import builder, game, gamedata, lspk, preview, tools

APP_NAME = "VRoid Avatar Maker for Baldur's Gate 3"
VERSION = "1.2.6"

SLOTS = [("", "Always visible"), ("Helmet", "Head (helmet)"), ("Breast", "Body armour"), ("Cloak", "Cloak"),
         ("Gloves", "Hands (gloves)"), ("Boots", "Feet (boots)"), ("Underwear", "Underwear"),
         ("Amulet", "Amulet"), ("Ring", "Ring 1"), ("Ring2", "Ring 2"), ("VanityBody", "Camp clothes"),
         ("VanityBoots", "Camp shoes")]
SLOT_LABEL = dict(SLOTS)
SLOT_ID = {v: k for k, v in SLOTS}
WHEN = [("Equipped", "while equipped"), ("Empty", "while empty")]
WHEN_LABEL = dict(WHEN)
WHEN_ID = {v: k for k, v in WHEN}
BODY_LABELS = ["%s  -  %s" % (k, v[0]) for k, v in gamedata.BODY_TYPES.items()]
CHAR_PLAYER = "My own character (Tav / The Dark Urge)"
CHAR_LATER = "Decide later in game (F10 menu)"


def cache_dir():
    return os.path.join(tools.tools_dir(), "cache")


def resource_path(name):
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return os.path.join(base, name)
    return os.path.join(os.path.dirname(__file__), "..", "..", "dist", name)


def runtime_pak():
    """The VRoid Avatars mod (.pak) shipped with the program (built from source when run from a checkout)."""
    p = resource_path("VRoidAvatars.pak")
    if os.path.isfile(p):
        return os.path.abspath(p)
    src = os.path.join(os.path.dirname(__file__), "..", "..", "runtime_mod", "VRoidAvatars")
    if os.path.isdir(src):
        out = os.path.join(tools.tools_dir(), "VRoidAvatars.pak")
        lspk.write_package(out, lspk.collect_folder(src))
        return out
    return ""


def settings_path():
    return os.path.join(tools.tools_dir(), "settings.json")


def load_settings():
    try:
        with open(settings_path(), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_settings(s):
    try:
        with open(settings_path(), "w", encoding="utf-8") as f:
            json.dump(s, f, indent=1)
    except OSError:
        pass


def default_out_dir():
    docs = os.path.join(os.path.expanduser("~"), "Documents")
    return os.path.join(docs if os.path.isdir(docs) else os.path.expanduser("~"), "VRoid BG3 Avatars")


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(APP_NAME)
        self.minsize(1180, 700)
        self.settings = load_settings()
        self.queue = queue.Queue()
        self.parts = {}          # material -> {"slot", "show_when"}
        self.busy = False
        self.preview = None      # preview.AvatarPreview of the loaded VRM
        self.view = {"yaw": 0.0, "pitch": 0.0, "zoom": 1.0}
        self._drag = None
        self._render_pending = False

        style = ttk.Style(self)
        if "vista" in style.theme_names():
            style.theme_use("vista")
        style.configure("Big.TButton", font=("Segoe UI", 11, "bold"), padding=8)
        style.configure("Head.TLabel", font=("Segoe UI", 10, "bold"))

        self.game_dir = tk.StringVar(value=self.settings.get("game_dir") or game.find_game())
        self.vrm = tk.StringVar(value=self.settings.get("vrm", ""))
        self.name_var = tk.StringVar(value=self.settings.get("name", ""))
        body = self.settings.get("body_type", "HUM_F")
        self.body = tk.StringVar(value=next((b for b in BODY_LABELS if b.startswith(body + " ")), BODY_LABELS[0]))
        self.characters = gamedata.known_characters(cache_dir())
        self.character = tk.StringVar()
        self.height_mode = tk.StringVar(value=self.settings.get("height_mode", "TOTAL"))
        self.height_scale = tk.DoubleVar(value=self.settings.get("height_scale", 1.0))
        self.keep = tk.BooleanVar(value=self.settings.get("keep_proportions", True))
        self.conform = tk.DoubleVar(value=self.settings.get("conform", 0.0))
        self.sel_slot = tk.StringVar()
        self.sel_when = tk.StringVar()
        self.status = tk.StringVar(value="Ready.")

        # smaller screens (e.g. 1366x768 laptops): shrink the preview and the lists
        short = max(0, 1000 - self.winfo_screenheight())
        if short:
            self.PREVIEW_H = max(420, self.PREVIEW_H - short)
            self.PREVIEW_W = int(self.PREVIEW_H * 380 / 520)
        self._compact = short > 0
        self._build_ui()
        self._fill_characters(self.settings.get("character_key", ""))
        self.refresh_game_status()
        self.reactivate_if_needed()
        self.refresh_installed()
        if self.vrm.get() and os.path.isfile(self.vrm.get()):
            self.load_vrm(self.vrm.get(), keep_parts=self.settings.get("parts", {}))
        self.after(100, self._poll)

    # ------------------------------------------------------------------ layout
    def _build_ui(self):
        if self._compact:  # short screen: the whole window scrolls
            canvas = tk.Canvas(self, highlightthickness=0)
            bar = ttk.Scrollbar(self, orient="vertical", command=canvas.yview)
            canvas.configure(yscrollcommand=bar.set)
            bar.pack(side="right", fill="y")
            canvas.pack(side="left", fill="both", expand=True)
            top = ttk.Frame(canvas, padding=10)
            win = canvas.create_window((0, 0), window=top, anchor="nw")
            top.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
            canvas.bind("<Configure>", lambda e: canvas.itemconfigure(win, width=max(e.width, top.winfo_reqwidth())))
            self.bind_all("<MouseWheel>", lambda e: canvas.yview_scroll(-1 if e.delta > 0 else 1, "units"))
            self.bind_all("<Button-4>", lambda e: canvas.yview_scroll(-1, "units"))
            self.bind_all("<Button-5>", lambda e: canvas.yview_scroll(1, "units"))
            self.minsize(1000, 500)
            self.geometry("%dx%d+0+0" % (min(self.winfo_screenwidth() - 20, 1220),
                                         self.winfo_screenheight() - 90))
        else:
            top = ttk.Frame(self, padding=10)
            top.pack(fill="both", expand=True)
        top.columnconfigure(0, weight=1)
        top.rowconfigure(0, weight=1)
        outer = ttk.Frame(top)
        outer.grid(row=0, column=0, sticky="nsew")
        outer.columnconfigure(0, weight=1)
        self._build_preview(top)

        # 1. game
        f = ttk.LabelFrame(outer, text=" 1. Baldur's Gate 3 ", padding=8)
        f.grid(row=0, column=0, sticky="ew")
        f.columnconfigure(1, weight=1)
        ttk.Label(f, text="Game folder:").grid(row=0, column=0, sticky="w")
        ttk.Label(f, textvariable=self.game_dir).grid(row=0, column=1, sticky="w", padx=6)
        ttk.Button(f, text="Change…", command=self.choose_game).grid(row=0, column=2)
        self.game_status = ttk.Label(f, text="")
        self.game_status.grid(row=1, column=0, columnspan=3, sticky="w", pady=(4, 0))

        # 2. avatar
        f = ttk.LabelFrame(outer, text=" 2. Avatar ", padding=8)
        f.grid(row=1, column=0, sticky="ew", pady=(8, 0))
        f.columnconfigure(1, weight=1)
        ttk.Label(f, text="VRoid file (.vrm):").grid(row=0, column=0, sticky="w")
        ttk.Entry(f, textvariable=self.vrm, state="readonly").grid(row=0, column=1, sticky="ew", padx=6)
        ttk.Button(f, text="Browse…", command=self.choose_vrm).grid(row=0, column=2)
        ttk.Label(f, text="Name:").grid(row=1, column=0, sticky="w", pady=(6, 0))
        ttk.Entry(f, textvariable=self.name_var).grid(row=1, column=1, sticky="ew", padx=6, pady=(6, 0))
        ttk.Label(f, text="Character to replace:").grid(row=2, column=0, sticky="w", pady=(6, 0))
        self.char_combo = ttk.Combobox(f, textvariable=self.character, state="readonly")
        self.char_combo.grid(row=2, column=1, sticky="ew", padx=6, pady=(6, 0))
        self.char_combo.bind("<<ComboboxSelected>>", self._on_character)
        ttk.Label(f, text="Body type:").grid(row=3, column=0, sticky="w", pady=(6, 0))
        self.body_combo = ttk.Combobox(f, textvariable=self.body, values=BODY_LABELS, state="readonly")
        self.body_combo.grid(row=3, column=1, sticky="ew", padx=6, pady=(6, 0))
        self.char_hint = ttk.Label(f, text="", foreground="#555", wraplength=560)
        self.char_hint.grid(row=4, column=1, columnspan=2, sticky="w", padx=6)

        adv = ttk.Frame(f)
        adv.grid(row=5, column=0, columnspan=3, sticky="ew", pady=(8, 0))
        ttk.Label(adv, text="Match height by:").pack(side="left")
        ttk.Radiobutton(adv, text="total height", value="TOTAL", variable=self.height_mode).pack(side="left", padx=4)
        ttk.Radiobutton(adv, text="shoulders", value="SHOULDERS", variable=self.height_mode).pack(side="left", padx=4)
        ttk.Label(adv, text="   Extra scale:").pack(side="left")
        ttk.Spinbox(adv, from_=0.5, to=2.0, increment=0.05, width=6, textvariable=self.height_scale).pack(side="left")
        adv2 = ttk.Frame(f)
        adv2.grid(row=6, column=0, columnspan=3, sticky="ew", pady=(6, 0))
        ttk.Checkbutton(adv2, text="Keep the avatar's own proportions", variable=self.keep).pack(side="left")
        ttk.Label(adv2, text="   Blend limb lengths toward the game body:").pack(side="left")
        ttk.Scale(adv2, from_=0.0, to=1.0, variable=self.conform, length=140).pack(side="left", padx=4)

        # 3. outfit parts
        f = ttk.LabelFrame(outer, text=" 3. Outfit parts and gear slots ", padding=8)
        f.grid(row=2, column=0, sticky="nsew", pady=(8, 0))
        outer.rowconfigure(2, weight=1)
        f.columnconfigure(0, weight=1)
        f.rowconfigure(0, weight=1)
        self.tree = ttk.Treeview(f, columns=("slot", "when"), height=5 if self._compact else 7,
                                 selectmode="browse")
        self.tree.heading("#0", text="Part (material)")
        self.tree.heading("slot", text="Follows gear slot")
        self.tree.heading("when", text="Shown")
        self.tree.column("#0", width=260)
        self.tree.column("slot", width=170)
        self.tree.column("when", width=130)
        self.tree.grid(row=0, column=0, sticky="nsew")
        sb = ttk.Scrollbar(f, orient="vertical", command=self.tree.yview)
        sb.grid(row=0, column=1, sticky="ns")
        self.tree.configure(yscrollcommand=sb.set)
        self.tree.bind("<<TreeviewSelect>>", self._on_select)
        ed = ttk.Frame(f)
        ed.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        ttk.Label(ed, text="Selected part follows:").pack(side="left")
        self.slot_combo = ttk.Combobox(ed, textvariable=self.sel_slot, values=[l for _k, l in SLOTS],
                                       state="disabled", width=18)
        self.slot_combo.pack(side="left", padx=4)
        self.slot_combo.bind("<<ComboboxSelected>>", self._on_edit)
        ttk.Label(ed, text="shown").pack(side="left")
        self.when_combo = ttk.Combobox(ed, textvariable=self.sel_when, values=[l for _k, l in WHEN],
                                       state="disabled", width=14)
        self.when_combo.pack(side="left", padx=4)
        self.when_combo.bind("<<ComboboxSelected>>", self._on_edit)
        ttk.Label(f, text="Example: Tops/Bottoms follow Body armour (shown while equipped), Shoes follow Feet; "
                          "you can change this later in game with F10.", foreground="#555", wraplength=700).grid(
            row=2, column=0, columnspan=2, sticky="w", pady=(4, 0))

        # 4. build
        f = ttk.Frame(outer)
        f.grid(row=3, column=0, sticky="ew", pady=(10, 0))
        f.columnconfigure(1, weight=1)
        self.build_btn = ttk.Button(f, text="Build and install avatar", style="Big.TButton", command=self.build)
        self.build_btn.grid(row=0, column=0, sticky="w")
        self.progress = ttk.Progressbar(f, mode="indeterminate")
        self.progress.grid(row=0, column=1, sticky="ew", padx=10)
        self.progress.grid_remove()
        ttk.Button(f, text="Open output folder", command=self.open_output).grid(row=0, column=2)
        ttk.Label(outer, textvariable=self.status, wraplength=720).grid(row=4, column=0, sticky="w", pady=(6, 0))
        self.log_text = tk.Text(outer, height=3 if self._compact else 7, wrap="word", state="disabled", font=("Consolas", 9))
        self.log_text.grid(row=5, column=0, sticky="nsew", pady=(4, 0))

        # installed avatars
        f = ttk.LabelFrame(outer, text=" Installed avatars ", padding=8)
        f.grid(row=6, column=0, sticky="ew", pady=(8, 0))
        f.columnconfigure(0, weight=1)
        self.installed = tk.Listbox(f, height=3)
        self.installed.grid(row=0, column=0, sticky="ew")
        side = ttk.Frame(f)
        side.grid(row=0, column=1, sticky="n", padx=(6, 0))
        ttk.Button(side, text="Remove", command=self.remove_selected).pack(fill="x")
        ttk.Button(side, text="Refresh", command=self.refresh_installed).pack(fill="x", pady=(4, 0))
        ttk.Button(side, text="Check game / show game log", command=self.show_diagnosis).pack(fill="x", pady=(4, 0))
        ttk.Label(outer, text="Only the chosen character changes. In game, F10 lets you move avatars to other "
                              "characters. Turn on subtitles and speaker names in the game options for lip sync.",
                  foreground="#555", wraplength=720).grid(
            row=7, column=0, sticky="w", pady=(6, 0))

    # ------------------------------------------------------------------ 3D preview
    PREVIEW_W, PREVIEW_H = 380, 520
    DEFAULT_EQUIPPED = ("Breast", "Gloves", "Boots")

    def _build_preview(self, parent):
        f = ttk.LabelFrame(parent, text=" Preview – what the character shows in game ", padding=8)
        f.grid(row=0, column=1, sticky="ns", padx=(10, 0))
        self._blank = tk.PhotoImage(width=self.PREVIEW_W, height=self.PREVIEW_H)
        self.preview_label = tk.Label(f, image=self._blank, compound="center", bg="#3a3e46", bd=0,
                                      text="Choose a .vrm file to see your avatar here", fg="#ddd",
                                      cursor="fleur")
        self.preview_label.grid(row=0, column=0, columnspan=4)
        self.preview_label.bind("<ButtonPress-1>", self._drag_start)
        self.preview_label.bind("<B1-Motion>", self._drag_move)
        self.preview_label.bind("<ButtonRelease-1>", self._drag_end)
        self.preview_label.bind("<MouseWheel>", lambda e: self._zoom(1.1 if e.delta > 0 else 1 / 1.1) or "break")
        self.preview_label.bind("<Button-4>", lambda e: self._zoom(1.1) or "break")
        self.preview_label.bind("<Button-5>", lambda e: self._zoom(1 / 1.1) or "break")
        for i, (label, yaw) in enumerate((("Front", 0.0), ("Back", math.pi), ("Left", -math.pi / 2),
                                          ("Right", math.pi / 2))):
            ttk.Button(f, text=label, width=7, command=lambda y=yaw: self._set_view(y)).grid(
                row=1, column=i, pady=(4, 0))
        ttk.Label(f, text="Drag to turn · scroll to zoom · click a part to select it", foreground="#555").grid(
            row=2, column=0, columnspan=4, sticky="w")

        g = ttk.LabelFrame(f, text=" Gear the character is wearing (tick = equipped) ", padding=6)
        g.grid(row=3, column=0, columnspan=4, sticky="ew", pady=(6, 0))
        self.equipped = {}
        for i, (slot, label) in enumerate(SLOTS[1:]):
            v = tk.BooleanVar(value=slot in self.DEFAULT_EQUIPPED)
            self.equipped[slot] = v
            ttk.Checkbutton(g, text=label, variable=v, command=self.render_preview).grid(
                row=i // 2, column=i % 2, sticky="w", padx=(0, 10))
        b = ttk.Frame(g)
        b.grid(row=6, column=0, columnspan=2, sticky="w", pady=(4, 0))
        ttk.Button(b, text="Everything", command=lambda: self._set_gear(True)).pack(side="left")
        ttk.Button(b, text="Nothing", command=lambda: self._set_gear(False)).pack(side="left", padx=4)
        ttk.Button(b, text="Typical armour", command=lambda: self._set_gear(None)).pack(side="left")
        self.preview_info = ttk.Label(f, text="", wraplength=self.PREVIEW_W, foreground="#333")
        self.preview_info.grid(row=4, column=0, columnspan=4, sticky="w", pady=(6, 0))

    def equipped_state(self):
        return {k: bool(v.get()) for k, v in self.equipped.items()}

    def visible_parts(self):
        eq = self.equipped_state()
        return {name for name in (self.preview.names if self.preview else [])
                if preview.part_visible(self.parts.get(name), eq)}

    def _set_gear(self, value):
        for k, v in self.equipped.items():
            v.set(k in self.DEFAULT_EQUIPPED if value is None else value)
        self.render_preview()

    def _set_view(self, yaw):
        self.view.update(yaw=yaw, pitch=0.0)
        self.render_preview()

    def _zoom(self, factor):
        self.view["zoom"] = min(4.0, max(0.5, self.view["zoom"] * factor))
        self.render_preview()

    def _drag_start(self, e):
        self._drag = (e.x, e.y, self.view["yaw"], self.view["pitch"], False)

    def _drag_move(self, e):
        if not self._drag:
            return
        x0, y0, yaw, pitch, _moved = self._drag
        if abs(e.x - x0) + abs(e.y - y0) > 3:
            self._drag = (x0, y0, yaw, pitch, True)
        self.view["yaw"] = yaw + (e.x - x0) * 0.012
        self.view["pitch"] = max(-1.2, min(1.2, pitch + (e.y - y0) * 0.008))
        self.render_preview(later=True)

    def _drag_end(self, e):
        if self._drag and not self._drag[4]:  # a click, not a drag: select the part under the mouse
            self.select_part_at(e.x, e.y)
        self._drag = None

    def select_part_at(self, x, y):
        if not self.preview:
            return None
        name = self.preview.pick(self.PREVIEW_W, self.PREVIEW_H, x, y, visible=self.visible_parts(),
                                 **self.view)
        if name and self.tree.exists(name):
            self.tree.selection_set(name)
            self.tree.see(name)
            self._on_select()
        return name

    def load_preview(self, path):
        try:
            self.preview = preview.AvatarPreview(path)
        except Exception as e:
            self.preview = None
            self.preview_label.configure(image=self._blank, text="No preview: %s" % e)
            return
        self.view = {"yaw": 0.0, "pitch": 0.0, "zoom": 1.0}
        self.render_preview()

    def render_preview(self, later=False):
        if later:  # coalesce mouse-move events
            if not self._render_pending:
                self._render_pending = True
                self.after(15, self.render_preview)
            return
        self._render_pending = False
        if not self.preview:
            return
        sel = self.tree.selection()
        img = self.preview.render(self.PREVIEW_W, self.PREVIEW_H, visible=self.visible_parts(),
                                  highlight=sel[0] if sel else None, **self.view)
        buf = io.BytesIO()
        img.save(buf, "PNG")
        self._photo = tk.PhotoImage(data=base64.b64encode(buf.getvalue()))
        self.preview_label.configure(image=self._photo, text="")
        visible = self.visible_parts()
        hidden = [n for n in self.preview.names if n not in visible]
        linked = [n for n in self.preview.names if (self.parts.get(n) or {}).get("slot")]
        text = "Showing %d of %d parts." % (len(visible), len(self.preview.names))
        if hidden:
            text += " Hidden with this gear: " + ", ".join(hidden) + "."
        if not linked:
            text += " No part follows a gear slot yet."
        if sel and sel[0] not in visible:
            text += " The selected part (%s) is hidden with this gear." % sel[0]
        self.preview_info.configure(text=text)

    # ------------------------------------------------------------------ characters
    def _fill_characters(self, key=None):
        names = [c["Name"] for c in self.characters] + [CHAR_PLAYER, CHAR_LATER]
        self.char_combo.configure(values=names)
        if key is None:
            key = self.character_key()
        if key == game.PLAYER_KEY:
            self.character.set(CHAR_PLAYER)
        elif key:
            c = next((c for c in self.characters if c["Uuid"] == key), None)
            self.character.set(c["Name"] if c else CHAR_LATER)
        elif not self.character.get():
            self.character.set(CHAR_PLAYER if self.settings.get("character_key") is None else CHAR_LATER)
        self._on_character()

    def selected_character(self):
        return next((c for c in self.characters if c["Name"] == self.character.get()), None)

    def character_key(self):
        if self.character.get() == CHAR_PLAYER:
            return game.PLAYER_KEY
        c = self.selected_character()
        return c["Uuid"] if c else ""

    def _on_character(self, _e=None):
        c = self.selected_character()
        if c:
            self.body.set(next((b for b in BODY_LABELS if b.startswith(c["BodyType"] + " ")), self.body.get()))
            self.body_combo.configure(state="disabled")
            self.char_hint.configure(text="Only %s will look like this avatar, in every save." % c["Name"])
        elif self.character.get() == CHAR_PLAYER:
            self.body_combo.configure(state="readonly")
            self.char_hint.configure(text="Only your own main character changes, in every save. Pick the body "
                                          "type you chose for them in character creation.")
        else:
            self.body_combo.configure(state="readonly")
            self.char_hint.configure(text="Nobody changes until you pick a character in game (F10). The avatar can "
                                          "only be used by characters with this body type.")

    # ------------------------------------------------------------------ helpers
    def log(self, msg):
        self.queue.put(("log", msg))

    def _poll(self):
        try:
            while True:
                kind, payload = self.queue.get_nowait()
                if kind == "log":
                    self.log_text.configure(state="normal")
                    self.log_text.insert("end", payload + "\n")
                    self.log_text.see("end")
                    self.log_text.configure(state="disabled")
                    self.status.set(payload.splitlines()[0][:200])
                elif kind == "done":
                    self._finish(*payload)
        except queue.Empty:
            pass
        self.after(100, self._poll)

    def refresh_game_status(self):
        g = self.game_dir.get()
        if not g or not os.path.isdir(os.path.join(g, "Data")):
            self.game_status.configure(text="Baldur's Gate 3 was not found. Press Change… and pick the game folder "
                                            "(the one that contains 'Data' and 'bin').", foreground="#b00")
            return False
        se = game.script_extender_installed(g)
        self.game_status.configure(
            text="Found. Script Extender: %s." % ("installed" if se else "will be installed automatically"),
            foreground="#070")
        return True

    def refresh_installed(self):
        self.installed.delete(0, "end")
        self._installed = game.installed_avatars()
        assigned = game.assignments()
        names = {c["Uuid"]: c["Name"] for c in self.characters}
        names[game.PLAYER_KEY] = "your own character"
        for d in self._installed:
            who = [names.get(k, "a character chosen in game") for k, v in assigned.items() if v == d.get("Id")]
            if d.get("ModUUID") and d["ModUUID"] not in (game.active_mod_uuids() or set()):
                who.append("SWITCHED OFF in the game's mod list – press Check game")
            if game.is_outdated(d):
                who.insert(0, "MADE BY AN OLDER VERSION – build it again")
            self.installed.insert("end", "%s   (%s body)   →  %s" % (
                d.get("Name", d.get("Id")), d.get("BodyType", "?"),
                ", ".join(who) if who else "not assigned yet (F10 in game)"))
        if not self._installed:
            self.installed.insert("end", "(none yet)")

    def choose_game(self):
        d = filedialog.askdirectory(title="Select the Baldur's Gate 3 folder (contains Data and bin)")
        if d:
            if not os.path.isdir(os.path.join(d, "Data")) and os.path.isdir(os.path.join(os.path.dirname(d), "Data")):
                d = os.path.dirname(d)
            self.game_dir.set(os.path.normpath(d))
            self.refresh_game_status()

    def choose_vrm(self):
        p = filedialog.askopenfilename(title="Choose your VRoid avatar",
                                       filetypes=[("VRoid / VRM avatar", "*.vrm"), ("All files", "*.*")])
        if p:
            self.load_vrm(p)

    def load_vrm(self, path, keep_parts=None):
        try:
            info, parts = builder.part_options(path)
        except Exception as e:
            messagebox.showerror(APP_NAME, "This file could not be read as a VRoid avatar:\n\n%s" % e)
            return
        for m, v in (keep_parts or {}).items():
            if m in parts:
                parts[m] = v
        self.vrm.set(path)
        if not self.name_var.get() or keep_parts is None:
            self.name_var.set(info.title)
        self.parts = parts
        self.tree.delete(*self.tree.get_children())
        for m, v in sorted(parts.items(), key=lambda kv: kv[1].get("slot", "") == ""):  # gear-linked first
            self.tree.insert("", "end", iid=m, text=m, values=self._row(v))
        self.status.set("%s: %d parts, %d expressions found." % (info.title, len(parts), len(info.expressions)))
        self.load_preview(path)

    @staticmethod
    def _row(v):
        if not v.get("slot"):
            return (SLOT_LABEL[""], "always")
        return (SLOT_LABEL.get(v["slot"], v["slot"]), WHEN_LABEL.get(v.get("show_when", "Equipped"), "while equipped"))

    def _on_select(self, _e=None):
        sel = self.tree.selection()
        if not sel:
            return
        v = self.parts[sel[0]]
        self.render_preview()
        self.slot_combo.configure(state="readonly")
        self.sel_slot.set(SLOT_LABEL.get(v.get("slot", ""), ""))
        self.when_combo.configure(state="readonly" if v.get("slot") else "disabled")
        self.sel_when.set(WHEN_LABEL.get(v.get("show_when", "Equipped"), WHEN_LABEL["Equipped"]))

    def _on_edit(self, _e=None):
        sel = self.tree.selection()
        if not sel:
            return
        slot = SLOT_ID.get(self.sel_slot.get(), "")
        when = WHEN_ID.get(self.sel_when.get(), "Equipped")
        self.parts[sel[0]] = {"slot": slot, "show_when": when if slot else "Always"}
        self.tree.item(sel[0], values=self._row(self.parts[sel[0]]))
        self.when_combo.configure(state="readonly" if slot else "disabled")
        self.render_preview()

    def open_output(self):
        d = self.settings.get("out_dir") or default_out_dir()
        os.makedirs(d, exist_ok=True)
        if sys.platform == "win32":
            os.startfile(d)  # noqa
        else:
            webbrowser.open("file://" + d)

    def remove_selected(self):
        sel = self.installed.curselection()
        if not sel or not self._installed:
            return
        d = self._installed[sel[0]]
        if messagebox.askyesno(APP_NAME, "Remove the avatar '%s' from the game?" % d.get("Name")):
            game.remove_avatar(d)
            self.refresh_installed()
            self.log("Removed %s." % d.get("Name"))

    def reactivate_if_needed(self):
        """Avatar packs the game switched off (e.g. because it was running during a build)
        are switched back on while the game is closed."""
        try:
            if not game.game_running():
                fixed = game.upgrade_packs()
                if fixed:
                    self.log("Updated older avatar pack(s) so the game keeps them switched on: " + ", ".join(fixed))
            old = [d.get("Name", "?") for d in game.installed_avatars() if game.is_outdated(d)]
            if old:
                self.log("Build again with this version (older builds stay invisible in game): " + ", ".join(old))
            off = game.inactive_avatars()
            if off and not game.game_running():
                game.reactivate(builder.RUNTIME_MOD)
                self.log("Switched back on in the game's mod list: " + ", ".join(d.get("Name", "?") for d in off))
        except Exception as e:
            self.log("Could not check the game's mod list: %s" % e)

    def diagnosis(self):
        names = {c["Uuid"]: c["Name"] for c in self.characters}
        return game.diagnose(self.game_dir.get(), builder.RUNTIME_MOD[2], names)

    def show_diagnosis(self):
        checks, logs = self.diagnosis()
        win = tk.Toplevel(self)
        win.title("Game check – " + APP_NAME)
        win.geometry("820x560")
        txt = tk.Text(win, wrap="word", font=("Consolas", 9))
        sb = ttk.Scrollbar(win, orient="vertical", command=txt.yview)
        txt.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        txt.pack(fill="both", expand=True)
        txt.tag_configure("ok", foreground="#070")
        txt.tag_configure("bad", foreground="#b00", font=("Consolas", 9, "bold"))
        txt.insert("end", "Checks\n")
        for ok, text in checks:
            txt.insert("end", ("  OK   " if ok else "  !!   ") + text + "\n", "ok" if ok else "bad")
        txt.insert("end", "\nLog written by the in-game mod (newest session)\n\n" + (logs or "(none yet)\n"))
        txt.configure(state="disabled")
        if game.inactive_avatars() or any(not ok and "NOT active" in t for ok, t in checks):
            bar = ttk.Frame(win, padding=6)
            bar.pack(side="bottom", fill="x", before=txt)

            def fix():
                if game.game_running():
                    messagebox.showwarning(APP_NAME, "Please close Baldur's Gate 3 first: it rewrites its mod list "
                                                     "when it exits.", parent=win)
                    return
                msg = game.reactivate(builder.RUNTIME_MOD)
                win.destroy()
                self.refresh_installed()
                messagebox.showinfo(APP_NAME, msg + "\n\nStart the game and load your save.")
                self.show_diagnosis()

            ttk.Label(bar, text="Some VRoid mods are switched off in the game's mod list.").pack(side="left")
            ttk.Button(bar, text="Switch them on", command=fix).pack(side="left", padx=8)
            self._fix_button = fix
        self._diag_window = win
        return checks

    # ------------------------------------------------------------------ build
    def options(self):
        return {
            "vrm": self.vrm.get(), "body_type": self.body.get().split()[0], "name": self.name_var.get().strip(),
            "out_dir": self.settings.get("out_dir") or default_out_dir(), "game_dir": self.game_dir.get(),
            "keep_proportions": bool(self.keep.get()), "conform": float(self.conform.get()),
            "height_mode": self.height_mode.get(), "height_scale": float(self.height_scale.get() or 1.0),
            "parts": dict(self.parts), "install": True,
            "character": ({"Key": self.character_key(), "Name": self.character.get()}
                          if self.character_key() else None),
        }

    def build(self):
        if self.busy:
            return
        if not self.refresh_game_status():
            messagebox.showwarning(APP_NAME, "Please select the Baldur's Gate 3 folder first.")
            return
        if not self.vrm.get() or not os.path.isfile(self.vrm.get()):
            messagebox.showwarning(APP_NAME, "Please choose your VRoid avatar (.vrm) first.")
            return
        if game.game_running() and not messagebox.askyesno(
                APP_NAME, "Baldur's Gate 3 is running. The game rewrites its mod list when it closes, which "
                          "can switch the new avatar off again.\n\nPlease close the game first. Build anyway?"):
            return
        opts = self.options()
        self.settings.update({k: opts[k] for k in ("vrm", "body_type", "name", "game_dir", "keep_proportions",
                                                    "conform", "height_mode", "height_scale", "parts")})
        self.settings["character_key"] = self.character_key()
        save_settings(self.settings)
        self.busy = True
        self.build_btn.configure(state="disabled")
        self.progress.grid()
        self.progress.start(12)
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")
        threading.Thread(target=self._build_thread, args=(opts,), daemon=True).start()

    def _build_thread(self, opts):
        try:
            result = run_build(opts, self.log)
            self.queue.put(("done", (True, result["message"], bool(opts.get("character")))))
        except Exception as e:
            self.log(traceback.format_exc())
            self.queue.put(("done", (False, str(e), False)))

    def _finish(self, ok, msg, assigned=False):
        self.busy = False
        self.progress.stop()
        self.progress.grid_remove()
        self.build_btn.configure(state="normal")
        self.refresh_game_status()
        key = self.character_key()
        self.characters = gamedata.known_characters(cache_dir())  # now read from the game itself
        self._fill_characters(key)
        self.refresh_installed()
        if ok:
            self.status.set(msg)
            after = ("Start Baldur's Gate 3 and load a save: the avatar is applied automatically."
                     if assigned else "Start Baldur's Gate 3, load a save and press F10 to choose which "
                                      "character uses the avatar.")
            messagebox.showinfo(APP_NAME, msg + "\n\n" + after)
        else:
            self.status.set("Build failed: " + msg)
            messagebox.showerror(APP_NAME, "The avatar could not be built:\n\n" + msg)


def run_build(opts, log=print):
    """The whole job behind the button (also used by the self-test)."""
    divine = tools.Divine(opts.get("divine") or tools.ensure_lslib(log), log)
    opts = dict(opts)
    opts["divine"] = divine
    opts.setdefault("runtime_pak", runtime_pak())
    result = builder.Builder(opts, log).run()
    if opts.get("install") and opts.get("game_dir") and not game.script_extender_installed(opts["game_dir"]):
        log("Installing the BG3 Script Extender...")
        try:
            tag = tools.install_script_extender(game.bin_dir(opts["game_dir"]))
            log("Script Extender %s installed" % tag)
            result["message"] += " Script Extender installed."
        except Exception as e:
            log("Could not install the Script Extender automatically: %s" % e)
            result["message"] += (" Note: the Script Extender could not be installed automatically (%s); "
                                  "install it with BG3 Mod Manager." % e)
    return result


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "--selftest":
        return selftest(argv[1:])
    app = App()
    app.mainloop()
    return 0


def selftest(args):
    """Non-interactive check used by the release build: opens and closes the window, reads a VRM."""
    report = {"version": VERSION, "python": sys.version, "frozen": bool(getattr(sys, "frozen", False))}
    try:
        import numpy
        import PIL
        report["numpy"] = numpy.__version__
        report["pillow"] = PIL.__version__
        report["runtime_pak"] = bool(runtime_pak())
        app = App()
        app.update()
        if args and args[0].lower().endswith(".vrm"):
            app.load_vrm(args[0])
            report["parts"] = app.parts
            app.update()
            report["preview"] = {"triangles": app.preview.triangles if app.preview else 0,
                                 "shown": sorted(app.visible_parts()),
                                 "image": bool(getattr(app, "_photo", None))}
            if not app.preview:
                raise RuntimeError("3D preview failed")
            from . import dds, gltf
            g = gltf.Gltf(args[0])
            if g.json.get("images"):
                rgba = builder.decode_image(g.image_bytes(0))
                report["texture"] = [list(rgba.shape), len(dds.encode(rgba)[0])]
        app.destroy()
        report["ok"] = True
    except Exception:
        report["ok"] = False
        report["error"] = traceback.format_exc()
    out = next((a for a in args if a.endswith(".json")), None)
    text = json.dumps(report, indent=1)
    if out:
        with open(out, "w", encoding="utf-8") as f:
            f.write(text)
    else:
        print(text)
    return 0 if report["ok"] else 1
