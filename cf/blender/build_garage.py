"""Builds the Garage B1 bay set in Blender and exports it as a GLB with baked lighting.

Run with Blender's Python module (bpy), e.g.
    python build_garage.py --out ../public/models/garage.glb --tmp /tmp/garage-bake [--quick]

What it makes (sizes in metres, three.js axes: x right, y up, z toward the camera):
  Module    one 6 m wide parking bay: floor, back wall, ceiling, beams, light strips, pipes,
            the pillar on its left edge, bay line, wheel stop, lane dashes. The app repeats it 6x per level.
  LevelBand a white paint band on the back wall; the app tints it with the level's colour.
  EndWall   the side wall that closes a level row (mirrored by the app for the left end).
  EdgePillar the pillar and bay line on the right edge of the last bay.

Lighting is baked with Cycles into the textures (albedo x light + emission), so the phone only has to
draw unlit, textured meshes.
"""
import argparse, math, os, sys
import bpy
import numpy as np

ap = argparse.ArgumentParser()
ap.add_argument("--out", required=True)
ap.add_argument("--tmp", required=True)
ap.add_argument("--quick", action="store_true", help="low samples and sizes, for a fast look")
ap.add_argument("--style", choices=["arcade", "hazard"], default="arcade",
                help="arcade: indigo and candy colours, turntables, rounded edges. hazard: grey concrete and yellow")
args = ap.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else sys.argv[1:])
os.makedirs(args.tmp, exist_ok=True)

QUICK = args.quick
ARCADE = args.style == "arcade"

def srgb(h):
    """#RRGGBB -> linear RGB tuple, the way Blender wants colours."""
    c = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    return tuple(x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c)
ATLAS = 1024 if QUICK else 2048      # module atlas size (colour and emission)
LIGHT = 512 if QUICK else 1024       # lighting bake size (smooth, upscaled later)
END_ATLAS = 512 if QUICK else 1024
SAMPLES = 32 if QUICK else 384

W, BACK, FRONT, H = 6.0, -3.4, 18.0, 3.6   # bay width, back wall z, front edge z, ceiling height

bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.engine = "CYCLES"
scene.cycles.device = "CPU"
scene.cycles.samples = SAMPLES
scene.cycles.use_denoising = False
scene.render.bake.margin = 8

world = bpy.data.worlds.new("World"); scene.world = world
world.use_nodes = True
world.node_tree.nodes["Background"].inputs["Color"].default_value = (*(srgb("#140F33") if ARCADE else (0.012, 0.014, 0.016)), 1)

# ---------- helpers: positions are given in three.js axes and converted to Blender's ----------
def to_b(x, y, z):  # three (x, y up, z toward camera) -> Blender (x, y back, z up)
    return (x, -z, y)

def mat(name, color, rough=0.85, emit=None, strength=0.0, tex=None, stripes=((0.02, 0.02, 0.02), (0.92, 0.6, 0.0)), grain=(0.78, 1.18)):
    m = bpy.data.materials.new(name); m.use_nodes = True
    nt = m.node_tree; bsdf = nt.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (*color, 1)
    bsdf.inputs["Roughness"].default_value = rough
    if emit:
        bsdf.inputs["Emission Color"].default_value = (*emit, 1)
        bsdf.inputs["Emission Strength"].default_value = strength
    if tex == "concrete":
        coord = nt.nodes.new("ShaderNodeTexCoord")
        noise = nt.nodes.new("ShaderNodeTexNoise"); noise.inputs["Scale"].default_value = 2.2; noise.inputs["Detail"].default_value = 9
        ramp = nt.nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.elements[0].position = 0.35; ramp.color_ramp.elements[0].color = (*[c * grain[0] for c in color], 1)
        ramp.color_ramp.elements[1].position = 0.7; ramp.color_ramp.elements[1].color = (*[min(1, c * grain[1]) for c in color], 1)
        nt.links.new(coord.outputs["Object"], noise.inputs["Vector"])
        nt.links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
        nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    if tex == "hazard":
        coord = nt.nodes.new("ShaderNodeTexCoord")
        wave = nt.nodes.new("ShaderNodeTexWave"); wave.wave_type = "BANDS"; wave.bands_direction = "DIAGONAL"
        wave.inputs["Scale"].default_value = 3.2; wave.inputs["Distortion"].default_value = 0
        ramp = nt.nodes.new("ShaderNodeValToRGB"); ramp.color_ramp.interpolation = "CONSTANT"
        ramp.color_ramp.elements[0].color = (*stripes[0], 1)
        ramp.color_ramp.elements[1].position = 0.5; ramp.color_ramp.elements[1].color = (*stripes[1], 1)
        nt.links.new(coord.outputs["Object"], wave.inputs["Vector"])
        nt.links.new(wave.outputs["Fac"], ramp.inputs["Fac"])
        nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    return m

