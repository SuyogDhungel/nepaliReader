# -*- coding: utf-8 -*-
# Nepali Reader for NVDA - legacy (non-Unicode) Devanagari font converters.
# This module has no NVDA dependencies so it can be unit tested on its own.
#
# Supported encodings:
#   Nepali: Preeti, Kantipur, Sagarmatha, Fontasy Himali, PCS Nepali, Sumod-Acharya
#   Hindi:  Kruti Dev (010 and the common Kruti Dev family layout)
#
# The Kruti Dev rules are a port of kru2uni / @anthro-ai/krutidev-unicode (ISC licence).
# The Preeti-family character tables were cross-checked against npttf2utf.

import re
import unicodedata

# ---------------------------------------------------------------------------
# Unicode helpers
# ---------------------------------------------------------------------------

HALANT = "्"
NUKTA = "़"
I_SIGN = "ि"  # ि
CONSONANTS = set(chr(c) for c in range(0x0915, 0x093A)) | set(chr(c) for c in range(0x0958, 0x0960))
# dependent vowel signs and modifiers that can trail a consonant cluster
SIGNS = set("ािीुूृॄॅॆेैॉॊोौँंः")
MATRAS = set("ािीुूृॄॅॆेैॉॊोौ")
NASALS = set("ँं")

# Private-use markers used while converting
_I = ""     # ि typed before its consonant
_REPH = ""  # reph (र्) typed after its syllable
_MOD = ""   # Preeti 'm' modifier (प->फ, उ->ऊ, भ->झ, त्र->क्र, त्त->क्त)


_JOINERS = ("\u200c", "\u200d")


def _clusterStart(s, end):
	"""Given index `end` of the last consonant of a cluster, return the index of its first consonant."""
	i = end
	if i > 0 and s[i] == NUKTA:
		i -= 1
	while True:
		offset = 1
		if i >= 2 and s[i - 1] in _JOINERS and s[i - 2] == HALANT:
			offset = 2
		elif i >= 1 and s[i - 1] == HALANT:
			offset = 1
		else:
			break
		cons_idx = i - offset - 1
		if cons_idx >= 0 and s[cons_idx] == NUKTA:
			cons_idx -= 1
		if cons_idx >= 0 and s[cons_idx] in CONSONANTS:
			i = cons_idx
		else:
			break
	return i


def _clusterEnd(s, start):
	"""Given index `start` of a consonant, return index just past the full conjunct cluster."""
	i = start + 1
	n = len(s)
	if i < n and s[i] == NUKTA:
		i += 1
	while i < n and s[i] == HALANT:
		next_idx = i + 1
		if next_idx < n and s[next_idx] in _JOINERS:
			next_idx += 1
		if next_idx < n and s[next_idx] in CONSONANTS:
			i = next_idx + 1
			if i < n and s[i] == NUKTA:
				i += 1
		else:
			break
	return i


# ---------------------------------------------------------------------------
# Preeti family
# ---------------------------------------------------------------------------

PREETI_MAP = {
	# number row (unshifted keys give letters in Preeti; shifted give digits)
	"`": "ञ", "1": "ज्ञ", "2": "द्द", "3": "घ", "4": "द्ध", "5": "छ", "6": "ट", "7": "ठ",
	"8": "ड", "9": "ढ", "0": "ण्", "-": "(", "=": ".",
	"~": "ञ्", "!": "१", "@": "२", "#": "३", "$": "४", "%": "५", "^": "६", "&": "७",
	"*": "८", "(": "९", ")": "०", "_": ")", "+": "ं",
	# top row
	"q": "त्र", "w": "ध", "e": "भ", "r": "च", "t": "त", "y": "थ", "u": "ग", "i": "ष्",
	"o": "य", "p": "उ", "[": "ृ", "]": "े", "\\": HALANT,
	"Q": "त्त", "W": "ध्", "E": "भ्", "R": "च्", "T": "त्", "Y": "थ्", "U": "ग्", "I": "क्ष्",
	"O": "इ", "P": "ए", "{": _REPH, "}": "ै", "|": "्र",
	# home row
	"a": "ब", "s": "क", "d": "म", "f": "ा", "g": "न", "h": "ज", "j": "व", "k": "प",
	"l": _I, ";": "स", "'": "ु",
	"A": "ब्", "S": "क्", "D": "म्", "F": "ँ", "G": "न्", "H": "ज्", "J": "व्", "K": "प्",
	"L": "ी", ":": "स्", '"': "ू",
	# bottom row
	"z": "श", "x": "ह", "c": "अ", "v": "ख", "b": "द", "n": "ल", "m": _MOD,
	",": ",", ".": "।", "/": "र",
	"Z": "श्", "X": "ह्", "C": "ऋ", "V": "ख्", "B": "द्य", "N": "ल्", "M": "ः",
	"<": "?", ">": "श्र", "?": "रु",
	"„": "ध्र", "…": "‘", "ˆ": "फ्", "‰": "झ्", "‹": "ङ्घ",
	"‘": "ॅ", "“": "ँ", "Œ": "त्त्", "•": "ड्ड", "˜": "ऽ", "›": "द्र", "\xa1": "ज्ञ्",
	"\xa2": "द्घ", "\xa3": "घ्", "\xa4": "झ्", "\xa5": "र्‍", "\xa7": "ट्ट", "\xa9": "र",
	"\xaa": "ङ", "\xab": "्र", "\xac": "ु", "\xb0": "ङ्ढ", "\xb1": "+", "\xb4": "झ", "\xb6": "ठ्ठ",
	"\xb7": "ङ्ग", "·": "ङ्ग",
	"\xbf": "रू", "\xc5": "हृ", "\xc6": "”", "\xcb": "ङ्ग", "\xcc": "न्न", "\xcd": "ङ्क",
	"\xce": "ङ्ख", "\xd2": "\xa8", "\xd6": "=", "\xd7": "\xd7", "\xd8": "्य", "\xd9": ";",
	"\xda": "’", "\xdb": "!", "\xdc": "%", "\xdd": "ट्ठ", "\xdf": "द्म", "\xe5": "द्व",
	"\xe6": "“", "\xe7": "ॐ", "\xf7": "/",
	# Extended 100% full coverage additions across all legacy layouts:
	"‚": ")", "ƒ": "द्र", "†": "!", "‡": "े", "Š": "र्", "’": "’", "”": "”", "–": "–", "—": "—",
	"™": "र", "œ": "त्र्", "\xa0": " ", "\xa8": "ङ्ग", "\xad": "(", "\xae": "+",
	"\xb2": "२", "\xb3": "३", "\xb5": "झ", "\xb8": "ड्ड", "\xb9": "१", "\xba": "फ्",
	"\xbb": "", "\xc2": "र", "\xc7": "फ्", "\xc8": "ष", "\xc9": "स", "\xca": "ष्",
	"\xcf": "फ्", "\xd1": "ङ", "\xd4": "क्ष", "\xdc": "%", "\xde": "़", "\xe8": "द्भ", "\xe9": "ङ्ग",
	"\xec": "त्त्", "\xed": "ष", "\xf1": "ङ", "\xf8": "य्", "\xfa": "ू",
}


