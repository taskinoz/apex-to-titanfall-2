"""Stage bounded post-release repairs without duplicating a material asset tree.

The input package and transferred workspace are immutable. Only generated RPak
and BSP outputs are detached from hardlinks before edits.
"""
import json
import os
from pathlib import Path
import shutil
import struct

from compact_preview_bsp import compact


def stage(source, target):
    source, target = Path(source).resolve(), Path(target).resolve()
    if target.exists() or target == source or source in target.parents:
        raise ValueError('Candidate must be a new directory outside the source')
    volume = target.parent
    while not volume.exists():
        volume = volume.parent
    if shutil.disk_usage(volume).free < 4*1024**3:
        raise ValueError('Need at least 4 GiB free for detached map outputs')
    for path in source.rglob('*'):
        if not path.is_file():
            continue
        dest = target/path.relative_to(source)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if path.suffix.lower() in ('.mdl', '.rpak', '.bsp', '.stbsp'):
            try:
                os.link(path, dest)
                continue
            except OSError:
                pass
        shutil.copy2(path, dest)


def read_lumps(bsp, wanted):
    with Path(bsp).open('rb') as stream:
        header = stream.read(2064)
        lumps = {}
        for index in wanted:
            offset, size = struct.unpack_from('<2I', header, 16+index*16)
            stream.seek(offset)
            lumps[index] = stream.read(size)
    return lumps


def rewrite(bsp, changes):
    """Write to a new file and swap it in, so a hardlinked source is untouched."""
    temp = Path(bsp).with_suffix('.followup.bsp')
    compact(bsp, temp, changes)
    temp.replace(bsp)


def move_to_transparent(lumps, name):
    """Move one opaque world mesh into the transparent draw range.

    LEVEL_INFO holds the first decal, transparent and sky mesh; the engine only
    blends meshes inside that range, so a translucent flag alone is not enough.
    """
    names = []
    texdata = bytearray(lumps[2])
    for at in range(0, len(texdata), 36):
        index = struct.unpack_from('<I', texdata, at+12)[0]
        offset = struct.unpack_from('<I', lumps[44], index*4)[0]
        full = lumps[43][offset:lumps[43].index(0, offset)].decode().replace('\\', '/')
        names.append(full.rsplit('/', 1)[-1])
    sorts = list(struct.iter_unpack('<3hHI', lumps[82]))
    meshes = [bytes(lumps[80][i:i+28]) for i in range(0, len(lumps[80]), 28)]
    bounds = [bytes(lumps[81][i:i+32]) for i in range(0, len(lumps[81]), 32)]
    info = list(struct.unpack('<4I3f', lumps[123]))

    def owner(mesh):
        return sorts[struct.unpack_from('<H', mesh, 22)[0]][0]

    found = [i for i, mesh in enumerate(meshes) if names[owner(mesh)] == name]
    if len(found) != 1 or info[0] != info[1] or found[0] >= info[0] or len(meshes) != len(bounds):
        raise ValueError('Unexpected mesh layout')
    old, new = found[0], info[0]-1
    mesh = bytearray(meshes.pop(old))
    struct.pack_into('<I', mesh, 24, struct.unpack_from('<I', mesh, 24)[0] | 0x10)
    flags = owner(mesh)*36+32
    struct.pack_into('<I', texdata, flags, struct.unpack_from('<I', texdata, flags)[0] | 0x10)
    meshes.insert(new, bytes(mesh))
    bounds.insert(new, bounds.pop(old))
    info[0] = info[1] = new
    refs = struct.unpack(f'<{len(lumps[120])//2}H', lumps[120])
    refs = [new if r == old else r-1 if old < r <= new else r for r in refs]
    if sorted(r for r in refs if r < len(meshes)) != list(range(len(meshes))):
        raise ValueError('Mesh references are not a permutation')
    return {2: bytes(texdata), 80: b''.join(meshes), 81: b''.join(bounds),
            120: struct.pack(f'<{len(refs)}H', *refs), 123: struct.pack('<4I3f', *info)}, dict(old=old, new=new)


def apply_pool(package):
    bsp = Path(package)/'mod/maps/mp_skulltown.bsp'
    changes, report = move_to_transparent(read_lumps(bsp, (2, 43, 44, 80, 81, 82, 120, 123)), 'waterpool_04')
    rewrite(bsp, changes)
    return report


# Linear RGB of an unoccluded sky dome and of the sun on a facing surface, in
# lightmap units, from the source light_environment (_light 255 237 215 701 and
# _ambient 68 133 195 918). The sky is dimmed and desaturated; FILL stands in for
# further bounces in enclosed streets and was calibrated in game.
SKY = (.44, .53, .66)
SUN = (2.75, 2.34, 1.90)
FILL = (.13, .13, .13)


