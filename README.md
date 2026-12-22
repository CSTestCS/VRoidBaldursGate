# VRoid Avatars for Baldur's Gate 3

Replace a specific character in Baldur's Gate 3 (Steam) – Shadowheart, Astarion, your own Tav, … –
with your own VRoid Studio avatar. Only that character changes; everyone else of the same race and
body type keeps their normal look.

* The avatar is driven by the character's own skeleton, so it plays all of the game's
  animations, while keeping **its own proportions** (or the game body's, if you prefer).
* It is **scaled to the character's height**.
* Its VRoid blend shapes are used for **lip sync** with the dialogue and to show the
  character's **mood** (happy, angry, sad, surprised, relaxed, plus blinking).
* You decide which parts of the avatar's outfit belong to which **gear slot**, so the avatar
  shows its jacket only while body armour is equipped, its shoes only with boots, and so on.

## How to use it

1. Download **`dist/VRoidBG3AvatarMaker.exe`** and double-click it. Nothing needs to be
   installed. (Windows may show "Windows protected your PC" because the program isn't signed:
   click *More info*, then *Run anyway*.)
2. The program finds Baldur's Gate 3 by itself (or press *Change…* and pick the game folder).
3. *Browse…* to your avatar exported from VRoid Studio (`.vrm`, VRM 0.x or 1.0).
4. Pick the **character to replace**: a companion (its body type is filled in for you, read from
   your game's own data), *My own character* (then pick the body type you gave them in character
   creation), or *Decide later in game*.
5. Check the outfit parts list: pieces like *Tops*, *Bottoms* and *Shoes* are already linked to
   body armour and boots. Select a part and choose its gear slot and whether it is shown while
   the slot is equipped or while it is empty (e.g. underwear). Up to 6 linked parts.
6. Check the **3D preview** on the right. Tick and untick the gear slots under it (helmet, body
   armour, gloves, boots, cloak, camp clothes, …) to see exactly which parts of the outfit the
   character will show in game with that gear, using the same rule as the in-game mod. Drag to turn
   the model, scroll to zoom; clicking a part on the model selects it in the list (and the selected
   part is highlighted on the model), so you can see what each entry is.
7. Press **Build and install avatar**.

That's all. The first time, the program also downloads what it needs: LSLib (Norbyte's converter
for BG3 files), a private copy of the .NET runtime LSLib runs on (only if .NET isn't already
installed; nothing is installed system-wide), and the BG3 Script Extender, which it puts into the
game's `bin` folder. It then installs the *VRoid Avatars* mod and your avatar pack into the game
and activates both. The first build reads the game's resource files and takes a few minutes; later
builds take seconds. Start the game and load a save: the chosen character already looks like your avatar. The
*Installed avatars* list shows who uses which avatar and lets you remove an avatar again.

## In the game

Load a save and press **F10** to open the *VRoid Avatars* window:

* **Characters**: see or change which character uses which avatar (an avatar can only be used by
  characters with the body type it was built for). *Every save* makes the choice global;
  otherwise it is stored in the current save.
* **Outfit Parts**: change which gear slot each outfit part follows, live.
* **Face**: lip sync on/off, speaking speed, mouth and expression strength, expressions from
  dialogue words and from combat/health/statuses, blinking, and which avatar moves its mouth
  when a subtitle line has no speaker name.
* **Diagnostics**: re-apply avatars, list the meshes on a character, show the on-screen texts
  the lip sync reads, and the mod's log.

**Turn on subtitles and speaker names** in the game's options: lip sync and dialogue mood are
read from the subtitles (Script Extender mods can't access the voice audio).

## Options in the program

* **Match height by**: total height, or shoulder height (keeps hands and weapons closer to where
  the animations expect them). *Extra scale* makes the avatar taller or smaller.
* **Keep the avatar's own proportions** (on by default) ships a skeleton with your avatar's own
  joint positions. *Blend limb lengths toward the game body* moves them towards the game's
  (all the way right = exactly the game's limbs). Turning *Keep* off uses the game's skeleton,
  which is the most compatible choice if animations look wrong.

Each build is also saved in *Documents\VRoid BG3 Avatars* as a `.pak` and a BG3 Mod Manager
`.zip`, if you prefer to manage mods yourself. `dist/VRoidAvatars.zip` is the in-game mod on its
own, for BG3 Mod Manager (the program installs it automatically).

## How it works

* **The program** reads the game body's skeleton from your own game files (through LSLib) and
  your VRM, turns and scales the avatar, maps the VRM humanoid bones to BG3's bones, poses the
  avatar into BG3's rest pose, transfers the skin weights (including twist bones), and writes GR2
  models with the VRoid blend shapes. Visual, material, texture, skeleton and character-visual
  resources are cloned from the game's own templates, with one character visual per combination
  of linked outfit parts. No game files are shipped.
* **The in-game mod** (Script Extender Lua) swaps the visual of each assigned character – and
  only that character – to the avatar's character visual that matches the currently equipped gear,
  and re-applies it when equipment changes. It first switches the character's own visual component;
  if that doesn't show the avatar, it gives the character a private copy of its template. It never
  edits a template that other characters also use (many characters of one race and body type share
  one). The client checks that the avatar is really shown before a method is kept. When a save is
  loaded, anyone showing an avatar they weren't given (e.g. from version 1.0.0, which could change
  a shared template and so a whole race) gets their own look back. On the client, subtitles are turned into visemes (aa/ih/ou/ee/oh)
  and moods and written to the avatar's blend shapes each frame.

## Limitations and honesty

* **This was built without being able to run Baldur's Gate 3.** It follows the Script Extender
  and LSLib source code and the modding community's documentation. What is tested:
  * the in-game Lua logic, in a simulation of the game API (`tests/test_runtime_lua.py`);
  * the whole avatar build, on two VRoid sample avatars (VRM 0.x and 1.0) against a synthetic
    BG3-style game install (`tests/test_builder.py`), with a stand-in converter and with **real
    LSLib** (the GR2 models, LSF resources and `.pak` files are read back by LSLib), checking
    that bone orientations match the game skeleton, limbs follow the game's pose, the height
    matches and the lip-sync shapes survive;
  * the program window, driven like a user: choose a VRM, change a gear slot, build, install,
    remove (`tests/test_gui.py`);
  * the Windows build: `.github/workflows/windows.yml` runs all of the above on Windows, builds the
    `.exe`, launches it, and commits it with `dist/windows-test-report.txt`.

  What could not be tested is the game itself: whether the engine accepts the generated
  resources, how the swap behaves in every situation, and BG3's real bone names (they are read
  from your game files at build time; the mapping has name and position fallbacks).
