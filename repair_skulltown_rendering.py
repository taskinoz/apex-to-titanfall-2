"""Stage Skulltown's material, pool and shadow repairs against the standalone beta.

Point APEX_PORT_WORK at the retained new-arena-ports workspace with the beta's
bake and merged RePak project. Run with the project's Python 3.12 runtime.
"""
import argparse
import json
import shutil
import struct
import sys
from pathlib import Path

from new_arena_ports import CONFIG, ROOT, WORK, folder

sys.path.insert(0, str(ROOT/'tools/lighting-python'))
import numpy as np

from add_csm_props import ENV, NODE, SKY_PROP
from add_stock_props import sprp
from build_composite_map import DT
from compact_preview_bsp import compact
from extract_native_material import NativePak
from fix_overflow_overlays import native_names
from rebake_native_prop_shadows import caster_triangles, rebake
from repair_preview_index_padding import read_lumps
from rescale_world_uvs import densities

MAP = 'mp_skulltown'
VERSION = '0.1.3'
POOL = 'waterpool_04'
WORLD_NONCASTERS = CONFIG['skulltown']['non_shadow_materials']
TERRAIN = {'sand_desert_02_wld', 'sand_desert_02_grass_green_wild_01_bm_wld',
           'rock_white_tiling_01_sand_desert_02_bm_wld'}
MESH = '<I3H6b2h2BHI'
SHADOW_MESH = '<2I2h'


def world_changes(lumps, previous):
    positions = np.frombuffer(lumps[0x7c], '<f4').reshape(-1, 3)
    indices = np.frombuffer(lumps[0x7e], '<u2').copy().reshape(-1, 3)
    triangles = np.memmap(previous/'bake-triangles.bin', '<f4', 'r').reshape(-1, 3, 3)
    mask = np.fromfile(previous/'bake-casters.bin', 'u1').astype(bool)
    scene = json.loads((folder('skulltown')/'scene.json').read_text())
    material = np.repeat(list(scene['materials']), list(scene['materials'].values()))
    world_mask = mask[:len(material)]
    casting = triangles[:len(material)][world_mask]
    remove = np.isin(material, WORLD_NONCASTERS)
    excluded = remove[world_mask]
    first = 0
    for base, count, opaque, _ in struct.iter_unpack(SHADOW_MESH, lumps[0x7f]):
        faces = indices[first:first+count]
        original = casting[first:first+count]
        decoded = positions[base+faces.astype('i8')]
        if not opaque or not (np.array_equal(decoded[:, 0], original[:, 0])
                              and np.array_equal(decoded.sum(1, dtype='f8'), original.sum(1, dtype='f8'))):
            raise ValueError('Runtime shadow meshes do not match the bake input')
        drop = excluded[first:first+count]
        faces[drop] = faces[drop, :1]
        first += count
    if first != len(casting) or first != len(indices):
        raise ValueError('Shadow mesh coverage differs from the bake input')
    world_mask[remove] = False

    sky = caster_triangles('skulltown', only_model=SKY_PROP)
    prop_triangles = triangles[len(material):]
    if len(sky):
        keys = lambda a: np.ascontiguousarray(a, '<f4').reshape(-1, 9).view('V36').ravel()
        prop_drop = np.isin(keys(prop_triangles), keys(sky))
        if int(prop_drop.sum()) != len(sky):
            raise ValueError('Sky prop triangles do not match the bake input')
        mask[len(material):][prop_drop] = False
    return {0x7e: indices.tobytes()}, mask, int(excluded.sum()), len(sky)


def csm_changes(bsp, lumps):
    names, props = sprp(bsp)
    base = (struct.unpack_from('<I', lumps[0x7b], 8)[0]+63) & ~63
    refs = np.frombuffer(lumps[0x64], '<u2')
    if any(i < base or i >= base+len(props) for i in refs):
        raise ValueError('Expected only static prop IDs in the CSM tree')
    keep = np.ones(len(refs), bool)
    for at, ref in enumerate(refs):
        mdl = names[struct.unpack_from('<H', props[int(ref)-base], 28)[0]]
        keep[at] = Path(mdl).stem.lower() != SKY_PROP
    if keep.all():
        raise ValueError('Expected the sky-room prop in the beta CSM references')
    prefix = np.r_[0, np.cumsum(keep)]
    nodes, envs = [], []
    for record in struct.iter_unpack(NODE, lumps[0x63]):
        node = list(record)
        start, direct, total = node[-1], node[4], node[5]
        node[4] = prefix[start+direct]-prefix[start]
        node[5] = prefix[start+total]-prefix[start]
        node[-1] = prefix[start]
        nodes.append(struct.pack(NODE, *node))
    for record in struct.iter_unpack(ENV, lumps[5]):
        env = list(record)
        env[1], env[4] = prefix[env[1]], prefix[env[4]]
        envs.append(struct.pack(ENV, *env))
    return {0x63: b''.join(nodes), 0x64: refs[keep].tobytes(), 5: b''.join(envs)}, int((~keep).sum())


