"""Apply bake_port_bounce terms to a candidate's ambient lightmaps and probes."""

import argparse
import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory

import numpy as np

from apply_baked_lighting import encode_rgbm
from build_composite_map import DT
from compact_preview_bsp import compact
from rebake_native_prop_shadows import JOB, decode_rgbm
from repair_preview_index_padding import read_lumps


def matching_receivers(bsp, jobs, chart_keys, width, height, pages):
    """Find old charts whose current drawn triangles still have the baked vertices."""
    lumps = read_lumps(bsp, (3, 0x49, 0x4f, 0x50, 0x52))
    positions = np.frombuffer(lumps[3], '<f4').reshape(-1, 3)
    vertices = np.frombuffer(lumps[0x49], DT)
    indices = np.frombuffer(lumps[0x4f], '<u2')
    sorts = list(struct.iter_unpack('<3hHI', lumps[0x52]))
    columns = width // 4
    charts_per_page = columns * (height // 4)
    keys_to_job = np.full(pages * charts_per_page, -1, dtype='i4')
    keys_to_job[chart_keys] = np.arange(len(jobs), dtype='i4')
    matches = np.zeros(len(jobs), bool)
    for mesh in struct.iter_unpack('<I3H6b2h2BHI', lumps[0x50]):
        first, count = mesh[:2]
        _, page, _, _, base = sorts[mesh[-2]]
        if not 0 <= page < pages:
            continue
        ix = indices[first:first + count * 3].astype('u4').reshape(-1, 3) + base
        uv = vertices['light'][ix, :2] * [width, height]
        x, y = (np.floor(uv.min(axis=1) / 4).astype('i8') * 4).T
        valid = (x >= 0) & (x < width) & (y >= 0) & (y < height)
        job_ids = keys_to_job[page * charts_per_page + y[valid] // 4 * columns + x[valid] // 4]
        active = job_ids >= 0
        ids = job_ids[active]
        expected = jobs['p'][ids]
        actual = positions[vertices['pi'][ix[valid][active]]]
        # Draw index order may differ from the bake winding.
        deltas = np.abs(actual[:, :, None, :] - expected[:, None, :, :])
        uv_deltas = np.abs(uv[valid][active, :, None, :] - jobs['uv'][ids, None, :, :])
        near = np.all(deltas <= .02, axis=-1) & np.all(uv_deltas <= .02, axis=-1)
        matches[ids] = near.any(axis=1).all(axis=1) & near.any(axis=2).all(axis=1)
    return matches


def apply(source, output, scene, terms_path, sky_color, sun_color, receiver_scene=None):
    if source.resolve() == output.resolve() or output.exists():
        raise ValueError('Output must be a new BSP')
    cfg = json.loads((scene / 'bake.json').read_text())
    width, height, pages, count = (cfg[key] for key in ('width', 'height', 'pages', 'triangles'))
    jobs = np.fromfile(scene / 'bake-jobs.bin', JOB)
    lumps = read_lumps(source, (0x62, 0x65))
    probe_type = np.dtype([('sh', '<i2', 16), ('tail', 'V16')])
    probes = np.frombuffer(lumps[0x65], probe_type).copy()
    if width % 4 or height % 4 or len(jobs) != count or len(lumps[0x62]) != width * height * pages * 8:
        raise ValueError('Receiver or lightmap dimensions differ from the source bake')
    expected = (count * 16 + len(probes)) * 24
    if terms_path.stat().st_size != expected:
        raise ValueError('Bounce terms do not match the source receiver and probe counts')
    terms = np.fromfile(terms_path, '<f4').reshape(-1, 2, 3)
    if not np.isfinite(terms).all() or terms.min() < 0:
        raise ValueError('Bounce terms must be finite and nonnegative')

    tiles = np.floor(jobs['uv'].min(axis=1) / 4).astype('i8') * 4
    x, y = tiles.T
    page = jobs['page'].astype('i8')
    if np.any((page < 0) | (page >= pages) | (x < 0) | (y < 0) | (x + 4 > width) | (y + 4 > height)):
        raise ValueError('Receiver chart outside the lightmap')
    columns = width // 4
    chart_keys = page * columns * (height // 4) + y // 4 * columns + x // 4
    if len(np.unique(chart_keys)) != count:
        raise ValueError('Receiver charts overlap')

    materials = json.loads((receiver_scene or scene / 'scene.json').read_text())['materials']
    if sum(materials.values()) != count:
        raise ValueError('Materials do not cover all receiver charts')
    receives = np.repeat([name != 'sky' for name in materials], list(materials.values()))
    sky_excluded = int((~receives).sum())
    matches = matching_receivers(source, jobs, chart_keys, width, height, pages)
    if not np.any(receives & matches):
        raise ValueError('No current receiver chart matches the bake')
    stale_charts = int(np.count_nonzero(receives & ~matches))
    receives &= matches
    sky_color, sun_color = np.asarray(sky_color), np.asarray(sun_color)

    def contribution(samples):
        return samples[..., 0, :] * sky_color + samples[..., 1, :] * sun_color

    lightmaps = np.frombuffer(lumps[0x62], 'u1').reshape(pages, 2, height, width, 4).copy()
    changed = 0
    for pixel in range(16):
        extra = contribution(terms[pixel:count * 16:16])
        active = receives & np.any(extra > 0, axis=1)
        address = (page[active], 0, y[active] + pixel // 4, x[active] + pixel % 4)
        original = lightmaps[address]
        updated = encode_rgbm(decode_rgbm(original) + extra[active])
        changed += int(np.count_nonzero(np.any(updated != original, axis=1)))
        lightmaps[address] = updated

    probe_light = contribution(terms[count * 16:])
    dc_coefficients = [3, 7, 11]
    dc = probes['sh'][:, dc_coefficients].astype('i4') + np.rint(probe_light * 8192).astype('i4')
    probes['sh'][:, dc_coefficients] = np.clip(dc, -32768, 32767)
    with TemporaryDirectory(dir=output.parent) as staging:
        staged = Path(staging) / output.name
        report = compact(source, staged, {0x62: lightmaps.tobytes(), 0x65: probes.tobytes()})
        staged.rename(output)
    return dict(changed_texels=changed, receiver_charts=count, sky_charts_excluded=sky_excluded,
                stale_charts_excluded=stale_charts,
                probes=len(probes), sky_color=sky_color.tolist(), sun_color=sun_color.tolist(),
                probe_light_median=np.median(probe_light, axis=0).tolist(), bsp=report)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('scene', type=Path)
    parser.add_argument('terms', type=Path)
    parser.add_argument('--sky', type=float, nargs=3, required=True)
    parser.add_argument('--sun', type=float, nargs=3, required=True)
    parser.add_argument('--receiver-scene', type=Path,
                        help='Original scene.json for an older bake, applying only to matching native charts')
    args = parser.parse_args()
    for color in (args.sky, args.sun):
        if not np.isfinite(color).all() or min(color) < 0:
            parser.error('Light colors must be finite and nonnegative')
    print(json.dumps(apply(args.source, args.output, args.scene, args.terms, args.sky, args.sun,
                           args.receiver_scene), indent=2))
