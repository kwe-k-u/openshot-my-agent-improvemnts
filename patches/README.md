# Patches on top of OpenShot

Only our own changes are stored here, not the upstream project.

| Repo | Upstream base commit |
|---|---|
| openshot-qt (https://github.com/OpenShot/openshot-qt, `develop`) | 856fa5e31495067b893cc38b214a735dda184438 |
| libopenshot (https://github.com/OpenShot/libopenshot, `develop`) | 6f63ecae5037ce598acf6a67c4d00d1eea842bb1 |

Apply to a clone checked out at the base commit:

    git am /path/to/patches/<repo>/0*.patch        # our commits, in order
    git apply /path/to/patches/<repo>/9999-uncommitted-work.patch   # work not yet committed

libopenshot-audio has no changes. `../oyalo_templates` and `../run_openshot.py` are plain files.