# Differences from Preeti for related fonts
_FONT_DIFFS = {
	"kantipur": {
		"F": "ा", "X": "हृ", "†": "!", "‹": "ङ्ग", "Œ": "त्त्", "“": "ँ",
		"™": "र", "›": "ऽ", "œ": "त्र्", "\xa5": "र्‍", "\xa8": "ङ्ग",
		"\xac": "…", "\xad": "(", "\xae": "र", "\xb5": "र", "\xba": "फ्", "\xc2": "र",
		"\xc8": "ष", "\xce": "फ्", "\xcf": "फ्", "\xd4": "क्ष", "\xf8": "य्",
	},
	"sagarmatha": {
		"‚": ")", "ƒ": "द्र", "„": HALANT, "†": ";", "‡": "े",
		"ˆ": "ृ", "Š": "र्", "‹": "ै", "Œ": "त्त्", "‘": "‘",
		"’": "’", "“": "ँ", "”": "”", "œ": "त्र्", "\xa4": "!",
		"\xa5": "र्‍", "\xac": "ु", "\xad": "(", "\xae": "र", "\xb0": "ङ्क", "\xb5": "झ",
		"\xb7": "ङ्ग", "\xb8": "ड्ड", "\xc5": "फ", "\xc7": "फ्", "\xc8": "ष", "\xc9": "स",
		"\xd2": "ू", "\xd4": "क्ष", "\xd9": "ह", "\xde": "ह्", "\xe8": "द्भ", "\xf8": "य्",
	},
	"himali": {
		"X": "हृ",
		"\xa4": "ँ", "\xa5": "र्‍", "\xad": "(", "\xae": "+", "\xb0": "ङ्क", "\xbb": "",
		"\xd1": "ङ", "\xd2": "ू", "\xd4": "क्ष", "\xd9": "ह", "\xda": "ु", "\xe9": "ङ्ग",
		"\xed": "ष", "\xf8": "य्", "\xfa": "ू",
	},
	"pcs": {
		"F": "ा", "C": "र्‍",
		"<": "्र", "?": "रू", "\xa4": "ँ", "\xa5": "ऋ", "\xa9": "?", "\xaa": "ञ", "\xae": "+",
		"\xb0": "ङ्क", "\xb7": "ट्ठ", "\xbf": "रु", "\xd2": "ू", "\xd4": "क्ष", "\xd9": "ह",
		"\xe9": "ङ्ग", "\xed": "ष", "\xf1": "ङ", "\xf8": "य्", "\xfa": "ू",
	},
}

# Fontasy Himali (FONTASY_HIMALI_TT) is not laid out like Preeti on the number row: the digit
# keys type the Nepali digits and Shift+digit types the letters (Preeti is the other way round),
# and ' / " give ू / ु (Preeti: ु / ू). Himalb and Himalli use the Preeti layout.
# ¶ is ठ्ठ as in Preeti: the font's own glyph has a closed ठ on top (लठ्ठा in telecom.pdf), and
# npttf2utf's FONTASY_HIMALI_TT table agrees.
_FONT_DIFFS["fontasy"] = dict(_FONT_DIFFS["himali"])
_FONT_DIFFS["fontasy"].update({
	"1": "१", "2": "२", "3": "३", "4": "४", "5": "५", "6": "६", "7": "७", "8": "८", "9": "९", "0": "०",
	"!": "ज्ञ", "@": "द्द", "#": "घ", "$": "द्ध", "%": "छ", "^": "ट", "&": "ठ", "*": "ड", "(": "ढ", ")": "ण्",
	"'": "ू", '"': "ु",
})

# Sumod-Acharya (also "Sumod Acharya", "Sumodbold"; its full name is "Himalaya") uses the Preeti
# layout, except where its own glyphs differ (checked on the font embedded in three real PDFs):
# Ë is ङ्क and Í is ङ्ग (मूल्याङ्कन, लैङ्गिक, ताप्लेजुङ्ग on the page), ¶ is ट्ठ (चिट्ठी), ¤ is "!",
# ‘ is a quote, ∙ is the same glyph as · (ङ्ग, कञ्चनजङ्गा), and ˆ „ … ¸ have no glyph at all: a page
# typed with Preeti's ˆ (cfˆgf]) shows "आ नो", so nothing is read for them.
_FONT_DIFFS["sumod"] = {
	"\xcb": "ङ्क", "\xcd": "ङ्ग", "\xb6": "ट्ठ", "\xa4": "!", "‘": "‘", "∙": "ङ्ग",
	"ˆ": "", "„": "", "…": "", "\xb8": "",
}