def apply_bounce(package, workspace, terms_file):
    """Add baked sky light and bounce to the flat 0.1.4 shade floor."""
    import numpy as np
    workspace = Path(workspace)
    bsp = Path(package)/'mod/maps/mp_skulltown.bsp'
    cfg = json.loads((workspace/'skulltown/bake.json').read_text())
    width, height, pages, count = (cfg[k] for k in ('width', 'height', 'pages', 'triangles'))
    job_type = np.dtype([('p', '<f4', (3, 3)), ('n', '<f4', (3, 3)),
                         ('uv', '<f4', (3, 2)), ('page', '<i4')])
    jobs = np.fromfile(workspace/'skulltown/bake-jobs.bin', job_type)
    lumps = read_lumps(bsp, (98, 101))
    probes = np.frombuffer(lumps[101], dtype=[('sh', '<i2', 16), ('tail', 'V16')]).copy()
    values = np.fromfile(terms_file, '<f4').reshape(-1, 2, 3)
    if len(jobs) != count or len(values) != count*16+len(probes) or len(lumps[98]) != pages*width*height*8:
        raise ValueError('Bake and native lighting counts differ')
    if not np.isfinite(values).all() or values.min() < 0:
        raise ValueError('Invalid indirect-light bake')

    def light(terms):
        return terms[..., 0, :]*np.array(SKY)+terms[..., 1, :]*np.array(SUN)+np.array(FILL)

    sky = np.frombuffer(lumps[98], 'u1').reshape(pages, 2, height, width, 4).copy()
    # Every receiver owns a unique four-by-four chart, gutters included.
    tile = np.floor(jobs['uv'].min(axis=1)/4).astype('i8')*4
    page = jobs['page'].astype('i8')
    if np.any(page < 0) or np.any(page >= pages) or np.any(tile < 0) or np.any(tile[:, 0]+4 > width) or np.any(tile[:, 1]+4 > height):
        raise ValueError('Receiver chart outside native pages')
    if len(np.unique(page*width*height+tile[:, 1]*width+tile[:, 0])) != count:
        raise ValueError('Receiver charts overlap')
    # The sky dome's charts are photographic and never relit.
    receives, first = np.ones(count, bool), 0
    for name, total in json.loads((workspace/'skulltown/scene.json').read_text())['materials'].items():
        receives[first:first+total] = name != 'sky'
        first += total
    if first != count:
        raise ValueError('Scene materials do not cover the receivers')
    brighter = 0
    for dy in range(4):
        for dx in range(4):
            texel = sky[page, 0, tile[:, 1]+dy, tile[:, 0]+dx]
            encoded = texel.astype('f8')/255
            extra = light(values[dy*4+dx:count*16:16])*receives[:, None]
            rgb = encoded[:, :3]*(encoded[:, 3:]*3.984375+.015625)+extra
            selected = extra.max(axis=1) > 0
            brighter += int(selected.sum())
            rgb = rgb[selected]
            alpha = np.clip(np.ceil((rgb.max(axis=1)-.015625)/3.984375*255), 0, 255).astype('u1')
            scale = alpha.astype('f8')/255*3.984375+.015625
            sky[page[selected], 0, tile[selected, 1]+dy, tile[selected, 0]+dx] = np.column_stack(
                (np.rint(np.clip(rgb/scale[:, None], 0, 1)*255).astype('u1'), alpha))
    probe_light = light(values[count*16:])
    for channel, coefficient in enumerate((3, 7, 11)):
        result = probes['sh'][:, coefficient].astype('i4')+np.rint(probe_light[:, channel]*8192).astype('i4')
        probes['sh'][:, coefficient] = np.clip(result, -32768, 32767).astype('<i2')
    rewrite(bsp, {98: sky.tobytes(), 101: probes.tobytes()})
    return dict(receiver_charts=count, texels_brightened=brighter, probes=len(probes),
                sky=SKY, sun=SUN, fill=FILL,
                texel_light_percentiles=np.percentile(light(values[:count*16:97]), [5, 25, 50, 75, 95], axis=0).round(3).tolist(),
                probe_light_percentiles=np.percentile(probe_light, [5, 25, 50, 75, 95], axis=0).round(3).tolist(),
                method='Sky visibility and two diffuse bounces, 40 cosine rays per texel, 320 rays per probe',
                limitations='Average material albedos, opaque cutouts, props bounce a constant; the existing flat floor is retained underneath')
