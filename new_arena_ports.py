"""Isolated, reproducible workspaces for the three approved additional ports."""
import argparse
import json
import os
import shutil
import struct
import subprocess
import sys
from local_paths import path as local_path
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VERSION = '0.3.1'
GAME = local_path('R5R_LIBRARY') / 'LIVE'
RETAIL = local_path('APEX_WORK_ROOT') / 'apex-current'
WORK = Path(os.environ.get('APEX_PORT_WORK', str(ROOT / 'output/new-arena-ports'))).resolve()
CONFIG = {
    'overflow': dict(name='Overflow', source='mp_rr_aqueduct', target='mp_overflow',
        package='ArenaOverflow', offset=[0, 0, 0],
        bounds=[[-9000, -11000, -6000], [9000, 3500, 7500]]),
    'party-crasher': dict(name='Party Crasher', source='mp_rr_party_crasher', target='mp_party_crasher',
        package='ArenaPartyCrasher', offset=[0, 0, 0],
        bounds=[[-10000, -8500, -5000], [10000, 11000, 9000]]),
    'firing-range': dict(name='Firing Range', source='mp_rr_canyonlands_staging', target='mp_apex_firing_range',
        package='ApexFiringRange', offset=[-32000, 7000, 28000],
        bounds=[[-14500, -13000, -6000], [14500, 14500, 12000]]),
    # A World's Edge area Apex used as an Arenas map (docs/candidates/poi-survey-2026-10-19.md).
    'thermal-station': dict(name='Thermal Station', source='mp_rr_desertlands_mu2', target='mp_thermal_station',
        package='ArenaThermalStation', offset=[19900, 20500, 4000],
        # User report 2026-10-21: b2t dirt z-fights with asphalt; the lava-scroll ground blooms white at 10x.
        retire_overlays=['icelandic_dirt_01_wld_b2t'], emission_cap={'volcanic_ground_03_wld_lava_scroll_bm': 0.25},
        layer_emission={'volcanic_ground_03_wld_lava_scroll_bm': (255, 96, 16)},
        bounds=[[-6800, -6500, -2500], [6800, 6500, 7000]]),
    # Current retail Apex (extract_apex_current.py + adapt_rsx_exports.py); spawn hull +- 3000.
    'thunderdome': dict(name='Thunderdome', source='mp_rr_thunderdome', target='mp_thunderdome',
        package='ArenaThunderdome', offset=[0, 0, 0], retail=True,
        # Dense prop layout: ~95% world-index target and simplified heavy single-LOD props.
        triangle_budget=990000, simplify=dict(min_triangles=200, error=.01),
        bounds=[[-9200, -6700, -1500], [9100, 6600, 8000]],
        # The stadium ring around the arena (stands, floodlights, posts, wire rings) at ~16,500 units.
        backdrop=dict(models=('td2_stadium_crowd', 'td2_stadium_post', 'light_tower', 'thunderdome_hanging_wire_rings',
                              'td2_stadium_engine'),  # the hover engines under the platform (z -4529)
                      box=[[-18000, -18000, -5000], [18000, 18000, 9000]])),
    # Current retail Apex: the team deathmatch Skull Town (docs/candidates/skulltown). The box holds the spawn hull
    # +- 3000 and the surrounding cliffs (1st-99th percentile of world positions) as the backdrop.
    'skulltown': dict(name='Skulltown', source='mp_rr_freedm_skulltown', target='mp_skulltown',
        package='ArenaSkulltown', offset=[0, 0, 0], retail=True,
        # Its own base pack: every pack keyed to mp_coliseum.rpak loads for every converted map aliased to it, so with
        # eight maps installed a map load held every map's world (user crash, 14 November 2026). World packs must load
        # as postloads of the aliased base pack (keyed to the map's patch pack or a map regex they draw pink).
        base_pak='mp_coliseum_column.rpak',
        non_shadow_materials=('freedm_cubemap_skulltown', 'ascent_test_colors_01',
                              'toolsexposurevolume', 'toolsfogvolume', 'waterpool_04'),
        triangle_budget=990000, simplify=dict(min_triangles=200, error=.01), prop_collision_triangles=1000,
        bounds=[[-11600, -8600, -2500], [7900, 7800, 9400]],
        # The overhead rail ring and its frame (girders, wall gaskets, panels, hanging lights) seen in the loading art.
        backdrop=dict(models=('fs_girder_beam', 'grave_wall_gasket', 'live_fire', 'fs_modular_straight',
                              'construction_light_small'),
                      box=[[-18000, -18000, -2500], [18000, 19000, 13000]])),
}


