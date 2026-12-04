"""Build the underground garage level in Blender, bake its lighting with Cycles, and export a GLB.

An alternative to build_garage.py: a darker six-bay underground hall (concrete, hazard paint,
painted bay lines and lane arrows). The page doesn't use it yet; it's kept here as a second look.

Run it with Blender's Python module (pip install bpy numpy pillow, Python 3.13):
    python cf/blender/build_underground.py            # full quality, about 10 minutes on 4 cores
    GARAGE_FAST=1 python cf/blender/build_underground.py   # quick low-sample preview
Writes cf/blender/underground/garage-underground.glb.

Coordinates below are three.js ones (y up, the camera looks down -z at the bay).
Blender is z up, so everything goes through tb() on its way in.

What gets baked: each surface's colour (painted in numpy or by Blender shader nodes) times the light
from the ceiling tubes, including bounce light, into one texture per group. The page then draws the
level with unlit materials, so it costs almost nothing to render on a phone.
"""
import math, os, sys
import numpy as np
from PIL import Image, ImageDraw
import bpy, bmesh
from mathutils import Matrix, Vector

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, 'underground', 'garage-underground.glb')
WORK = os.environ.get('GARAGE_WORK', os.path.join(HERE, 'work'))
FAST = os.environ.get('GARAGE_FAST') == '1'
SAMPLES = 24 if FAST else 384
os.makedirs(WORK, exist_ok=True)
os.makedirs(os.path.dirname(OUT), exist_ok=True)
rng = np.random.default_rng(7)

# ---------------- layout (metres, three.js axes) ----------------
W = 3.6                       # bay width
NB = 6                        # bays per level
BAY_X = [(i - (NB - 1) / 2) * W for i in range(NB)]
X0 = 15.0                     # end walls at x = +-X0
ZB = -3.6                     # back wall
ZF = 12.0                     # floor runs this far towards the camera
H = 3.3                       # ceiling height
STALL_END = 2.4               # painted line where the bays meet the drive lane
LANE_Z = 7.0                  # dashed centre line of the lane


def tb(x, y, z):
    return Vector((x, -z, y))


# ---------------- small numpy painting helpers ----------------
def noise(h, w, cells, octaves=5, seed=0):
    """Fractal value noise in 0..1, made from upscaled random grids."""
    r = np.random.default_rng(seed)
    out = np.zeros((h, w), np.float32)
    amp, tot = 1.0, 0.0
    for o in range(octaves):
        ch = max(2, int(cells * h / w * 2 ** o))
        cw = max(2, int(cells * 2 ** o))
        g = (r.random((ch, cw)) * 255).astype(np.uint8)
        im = Image.fromarray(g).resize((w, h), Image.BICUBIC)
        out += amp * np.asarray(im, np.float32) / 255
        tot += amp; amp *= 0.5
    return out / tot


def srgb_to_lin(c):
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def lin_to_srgb(c):
    c = np.clip(c, 0, 1)
    return np.where(c <= 0.0031308, c * 12.92, 1.055 * c ** (1 / 2.4) - 0.055)


def save_rgb(arr, path):
    Image.fromarray((np.clip(arr, 0, 1) * 255 + 0.5).astype(np.uint8)).save(path)


def hazard(xs, ys, period=0.24):
    """Yellow/black diagonal stripes, 1 where yellow."""
    return (((xs + ys) / period) % 1.0) < 0.5


