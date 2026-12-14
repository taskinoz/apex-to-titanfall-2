"""Stage Skulltown 0.1.4 from the tested 0.1.3 package and its RePak project."""
import argparse
import hashlib
import json
import shutil
import struct
import subprocess
from pathlib import Path

from repair_skulltown_rendering import MAP, MESH, DT, ROOT, folder

import numpy as np
from scipy.spatial import cKDTree
from apply_baked_lighting import encode_rgbm
from apply_layer_blends import NATIVE_BM, NATIVE_BM_COLPASS, embed_shaderset
from bake_terrain_transitions import save_mips
from compact_preview_bsp import compact
from extract_native_material import NativePak
from fix_overflow_overlays import native_names
from PIL import Image
from rebake_native_prop_shadows import decode_rgbm
from rebake_sun import rtl_views
from repair_preview_index_padding import read_lumps
from rescale_world_uvs import densities

SAND = 'sand_desert_02_wld'
GRASS_SAND = 'sand_desert_02_grass_green_wild_01_bm_wld'
BLENDS = ('sand_desert_02_dirt_desert_05_bm_wld', 'rock_white_tiling_01_sand_desert_02_bm_wld')
TRANSITIONS = {
    BLENDS[0]: ((SAND, GRASS_SAND), SAND),
    BLENDS[1]: ((BLENDS[0],), BLENDS[0]),
    GRASS_SAND: ((BLENDS[0],), SAND),
}
PANELS = ('live_fire_col20_pan_12', 'live_fire_col20_pan_14', 'live_fire_col20_corner_white')
GRATE = 'metal_grate_stretched01_white_avt'


def mesh_ranges(lumps):
    names = native_names(lumps)
    sorts = list(struct.iter_unpack('<3hHI', lumps[0x52]))
    for mesh in struct.iter_unpack(MESH, lumps[0x50]):
        sort = sorts[mesh[-2]]
        yield names[sort[0]], mesh[0], mesh[1], sort[-1]


def index_data(lumps, backup):
    restored = np.frombuffer(lumps[0x4f], '<u2').copy()
    original = np.frombuffer(backup[0x4f], '<u2')
    reference = {(first, count, base) for name, first, count, base in mesh_ranges(backup) if name == 'sky'}
    count_fixed = 0
    for name, first, count, base in mesh_ranges(lumps):
        if name != 'sky':
            continue
        if (first, count, base) not in reference:
            raise ValueError('Source sky mesh layout has changed')
        span = slice(first, first+3*count)
        dest = restored[span].reshape(-1, 3)
        src = original[span].reshape(-1, 3)
        collapsed = np.all(dest == dest[:, :1], axis=1)
        if not np.array_equal(dest[~collapsed], src[~collapsed]):
            raise ValueError('Source sky indices differ on visible triangles')
        dest[collapsed] = src[collapsed]
        count_fixed += int(collapsed.sum())
    return restored.tobytes(), count_fixed


def surface_data(lumps):
    records = np.frombuffer(lumps[0x49], DT).copy()
    positions = np.frombuffer(lumps[3], '<f4').reshape(-1, 3)
    normals = np.frombuffer(lumps[0x1e], '<f4').reshape(-1, 3)
    indices = np.frombuffer(lumps[0x4f], '<u2')
    selected = {name: [] for name in (SAND, *TRANSITIONS)}
    for name, first, count, base in mesh_ranges(lumps):
        if name in selected:
            selected[name].append(indices[first:first+3*count].astype('i8')+base)
    index = {n: np.unique(np.concatenate(v)) for n, v in selected.items() if v}
    points = {n: positions[records['pi'][ix]] for n, ix in index.items()}
    blended = {}
    for name, (adjacent, _) in TRANSITIONS.items():
        ix = index[name]
        neighbors = np.concatenate([points[n] for n in adjacent])
        distance, _ = cKDTree(neighbors).query(points[name])
        weight = np.clip(1-distance/176, 0, 1)
        weight *= np.clip((normals[records['ni'][ix], 2]-.15)/.45, 0, 1)
        records['color'][ix, 3] = np.rint(255*weight).astype('u1')
        # Both sides sample the shared sand at the same world position.
        records['uv'][ix] = points[name][:, :2]/256
        blended[name] = int((weight>0).sum())
    panel_scales = {}
    measured = densities(lumps)
    for name in PANELS:
        ix, units = measured[name]
        scale = max(1., units/640)
        records['uv'][ix] *= scale
        panel_scales[name] = round(scale, 3)
    return records.tobytes(), blended, panel_scales


