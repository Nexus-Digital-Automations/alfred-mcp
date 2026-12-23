"""Alfred's numbers for script languages and modifier keys.

The language numbers were measured by running each one in Alfred 5.8.
"""

LANGUAGES = {
    "bash": 0,
    "php": 1,
    "ruby": 2,
    "perl": 4,
    "zsh": 5,
    "applescript": 6,
    "javascript": 7,
    "external": 8,
    "python3": 9,
    "swift": 10,
    "zsh-no-rcs": 11,
}
LANGUAGE_NAMES = {number: name for name, number in LANGUAGES.items()}
EXTERNAL = LANGUAGES["external"]

MODIFIERS = {
    "shift": 1 << 17,
    "ctrl": 1 << 18,
    "alt": 1 << 19,
    "cmd": 1 << 20,
    "fn": 1 << 23,
}