# ---------------- painted textures (sRGB, row 0 = top of the image) ----------------
def paint_floor(w, h):
    xs = np.linspace(-X0, X0, w, dtype=np.float32)[None, :].repeat(h, 0)
    zs = np.linspace(ZB, ZF, h, dtype=np.float32)[:, None].repeat(w, 1)
    n = noise(h, w, 24, 6, 1)
    fine = noise(h, w, 400, 2, 2)
    base = 0.25 + 0.09 * (n - 0.5) + 0.05 * (fine - 0.5)
    col = np.stack([base * 0.98, base, base * 1.03], -1)
    # oil drips under the engines and darker tyre tracks along the lane
    stain = noise(h, w, 60, 4, 3)
    for bx in BAY_X:
        d = np.hypot((xs - bx) / 0.9, (zs - 0.9) / 1.3)
        col *= (1 - 0.35 * np.clip(1 - d, 0, 1) * (stain > 0.45))[..., None]
    for tz in (LANE_Z - 0.75, LANE_Z + 0.75):
        col *= (1 - 0.18 * np.exp(-((zs - tz) / 0.35) ** 2) * (0.6 + 0.4 * n))[..., None]
    wear = noise(h, w, 180, 3, 4) > 0.36           # chipped paint
    white = np.array([0.86, 0.86, 0.82], np.float32)
    yellow = np.array([0.95, 0.72, 0.05], np.float32)
    lines = np.zeros((h, w), bool)
    for i in range(NB + 1):
        lx = (i - NB / 2) * W
        lines |= (np.abs(xs - lx) < 0.06) & (zs < STALL_END)
    lines |= (np.abs(zs - STALL_END) < 0.05) & (np.abs(xs) < NB / 2 * W + 0.06)
    col[lines & wear] = white
    dash = (np.abs(zs - LANE_Z) < 0.06) & (((xs + 100) % 2.0) < 1.2)
    col[dash & wear] = yellow
    # hatched no-parking zones at both ends of the row
    hz = (np.abs(xs) > NB / 2 * W + 0.3) & (np.abs(xs) < X0 - 0.6) & (zs < STALL_END) & (zs > ZB + 0.6)
    col[hz & hazard(xs, -zs, 0.9) & wear] = yellow * 0.9
    edge = (np.abs(np.abs(xs) - (NB / 2 * W + 0.3)) < 0.05) & (zs < STALL_END) & (zs > ZB + 0.6)
    col[edge & wear] = yellow
    img = Image.fromarray((np.clip(col, 0, 1) * 255).astype(np.uint8))
    # direction arrows on the lane, pointing along the row
    d = ImageDraw.Draw(img)
    px = lambda x, z: ((x + X0) / (2 * X0) * w, (z - ZB) / (ZF - ZB) * h)
    for ax in (-12.6, -5.4, 1.8, 9.0):
        for sgn, az in ((1, LANE_Z - 1.6), (-1, LANE_Z + 1.6)):
            pts = [(-1.1, -0.12), (0.3, -0.12), (0.3, -0.4), (1.1, 0), (0.3, 0.4), (0.3, 0.12), (-1.1, 0.12)]
            d.polygon([px(ax + sgn * u, az + v) for u, v in pts], fill=(214, 214, 204))
    return np.asarray(img, np.float32) / 255


