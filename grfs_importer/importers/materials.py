"""Blender images and materials from type 32 textures and type 30 materials."""
from __future__ import annotations

import bpy
import numpy as np

from ..yeti import material as YM
from ..yeti import texture as T

KEY_PROP = "grfs_key"


def _find(collection, key: int):
    for item in collection:
        if item.get(KEY_PROP) == "%08X" % key:
            return item
    return None


def image_from_texture(big, key: int, cache: dict | None = None):
    """Decode a type 32 texture into a packed Blender image (cached by key)."""
    if cache is not None and key in cache:
        return cache[key]
    img = _find(bpy.data.images, key)
    if img is None:
        tex = T.load(big, key)
        rgba = T.to_rgba(tex)
        h, w, _ = rgba.shape
        img = bpy.data.images.new("tex_%08X_%s" % (key, tex.format_name), w, h, alpha=True)
        img[KEY_PROP] = "%08X" % key
        img["grfs_format"] = tex.format
        img["grfs_alpha"] = bool(rgba[..., 3].min() < 250)  # the alpha channel holds something
        px = (rgba[::-1].astype(np.float32) / 255.0).ravel()
        img.pixels.foreach_set(px)
        img.pack()
        if T.is_normal_map(tex):
            img.colorspace_settings.name = "Non-Color"
    if cache is not None:
        cache[key] = img
    return img


def _is_bare(mat) -> bool:
    """True for a material made with textures off and not edited since: it has
    no ``grfs_flags`` and only the default nodes."""
    return "grfs_flags" not in mat and mat.node_tree is not None and len(mat.node_tree.nodes) <= 2


