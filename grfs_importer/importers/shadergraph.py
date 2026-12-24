"""Blender node trees from type 38 shader graphs (yeti.shader).

The graph is walked backwards from its MainOutput node (sub-graph 0, the full
LOD).  Each engine node becomes zero or more Blender nodes; engine-only inputs
(lighting, cube maps, thermal and magnetic vision, time) become constants, so
the special-vision branches fold away:

    MainOutput slot  2 diffuse   -> Base Color
                    11 alpha     -> Alpha
                     0 normal    -> Normal (when a bump texture reaches it)
                     5 emissive  -> Emission Color (strength 1)
                     6 specular  -> Specular IOR Level
                     7 gloss     -> Roughness = sqrt(2 / (gloss + 2))

Values are carried as V(rgb, a): each part is a Blender output socket or a
Python constant, so constant arithmetic is folded before any node is made.

The graph's UV arithmetic expects the game's UVs (V down), but the mesh's UV maps
have V up.  A UV map that goes straight to a texture is linked as it is; one that
goes through arithmetic has V flipped before it, and flipped back at the texture.
"""
from __future__ import annotations

import math
import struct

from ..yeti import shader as S

# Engine nodes whose value has no meaning outside the game.  Value used instead.
ENGINE_CONST = {
    "IsMagneticView": 0.0, "HeatSelector": 0.0, "ElapseTime": 0.0, "ShadowValue": 1.0,
    "AmbientOcclusion": 1.0, "AmbientCube": 1.0, "PixelSH": 1.0, "DustFXSH": 1.0, "VtxDustFXSH": 1.0,
    "SpecularCubeMap": 0.0, "DiffuseCube": 0.0, "LightCurve_Back": 1.0, "LightCurve_OverLap": 1.0,
    "ForceVisualPrepass": 0.0, "ForceNoPrepass": 0.0, "ForcePerVertexFog": 0.0,
    "ForceUltraSimpleShader": 0.0, "ForceUltraSimpleShaderWithHelico": 0.0,
    "EasyMorphWithInput": 0.0, "LODDelta": 0.0, "PulseWave": 1.0, "SawWave": 1.0,
    "ViewPosition": 0.0, "Position": 0.0, "WorldPosition": 0.0, "VtxWorldPosition": 0.0,
    "PixelWorldColor": 1.0, "PixelAverageColor": 1.0, "DepthAlpha": 1.0, "DepthAlphaOpt": 1.0,
    "VolumeAlpha": 1.0, "VolumeAlphaEx": 1.0,
}
# Nodes that pass their first input through (UV animation, space changes,
# engine multipliers that are 1 at default settings).
PASS = {
    "Normalize3D", "PixelViewToWorld", "DiffuseMultiplier", "SpecularPowerMultiplier",
    "SpecularGlossMultiplier", "LODMUL", "LODBlender", "VertexUVToPixelUV", "VertexUVToPixelUVForced",
    "UVScroll", "UVScrollSpeedFactor", "VertexUVScroll", "UV_DUDV", "UVRotate", "VertexUVRotate",
    "ParticleUVRotate", "RGB2UV", "UV2RGB", "VertexRGB2UV", "VertexUV2RGB", "VertexColorToPixel",
    "VertexColorToPixel4D", "VertexUVBoxAnim", "OffsetBumpExt", "VertexClamp",
}
VERTEX_COLOUR = {"VertexColor", "VertexVertexColor", "InstanceVertexColor"}
UV_SOURCE = {"UVSource", "VertexUVSource"}
NORMAL_SOURCE = {"Normal", "VertexNormal", "UntransformedNormal", "VertexUntransformedNormal"}
BINARY = {"MUL": "MULTIPLY", "UV_MUL": "MULTIPLY", "Vertex_UV_MUL": "MULTIPLY", "VertexMUL": "MULTIPLY",
          "MUL2X": "MULTIPLY2", "UV_MUL2X": "MULTIPLY2",
          "ADD": "ADD", "UV_ADD": "ADD", "Vertex_UV_ADD": "ADD", "VertexADD": "ADD",
          "SUB": "SUBTRACT", "VERTEX_UV_SUB": "SUBTRACT"}
LERP = {"Blender", "UV_Blender", "Vertex_UV_Blender"}
COMBINE = {"Combiner4D", "UV_Combiner4D", "VertexUV_Combiner4D", "VertexCombiner4D"}
CONST_MUL = {"ConstantMUL", "UV_ConstantMUL", "Vertex_UV_ConstantMUL"}
CONST_VEC = {"ConstantVector", "VertexConstantVector", "ConstantUVWQ", "VertexConstUVWQ", "ConstantColor"}
BUMP = {"TexBumpTangent", "TexBump", "OffsetBump"}


