# rpa2src decompiler test corpus (Ren'Py 6.18): init priorities, config settings, custom loader hooks.

# Ren'Py 6.18 has no config defines: "define config.x" would make a store named config.
init 1:
    define corpus.alt_name = "alt"

init -1 python:
    config.name = _("Decompiler Corpus")
    config.version = "1.0"
    config.save_directory = "rpa2src-corpus-1"

init python:
    def corpus_file_open(name):
        return None

    config.file_open_callback = corpus_file_open
    config.developer = True
    config.searchpath += [ ]

init -5 python:
    style_counter = 0

init 2:
    define corpus_late = 2

python early:
    corpus_early_flag = True
