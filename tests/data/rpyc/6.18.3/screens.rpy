# rpa2src decompiler test corpus (Ren'Py 6.18): screen language 2.

style test_frame is frame:
    background Solid("#00000080")
    xpadding 10
    ypadding 10

style test_button_text:
    color "#fff"
    hover_color "#ff0"

screen hud(title, show_points=True):
    zorder 10
    modal False
    tag hudscreen

    default expanded = False

    frame:
        style "test_frame"
        xalign 1.0
        has vbox spacing 4

        text title size 24
        if show_points:
            text "Points: [points]"
        elif expanded:
            null height 10
        else:
            text "hidden"

        for i, item in enumerate(inventory):
            textbutton item action Notify(item)


        $ doubled = points * 2
        python:
            tripled = points * 3

        hbox:
            imagebutton idle Solid("#f00", xysize=(20, 20)) action ToggleScreenVariable("expanded")
            textbutton "Close" action Hide("hud") at slide_in(delay=0.2)

        showif expanded:
            text "Expanded!"

    key "K_ESCAPE" action Hide("hud")
    timer 5.0 action Hide("hud") repeat False

screen wrapper():
    use hud("Wrapped", show_points=False) id "wrapped_hud"
    use framed

screen framed():
    frame:
        text "framed"

screen scrolling():
    viewport id "vp":
        scrollbars "vertical"
        mousewheel True
        vbox:
            for n in range(20):
                text "Row [n]"
    vbar value YScrollValue("vp")
