# rpa2src decompiler test corpus: test language used before Ren'Py 8.5.

testcase corpus_smoke:
    "Start"
    pause 0.5
    click until "Hello"
    if label start:
        run Jump("after_menu")
    type "a"
    $ points = 1
