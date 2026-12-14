"""Recover a RePak project from retained assets plus a newer resident v7 pack.

Materials and newly added shader/texture assets are recovered without image or
shader recompilation. Retained DDS inputs are hardlinked; edits detach links.
This is intentionally limited to non-streaming PC block-compressed textures.
"""
import concurrent.futures
import json
import os
from pathlib import Path
import struct
import subprocess

from extract_native_material import NativePak
from extract_world_glass_shader import shader


def write(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix+'.recovering')
    temporary.write_bytes(payload)
    temporary.replace(path)


def dds(pak, asset):
    h = pak.address(asset['header'])
    width, height, depth, fmt = struct.unpack_from('<4H', pak.data, h+16)
    compression, optional, array, flags, usage, mips, streamed = struct.unpack_from('<7B', pak.data, h+28)
    if compression or optional or streamed or array != 1 or depth or fmt > 13:
        raise ValueError('Unsupported texture storage; use the original asset extractor')
    formats = (71, 72, 74, 75, 77, 78, 80, 81, 83, 84, 95, 96, 98, 99)
    block = 8 if fmt in (0, 1, 6, 7) else 16
    cursor = pak.address(asset['cpu'])
    levels = {}
    for level in reversed(range(mips)):
        w, hgt = max(1, width >> level), max(1, height >> level)
        size = max(1, (w+3)//4)*max(1, (hgt+3)//4)*block
        levels[level] = pak.data[cursor:cursor+size]
        if len(levels[level]) != size:
            raise ValueError('Texture mip is truncated')
        cursor += (size+15) & -16
    header = [124, 0xA1007, height, width, len(levels[0]), 0, mips]+[0]*11
    header += [32, 4, struct.unpack('<I', b'DX10')[0], 0, 0, 0, 0, 0]
    header += [0x401008 if mips > 1 else 0x1000, 0, 0, 0, 0]
    return b'DDS '+struct.pack('<31I', *header)+struct.pack('<5I', formats[fmt], 3, 0, 1, 0)+b''.join(levels[i] for i in range(mips))


def reconstruct(pack, retained, project, repak, additions=None):
    pack, retained, project, repak = map(Path, (pack, retained, project, repak))
    project.mkdir(parents=True, exist_ok=False)
    assets = project/'assets'
    for source in (retained/'assets').rglob('*'):
        if source.is_file():
            dest = assets/source.relative_to(retained/'assets')
            dest.parent.mkdir(parents=True, exist_ok=True)
            os.link(source, dest)
    pak = NativePak(pack)
    index = {a['guid']: a for a in pak.assets}
    files = {f['_path']: f for f in json.loads((retained/'build.json').read_text())['files']}

    def identify(path):
        name = path.relative_to(assets).with_suffix('.rpak').as_posix()
        result = subprocess.run([str(repak), '-pakguid', name], check=True, text=True, capture_output=True)
        return path, name, int(result.stdout.strip(), 16)

    material_paths = list(assets.rglob('*.json'))
    with concurrent.futures.ThreadPoolExecutor(6) as workers:
        identities = list(workers.map(identify, material_paths))
    recovered = set()
    for path, name, guid in identities:
        if guid not in index or index[guid]['type'] != 'matl':
            continue
        old = json.loads(path.read_text())
        spec, constants = pak.material(index[guid])
        spec.update(shaderType=old['shaderType'], blendStates=spec['blendStates']+['0x0']*4)
        write(path, json.dumps(spec, indent=2).encode())
        write(path.with_suffix('.uber'), constants)
        files[name] = dict(_type='matl', _path=name)
        recovered.add(guid)
    if recovered != {a['guid'] for a in pak.assets if a['type'] == 'matl'}:
        raise ValueError('Some material paths cannot be recovered from retained project')
    extra_textures = 0
    for asset in pak.assets:
        if asset['type'] not in ('txtr', 'shds'):
            continue
        h = pak.address(asset['header'])
        stored = pak.string(struct.unpack_from('<2I', pak.data, h+8)).replace('\\', '/')
        kind, suffix = ('texture', '.dds') if asset['type'] == 'txtr' else ('shaderset', '.msw')
        name = f'{kind}/{stored}.rpak'
        dest = (assets/name).with_suffix(suffix)
        if asset['type'] == 'txtr':
            if not dest.exists():
                write(dest, dds(pak, asset))
                extra_textures += 1
            files[name] = dict(_type='txtr', _path=name, **{'$disableStreaming': True})
        else:
            vs, ps = struct.unpack_from('<2Q', pak.data, h+72)
            vt, pt, samplers = struct.unpack_from('<3H', pak.data, h+24)
            first, resources = struct.unpack_from('<2H', pak.data, h+30)
            pixel, vertex = shader(pak, index[ps])[0], shader(pak, index[vs])[0]
            data = b'MSW\x03\x01'+struct.pack('<2Q3H2B2I', ps, vs, pt, vt, samplers, first, resources, 37, 37+len(pixel))+pixel+vertex
            write(dest, data)
            files[name] = dict(_type='shds', _path=name)
    if additions is not None:
        additions = Path(additions)
        manifest = json.loads((additions/'build.json').read_text())
        for source in (additions/'assets').rglob('*'):
            if source.is_file():
                dest = assets/source.relative_to(additions/'assets')
                if dest.exists():
                    raise ValueError('Addition would overwrite a recovered asset')
                dest.parent.mkdir(parents=True, exist_ok=True)
                os.link(source, dest)
        files.update({f['_path']: f for f in manifest['files']})
    # Every material exists explicitly; place its color/depth child before it.
    ordered = [f for f in files.values() if f['_type'] in ('shds', 'txtr')]
    material_files = {name: f for name, f in files.items() if f['_type'] == 'matl'}
    visited = set()
    def visit(name):
        if name in visited:
            return
        visited.add(name)
        spec = json.loads((assets/name).with_suffix('.json').read_text())
        for key in ('$depthShadowMaterial', '$depthPrepassMaterial', '$depthVSMMaterial', '$colpassMaterial'):
            if spec.get(key) in material_files:
                visit(spec[key])
        ordered.append(material_files[name])
    for name in material_files:
        visit(name)
    manifest = dict(version=7, name='mp_skulltown', keepDevOnly=True, assetsDir=str(assets.resolve()),
                    outputDir=str((project/'build').resolve()), compressLevel=0, hasDynamicLibrary=False, files=ordered)
    (project/'build.json').write_text(json.dumps(manifest, indent=2))
    (project/'recovery.json').write_text(json.dumps(dict(materials=len(recovered), extra_textures=extra_textures,
                                                       source=str(pack), additions=str(additions)), indent=2))
    with (project/'build.log').open('w') as log:
        subprocess.run([str(repak), str((project/'build.json').resolve())], stdout=log, stderr=subprocess.STDOUT, check=True)
    result = NativePak(project/'build/mp_skulltown.rpak')
    actual = {a['guid']: a for a in result.assets}
    if set(index)-set(actual):
        raise ValueError('Recovered pack lost source assets')
    for asset in pak.assets:
        if asset['type'] == 'matl' and pak.material(asset) != result.material(actual[asset['guid']]):
            raise ValueError('Recovered material changed')
    return project/'build/mp_skulltown.rpak'


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('pack', 'retained', 'project', 'repak', 'additions'):
        parser.add_argument('--'+name, type=Path, required=True)
    args = parser.parse_args()
    print(reconstruct(args.pack, args.retained, args.project, args.repak, args.additions))