# Himalaya TT Font ("Himalaya", "HIMALAYATTFONT"): the Preeti layout, but its digit keys draw
# the Nepali digits, ! draws ङ्ग, and three glyphs sit on control codes 1-3 (ङ्ग, त्, ङ्ग), which a
# PDF gives as \x01-\x03 (they are passed on as Ł ł Ń so that they survive): checked against the
# glyphs embedded in two real PDFs (अङ्ग, जङ्गली, महत्व, प्रसङ्गले on the page)
_FONT_DIFFS["himalaya"] = {
	"1": "१", "2": "२", "3": "३", "4": "४", "5": "५", "6": "६", "7": "७", "8": "८", "9": "९", "0": "०",
	"!": "ङ्ग", "\u0141": "ङ्ग", "\u0142": "त्", "\u0143": "ङ्ग",
}
HIMALAYA_CONTROLS = str.maketrans({"\x01": "\u0141", "\x02": "\u0142", "\x03": "\u0143"})

# PCS NEPALI's actual number row is the reverse of Preeti (also confirmed
# by the upstream PCS table). Do not inherit Preeti's digits for this font.
_FONT_DIFFS["pcs"].update({
	"1": "१", "2": "२", "3": "३", "4": "४", "5": "५", "6": "६", "7": "७", "8": "८", "9": "९", "0": "०",
	"!": "ज्ञ", "@": "द्द", "#": "घ", "$": "द्ध", "%": "छ", "^": "ट", "&": "ठ", "*": "ड", "(": "ढ", ")": "ण्",
	"~": "ङ", "`": "ञ्",
})

_PREETI_FAMILY_MAPS = {"preeti": PREETI_MAP}
for _name, _diff in _FONT_DIFFS.items():
	_m = dict(PREETI_MAP)
	_m.update(_diff)
	_PREETI_FAMILY_MAPS[_name] = _m
_PREETI_FAMILY_MAPS["gorkhapatra"] = PREETI_MAP
_PREETI_FAMILY_MAPS["ganess"] = PREETI_MAP
_PREETI_FAMILY_MAPS["nayanepal"] = PREETI_MAP
# fonts typed exactly like Preeti (the Preeti-only typing rules below apply to them too)
_PREETI_TYPED = ("preeti", "sumod", "himalaya")
PREETI_TYPED = _PREETI_TYPED


def keyTable(encoding):
	"""The key -> letters table of a Preeti-family encoding (Preeti's for an unknown one)."""
	return _PREETI_FAMILY_MAPS.get(encoding, PREETI_MAP)


_PREETI_KEY_OF = {}
for _k, _v in PREETI_MAP.items():
	_PREETI_KEY_OF.setdefault(_v, _k)


def asPreetiKeys(keys, encoding):
	"""The keys of a font typed like Preeti rewritten as the Preeti keys that draw the same
	letters (Sumod-Acharya's Í is Preeti's Ë), so a word typed partly in each font can be
	converted as one word. A key with no glyph is dropped."""
	if encoding == "preeti":
		return keys
	table = keyTable(encoding)
	out = []
	for ch in keys:
		v = table.get(ch)
		if v is None or PREETI_MAP.get(ch) == v:
			out.append(ch)
		elif v:
			out.append(_PREETI_KEY_OF.get(v, ch))
	return "".join(out)

_MOD_BASES = {"उ": "ऊ", "भ": "झ", "प": "फ"}
_MOD_SKIPPABLE = SIGNS | {HALANT, "र", "य"}

_COMPOSE = [
	("ेा", "ाे"), ("ैा", "ाै"),  # े+ा / ै+ा typed in either order
	("अाे", "ओ"), ("अाै", "औ"), ("अा", "आ"), ("एे", "ऐ"), ("एै", "ऐ"),
	("अो", "ओ"), ("अौ", "औ"),
	("ाे", "ो"), ("ाै", "ौ"),
	("अाॅ", "ऑ"), ("ाॅ", "ॉ"),
]

_DEDUP = re.compile("([ँंेैुूाी])\\1+")
_DOUBLED_BY_RI = re.compile("([टड])ृ")


def _applyModifier(s):
	out = list(s)
	i = 0
	while i < len(out):
		if out[i] != _MOD:
			i += 1
			continue
		del out[i]
		# look back for the base this 'm' modifies
		j = i - 1
		while j >= 0 and (out[j] in SIGNS or out[j] == _REPH):
			j -= 1  # (a reph typed between: k{m is र्फ, as in मार्फत)
		# त्र / त्त / व्र + m  ->  क्र / क्त
		if j >= 2 and out[j - 1] == HALANT and out[j - 2] in ("त", "व") and out[j] in ("र", "त"):
			out[j - 2] = "क"
			continue
		k = j
		steps = 0
		while k >= 0 and out[k] not in _MOD_BASES and out[k] in _MOD_SKIPPABLE and steps < 3:
			k -= 1
			steps += 1
		if k >= 0 and out[k] in _MOD_BASES:
			out[k] = _MOD_BASES[out[k]]
		# otherwise the stray 'm' is dropped
	return "".join(out)


def _placeISign(s):
	"""Move ि typed before a consonant cluster to after it."""
	out = []
	i = 0
	n = len(s)
	while i < n:
		ch = s[i]
		if ch == _I:
			j = i + 1
			# a reph marker may sit between (rare); keep it attached after
			if j < n and s[j] in CONSONANTS:
				end = _clusterEnd(s, j)
				out.append(s[j:end])
				out.append(I_SIGN)
				i = end
				continue
			out.append(I_SIGN)
			i += 1
			continue
		out.append(ch)
		i += 1
	return "".join(out)


def _placeReph(s):
	"""Move reph marker typed after a syllable to र् before that syllable's cluster."""
	while _REPH in s:
		r = s.index(_REPH)
		j = r - 1
		while j >= 0 and s[j] in SIGNS:
			j -= 1
		if j >= 1 and s[j] == HALANT and s[j - 1] in CONSONANTS:
			j -= 1  # a reph on a half letter (k"J{ पूर्व्)
		if j >= 0 and (s[j] in CONSONANTS or s[j] == NUKTA):
			start = _clusterStart(s, j)
			s = s[:start] + "र" + HALANT + s[start:r] + s[r + 1:]
		else:
			s = s[:r] + "र" + HALANT + s[r + 1:]
	return s


