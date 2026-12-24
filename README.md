# Ghost Recon Future Soldier importer for Blender

A Blender 5.2 add-on that imports models, textures, rigs, animations and levels
from your own copy of *Tom Clancy's Ghost Recon Future Soldier* (Xbox 360). It
reads the game's `Yeti.big` archives directly. No game data is included.

## Install

1. Zip the `grfs_importer/` folder, or build it with
   `blender --command extension build --source-dir grfs_importer`.
2. In Blender, go to **Edit ▸ Preferences ▸ Get Extensions**. Open the ▾ menu
   and choose **Install from Disk…**.
3. In the add-on's preferences, set **Game data** to one of these:
   - the folder that holds `Yeti.big` to `Yeti.big3`. For the GRFS Recompiled
     launcher this is `~/Library/Application Support/GRFS Recompiled/Game`,
     which is filled in automatically if it exists.
   - the game's Xbox 360 disc image.

The add-on imports what is on the game disc. It works with an installation that
has Title Update 3 or DLC, but does not import the assets those add. If you used
launcher 3.1.3 to 4.1.4, choose `Game`, not `Game-TU3`: newer launchers remove
the second folder. [docs/GAME_DATA.md](docs/GAME_DATA.md) has the details.

## Use

Open the 3D viewport sidebar (**N**) and go to the **GRFS** tab.

1. **Scan Game Data** reads the index and lists importable assets. The first
   scan takes about a minute. After that the catalogue loads from a cache, and
   the list comes back by itself when Blender restarts or a file is opened,
   until you scan again.
2. Pick a category:
   - Levels
   - Characters
   - Rigged props
   - Weapon parts (weapons, their inner parts and the shared attachments; these
     are also listed under Rigged props or Static meshes)
   - Static meshes
   - Textures
   - Animations
   - Skeletons
3. Optionally, filter the list with its search box.
4. Click **Import**.

The archive has no file names, so assets are listed by their 32-bit key with a
short description. Where the game keeps an editor name for something that uses
the asset, the label shows it, for example `A503C11F  Kozak  (89 bones, root
Hips, 3 mat)` or `53200238  PRO-GLO-DeskC  (1 mat)`. These come from collision
names, action sets, loaders and rig names; you can search for them. Clips
show their animation bank (for example `bank 2229A577`), so you can search for
a bank's key to list its clips. Levels show their world-group name when the game stores one (only 12 levels do).
To find a mission or multiplayer map, look up its level keys in
[docs/GAME_DATA.md](docs/GAME_DATA.md#which-level-is-which).
Weapon parts show their bank and element and the weapon that loads them, for
example `3E20BEAC  WeaponsCommon 69:104  part of weapon 43`; search for
`weapon 43` to list that weapon and the parts only it loads (shared parts say
`part of 9 weapons`). Parts are imported at their own
origin. Skinned ones line up with their weapon, while sights and bipods still
need placing by hand (ASSET_FORMATS.md §3.10).

Notes by asset type:
- **Meshes** come in at their most detailed level only. Turn on **Lower LODs**
  to add the other levels as hidden objects named `…_lod1`, `…_lod2`.
- **Characters** come in with the clips the game gives them (**Animations**,
  on by default). The first **Clips** of them (20 by default, 0 for all; a
  Ghost has over 2,000) become actions, and the first plays. Under Animations,
  **Only this character's clips** lists all of them for the selected armature.
  Clips are imported as the game stores them, so some (vehicles and props made
  for one scene, such as NIG-010-REA-Boat `6614DE3B`) put the model where it
  was in that scene, tens of metres from the origin. Tick **Rest pose** to
  import the clips without playing any, so the model stays at the origin.
  The actions belong to the armature (`…_rig`): select it, not the mesh, to
  pick a clip in the Action Editor.
- A few visuals have a second piece stored away from the origin in the game
  data itself, e.g. DFXDAGSedan `782273B7`, whose unskinned `_part1` copy sits
  at about (333, 490, −18).
- **Animations** go onto the active armature. Bones are matched by the CRC-32
  of their names, so a clip works on any skin or rig that has those bones. If
  no armature is active, the shared human rig is imported first.
- With **Only clips for the active armature** on, the Animations list shows
  only clips for which the selected armature has at least half of the bones.
- **In place** takes the root motion off the Hips, so walks and runs stay on
  the spot. The character keeps the clip's first position and facing.
- **Cutscene clips** also bring in their cameras and props as animated
  objects. The first camera becomes the scene camera. Turn on **Root motion
  empty** to see the character's ground trajectory.
- **Levels** come in as one collection per world, with linked duplicates of
  each placed mesh. Under the list you can turn on **Baked vertex colours** and
  **Collision hulls**. Large levels (2,000–5,000 objects) take a while,
  especially with textures on.
  - To import only part of a level, click **List Worlds** and untick the
    worlds you don't want.

**File ▸ Import ▸ Ghost Recon FS asset (by key)** imports any asset by its hex
key. It accepts visuals, textures, materials, rigs, clips and levels. It also
accepts geometry and buffer keys, which it resolves to the visual that uses
them.

## Status

Every texture, mesh, rig, clip and level in the archive decodes.

Materials are rebuilt from the game's own shader graphs: Base Color, Alpha,
Normal, Emission, Specular and Roughness are wired as the shader wires them,
including masks, tints, per-material colours (such as vehicle paint) and
vertex colour. Lighting, reflections, thermal vision and animated effects are
left out. Each shader's notes and node list are in a text block
`shader_<key>`.

See [docs/ROADMAP.md](docs/ROADMAP.md).

## Documentation

| Document | What it covers |
| --- | --- |
| [docs/GAME_DATA.md](docs/GAME_DATA.md) | Which files the add-on needs and where the launcher puts them; title updates and DLC; missions and maps by level key |
| [docs/YETI_FORMATS.md](docs/YETI_FORMATS.md) | Byte-level reference for the archives and every asset type, with worked examples |
| [docs/FORMATS.md](docs/FORMATS.md) | Which module implements each format, and how the data becomes Blender objects |
| [docs/ROADMAP.md](docs/ROADMAP.md) | What works and what is next |

The evidence behind the formats is in `docs/ASSET_FORMATS.md` of the
[GRFS-AppleSilicon](https://github.com/Tzeentchnet/GRFS-AppleSilicon)
repository. Links to it in these documents expect that repository to be cloned
next to this one, in a folder named `GhostReconFS`.

## Using the parsers without Blender

The parsers in
`grfs_importer/yeti/` do not need Blender. You can use them from any Python
with numpy:

```python
from grfs_importer.yeti.big import YetiBig
from grfs_importer.yeti import mesh, texture

big = YetiBig("~/Library/Application Support/GRFS Recompiled/Game")
m = mesh.load(big, 0xA503C11F)
print(m.buffers.positions().shape, len(m.skin))
```

## Testing

```
/Applications/Blender.app/Contents/MacOS/Blender -b --factory-startup -P tests/blender_smoke.py
```

The test needs the game data, found at the default path or through
`GRFS_GAME`. It imports:
- textures of every common format;
- static meshes;
- a character with version 4 and version 6 clips, an in-place walk and a
  cutscene with cameras;
- the browser catalogue, checking clip banks and the armature filter;
- a reference rig with a clip;
- a full level with collision;
- one world of another level.

`tests/lzx_fallback.py` (run with Blender's Python) checks the pure-Python LZX
decoder against the native one.
