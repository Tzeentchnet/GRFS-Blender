"""Blender meshes and armatures from type 25 visuals (and their 27/115/35 data)."""
from __future__ import annotations

import bpy
import numpy as np
from mathutils import Matrix

from ..yeti import mesh as M
from . import materials as MAT

KEY_PROP = "grfs_key"


def build_mesh(big, md: M.MeshData, name: str, load_textures=True, cache: dict | None = None):
    buf = md.buffers
    pos = buf.positions()
    nt = buf.index_count // 3
    idx = buf.indices[:nt * 3].astype(np.int32)

    me = bpy.data.meshes.new(name)
    me[KEY_PROP] = "%08X" % md.visual.key
    me.vertices.add(len(pos))
    me.vertices.foreach_set("co", pos.ravel())
    me.loops.add(nt * 3)
    me.loops.foreach_set("vertex_index", idx)
    me.polygons.add(nt)
    me.polygons.foreach_set("loop_start", np.arange(0, nt * 3, 3, dtype=np.int32))

    # UVs (D3D v-down -> Blender v-up).  Slot 2 only exists in the static layout.
    for slot in range(2 if buf.skinned else 3):
        uv = buf.uv(slot)
        uv[:, 1] = 1.0 - uv[:, 1]
        layer = me.uv_layers.new(name="UV%d" % slot)
        layer.data.foreach_set("uv", uv[idx].ravel())

    if not buf.skinned:
        col = me.color_attributes.new("Col", "FLOAT_COLOR", "POINT")
        col.data.foreach_set("color", (buf.colour().astype(np.float32) / 255.0).ravel())

    # materials: one slot per distinct type 30 key, chosen per type 27 batch
    tri_batch = md.triangle_batches()[:nt]
    slot_of_key = {}
    batch_slot = []
    for bi in range(len(md.geometry.batches)):
        mk = md.material_for_batch(bi)
        if mk not in slot_of_key:
            slot_of_key[mk] = len(slot_of_key)
            mat = MAT.material(big, mk, load_textures, cache) if mk is not None else None
            me.materials.append(mat)
        batch_slot.append(slot_of_key[mk])
    if batch_slot:
        mi = np.asarray(batch_slot, np.int32)[np.clip(tri_batch, 0, len(batch_slot) - 1)]
        attr = me.attributes.get("material_index") or me.attributes.new("material_index", "INT", "FACE")
        attr.data.foreach_set("value", mi)

    me.validate(clean_customdata=False)
    me.update(calc_edges=True)
    n = buf.normals()
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-8)
    me.shade_smooth()
    me.normals_split_custom_set_from_vertices(n)
    return me


def _bone_matrix(b: M.SkinBone) -> Matrix:
    m = b.bind
    return Matrix((m[0:4], m[4:8], m[8:12], m[12:16])).transposed()


def build_armature_from_skin(context, skin: list, name: str, collection):
    """Armature whose rest pose is the skin's bind pose (bone matrices = bind matrices)."""
    arm = bpy.data.armatures.new(name)
    obj = bpy.data.objects.new(name, arm)
    collection.objects.link(obj)
    mats = [_bone_matrix(b) for b in skin]
    heads = np.array([m.translation[:] for m in mats])
    children = {}
    for i, b in enumerate(skin):
        children.setdefault(b.parent, []).append(i)
    names = [b.name or "bone_%08X" % b.hash for b in skin]
    _edit_bones(context, obj, names, [b.parent for b in skin], mats, heads, children)
    _tag_hashes(obj, names, [b.hash for b in skin])
    return obj


def _tag_hashes(obj, names, hashes):
    # armature.bones is not in creation order, so match by name
    for nm, h in zip(names, hashes):
        bone = obj.data.bones.get(nm)
        if bone is not None:
            bone["grfs_hash"] = "%08X" % h