_SIGN_AFTER_HALF = re.compile("\u094d([\u093e-\u094c\u0901-\u0903]+)((?:[\u0915-\u0939\u0958-\u095f]\u093c?\u094d)*[\u0915-\u0939\u0958-\u095f]\u093c?)")


def _signAfterHalf(s):
	"""A vowel sign typed after a half letter: it either sits under the whole conjunct (k|:'tt
	draws प्रस्तुत, the u-sign under स्त) or belongs to that letter itself (K'hf/L draws पुजारी).
	The reading that makes a dictionary word is taken; otherwise the word stays as typed."""
	moved = _SIGN_AFTER_HALF.sub("्\\2\\1", s)
	own = re.sub("्(?=[\u093e-\u094c\u0901-\u0903])", "", s)
	for cand in (moved, own):
		for a, b in _COMPOSE:
			cand = cand.replace(a, b)
		if _isWord(cand.strip(".,;:!?()[]{}\"'“”‘’।–—-")):
			return cand
	return s


def _fixSignOrder(s):
	# matra typed before a following half-letter: move it after the cluster
	s = re.sub("([ाी-ौँ-ः]+)(्(?:.्)*[^्])", r"\2\1", s)
	# anusvara/chandrabindu typed before a matra
	s = re.sub("([ँं])([ा-ौः]+)", r"\2\1", s)
	return s


BULLETS = set("•●○■▪◦✓★→←–—…*+-#~※♦►")
_DIGIT_MAP = str.maketrans("0123456789", "०१२३४५६७८९")


_C1 = {}
for _c in range(0x80, 0xA0):
	try:
		_C1[_c] = bytes([_c]).decode("cp1252")
	except UnicodeDecodeError:
		pass


# "¿" is रू in Preeti (x¿ हरू, b'¿kof]u दुरूपयोग) but some fonts of the family draw the
# u-sign there (lgs¿~h निकुञ्ज): the reading that gives a dictionary word wins. Preeti's own
# glyph (रू) comes first and stays when neither makes a word; रु differs from it only in the
# vowel's length, so it is used only when the document's other words show it (bf), never because
# the word list lacks one spelling (¿kfGt/0f is रूपान्तरण, as the page shows it).
_BF_CHOICES = ("रू", "ु")
_bfTables = {}


def _bfTable(font, sub):
	t = _bfTables.get((font, sub))
	if t is None:
		t = dict(_PREETI_FAMILY_MAPS.get(font, PREETI_MAP))
		t["\xbf"] = sub
		_bfTables[(font, sub)] = t
	return t


def _isWord(w):
	try:
		from . import neLexicon
	except ImportError:
		try:
			import neLexicon
		except ImportError:
			return False
	try:
		return neLexicon.isWord(w)
	except Exception:
		return False


_LONE_DIGIT_KEYS = {"!": "\u0967", "@": "\u0968", "#": "\u0969", "$": "\u096a", "^": "\u096c", "&": "\u096d", "*": "\u096e", "(": "\u096f", ")": "\u0966"}


def _isKeyWord(w):
	"""A neighbouring word that is made of keys (letters), not a bracket or a bare symbol."""
	return bool(w) and not w.isspace() and any(c.isalpha() and c.isascii() for c in w)


