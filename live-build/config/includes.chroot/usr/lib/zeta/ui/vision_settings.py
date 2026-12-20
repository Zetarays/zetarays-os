# SPDX-License-Identifier: GPL-3.0-or-later
"""ZETA RAYS — Settings › AI › Let ZETA see (5.0, intelligence/vision.py).

The model that sees (qwen3.5:4b, 3.3 GB) is not in the image: this group
downloads it through Ollama only when the user clicks Download, with the
size shown first and a progress bar (Cancel keeps the parts already
downloaded: the next click resumes). Once installed, ZETA can describe the
screen, a window, an image or an error; the row offers Remove. Disk space and
memory are checked by ollama_manager.download before the weights arrive.
"""

from i18n import tr
from intelligence import vision
from ui.model_group import ModelGroup


def build_group(toast):
    """The "Let ZETA see" group; toast(text) shows a confirmation."""
    mg = ModelGroup(
        vision.VISION_MODEL,
        tr("Let ZETA see (optional, {size} GB)").format(size="%.1f" % vision.DOWNLOAD_GB),
        tr("With this model ZETA can describe what is on the screen, explain a window, an "
           "image or an error message. The pictures stay on this computer and are never "
           "saved. Without it, ZETA reads only the text on the screen."),
        toast)

    def refresh():
        have = vision.vision_model()
        mg.get.set_visible(not have)
        mg.remove.set_visible(have == vision.VISION_MODEL)
        if have:
            mg.row.set_title(have)
            mg.row.set_subtitle(tr("Installed: ZETA can see the screen and images."))
        else:
            mg.row.set_subtitle(tr("Not installed. Download: {size} GB, from the Ollama library; it "
                                   "needs about 4 GB of free memory while ZETA looks.").format(
                                       size="%.1f" % vision.DOWNLOAD_GB))

    def downloaded(progress):
        # the faster copy of the image part, now rather than at the first question
        progress(tr("Preparing…"), None)
        vision.engine_projector(vision.VISION_MODEL)

    mg.connect(refresh, downloaded, lambda _out: vision.prune_projectors(),
               tr("ZETA will read only the text on the screen again. You can "
                  "download the model again."))
    return mg.group