def fill_lighting(lumps):
    sizes = [row[1:] for row in struct.iter_unpack('<I2H', lumps[0x53])]
    sunlight = rtl_views(bytearray(lumps[0x69]), sizes)
    lighting = bytearray(lumps[0x62])
    floor = np.array([.155, .167, .183])
    offset, lifted = 0, 0
    for (w, h), sun in zip(sizes, sunlight):
        sky = np.ndarray((h, w, 4), 'u1', buffer=lighting, offset=offset)
        selected = (sun[..., 0] < 32) & np.any(sky[..., :3], axis=2)
        current = decode_rgbm(sky[selected])
        changed = np.any(current < floor, axis=1)
        current[changed] = np.maximum(current[changed], floor)
        sky[selected] = encode_rgbm(current)
        lifted += int(changed.sum())
        offset += w*h*8
    probes = np.frombuffer(lumps[0x65], dtype=[('sh', '<i2', 16), ('tail', 'V16')]).copy()
    dc = probes['sh'][:, [3, 7, 11]]
    probes['sh'][:, [3, 7, 11]] = np.maximum(dc, np.rint(8192*floor).astype('<i2'))
    return {0x62: lighting, 0x65: probes.tobytes()}, lifted, int(np.any(dc < 8192*floor, axis=1).sum())


def polish_materials(source, project, pak):
    shutil.copytree(source/'assets', project/'assets')
    assets = project/'assets'
    manifest = json.loads((source/'build.json').read_text())
    manifest.update(assetsDir=str(assets.resolve()), outputDir=str((project/'build').resolve()))
    manifest_path = project/'build.json'

    def material(name, child=False):
        suffix = '_colpass' if child else ''
        return assets/f'material/world/skulltown/{name}{suffix}_wld.json'

    for child in (False, True):
        path = material(GRATE, child)
        spec = json.loads(path.read_text())
        spec['rasterizerFlags'] = '0x2'
        path.write_text(json.dumps(spec, indent=2))
        weathered = json.loads(material('concrete_wall_dirty_02', child).read_text())['$textures']
        for name in PANELS[:2]:
            path = material(name, child)
            spec = json.loads(path.read_text())
            spec['$textures'].update({slot: weathered[slot] for slot in ('0', '1', '2', '3')
                                      if slot in weathered})
            path.write_text(json.dumps(spec, indent=2))

    stock = NativePak(ROOT/'inputs/tf2-rpak-work/coliseum.raw.rpak')
    shader = embed_shaderset('skulltown', assets)
    mask = 'texture/skulltown/terrain_seam_mask.rpak'
    flat = 'texture/skulltown/terrain_seam_normal.rpak'
    for name, pixel in ((mask, (255, 255, 255, 255)), (flat, (128, 128, 255, 255))):
        save_mips(Image.new('RGBA', (4, 4), pixel), (assets/name).with_suffix('.dds'))
    files = {f['_path']: f for f in manifest['files']}
    files[shader] = dict(_type='shds', _path=shader)
    for name in (mask, flat):
        files[name] = {'_type': 'txtr', '_path': name, '$disableStreaming': True}
    layers = {name: json.loads(material(layer).read_text())['$textures']
              for name, (_, layer) in TRANSITIONS.items()}
    for child, guid in ((True, NATIVE_BM_COLPASS), (False, NATIVE_BM)):
        template, constants = stock.material(next(a for a in stock.assets if a['guid'] == guid))
        buffer = bytearray(constants)
        struct.pack_into('<4f', buffer, 92, 0., 1., 1., 1.)
        for name in TRANSITIONS:
            path = material(name, child)
            existing = json.loads(path.read_text())
            # Keep the level pack's established depth material GUIDs.
            spec = {**existing, **template, 'shaderSet': shader, 'name': existing['name']}
            for field in ('$depthShadowMaterial', '$depthPrepassMaterial', '$depthVSMMaterial', '$colpassMaterial'):
                spec[field] = existing[field]
            spec['blendStates'] = (template['blendStates']+['0x0']*8)[:8]
            tex = dict(existing['$textures'])
            tex.update({'15': flat, '22': mask, **{str(i+23): layers[name][str(i)] for i in range(4)}})
            spec['$textures'] = tex
            path.write_text(json.dumps(spec, indent=2))
            path.with_suffix('.uber').write_bytes(buffer)
    manifest['files'] = sorted(files.values(), key=lambda row: {'shds': 0, 'txtr': 1}.get(row['_type'], 2))
    manifest_path.write_text(json.dumps(manifest, indent=2))
    with (project/'build.log').open('w') as log:
        subprocess.run([str(ROOT/'tools/repak/RePak.exe'), str(manifest_path.resolve())],
                       stdout=log, stderr=subprocess.STDOUT, check=True)
    output = project/'build'/pak.name
    ids = lambda path: {(a['guid'], a['type']) for a in NativePak(path).assets}
    if ids(pak)-ids(output):
        raise ValueError('Polished pack lost assets')
    shutil.copy2(output, pak)


