"""3D viewport sidebar browser (N panel → GRFS).

The list (category, rows, selection) lives on the window manager, which Blender
does not save: up to 20,000 rows would otherwise go into every .blend file and
undo step.  The import options live on the scene and are saved with it.
"""
from __future__ import annotations

import bpy
from bpy.props import BoolProperty, CollectionProperty, EnumProperty, IntProperty, StringProperty

from .yeti.catalogue import CATEGORIES

# full catalogue rows, kept outside bpy data so switching category is cheap
_rows: list = []
# sorted bone hashes per clip bone set (catalogue "bone_sets")
_bone_sets: list = []
# (armature name, bone count) -> set indices whose bones the armature has
_fit_cache: dict = {}

FIT_SHARE = 0.5  # a clip fits when the armature has at least half its bones
# enum items must stay referenced from Python while Blender uses them
_enum_items: list = [(c, n, d) for c, n, d in CATEGORIES]


def _category_items(_self, _context):
    return _enum_items


def _refill(self, _context):
    self.index = 0
    _fill_list(self)


def selected_key(context) -> str:
    """Hex key of the selected row, or ''."""
    ls = context.window_manager.grfs_list
    return ls.items[ls.index].key if 0 <= ls.index < len(ls.items) else ""


def armature_hashes(arm) -> set:
    from .yeti.anim import bone_hash
    out = set()
    for b in arm.data.bones:
        h = b.get("grfs_hash")
        out.add(int(h, 16) if h else bone_hash(b.name))
    return out


def fitting_sets(arm) -> set:
    """Indices of the catalogue bone sets that ``arm`` can play."""
    sig = (arm.name, len(arm.data.bones), len(_bone_sets))
    hit = _fit_cache.get(sig)
    if hit is None:
        have = armature_hashes(arm)
        hit = {i for i, bones in enumerate(_bone_sets)
               if bones and sum(1 for h in bones if h in have) >= FIT_SHARE * len(bones)}
        _fit_cache.clear()
        _fit_cache[sig] = hit
    return hit


def fill_browser(catalogue):
    rows = catalogue["rows"]
    _rows[:] = rows
    _bone_sets[:] = catalogue.get("bone_sets", [])
    _fit_cache.clear()
    counts = {}
    for r in rows:
        counts[r[0]] = counts.get(r[0], 0) + 1
    _enum_items[:] = [(c, "%s (%d)" % (n, counts.get(c, 0)), d) for c, n, d in CATEGORIES]
    _fill_list(bpy.context.window_manager.grfs_list)


def _fill_list(s):
    cat = s.category
    s.items.clear()
    for row in _rows:
        if row[0] == cat:
            it = s.items.add()
            it.key = "%08X" % row[1]
            it.label = row[2]
            it.bone_set = row[4] if len(row) > 4 else -1
    s.index = min(s.index, max(0, len(s.items) - 1))


def drop_saved_lists():
    """Remove the list that versions up to 0.4.0 saved in the file's scenes."""
    for sc in bpy.data.scenes:
        if sc.library is not None:
            continue
        props = sc.bl_system_properties_get()
        old = props.get("grfs_browser") if props else None
        for name in ("items", "index", "category"):
            if old is not None and name in old:
                del old[name]


def restore_last_scan(*_args):
    """Refill the browser from the last scan's cached catalogue (at start-up
    and after a file is loaded), so a scan lasts until the next one."""
    from .operators import cache_dir
    from .yeti import catalogue
    if not _rows:
        try:
            cat = catalogue.load_last(cache_dir())
        except Exception as exc:
            print("GRFS: last scan not restored: %s" % exc)
            cat = None
        if cat is None:
            return None
        fill_browser(cat)
    elif len(bpy.context.window_manager.grfs_list.items) == 0:
        _fill_list(bpy.context.window_manager.grfs_list)
    return None  # one-shot timer


class GRFSBrowserItem(bpy.types.PropertyGroup):
    key: StringProperty()
    label: StringProperty()
    bone_set: IntProperty(default=-1)


class GRFSWorldItem(bpy.types.PropertyGroup):
    key: StringProperty()
    objects: IntProperty()
    use: BoolProperty(name="Import", default=True)