def material(big, mat_key: int, load_textures=True, cache: dict | None = None):
    """Principled BSDF material for a type 30 entry.

    Roles come from yeti.material: the texture whose shader-graph label names
    it as diffuse drives Base Color (and Alpha when the label says so), the
    type 255 normal map drives Normal, and every other texture is added as a
    labelled, unconnected image node.  Each image node reads the UV set its
    label names.  Alpha is also linked when the material's alpha flag is set
    and the base texture has an alpha channel, or through the colour channel a
    shader comment names.  A 'mask' texture drives Alpha alone.  Vertex alpha
    (the 'Col' attribute) multiplies in when the comment says so, or when the
    alpha flag is set and there is no texture alpha; vertex RGB tints the base
    colour when the comment says so.  Screen-space effects (see yeti.material)
    are made fully transparent.

    An existing material for the key is reused.  One that was made with
    ``load_textures`` off is filled in when textures are asked for, so objects
    that already use it get them too.
    """
    if cache is not None and mat_key in cache:
        return cache[mat_key]
    mat = _find(bpy.data.materials, mat_key)
    if mat is not None and not (load_textures and _is_bare(mat)):
        if cache is not None:
            cache[mat_key] = mat
        return mat
    if mat is None:
        mat = bpy.data.materials.new("mat_%08X" % mat_key)
        mat[KEY_PROP] = "%08X" % mat_key
        mat.use_nodes = True
    if cache is not None:
        cache[mat_key] = mat
    if not load_textures:
        return mat
    try:
        info = YM.load(big, mat_key)
    except Exception as exc:
        print("GRFS: material %08X: %s" % (mat_key, exc))
        return mat
    nt = mat.node_tree
    bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
    mat["grfs_flags"] = "%02X" % info.flags
    if info.screen_effect:
        mat["grfs_effect"] = "screen-space"
        if bsdf is not None:
            bsdf.inputs["Alpha"].default_value = 0.0
        mat.diffuse_color[3] = 0.0
        return mat
    tex_cache = cache.setdefault("_images", {}) if cache is not None else None
    if bsdf is not None and USE_GRAPH and info.shader is not None:
        try:
            if _from_graph(big, mat, mat_key, info, bsdf, tex_cache):
                return mat
        except Exception as exc:
            print("GRFS: material %08X: shader graph not used: %s" % (mat_key, exc))
    uv_nodes = {}
    alphas = []  # opacity factors, multiplied together into Alpha
    has_base = base_alpha = False
    vtint = info.vertex_colour and info.vertex_tint
    y = 300
    for slot in info.slots:
        try:
            img = image_from_texture(big, slot.key, tex_cache)
        except Exception as exc:  # unknown format, missing data
            print("GRFS: texture %08X skipped: %s" % (slot.key, exc))
            continue
        node = nt.nodes.new("ShaderNodeTexImage")
        node.image = img
        node.label = ", ".join(dict.fromkeys(slot.labels)) or img.name
        node.location = (-700, y)
        y -= 300
        if slot.uv_set:
            uv = uv_nodes.get(slot.uv_set)
            if uv is None:
                uv = nt.nodes.new("ShaderNodeUVMap")
                uv.uv_map = "UV%d" % slot.uv_set
                uv.location = (-1000, node.location.y)
                uv_nodes[slot.uv_set] = uv
            nt.links.new(uv.outputs["UV"], node.inputs["Vector"])
        if bsdf is None:
            continue
        if slot.role == "normal":
            node.image.colorspace_settings.name = "Non-Color"
            nm = nt.nodes.new("ShaderNodeNormalMap")
            nm.location = (-300, node.location.y)
            nt.links.new(node.outputs["Color"], nm.inputs["Color"])
            nt.links.new(nm.outputs["Normal"], bsdf.inputs["Normal"])
        elif slot.role == "base":
            colour = node.outputs["Color"]
            if vtint:
                colour = _mix(nt, "MULTIPLY", colour, _vertex(nt).outputs["Color"], (-300, 450))
            nt.links.new(colour, bsdf.inputs["Base Color"])
            if slot.channel != "A" and info.uses_alpha:
                alphas.append(_channel(nt, node, slot.channel))
            elif slot.alpha or (info.uses_alpha and img.get("grfs_alpha", True)):
                alphas.append(node.outputs["Alpha"])
            base_alpha = img.get("grfs_alpha", True)
            has_base = True
        elif slot.role == "mask":
            alphas.append(_channel(nt, node, slot.channel))
    # vertex alpha: said so by the shader's comment, or the alpha flag is set
    # and no texture alpha is there to use ("only vertex alpha is used")
    if bsdf is not None and info.vertex_colour and (
            info.vertex_alpha or (info.uses_alpha and not (has_base and base_alpha and alphas))):
        alphas.append(_vertex(nt).outputs["Alpha"])
        mat["grfs_vertex_alpha"] = True
    if bsdf is not None and alphas:
        a = alphas[0]
        for i, b in enumerate(alphas[1:]):
            m = nt.nodes.new("ShaderNodeMath")
            m.operation = "MULTIPLY"
            m.location = (-300, -150 - 150 * i)
            nt.links.new(a, m.inputs[0])
            nt.links.new(b, m.inputs[1])
            a = m.outputs["Value"]
        nt.links.new(a, bsdf.inputs["Alpha"])
    return mat


USE_GRAPH = True  # translate the type 38 node graph; False = label rules only