def polish(source, target, project):
    shutil.copytree(source, target)
    bsp = target/'mod/maps'/f'{MAP}.bsp'
    lumps = read_lumps(bsp, (2, 3, 0x1e, 0x2b, 0x2c, 0x49, 0x4f, 0x50, 0x52, 0x53, 0x62, 0x65, 0x69))
    backup = read_lumps(folder('skulltown')/'before-layer-blend'/bsp.name, (2, 0x2b, 0x2c, 0x4f, 0x50, 0x52))
    indices, sky = index_data(lumps, backup)
    vertices, blends, panels = surface_data(lumps)
    lighting, luxels, probes = fill_lighting(lumps)
    result = dict(restored_sky_triangles=sky, blend_vertices=blends, panel_uv_scales=panels,
                  lifted_lightmap_texels=luxels, lifted_character_probes=probes, two_sided_deck=GRATE)
    print(json.dumps(result, indent=2), flush=True)
    del lumps, backup
    temp = bsp.with_suffix('.polish.bsp')
    compact(bsp, temp, {0x49: vertices, 0x4f: indices, **lighting})
    temp.replace(bsp)
    polish_materials(project, target.parent/'polish-project', target/'paks'/f'{MAP}.rpak')
    metadata = json.loads((target/'mod.json').read_text())
    metadata['Version'] = '0.1.4'
    (target/'mod.json').write_text(json.dumps(metadata, indent=2)+'\n')
    (target/'README.md').write_text('# Skulltown 0.1.4 preview\n\nRequires ApexMaps.UI 0.3.0. '
                                  'Replace the old ArenaSkulltown folder in your Northstar profile.\n')
    status_path = target/'build-status.json'
    if status_path.exists():
        status = json.loads(status_path.read_text())
        digest = hashlib.sha256(bsp.read_bytes()).hexdigest()
        status.update(version='0.1.4', client_verified=False, release_ready=False,
                      bsp_sha256=digest,
                      lighting='Ambient-floor adjustment; no bounced GI', polish=result)
        # Earlier-version native checks do not certify a freshly generated BSP.
        status.pop('native_validation', None)
        status.pop('build', None)
        status_path.write_text(json.dumps(status, indent=2)+'\n')
    (target/'polish.json').write_text(json.dumps(result, indent=2)+'\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('source', 'target', 'project'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    polish(args.source, args.target, args.project)