if ARCADE:
    flat = (0.93, 1.06)   # cartoon surfaces: barely any grain
    M = {
        "floor": mat("floor", srgb("#3A2F7A"), 0.6, tex="concrete", grain=flat),
        "wall": mat("wall", srgb("#5A4DC0"), tex="concrete", grain=flat),
        "wallLow": mat("wallLow", srgb("#2E2575")),
        "ceiling": mat("ceiling", srgb("#2A2168"), tex="concrete", grain=flat),
        "beam": mat("beam", srgb("#3F3592")),
        "pillar": mat("pillar", srgb("#E9E4FF")),
        "hazard": mat("hazard", srgb("#FF6FB1"), 0.6, tex="hazard", stripes=(srgb("#FF6FB1"), srgb("#FFFFFF"))),
        "yellow": mat("yellow", srgb("#B8F03C"), 0.5),          # lane dashes, wall stripe: lime
        "white": mat("white", srgb("#FFD23F"), 0.5),           # bay lines: yellow
        "band": mat("band", (0.85, 0.85, 0.85), 0.6),
        "housing": mat("housing", srgb("#120E33"), 0.5),
        "tube": mat("tube", (1, 1, 1), 0.3, emit=srgb("#FFF1FA"), strength=14),
        "red": mat("red", srgb("#FF4D4D"), 0.5),
        "steel": mat("steel", srgb("#B8F03C"), 0.45),           # conduit: lime
        "stop": mat("stop", srgb("#FF6FB1"), 0.6),              # wheel stop: pink
        "disc": mat("disc", srgb("#2C2370"), 0.5),
        "ring": mat("ring", srgb("#B8F03C"), 0.4, emit=srgb("#B8F03C"), strength=3),
    }
else:
  M = {
    "floor": mat("floor", (0.11, 0.115, 0.12), 0.7, tex="concrete"),
    "wall": mat("wall", (0.42, 0.43, 0.44), tex="concrete"),
    "wallLow": mat("wallLow", (0.07, 0.075, 0.08)),
    "ceiling": mat("ceiling", (0.3, 0.31, 0.32), tex="concrete"),
    "beam": mat("beam", (0.34, 0.35, 0.36), tex="concrete"),
    "pillar": mat("pillar", (0.5, 0.5, 0.5), tex="concrete"),
    "hazard": mat("hazard", (0.9, 0.6, 0.0), 0.6, tex="hazard"),
    "yellow": mat("yellow", (0.92, 0.62, 0.0), 0.6),
    "white": mat("white", (0.8, 0.8, 0.78), 0.6),
    "band": mat("band", (0.85, 0.85, 0.85), 0.6),
    "housing": mat("housing", (0.05, 0.05, 0.055), 0.5),
    "tube": mat("tube", (1, 1, 1), 0.3, emit=(0.92, 0.96, 1.0), strength=14),
    "red": mat("red", (0.45, 0.03, 0.02), 0.5),
    "steel": mat("steel", (0.25, 0.26, 0.27), 0.45),
    "stop": mat("stop", (0.55, 0.55, 0.53), tex="concrete"),
}

parts = []  # objects that join into the Module

def box(name, cx, cy, cz, sx, sy, sz, m, keep=True):
    bpy.ops.mesh.primitive_cube_add(size=1, location=to_b(cx, cy, cz))
    o = bpy.context.object; o.name = name
    o.scale = (sx, sz, sy)  # three sizes -> Blender axes
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    if ARCADE and min(sx, sy, sz) > 0.05:  # chunky toy-like rounded edges
        bev = o.modifiers.new("bevel", "BEVEL"); bev.width = min(0.07, 0.22 * min(sx, sy, sz)); bev.segments = 3
        bpy.ops.object.modifier_apply(modifier=bev.name)
    o.data.materials.append(m)
    if keep: parts.append(o)
    return o

