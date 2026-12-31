"""Gaussian texturing is a Board operation. Only its settings live on the scene."""
import bpy
from bpy.props import PointerProperty

from .settings import RemiTextureSettings


def register():
    bpy.utils.register_class(RemiTextureSettings)
    bpy.types.Scene.remi_texture = PointerProperty(type=RemiTextureSettings)


def unregister():
    del bpy.types.Scene.remi_texture
    bpy.utils.unregister_class(RemiTextureSettings)
