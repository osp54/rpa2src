# rpa2src — спецификация CLI

> Статус: **черновик** · соответствует [DESIGN.md](DESIGN.md) v0.2
>
> Сообщения самой программы — на английском (локализация позже), поэтому примеры вывода
> ниже тоже на английском.

## Синопсис

```
rpa2src [глобальные опции] <команда> [аргументы]
rpa2src <путь>                     # то же, что rpa2src convert <путь>
```

| Команда | Что делает |
|---|---|
| `inspect` | показывает, что внутри: платформа, версия Ren'Py, архивы, скрипты, защиты. Ничего не пишет |
| `convert` | полный конвейер: игра → проект разработчика |
| `extract` | распаковывает архивы без декомпиляции |
| `decompile` | декомпилирует `.rpyc`/`.rpymc` в `.rpy`/`.rpym` |
| `ls` | список файлов VFS игры или одного архива |
| `cat` | выводит один файл из VFS в stdout |
| `ast` | сырой AST `.rpyc` — для отладки и багрепортов |
| `inject` | режим внедрения: запускает игру и снимает дамп того, что она сама расшифровала |
| `verify` | проверяет проект «туда и обратно» против оригинальной игры |

Игру запускают только `inject` и `convert --inject`, и всегда с подтверждением. Остальные
команды её код не исполняют.
| `plugins` | список установленных плагинов |

## Глобальные опции

