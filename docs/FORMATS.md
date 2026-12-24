# Formats: where each one lives in the code

The reference for every format is
[ASSET_FORMATS.md](https://github.com/Tzeentchnet/GRFS-AppleSilicon/blob/main/docs/ASSET_FORMATS.md).
It holds the layouts, the evidence and the sample keys. This file does not
repeat them. It maps each section to the code that implements it, and records
how the importer turns the data into Blender objects. For the byte-level
layouts and decoding rules in one place, with worked examples, see
[YETI_FORMATS.md](YETI_FORMATS.md). For where the game files are, and which
level is which, see [GAME_DATA.md](GAME_DATA.md).

An earlier version of this file was the first draft of the format notes. Its
readings of type 126, type 115 positions, type 35/134, type 54 and the group
list were wrong; ASSET_FORMATS.md §5 lists the corrections.

## Code map

Everything under `grfs_importer/yeti/` is plain Python plus numpy, with no
`bpy`, so it can be run and tested outside Blender (for example with Blender's
bundled Python).

| ASSET_FORMATS.md | Format | Module | Entry points |
| --- | --- | --- | --- |
| §1 | Disc image / `Game/` folder | `yeti/xiso.py` | `GameSource` |
| §2.1 | `Yeti.big*` pages, LZX | `yeti/big.py`, `yeti/lzx.py`, `native/lzx.c` | `BigPart` |
| §2.2–2.3 | YBIG stream, index, file and group entries | `yeti/big.py` | `YetiBig.read_split(key)` returns `(deps, payload)` and resolves groups; the payload is 4 bytes too long (below) |
| §2.4 | Title update archives (`tu2.big`, `tu3.big`) | — | Not read. `BigPart` rejects them: they have no page table |
| §3.2 | Textures (32 → 126), formats 4/5/8/10/12/15/39/40 | `yeti/texture.py` | `load`, `to_rgba`, `to_dds` |
| §3.2 | Shader graphs (38): nodes, links, sub-graphs, editor layout; type 30 material inputs | `yeti/shader.py` | `parse(payload)` returns a `Graph`; `material_inputs(type30_payload)`; `describe(graph)` |
| §3.2 | Graph → Blender nodes | `importers/shadergraph.py` | `build(node_tree, bsdf, graph, stage_image, inputs)` |
| §3.2 | Materials (30), normal maps (255): label-rule fallback | `yeti/material.py` | `load` returns texture slots with role and UV set |
| §3.3 | Visual 25 (pieces, levels of detail) → geometry 27 → buffers 115 | `yeti/mesh.py` | `parse_visual`, `load_parts(big, visual_key, lods)` returns a `MeshData` per part |
| §3.4 | Collision 81 → 80 → 86, with triangles | `yeti/level.py` | `load_hulls`, `parse_hull` |
| §3.5 | Skins 35, rigs 134 | `yeti/mesh.py`, `yeti/anim.py` | `parse_skin`, `load_skeleton` |
| §3.6 | Clips 50 (versions 4, 5, 6), cameras | `yeti/anim.py` | `load_clip`, `Clip.bone_curves`, `Clip.fov_curve` |
| §3.7 | Levels 54 → 4 → 7 → 13, colours 28, names 95 | `yeti/level.py` | `load_level`, `parse_object`, `load_colours` |
| §3.6 | Clip banks 48 → 49 → 50, root motion | `yeti/catalogue.py`, `yeti/anim.py` | `clip_banks`, `remove_root_motion` |
| §3.9 | Names (86, 19, 87, 134) and a character's clips (13 → 111 → 48 → 50, 19 → 50) | `yeti/links.py` | `visual_names`, `character_clips`, `rig_name` |
| §3.10 | Loaders as banks (87), bank names (121), data tables (129), weapon rows and the parts they link | `yeti/banks.py` | `parse_loader`, `bank_index`, `bank_names`, `read_table`, `weapon_rows`, `weapon_parts`, `weapon_banks` |
| — | Browser catalogue | `yeti/catalogue.py` | `load_or_build` returns `{"rows", "bone_sets"}`; `load_last` reads the last scan |

The Blender builders are in `grfs_importer/importers/`: `materials.py`,
`shadergraph.py`, `meshes.py`, `animation.py` and `levels.py`.

**Known difference from the spec: 4 extra bytes.** A record's `size` includes
the `n_deps` word (ASSET_FORMATS.md §2.3), but `read_split` in `big.py` (and the
copy of its arithmetic in `catalogue.py`) does not subtract it. Every payload
therefore ends with 4 bytes that are not part of the asset. Imports are not
affected, because the parsers do not use those bytes. If you fix `read_split`,
change these at the same time:
- `banks.read_table` subtracts 4 to find the rows. Without the extra bytes it
  fails on all 46 tables that parse today.
- `mesh.parse_buffers` and its fallback `_scan_vb` expect a 16-byte trailer. The
  real one is 12 bytes. Without the extra bytes the exact-size check fails for
  every buffer, and the fallback first tries a start 4 bytes too early, which
  could be accepted and give a wrong mesh.

If you write a new parser, do not treat the last 4 bytes as data.

## How the importer maps the data

**Units and axes.** Positions are used as stored: Z up, metres, no axis
change.

**Names.** The archive has no file names, so Blender data is named by key:

| Blender data | Name | Custom properties |
| --- | --- | --- |
| Mesh object / mesh | `vis_<visual key>`, extra pieces `…_part<n>`, lower levels of detail `…_lod<l>` | `grfs_key`; `grfs_lod` on visuals that have levels |
| Armature | `vis_<visual key>_rig` or `rig_<type 134 key>` | `grfs_key`, `grfs_clips` (the character's clip keys); bones: `grfs_hash` (CRC-32 of the name) |
| Material | `mat_<type 30 key>` | `grfs_key`, `grfs_flags` (payload byte 1, hex), `grfs_effect` = `screen-space` |
| Image | `tex_<type 32 key>_<format>` | `grfs_key`, `grfs_format`, `grfs_alpha` (alpha channel not all opaque) |
| Action | `clip_<type 50 key>` | `grfs_key` |
| Clip camera / object | `clip_<key>_cam_<hash>`, `clip_<key>_obj_<hash>`, `clip_<key>_root_motion` | `grfs_hash` |
| Level collection | `level_<key> <first world-group name>` | `grfs_key` |
| World collection | type 95 group name, else `World NN <key>` | `grfs_key` |
| Placed object | `obj_<type 13 key>`, extra parts `…_part<n>` as children | `grfs_key`, `grfs_visual`, `grfs_flags` (hex) |

Bone names are real (from the skin or rig name tables). Collision hulls take
their type 86 `c_…` names. Blender data keeps key-based names so that keys
stay searchable; the editor names found by `yeti/links.py` (ASSET_FORMATS.md
§3.9) appear in the browser labels instead:
- visuals: the collision name of a placed object that uses them
  (`53200238  PRO-GLO-DeskC`), else the name of a type 19 action set
  (`A503C11F  Kozak`) or type 87 loader (`A503599A  Loader-for-All-Ghosts`)
  that lists such an object;
- textures: the name of the first named visual whose materials use them;
- rigs: their own editor name (`36300002  Ghostlead`).

Type any of these in the browser's search box.

**Meshes.**
- The importer makes one mesh per visual part. Multi-part visuals give one
  object per piece, all skinned parts bound to the same armature. Triangles keep their stored winding
  (counter-clockwise, as Blender expects).
- Only the most detailed level is imported, in levels too. **Lower LODs**
  adds the other levels as hidden objects (hidden in the viewport and in
  renders) named `…_lod<l>`. Visuals do not carry collision; level collision
  hulls are their own option (below), off by default.
- UV maps are `UV0`, `UV1` and, on static meshes, `UV2`, all with V flipped.
- Static meshes get the 0x14 vertex colour as a `Col` float colour attribute,
  holding the bytes unchanged.
- Stored normals become custom normals.
- There is one material slot per distinct type 30 key. Each triangle takes the
  material of its type 27 batch: the byte after the batch's draw records
  when it has them, else its `x` byte (ASSET_FORMATS.md §3.3). Empty
  material slots stay empty and keep their index.

**Materials.** Each material is rebuilt from its type 38 shader graph
(ASSET_FORMATS.md §3.2) by `importers/shadergraph.py`:
- The graph's sub-graph 0 is walked back from `eSID_MainOutput`. Diffuse
  (slot 2) → Base Color, alpha (11) → Alpha, normal (0) → Normal through a
  Normal Map node, emissive (5) → Emission Color at strength 1, specular (6)
  → Specular IOR Level, gloss (7, a Blinn-Phong exponent) → Roughness =
  √(2 / (gloss + 2)).
- Arithmetic nodes become Math, Vector Math, Mix, Separate/Combine Color and
  Map Range nodes; constants are folded. `MaterialColor_*` nodes take the
  material's own values from the end of its type 30 payload.
- Texture nodes take the texture of their stage (material dependency 1 +
  stage), on the UV map their `UVSource` names (`UV0`–`UV2`).
- Engine-only inputs become constants: ambient and SH lighting 1, cube-map
  reflections 0, thermal and magnetic vision 0, time 0. UV scrolling and
  distortion pass the UV through. CustomCode HLSL passes its `Input1`
  through.
- Blender nodes are placed where the game's editor placed theirs.
- Textures no output reaches are added unconnected, labelled with their stage.
- The graph's comment, node list and HLSL are written to a text block
  `shader_<key>`. The material gets `grfs_shader`, `grfs_graph` (outputs
  wired) and `grfs_untranslated` (node types passed through).

6,663 of 6,985 materials build this way. The rest have only constants or
engine terms in their colour slots; for them `yeti/material.py` applies the
label rules below. `importers.materials.USE_GRAPH = False` forces the label
rules everywhere.

**Label rules (fallback).** `yeti/material.py` reads the material's texture
stages, its type 255 normal map, and the labels of the `eSID_Tex2D` nodes:
- Base Color takes the first texture labelled "Diffuse". Failing that, it
  takes the first texture whose label doesn't mark it as data (normal, DuDv,
  mask, noise, waves, bump). Its Alpha is linked when the label says "Alpha",
  or when the material's alpha flag (type 30 byte 1, bit 0) is set and the
  texture's alpha channel is not all opaque. So additive textures whose alpha
  is their brightness, such as the AR marker `3F200EB8`, lose their black
  background.
- Screen-space effect materials (no textures, a vertex shader that writes
  `_vProjPosition`, such as `A926EB89`) get Alpha 0, so they don't show as
  white cards.
- The type 255 texture goes through a Normal Map node.
- Every other texture becomes an unconnected image node, labelled with its
  shader-graph label so it can be wired by hand.
- Each image node samples the UV set its label names (`_UVn` → `UV<n-1>`).

Images are decoded to RGBA in numpy and packed into the `.blend` file. Normal
maps are marked Non-Color. The green-channel convention of the normal maps
has not been checked against Blender's.

**Skinned meshes.**
- The armature's rest pose is the skin's bind pose. Each edit bone's matrix is
  set to the bind matrix, and its length is the distance to its nearest child.
- Each skin bone gets one vertex group. Weights go through the type 27 batch
  palette.
- The mesh is parented to the armature and gets an Armature modifier.

**Characters' own clips.** With **Animations** on (the default), importing a
character with an armature also follows its placed objects to their type 111
animation sets and type 19 action sets (ASSET_FORMATS.md §3.9). It imports the
first **Clips** of them (20 by default, 0 = all) as actions and makes the first
one active. All the clip keys are stored on the armature as `grfs_clips`, and
**Only this character's clips** under Animations lists them. Clips that
animate none of the character's bones are dropped. Characters with no linked
clips come in posed as bound; any clip from the browser can still be applied.

**Clips.**
- All three versions decode with one parser. Every track format is resampled
  onto the union of a record's key times; quaternions are interpolated
  linearly and normalized (nlerp).
- Each clip becomes an action on the active armature. Bone records (kind 2)
  are matched to bones by `grfs_hash`, or by `crc32(bone.name)` if a bone has
  no tag.
- Keys are converted to pose space with `rest⁻¹ · key` (ASSET_FORMATS.md §3.6).
- Key *i* goes to frame `key_time[i] + 1`, with linear interpolation. The
  scene frame rate is the clip's (version 4 stores 30; others assume 30).
- Camera records (kind 9 with a field-of-view track) become animated cameras.
  Their view axis is converted from the game's +X-forward, +Y-up convention.
  Their lens is animated from the vertical field of view. Other kind 9
  records become animated empties. The first camera becomes the scene camera
  if there is none.
- The kind 1 root record (root motion) becomes an animated empty, but only
  with **Root motion empty** on. The Hips already carry the motion.
- **In place** moves the skeleton root (the bone without a parent, the Hips)
  by `R0 · R(t)⁻¹`, where `R` is the root record's transform
  (ASSET_FORMATS.md §3.6). The character keeps the clip's starting place and
  facing. Clips without a root record are left as they are, and the report
  says so.
- Actions get a fake user, so importing a second clip does not delete the
  first when the file is saved.
- If no armature is active, the importer builds the reference rig `36300002`
  first.

**Browser.** A scan's catalogue is written to the add-on's cache folder
(`catalogue_<build>_<entries>.json`), and `last.json` there names it. When
Blender starts, and whenever a file is loaded, the browser is refilled from
that file without opening the archive. So a scan lasts across restarts until
the next scan. The catalogue labels each clip with its frame count, its bone,
camera and object counts, and the first type 48 bank that lists it, directly
or through type 49. So typing a bank key in the search box lists that bank. It
also keeps the sorted bone hashes of each clip as one of 226 shared sets.
**Only clips for the active armature** keeps the clips for which the armature
has at least half of the bones (by `grfs_hash` or the CRC-32 of the bone name).

**Levels.**
- Each world becomes a collection. Each placed object becomes a linked
  duplicate of its visual's mesh, with the object's world matrix (rows are the
  axes, so the matrix is transposed for Blender).
- Two options are off by default:
  - **Baked vertex colours** copies the mesh for each object and adds the
    type 28 colours as a `Baked` attribute. These colours are stored dark
    (ASSET_FORMATS.md §3.7), so scale them 2–4× in the shader.
  - **Collision** adds the type 80 hulls as wireframe triangle meshes
    parented to the object. Each face's surface tag is stored as a `surface`
    integer attribute.
- **List Worlds** under a level fills a checklist, so you can import only the
  ticked worlds.

## Checks run against the game data

These checks were run with the add-on's own parsers on a retail
`PDC-BLD-037-GR-GRFS1` copy. Counts include group entries.

| Check | Result |
| --- | --- |
| Type 25 visuals that load | 13,324 / 13,324; type 27 box matches positions in 13,307 |
| Type 32 textures that decode | 20,793 / 20,793 |
| Type 50 clips whose record walk ends exactly on the trailer | 6,745 / 6,745 (versions 4, 5, 6) |
| Clip keys against FK on rig `36300002`, median lowest foot | v6 0.114 m (2,799 clips), v4 0.106 m, v5 0.091 m |
| Same clips on a Blender armature | median lowest foot 0.113 m (rest 0.126 m) |
| In place, rig `36300002`, 2,039 clips whose Hips travel > 1 m | median travel 2.34 m → 0.08 m |
| Clips in a type 48 bank | 4,957 / 6,745 (4,750 direct, 207 only through type 49) |
| Clips that fit the `A503C11F` armature | 5,346 / 6,745 |
| Cinematic `F2105E67` rendered through its own camera | character framed and upright |
| Type 80 hulls that parse with triangles | 16,076 / 16,076 |
| Level `0162924F` | 1,994 listed objects, 953 with visuals, all placed; textured render correct |
| Pure-Python LZX against the C decoder | 105 compressed pages, no mismatch (`tests/lzx_fallback.py`) |
| Record size rule (`4 + size`, then align to 8) | 683,539 / 683,539 stored records |
| Type 27 headers that parse to the last byte | 13,931 / 13,931 |
| Type 125 hooks (not imported yet) | 354 / 354 entries, 4,289 rigid transforms |
| Hulls in `tu3.big` read with `parse_hull` | 2 / 2 |
| Type 25 payload table (pieces × levels, material counts) against the dependencies | 13,324 / 13,324 |
| Batch material byte vs `x`, by fit of UVs to each base texture | byte 491, `x` 184 (textures without background), tie 237 |
| `A503599A` vest (batch 0) | textured by `A503599F`; rendered front and back correct |
| Visuals named (collision, action set or loader) | 10,159 / 13,324; characters 111 / 184, rigs 10 / 10 |
| Skinned visuals that reach clips (111 sets or action sets) | 437 / 748; `A503599A` 2,210 clips, 20 imported in 2.3 s |

`tests/blender_smoke.py` repeats the end-to-end part headlessly. It covers a
format 10 texture, a version 4 clip, an in-place clip, a cinematic with
cameras, the catalogue's banks and armature filter, collision faces and the
world picker, per-batch materials and LODs on `A503599A`, its clips, the
alpha flag (`3F200ED8`), the screen-space effect (`A926EB21`), catalogue names
and the browser restore after a new file:

```
/Applications/Blender.app/Contents/MacOS/Blender -b --factory-startup -P tests/blender_smoke.py
```
