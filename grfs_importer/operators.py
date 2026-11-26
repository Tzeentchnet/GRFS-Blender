"""Operators: scan the archive into the browser, import by key or from the browser."""
from __future__ import annotations

import bpy
from bpy.props import BoolProperty, IntProperty, StringProperty

from . import archive
from .preferences import game_path


def _big(op, context):
    try:
        return archive.get(game_path(context))
    except Exception as exc:
        op.report({"ERROR"}, "Cannot open game data at %s: %s" % (game_path(context), exc))
        return None


def cache_dir():
    try:
        return bpy.utils.extension_path_user(__package__, path="cache", create=True)
    except (ValueError, RuntimeError):  # loaded as a plain module (tests, legacy add-on)
        import os
        import tempfile
        return os.path.join(tempfile.gettempdir(), "grfs_importer_cache")


def _progress(context):
    wm = context.window_manager
    wm.progress_begin(0, 1000)
    return lambda f: wm.progress_update(int(f * 1000)), wm.progress_end


def _parse_key(text: str) -> int:
    t = text.strip().lower().removeprefix("0x")
    return int(t, 16)


_geo_to_visual: dict = {}


def _visual_for(big, key: int, typ: int):
    """Reverse lookup type 27/115 -> type 25 (built once per session, ~2 s)."""
    if not _geo_to_visual:
        for e in big.by_type.get(25, []):
            try:
                deps, _p = big.read_split(e)
            except Exception:
                continue
            if not deps:
                continue
            _geo_to_visual.setdefault(deps[0], e.key)
            try:
                gdeps, _gp = big.read_split(deps[0])
                if gdeps:
                    _geo_to_visual.setdefault(gdeps[0], e.key)
            except Exception:
                pass
    return _geo_to_visual.get(key)


class _ImportOptions:
    load_textures: BoolProperty(name="Textures", description="Decode and attach textures", default=True)
    with_armature: BoolProperty(name="Armature", description="Build an armature for skinned meshes", default=True)
    lods: BoolProperty(
        name="Lower LODs",
        description="Also import the lower levels of detail (hidden, named …_lod<n>). "
                    "Off: only the most detailed level",
        default=False,
    )
    animations: BoolProperty(
        name="Animations",
        description="Characters: import the clips the game gives this character (its type 111 animation "
                    "sets and type 19 action sets) as actions on the armature",
        default=True,
    )
    clip_limit: IntProperty(
        name="Clips",
        description="Characters: import at most this many of their clips as actions (0 = all; some "
                    "characters have over 2,000). The rest are listed under Animations ▸ "
                    "Only this character's clips",
        default=20, min=0,
    )
    rest_pose: BoolProperty(
        name="Rest pose",
        description="Characters: import the clips as actions but make none active, so the model stays in "
                    "its rest pose at the origin. Off: the first clip plays, and some clips (vehicles, "
                    "props) carry the place they had in their scene",
        default=False,
    )
    baked_colours: BoolProperty(
        name="Baked vertex colours",
        description="Levels: add each object's type 28 per-instance lighting as a 'Baked' colour attribute "
                    "(copies the mesh per object)",
        default=False,
    )
    collision: BoolProperty(name="Collision", description="Levels: add type 80 collision hulls as children",
                            default=False)
    root_motion: BoolProperty(
        name="Root motion empty",
        description="Clips: add the kind 1 root record (the ground trajectory) as an animated empty. "
                    "The Hips already carry the motion, so this is for reference",
        default=False,
    )
    in_place: BoolProperty(
        name="In place",
        description="Clips: take the root motion (kind 1 record) off the Hips, so the character stays "
                    "where the clip starts and keeps its first facing",
        default=False,
    )


