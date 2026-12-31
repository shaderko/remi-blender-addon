"""Installable generation board and native Blender workspace."""

from . import canvas, workspace, editing, toolbar, lods, organizing, layers, settings_window, scene_capture


def register():
    canvas.register()
    workspace.register()
    editing.register()
    scene_capture.register()
    toolbar.register()
    settings_window.register()
    lods.register()
    organizing.register()
    layers.register()


def unregister():
    settings_window.unregister()
    layers.unregister()
    organizing.unregister()
    lods.unregister()
    toolbar.unregister()
    scene_capture.unregister()
    editing.unregister()
    workspace.unregister()
    canvas.unregister()
