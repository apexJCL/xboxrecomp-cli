"""PowerShell literals, for the scripts the CLI sends to the Windows PC.

One place for the quoting, so every script gets the same rules."""

import re

# PowerShell ends a single-quoted string at any of these, not only at the
# ASCII quote, and reads each one doubled as one literal quote. An
# argument holding a typographic quote (a file name, a commit subject)
# would otherwise end the literal and run the rest as code.
SINGLE_QUOTES = "'‘’‚‛"
_QUOTE_RE = re.compile("([%s])" % SINGLE_QUOTES)


def escape(s):
    """s as the inside of a single-quoted PowerShell string."""
    return _QUOTE_RE.sub(r"\1\1", str(s))


def quote(s):
    """s as a single-quoted PowerShell literal."""
    return "'" + escape(s) + "'"


def native_arg_problem(s):
    """Why s would not reach a native command (`& exe @args`) as itself
    under Windows PowerShell 5.1, or None. 5.1 drops an empty string,
    passes a double quote unescaped, and wraps an argument holding a space
    in double quotes without escaping a trailing backslash, which then
    escapes the closing quote."""
    s = str(s)
    if s == "":
        return "an empty argument (Windows PowerShell 5.1 drops it)"
    if '"' in s:
        return "a double quote (Windows PowerShell 5.1 passes it unescaped)"
    if s.endswith("\\"):
        return "a trailing backslash (it would escape the quote PowerShell adds)"
    return None
