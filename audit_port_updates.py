"""Small, read-only BSP inventory for reviewing ports without rebuilding assets.

Supports embedded TF2 lumps and Apex's default external lump files. Counts are
format-specific; an Apex server BSP cannot establish client visual parity.
"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import struct


def entity_counts(data):
    return dict(sorted(Counter(re.findall(rb'"classname"\s+"([^"\r\n]+)"', data)).items()))


def inventory(path):
    path = Path(path)
    with path.open('rb') as stream:
        header = stream.read(2064)
        if len(header) != 2064 or header[:4] != b'rBSP':
            raise ValueError('Expected a little-endian rBSP header')
        version, revision, last = struct.unpack_from('<3I', header, 4)
        if version not in (37, 47):
            raise ValueError('Only TF2 v37 and Apex v47 inventories are supported')
        if last != 127:
            raise ValueError('Unexpected lump directory size')
        lumps = [struct.unpack_from('<4I', header, 16 + 16*i) for i in range(128)]

        def read(index):
            offset, length, _, fourcc = lumps[index]
            if fourcc:
                raise ValueError('Compressed lumps need a format-aware decoder')
            external = Path(str(path) + f'.{index:04x}.bsp_lump')
            if external.exists():
                data = external.read_bytes()
                if len(data) != length:
                    raise ValueError('External lump length differs from header')
                return data
            if length and (offset < 2064 or offset + length > path.stat().st_size):
                raise ValueError('Lump range outside BSP')
            stream.seek(offset)
            data = stream.read(length)
            if len(data) != length:
                raise ValueError('Truncated lump')
            return data

        entities = read(0)
        partitions = sorted(path.parent.glob(path.stem + '_*.ent'))
        for partition in partitions:
            entities += b'\n' + partition.read_bytes()
        counts = {key.decode(): value for key, value in entity_counts(entities).items()}
        result = dict(path=str(path.resolve()), bytes=path.stat().st_size,
                      version=version, revision=revision, entities=counts,
                      entity_partitions=[p.name for p in partitions],
                      nonempty_lumps={str(i): row[1] for i, row in enumerate(lumps) if row[1]})
        if version == 37:
            def count(index, stride):
                if lumps[index][1] % stride:
                    raise ValueError(f'Lump {index} is not divisible by {stride}')
                return lumps[index][1] // stride
            result.update(world_meshes=count(80, 28), character_probes=count(101, 48),
                          visibility_cells=count(107, 8), portals=count(108, 12),
                          opaque_shadow_indices=count(126, 2),
                          alpha_shadow_vertices=count(125, 20))
            meshes = read(80)
            result['world_triangles'] = sum(row[1] for row in struct.iter_unpack('<I3H6b2h2BHI', meshes))
        digest = hashlib.sha256()
        stream.seek(0)
        for block in iter(lambda: stream.read(1024*1024), b''):
            digest.update(block)
        result['bsp_sha256'] = digest.hexdigest()
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('bsp', nargs='+', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    rows = [inventory(path) for path in args.bsp]
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(rows, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
