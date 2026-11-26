"""Blender actions from type 50 clips (ASSET_FORMATS.md §3.6).

Clip keys are absolute parent-relative local transforms.  Blender pose
channels are relative to the rest pose, so for each bone:
    pose_rot = rest_rot⁻¹ · key_rot
    pose_loc = rest_rot⁻¹ · (key_loc − rest_loc)
where rest_* is the bone's rest transform relative to its parent.
"""
from __future__ import annotations

import bpy
import numpy as np

from ..yeti import anim as A

FPS = 30  # version 4 clips store 30.0; versions 5 and 6 store no rate


def _qmul(a, b):
    """Hamilton product of (n,4) wxyz arrays."""
    aw, ax, ay, az = a.T
    bw, bx, by, bz = b.T
    return np.stack([
        aw * bw - ax * bx - ay * by - az * bz,
        aw * bx + ax * bw + ay * bz - az * by,
        aw * by - ax * bz + ay * bw + az * bx,
        aw * bz + ax * by - ay * bx + az * bw,
    ], 1)


def _qrot(q, v):
    """Rotate (n,3) vectors by (n,4) wxyz quaternions."""
    w, u = q[:, :1], q[:, 1:]
    t = 2.0 * np.cross(u, v)
    return v + w * t + np.cross(u, t)


def _set_curve(action, obj, path, index, group, frames, values):
    fc = action.fcurve_ensure_for_datablock(obj, path, index=index, group_name=group)
    fc.keyframe_points.clear()
    fc.keyframe_points.add(len(frames))
    co = np.empty(2 * len(frames), np.float32)
    co[0::2] = frames
    co[1::2] = values
    fc.keyframe_points.foreach_set("co", co)
    fc.keyframe_points.foreach_set("interpolation", np.full(len(frames), 2, np.int32))  # LINEAR
    fc.update()


def apply_clip(context, arm_obj, clip: A.Clip, name: str | None = None, in_place: bool = False):
    """Create an action for ``clip`` on ``arm_obj``.  Returns (action, matched, skipped).

    With ``in_place``, the skeleton root (a bone without a parent, the Hips)
    has the clip's root motion taken off (``A.remove_root_motion``), so the
    character stays where the clip starts."""
    by_hash = {}
    for b in arm_obj.data.bones:
        h = b.get("grfs_hash")
        by_hash[int(h, 16) if h else A.bone_hash(b.name)] = b
    action = bpy.data.actions.new(name or "clip_%08X" % clip.key)
    action["grfs_key"] = "%08X" % clip.key
    action.use_fake_user = True  # keep earlier clips when a later one takes the armature
    ad = arm_obj.animation_data or arm_obj.animation_data_create()
    ad.action = action
    matched = skipped = 0
    for rec in clip.records:
        bone = by_hash.get(rec.hash)
        if bone is None or rec.kind != 2:
            skipped += 1
            continue
        times, rot, loc = clip.bone_curves(rec)
        if rot is None and loc is None:
            continue
        matched += 1
        rest = bone.matrix_local if bone.parent is None else bone.parent.matrix_local.inverted() @ bone.matrix_local
        r_loc, r_rot, _s = rest.decompose()
        if in_place and bone.parent is None:
            held = A.remove_root_motion(clip, times, rot, loc, (r_rot.x, r_rot.y, r_rot.z, r_rot.w), r_loc[:])
            if held is not None:
                times, rot, loc = held
        rr = np.array([r_rot.w, r_rot.x, r_rot.y, r_rot.z])
        rinv = np.tile(rr * np.array([1, -1, -1, -1]), (len(times), 1))
        frames = times + 1.0
        pb_path = 'pose.bones["%s"]' % bone.name.replace('"', '\\"')
        if rot is not None:
            q = rot[:, [3, 0, 1, 2]].astype(np.float64)  # xyzw -> wxyz
            pq = _qmul(rinv, q)
            # keep consecutive keys in the same hemisphere
            for i in range(1, len(pq)):
                if np.dot(pq[i], pq[i - 1]) < 0:
                    pq[i] = -pq[i]
            for c in range(4):
                _set_curve(action, arm_obj, pb_path + ".rotation_quaternion", c, bone.name, frames, pq[:, c])
        if loc is not None:
            l = loc.astype(np.float64)
            rl = np.array(r_loc[:])
            l = np.where(np.isnan(l), rl, l)
            pl = _qrot(rinv, l - rl)
            for c in range(3):
                _set_curve(action, arm_obj, pb_path + ".location", c, bone.name, frames, pl[:, c])
    for pb in arm_obj.pose.bones:
        pb.rotation_mode = "QUATERNION"
        # The Timeline and Dope Sheet default to "Only Show Selected", which
        # hides the channels of unselected bones: select them so the keys show.
        pb.select = True
    end = max(2, int(clip.frame_count))
    action.frame_range = (1, end)
    action.use_frame_range = True
    scene = context.scene
    scene.render.fps = int(round(clip.fps)) or FPS
    scene.frame_start, scene.frame_end = 1, end
    return action, matched, skipped


# ---------------------------------------------------------------------------
# Kind 9 records (cameras and cinematic objects) and the kind 1 root record.
# Their keys are world-space transforms.  A game camera looks along its local
# +X with +Y up (so +Z is right); a Blender camera looks along -Z with +Y up.

