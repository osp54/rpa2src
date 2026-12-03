# rpa2src decompiler test corpus: a creator-defined screen language statement.

python early:
    class Meter(renpy.Displayable):
        def __init__(self, value=0, **kwargs):
            super(Meter, self).__init__(**kwargs)
            self.value = value

        def render(self, width, height, st, at):
            return renpy.Render(10, 10)

    renpy.register_sl_displayable("meter", Meter, "default", 0).add_property("value").add_property_group("position")