def draw_changes(lumps):
    records = np.frombuffer(lumps[0x49], DT).copy()
    measured = densities(lumps)
    scaled = {}
    for name in sorted(TERRAIN):
        indices, units = measured[name]
        if units >= 8:
            raise ValueError(f'Unexpected UV density for {name}: {units}')
        records['uv'][indices] *= units/256
        scaled[name] = dict(previous_units=units, units=256, vertices=len(indices))
    return {0x49: records.tobytes()}, scaled


def pool_lighting(lumps):
    """Give the shaded pool a small sky-light floor, as in the Firing Range water pass."""
    from apply_baked_lighting import encode_rgbm
    from rebake_native_prop_shadows import decode_rgbm

    names = native_names(lumps)
    sorts = list(struct.iter_unpack('<3hHI', lumps[0x52]))
    vertices = np.frombuffer(lumps[0x49], DT)
    sizes = [s[1:] for s in struct.iter_unpack('<I2H', lumps[0x53])]
    offsets = np.r_[0, np.cumsum([w*h*8 for w, h in sizes])]
    lighting = bytearray(lumps[0x62])
    charts = set()
    for mesh in struct.iter_unpack(MESH, lumps[0x50]):
        sort = sorts[mesh[-2]]
        if names[sort[0]] != POOL:
            continue
        w, h = sizes[sort[1]]
        ix = np.frombuffer(lumps[0x4f], '<u2', mesh[1]*3, 2*mesh[0]).astype('i8')+sort[-1]
        tiles = (vertices['light'][ix, :2] * (w, h)).astype(int)//4
        charts.update((sort[1], x, y) for x, y in tiles)
    if len(charts) != 2:
        raise ValueError('Expected two separate 4x4 pool lightmap charts')
    for page, x, y in sorted(charts):
        w, h = sizes[page]
        rgbm = np.ndarray((h, w, 4), 'u1', buffer=lighting, offset=int(offsets[page]))
        tile = rgbm[y*4:y*4+4, x*4:x*4+4]
        tile[:] = encode_rgbm(np.maximum(decode_rgbm(tile), [.17, .21, .24]))
    return lighting


