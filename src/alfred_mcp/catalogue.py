"""What Alfred 5 node types look like on disk.

Settings and defaults were taken from the property lists Alfred 5.8 writes.
"""

from dataclasses import dataclass, field
from typing import Any

PREFIX = "alfred.workflow."

CONDITION = {
    "inputstring": "",
    "matchcasesensitive": False,
    "matchmode": 0,
    "matchstring": "",
    "outputlabel": "",
}


@dataclass(frozen=True)
class NodeType:
    version: int
    about: str
    defaults: dict[str, Any] = field(default_factory=dict)
    # Settings Alfred only writes in some cases, with an example of their type.
    optional: dict[str, Any] = field(default_factory=dict)


_SKIP_UA = {"skipuniversalaction": False}
_SPOTLIGHT = [
    {"field": name, "not": False, "split": True, "value": "{query}", "words": True}
    for name in (
        "kMDItemDisplayName",
        "kMDItemAlternateNames",
        "kMDItemFinderComment",
    )
]

NODE_TYPES: dict[str, NodeType] = {
    "input.keyword": NodeType(
        1,
        "Typed keyword. argumenttype: 0 required, 1 optional, 2 none.",
        {
            "argumenttype": 2,
            "keyword": "",
            "subtext": "",
            "text": "",
            "withspace": False,
        },
        _SKIP_UA,
    ),
    "input.scriptfilter": NodeType(
        3,
        "Keyword whose script prints Alfred JSON results. argumenttype as for "
        "input.keyword; scriptargtype: 0 {query} in the text, 1 passed as argv.",
        {
            "alfredfiltersresults": False,
            "alfredfiltersresultsmatchmode": 0,
            "argumenttreatemptyqueryasnil": True,
            "argumenttrimmode": 0,
            "argumenttype": 1,
            "escaping": 102,
            "keyword": "",
            "queuedelaycustom": 3,
            "queuedelayimmediatelyinitially": True,
            "queuedelaymode": 0,
            "queuemode": 1,
            "runningsubtext": "",
            "script": "",
            "scriptargtype": 1,
            "scriptfile": "",
            "subtext": "",
            "title": "",
            "type": 11,
            "withspace": True,
        },
        _SKIP_UA,
    ),
    "input.listfilter": NodeType(
        1,
        "Fixed list. items is JSON text: [{title, subtitle, arg}].",
        {
            "argumenttrimmode": 0,
            "argumenttype": 1,
            "fixedorder": False,
            "items": "[]",
            "keyword": "",
            "matchmode": 0,
            "runningsubtext": "",
            "subtext": "",
            "title": "",
            "withspace": True,
        },
        _SKIP_UA,
    ),
    "input.filefilter": NodeType(
        2,
        "File search. types are UTIs, scopes are folders.",
        {
            "anchorfields": True,
            "argumenttrimmode": 0,
            "argumenttype": 0,
            "daterange": 0,
            "fields": _SPOTLIGHT,
            "includesystem": False,
            "keyword": "",
            "limit": 0,
            "runningsubtext": "",
            "scopes": [],
            "sortmode": 0,
            "subtext": "",
            "title": "",
            "types": [],
            "withspace": True,
        },
        _SKIP_UA,
    ),
    "trigger.hotkey": NodeType(
        2,
        "Keyboard shortcut. Leave hotkey out so the user can record one in Alfred.",
        {
            "action": 0,
            "argument": 0,
            "focusedappvariable": False,
            "focusedappvariablename": "",
            "leftcursor": False,
            "modsmode": 0,
            "relatedAppsMode": 0,
        },
        {"hotkey": 0, "hotmod": 0, "hotstring": "", "relatedApps": []},
    ),
    "trigger.external": NodeType(
        1,
        "Started by alfred_run_trigger or AppleScript. Needs a workflow bundle ID.",
        {"availableviaurlhandler": False, "triggerid": ""},
    ),
    "trigger.universalaction": NodeType(
        1,
        "Action on selected text, URLs or files.",
        {
            "acceptsfiles": False,
            "acceptsmulti": 0,
            "acceptstext": True,
            "acceptsurls": False,
            "name": "",
        },
    ),
    "trigger.action": NodeType(
        1, "File action.", {"acceptsmulti": 0, "filetypes": [], "name": ""}
    ),
    "trigger.fallback": NodeType(1, "Fallback search.", {"subtext": "", "text": ""}),
    "trigger.snippet": NodeType(
        1,
        "Snippet text. The user sets the snippet in Alfred.",
        {"focusedappvariable": False, "focusedappvariablename": ""},
    ),
    "action.script": NodeType(
        2,
        "Run Script. type is a language name; for 'external' set scriptfile. "
        "scriptargtype: 0 {query} in the text, 1 passed as argv.",
        {
            "concurrently": False,
            "escaping": 102,
            "script": "",
            "scriptargtype": 1,
            "scriptfile": "",
            "type": 11,
        },
    ),
    "action.openurl": NodeType(
        1,
        "Open a URL.",
        {
            "browser": "",
            "skipqueryencode": False,
            "skipvarencode": False,
            "spaces": "",
            "url": "{query}",
        },
        {"utf8": True},
    ),
    "action.openfile": NodeType(3, "Open a file.", {"openwith": "", "sourcefile": ""}),
    "action.revealfile": NodeType(1, "Reveal in Finder.", {"path": ""}),
    "action.browseinterminal": NodeType(1, "Open in Terminal.", {"path": ""}),
    "action.browseinalfred": NodeType(
        1,
        "Browse a folder in Alfred.",
        {
            "path": "",
            "sortBy": 0,
            "sortDirection": 0,
            "sortFoldersAtTop": False,
            "sortOverride": False,
            "stackBrowserView": False,
        },
    ),
    "action.actioninalfred": NodeType(
        1, "Show Alfred's action list.", {"jumpto": "", "path": "", "type": 1}
    ),
    "action.terminalcommand": NodeType(
        1, "Run a command in Terminal.", {"escaping": 0, "script": ""}
    ),
    "output.notification": NodeType(
        1,
        "Post a notification.",
        {
            "lastpathcomponent": False,
            "onlyshowifquerypopulated": False,
            "removeextension": False,
            "text": "{query}",
            "title": "",
        },
    ),
    "output.clipboard": NodeType(
        3,
        "Copy to clipboard, and paste if autopaste.",
        {
            "autopaste": False,
            "clipboardtext": "{query}",
            "ignoredynamicplaceholders": False,
            "transient": False,
        },
        {"clipboardtextrtf": ""},
    ),
    "output.largetype": NodeType(
        3,
        "Show large text.",
        {
            "alignment": 0,
            "backgroundcolor": "",
            "fadespeed": 0,
            "fillmode": 0,
            "font": "",
            "ignoredynamicplaceholders": False,
            "largetypetext": "{query}",
            "textcolor": "",
            "wrapat": 50,
        },
    ),
    "output.playsound": NodeType(
        1, "Play a sound.", {"soundname": "", "systemsound": True}
    ),
    "output.writefile": NodeType(
        1,
        "Write a text file.",
        {
            "adduuid": False,
            "allowemptyfiles": False,
            "createintermediatefolders": True,
            "filename": "",
            "filetext": "{query}",
            "ignoredynamicplaceholders": False,
            "relativepathmode": 0,
            "type": 1,
        },
    ),
    "output.callexternaltrigger": NodeType(
        1,
        "Call an external trigger, in this workflow (self) or by bundle ID.",
        {
            "externaltriggerid": "",
            "passinputasargument": True,
            "passvariables": True,
            "workflowbundleid": "self",
        },
    ),
    "output.dispatchkeycombo": NodeType(
        1,
        "Press keys. keymod uses the same numbers as connection modifiers.",
        {
            "count": 1,
            "keychar": "",
            "keycode": -1,
            "keymod": 0,
            "overridewithargument": False,
        },
    ),
    "utility.argument": NodeType(
        1,
        "Set the argument and variables passed on.",
        {"argument": "{query}", "passthroughargument": False, "variables": {}},
    ),
    "utility.conditional": NodeType(
        1,
        "Branch. Each condition is {inputstring, matchmode, matchstring, "
        "matchcasesensitive, outputlabel}; connect a branch by its outputlabel.",
        {"conditions": [], "elselabel": "else", "hideelse": False},
    ),
    "utility.junction": NodeType(1, "Joins connections. No settings."),
    "utility.split": NodeType(
        1,
        "Split the argument into variables.",
        {
            "delimiter": ",",
            "discardemptyarguments": False,
            "outputas": 0,
            "trimarguments": True,
            "variableprefix": "split",
        },
    ),
    "utility.replace": NodeType(
        2,
        "Replace text.",
        {
            "matchmode": 0,
            "matchstring": "",
            "regexcaseinsensitive": False,
            "regexmultiline": False,
            "replacestring": "",
        },
    ),
    "utility.transform": NodeType(1, "Change case, trim and similar.", {"type": 0}),
    "utility.delay": NodeType(1, "Wait. seconds is text.", {"seconds": "1"}),
    "utility.dialog": NodeType(
        1,
        "Ask with up to three buttons.",
        {
            "button1": "OK",
            "button2": "",
            "button3": "",
            "description": "",
            "title": "",
        },
    ),
    "utility.debug": NodeType(
        1,
        "Write to Alfred's debugger.",
        {"argument": "{query}", "cleardebuggertext": False, "processoutputs": True},
    ),
    "utility.hidealfred": NodeType(1, "Hide Alfred's window.", {"unstackview": False}),
    "utility.json": NodeType(1, "Set argument, variables or config.", {"json": ""}),
    "utility.expression": NodeType(1, "Evaluate a sum.", {"expression": ""}),
    "utility.file": NodeType(
        1, "Read file details.", {"fileutivariablename": "", "outputfileuti": False}
    ),
    "userinterface.text": NodeType(
        1,
        "Show or edit text.",
        {
            "behaviour": 0,
            "fontmode": 0,
            "fontsizing": 0,
            "footertext": "",
            "inputfile": "",
            "inputtype": 0,
            "loadingtext": "",
            "outputmode": 0,
            "scriptinput": 0,
            "spellchecking": 0,
            "stackview": False,
        },
    ),
    "userinterface.image": NodeType(
        1, "Show an image.", {"imageresizemode": 0, "stackview": True}
    ),
    "userinterface.grid": NodeType(
        1,
        "Show results as a grid.",
        {
            "columncount": 3,
            "filterable": True,
            "fixedorder": True,
            "imageaspect": 0,
            "inputfile": "",
            "inputtype": 0,
            "loadingtext": "",
            "showsubtitles": True,
            "showtitles": True,
            "subtitlesinfooter": True,
            "titlesinfooter": False,
        },
    ),
    "automation.task": NodeType(
        1,
        "Alfred Automation Task, identified by taskuid.",
        {"tasksettings": {}, "taskuid": ""},
    ),
}
