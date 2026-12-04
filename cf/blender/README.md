# Garage model

`build_garage.py` builds the garage bay set in Blender and exports `public/models/garage.glb`,
with lighting baked into the textures (Cycles). It needs Blender's Python module:

```bash
python3.11 -m venv venv && ./venv/bin/pip install bpy pillow
./venv/bin/python build_garage.py --out ../public/models/garage.glb --tmp /tmp/garage-bake
```

Add `--quick` for a fast low-quality bake while experimenting. `--style arcade` (the default) gives the
indigo garage with candy colours, rounded edges and a glowing turntable in every bay; `--style hazard` gives
the earlier grey concrete garage with yellow hazard stripes. After a new export, bump the
`?v=` on `models/garage.glb` in `public/index.html` so phones fetch the new model.
