"""Materials: type 30 -> textures (type 32), normal maps (type 255 -> 32) and the
type 38 shader graph.

See GhostReconFS/docs/ASSET_FORMATS.md §3.2.  The type 38 payload is a
serialized node graph (``eSID_*`` nodes), parsed in full by yeti.shader and
turned into Blender nodes by importers.shadergraph.  This module is the
fallback for graphs that give no colour: it reads only the texture nodes.
Each ``eSID_Tex2D`` node holds a texture stage (material dependency 1 +
stage) and an editor label such as ``Diffuse_UV1`` or
``Diffuse+Specular2_UV3``, free text written by the artists that hints at
the texture's role and UV set.

The type 30 payload is mostly undecoded.  Bit 0 of byte 1 is set in 92% of
the materials whose labels say "Alpha" and in 17% of the others: it is read as
"the material uses its base texture's alpha" (``3F200EB8``, an additive
hologram whose texture alpha equals its brightness, has it and no label).

Vertex colour.  Graphs with an ``eSID_VertexColor`` node may use the mesh's
vertex alpha as opacity and its RGB as a tint.  The FX shaders say so in their
comments ("Vertex Paint: RGB: Color Tint, A: Alpha" on the light-smoke shader
``782268CB``), and ``9D240614`` states the rule for the rest: "if diffuse has no
alpha channel, only vertex alpha is used".  The same comments name the texture
channel that holds the opacity mask ("using Green Chanel for Alpha mask").  A
material whose only colour-less texture is labelled as a mask (``Mask_Puddle``
on the puddle decal ``AD05D439``) takes its opacity from that texture.

Materials without textures whose shader writes ``_vProjPosition`` are
screen-space effects drawn on a quad (``A926EB89``, a blur of the frame
buffer); they have nothing to show in Blender.
"""
from __future__ import annotations

import re
import struct
from dataclasses import dataclass, field

_TEX2D = re.compile(rb"\x0a\x00\x00\x00eSID_Tex2D\x00")
_LABEL = re.compile(rb"[ -~]*")
_UV = re.compile(r"_UV(\d)", re.I)
_NOT_COLOUR = ("norm", "dudv", "mask", "noise", "wave", "bump")
_VERTEX_COLOUR = b"\x10\x00\x00\x00eSID_VertexColor\x00"
_CHANNEL_ALPHA = re.compile(rb"(?i)\b(red|green|blue)\s+chan+el\s+(?:for|as)\s+(?:the\s+)?(?:alpha|opacity)")
_VERTEX_ALPHA = re.compile(rb"(?i)vertex\s+alpha\s+to\s+control\s+opacity|\bA\s*:\s*Alpha\b")
_VERTEX_TINT = re.compile(rb"(?i)colou?r\s*tint|vertex\s+colou?r\s+multiply")


@dataclass
class TextureSlot:
    key: int  # type 32
    labels: list = field(default_factory=list)  # Tex2D labels that sample it
    uv_set: int = 0  # mesh UV set (label _UVn -> n - 1)
    role: str = "other"  # 'base', 'normal', 'mask' (opacity only) or 'other'
    alpha: bool = False  # label says the alpha channel is used as alpha
    channel: str = "A"  # channel read as opacity: 'A', or 'R'/'G'/'B' from a comment


@dataclass
class Material:
    key: int
    shader: int | None
    slots: list  # TextureSlot, type 32 order, then normal maps
    flags: int = 0  # payload byte 1
    screen_effect: bool = False
    vertex_colour: bool = False  # graph has an eSID_VertexColor node
    vertex_alpha: bool = False  # a comment says vertex alpha is opacity
    vertex_tint: bool = False  # a comment says vertex RGB tints the colour

    @property
    def uses_alpha(self) -> bool:
        return bool(self.flags & 1)


def tex2d_nodes(graph: bytes) -> list:
    """[(texture index, label)] for each eSID_Tex2D node, in graph order."""
    out = []
    for m in _TEX2D.finditer(graph):
        o = m.end() + 1
        if o + 20 > len(graph):
            break
        f = struct.unpack_from("<5I", graph, o)
        if f[0] != 1:
            continue
        label = _LABEL.match(graph[o + 20:o + 84]).group().decode("latin-1")
        if label.lower().replace(" ", "") == "nodesc":
            label = ""
        out.append((f[4], label))
    return out


def load(big, key: int) -> Material:
    deps, p = big.read_split(key)
    tex = [d for d in deps if big.type_of(d) == 32]
    bumps = [d for d in deps if big.type_of(d) == 255]
    shader = next((d for d in deps if big.type_of(d) == 38), None)
    slots = [TextureSlot(k) for k in tex]
    screen = False
    graph = b""
    if shader is not None:
        try:
            _sd, graph = big.read_split(shader)
            # a node's index is a texture stage: dependency 1 + stage, counting
            # type 32, type 255 and null entries alike (yeti.shader)
            stage_keys = [d for d in deps[1:] if big.type_of(d) != 38]
            slot_of = {s.key: s for s in slots}
            for idx, label in tex2d_nodes(graph):
                s = slot_of.get(stage_keys[idx]) if 0 <= idx < len(stage_keys) else None
                if s is not None and label:
                    s.labels.append(label)
            screen = not tex and not bumps and b"_vProjPosition" in graph
        except Exception:
            pass
    for s in slots:
        for label in s.labels:
            m = _UV.search(label)
            if m:
                s.uv_set = max(0, min(2, int(m.group(1)) - 1))
                break
    base = next((s for s in slots if any("diffuse" in l.lower() for l in s.labels)), None)
    if base is None:  # first texture whose label does not mark it as data
        base = next((s for s in slots
                     if not any(w in l.lower() for l in s.labels for w in _NOT_COLOUR)), None)
    if base is not None:
        base.role = "base"
        base.alpha = any("alpha" in l.lower() for l in base.labels)
    for b in bumps:  # type 255: deps [?, normal texture, ?, null]
        try:
            bdeps, _bp = big.read_split(b)
        except Exception:
            continue
        nk = next((d for d in bdeps if big.type_of(d) == 32), None)
        if nk is not None:
            slots.append(TextureSlot(nk, ["Normal"], 0, "normal"))
    flags = p[1] if len(p) > 1 else 0
    m = _CHANNEL_ALPHA.search(graph)
    if base is not None and m:
        base.channel = m.group(1)[:1].upper().decode()
    if base is None and flags & 1:  # opacity from a texture labelled as a mask
        mask = next((s for s in slots if s.role == "other"
                     and any("mask" in l.lower() for l in s.labels)), None)
        if mask is not None:
            mask.role = "mask"
            mask.channel = m.group(1)[:1].upper().decode() if m else "G"
    return Material(key, shader, slots, flags, screen,
                    vertex_colour=_VERTEX_COLOUR in graph,
                    vertex_alpha=bool(_VERTEX_ALPHA.search(graph)),
                    vertex_tint=bool(_VERTEX_TINT.search(graph)))
