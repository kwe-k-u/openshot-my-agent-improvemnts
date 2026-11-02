"""
 @file
 @brief Typo checking: the Windows spell checker (the one behind Windows auto-correct), or any chat model

 Both return the same thing, a list of Fix objects: the wrong text, what it could be, and where it is. Nothing here
 changes any text. The caller shows the fixes to the user and applies only the ones that are accepted.

 "windows" uses the system's ISpellChecker COM service (Windows 8 and later, with the language's dictionary installed
 in Settings > Time & Language). "model" posts the text to an OpenAI-compatible /chat/completions endpoint that the
 user configured in Preferences (a local Ollama or LM Studio, or a hosted API); that is the only time text leaves
 this computer, and only when that mode is chosen.
"""

import ctypes
import json
import os
import re
import urllib.error
import urllib.request
from ctypes import POINTER, byref, c_int, c_uint, c_ulong, c_void_p, c_wchar_p

from classes.logger import log


class Fix:
    def __init__(self, start, length, wrong, suggestions, action="replace"):
        self.start, self.length, self.wrong = start, length, wrong
        self.suggestions = suggestions          # best first
        self.action = action                    # "replace" or "delete" (a repeated word)

    @property
    def best(self):
        return "" if self.action == "delete" else (self.suggestions[0] if self.suggestions else "")


# ---------------------------------------------------------------- Windows spell checker (ctypes COM)

class _GUID(ctypes.Structure):
    _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint16), ("c", ctypes.c_uint16), ("d", ctypes.c_ubyte * 8)]

    @classmethod
    def parse(cls, text):
        import uuid
        raw = uuid.UUID(text)
        return cls(raw.time_low, raw.time_mid, raw.time_hi_version,
                   (ctypes.c_ubyte * 8)(raw.clock_seq_hi_variant, raw.clock_seq_low, *raw.node.to_bytes(6, "big")))


CLSID_FACTORY = "7AB36653-1796-484B-BDFA-E74F1DB7C1DC"
IID_FACTORY = "8E018A9D-2415-4677-BF08-794EA61F94BB"


def _method(obj, index, restype, *argtypes):
    """The index-th method of a COM object, called with the object as first argument."""
    vtable = ctypes.cast(ctypes.cast(obj, POINTER(c_void_p))[0], POINTER(c_void_p))
    proto = ctypes.WINFUNCTYPE(restype, c_void_p, *argtypes)
    return lambda *args: proto(vtable[index])(obj, *args)


def _release(obj):
    if obj:
        _method(obj, 2, c_ulong)()


class WindowsSpellChecker:
    """One checker per language. Create, use and drop on the same thread (the UI thread)."""

    def __init__(self, language="en-US"):
        if os.name != "nt":
            raise OSError("The Windows spell checker is only available on Windows")
        ole32 = ctypes.windll.ole32
        ole32.CoInitializeEx(None, 2)           # apartment threaded; fine if already initialised
        factory = c_void_p()
        hr = ole32.CoCreateInstance(byref(_GUID.parse(CLSID_FACTORY)), None, 1, byref(_GUID.parse(IID_FACTORY)),
                                    byref(factory))
        if hr != 0 or not factory:
            raise OSError("Windows spell checking is not available (0x%08X)" % (hr & 0xFFFFFFFF))
        self.factory = factory
        supported = c_int()
        _method(factory, 4, ctypes.HRESULT, c_wchar_p, POINTER(c_int))(language, byref(supported))
        if not supported.value:
            _release(factory)
            raise OSError("Windows has no spelling dictionary for %s (add the language in Settings > Time & Language)"
                          % language)
        checker = c_void_p()
        _method(factory, 5, ctypes.HRESULT, c_wchar_p, POINTER(c_void_p))(language, byref(checker))
        self.checker = checker
        self.language = language

    def close(self):
        _release(getattr(self, "checker", None))
        _release(getattr(self, "factory", None))
        self.checker = self.factory = None

    def suggestions(self, word, limit=5):
        found = []
        enum = c_void_p()
        _method(self.checker, 5, ctypes.HRESULT, c_wchar_p, POINTER(c_void_p))(word, byref(enum))
        if not enum:
            return found
        try:
            next_string = _method(enum, 3, ctypes.HRESULT, c_ulong, POINTER(c_void_p), POINTER(c_ulong))
            while len(found) < limit:
                text, fetched = c_void_p(), c_ulong(0)
                next_string(1, byref(text), byref(fetched))
                if not fetched.value or not text:
                    break
                found.append(ctypes.wstring_at(text.value))
                ctypes.windll.ole32.CoTaskMemFree(text)
        finally:
            _release(enum)
        return found

    def check(self, text):
        """The mistakes in `text`, in order."""
        fixes = []
        enum = c_void_p()
        _method(self.checker, 4, ctypes.HRESULT, c_wchar_p, POINTER(c_void_p))(text, byref(enum))
        if not enum:
            return fixes
        try:
            next_error = _method(enum, 3, ctypes.HRESULT, POINTER(c_void_p))
            while True:
                error = c_void_p()
                if next_error(byref(error)) != 0 or not error:
                    break
                try:
                    start, length, action = c_uint(), c_uint(), c_int()
                    _method(error, 3, ctypes.HRESULT, POINTER(c_uint))(byref(start))
                    _method(error, 4, ctypes.HRESULT, POINTER(c_uint))(byref(length))
                    _method(error, 5, ctypes.HRESULT, POINTER(c_int))(byref(action))
                    wrong = text[start.value:start.value + length.value]
                    if action.value == 3:       # delete: a repeated word
                        fixes.append(Fix(start.value, length.value, wrong, [], "delete"))
                        continue
                    replacement = c_void_p()
                    suggestions = []
                    if action.value == 2:       # replace: Windows is sure what was meant (its auto-correct)
                        _method(error, 6, ctypes.HRESULT, POINTER(c_void_p))(byref(replacement))
                        if replacement:
                            suggestions.append(ctypes.wstring_at(replacement.value))
                            ctypes.windll.ole32.CoTaskMemFree(replacement)
                    suggestions += [s for s in self.suggestions(wrong) if s not in suggestions]
                    if suggestions:
                        fixes.append(Fix(start.value, length.value, wrong, suggestions))
                finally:
                    _release(error)
        finally:
            _release(enum)
        return fixes


