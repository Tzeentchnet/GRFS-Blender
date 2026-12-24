# Yeti file formats: detailed reference

This is the byte-level reference for the data files of Ghost Recon Future
Soldier (Xbox 360, Ubisoft's Yeti engine), as read by `grfs_importer/yeti/`.
It covers the disc image, the `Yeti.big*` archives, the index, and every
asset type the importer reads: their layouts, how to decode each field, how
the types link, and worked examples on real entries.

How this fits with the other format notes:

- [ASSET_FORMATS.md](https://github.com/Tzeentchnet/GRFS-AppleSilicon/blob/main/docs/ASSET_FORMATS.md)
  is the research record. It holds the evidence behind each claim (counts,
  statistics, rejected readings). New findings go there first.
- [FORMATS.md](FORMATS.md) maps each format to the module that implements it
  and says how the importer turns the data into Blender objects.
- [GAME_DATA.md](GAME_DATA.md) says where the launcher puts the files, what the
  title updates and DLC add, and which level key is which mission or map.
- This file gives the layouts and decoding rules in one place, at the level
  of detail needed to write or check a parser. Where it states an evidence
  figure, the figure comes from ASSET_FORMATS.md. Section references such as
  "AF §3.3" point to that file.

All examples come from the retail build `PDC-BLD-037-GR-GRFS1`. Counts are
for that build. The title update archives are described in §5.6.

## Contents

1. [Conventions](#1-conventions)
2. [Game files and the disc image](#2-game-files-and-the-disc-image)
3. [`Yeti.big*` outer layer: pages and LZX](#3-yetibig-outer-layer-pages-and-lzx)
4. [YBIG stream and the shared address space](#4-ybig-stream-and-the-shared-address-space)
5. [Index, records and group entries](#5-index-records-and-group-entries), including the
   [title update archives](#56-patch-archives-tu2big-and-tu3big)
6. [Type registry](#6-type-registry)
7. [How the types link](#7-how-the-types-link)
8. [Textures: types 32 and 126](#8-textures-types-32-and-126)
9. [Materials: types 30, 255 and 38](#9-materials-types-30-255-and-38)
10. [Render meshes: types 25, 27 and 115](#10-render-meshes-types-25-27-and-115)
11. [Skins and skeletons: types 35, 134 and 117](#11-skins-and-skeletons-types-35-134-and-117)
12. [Animation clips: type 50](#12-animation-clips-type-50)
13. [Clip events, banks and sets: types 51, 48, 49, 111, 144 and 19](#13-clip-events-banks-and-sets-types-51-48-49-111-144-and-19)
14. [Levels: types 2, 54, 95, 4, 7, 114, 13 and 28](#14-levels-types-2-54-95-4-7-114-13-and-28)
15. [Collision: types 81, 80 and 86](#15-collision-types-81-80-and-86)
16. [Banks and data tables: types 88, 87, 121, 129 and 131](#16-banks-and-data-tables-types-88-87-121-129-and-131)
17. [Names in the archive](#17-names-in-the-archive)
18. [Worked examples](#18-worked-examples)
19. [Open questions](#19-open-questions)

---

## 1. Conventions

**Notation.** Layouts are written as C-like field lists. `u8`, `u16`, `u32`,
`u64` are unsigned integers; `i8`, `s16` are signed; `f32` is an IEEE 754
single. `char[]` is a NUL-terminated byte string (ASCII or Latin-1). Offsets
are in hexadecimal (`0x2B`) and count from the start of the structure being
described, which for an asset is the start of its **payload** (the bytes
after its dependency keys, §5.3) unless a section says otherwise.

**Byte order.** The outer archive layer (§3) is big-endian. Everything inside
the YBIG stream is little-endian, with these exceptions:

| Where | Big-endian fields |
| --- | --- |
| Type 115 submesh blocks | the `u16` vertex and index counts at block `+0x08` |
| Type 50 clips | track values (every `f32`), packed quaternion words, own key times stored as `u16`, format 9 keys |
| Texture format 39 | the 16-bit words of the block data |

**Keys.** Every asset is named by a 32-bit **key**. Keys are written in
uppercase hexadecimal, as the importer names Blender data (`A503599A`).
`0xFFFFFFFF` means "no asset" wherever a key is expected.

**Status.** Each layout is marked:

- **Confirmed**: checked against the bytes and the links between entries, and
  where possible by decoding samples to images, wireframes or poses.
- **Probable**: the structure fits, but the meaning is inferred.
- **Unknown**: located, not decoded. Unknown fields are named `?` or
  `unknown` and can be skipped.

**Axes and units.** Z up, metres, right-handed: the same as Blender. No axis
conversion is needed for positions or object matrices. Cameras are the one
exception (§12.8).

---

## 2. Game files and the disc image

### 2.1 Files

After installation, the launcher's `Game/` folder
(`~/Library/Application Support/GRFS Recompiled/Game/`) holds:

| Path | Contents | Read by the add-on |
| --- | --- | --- |
| `Yeti.big`, `Yeti.big1`, `Yeti.big2`, `Yeti.big3` | All models, textures, materials, animation, levels and game data. About 4.7 GB compressed, 7.1 GB unpacked. | Yes |
| `newYetiShadersX360.sdf` / `.sat`, `newshaderlist.txt`, `ShaderAliases.ini` | Compiled Xenos shaders and their names | No |
| `Sound_Bin_Xenon/*.sndbig` | Audio banks | No |
| `Video/*.bik`, `*.ysrt` | Bink movies and subtitles | No |
| `Language/Oasis_*.inf` | Localized text, one `id:type:…:text` line per string | No |
| `COMMON/startup*.tga` | Loading screens (plain TGA) | No |
| `Default.xex`, `AICLASS_X360_F.xex`, `UplayBrowser.xex` | Game code. Title Update 3 adds an `.xexp` patch beside each. | No |

Title updates and DLC add archives of their own (`tu2.big`, `tu3.big`,
`dlc1.big` …) in other folders ([GAME_DATA.md](GAME_DATA.md)). They have no
page table, so `BigPart` rejects them; §5.6 gives their layout.

`yeti/big.py` looks for `Yeti.big` and `Yeti.big1` … `Yeti.big7`, opens those
that exist, and sorts them by the part number in their YBIG header (§4), not
by file name. File names are matched case-insensitively.

### 2.2 Disc image (XDVDFS)

`yeti/xiso.py` reads the same files straight from a disc image. The image
uses Microsoft's XDVDFS file system with 2,048-byte sectors.

**Finding the partition.** The game partition starts at a fixed offset that
depends on the disc generation. Try each offset in turn and check for the
20-byte magic `MICROSOFT*XBOX*MEDIA` at `partition + 0x10000`:

| Offset | Disc |
| --- | --- |
| `0x02080000` | XGD3 (the retail disc of this game) |
| `0x0FD90000` | XGD2 |
| `0x18300000` | XGD1 |
| `0x00000000` | Plain XISO rip |

**Volume descriptor** (at `partition + 0x10000`, one sector):

```
0x00  char[20]  'MICROSOFT*XBOX*MEDIA'
0x14  u32       root directory sector
0x18  u32       root directory size in bytes
...             (not used)
```

**Directory.** A directory is a binary tree of entries packed into its
sectors. The walk starts at offset 0 of the directory data:

```
0x00  u16  left subtree offset, in units of 4 bytes (0 or 0xFFFF = none)
0x02  u16  right subtree offset, in units of 4 bytes
0x04  u32  start sector (relative to the partition)
0x08  u32  size in bytes
0x0C  u8   attributes (0x10 = directory)
0x0D  u8   name length
0x0E  char name[name length]     (not NUL-terminated)
```

An entry whose two subtree offsets are both `0xFFFF` is padding. A file's
bytes are at `partition + start sector × 0x800`. A directory entry's start
sector and size give its own directory data; walk it the same way.

---

## 3. `Yeti.big*` outer layer: pages and LZX

**Status: confirmed.** Module: `yeti/big.py` (`BigPart`), `yeti/lzx.py`,
`native/lzx.c`.

### 3.1 Page table

Each `Yeti.big*` file is a sequence of **128 KiB slabs** (`0x20000` bytes) of
the compressed file. Each slab decompresses to one page of the YBIG stream.
The file starts with a big-endian header:

```
0x00  u32 BE  magic 0x0FF512ED
0x04  u32 BE  version (1)
0x08  u64 BE  build id
0x10  u32 BE  page_size[n_pages]       n_pages = ceil(file size / 0x20000)
...           page 0's data
```

`page_size[i]` is the **decompressed** size of page *i*. The YBIG stream is
the concatenation of all decompressed pages, so page *i* starts at stream
offset `sum(page_size[0 .. i-1])`.

Slab *i* occupies file bytes `[i × 0x20000, (i + 1) × 0x20000)`. Page 0's data
starts after the header and table, at file offset `16 + 4 × n_pages`, inside
the first slab. Every other page's data starts at the beginning of its slab.

To read stream bytes `[off, off + n)`: find the page with a binary search over
the running sums, decompress it (the add-on keeps the last 48 pages in an LRU
cache), and continue into the following pages as needed.

### 3.2 Page encodings

A page is either stored or compressed.

**Stored page.** The page data begins with `u16 0`, and the table value is
exactly the slab's remaining length minus 2. The raw bytes follow. The reader
tests both conditions, because a compressed page can also begin with a zero
byte.

**Compressed page.** A sequence of frames, read until the page's decompressed
size is reached:

```
frame:
  if first byte == 0xFF:
      u8      0xFF
      u16 BE  uncompressed size of this frame
      u16 BE  compressed size of this frame
  else:
      u16 BE  compressed size of this frame
              (uncompressed size = min(0x8000, bytes still owed for this page))
  u8 data[compressed size]                 LZX bitstream
```

A compressed size of 0 means the page is truncated. Frames do not reset the
decoder; a page does.

### 3.3 LZX variant

The bitstream is Microsoft LZX as produced by XMemCompress, with these
parameters and differences from the CAB flavour:

| Property | Value |
| --- | --- |
| Window | 2^17 bytes (34 position slots, 528 main-tree symbols) |
| Reset | Window, repeat offsets R0–R2 and the header flag are reset at the start of every page, not per frame |
| Bit reading | 16-bit little-endian words, most significant bit first (as in CAB LZX) |
| Header | One bit; if set, 32 bits of E8-translation size follow. The importer skips them and applies no E8 translation. The data decodes correctly without it. |
| Block header | 3-bit block type (1 verbatim, 2 aligned offset, 3 uncompressed), then a 24-bit block size read as 16 + 8 bits |
| Trees | Aligned tree (type 2 only): 8 × 3-bit lengths. Main tree in two runs (symbols 0–255, then 256–527) and length tree (249 symbols), each delta-coded through a 20-symbol pre-tree, as in CAB LZX. |
| Uncompressed block | Realign to a 16-bit boundary, read R0, R1, R2 as three `u32` LE, then the raw bytes. **No pad byte follows an odd-length block** (CAB LZX adds one). |

Blocks can span frames. The native decoder (`native/lzx.c`, called through
`ctypes`) and the pure-Python fallback in `yeti/lzx.py` implement the same
algorithm; `tests/lzx_fallback.py` compares them on 105 real compressed pages.

---

## 4. YBIG stream and the shared address space

**Status: confirmed.**

### 4.1 Stream header

Each part's decompressed stream starts with:

```
0x00  char[4]  'YBIG'
0x04  u16      version (0x0401; 0x0101 in title updates)
0x06  u16      part number (0, 1, 2, 3)
0x08  u64      split size (0x6A7A04DA in all four parts)
0x10  u64      index offset (0x10000; 0x800 in title updates)
0x18  u64      global start
0x20  u64      global end
0x28  u64      build stamp
```

### 4.2 Global addresses

The four parts form one **global address space**. Each part holds the range
`[global start, global end)`, and a global address *g* in that range is at

```
stream offset = g − global start + index offset      (index offset = 0x10000)
```

of that part's stream. In this build:

| Part | File | Global start | Global end |
| --- | --- | --- | --- |
| 0 | `Yeti.big` | `0x000000000` | `0x06A7AC4F8` |
| 1 | `Yeti.big1` | `0x06A7AC4F8` | `0x0D50FA4D8` |
| 2 | `Yeti.big2` | `0x0D50FA4D8` | `0x13F89C398` |
| 3 | `Yeti.big3` | `0x13F89C398` | `0x1A517F1C8` |

A record can cross the end of a part. `YetiBig.read_global` then reads the
rest from the start of the next part's range.

Global address 0 is stream offset `0x10000` of part 0, where the index
starts. So index-relative offsets and global addresses are the same thing.

---

## 5. Index, records and group entries

**Status: confirmed.** Module: `yeti/big.py` (`YetiBig`).

### 5.1 Index header

The index is in part 0 only, at stream offset `0x10000` (global 0). Its header
is `0x80` bytes:

```
0x00  u16       type count (135)
0x02  u16       folder slots (0; used by title updates, §5.6)
0x04  u32       entry count (387,730)
0x08  u32       ? (0x01090001)
0x0C  u32       0
0x10  u32       ? (0xE606C785; looks like a checksum)
0x14  u32       0
0x18  u32       ? (0x0002C302)
0x1C  char[32]  build string 'PDC-BLD-037-GR-GRFS1', NUL-padded
0x3C  u8[16]    0
0x4C  u32       ? (0x0002AB5C)
0x50  u16       0
0x52  u16       archive id? (0; 1000 in tu2.big, 1001 in tu3.big)
0x54  u16       ? (0x0301)
0x56  u16       0
0x58  char[40]  '/Data/', NUL-padded     the root of the editor's folder tree
```

Only the two counts and the build string are used.

### 5.2 Entries

`entry count` entries of **10 bytes**, packed (not aligned), start at
`0x10080`:

```
0x00  u32  value
0x04  u32  key
0x08  u8   type
0x09  u8   is_group (0 = file entry, 1 = group entry)
```

Keys are unique across the index. The disc's index has no name field. It is
the stripped form of a longer entry that also holds the asset's name and
folder, which the title updates still use (§5.6).

**Data base.** The data area begins right after the entry table, rounded up
to 8 and measured from the index start:

```
data_base = align8(0x10080 + 10 × entry count) − 0x10000
```

In this build that is `align8(0x3C2A34) − 0x10000 = 0x3B2A38`.

### 5.3 Records (file entries)

A **file entry** (`is_group = 0`; 310,384 of them) has its record at global
address `value × 8 + data_base`:

```
0x00  u32  size              bytes after this word: n_deps, deps and payload
0x04  u32  n_deps
0x08  u32  deps[n_deps]      keys of other entries; 0xFFFFFFFF = none
...        payload           size − 4 − 4 × n_deps bytes, type-specific
```

The record ends at `4 + size`, and the next one starts at the next multiple of
8. This holds for all 683,539 stored records.

> **`size` counts the `n_deps` word.** Earlier versions of these notes left
> that out, which made every payload 4 bytes too long. The extra bytes are
> alignment padding or the start of the next record. `YetiBig.read_split`
> still returns them: drop the last 4 bytes of what it returns to get the
> payload described here. `banks.read_table` and `mesh.parse_buffers` allow for
> them; the other parsers do not look that far
> ([FORMATS.md](FORMATS.md#code-map)).

The dependency list is the reliable way to follow links between assets. In
every type that was sampled, its keys resolve to index entries (or are
`0xFFFFFFFF`). Related assets often have neighbouring keys (a texture
descriptor at *k*, its first pixel chunk at *k* + 1), but this is not a rule;
always follow the dependencies.

`YetiBig.read_split(key)` returns `(deps, payload)`, with the 4 extra bytes
described above.

### 5.4 Group entries

A **group entry** (`is_group = 1`; 77,346 of them) is an asset stored more
than once, apparently once in the data of each level that loads it. Its key
never also belongs to a file entry. Its value packs a slice of the **group
list**:

```
count = value >> 27
first = value & 0x07FFFFFF
```

The group list is the file entry with key `0x1000` (type 3, no
dependencies). Its payload is:

```
0x00  u32  n                 (373,155)
0x04  u8   3
0x05  u32  value[n]          not 4-byte aligned
```

`value[first .. first + count − 1]` are the copies. Each is encoded like a
file entry's value: the copy's record (§5.3) is at `value × 8 + data_base`.
The copies are identical. (Read 4 bytes too far, as earlier notes did, some
seem to differ at the end, because different records follow them.) Read the
first.

The `(first, count)` slices of all groups tile the list exactly. Group entries
cannot be skipped: for example 3,775 type 25 visuals and 15,500 type 13
objects exist only as groups. `YetiBig.read` and `read_split` resolve groups
transparently.

**Example.** The visual `A503599A` is a group entry with value `0x68044BCE`:
`count = 13`, `first = 0x44BCE`. So it is stored 13 times, and the record of
the first copy is at `group_list[0x44BCE] × 8 + data_base`.

### 5.5 Reading an asset

```python
def read_split(key):
    e = by_key[key]
    v = group_list[e.value & 0x7FFFFFF] if e.is_group else e.value
    g = v * 8 + data_base
    size, n_deps = unpack('<II', read_global(g, 8))
    data = read_global(g + 8, size - 4)
    return unpack_from('<%dI' % n_deps, data), data[4 * n_deps:]
```

### 5.6 Patch archives: `tu2.big` and `tu3.big`

**Status: confirmed on both title updates; the importer does not read them.**
The DLC archives probably use this layout too, but none has been examined.

A patch archive is a plain YBIG stream: no page table and no compression. The
file is padded to a multiple of 2,048 bytes. Its index keeps what the disc's
index leaves out: names, time stamps and the editor's folder tree.

```
0x000  stream header (§4.1)      version 0x0101, part 0, split size 0xC0000000,
                                 index offset 0x800, global start 0
0x800  index header (§5.1)       0x80 bytes; type count 135
0x880  entry[entry count]        96 bytes each
...    folder[folder slots]      64 bytes each
...    records (§5.3)
```

Entry:

```
0x00  u32       value
0x04  u32       key
0x08  u32       0
0x0C  u16       type
0x0E  u16       folder index
0x10  u32       time stamp, Unix time
0x14  u16       0
0x16  u16       ? (15)
0x18  i32       next entry in the same folder; −1 = last
0x1C  u32       ? (not the CRC-32 of the record, payload or name)
0x20  char[60]  name, NUL-padded
0x5C  u32       ? (1)
```

Folder:

```
0x00  i32       first entry in this folder; −1 = none
0x04  u16       parent folder                  0xFFFF = none
0x06  u16       first child folder             0xFFFF = none
0x08  u16       next folder with this parent   0xFFFF = none
0x0A  char[54]  name, NUL-padded
```

Unused folder slots are all zero. An entry's record is at stream offset

```
end of the folder table + value × 8
```

where the folder table ends at `0x880 + 96 × entry count + 64 × folder slots`.
Records have the format of §5.3. Bytes left over from earlier builds can lie
before the first record, so always go through the index.

| | `tu2.big` | `tu3.big` |
| --- | --- | --- |
| Entries | 26 | 6 |
| Folder slots (used) | 52 (29) | 24 (18) |
| Records start at | `0x1F40` | `0x10C0` |
| Entry types | 23 × 13, 40, 79, 119 | 2 × 80, 2 × 86, 2 × 112 |

An entry whose key is also in the disc's index presumably replaces that asset,
and a new key adds one.

**Names.** Follow the folder's parents for the full path, for example:

```
/Data/- 13 - Maps Adversarial/MA06-OilRig/MA06-OilRig_ART/Modelisation/Game object
/Data/- 23 - integrated props/06 - Moscow/PRO-MSC-StreetBarrier/Modelisation/Collision object
/Data/- 11 - Fire/20 - Menu Shell/MenuShell/Fire/Package
```

The last folder gives the editor's own word for the type:

| Folder | Types |
| --- | --- |
| `Game object` | 13 |
| `Collision object` | 80, 86 |
| `Package` | 112 |
| `Dust Fx` | 40, 119 |
| `Zone` | 79 |

---

## 6. Type registry

Counts are file entries; "+ n g" adds *n* group entries. "Section" points to
this file. These are all 69 types in the index.

| Type | Count | What it is | Status | Section |
| --- | --- | --- | --- | --- |
| 1 | 1 | Root settings (key `0x02000000`): names and keys of the global files | Confirmed | §6.2 |
| 2 | 1 | Root list of levels (key `0x1001`) | Probable | §14.2 |
| 3 | 1 | Group list (key `0x1000`) | Confirmed | §5.4 |
| 4 | 500 + 178 g | World | Confirmed for links | §14.5 |
| 6 | 500 + 178 g | Per-world settings (`CHNK`) | Unknown | §14.5 |
| 7 | 500 + 178 g | World object list | Confirmed | §14.6 |
| 9 | 153 + 46 g | Lists type 14 records | Unknown | — |
| 13 | 114,642 + 15,500 g | Placed object: matrix, visual, components | Confirmed for matrix and links | §14.8 |
| 14 | 2,219 + 104 g | Refers to placed objects; strings such as `Start_Truck`, `BeforeCurve`. Paths? | Unknown | — |
| 16 | 548 + 20 g | Curve, referenced by type 129 curve columns | Unknown | §16.4 |
| 17 | 1 | `2B399C30` | Unknown | — |
| 19 | 1,335 + 237 g | Action set (`CHNK`): clips and objects | Probable | §13.6 |
| 20 | 80 + 34 g | Typically 150 KB, up to 1.8 MB, padded with `FF`; visibility or lightmap data? | Unknown | — |
| 25 | 9,549 + 3,775 g | Visual: geometry parts, materials, skin | Confirmed | §10.1 |
| 27 | 9,602 + 4,329 g | Geometry header: batches, palettes, bounding box | Confirmed | §10.2 |
| 28 | 61,559 + 8,467 g | Per-instance vertex colours of a placed object | Confirmed for pairing | §14.9 |
| 30 | 3,484 + 3,501 g | Material | Partly decoded | §9.1 |
| 32 | 15,008 + 5,785 g | Texture descriptor | Confirmed | §8.1 |
| 35 | 201 + 282 g | Skin: a mesh's own bones and bind matrices | Confirmed | §11.2 |
| 38 | 224 + 418 g | Shader graph | Layout confirmed | §9.3 |
| 40 | 3,422 + 1,660 g | Effect ("Dust Fx"); object component (flag `0x20000`). Refers to a material (30), other effects (40) and sometimes a geometry (27) | Probable | §14.8 |
| 41 | 55 + 8 g | 1.57 MB each, a regular grid; terrain or heights? | Unknown | — |
| 48 | 174 + 225 g | Animation bank | Confirmed for clip lists | §13.2 |
| 49 | 146 + 166 g | Sub-list of clips inside a bank | Probable | §13.3 |
| 50 | 3,766 + 2,979 g | Animation clip | Confirmed | §12 |
| 51 | 2,408 + 2,115 g | Clip events (`.aev`) | Partly decoded | §13.1 |
| 52 | 787 + 346 g | Sound events (`Play_…`, `Stop_…`) of an object (flag `0x800000`) | Probable | §14.8 |
| 54 | 220 | Level manifest | Confirmed | §14.3 |
| 60 | 183 | — | Unknown | — |
| 61 | 235 + 64 g | Per-world sound data: lists type 52 entries; chunks `SERI`, `aa01`, `ac01`, `ase1`, `ai01`, `agv1` | Probable | §14.5 |
| 62 | 1 | Sound settings (`B7101620`) | Probable | §6.2 |
| 63 | 128 + 11 g | — | Unknown | — |
| 64 | 58 + 12 g | Sound areas, by name (`MH01_Amb_Rfx_Town01`) | Probable | §14.10 |
| 78 | 3,105 + 1,411 g | Object component; refers to a type 79 zone | Unknown | §14.8 |
| 79 | 4,976 + 2,633 g | Zone ("Zone" in the title updates); can list placed objects | Probable | §14.8 |
| 80 | 11,054 + 5,022 g | Collision hull | Confirmed | §15.2 |
| 81 | 7,051 + 2,663 g | Collision reference: lists hulls | Confirmed for links | §15.1 |
| 82 | 1 | List of physics materials (`DD008657`) | Probable | §15.4 |
| 83 | 112 | Physics material | Probable | §15.4 |
| 84 | 2,153 + 1,310 g | Object component | Unknown | §14.8 |
| 86 | 11,054 + 5,022 g | Named collision object | Confirmed for the name | §15.3 |
| 87 | 71 | Loader: one bank of objects | Confirmed | §16.2 |
| 88 | 1 | Bank list (`BD10946B`) | Confirmed | §16.1 |
| 95 | 63 + 10 g | World list with group names | Probable | §14.4 |
| 111 | 109 + 125 g | Animation set | Probable | §13.4 |
| 112 | 5 + 98 g | Menu or HUD package ("Fire"): lists textures and fonts by editor file name | Probable | §6.3 |
| 113 | 1 + 4 g | Font (`Tango Charlie HUD XBOX Regular`) | Probable | §6.3 |
| 114 | 489 + 169 g | Streaming grid (`TDRG`) | Header confirmed | §14.7 |
| 115 | 12,214 + 1,717 g | Vertex and index buffers | Confirmed | §10.3 |
| 116 | 310 + 58 g | Large point list; navigation? | Unknown | — |
| 117 | 1 + 9 g | Skeleton set: refers to a type 134 rig | Probable | §11.4 |
| 118 | 46 + 654 g | Part of an effect set: refers to one material (30), rarely to a type 40 effect | Probable | §7 |
| 119 | 11 + 146 g | Effect set ("Dust Fx"): lists type 118 entries, rarely type 40 | Probable | §7 |
| 120 | 3 + 13 g | Object component: lists type 119 effect sets | Probable | §14.8 |
| 121 | 1 | Configuration file (bank names, `1F10C807`) | Partly decoded | §16.3 |
| 122 | 690 + 238 g | Script names (`L0Save_And_Load`) | Unknown | §14.10 |
| 125 | 155 + 199 g | Hooks: named attachment points of an object | Confirmed for the layout | §16.7 |
| 126 | 23,923 + 4,412 g | Texture pixel chunk | Confirmed | §8.2 |
| 127 | 6 + 6 g | Refers to menu packages (112) and normal maps (255) | Unknown | — |
| 128 | 71 + 42 g | 12,553 bytes each, rising byte triples; colour-grading table? | Unknown | — |
| 129 | 67 | Data table | Confirmed for 46 tables | §16.4 |
| 131 | 1 | Record structure names (`8E000C31`) | Unknown | §16.5 |
| 134 | 2 + 8 g | Skeleton (rig) | Confirmed | §11.3 |
| 135 | 495 + 170 g | Per-world data | Unknown | §14.5 |
| 140 | 77 + 17 g | Float vector records; light probes? | Unknown | — |
| 141 | 47 + 5 g | Refers to placed objects | Unknown | — |
| 144 | 7 g | Vehicle animation layers (`CHNK askt`, `anil`) | Unknown | §13.5 |
| 145 | 42 + 18 g | Up to 1.9 MB; navigation or AI data | Unknown | — |
| 255 | 286 + 542 g | Normal-map reference | Confirmed | §9.2 |

### 6.1 `CHNK` payloads

Many payloads in level, set and animation types are a sequence of chunks:

```
char[4]  'CHNK'
char[4]  tag            e.g. 'SERI', 'FIA1', 'WRG1', 'acte'
u32      size
u32      n              number of dependency keys the chunk uses
...      chunk data
```

A payload often begins with `CHNK SERI`, whose `n` equals the record's
`n_deps`. Most chunk bodies are undecoded; the ones that are appear in their
type's section.

### 6.2 Root settings (type 1)

**Confirmed for the names and keys.** One entry, `02000000`. It names the
game's global files and gives the key of each:

| Name | Key | Type |
| --- | --- | --- |
| `InitialMapKey` | `A210095E` | 4, a world |
| `GameMaterialListKey` | `DD008657` | 82, physics materials (§15.4) |
| `SoundIniKey` | `B7101620` | 62, sound settings |
| `AIConstFileKey` | `1F10C807` | 121, configuration (§16.3) |
| `DefaultDynamicBankListKey` | `BD10946B` | 88, bank list (§16.1) |
| `VisualShaderFileKey` | `2901E65E` | 38, shader graph |
| `AIParamListFileKey` | `8E000C31` | 131, structure names (§16.5) |

It also has a `Flags` value.

### 6.3 Menu packages and fonts (types 112 and 113)

**Probable.** A type 112 entry is a "Fire" package: the menus, or part of the
HUD. Its dependencies are type 32 textures, type 113 fonts and other
packages. It names its images by their editor file, such as
`ExtractedFireFiles\ICO_PNGs\ICO_CorruptedSave.png`. Type 113 is a font, for
example `Tango Charlie HUD XBOX Regular`. Title Update 3 replaces two
packages, `Main` (`1A200231`) and `Campaign` (`1A2003C3`).

---

## 7. How the types link

Followed through dependency keys:

```
2 level list ─► 54 level manifest (every asset the level loads)
                 ├► 95 world list (optional group names)
                 ├► 48 animation banks
                 └► 4 world ─► 7 object list ─► 13 object ─► 25 visual ...
                            └► 6, 114 grid, 135, 61     ├► 28 per-instance colours
                                                        ├► 81 collision ─► 80 hull ─► 86 name
                                                        ├► 111 animation set ─► 48 bank
                                                        ├► 117 skeleton set ─► 134 rig
                                                        ├► 125 hooks (attachment points)
                                                        └► 120 effects ─► 119 ─► 118 ─► 30 material

25 visual ─► 27 geometry header ─► 115 vertex/index buffers
          ├► 30 material (one per slot) ─► 32 texture ─► 126 pixel chunks
          │                             ├► 255 normal map ─► 32 texture
          │                             └► 38 shader graph
          └► 35 skin, or 0xFFFFFFFF

48 bank ─► 50 clip ─► 51 events
       └► 49 ─► 50 clips
111 set ─► 48 banks, 111 sets
19 action set ─► 50 clips, 13 objects
88 bank list ─► 87 loader (one per bank ID) ─► 13 objects
129 data table ─► 16 curves; rows name objects by (bank ID, element ID)
82 physics material list ─► 83 physics materials
112 menu package ─► 32 textures, 113 fonts, 112 packages
```

Bones are not linked by key. Skins, skeletons and clips identify a bone by the
**CRC-32 of its name** (§11.1).

---

## 8. Textures: types 32 and 126

**Status: confirmed; all 20,793 descriptors decode.** Module: `yeti/texture.py`.

### 8.1 Descriptor (type 32)

Dependencies: the type 126 pixel chunks of this texture, largest mips first.

Payload, 25 to 51 bytes:

```
0x00  u32  4
0x04  u16  width
0x06  u16  height
0x08  u8   mip count
0x09  u8   format              (§8.3)
0x0A  u8   0 or 1              1 on a few format 5 / 12 textures (array, cube or atlas?)
0x0B  u8   flags               0x00, 0x10, 0x40, 0x80, 0xC0 seen
0x0C  ...  chunk table and further keys; layout shifts with the flags (unknown)
```

The tail can be skipped: each pixel chunk says which mips it holds. In
`0933A0A4` the tail contains the keys `0933A0A6` and `0933A0A7`, which are not
its chunks; their role is unknown.

### 8.2 Pixel chunk (type 126)

No dependencies. Two storage modes, told apart by the `u16` at `0x06`.

**Mode 4: zlib** (most chunks):

```
0x00  u32  version (2)
0x04  u16  format              same as the descriptor's
0x06  u16  4
0x08  u32  size of the full mip chain   (for formats 39/40: as if 4 bytes per pixel)
0x0C  u8   first mip level in this chunk
0x0D  u8   number of mip levels in this chunk
0x0E  ...  zlib stream (begins 78 DA)
```

**Mode 0: raw** (384 files, 45 group copies; formats 8, 12 and 39):

```
0x00  u32  version (2)
0x04  u16  format
0x06  u16  0
0x08  u8   first mip level in this chunk
0x09  u8   number of mip levels in this chunk
0x0A  ...  mip data, uncompressed, to the end of the payload
```

In both modes the (inflated) data is the chunk's mips, largest first, tightly
packed, each `mip_size(format, max(1, width >> level), max(1, height >> level))`
bytes:

```
block formats:  max(1, ceil(w / 4)) × max(1, ceil(h / 4)) × bytes per block
pixel formats:  w × h × bytes per pixel
```

Large textures give their top one or two mips a chunk each. `FD70A776`
(512 × 512, format 5, 10 mips) has three chunks: `FD70A777` (mip 0),
`FD70A778` (mip 1) and `FD70A779` (mips 2–9).

### 8.3 Pixel formats

No format is Xenos-tiled. Only format 39 is byte-swapped.

| Code | Files | Name | Unit | DXGI for DDS | Sample |
| --- | --- | --- | --- | --- | --- |
| 8 | 9,457 | DXT1 / BC1 | 8 bytes / 4×4 block | 71 `BC1_UNORM` | `F121CF3D` |
| 5 | 3,897 | A8R8G8B8, bytes B, G, R, A in memory | 4 bytes / pixel | 87 `B8G8R8A8_UNORM` | `F121E3AE` |
| 12 | 1,372 | DXT5 / BC3 | 16 bytes / block | 77 `BC3_UNORM` | `743115A7` |
| 39 | 221 | DXN / BC5 (ATI2), **16-bit words byte-swapped** | 16 bytes / block | 83 `BC5_UNORM` after swapping | `A9269414` |
| 40 | 56 | CTX1 (Xenos two-channel normal map) | 8 bytes / block | none; decode to RGBA8 | `0031746E`, `9F2AF66F` |
| 10 | 1 + 1 g | DXT3 / BC2 | 16 bytes / block | 74 `BC2_UNORM` | `3502366F`, `A82068D8` |
| 4 | 2 | 4 bytes / pixel, read as B, G, R, A (probable) | 4 bytes / pixel | — | `6811EAA3` |
| 15 | 2 | 1 byte / pixel, read as luminance (probable L8 or A8) | 1 byte / pixel | — | `F420332D` |

### 8.4 Block decoding

All block formats are 4 × 4 texels, blocks in row-major order, texels within
a block row-major (texel 0 top-left). Images are stored top row first.

**Colour block (DXT1, and the colour half of DXT3/DXT5).** 8 bytes:

```
u16 LE c0, u16 LE c1          RGB565: r = bits 11–15, g = bits 5–10, b = bits 0–4
u32 LE indices                2 bits per texel, texel i in bits 2i, 2i+1
expand: r8 = (r × 255 + 15) / 31,  g8 = (g × 255 + 31) / 63,  b8 = (b × 255 + 15) / 31
if c0 > c1 (or always, inside DXT3/DXT5):
    palette = e0, e1, (2·e0 + e1) / 3, (e0 + 2·e1) / 3        all opaque
else:
    palette = e0, e1, (e0 + e1) / 2, transparent black
```

**DXT5 (format 12).** 16 bytes: an 8-byte alpha block, then a colour block in
four-colour mode. Alpha block: `u8 a0, u8 a1`, then 48 bits of 3-bit indices
(texel *i* at bit 3*i* of the little-endian 6-byte value).
If `a0 > a1` the palette is `a0, a1` and six interpolants
`((8 − k)·a0 + (k − 1)·a1) / 7` for k = 2 … 7; otherwise `a0, a1`, four
interpolants `((7 − k)·a0 + (k − 1)·a1) / 5` for k = 2 … 5, then 0 and 255.
Most DXT5 textures use their alpha (283 of 300 random ones have texels below 255).

**DXT3 (format 10).** 16 bytes: 8 bytes of explicit 4-bit alpha (texel *i* in
byte *i* / 2, low nibble first; alpha8 = nibble × 17), then a colour block in
four-colour mode.

**DXN (format 39).** First swap the bytes of every 16-bit word in the mip
data. Each 16-byte block is then two alpha-style blocks (as in DXT5): X in the
first 8 bytes, Y in the second. Rebuild Z (below).

**CTX1 (format 40).** 8 bytes per block, **not** swapped:

```
u8  x0, y0, x1, y1            endpoints, 0..255
u32 LE indices                2 bits per texel, texel i in bits 2i, 2i+1
palette (per channel):  e0, e1, (2·e0 + e1) / 3, (e0 + 2·e1) / 3
```

A flat block reads `81 81 80 80 55 55 55 55`.

**Rebuilding Z (formats 39 and 40).**

```
fx = x / 127.5 − 1,  fy = y / 127.5 − 1
fz = sqrt(max(0, 1 − fx² − fy²))
RGBA = (x, y, round((fz × 0.5 + 0.5) × 255), 255)
```

The green-channel convention of these normal maps has not been checked
against Blender's.

### 8.5 DDS export

`texture.to_dds` writes a DDS with a DX10 header holding every contiguous mip
from the largest present. Format 39 data is swapped back to standard BC5.
Formats without a DXGI code (40, 4, 15) are decoded to RGBA8 first and written
as `R8G8B8A8_UNORM` (DXGI 28).

---

## 9. Materials: types 30, 255 and 38

Module: `yeti/material.py`.

### 9.1 Material (type 30)

**Dependencies** (confirmed): `0xFFFFFFFF`, then the material's texture
references, as type 32 keys and type 255 normal-map entries, then its type 38
shader graph last. Find each kind by type, not by position.

The **texture stages** of a material are its dependencies between the
leading null and the shader, in order: type 32 keys, type 255 entries and
`0xFFFFFFFF` for an empty stage. Shader-graph texture nodes address them by
stage (§9.3).

**Payload**, 89–191 bytes (123 is the most common), mostly undecoded:

```
0x00  u8   1 (in every material)
0x01  u8   flags
0x02  u8   ?
0x03  u8   0x80 (in all but 28 materials)
...
0x0E  f32 × 4  a colour, often (1, 1, 1, 1)   (probable)
...
```

What is known about byte 1:

| Bits | Meaning | Status |
| --- | --- | --- |
| bit 0 (`0x01`) | The material uses its base texture's alpha | Probable: set in 92% of materials whose texture labels say "Alpha", 17% of others |
| `0x42` | Value in most opaque materials | — |
| bits 2 and 7 together | Set in 55% of alpha-labelled materials; perhaps alpha test vs blend | Unknown |

Example: `3F200EB8` (an additive "Augmented Reality" marker) has byte 1 =
`0x53` (bit 0 set) and no texture labels; its DXT5 texture `3F200EB5` stores
alpha equal to brightness, so using the alpha removes the black background.

**Vertex colour (probable).** Graphs with an `eSID_VertexColor` node can use
the mesh's vertex alpha as opacity and its RGB as a tint. The FX shaders
document it in their comment text, e.g. graph `782268CB` (material
`782268CA`, light smoke planes): "using Green Chanel for Alpha mask …
Vertex Paint: RGB: Color Tint, A: Alpha"; graph `9D240614`: "if diffuse has
no alpha channel, only vertex alpha is used". The smoke texture is opaque
DXT1 and the plane vertices carry alpha 0–212, so opacity = texture green ×
vertex alpha.

**Mask-only materials (probable).** With no colour texture, bit 0 set, and a
texture labelled "mask", opacity = that texture × vertex alpha. Example:
`AD05D439` (`Mask_Puddle`, puddle decal plane `AD05D43C`, vertex alpha
0–127).

**Screen-space effects.** A material with no textures and no type 255 entry,
whose type 38 graph contains `_vProjPosition`, draws a screen-space quad
(`A926EB89`, a frame-buffer blur). It has nothing to show outside the game.

**Payload tail.**

- **Texture stages and samplers (probable).** The dependencies between the
  leading null and the shader are the material's texture **stages**, in
  order: type 32 keys, type 255 entries and `0xFFFFFFFF` for an empty stage.
  Shader-graph texture nodes address them by stage (below). The payload has
  one 6-byte record per stage, `02 <stage> <u> <v> <a> <b>`, preceded by the
  count: the count equals the number of stages in 6,426 of 6,985 materials.
  `u` and `v` are 1, 2 or 4 (4 on decals and trims, so probably clamp, with
  1 wrap); `a` and `b` are undecoded.
- **Material inputs (confirmed position, probable roles).** The payload ends
  with three RGBA blocks, found in all 6,985 materials:
  `a0 01 f32[4]`, `02 60 01 f32[4]`, `?? a0 01 f32[4]`. They
  are the values of the shader's `MaterialInput2`, `MaterialInput1` and
  `MaterialInput3`, i.e. of its `MaterialColor_Diffuse`, `_Emissive` and
  `_Specular` nodes. Evidence: the second block differs from (0, 0, 0, 0) in
  1,255 of the 1,760 materials whose graph has only an Emissive node, and the
  third differs from white in 279 of the 291 whose graph has Diffuse, Emissive and Specular nodes;
  vehicle material `1E03A48B` has its "VehicleColor" (a Diffuse node) red in
  the first block. Blocks the graph does not read keep stale values.

### 9.2 Normal-map reference (type 255)

**Status: confirmed.** 828 entries (286 files, 542 groups).

```
deps:     [k + 1, texture (type 32), k + 1, 0xFFFFFFFF]     k + 1 resolves to nothing
payload:  empty
```

(The "small value" in earlier notes was the start of the next record; §5.3.)

The texture is format 39 in 659 entries, 40 in 154 and 12 in 11. Type 255 is
the **only** thing that refers to format 39/40 textures, so a material's normal
map is always found through its type 255 dependency.

### 9.3 Shader graph (type 38)

**Status: layout confirmed; slot meanings probable.** 642 entries (224 files, 418
groups), all with different payloads. The payload is the engine
shader editor's whole document: up to eight sub-graphs (one per LOD), every
node with its links and parameters, and the editor's node positions. The nodes
of all 642 parse, and no link points outside its sub-graph. 639 end exactly
where the layout below says; in three old graphs (`AD00ABAE`, `AD008E73`,
`A5011DCC`) the editor layout at the end does not fit. Module: `yeti/shader.py`; the Blender
translation is `importers/shadergraph.py`.

```
u32   flags                  low byte 10 (9 in nine old graphs, 8 in three); high byte not 0 in 153
u32   stage_texture[16]      per-stage fallback type 32 keys; 0xFFFFFFFF = none
sub-graph × 8 (× 4 in the 12 old graphs):
  f32   lod_distance         0, then 10, 30, 60 m (also 35, 37, 40, 45)
  u32   0x102                version
  u32   editor counter
  u32   mode                 0x3 in sub-graphs 0–3, 0x403 in 4–7
  u32   node_count
  u32   1
  node × node_count:
    u32   name length        NUL not counted
    char  name[]             "eSID_<type>\0", zero-padded to 4 bytes (pad bytes are junk)
    u32   n_inputs
    { u32 source, u32 output, u32 swizzle } × n_inputs
    params                   fixed size per node type (table below);
                             Comment, CustomCode, CustomCodeVtx: u32 length, text, pad to 4
editor layout:
  u32 × 3
  per sub-graph: i32 view_x, i32 view_y, f32 zoom, u32 n,
                 n × 132 bytes { u32 node (1-based), i32 x, i32 y, 0 × 28, u32 1, u32 flags }
```

- **Sub-graphs.** Sub-graph 0 is the full shader. The others are LOD
  replacements: 66 graphs have nodes in sub-graph 1, 59 in 2, 8 in 3,
  5 in 4 and none in 5–7. An empty one is a lone MainOutput with nothing
  connected. Import sub-graph 0.
- **Links.** `source` is the 1-based index of a node in the same sub-graph;
  0 means not connected. `output` picks an output of a multi-output node: it
  is non-zero only on `CustomCode`/`CustomCodeVtx` (`Out2`) and
  `DiffuseCube`. `swizzle` picks components:

  | Code | Uses | Meaning |
  | --- | --- | --- |
  | 0 | 1,301 | whole value |
  | 1 | 12,159 | whole value (the editor default) |
  | 4 | 2,599 | `.r` / `.x` |
  | 5 | 1,066 | `.g` / `.y` |
  | 6 | 315 | `.b` / `.z` |
  | 7 | 956 | `.a` / `.w` |

  Evidence: in 12 graphs one Tex2D node feeds the diffuse slot with code 1
  and the alpha slot with code 7, and every link into the flags slot (15),
  which takes a scalar, is code 4. A whole value going into a scalar input
  is read as `.x`, as HLSL truncates. An unconnected input still stores a
  swizzle code, `(0, 0, 0|1|4)`.
- **Editor positions.** 99% of nodes have one; the output is on the right,
  x grows to the right and y downwards. The importer lays out the Blender
  nodes with them.

**Texture nodes** (`Tex2D`, `TexBumpTangent`, `TexBump`, `BlurTex`,
`DepthTexture`: 324 bytes; `OffsetBump`: 328) have one input, the UV, then:

```
u32   stage
char  label[64]              artist label: "Diffuse_UV1", "SMG_UV1", "Normal_UV1"; "Nodesc" = none
char  channel[4][64]         artist names of R, G, B, A, e.g. "Specular_Mask", "Gloss_Mask",
                             "Fresnel_Mask", "SelfIllu_Mask", "OpacityMask"; "N.a" = unused
```

`stage` is a **texture stage**, not a position in the type 32 list. The
texture is material dependency `1 + stage`, counting type 32 keys, type 255
normal-map entries and `0xFFFFFFFF` placeholders alike (empty stages keep
their place: `F20106B2`'s dependencies are `[null, F20106AE, null, null,
null, shader]`). Checked against every material: Tex2D lands on a type 32
key in 10,160 uses and on an empty stage in 117; TexBumpTangent lands on a
type 255 entry in 1,308 and on a plain type 32 texture in 468. A stage past
the material's list falls back to `stage_texture[stage]` of the graph header
(29 of the 39 non-null keys in all graph headers are type 32; e.g. `78216208`). Anything else is
an engine texture: `BlurTex` stage 13 is the frame buffer (67 uses) and
`DepthTexture` stage 7 the depth buffer (16). The earlier reading, "index
into the type 32 list without type 255", gives the same texture whenever the
type 255 entries come last, which most materials do.

**UV sets.** `UVSource` and `VertexUVSource` hold a u32 UV set, 0–2: the
mesh's `UV0`–`UV2`. Where one feeds a texture node directly, it agrees with the
texture's `_UVn` label in 665 of 677 cases (`_UV1` → 0: 592; `_UV2` → 1: 20;
`_UV3` → 2: 53). Where they disagree (e.g. graph `03218C2C`, "Diffuse_UV3" on set 0) the
graph is what was compiled; the importer follows the graph.

**Material inputs.** `MaterialColor_Emissive`, `_Diffuse` and `_Specular`
(and `…VTX`, their vertex-shader forms) are not lighting terms despite their
names: they are the three per-material float4 parameters that the compiled
shaders call `MaterialInput1`, `MaterialInput2` and `MaterialInput3` (2,402,
705 and 220 shaders in `newYetiShadersX360.sdf` name them). Their editor
labels say so ("Material Input 1" on Emissive nodes, "2" on Diffuse, "3" on
Specular). Params (660 bytes): five floats (an editor preview value, RGBA,
then 1), then five 128-byte strings: label and the names of R, G, B, A, which
document what each component does ("VehicleColor"; "Parameters" with R:
Specular, G: Gloss; "SpeedPanandDuDv" with SpeedU, SpeedV, DuDvIntensity).
The values come from the material (type 30, §9.1), not from the graph's preview,
which differs from them in 2,870 of 2,940 Emissive uses. Example: material
`1E03A48B` (a vehicle) has VehicleColor = (0.39, 0.02, 0.02, 1), red; its
graph `AD00A7F3` previews white.

**MainOutput.** Node 1 of every sub-graph, with 25 inputs (24 or 23 in three
old graphs) and no params. Meanings are probable, read from what feeds each
slot across the 642 graphs, all sub-graphs:

| Slot | Uses | Usually fed by | Meaning | Blender |
| --- | --- | --- | --- | --- |
| 0 | 428 | `Normal`, `Tangent2Screen(TexBumpTangent)`, `Normalize3D` | Shading normal | Normal (through Normal Map) |
| 1 | 160 | the same as slot 0 | Second normal (same value in most graphs) | — |
| 2 | 755 | `Tex2D`, `ConstantColor`, `Blender` | Diffuse colour | Base Color |
| 3 | 389 | `DiffuseMultiplier` with nothing connected | Engine diffuse-light scale | — |
| 4 | 417 | `AmbientCube(normal)`, `PixelSH(normal)` | Ambient lighting | — |
| 5 | 463 | `MUL` of a texture and `MaterialColor`, `SpecularCubeMap` | Emissive / added light (self-illumination, FX colour, cube-map reflection) | Emission Color |
| 6 | 166 | `SpecularPowerMultiplier(Tex2D.g)` | Specular intensity (a mask channel) | Specular IOR Level |
| 7 | 163 | `SpecularGlossMultiplier(ConstantVector 500)`, mask × parameter | Gloss: a Blinn-Phong exponent | Roughness = √(2 / (gloss + 2)) |
| 8 | 26 | `LightCurve_Back`, `LightCurve_OverLap` | Lighting curve (back/wrap lighting) | — |
| 11 | 463 | `ColorSelector(Tex2D.a)`, `Tex2D.a`, `MUL(… , VertexColor.a)` | Alpha | Alpha |
| 12 | 33 | `PixelSH`, `ConstantColor` | Extra lighting term | — |
| 14 | 106 | particle alpha products, `MaterialColor_Specular.r` | Unknown (particles, vehicles) | — |
| 15 | 244 | `Force…`, `SinusFX…` (always `.r`) | Shader options and vertex animation (wind sway) | — |
| 16 | 3 | `Blender`, `ColorSelectorSmooth` | Second alpha (FX) | — |
| 18 | 13 | `ConstantColor`, "TransluscentColor" | Translucency colour | — |
| 22 | 179 | `ConstantColor (0, 0, 0, 1)`, `ConstantVector` | Unknown colour | — |
| 23 | 21 | mask channel × parameter ("Heat mask") | Heat for thermal vision | — |

Slots 9, 10, 13, 17, 19–21 and 24 are never connected. Thermal and magnetic
vision are branches inside the graph: `Blender(normal value, other value,
IsMagneticView)` and `HeatSelector` pick the other look when the game mode is
on, so treating both as 0 gives the normal look.

**Node reference.** Counts are node instances over the 642 graphs, all
sub-graphs. "In" is the number of inputs; params are the bytes after them.
Blender column: what `importers/shadergraph.py` builds.

| Node | Count | In | Params | Meaning | Blender |
| --- | --- | --- | --- | --- | --- |
| MainOutput | 5,088 | 25 | — | Shader outputs (above) | Principled BSDF |
| MUL, ADD, SUB | 2,177, 583, 27 | 2 | — | a × b, a + b, a − b, per component | Vector Math / Math |
| MUL2X | 89 | 2 | — | 2 · a · b | Vector Math ×2 |
| Blender | 419 | 3 | — | lerp(a, b, factor) | Mix |
| Combiner4D | 69 | 4 | — | float4(in1.x, in2.x, in3.x, in4.x) | Combine Color + alpha |
| Clamp | 300 | 1 | — | saturate | Math clamp / Mix clamp |
| Invert | 247 | 1 | — | 1 − x | Vector Math / Math |
| Power | 200 | 1 | f32 exponent | xᵖ | Gamma / Math power |
| Normalize3D | 203 | 1 | — | normalize | pass through |
| Luminance | 18 | 1 | — | grey value | RGB to BW |
| ConstantVector, ConstantUVWQ | 566, 22 | 0 | f32 × 4 | constant | folded |
| ConstantColor | 695 | 0 | f32 × 5 | RGBA constant, then a fifth value (0 or 1) | folded |
| ConstantMUL | 494 | 1 | f32 × 4 | x × constant | Vector Math |
| ColorSelector | 118 | 1 | i32 lo, hi | 1 where lo ≤ x·255 ≤ hi, else 0: alpha test (e.g. 120–275) | Math compare |
| ColorSelectorSmooth | 106 | 1 | i32 lo, hi, soft | the same with soft edges (probable) | Map Range (smoothstep) |
| MaterialColor_Emissive / _Diffuse / _Specular | 439 / 131 / 34 | 0 | 660 | MaterialInput1 / 2 / 3 | constant from type 30 |
| MaterialColor_EmissiveVTX / _DiffuseVTX | 12 / 1 | 0 | 660 | the same, vertex shader | constant |
| Tex2D | 1,268 | 1 (UV) | 324 | texture sample | Image Texture |
| TexBumpTangent, TexBump, OffsetBump | 201, 15, 14 | 1 | 324 / 328 | normal-map sample | Image Texture (Non-Color) |
| Tangent2Screen | 198 | 1 | — | tangent-space normal → view space | Normal Map |
| BlurTex, DepthTexture | 55, 13 | 1 | 324 | frame / depth buffer | not built |
| UVSource, VertexUVSource | 879, 89 | 0 | u32 UV set | mesh UV | UV Map `UV0`–`UV2` |
| UV_ConstantMUL | 236 | 1 | f32 × 4 | UV × (u, v): tiling | Vector Math |
| UV_ADD, UV_MUL, UV_Blender, UV_Combiner4D | 104, 52, 22, 19 | 2–4 | — | UV arithmetic | as MUL etc. |
| UVScroll, UVScrollSpeedFactor, VertexUVScroll | 107, 130, 103 | 1–2 | f32 × 4 (speeds) | UV scrolling over time | pass through |
| UV_DUDV | 39 | 3 | f32 × 4 | UV distortion by a DuDv texture | pass through |
| UVRotate, VertexUVBoxAnim | 8, 5 | 1–3 | 12 / 20 | UV rotation, flip-book | pass through |
| RGB2UV, UV2RGB, VertexUVToPixelUV | 220, 195, 135 | 1 | — | type casts | pass through |
| VertexColor | 224 | 0 | — | mesh vertex colour (`Col`) | Color Attribute |
| Normal, VertexNormal, UntransformedNormal | 355, 8, 33 | 0 | — | interpolated normal | default normal |
| Position, ViewPosition, WorldPosition | 111, 88, 20 | 0 | — | positions | 0 |
| LinearFresnel, PowFresnel | 78, 33 | 1 | — / f32 exponent | facing ratio | Layer Weight |
| DiffuseMultiplier, SpecularPowerMultiplier, SpecularGlossMultiplier | 488, 193, 137 | 1 | — | engine scales ("Graphic Watch" settings) | pass through, 1 if unconnected |
| LODMUL, LODBlender | 45, 39 | 1–2 | — | LOD fades | first input |
| AmbientCube, PixelSH, DustFXSH | 307, 111, 41 | 0–1 | — | ambient lighting | 1 |
| SpecularCubeMap, DiffuseCube | 85, 13 | 3 | — | cube-map lighting | 0 |
| IsMagneticView, HeatSelector | 86, 33 | 0 | — | vision modes | 0 |
| ElapseTime, PulseWave, SawWave | 47, 39, 31 | 0–1 | — / f32 × 2 | time | constants |
| SinusFX, SinusFX_UV2, … | 39, 31, … | 0–1 | f32 × 9 | vertex wind sway (slot 15) | — |
| Force… (VisualPrepass, NoPrepass, PerVertexFog, UltraSimpleShader) | 63, 61, 49, 4 | 0 | — | render options (slot 15) | — |
| LightCurve_Back, LightCurve_OverLap | 10, 18 | 0 | — / f32 × 4 | lighting curve (slot 8) | — |
| Comment | 532 | 0 | u32 len, text | artist notes: stages, channels, material inputs | text block |
| CustomCode, CustomCodeVtx | 228, 10 | 8 | u32 len, HLSL | HLSL with `Input1`…`Input8`, `Out1`, `Out2` | `Input1` passed through; source in the text block |

The other 45 types include `PixelViewToWorld` (113 uses, passed through),
`Vertex_UV_ConstantMUL` (61, built like `UV_ConstantMUL`), `RGB_Ramp`,
`FlatChrome`, `VolumeAlpha` and `Vertex…` variants of the nodes above. The rest
occur fewer than 50 times each. Their sizes are in `PARAM_SIZE` in
`yeti/shader.py`.

**Comments** are the most useful documentation the files hold. They name the
stages and channels, e.g. graph `0932C2AC`: "Shader for NPC. -Stage 0:
Diffuse map on UV1 -Stage 1: Encoded Mask 1 on UV1 Red channel: Specular
mask, Green channel: Gloss mask, Blue channel: Fresnel mask -Stage 2: Normal
map on UV1".

**Importer rule** (`importers/shadergraph.build`, fallback `material.load`):

1. Parse the graph and take sub-graph 0. Read the material inputs from the
   type 30 tail (§9.1).
2. Walk back from MainOutput. Slot 2 → Base Color, 11 → Alpha, 0 → Normal,
   5 → Emission Color (strength 1), 6 → Specular IOR Level, 7 → Roughness
   = √(2 / (gloss + 2)). Constants fold; engine-only nodes take the values in
   the node table, so `Blender(x, y, IsMagneticView)` becomes `x`.
3. Texture node → the stage's texture: material dependency 1 + stage, a
   type 255 entry resolved to its texture, else `stage_texture[stage]`, else
   nothing. Bump nodes read their image as Non-Color.
4. Stage textures that no output reaches are added unconnected and labelled.
   The graph's comment, node list and HLSL go to a text block
   `shader_<key>`; the material gets `grfs_shader`, `grfs_graph` (outputs
   wired) and `grfs_untranslated` (node types passed through).
5. If neither a non-constant Base Color nor an Emission came out (322 of
   6,985 materials), undo and use the label rule: Base Color is the first
   texture labelled "Diffuse", failing that the first whose label does not
   contain "norm", "dudv", "mask", "noise", "wave" or "bump"; alpha from a
   label saying "Alpha", the alpha flag, or a comment naming a channel; the
   type 255 texture is the normal map.

Worked example, graph `782268CB` (light smoke, material `782268CA`, material
inputs (1, 1, 1, 1), (0.6, 0.6, 0.6, 1), (1, 1, 1, 1)):

```
  1 MainOutput      slot 2 ← 6, slot 5 ← 11, slot 11 ← 16
  2 Tex2D           (UV ← 9) stage 0 'Diffuse'  [N.a, OpacityMask, N.a, N.a]
  3 VertexColor
  4 MUL             (3.a, 2)                      vertex alpha × texture
  5 MaterialColor_Emissive  'RGB'                 MaterialInput1 = 0.6 grey
  6 ConstantColor   0 0 0 1                       diffuse: black
  8 VertexUVScroll  (10) 0 150 0 0                scrolling UV0
  9 VertexUVToPixelUV (8)
 10 VertexUVSource  UV0
 11 MUL             (5, 18)                       emissive = 0.6 × vertex RGB
 12 MUL             (4, 5.a)
 13 ColorSelectorSmooth (12) 10 255 130           soft alpha edge
 14 ConstantVector  0 0 0 1
 15 IsMagneticView
 16 Blender         (19, 14, 15.r)                alpha, or 0 in magnetic view
 18 DiffuseMultiplier (3)
 19 SpecularPowerMultiplier (13)
```

Blender: Base Color black, Emission = 0.6 × `Col`, Alpha = smoothstep(10/255,
140/255, vertex alpha × texture red).

---

## 10. Render meshes: types 25, 27 and 115

Module: `yeti/mesh.py`.

### 10.1 Visual (type 25)

**Status: confirmed; all 13,324 visuals (files and groups) fit.**

A visual ties one or more geometry parts to their materials and an optional
skin.

**Payload** (the grouping):

```
0x00  u8   ?
0x01  u8   ?
0x02  u8   flags?
0x03  u8   ?
0x04  u8   0x80 | P                       P = pieces per level of detail
0x05  u32  0
0x09  u8   L                              levels of detail; 0 = none (one level)
0x0A  u8   0
0x0B  f32  (a, b) × L                     (0, 100) first, then pairs such as (10, 25)
...   u16  material slots × (P × max(L, 1))   one count per part, LOD-major
```

The payload ends there.

The meaning of the `(a, b)` floats is unknown (switch distances or screen
sizes, probably).

**Dependencies**, in order: for each of the `P × max(L, 1)` parts, its type 27
geometry key followed by its `n` material slots (type 30 keys, or
`0xFFFFFFFF` for an empty slot); then the type 35 skin key or `0xFFFFFFFF`.

```
[27, 30 × n0] [27, 30 × n1] … [35 or 0xFFFFFFFF]
```

Part *i* is level of detail `i // P`; LOD 0 is the most detailed. All parts
share the skin.

Do not stop at an empty slot: batch material indices count them
(`A50356E6` has 7 slots, the last empty).

If the payload does not start with a byte with bit 7 set at `0x04`, the
importer falls back to walking the dependencies by type: a 27 starts a part,
30s and `0xFFFFFFFF`s are its slots, a 35 ends the list.

**Pieces vs levels of detail.** With `L = 0`, the parts are pieces of one
model with different bounding boxes (`4815A821`: four static pieces;
`7822C6A0`: a rigged body plus an unskinned part, probably its destroyed
state). With `L > 0`, each LOD repeats the same `P` pieces at lower detail
(`6C3009D6`: P = 8, L = 3, 24 parts).

### 10.2 Geometry header (type 27)

**Status: confirmed; all 13,931 entries (files and groups) parse to the last
byte.**

**Dependencies:** the type 115 buffer key; skinned geometry has a second
dependency, `0xFFFFFFFF`.

**Payload:**

```
u8   batch count
u32  2
u32  id                             unknown; nearly unique, not an index key
u8   flags                          bit 0 = skinned (exact); 4 static, 7 or 15 skinned
u8   ?                              0, 1, 2, 64, 66
u16  a                              16 in most, 0 in 514, 18 or 80 (skinned only)
if a != 0:
  u16 b                             15 in most; 13–23 otherwise
batch[batch count]:
  u16 first vertex
  u16 vertex count
  u16 first index
  u16 triangle count                (index count / 3)
  u16 first submesh                 into the type 115 submesh table
  u16 submesh count
  u8  flags                         0x04, or 0x84 when draw records follow
  u8  x                             material index if flags & 0x80 is clear; otherwise 1
  if flags & 0x80:
    u8 n
    { u16 first index, u16 triangle count, u16 first submesh, u16 submesh count } × n
    u8 material                     the batch's material index
  u8  palette count                 0 on static batches
  u8  palette[palette count]        skin bone index for each vertex bone slot
u8   0x20                           trailer marker
u16  total vertices
u16  total indices
u16  0
f32  min x, min y, min z, max x, max y, max z     bounding box of the decoded positions
u8   0xFF
if a == 18:                         149 entries (files and groups), all skinned
  u32 ?                             0–25
  f32 (1, 0, 0), (1, 0, 0)          ?
```

The payload ends there: this accounts for every byte of all 13,931 entries.

**Batches.** A batch is a run of consecutive type 115 submeshes drawn with one
material and one bone palette. Its material index points into the part's slot
list in the visual (§10.1): the byte after the draw records if `flags & 0x80`,
else `x`. In about 40 batches the index runs past the list; clamp it to the
last slot. The draw records themselves (sub-ranges, many empty) are not
understood and are not needed.

The 16-bit batch fields wrap on very large meshes. The type 115 submesh table
is authoritative: the importer assigns triangles to batches by submesh
(`first submesh`, `submesh count`), not by the batch's index range.

### 10.3 Buffers (type 115)

**Status: confirmed.** No dependencies.

```
0x00  u32  3
0x04  u32  4
0x08  u8   vertex stride (32 in all 12,214 entries)
0x09  u16  vertex count
0x0B  u32  index count
...
0x19  u8   submesh count S
...
0x2B  u32  X                       vertex buffer offset = X + 15 + 6 × S
...
0x37  f32  centre x, y, z          dequantization sphere
0x43  f32  radius
...
0x4F  submesh block[S], 0x80 bytes each:
        +0x00  91 xx FF 06 04 FF 30 00
        +0x08  u16 BE vertex count
        +0x0A  u16 BE index count
        +0x0C  … (looks like Xenos fetch and draw constants)
D     vertex declaration, D = 0x4F + 0x80 × S:
        D+0x00  16 bytes   01 06 01 00 00 00 00 00 00 03 03 01 06 00 00 00
                           (or 01 0C 01 00 … 00 02 03 01 0C … in 942 entries)
        D+0x10  u8 element count (7), u8 stride (0x20), u8 7, u8[5] 0
        D+0x18  element[7], 8 bytes each:
                  u8 offset, u8 format, u8 components, u8 register,
                  u8 4 (8 for position), u8 usage, u16 0
...   u16 BE offset table
VB    vertex count × 32 bytes
IB    index count × u16 LE
      12-byte trailer
```

The payload size is exactly `VB + 32 × vertices + 2 × indices + 12` in 13,913
of 13,931 entries, groups included. The other 18 (for example `AE101FBC`) have
extra data. For them the importer first tries the vertex buffer that would end
at the trailer, then scans for a start whose indices all fall below the vertex
count. (Its code says 16 rather than 12 because of the 4 extra bytes that
`read_split` returns, §5.3.)

**Submeshes** are consecutive ranges of both the vertex and the index buffer,
in block order. Their counts add up to the header totals.

**Indices** are `u16` LE, a triangle list, indexing the whole vertex buffer.
Triangles are **counter-clockwise** seen from the front (Blender's winding).

### 10.4 Vertex layouts

Only two declarations exist. Which one a buffer uses is given exactly by
type 27 flag bit 0.

| Offset | Static (11,387 buffers) | Skinned (827 buffers) |
| --- | --- | --- |
| `0x00` | position, `s16 × 4` | same |
| `0x08` | UV 0, `s16 × 2` | same |
| `0x0C` | UV 1, `s16 × 2` | same |
| `0x10` | UV 2, `s16 × 2` | bone weights, `u8 × 4` |
| `0x14` | colour, `u8 × 4` | bone slots, `u8 × 4` |
| `0x18` | normal, packed `u32` | same |
| `0x1C` | tangent, packed `u32` | same |

Declaration element tuples (offset, format, components, register, usage):

| Offset | Static | Skinned |
| --- | --- | --- |
| `0x00` | (0, 5, 4, 0x20, 0) | same |
| `0x08` | (8, 5, 2, 5, 8) | same |
| `0x0C` | (12, 5, 2, 6, 9) | same |
| `0x10` | (16, 5, 2, 7, 10) | (16, 4, 4, 0x22, 1) |
| `0x14` | (20, 4, 4, 9, 3) | (20, 7, 4, 0x21, 7) |
| `0x18` | (24, 6, 1, 0x23, 2) | same |
| `0x1C` | (28, 6, 1, 0x24, 14) | same |

Element formats: 5 = 16-bit signed, 4 = 8-bit normalized, 7 = 8-bit integer,
6 = packed 32-bit word.

### 10.5 Decoding vertex elements

**Position** (confirmed). `s16 x, y, z, w` LE:

```
pos = centre + (xyz / 32767) × (w / 32767) × radius
```

`centre` and `radius` are the type 115 sphere at `0x37`. One of x, y, z is
always ±32767 (the vector is scaled so its largest component is full scale)
and `w` carries the length. Ignoring `w` gives wrong shapes on most meshes.

**UV sets** (confirmed). `s16 u, v` ÷ 1024. Values outside 0–1 tile. The V
axis points down (Direct3D); for Blender use `v' = 1 − v`. UV 1 and UV 2 are
usually within 0–1 and often equal (lightmap or blend UVs, probably).

**Colour, static only** (probable). Four `u8` in memory order **R, G, B, A**,
normalized. Often used as mask data rather than visible colour, so pass it
through unchanged.

**Normal and tangent** (confirmed). A `u32` LE holding three signed 10-bit
fields:

```
for i in 0, 1, 2:
    v = (word >> (10 × i)) & 0x3FF
    if v >= 512: v −= 1024
    component[i] = v / 511
top 2 bits: 0
```

The tangent points along +U. There is no handedness bit; build the bitangent
as `cross(N, T)` and flip it where the UVs are mirrored.

**Bone weights and slots, skinned only** (confirmed). Four `u8` weights at
`0x10` that sum to 255, stored largest first, and four `u8` bone slots at
`0x14`; weight *j* pairs with slot *j*. A weight of 0 marks an unused slot.

A slot is **not** a bone index. Look it up in the palette of the type 27 batch
that contains the vertex's submesh:

```
skin bone index = batch.palette[slot]        index into the type 35 bone list
weight          = weight byte / 255
```

### 10.6 Building a mesh

```
for each part of the visual (or only LOD 0):
    geo  = type 27 of the part;  buf = its type 115
    positions, UVs, normals, colours  ← per vertex (§10.5)
    triangles                         ← index buffer, in threes
    batch of submesh s                ← the batch whose [first submesh, + count) contains s
    material of triangle t            ← slots[batch(submesh(t)).material]
    skinned: bone of (vertex, j)      ← batch(submesh(vertex)).palette[slot j]
```

---

## 11. Skins and skeletons: types 35, 134 and 117

Modules: `yeti/mesh.py` (`parse_skin`), `yeti/anim.py` (`parse_skeleton`).

### 11.1 Bone hash

**Confirmed.** A bone is identified by the standard CRC-32 (zlib `crc32`, no
terminator) of its name:

```
crc32("Hips")  = 0xDED10611
crc32("Spine") = 0x530EC1CB
crc32("Root")  = 0xB6C65665
```

Skins, skeletons and clips all use this hash, so a clip track can be matched
to any armature bone by `crc32(bone.name)`.

### 11.2 Skin (type 35)

**Status: confirmed; all 483 (files and groups) parse.** The last dependency of a skinned type 25
visual. A self-contained skeleton for that mesh.

```
0x00  u8  0
0x01  u8  bone count (1–99)
0x02  u8  0
0x03  bone[bone count], 196 bytes each:
        +0x00  u32  name hash (crc32)
        +0x04  i8   parent bone index (−1 for the root)
        +0x05  u8   8
        +0x06  u16  0
        +0x08  f32  local translation x, y, z
        +0x14  f32  × 4, (0, 0, 0, 1) in the samples (unknown)
        +0x24  f32  local rotation x, y, z, w        parent-relative
        +0x34  f32  × 4, (0, 0, 0, 1) in the samples (unknown)
        +0x44  f32  bind matrix 4 × 4, row-major, translation in row 3
        +0x84  f32  inverse bind matrix 4 × 4, same convention
...   names[bone count]:
        u8   length, NUL included
        char name[length]
```

The bone order is the skin's own; type 27 palettes index it.

**Bind matrices chain from the local transforms** (confirmed, error 2 × 10⁻⁷
on an 89-bone skin). With column-vector matrices (the stored row-major matrix
transposed):

```
bind[i] = bind[parent(i)] · T(translation[i]) · R(rotation[i])
```

So setting each Blender edit bone's matrix to the bind matrix gives the game's
rest pose.

Character skins have 82–99 bones (mostly 88) with human names (`Hips`, `Spine`, …).
Props and vehicles have their own (`Fbx_Root` with `Bone01`–`Bone53`;
`Root`, `DoorLiftA1`, `DoorLiftB1`; `Hips` with `Wheel_L1`).

### 11.3 Skeleton (type 134)

**Status: confirmed.** Ten rigs: two files (`36300002`, `F3133331`, both
85-bone humans) and eight group-only entries (`F313332F` a 90-bone human,
`3130D587` a 33-bone walker, `353014D1` a 19-bone landing craft, and five
vehicles of 7–27 bones such as `2532776E` and `29310267`).

```
0x00  u8[3]  05 00 00
0x03  root bone (bone 0), 40 bytes:
        +0x00  u32  bone count (root included)
        +0x04  u32  hash
        +0x08  u32  0
        +0x0C  f32  translation x, y, z
        +0x18  f32  rotation x, y, z, w
0x2B  bone[count − 1], 40 bytes each:
        +0x00  u32  ? (not the name index)
        +0x04  u32  hash
        +0x08  u32  parent hash
        +0x0C  f32  translation x, y, z
        +0x18  f32  rotation x, y, z, w        parent-relative
...   other tables (undecoded; 122 bytes in 36300002)
...   u16 name count, u16 byte length, NUL-separated names
...   'EditorSectionStartHere\0', then the rig's editor name (§17)
```

Name *i* belongs to bone *i*: the root is `names[0]` and the record at
`0x2B + 40 × j` is `names[j + 1]`. The parser finds the name table by
scanning after the records for a `u16` equal to the bone count followed by a
byte length that fits. Parents are resolved by hash.

Only `count − 1` records follow the root; a further record reads as garbage.

### 11.4 Skeleton set (type 117)

**Probable.** Refers to a type 134 rig (`3130D588` → `3130D587`). Placed
objects with flag `0x400000` (§14.8) depend on one: they are animated
characters.

---

## 12. Animation clips: type 50

**Status: confirmed; all 6,745 clips (files and groups) of all three versions
decode, and every record walk ends exactly on the trailer.** Module:
`yeti/anim.py`.

Dependencies: two, usually `0xFFFFFFFF` and a type 51 events key.

Headers, counts and hashes are **little-endian**. Track values and own key
times are **big-endian**.

### 12.1 Header

| Offset | Version 6 (3,533 files) | Version 4 (221) | Version 5 (12) |
| --- | --- | --- | --- |
| `0x00` | `u8` version | same | same |
| `0x01` | `u8` record count | same | same |
| `0x02` | `u16` frame count | same | same |
| `0x04` | `u8, u8` unknown (often 9 and 5), `u8[6]` 0 | `f32` frame rate (30.0 in all) | as version 6 |
| `0x08`–`0x12` | — | unknown | — |
| `0x0C` | `u32` unknown (grows with the clip) | (inside the unknown bytes) | `u32` unknown |
| Records start | `0x10` | **`0x13`** | `0x10` |
| After the records | trailer (§12.5) | nothing | `u32 ?`, `u32` own key |

Versions 5 and 6 store no frame rate; assume 30 fps.

### 12.2 Records and tracks

```
record:
  u32  hash          crc32 of the bone name; 0 for the kind 1 record
  u8   kind          2 = bone, 1 = clip root (root motion), 9 = camera or object
  u8   track count
  track[track count]:
    u16  size        bytes of values only (padding included, key times excluded)
    u8   channel     (§12.4)
    u8   format      (§12.3)
    if format in (0x01, 0x07):  u8 key time × n,     padded to 4 bytes
    if format in (0x02, 0x08):  u16 BE key time × n, padded to 4 bytes
                     n = size / 4 (formats 1, 2) or size / 12 (formats 7, 8)
    u8   values[size]          padded to 4 with 0xCD
```

Record counts (files and groups): 301,788 bone, 5,687 root and 674
camera/object records.
In format 1/7 tracks with a single key, the padding after the key time is not
cleared (`00 01 02 03`).

### 12.3 Track formats

"Clip table" means the clip-wide key times in the version 6 trailer; such a
track has exactly `key count` values.

| Format | Key times | Each value | Number of keys |
| --- | --- | --- | --- |
| `0x00` | every frame | `f32` BE | frame count |
| `0x0A` | every frame | `f32` BE × 3 | frame count |
| `0x01` | own, `u8` | `f32` BE | size / 4 |
| `0x02` | own, `u16` BE | `f32` BE | size / 4 |
| `0x07` | own, `u8` | `f32` BE × 3 | size / 12 |
| `0x08` | own, `u16` BE | `f32` BE × 3 | size / 12 |
| `0x04` | constant | `f32` BE × 3 | 1 |
| `0x0F` | constant | `f32` BE | 1 |
| `0x0E` | constant | packed quaternion (6 bytes + 2 pad) | 1 |
| `0x0B` | clip table | packed quaternion, 6 bytes | key count |
| `0x0C` | clip table | `f32` BE | key count |
| `0x0D` | clip table | `f32` BE × 3 | key count |
| `0x09` | in each key | 64-bit BE key (§12.6), version 4 only | size / 8 |

Versions 4 and 5 never use `0x0B`–`0x0D`.

### 12.4 Channels

The same for all record kinds.

| Channel | Meaning | Value width |
| --- | --- | --- |
| `0x00`, `0x01`, `0x02` | translation x, y, z | scalar |
| `0x0F`, `0x10`, `0x11` | translation x, y, z | scalar |
| `0x03`, `0x0E` | translation vector | 3 |
| `0x0D` | rotation, packed quaternion (formats `0x0E`, `0x0B`) | 6-byte |
| `0x0A` | rotation quaternion with **w** dropped: stores x, y, z | 3 |
| `0x07` | rotation with **x** dropped: stores y, z, w | 3 |
| `0x08` | rotation with **y** dropped: stores x, z, w | 3 |
| `0x09` | rotation with **z** dropped: stores x, y, w | 3 |
| `0x04`, `0x05`, `0x06` | Euler x, y, z in radians, `q = Rz · Ry · Rx` (probable) | scalar |
| `0x0C` | camera vertical field of view, degrees (probable "vertical") | scalar |
| `0x0B` | rotation, format 9 keys (version 4) | 64-bit |

For a dropped-component channel, the dropped component is
`+sqrt(max(0, 1 − sum of squares of the other three))`.

All rotations are **absolute, parent-relative local rotations**, and
translations are absolute local translations (not deltas from rest).

### 12.5 Version 6 trailer

```
u32  unknown          0 in 2,535 clips; non-zero in 998 (e.g. EB EC FE 7C in B320FB72)
u32  the clip's own archive key
u16  key count
key times[key count]  u8 frame numbers, or u16 LE if frame count > 255
if key count > 0:
  u16 k               0 in 5,289 clips
  if k > 0:           55 clips
    { u16 frame, u16 ? } × k
    u16 ?
```

The part after the key times is probable. It accounts for the end of 6,348 of
6,394 clips, 1,004 of which have no key times; the other 46 end in some other
way. The importer does not read it. In `B32103AE` it is `k = 2`, `(0, 2)`,
`(440, 3)`, then 441; perhaps cuts within a cutscene.

Find the trailer by the own key, not by a zero word. The first key time is 0
and the last is `frame count − 1`.

### 12.6 Rotation encodings

**Packed quaternion, 6 bytes** (confirmed). Three **big-endian** `u16` words
`a, b, c`:

```
dropped = x if a & 0x8000; y if b & 0x8000; z if c & 0x8000; else w
each word: value = (bit 14 ? −1 : +1) × (word & 0x3FFF) / 16383 / sqrt(2)     sign-magnitude
the three values fill the other components in x, y, z, w order
dropped component = +sqrt(max(0, 1 − sum of squares))
```

At most one top bit is ever set.

**Format 9 key, 64 bits** (confirmed; version 4). One big-endian `u64`:

```
bits 63–53  frame (11 bits)
bits 52–51  dropped component (0 = x, 1 = y, 2 = z, 3 = w)
bits 50–34  value a (17 bits)
bits 33–17  value b
bits 16–0   value c
each value: (bit 16 ? −1 : +1) × (bits 0–15) / 65535 / sqrt(2)     sign-magnitude
a, b, c fill the other components in x, y, z, w order
dropped component = +sqrt(max(0, 1 − sum of squares))
```

### 12.7 Record kinds

**Bone (kind 2).** Match to a bone by hash. In Blender, pose channels are
relative to the rest pose, so convert each key:

```
pose_rot = rest_rot⁻¹ · key_rot
pose_loc = rest_rot⁻¹ · (key_loc − rest_loc)
```

with `rest_*` the bone's local rest transform (from the skin or rig). A
channel missing from a record keeps the rest value.

**Clip root (kind 1, hash 0).** Root motion: the character's ground
trajectory and facing. The Hips record already contains the movement, so do
not apply the root on top of it. To play a clip **in place**, move the Hips by
`R0 · R(t)⁻¹`, where `R(t)` is the root record's transform at time *t* and
`R0` its transform at the first key. Over 2,039 walking clips this takes the
median travel from 2.34 m to 0.08 m.

**Camera or object (kind 9).** World-space keys. A record with a channel
`0x0C` track is a camera; the rest are cinematic objects.

### 12.8 Cameras

A camera looks along its local **+X** with **+Y** up. For a Blender camera
(looking along −Z, +Y up), multiply the key's rotation matrix by

```
[[0, 0, −1],
 [0, 1,  0],
 [1, 0,  0]]
```

whose columns are Blender's camera X, Y and Z axes in game axes. Lens from
the vertical field of view: `lens = sensor_height / (2 tan(fov / 2))`. The
importer uses a vertical sensor fit with a 24 mm sensor, so `lens = 12 / tan(fov / 2)`.

### 12.9 Sampling

The importer resamples every channel of a record onto the union of its key
times, interpolating linearly (rotations with nlerp, after flipping signs so
consecutive keys have a positive dot product). Key time *t* becomes Blender
frame `t + 1`.

---

## 13. Clip events, banks and sets: types 51, 48, 49, 111, 144 and 19

### 13.1 Clip events (type 51)

**Status: probable for versions 1 and 4; versions 5 and 6 undecoded.** The
second dependency of a type 50 clip.

```
char[4]  '.aev'
u32      version          6 (1,227 files), 5 (941), 1 (122), 4 (118)
u32      event count
...      events
```

Versions 1 and 4, in 277 of 393 entries, have fixed-size events:

```
u8   3
u8   1 (version 1) or 4 (version 4)
u16  0
u16  id
u16  2
u32  hash                 often a bone name hash (Fake_gunroot_Position, RightFoot, LeftHand), or 0
time × 2 (v1) or × 3 (v4):
  u16 frame, u16 fraction / 65536
```

They look like contact intervals; a time of 100.0 or 99.998 probably means
"to the end". Versions 5 and 6 are packed differently: after the count comes a
`u32` that grows with the payload, then words such as `82 C0 6C 00`. Events
have hashes, not names.

### 13.2 Animation bank (type 48)

**Status: confirmed for the clip lists.** Dependencies are the bank's
contents. Of 399 banks: 333 list type 50 clips directly, 31 list type 49
entries, 89 also list type 144 vehicle layers, 4 list other banks and 34 list
nothing that resolves. A bank holds clips for one skeleton.

The payload (14 bytes to 53 KB: a small count, then 20-byte entries with
floats such as 0.2, 0.2, 1.0) is undecoded.

Levels list banks directly among their dependencies.

### 13.3 Type 49

**Probable.** Listed by banks; its dependencies are type 50 clips. The payload
is 6 or 18 bytes, probably blend parameters.

### 13.4 Animation set (type 111)

**Probable.** Dependencies: type 48 banks and further type 111 sets
(`B212D429`: 7 banks and one 111). Payload, 6 bytes: `u32 2` (1 in
`82100055`), then a `u16` count of the type 48 banks among the dependencies
(exact in all 234 entries). A character's type 13 objects depend on
these. Following `111 → 111 … → 48 → 50` (and `48 → 49 → 50`) gives the clips
the game loads for that character.

### 13.5 Vehicle animation layers (type 144)

**Unknown.** Seven entries, `CHNK` chunks `askt` and `anil`, with names such
as `Default`, `DoorFL` and `LeftDoors`. Some banks list them.

### 13.6 Action set (type 19)

**Probable.** `CHNK` chunks `SERI`, `seqn`, `tgrp`, `atmn`, `trko`, `acte`.
Dependencies include type 50 clips and type 13 objects. The set's name is the
`char[]` 10 bytes after the `CHNKacte` tag (`acte`, `u32 8`, `u32 1`,
`FF FF`, name).

---

## 14. Levels: types 2, 54, 95, 4, 7, 114, 13 and 28

Module: `yeti/level.py`. Counts include group entries, which matter here: 178
of 678 worlds and 15,500 of 130,142 objects exist only as groups.

### 14.1 Structure

A **level** (type 54) is made of **worlds** (type 4), the areas that stream in
and out. Each world has an **object list** (type 7) of **placed objects**
(type 13). An object has a world matrix, a visual and its own components.

### 14.2 Level list (type 2)

**Probable.** One entry, key `0x1001`. 728 dependencies, mostly triples of
(type 4 world, type 54 level, type 114 grid or `0xFFFFFFFF`). Payload: a
`SERI` chunk around an `LDB2` table of 221 records of 2D float points (unknown
meaning). Not needed: list the type 54 entries from the index instead.

### 14.3 Level manifest (type 54)

**Confirmed.** Dependencies: every asset the level loads, in load order
(up to 22,155 keys). Payload, a size table:

```
'CHNK' 'SERI' u32 size, u32 n_deps
'CHNK' 'FIA1' u32 size, u32 n_deps
u32  n                       = n_deps
u32  record_size[n]          the dependency's size field + 4: its whole record (§5.3)
```

The records are stored mostly in this order, which is where the group copies
a level uses are found. Levels have 1–24 worlds and up to 5,078 objects. The
220 manifests give 213 distinct dependency lists but only 113 distinct object
sets (levels sharing objects probably differ in game mode or scripting).

### 14.4 World list (type 95)

**Probable.** Dependencies: the level's type 4 worlds. An `IWOR` chunk holds a
per-world table (undecoded). In 12 of 73 entries a `WORG` chunk names groups
of worlds with one `WRG1` chunk per group:

```
'CHNK' 'WRG1' u32 size, u32 n
char  name[]               'Bta01_Worlds', 'Airlock03_Worlds', 'Skydome01_World'
u32   flag                 0 or 1
u16   world count          this group takes the next `count` type 4 dependencies, in order
u32   id
```

These are the only names of level parts in the archive. To find out which
mission or map a level is, see §14.10.

### 14.5 World (type 4)

**Confirmed for the links.** Among its dependencies are exactly one type 7
object list, one type 6, one type 114 grid and one type 135, and sometimes a
type 95 and a type 61. Their positions vary; find them by type.

The payload is `CHNK` chunks `GWWL`, `WCFG`, `FBK `, `WSA `, `GFX `, `COV `,
`DTS `, `NAV `, `MISC`, `PROP`: about 200 bytes of counts and version
numbers. No lighting, sun or fog values were found here or in type 6.

### 14.6 Object list (type 7)

**Confirmed.** Dependencies: type 13 object keys. Payload:

```
u8[8]  0
u32    13 × n_deps          the type of each dependency
```

Some listed keys are in no index entry (2,274 of 4,268 in level `0162924F`);
skip them.

### 14.7 Streaming grid (type 114)

**Confirmed for the header** (652 of 658 parse).

```
char[4]  'TDRG'
u32      2
u32      level count (1–8)
level[count], 36 bytes each:
  u32  2
  f32  origin x, origin y
  f32  1.0
  u16  level index, u16 0xCDCD
  u32  cells x, cells y
  f32  cell size x, cell size y
...      further data (undecoded)
```

Level 0 of `2A302888` is 128 × 128 cells of 16 m from (−1000, −1195.62).

### 14.8 Placed object (type 13)

**Confirmed for the matrix and links.**

```
0x00  u32     0
0x04  u32     flags                   component bits, below
0x08  u32     ?                       0x40, 0x41, 0x60, 0x61 …
0x0C  u8[3]   ?
0x0F  f32     matrix[16]              world transform; not 4-byte aligned
0x4F  ...     properties (variable; some with names such as 'Auto Deactivate Time')
```

**Matrix.** Four rows of four floats. Rows 0–2 are the world-space images of
the local X, Y and Z axes (scale included); row 3 is the translation. The
fourth float of each row is (0, 0, 0, 1). Matrices are world-space; no parent
link has been found. In Blender:

```python
m = struct.unpack_from('<16f', payload, 0x0F)
obj.matrix_world = Matrix((m[0:4], m[4:8], m[8:12], m[12:16])).transposed()
```

**Flags.** Most bits say that a kind of dependency is present. "Exact" means
set on every object with that dependency and on no other.

| Bit | Meaning |
| --- | --- |
| `0x08` | Has a type 25 visual (with `0x8000` and `0x80000` almost always) |
| `0x10` | Has a type 111 animation set (every one; 75% of objects with the bit) |
| `0x20` | Has a type 81 collision reference (exact) |
| `0x80` | Has a type 84 (exact) |
| `0x100`, `0x200` | Set on nearly all objects |
| `0x800` | Has a type 78 (exact) |
| `0x20000` | Has a type 40 (every one, plus `1B18CEEA` and `6210C3C6`, which have none) |
| `0x400000` | Has a type 117 skeleton set (98%): an animated character |
| `0x800000` | Has a type 52 sound-event record (96%) |
| `0x2000000` | Set on most of the 313 objects that link other type 13 objects |
| `0x4000000` | Has a type 125 (exact) |
| `0x20000000` | Trigger (every object with `TriggerType` properties) |
| `0x80000000` | Spawner (99% of objects with `SpawnerMode` properties) |

**Dependencies.** Component dependencies come in a fixed relative order, each
present only when its flag is set:

```
template key, 84, 25 visual, 28 colours, … 78, 81 collision, 52, 40, 117, 120, 125, 14
```

Other keys are interleaved (repeats of the visual's type 115 buffer and type
126 chunks, probably streaming hints; type 13 links), so find each dependency
by type. The importer takes the first dependency of each type.

| Dependency | Meaning |
| --- | --- |
| first | A template key shared by all objects with the same visual; `0xFFFFFFFF` in 44,853 objects. Not needed. |
| type 25 | The visual. No object has two. Objects without one are logic (spawners, triggers). |
| type 28 | The object's own vertex colours (§14.9) |
| type 81 | Collision (§15). The hull is in the visual's local space; apply the object's matrix to it too. |
| type 111 | Animation set (§13.4) |
| type 117 | Skeleton set (§11.4) |
| type 125 | Hooks: named attachment points (§16.7) |
| type 40 | An effect, with its material (probable) |
| type 120 | Effects, `120 → 119 → 118 → 30` (probable) |
| types 84, 78 → 79 | Zone or physics component (triggers, destructibles). The title updates file type 79 under "Zone". Not decoded. |

### 14.9 Per-instance colours (type 28)

**Confirmed for the pairing; probable for the channel order.**

```
u16  count                    = vertex count of the object's visual
u8   colour[count][4]         memory order R, G, B, A (probable)
```

Colour *i* belongs to vertex *i* of the visual's type 115 buffer. It is baked
lighting, stored dark (median brightest channel 20 of 255); the multiplier the
shader applies is not known, so scale by 2–4 by eye. Alpha is not sun
visibility; keep it separate.

Because the colours belong to the object, a mesh shared between instances
cannot carry them: copy the mesh per object to use them.

### 14.10 Which level is which

**Confirmed for the codes; the names are matched by order.** No level has a
name, but the sounds and scripts it loads carry the name of its mission. Take
the level's type 54 dependencies of types 52, 61, 64, 122 and 19, and look in
their payloads for a mission code: `C` and three letters for the campaign
(`CZAM`, `CMSC`), `MA` and two digits for multiplayer maps, `MH` and two digits
for Guerrilla maps. For example, a type 64 sound area is called
`MH01_Amb_Rfx_Town01`.

Levels of one mission have consecutive keys. [GAME_DATA.md](GAME_DATA.md#which-level-is-which)
has the full table, with mission and map names.

---

## 15. Collision: types 81, 80 and 86

Module: `yeti/level.py` (`load_hulls`, `parse_hull`).

### 15.1 Collision reference (type 81)

Dependencies include the type 80 hulls of the object. The payload is
undecoded. Placed objects reach it with flag `0x20`.

### 15.2 Hull (type 80)

**Status: confirmed; all 16,076 hulls parse with triangles.** Dependency 0 is
the type 86 named object.

```
u16  n
f32  point[n][3]
u16  t
{ u16 surface, u16 i0, u16 i1, u16 i2 } × t        triangles
f32  face normal[t][3]
u8   surface entry[k][16]                           k = largest surface value
u8   tail[38]                                       undecoded
```

Every index is below `n` and the size works out exactly. Triangles are
counter-clockwise. `surface` runs 0–7: a value *s* in 1 … k selects entry
*s* of the table, 0 selects none. The entries hold small IDs such as `0x15`,
`0x23` and `0x6B`, probably physics materials. They are not simply positions in
the material list of §15.4: some are larger than its 112 entries. Points are in
the visual's local space.

### 15.3 Named collision object (type 86)

```
0x00  u32   0xECD70201
0x04  u32   ?
0x08  char  name[]          e.g. 'c_PRO-RUS-StreetTreeBase_RT'
...
```

Name prefixes include `MOD` (model), `PRO` (prop), `DEG` (destructible),
`COV` (cover) and `DES`. The `_RT`, `_CN`, `_sb<n>` suffixes are variants.
These names are the only object names in the geometry data (§17).

### 15.4 Physics materials (types 82 and 83)

**Probable.** `DD008657` (type 82; `GameMaterialListKey` in the root settings,
§6.2) names and describes the properties a surface can have, among them
friction, `VisionPermeable`, `SoundID` and `BulletImpactMarkGroup`. Its 112
dependencies are the 112 type 83 entries, one per material. Each holds pairs of
a property hash and a value. How a hull's surface entry selects one is not
known.

---

## 16. Banks and data tables: types 88, 87, 121, 129 and 131

Module: `yeti/banks.py`. Game data tables name objects by a **bank ID** and an
**element ID**, not by key; the type 87 loaders resolve those to type 13
objects.

### 16.1 Bank list (type 88)

One entry, `BD10946B`. Its 71 dependencies are the 71 type 87 loaders. The
payload is one byte, 71. The order is not the bank ID; read the
ID from each loader.

### 16.2 Loader (type 87)

**Status: confirmed; all 71 parse.**

```
u8  bank ID                         unique per loader
u8  record count
record[count]:
  u16 element ID
  if element ID >> 8 == 0xFE:       a named group, not an object
    char name[]
  u16 link count
  { u8 bank ID, u8 element ID } × link count
```

Each record that is not a named group takes the **next dependency key** in
order: the type 13 object of `(bank ID, element ID)`. The number of such
records always equals `n_deps`. A record's links are other elements the game
loads with it; a named group's links are its members. Element IDs exceed 255
(up to 1,124), but a link stores the element in one byte; how a link reaches
a larger ID is unknown.

Example: `BD109460` is bank 43 (`Weapons`): 152 records, 142 objects and 10
named groups (`Loader_all_InnerParts`, `Loader_all_W-AR`, …).

### 16.3 Bank names (type 121)

The configuration file `1F10C807` holds strings `BanksIndex\<name>\0`, each
followed by a `u32` bank ID. 27 names, fewer IDs (`Camera`,
`CHAR_campaign_NPC` and `CHAR_campaign_PLAYER` all give 42). Examples:
`Weapons` 43, `WeaponsCommon` 69, `Gunsmith` 71, `Vehicles` 41,
`CharacterHeads` 56, `FXsBank` 40. Bank 70 (weapon inner parts) has no name.

### 16.4 Data table (type 129)

**Status: confirmed for the 46 tables that use only column types 0, 1, 2, 4,
5, 7 and 15.**

```
0x00  u32  row size in memory
0x04  u32  table size in memory           = rows × row size
0x08  u32  column count
0x0C  column[count]:
        char name[]                       'UniqueID', 'BankID', …
        u8   type
        u32  offset in the in-memory row
...   row[rows]                           packed in column order, NOT at the offsets above
```

Stored size of each column, by type:

| Type | Stored bytes | Value |
| --- | --- | --- |
| 0 | 4 | `u32` (IDs, counts, bank and element IDs) |
| 1 | 4 | `f32` |
| 2 | 1 | boolean |
| 4 | 12 | `f32 × 3` (offsets, centres of mass) |
| 5 | 4 | `u32` enum value |
| 7 | 0 | curve: not in the row; each row takes the next dependency key (type 16), in column order |
| 15 | 4 | undecoded |
| 6, 9, 14, 16, 100 | ? | undecoded; 13 of the 15 tables that do not parse have a type 100 column |

The row count is `(payload size − first row offset) / stored row size`; it must
divide exactly. Some column names repeat (`Piercing Level`); both are stored.
`read_table` keeps the first value of each name.

**Weapon table `A2100471`** (example): 177 columns (94 enums, 30 floats, 29
`u32`, 16 booleans, 6 curves, one vector, one type 15); rows start at payload
offset 4,871; in-memory row 588 bytes, stored row 644 bytes; 71 rows;
71 × 6 = 426 curve dependencies. Key columns: `UniqueID`, `BankID`,
`ElementID`, `WeaponType`, `InnerPartsBankID` / `ElementID`,
`NutsAndBolts BankID` / `ElementID` / `Offset`, and `Default…` per attachment
slot. The importer finds this table by its column names rather than its key.

Other Gunsmith tables: `29310994` attachment specs (100 rows), `2E02E66D`
attachment booleans per weapon (45), `DC202C9B` weapon configurations (116),
`A72061AE` attachment exclusions (25), `3E20BF1F` paint exclusions (type 6
column; does not parse). AF §3.10 lists their columns.

### 16.5 Structure names (type 131)

`8E000C31` names the engine's record structures, among them
`st_WeaponAttachmentSpec` and `st_AttachmentExclusions`. Undecoded.

### 16.6 From a weapon row to meshes

```
row (BankID, ElementID) ─► loader of that bank ─► record ─► type 13 object ─► type 25 visual
row (InnerPartsBankID, InnerPartsElementID)     ─► same chain (bank 70)
row (NutsAndBolts BankID, …ElementID)           ─► same chain
weapon record links (bank, element) …           ─► same chain, followed transitively
```

This reaches 146 visuals: 71 weapons, 58 in bank 70 and 17 in bank 69. 60 of
the 71 weapon visuals share an 11-bone rig (`gunroot`, `h_RightHand`, …,
`h_WeaponStow`). Skinned parts are modelled in the weapon's space; static
sights and bipods about their own origin. The hooks below are the best lead
for where they mount.

### 16.7 Hooks (type 125)

**Status: layout confirmed on all 354 entries (4,289 hooks); the use for
attachments is untested.** Placed objects with flag `0x4000000` depend on one.
All 71 weapon objects have one. The importer does not read it.

No dependencies. The payload is an array of 194-byte records:

```
0x00  u8         hook ID
0x01  f32        matrix[16]     row-major, translation in row 3 (as in §14.8)
0x41  u8         parent bone    index in the visual's type 35 skin; 0xFF = none (model space)
0x42  char[128]  name           NUL-terminated, then filled with 0xCD
```

Every matrix is a rotation and a translation. The parent index was checked by
the bones that hooks usually sit on: it is the expected bone in 402 of 405
cases.

The meaning of a hook ID depends on the kind of object. On **weapons**:

| ID | Hook |
| --- | --- |
| 1, 2 | Right hand, left hand |
| 3, 4 | Light, laser |
| 5, 35 | Left hand with a grenade launcher, and its `SYM` form |
| 6, 7 | Right hand, left hand (`SYM`) |
| 10, 11, 12 | Clip, reload, eject |
| 13, 14 | Left hand on a `VFG` (vertical foregrip), and its `SYM` form |
| 15, 16 | Left hand on an `AFG` (angled foregrip), and its `SYM` form |
| 25 | Left hand with a bipod |
| 30 | Dual magazine |
| 50 | Centre of the visual |
| 90, 91 | `Hook_ARMiddle`, `Hook_ARFront` |
| 100 + *n* | `Hook Group n Start` |
| 200 + *n* | `Hook Group n End` (*n* = 1–6 and 8–13) |

On **vehicles** the same IDs are seats and places to walk to (`DriverSit0`,
`NPCSit01`, `GoTo01`, `MannedTurret0`), and on other objects they are effect
points (`SmokeHook`, `DeathFX_Hook`). Use the name rather than the ID.

Example: weapon object `6101C5D6` has the hooks `A7205A92`. Its laser hook is
at (0.042, 0.716, −0.036), and group 1 runs from (0, 0.287, 0.011) to
(0, 0.287, 0.058). On weapons, the groups are probably the attachment slots, with the start
and end of the range a part can slide along. Which group belongs to which slot
is not known.

---

## 17. Names in the archive

The disc's index has no file names. The title update archives do have them, with
the full folder path, for the few assets they hold (§5.6). In the disc's
archives, these are the editor strings that exist, and how to read them:

| Source | Where the string is | Example |
| --- | --- | --- |
| Type 86 collision object | `char[]` at payload offset 8 | `c_PRO-GLO-DeskC_CN` |
| Type 19 action set | `char[]` 10 bytes after `CHNKacte` | `Kozak` |
| Type 87 loader | named group records (`element ID >> 8 == 0xFE`); editor prefixes `o`, `v` | `oLoader-for-All-Ghosts` |
| Type 134 rig | `char[]` after `EditorSectionStartHere\0` and up to 16 non-printing bytes | `36300002` `Ghostlead`, `29310267` `vh-BTR90-GRFS` |
| Type 134 and 35 bones | name tables (§11.2, §11.3) | `Hips`, `DoorLiftA1` |
| Type 95 world groups | `WRG1` chunks | `Bta01_Worlds` |
| Types 52, 61, 64, 122 | sound-event, sound-area and script names; they carry the mission code (§14.10) | `MH01_Amb_Rfx_Town01` |
| Type 125 hooks | `char[128]` at `+0x42` of each record (§16.7) | `HookLaser` |
| Type 112 packages | editor file names of the images | `ICO_CorruptedSave.png` |
| Type 1 root settings | names of the global files (§6.2) | `GameMaterialListKey` |
| Type 121 config | `BanksIndex\<name>` | `Weapons` |
| Type 129 columns | column names | `InnerPartsBankID` |
| Type 38 graphs | texture labels, channel names, MaterialColor labels, Comment text | `Diffuse+Alpha_UV1`, `VehicleColor` |

**Naming a visual** (`yeti/links.py`): find the type 13 objects whose
dependencies include it. If one has a type 81 collision, follow
`81 → 80 → 86` and take the first hull's name, dropping `c_` and the variant
suffix (9,689 of 13,324 visuals, none ambiguous). Otherwise use the name of a
type 19 action set, else a type 87 loader group, that lists such an object.
A loader group name describes the group, not each object, so it is a weak
label.

---

## 18. Worked examples

### 18.1 A texture: `0933A0A4`

Descriptor payload (33 bytes): `u32 4`, width 128, height 128, 6 mips,
format 8 (DXT1), byte `0x0A` = 0, flags 0. One dependency: chunk `0933A0A5`.

Chunk `0933A0A5`: version 2, format 8, mode 4 (zlib), chain total 10,920,
first mip 0, 6 mips, then `78 DA`. Inflated, the mips are

| Mip | Size | Bytes (DXT1) |
| --- | --- | --- |
| 0 | 128 × 128 | 32 × 32 blocks × 8 = 8,192 |
| 1 | 64 × 64 | 2,048 |
| 2 | 32 × 32 | 512 |
| 3 | 16 × 16 | 128 |
| 4 | 8 × 8 | 32 |
| 5 | 4 × 4 | 8 |

which adds up to the stored chain total of 10,920.

### 18.2 A character: visual `A503599A`

**Index entry.** Type 25, group entry, value `0x68044BCE`: 13 stored copies
(§5.4).

**Payload** (31 bytes): `P = 1`, `L = 2`, LOD ranges (0, 100) and (10, 25),
material counts `[6, 6]`.

**Dependencies** (15):

```
A503591E (27)  A503599F A50359A0 A50331D7 A5035577 A503592C A503592C (30 × 6)   part 0, LOD 0
14301E88 (27)  A503599F A50359A0 A50331D7 A5035577 A503592C A503592C (30 × 6)   part 1, LOD 1
A503591D (35)                                                                  skin
```

**Part 0** (`A503591E`): flags 7 (skinned), 15,504 vertices, 56,985 indices,
bounding box (−0.667, −0.327, 0.002) to (0.667, 0.222, 1.951). Six batches:

| Batch | Vertices | First index | Triangles | Submeshes | Flags | `x` | Material | Palette |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 0 | 0 + 4,060 | 0 | 5,467 | 0–2 | `0x84` | 1 | 0 (`A503599F`) | 17 bones |
| 1 | 4,060 + 6,080 | 16,401 | 7,019 | 3–6 | `0x84` | 1 | 1 (`A50359A0`) | 40 |
| 2 | 10,140 + 4,045 | 37,458 | 5,061 | 7–8 | `0x84` | 1 | 1 | 40 |
| 3 | 14,185 + 993 | 52,641 | 1,137 | 9 | `0x84` | 1 | 1 | 23 |
| 4 | 15,178 + 266 | 56,052 | 250 | 10 | `0x04` | 2 | 2 (`A50331D7`) | 2 |
| 5 | 15,444 + 60 | 56,802 | 61 | 11 | `0x84` | 1 | 3 (`A5035577`) | 5 |

Batches 0–3 and 5 have draw records, so `x` is 1 and the material is the byte
after the records. Batch 4 has none and uses `x` = 2. The triangle counts add
up to 56,985 / 3 = 18,995.

**Buffer** `A503591F`: 15,504 vertices, 56,985 indices, 12 submeshes, sphere
centre (0, −0.053, 0.977), radius 0.974. Skinned layout: weights at `0x10`,
slots at `0x14`. A vertex in submesh 4 lies in batch 1, so its slot *s* means
skin bone `batch1.palette[s]`.

**Part 1** (`14301E88`, LOD 1): flags 15, 4,923 vertices, 11,607 indices,
seven batches whose material bytes run 0, 1, 1, 1, (`x` = 2), 3, 4.

**Skin** `A503591D`: 88 bones, `Hips`, `Spine`, `Spine1`, `Spine2`, `Neck`, …

### 18.3 A version 6 clip: `5B11B527`

Header: version 6, 54 records, 11 frames, bytes `0x04–0x05` = 9, 5, `u32` at
`0x0C` = 2,039. The trailer's key table has 6 key times.

Record 0 is the clip root (hash 0, kind 1) with four tracks:

| Channel | Format | Size | Reading |
| --- | --- | --- | --- |
| `0x0F` translation x | `0x0C` clip table, `f32` | 24 | 6 keys |
| `0x10` translation y | `0x0C` | 24 | 6 keys |
| `0x11` translation z | `0x0F` constant `f32` | 4 | 1 value |
| `0x0D` rotation | `0x0B` clip table, packed quaternion | 36 | 6 × 6 bytes |

### 18.4 A version 4 clip: `3A200129`

Header: version 4, 101 records, 121 frames, `f32` 30.0 at `0x04`; records
start at `0x13`. Record 0 is `Hips` (`0xDED10611`, kind 2): channels `0x00`,
`0x01`, `0x02` in format 1 (one `u8` key time and one `f32` each), and channel
`0x0B` in format 9 (one 64-bit key).

### 18.5 A version 5 camera: `0B300CAE`

Header: version 5, 1 record, 547 frames. The record is a camera (hash
`3CB0EB33`, kind 9): translation channels `0x00`–`0x02` and field of view
`0x0C` in format 2 (`u16` BE key times), and rotation channel `0x0A` (w
dropped) in format 8, 2,400 bytes = 200 keys of three floats.

### 18.6 A level: `0162924F`

The manifest payload starts `CHNK SERI` with `n_deps` = 13,543, then
`CHNK FIA1`. Its dependencies include a type 95 whose `WRG1` group names the
worlds `Bta01_Worlds`, 19 type 4 worlds and 2,213 type 13 objects. Following
`4 → 7 → 13`, 1,994 objects are listed and 953 have visuals.

The payload of a type 7 list with 404 dependencies is 8 + 4 × 404 = 1,624
bytes. A type 28 array with 1,400 colours is 2 + 4 × 1,400 = 5,602 bytes.

The key is in the range `01629244`–`01629251`, so this is a level of the mission
Silent Talon (§14.10).

### 18.7 A title update entry: `153019AE`

In `tu3.big`: type 80, name `c_COV-MSC-23-030-StreetBarrierBc_RT`, in the
folder `…/PRO-MSC-StreetBarrier/Modelisation/Collision object`. The disc has an
entry with the same key. The two hulls have the same points and triangles; only
the surface numbers of the triangles differ.

---

## 19. Open questions

Fields and types that are located but not decoded, and what depends on them:

| Item | Effect on import |
| --- | --- |
| Type 38 MainOutput slots 1, 12, 14, 16, 22; ColorSelectorSmooth edges; CustomCode HLSL | Not wired; CustomCode passes `Input1` through |
| Type 30 sampler bytes `a`, `b`; block before the stage records | Texture wrap modes not set |
| Type 30 payload beyond byte 1; blend mode (additive vs alpha) | Additive materials import as alpha-masked |
| Type 30 byte 0x0A (2 on `782268CA` and 62 other files, mostly FX: burn, DuDv, puddle masks; 0 in 3,360) | Unknown; not a clean "masked" flag |
| Type 28 brightness multiplier | Baked colours need scaling by eye |
| Type 32 tail after `0x0C`; byte `0x0A` = 1 (`F1227A75` holds 4 × 256 × 256 pixels) | None so far; array or cube textures may be misread |
| Type 25 `(a, b)` LOD floats; first four bytes | LOD switch distances unknown |
| Type 27 `id`, `a`, `b`, flag bits 0x2 and 0x8, draw records, the extra 28 bytes when `a` = 18 | None |
| Type 115 submesh block contents, 18 buffers with extra data | Handled by the fallback scan |
| Type 35 / 134 unknown 4-float groups; type 134 middle tables | None |
| Type 50 header bytes `0x04–0x0F`; trailer's first word; the end of 46 version 6 trailers | None |
| Type 51 versions 5 and 6; longer v1/v4 records | No timeline markers |
| Type 48 bank payload | Default clip and blend settings unknown |
| How a type 80 surface entry selects a type 83 material; types 84, 78, 79 | No physics materials |
| Type 4, 6, 135, 61 world chunks | No world lighting or fog |
| Type 87 links to element IDs above 255 | Some loader links unresolved |
| Type 129 column types 6, 9, 14, 16, 100 | 15 tables do not parse |
| Which type 125 hook group is which attachment slot; `Default…` enum → element mapping | Gunsmith parts need placing by hand |
| Types 20, 41, 116, 128, 140, 145 | Terrain, visibility and navigation data not read |
| Types 9, 14, 17, 60, 63, 127, 141 | None known |
| Title update index: entry words `0x16`, `0x1C`, `0x5C` | None |
| DLC archives (`dlc1.big` … `dlc3.big`): format not checked | DLC cannot be imported |
