# GRFS Blender importer: roadmap

Target: a **Blender 5.2** add-on (extension format). It imports characters,
props, textures, rigs, animations and levels from the user's own copy of Ghost
Recon Future Soldier (Xbox 360). The source can be the recomp launcher's
`Game/` folder or the disc image.

Format reference: [ASSET_FORMATS.md](https://github.com/Tzeentchnet/GRFS-AppleSilicon/blob/main/docs/ASSET_FORMATS.md).
How the code maps to it: [FORMATS.md](FORMATS.md).
Byte-level reference: [YETI_FORMATS.md](YETI_FORMATS.md).
Where the game files are, title updates and DLC: [GAME_DATA.md](GAME_DATA.md).

## Status

| Area | State |
| --- | --- |
| ISO / folder access, `Yeti.big` + LZX, index, group entries | done |
| LZX: native C (macOS universal, Windows x64 prebuilt; compiled on demand elsewhere) and pure-Python fallback | done. Python fallback checked against C on real pages. The Windows DLL and macOS x86_64 slice are built but not run (no Windows or Rosetta here). |
| Textures: all formats (DXT1, DXT3, DXT5, DXN, CTX1, BGRA8, L8), zlib and raw chunks | done (20,793 / 20,793) |
| Static meshes: positions, 3 UV sets, colour, custom normals, per-batch materials, multi-part visuals, levels of detail (lower LODs optional) | done |
| Materials: type 38 shader graphs translated to Blender nodes (Base Color, Alpha, Normal, Emission, Specular, Roughness), type 30 material inputs, texture stages; label rules as fallback; screen-space effects hidden | done for 6,663 / 6,985 materials; blend modes and wrap modes not decoded |
| Skinned meshes, type 35 skins, type 134 rigs (10) | done |
| Clips: versions 4, 5, 6; every track format and channel | done (6,745 / 6,745 decode) |
| Cinematic cameras and objects (kind 9), root motion (kind 1) as an empty or removed for in-place clips | done |
| Clip banks (48, 49) in the browser; filter clips by the active armature's bones | done (4,957 / 6,745 clips are in a bank) |
| Levels: world collections, linked duplicates, world picker | done |
| Baked colours (type 28), collision hulls with faces and surface tags | done (both optional) |
| Browser, catalogue cache (restored at start-up), import by key | done |
| Editor names in the browser (collision, action-set, loader, rig names) | done for 10,159 visuals and all rigs; 73 characters still unnamed |
| Characters import with their own clips (type 111 sets, type 19 action sets) | done (437 / 748 skinned visuals reach clips) |
| Headless smoke test, LZX fallback test | done |

## Next

### Archive
- Fix the payload length in `YetiBig.read_split`: it returns 4 bytes too many.
  `banks.read_table` and `mesh.parse_buffers` rely on them and must change in the
  same commit ([FORMATS.md](FORMATS.md#code-map)).
- Read `tu2.big` and `tu3.big` (ASSET_FORMATS.md §2.4). The layout is known; it
  needs a second kind of part without a page table, and entries that override the
  disc's. The gain is small: three moved objects and one new collision hull.
- Check whether `dlc1.big`–`dlc3.big` use the same layout. If they do, this
  brings in the DLC maps and weapons, with their real names. It needs someone
  who has the DLC installed.

### Weapons
- Place sights, bipods and other static parts with the weapon's hooks (type
  125, ASSET_FORMATS.md §3.10). First find out which `Hook Group n` is which
  attachment slot, for example by comparing the hook positions of rifles with
  known rails.

### Materials
- Decode the type 30 blend mode. Byte 1 bit 0 is "uses alpha"; additive
  and multiply blending are not told apart yet, so additive materials are
  imported as alpha-masked.
- Shader graphs: work out MainOutput slots 1, 12, 14, 16 and 22, and the
  exact ColorSelectorSmooth curve. Translate common CustomCode snippets
  (most blend two inputs or apply a fresnel) instead of passing `Input1`.
- Type 30: decode the sampler bytes (wrap modes → image extension) and the
  block before them.
- Find the multiplier the shaders apply to type 28 baked colours. It is
  probably a constant node next to `eSID_VertexColor` in the graph. Until
  then, scale by 2–4 by eye.
- Check the normal maps' green-channel convention against Blender's.

### Animation
- Find clips for the 311 skinned visuals that reach none. Their objects may
  get them through levels (54 → 48) or through other characters' sets.
- Order a character's clips usefully (idle first). Bank order is used now,
  and the bank payload may say which clip is the default.
- Import `.aev` events (51) as timeline markers. Versions 1 and 4 read as
  intervals with a bone hash (ASSET_FORMATS.md §3.6), but 116 of them have
  longer records, and versions 5 and 6 (most events) are packed differently.
  Events carry hashes, not names, so markers would be named by hash.
- Show the 1,788 clips outside any bank by the action set (19) or level that
  uses them.
- Decode the bank payload (per-clip entries with floats, probably blend or
  playback settings).
- Decide what cameras without a translation (11) are attached to.

### Levels
- Show the mission or map in the browser instead of only the key. The table is
  in [GAME_DATA.md](GAME_DATA.md#which-level-is-which) and can be built from the
  codes in each level's sound names.
- Pose objects that have a type 117 skeleton set (flag 0x400000). They are
  characters; today they stand in bind pose.
- Multi-part visuals place all parts, so destructible props can show their
  intact and destroyed parts together. Identify state parts and hide them.
- Decode the type 80 surface table and types 84/78/79. The physics materials it
  probably selects are types 82 and 83; the link between them is not known.

### Polish
- Run the Windows DLL and the macOS x86_64 slice on real machines.
- Ship a prebuilt Linux x64 library (no cross compiler here; Linux compiles
  `lzx.c` with `cc` on first use).
- Group the catalogue's 12,576 static meshes by level, so the list is
  browsable.
- Name the 73 unnamed characters and the textures not used by a named visual
  (16,013). The game's localized text (`Language/oasis_*.inf`) is not read.

## Repo layout

```
grfs_importer/                  the add-on (extension root)
  blender_manifest.toml
  __init__.py                   registration
  preferences.py                game path
  archive.py                    one open archive per path
  operators.py                  scan, import by key, import selected, world picker
  ui.py                         View3D ▸ N panel ▸ GRFS browser
  importers/                    bpy builders: materials, shadergraph, meshes, animation, levels
  yeti/                         pure-Python parsers (no bpy)
    xiso.py  big.py  lzx.py     containers
    texture.py  material.py  mesh.py  anim.py  level.py  catalogue.py
    shader.py                   shader graphs (type 38)
    banks.py                    loaders, data tables, weapons and their parts
    links.py                    names and characters' clips (reverse links)
  native/                       lzx.c, liblzx.dylib (universal), lzx.dll (Windows x64)
tests/
  blender_smoke.py              headless end-to-end test (needs game data)
  lzx_fallback.py               pure-Python LZX against the native decoder
dist/                           built add-on zips, one per version
docs/
  GAME_DATA.md                  where the game files are; missions and maps by level key
  YETI_FORMATS.md               byte-level format reference
  FORMATS.md                    which module implements what; how data maps to Blender
  ROADMAP.md                    this file
```
