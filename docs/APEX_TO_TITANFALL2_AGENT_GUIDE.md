# Agent guide for porting Apex maps to Titanfall 2

Build a new Titanfall 2 v37 BSP and a Northstar package from the selected Apex map. Keep the source extraction, intermediate build and accepted package separate. Use the screenshots, collision traces and gameplay checks below to decide which changes are ready to ship.

## Identify the source first

| Source | What to use | What to verify |
| --- | --- | --- |
| Native Season 3 | The exact S3 client and server archives for the map. World's Edge and the original Firing Range are useful v47 references. | Record the game build, BSP version and revision, lump versions and external payloads. Use matching client data for materials, models and presentation, and server entity partitions for gameplay. |
| Later map backported to S3 | Treat the v47 server map as its own source revision. For Flowstate, also collect the matching client content and configuration where available. | Compare the backport against a native v47 reference and the original newer map. A v47 header alone cannot establish record layout, asset availability, or original gameplay. Aqueduct and Skulltown are examples of later content on the S3 server. A server archive alone cannot establish visual parity. |
| Newer retail season | Use the map and client packs from one recorded retail game build, including their patch chains and shared texture dependencies. Start with [extract_apex_current.py](../extract_apex_current.py). | Probe the actual BSP and asset versions before choosing decoders. The November 2026 Skulltown extraction used v54.1 BSPs, version 21 models and patched RSX with Cast exports. That combination is evidence for that build. Check external lumps, material sorts, collision records and models again on every new build. |

Write down hashes for source archives and the target baseline. Inventory the server and client BSPs, external lumps, entities, RPaks, StarPaks, model skins and LODs. If sources differ, state which one supplies geometry, materials, gameplay and screenshot reference. For a Flowstate comparison, use the same viewpoint in its client and Northstar, with the conversion offset applied.

## Set up a reproducible build

1. Start from the latest accepted port or a clean candidate for a new map. Record the repo SHA, MRVN SHA, RSX build, model compiler and Northstar version. Use [local_paths.example.json](../local_paths.example.json) and set `APEX_PORT_WORK` to an explicit scratch root. Verify the resolved path, especially if `output/` is a junction. Estimate the uncompressed archives, bake buffers and two package copies before extraction. Preserve rollback builds and verify hashes and hardlink identity before deduplicating large StarPaks.
2. Register the source name, target name, package, playable bounds and coordinate offset in [new_arena_ports.py](../new_arena_ports.py). Apply the offset consistently to geometry, collision, props, entities, cubemaps and screenshot coordinates. Use MRVN's inventory and record validator on the exact applicable BSP version. Treat a parser failure as a format investigation and check representative records before adding a version alias.
3. Extract materials and models from the map and the shared packs. Resolve GUIDs, material slots, skin families and LODs. Track unresolved assets by visible triangle count or placement count, and check named sections in game. Preserve UVs, source colour and blend weights separately. Establish whether each layer samples mesh UVs or projected coordinates. A texture present in an RPak can still render as a solid colour if its UV density is wrong, a layer is absent or its shader binding is incorrect.
4. Build playable render geometry, collision and props. The existing arena route uses [prepare_new_arena_scene.py](../prepare_new_arena_scene.py) and [build_new_arena_ports.py](../build_new_arena_ports.py) for the scene, collision, materials and native BSP. Use [run_prop_pipeline.py](../run_prop_pipeline.py) for the native prop pass where its assumptions apply. Validate visible surfaces against collision from both sides, and check hull traces around ramps, under bridges, and at map boundaries. Keep within index, material batch and collision-header budgets. If a pass retires meshes, compare index data by material and verify that replacements actually cover the retired surfaces.
5. Translate entities with an explicit mapping. Validate starts and respawns, fog and safety volumes, plus doors, breakables and ziplines individually. Record where a source object is represented only as scenery. Bake optional TF2 navigation from final collision with MRVN's `build_navmesh.py` and `r2nav`. Check that the game reads the files and that NPCs take representative routes. A successful bake or Attrition load alone does not prove routing.
6. Build the map's standalone level RPak, its BSP and STBSP, and its loading/minimap assets. Keep the RPak dependencies together and check shader, material and texture GUIDs in the rebuilt pack. Use [merge_map_paks.py](../merge_map_paks.py) when merging compatible RePak projects, and [map_pack_lifetime.py](../map_pack_lifetime.py) to audit mounting. Test map changes with the other ports installed. Confirm actual load and unload behavior in Northstar logs.

## Apply visual fixes selectively

