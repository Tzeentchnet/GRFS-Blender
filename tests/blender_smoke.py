"""Headless smoke test:
blender -b --factory-startup --python-exit-code 1 -P tests/blender_smoke.py -- [out.blend]

Without --python-exit-code, Blender exits with 0 even when a check fails.

Imports a sample of each asset kind from the user's own game data and checks
the results.  Needs the game data at the default path (or GRFS_GAME).
"""
import os
import sys
import tempfile

import bpy

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import grfs_importer  # noqa: E402

grfs_importer.register()
game = os.environ.get("GRFS_GAME")
if game:
    from grfs_importer import preferences
    preferences.DEFAULT_GAME = game

argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
out = argv[0] if argv else None

bpy.ops.wm.read_homefile(use_empty=True)
ctx = bpy.context
fails = []


def run(key, **kw):
    try:
        res = bpy.ops.grfs.import_key(key=key, **kw)
        print("  %s -> %s" % (key, res))
        if res != {"FINISHED"}:
            fails.append(key)
    except Exception as exc:
        import traceback
        traceback.print_exc()
        fails.append(key)


print("== record size")
from grfs_importer import archive, preferences  # noqa: E402
_deps, payload = archive.get(preferences.game_path()).read_split(0x68122E0B)
assert payload[-12:] == b"\x01" + bytes(11), "type 115 payload does not end on its trailer: %s" % payload[-16:].hex()
print("== textures")
for k in ("0933A0A4", "F121E3AE", "743115A7", "A9269414", "0031746E", "A82068D8"):
    run(k)
print("== textures asked for after an import without them")
run("68122E0C", load_textures=False)
bare = bpy.data.objects["vis_68122E0C"].data.materials[0]
assert not any(n.type == "TEX_IMAGE" for n in bare.node_tree.nodes)
run("68122E0C")
assert any(n.type == "TEX_IMAGE" for n in bare.node_tree.nodes), "material made without textures was not filled in"
print("== static meshes")
for k in ("68122E0B", "EF702EC6"):
    run(k)
run("04308E91")  # geometry of a second part
assert "vis_AD056FD1" in bpy.data.objects, "geometry of a second part not resolved to its visual"
print("== one-bone skin")
run("610245F8", load_textures=False)
assert all(len(v.groups) == 1 and v.groups[0].weight == 1.0 for v in bpy.data.objects["vis_610245F8"].data.vertices), \
    "one-bone skin not bound fully to its bone"
bpy.data.objects.remove(bpy.data.objects["vis_610245F8_rig"])  # the checks below look for the character's
print("== character + clip")
run("A503C11F")
arm = next(o for o in bpy.data.objects if o.type == "ARMATURE")
ctx.view_layer.objects.active = arm
run("5B11B527")
run("B320FB72")
run("3A200129")  # version 4 clip
run("1A12F990", in_place=True)  # walks 8 m; held in place
assert arm.animation_data.action.get("grfs_key") == "1A12F990"
hips_xy = []
for f in range(ctx.scene.frame_start, ctx.scene.frame_end + 1, 4):
    ctx.scene.frame_set(f)
    hips_xy.append((arm.matrix_world @ arm.pose.bones["Hips"].head).xy)
travel = max(max(p[i] for p in hips_xy) - min(p[i] for p in hips_xy) for i in (0, 1))
assert travel < 0.3, "in place: Hips still travel %.2f m" % travel
print("  in place: Hips travel %.3f m" % travel)
run("F2105E67")  # cinematic: character + 4 cameras
cams = [o for o in bpy.data.objects if o.type == "CAMERA"]
assert len(cams) == 4 and cams[0].animation_data and cams[0].animation_data.action, "cinematic cameras missing"
print("== catalogue: banks and clips for the active armature")
ctx.view_layer.objects.active = arm
assert bpy.ops.grfs.scan() == {"FINISHED"}
from grfs_importer import ui  # noqa: E402
anim_rows = [r for r in ui._rows if r[0] == "ANIM"]
banked = sum(1 for r in anim_rows if "bank " in r[2])
fits = ui.fitting_sets(arm)
n_fit = sum(1 for r in anim_rows if r[4] in fits)
print("  %d clips, %d in a bank, %d fit %s" % (len(anim_rows), banked, n_fit, arm.name))
assert banked > len(anim_rows) // 2 and 1000 < n_fit < len(anim_rows), "bank or armature filter wrong"
print("== catalogue: weapon parts")
weapon_rows = {r[1]: r[2] for r in ui._rows if r[0] == "WEAPON"}
print("  %d weapon parts" % len(weapon_rows))
assert "weapon 43" in weapon_rows.get(0x6101C5D7, ""), "weapon row 43 missing: %r" % weapon_rows.get(0x6101C5D7)
assert "part of weapon 43" in weapon_rows.get(0x3E20BEAC, ""), "3E20BEAC not linked to weapon 43"
assert "inner parts of weapon 43" in weapon_rows.get(0xA7205A8D, ""), "inner parts of weapon 43 missing"
assert 0x3E20302C in weapon_rows and 0x3E209285 not in weapon_rows, "sight missing or Gunsmith menu scene listed"
assert not any("Loader_" in t for t in weapon_rows.values()), "loader group name used as a part name"
print("== reference rig + clip")
run("36300002")
run("F2103DF9")
print("== level")
run("0162924F", load_textures=False, collision=True)

