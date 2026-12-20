# VRoid Avatars for Baldur's Gate 3

Replace any character in Baldur's Gate 3 (Steam) with your own VRoid Studio avatar.

* The avatar is driven by the character's own skeleton, so it plays all of the game's
  animations, while keeping **its own proportions** (or the game body's, if you prefer).
* It is **scaled to the character's height**.
* Its VRoid blend shapes are used for **lip sync** with the dialogue and to show the
  character's **mood** (happy, angry, sad, surprised, relaxed, plus blinking).
* You decide which parts of the avatar's outfit belong to which **gear slot**, so the avatar
  shows its jacket only while body armour is equipped, its shoes only with boots, and so on.

Everything is done with buttons: no command prompt, no `.bat` files.

## What you get (in `dist/`)

| File | What it is |
|---|---|
| `vroid_bg3_avatar_builder.zip` | Blender add-on that turns a `.vrm` into an avatar pack and installs everything. It carries the in-game mod, so it is the only file you need. |
| `VRoidAvatars.zip` | The in-game mod, for BG3 Mod Manager users who prefer to install it themselves. |
| `VRoidAvatars.pak` | The same mod as a bare `.pak`. |

## Install (once)

1. Install **Blender 4.2 or newer** (free, blender.org or Steam).
2. In Blender: *Edit > Preferences > Get Extensions*, open the drop-down arrow at the top right,
   choose **Install from Disk…** and pick `vroid_bg3_avatar_builder.zip`.
3. In the 3D viewport press **N** and open the **VRoid BG3** tab. In *1. One-time setup*:
   * The game folder is found automatically for Steam (press the magnifier if it isn't).
   * **Download** LSLib (Norbyte's converter for BG3 files).
   * **Get .NET 8** opens Microsoft's download page; install the *.NET Desktop Runtime 8*
     (LSLib needs it).
   * **Install** the Script Extender (or use BG3 Mod Manager: *Tools > Download and Extract
     the Script Extender*).
   * **Install VRoid Avatars Mod** copies the mod to the game and activates it.

If you use **BG3 Mod Manager**, press *Refresh* after building: the mods appear in the active
list. Keep *VRoid Avatars* above the avatar packs and *Save Order*.

## Make an avatar

In the **VRoid BG3** tab:

1. **VRM file**: your avatar exported from VRoid Studio (VRM 0.x or 1.0).
2. **Body type**: the body of the characters you want to replace (e.g. *HUM_F* for Shadowheart,
   *GTY_F* for Lae'zel…). Build once per body type you need.
3. **Match height by**: total height, or shoulder height (keeps hands and weapons closer to
   where the animations expect them). *Extra scale* lets you make the avatar taller or smaller.
4. **Keep avatar proportions** (on by default) ships a skeleton with your avatar's own joint
   positions. *Conform limb lengths* blends towards the game body (1 = exactly the game's limbs).
5. **Read Outfit Parts** lists the avatar's materials. Link outfit pieces to gear slots:
   * *Show when equipped*: e.g. the jacket only appears while body armour is worn.
   * *Show when empty*: e.g. underwear or bare feet that appear when the slot is empty.
   * *Always visible*: skin, face, hair, eyes.
   Up to 6 linked parts per avatar. Common VRoid names are pre-filled (Tops/Bottoms > Body
   Armour, Shoes > Boots…).
6. **Build Avatar Pack**. With *Install into the game* checked, the pack is copied to the game and
   activated. The pack (`.pak`) and a BG3 Mod Manager `.zip` are also saved in the output folder
   (*Open Output Folder*).

The first build reads the game's resource files and takes a few minutes; later builds take
seconds.

## In the game

Press **F10** to open the *VRoid Avatars* window:

* **Characters**: choose an avatar for each party member or origin character. *Every save*
  makes the choice global; otherwise it is stored in the current save.
* **Outfit Parts**: change which gear slot each outfit part follows, live.
* **Face**: lip sync speed and strength, mood from dialogue text, mood from combat/health/
  statuses, blinking, and what to do when the speaker can't be identified.
* **Diagnostics**: re-apply avatars, list the meshes on a character, show the on-screen texts
  the lip sync reads, and the mod's log.

**Turn on subtitles and speaker names** in the game's options: lip sync and dialogue mood are
read from the subtitles (Script Extender mods can't access the voice audio).

Console command (Script Extender console): `!vroid list`, `!vroid apply <uuid> <avatarId>`,
`!vroid clear <uuid>`.

## How it works

* **Builder (Blender add-on)**: imports the game's body skeleton (from your own game files via
  LSLib) and the VRM, faces and scales the avatar, maps the VRM humanoid bones to BG3's bones,
  poses the avatar into BG3's rest pose, transfers the skin weights (including twist bones),
  and exports GR2 models with the VRoid blend shapes. Visual, material, texture, skeleton and
  character-visual resources are cloned from the game's own templates, with one character
  visual per combination of linked outfit parts.
* **Runtime (Script Extender Lua mod)**: swaps a character's visual to the avatar's character
  visual that matches the currently equipped gear, and re-applies it when equipment changes.
  Two swap methods are tried, and the client checks that the avatar is really shown before the
  method is kept. On the client, subtitles are turned into visemes (aa/ih/ou/ee/oh) and moods,
  and written to the avatar's blend shapes each frame.

## Limitations and honesty

* **This was built without being able to run Baldur's Gate 3.** It follows the Script Extender
  and LSLib source code and the modding community's documentation. What was tested:
  * the in-game Lua logic, in a simulation of the game API (`tests/test_runtime_lua.py`);
  * the whole Blender build pipeline, on two VRoid sample avatars (VRM 0.x and 1.0) against a
    synthetic BG3-style game install (`tests/test_builder_bpy.py`), both with a stand-in converter
    and with **real LSLib** built from source (the GR2 models, LSF resources and `.pak` files it
    produces are read back by LSLib);
  * installing the add-on in Blender and driving it through its buttons
    (`tests/test_addon_install_bpy.py`).

  What could not be tested is the game itself: whether the engine accepts the generated
  resources, how the swap behaves in every situation, and BG3's real bone names (they are read
  from your game files at build time; mapping has name and position fallbacks).
* Lip sync is an approximation from subtitle text and timing, not from the audio.
* Gear on the avatar: by default the game's own armour meshes are hidden so the avatar's outfit
  parts can be used instead (*Hide BG3 armour meshes on avatars* in the Characters tab).
* An avatar is built for one body type; build it again for other body types.
* Textures are stored uncompressed, so avatar packs are fairly large (30–60 MB is normal).

## Troubleshooting

* **Avatar doesn't appear**: open *Diagnostics*, press *Re-apply all avatars*; in *Characters* try the
  other *Method*. Make sure the Script Extender is installed and both mods are active.
* **Animations look wrong / body distorted**: rebuild with *Keep avatar proportions* off (uses the
  game skeleton; most compatible), or raise *Conform limb lengths*.
* **No lip sync**: subtitles and speaker names must be on. *Diagnostics > Show on-screen texts*
  shows what the mod can read; the subtitle patterns can be edited there.
* **Build fails mentioning .NET**: install the .NET 8 Desktop Runtime (*Get .NET 8* button).
* Your original `modsettings.lsx` is backed up as `modsettings.lsx.vroid-backup` before the
  add-on activates mods.

## Development

* `runtime_mod/` – the Script Extender mod (Lua).
* `blender_addon/vroid_bg3_builder/` – the Blender add-on.
* `tools/build_release.py` – builds `dist/`.
* `tests/` – the tests listed above (Blender ones run with the `bpy` Python module:
  `python tests/test_builder_bpy.py avatar.vrm [--shared-skeleton]`; set `REAL_DIVINE` to a Divine
  executable to use real LSLib).

Credits: Norbyte's [BG3 Script Extender](https://github.com/Norbyte/bg3se) and
[LSLib](https://github.com/Norbyte/lslib) (downloaded by the add-on, not bundled), the BG3
modding community wiki, and pixiv's VRM specification.