def paint_wall(w, h):
    """Back wall, x -X0..X0, y H (top row) .. 0 (bottom row)."""
    xs = np.linspace(-X0, X0, w, dtype=np.float32)[None, :].repeat(h, 0)
    ys = np.linspace(H, 0, h, dtype=np.float32)[:, None].repeat(w, 1)
    n = noise(h, w, 30, 6, 11)
    streak = np.asarray(Image.fromarray((noise(h // 8 + 2, w, 120, 3, 12) * 255).astype(np.uint8)).resize((w, h), Image.BICUBIC), np.float32) / 255
    base = 0.47 + 0.1 * (n - 0.5) - 0.08 * np.clip(streak - 0.5, 0, 1) * (ys > 1.3)
    # formwork panels with tie holes
    pu, pv = (xs + 100) % 2.4, ys % 1.2
    seams = (np.minimum(pu, 2.4 - pu) < 0.012) | (np.minimum(pv, 1.2 - pv) < 0.01)
    base = np.where(seams, base * 0.72, base)
    for hx in (0.4, 1.2, 2.0):
        for hy in (0.3, 0.9):
            base = np.where(np.hypot(pu - hx, pv - hy) < 0.025, base * 0.45, base)
    col = np.stack([base, base * 1.01, base * 1.04], -1)
    # painted lower band, a light stripe above it, hazard skirting at the bottom
    band = ys < 1.05
    col[band] = (np.stack([base, base, base], -1)[band] * np.array([0.42, 0.45, 0.5]))
    col[(ys > 1.05) & (ys < 1.16)] = np.array([0.82, 0.83, 0.82])
    sk = ys < 0.22
    col[sk] = np.where(hazard(xs, ys, 0.3)[sk][:, None], np.array([0.93, 0.7, 0.06]), np.array([0.05, 0.05, 0.05]))
    scuff = (noise(h, w, 90, 3, 13) > 0.62) & (ys < 1.05)
    col[scuff] *= 0.82
    return col


def paint_ceiling(w, h):
    xs = np.linspace(-X0, X0, w, dtype=np.float32)[None, :].repeat(h, 0)
    zs = np.linspace(ZB, ZF, h, dtype=np.float32)[:, None].repeat(w, 1)
    n = noise(h, w, 20, 5, 21)
    base = 0.42 + 0.1 * (n - 0.5)
    pu, pv = (xs + 100) % 1.2, (zs + 100) % 2.4
    seams = (np.minimum(pu, 1.2 - pu) < 0.012) | (np.minimum(pv, 2.4 - pv) < 0.012)
    base = np.where(seams, base * 0.7, base)
    return np.stack([base, base, base * 1.03], -1)


# ---------------- scene ----------------
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.engine = 'CYCLES'
scene.cycles.device = 'CPU'
scene.cycles.samples = SAMPLES
scene.cycles.max_bounces = 6
scene.cycles.diffuse_bounces = 4
scene.world = bpy.data.worlds.new('world')
scene.world.use_nodes = True
scene.world.node_tree.nodes['Background'].inputs[0].default_value = (0.004, 0.0045, 0.005, 1)


def new_image(name, w, h, data=None):
    """A float bake target, or (with data) an sRGB texture saved to disk and loaded from there."""
    if data is None:
        return bpy.data.images.new(name, w, h, float_buffer=True, alpha=False)
    path = os.path.join(WORK, name + '.png')
    save_rgb(data, path)
    img = bpy.data.images.load(path)
    img.colorspace_settings.name = 'sRGB'
    return img


def image_np(img):
    w, h = img.size
    a = np.empty(w * h * 4, np.float32)
    img.pixels.foreach_get(a)
    return a.reshape(h, w, 4)[::-1, :, :3]


def material(name, albedo_img=None, color=None, nodes_fn=None):
    m = bpy.data.materials.new(name)
    m.use_nodes = True
    nt = m.node_tree
    bsdf = nt.nodes['Principled BSDF']
    bsdf.inputs['Roughness'].default_value = 0.9
    if albedo_img is not None:
        tex = nt.nodes.new('ShaderNodeTexImage'); tex.image = albedo_img; tex.interpolation = 'Linear'
        nt.links.new(tex.outputs['Color'], bsdf.inputs['Base Color'])
    elif color is not None:
        bsdf.inputs['Base Color'].default_value = (*color, 1)
    if nodes_fn:
        nodes_fn(nt, bsdf)
    return m


def node_math(nt, op, a, b=None):
    n = nt.nodes.new('ShaderNodeMath'); n.operation = op
    for i, v in enumerate((a, b)):
        if v is None: continue
        if isinstance(v, (int, float)): n.inputs[i].default_value = v
        else: nt.links.new(v, n.inputs[i])
    return n.outputs[0]


def concrete_nodes(tint, scale=1.6, hazard_below=None):
    """Shader-node concrete, optionally with a yellow/black hazard wrap below a height (pillars)."""
    def fn(nt, bsdf):
        geo = nt.nodes.new('ShaderNodeNewGeometry')
        nz = nt.nodes.new('ShaderNodeTexNoise'); nz.inputs['Scale'].default_value = scale; nz.inputs['Detail'].default_value = 8
        nt.links.new(geo.outputs['Position'], nz.inputs['Vector'])
        ramp = nt.nodes.new('ShaderNodeValToRGB')
        ramp.color_ramp.elements[0].color = (tint[0] * 0.7, tint[1] * 0.7, tint[2] * 0.7, 1)
        ramp.color_ramp.elements[1].color = (*tint, 1)
        nt.links.new(nz.outputs['Fac'], ramp.inputs['Fac'])
        out = ramp.outputs['Color']
        if hazard_below is not None:
            sep = nt.nodes.new('ShaderNodeSeparateXYZ'); nt.links.new(geo.outputs['Position'], sep.inputs[0])
            s = node_math(nt, 'ADD', sep.outputs['X'], sep.outputs['Y'])
            s = node_math(nt, 'ADD', s, sep.outputs['Z'])
            s = node_math(nt, 'MULTIPLY', s, 1 / 0.3)
            s = node_math(nt, 'FRACT', s)
            stripe = node_math(nt, 'LESS_THAN', s, 0.5)
            mix1 = nt.nodes.new('ShaderNodeMix'); mix1.data_type = 'RGBA'
            mix1.inputs['A'].default_value = (0.004, 0.004, 0.004, 1); mix1.inputs['B'].default_value = (0.84, 0.45, 0.005, 1)
            nt.links.new(stripe, mix1.inputs['Factor'])
            low = node_math(nt, 'LESS_THAN', sep.outputs['Z'], hazard_below)
            mix2 = nt.nodes.new('ShaderNodeMix'); mix2.data_type = 'RGBA'
            nt.links.new(low, mix2.inputs['Factor']); nt.links.new(out, mix2.inputs['A']); nt.links.new(mix1.outputs['Result'], mix2.inputs['B'])
            out = mix2.outputs['Result']
        nt.links.new(out, bsdf.inputs['Base Color'])
    return fn


class Group:
    """Collects boxes and cylinders into one mesh object, each part with its material slot."""
    def __init__(self, name):
        self.name, self.bm, self.mats = name, bmesh.new(), []

    def _slot(self, mat):
        if mat not in self.mats: self.mats.append(mat)
        return self.mats.index(mat)

    def _add(self, geom_verts, mat):
        idx = self._slot(mat)
        for f in {f for v in geom_verts for f in v.link_faces}:
            f.material_index = idx

    def box(self, c, s, mat):
        """Box centred on c (three.js x,y,z) with size s."""
        r = bmesh.ops.create_cube(self.bm, size=1.0)
        bmesh.ops.transform(self.bm, verts=r['verts'], matrix=Matrix.Diagonal((s[0], s[2], s[1], 1.0)))
        bmesh.ops.translate(self.bm, verts=r['verts'], vec=tb(*c))
        self._add(r['verts'], mat)

    def pipe(self, c, length, radius, mat, axis='x', seg=12):
        r = bmesh.ops.create_cone(self.bm, cap_ends=True, segments=seg, radius1=radius, radius2=radius, depth=length)
        rot = Matrix.Rotation(math.pi / 2, 4, 'Y') if axis == 'x' else (Matrix.Rotation(math.pi / 2, 4, 'X') if axis == 'z' else Matrix.Identity(4))
        bmesh.ops.transform(self.bm, verts=r['verts'], matrix=rot)
        bmesh.ops.translate(self.bm, verts=r['verts'], vec=tb(*c))
        self._add(r['verts'], mat)

    def build(self):
        me = bpy.data.meshes.new(self.name)
        self.bm.to_mesh(me); self.bm.free()
        for m in self.mats: me.materials.append(m)
        ob = bpy.data.objects.new(self.name, me)
        scene.collection.objects.link(ob)
        return ob


def plane(name, corners, uvs, mat):
    """One quad from four three.js points and their UVs."""
    me = bpy.data.meshes.new(name)
    me.from_pydata([tb(*p) for p in corners], [], [(0, 1, 2, 3)])
    uv = me.uv_layers.new(name='UVMap')
    for i, l in enumerate(me.loops): uv.data[i].uv = uvs[l.vertex_index]
    me.materials.append(mat)
    ob = bpy.data.objects.new(name, me)
    scene.collection.objects.link(ob)
    return ob


# --- painted surfaces
FW, FH = 4096, 2048
WW, WH = 4096, 448
CW, CH = 2048, 1024
print('painting textures'); sys.stdout.flush()
floor_alb = paint_floor(FW, FH)
wall_alb = paint_wall(WW, WH)
ceil_alb = paint_ceiling(CW, CH)
m_floor = material('floor', new_image('floor_albedo', FW, FH, floor_alb))
m_wall = material('wall', new_image('wall_albedo', WW, WH, wall_alb))
m_ceil = material('ceiling', new_image('ceiling_albedo', CW, CH, ceil_alb))
# floor: image top row is the back wall (z = ZB)
floor = plane('floor', [(-X0, 0, ZF), (X0, 0, ZF), (X0, 0, ZB), (-X0, 0, ZB)], [(0, 0), (1, 0), (1, 1), (0, 1)], m_floor)
wall = plane('wall', [(-X0, 0, ZB), (X0, 0, ZB), (X0, H, ZB), (-X0, H, ZB)], [(0, 0), (1, 0), (1, 1), (0, 1)], m_wall)
ceiling = plane('ceiling', [(-X0, H, ZB), (X0, H, ZB), (X0, H, ZF), (-X0, H, ZF)], [(0, 1), (1, 1), (1, 0), (0, 0)], m_ceil)

# --- structure: pillars, beams, end walls, pipes, wheel stops, light housings
m_pillar = material('pillar', nodes_fn=concrete_nodes((0.42, 0.42, 0.43), hazard_below=1.0))
m_conc = material('concrete', nodes_fn=concrete_nodes((0.36, 0.36, 0.37)))
m_endwall = material('endwall', nodes_fn=concrete_nodes((0.3, 0.31, 0.33), scale=0.9))
m_red = material('pipe_red', color=(0.45, 0.03, 0.02))
m_grey = material('pipe_grey', color=(0.32, 0.33, 0.34))
m_yel = material('pipe_yellow', color=(0.75, 0.5, 0.02))
m_metal = material('housing', color=(0.06, 0.065, 0.07))
m_stop = material('stop', color=(0.8, 0.55, 0.02))
st = Group('struct')
for i in range(NB + 1):
    x = (i - NB / 2) * W
    st.box((x, H / 2, ZB + 0.25), (0.5, H, 0.5), m_pillar)                      # pillar against the wall
    st.box((x, H - 0.225, (ZB + 3.2) / 2), (0.4, 0.45, 3.2 - ZB), m_conc)        # beam from the wall to the cross beam
for x in (-X0 + 0.25, X0 - 0.25):
    st.box((x, H - 0.225, (ZB + 3.2) / 2), (0.5, 0.45, 3.2 - ZB), m_conc)
st.box((0, H - 0.3, 3.2), (2 * X0, 0.6, 0.45), m_conc)                           # cross beam over the lane
for sx in (-1, 1):                                                                # end walls
    st.box((sx * (X0 + 0.1), H / 2, (ZB + ZF) / 2), (0.2, H, ZF - ZB), m_endwall)
    st.box((sx * (X0 - 0.4), H / 2, 3.2), (0.6, H, 0.6), m_pillar)               # corner pillars by the lane
st.pipe((0, H - 0.55, ZB + 0.16), 2 * X0, 0.09, m_grey)
st.pipe((0, H - 0.78, ZB + 0.14), 2 * X0, 0.06, m_yel)
st.pipe((0, H - 0.12, 1.2), 2 * X0, 0.045, m_red)
st.box((0, H - 0.95, ZB + 0.12), (2 * X0, 0.05, 0.22), m_metal)                  # cable tray
for bx in BAY_X:
    st.box((bx, 0.07, ZB + 0.75), (1.7, 0.14, 0.16), m_stop)                       # wheel stop
TUBES = [(bx, -0.5) for bx in BAY_X] + [(bx, 5.6) for bx in BAY_X] + [(sx * 12.9, z) for sx in (-1, 1) for z in (-0.5, 5.6)]
for (x, z) in TUBES:
    st.box((x, H - 0.05, z), (1.75, 0.1, 0.24), m_metal)                           # light housing
struct = st.build()

# --- light tubes: emissive meshes in the GLB, area lights for the bake
m_tube = material('tube', color=(1, 1, 1))
tb_ = Group('tubes')
for (x, z) in TUBES:
    tb_.box((x, H - 0.115, z), (1.6, 0.03, 0.12), m_tube)
tubes = tb_.build()
tubes.hide_render = True        # the area lights below stand in for them while baking
for k, (x, z) in enumerate(TUBES):
    ld = bpy.data.lights.new(f'tube{k}', 'AREA')
    ld.shape = 'RECTANGLE'; ld.size = 1.6; ld.size_y = 0.12
    ld.energy = 95 if z < 0 else 70
    ld.color = (0.9, 0.96, 1.0)
    lo = bpy.data.objects.new(f'tube{k}', ld); lo.location = tb(x, H - 0.14, z)
    scene.collection.objects.link(lo)
    # some of each tube's light spills sideways and up onto the ceiling
    sp = bpy.data.lights.new(f'spill{k}', 'POINT'); sp.energy = 22; sp.shadow_soft_size = 0.3; sp.color = (0.9, 0.96, 1.0)
    so = bpy.data.objects.new(f'spill{k}', sp); so.location = tb(x, H - 0.4, z)
    scene.collection.objects.link(so)

# smart UV atlas for the structure
bpy.context.view_layer.objects.active = struct
for o in scene.objects: o.select_set(o is struct)
bpy.ops.object.mode_set(mode='EDIT')
bpy.ops.mesh.select_all(action='SELECT')
bpy.ops.uv.smart_project(angle_limit=math.radians(66), island_margin=0.004, scale_to_bounds=True)
bpy.ops.object.mode_set(mode='OBJECT')


# ---------------- bake ----------------
def bake(ob, img, pass_filter, margin):
    for m in ob.data.materials:
        nt = m.node_tree
        n = nt.nodes.get('bake') or nt.nodes.new('ShaderNodeTexImage')
        n.name = 'bake'; n.image = img
        nt.nodes.active = n
    for o in scene.objects: o.select_set(o is ob)
    bpy.context.view_layer.objects.active = ob
    bpy.ops.object.bake(type='DIFFUSE', pass_filter=pass_filter, margin=margin, use_clear=True)
    return image_np(img)


def light_bake(ob, w, h):
    print('baking light for', ob.name, w, h); sys.stdout.flush()
    img = bpy.data.images.new(ob.name + '_light', w, h, float_buffer=True, alpha=False)
    li = bake(ob, img, {'DIRECT', 'INDIRECT'}, 6)
    # a light blur hides the leftover sampling noise; lighting has no sharp detail at this scale
    return blur(np.ascontiguousarray(li), 1.2)


def blur(a, sigma):
    r = int(sigma * 3)
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma) ** 2); k /= k.sum()
    for ax in (0, 1):
        p = np.pad(a, [(r, r) if i == ax else (0, 0) for i in range(3)], mode='edge')
        a = sum(k[i] * np.take(p, range(i, i + a.shape[ax]), axis=ax) for i in range(2 * r + 1))
    return a


def upscale(a, w, h):
    return np.stack([np.asarray(Image.fromarray(a[..., c]).resize((w, h), Image.BICUBIC), np.float32) for c in range(3)], -1)


EXPOSURE = 1.25


def finish(alb_lin, light, path):
    """Colour x light, tone-mapped into an sRGB JPEG."""
    x = alb_lin * np.maximum(light, 0) * EXPOSURE
    x = x * (1 + x / 4.0) / (1 + x)          # soft shoulder (Reinhard with a white point of 2)
    save_rgb(lin_to_srgb(x), path)
    return path


lfloor = light_bake(floor, 1024, 512)
lwall = light_bake(wall, 2048, 224)
lceil = light_bake(ceiling, 512, 256)
lstruct = light_bake(struct, 1024, 1024)
print('baking structure colour'); sys.stdout.flush()
SW = 2048
salb = bake(struct, bpy.data.images.new('struct_albedo', SW, SW, float_buffer=True, alpha=False), {'COLOR'}, 8)

paths = {
    'floor': finish(srgb_to_lin(floor_alb), upscale(lfloor, FW, FH), os.path.join(WORK, 'floor.jpg')),
    'wall': finish(srgb_to_lin(wall_alb), upscale(lwall, WW, WH), os.path.join(WORK, 'wall.jpg')),
    'ceiling': finish(srgb_to_lin(ceil_alb), upscale(lceil, CW, CH), os.path.join(WORK, 'ceiling.jpg')),
    'struct': finish(salb, upscale(lstruct, SW, SW), os.path.join(WORK, 'struct.jpg')),
}
np.save(os.path.join(WORK, 'lfloor.npy'), lfloor)


# ---------------- export ----------------
def baked_material(name, path):
    m = bpy.data.materials.new('baked_' + name)
    m.use_nodes = True
    nt = m.node_tree
    for n in list(nt.nodes):
        if n.type != 'OUTPUT_MATERIAL': nt.nodes.remove(n)
    em = nt.nodes.new('ShaderNodeBsdfPrincipled')
    tex = nt.nodes.new('ShaderNodeTexImage'); tex.image = bpy.data.images.load(path)
    nt.links.new(tex.outputs['Color'], em.inputs['Base Color'])
    em.inputs['Roughness'].default_value = 1.0
    nt.links.new(em.outputs[0], nt.nodes['Material Output'].inputs[0])
    return m


for name, ob in (('floor', floor), ('wall', wall), ('ceiling', ceiling), ('struct', struct)):
    m = baked_material(name, paths[name])
    ob.data.materials.clear(); ob.data.materials.append(m)
    for p in ob.data.polygons: p.material_index = 0
tubes.hide_render = False
for o in list(scene.objects):
    if o.type == 'LIGHT': bpy.data.objects.remove(o)

for o in scene.objects: o.select_set(o.type == 'MESH')
bpy.ops.export_scene.gltf(
    filepath=os.path.abspath(OUT), export_format='GLB', use_selection=True,
    export_image_format='JPEG', export_image_quality=84, export_materials='EXPORT',
    export_yup=True, export_apply=False, export_texcoords=True, export_normals=False,
    export_lights=False, export_cameras=False)
print('wrote', os.path.abspath(OUT), os.path.getsize(OUT) // 1024, 'KB')
