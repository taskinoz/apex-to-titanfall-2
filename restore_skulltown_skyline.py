"""Bake the recovered source cube projection into per-placement static-model UVs.

This approximates the missing Apex projection shader with the resident TF2 emissive
static-prop shader. The authored models, placement transforms and collision are retained.
"""
import argparse
import json
import math
from pathlib import Path
import shutil
import struct
import subprocess

import numpy as np
from PIL import Image

from compact_preview_bsp import compact
from extract_native_material import NativePak
from repair_skulltown_followup import read_lumps, rewrite

SURFACE = 'models/apex/skulltown/skyline_projection'
MODELS = {'fs_modular_curved_skulltown', 'fs_modular_straight_01_skulltown',
          'fs_modular_straight_03_skulltown', 'fs_modular_straight_04_skulltown',
          'fs_modular_single_skulltown', 'fs_modular_half_skulltown'}


# Centre of the wall ring at eye height; the source shader is view dependent,
# so the static projection is exact from here and drifts towards the walls.
CENTRE = np.array((-2150., -1400., 150.))
# Cube face -> signed (u, v) axes, matching the D3D lookup the source uses.
FACES = (((2, -1), (1, -1)), ((2, 1), (1, -1)), ((0, 1), (2, 1)),
         ((0, 1), (2, -1)), ((0, 1), (1, -1)), ((0, -1), (1, -1)))


def face_of(direction):
    axis = int(np.argmax(np.abs(direction)))
    return axis*2+int(direction[axis] < 0)


