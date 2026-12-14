"""Apply bake_port_bounce terms to a candidate's ambient lightmaps and probes."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from apply_baked_lighting import encode_rgbm
from compact_preview_bsp import compact
from rebake_native_prop_shadows import JOB, decode_rgbm
from repair_preview_index_padding import read_lumps


def apply(source, output, scene, terms_path, sky_color, sun_color):
    if source.resolve() == output.resolve() or output.exists():
        raise ValueError('Output must be a new BSP')
    cfg = json.loads((scene / 'bake.json').read_text())
    width, height, pages, count = (cfg[key] for key in ('width', 'height', 'pages', 'triangles'))
    jobs = np.fromfile(scene / 'bake-jobs.bin', JOB)
    lumps = read_lumps(source, (0x62, 0x65))
    probe_type = np.dtype([('sh', '<i2', 16), ('tail', 'V16')])
    probes = np.frombuffer(lumps[0x65], probe_type).copy()
    if len(jobs) != count or len(lumps[0x62]) != width * height * pages * 8:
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
    if len(np.unique(page * width * height + y * width + x)) != count:
        raise ValueError('Receiver charts overlap')

    materials = json.loads((scene / 'scene.json').read_text())['materials']
    if sum(materials.values()) != count:
        raise ValueError('Materials do not cover all receiver charts')
    receives = np.repeat([name != 'sky' for name in materials], list(materials.values()))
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
    return dict(changed_texels=changed, receiver_charts=count, sky_charts_excluded=int((~receives).sum()),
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
    args = parser.parse_args()
    for color in (args.sky, args.sun):
        if not np.isfinite(color).all() or min(color) < 0:
            parser.error('Light colors must be finite and nonnegative')
    print(json.dumps(apply(args.source, args.output, args.scene, args.terms, args.sky, args.sun), indent=2))
