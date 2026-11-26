"""Add-on preferences: where the game data is."""
from __future__ import annotations

import os

import bpy
from bpy.props import StringProperty

DEFAULT_GAME = os.path.expanduser("~/Library/Application Support/GRFS Recompiled/Game")


def package_name() -> str:
    return __package__ or "grfs_importer"


class GRFSAddonPreferences(bpy.types.AddonPreferences):
    bl_idname = package_name()

    game_path: StringProperty(
        name="Game data",
        description="Folder holding Yeti.big … Yeti.big3 (e.g. the launcher's Game folder), or the game's Xbox 360 disc image",
        subtype="FILE_PATH",
        default=DEFAULT_GAME if os.path.isdir(DEFAULT_GAME) else "",
    )

    def draw(self, context):
        self.layout.prop(self, "game_path")
        self.layout.label(text="The add-on only reads your own copy of the game; nothing is bundled.")


def prefs(context=None):
    context = context or bpy.context
    addon = context.preferences.addons.get(package_name())
    return addon.preferences if addon else None


def game_path(context=None) -> str:
    p = prefs(context)
    path = p.game_path if p and p.game_path else DEFAULT_GAME
    return bpy.path.abspath(path)