def preetiFamilyToUnicode(text, font="preeti", _table=None, bf=None, trusted=False):
	table = _table or _PREETI_FAMILY_MAPS.get(font, PREETI_MAP)
	if trusted:
		# In an identified legacy font, 6 really draws ट, # draws ३ and
		# -/_ draw parentheses. Do not infer numbers or literal brackets.
		if bf is not None and "\xbf" in table:
			table = dict(table)
			table["\xbf"] = bf
		text = text.translate(_C1)
		return unicodedata.normalize("NFC", "".join(
			part if part.isspace() else _preetiWord(part, table, font, exact=True)
			for part in re.split(r"(\s+)", text)))
	if _table is None and "\xbf" in text and font in ("preeti", "kantipur", "himali", "sagarmatha", "sumod"):
		parts = re.split(r"(\s+)", text)
		if len(parts) > 1:
			return "".join(preetiFamilyToUnicode(p, font, bf=bf) if p and not p.isspace() else p for p in parts)
		first = None
		# (bf: what ¿ stands for in this document, when its other words show it)
		for sub in ((bf,) + tuple(x for x in _BF_CHOICES if x != bf)) if bf else _BF_CHOICES:
			out = preetiFamilyToUnicode(text, font, _bfTable(font, sub))
			if first is None:
				first = out
			if _isWord(out.strip(".,;:!?()[]{}\"'“”‘’।–—-")):
				return out
		return first
	# fonts without an encoding give raw codes 0x80-0x9F; the layouts are defined on Windows-1252
	text = text.translate(_C1)
	parts = re.split(r"(\s+)", text)
	result = []
	for pi, word in enumerate(parts):
		if not word or word.isspace():
			result.append(word)
			continue
		# A "(" or ")" standing alone between two Preeti words is the digit key (Shift+9 = ९,
		# Shift+0 = ०): Preeti's own brackets are the - and _ keys.
		if font == "fontasy":
			# no Preeti number / bracket rules: digits are digits, Shift+digits are letters, and
			# the brackets are the - and _ keys
			if word in BULLETS or (len(word) == 1 and word in "•●○■▪◦✓★→←–—…"):
				result.append(word)
				continue
			if any("\u0900" <= c <= "\u097f" for c in word) and not any(c.isascii() and c.isalpha() for c in word):
				result.append(word)
				continue
			result.append(_preetiWord(word, table, font))
			continue
		if word in _LONE_DIGIT_KEYS and not (font == "himalaya" and word == "!") and 2 <= pi < len(parts) - 2 and _isKeyWord(parts[pi - 2]) and _isKeyWord(parts[pi + 2]):
			result.append(_LONE_DIGIT_KEYS[word])
			continue
		# Standalone bullet / symbol / emoji: preserve without conversion
		if word in BULLETS or (len(word) == 1 and word in "•●○■▪◦✓★→←–—…*+-#~※♦►") or any(ord(c) > 255 and not (0x0900 <= ord(c) <= 0x097F) and c not in table and c not in _JOINERS for c in word):
			result.append(word)
			continue
		if font in _PREETI_TYPED:
			# Smart quote detection: C<word>D used as “<word>” in Preeti
			if word.startswith("C") and word.endswith("D") and len(word) >= 3:
				if not word.startswith(("Clif", "C0f", "Crt", "Crf", "C4b", "Cuj")):
					word = "“" + word[1:-1] + "”"
			# Preeti 'M' is the visarga (निःशुल्क lgMz'Ns, पुनः k'gM); alone it is a colon
			if word == "M":
				result.append(":")
				continue
		# Standalone digits (e.g. page numbers, list numbers, percentages, decimals):
		# in Preeti family layouts, unshifted digit keys give consonants/conjuncts (1=ज्ञ, 2=द्द);
		# standalone digit strings in documents are never words, always numbers.
		# Note: trailing '/' '\' '[' ']' '{' '}' are Preeti characters/matras (e.g. 3/ is घर);
		# they must not be stripped as punctuation.
		# (";" and ":" are the letters स / स् and "+" is the anusvara in Preeti: ;+3 is संघ)
		m_num = re.match(r"^([\$€₹.,!?\(\)\-\–—%]*)([0-9]+(?:[.,/:\-][0-9]+)*)([%.,;:!?\(\)\-\–—%]*)$", word)
		if m_num and m_num.group(2) != "5":
			# (a lone "5" is the very common verb छ, not a number)
			lead, mid, trail = m_num.group(1), m_num.group(2), m_num.group(3)
			result.append(lead + (mid.translate(_DIGIT_MAP) if font in ("himali", "himalaya") else mid) + trail)
			continue
		# In Preeti typing / OCR, 9 and 0 at word boundaries enclosing letters/words
		# represent unshifted bracket keys ( ) rather than consonants ढ and ण्.
		# E.g. 9s0 -> (s) -> (क), 9v0 -> (v) -> (ख), 9lzIff0 -> (lzIff) -> (शिक्षा)
		m90 = re.match(r"^9([^0-9\s]+)0$", word)
		if m90:
			word = "(" + m90.group(1) + ")"

		# Preserve parentheses around words, clauses, and numbers:
		# In Preeti layout, '(' is Shift+9 (mapped to digit ९) and ')' is Shift+0 (mapped to digit ०).
		# When '(' or ')' wrap a word, clause, or single letters/numbers (e.g. (s) -> (क), (lzIff) -> (शिक्षा), (!)->(१)),
		# they are parentheses, not digits. They are digits only in pure multi-digit Preeti numbers (e.g. @)@( = २०२९, @) = २०).
		# NOTE: '[' ']' '{' '}' are Preeti letters/matras (e.g. ] is e-kar / o-kar, } is ai-kar, [ is ri-kar, { is reph);
		# they MUST NOT be stripped as punctuation!
		lead_b = ""
		trail_b = ""
		if len(word) >= 2 and word[0] == "(" and word[-1] == ")" and word[1:-1] and not word[1:-1].startswith(")"):
			lead_b = "("
			trail_b = ")"
			word = word[1:-1]
		else:
			if word.startswith("(") and (len(word) == 1 or word[1] not in "!@#$%^&*()="):
				lead_b = "("
				word = word[1:]
			if word.endswith(")") and (len(word) == 1 or word[-2] not in "!@#$%^&*()="):
				trail_b = ")"
				word = word[:-1]

		if not word:
			result.append(lead_b + trail_b)
			continue

		# If word already has Devanagari characters: clean any hybrid legacy residue
		if any("\u0900" <= c <= "\u097f" for c in word):
			try:
				from . import devanagariRepair
				cleaned = devanagariRepair.cleanShuffled(word)
				if cleaned != word:
					word = cleaned
			except Exception:
				pass
			lead = len(word) - len(word.lstrip(".,;:!?()[]{}\"'“”‘’•–—…"))
			trail = len(word) - len(word.rstrip(".,;:!?()[]{}\"'“”‘’•–—…"))
			lp = word[:lead]
			rp = word[len(word) - trail:] if trail else ""
			core = word[lead:len(word) - trail] if trail else word[lead:]
			if not any(c.isascii() and c.isalpha() for c in core):
				result.append(lead_b + word + trail_b)
				continue
			if lp or rp:
				result.append(lead_b + lp + preetiFamilyToUnicode(core, font, _table) + rp + trail_b)
				continue
			# mixed letters with nothing to strip: convert it as one word below
		s = _preetiWord(word, table, font)
		if font in _PREETI_TYPED and s.startswith("ऋ") and s.endswith("म्") and len(s) >= 4:
			if not s.startswith(("ऋषि", "ऋण", "ऋतु", "ऋचा", "ऋद्धि", "ऋग्वेद")):
				s = "“" + s[1:-1] + "”"
		result.append(lead_b + s + trail_b)
	return unicodedata.normalize("NFC", "".join(result))