_CAM_FROM_GAME = np.array([[0.0, 0.0, -1.0], [0.0, 1.0, 0.0], [1.0, 0.0, 0.0]])  # columns: cam X, Y, Z in game axes


def _mat_to_wxyz(m):
    from mathutils import Matrix
    q = Matrix(m.tolist()).to_quaternion()
    return np.array([q.w, q.x, q.y, q.z])


def _quat_to_mats(q):
    """(n,4) xyzw -> (n,3,3)."""
    x, y, z, w = q.T
    return np.stack([
        np.stack([1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)], -1),
        np.stack([2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)], -1),
        np.stack([2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)], -1),
    ], 1)


def _animate_object(obj, clip, rec, name, is_camera):
    times, rot, loc = clip.bone_curves(rec)
    action = bpy.data.actions.new(name)
    action["grfs_key"] = "%08X" % clip.key
    action.use_fake_user = True
    ad = obj.animation_data or obj.animation_data_create()
    ad.action = action
    frames = times + 1.0
    obj.rotation_mode = "QUATERNION"
    if loc is not None:
        l = np.nan_to_num(loc.astype(np.float64))
        for c in range(3):
            _set_curve(action, obj, "location", c, "Object", frames, l[:, c])
    if rot is not None:
        mats = _quat_to_mats(rot.astype(np.float64))
        if is_camera:
            mats = mats @ _CAM_FROM_GAME
        wxyz = np.array([_mat_to_wxyz(m) for m in mats])
        for i in range(1, len(wxyz)):
            if np.dot(wxyz[i], wxyz[i - 1]) < 0:
                wxyz[i] = -wxyz[i]
        for c in range(4):
            _set_curve(action, obj, "rotation_quaternion", c, "Object", frames, wxyz[:, c])
    if is_camera:
        fov = clip.fov_curve(rec)
        cam = obj.data
        cam.sensor_fit = "VERTICAL"  # assumed: D3D projections usually take a vertical FOV
        cam.sensor_height = 24.0
        if fov is not None:
            t, deg = fov
            lens = 12.0 / np.tan(np.radians(np.clip(deg, 1.0, 170.0)) / 2.0)
            cact = bpy.data.actions.new(name + "_lens")
            cact.use_fake_user = True
            cad = cam.animation_data or cam.animation_data_create()
            cad.action = cact
            _set_curve(cact, cam, "lens", 0, "Camera", t.astype(np.float32) + 1.0, lens)
    return action


def import_clip_objects(context, clip: A.Clip, collection, root_motion=False):
    """Cameras / empties for kind 9 records, and an empty for the kind 1 root
    record if ``root_motion``.  Returns the created objects."""
    out = []
    for i, rec in enumerate(clip.records):
        if rec.kind == 9:
            is_cam = clip.fov_curve(rec) is not None
            nm = "clip_%08X_%s_%08X" % (clip.key, "cam" if is_cam else "obj", rec.hash)
            data = bpy.data.cameras.new(nm) if is_cam else None
            obj = bpy.data.objects.new(nm, data)
            if not is_cam:
                obj.empty_display_type = "ARROWS"
                obj.empty_display_size = 0.3
        elif rec.kind == 1 and root_motion:
            nm = "clip_%08X_root_motion" % clip.key
            obj = bpy.data.objects.new(nm, None)
            obj.empty_display_type = "SINGLE_ARROW"
            is_cam = False
        else:
            continue
        obj["grfs_hash"] = "%08X" % rec.hash
        collection.objects.link(obj)
        _animate_object(obj, clip, rec, nm, is_cam)
        out.append(obj)
        if is_cam and context.scene.camera is None:
            context.scene.camera = obj
    return out


def import_character_clips(context, big, arm_obj, clip_keys, limit=0, progress=None, rest_pose=False):
    """Actions for a character's clips (``links.character_clips``).  All keys
    are stored on the armature as ``grfs_clips`` (the browser can list them);
    the first ``limit`` (0 = all) become actions, and the first one stays
    active, unless ``rest_pose``: then none is, and the bones are cleared, so
    the model stays in its rest pose (some clips carry the place the object
    had in its scene, e.g. NIG-010-REA-Boat 6614DE3B).  Returns (imported,
    failed)."""
    arm_obj["grfs_clips"] = ["%08X" % k for k in clip_keys]
    todo = clip_keys if limit <= 0 else clip_keys[:limit]
    first = None
    done = failed = 0
    for i, k in enumerate(todo):
        if progress:
            progress(i / max(1, len(todo)))
        try:
            clip = A.load_clip(big, k)
            action, matched, _skipped = apply_clip(context, arm_obj, clip)
        except Exception as exc:
            failed += 1
            print("GRFS: clip %08X skipped: %s" % (k, exc))
            continue
        if not matched:  # no bone of this character in the clip
            bpy.data.actions.remove(action)
            continue
        done += 1
        if first is None:
            first = (action, clip)
    ad = arm_obj.animation_data or arm_obj.animation_data_create()
    ad.action = None if rest_pose or not first else first[0]
    if rest_pose:
        for pb in arm_obj.pose.bones:
            pb.location = (0.0, 0.0, 0.0)
            pb.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
            pb.scale = (1.0, 1.0, 1.0)
    elif first:
        end = max(2, int(first[1].frame_count))
        context.scene.frame_start, context.scene.frame_end = 1, end
        context.scene.frame_set(1)
    return done, failed