| Опция | По умолчанию | Описание |
|---|---|---|
| `-q, --quiet` | | только ошибки |
| `-v, --verbose` | | подробнее; `-vv` — отладка |
| `--json` | | машиночитаемый вывод в stdout ([§JSON](#потоки-вывода-и-json)) |
| `--color {auto,always,never}` | `auto` | учитывает `NO_COLOR` |
| `--no-progress` | авто, если stderr не TTY | |
| `-j, --jobs N` | число ядер | параллелизм |
| `--config FILE` | `$RPA2SRC_CONFIG` | TOML с умолчаниями ([§Конфиг](#конфиг)) |
| `--log-file FILE` | | полный лог уровня debug |
| `--no-plugins` | | не загружать плагины |
| `--plugin FILE` | | загрузить плагин из файла (повторяемая; **исполняет код**) |
| `-h, --help`, `--version` | | |

## Что можно передать как `<input>`

Корень игры, `game/`, любую папку внутри игры, `Game.exe` / `Game.sh`, `Game.app`,
`.apk` / `.aab`, `.zip` / `.tar.*` дистрибутива, папку web-сборки, одиночный `.rpa`,
одиночный `.rpyc`. Архивы дистрибутива (zip, apk) монтируются без распаковки на диск.

## Селекторы

Общие для `convert`, `extract`, `ls`. Работают по **логическим** путям — так, как их
видит Ren'Py (`images/bg.png`, без `game/`).

| Опция | Описание |
|---|---|
| `--include GLOB` | повторяемая: `images/**`, `**/*.ogg` |
| `--exclude GLOB` | повторяемая; применяется после `--include` |
| `--kind KIND` | повторяемая: `image`, `audio`, `video`, `font`, `script`, `translation`, `python`, `data`, `other` |
| `--archive NAME` | только из указанных архивов: `images.rpa` или `images` |

---

## Команды

### inspect

```
rpa2src inspect <input> [--json]
```

Читает только заголовки и индексы плюс быстрый проход по AST скриптов (стадия Scan),
поэтому быстрый даже на играх в десятки гигабайт. Если игра использует собственный
загрузчик или шифрование, строка `Protection` называет место в коде и предлагает
`--inject`. Для Ren'Py старше 6.18 показывает версию и сообщает, что она не
поддерживается (`VER010`).

```
$ rpa2src inspect ~/Games/MyVN-1.2-pc
MyVN 1.2                              ~/Games/MyVN-1.2-pc
  Platform      pc (windows, linux)
  Ren'Py        7.4.11 · python 2.7   confidence: high
                  renpy/vc_version.py → 7.4.11.2266
                  lib/py2-windows-x86_64
  Archives      archive.rpa   RPA-3.0   1.92 GiB   3 904 files
                images.rpa    RPA-3.0    402 MiB     842 files
                scripts.rpa   RPA-3.0    4.1 MiB      61 files
  Loose files   12
  Scripts       58 .rpyc (RPC2) · 3 .rpy (2 match, 1 stale)
  Translations  russian, spanish
  Protection    none detected
  Shadowed      4 files (loose overrides archive)
```

```json
{
  "schema": "rpa2src.inspect/1",
  "root": "/home/u/Games/MyVN-1.2-pc",
  "title": "MyVN 1.2",
  "platform": "pc",
  "renpy": {
    "version": "7.4.11", "python": 2, "confidence": "high",
    "evidence": [
      {"source": "renpy/vc_version.py", "value": "7.4.11.2266"},
      {"source": "lib/", "value": "py2-windows-x86_64"}
    ]
  },
  "archives": [
    {"path": "game/archive.rpa", "format": "RPA-3.0", "size": 2061584302, "entries": 3904}
  ],
  "scripts": {"rpyc": 58, "rpy": 3, "rpy_matching": 2, "rpy_stale": 1},
  "translations": ["russian", "spanish"],
  "protections": [],
  "shadowed": 4
}
```

### convert

```
rpa2src convert <input> [-o DIR] [опции] [селекторы]
```

| Опция | По умолчанию | Описание |
|---|---|---|
| `-o, --output DIR` | `<input>-src` рядом со входом | каталог проекта; не может быть внутри входа |
| `--if-exists {fail,resume,overwrite}` | `fail` | что делать, если каталог уже есть ([§Политика](#политика---if-exists)) |
| `--resume` | | то же, что `--if-exists resume` |
| `--scripts {decompile,keep-rpyc,skip}` | `decompile` | `keep-rpyc` — только перенести `.rpyc` |
| `--assets {extract,skip}` | `extract` | `skip` — только скрипты (например, для перевода) |
| `--prefer-source {auto,always,never}` | `auto` | брать оригинальный `.rpy` вместо декомпиляции; `auto` — если MD5 совпал с `.rpyc` |
| `--names {auto,old-game,inplace,off}` | `auto` | куда положить оригинальные `.rpyc`, чтобы имена стейтментов и сейвы остались совместимы |
| `--keep-shadowed` | | сохранить перекрытые копии в `.rpa2src/shadowed/` |
| `--script-version {keep,drop}` | `keep` | `script_version.txt` включает режим совместимости движка |
| `--renpy-version VER` | авто | переопределить версию и профиль |
| `--try-harder` | | эвристики против обфускации (медленнее) |
| `--inject` | | если офлайн что-то не прочиталось — снять дамп через запуск игры (как `inject`, дамп пишется в `.rpa2src/dump/`) |
| `--inject-what`, `--inject-timeout`, `--no-launch`, `--yes` | | см. `inject` |
| `--dump DIR` | `<input>-dump`, если есть | подключить готовый дамп |
| `--no-dump` | | не подключать дамп, даже если он найден |
| `--dump-priority {fill,override}` | `fill` | `fill` — дамп только для того, что офлайн не получил или получил «мусор»; `override` — данные из игры важнее всего |
| `--init-offset {auto,on,off}` | `auto` | см. `decompile` |
| `--sl-displayable NAME=SPEC` | | см. `decompile`; повторяемая |
| `--line-layout {preserve,compact}` | `preserve` | см. `decompile` |
| `--report {md,html,json,none}` | `md` | формат отчёта в `.rpa2src/` |
| `--git` | | `git init` и первый коммит |
| `--dry-run` | | показать план и выйти |
| `--strict` | | предупреждения → код выхода 3 |
| `--reproducible` | | без времени генерации и абсолютных путей в manifest |

```
$ rpa2src convert ~/Games/MyVN-1.2-pc
rpa2src 0.1.0 · MyVN 1.2 · Ren'Py 7.4.11 (py2, high confidence) · pc
Output: ~/Games/MyVN-1.2-pc-src

  ✓ Index       3 archives · 4 819 entries · 2.31 GiB                   0.4s
  ✓ Scan        58 scripts · 2 custom displayables · no custom loaders  0.9s
  ✓ Plan        4 754 assets · 58 scripts · 14 skipped · 4 shadowed
  ✓ Assets      4 754/4 754 · 2.31 GiB · 412 MiB/s                      5.8s
  ! Decompile   57/58 · 1 fallback                                      9.1s
  ✓ Assemble    old-game/ (58) · .gitignore · report                    0.2s

Done in 16.4s with 1 warning.
  DEC031 game/screens.rpy:212  unknown screen displayable 'my_bar' → kept screens.rpyc
         hint: rerun with --sl-displayable my_bar=my_bar-0

Next:   open ~/Games/MyVN-1.2-pc-src in Ren'Py SDK 7.4.11
Report: ~/Games/MyVN-1.2-pc-src/.rpa2src/report.md
```

Пока команда работает, строки стадий показываются живыми прогресс-барами, по
завершении заменяются итоговыми.

### extract

```
rpa2src extract <input | archive.rpa ...> [-o DIR] [--layout {merged,per-archive}]
                [--if-exists ...] [селекторы]
```

- `merged` (по умолчанию) — как видит игра: одна копия каждого файла по правилам overlay.
- `per-archive` — каждый архив в свою папку `<имя архива>/…`, включая перекрытые копии.
- Вывод по умолчанию — `<input>-extracted`. Извлекается всё, включая `.rpyc`; сузить
  можно селекторами.

### decompile

```
rpa2src decompile <file.rpyc | dir | input>... [-o DIR] [--if-exists ...]
                  [--try-harder] [--init-offset {auto,on,off}]
                  [--sl-displayable NAME=SPEC]... [--translate LANG]
                  [--line-layout {preserve,compact}] [--stdout]
```

- Без `-o` `.rpy` пишется рядом с каждым `.rpyc` (как у unrpyc). Если передана игра
  целиком, скрипты читаются прямо из архивов, и `-o` обязателен.
- `--stdout` — для одного файла: вывести в stdout.
- `--init-offset`: `auto` восстанавливает `init offset` эвристикой; `off` пишет явный
  приоритет у каждого `init` (код эквивалентен, но шумнее).
- `SPEC` для `--sl-displayable`: `NAME=DISPLAYABLE[-CHILDREN]`, где `CHILDREN` —
  `0`, `1` или `many` (по умолчанию `many`); совместимо с форматом unrpyc. Обычно не
  нужен: стадия Scan находит `renpy.register_sl_displayable` сама.
- `--line-layout preserve` ставит стейтменты на исходные номера строк; `compact` — без
  выравнивающих пустых строк.
- `--translate LANG` подставляет в реплики перевод из `tl/LANG` — для чтения, не для
  сборки проекта.

### ls

```
rpa2src ls <input | archive.rpa> [-l] [--tree] [--shadowed] [--sort {name,size,origin}] [селекторы]
```

```
$ rpa2src ls ~/Games/MyVN-1.2-pc -l --include 'gui/textbox*'
     SIZE  ORIGIN               PATH
   48 213  dir:game             gui/textbox.png
   47 990  rpa:archive.rpa      gui/textbox.png          shadowed by dir:game
    9 120  rpa:archive.rpa      gui/textbox_small.png
```

### cat

```
rpa2src cat <input> <logical-path> [--decompile]
```

```
rpa2src cat MyVN-1.2-pc gui/textbox.png > textbox.png
rpa2src cat MyVN-1.2-pc screens.rpyc --decompile | less
```

### ast

```
rpa2src ast <file.rpyc> [--format {tree,json}] [--slot {1,2}] [--no-pyexpr] [--comparable]
```

`--comparable` убирает номера строк и имена, чтобы выводы разных компиляций можно было
сравнивать через `diff`.

### inject

```
rpa2src inject <input> [-o DIR] [--what {auto,scripts,all}] [--include GLOB]...
               [--timeout SEC] [--no-launch] [--yes] [--if-exists ...]
rpa2src inject <input> --remove
```

Ставит в `game/` читаемый injector, запускает игру, ждёт, пока она сама отдаст свои
скрипты и файлы, закрывает её и убирает за собой. Результат — папка дампа, которую
`convert` подхватит автоматически. Как это устроено — в
[DESIGN.md §5.10](DESIGN.md#510-inject--режим-внедрения).

| Опция | По умолчанию | Описание |
|---|---|---|
| `-o, --output DIR` | `<input>-dump` рядом со входом | куда писать дамп |
| `--what {auto,scripts,all}` | `auto` | `auto` — скрипты + файлы, которые офлайн не прочитались или выглядят зашифрованными; `scripts` — только скрипты; `all` — всё, что видит игра (может занять столько же места, сколько сама игра) |
| `--include GLOB` | | добавить файлы в список снятия (повторяемая) |
| `--timeout SEC` | `300` | сколько ждать дамп; потом игра закрывается, код выхода 5 |
| `--no-launch` | | только поставить injector; игру запускает пользователь (Steam, Wine, нестандартный лаунчер), rpa2src ждёт и показывает прогресс |
| `--yes` | | не спрашивать подтверждение запуска |
| `--remove` | | убрать injector и всё, что rpa2src добавил в папку игры, по журналу (если прошлый запуск оборвался) |

Работает для PC (Windows, Linux) и macOS. Android и web не поддерживаются. Если папка
игры недоступна для записи — ошибка с подсказкой скопировать игру.

```
$ rpa2src inject ~/Games/ProtectedVN-pc
ProtectedVN · Ren'Py 8.2.1 (py3) · pc
Offline pass: 41 scripts unreadable (RPYC031: custom loads in game/protect.rpy:12)
              1 208 files look encrypted (signature mismatch)

This will RUN THE GAME so it can decrypt its own files.
  injector  ~/Games/ProtectedVN-pc/game/zzz_rpa2src_inject.rpy  (plain text, read it if you like)
  dump      ~/Games/ProtectedVN-pc-dump
Continue? [y/N] y

  ✓ Launch      ProtectedVN.sh (pid 41233)                1.8s
  ✓ Scripts     41/41                                     0.7s
  ✓ Files       1 208/1 208 · 512 MiB                     6.2s
  ✓ Cleanup     game closed · injector removed

Dump ready: ~/Games/ProtectedVN-pc-dump
Next: rpa2src convert ~/Games/ProtectedVN-pc    (the dump is picked up automatically)
```

То же одной командой: `rpa2src convert ~/Games/ProtectedVN-pc --inject`.

### verify

```
rpa2src verify <project> [--against <input>]
               (--sdk PATH | --sdk-version VER [--download])
               [--keep-temp] [--yes] [--json]
```

- `--against` по умолчанию берётся из manifest проекта.
- Перед запуском показывается предупреждение: компиляция в SDK исполняет `init`-код игры.
  `--yes` подтверждает без вопроса (для CI).

```
$ rpa2src verify ~/Games/MyVN-1.2-pc-src --sdk-version 7.4.11 --download
Compiling with Ren'Py SDK 7.4.11 (cached) …
  identical    54
  equivalent    3   (init offset reconstructed)
  differs       1   game/chapters/ch3.rpy: stmts[118].items[2].condition
Verdict: 57/58 match.
```

### plugins

```
rpa2src plugins [--json]
```

Показывает плагины, их точки расширения и откуда они загружены (entry point или
`--plugin`).

---

## Коды выхода

| Код | Значение |
|---|---|
| `0` | успех (могут быть предупреждения) |
| `1` | ошибка: вход не распознан, нет прав, фатальный сбой |
| `2` | неверные аргументы |
| `3` | частичный успех: проект собран, но есть `fallback`/`failed`; или предупреждения при `--strict` |
| `4` | `verify`: найдены расхождения |
| `5` | `inject`: игра не создала дамп (упала или истёк таймаут); показан `traceback.txt` игры |
| `130` | прервано (Ctrl+C); manifest сохранён, можно продолжить с `--resume` |

## Потоки вывода и JSON

- stdout — данные, stderr — сообщения для человека и прогресс.
- `inspect`, `ls`, `plugins`, `verify` с `--json` выводят **один JSON-документ** с полем
  `"schema"`.
- `convert`, `extract`, `decompile`, `inject` с `--json` выводят **NDJSON-события**, по
  одному на строку:

```
{"v":1,"type":"stage","stage":"inject","state":"start","pid":41233}
{"v":1,"type":"stage","stage":"assets","state":"start","total":4754}
{"v":1,"type":"progress","stage":"assets","done":2901,"total":4754,"bytes":1503238553,"bytes_total":2480000000}
{"v":1,"type":"item","stage":"decompile","path":"game/chapters/ch1.rpy","status":"written"}
{"v":1,"type":"diag","code":"DEC031","level":"warning","path":"game/screens.rpy","line":212,"message":"unknown screen displayable 'my_bar'","hint":"--sl-displayable my_bar=my_bar-0"}
{"v":1,"type":"summary","status":"partial","exit_code":3,"written":4811,"fallback":1,"failed":0,"skipped":14,"output":"/home/u/Games/MyVN-1.2-pc-src"}
```

Набор типов событий стабилен в пределах `"v"`; новые поля могут добавляться без смены
версии. На этом потоке можно строить GUI-обёртки.

## Политика `--if-exists`

| Значение | Поведение |
|---|---|
| `fail` (по умолчанию) | если каталог существует и не пуст — ошибка с подсказкой |
| `resume` | только если внутри manifest от того же входа и той же мажорной версии rpa2src; доделывает недостающее |
| `overwrite` | удаляет **только файлы из прошлого manifest** и собирает заново; чужие файлы не трогает, а если они мешают — ошибка |

## Конфиг

TOML. Секции — команды, `[global]` — общие опции; ключи — длинные имена опций с `_`
вместо `-`.

```toml
[global]
jobs = 6

[convert]
names = "old-game"
git = true
report = "html"

[decompile]
init_offset = "auto"
sl_displayable = ["my_bar=my_bar-0", "hud=hud-many"]
```

Приоритет: аргументы CLI > переменные окружения > конфиг > умолчания. Конфиг не может
исполнять код и подключать плагины.

## Переменные окружения

| Переменная | Значение |
|---|---|
| `RPA2SRC_CONFIG` | путь к конфигу |
| `RPA2SRC_JOBS` | то же, что `--jobs` |
| `RPA2SRC_CACHE_DIR` | кеш SDK для `verify` (по умолчанию — платформенный cache dir) |
| `RPA2SRC_LANG` | язык сообщений |
| `NO_COLOR` | отключить цвет |

## Перетаскивание на `rpa2src.exe` (Windows)

- `rpa2src.exe <путь>` = `convert <путь>` с умолчаниями.
- Если у процесса своя консоль (запущен не из терминала), в конце выводится
  «Press Enter to close»: и при успехе, и при ошибке окно не закрывается молча.
- Если `<путь>-src` уже есть и это наш проект от того же входа, программа спрашивает
  `[R]esume / [O]verwrite / [C]ancel`. В неинтерактивном режиме — ошибка с подсказкой.

## Рецепты

```sh
# Посмотреть, что внутри, ничего не распаковывая
rpa2src inspect ~/Games/MyVN-1.2-pc

# Полный проект с git — основа для мода
rpa2src convert ~/Games/MyVN-1.2-pc -o ~/dev/myvn --git

# Только скрипты, без гигабайтов ассетов (например, для перевода)
rpa2src convert ~/Games/MyVN-1.2-pc --assets skip

# Только музыка
rpa2src extract ~/Games/MyVN-1.2-pc --kind audio -o music

# В каком архиве лежит файл и не перекрыт ли он
rpa2src ls ~/Games/MyVN-1.2-pc -l --include 'gui/textbox*'

# Посмотреть один экран
rpa2src cat ~/Games/MyVN-1.2-pc screens.rpyc --decompile | less

# Проверить точность декомпиляции
rpa2src verify ~/dev/myvn --sdk-version 7.4.11 --download

# Игра со своим шифрованием: снять дамп запуском игры и собрать проект
rpa2src convert ~/Games/ProtectedVN-pc --inject

# То же, но игру запускаю сам (например, через Steam)
rpa2src inject ~/Games/ProtectedVN-pc --no-launch
rpa2src convert ~/Games/ProtectedVN-pc
```