| Feature | When to use it | Acceptance |
| --- | --- | --- |
| Sky visibility and diffuse bounce | Dark areas under roofs, within tunnels or near bright terrain. Generate terms from each map's own geometry, sky, sun, materials and fixtures. Update world lightmaps and character probes together. Keep distinct menu and gameplay environments. | Compare matched shadow, sun and interior views. Check for dark contact blotches, excessive fill, and washed-out emissive lava. |
| Alpha-tested shadows | World grates, fences and foliage where an opaque caster produces a solid silhouette. Transfer the alpha-shadow stream and its material sort association. Static prop casters need their own correct depth material. | Check a cutout caster against an opaque control in a sunlit area. Audit both the baked shadow mask and the runtime CSM. |
| Sky dome and skyline | Restore original sky triangles and keep decorative surfaces out of baked and runtime caster sets. When the source has an enclosure projection, recover that map's source cube and sample it on the intended surfaces using compatible emissive materials. | Check sky gaps, seams, distant scenery, fog and preserved sun. For a real 3D sky room, validate MRVN's portal and sky-cell behavior with a standalone candidate. A single cell plus sky flags is insufficient. |
| Transparent water and glass | Use compatible TF2 materials and configure depth behavior and draw ranges. Moving meshes between ranges requires updating mesh/bounds order, object references, texture flags and LEVEL_INFO while preserving the prop-ID base or remapping it. | Check the visible bed or objects behind the surface, animation in timed captures, overlapping surfaces and collision. Swimming, refraction and volume behavior require separate tests. |
| Terrain seams and two-sided faces | Recover source blend masks and UV transforms where possible. For a fallback, blend only the measured transition region. Check thin decks from both sides before copying material settings to other surfaces. | Match viewpoints before and after and confirm the material still looks right elsewhere on the map. |

Skulltown 0.1.5 is the concrete example for the pool, skyline and per-texel/probe bounce. Its [follow-up build and repair sources](https://github.com/taskinoz/apex-to-titanfall-2/tree/518dbc5960c6ee033818029682c616703cf92668) document the recovered RePak project and bounce terms. Its skyline is a fixed approximation of the source projection, and its bounce still treats cutouts as opaque. The material and draw fixes can be adapted directly where the same failure is measured. Do not copy Skulltown's colour, intensity or UV constants as defaults for other maps.

For a port with the same 4×4 receiver layout, use `apply_port_bounce.py` to apply the C++ baker's two RGB terms to a fresh BSP. Use the original world-only receiver jobs and append static props only to the triangles and caster mask. Pass the native probe positions in their existing order. Confirm the transferred bake belongs to the candidate BSP before applying the terms. Matching counts alone cannot establish receiver or probe ordering. The applicator validates the chart layout and updates the ambient RGBM layer and probe DC coefficients. It excludes the photographic sky charts and verifies the retained BSP lumps.

```text
python apply_port_bounce.py BASE.bsp CANDIDATE.bsp SCENE_DIR TERMS.bin --sky R G B --sun R G B
```

Stage the full package and put the candidate BSP in its existing `mod/maps` slot with the original map filename. Compare the same covered route and a sunlit reference before choosing the final light values.

If a newer BSP has retired or reused old charts, pass `--receiver-scene` with the original bake's `scene.json`. Verify that ledger against the bake job geometry and verify the current probe indices against `probe-positions.bin` before applying it. The applicator skips old charts whose current triangle or lightmap UVs differ. Geometry added since the original bake needs a fresh bake for its own indirect lighting and shadow contribution.

## Prioritize the existing ports

| Port | First experiment |
| --- | --- |
| Skulltown | Keep 0.1.5's pool, skyline and bounce. Test alpha shadows on the repaired bridge deck and fences, and investigate contact blotches with buried-sample correction. Keep the MRVN navigation trial separately testable. |
| Thunderdome | Try bounce and sample correction under stands and covered routes. Test grates and foliage for solid cast shadows. Inspect the arena backdrop before choosing a sky change. |
| Phase Runner | Compare bounce in tunnels and under catwalks. Test foliage alpha shadows. Preserve the conservative visibility setup until a portal candidate passes long-sightline and camera-angle sweeps. |
| Drop-Off and Party Crasher | Recheck directional light fixtures and covered interiors, then translucent glass, water or overlays at a measured failure. Check nearby signs and holograms for changed sorting or exposure. |
| Overflow and Thermal Station | Test bounce and foliage shadows. Keep HDR lava emission and cap changes independent so they can be checked separately. |
| Firing Range | Use matched views to check bright sand and covered rocks. Test depth and animated water independently of collision and previously repaired spawn and clip behavior. |

## Verify and hand off

- Compare BSP lumps, texture and shader bindings, asset closure, collisions, prop transforms and spawn inventories against the baseline. Review the specific records each edit was intended to change. Run relevant automated checks.
- Load in a dedicated local Northstar profile. Check PS or FFA first, trace every shipped spawn, exercise both teams and respawns, and switch to stock and other converted maps and back. Run targeted passes for any advertised AI or objectives. Export redacted logs and fixed-camera screenshots using [the map harness](../test-harness/README.md).
- Record which source client was available, the exact candidate hashes, runtime and modes, and any features left unverified. Keep the package, checksum and reproduction instructions together. Publish only when asked.

References: [MRVN TF2 implementation status](https://github.com/taskinoz/MRVN-Radiant/blob/c979dfc274dc2cf4e6984b3b131d7338d0fb984c/docs/respawn/SOW_TF2.md), [MRVN Apex implementation status](https://github.com/taskinoz/MRVN-Radiant/blob/c979dfc274dc2cf4e6984b3b131d7338d0fb984c/docs/respawn/SOW_APEX.md), [November retail extraction notes](candidates/november-2026-apex-update.md).
