# Skulltown 0.1.5 preview for Northstar

Close Titanfall 2. Move the old map folder to a backup outside `mods/`, then
extract `ArenaSkulltown` into `Titanfall2/R2Northstar/mods/`. Replace the old folder
rather than merging; obsolete atlas files must be removed. Enable it in
Northstar's mod menu and restart. Disable any older copy of the same map.
Every player needs the same mod version.

The loading artwork and minimap come from the shared `ApexMaps.UI` companion,
a separate download (`ApexMaps.UI-<version>-Northstar.zip`). Install it once
for the Apex maps and keep the newest version; map archives do not
include it, so installing a map never replaces your companion.

Launch from the console:

```text
map mp_skulltown
```

This standalone level pack contains the town, skull and rib bones, dunes and
cliffs from Apex's November 2026 Skull Town. Version 0.1.4 restored missing sky
triangles, renders the bridge deck from below, softens terrain transitions and
raises the ambient lighting floor. It includes the 0.1.3 material, terrain UV
and sky-shadow repairs. There are 16,034 native static props and five reflection
cubemaps.

Version 0.1.5 makes the pool transparent over its bed, restores the skyline on
every outer wall from the original cube texture, including the north corners
and the north and south walls that earlier versions did not draw, and adds
baked sky light and bounce so streets and covered areas are readable. The
skyline is a fixed projection, so it shifts slightly against the original,
which follows the camera.

Apex doors, breakable windows and usable ziplines are not converted (ropes are
visual). AI navigation and multiplayer behavior remain incomplete.

The earlier 0.1.2 PS/FFA report passed all 96 spawn checks. The 0.1.5 preview
received a fresh single-client PS load and fixed-camera check on 29 November;
that does not recertify every spawn or multiplayer. Requires ApexMaps.UI 0.3.0.
See `docs/candidates/skulltown-flowstate-review-2026-11-29.md` in the source
repository for the current review.

`screenshot.png` is an in-game capture of this port. Original map assets remain
the work of their respective creators.