def _from_graph(big, mat, mat_key, info, bsdf, tex_cache) -> bool:
    """Build the node tree from the material's type 38 graph (see
    importers.shadergraph).  Returns False, leaving the tree untouched, when
    the graph gives neither a base colour nor an emission to show."""
    from ..yeti import shader as YS
    from . import shadergraph as SG
    nt = mat.node_tree
    deps, payload = big.read_split(mat_key)
    stages = [d for d in deps[1:] if big.type_of(d) != 38]  # nulls kept: they hold a stage
    _sd, data = big.read_split(info.shader)
    graph = YS.parse(data)

    def stage_image(stage, non_colour):
        key = stages[stage] if stage < len(stages) else None
        if key is None or big.get(key) is None:
            key = graph.stage_textures[stage] if stage < 16 else None
        if key is None or big.get(key) is None:
            return None  # an engine texture (frame or depth buffer) or an empty stage
        if big.type_of(key) == 255:  # normal-map reference: deps [?, texture, ?, null]
            key = next((d for d in big.read_split(key)[0] if big.type_of(d) == 32), None)
            if key is None:
                return None
        if big.type_of(key) != 32:
            return None
        img = image_from_texture(big, key, tex_cache)
        if non_colour:
            img.colorspace_settings.name = "Non-Color"
        return img

    saved = {k: tuple(v.default_value) if hasattr(v.default_value, "__len__") else v.default_value
             for k, v in bsdf.inputs.items() if hasattr(v, "default_value")}
    res = SG.build(nt, bsdf, graph, stage_image, YS.material_inputs(payload))
    if not (res.get("base") or res.get("emission")):
        for n in res["created"]:  # undo: the label rules will do better
            nt.nodes.remove(n)
        for k, v in saved.items():
            try:
                bsdf.inputs[k].default_value = v
            except Exception:
                pass
        return False
    # textures the outputs never reached: unconnected, labelled, for wiring by hand
    y = bsdf.location.y - 900
    for i, key in enumerate(stages):
        if i in res["images"] or key is None:
            continue
        try:
            img = stage_image(i, False)
        except Exception as exc:
            print("GRFS: texture %08X skipped: %s" % (key, exc))
            continue
        if img is None:
            continue
        node = nt.nodes.new("ShaderNodeTexImage")
        node.image = img
        node.label = "stage %d (unused by the outputs)" % i
        node.location = (bsdf.location.x - 1400, y)
        y -= 300
    mat["grfs_shader"] = "%08X" % info.shader
    mat["grfs_graph"] = ", ".join(k for k in ("base", "alpha", "normal", "emission", "specular", "roughness")
                                  if res.get(k))
    if res["unknown"]:
        mat["grfs_untranslated"] = ", ".join(sorted(res["unknown"]))
    _graph_text(info.shader, graph)
    return True


def _graph_text(shader_key, graph):
    """A text datablock with the graph's comment, nodes and custom HLSL."""
    from ..yeti import shader as YS
    name = "shader_%08X" % shader_key
    if name in bpy.data.texts:
        return
    parts = ["# type 38 shader graph %08X" % shader_key, ""]
    c = graph.comment()
    if c:
        parts += ["## Comment", c.replace("\r\n", "\n"), ""]
    parts += ["## Nodes (sub-graph 0; inputs are 1-based node numbers)", YS.describe(graph), ""]
    for i, n in enumerate(graph.main.nodes, 1):
        if n.type.startswith("CustomCode"):
            parts += ["## Node %d %s" % (i, n.type), n.text.replace("\r\n", "\n"), ""]
    bpy.data.texts.new(name).write("\n".join(parts))


def _vertex(nt):
    """The material's colour-attribute node ('Col', static meshes only)."""
    node = next((n for n in nt.nodes if n.type == "VERTEX_COLOR"), None)
    if node is None:
        node = nt.nodes.new("ShaderNodeVertexColor")
        node.layer_name = "Col"
        node.location = (-1000, 600)
    return node


def _channel(nt, tex_node, channel: str):
    """Output socket for one colour channel ('R', 'G', 'B') or the alpha of an image node."""
    if channel == "A":
        return tex_node.outputs["Alpha"]
    sep = nt.nodes.new("ShaderNodeSeparateColor")
    sep.location = (tex_node.location.x + 300, tex_node.location.y - 150)
    nt.links.new(tex_node.outputs["Color"], sep.inputs["Color"])
    return sep.outputs[{"R": "Red", "G": "Green", "B": "Blue"}[channel]]


def _mix(nt, blend: str, a, b, loc):
    m = nt.nodes.new("ShaderNodeMix")
    m.data_type = "RGBA"
    m.blend_type = blend
    m.location = loc
    m.inputs["Factor"].default_value = 1.0
    nt.links.new(a, m.inputs[6])
    nt.links.new(b, m.inputs[7])
    return m.outputs[2]