* The 3D preview shows your VRM as it is (its own pose and proportions, simple flat shading), with
  the outfit parts the chosen gear would show. It doesn't show the game's armour or the
  height/limb adjustments made when building.
* Lip sync is an approximation from subtitle text and timing, not from the audio.
* Gear on the avatar: by default the game's own armour meshes are hidden so the avatar's outfit
  parts can be used instead (*Hide BG3 armour meshes on avatars* in the Characters tab).
* An avatar is built for one body type; build it again for other body types.
* Textures are stored uncompressed, so avatar packs are fairly large (30–60 MB is normal).

## Troubleshooting

* **"Granny2.dll is required for compressed GR2 files"** (version 1.2.0 and older): the game's
  models are compressed and LSLib needs granny2.dll to read them. Since 1.2.1 the program gets it
  by itself: from the game folder if present, otherwise once from Norbyte's LSLib v1.15.13 release
  (checked against a fixed fingerprint). If that download is blocked, put granny2.dll from that
  release next to Divine.exe in `%LOCALAPPDATA%\VRoidBG3Builder\lslib\...\Tools`.
* **Avatar doesn't appear**: no key is needed – avatars are applied about 1.5 s after a save
  loads. Close the game, open the avatar maker and press **Check game / show game log**: it checks
  the Script Extender, that the mods are active in the game's mod list and who uses which avatar,
  and shows the log the in-game mod wrote while you played (which character it recognised as your
  own, which method it used, and any error). If something is wrong in game you also get an
  on-screen message. Build with the game closed: the game rewrites its mod list when it exits.
* **"avatar … is not installed" / "Found 0 avatar pack(s)" in the game log**: the game switched the
  avatar pack off in its mod list (it does that when its list is changed while it is running, and
  packs made by 1.2.2 or older declared a dependency it rejected). Close the game and start the
  avatar maker: it fixes older packs and switches them back on by itself; *Check game* also has a
  *Switch them on* button.
* **Avatar built with 1.2.7 or older is invisible / frozen / the original body shows**:
  build the avatar again with the current version (the installed list marks such packs).
  Since 1.2.8 the character itself is never changed: its template, visual and animated rig
  stay exactly as they are (anything older versions changed is put back when you load).
  The avatar is added to it the way a character-creation head or hairstyle is, with a
  skeleton of its own that follows the character's animations, and the character's own
  meshes are hidden (not removed) while the avatar is shown.
* **Original character hidden but no avatar** ("Avatar not visible … with any method"): packs
  made by 1.2.3 or older stored the avatar's model definitions where the game doesn't read them.
  Close the game and start the avatar maker; it fixes installed packs by itself. If it still
  happens, the game log line "Avatar resources on …" says what the game did and didn't load.
* **Avatar still doesn't appear**: in the F10 window open *Diagnostics*, press *Re-apply all avatars*;
  in *Characters* try the other *Method*. The Script Extender's console (and the mod's log in
  *Diagnostics*) shows what happened.
* **Animations look wrong / body distorted**: rebuild with *Keep the avatar's own proportions*
  off, or move the *Blend limb lengths* slider to the right.
* **No lip sync**: subtitles and speaker names must be on. *Diagnostics > Show on-screen texts*
  shows what the mod can read; the subtitle patterns can be edited there.
* Your original `modsettings.lsx` is backed up as `modsettings.lsx.vroid-backup` whenever the
  program changes the active mods.

## Development

* `app/` – the program (Python: numpy, Pillow, tkinter); `app/VRoidBG3AvatarMaker.py` is the
  entry point.
* `runtime_mod/` – the Script Extender mod (Lua).
* `tools/build_release.py [--exe]` – builds `dist/` (the `.exe` needs PyInstaller on Windows).
* `tests/` – the tests listed above: `python tests/test_builder.py avatar.vrm [--shared-skeleton]`
  (set `REAL_DIVINE` to a Divine executable to use real LSLib), `python tests/test_gui.py avatar.vrm`,
  `python tests/test_runtime_lua.py` (needs `lupa`).

Credits: Norbyte's [BG3 Script Extender](https://github.com/Norbyte/bg3se) and
[LSLib](https://github.com/Norbyte/lslib) (downloaded by the program, not bundled; granny2.dll comes from LSLib v1.15.13), the BG3
modding community wiki, and pixiv's VRM specification.