def _preetiWord(word, table, font, exact=False):
	"""One word of Preeti-family keys, mapped and put into Unicode order."""
	s = "".join(table.get(ch, ch) for ch in word)
	# half letter + reph + ा draws the full letter with its reph: J{f is र्व (इसापूर्व)
	s = s.replace(HALANT + _REPH + "ा", _REPH)
	# half letter + ि + ा draws the full letter with ी: :lf is सी (हिसी as the page shows it)
	s = s.replace(HALANT + _I + "ा", "ी")
	s = s.replace(HALANT + "ा", "")  # half letter + ा = full letter
	s = _applyModifier(s)
	s = s.replace("इ" + _REPH, "ई")
	s = _placeISign(s)
	s = _placeReph(s)
	s = _fixSignOrder(s)
	for a, b in _COMPOSE:
		s = s.replace(a, b)
	s = re.sub(r'(\u094d\u0930)+', r'\1', s)
	s = _DEDUP.sub(r"\1", s)
	if _SIGN_AFTER_HALF.search(s):
		s = _signAfterHalf(s)
	if "ृ" in s and _DOUBLED_BY_RI.search(s):
		# ट or ड typed with the ृ key draws a doubled letter (6[ looks like ट्ट): no Nepali word
		# has टृ or डृ, so the doubled letter is read when it makes a dictionary word
		doubled = _DOUBLED_BY_RI.sub(lambda m: m.group(1) + HALANT + m.group(1), s)
		if _isWord(doubled.strip(".,;:!?()[]{}\"'“”‘’।–—-")):
			s = doubled
	if exact:
		return s
	if s.startswith("ः"):
		s = ":" + s[1:]
	if s == "महव":
		s = "महत्त्व"
	elif s.startswith("महव") and s[3:] in ("को", "का", "की", "मा", "ले", "लाई", "बाट", "हरू", "पूर्ण"):
		s = "महत्त्व" + s[3:]
	elif s == "महवराख्ने":
		s = "महत्त्व राख्ने"
	return s


# ---------------------------------------------------------------------------
# Kruti Dev (Hindi)
# ---------------------------------------------------------------------------

_KRUTI_MAIN = [
	("\xf1", "॰"), ("Q+Z", "QZ+"), ("sas", "sa"), ("aa", "a"), (")Z", "र्द्ध"), ("ZZ", "Z"),
	("‘", '"'), ("’", '"'), ("“", "'"), ("”", "'"),
	("\xe5", "०"), ("ƒ", "१"), ("„", "२"), ("…", "३"), ("†", "४"),
	("‡", "५"), ("ˆ", "६"), ("‰", "७"), ("Š", "८"), ("‹", "९"),
	("\xb6+", "फ़्"), ("d+", "क़"), ("[+k", "ख़"), ("[+", "ख़्"), ("x+", "ग़"), ("T+", "ज़्"),
	("t+", "ज़"), ("M+", "ड़"), ("<+", "ढ़"), ("Q+", "फ़"), (";+", "य़"), ("j+", "ऱ"), ("u+", "ऩ"),
	("\xd9k", "त्त"), ("\xd9", "त्त्"), ("\xe4", "क्त"), ("–", "दृ"), ("—", "कृ"),
	("\xe9", "न्न"), ("™", "न्न्"), ("=kk", "=k"), ("f=k", "f="),
	("\xe0", "ह्न"), ("\xe1", "ह्य"), ("\xe2", "हृ"), ("\xe3", "ह्म"), ("\xbaz", "ह्र"), ("\xba", "ह्"),
	("\xed", "द्द"), ("{k", "क्ष"), ("{", "क्ष्"), ("=", "त्र"), ("\xab", "त्र्"),
	("N\xee", "छ्य"), ("V\xee", "ट्य"), ("B\xee", "ठ्य"), ("M\xee", "ड्य"), ("<\xee", "ढ्य"),
	("|", "द्य"), ("K", "ज्ञ"), ("}", "द्व"), ("J", "श्र"), ("V\xaa", "ट्र"), ("M\xaa", "ड्र"),
	("<\xaa\xaa", "ढ्र"), ("N\xaa", "छ्र"), ("\xd8", "क्र"), ("\xdd", "फ्र"), ("nzZ", "र्द्र"),
	("\xe6", "द्र"), ("\xe7", "प्र"), ("\xc1", "प्र"), ("xz", "ग्र"), ("#", "रु"), (":", "रू"),
	("v‚", "ऑ"), ("vks", "ओ"), ("vkS", "औ"), ("vk", "आ"), ("v", "अ"), ("b\xb1", "ईं"),
	("\xc3", "ई"), ("bZ", "ई"), ("b", "इ"), ("m", "उ"), ("\xc5", "ऊ"), (",s", "ऐ"), (",", "ए"),
	("_", "ऋ"), ("\xf4", "क्क"), ("d", "क"), ("Dk", "क"), ("D", "क्"), ("[k", "ख"), ("[", "ख्"),
	("x", "ग"), ("Xk", "ग"), ("X", "ग्"), ("\xc4", "घ"), ("?k", "घ"), ("?", "घ्"), ("\xb3", "ङ"),
	("pkS", "चै"), ("p", "च"), ("Pk", "च"), ("P", "च्"), ("N", "छ"), ("t", "ज"), ("Tk", "ज"),
	("T", "ज्"), (">", "झ"), ("\xf7", "झ्"), ("\xa5", "ञ"), ("\xea", "ट्ट"), ("\xeb", "ट्ठ"),
	("V", "ट"), ("B", "ठ"), ("\xec", "ड्ड"), ("\xef", "ड्ढ"), ("M+", "ड़"), ("<+", "ढ़"),
	("M", "ड"), ("<", "ढ"), (".k", "ण"), (".", "ण्"), ("r", "त"), ("Rk", "त"), ("R", "त्"),
	("Fk", "थ"), ("F", "थ्"), (")", "द्ध"), ("n", "द"), ("/k", "ध"), ("/", "ध्"), ("\xcb", "ध्"),
	("\xe8", "ध"), ("u", "न"), ("Uk", "न"), ("U", "न्"), ("i", "प"), ("Ik", "प"), ("I", "प्"),
	("Q", "फ"), ("\xb6", "फ्"), ("c", "ब"), ("Ck", "ब"), ("C", "ब्"), ("Hk", "भ"), ("H", "भ्"),
	("e", "म"), ("Ek", "म"), ("E", "म्"), (";", "य"), ("\xb8", "य्"), ("j", "र"), ("y", "ल"),
	("Yk", "ल"), ("Y", "ल्"), ("G", "ळ"), ("o", "व"), ("Ok", "व"), ("O", "व्"), ("'k", "श"),
	("'", "श्"), ('"k', "ष"), ('"', "ष्"), ("l", "स"), ("Lk", "स"), ("L", "स्"), ("g", "ह"),
	("\xc8", "ीं"), ("saz", "्रें"), ("z", "्र"), ("\xcc", "द्द"), ("\xcd", "ट्ट"), ("\xce", "ट्ठ"),
	("\xcf", "ड्ड"), ("\xd1", "कृ"), ("\xd2", "भ"), ("\xd3", "्य"), ("\xd4", "ड्ढ"), ("\xd6", "झ्"),
	("\xd8", "क्र"), ("\xd9", "त्त्"), ("\xdck", "श"), ("\xdc", "श्"), ("‚", "ॉ"),
	("kas", "ों"), ("ks", "ो"), ("kS", "ौ"), ("\xa1k", "ाँ"), ("ak", "kं"), ("k", "ा"),
	("ah", "ीं"), ("h", "ी"), ("aq", "ुं"), ("q", "ु"), ("aw", "ूं"), ("\xa1w", "ूँ"), ("w", "ू"),
	("`", "ृ"), ("̀", "ृ"), ("as", "ें"), ("\xb1s", "s\xb1"), ("s", "े"), ("aS", "ैं"),
	("S", "ै"), ("a\xaa", "्रं"), ("\xaa", "्र"), ("fa", "ंf"), ("a", "ं"), ("\xa1", "ँ"),
	("%", ":"), ("W", "ॅ"), ("•", "ऽ"), ("\xb7", "ऽ"), ("∙", "ऽ"), ("~j", "्र"),
	("~", HALANT), ("\\", "?"), ("+", NUKTA), ("^", "‘"), ("*", "’"), ("\xde", "“"),
	("\xdf", "”"), ("(", ";"), ("\xbc", "("), ("\xbd", ")"), ("\xc0", "}"), ("\xbe", "="),
	("A", "।"), ("-", "."), ("&", "-"), ("μ", "-"), ("Œ", "॰"), ("]", ","),
	("@", "/"), ("\xae", "ैं"),
]
_KRUTI_VOWELS = set("अआइईउऊएऐओऔािीुूृेैोौंःँॅ")
_KRUTI_UNATTACHED = list("ािीुूृेैोौंःँॅ")


