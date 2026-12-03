# rpa2src decompiler test corpus: Ren'Py 8 / Python 3 only syntax.

define config.layers += [ "corpus_layer" ]
define gui.corpus_colors = { }
define gui.corpus_colors["accent"] = "#ff8800"

init python:
    def describe(points: int) -> str:
        if (half := points // 2) > 1:
            return f"{points} points ({half=})"
        return f"only {points!r}"

screen eight_screen():
    textbutton "Close" action Hide("eight_screen") at transform:
        alpha 0.5
        linear 0.2 alpha 1.0

label eight_start:
    camera:
        perspective True
        zpos -100
    show layer master at transform:
        alpha 0.9
    $ summary = describe(points)
    "Summary: [summary]"
    return
