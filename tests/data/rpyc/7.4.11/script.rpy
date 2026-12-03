# rpa2src decompiler test corpus: dialogue and control flow.

define e = Character("Eileen", color="#c8ffc8")
define narrator_alt = Character(None, kind=nvl)
define config.default_text_cps = 0
default points = 0
default persistent.seen_intro = False
default inventory = [ "key", "map" ]

image bg room = Solid("#203040")
image eileen happy = Solid("#ffcccc", xysize=(200, 400))
image eileen sad = Solid("#ccccff", xysize=(200, 400))
image logo blink:
    Solid("#fff", xysize=(50, 50))
    pause 0.5
    Solid("#000", xysize=(50, 50))
    pause 0.5
    repeat

transform slide_in(start=-200, delay=1.0):
    xoffset start alpha 0.0
    parallel:
        linear delay xoffset 0
    parallel:
        ease delay alpha 1.0
    on hide:
        linear 0.3 alpha 0.0

transform wobble:
    block:
        rotate 0
        ease 0.5 rotate 5
        ease 0.5 rotate -5
        repeat 3
    choice 2.0:
        zoom 1.1
    choice:
        zoom 0.9
    time 2.0
    function renpy.curry(lambda trans, st, at: None)()

label start:
    scene bg room with fade
    show eileen happy at slide_in(delay=0.5) as eileen_left behind logo zorder 2
    with dissolve

    e "Hello! This is a test of the decompiler."
    e happy "Attributes before the text."
    "Narration without a speaker."
    e "With an id." id start_greeting
    e "A line with a transition." with vpunch

    $ points += 1
    $ inventory.append("lamp")

    python:
        total = 0
        for i in range(10):
            total += i
        message = ("multi-line "
            "string continuation")

    menu chosen_path:
        "What should we test?"

        "Calls with parameters":
            call greet("world", times=2) from _call_greet_1
            jump after_menu

        "Conditional choice" if points > 0:
            $ points -= 1

        "Expression jump":
            $ target = "after_menu"
            jump expression target

    label after_menu:

    if points > 3:
        e "Many points."
    elif points > 1:
        e "Some points."
    else:
        e "Few points."

    while points < 5:
        $ points += 1

    pause 0.25
    hide eileen_left
    window hide
    nvl clear
    call expression "local_test" pass (1)
    return

label greet(name, times=1):
    $ i = 0
    while i < times:
        e "Hello, [name]!"
        $ i += 1
    return name

label local_test(value=0):
    jump .inner

label .inner:
    "Local label reached with [value]."
    return
