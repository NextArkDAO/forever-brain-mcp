"""Refuse suspect portable data without including input in diagnostics."""
import math
import re
import unicodedata
from urllib.parse import unquote

# Require cleartext, reviewed data. Reject common secret and personal identifiers
# even if the caller would otherwise omit the field during projection.
UNSAFE_FIELD = re.compile(
    r"(?:secret|password|passwd|passphrase|apikey|accesskey|privatekey|signingkey|"
    r"credential|authorization|bearer|sessionid|cookie|mnemonic|seedphrase|"
    r"token(?!s$)|oauth|clientid|envvar|dotenv|"
    r"socialsecurity|ssn|passport|taxid|birthdate|dateofbirth|phone|email|"
    r"personaldata|fullname|firstname|lastname|streetaddress|homeaddress|"
    r"financial|finance|bank|aba(?:number|routing)|routingnumber|accountnumber|"
    r"creditcard|debitcard|cardnumber|cardholder|balance|payroll|salary|"
    r"cvv|cvc|iban|networth|statement|transactionhistory|personalexpense|"
    r"walletaddress|medicalrecord)"
)
SENSITIVE = re.compile(
    r"-----\s*BEGIN[^\n]*PRIVATE\s*KEY|"
    r"\b(?:bearer|basic)\s+[^\s]+|\b(?:glpat-|gh[pousr]_|github_pat_|xox[baprs]-|xapp-|"
    r"sk-(?:proj-|ant-)?|[sr]k_(?:live|test)_|AIza|AKIA|ASIA|hf_|pypi-|npm_|ya29\.|1//)[\w.+/=-]{6,}|"
    r"\beyJ[\w-]+\.[\w-]+\.[\w-]+|://[^/\s]*@|"
    r"\b(?:api[ _-]?key|secret|password|passwd|passphrase|token|oauth|"
    r"(?:access|refresh|auth|id)[ _-]?token|private[ _-]?key|seed[ _-]?phrase|"
    r"mnemonic|full[ _-]?name|home[ _-]?address|x[ _-]?auth|"
    r"ach|debit|credit|statement|invoice|transaction|paycheck|paystub|"
    r"bank(?:ing)?|financial|personal[ _-]?finance|credit[ _-]?card|debit[ _-]?card|"
    r"card[ _-]?number|account[ _-]?(?:number|balance|no)|routing(?:[ _-]?number)?|"
    r"transaction[ _-]?(?:history|list)|salary|payroll|net[ _-]?worth|tax[ _-]?(?:id|return)|"
    r"ssn|social[ _-]?security|passport|dob|date of birth|iban|cvv|cvc)\b|"
    r"(?:^|[\s/])\.env\b|(?:^|[\s;,#])(?:export\s+)?[a-z_][\w.-]*\s*=\s*\S+|"
    r"(?<![\w.+-])[\w.+-]+@[\w.-]+\.[a-z]{2,}|(?:/Users/|/home/|[a-z]:\\Users\\)[^\s/\\]+|"
    r"(?<!\d)\d{3}[- ]\d{2}[- ]\d{4}(?!\d)|"
    r"(?<!\w)(?:\+?\d{1,3}[ .-]?)?\(?\d{3}\)?[ .-]?\d{3}[ .-]?\d{4}(?!\w)|"
    r"(?<!\w)(?:\d[ -]?){13,19}(?!\w)|\b[a-z]{2}\d\d(?: ?[a-z0-9]){11,30}\b|"
    r"(?<!\w)\d{9}(?!\w)|(?<!\w)\+\d(?:[ .()\-]*\d){8,14}(?!\w)|"
    r"\b\d{4}[-/]\d\d[-/]\d\d[,\t|][^\n]{0,160}[,\t|]\s*[-+]?\d|"
    r"\b(?:USD|EUR|GBP|CAD|USDC)\s*[-+]?\s*\d|\d\s*(?:USD|EUR|GBP|CAD|USDC)\b|"
    r"[a-f0-9]{64,}|(?<![a-z0-9_+/=-])(?=[a-z0-9_+/=-]{40,})(?=[a-z0-9_+/=-]*[0-9])[a-z0-9_+/=-]{40,}|"
    r"[$€£]\s*\d|\b\d{1,6}\s+(?:[\w.-]+\s+){1,4}(?:street|road|avenue|boulevard|lane|drive|st|ave|blvd|dr|ln|rd)\b",
    re.I | re.M,
)
ASSIGNMENT = re.compile(r"""(?<![\w.-])([\w.-]{1,128})\s*['"]?\s*[:=]""")
HEX = re.compile(r"[A-Fa-f0-9]{64}")


def _fold(text):
    return "".join(c for c in unicodedata.normalize("NFKC", text)
                   if unicodedata.category(c) != "Cf")


def _key(text):
    return re.sub("[^a-z0-9]", "", _fold(text).lower())


def _reject():
    raise ValueError("sensitive or unsupported content refused")


def require_clean(value, _depth=0):
    """Raise ValueError for suspicious keys, values or non-JSON structures."""
    if _depth > 32:
        _reject()
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                _reject()
            if key in ("contains_private_memory", "contains_personal_data", "contains_secrets") and item is False:
                continue
            if key == "sha256" and isinstance(item, str) and HEX.fullmatch(item):
                continue
            name = _key(unquote(key))
            if (UNSAFE_FIELD.search(name) or name in {"env", "pin", "pan", "dob", "address",
                                                       "key", "auth", "xauth", "kty", "amount", "accountid",
                                                       "mobile", "patientid", "account", "transactions", "income", "expenses"}):
                _reject()
            require_clean(key, _depth + 1)
            require_clean(item, _depth + 1)
    elif isinstance(value, list):
        for item in value:
            require_clean(item, _depth + 1)
    elif isinstance(value, str):
        if len(value) > 65536 or "\x00" in value:
            _reject()
        value.encode("utf-8")
        text = _fold(value)
        for _ in range(4):
            if SENSITIVE.search(text) or any(UNSAFE_FIELD.search(_key(k)) for k in ASSIGNMENT.findall(text)):
                _reject()
            decoded = _fold(unquote(text))
            if decoded == text:
                break
            text = decoded
        else:
            _reject()
    elif type(value) in (float, int):
        if (isinstance(value, float) and not math.isfinite(value)) or abs(value) >= 10**8:
            _reject()
    elif value is not None and type(value) is not bool:
        _reject()