hull = next((o for o in bpy.data.objects if o.data is not None and o.type == "MESH"
             and o.name.startswith("c_")), None)
assert hull and len(hull.data.polygons) > 0 and "surface" in hull.data.attributes, "collision faces missing"

print("== world picker")
s = ctx.scene.grfs_browser
ls = ctx.window_manager.grfs_list
it = ls.items.add()
it.key = "016291F1"
ls.index = len(ls.items) - 1
assert bpy.ops.grfs.list_worlds() == {"FINISHED"}
for i, w in enumerate(s.worlds):
    w.use = i == 0
n_before = len(bpy.data.objects)
assert bpy.ops.grfs.import_selected("EXEC_DEFAULT", load_textures=False) == {"FINISHED"}
lvl = next(c for c in bpy.data.collections if c.get("grfs_key") == "016291F1")
assert len(lvl.children) == 1, "world picker imported %d worlds" % len(lvl.children)
print("  picked 1 of %d worlds, %d objects" % (len(s.worlds), len(bpy.data.objects) - n_before))

print("== batch materials, LODs, character clips")
run("A503599A")  # Ghost: 2 LODs; vest batches use material 0 although their x is 1
ghost = bpy.data.objects["vis_A503599A"]
assert not any("_lod" in o.name for o in bpy.data.objects), "lower LOD imported by default"
slot_mats = [m.name if m else None for m in ghost.data.materials]
used = {slot_mats[p.material_index] for p in ghost.data.polygons}
assert "mat_A503599F" in used and "mat_A50359A0" in used, "per-batch materials wrong: %s" % used
grig = bpy.data.objects["vis_A503599A_rig"]
n_clips = len(grig.get("grfs_clips", ()))
assert n_clips > 1000 and grig.animation_data and grig.animation_data.action, "character clips missing"
print("  %d clips listed, active %s" % (n_clips, grig.animation_data.action.name))
run("A503599A", lods=True, animations=False)
lod = bpy.data.objects.get("vis_A503599A.001_lod1") or next(
    (o for o in bpy.data.objects if o.name.startswith("vis_A503599A_lod1")), None)
assert lod is not None and lod.hide_render and lod.get("grfs_lod") == 1, "LOD 1 not imported hidden"

print("== rest pose: clips imported, none active")
run("6614DE3B", load_textures=False, rest_pose=True)  # boat: its clips place it ~71 m away
boat = bpy.data.objects["vis_6614DE3B_rig"]
assert boat.get("grfs_clips") and boat.animation_data.action is None, "rest pose left a clip active"
assert any(a.name.startswith("clip_B320FD44") for a in bpy.data.actions), "rest pose dropped the clips"
ctx.view_layer.update()
bm = bpy.data.objects["vis_6614DE3B"]
ev = bm.evaluated_get(ctx.evaluated_depsgraph_get())
far = max(abs(c) for v in ev.to_mesh().vertices for c in (bm.matrix_world @ v.co).xy)
ev.to_mesh_clear()
assert far < 5, "rest pose: boat still %.1f m from the origin" % far