def _krutiIBefore(text, marker, suffix):
	"""Kruti types ि (marker) before the consonant: marker + X -> X + suffix."""
	out = []
	i = 0
	n = len(text)
	while i < n:
		if text.startswith(marker, i):
			j = i + len(marker)
			if j < n:
				end = _clusterEnd(text, j) if text[j] in CONSONANTS else j + 1
				out.append(text[j:end] + suffix)
				i = end
			else:
				out.append(suffix)
				i = j
			continue
		out.append(text[i])
		i += 1
	return "".join(out)


def krutiDevToUnicode(text):
	text = text.replace(" \xaa", "\xaa").replace(" ~j", "~j").replace(" z", "z")
	for a, b in _KRUTI_MAIN:
		text = text.replace(a, b)
	text = text.replace("\xb1", "Zं").replace("\xc6", "र्f")
	text = _krutiIBefore(text, "f", I_SIGN)
	text = text.replace("\xc7", "fa").replace("\xaf", "fa").replace("\xc9", "र्fa")
	text = _krutiIBefore(text, "fa", I_SIGN + "ं")
	text = text.replace("\xca", "ीZ")
	# ि् + X -> ्X + ि   (repeat for longer clusters)
	prev = None
	while prev != text:
		prev = text
		text = re.sub("ि्(.)", "्\\1ि", text)
	text = text.replace(HALANT + "Z", "Z")
	# reph: Z after a syllable -> र् before its cluster
	while "Z" in text:
		r = text.index("Z")
		j = r - 1
		while j >= 0 and text[j] in _KRUTI_VOWELS:
			j -= 1
		if j >= 0 and text[j] in CONSONANTS | {NUKTA}:
			start = _clusterStart(text, j)
		else:
			start = j + 1 if j >= 0 else 0
		text = text[:start] + "र्" + text[start:r] + text[r + 1:]
	for m in _KRUTI_UNATTACHED:
		text = text.replace(" " + m, m).replace("," + m, m + ",")
	# a half letter + ा is the full letter («k is त्र, as in ltrc's kru2uni)
	text = text.replace(HALANT + "ा", "")
	# (त्र् is Kruti's « key itself, a half tra: it stays)
	text = text.replace("््र", "्र")
	text = re.sub("(?<!त)्र्", "र्", text)
	text = text.replace("््", "्")
	return unicodedata.normalize("NFC", text)


# ---------------------------------------------------------------------------
# Font name detection
# ---------------------------------------------------------------------------

_FONT_NAME_PATTERNS = [
	(re.compile(r"preeti", re.I), "preeti"),
	(re.compile(r"kantipur", re.I), "kantipur"),
	(re.compile(r"sagarmatha", re.I), "sagarmatha"),
	(re.compile(r"fontasy", re.I), "fontasy"),
	(re.compile(r"himalaya", re.I), "himalaya"),
	(re.compile(r"himal", re.I), "himali"),
	(re.compile(r"pcs\s*nepali", re.I), "pcs"),
	(re.compile(r"sumod", re.I), "sumod"),
	# Ganesh and HimChuli: Preeti layout (their glyphs in deuki.pdf match Preeti key for key).
	# "Annapurna SIL" is a Unicode font, not the legacy Annapurna.
	(re.compile(r"gorkhapatra|ganess|ganesh|himchuli|nayanepal|\bsun\b|acharya|kanchan|everest|(?:annapurna|annapurn\b)(?!\s*sil)|jagadamba|rupa|shangrila|cvmahanagar|cv\s*(?:mahanagar|bihani|gadah|haha|rabin)", re.I), "preeti"),
	(re.compile(r"kruti\s*dev|krutidev|k010|kruti", re.I), "krutidev"),
]

