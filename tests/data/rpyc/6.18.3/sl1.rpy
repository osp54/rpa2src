# Screen language 1 (explicit `screen 1`): Ren'Py 6.18-7.x only.

screen 1 sl1_hello(who="world"):
    frame:
        xalign 0.5
        vbox:
            text "Hello, [who]!" size 30
            textbutton "OK" action Return(True)
            if who == "x":
                null height 10
            for i in range(3):
                text "[i]"

screen 1 sl1_settings:
    tag menu
    modal True
    zorder 5
    default page = 1
    $ total = 3
    python:
        pages = range(total)
        labels = ["One", "Two",
                  "Three"]

    window:
        style "gm_root"
        has vbox
        label "Settings"
        hbox:
            spacing 4
            for p in pages:
                textbutton labels[p]:
                    action SetScreenVariable("page", p + 1)
                    xminimum 100
        if page == 1:
            text "Page one"
        elif page == 2:
            text "Page two"
            text "More"
        else:
            null
        grid 2 2:
            text "a"
            text "b"
            text "c"
            text "d"
        side "c r":
            viewport id "vp":
                mousewheel True
                add "bg"
            vbar value YScrollValue("vp")
        key "K_ESCAPE" action Return()
        use sl1_hello(who="you")
        use sl1_hello

screen 1 sl1_imagemap:
    imagemap:
        ground "ground.png"
        hover "hover.png"
        hotspot (10, 10, 100, 100) action Return(1)
        hotspot (110, 10, 100, 100):
            action Return(2)
            hovered Notify("two")
