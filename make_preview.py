"""Regenerate the two README assets using only synthetic inputs."""

from PIL import Image

from demo import build_demo_hardware_snap, build_demo_netmap
from main import make_renderer, seed_history
from settings import DEFAULTS, ROOT


def build():
    renderer = make_renderer(DEFAULTS, fixed=True)
    seed_history(renderer)
    frames = []
    for index in range(48):
        image = renderer.render(
            build_demo_hardware_snap(8 + 3 * (index // 8)),
            frame_idx=index,
            net_mode="demo",
            net_data=build_demo_netmap(4.2 + index / 8),
        )
        if not index:
            image.save(ROOT / "docs/preview.png")
        frames.append(
            image.resize((400, 640), Image.Resampling.LANCZOS).quantize(
                colors=256, dither=Image.Dither.NONE
            )
        )
    frames[0].save(
        ROOT / "docs/preview.gif",
        save_all=True,
        append_images=frames[1:],
        duration=[120, 130] * 24,
        loop=0,
    )


if __name__ == "__main__":
    build()