def plane(name, cx, cy, cz, sx, sy, facing, m, keep=True):
    """A rectangle sx by sy, facing 'up', 'down', 'front' (+z), 'left' (-x) or 'right' (+x)."""
    bpy.ops.mesh.primitive_plane_add(size=1, location=to_b(cx, cy, cz))
    o = bpy.context.object; o.name = name
    o.scale = (sx, sy, 1)
    rot = {"up": (0, 0, 0), "down": (math.pi, 0, 0), "front": (math.pi / 2, 0, 0),
           "left": (math.pi / 2, 0, -math.pi / 2), "right": (math.pi / 2, 0, math.pi / 2)}[facing]
    o.rotation_euler = rot
    bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)
    o.data.materials.append(m)
    if keep: parts.append(o)
    return o

def settle(o):
    """Move the object's origin to the world origin, keeping the mesh where it is."""
    bpy.ops.object.select_all(action="DESELECT"); o.select_set(True); bpy.context.view_layer.objects.active = o
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    return o

def cyl(name, x0, x1, y, z, r, m):
    bpy.ops.mesh.primitive_cylinder_add(vertices=12, radius=r, depth=x1 - x0, location=to_b((x0 + x1) / 2, y, z), rotation=(0, math.pi / 2, 0))
    o = bpy.context.object; o.name = name
    bpy.ops.object.transform_apply(location=False, rotation=True, scale=True)
    o.data.materials.append(m); parts.append(o)
    return o

D = FRONT - BACK
# ---------- the bay module ----------
plane("floor", 0, 0, (BACK + FRONT) / 2, W, D, "up", M["floor"])
plane("ceiling", 0, H, (BACK + FRONT) / 2, W, D, "down", M["ceiling"])
plane("wall", 0, H / 2 + 0.55, BACK, W, H - 1.1, "front", M["wall"])
plane("wallLow", 0, 0.55, BACK, W, 1.1, "front", M["wallLow"])
box("wallStripe", 0, 1.13, BACK + 0.01, W, 0.07, 0.02, M["yellow"])
# pillar on the left edge, hazard wrap at the bottom
box("pillar", -W / 2, H / 2, BACK + 0.4, 0.6, H, 0.8, M["pillar"])
box("pillarWrap", -W / 2, 0.6, BACK + 0.4, 0.62, 1.2, 0.82, M["hazard"])
# floor paint
box("bayLine", -W / 2, 0.002, (BACK + 2.9) / 2, 0.12, 0.004, 2.9 - BACK, M["white"])
for x0 in (-2.6, -0.6, 1.4):
    box("laneDash", x0 + 0.6, 0.002, 5.2, 1.2, 0.004, 0.12, M["yellow"])
box("wheelStop", 0, 0.07, BACK + 0.65, 1.7, 0.14, 0.22, M["stop"])
# ceiling beams, light strips, pipes
for z in (-1.4, 4.2, 9.8, 15.4):
    box("beam", 0, H - 0.22, z, W, 0.44, 0.34, M["beam"])
for z in (1.3, 7.0, 12.6):
    box("housing", 0, H - 0.1, z, 2.5, 0.08, 0.26, M["housing"])
    box("tube", 0, H - 0.16, z, 2.4, 0.04, 0.14, M["tube"])
if ARCADE:  # a turntable in every bay: a painted disc and a glowing ring
    bpy.ops.mesh.primitive_cylinder_add(vertices=64, radius=2.5, depth=0.002, location=to_b(0, 0.001, 0))
    o = bpy.context.object; o.name = "disc"; o.data.materials.append(M["disc"]); parts.append(o)
    bpy.ops.mesh.primitive_torus_add(major_radius=2.55, minor_radius=0.045, major_segments=72, minor_segments=8, location=to_b(0, 0.02, 0))
    o = bpy.context.object; o.name = "ring"; o.data.materials.append(M["ring"]); parts.append(o)
cyl("sprinkler", -W / 2, W / 2, H - 0.3, BACK + 0.35, 0.05, M["red"])
cyl("conduit", -W / 2, W / 2, H - 0.42, BACK + 0.2, 0.035, M["steel"])
box("extinguisher", -W / 2 + 0.75, 1.35, BACK + 0.07, 0.32, 0.55, 0.12, M["red"])

bpy.ops.object.select_all(action="DESELECT")
for o in parts: o.select_set(True)
bpy.context.view_layer.objects.active = parts[0]
bpy.ops.object.join()
module = settle(bpy.context.object); module.name = "Module"