def import_key(op, context, big, key: int, opts) -> set:
    from .importers import animation as AB
    from .importers import levels as LB
    from .importers import materials as MAT
    from .importers import meshes as MB
    from .yeti import anim as A

    coll = context.collection
    typ = big.type_of(key)
    if typ is None:
        op.report({"ERROR"}, "Key %08X is not in the archive index" % key)
        return {"CANCELLED"}
    if typ in (27, 115):  # geometry header / buffers: import the visual that uses them
        vis = _visual_for(big, key, typ)
        if vis is None:
            op.report({"ERROR"}, "No type 25 visual uses %08X (type %d)" % (key, typ))
            return {"CANCELLED"}
        op.report({"INFO"}, "%08X is type %d; importing its visual %08X" % (key, typ, vis))
        key, typ = vis, 25
    if typ == 25:
        obj, arm = MB.import_visual(context, big, key, coll, opts.load_textures, opts.with_armature, cache={},
                                    lods=opts.lods)
        top = arm or obj
        for o in context.selected_objects:
            o.select_set(False)
        top.select_set(True)
        context.view_layer.objects.active = top
        msg = "Imported visual %08X" % key
        if arm is not None and opts.animations:
            from .yeti import links as LK
            clips = LK.character_clips(big, key)
            if clips:
                update, end = _progress(context)
                try:
                    done, failed = AB.import_character_clips(context, big, arm, clips, opts.clip_limit, update,
                                                               rest_pose=opts.rest_pose)
                finally:
                    end()
                msg += " with %d of its %d clips" % (done, len(clips))
                if failed:
                    msg += " (%d failed, see console)" % failed
            else:
                msg += " (the game links no clips to it; pick one under Animations)"
        op.report({"INFO"}, msg)
    elif typ == 32:
        img = MAT.image_from_texture(big, key)
        for area in context.screen.areas if context.screen else ():
            if area.type == "IMAGE_EDITOR":
                area.spaces.active.image = img
        op.report({"INFO"}, "Imported texture %s (see the Image Editor)" % img.name)
    elif typ == 30:
        mat = MAT.material(big, key, opts.load_textures)
        op.report({"INFO"}, "Created material %s" % mat.name)
    elif typ == 134:
        rig = A.load_skeleton(big, key)
        arm = MB.build_armature_from_rig(context, rig, "rig_%08X" % key, coll)
        context.view_layer.objects.active = arm
        op.report({"INFO"}, "Imported rig %08X (%d bones)" % (key, len(rig)))
    elif typ == 50:
        arm = context.active_object
        if arm is None or arm.type != "ARMATURE":
            arm = next((o for o in context.selected_objects if o.type == "ARMATURE"), None)
        if arm is None:
            rig = A.load_skeleton(big, 0x36300002)
            arm = MB.build_armature_from_rig(context, rig, "rig_36300002", coll)
            context.view_layer.objects.active = arm
        clip = A.load_clip(big, key)
        action, matched, skipped = AB.apply_clip(context, arm, clip, in_place=opts.in_place)
        extra = AB.import_clip_objects(context, clip, coll, opts.root_motion)
        msg = "Clip %08X → %s: %d bones animated, %d records skipped" % (key, arm.name, matched, skipped)
        if extra:
            msg += ", %d cameras/objects" % len(extra)
        if opts.in_place and A.root_record(clip) is None:
            msg += " (no root motion to remove)"
        if not clip.complete:
            msg += " (clip only partly decoded)"
        op.report({"INFO"}, msg)
    elif typ == 54:
        update, end = _progress(context)
        worlds = None
        b = context.scene.grfs_browser
        if b.worlds_level == "%08X" % key and len(b.worlds):
            worlds = {int(w.key, 16) for w in b.worlds if w.use}
            if not worlds:
                op.report({"ERROR"}, "No worlds ticked")
                end()
                return {"CANCELLED"}
        try:
            placed, failed = LB.import_level(context, big, key, coll, opts.load_textures, opts.baked_colours,
                                             opts.collision, worlds=worlds, progress=update)
        finally:
            end()
        op.report({"WARNING" if failed else "INFO"},
                  "Level %08X: %d objects placed, %d failed (see console)" % (key, placed, failed))
    else:
        op.report({"ERROR"}, "Key %08X is type %d, which the importer does not handle" % (key, typ))
        return {"CANCELLED"}
    return {"FINISHED"}


