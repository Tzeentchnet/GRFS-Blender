"""Type 38 shader graphs: the full node graph from the engine's shader editor.

See GhostReconFS/docs/ASSET_FORMATS.md §3.2 and docs/YETI_FORMATS.md §9.3.

Layout (little-endian, every field 4-byte aligned)::

    u32  flags                 low byte 10 (9 in old graphs); high byte varies
    u32  stage_texture[16]     per-stage fallback type 32 keys, 0xFFFFFFFF = none
    sub-graph × 8 (4 in 14 old graphs), each:
        f32  lod_distance      0, 10, 30, 60 … metres
        u32  0x102             version
        u32  editor counter
        u32  mode              0x3 (sub-graphs 0-3) or 0x403 (4-7)
        u32  node_count
        u32  1
        node × node_count:
            u32  name length (NUL not counted)
            char name[]        'eSID_<type>\\0', padded to 4
            u32  n_inputs
            (u32 source, u32 output, u32 swizzle) × n_inputs
            params             fixed size per node type (PARAM_SIZE), or
                               u32 length + text for Comment / CustomCode*
    editor layout: u32 × 3, then per sub-graph
        i32 view_x, i32 view_y, f32 zoom, u32 n,
        n × 132 bytes (u32 node id, i32 x, i32 y, zeros…)
    u32  0

``source`` is a 1-based node index within the same sub-graph (0 = not
connected).  ``output`` picks one of a multi-output node's outputs (CustomCode
``Out1``/``Out2``, DiffuseCube).  ``swizzle`` selects components:
0 and 1 the whole value, 4 .r/.x, 5 .g/.y, 6 .b/.z, 7 .a/.w.

Node 1 of every sub-graph is ``eSID_MainOutput`` with 25 inputs (23 or 24 in a
few old graphs); see OUTPUT_SLOTS.  Sub-graph 0 is the full shader; the others
are LOD replacements, empty (only a MainOutput) in most graphs.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, field

# Size of the params that follow the inputs, by node type (without 'eSID_').
# Types not listed have none.
PARAM_SIZE = {
    "Tex2D": 324, "TexBumpTangent": 324, "TexBump": 324, "BlurTex": 324, "DepthTexture": 324,
    "OffsetBump": 328,
    "UVSource": 4, "VertexUVSource": 4, "VertexUVToPixelUVForced": 4,
    "ConstantVector": 16, "VertexConstantVector": 16, "ConstantUVWQ": 16, "VertexConstUVWQ": 16,
    "ConstantColor": 20,
    "ConstantMUL": 16, "UV_ConstantMUL": 16, "Vertex_UV_ConstantMUL": 16,
    "MaterialColor_Emissive": 660, "MaterialColor_Diffuse": 660, "MaterialColor_Specular": 660,
    "MaterialColor_EmissiveVTX": 660, "MaterialColor_DiffuseVTX": 660,
    "Power": 4, "PowFresnel": 4,
    "ColorSelector": 8, "ColorSelectorSmooth": 12,
    "UVScroll": 16, "UVScrollSpeedFactor": 16, "VertexUVScroll": 16, "UV_DUDV": 16,
    "PulseWave": 8, "SawWave": 8, "LightCurve_OverLap": 16, "OffsetBumpExt": 16,
    "SinusFX": 36, "SinusFX_UV2": 36, "SinusFX_UV2Scalable": 36, "SinusFXNoNormal": 36,
    "WorldSinusFX": 36, "WorldSinusFX_VC": 36,
    "VertexUVBoxAnim": 20, "UVRotate": 12, "ParticleUVRotate": 12, "VertexUVRotate": 12,
}
TEXT_NODES = ("Comment", "CustomCode", "CustomCodeVtx")
TEXTURE_NODES = ("Tex2D", "TexBumpTangent", "TexBump", "BlurTex", "DepthTexture", "OffsetBump")

# MainOutput input slots (probable meanings, from what feeds them; see the docs).
OUTPUT_SLOTS = {
    0: "normal", 1: "normal2", 2: "diffuse", 3: "diffuse_multiplier", 4: "ambient",
    5: "emissive", 6: "specular", 7: "gloss", 8: "light_curve", 11: "alpha",
    12: "extra_lighting", 14: "particle", 15: "vertex_fx", 16: "alpha2",
    18: "translucency", 22: "colour22", 23: "heat",
}
SWIZZLE = {0: "", 1: "", 4: "r", 5: "g", 6: "b", 7: "a"}


@dataclass
class Node:
    type: str  # without the 'eSID_' prefix
    inputs: list  # [(source 1-based or 0, output, swizzle)]
    params: bytes = b""
    pos: tuple = (0, 0)  # editor position

    # -- typed views of the params --------------------------------------
    def u32(self, i=0) -> int:
        return struct.unpack_from("<I", self.params, 4 * i)[0]

    def i32(self, i=0) -> int:
        return struct.unpack_from("<i", self.params, 4 * i)[0]

    def floats(self, n, i=0) -> tuple:
        return struct.unpack_from("<%df" % n, self.params, 4 * i)

    def string(self, i) -> str:
        """i-th string (label, then R, G, B, A names) of a texture or MaterialColor node."""
        if self.type in TEXTURE_NODES:  # 5 × 64 bytes after the stage
            base, size = 4, 64
        else:  # MaterialColor: 5 × 128 bytes after 5 floats
            base, size = 20, 128
        raw = self.params[base + size * i:base + size * (i + 1)]
        return raw.split(b"\0")[0].decode("latin-1")

    @property
    def text(self) -> str:
        """Source of a Comment or CustomCode node."""
        n = self.u32(0)
        return self.params[4:4 + n].split(b"\0")[0].decode("latin-1")

    @property
    def stage(self) -> int:
        """Texture stage of a texture node (material dependency 1 + stage)."""
        return self.u32(0)

    @property
    def label(self) -> str:
        """Editor label of a texture or MaterialColor node ('Nodesc' -> '')."""
        s = self.string(0)
        return "" if s.lower().replace(" ", "") in ("nodesc", "") else s

    @property
    def channel_names(self) -> list:
        """Artist names of the R, G, B, A channels ('N.a' = unused)."""
        return [self.string(i) for i in range(1, 5)]


@dataclass
class SubGraph:
    lod_distance: float
    mode: int
    nodes: list = field(default_factory=list)
    view: tuple = (0, 0, 1.0)

    @property
    def output(self) -> Node:
        return self.nodes[0]

    def source(self, ref):
        """Node feeding an input triple, or None."""
        src = ref[0]
        return self.nodes[src - 1] if 0 < src <= len(self.nodes) else None


@dataclass
class Graph:
    flags: int
    stage_textures: list  # 16 type 32 keys or None
    subs: list

    @property
    def main(self) -> SubGraph:
        return self.subs[0]

    def comment(self) -> str:
        return "\n".join(n.text for n in self.main.nodes if n.type == "Comment")

    def nodes_of(self, *types) -> list:
        return [n for n in self.main.nodes if n.type in types]


class GraphError(ValueError):
    pass


def parse(data: bytes) -> Graph:
    if len(data) < 0x44 + 24:
        raise GraphError("graph too short")
    flags = struct.unpack_from("<I", data, 0)[0]
    stage = [None if k == 0xFFFFFFFF else k for k in struct.unpack_from("<16I", data, 4)]
    o = 0x44
    subs = []
    while o + 24 <= len(data):
        dist, ver, _counter, mode, count, _one = struct.unpack_from("<f5I", data, o)
        if ver != 0x102:
            break
        o += 24
        sub = SubGraph(dist, mode)
        for _ in range(count):
            n = struct.unpack_from("<I", data, o)[0]
            name = data[o + 4:o + 4 + n].decode("latin-1")
            if not name.startswith("eSID_"):
                raise GraphError("bad node name at 0x%x" % o)
            o = (o + 4 + n + 1 + 3) & ~3
            nin = struct.unpack_from("<I", data, o)[0]
            if nin > 64:
                raise GraphError("bad input count at 0x%x" % o)
            ins = [struct.unpack_from("<3I", data, o + 4 + 12 * q) for q in range(nin)]
            o += 4 + 12 * nin
            t = name[5:]
            if t in TEXT_NODES:
                size = (4 + struct.unpack_from("<I", data, o)[0] + 3) & ~3
            else:
                size = PARAM_SIZE.get(t, 0)
            sub.nodes.append(Node(t, ins, data[o:o + size]))
            o += size
        subs.append(sub)
    if not subs:
        raise GraphError("no sub-graph")
    _read_layout(data, o, subs)
    return Graph(flags, stage, subs)


def _read_layout(data, o, subs):
    """Editor positions (best effort: a graph without them keeps (0, 0))."""
    o += 12
    try:
        for sub in subs:
            vx, vy, zoom, n = struct.unpack_from("<2ifI", data, o)
            o += 16
            sub.view = (vx, vy, zoom)
            for _ in range(n):
                nid, x, y = struct.unpack_from("<I2i", data, o)
                o += 132
                if 0 < nid <= len(sub.nodes):
                    sub.nodes[nid - 1].pos = (x, y)
    except struct.error:
        pass


def material_inputs(payload: bytes) -> dict:
    """Per-material values of the MaterialColor nodes, from a type 30 payload.

    The tail of the payload holds three RGBA blocks::

        a0 01 f32[4]       MaterialInput2  (MaterialColor_Diffuse)
        02 60 01 f32[4]    MaterialInput1  (MaterialColor_Emissive)
        ?? a0 01 f32[4]    MaterialInput3  (MaterialColor_Specular)

    Returns {'Diffuse': rgba, 'Emissive': rgba, 'Specular': rgba} or {}.
    """
    import re
    m = None
    for m in re.finditer(rb"(?s)\xa0\x01(.{16})\x02\x60\x01(.{16}).\xa0\x01(.{16})", payload):
        pass
    if m is None:
        return {}
    a, b, c = (struct.unpack("<4f", m.group(i)) for i in (1, 2, 3))
    return {"Diffuse": a, "Emissive": b, "Specular": c}


def describe(graph: Graph, sub: int = 0) -> str:
    """Readable text dump of a sub-graph: one line per node."""
    sg = graph.subs[sub]
    lines = []
    for i, n in enumerate(sg.nodes, 1):
        ins = []
        for src, out, sw in n.inputs:
            if not src:
                ins.append("-")
                continue
            s = "%d" % src
            if out:
                s += "#%d" % out
            if SWIZZLE.get(sw):
                s += "." + SWIZZLE[sw]
            ins.append(s)
        extra = ""
        if n.type in TEXTURE_NODES:
            extra = " stage %d %r %s" % (n.stage, n.label, n.channel_names)
        elif n.type.startswith("MaterialColor"):
            extra = " %r %s" % (n.label, n.channel_names)
        elif n.type in ("UVSource", "VertexUVSource"):
            extra = " UV%d" % n.u32()
        elif n.type.startswith("ColorSelector"):
            extra = " " + " ".join("%d" % n.i32(k) for k in range(len(n.params) // 4))
        elif n.params and n.type not in TEXT_NODES:
            extra = " " + " ".join("%g" % v for v in n.floats(len(n.params) // 4))
        lines.append("%3d %-28s (%s)%s" % (i, n.type, ", ".join(ins), extra))
    return "\n".join(lines)