print("== material alpha flag and screen-space effects")
run("3F200ED8")  # AR marker: alpha flag, texture alpha = brightness
m = bpy.data.materials["mat_3F200EB8"]
assert m.node_tree.nodes["Principled BSDF"].inputs["Alpha"].is_linked, "AR material alpha not linked"
run("A926EB21")  # frame-buffer blur quad
assert bpy.data.materials["mat_A926EB89"].get("grfs_effect") == "screen-space", "screen effect not detected"
run("7822B442")  # light smoke plane: alpha = texture green x vertex alpha, vertex RGB tint
run("AD05D43C")  # puddle decal: alpha = Mask_Puddle x vertex alpha
def upstream(sock, seen=None):
    """(node, output socket name) pairs feeding a socket, transitively."""
    seen = set() if seen is None else seen
    for link in sock.links:
        n = link.from_node
        seen.add((n.type, link.from_socket.name))
        for i in n.inputs:
            upstream(i, seen)
    return seen


for mk in ("mat_782268CA", "mat_AD05D439"):
    m = bpy.data.materials[mk]
    assert m.get("grfs_shader"), "%s: shader graph not translated" % mk
    a = m.node_tree.nodes["Principled BSDF"].inputs["Alpha"]
    up = upstream(a)
    assert any(t == "TEX_IMAGE" for t, _s in up), "%s: alpha not masked: %s" % (mk, up)
    assert ("VERTEX_COLOR", "Alpha") in up, "%s: vertex alpha not used: %s" % (mk, up)
print("== shader graph translation")
m = bpy.data.materials["mat_782268CA"]  # smoke: black diffuse, colour = MaterialInput1 x vertex RGB
assert ("VERTEX_COLOR", "Color") in upstream(m.node_tree.nodes["Principled BSDF"].inputs["Emission Color"])
assert "shader_782268CB" in bpy.data.texts, "graph text not written"
ghost = [m for m in bpy.data.materials if m.get("grfs_key") == "A503599F"][0]
for s in ("Base Color", "Normal", "Roughness"):
    assert ghost.node_tree.nodes["Principled BSDF"].inputs[s].is_linked, "Ghost material: %s not linked" % s

from grfs_importer.importers import materials as MAT, shadergraph as SG  # noqa: E402
m = MAT.material(archive.get(preferences.game_path()), 0x681228DF)  # UV1 x (0.3, 0.6)
scaled = [n for n in m.node_tree.nodes if n.type == "TEX_IMAGE" and n.inputs["Vector"].is_linked
          and n.inputs["Vector"].links[0].from_node.type != "UVMAP"]
assert scaled, "681228DF: no scaled UV"
for n in scaled:  # UV map -> flip V -> arithmetic -> flip V -> texture
    last = n.inputs["Vector"].links[0].from_node
    assert last.label == "flip V" and last.inputs[0].links[0].from_node.inputs[0].links[0].from_node.label == "flip V"
assert SG.Builder.math(None, "MULTIPLY", 11.0, 1.0, clamp=True) == 1.0, "constant not clamped"

print("== catalogue names")
labels = {r[1]: r[2] for r in ui._rows if r[0] != "WEAPON"}  # weapon visuals are also listed by kind
n_rows = len(ui._rows)
for k, want in ((0xA503C11F, "Kozak"), (0x53200238, "PRO-GLO-DeskC"), (0x36300002, "Ghostlead"),
                (0xA503599A, "Loader-for-All-Ghosts")):
    assert want in labels.get(k, ""), "name %s missing from %08X: %r" % (want, k, labels.get(k))

meshes = [o for o in bpy.data.objects if o.type == "MESH"]
print("objects", len(bpy.data.objects), "meshes", len(bpy.data.meshes), "images", len(bpy.data.images),
      "actions", len(bpy.data.actions), "materials", len(bpy.data.materials))
vis = bpy.data.objects.get("vis_A503C11F")
assert vis and len(vis.vertex_groups) > 50, "character weights missing"
assert any(a.get("grfs_key") == "5B11B527" for a in bpy.data.actions)
if out:
    bpy.ops.wm.save_as_mainfile(filepath=out)

print("== browser restored after a restart")
ui._rows.clear()  # as after a restart
bpy.ops.wm.read_homefile(use_empty=True)  # load_post refills from the last scan
ls = bpy.context.window_manager.grfs_list
assert len(ui._rows) == n_rows and len(ls.items) > 0, "last scan not restored"
print("  %d rows restored" % len(ui._rows))
ls.category = "TEXTURE"
assert len(ls.items) > 20000
with tempfile.TemporaryDirectory() as tmp:
    path = os.path.join(tmp, "list.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path, compress=False)
    kb = os.path.getsize(path) // 1024
print("  empty file with %d rows listed: %d KB" % (len(ls.items), kb))
assert kb < 3000, "the browser list was saved in the file"
print("FAILURES:", fails)
sys.exit(1 if fails else 0)