class GRFS_OT_import_key(bpy.types.Operator, _ImportOptions):
    """Import any supported asset by its archive key (visual, texture, material, rig, clip or level)"""
    bl_idname = "grfs.import_key"
    bl_label = "Import GRFS Asset by Key"
    bl_options = {"REGISTER", "UNDO"}

    key: StringProperty(name="Key", description="Hex archive key, e.g. A503C11F")

    def invoke(self, context, event):
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context):
        big = _big(self, context)
        if big is None:
            return {"CANCELLED"}
        try:
            key = _parse_key(self.key)
        except ValueError:
            self.report({"ERROR"}, "Not a hex key: %r" % self.key)
            return {"CANCELLED"}
        return import_key(self, context, big, key, self)


class GRFS_OT_scan(bpy.types.Operator):
    """Read the archive index and list importable assets in the browser"""
    bl_idname = "grfs.scan"
    bl_label = "Scan Game Data"

    rebuild: BoolProperty(name="Rebuild", description="Ignore the cached catalogue", default=False)

    def execute(self, context):
        from .yeti import catalogue
        big = _big(self, context)
        if big is None:
            return {"CANCELLED"}
        update, end = _progress(context)
        try:
            cat = catalogue.load_or_build(big, cache_dir(), update, self.rebuild)
        finally:
            end()
        from .ui import fill_browser
        fill_browser(context.scene, cat)
        self.report({"INFO"}, "%d assets listed (%s)" % (len(cat["rows"]), big.build))
        return {"FINISHED"}


class GRFS_OT_import_selected(bpy.types.Operator, _ImportOptions):
    """Import the asset selected in the browser"""
    bl_idname = "grfs.import_selected"
    bl_label = "Import"
    bl_options = {"REGISTER", "UNDO"}

    def invoke(self, context, event):
        s = context.scene.grfs_browser
        for p in ("load_textures", "with_armature", "lods", "animations", "clip_limit", "rest_pose", "baked_colours",
                  "collision", "root_motion", "in_place"):
            setattr(self, p, getattr(s, p))
        return self.execute(context)

    def execute(self, context):
        s = context.scene.grfs_browser
        items = s.items
        if not (0 <= s.index < len(items)):
            self.report({"ERROR"}, "Nothing selected")
            return {"CANCELLED"}
        big = _big(self, context)
        if big is None:
            return {"CANCELLED"}
        return import_key(self, context, big, int(items[s.index].key, 16), self)


class GRFS_OT_list_worlds(bpy.types.Operator):
    """List the selected level's worlds so that only some of them are imported"""
    bl_idname = "grfs.list_worlds"
    bl_label = "List Worlds"

    def execute(self, context):
        from .yeti import level as L
        s = context.scene.grfs_browser
        if not (0 <= s.index < len(s.items)):
            return {"CANCELLED"}
        big = _big(self, context)
        if big is None:
            return {"CANCELLED"}
        key = int(s.items[s.index].key, 16)
        if big.type_of(key) != 54:
            self.report({"ERROR"}, "Select a level first")
            return {"CANCELLED"}
        lv = L.load_level(big, key)
        s.worlds.clear()
        for w in lv.worlds:
            it = s.worlds.add()
            it.key = "%08X" % w.key
            it.name = w.name
            it.objects = len(w.object_keys)
            it.use = True
        s.worlds_level = "%08X" % key
        self.report({"INFO"}, "%d worlds" % len(lv.worlds))
        return {"FINISHED"}


class GRFS_OT_toggle_worlds(bpy.types.Operator):
    """Tick or untick every listed world"""
    bl_idname = "grfs.toggle_worlds"
    bl_label = "All / None"

    def execute(self, context):
        ws = context.scene.grfs_browser.worlds
        state = not all(w.use for w in ws)
        for w in ws:
            w.use = state
        return {"FINISHED"}


CLASSES = (GRFS_OT_import_key, GRFS_OT_scan, GRFS_OT_import_selected, GRFS_OT_list_worlds, GRFS_OT_toggle_worlds)