def materials(target, project=None):
    from recover_arena_atmosphere import NativeMaterials
    from recover_shared_materials import SLOTS

    source = WORK/'level-paks'/MAP/'merged'
    project = project or target.parent/'level-pack-project'
    project.mkdir()
    shutil.copytree(source/'assets', project/'assets')
    manifest = json.loads((source/'build.json').read_text())
    manifest.update(assetsDir=str((project/'assets').resolve()), outputDir=str((project/'build').resolve()))
    builder = NativeMaterials(project, 'skulltown', manifest)
    pool_path = f'material/world/skulltown/{POOL}_wld.rpak'
    pool_json = (builder.assets/pool_path).with_suffix('.json')
    albedo = json.loads(pool_json.read_text())['$textures']['0']
    water, constants = builder.material(0xeb406521a867045b)
    opaque, _ = builder.material(0x7193aff894c20c14)
    water.update(blendStates=opaque['blendStates'], blendStateMask=opaque['blendStateMask'])
    constants = bytearray(constants)
    struct.pack_into('<f', constants, 108, 1)
    textures = {'0': albedo}
    waves = WORK/'native-atmosphere/legion/exported_files/materials/water_wild_01_opaque'
    for slots, filename, encoding in (
        (('1', '15'), 'water_wild_01_opaque_nml', 'BC5_UNORM'),
        (('2',), '100_gloss_flat_gls', 'BC4_UNORM'),
        (('3',), '25_spec_flat_spc', 'BC7_UNORM'),
        (('18', '19'), 'water_distortion_02_nml', 'BC5_UNORM'),
    ):
        texture = builder.data_texture('pool_'+filename, waves/(filename+'.dds'), encoding)
        textures.update(dict.fromkeys(slots, texture))
    colpass = f'material/world/skulltown/{POOL}_colpass_wld.rpak'
    child, child_constants = builder.material(int(opaque['$colpassMaterial'], 16))
    builder.write(colpass, f'world/skulltown/{POOL}_colpass', child, child_constants, textures)
    builder.write(pool_path, f'world/skulltown/{POOL}', water, constants, textures, colpass=colpass)

    recovered, unresolved = {}, set()
    exports = folder('skulltown')/'shared-export/exported_files/material'
    legacy = folder('party-crasher')/'legion/exported_files/materials'
    props = builder.assets/'material/models/apex/skulltown'
    bindings = {}
    for path in sorted(props.glob('*.json')):
        spec = json.loads(path.read_text())
        texture_slots = spec.get('$textures', {})
        if not texture_slots.get('0', '').endswith('/neutral_albedo.rpak'):
            continue
        name = spec['name'].rsplit('/', 1)[-1]
        if name not in bindings:
            files = {}
            # Apex's shader suffix can change between packs without changing the albedo.
            aliases = (name, name.removesuffix('_avt') if name.endswith('_avt') else f'{name}_avt')
            source_albedo = next((p for base in aliases for shader in ('rgdp', 'wldc', 'sknp')
                                  if (p := exports/f'{base}_{shader}'/f'{base}_col.dds').is_file()), None)
            for semantic, slot, label in SLOTS:
                if source_albedo is None:
                    base = f'{name}_colpass'
                    candidate = legacy/base/f'{base}_{label}Texture.dds'
                else:
                    candidate = source_albedo.with_name(source_albedo.stem.removesuffix('_col')+semantic+'.dds')
                if not candidate.is_file():
                    continue
                if slot == '1':
                    dst = builder.data_texture(f'prop_{name}_{label}', candidate, 'BC5_UNORM')
                else:
                    dst = builder.texture(f'prop_{name}_{label}', source=candidate)
                files[slot] = dst
            bindings[name] = files
        if '0' not in bindings[name]:
            unresolved.add(name)
            continue
        texture_slots.update(bindings[name])
        path.write_text(json.dumps(spec, indent=2))
        recovered[name] = sorted(bindings[name])
    builder.finish(manifest)
    original = target/'paks'/f'{MAP}.rpak'
    built = project/'build'/original.name
    ids = lambda path: {(a['guid'], a['type']) for a in NativePak(path).assets}
    if ids(original)-ids(built):
        raise ValueError('Rebuilt pack is missing beta asset IDs')
    built.replace(original)
    return dict(pool_shader='Gauntlet water_wild_02, opaque campaign color pass',
                prop_materials=recovered, unresolved_prop_materials=sorted(unresolved))


def write_version(target):
    mod = target/'mod.json'
    metadata = json.loads(mod.read_text(encoding='utf-8-sig'))
    metadata['Version'] = VERSION
    mod.write_text(json.dumps(metadata, indent=2)+'\n', encoding='utf-8')
    readme = target/'README.md'
    readme.write_text(
        f'# Skulltown {VERSION} local candidate for Northstar\n\n'
        'Replace the existing ArenaSkulltown folder with this one and keep ApexMaps.UI 0.3.0 installed.\n\n'
        'This build repairs terrain UVs, restores available prop textures, animates the pool surface, '
        'and removes the skyline projection and sky-room prop from the shadow casters. '
        'The pool uses an opaque campaign water pass.\n',
        encoding='utf-8',
    )


def repair(source, target, work):
    target.mkdir(parents=True)
    shutil.copytree(source, target, dirs_exist_ok=True)
    bsp = target/'mod/maps'/f'{MAP}.bsp'
    previous = folder('skulltown')/'native-prop-bake'
    lumps = read_lumps(bsp, range(128))
    changes, scaled = draw_changes(lumps)
    shadow, mask, world_removed, baked_props = world_changes(lumps, previous)
    csm, prop_refs = csm_changes(bsp, lumps)
    temp = bsp.with_suffix('.repair.bsp')
    compact(bsp, temp, {**changes, **shadow, **csm})
    temp.replace(bsp)
    del lumps, changes, shadow, csm
    rebake('skulltown', target, previous=previous, work=work, caster_mask=mask)
    lighting = pool_lighting(read_lumps(bsp, (2, 0x2b, 0x2c, 0x49, 0x4f, 0x50, 0x52, 0x53, 0x62)))
    compact(bsp, temp, {0x62: lighting})
    temp.replace(bsp)
    report = dict(terrain=scaled, removed_world_shadow_triangles=world_removed,
                  removed_baked_sky_prop_triangles=baked_props, removed_sky_prop_refs=prop_refs,
                  **materials(target))
    write_version(target)
    (target/'render-repair.json').write_text(json.dumps(report, indent=2)+'\n')
    print(json.dumps(report, indent=2), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('target', type=Path)
    parser.add_argument('--work', type=Path, default=WORK/'skulltown-render-repair')
    args = parser.parse_args()
    repair(args.source, args.target, args.work)
