"""Ghost Recon Future Soldier (Xbox 360) importer for Blender 5.2.

Reads the game's own Yeti.big archives.  Format notes:
GhostReconFS/docs/ASSET_FORMATS.md (the reference) and docs/FORMATS.md here.
"""
from __future__ import annotations

try:
    import bpy
except ImportError:  # the yeti/ parsers are usable outside Blender
    bpy = None

if bpy is not None:
    from bpy.props import PointerProperty

    from . import operators, ui
    from .preferences import GRFSAddonPreferences

    _CLASSES = (GRFSAddonPreferences,) + ui.CLASSES + operators.CLASSES

    @bpy.app.handlers.persistent
    def _on_load(*_args):
        ui.drop_saved_lists()
        ui.restore_last_scan()

    def _menu_import(self, context):
        self.layout.operator(operators.GRFS_OT_import_key.bl_idname, text="Ghost Recon FS asset (by key)")


def register():
    if bpy is None:
        return
    for c in _CLASSES:
        bpy.utils.register_class(c)
    bpy.types.Scene.grfs_browser = PointerProperty(type=ui.GRFSBrowserSettings)
    bpy.types.WindowManager.grfs_list = PointerProperty(type=ui.GRFSBrowserList)
    bpy.types.TOPBAR_MT_file_import.append(_menu_import)
    # the last scan's catalogue is cached on disk: show it again after a restart or a file load
    bpy.app.handlers.load_post.append(_on_load)
    bpy.app.timers.register(ui.restore_last_scan, first_interval=0.1)


def unregister():
    if bpy is None:
        return
    from . import archive
    archive.close_all()
    if _on_load in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(_on_load)
    if bpy.app.timers.is_registered(ui.restore_last_scan):
        bpy.app.timers.unregister(ui.restore_last_scan)
    bpy.types.TOPBAR_MT_file_import.remove(_menu_import)
    del bpy.types.WindowManager.grfs_list
    del bpy.types.Scene.grfs_browser
    for c in reversed(_CLASSES):
        bpy.utils.unregister_class(c)