def _edit_bones(context, obj, names, parents, mats, heads, children):
    view_layer = context.view_layer
    prev = view_layer.objects.active
    view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode="EDIT")
    ebs = []
    for i, nm in enumerate(names):
        eb = obj.data.edit_bones.new(nm)
        kids = children.get(i, [])
        length = 0.05
        if kids:
            d = np.linalg.norm(heads[kids] - heads[i], axis=1)
            d = d[d > 1e-4]
            if len(d):
                length = float(np.clip(d.min(), 0.01, 0.5))
        eb.head = (0.0, 0.0, 0.0)
        eb.tail = (0.0, length, 0.0)
        m = mats[i].to_3x3().normalized().to_4x4()
        m.translation = mats[i].translation
        eb.matrix = m
        ebs.append(eb)
    for i, p in enumerate(parents):
        if 0 <= p < len(ebs):
            ebs[i].parent = ebs[p]
    bpy.ops.object.mode_set(mode="OBJECT")
    if prev is not None:
        view_layer.objects.active = prev


def build_armature_from_rig(context, rig: list, name: str, collection):
    """Armature for a type 134 rig: chain local translation/rotation for the rest pose."""
    from mathutils import Quaternion, Vector
    arm = bpy.data.armatures.new(name)
    obj = bpy.data.objects.new(name, arm)
    collection.objects.link(obj)
    world = []
    for b in rig:
        x, y, z, w = b.rotation
        local = Matrix.Translation(Vector(b.translation)) @ Quaternion((w, x, y, z)).to_matrix().to_4x4()
        world.append(world[b.parent] @ local if b.parent >= 0 else local)
    heads = np.array([m.translation[:] for m in world])
    children = {}
    for i, b in enumerate(rig):
        children.setdefault(b.parent, []).append(i)
    _edit_bones(context, obj, [b.name for b in rig], [b.parent for b in rig], world, heads, children)
    _tag_hashes(obj, [b.name for b in rig], [b.hash for b in rig])
    return obj


def add_skin_weights(obj, md: M.MeshData):
    res = md.skin_weights()
    if res is None:
        return
    bones, w = res
    groups = [obj.vertex_groups.new(name=b.name or "bone_%08X" % b.hash) for b in md.skin]
    q = np.round(w * 255).astype(np.int32)
    for j in range(4):
        live = q[:, j] > 0
        if not live.any():
            continue
        vi = np.nonzero(live)[0]
        pair = bones[vi, j] * 256 + q[vi, j]
        order = np.argsort(pair, kind="stable")
        pair, vi = pair[order], vi[order]
        cuts = np.flatnonzero(np.diff(pair)) + 1
        for seg_v, p in zip(np.split(vi, cuts), pair[np.r_[0, cuts]]):
            groups[int(p) // 256].add(seg_v.tolist(), (int(p) % 256) / 255.0, "ADD")


def part_name(base: str, vis: M.Visual, part: int) -> str:
    """``base`` for part 0, ``base_part<n>`` for other pieces, ``…_lod<l>`` for lower LODs."""
    lod, piece = vis.lod_of(part), part % max(1, vis.pieces)
    name = base + ("_part%d" % piece if piece else "")
    return name + ("_lod%d" % lod if lod else "")


def import_visual(context, big, key: int, collection, load_textures=True, with_armature=True,
                  cache: dict | None = None, lods: bool = False):
    """Import one visual; returns (first part's mesh object, armature or None).
    Extra pieces become sibling objects named ``vis_<key>_part<n>``.  Lower
    levels of detail are skipped unless ``lods``; then they come in hidden,
    named ``…_lod<l>``."""
    parts = M.load_parts(big, key, lods=lods)
    base = "vis_%08X" % key
    objs = []
    for md in parts:
        name = part_name(base, md.visual, md.part)
        obj = bpy.data.objects.new(name, build_mesh(big, md, name, load_textures, cache))
        obj[KEY_PROP] = "%08X" % key
        lod = md.visual.lod_of(md.part)
        if md.visual.lods:
            obj["grfs_lod"] = lod
        collection.objects.link(obj)
        if lod:
            obj.hide_render = True
            try:
                obj.hide_set(True)
            except RuntimeError:  # collection not in the view layer
                obj.hide_viewport = True
        objs.append(obj)
    arm = None
    skin = parts[0].skin
    if skin and with_armature and any(md.buffers.skinned for md in parts):
        arm = build_armature_from_skin(context, skin, base + "_rig", collection)
        arm[KEY_PROP] = "%08X" % key
        for obj, md in zip(objs, parts):
            if not md.buffers.skinned:
                continue
            add_skin_weights(obj, md)
            obj.parent = arm
            mod = obj.modifiers.new("Armature", "ARMATURE")
            mod.object = arm
    return objs[0], arm