band = settle(plane("LevelBand", 0, 2.25, BACK + 0.012, W, 0.5, "front", M["band"], keep=False))

# ---------- end of a row (right side; the app mirrors it for the left) ----------
parts = []
X = W / 2
SIDE_Z = 3.0                       # the side wall stops where the bays end
SD = SIDE_Z - BACK
plane("sideFloor", X + 0.2, 0, (BACK + FRONT) / 2, 0.4, D, "up", M["floor"])
plane("sideCeil", X + 0.2, H, (BACK + FRONT) / 2, 0.4, D, "down", M["ceiling"])
plane("sideWall", X + 0.4, H / 2 + 0.55, (BACK + SIDE_Z) / 2, SD, H - 1.1, "left", M["wall"])
plane("sideWallLow", X + 0.4, 0.55, (BACK + SIDE_Z) / 2, SD, 1.1, "left", M["wallLow"])
box("sideWallEnd", X + 0.55, H / 2, SIDE_Z, 0.3, H, 0.3, M["pillar"])
box("sideWrap", X + 0.55, 0.6, SIDE_Z, 0.32, 1.2, 0.32, M["hazard"])
plane("cornerWall", X + 0.2, H / 2, BACK, 0.4, H, "front", M["wall"])
bpy.ops.object.select_all(action="DESELECT")
for o in parts: o.select_set(True)
bpy.context.view_layer.objects.active = parts[0]
bpy.ops.object.join()
endwall = settle(bpy.context.object); endwall.name = "EndWall"

parts = []
box("pillar", X, H / 2, BACK + 0.4, 0.6, H, 0.8, M["pillar"])
box("pillarWrap", X, 0.6, BACK + 0.4, 0.62, 1.2, 0.82, M["hazard"])
box("bayLine", X, 0.002, (BACK + 2.9) / 2, 0.12, 0.004, 2.9 - BACK, M["white"])
bpy.ops.object.select_all(action="DESELECT")
for o in parts: o.select_set(True)
bpy.context.view_layer.objects.active = parts[0]
bpy.ops.object.join()
edge = settle(bpy.context.object); edge.name = "EdgePillar"

# ---------- context: neighbouring bays and lamps, so light and shadow come from a whole row ----------
context = []
for k in (-2, -1, 1, 2):
    for src in (module, band):
        c = src.copy(); c.data = src.data; c.location.x += k * W
        scene.collection.objects.link(c); context.append(c)
# move the real end pieces next to the module so they are lit as the end of a row would be
endwall.location.x = 2 * W; edge.location.x = 2 * W
for k in range(-2, 3):
    for z in (1.3, 7.0, 12.6):
        ld = bpy.data.lights.new("strip", "AREA"); ld.shape = "RECTANGLE"; ld.size = 2.4; ld.size_y = 0.3
        ld.energy = 420; ld.color = (1.0, 0.93, 0.98) if ARCADE else (0.93, 0.96, 1.0)
        lo = bpy.data.objects.new("strip", ld); lo.location = to_b(k * W, H - 0.2, z)
        scene.collection.objects.link(lo)

# ---------- UVs ----------
def unwrap(objs, margin):
    bpy.ops.object.select_all(action="DESELECT")
    for o in objs:
        o.select_set(True)
        while o.data.uv_layers: o.data.uv_layers.remove(o.data.uv_layers[0])
        o.data.uv_layers.new(name="bake")
    bpy.context.view_layer.objects.active = objs[0]
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.smart_project(angle_limit=math.radians(60), island_margin=margin, scale_to_bounds=True)
    bpy.ops.object.mode_set(mode="OBJECT")

unwrap([module, band], 0.004)
unwrap([endwall, edge], 0.01)