class V:
    """A float4 value: rgb (socket or 3-tuple) and a (socket or float).

    kind: 'value', 'uv' (rgb holds a vector), or 'tnormal' (rgb is a
    tangent-space normal-map colour still to go through a Normal Map node),
    'normal' (rgb is a shading normal).
    """
    __slots__ = ("rgb", "a", "kind")

    def __init__(self, rgb, a, kind="value"):
        self.rgb, self.a, self.kind = rgb, a, kind

    @property
    def const(self):
        return isinstance(self.rgb, tuple) and isinstance(self.a, float)


def _const(v4, kind="value"):
    return V(tuple(float(x) for x in v4[:3]), float(v4[3]), kind)


class Builder:
    def __init__(self, nt, graph: S.Graph, stage_image, inputs: dict, origin=(0, 0)):
        self.nt = nt
        self.g = graph
        self.sg = graph.main
        self.stage_image = stage_image  # (stage, non_colour) -> bpy image or None
        self.inputs = inputs  # material_inputs()
        self.memo = {}
        self.created = []
        self.images = {}  # stage -> image node (for unused-texture pass)
        self.uv_nodes = {}
        self.flipped = {}  # socket pointer -> the same UV with V flipped
        self.attr = None
        self.unknown = set()
        out = self.sg.output.pos
        self._off = (origin[0] - 300 - out[0], origin[1] + out[1])
        self._stack = [[out, 0]]  # [editor position, nodes made there so far]

    # -- node helpers -----------------------------------------------------
    def new(self, idname, **attrs):
        n = self.nt.nodes.new(idname)
        for k, v in attrs.items():
            setattr(n, k, v)
        top = self._stack[-1]
        (x, y), k = top
        top[1] += 1
        n.location = (x + self._off[0] - 30 * k, -y + self._off[1] - 40 * k)
        n.hide = idname not in ("ShaderNodeTexImage",)
        self.created.append(n)
        return n

    def link(self, src, dst):
        if src.node.type == "UVMAP":  # into arithmetic: the game's V down
            src = self.flip_v(src)
        self.nt.links.new(src, dst)

    def flip_v(self, src):
        """(u, 1 - v) of a UV socket."""
        key = src.as_pointer()
        if key not in self.flipped:
            n = self.new("ShaderNodeVectorMath", operation="MULTIPLY_ADD", label="flip V")
            self.nt.links.new(src, n.inputs[0])
            n.inputs[1].default_value = (1.0, -1.0, 1.0)
            n.inputs[2].default_value = (0.0, 1.0, 0.0)
            self.flipped[key] = n.outputs[0]
        return self.flipped[key]

    def rgb_socket(self, rgb):
        if isinstance(rgb, tuple):
            n = self.new("ShaderNodeRGB")
            n.outputs[0].default_value = rgb + (1.0,)
            return n.outputs[0]
        return rgb

    def f_socket(self, a):
        if isinstance(a, float):
            n = self.new("ShaderNodeValue")
            n.outputs[0].default_value = a
            return n.outputs[0]
        return a

    def set_input(self, sock, val):
        """Link or set a node input from a socket or constant."""
        if isinstance(val, tuple):
            dv = sock.default_value
            n = len(dv)
            sock.default_value = (val + (1.0,))[:n] if n > 3 else val[:n]
        elif isinstance(val, float):
            sock.default_value = val
        else:
            self.link(val, sock)

    # -- scalar / vector maths -------------------------------------------
    def math(self, op, a, b=None, clamp=False):
        if isinstance(a, float) and (b is None or isinstance(b, float)):
            r = _fold(op, a, b)
            return _saturate(r) if clamp else r
        n = self.new("ShaderNodeMath", operation=op, use_clamp=clamp)
        self.set_input(n.inputs[0], a)
        if b is not None:
            self.set_input(n.inputs[1], b)
        return n.outputs[0]

    def vmath(self, op, a, b):
        if isinstance(a, tuple) and isinstance(b, tuple):
            return tuple(_fold(op, x, y) for x, y in zip(a, b))
        if isinstance(a, float):
            a = (a, a, a)
        if isinstance(b, float):
            b = (b, b, b)
        n = self.new("ShaderNodeVectorMath", operation=op)
        self.set_input(n.inputs[0], a)
        self.set_input(n.inputs[1], b)
        return n.outputs[0]

    def channel(self, rgb, i):
        """Float socket/const for component i (0-2) of an rgb value."""
        if isinstance(rgb, tuple):
            return rgb[i]
        if isinstance(rgb, float):
            return rgb
        sep = self.new("ShaderNodeSeparateColor")
        self.link(rgb, sep.inputs[0])
        return sep.outputs[i]

    def scalar(self, v: V):
        """The .x of a value, as HLSL truncates float4 -> float."""
        return self.channel(v.rgb, 0) if v.kind != "scalar" else v.a

    # -- evaluation -------------------------------------------------------
    def ref(self, triple, default=None):
        """V for an input triple, swizzle applied; default when unconnected."""
        src, out, sw = triple
        node = self.sg.source(triple)
        if node is None:
            return default
        v = self.node(src, out)
        if v is None:
            return default
        comp = {4: 0, 5: 1, 6: 2, 7: 3}.get(sw)
        if comp is None:
            return v
        s = v.a if comp == 3 else self.channel(v.rgb, comp)
        return V(s, s, "scalar")

    def arg(self, node, i, default=None):
        return self.ref(node.inputs[i], default) if i < len(node.inputs) else default

    def node(self, idx, out=0):
        key = (idx, out)
        if key not in self.memo:
            self.memo[key] = None  # cycle guard
            n = self.sg.nodes[idx - 1]
            self._stack.append([n.pos, 0])
            try:
                self.memo[key] = self.eval(n, out)
            finally:
                self._stack.pop()
        return self.memo[key]

    def eval(self, n: S.Node, out: int):
        t = n.type
        if t in ENGINE_CONST:
            c = ENGINE_CONST[t]
            return V((c, c, c), c)
        if t in PASS:
            return self.arg(n, 0, V((1.0,) * 3, 1.0) if "Multiplier" in t else None)
        if t in CONST_VEC:
            return _const(n.floats(4))
        if t.startswith("MaterialColor_"):
            kind = t[len("MaterialColor_"):].replace("VTX", "")
            return _const(self.inputs.get(kind) or n.floats(4))
        if t in CONST_MUL:
            x = self.arg(n, 0)
            return None if x is None else self.binary("MULTIPLY", x, _const(n.floats(4)))
        if t in BINARY:
            a, b = self.arg(n, 0), self.arg(n, 1)
            if a is None or b is None:
                return a if b is None else b
            return self.binary(BINARY[t], a, b)
        if t in LERP:
            return self.lerp(self.arg(n, 0), self.arg(n, 1), self.arg(n, 2))
        if t in COMBINE:
            parts = [self.arg(n, i) for i in range(4)]
            vals = [0.0 if p is None else self.scalar(p) for p in parts]
            if all(isinstance(x, float) for x in vals[:3]):
                rgb = tuple(vals[:3])
            else:
                c = self.new("ShaderNodeCombineColor")
                for i in range(3):
                    self.set_input(c.inputs[i], vals[i])
                rgb = c.outputs[0]
            return V(rgb, vals[3], "uv" if t.startswith("UV") or "UV" in t else "value")
        if t == "Clamp":
            x = self.arg(n, 0)
            if x is None:
                return None
            a = self.math("MULTIPLY", x.a, 1.0, clamp=True)
            if x.kind == "scalar":
                return V(a, a, "scalar")
            rgb = x.rgb
            if isinstance(rgb, tuple):
                rgb = tuple(_saturate(c) for c in rgb)
            else:
                m = self.new("ShaderNodeMix", data_type="RGBA", clamp_result=True)
                m.inputs[0].default_value = 0.0
                self.link(rgb, m.inputs[6])
                rgb = m.outputs[2]
            return V(rgb, a)
        if t == "Invert":
            x = self.arg(n, 0)
            if x is None:
                return None
            a = self.math("SUBTRACT", 1.0, x.a)
            if x.kind == "scalar":
                return V(a, a, "scalar")
            return V(self.vmath("SUBTRACT", (1.0, 1.0, 1.0), x.rgb), a)
        if t == "Power":
            x = self.arg(n, 0)
            if x is None:
                return None
            p = n.floats(1)[0]
            a = self.math("POWER", x.a, p)
            if x.kind == "scalar":
                return V(a, a, "scalar")
            rgb = x.rgb
            if isinstance(rgb, tuple):
                rgb = tuple(max(c, 0.0) ** p for c in rgb)
            else:
                gm = self.new("ShaderNodeGamma")
                self.link(rgb, gm.inputs[0])
                gm.inputs[1].default_value = p
                rgb = gm.outputs[0]
            return V(rgb, a)
        if t == "Luminance":
            x = self.arg(n, 0)
            if x is None or isinstance(x.rgb, tuple) or x.kind == "scalar":
                return x
            bw = self.new("ShaderNodeRGBToBW")
            self.link(x.rgb, bw.inputs[0])
            return V(bw.outputs[0], bw.outputs[0], "scalar")
        if t in ("ColorSelector", "ColorSelectorSmooth"):
            return self.selector(n)
        if t in ("LinearFresnel", "PowFresnel"):
            f = self.new("ShaderNodeLayerWeight")
            s = f.outputs["Facing"]
            if t == "PowFresnel":
                s = self.math("POWER", s, n.floats(1)[0])
            return V(s, s, "scalar")
        if t in VERTEX_COLOUR:
            if self.attr is None:
                self.attr = self.new("ShaderNodeVertexColor", layer_name="Col")
            return V(self.attr.outputs["Color"], self.attr.outputs["Alpha"])
        if t in UV_SOURCE:
            return self.uv(n.u32())
        if t in NORMAL_SOURCE:
            return None  # the default shading normal
        if t == "Tex2D" or t in BUMP:
            return self.texture(n)
        if t == "Tangent2Screen":
            x = self.arg(n, 0)
            return self.to_normal(x)
        if t in ("CustomCode", "CustomCodeVtx"):
            # HLSL we do not run.  Out1 usually starts from Input1; pass it.
            self.unknown.add(t)
            return self.arg(n, 0) if out == 0 else None
        self.unknown.add(t)
        return None

    def binary(self, op, a: V, b: V):
        kind = a.kind if a.kind != "scalar" else b.kind
        if op == "MULTIPLY2":
            v = self.binary("MULTIPLY", a, b)
            return self.binary("MULTIPLY", v, V((2.0,) * 3, 2.0))
        if a.kind == "scalar" and b.kind == "scalar":
            s = self.math(op, a.a, b.a)
            return V(s, s, "scalar")
        rgb = self.vmath(op, a.rgb, b.rgb)
        al = self.math(op, a.a, b.a)
        return V(rgb, al, kind if kind != "scalar" else "value")

    def lerp(self, a, b, f):
        if f is None:
            return a
        if a is None:
            a = V((0.0,) * 3, 0.0)
        if b is None:
            b = V((0.0,) * 3, 0.0)
        fs = self.scalar(f)
        if isinstance(fs, float):
            if fs <= 0.0:
                return a
            if fs >= 1.0:
                return b
        if a.const and b.const and isinstance(fs, float):
            return V(tuple(x + (y - x) * fs for x, y in zip(a.rgb, b.rgb)), a.a + (b.a - a.a) * fs)
        m = self.new("ShaderNodeMix", data_type="RGBA")
        self.set_input(m.inputs[0], fs)
        self.set_input(m.inputs[6], a.rgb if not isinstance(a.rgb, float) else (a.rgb,) * 3)
        self.set_input(m.inputs[7], b.rgb if not isinstance(b.rgb, float) else (b.rgb,) * 3)
        ma = self.new("ShaderNodeMix", data_type="FLOAT")
        self.set_input(ma.inputs[0], fs)
        self.set_input(ma.inputs[2], a.a)
        self.set_input(ma.inputs[3], b.a)
        return V(m.outputs[2], ma.outputs[0], a.kind if a.kind == b.kind else "value")

    def selector(self, n):
        """ColorSelector(lo, hi): 1 inside [lo, hi] / 255, else 0 (alpha test).
        ColorSelectorSmooth(lo, hi, soft): the same with soft edges (probable)."""
        x = self.arg(n, 0)
        if x is None:
            return None
        s = self.scalar(x)
        lo, hi = n.i32(0) / 255.0, n.i32(1) / 255.0
        if n.type == "ColorSelector":
            r = self.math("GREATER_THAN", s, lo - 1e-6)
            if hi < 1.0:
                r = self.math("MULTIPLY", r, self.math("LESS_THAN", s, hi + 1e-6))
        else:
            soft = max(abs(n.i32(2)) / 255.0, 1e-3)
            mr = self.new("ShaderNodeMapRange", interpolation_type="SMOOTHSTEP")
            self.set_input(mr.inputs[0], s)
            mr.inputs[1].default_value = lo
            mr.inputs[2].default_value = lo + soft
            r = mr.outputs[0]
            if hi < 1.0:
                mr2 = self.new("ShaderNodeMapRange", interpolation_type="SMOOTHSTEP")
                self.set_input(mr2.inputs[0], s)
                mr2.inputs[1].default_value = hi
                mr2.inputs[2].default_value = hi - soft
                r = self.math("MULTIPLY", r, mr2.outputs[0])
        if isinstance(r, float):
            return V((r, r, r), r, "scalar")
        return V(r, r, "scalar")

    def uv(self, uv_set):
        uv_set = max(0, min(2, uv_set))
        node = self.uv_nodes.get(uv_set)
        if node is None:
            node = self.uv_nodes[uv_set] = self.new("ShaderNodeUVMap", uv_map="UV%d" % uv_set)
        return V(node.outputs["UV"], 0.0, "uv")

    def texture(self, n):
        non_colour = n.type in BUMP
        img = self.stage_image(n.stage, non_colour)
        if img is None:
            return None
        node = self.new("ShaderNodeTexImage")
        node.image = img
        node.label = n.label or n.type
        names = [c for c in n.channel_names if c and c.lower() not in ("n.a", "na", "n/a", "none")]
        if names:
            node.label += " [%s]" % ", ".join(names)
        self.images.setdefault(n.stage, node)
        uv = self.arg(n, 0)
        if uv is not None and not isinstance(uv.rgb, (tuple, float)):
            vec = uv.rgb if uv.rgb.node.type == "UVMAP" else self.flip_v(uv.rgb)  # back to V up
            self.nt.links.new(vec, node.inputs["Vector"])
        v = V(node.outputs["Color"], node.outputs["Alpha"])
        if non_colour:
            v.kind = "tnormal"
        return v

    def to_normal(self, x):
        if x is None or x.kind == "normal":
            return x
        if x.kind == "tnormal" or not isinstance(x.rgb, (tuple, float)):
            nm = self.new("ShaderNodeNormalMap")
            self.link(x.rgb, nm.inputs["Color"])
            return V(nm.outputs["Normal"], 1.0, "normal")
        return None


