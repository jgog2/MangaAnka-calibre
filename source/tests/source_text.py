"""Source-contract helpers shared by tests that inspect production text."""
import re

_WRAPPED = re.compile(r"""\btr\(('(?:[^'\\\n]|\\.)*'|"(?:[^"\\\n]|\\.)*")\)""")


def untranslated(source):
    """Drop tr() around literals so contracts assert wording, not localization."""
    return _WRAPPED.sub(r'\1', source)
