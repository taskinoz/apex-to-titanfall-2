"""Build the Skulltown 0.1.5 candidate from the released 0.1.4 package.

`pack` rebuilds the resident level pack from a project recovered by
reconstruct_resident_project.py. `package` stages the mod, moves the pool into
the transparent range, restores the skyline, applies the bake_port_bounce.cpp
output and copies that pack in. Neither command edits the 0.1.4 package.
"""
import argparse
import json
from pathlib import Path
import shutil
import struct
import subprocess

from PIL import Image

import repair_skulltown_followup as repair
from extract_native_material import NativePak
from restore_skulltown_skyline import emissive_materials, restore, restore_world, world_material

SKYLINE = 'texture/skulltown/skyline_projection.rpak'
SKYLINE_GAIN = 1.2
POOL_TINT, POOL_OPACITY, POOL_SPEC = 3., .6, 90


def pack(args):
    assets = args.project/'assets'
    files = emissive_materials(NativePak(args.common), assets, SKYLINE, SKYLINE_GAIN)
    files += world_material(assets, SKYLINE, SKYLINE_GAIN)
    folder = assets/'texture/skulltown'
    png = folder/'pool_water_spec.png'
    Image.new('RGBA', (32, 32), (POOL_SPEC,)*3+(255,)).save(png)
    subprocess.run([str(args.texconv), '-nologo', '-y', '-m', '0', '-f', 'BC7_UNORM', '-dx10', '-o', str(folder), str(png)],
                   check=True, capture_output=True)
    png.unlink()
    for name in ('waterpool_04', 'waterpool_04_colpass'):
        path = assets/f'material/world/skulltown/{name}_wld.json'
        spec = json.loads(path.read_text())
        spec['$textures']['3'] = 'texture/skulltown/pool_water_spec.rpak'
        # Campaign water blending; opaque depth passes would hide the bed.
        spec.update(blendStates=['0xF0138286', '0xF0138286', '0xF0008286', '0x138286']+['0x0']*4, blendStateMask='0x5',
                    depthStencilFlags='0x7', glueFlags='0x72000002', **{f'$depth{k}Material': '0x0' for k in ('Shadow', 'Prepass', 'VSM')})
        constants = bytearray(path.with_suffix('.uber').read_bytes())
        struct.pack_into('<4f', constants, 96, POOL_TINT, POOL_TINT, POOL_TINT, POOL_OPACITY)
        for target, payload in ((path, json.dumps(spec, indent=2).encode()), (path.with_suffix('.uber'), bytes(constants))):
            target.unlink()  # detach hardlinks
            target.write_bytes(payload)
    texture = {'_type': 'txtr', '_path': 'texture/skulltown/pool_water_spec.rpak', '$disableStreaming': True}
    manifest = json.loads((args.project/'build.json').read_text())
    replaced = {f['_path'] for f in files} | {texture['_path']}
    kept = [f for f in manifest['files'] if f['_path'] not in replaced]
    at = next(i for i, f in enumerate(kept) if f['_type'] == 'matl')
    manifest['files'] = kept[:at]+[texture]+kept[at:]+files
    (args.project/'build.json').write_text(json.dumps(manifest, indent=2))
    with (args.project/'build-followup.log').open('w') as log:
        subprocess.run([str(args.repak), str(args.project/'build.json')], stdout=log, stderr=subprocess.STDOUT, check=True)


def package(args):
    repair.stage(args.source, args.target)
    result = dict(pool=repair.apply_pool(args.target),
                  world=restore_world(args.target, args.workspace/'skulltown/mp_skulltown.bsp'))
    skyline = restore(args.target, args.workspace, args.work, args.compiler)
    (args.target/'skyline-repair.json').unlink()
    result['skyline'] = dict(placements=len(skyline['placements']))
    result['lighting'] = repair.apply_bounce(args.target, args.workspace, args.terms)
    level = args.target/'paks/mp_skulltown.rpak'
    level.unlink()  # detach the hardlink before replacing
    shutil.copy2(args.project/'build/mp_skulltown.rpak', level)
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)
    for function, keys in ((pack, ('project', 'common', 'texconv', 'repak')),
                           (package, ('source', 'target', 'workspace', 'work', 'project', 'terms', 'compiler'))):
        command = commands.add_parser(function.__name__)
        command.set_defaults(run=function)
        for key in keys:
            command.add_argument('--'+key, required=True, type=Path)
    arguments = parser.parse_args()
    arguments.run(arguments)
