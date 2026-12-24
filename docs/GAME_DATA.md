# Game data: what to point the importer at

This page says which files the importer needs, where the GRFS Recompiled
launcher puts them, what the title updates and DLC change, and which level key
is which mission or map. It was checked against launcher release **4.1.6**
(build 2026121601).

For byte layouts see [YETI_FORMATS.md](YETI_FORMATS.md).

## Which game is supported

| | |
| --- | --- |
| Game | *Tom Clancy's Ghost Recon Future Soldier*, Xbox 360 |
| Title ID / media ID | `55530833` / `2DF41A75` |
| Build string in the archive | `PDC-BLD-037-GR-GRFS1` |
| Archives | `Yeti.big`, `Yeti.big1`, `Yeti.big2`, `Yeti.big3`; 387,730 index entries |

The launcher accepts this disc only. The importer does not check the build, but
every key and count in these docs is for this one.

## What to choose

In the add-on's preferences, set **Game data** to one of these:

- **The launcher's `Game` folder**:
  `~/Library/Application Support/GRFS Recompiled/Game`. The add-on fills this
  in if the folder exists. If you used **Open Existing Installation…** in the
  launcher, choose the `Game` folder of that installation instead.
- **Any folder that holds `Yeti.big` to `Yeti.big3`.**
- **The disc image** (`.iso`). It does not need to be extracted.

Only the `Yeti.big*` files are read. The title update does not replace them,
so a folder with or without it gives the same import.

## What the launcher installs

Everything is under `~/Library/Application Support/GRFS Recompiled/`:

| Path | Contents | Used by the importer |
| --- | --- | --- |
| `Game/` | The extracted disc. Title Update 3 adds `Default.xexp`, `AICLASS_X360_F.xexp` and `UplayBrowser.xexp` (game code). | `Yeti.big*` only |
| `UserData/` | Saves, settings and installed DLC | No |
| `CacheTU3/`, `Logs/`, `Diagnostics/`, `Updates/`, `Backups/` | Caches, logs and launcher files | No |
| `installation.json` | The launcher's record of the installation | No |

### Folders left by older launchers

| Launcher | Folders |
| --- | --- |
| Up to 3.1.1 | `Game` |
| 3.1.2 preview | A separate `GRFS Recompiled TU3 Preview` folder with its own `Game` |
| 3.1.3 to 4.1.4 | `Game`, and a copy with Title Update 3 in `Game-TU3` |
| 4.1.5 and later | `Game` only. The launcher merges `Game-TU3` into it and removes the copy. |

If **Game data** points at `Game-TU3`, change it to `Game` after updating the
launcher. The `Yeti.big*` files in the two folders are the same.

## Title updates

The game loads Title Update 3 from inside the app, not from `Game/`:

```
GRFS Recompiled.app/Contents/Resources/TU3/
  tu2.ini, tu3.ini                  names the archive and language folder of each update
  TU2/tu2.big                       26,624 bytes
  TU3/tu3.big                       718,848 bytes
  TU3/Language/Oasis_*.inf          updated text, 10 languages
  Media/opt                         178,889 bytes, not identified
```