class GRFS_UL_worlds(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        row = layout.row()
        row.prop(item, "use", text="")
        row.label(text="%s  (%d objects)" % (item.name, item.objects), translate=False)


class GRFSBrowserList(bpy.types.PropertyGroup):
    """What the browser shows (on the window manager, not saved)."""
    category: EnumProperty(name="Category", items=_category_items, update=_refill)
    items: CollectionProperty(type=GRFSBrowserItem)
    index: IntProperty()


class GRFSBrowserSettings(bpy.types.PropertyGroup):
    """Import options (on the scene, saved with the file)."""
    load_textures: BoolProperty(name="Textures", default=True)
    with_armature: BoolProperty(name="Armature", default=True)
    lods: BoolProperty(name="Lower LODs", default=False,
                       description="Also import the lower levels of detail (hidden, named …_lod<n>)")
    animations: BoolProperty(name="Animations", default=True,
                             description="Characters: import the clips the game gives this character")
    clip_limit: IntProperty(name="Clips", default=20, min=0,
                            description="Characters: import at most this many of their clips (0 = all)")
    rest_pose: BoolProperty(name="Rest pose", default=False,
                            description="Characters: import the clips but make none active, so the model "
                                        "stays in its rest pose at the origin")
    own_clips: BoolProperty(name="Only this character's clips", default=False,
                            description="Animations: list only the clips the game gives the active character "
                                        "(stored on its armature when it was imported)")
    baked_colours: BoolProperty(name="Baked vertex colours", default=False,
                                description="Levels: per-instance lighting as a 'Baked' attribute (copies meshes)")
    collision: BoolProperty(name="Collision hulls", default=False)
    root_motion: BoolProperty(name="Root motion empty", default=False,
                              description="Clips: add the ground trajectory (kind 1 record) as an animated empty")
    in_place: BoolProperty(name="In place", default=False,
                           description="Clips: take the root motion off the Hips")
    fit_armature: BoolProperty(name="Only clips for the active armature", default=False,
                               description="Animations: list only clips whose bones the active armature has")
    worlds: CollectionProperty(type=GRFSWorldItem)
    worlds_index: IntProperty()
    worlds_level: StringProperty(description="Level whose worlds are listed")


class GRFS_UL_assets(bpy.types.UIList):
    def draw_item(self, context, layout, data, item, icon, active_data, active_propname, index):
        layout.label(text=item.label, translate=False)

    def filter_items(self, context, data, propname):
        items = getattr(data, propname)
        flt = self.filter_name.lower()
        fits = own = None
        s = context.scene.grfs_browser
        arm = context.active_object
        if data.category == "ANIM" and arm is not None and arm.type == "ARMATURE":
            if s.fit_armature:
                fits = fitting_sets(arm)
            if s.own_clips:
                own = set(arm.get("grfs_clips", ()))
        flags = [self.bitflag_filter_item
                 if (not flt or flt in it.label.lower()) and (fits is None or it.bone_set in fits)
                 and (own is None or it.key in own) else 0
                 for it in items]
        if self.use_filter_invert:
            flags = [self.bitflag_filter_item & ~f for f in flags]
        return flags, []


class GRFS_PT_browser(bpy.types.Panel):
    bl_label = "Ghost Recon FS"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "GRFS"

    def draw(self, context):
        s = context.scene.grfs_browser
        ls = context.window_manager.grfs_list
        col = self.layout.column()
        row = col.row(align=True)
        row.operator("grfs.scan", icon="FILE_REFRESH")
        row.operator("grfs.import_key", text="", icon="VIEWZOOM")
        if not _rows:
            col.label(text="Set the game folder in Preferences, then Scan.")
            return
        col.prop(ls, "category", text="")
        col.template_list("GRFS_UL_assets", "", ls, "items", ls, "index", rows=12)
        box = col.box()
        box.prop(s, "load_textures")
        if ls.category in ("CHARACTER", "SKINNED", "STATIC", "WEAPON"):
            box.prop(s, "lods")
        if ls.category in ("CHARACTER", "SKINNED", "WEAPON"):
            box.prop(s, "with_armature")
            row = box.row()
            row.active = s.with_armature
            row.prop(s, "animations")
            sub = row.row()
            sub.active = s.animations
            sub.prop(s, "clip_limit")
            sub = box.row()
            sub.active = s.with_armature and s.animations
            sub.prop(s, "rest_pose")
        if ls.category == "LEVEL":
            box.prop(s, "baked_colours")
            box.prop(s, "collision")
            sel = selected_key(context)
            row = box.row(align=True)
            row.operator("grfs.list_worlds", icon="OUTLINER_COLLECTION")
            if s.worlds_level == sel and len(s.worlds):
                row.operator("grfs.toggle_worlds", text="", icon="CHECKBOX_HLT")
                box.template_list("GRFS_UL_worlds", "", s, "worlds", s, "worlds_index", rows=6)
            else:
                box.label(text="All worlds are imported unless listed and unticked.")
        if ls.category == "ANIM":
            row = box.row()
            row.prop(s, "in_place")
            row.prop(s, "root_motion")
            box.prop(s, "fit_armature")
            box.prop(s, "own_clips")
            arm = context.active_object
            if (s.fit_armature or s.own_clips) and (arm is None or arm.type != "ARMATURE"):
                box.label(text="Select an armature to filter by.", icon="ERROR")
            elif s.own_clips and not arm.get("grfs_clips"):
                box.label(text="This armature has no clip list (import its character).", icon="ERROR")
            box.label(text="Applies to the active armature (or a reference rig).", icon="INFO")
            box.label(text="Cinematic cameras and objects come in as their own objects.")
        col.operator("grfs.import_selected", icon="IMPORT")


CLASSES = (GRFSBrowserItem, GRFSWorldItem, GRFS_UL_worlds, GRFSBrowserList, GRFSBrowserSettings, GRFS_UL_assets,
           GRFS_PT_browser)