# ---------- baking ----------
def bake_set(objs, name, size, kind, light_size):
    """Bake colour, lighting and emission for objs into one atlas and return it as a float array (H, W, 3)."""
    out = {}
    for pass_name, res in (("color", size), ("light", light_size), ("emit", size)):
        img = bpy.data.images.new(f"{name}_{pass_name}", res, res, float_buffer=True)
        for o in objs:
            for m in o.data.materials:
                nt = m.node_tree
                n = nt.nodes.get("bake_target") or nt.nodes.new("ShaderNodeTexImage")
                n.name = "bake_target"; n.image = img; nt.nodes.active = n
        bpy.ops.object.select_all(action="DESELECT")
        for o in objs: o.select_set(True)
        bpy.context.view_layer.objects.active = objs[0]
        if pass_name == "color":
            scene.cycles.samples = 1
            bpy.ops.object.bake(type="DIFFUSE", pass_filter={"COLOR"}, margin=8)
        elif pass_name == "light":
            scene.cycles.samples = SAMPLES
            bpy.ops.object.bake(type="DIFFUSE", pass_filter={"DIRECT", "INDIRECT"}, margin=8)
        else:
            scene.cycles.samples = 1
            bpy.ops.object.bake(type="EMIT", margin=8)
        px = np.empty(res * res * 4, dtype=np.float32); img.pixels.foreach_get(px)
        out[pass_name] = px.reshape(res, res, 4)[::-1, :, :3]  # Blender stores rows bottom-up
        print(f"baked {name} {pass_name} {res}px", flush=True)
    return out

def combine(b, path, k=None, exposure_target=0.09 if ARCADE else 0.13):
    from PIL import Image
    size = b["color"].shape[0]
    # smooth the lighting a little (noise) and bring it up to the colour atlas size
    light = b["light"]
    for _ in range(2):  # small box blur, twice: takes the edge off Cycles noise
        p = np.pad(light, ((1, 1), (1, 1), (0, 0)), mode="edge")
        light = sum(p[dy:dy + light.shape[0], dx:dx + light.shape[1]] for dy in range(3) for dx in range(3)) / 9.0
    chans = []
    for c in range(3):
        im = Image.fromarray(np.ascontiguousarray(light[:, :, c], dtype=np.float32), mode="F")
        chans.append(np.asarray(im.resize((size, size), Image.BILINEAR)))
    light = np.stack(chans, axis=2)
    lit = b["color"] * light
    used = lit[(b["color"].sum(axis=2) > 0.01)]
    if k is None:  # set the exposure from the bay module; the end pieces reuse it so they match
        k = exposure_target / max(1e-4, float(np.median(used.mean(axis=1))))
    x = lit * k + b["emit"] * 0.08
    x = 1.0 - np.exp(-x * 1.35)                     # soft shoulder instead of hard clipping
    x = np.where(x <= 0.0031308, x * 12.92, 1.055 * np.power(np.clip(x, 0, 1), 1 / 2.4) - 0.055)  # linear -> sRGB
    Image.fromarray((np.clip(x, 0, 1) * 255 + 0.5).astype(np.uint8)).save(path, quality=88)
    print("wrote", path, "exposure", round(k, 3), flush=True)
    return k

bake_set_mod = bake_set([module, band], "module", ATLAS, "module", LIGHT)
k = combine(bake_set_mod, os.path.join(args.tmp, "module.jpg"))
bake_set_end = bake_set([endwall, edge], "end", END_ATLAS, "end", END_ATLAS // 2)
combine(bake_set_end, os.path.join(args.tmp, "end.jpg"), k)

# ---------- swap to simple textured materials and export ----------
def textured(name, path):
    m = bpy.data.materials.new(name); m.use_nodes = True
    nt = m.node_tree; bsdf = nt.nodes["Principled BSDF"]
    t = nt.nodes.new("ShaderNodeTexImage"); t.image = bpy.data.images.load(path)
    nt.links.new(t.outputs["Color"], bsdf.inputs["Base Color"])
    bsdf.inputs["Roughness"].default_value = 1
    return m

mm = textured("garage_module", os.path.join(args.tmp, "module.jpg"))
me = textured("garage_end", os.path.join(args.tmp, "end.jpg"))
for o, m in ((module, mm), (band, mm), (endwall, me), (edge, me)):
    o.data.materials.clear(); o.data.materials.append(m)
endwall.location.x = 0; edge.location.x = 0
for o in context: bpy.data.objects.remove(o)
for o in list(scene.objects):
    if o.type == "LIGHT": bpy.data.objects.remove(o)

bpy.ops.object.select_all(action="DESELECT")
for o in (module, band, endwall, edge): o.select_set(True)
bpy.context.view_layer.objects.active = module
bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
bpy.ops.export_scene.gltf(
    filepath=os.path.abspath(args.out), export_format="GLB", use_selection=True,
    export_image_format="JPEG", export_jpeg_quality=86,
    export_draco_mesh_compression_enable=True, export_draco_mesh_compression_level=7,
    export_materials="EXPORT", export_normals=False, export_texcoords=True,
)
print("exported", args.out, os.path.getsize(args.out), "bytes")
