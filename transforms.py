"""Shared orientation for the PNG and USB outputs."""

from PIL import Image


def rotated(img, angle):
    if angle == 0:
        return img
    operations = {
        90: Image.Transpose.ROTATE_90,
        180: Image.Transpose.ROTATE_180,
        270: Image.Transpose.ROTATE_270,
    }
    return img.transpose(operations[angle])