# ---------------------------------------------------------------- any chat model (OpenAI-compatible)

PROMPT = ("You fix typing mistakes. From the text the user sends, list ONLY clear spelling or typing mistakes "
          "(not style, grammar choices, names, slang or deliberate spellings). Reply with JSON only, shaped as "
          '{"fixes": [{"wrong": "teh", "right": "the"}]}. If there are no mistakes reply {"fixes": []}.')


def model_fixes(text, url, model, key="", timeout=40):
    """Ask a chat model. Returns Fix objects located in `text`. Raises OSError with a readable message on failure."""
    if not url or not model:
        raise OSError("Set the model address and name in Preferences > General first")
    endpoint = url.rstrip("/")
    if not endpoint.endswith("/chat/completions"):
        endpoint += "/chat/completions"
    body = json.dumps({"model": model, "temperature": 0,
                       "messages": [{"role": "system", "content": PROMPT}, {"role": "user", "content": text}]}).encode()
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    try:
        request = urllib.request.Request(endpoint, data=body, headers=headers, method="POST")
        with urllib.request.urlopen(request, timeout=timeout) as response:    # nosec B310 - address set by the user
            reply = json.loads(response.read().decode("utf-8"))
        content = reply["choices"][0]["message"]["content"]
    except (urllib.error.URLError, OSError, ValueError, KeyError, IndexError) as ex:
        raise OSError("The model did not answer: %s" % ex) from ex
    match = re.search(r"\{.*\}", content, re.S)
    try:
        listed = json.loads(match.group(0)).get("fixes", []) if match else []
    except ValueError:
        listed = []
    fixes, used = [], set()
    for entry in listed:
        wrong, right = str(entry.get("wrong", "")), str(entry.get("right", ""))
        if not wrong or not right or wrong == right:
            continue
        at = text.find(wrong)
        while at != -1 and any(at < end and at + len(wrong) > begin for begin, end in used):
            at = text.find(wrong, at + 1)
        if at == -1:
            continue
        used.add((at, at + len(wrong)))
        fixes.append(Fix(at, len(wrong), wrong, [right]))
    return sorted(fixes, key=lambda f: f.start)


def apply_fixes(text, chosen):
    """`chosen` is a list of (Fix, replacement text). Applied from the end so positions stay right."""
    for fix, replacement in sorted(chosen, key=lambda pair: pair[0].start, reverse=True):
        text = text[:fix.start] + replacement + text[fix.start + fix.length:]
    return re.sub(r"  +", " ", text) if any(f.action == "delete" for f, _ in chosen) else text


def find_fixes(text, settings):
    """Check `text` the way Preferences says. Returns (fixes, note); note is a message when checking was not possible."""
    mode = settings.get("typo-check")
    if mode == "off" or not text.strip():
        return [], ""
    try:
        if mode == "model":
            return model_fixes(text, settings.get("typo-model-url"), settings.get("typo-model-name"),
                               settings.get("typo-model-key")), ""
        checker = WindowsSpellChecker(settings.get("typo-language") or "en-US")
        try:
            return checker.check(text), ""
        finally:
            checker.close()
    except OSError as ex:
        log.info("Typo check unavailable: %s", ex)
        return [], str(ex)
    except Exception as ex:    # pylint: disable=broad-except
        log.warning("Typo check failed", exc_info=True)
        return [], "Typo checking failed: %s" % ex