def face_uv(direction, face):
    major = max(abs(direction[face//2]), 1e-8)
    u, v = (direction[axis]*sign/major for axis, sign in FACES[face])
    # Two-pixel gutter inset protects the atlas borders at full resolution.
    u, v = np.clip((np.array((u, v))+1)/2, 2/1024, 1-2/1024)
    return (face % 3+u)/3, (face//3+v)/2


def cube_uv(direction):
    face = face_of(direction)
    return face, face_uv(direction, face)


def matrix(angles):
    p, y, r = map(math.radians, angles)
    cp, sp, cy, sy, cr, sr = math.cos(p), math.sin(p), math.cos(y), math.sin(y), math.cos(r), math.sin(r)
    return np.array(((cy*cp, cy*sp*sr-sy*cr, cy*sp*cr+sy*sr),
                     (sy*cp, sy*sp*sr+cy*cr, sy*sp*cr-cy*sr),
                     (-sp, cp*sr, cp*cr)))


def parse_smd(path):
    lines = path.read_text().splitlines()
    first = lines.index('triangles')+1
    result = []
    while lines[first] != 'end':
        result.append((lines[first], np.array([list(map(float, row.split()[1:9])) for row in lines[first+1:first+4]])))
        first += 4
    return result


# Planes separating the six cube faces.
PLANES = [np.array(n, 'f8') for n in ((1, 1, 0), (1, -1, 0), (1, 0, 1), (1, 0, -1), (0, 1, 1), (0, 1, -1))]


def split_on(poly, directions, plane):
    """Cut a convex polygon by a plane through the projection centre."""
    side = [float(d @ plane) for d in directions]
    halves = ([], [])
    for i, (vertex, direction, s) in enumerate(zip(poly, directions, side)):
        j = (i+1) % len(poly)
        if s >= -1e-6:
            halves[0].append((vertex, direction))
        if s <= 1e-6:
            halves[1].append((vertex, direction))
        if (s > 1e-6 and side[j] < -1e-6) or (s < -1e-6 and side[j] > 1e-6):
            t = s/(s-side[j])
            cut = (vertex+(poly[j]-vertex)*t, direction+(directions[j]-direction)*t)
            halves[0].append(cut)
            halves[1].append(cut)
    return [h for h in halves if len(h) >= 3]


def refine(rows, directions, face, depth=0):
    """Split edges whose linear UVs miss the projected midpoint.

    Every decision uses only the edge itself, so neighbours agree on shared
    edges and no T-junction cracks appear.
    """
    pairs = ((0, 1), (1, 2), (2, 0))
    middle = {}
    for a, b in pairs:
        ua, ub = np.array(face_uv(directions[a], face)), np.array(face_uv(directions[b], face))
        um = np.array(face_uv((directions[a]+directions[b])/2, face))
        if depth < 6 and np.abs((um-(ua+ub)/2)*(3072, 2048)).max() > 4:
            middle[a, b] = ((rows[a]+rows[b])/2, (directions[a]+directions[b])/2)
    if not middle:
        return [(rows, directions)]
    ring = []
    for a, b in pairs:
        ring.append((rows[a], directions[a]))
        if (a, b) in middle:
            ring.append(middle[a, b])
    # Corner cutting keeps all original and split edges on the boundary.
    result = []
    while len(ring) > 3:
        lengths = [np.linalg.norm(ring[i-1][1]-ring[(i+1) % len(ring)][1]) for i in range(len(ring))]
        areas = [np.linalg.norm(np.cross(ring[i][1]-ring[i-1][1], ring[(i+1) % len(ring)][1]-ring[i][1])) for i in range(len(ring))]
        i = min((i for i in range(len(ring)) if areas[i] > 1e-6), key=lambda i: lengths[i])
        result.append((ring[i-1], ring[i], ring[(i+1) % len(ring)]))
        ring.pop(i)
    result.append(tuple(ring))
    output = []
    for tri in result:
        output += refine([v for v, _ in tri], [d for _, d in tri], face, depth+1)
    return output


def project_triangle(triangle, rotation, origin, scale):
    local = np.column_stack((-triangle[:, 1], triangle[:, 0], triangle[:, 2]))
    world = local @ rotation.T * scale+origin-CENTRE
    polygons = [list(zip(triangle, world))]
    for plane in PLANES:
        polygons = [piece for poly in polygons
                    for piece in split_on([v for v, _ in poly], [d for _, d in poly], plane)]
    result = []
    for poly in polygons:
        face = face_of(np.mean([d for _, d in poly], 0))
        for i in range(1, len(poly)-1):
            corners = (poly[0], poly[i], poly[i+1])
            for rows, directions in refine([v for v, _ in corners], [d for _, d in corners], face):
                output = np.array(rows)
                for k, direction in enumerate(directions):
                    u, v = face_uv(direction, face)
                    output[k, 6:8] = u, 1-v  # SMD compiler flips V.
                output[:, 3:6] /= np.maximum(np.linalg.norm(output[:, 3:6], axis=1, keepdims=True), 1e-10)
                result.append(output)
    return result


def emissive_materials(common, assets, texture, gain=1.0):
    """Draw the skyline as emission through the resident static-prop shaders.

    The vista sky shader has a different vertex contract from static props and
    crashes the prepass. These shader sets are always resident in common.rpak.
    """
    neutral = {k: f'texture/skulltown/neutral_{n}.rpak' for k, n in (('0', 'spec'), ('1', 'normal'), ('2', 'gloss'), ('3', 'spec'))}
    files = []
    for kind, parent, child in (('fix', 0xb45fecbf1a3ef88f, 0x8b72fb3fdfeb653f),
                                ('skn', 0x1f0b362e7097eaa3, 0xf6b826c7f7e95b4f)):
        colpass = f'material/{SURFACE}_colpass_{kind}.rpak'
        for suffix, guid in (('_colpass', child), ('', parent)):
            spec, constants = common.material(next(a for a in common.assets if a['guid'] == guid))
            constants = bytearray(constants)
            if len(constants) != 224:
                raise ValueError('Unexpected emissive material contract')
            struct.pack_into('<3f', constants, 96, 0, 0, 0)  # albedo tint
            struct.pack_into('<3f', constants, 160, gain, gain, gain)  # emissive tint
            spec = dict(spec, name=SURFACE+suffix, shaderType=kind, width=3072, height=2048, surfaceProp='default',
                        blendStates=spec['blendStates']+['0x0']*4)
            spec['$textures'] = dict(neutral, **{'4': texture})
            if not suffix:
                spec['$colpassMaterial'] = colpass
            path = f'material/{SURFACE}{suffix}_{kind}.rpak'
            dest = (assets/path).with_suffix('.json')
            dest.parent.mkdir(parents=True, exist_ok=True)
            for target, payload in ((dest, json.dumps(spec, indent=2).encode()), (dest.with_suffix('.uber'), bytes(constants))):
                target.unlink(missing_ok=True)  # detach hardlinks
                target.write_bytes(payload)
            files.append(dict(_type='matl', _path=path))
    return files


def build_materials(work, cube_directory, common, repak, texconv):
    assets = work/'assets'
    texture = 'texture/skulltown/skyline_projection.rpak'
    target = (assets/texture).with_suffix('.dds')
    target.parent.mkdir(parents=True, exist_ok=True)
    atlas = Image.new('RGBA', (3072, 2048))
    for face in range(6):
        image = Image.open(cube_directory/f'0xD2AFC2386013AC7B_{face:03}.png').convert('RGBA')
        atlas.paste(image.resize((1024, 1024), Image.Resampling.LANCZOS), (face % 3*1024, face//3*1024))
    atlas.save(target.with_suffix('.png'))
    subprocess.run([str(texconv), '-nologo', '-y', '-m', '0', '-f', 'BC7_UNORM_SRGB', '-dx10',
                    '-o', str(target.parent), str(target.with_suffix('.png'))], check=True, capture_output=True)
    files = [dict(_type='txtr', _path=texture, **{'$disableStreaming': True})]
    files += emissive_materials(NativePak(common), assets, texture)
    manifest = dict(version=7, name='skulltown_skyline', keepDevOnly=True, assetsDir=str(assets.resolve()),
                    outputDir=str((work/'build').resolve()), compressLevel=0, hasDynamicLibrary=False, files=files)
    (work/'build.json').write_text(json.dumps(manifest, indent=2))
    with (work/'build.log').open('w') as log:
        subprocess.run([str(repak), str((work/'build.json').resolve())], stdout=log, stderr=subprocess.STDOUT, check=True)
    # Add these assets to the level pack's project (reconstruct_resident_project
    # --additions): custom level packs load by path, so bare-name Postload rules
    # never fire, and RePak must rebuild the dependency records.


# World materials whose triangles the native-prop pass collapsed without a
# native replacement: the north and south walls and their panel edges.
WORLD_SKY = 'freedm_cubemap_skulltown'
WORLD_EDGE = 'ascent_test_colors_01'
WORLD_FRAME = ('0xcc8b317c2431d', '0x420811c163146')  # rails along the panels' ends


def world_material(assets, texture, gain=1.0):
    """Give the world skyline surface the port's existing emissive world shader."""
    folder = assets/'material/world/skulltown'
    neutral = {k: f'texture/skulltown/neutral_{n}.rpak' for k, n in
               (('0', 'spec'), ('1', 'normal'), ('2', 'gloss'), ('3', 'spec'), ('11', 'ao'))}
    files = []
    for suffix in ('_colpass', ''):
        spec = json.loads((folder/f'construction_light_01{suffix}_wld.json').read_text())
        constants = bytearray((folder/f'construction_light_01{suffix}_wld.uber').read_bytes())
        struct.pack_into('<3f', constants, 96, 0, 0, 0)
        struct.pack_into('<3f', constants, 160, gain, gain, gain)
        name = f'{WORLD_SKY}{suffix}'
        spec.update(name=f'world/skulltown/{name}', width=3072, height=2048)
        spec['$textures'] = dict(neutral, **{'4': texture})
        if not suffix:
            spec['$colpassMaterial'] = f'material/world/skulltown/{WORLD_SKY}_colpass_wld.rpak'
        dest = folder/f'{name}_wld.json'
        for target, payload in ((dest, json.dumps(spec, indent=2).encode()), (dest.with_suffix('.uber'), bytes(constants))):
            target.unlink(missing_ok=True)
            target.write_bytes(payload)
        files.append(dict(_type='matl', _path=f'material/world/skulltown/{name}_wld.rpak'))
    return files


def mesh_table(lumps):
    """Yield (material, first index, triangles, base vertex) for world meshes."""
    sorts = list(struct.iter_unpack('<3hHI', lumps[82]))
    for mesh in struct.iter_unpack('<I3H6b2h2BHI', lumps[80]):
        sort = sorts[mesh[-2]]
        index = struct.unpack_from('<I', lumps[2], sort[0]*36+12)[0]
        offset = struct.unpack_from('<I', lumps[44], index*4)[0]
        name = lumps[43][offset:lumps[43].index(0, offset)].decode().replace('\\', '/').rsplit('/', 1)[-1]
        yield name, mesh[0], mesh[1], sort[4]


def restore_world(package, original, materials=(WORLD_SKY, WORLD_EDGE, *WORLD_FRAME)):
    """Uncollapse the world skyline and project the cube onto its vertices."""
    bsp = package/'mod/maps/mp_skulltown.bsp'
    wanted = (2, 3, 43, 44, 73, 79, 80, 82)
    lumps, source = read_lumps(bsp, wanted), read_lumps(original, wanted)
    indices = np.frombuffer(lumps[79], '<u2').copy()
    reference = np.frombuffer(source[79], '<u2')
    known = set(mesh_table(source))
    vertices = np.frombuffer(lumps[73], 'u1').reshape(-1, 44).copy()
    positions = np.frombuffer(lumps[3], '<f4').reshape(-1, 3)
    restored, seams = dict.fromkeys(materials, 0), 0
    for name, first, count, base in mesh_table(lumps):
        if name not in materials:
            continue
        if (name, first, count, base) not in known:
            raise ValueError('World skyline mesh layout has changed')
        span = slice(first, first+3*count)
        current, faces = indices[span].reshape(-1, 3), reference[span].reshape(-1, 3)
        collapsed = np.all(current == current[:, :1], axis=1)
        if not np.array_equal(current[~collapsed], faces[~collapsed]):
            raise ValueError('Visible world skyline triangles differ from the source')
        restored[name] += int(collapsed.sum())
        indices[span] = reference[span]
        if name != WORLD_SKY:
            continue
        for face in faces.astype('i8')+base:
            directions = positions[vertices[face, :4].copy().view('<u4')[:, 0]]-CENTRE
            side = face_of(directions.mean(0))
            # The few corner triangles on a cube seam clamp to one face.
            seams += any(face_of(d) != side for d in directions)
            for vertex, direction in zip(face, directions):
                vertices[vertex, 8:16] = np.frombuffer(struct.pack('<2f', *face_uv(direction, side)), 'u1')
    rewrite(bsp, {73: vertices.tobytes(), 79: indices.tobytes()})
    return dict(restored, seam_triangles=seams)


# North corner panels the port dropped as out of region. Their geometry joins a
# neighbouring placement's model, so no static-prop records are added.
CURVE = 'fs_modular_curved_skulltown'
CORNERS = (((-9263.6, 9257.1), 90., (-11160, 4992, 3088)), ((4956.3, 9257.1), 0., (6852, 4991, 3084)))
CORNER_HEIGHTS = (596.49, 3084.49, 5572.)


def corner_rows(rows, angle, xy, scale, host_rotation, host_origin, host_scale):
    """World-place corner panels and express them in the host model's SMD space."""
    rotation = matrix((0, angle, 0))
    for z in CORNER_HEIGHTS:
        for material, triangle in rows:
            output = triangle.copy()
            local = np.column_stack((-triangle[:, 1], triangle[:, 0], triangle[:, 2]))
            normal = np.column_stack((-triangle[:, 4], triangle[:, 3], triangle[:, 5]))
            world = local @ rotation.T * scale+np.array((*xy, z))
            back = (world-host_origin) @ host_rotation / host_scale
            turned = normal @ rotation.T @ host_rotation
            output[:, :3] = np.column_stack((back[:, 1], -back[:, 0], back[:, 2]))
            output[:, 3:6] = np.column_stack((turned[:, 1], -turned[:, 0], turned[:, 2]))
            yield material, output, world


def restore(package, workspace, work, compiler):
    bsp = package/'mod/maps/mp_skulltown.bsp'
    with bsp.open('rb') as stream:
        header = bytearray(stream.read(2064))
        offset, size = struct.unpack_from('<2I', header, 16+35*16)
        stream.seek(offset)
        game = stream.read(size)
    if struct.unpack_from('<I', game)[0] != 1:
        raise ValueError('Expected one static-prop game entry')
    ident, flags, version, pointer, length = struct.unpack_from('<4sHHII', game, 4)
    if ident != b'prps' or version != 13:
        raise ValueError('Expected sprp v13')
    payload = game[pointer-offset:pointer-offset+length]
    model_count = struct.unpack_from('<I', payload)[0]
    names = [payload[4+i*128:4+(i+1)*128].split(b'\0')[0].decode() for i in range(model_count)]
    cursor = 4+128*model_count
    count, a, b = struct.unpack_from('<3I', payload, cursor)
    records = [bytearray(payload[cursor+12+i*64:cursor+12+(i+1)*64]) for i in range(count)]
    trailer = payload[cursor+12+count*64:]
    cache, changed, widened = {}, [], {}
    for index, record in enumerate(records):
        model = Path(names[struct.unpack_from('<H', record, 28)[0]]).stem
        if model not in MODELS:
            continue
        rows = cache.setdefault(model, parse_smd(workspace/f'skulltown/native-props/models/{model}/lod0.smd'))
        transform = struct.unpack_from('<7f', record)
        origin, angles, scale = np.array(transform[:3]), transform[3:6], transform[6]
        rotation = matrix(angles)
        folder = work/f'models/skyline_{index}'
        folder.mkdir(parents=True, exist_ok=True)
        lines = ['version 1', 'nodes', '0 "static_prop" -1', 'end', 'skeleton', 'time 0', '0 0 0 0 0 0 0', 'end', 'triangles']
        sky_triangles = 0
        extra, reach = [], []
        for xy, angle, host in CORNERS:
            if np.abs(origin-host).max() < 4:
                curve = cache.setdefault(CURVE, parse_smd(workspace/f'skulltown/native-props/models/{CURVE}/lod0.smd'))
                for material, triangle, world in corner_rows(curve, angle, xy, scale, rotation, origin, scale):
                    extra.append((material, triangle))
                    reach.append(world)
        for material, triangle in rows+extra:
            sky = material.endswith('/freedm_cubemap_skulltown')
            triangles = project_triangle(triangle, rotation, origin, scale) if sky else [triangle]
            for tri in triangles:
                lines.append(SURFACE if sky else material)
                lines.extend('0 '+' '.join(f'{v:.8f}' for v in vertex)+' 1 0 1' for vertex in tri)
                sky_triangles += int(sky)
        lines.append('end')
        (folder/'model.smd').write_text('\n'.join(lines)+'\n')
        name = f'models/apex/skulltown/skyline_{index}.mdl'
        (folder/'model.qc').write_text(f'$modelname "{name.removeprefix("models/")}"\n$cdmaterials ""\n$body body "model.smd"\n$staticprop\n$surfaceprop default\n$sequence idle "model.smd"\n')
        dest = package/'mod'/name
        dest.parent.mkdir(parents=True, exist_ok=True)
        with (folder/'compile.log').open('w') as log:
            subprocess.run([str(compiler), '-o', str(dest), str(folder/'model.qc')], stdout=log, stderr=subprocess.STDOUT, check=True)
        names.append(name)
        struct.pack_into('<H', record, 28, len(names)-1)
        if reach:
            widened[index] = (np.concatenate(reach).min(0), np.concatenate(reach).max(0))
        changed.append(dict(prop=index, original_model=model, model=name, projected_triangles=sky_triangles))
    if len(changed) != 53 or len(widened) != len(CORNERS):
        raise ValueError('Unexpected skyline placement count')
    rebuilt = struct.pack('<I', len(names))+b''.join(n.encode().ljust(128, b'\0') for n in names)
    rebuilt += struct.pack('<3I', count, a, b)+b''.join(records)+trailer
    temp = bsp.with_suffix('.skyline.bsp')
    shutil.copy2(bsp, temp)
    with temp.open('r+b') as stream:
        stream.seek(0, 2)
        stream.write(bytes((-stream.tell()) % 16))
        new_offset = stream.tell()
        new_game = struct.pack('<I4sHHII', 1, ident, flags, version, new_offset+20, len(rebuilt))+rebuilt
        stream.write(new_game)
        struct.pack_into('<2I', header, 16+35*16, new_offset, len(new_game))
        stream.seek(0)
        stream.write(header)
    temp.replace(bsp)
    # Widen the hosts' cull bounds; prop references start after the aligned meshes.
    lumps = read_lumps(bsp, (120, 121, 123))
    refs = np.frombuffer(lumps[120], '<u2')
    bounds = np.frombuffer(lumps[121], '<f4').reshape(-1, 8).copy()
    first = (struct.unpack_from('<I', lumps[123], 8)[0]+63) & ~63
    for prop, (low, high) in widened.items():
        hits = np.flatnonzero(refs == first+prop)
        if len(hits) != 1:
            raise ValueError('Expected one visibility reference per host prop')
        bounds[hits[0], :3] = np.minimum(bounds[hits[0], :3], low-8)
        bounds[hits[0], 4:7] = np.maximum(bounds[hits[0], 4:7], high+8)
    # The normal compactor can now relocate the fully valid appended directory.
    compact(bsp, temp, {121: bounds.tobytes()})
    temp.replace(bsp)
    report = dict(placements=changed, projection_origin=CENTRE.tolist(), source_cube='0xD2AFC2386013AC7B',
                  method='Per-placement cube-to-atlas UV projection and resident emissive static-prop shader',
                  limitations='Static centre projection of a view-dependent source shader; no Apex shader port')
    (package/'skyline-repair.json').write_text(json.dumps(report, indent=2)+'\n')
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('package', 'workspace', 'work', 'cube_directory', 'common', 'repak', 'texconv', 'compiler'):
        parser.add_argument('--'+key.replace('_', '-'), required=True, type=Path)
    args = parser.parse_args()
    args.work.mkdir(parents=True, exist_ok=False)
    build_materials(args.work, args.cube_directory, args.common, args.repak, args.texconv)
    print('World triangles:', restore_world(args.package, args.workspace/'skulltown/mp_skulltown.bsp'))
    print('Projected placements:', len(restore(args.package, args.workspace, args.work, args.compiler)['placements']))
