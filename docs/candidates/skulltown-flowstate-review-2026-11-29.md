# Skulltown / Flowstate and MRVN review, 29 November 2026

**Result: Skulltown 0.1.5**, published as a preview on 14 December 2026. It
addresses the three reported differences below. The earlier findings that follow
describe the 0.1.4 package it was built from.

## 0.1.5 repairs

| Reported | Cause | Repair |
| --- | --- | --- |
| Opaque pool | Opaque blend and depth passes, and the pool mesh (1106) sat below LEVEL_INFO's first transparent mesh, so it could never blend | Campaign blend states, no depth passes, mesh moved to the transparent range (3174) with every mesh reference remapped |
| Missing skyline | The native-prop pass collapsed all 2,276 world skyline triangles plus their edges and rails (13,850 in total) with no replacement for the north and south walls; six north corner panels were dropped as out of region; the rest used a plain material | World indices restored, corner panels added to neighbouring models, source cube `0xD2AFC2386013AC7B` projected onto all walls through resident emissive shaders |
| Dark alleys | Nearly every shaded texel sat on a flat 0.155 floor with no sky or bounce | Sky visibility and two diffuse bounces per texel (15.8 million) and per probe, plus a constant fill |

Build order: `reconstruct_resident_project.py`, then `bake_port_bounce.cpp`,
then `build_skulltown_followup.py pack` and `package`. Rebuilding gives an
identical BSP, and a pack that differs only in its timestamp.

The published files are such a rebuild: the BSP is byte-identical to the one
loaded on 29 November, and the pack differs from it only in the timestamp. The
published copy itself was not loaded in game, because EA was signed out.

Checks: MRVN selected-record validation reports zero issues and warnings;
single-client PS and FFA loads report no script errors or native crashes.
Fixed-camera captures are in `test-harness/output/`. Not checked: every spawn,
multiplayer, performance, and a paired Flowstate client capture.

Remaining differences: the skyline is a fixed projection of a view-dependent
shader (54 corner triangles clamp at cube seams); a thin unlit rail shows in the
north corners; bounce ignores cutout transparency; some rocks keep dark contact
blotches; the fill and sky levels were set by eye in game.

Two failed approaches: binary merging of two resident packs hangs at load, and
the vista sky shader crashes on static props because its vertex layout differs.

## Evidence and comparison limits

The matching local Flowstate map is `mp_rr_freedm_skulltown`, server BSP v47,
revision 30. Only its map archive was extracted, not the full installation.
Its server entities contain 48 point lights, 181 spotlights, 66 doors, 17
breakable-glass entities, six ziplines and one sky camera. The port's entities
have two light environments but no local point/spot entities. This alone does
not tell how many fixtures contributed to its bake. Its 96 pilot spawns are a
curated subset of Flowstate's 297 pilot start/respawn entities.

Flowstate's archive is server-only: client rendering/materials live separately.
Server BSP comparisons cannot establish visual parity, recover the skyline
shader, or supply native TF2 lightmaps. A paired Flowstate client capture was
not performed. The new Northstar captures reproduce the supplied historical
shade and outer-wall camera coordinates and visibly retain both problems.

The 0.1.4 port has 990,000 world triangles, 3,181 world meshes, 16,034 native
static props, 3,025 character probes, one visibility cell, no portals and an
empty alpha-shadow vertex stream. MRVN `2aa944d` selected-record validation
reports zero issues and zero warnings for both the old and replacement BSP.
The fresh native session reports no script errors or native crashes. This is
not multiplayer, performance, all-spawn or long-session certification.

Checksums and entity/lump inventories are in the adjacent
[JSON evidence](skulltown-flowstate-review-2026-11-29.json). Local full validator
outputs are under `output/skulltown-review/`. Native captures and the redacted
log are under `test-harness/output/20261129-025558/`.

## MRVN updates and older ports

The compiler pin in `docs/toolchain/upstreams.json` is historical. It was not
silently upgraded: these ports use custom post-processing and cannot safely be
rebuilt with a new compiler solely by changing the pin. The current local MRVN
tree is `2aa944d`; its working tree was left unchanged.

- **Skulltown and Thunderdome:** adapt diffuse bounce and buried-light-sample
  correction from the November lightmap work; add alpha-tested shadow geometry
  for grates/foliage. Their existing opaque shadows cannot reproduce patterned
  alpha shadows. Do not infer source skyline support from the new skybox cells.
- **Phase Runner:** bounce lighting is relevant to tunnels and overhead
  structures; alpha shadows are relevant to trees. Preserve repaired collision,
  catwalks, terrain blends and conservative visibility. Its earlier rejected
  portal experiment means a new portal tree needs fresh sky/angle sweeps.
- **Drop-Off:** review interior fixtures and directional spot treatment. Its
  stored lighting notes explicitly approximate source spots as point lights.
  MRVN's newer target-directed spotlight handling is relevant, but requires
  adaptation and matched interior captures.
- **Party Crasher:** review sheltered structures and foliage alpha shadows;
  retain the repaired signs/screens, world UVs and collision-to-render matches.
- **Overflow and Thermal Station:** bounce and alpha shadows are candidates.
  Preserve source HDR lava emission and its existing caps; a global exposure or
  ambient change can wash those out. Thermal Station's stored “bake pending”
  field is not sufficient evidence of the currently released lighting state.
- **Firing Range:** review rocks/covered areas and campaign-water depth behavior.
  Preserve supported spawn heights and the removal of invisible target clips.

MRVN `ca1c0e2` now isolates each sealed 3D sky room in a final cell flagged
`0x2`; it warns that a one-cell build needs viewportals for 3D sky. This is not
a safe flag-only patch to the port's current single-cell visibility structure.
MRVN CRC and unknown game-lump-version changes do not justify rewriting maps
which already pass the selected-record checks. The latest TF1 physics fix is
not a TF2 map update.

No older port binary was rebuilt or certified in this review. The transferred
workspace has level-pack material projects for eight maps, but bake inputs
(scene, jobs, casters, probes) only for Skulltown. The sky and bounce bake used
here can be applied to the other ports once their bake folders are copied over.

## Source fixes and storage

The shared arena builder now reads its source/extraction roots from the existing
local-path settings instead of the previous computer's D: paths. Skulltown's
source version/status/README now describe 0.1.5 and its current limitations.
The polish generator clears inherited runtime test claims from a freshly
generated candidate, rather than carrying 0.1.2's native validation into a
different BSP. A read-only, standard-library inventory tool
and five synthetic storage/range tests were added.

Kept locally for rebuilding: the recovered pack project, bake terms and common
pak, with rollback copies of 0.1.4 and 0.1.2. The four
`R2Skulltown*Review` test profiles and all other intermediates were removed.

Validation: five inventory tests pass; Python compilation and `git diff --check`
pass. The pre-existing pack-lifetime dependency-order check passes. Its full
generated-UI check cannot run because this source checkout lacks
`northstar/ApexMaps.UI/paks/apex_maps_ui.rpak`.