`tu2.big` and `tu3.big` hold replacement and new assets. They use an
uncompressed form of the archive format that keeps **asset names and editor
folder paths** ([YETI_FORMATS.md §5.6](YETI_FORMATS.md#56-patch-archives-tu2big-and-tu3big)).

**The importer does not read them.** You get the assets as they were on the
disc. The difference is small:

| Update | Entries | What changes |
| --- | --- | --- |
| Title Update 2 (June 2012) | 26 | 23 placed objects, mostly on multiplayer maps; one multiplayer zone; one effect (`0F20454A`, with `0F20455A` pointing at it). Three objects move, none by more than 24 cm: `222AD0AA` (`CON_Objective_Group3`), `0820B14D` and `0820B14E` (train-yard walls). The other 20 change only undecoded properties and loading hints. |
| Title Update 3 (July 2012) | 6 | Collision of a Moscow street barrier (`153019AE`: same shape, new surface types); collision for an indoor shop prop (`2B20C451`, new); two menu packages (`1A200231` `Main`, `1A2003C3` `Campaign`) |

No update changes a mesh, texture, material, rig or clip.

## DLC

The launcher installs DLC packages under
`UserData/0000000000000000/55530833/00000002/<content ID>/`. Each has a
`dlc.ini` and one archive:

| DLC | Archive | Size in bytes | Content ID |
| --- | --- | --- | --- |
| Arctic Strike | `DLC1/dlc1.big` | 432,494,592 | `B546785D4392E5589EF5BE0F39DE7D9C62516F0D55` |
| Raven Strike | `DLC2/dlc2.big` | 596,676,608 | `CDD04B2890E387122E622DF13F88718CFDCB4F9755` |
| Khyber Strike | `DLC3/dlc3.big` | 798,298,112 | `308382732020E811FC3B6B74E4D0CA2AC52D865955` |

**The importer does not read DLC.** The archives probably have the same named,
uncompressed format as the title updates: their sizes are also multiples of
2,048 bytes, and `tu3.big` contains assets filed under
`/Data/- 80 - DLC1/`. Nobody has checked this against a DLC file yet. If it
holds, DLC maps and weapons can be imported with their real names.

## Which level is which

The **Levels** list shows keys, because the disc archive stores no level
names. This table identifies them. Each row covers every level key in the
range; several levels make up one mission.

### Campaign

| Level keys | Code | Mission | Place |
| --- | --- | --- | --- |
| `01629202`–`01629203` | `CSTA` | Opening (probably *Able Yeoman*) | Bolivia |
| `01629204`–`01629211` | `CBOL` | Nimble Guardian | Bolivia |
| `01629212`–`01629223` | `CZAM` | Subtle Arrow | Zambia |
| `01629224`–`01629235` | `CNIG` | Noble Tempest | Nigeria |
| `01629236`–`01629243` | `CPES` | Tiger Dust | Peshawar |
| `01629244`–`01629251` | `CARS`, `CARC` | Silent Talon | Barents Sea |
| `01629252`–`01629265` | `CARP` | Firefly Rain | Russia: Airfield |
| `01629266`–`01629278` | `CDAG` | Ember Hunt | Dagestan |
| `01629279`–`0162928A` | `CNSE` | Deep Fire | Norwegian Sea |
| `0162928B`–`016292A5` | `CRUS`, `CBAK` | Valiant Hammer | Russia: Caucasus |
| `016292A6`–`016292B4` | `CSIB` | Gallant Thief | Russia: Siberia |
| `016292B5`–`016292CF` | `CMSC` | Invisible Bear | Russia: Moscow |
| `016292D0`–`016292DE` | `CEND` | Shattered Mountain | Russia: Dacha |

### Multiplayer

Each map has four levels.

| Level keys | Code | Map |
| --- | --- | --- |
| `016292DF`–`016292E2` | `MA01` | Pipeline |
| `016292E3`–`016292E6` | `MA02` | Market |
| `016292E7`–`016292EA` | `MA03` | Overpass |
| `016292EB`–`016292EE` | `MA04` | Harbor |
| `016292EF`–`016292F2` | `MA05` | Cargo |
| `016292F3`–`016292F6` | `MA06` | Rig |
| `016292F7`–`016292FA` | `MA07` | Sand Storm |
| `016292FB`–`016292FE` | `MA08` | Underground |
| `016292FF`–`01629302` | (`MA09`) | Mill |
| `01629303`–`01629306` | `MA10` | Alpha |

### Guerrilla and other levels

| Level keys | Code | Notes |
| --- | --- | --- |
| `01629307`–`0162930D` | `MH01`, `MH02`, `MH05`–`MH09` | One level each. Sound names suggest a town (`MH01`), a forest (`MH05`), an office at night (`MH07`) and a drilling ship (`MH09`). |
| `016291F0`–`01629201` | none | Front end and test levels: 13 of the 17 load the menu shell, and the other four have two objects or fewer. |

### How sure this is

- **Codes: read from the data.** They come from the names of the sounds,
  areas and scripts that each level loads. `MA09` is the exception: its levels
  contain no code, and the number is from its place in the sequence.
- **Mission names: matched by order.** The game's text lists the 12 missions
  with their places in the same order as the 12 codes after `CSTA`, and most
  codes abbreviate the place (`CBOL`, `CZAM`, `CNIG`, `CPES`, `CDAG`, `CSIB`,
  `CMSC`).
- **Map names: matched by order.** The text lists the ten map names together.
  For five of them, folder names in the title updates agree:
  `MA02-Marketplace`, `MA04-Docks`, `MA05-CargoShip`, `MA06-OilRig` and
  `MA07-SandStorm`.

Some levels also load a few sounds that belong to a neighbouring mission, so a
single foreign code in a level is not a sign of a mistake. The evidence is in
ASSET_FORMATS.md §3.7.