def _saturate(x: float) -> float:
    return min(max(x, 0.0), 1.0)


def _fold(op, a, b):
    if op == "MULTIPLY":
        return a * b
    if op == "ADD":
        return a + b
    if op == "SUBTRACT":
        return a - b
    if op == "POWER":
        return max(a, 0.0) ** b
    if op == "GREATER_THAN":
        return 1.0 if a > b else 0.0
    if op == "LESS_THAN":
        return 1.0 if a < b else 0.0
    if op == "SQRT":
        return math.sqrt(max(a, 0.0))
    if op == "DIVIDE":
        return a / b if b else 0.0
    raise ValueError(op)


def build(nt, bsdf, graph: S.Graph, stage_image, inputs: dict) -> dict:
    """Wire the graph's outputs into bsdf.  Returns a summary dict:
    {'base', 'alpha', 'normal', 'emission', 'specular', 'roughness': bool,
     'unknown': set of node types not translated, 'images': {stage: node}}."""
    b = Builder(nt, graph, stage_image, inputs, tuple(bsdf.location))
    outs = graph.main.output.inputs
    done = {}

    def slot(i):
        return b.ref(outs[i]) if i < len(outs) else None

    base = slot(2)
    if base is not None and base.kind not in ("uv", "tnormal", "normal"):
        b.set_input(bsdf.inputs["Base Color"], base.rgb if not isinstance(base.rgb, float) else (base.rgb,) * 3)
        done["base"] = not base.const
    alpha = slot(11)
    if alpha is not None:
        a = b.scalar(alpha)
        if not (isinstance(a, float) and a >= 1.0):
            b.set_input(bsdf.inputs["Alpha"], a)
            done["alpha"] = True
    normal = b.to_normal(slot(0))
    if normal is not None:
        b.link(normal.rgb, bsdf.inputs["Normal"])
        done["normal"] = True
    em = slot(5)
    if em is not None and em.kind not in ("uv", "tnormal", "normal") and not (
            em.const and max(em.rgb) <= 0.0):
        b.set_input(bsdf.inputs["Emission Color"], em.rgb if not isinstance(em.rgb, float) else (em.rgb,) * 3)
        bsdf.inputs["Emission Strength"].default_value = 1.0
        done["emission"] = True
    spec = slot(6)
    if spec is not None:
        s = b.scalar(spec)
        b.set_input(bsdf.inputs["Specular IOR Level"], min(max(s, 0.0), 1.0) if isinstance(s, float) else s)
        done["specular"] = True
    gloss = slot(7)
    if gloss is not None:
        gl = b.scalar(gloss)  # Blinn-Phong exponent -> roughness
        r = b.math("SQRT", b.math("DIVIDE", 2.0, b.math("ADD", gl, 2.0)))
        b.set_input(bsdf.inputs["Roughness"], r)
        done["roughness"] = True
    done["unknown"] = b.unknown
    done["images"] = b.images
    done["created"] = b.created
    return done
