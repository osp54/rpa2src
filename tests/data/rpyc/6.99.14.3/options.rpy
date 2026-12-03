# rpa2src decompiler test corpus: init offset, config settings, custom loader hooks.

init offset = 1

define config.name = _("Decompiler Corpus")
define config.version = "1.0"
define config.save_directory = "rpa2src-corpus-1"
define gui.show_name = True

init python:
    def corpus_file_open(name):
        return None

    config.file_open_callback = corpus_file_open
    config.developer = True
    config.searchpath += [ ]

init -5 python:
    style_counter = 0

init offset = 0

init 2:
    define corpus_late = 2

python early:
    corpus_early_flag = True