ENCODINGS = ("preeti", "kantipur", "sagarmatha", "himali", "himalaya", "fontasy", "pcs", "sumod", "krutidev")
NEPALI_ENCODINGS = ("preeti", "kantipur", "sagarmatha", "himali", "himalaya", "fontasy", "pcs", "sumod")


def encodingForFontName(fontName):
	"""Return the legacy encoding id for a font name, or None if it is not a known legacy Devanagari font."""
	if not fontName:
		return None
	# PDFs often report subset names like 'ABCDEF+Preeti'
	for pat, enc in _FONT_NAME_PATTERNS:
		if pat.search(fontName):
			return enc
	return None


_DATE_DANDA = re.compile("(?<=[०-९])।(?=[०-९])")
_LONE_CANDRA = re.compile("(?<![\u0900-\u097f])ॅ")
# a visarga after a virama, or before a dash, or before "(" is the colon typed with the same key
_COLON = re.compile("(?<=्)ः|ः(?=\\s*[–—\\-(])|^ः$")


_DECIMAL_ZERO = re.compile(r"(?<=[\u0966-\u096f][.,])\)(?=%|[\u0966-\u096f]|\s|$)")
_TIME_COLON = re.compile(r"(?<=[\u0966-\u096f0-9])स्(?=[\u0966-\u096f0-9])")


# a visarga at the end of a word: the same key is the colon of a label or heading ("भत्ता:",
# "आधार:"); it is a visarga only in words that have one (अतः, पुनः, प्रायः, दुःख)
_FINAL_VISARGA = re.compile("([\u0900-\u097f]+)ः(?=[\\s,;.।)\\]\"'’”]|$)")


def _visargaOrColon(m):
	w = m.group(1)
	if _isWord(w + "ः") or not _isWord(w):
		return m.group(0)
	return w + ":"


# A word cannot begin with a vowel sign, so a " ' or “ at the start of a word (Preeti's ू, ु, ँ)
# is a quotation mark around the word, and the same mark at its end closes it: "g]kfn" is "नेपाल",
# not ूनेपालू. Only for text whose font is not known to be Preeti.
_OPEN_QUOTES = {'"': '"', "'": "'", "\u201c": "\u201d"}


def _splitQuoted(text):
	"""[(open quote or None, text, close quote)] with quoted words apart, or None if there are none."""
	parts = re.split(r"(\s+)", text)
	out = []
	plain = ""
	found = False
	pending = None  # the closing mark of a quote opened in an earlier word ("g]kfn a}+s")
	for p in parts:
		q = p[:1]
		if q in _OPEN_QUOTES and len(p) > 1 and p[1] not in _OPEN_QUOTES and not p[1].isspace():
			found = True
			if plain:
				out.append((None, plain, ""))
				plain = ""
			inner = p[1:]
			close = _OPEN_QUOTES[q]
			cl = ""
			if len(inner) > 1 and inner.endswith(close):
				inner, cl = inner[:-1], close
				pending = None
			else:
				pending = close
			out.append((q, inner, cl))
		elif pending and len(p) > 1 and p.endswith(pending) and not p.isspace():
			if plain:
				out.append((None, plain, ""))
				plain = ""
			out.append(("", p[:-1], pending))
			pending = None
		else:
			plain += p
	if not found:
		return None
	if plain:
		out.append((None, plain, ""))
	return out


def convert(text, encoding="preeti", bf=None, trusted=False, table=None):
	if not trusted and "&" in text and ";" in text and any(ent in text for ent in ("&#", "&amp;", "&quot;", "&gt;", "&lt;", "&apos;")):
		import html
		text = html.unescape(text)
	if encoding == "krutidev":
		return krutiDevToUnicode(text)
	if trusted:
		return preetiFamilyToUnicode(text, encoding, _table=table, bf=bf, trusted=True)
	if any(q in text for q in _OPEN_QUOTES):
		quoted = _splitQuoted(text)
		if quoted is not None:
			return "".join((q + (convert(t, encoding, bf=bf, table=table) if t else "") + cl) if q is not None else (convert(t, encoding, bf=bf, table=table) if t.strip() else t) for q, t, cl in quoted)
	# (a "." between digits draws a danda in Preeti and is kept as the danda the page shows)
	out = preetiFamilyToUnicode(text, encoding, bf=bf)
	if "ॅ" in out:
		# "‘" draws ॅ in Preeti but a quote in many Preeti-layout fonts (Nagarik ...): a sign
		# with no letter before it is the quote
		out = _LONE_CANDRA.sub("‘", out)
	if "ः" in out:
		out = _COLON.sub(":", out)
		if "ः" in out:
			out = _FINAL_VISARGA.sub(_visargaOrColon, out)
	if ")" in out:
		# a ")" right after a Nepali digit and a point is the digit key for ० (६.)% is ६.०%)
		out = _DECIMAL_ZERO.sub("\u0966", out)
	if "स्" in out:
		# Preeti ":" key typed between digits is the colon of a time or ratio (10:00, 5:30)
		out = _TIME_COLON.sub(":", out)
	if "।" in out:
		# Preeti "." between thousand-separated digits or after currency is a decimal point, not a danda
		out = re.sub(r'([०-९0-9]+,[०-९0-9]+)।([०-९0-9]+)', r'\1.\2', out)
		out = re.sub(r'((?:रु\.?|Rs\.?)\s*[०-९0-9]+)।([०-९0-9]+)', r'\1.\2', out)
	return out


def languageForEncoding(encoding):
	return "hi" if encoding == "krutidev" else "ne"
