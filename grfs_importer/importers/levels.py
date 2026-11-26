"""Blender scene for a type 54 level (ASSET_FORMATS.md §3.7)."""
from __future__ import annotations

import bpy
import numpy as np
from mathutils import Matrix

from ..yeti import level as L
from ..yeti import mesh as M
from . import meshes as MB


def _hull_mesh(hull: L.Hull):
    me = bpy.data.meshes.new(hull.name or "hull_%08X" % hull.key)
    me["grfs_key"] = "%08X" % hull.key
    me.vertices.add(len(hull.points))
    me.vertices.foreach_set("co", hull.points.ravel())
    nt = len(hull.triangles)
    if nt:
        me.loops.add(3 * nt)
        me.loops.foreach_set("vertex_index", hull.triangles.astype(np.int32).ravel())
        me.polygons.add(nt)
        me.polygons.foreach_set("loop_start", np.arange(0, 3 * nt, 3, dtype=np.int32))
        a = me.attributes.new("surface", "INT", "FACE")
        a.data.foreach_set("value", hull.surface.astype(np.int32))
    me.validate(clean_customdata=False)
    me.update(calc_edges=True)
    return me


def import_level(context, big, key: int, parent_collection, load_textures=True,
                 baked_colours=False, collision=False, worlds=None, progress=None):
    """Import a level: a collection per type 4 world, a linked duplicate per placed
    visual.  Returns (n objects placed, n failures)."""
    lv = L.load_level(big, key)
    root = bpy.data.collections.new("level_%s" % lv.name)
    root["grfs_key"] = "%08X" % key
    parent_collection.children.link(root)
    cache: dict = {}
    mesh_cache: dict = {}
    hull_cache: dict = {}
    placed = failed = 0
    seen = set()
    world_list = lv.worlds if worlds is None else [w for w in lv.worlds if w.key in worlds]
    total = sum(len(w.object_keys) for w in world_list) or 1
    done = 0
    for w in world_list:
        coll = bpy.data.collections.new(w.name)
        coll["grfs_key"] = "%08X" % w.key
        root.children.link(coll)
        for ok in w.object_keys:
            done += 1
            if progress and done % 50 == 0:
                progress(done / total)
            if ok in seen:
                continue
            seen.add(ok)
            obj = L.parse_object(big, ok)
            if obj is None or obj.visual is None:
                continue
            try:
                part_meshes = mesh_cache.get(obj.visual)
                if part_meshes is None:
                    part_meshes = []
                    for md in M.load_parts(big, obj.visual, lods=False):
                        nm = MB.part_name("vis_%08X" % obj.visual, md.visual, md.part)
                        part_meshes.append(MB.build_mesh(big, md, nm, load_textures, cache))
                    mesh_cache[obj.visual] = part_meshes
                me = part_meshes[0]
                if baked_colours and obj.colours is not None:
                    cols = L.load_colours(big, obj.colours)
                    if len(cols) == len(me.vertices):
                        me = me.copy()
                        a = me.color_attributes.new("Baked", "FLOAT_COLOR", "POINT")
                        a.data.foreach_set("color", (cols.astype(np.float32) / 255.0).ravel())
                bo = bpy.data.objects.new("obj_%08X" % ok, me)
                bo["grfs_key"] = "%08X" % ok
                bo["grfs_visual"] = "%08X" % obj.visual
                bo["grfs_flags"] = "%08X" % obj.flags
                rows = obj.matrix_rows()
                bo.matrix_world = Matrix(rows).transposed()
                coll.objects.link(bo)
                for i, pm in enumerate(part_meshes[1:], 1):
                    po = bpy.data.objects.new("obj_%08X_part%d" % (ok, i), pm)
                    po.parent = bo
                    coll.objects.link(po)
                placed += 1
                if collision and obj.collision is not None:
                    hulls = hull_cache.get(obj.collision)
                    if hulls is None:
                        hulls = [_hull_mesh(h) for h in L.load_hulls(big, obj.collision)]
                        hull_cache[obj.collision] = hulls
                    for hm in hulls:
                        ho = bpy.data.objects.new(hm.name, hm)
                        ho.parent = bo
                        ho.display_type = "WIRE"
                        ho.hide_render = True
                        coll.objects.link(ho)
            except Exception as exc:
                failed += 1
                print("GRFS: object %08X (visual %08X) failed: %s" % (ok, obj.visual, exc))
    return placed, failed