def folder(ident):
    return WORK / ident


def source_bsp(ident):
    if CONFIG[ident].get('retail'):  # current Apex, extracted by extract_apex_current.py
        return RETAIL / CONFIG[ident]['source'] / 'maps' / (CONFIG[ident]['source'] + '.bsp')
    return ROOT / 'inputs/candidates' / ident / 'maps' / (CONFIG[ident]['source'] + '.bsp')


def prepare_assets(ident):
    from extract_map import extract
    from decompress_rpak import decompress
    from stage_rpak_streams import stage
    c = CONFIG[ident]
    dest = folder(ident)
    dest.mkdir(parents=True, exist_ok=True)
    extract(GAME / 'vpk' / ('englishclient_' + c['source'] + '.bsp.pak000_dir.vpk'),
            ROOT / 'inputs/candidates' / ident)
    extract(GAME / 'vpk' / ('englishserver_' + c['source'] + '.bsp.pak000_dir.vpk'),
            dest / 'server', 'maps/*')
    tool = dest / 'legion'
    tool.mkdir(exist_ok=True)
    for name in ('LegionPlus.exe', 'LegionPlus.cfg', 'binkawin64.dll', 'mileswin64.dll'):
        target = tool / name
        if not target.exists():
            shutil.copy2(ROOT / 'tools/composite-legion' / name, target)
    rows = []
    for suffix in ('', '_loadscreen'):
        name = c['source'] + suffix
        original = GAME / 'paks/Win64' / (name + '.rpak')
        pak = dest / 'paks' / (name + '.rpak')
        pak.parent.mkdir(exist_ok=True)
        if not pak.exists():
            header = original.read_bytes()[:128]
            flags = struct.unpack_from('<H', header, 6)[0]
            if flags & 0x8000:
                decompress(original, pak, normalize=True)
            elif not flags & 0x100:
                shutil.copy2(original, pak)
            else:
                raise ValueError('Unsupported non-ZSTD compressed source RPak')
        if not pak.with_suffix('.streams.json').exists():
            stage(pak, GAME / 'paks/Win64')
        log = dest / (name + '-export.log')
        marker = dest / (name + '-export.json')
        if not marker.exists():
            flags = ['--loadimages', '--imgfmt', 'png'] if suffix else [
                '--loadmodels', '--loadmaterials', '--mdlfmt', 'rmdl',
                '--imgfmt', 'dds', '--skinexport', '--matcpu', 'cpu']
            with log.open('w', encoding='utf-8') as output:
                run = subprocess.run([str(tool / 'LegionPlus.exe'), '--export', str(pak), *flags],
                                     cwd=tool, stdout=output, stderr=subprocess.STDOUT)
            if run.returncode:
                raise RuntimeError('Asset export failed; inspect ' + str(log))
            marker.write_text(json.dumps(dict(source=name, returncode=run.returncode,
                models=len(list((tool / 'exported_files/models').glob('*/*.rmdl'))),
                materials=len(list((tool / 'exported_files/materials').glob('*/*_albedoTexture.dds')))),
                indent=2), encoding='utf-8')
        rows.append(json.loads(marker.read_text()))
        print(ident, rows[-1], flush=True)
    (dest / 'asset-preparation.json').write_text(json.dumps(dict(config=c, exports=rows), indent=2))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('action', choices=['assets'])
    p.add_argument('map', choices=[*CONFIG, 'all'])
    a = p.parse_args()
    for ident in CONFIG if a.map == 'all' else [a.map]:
        prepare_assets(ident)
