# -*- coding: utf-8 -*-
# Nepali Reader for NVDA - the real text of a PDF, rebuilt from its glyphs.
#
# For every word of the PDF this module works out two things:
#   * the text a PDF viewer shows for it (from the PDF's ToUnicode table, often damaged for
#     Devanagari, or Preeti/Kruti Dev letters), and
#   * the real Unicode text, from the glyphs that are actually drawn (glyphRefs), or from the
#     legacy-font converter for Preeti-family / Kruti Dev fonts.
# DocIndex then replaces what the viewer gives NVDA with the real text, line by line, and also
# for single characters and words.
# No NVDA dependencies.

import array
import bisect
import math
import re
import threading
import time
import unicodedata
import zlib

try:
	from . import glyphRefs
	from . import legacyFonts
	from . import legacyGlyphs
	from . import pdfReader
	from . import sfnt
	from . import devanagariRepair
	from . import glyphOrder
	from . import pdfLayout
	from .detector import cleanGluedTokens
except ImportError:
	import glyphRefs
	import legacyFonts
	import legacyGlyphs
	import pdfReader
	import sfnt
	import devanagariRepair
	import glyphOrder
	import pdfLayout
	from detector import cleanGluedTokens

VIRAMA = "्"
I_SIGN = "ि"
NUKTA = "़"
REPH = "र्"
DEP_SIGNS = set("ऺऻािीुूृॄॅॆेैॉॊोौॎॏॕॖॗॢॣऀँंः़")
INDEPENDENT = set(chr(c) for c in range(0x0904, 0x0915)) | set("ॠॡॲॳॴॵॶॷ")
INDEX_VERSION = 39
# a gap this wide (in em) after a zero-width space glyph separates two words (InDesign's condensed
# lines: "मुक्तिनाथ हिन्दू तथा" has 0.04-0.05); a space glyph with no gap after it is drawn inside a word
_ZSP_GAP = 0.03
# 2.1.0 replaced a word the index did not know by any document word that starts with the same
# three or four letters. That is a guess (2.0.9 left it out after real-line tests: चुमनुब्री was
# read चुन्चेतबाट); a word of the document is now only taken when its letters match.
STEM_GUESS = False
STYLE_BOLD = 1
STYLE_ITALIC = 2
STYLE_UNDERLINE = 4
LAYOUT = True  # read tables and headings (pdfLayout)
_LINE_OPS = re.compile(rb"[\d.]\s+(?:re|l)\s")

# the pause of the build running in this thread: long loops call it often, so NVDA (which runs
# Python only while this work rests) never waits long for a key or for speech
_tl = threading.local()


def _tick(n, every=31):
	if not n & every:
		p = getattr(_tl, "pause", None)
		if p is not None:
			p()
_PATH_OPS = frozenset(("re", "m", "l", "h", "c", "v", "y", "S", "s", "f", "F", "f*", "B", "B*", "b", "b*", "n"))
_DIGITS_SET = frozenset("0123456789\u0966\u0967\u0968\u0969\u096a\u096b\u096c\u096d\u096e\u096f")
INFER = True


def isCons(c):
	return "क" <= c <= "ह" or "क़" <= c <= "य़" or c in "ॸॹॺॻॼॽॾॿ"


def isDeva(s):
	return any("ऀ" <= c <= "ॿ" for c in s)


# Only dependent vowels/nasal marks may be displaced by viewer positioning.
# Consonants, nukta, virama and punctuation retain their order. A sorted bag
# of all letters confuses कमल with कलम and नाम with मान.
_MOVABLE_SIGNS = re.compile("[\u0900-\u0903\u093e-\u094c\u0962\u0963]")


def movementKey(text):
	return (_MOVABLE_SIGNS.sub("", text), "".join(sorted(_MOVABLE_SIGNS.findall(text))))


def sameSignReordering(a, b):
	return movementKey(a) == movementKey(b)


def _isBase(tok):
	"""A glyph that is (or ends in) a full consonant or an independent vowel: the base of a syllable."""
	if not tok:
		return False
	last = tok[-1]
	if last == NUKTA and len(tok) > 1:
		last = tok[-2]
	return isCons(last) or last in INDEPENDENT


def reorder(toks):
	"""Glyph texts in drawing (visual) order -> logical Unicode order.
	toks: list of (text, glyph number). The short i sign is drawn before its consonant cluster
	and the reph (र्) after it; in Unicode both belong elsewhere."""
	split = []
	for t, g in toks:
		# one glyph for a vowel sign + reph (ोर्, ैर्, र्ं ...): the reph moves on its own
		if REPH in t and t != REPH and len(t) > 2:
			rest = t.replace(REPH, "", 1)
			if rest and all(c in DEP_SIGNS for c in rest):
				split.append((rest, g))
				split.append((REPH, g))
				continue
		split.append((t, g))
	toks = split
	i = 0
	n = len(toks)
	while i < n:
		t = toks[i][0]
		if t == I_SIGN or (t.startswith(I_SIGN) and len(t) > 1 and all(c in DEP_SIGNS for c in t)):
			j = i + 1
			while j < n:
				tj = toks[j][0]
				if _isBase(tj):
					break
				if tj.endswith(VIRAMA) or tj in ("‍", "‌", ""):
					j += 1
					continue
				j = None
				break
			if j is not None and j < n:
				k = j + 1
				while k < n and toks[k][0] == NUKTA:
					k += 1
				toks.insert(k - 1, toks.pop(i))
				i = k
				continue
		i += 1
	i = 0
	while i < n:
		t = toks[i][0]
		if t == REPH and i > 0:
			j = i - 1
			while j >= 0 and toks[j][0] and all(c in DEP_SIGNS for c in toks[j][0]):
				j -= 1
			if j >= 0 and _isBase(toks[j][0]):
				while j > 0 and toks[j - 1][0].endswith(VIRAMA) and toks[j - 1][0] != REPH:
					j -= 1
				if j < i:
					toks.insert(j, toks.pop(i))
		elif len(t) > 2 and t.endswith(REPH) and _isBase(t[:-2]):
			pass
		i += 1
	return toks


def _akPieces(ak):
	"""The parts of one akshar a reader steps over: each letter with its virama or nukta, and each
	sign (र्ति: र्, त, ि)."""
	out = []
	for ch in ak:
		if out and ch in (VIRAMA, NUKTA, "\u200d", "\u200c") and not out[-1].endswith(VIRAMA):
			out[-1] += ch
		else:
			out.append(ch)
	return out


def aksharas(s):
	"""Split Devanagari text into syllables (aksharas): क्षि, र्मा, आं ..."""
	out = []
	i = 0
	n = len(s)
	while i < n:
		c = s[i]
		j = i + 1
		if isCons(c):
			while j < n:
				if s[j] == NUKTA:
					j += 1
				elif s[j] == VIRAMA and j + 1 < n and isCons(s[j + 1]):
					j += 2
				elif s[j] in ("‍", "‌") and j + 1 < n:
					j += 1
				else:
					break
			if j < n and s[j] == VIRAMA:
				j += 1
		if isCons(c) or c in INDEPENDENT:
			while j < n and s[j] in DEP_SIGNS:
				j += 1
		out.append(s[i:j])
		i = j
	return out


# Only these characters are compared between what the viewer shows and the PDF: Devanagari,
# Latin letters, digits and punctuation. Viewers show unmapped glyphs differently (nothing,
# U+FFFD, or a random character from the glyph number), so everything else is ignored.
# (U+2219 is kept: legacy fonts made with Fontographer give their middle-dot glyph that code too,
# and Sumod-Acharya draws ङ्ग there - s~rgh\u2219f is कञ्चनजङ्गा)
_DROP = re.compile("[^\u0021-\u007e\u0080-\u009f\u00a1-\u00ac\u00ae-\u017f\u0192\u02c6\u02dc\u2122\u2219\u0900-\u097f\ua8e0-\ua8ff\u2010-\u2027\u2030-\u205e\u20a0-\u20cf]+")
_KEEP = re.compile("[\u0021-\u007e\u0080-\u009f\u00a1-\u00ac\u00ae-\u017f\u0192\u02c6\u02dc\u2122\u2219\u0900-\u097f\ua8e0-\ua8ff\u2010-\u2027\u2030-\u205e\u20a0-\u20cf]+")  # (the letters keyOf keeps, in runs)


_MARKS = re.compile("[\u0900-\u0903\u093a-\u094f\u0951-\u0957\u0962\u0963]")
_NOTMARK = re.compile("[^\u0900-\u0903\u093a-\u094f\u0951-\u0957\u0962\u0963]")


def keyOf(s):
	"""The letters of a text without spaces/joiners. It keeps the characters as they are,
	because legacy-font words are converted from it ('¿' रू and '‘' are different Preeti keys)."""
	if not s:
		return ""
	return _DROP.sub("", s)


# Viewers differ in how they report some glyphs (Brave/PDFium give ' for ¿, straight quotes for
# curly ones, - for dashes). B and F are searched with these folded, one character for one, so
# positions stay the same; the stored keys and the conversion keep the original characters.
_NORM = str.maketrans({"\xbf": "'", "\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"',
	"\u2013": "-", "\u2014": "-"})


_LATIN_EXT_JUNK = re.compile(r"[\u0100-\u02ff]+")


def matchKey(s):
	k = keyOf(s).translate(_NORM)
	if any(isDeva(c) for c in k):
		k = _LATIN_EXT_JUNK.sub("", k)
	return k


# Preeti keys of signs drawn without width, over or under a letter (ू ु ं ँ ृ ् े र् ्र ै)
_LEGACY_ZERO_KEYS = "\"'+F[\\]{|}\u00ab"

# Preeti keys that draw a sign over or under a letter (े ै ु ू ृ र् ं ँ ा ी ि ः)
_PREETI_SIGN_KEYS = frozenset("]}'\"[{+F\u201c\u201dfLlM\u00bf")


# ---------------------------------------------------------------- fonts

_GLYPHNAMES = {
	"space": " ", "exclam": "!", "quotedbl": '"', "numbersign": "#", "dollar": "$", "percent": "%",
	"ampersand": "&", "quotesingle": "'", "parenleft": "(", "parenright": ")", "asterisk": "*",
	"plus": "+", "comma": ",", "hyphen": "-", "period": ".", "slash": "/", "colon": ":",
	"semicolon": ";", "less": "<", "equal": "=", "greater": ">", "question": "?", "at": "@",
	"bracketleft": "[", "backslash": "\\", "bracketright": "]", "asciicircum": "^", "underscore": "_",
	"grave": "`", "braceleft": "{", "bar": "|", "braceright": "}", "asciitilde": "~",
	"zero": "0", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6",
	"seven": "7", "eight": "8", "nine": "9", "quoteleft": "‘", "quoteright": "’",
	"quotedblleft": "“", "quotedblright": "”", "endash": "–", "emdash": "—",
	"bullet": "•", "ellipsis": "…",
	"questiondown": "\xbf", "ae": "\xe6", "AE": "\xc6", "acute": "\xb4",
	"ordfeminine": "\xaa", "aring": "\xe5", "Aring": "\xc5", "yen": "\xa5",
	"Iacute": "\xcd", "section": "\xa7", "guillemotleft": "\xab", "guillemotright": "\xbb",
	"germandbls": "\xdf", "paragraph": "\xb6", "degree": "\xb0", "cent": "\xa2",
	"sterling": "\xa3", "currency": "\xa4", "exclamdown": "\xa1", "divide": "\xf7",
	"multiply": "\xd7", "plusminus": "\xb1", "target": "•", "command": "•", "scissorscutting": "✂",
}


def _glyphNameToText(n):
	if not n:
		return ""
	if len(n) == 1:
		return n
	if n in _GLYPHNAMES:
		return _GLYPHNAMES[n]
	if n.lower().startswith("bullet") or n.lower() in ("target", "command"):
		return "•"
	m = re.match(r"^uni([0-9A-Fa-f]{4,})", n)
	if m:
		h = m.group(1)
		return "".join(chr(int(h[i:i + 4], 16)) for i in range(0, len(h) - len(h) % 4, 4))
	m = re.match(r"^u([0-9A-Fa-f]{4,6})$", n)
	if m:
		return chr(int(m.group(1), 16))
	if "." in n[1:]:
		# a variant of a glyph ("eight.alt", "uni0938.half"): its text is the text of the name
		# before the period, as PDF viewers read it
		return _glyphNameToText(n[:n.index(".", 1)])
	return ""


def _parseToUnicode(data):
	m = {}
	if not data:
		return m

	def utf16(b):
		try:
			return b.decode("utf-16-be", "replace")
		except Exception:
			return ""

	try:
		ops = list(pdfReader.contentOps(data))
	except Exception:
		return m
	for op, args in ops:
		# contentOps groups operands until the next keyword; bfchar/bfrange data comes before "endbf..."
		if op == "endbfchar":
			for k in range(0, len(args) - 1, 2):
				src, dst = args[k], args[k + 1]
				if isinstance(src, bytes) and isinstance(dst, bytes):
					m[int.from_bytes(src, "big")] = utf16(dst)
		elif op == "endbfrange":
			for k in range(0, len(args) - 2, 3):
				lo, hi, dst = args[k], args[k + 1], args[k + 2]
				if not isinstance(lo, bytes) or not isinstance(hi, bytes):
					continue
				a, b = int.from_bytes(lo, "big"), int.from_bytes(hi, "big")
				if b - a > 65535:
					continue
				if isinstance(dst, list):
					for i, d in enumerate(dst):
						if isinstance(d, bytes) and a + i <= b:
							m[a + i] = utf16(d)
				elif isinstance(dst, bytes) and dst:
					base = bytearray(dst)
					for i in range(b - a + 1):
						v = int.from_bytes(base, "big") + i
						m[a + i] = utf16(v.to_bytes(len(base), "big"))
	return m


class PdfFont:
	def __init__(self, doc, fdict):
		r = doc.resolve
		self.baseFont = str(r(fdict.get("BaseFont")) or "")
		self.subtype = str(r(fdict.get("Subtype")) or "")
		self.cid = self.subtype == "Type0"
		self.widths = {}
		self.dw = 1000.0
		self.toUnicode = {}
		self.cidToGid = None   # None = identity
		self.program = None
		self.encodingMap = {}
		self.legacy = legacyFonts.encodingForFontName(self.baseFont)
		self.legacyTrusted = bool(self.legacy)
		self.used = {}         # code -> count
		self.truth = {}        # code -> real text (from the glyph)
		self.weak = set()      # codes whose truth only the embedded subset's tables give
		self.gidOf = {}
		self.symbolic = False
		self.widthScale = 1.0
		desc = None
		if self.cid:
			df = r(fdict.get("DescendantFonts"))
			d0 = r(df[0]) if isinstance(df, list) and df else {}
			d0 = d0 if isinstance(d0, dict) else {}
			dw = r(d0.get("DW"))
			self.dw = float(dw) if isinstance(dw, (int, float)) else 1000.0  # (a DW of 0 is 0, not missing)
			w = r(d0.get("W")) or []
			i = 0
			while i < len(w):
				first = r(w[i])
				nxt = r(w[i + 1]) if i + 1 < len(w) else None
				if isinstance(nxt, list):
					for k, v in enumerate(nxt):
						v = r(v)
						if isinstance(v, (int, float)):
							self.widths[int(first) + k] = float(v)
					i += 2
				else:
					last = nxt
					v = r(w[i + 2]) if i + 2 < len(w) else 0
					if isinstance(first, int) and isinstance(last, int) and last - first < 70000:
						for c in range(first, last + 1):
							self.widths[c] = float(v or 0)
					i += 3
			c2g = r(d0.get("CIDToGIDMap"))
			if isinstance(c2g, pdfReader.Stream):
				data = doc.decode(c2g)
				self.cidToGid = [(data[k] << 8) | data[k + 1] for k in range(0, len(data) - 1, 2)]
			desc = r(d0.get("FontDescriptor"))
		else:
			fc = r(fdict.get("FirstChar"))
			ws = r(fdict.get("Widths")) or []
			if isinstance(fc, int):
				for k, v in enumerate(ws):
					v = r(v)
					if isinstance(v, (int, float)):
						self.widths[fc + k] = float(v)
			desc = r(fdict.get("FontDescriptor"))
			self.glyphNames = {}
			if self.subtype == "Type3":
				# (each glyph is drawn by its own little program: the same program is the same glyph
				# in every one of a book's many Type3 fonts)
				self._t3 = (doc, r(fdict.get("CharProcs")), self.glyphNames)
				# Type3 widths are in glyph space: FontMatrix turns them into text space (usually 0.001)
				fm = r(fdict.get("FontMatrix"))
				if isinstance(fm, list) and fm and isinstance(r(fm[0]), (int, float)) and r(fm[0]):
					self.widthScale = abs(float(r(fm[0]))) * 1000.0
			mw = r(desc.get("MissingWidth")) if isinstance(desc, dict) else None
			self.dw = float(mw) if isinstance(mw, (int, float)) and mw > 0 else (500.0 if not self.widths else 0.0)
			enc = r(fdict.get("Encoding"))
			baseEnc = enc if isinstance(enc, str) else (r(enc.get("BaseEncoding")) if isinstance(enc, dict) else None)
			codec = "mac_roman" if baseEnc == "MacRomanEncoding" else "cp1252"
			for c in range(256):
				try:
					self.encodingMap[c] = bytes([c]).decode(codec)
				except UnicodeDecodeError:
					self.encodingMap[c] = chr(c)
			if isinstance(enc, dict):
				diffs = r(enc.get("Differences")) or []
				code = 0
				for d in diffs:
					d = r(d)
					if isinstance(d, int):
						code = d
					elif isinstance(d, str):
						t = _glyphNameToText(d)
						if t:
							self.encodingMap[code] = t
						self.glyphNames[code] = d
						code += 1
		if isinstance(desc, dict):
			flags = r(desc.get("Flags")) or 0
			self.symbolic = bool(int(flags) & 4) if isinstance(flags, (int, float)) else False
			ff = r(desc.get("FontFile2"))
			if ff is None:
				f3 = r(desc.get("FontFile3"))
				if isinstance(f3, pdfReader.Stream) and r(f3.dict.get("Subtype")) == "OpenType":
					ff = f3
			if isinstance(ff, pdfReader.Stream):
				try:
					self.program = doc.decode(ff)
				except Exception:
					self.program = None
		tu = r(fdict.get("ToUnicode"))
		if isinstance(tu, pdfReader.Stream):
			try:
				self.toUnicode = _parseToUnicode(doc.decode(tu))
			except Exception:
				self.toUnicode = {}

	def codes(self, s):
		if self.cid:
			return [(s[i] << 8) | s[i + 1] for i in range(0, len(s) - 1, 2)]
		return list(s)

	def width(self, code):
		return self.widths.get(code, self.dw) * self.widthScale

	def text(self, code):
		"""What a PDF viewer shows for this code."""
		t = self.toUnicode.get(code)
		if t is not None:
			return t
		if self.cid:
			return ""
		base = self.baseFont.lower()
		if "wingdings" in base or "webdings" in base:
			return "•"
		if "symbol" in base and code in (167, 180, 197):
			return "•"
		if self.legacy == "preeti" and code == 0x0b and code not in getattr(self, "glyphNames", {}):
			# (only when the PDF does not name the glyph: a subset font numbers its glyphs anew,
			# and its code 11 can be any key - "eight", the ड of बोर्ड)
			return "\xbf"
		t = self.encodingMap.get(code, chr(code))
		if ("wingdings" in base or "webdings" in base or "symbol" in base) and t and ord(t) < 32:
			return "•"
		return t

	def resolveGlyphs(self):
		"""Work out the real letters of every used Devanagari glyph from the glyph outlines."""
		if not self.program or not self.used:
			return
		try:
			font = sfnt.Font(self.program)
		except Exception:
			return
		emb = {}
		try:
			for cp, g in font.cmap().items():
				if 0x900 <= cp <= 0x97F or 0x20 <= cp < 0x2100:
					emb.setdefault(g, chr(cp))
		except Exception:
			pass
		try:
			# conjuncts and other shaped forms, when the embedded font kept its substitution table
			for g, st in font.glyphStrings().items():
				if st and isDeva(st):
					emb.setdefault(g, st)
		except Exception:
			pass
		gids = {}
		for code in self.used:
			if not self.cid:
				g = _gidForSimple(self, font, code) or 0
			elif self.cidToGid is None:
				g = code
			else:
				g = self.cidToGid[code] if code < len(self.cidToGid) else 0
			gids[code] = g
		self.gidOf = gids
		family = glyphRefs.norm(self.baseFont)
		hashes = {}
		for n, (code, g) in enumerate(gids.items()):
			_tick(n, 7)
			hashes[code] = font.glyphHash(g)
		self.hashOf = hashes

		def familyHits():
			tabs = glyphRefs.familyTables(family)
			return sum(1 for h in hashes.values() if h and any(h in tb[3] for tb in tabs))

		if family and familyHits() < 0.9 * len(hashes):
			glyphRefs.loadSystemFont(self.baseFont)
		tables = glyphRefs.familyTables(family)
		# glyph numbers kept as in the full font? (Word, InDesign) - check advance widths
		identity = None
		try:
			adv = font.advances()
			upm = font.unitsPerEm()
			best = 0
			for tupm, tadv, tstr, thash in tables:
				ok = tot = 0
				for code, g in gids.items():
					if g < len(adv) and hashes.get(code):
						tot += 1
						if g < len(tadv) and tadv[g] * upm == adv[g] * tupm and thash.get(hashes[code]) == (tstr[g] if g < len(tstr) else None):
							ok += 1
				if tot and ok >= 0.95 * tot and ok > best:
					best = ok
					identity = tstr
		except Exception:
			identity = None
		for code, g in gids.items():
			h = hashes.get(code)
			t = None
			if h:
				for tb in tables:
					t = tb[3].get(h)
					if t is not None:
						break
			if t is None and identity is not None and g < len(identity):
				t = identity[g]
			if t is None and h:
				t2 = glyphRefs.lookupHash(h)
				if t2 and isDeva(t2) and len(t2) > 1:
					t = t2  # a conjunct shape found in another font of the same design
			if t is None:
				t = emb.get(g)
				if t is not None and not isDeva(t) and isDeva(self.toUnicode.get(code) or ""):
					# a subset re-encoded by Ghostscript gives its Devanagari glyphs ASCII codes
					# (ख came out as ">"): the PDF's own Devanagari text is the better reading
					t = None
				if t is not None:
					# only the embedded subset's own tables say so: Word's subsets can map a
					# letter to the wrong glyph, so this is checked against the document later
					self.weak.add(code)
			if t is not None:
				self.truth[code] = t


# ---------------------------------------------------------------- page text

def _mul(m, n):
	a1, b1, c1, d1, e1, f1 = m
	a2, b2, c2, d2, e2, f2 = n
	return (a1 * a2 + b1 * c2, a1 * b2 + b1 * d2, c1 * a2 + d1 * c2, c1 * b2 + d1 * d2,
		e1 * a2 + f1 * c2 + e2, e1 * b2 + f1 * d2 + f2)


_ID = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)


def _num(v, default=0.0):
	return float(v) if isinstance(v, (int, float)) else default


class _PageReader:
	"""Runs the text operators of one page and collects (font, code, x, y, size, advance)."""

	def __init__(self, doc, fonts, deadline, pause=None):
		self.pause = pause
		self.spanId = 0
		self.doc = doc
		self.fonts = fonts
		self.glyphs = []
		self.deadline = deadline
		self.box = None  # (x0, y0, x1, y1) of the visible page: text drawn outside it is not shown
		self.lines = None  # ([horizontal], [vertical]) lines drawn, when a table is looked for
		self.images = []   # (x0, y0, x1, y1) of the pictures drawn (text on a picture is a label)

	def font(self, res, name):
		r = self.doc.resolve
		fd = r((r(res.get("Font")) or {}).get(name)) if isinstance(res, dict) else None
		if not isinstance(fd, dict):
			return None
		key = id(fd)
		f = self.fonts.get(key)
		if f is None:
			try:
				f = PdfFont(self.doc, fd)
			except Exception:
				f = None
			self.fonts[key] = f
			self.fonts.setdefault("_keep", []).append(fd)
		return f

	def run(self, data, res, ctm, depth=0, mcid0=None):
		r = self.doc.resolve
		res = r(res) if res is not None else {}
		if not isinstance(res, dict):
			res = {}
		stack = []
		tm = tlm = _ID
		tc = tw = 0.0
		th = 1.0
		tl = 0.0
		rise = 0.0
		tr = 0       # text render mode: 2 is filled and outlined (how Word draws bold of a font with no bold)
		fs = 0.0
		font = None
		glyphs = self.glyphs
		count = 0
		mc = []      # marked content: [span or None]
		span = None  # innermost /ActualText span: [id, text]
		mcids = []   # marked content ids (the PDF's tags: which table cell, heading... a glyph is in)
		mcid = mcid0  # (a form drawn inside a tagged run belongs to that run)
		lines = self.lines
		path = []    # the path being built, for table borders (pdfLayout): pieces in page space
		subp = []
		pstart = None
		for op, args in pdfReader.contentOps(data, graphics=lines is not None):
			count += 1
			if count & 31 == 0:
				if time.monotonic() > self.deadline:
					raise TimeoutError
				if self.pause:
					self.pause()
			if op == "Tj" or op == "TJ" or op == "'" or op == '"':
				if op == "'":
					tlm = _mul((1, 0, 0, 1, 0, -tl), tlm)
					tm = tlm
				elif op == '"':
					if len(args) >= 3:
						tw, tc = _num(args[0]), _num(args[1])
					tlm = _mul((1, 0, 0, 1, 0, -tl), tlm)
					tm = tlm
				if font is None or not args:
					continue
				items = args[-1] if op == "TJ" else [args[-1]]
				if not isinstance(items, list):
					items = [items]
				m = _mul(tm, ctm)
				scale = math.sqrt(abs(m[0] * m[3] - m[1] * m[2])) or 1.0
				size = abs(fs) * scale
				ang = math.atan2(m[1], m[0])
				ca, sa = math.cos(ang), math.sin(ang)
				# what the page shows of the run's style beyond its font: drawn filled and outlined
				# (bold), slanted by the text matrix (italic) - Word's way for fonts with no bold/italic
				style = (STYLE_BOLD if tr in (2, 6) else 0) | (STYLE_ITALIC if abs(ang) < 0.05 and m[3] and abs(m[2] / m[3]) > 0.12 else 0)
				for it in items:
					if isinstance(it, (int, float)):
						tx = -it / 1000.0 * fs * th
						tm = (tm[0], tm[1], tm[2], tm[3], tm[4] + tx * tm[0], tm[5] + tx * tm[1])
						continue
					if not isinstance(it, bytes):
						continue
					for code in font.codes(it):
						m = _mul(tm, ctm)
						x = rise * m[2] + m[4]
						y = rise * m[3] + m[5]
						w = font.width(code) / 1000.0
						box = self.box
						if box is not None and (y < box[1] - 1.0 or y > box[3] + 1.0 or x < box[0] - 1.0 or x > box[2] + 1.0):
							# outside the page (a line a browser cut at the page end draws its tops
							# below the page; the whole line is on the next page)
							tm = (tm[0], tm[1], tm[2], tm[3], tm[4] + (w * fs + tc) * th * tm[0], tm[5] + (w * fs + tc) * th * tm[1])
							continue
						tx = (w * fs + tc + (tw if (not font.cid and code == 32) else 0.0)) * th
						u = x * ca + y * sa
						v = -x * sa + y * ca
						glyphs.append((font, code, u, v, size, tx * scale, span, mcid, x, y, style))
						font.used[code] = font.used.get(code, 0) + 1
						tm = (tm[0], tm[1], tm[2], tm[3], tm[4] + tx * tm[0], tm[5] + tx * tm[1])
			elif op == "BDC" or op == "BMC":
				props = args[-1] if op == "BDC" and args else None
				if isinstance(props, str) and not isinstance(props, bytes):
					props = r((r(res.get("Properties")) or {}).get(props)) if isinstance(res, dict) else None
				props = r(props)
				mi = r(props.get("MCID")) if isinstance(props, dict) and depth == 0 else None
				mcids.append(mi if isinstance(mi, int) else None)
				if isinstance(mi, int):
					mcid = mi
				at = props.get("ActualText") if isinstance(props, dict) else None
				at = r(at)
				if isinstance(at, bytes):
					if at[:2] == b"\xfe\xff":
						at = at[2:].decode("utf-16-be", "replace")
					elif at[:2] == b"\xff\xfe":
						at = at[2:].decode("utf-16-le", "replace")
					else:
						at = at.decode("latin-1")
					self.spanId += 1
					mc.append([self.spanId, at])
					span = mc[-1]
				else:
					mc.append(None)
			elif op == "EMC":
				if mc:
					mc.pop()
				span = next((x for x in reversed(mc) if x is not None), None)
				if mcids:
					mcids.pop()
				mcid = next((x for x in reversed(mcids) if x is not None), mcid0)
			elif op == "Td" or op == "TD":
				if len(args) >= 2:
					tx, ty = _num(args[0]), _num(args[1])
					if op == "TD":
						tl = -ty
					tlm = _mul((1, 0, 0, 1, tx, ty), tlm)
					tm = tlm
			elif op == "Tm":
				if len(args) >= 6:
					tlm = tm = tuple(_num(a) for a in args[:6])
			elif op == "T*":
				tlm = _mul((1, 0, 0, 1, 0, -tl), tlm)
				tm = tlm
			elif op == "Tf":
				if len(args) >= 2:
					font = self.font(res, args[0])
					fs = _num(args[1], 1.0)
			elif op == "BT":
				tm = tlm = _ID
			elif op == "Tc":
				tc = _num(args[0]) if args else 0.0
			elif op == "Tw":
				tw = _num(args[0]) if args else 0.0
			elif op == "Tz":
				th = _num(args[0], 100.0) / 100.0 if args else 1.0
			elif op == "TL":
				tl = _num(args[0]) if args else 0.0
			elif op == "Ts":
				rise = _num(args[0]) if args else 0.0
			elif op == "cm":
				if len(args) >= 6:
					ctm = _mul(tuple(_num(a) for a in args[:6]), ctm)
			elif op == "q":
				stack.append((ctm, font, fs, tc, tw, th, tl, rise, tr))
			elif op == "Q":
				if stack:
					ctm, font, fs, tc, tw, th, tl, rise, tr = stack.pop()
			elif op == "Tr":
				tr = int(_num(args[0])) if args else 0
			elif lines is not None and op in _PATH_OPS:
				# the lines of a table, read in the same pass as the text
				if op == "re" and len(args) >= 4:
					rx, ry, rw, rh = args[:4]
					pts = [pdfLayout._pt(ctm, rx, ry), pdfLayout._pt(ctm, rx + rw, ry), pdfLayout._pt(ctm, rx + rw, ry + rh), pdfLayout._pt(ctm, rx, ry + rh)]
					path.append(("re", min(c[0] for c in pts), min(c[1] for c in pts), max(c[0] for c in pts), max(c[1] for c in pts)))
					subp = []
				elif op == "m" and len(args) >= 2:
					pstart = pdfLayout._pt(ctm, args[0], args[1])
					subp = [pstart]
				elif op == "l" and len(args) >= 2 and subp:
					pq = pdfLayout._pt(ctm, args[0], args[1])
					path.append(("l", subp[-1], pq))
					subp.append(pq)
				elif op == "h" and subp and pstart is not None:
					path.append(("l", subp[-1], pstart))
					subp.append(pstart)
				elif op in ("c", "v", "y"):
					if len(args) >= 2:
						subp.append(pdfLayout._pt(ctm, args[-2], args[-1]))
				else:
					fill = op in ("f", "F", "f*", "B", "B*", "b", "b*")
					stroke = op in ("S", "s", "B", "B*", "b", "b*")
					if (fill or stroke) and path:
						pdfLayout._paint(path, fill, stroke, lines[0], lines[1])
					path = []
					subp = []
					pstart = None
			elif op == "Do" and args and depth < 8:
				xo = r((r(res.get("XObject")) or {}).get(args[0])) if isinstance(res, dict) else None
				if isinstance(xo, pdfReader.Stream) and r(xo.dict.get("Subtype")) == "Form":
					mat = r(xo.dict.get("Matrix"))
					fm = tuple(_num(a) for a in mat[:6]) if isinstance(mat, list) and len(mat) >= 6 else _ID
					try:
						sub = self.doc.decode(xo)
					except Exception:
						continue
					self.run(sub, xo.dict.get("Resources") or res, _mul(fm, ctm), depth + 1, mcid)
				elif isinstance(xo, pdfReader.Stream) and r(xo.dict.get("Subtype")) == "Image" and lines is not None:
					pts = [(ctm[4] + a * ctm[0] + b * ctm[2], ctm[5] + a * ctm[1] + b * ctm[3]) for a, b in ((0, 0), (1, 0), (0, 1), (1, 1))]
					box = (min(q[0] for q in pts), min(q[1] for q in pts), max(q[0] for q in pts), max(q[1] for q in pts))
					if box[2] - box[0] > 30 and box[3] - box[1] > 30:
						self.images.append(box)


def _pageBox(doc, page):
	"""The visible area of a page (CropBox, else MediaBox) as (x0, y0, x1, y1), or None."""
	r = doc.resolve
	for k in ("CropBox", "MediaBox"):
		b = r(page.get(k))
		if isinstance(b, list) and len(b) >= 4:
			v = [r(x) for x in b[:4]]
			if all(isinstance(x, (int, float)) for x in v):
				x0, y0, x1, y1 = v
				if x1 - x0 > 10 and y1 - y0 > 10 or x0 - x1 > 10 and y0 - y1 > 10:
					return (min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1))
	return None


class Word:
	__slots__ = ("glyphs", "page")

	def __init__(self, page):
		self.glyphs = []
		self.page = page


def _isSpace(font, code, span=None):
	if span is not None and span[1] and any(c.isprintable() and not c.isspace() for c in span[1]):
		return False
	if span is not None and span[1]:
		return True  # ActualText of spaces or control characters only (some producers write "\x03")
	tr = getattr(font, "truth", {}).get(code)
	if tr and tr.strip() and tr.isprintable():
		# the glyph's real letters win: Word often maps letters like ज/ह to a space in its text table
		return False
	t = font.text(code)
	if t:
		# Word maps its space glyph to a zero-width joiner in some fonts, so every space reads
		# U+200D; it is a space glyph all the same (a joiner is told apart by its width below)
		return not t.strip("\u200c\u200d").strip()
	return False


# (not ः: Preeti's M is also the colon; not ्: some producers start a glyph with it)
_TRAILING = set("\u093e\u0940\u0941\u0942\u0943\u0944\u0945\u0946\u0947\u0948\u0949\u094a\u094b\u094c\u0901\u0902")


def _isTrailingSign(font, code):
	"""A glyph that can only follow a letter (a vowel sign after its consonant, ं, ्), so it never
	begins a word however far it is drawn from the letter before (ि is drawn first: not this)."""
	truth_map = getattr(font, "truth", {})
	truth_char = truth_map.get(code) if isinstance(truth_map, dict) else None
	t = getattr(font, "legacyKeys", {}).get(code, truth_char or font.text(code))
	if not t:
		return False
	legacy = getattr(font, "legacy", None)
	if legacy:
		if legacy == "krutidev":
			return False
		v = legacyFonts.keyTable(legacy).get(t[0])
		return bool(v) and v[0] in _TRAILING
	return t[0] in _TRAILING


def _isSymbolFont(font):
	"""Keep pictographic/notation fonts outside Nepali linguistic inference.

	A footnote marker touching a word is not an unknown Devanagari letter.
	Legacy identification takes precedence over a misleading font name.
	"""
	if getattr(font, "legacy", None):
		return False
	family = glyphRefs.norm(getattr(font, "baseFont", ""))
	return family.startswith(("webdings", "wingdings")) or family == "symbol"


# a fill-in line of a form (dots, underscores, Preeti's = for the dot)
_FILL_CHARS = frozenset("=._-\u2013\u2014\u2026\u00b7")
_FILLER = re.compile(r"^[=._\-\u2013\u2014\u2026\u00b7]{3,}$")

# letters of scripts written right to left: their runs are drawn right to left on purpose
_RTL_SCRIPT = re.compile("[\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufeff]")
_REVERSED = [0]  # runs turned round by _leftToRight (for the index's stats)


def _leftToRight(glyphs):
	"""The glyphs with each run drawn right to left put left to right.

	Some PDF makers draw a line from its last letter to its first ("Microsoft Print to PDF"
	reprinting a PDF: every letter is at its place on the page, only the order in the file is
	backwards). Read in drawing order the line comes out backwards; read by position (as Chrome
	does) the letters are in order but each sign drawn without width (े ु ू, the reph) lands
	after the letter it shares its place with. A run is backwards when letters, one after the
	other, each end where the one drawn before it starts; signs drawn without moving the pen at
	that place belong to the run. Such a run, turned round, is exactly the line as written, for
	any font (Preeti, Unicode, any other). Two such steps prove a run backwards; on a line that
	has one, a shorter run (a two-letter word) is backwards too. Runs in Arabic or Hebrew letters
	are drawn right to left on purpose and stay as they are."""
	n = len(glyphs)
	runs = []
	i = 0
	while i < n:
		font0, code0, u0, v0, size0, adv0 = glyphs[i][:6]
		size0 = size0 or 1.0
		tol = 0.12 * size0
		gapMax = 0.35 * size0  # (letters spaced out: a title drawn with gaps between its letters)
		cursor = u0
		steps = 0
		k = i + 1
		while k < n:
			font, code, u, v, size, adv = glyphs[k][:6]
			size = size or size0
			if abs(v - v0) > 0.3 * size0:
				break
			if adv <= 0.02 * size:
				# drawn without moving the pen: a sign of the letter the run reaches next (drawn
				# backwards, a sign comes before its letter), somewhere over it (Word places ु, ै
				# inside the letter's width)
				if cursor - 1.0 * size0 <= u <= cursor + tol:
					k += 1
					continue
				break
			if u < cursor - 0.05 * size0 and cursor - gapMax <= u + adv <= cursor + tol:
				cursor = u
				steps += 1
				k += 1
				continue
			break
		if steps >= 1 and adv0 > 0.02 * size0:
			# signs drawn just before the run's first letter are signs of that letter (drawn
			# backwards, a sign comes before its letter): they belong to the run
			a = i
			while a > 0 and a > (runs[-1][1] if runs else 0):
				fp, cp, up, vp, sp, ap = glyphs[a - 1][:6]
				if ap <= 0.02 * (sp or size0) and abs(vp - v0) <= 0.3 * size0 and u0 - tol <= up <= u0 + adv0 + tol:
					a -= 1
				else:
					break
			runs.append((a, k, steps, round(v0 / (0.3 * size0))))
			i = k
		else:
			i += 1
	if not runs:
		return glyphs
	strongLines = {line for _i, _k, steps, line in runs if steps >= 2}
	if not strongLines:
		return glyphs
	out = []
	last = 0
	for i, k, steps, line in runs:
		if line not in strongLines:
			continue
		if any(_RTL_SCRIPT.search(g[0].text(g[1]) or "") for g in glyphs[i:k]):
			continue
		out.extend(glyphs[last:i])
		out.extend(reversed(glyphs[i:k]))
		last = k
		_REVERSED[0] += 1
	out.extend(glyphs[last:])
	return out


def _words(glyphs, page):
	"""Group drawn glyphs into lines and words (by position), in drawing order (a run drawn right
	to left is first turned round: _leftToRight)."""
	# Deduplicate fake-bold overprinting (same font & code drawn within <= 0.8 pt)
	# (positions kept in 0.8 pt cells: a glyph is compared with those of the cells around it only,
	# not with every earlier one - that took seconds on a long page)
	seen = {}
	dedup = []
	for n, g in enumerate(glyphs):
		_tick(n, 127)
		font, code, u, v, size, adv, span = g[:7]
		cu, cv = math.floor(u / 0.8), math.floor(v / 0.8)
		fk = id(font)
		is_dup = False
		for du in (-1, 0, 1):
			for dv in (-1, 0, 1):
				for pu, pv in seen.get((fk, code, cu + du, cv + dv), ()):
					if abs(u - pu) <= 0.8 and abs(v - pv) <= 0.8:
						is_dup = True
						break
				if is_dup:
					break
			if is_dup:
				break
		if not is_dup:
			seen.setdefault((fk, code, cu, cv), []).append((u, v))
			t = font.text(code)
			if ("wingdings" in font.baseFont.lower() or "symbol" in font.baseFont.lower()) and t in ("\x01", "\x02", "\x03", "§", "Å", "´", "•"):
				g = (font, code, u, v, size, adv, ("bullet", "•")) + tuple(g[7:])
			dedup.append(g)
	dedup = _leftToRight(dedup)

	words = []
	cur = None
	lineV = None
	zsp = None  # where a zero-width space glyph was drawn, until the next letter
	endU = 0.0
	pend = []    # space glyphs of this line not yet passed: (u, advance)
	lastV = None
	for n, g in enumerate(dedup):
		_tick(n, 15)
		font, code, u, v, size, adv, span = g[:7]
		size = size or 1.0
		blank = _isSpace(font, code, span)
		is_bullet = (span and span[0] == "bullet") or font.text(code) == "•" or ("wingdings" in font.baseFont.lower())
		symbolBoundary = bool(cur and cur.glyphs and _isSymbolFont(font) != _isSymbolFont(cur.glyphs[-1][0]))
		prev_is_bullet = cur.glyphs and ((cur.glyphs[-1][6] and cur.glyphs[-1][6][0] == "bullet") or cur.glyphs[-1][0].text(cur.glyphs[-1][1]) == "•" or ("wingdings" in cur.glyphs[-1][0].baseFont.lower())) if cur else False
		if lineV is None or (abs(v - lineV) > 0.5 * size and (lastV is None or abs(v - lastV) > 0.5 * size)) or u < endU - 2.5 * size:
			if cur is not None and cur.glyphs:
				words.append(cur)
			cur = Word((page, True))
			lineV = v
			endU = u
			zsp = None
			# a line may begin with the space that follows a sign drawn after it (LibreOffice
			# draws "• " as the space, then the bullet in another font)
			pend = [(u, adv)] if blank and adv > 0.05 * size else []
		elif blank and adv <= 0.05 * size:
			# a space glyph that does not move the pen (InDesign draws runs of them) is no break;
			# a real gap after it is still found by the distance test
			zsp = max(endU, u)
		elif blank:
			# decided at the next glyphs: a "space" that the next letter is drawn over is an
			# invisible joiner (Word puts ZWJ/ZWNJ as a space glyph), not a word break; and
			# punctuation in another font may be drawn after the spaces around it (LibreOffice:
			# "गा.पा. - वडा" draws both spaces first, then "." and "-")
			pend.append((u, adv))
		elif pend:
			brk = False
			keep = []
			for su, sadv in pend:
				if u >= su + 0.5 * sadv:
					brk = True   # the letter is past the space: a new word
				elif u + 0.1 * size < su:
					keep.append((su, sadv))  # drawn before the space: it still separates what follows
				# else: drawn over the space - a joiner, no break
			pend = keep
			if brk or is_bullet or prev_is_bullet or symbolBoundary or (zsp is not None and u - zsp > _ZSP_GAP * size and not _isTrailingSign(font, code)):
				if cur.glyphs:
					words.append(cur)
					cur = Word((page, False))
		elif ((u - endU > 0.2 * size or (zsp is not None and u - zsp > _ZSP_GAP * size)) and not (cur.glyphs and _isTrailingSign(font, code))) or is_bullet or prev_is_bullet or symbolBoundary:
			# (a zero-width space then a visible gap is a word space: InDesign sets tight lines that
			# way, and "विषयहरू समेटेर मुलुकको" was read as one word)
			if cur.glyphs:
				words.append(cur)
				cur = Word((page, False))
		if not blank:
			cur.glyphs.append(g)
			lastV = v
			if adv > 0.05 * size:
				zsp = None  # (a sign drawn without moving the pen, like Preeti's reph, keeps it)
			elif zsp is not None:
				zsp = max(zsp, u + adv)  # (the gap is measured from the end of a sign drawn after the space: खारे|ज)
		endU = max(endU, u + adv)
	if cur is not None and cur.glyphs:
		words.append(cur)

	# If glyphs on the same horizontal line were drawn out of horizontal order (Word/InDesign out-of-order chunks),
	# sort the words in each line run left-to-right so reading order matches visual reading order.
	has_out_of_order = False
	for i in range(len(words) - 1):
		w1, w2 = words[i], words[i + 1]
		if not w1.glyphs or not w2.glyphs:
			continue
		v1 = sum(g[3] for g in w1.glyphs) / len(w1.glyphs)
		v2 = sum(g[3] for g in w2.glyphs) / len(w2.glyphs)
		s = max(g[4] or 12.0 for g in w1.glyphs)
		if abs(v1 - v2) <= 0.4 * s and min(g[2] for g in w2.glyphs) < min(g[2] for g in w1.glyphs) - 1.0:
			has_out_of_order = True
			break

	if has_out_of_order:
		lines = []
		cur_line = []
		cur_v = None
		for w in words:
			if not w.glyphs:
				continue
			v = sum(g[3] for g in w.glyphs) / len(w.glyphs)
			s = max(g[4] or 12.0 for g in w.glyphs)
			if cur_v is None or abs(v - cur_v) <= 0.4 * s:
				cur_line.append(w)
				cur_v = v if cur_v is None else (cur_v * 0.8 + v * 0.2)
			else:
				lines.append(cur_line)
				cur_line = [w]
				cur_v = v
		if cur_line:
			lines.append(cur_line)

		sorted_words = []
		for line in lines:
			out_of_order = any(min(g[2] for g in line[i+1].glyphs) < min(g[2] for g in line[i].glyphs) - 1.0 for i in range(len(line)-1))
			if out_of_order:
				line.sort(key=lambda w: min(g[2] for g in w.glyphs))
				merged = []
				i = 0
				while i < len(line):
					w = line[i]
					x1 = max(g[2] + g[5] for g in w.glyphs)
					if i + 1 < len(line):
						next_w = line[i + 1]
						next_x0 = min(g[2] for g in next_w.glyphs)
						if abs(next_x0 - x1) <= 1.5 and _isSymbolFont(w.glyphs[-1][0]) == _isSymbolFont(next_w.glyphs[0][0]):
							w.glyphs.extend(next_w.glyphs)
							i += 1
					merged.append(w)
					i += 1
				line = merged
			if line:
				line[0].page = (page, True)
				for w in line[1:]:
					w.page = (page, False)
			sorted_words.extend(line)
		words = sorted_words

	return words


# ---------------------------------------------------------------- the document index

_KEYS_PERCENT = re.compile(r"^([!@#$^&*()]+)(%[,.)]*)$")


class DocIndex:
	"""What the viewer shows -> the real text, for one PDF."""

	def __init__(self):
		self.B = ""            # everything the viewer shows, without spaces
		self.starts = []       # word start offsets in B
		self.words = []        # (fixed text or None, akshar map or None, legacy encoding or None, raw shown text)
		self.lineStart = []    # True if the word starts a line
		self._hint = 0
		self._byKey = None
		self._byBag = None
		self.preparing = False  # (True while prepare() runs in the background)
		self._notReady = False
		self.reversedRuns = 0  # runs the PDF draws right to left (turned round when read)
		self.zeroKeys = ""     # keys of signs drawn without width, in a document that has such runs
		self.fixedWords = 0
		self.stats = {}
		self.layout = None     # tables, headings, paragraphs (pdfLayout), or None
		self.touched = None    # a list while a copy collects the index words it read
		self.trustedLegacy = set()
		self.legacySource = {}
		self.legacyTables = {}

	# -- building -------------------------------------------------------------

	@classmethod
	def build(cls, data, timeLimit=120.0, progress=None, detector=None, pause=None, isWord=None, maxPages=None):
		"""maxPages: only the first pages (a quick first index while the whole document is read)."""
		before = getattr(_tl, "pause", None)
		_tl.pause = pdfLayout._tl.pause = pause
		try:
			return cls._build(data, timeLimit, progress, detector, pause, isWord, maxPages)
		finally:
			_tl.pause = pdfLayout._tl.pause = before

	@classmethod
	def _build(cls, data, timeLimit, progress, detector, pause, isWord, maxPages):
		doc = pdfReader.Document(data)
		pages = doc.pages()
		if maxPages:
			pages = pages[:maxPages]
		fonts = {}
		pageGlyphs = []
		deadline = time.monotonic() + timeLimit
		# the layout (tables, headings) is read for the whole document only, not for the quick
		# index of the first pages
		withLayout = LAYOUT and not maxPages
		struct = None
		pageTables = {}
		pageLines = {}
		pageImages = {}
		if withLayout:
			try:
				struct = pdfLayout.structure(doc, pdfLayout.pageRefs(doc), deadline)
			except Exception:
				struct = None
		for pn, page in enumerate(pages):
			pr = _PageReader(doc, fonts, deadline, pause)
			pr.box = _pageBox(doc, page)
			try:
				data = doc.contentData(page)
				if withLayout and data and _LINE_OPS.search(data, 0, 2000000):
					pr.lines = ([], [])
				pr.run(data, page.get("Resources"), _ID)
			except TimeoutError:
				break
			except Exception:
				pass
			if pr.images:
				pageImages[pn] = pr.images
			if pr.lines and pr.lines[0]:
				try:
					pageLines[pn] = pdfLayout._merge(pr.lines[0])
					t = pdfLayout.gridTables(pr.lines[0], pr.lines[1]) if pr.lines[1] else None
					if t:
						pageTables[pn] = t
				except Exception:
					pass
			pageGlyphs.append((pn, pr.glyphs))
			if progress:
				progress(pn + 1, len(pages))
			if time.monotonic() > deadline:
				break
		realFonts = [f for k, f in fonts.items() if k != "_keep" and f is not None]
		for f in realFonts:
			f.resolveGlyphs()
			if pause:
				pause()
		global _wordCheck
		_wordCheck = isWord
		# Establish outline-verified legacy fonts before grouping marks into words.
		if detector is not None:
			_detectLegacyFonts(realFonts, [], detector)
		allWords = []
		_REVERSED[0] = 0
		for pn, gl in pageGlyphs:
			allWords.extend(_words(gl, pn))
			if pause:
				pause()
		if isWord is not None and INFER:
			try:
				# (the quick index of the first pages must be ready at once: a short look only)
				_inferFonts(realFonts, allWords, isWord, (time.monotonic() + 0.5) if maxPages else deadline + 60, pause)
			except Exception:
				pass
		# fonts with no legacy name whose text reads as Preeti/Kruti Dev
		if detector is not None:
			_detectLegacyFonts(realFonts, allWords, detector)
		if isWord is not None:
			try:
				_bfPreferences(realFonts, allWords, isWord)
			except Exception:
				pass
		idx = cls()
		idx.reversedRuns = _REVERSED[0]
		if idx.reversedRuns:
			# keys of signs drawn without width: in a run drawn backwards the viewer puts each one
			# after the letter it shares its place with, so lookups let them move (_findMoved)
			zk = set()
			for w in allWords:
				for g in w.glyphs:
					if g[5] <= 0.02 * (g[4] or 1.0):
						t = g[0].text(g[1]) or ""
						if t and not t.isspace():
							zk.update(t)
			idx.zeroKeys = "".join(sorted(zk))
		idx._fill(allWords, pause)
		if withLayout:
			try:
				boxes = []
				for n, w in enumerate(allWords):
					_tick(n, 63)
					boxes.append(pdfLayout.wordBox(w))
				layout = pdfLayout.analyse(struct, pageTables, boxes, idx._order, pageLines, pageImages)
				wpage = [0] * len(idx.words)
				for wi, i in enumerate(idx._order):
					if i is not None:
						wpage[i] = allWords[wi].page[0] if isinstance(allWords[wi].page, tuple) else 0
				layout["wpage"] = wpage
				idx.layout = layout
			except Exception:
				idx.layout = None
		idx._order = None
		idx.stats = {"pages": len(pages), "words": len(idx.words), "fixed": idx.fixedWords,
			"fonts": [(f.baseFont, f.legacy, len(f.used), len(f.truth)) for f in realFonts if f.used]}
		return idx

	def _fill(self, allWords, pause=None):
		B = []
		pos = 0
		self._order = order = []   # grouped word -> its place in self.words (None: not kept)
		for n, w in enumerate(allWords):
			if pause and not n & 15:
				pause()
			shown, fixed, amap, enc = _wordTexts(w)
			glyphCertain = all(g[1] in g[0].truth and g[1] not in g[0].weak for g in w.glyphs)

			if fixed and enc is None and not glyphCertain and _wordCheck is not None:
				cl = devanagariRepair.finalClean(fixed, _wordCheck)
				if cl is not None:
					fixed, amap = cl, None
			if fixed is None and _wordCheck is not None and "र्" in shown:
				# some producers write each reph cluster's text twice over (ActualText "गर्नन",
				# "अन्तर्गगत" for the गर्न, अन्तर्गत the page draws): the doubled letter goes
				# when that makes the dictionary word and the doubled form is none
				dd = _REPH_DOUBLE.sub(r"\1", shown)
				core = dd.strip(_PUNCT)
				if dd != shown and core and _wordCheck(core) and not _wordCheck(shown.strip(_PUNCT)):
					fixed = dd

			key = keyOf(shown)
			if not key:
				order.append(None)
				continue
			order.append(len(self.words))
			self.starts.append(pos)
			self.lineStart.append(w.page[1] if isinstance(w.page, tuple) else False)
			if fixed == "\u0903":
				fixed = ":"  # a visarga standing alone is the colon typed with the same key (संस्करण : २०७२)
			if fixed is not None and fixed != shown:
				self.fixedWords += 1
			self.words.append((fixed, amap, enc, key))
			if enc and all(getattr(g[0], "legacyTrusted", False) for g in w.glyphs if g[0].legacy):
				wi = len(self.words) - 1
				self.trustedLegacy.add(wi)
				if all(g[0].legacy == enc for g in w.glyphs):
					canonical = keyOf("".join(getattr(g[0], "legacyKeys", {}).get(g[1], g[0].text(g[1])) for g in w.glyphs))
					if len(canonical) == len(key):
						self.legacySource[wi] = canonical
						self.legacyTables[wi] = getattr(w.glyphs[0][0], "legacyTable", None)
			B.append(key.translate(_NORM))
			pos += len(key)
		self.B = "".join(B)
		self._fixMovedSigns(pause)
		self._buildF()

	def _fixMovedSigns(self, pause=None):
		"""Signs a PDF maker wrote one letter too far right (शल्ुक for शुल्क, परिमाजर्न for परिमार्जन),
		also in Preeti words. First the words whose letters cannot be right as they stand; when that
		shows the document has the pattern (three words proven by the dictionary), also the words
		that could be right but are no words. A word is only changed into a known word, except a
		word that cannot be right as it stands."""
		pattern = glyphOrder.Pattern()
		self.movedSigns = 0
		todo = []
		for n, (fixed, amap, enc, key) in enumerate(self.words):
			if pause and not n & 255:
				pause()
			text = fixed if fixed is not None else key
			if not text or not glyphOrder._DEVA_RE.search(text):
				continue
			lead, core, trail = glyphOrder._split(text)
			if not core or " " in core:
				continue
			if not glyphOrder.valid(core):
				fx = glyphOrder.fixWord(core, pattern, allowValid=True, force=False)
				if fx is not None:
					pattern.note(fx[1])
					self.words[n] = (lead + fx[0] + trail, None, enc, key)
					self.movedSigns += 1
					continue
				todo.append(n)
			else:
				todo.append(n)
		if not (pattern.shows("mark") or pattern.shows("reph")):
			# not this document's pattern: only words that cannot be right get the likeliest move
			for n in todo:
				fixed, amap, enc, key = self.words[n]
				text = fixed if fixed is not None else key
				lead, core, trail = glyphOrder._split(text)
				if not glyphOrder.valid(core):
					fx = glyphOrder.fixWord(core, pattern, allowValid=True, force=True)
					if fx is not None:
						self.words[n] = (lead + fx[0] + trail, None, enc, key)
						self.movedSigns += 1
			return
		for c, n in enumerate(todo):
			if pause and not c & 255:
				pause()
			fixed, amap, enc, key = self.words[n]
			text = fixed if fixed is not None else key
			lead, core, trail = glyphOrder._split(text)
			fx = glyphOrder.fixWord(core, pattern, allowValid=True, force=True)
			if fx is None and not glyphOrder.known(core) and len(core) >= 4:
				sp = glyphOrder.splitGlued(core, pattern)
				if sp is not None:
					fx = (" ".join(sp[0]), sp[1])
			if fx is not None:
				self.words[n] = (lead + fx[0] + trail, None, enc, key)
				self.movedSigns += 1

	def _buildF(self):
		"""F: the real text without spaces (when the viewer already shows correct text, it is found here)."""
		F = []
		fStarts = []
		pos = 0
		for fixed, amap, enc, key in self.words:
			fk = keyOf(fixed) if fixed is not None else key
			fStarts.append(pos)
			F.append(fk.translate(_NORM))
			pos += len(fk)
		self.F = "".join(F)
		self.fStarts = fStarts
		# skeleton of B: B without vowel signs/marks, so a viewer that moves a sign one letter
		# (PDFium orders by position: मुख -> मखु) still finds its place
		B = self.B
		self.SB = _MARKS.sub("", B)
		pos = array.array("i")
		for m in _NOTMARK.finditer(B):
			pos.append(m.start())
		self.SBpos = pos
		# skeleton of B without the signs drawn without width too (only for a document with runs
		# drawn backwards, where the viewer moves those signs: see _leftToRight)
		self.ZB = ""
		self.ZBpos = None
		zk = getattr(self, "zeroKeys", "")
		if zk:
			drop = re.compile("[%s]|%s" % (re.escape(zk), _MARKS.pattern))
			keep = []
			zpos = array.array("i")
			for i, ch in enumerate(B):
				if not drop.match(ch):
					keep.append(ch)
					zpos.append(i)
			self.ZB = "".join(keep)
			self.ZBpos = zpos
			self._zeroDrop = drop

	def continuesLine(self, prev, nxt):
		"""True when the viewer's text `nxt` follows `prev` on the same line of the page, False when
		it begins the next line of the page, None when the document does not tell. PDFium starts
		a new line wherever a glyph is drawn outside the height of the text before it: a sign
		drawn below its letter (the ् of पाठ्यक्रम, the ु of प्रमुख in a large heading) becomes a
		line of its own, and the rest of the word another line."""
		SB = getattr(self, "SB", None)
		if not SB:
			return None
		a = _MARKS.sub("", matchKey(prev))[-12:]
		b = _MARKS.sub("", matchKey(nxt))[:12]
		if len(a) < 1 or not b or len(a + b) < 3:
			return None
		pos = self.SBpos
		hs = bisect.bisect_left(pos, self._hint) if self._hint else 0
		best = -1
		q = SB.find(a + b)
		tries = 0
		while q >= 0 and tries < 40:
			if best < 0 or abs(q - hs) < abs(best - hs):
				best = q
			tries += 1
			q = SB.find(a + b, q + 1)
		if best < 0:
			return None
		last = pos[best + len(a) - 1]   # the last letter of prev, in B
		first = pos[best + len(a)]      # the first letter of nxt
		i = bisect.bisect_right(self.starts, first) - 1
		if i < 0:
			return None
		if self.starts[i] <= last:
			return True  # one word of the page: the viewer broke it
		# a word of its own: on this line of the page unless it begins the next one
		return not self.lineStart[i]

	def _findF(self, key, tolerant=True):
		F = getattr(self, "F", "")
		if not F:
			return -1
		start = self.fStarts[bisect.bisect_right(self.starts, self._hint) - 1] if self.starts and self._hint else 0
		p = F.find(key, max(0, start))
		if p < 0 and start:
			p = F.find(key)
		if p >= 0:
			return p
		if not tolerant:
			return -1
		# Anchor and overlap search in F (tolerant to dropped/extra characters or bullets from viewers)
		n = len(key)
		if n >= 6:
			from collections import Counter
			cw = Counter(key)
			best = (0, -1)
			for a in sorted({0, n // 4, n // 2, (3 * n) // 4, max(0, n - 8)}):
				chunk = key[a:a + 6]
				if len(chunk) < 5:
					continue
				for s in (start, 0):
					q = F.find(chunk, s)
					while q >= 0:
						cand = max(0, q - a)
						score = sum((cw & Counter(F[cand:cand + n])).values())
						if score > best[0]:
							best = (score, cand)
						q = F.find(chunk, q + 1)
						if q > cand + 500:
							break
					if best[0] >= 0.8 * n:
						break
				if best[0] >= 0.8 * n:
					break
			if best[0] >= 0.9 * n and _MOVABLE_SIGNS.sub("", F[best[1]:best[1] + n]) == _MOVABLE_SIGNS.sub("", key):
				return best[1]
		return -1

	def _spanF(self, a, b, extend=True):
		# Extend b to the full boundary of the last word covering b so trailing words are never cut in half
		# (only for a tolerant match: an exact piece of a word must stay that piece, or it is read twice)
		if extend and getattr(self, "fStarts", None):
			i_b = bisect.bisect_right(self.fStarts, b) - 1
			if 0 <= i_b < len(self.words):
				s_b = self.fStarts[i_b]
				wtext_b = self.words[i_b][0] if self.words[i_b][0] is not None else self.words[i_b][3]
				wlen_b = len(keyOf(wtext_b))
				if b < s_b + wlen_b:
					b = s_b + wlen_b
		out = []
		i = bisect.bisect_right(self.fStarts, a) - 1
		n = len(self.words)
		while i < n and self.fStarts[i] < b:
			s = self.fStarts[i]
			fixed, amap, enc, key = self.words[i]
			wtext = fixed if fixed is not None else key
			fk = keyOf(wtext)
			lo = max(a, s) - s
			hi = min(b, s + len(fk)) - s
			if hi > lo:
				if self.touched is not None:
					self.touched.append(i)
				if lo == 0 and hi == len(fk):
					out.append((wtext, fixed is not None))
				else:
					aks = aksharas(fk)
					pos = 0
					sel = []
					over = []
					for ak in aks:
						if lo <= pos < hi:
							sel.append(ak)
						if pos < hi and pos + len(ak) > lo:
							over.append(ak)
						pos += len(ak)
					out.append(("".join(sel or over) or wtext, fixed is not None))
			i += 1
		self._hint = self.starts[min(max(i - 1, 0), len(self.starts) - 1)] if self.starts else 0
		return out

	# -- lookups -----------------------------------------------------------------

	def _bfind(self, key):
		"""Exact place of `key` in B, near the last place read. A short piece ('वा') also occurs
		inside many longer words, so a place where it starts a word is preferred."""
		B = self.B
		short = len(key) < 8
		for start in ((self._hint, 0) if self._hint else (0,)):
			p = B.find(key, start)
			if p < 0 or not short:
				if p >= 0:
					return p
				continue
			first = p
			tries = 0
			while p >= 0 and tries < 40:
				i = bisect.bisect_right(self.starts, p) - 1
				if i >= 0 and self.starts[i] == p:
					return p
				tries += 1
				p = B.find(key, p + 1)
			if key.isdigit() or len(key) <= 3:
				continue
			return first
		return -1

	def _findSkel(self, key):
		"""Start in B of the same letters as `key` with the vowel signs possibly moved."""
		SB = getattr(self, "SB", None)
		if not SB:
			return -1
		sk = _MARKS.sub("", key)
		if len(sk) < 2 or len(sk) == len(key):
			return -1
		lead = len(key) - len(key.lstrip("\u0900\u0901\u0902\u0903\u093a\u093b\u093c\u093d\u093e\u093f\u0940\u0941\u0942\u0943\u0944\u0945\u0946\u0947\u0948\u0949\u094a\u094b\u094c\u094d\u094e\u094f"))
		n = len(key)
		want = movementKey(key)
		B = self.B
		pos = self.SBpos
		hs = bisect.bisect_left(pos, self._hint) if self._hint else 0
		for start in ((hs, 0) if hs else (0,)):
			q = SB.find(sk, start)
			tries = 0
			while q >= 0 and tries < 60:
				tries += 1
				a = pos[q] - lead
				if a >= 0 and movementKey(B[a:a + n]) == want:
					return a
				q = SB.find(sk, q + 1)
		return -1

	def _findMoved(self, key):
		"""Start in B of `key` as the viewer shows a run the PDF draws backwards: the same letters
		in the same order, with the signs drawn without width each a letter or so away
		(मरो/े for मेरो/). The letters around the signs must match exactly, and the signs be the
		same ones."""
		ZB = getattr(self, "ZB", "")
		if not ZB:
			return -1
		return self._findInSkel(key, ZB, self.ZBpos, self._zeroDrop)

	def _findInSkel(self, key, ZB, pos, drop):
		sk = "".join(ch for ch in key if not drop.match(ch))
		n = len(key)
		if len(sk) < 3 or len(sk) == n:
			return -1
		lead = 0
		while lead < n and drop.match(key[lead]):
			lead += 1
		want = sorted(key)
		hs = bisect.bisect_left(pos, self._hint) if self._hint else 0
		for start in ((hs, 0) if hs else (0,)):
			q = ZB.find(sk, start)
			tries = 0
			while q >= 0 and tries < 60:
				tries += 1
				for a in (pos[q] - lead, pos[q]):
					if 0 <= a and sorted(self.B[a:a + n]) == want:
						return a
				q = ZB.find(sk, q + 1)
		return -1

	def _buildSignSkel(self, pause=None):
		"""For a Preeti (or other legacy-font) PDF not drawn backwards: B without the keys of signs
		drawn over or under a letter (े ु ं र् ...), which a viewer sometimes gives a letter or a
		word later than the PDF ("u/sf] ]" for u/]sf]: गरेको). Character and word reading place
		such a line with it; line reading has its own ways."""
		if getattr(self, "zeroKeys", "") or getattr(self, "_signSkel", None) is not None:
			return
		if not any(w[2] for w in self.words):
			self._signSkel = ()
			return
		drop = re.compile("[%s]" % re.escape(_LEGACY_ZERO_KEYS))
		keep = []
		zpos = array.array("i")
		for i, ch in enumerate(self.B):
			if pause and i % 20000 == 0:
				pause()
			if not drop.match(ch):
				keep.append(ch)
				zpos.append(i)
		self._signSkel = ("".join(keep), zpos, drop)

	def _findPlaced(self, key):
		"""_find, and for character and word reading also a line whose legacy-font signs the viewer
		moved (when the tables for that are ready: never built on NVDA's thread)."""
		p = self._find(key)
		if p >= 0:
			return p
		sk = getattr(self, "_signSkel", None)
		if sk:
			p = self._findInSkel(key, sk[0], sk[1], sk[2])
		return p

	def _find(self, key):
		"""Start of `key` in the document text. Viewers sometimes put a vowel sign one letter
		later than the PDF does (PDFium orders by position), so when the exact text is not found,
		pieces of it are used as anchors and the span is accepted if it holds the same letters."""
		misses = self.__dict__.setdefault("_misses", set())
		if key in misses:
			# (looked for before and not there: a line read again by character or word asks
			# again for the same text many times)
			return -1
		B = self.B
		p = B.find(key, self._hint)
		if p < 0:
			p = B.find(key)
		if p >= 0 and (key.isdigit() or len(key) <= 3):
			i = bisect.bisect_right(self.starts, p) - 1
			if i < 0 or self.starts[i] != p:
				p = -1
		if p < 0:
			p = self._findSkel(key)
		if p < 0:
			p = self._findMoved(key)
		if p < 0 and len(key) >= 10:
			n = len(key)
			want = movementKey(key)
			for a in sorted({0, n // 4, n // 2, (3 * n) // 4, max(0, n - 8)}):
				chunk = key[a:a + 8]
				if len(chunk) < 6:
					continue
				for start in (self._hint, 0):
					q = B.find(chunk, start)
					while q >= 0:
						cand = q - a
						if cand >= 0 and movementKey(B[cand:cand + n]) == want:
							p = cand
							break
						q = B.find(chunk, q + 1) if start == self._hint else -1
						if q > self._hint + 200000:
							break
					if p >= 0:
						break
				if p >= 0:
					break
			if p < 0:
				# same letters, a few different (a missing or extra sign): best overlap near an anchor
				from collections import Counter
				cw = Counter(key)
				best = (0, -1)
				for a in (0, n // 2, max(0, n - 8)):
					chunk = key[a:a + 8]
					if len(chunk) < 6:
						continue
					q = B.find(chunk, self._hint)
					if q < 0:
						q = B.find(chunk)
					if q >= 0:
						cand = max(0, q - a)
						score = sum((cw & Counter(B[cand:cand + n])).values())
						if score > best[0]:
							best = (score, cand)
				if best[0] >= 0.9 * n and _MOVABLE_SIGNS.sub("", B[best[1]:best[1] + n]) == _MOVABLE_SIGNS.sub("", key):
					p = best[1]
		if p < 0 and self.zeroKeys:
			p = self._findShuffled(key)
		if p >= 0:
			self._hint = p
		else:
			if len(misses) > 5000:
				misses.clear()
			misses.add(key)
		return p

	def _sortedWord(self, k):
		"""Start in B of the document word nearest the last place read that has the characters of
		`k` in some order (a word of a run drawn backwards that the viewer gives in pieces, ko| fu]
		for k|of]u), or -1. Only for words of three characters or more."""
		if len(k) < 3:
			return -1
		d = self.__dict__.get("_bySorted")
		if d is None:
			d = {}
			for i, w in enumerate(self.words):
				if len(w[3]) >= 3:
					d.setdefault("".join(sorted(w[3])), []).append(i)
			self._bySorted = d
		ws = d.get("".join(sorted(k)))
		if not ws:
			return -1
		h = self._hint
		starts = self.starts
		after = [i for i in ws if starts[i] >= h]
		i = min(after, key=lambda i: starts[i] - h) if after else min(ws, key=lambda i: abs(starts[i] - h))
		return starts[i]

	def _sameWordOrder(self, key, seg, c):
		"""True if the viewer's line `key` has the words of `seg` (the same characters, at c in B) in
		the document's order: inside a word any order, and a fill-in line (dots, dashes) anywhere;
		but two columns the viewer gives in another order are not the same line."""
		al = self._alignShuffled(key, seg)
		if al is None:
			return False
		starts = self.starts
		last = -1
		for i, j in enumerate(al):
			if key[i] in _FILL_CHARS:
				continue
			w = bisect.bisect_right(starts, c + j) - 1
			if w < last:
				return False
			last = w
		return True

	def _findShuffled(self, key):
		"""Start in B of `key` as the viewer shows a line of a run drawn backwards whose pieces it
		put in another order: a form's fill-in line drawn through its label ("k ===== l/rokq"
		for "kl/ro kq ====="), a number's brackets before its signs ("g -!_ =+" for "g+=-!_").
		The same characters, all of them, as whole words of the document, near a piece of the line
		that is there as it is."""
		n = len(key)
		if n < 4 or n > 600:
			# (a whole paragraph the viewer gives as one line is not a label with its fill-in line:
			# comparing its letters in every order took a key press's time)
			return -1
		cache = self.__dict__.setdefault("_shufCache", {})
		got = cache.get(key)
		if got is not None:
			return got
		got = self._sortedWord(key)
		if got >= 0:
			cache[key] = got
			return got
		B = self.B
		starts = self.starts
		want = sorted(key)
		size = 8 if n >= 16 else max(3, n // 2)
		tried = set()
		# anchors: pieces of the line spread over it, never a run of one character (a fill-in line
		# of dots is everywhere in a form)
		anchors = []
		offs = list(range(0, max(1, n - size + 1), max(1, size // 2)))
		if len(offs) > 48:
			offs = [offs[(k * (len(offs) - 1)) // 47] for k in range(48)]
		t0 = time.perf_counter()
		for a in offs:
			chunk = key[a:a + size]
			if len(chunk) >= 3 and len(set(chunk)) >= 3 and B.find(chunk) >= 0:
				anchors.append(a)
			if time.perf_counter() - t0 > 0.03:
				break
		if len(anchors) > 8:
			# (spread over the line: a piece the viewer moved shifts the anchors near it)
			anchors = [anchors[(k * (len(anchors) - 1)) // 7] for k in range(8)]
		for a in anchors:
			chunk = key[a:a + size]
			q = B.find(chunk, max(0, self._hint - 400))
			if q < 0:
				q = B.find(chunk)
			tries = 0
			while q >= 0 and tries < 8 and got < 0:
				tries += 1
				# the line starts at a word near where the anchor says (a piece moved before the
				# anchor shifts it by its length)
				lo = bisect.bisect_left(starts, max(0, q - a - 48))
				hi = bisect.bisect_right(starts, min(q, q - a + 48))
				for c in starts[lo:hi]:
					if c in tried or c + n < q + len(chunk):
						continue
					tried.add(c)
					e = bisect.bisect_left(starts, c + n)
					if not (e >= len(starts) or starts[e] == c + n):
						continue
					if sorted(B[c:c + n]) == want and self._sameWordOrder(key, B[c:c + n], c):
						got = c
						break
				q = B.find(chunk, q + 1)
			if got >= 0:
				break
		if len(cache) > 2000:
			cache.clear()
		cache[key] = got
		return got

	def _findLine(self, key):
		"""(p, h): the viewer's line `key` at p in B, its first h characters being the viewer's own
		text, not the document's (Chrome puts "Finished loading PDF" in front of the first line),
		or (-1, 0). Character and word reading place themselves in the line with it."""
		p = self._findPlaced(key)
		if p >= 0:
			return p, 0
		cache = self.__dict__.setdefault("_headCache", {})
		got = cache.get(key)
		if got is None:
			got = (-1, 0)
			n = len(key)
			B = self.B
			# (a quick test first: some six letters of the rest are in the document as they are)
			hs = range(1, min(48, n - 8))
			first = [h for h in hs if B.find(key[h:h + 6]) >= 0]
			later = [h for h in hs if h not in first and any(len(key[h + a:h + a + 6]) == 6 and B.find(key[h + a:h + a + 6]) >= 0 for a in (6, 12))]
			t0 = time.perf_counter()
			for h in (first + later)[:16]:
				if time.perf_counter() - t0 > 0.05:
					break  # (a line that is not in the document: a key press never waits long)
				q = self._findPlaced(key[h:])
				if q >= 0:
					got = (q, h)
					break
			if len(cache) > 2000:
				cache.clear()
			cache[key] = got
		if got[0] >= 0:
			self._hint = got[0]
		return got

	def lookup(self, text):
		"""Real text for what the viewer gave: list of (piece, certain) or None if unknown here.
		Pieces are words; uncertain pieces are the viewer's own text (to be repaired by the caller)."""
		s_text = text.strip()
		if s_text and all("\u0900" <= c <= "\u0903" or "\u093a" <= c <= "\u094f" or "\u0951" <= c <= "\u0957" or "\u0962" <= c <= "\u0963" for c in s_text):
			return None
		key = matchKey(text)
		if not key:
			return None
		if not any(c.isspace() for c in text.strip()):
			conflicts = self.__dict__.get("_ambiguousShown")
			if conflicts is None:
				candidates = {}
				for fixed, amap, enc, shown in self.words:
					candidates.setdefault(matchKey(shown), set()).add(fixed if fixed is not None else shown)
				conflicts = self._ambiguousShown = {k for k, v in candidates.items() if len(v) > 1}
			if key in conflicts:
				return None
		cache = self.__dict__.setdefault("_lookupCache", {})
		hit = cache.get(text)
		if hit is not None:
			# (the index words it read are kept too: a copy, and the table and heading of a word or
			# character read, collect them - looking the line up again for every key took the time
			# of a key press, again and again)
			self._hint = hit[1]
			if self.touched is not None:
				self.touched.extend(hit[2])
			return hit[0]
		outer = self.touched
		self.touched = []
		try:
			res = self._lookupText(text, key)
		finally:
			mine = self.touched
			self.touched = outer
		if outer is not None:
			outer.extend(mine)
		if self._notReady:
			return res
		if len(cache) > 3000:
			cache.clear()
		cache[text] = (res, self._hint, mine)
		return res

	def _lookupText(self, text, key):
		self._notReady = False
		if self.B.find(key) < 0:
			dd = self._dropRepeats(text)
			if dd != text:
				text = dd
				key = matchKey(text)
		if self.B.find(key) < 0:
			ps = self._placeLoneSigns(text)
			if ps != text:
				text = ps
				key = matchKey(text)
		clean = cleanGluedTokens(text)
		if clean != text:
			res = self._tokens(clean)
		else:
			res = None
			if isDeva(text):
				clean_shuf = devanagariRepair.cleanShuffled(text)
				if clean_shuf != text:
					ckey = matchKey(clean_shuf)
					if ckey:
						res = self._lookup(clean_shuf, ckey)
			if res is None:
				res = self._lookup(text, key)
				if res is None and isDeva(text):
					clean_shuf = devanagariRepair.cleanShuffled(text)
					if clean_shuf != text:
						ckey = matchKey(clean_shuf)
						if ckey:
							res = self._lookup(clean_shuf, ckey)

		if self.zeroKeys and (res is None or not all(ok for _pc, ok in res)):
			# a form's fill-in line drawn through a label in a run drawn backwards: the viewer puts
			# the dots between the label's letters ("ख ...... ातावालाको नाम"). The label without
			# the dots, when found whole, is read whole, then the dots
			parts = text.split()
			fill = [t for t in parts if _FILLER.match(t)]
			rest = " ".join(t for t in parts if not _FILLER.match(t))
			if fill and matchKey(rest):
				r2 = self._lookup(rest, matchKey(rest))
				known = lambda r: sum(len(pc) for pc, ok in r if ok) if r else 0  # noqa: E731
				if r2 and known(r2) > known(res):
					res = r2 + [(f, False) for f in fill]
		return res

	def locate(self, text, before=None, after=None, part=None, where=None):
		"""The index words of one line the viewer shows, at that line's own place in the document:
		the line found exactly (as shown, or as the real text); where it occurs more than once,
		the place whose neighbouring text is the viewer's line before / after it (callables, only
		asked for then), else the place nearest after the last line read. None if not found."""
		key = matchKey(text)
		if not key:
			return None
		# (the place of a line once found is kept: moving along it by character or word asks again)
		cache = self.__dict__.setdefault("_locCache", {})
		ck = (text, where) if where is not None else None
		hit = cache.get(ck) if ck is not None else None
		if hit is not None:
			return self._locIds(hit[0], hit[1], key, text, part)
		space = None
		occ = []
		for sp, sts in ((self.B, self.starts), (getattr(self, "F", ""), getattr(self, "fStarts", None))):
			if not sp or not sts:
				continue
			# a line of the viewer begins and ends with whole words: a match inside a word (the ०
			# of २०८३) is not the line
			whole = []
			p = sp.find(key)
			tries = 0
			while p >= 0 and tries < 20000:
				tries += 1
				i = bisect.bisect_right(sts, p) - 1
				e = p + len(key)
				j = bisect.bisect_left(sts, e)
				if i >= 0 and sts[i] == p and (e >= len(sp) or (j < len(sts) and sts[j] == e)):
					whole.append(p)
				p = sp.find(key, p + 1)
			if whole:
				occ = whole
				space = sp
				break
		if not occ:
			return None
		inB = space is self.B
		starts = self.starts if inB else self.fStarts
		bpos = lambda p: p if inB else self.starts[bisect.bisect_right(self.fStarts, p) - 1]
		if len(occ) > 300:
			# (a very common line - a lone digit: the places nearest the last line read)
			h = self._hint if inB else (self.fStarts[bisect.bisect_right(self.starts, self._hint) - 1] if self.starts else 0)
			occ = sorted(sorted(occ, key=lambda p: abs(p - h))[:300])
		if len(occ) > 1:
			bk = matchKey(before() if callable(before) else (before or ""))[-24:]
			ak = matchKey(after() if callable(after) else (after or ""))[:24]

			F = getattr(self, "F", "")

			def near(text, piece, tail):
				# 2: the whole neighbouring line is there; 1: its end (start) is
				if piece in text:
					return 2
				return 1 if len(piece) >= 6 and (piece[-6:] if tail else piece[:6]) in text else 0

			def score(p):
				# the viewer's neighbouring lines, as shown (B) or as the real text (F)
				s = 0
				i0 = bisect.bisect_right(starts, p) - 1
				i1 = bisect.bisect_right(starts, p + len(key) - 1)
				if bk:
					b0 = self.starts[i0]
					f0 = self.fStarts[i0] if F else 0
					s += max(near(self.B[max(0, b0 - len(bk) - 6):b0], bk, True),
						near(F[max(0, f0 - len(bk) - 6):f0], bk, True) if F else 0)
				if ak:
					b1 = self.starts[i1] if i1 < len(self.starts) else len(self.B)
					f1 = (self.fStarts[i1] if i1 < len(self.fStarts) else len(F)) if F else 0
					s += max(near(self.B[b1:b1 + len(ak) + 6], ak, False),
						near(F[f1:f1 + len(ak) + 6], ak, False) if F else 0)
				return s

			scores = [score(p) for p in occ]
			best = max(scores)
			occ = [p for p, sc in zip(occ, scores) if sc == best]
			if len(occ) > 1:
				h = self._hint
				after_h = [p for p in occ if bpos(p) >= h]
				occ = [after_h[0]] if after_h else [occ[-1]]
		p = occ[0]
		if ck is not None:
			if len(cache) > 4000:
				cache.clear()
			cache[ck] = (p, inB)
		return self._locIds(p, inB, key, text, part)

	def _locIds(self, p, inB, key, text, part):
		starts = self.starts if inB else self.fStarts
		end = p + len(key)
		if part is not None:
			# only the words of a piece of the line (a word, a character): its place in the line's
			# letters (a space between words belongs to the word after it)
			off, length = part
			k0 = len(matchKey(text[:off]))
			k1 = k0 + max(1, len(matchKey(text[off:off + length])))
			k0 = min(k0, len(key) - 1)
			p, end = p + k0, p + min(max(k1, k0 + 1), len(key))
		i = bisect.bisect_right(starts, p) - 1
		ids = []
		n = len(self.words)
		while 0 <= i < n and starts[i] < end:
			ids.append(i)
			i += 1
		if ids and part is None:
			self._hint = self.starts[ids[0]]
		return ids or None

	def _placeLoneSigns(self, text):
		"""A Preeti sign key the viewer gives as a word of its own after the word it is drawn in
		("u/sf] ] xf]": InDesign keeps the े of गरेको after the word and draws it over र): put it back
		where the document's own letters have it. The text as it was if no place makes it found."""
		toks = re.split(r"(\s+)", text)
		words = [i for i, t in enumerate(toks) if t and not t.isspace()]
		if len(words) < 2 or not any(t and all(c in _PREETI_SIGN_KEYS for c in t) and len(t) <= 3 for t in toks):
			return text
		keys = [matchKey(t) for t in toks]
		B = self.B
		for n, i in enumerate(words[1:], 1):
			sign = toks[i]
			if not all(c in _PREETI_SIGN_KEYS for c in sign) or len(sign) > 3:
				continue
			w = words[n - 1]
			prev = toks[w]
			# (the key of the text with the sign put back: the keys of its pieces together, each
			# piece's key made once)
			head = "".join(keys[:w])
			tail = "".join(keys[w + 1:i]) + "".join(keys[i + 1:])
			sk = matchKey(sign)
			for k in range(len(prev), 0, -1):
				if B.find(head + matchKey(prev[:k]) + sk + matchKey(prev[k:]) + tail) >= 0:
					cand = toks[:w] + [prev[:k] + sign + prev[k:]] + toks[w + 1:i] + toks[i + 1:]
					return "".join(cand)
		return text

	def _dropRepeats(self, text):
		"""Viewers repeat text that a PDF draws twice for a bold look (PDFium does): 'नाम नाम'.
		Drop a word run that follows itself when the document itself does not have it twice."""
		toks = text.split()
		n = len(toks)
		if n < 2 or n > 80:
			return text
		B = self.B
		# (the key of each word once: the key of words together is their keys together)
		keys = [matchKey(t) for t in toks]
		changed = False
		i = 0
		while i < len(toks):
			done = False
			for L in range(min(len(toks) - i - 1, 20), 0, -1):
				one = "".join(keys[i:i + L])
				if len(one) < 3 or (L == 1 and len(one) < 4):
					continue
				# the copy that follows: the same letters, possibly split into words differently,
				# glued to the next text ("परिच्छेद – परिच्छेद –१": the १ is drawn once), or cut
				# off by the end of the line (the viewer put its last word on the next line)
				acc = ""
				j = i + L
				cut = None  # (token index, characters of it that belong to the copy)
				while j < len(toks) and len(acc) < len(one):
					k = keys[j]
					if one.startswith(acc + k):
						acc += k
						j += 1
						continue
					rest = one[len(acc):]
					if acc and k.startswith(rest) and keyOf(toks[j]) == toks[j]:
						cut = (j, len(rest))
						acc += rest
					break
				if acc == one:
					pass
				elif cut is None and j == len(toks) and len(acc) >= 6 and len(acc) * 2 >= len(one) and j - (i + L) >= 2:
					pass
				else:
					continue
				if B.find(one + acc) >= 0 or B.find(one) < 0:
					continue  # the document itself has it twice, or this is not the document's text
				if cut is not None:
					toks[cut[0]] = toks[cut[0]][cut[1]:]
					keys[cut[0]] = matchKey(toks[cut[0]])
					del toks[i + L:cut[0]]
					del keys[i + L:cut[0]]
				else:
					del toks[i + L:j]
					del keys[i + L:j]
				changed = done = True
				break
			if not done:
				i += 1
		return " ".join(toks) if changed else text

	def _lookup(self, text, key):
		# 1. exactly what the viewer shows; 2. the viewer already shows the real text;
		# 3. the same letters a little reordered; 4. word by word
		p = self._bfind(key)
		if p >= 0:
			self._hint = p
			res = self._span(p, p + len(key))
			if res and key.isdigit() and any(devanagariRepair.hasDevanagariLetters(pc) for pc, _ in res):
				res = None
			if res is not None:
				return res
		deva = isDeva(key)
		if deva:
			pf = self._findF(key, tolerant=False)
			if pf >= 0:
				return self._spanF(pf, pf + len(key), extend=False)
		p = self._find(key)
		if p >= 0:
			res = self._span(p, p + len(key))
			if res and key.isdigit() and any(devanagariRepair.hasDevanagariLetters(pc) for pc, _ in res):
				res = None
			if res is not None:
				return res
		if deva:
			pf = self._findF(key)
			if pf >= 0:
				return self._spanF(pf, pf + len(key))
		return self._tokens(text)

	def _span(self, a, b):
		out = []
		i = bisect.bisect_right(self.starts, a) - 1
		n = len(self.words)
		while i < n and self.starts[i] < b:
			s = self.starts[i]
			fixed, amap, enc, key = self.words[i]
			lo = max(a, s) - s
			hi = min(b, s + len(key)) - s
			if hi > lo:
				if lo == 0 and hi == len(key):
					out.append((fixed, True) if fixed is not None else (key, False))
				else:
					out.append(self._part(i, lo, hi))
				if self.touched is not None:
					self.touched.append(i)
			i += 1
		return out

	def _part(self, i, lo, hi):
		fixed, amap, enc, key = self.words[i]
		if fixed is None:
			return (key[lo:hi], False)
		aks = aksharas(fixed)
		if amap is None:
			amap = self._legacyMap(i)
		if not amap or not aks:
			return (fixed, True)
		if not amap[lo:hi]:
			return ("", True)
		if not enc and len(aks) > 3 and len(set(amap)) <= 2 and len(amap) > 3:
			# no real map from the viewer's characters to this word's letters (a word with a
			# sign from another font: सर्वाधिकार©): a part of it is not known here
			return (key[lo:hi], False)
		# each akshar belongs to the piece holding its first character, so pieces read one after
		# the other (sayAll, NVDA's text chunks) never say an akshar twice
		first = {}
		for j, k in enumerate(amap):
			if k not in first:
				first[k] = j
		own = []
		for k in range(len(aks)):
			j = first.get(k)
			if j is None:
				j = first.get(k - 1, 0) if k else 0
				first[k] = j
			if lo <= j < hi:
				own.append(k)
		if hi - lo == 1 and (enc or len(fixed) == len(key)):
			if enc:
				# one key of a legacy-font word (arrow keys in a Preeti PDF): what this key adds to the
				# word, never nothing and never the key itself (s/0f: र, ण्, ा; xfnsf]: ा then को)
				src = self.legacySource.get(i, key)
				def cv(t):
					return legacyFonts.convert(t, enc, trusted=i in self.trustedLegacy, table=self.legacyTables.get(i)) or ""
				if key[lo] in "\u2018\u2019\u201c\u201d\"'" and key[lo] in fixed:
					return (key[lo], True)  # a quotation mark the word keeps (‘नेपाल)
				tail = key[lo:]
				if not any(ch.isalnum() for ch in tail) and fixed.endswith(tail) and not fixed.isascii():
					return (key[lo], True)  # a mark at the end the word keeps as it is (पर्छ. with its .)
				if len(key) == 1:
					return (fixed, True)  # a word of one key: what the word reads (M alone is the colon)
				if cv(src[lo]) == "ि":
					# the short i key, drawn before its letter: ि (a prefix ending in it converts
					# with the sign out of place: a}+l is बैिं)
					return ("ि", True)
				pre = cv(src[:lo]) if lo else ""
				j = lo - 1
				while j >= 0 and cv(src[j]).endswith("्"):
					j -= 1  # (half letters of the cluster the short i is drawn before)
				if j >= 0 and cv(src[j]) == "ि":
					# after the short i key: a half letter says itself (स्), the letter that
					# completes the cluster says the cluster with the i (स्थि, कि)
					own = cv(src[lo])
					if own.endswith("्") and not own.isascii():
						return (own, True)
					pre = cv(src[:j]) if j else ""
				whole = cv(src[:lo + 1])
				if whole.startswith(pre) and whole[len(pre):] and not whole[len(pre):].isascii():
					return (whole[len(pre):], True)
				if whole and not whole.isascii() and not whole.startswith(pre):
					if "\u0930\u094d" in whole and whole.replace("\u0930\u094d", "", 1) == pre:
						return ("\u0930\u094d", True)  # the reph key: र् (dflh{: र्)
					n = 0
					while n < min(len(pre), len(whole)) and pre[n] == whole[n]:
						n += 1
					rest = whole[n:]
					for ch in pre[n:]:
						# (a nasal sign the key before already said: 5f+}, ौ not ौं)
						if ch in "\u0901\u0902\u0903" and ch in rest[1:]:
							rest = rest[:1] + rest[1:].replace(ch, "", 1)
					if rest and rest[0] in DEP_SIGNS and not rest.isascii():
						# the key turns the sign before it into another (f then ]: ो; rf}: ौ), as
						# arrowing over the same word in Unicode says the sign
						return (rest, True)
					# the key completes the akshar before it (km: फ; 0f: ण)
					return (aksharas(whole)[-1], True)
				conv = cv(src[lo])
				if conv and conv.isascii() and key[lo].isascii() and lo < len(fixed) and not fixed.isascii():
					return (aks[min(amap[lo], len(aks) - 1)], True)
				return (conv or key[lo], True)
			if lo < len(fixed):
				return (fixed[lo], True)
			return (key[lo], True)
		if enc and hi - lo > 1 and amap and len(amap) == len(key):
			# a selection that begins or ends inside an akshar (s/0f of ;+:s/0f, ];|f] of t];|f]):
			# the letters and signs these keys draw, as the page shows them (करण, ेस्रो), not
			# whole akshars that would drop or add a letter
			cutLo = lo > 0 and amap[lo - 1] == amap[lo]
			cutHi = hi < len(amap) and amap[hi - 1] == amap[hi]
			src = self.legacySource.get(i, key)
			if (cutLo or cutHi) and len(src) == len(key):
				got = legacyFonts.convert(src[lo:hi], enc, trusted=i in self.trustedLegacy, table=self.legacyTables.get(i)) or ""
				if got.strip() and not any(ch.isascii() and ch.isalpha() for ch in got):
					return (got, True)
		if hi - lo == 1 and not enc and len(amap) == len(key) and 0 <= amap[lo] < len(aks) and (not own or own == [amap[lo]]):
			# one of several characters the viewer gives for one akshar (गनन for गर्न, पररपूलिन for
			# परिपूर्ति): each says its own part of it, in order (र्, न), not the whole akshar again
			k = amap[lo]
			a = lo
			while a > 0 and amap[a - 1] == k:
				a -= 1
			b = lo + 1
			while b < len(amap) and amap[b] == k:
				b += 1
			if b - a > 1:
				pieces = _akPieces(aks[k])
				r, n = lo - a, b - a
				if len(pieces) >= n:
					return (pieces[r] if r < n - 1 else "".join(pieces[n - 1:]), True)
				return (pieces[min(r, len(pieces) - 1)], True)
		if not own:
			# nothing starts here: say its akshar
			sel = amap[lo:hi]
			return ("".join(aks[min(sel):max(sel) + 1]), True)
		return ("".join(aks[min(own):max(own) + 1]), True)

	def _legacyMap(self, i):
		fixed, amap, enc, key = self.words[i]
		if not enc:
			return None
		total = len(aksharas(fixed))
		m = []
		for k in range(len(key)):
			part = legacyFonts.convert(self.legacySource.get(i, key)[:k + 1], enc, trusted=i in self.trustedLegacy, table=self.legacyTables.get(i)) or ""
			m.append(min(max(len(aksharas(part)) - 1, 0), max(total - 1, 0)))
		m = tuple(m)
		self.words[i] = (fixed, m, enc, key)
		return m

	def knows(self, token):
		"""True if `token` is a word of this document as the viewer shows it (converted or not)."""
		ks = getattr(self, "_keySet", None)
		if ks is None:
			ks = self._keySet = {w[3].translate(_NORM) for w in self.words}
		return matchKey(token) in ks

	def _ambiguousSourceKeys(self):
		conflicts = self.__dict__.get("_ambiguousShown")
		if conflicts is None:
			candidates = {}
			for fixed, amap, enc, shown in self.words:
				candidates.setdefault(matchKey(shown), set()).add(fixed if fixed is not None else shown)
			conflicts = self._ambiguousShown = {k for k, v in candidates.items() if len(v) > 1}
		return conflicts

	def spanAt(self, lineText, offset, length, fallback=True):
		"""Real text for `length` characters at `offset` of the viewer's line (character / word
		navigation): list of (piece, certain) or None."""
		key = matchKey(lineText)
		if not key or key in self._ambiguousSourceKeys() or key.isdigit():
			# (a line of digits alone - a page number - is not looked for anywhere in the
			# document: line reading keeps it as it is)
			return None
		p, h = self._findLine(key) if fallback else (self._findPlaced(key), 0)
		if p < 0:
			return self._inToken(lineText, offset, length, self.spanAt) if fallback else None
		a = len(keyOf(lineText[:offset])) - h
		b = a + len(keyOf(lineText[offset:offset + length]))
		if a < 0 or b <= a:
			return None
		q, r = self._placeIn(key[h:], p, a, b)
		return self._span(q, r)

	def _inToken(self, lineText, offset, length, how):
		"""A line not found in the document (the viewer joined or split it differently): the piece
		read in the word (between spaces) that holds it, when that word is found."""
		if lineText.strip() == lineText[offset:offset + length].strip() or not lineText[offset:offset + length].strip():
			return None
		s = offset
		while s > 0 and not lineText[s - 1].isspace():
			s -= 1
		e = offset + max(1, length)
		if any(ch.isspace() for ch in lineText[offset:e].strip()):
			return None
		while e < len(lineText) and not lineText[e].isspace():
			e += 1
		token = lineText[s:e]
		k = matchKey(token)
		if token == lineText:
			return None
		alone = len(k) >= 2
		if alone and (len(k) > 4 or not self.zeroKeys):
			got = how(token, offset - s, length, fallback=False)
			if got is not None:
				return got
			alone = False
		# a word the viewer cut in pieces (a run drawn backwards: "ko| fu]" for प्रयोग; PDFium's
		# मलु कु ी): with the piece after it, before it, or both - as line reading joins them
		toks = [(m.start(), m.end()) for m in re.finditer(r"\S+", lineText)]
		n = next((j for j, (a, b) in enumerate(toks) if a == s), None)
		if n is None:
			return None
		for lo, hi in ((n, n + 1), (n - 1, n), (n - 1, n + 1), (n, n + 2), (n - 2, n)):
			if lo < 0 or hi >= len(toks) or hi - lo > 2:
				continue
			a, b = toks[lo][0], toks[hi][1]
			got = how(lineText[a:b], offset - a, length, fallback=False)
			if got is not None:
				return got
		if alone:
			return how(token, offset - s, length, fallback=False)
		return None

	def charAt(self, lineText, offset, length=1, fallback=True):
		"""The syllable of the real text at character `offset` of the viewer's line (or None);
		`length` is the size of the unit the viewer steps over (a cluster such as म्िाः)."""
		key = matchKey(lineText)
		pre = keyOf(lineText[:offset])
		here = keyOf(lineText[offset:offset + max(length, 1)])
		if not key or not here or key in self._ambiguousSourceKeys() or key.isdigit():
			return None
		p, h = self._findLine(key) if fallback else (self._findPlaced(key), 0)
		if p < 0:
			return self._inToken(lineText, offset, max(length, 1), self.charAt) if fallback else None
		if len(pre) < h:
			return None  # the viewer's own text in front of the line
		q, r = self._placeIn(key[h:], p, len(pre) - h, len(pre) - h + len(here))
		res = self._span(q, r)
		if res and all(r[1] for r in res):
			got = "".join(r[0] for r in res)
			if len(here) == 1 and len(aksharas(got)) > 2:
				# a whole word for one character: this word's letters are not known one by one
				# (the viewer's text of it is damaged), so the character says itself
				return None
			return got
		return None

	def _placeIn(self, key, p, a, b):
		"""Where characters a..b of the viewer's line `key` (found at p) are in B: the same places,
		counted along the line. A line whose characters the viewer gives in another order than the
		document (a run drawn backwards: मरो/े for मेरो/; a fill-in line drawn through its label) is
		read in the document's order: the k-th character of the line says the k-th character of the
		document's line, so moving along it by character, word or selection says exactly what line
		reading says, in the same order."""
		return p + a, p + b

	@staticmethod
	def _alignShuffled(key, seg):
		"""For each character of `key`, its place in `seg` (the same characters in another order):
		the longest runs in the same order are matched first, then every other character goes to
		the same character, unused, nearest the place its neighbours have."""
		import difflib
		n = len(key)
		res = [None] * n
		used = set()
		# letters first (a fill-in line's dots, wherever the viewer put them, are only dots)
		ki = [i for i, ch in enumerate(key) if ch not in _FILL_CHARS]
		si = [j for j, ch in enumerate(seg) if ch not in _FILL_CHARS]
		ks = "".join(key[i] for i in ki)
		ss = "".join(seg[j] for j in si)
		for blk in difflib.SequenceMatcher(None, ks, ss, autojunk=False).get_matching_blocks():
			for k in range(blk.size):
				res[ki[blk.a + k]] = si[blk.b + k]
				used.add(si[blk.b + k])
		free = {}
		for j, ch in enumerate(seg):
			if j not in used:
				free.setdefault(ch, []).append(j)
		for i in range(n):
			if res[i] is not None:
				continue
			if key[i] in _FILL_CHARS:
				continue
			# where it would be: just after the place of the character before it
			prev = next((res[k] for k in range(i - 1, -1, -1) if res[k] is not None), -1)
			cands = free.get(key[i])
			if not cands:
				return None
			j = min(cands, key=lambda x: abs(x - (prev + 1)))
			cands.remove(j)
			res[i] = j
		for i in range(n):
			if res[i] is None:
				# the dots: the nearest free dot of the same kind
				prev = next((res[k] for k in range(i - 1, -1, -1) if res[k] is not None), -1)
				cands = free.get(key[i])
				if not cands:
					return None
				j = min(cands, key=lambda x: abs(x - (prev + 1)))
				cands.remove(j)
				res[i] = j
		return res

	def prepare(self, pause=None):
		"""Builds, ahead of time, the tables a lookup builds the first time it needs them (on a
		430-page book the word tables took 2.5 seconds: done at the first key, NVDA froze). Run
		in the background once the index is ready; `pause` is called now and then so NVDA keeps
		the processor while the user is reading."""
		self.preparing = True
		try:
			self._ambiguousSourceKeys()
			if pause:
				pause()
			if getattr(self, "_keySet", None) is None:
				self._keySet = {w[3].translate(_NORM) for w in self.words}
			if pause:
				pause()
			if self._byKey is None:
				self._buildTokenMaps(pause)
			self._buildSignSkel(pause)
		finally:
			self.preparing = False

	def _tokens(self, text):
		"""The viewer's text is not found as a whole: match it word by word."""
		if self._byKey is None:
			if self.preparing:
				# the tables are being built in the background: not on NVDA's thread (and this
				# answer is not kept: the next time the tables are there)
				self._notReady = True
				return None
			self._buildTokenMaps()
		return self._matchTokens(text)

	def _buildTokenMaps(self, pause=None):
		exact = {}
		moved = {}
		stems = {}
		for n, (fixed, amap, enc, key) in enumerate(self.words):
			if pause and n % 2000 == 0:
				pause()
			if fixed is None:
				continue
			for k in {key.translate(_NORM), matchKey(fixed)}:
				if k:
					exact.setdefault(k, set()).add(fixed)
					moved.setdefault(movementKey(k), set()).add(fixed)
					k_clean = k.strip(".,:;!?()\"'")
					if k_clean and k_clean != k:
						f_clean = fixed.strip(".,:;!?()\"'")
						exact.setdefault(k_clean, set()).add(f_clean)
						moved.setdefault(movementKey(k_clean), set()).add(f_clean)
					k_nohal = k.rstrip('\u094d')
					if k_nohal and k_nohal != k:
						exact.setdefault(k_nohal, set()).add(fixed)
					k_dedup = re.sub(r'([क-ह])\1+', r'\1', k)
					if k_dedup and k_dedup != k:
						exact.setdefault(k_dedup, set()).add(fixed)
			if len(fixed) >= 3:
				stems.setdefault(fixed[:4], set()).add(fixed)
				stems.setdefault(fixed[:3], set()).add(fixed)
			if key and len(key) >= 3:
				stems.setdefault(key[:4], set()).add(fixed)
				stems.setdefault(key[:3], set()).add(fixed)
		ambiguous = {k for k, v in exact.items() if len(v) > 1}
		byZero = None
		if self.zeroKeys:
			# (a document with runs drawn backwards: a word as the viewer shows it, its signs
			# without width moved, still finds its real text)
			zm = {}
			for k in exact:
				zm.setdefault(self._zeroKey(k), set()).update(exact[k])
			byZero = {k: next(iter(v)) for k, v in zm.items() if len(v) == 1}
			self._byZero = byZero
		byBag = {k: next(iter(v)) for k, v in moved.items() if len(v) == 1}
		byStem = {k: next(iter(v)) for k, v in stems.items() if len(v) == 1}
		byKey = {k: next(iter(v)) for k, v in exact.items() if len(v) == 1}
		# (_byKey last: a lookup takes the tables as ready once it is set)
		self._ambiguousKeys = ambiguous
		self._byBag = byBag
		self._byStem = byStem
		self._byKey = byKey

	def _zeroKey(self, k):
		"""k with its signs drawn without width taken out and kept apart (their order and place
		do not count)."""
		zk = self.zeroKeys
		return ("".join(ch for ch in k if ch not in zk), "".join(sorted(ch for ch in k if ch in zk)))

	def _byZeroGet(self, k):
		bz = getattr(self, "_byZero", None)
		return bz.get(self._zeroKey(k)) if bz else None

	def _matchTokens(self, text):
		text = cleanGluedTokens(text)
		rawToks = [t for t in re.split(r"\s+", text) if t]
		toks = []
		for t in rawToks:
			k = matchKey(t)
			if not k or k in self._byKey or self._byBag.get(movementKey(k)) is not None or self._byZeroGet(k) is not None:
				toks.append(t)
				continue
			if len(t) > 40 or _FILLER.match(t):
				# (a fill-in line of dots, or a run too long to be words glued together)
				toks.append(t)
				continue
			split = False
			for j in range(len(t) - 1, 3, -1):
				if matchKey(t[:j]) in self._byKey:
					toks.append(t[:j])
					toks.append(t[j:])
					split = True
					break
			if not split:
				for j in range(1, len(t) - 3):
					if matchKey(t[j:]) in self._byKey:
						toks.append(t[:j])
						toks.append(t[j:])
						split = True
						break
			if not split:
				toks.append(t)
		try:
			from . import devanagariRepair
			# (not the Preeti-leftover clean-up: नेपालका] was read नेपालको, see 2.0.9)
			cl_text = devanagariRepair.cleanShuffled(text)
			if cl_text != text:
				text = cl_text
		except Exception:
			pass
		out = []
		found = 0
		i = 0
		tkeys = [matchKey(t) for t in toks]  # (each piece's key once: pieces together, keys together)
		while i < len(toks):
			done = False
			# at most three pieces together (four joined ० ० ० into ०००, झापा गौरादह into one word)
			for span in (3, 2, 1):
				if i + span > len(toks):
					continue
				span_toks = toks[i:i + span]
				has_digits = any(any(c.isdigit() or "\u0966" <= c <= "\u096f" for c in t) for t in span_toks)
				if span > 1 and has_digits:
					continue
				k = "".join(tkeys[i:i + span])
				if not k:
					continue
				f = None if k in self._ambiguousKeys else (self._byKey.get(k) or self._byBag.get(movementKey(k)) or self._byZeroGet(k))
				if f is None and k not in self._ambiguousKeys and ("\xbf" in k or "'" in k):
					k_alt = k.replace("\xbf", "'") if "\xbf" in k else k.replace("'", "\xbf")
					f = self._byKey.get(k_alt) or self._byBag.get(movementKey(k_alt))
				if f is None and k not in self._ambiguousKeys:
					try:
						from . import devanagariRepair
						k_cl = matchKey(devanagariRepair.cleanShuffled("".join(span_toks)))
						f = self._byKey.get(k_cl) or self._byBag.get(movementKey(k_cl))
					except Exception:
						pass
				if STEM_GUESS and f is None and k not in self._ambiguousKeys and len(k) >= 3:
					cand_fixed = self._byStem.get(k[:4]) or self._byStem.get(k[:3])
					if cand_fixed is not None:
						if span == 1 and abs(len(k) - len(cand_fixed)) <= 2:
							f = cand_fixed
						elif span > 1 and not has_digits:
							k_cons = re.findall(r"[\u0915-\u0939]", k)
							c_cons = re.findall(r"[\u0915-\u0939]", cand_fixed)
							if len(k_cons) >= 3 and c_cons[:len(k_cons)] == k_cons:
								f = cand_fixed
				if f is not None:
					out.append((f, True))
					found += 1
					i += span
					done = True
					break
			if not done and self.zeroKeys:
				# (a document with runs drawn backwards: the viewer also joins words and cuts others,
				# "k l/rokq" for "kl/ro kq"; pieces that together are whole words of the
				# document, in place, are read as those words)
				for span in (3, 2):
					if i + span > len(toks) or any(_FILLER.match(t) for t in toks[i:i + span]):
						continue
					k = "".join(tkeys[i:i + span])
					p = self.B.find(k) if len(k) >= 4 else -1
					if p < 0:
						continue
					j = bisect.bisect_left(self.starts, p)
					e = bisect.bisect_left(self.starts, p + len(k))
					if j < len(self.starts) and self.starts[j] == p and (e >= len(self.starts) or self.starts[e] == p + len(k)):
						got = self._span(p, p + len(k))
						if got and all(ok for _pc, ok in got):
							out.extend(got)
							found += 1
							i += span
							done = True
							break
			if not done and self.zeroKeys:
				# (pieces that together are one word of the document in another order: "ugk{' g{]5"
				# for ug'{kg]{5, "al+}su+" for a}+ls+u)
				for span in (3, 2, 1):
					if i + span > len(toks) or any(_FILLER.match(t) for t in toks[i:i + span]):
						continue
					k = "".join(tkeys[i:i + span])
					if len(k) < (3 if span > 1 else 4) or not any(c.isalpha() for c in k):
						continue
					p = self._sortedWord(k)
					if p < 0:
						continue
					got = self._span(p, p + len(k))
					if got and all(ok for _pc, ok in got):
						out.extend(got)
						found += 1
						self._hint = p
						i += span
						done = True
						break
			if not done:
				out.append((toks[i], False))
				i += 1
		return out if found else None

	# -- saving ------------------------------------------------------------------

	def dump(self):
		return {"v": INDEX_VERSION, "B": self.B, "starts": self.starts, "words": self.words,
			"lineStart": self.lineStart, "fixed": self.fixedWords, "stats": self.stats, "layout": self.layout, "trustedLegacy": sorted(self.trustedLegacy), "legacySource": self.legacySource, "legacyTables": self.legacyTables,
			"reversedRuns": self.reversedRuns, "zeroKeys": self.zeroKeys}

	@classmethod
	def restore(cls, d):
		if d.get("v") != INDEX_VERSION:
			return None
		idx = cls()
		idx.B = d["B"]
		idx.starts = d["starts"]
		idx.words = [tuple(w) for w in d["words"]]
		idx.lineStart = d["lineStart"]
		idx.fixedWords = d["fixed"]
		idx.stats = d.get("stats", {})
		idx.layout = d.get("layout")
		idx.trustedLegacy = set(d.get("trustedLegacy", ()))
		idx.reversedRuns = d.get("reversedRuns", 0)
		idx.zeroKeys = d.get("zeroKeys", "")
		idx.legacySource = d.get("legacySource", {})
		idx.legacyTables = d.get("legacyTables", {})
		idx._buildF()
		return idx


_wordCheck = None  # dictionary check (set while building)


def _wordTexts(w):
	"""(shown text, real text or None, akshar map or None, legacy encoding or None) of one word."""
	shown = []
	segs = []  # (font, [(code, shownText)])
	spans = set()
	# glyphs inside the PDF's own /ActualText: the document says what they are, so a reading
	# worked out from the dictionary never replaces them (2.0.9-2.2.0 read a situation report's
	# "जिल्ला प्रशासन कार्यालय" as "हल्ला न का")
	inSpan = []
	for g in w.glyphs:
		font, code, span = g[0], g[1], g[6]
		inSpan.append(span is not None)
		if span is not None:
			# marked content with /ActualText: the viewer shows that text instead of the glyphs'
			t = span[1] if span[0] not in spans else ""
			spans.add(span[0])
		else:
			t = font.text(code)
		shown.append(t)
		if segs and segs[-1][0] is font:
			segs[-1][1].append((code, t))
		else:
			segs.append((font, [(code, t)]))
	shownText = "".join(shown)
	if not keyOf(shownText):
		return shownText, None, None, None
	if segs and all(_isSymbolFont(f) for f, _items in segs):
		return shownText, keyOf(shownText), None, None
	if shownText.strip() == "o" and segs and all("courier" in s0[0].baseFont.lower() for s0 in segs):
		return shownText, "\u25cb", None, None  # Word's "o" list bullet (Courier New) is a hollow circle
	# a word in a legacy font (possibly with punctuation in a standard font like Times or Arial)
	legacy_encs = {s[0].legacy for s in segs if s[0].legacy}
	keysOf = lambda s0, c, t: getattr(s0, "legacyKeys", {}).get(c, t).translate(legacyFonts.HIMALAYA_CONTROLS) if s0.legacy == "himalaya" else getattr(s0, "legacyKeys", {}).get(c, t)
	if len(legacy_encs) > 1 and legacy_encs <= set(legacyFonts.PREETI_TYPED):
		# a word typed partly in Preeti and partly in a font typed like it (Sumod-Acharya): its
		# keys are rewritten as the Preeti keys and it is converted as one word, so a ि or reph
		# typed in one font lands on the letters of the other (k|f;l + ª\s is प्रासङ्कि)
		keysOf = lambda s0, c, t: legacyFonts.asPreetiKeys(getattr(s0, "legacyKeys", {}).get(c, t).translate(legacyFonts.HIMALAYA_CONTROLS) if s0.legacy == "himalaya" else getattr(s0, "legacyKeys", {}).get(c, t), s0.legacy) if s0.legacy else t
		legacy_encs = {"preeti"}
	if len(legacy_encs) == 1 and len({tuple(sorted(getattr(f, "legacyTable", legacyFonts.keyTable(f.legacy)).items())) for f, _items in segs if f.legacy}) == 1:
		non_legacy_text = "".join(t for s in segs if not s[0].legacy for c, t in s[1])
		if not non_legacy_text or all(c in "()[]{}<>'\"“”‘’.,;:!?-_/\\•* " for c in non_legacy_text):
			enc = next(iter(legacy_encs))
			bf = next((getattr(s0[0], "bf", None) for s0 in segs if s0[0].legacy), None)
			table = next((getattr(s0[0], "legacyTable", None) for s0 in segs if s0[0].legacy), None)
			raw = keyOf("".join(keysOf(s0[0], c, t) for s0 in segs for c, t in s0[1]))
			if non_legacy_text and keyOf(non_legacy_text) and enc != "krutidev":
				# punctuation drawn in a standard font (the hyphen of प्रबन्ध-पत्र in Times) is
				# exactly what it shows; only the runs in the legacy font are keys
				parts = []
				run = []
				for s0 in segs:
					if s0[0].legacy:
						run.append("".join(keysOf(s0[0], c, t) for c, t in s0[1]))
						continue
					if run:
						rk = keyOf("".join(run))
						parts.append((legacyFonts.convert(rk, enc, bf=bf, table=table, trusted=all(getattr(x[0], "legacyTrusted", False) for x in segs if x[0].legacy)) or rk) if rk else "")
						run = []
					parts.append(keyOf("".join(t for c, t in s0[1])))
				if run:
					rk = keyOf("".join(run))
					parts.append((legacyFonts.convert(rk, enc, bf=bf, table=table, trusted=all(getattr(x[0], "legacyTrusted", False) for x in segs if x[0].legacy)) or rk) if rk else "")
				fixed = "".join(parts)
			else:
				fixed = legacyFonts.convert(raw, enc, bf=bf, table=table, trusted=all(getattr(x[0], "legacyTrusted", False) for x in segs if x[0].legacy)) or raw

			return shownText, fixed, None, enc
	letters = any("\u0905" <= ch <= "\u0939" for ch in shownText)
	toks = []      # (text, glyph number)
	plainToks = []  # the same without readings worked out from the document
	charGlyph = []  # for each shown (key) character: its glyph number
	certain = True
	guessed = False
	checker = None
	gi = 0
	gpos = 0  # glyph position in inSpan
	for font, items in segs:
		if font.legacy:
			raw = "".join(keysOf(font, c, t) for c, t in items)
			if font.legacy == "himalaya":
				raw = raw.translate(legacyFonts.HIMALAYA_CONTROLS)
			conv = legacyFonts.convert(keyOf(raw), font.legacy, bf=getattr(font, "bf", None), table=getattr(font, "legacyTable", None), trusted=getattr(font, "legacyTrusted", False)) or raw
			toks.append((conv, gi))
			plainToks.append((conv, gi))
			for c, t in items:
				charGlyph.extend([gi] * len(keyOf(t)))
			gi += 1
			gpos += len(items)
			continue
		inferred = getattr(font, "inferred", None)
		for code, t in items:
			spanned = inSpan[gpos]
			gpos += 1
			real = font.truth.get(code)
			plainToks.append((real if real is not None else _CONTROL.sub("", _PUA.sub("", t or "")), gi))
			if (real is None or code in font.weak) and inferred is not None and code in inferred and not _keepDigit(t, letters) and not spanned:
				real = inferred[code]
				guessed = True
			elif real is None:
				real = t
				if isDeva(t) or (font.cid and not t) or _PUA.search(t) or _CONTROL.search(t):
					certain = False
				if _PUA.search(real) or _CONTROL.search(real):
					real = _CONTROL.sub("", _PUA.sub("", real))
			if real and any(0x80 <= ord(ch) <= 0x9F for ch in real):
				real = real.translate(legacyFonts._C1)
			if "\u00dc" in (real or "") and (any(f.legacy for f, _ in segs) or any("\u0966" <= ch <= "\u096f" for t0, _ in toks for ch in t0)):
				real = real.replace("\u00dc", "%")
			toks.append((real, gi))
			charGlyph.extend([gi] * len(keyOf(t)))
			gi += 1
	if (not certain or guessed) and _wordCheck is not None:
		# no exact glyph letters for this word: if what the viewer shows is already a real word,
		# keep it
		sk = _undouble(keyOf(shownText))
		core = sk.strip(_PUNCT)
		if len(core) >= 2 and isDeva(core) and not _PUA.search(core) and all(_wordCheck(p) for p in re.split(r"[-/]", core) if p):
			return shownText, sk, None, None
	if not certain:
		# a font the add-on doesn't know: the PDF's own text for each glyph, put in Unicode order,
		# is used only if it makes a dictionary word
		if _wordCheck is None:
			cand = "".join(t for t, g in reorder(toks))
			if isDeva(cand) or isDeva(shownText):
				rep = devanagariRepair.repair(cand or shownText)
				if rep and (rep != shownText or devanagariRepair.hasDevanagari(rep)):
					return shownText, rep, None, None
			return shownText, None, None, None
		cand = "".join(t for t, g in reorder(toks))
		core = cand.strip(_PUNCT)
		if not core or not isDeva(core) or not all(_wordish(p, _wordCheck) for p in re.split(r"[-/]", core) if p):
			if isDeva(shownText):
				rep = devanagariRepair.repair(shownText)
				if rep and rep != shownText:
					return shownText, rep, None, None
			return shownText, None, None, None
		guessed = False
	toks = reorder(toks)
	fixed = "".join(t for t, g in toks)
	if guessed:
		# readings worked out from the document: trusted only when they make a real word
		checker = next((getattr(f, "isWord", None) for f, _i in segs if getattr(f, "isWord", None)), None)
		core = fixed.strip(_PUNCT)
		if checker is None or len(core) < 3 or not _wordish(core, checker):
			# a reading that helps most words can still be wrong in this one: the PDF's own text
			# wins when it makes a dictionary word
			if checker is not None and len(plainToks) == len(toks):
				plain = _undouble("".join(t for t, g in reorder(list(plainToks))))
				pc = plain.strip(_PUNCT)
				if pc and isDeva(pc) and all(checker(x) for x in re.split(r"[-/]", pc) if x):
					return shownText, devanagariRepair.composeMatras(plain), None, None
			if isDeva(shownText):
				rep = devanagariRepair.repair(shownText)
				if rep and rep != shownText:
					return shownText, rep, None, None
			return shownText, None, None, None
	# `fixed` is built from what the glyphs are (or from a checked dictionary word): it is exact,
	# so it is only put into standard form, never "repaired" by guessing
	if isDeva(fixed):
		fixed = devanagariRepair.composeMatras(fixed)
	# akshar of every glyph, then of every shown character
	aks = aksharas(fixed)
	charAk = []
	for k, a in enumerate(aks):
		charAk.extend([k] * len(a))
	glyphAk = {}
	pos = 0
	for t, g in toks:
		if t:
			glyphAk.setdefault(g, charAk[pos] if pos < len(charAk) else len(aks) - 1)
		pos += len(t)
	last = 0
	amap = []
	for g in charGlyph:
		last = glyphAk.get(g, last)
		amap.append(last)
	return shownText, fixed, tuple(amap), None


_CONS = [chr(c) for c in range(0x0915, 0x093A)]
_EXTRA_CANDS = ["", REPH, VIRAMA + "\u0930", VIRAMA, I_SIGN, "\u093e", "\u0940", "\u0941", "\u0942", "\u0947", "\u0948", "\u094b", "\u094c", "\u0902", "\u0901"]
# shapes a font draws as one glyph that a broken text table often gets wrong (for glyphs with
# no usable text): common conjuncts and sign pairs
_SHAPE_CANDS = ["श्च", "ष्ट", "ष्ठ", "स्त", "स्थ", "न्त", "न्द", "न्ध", "म्ब", "म्प", "ङ्ग", "ङ्क", "ञ्च", "ञ्ज",
	"ण्ड", "ण्ट", "द्ध", "द्द", "द्व", "द्य", "त्त", "क्त", "क्र", "प्र", "ट्ट", "ड्ड", "ह्म", "ह्य", "त्व",
	"स्व", "ल्ल", "न्न", "च्च", "ज्ज", "द्र", "ग्र", "ब्र", "भ्र", "ट्र", "ड्र", "ह्र", "क्ष्", "त्र्",
	"ौं", "ों", "ें", "ैं", "ीं", "ां", "ाँ", "ुँ", "ूँ", "ेँ", "िँ", "र्ि", "र्ी", "र्ं"]
_PUNCT = ".,;:!?()[]{}'\"\u2018\u2019\u201c\u201d-\u2013\u2014\u0964\u0965/"


_PUA = re.compile("[\ue000-\uf8ff\U000f0000-\U0010ffff]")


_CONTROL = re.compile("[\x00-\x08\x0e-\x1f]")


# endings written on to a word (कार्यहरु, पालिकाभित्रका)
_ENDINGS = tuple(sorted(("हरु", "हरू", "लाई", "को", "का", "की", "मा", "ले", "बाट", "द्वारा", "सँग", "भित्र", "देखि",
	"सम्म", "तिर", "पछि", "अनुसार"), key=len, reverse=True))


def _wordish(w, isWord, depth=0):
	"""A dictionary word, one with endings written on to it (प्रकोपहरुको), or two dictionary words
	written as one (कक्षाकार्य, गर्नुपर्छ). Used to trust readings worked out from the document."""
	if isWord(w):
		return True
	if depth > 2:
		return False
	for e in _ENDINGS:
		if w.endswith(e) and len(w) - len(e) >= 2 and _wordish(w[:-len(e)], isWord, depth + 1):
			return True
	if depth == 0:
		aks = aksharas(w)
		for i in range(2, len(aks) - 1):
			a = "".join(aks[:i])
			b = "".join(aks[i:])
			if isWord(a) and _wordish(b, isWord, 1):
				return True
	return False


def _keepDigit(t, letters):
	"""A glyph whose PDF text is a digit is that digit (२०८३, 10:00 are read as written), not a
	reading worked out from the document - except a Latin digit inside a Nepali word: some
	fonts' text tables give the ि of धादिङ the text "9"."""
	if not t or not all(c in _DIGITS_SET for c in t):
		return False
	return not letters or any("\u0966" <= c <= "\u096f" for c in t)


def _isUnknownText(t):
	# an empty text is normal (the syllable's text sits on another glyph); private-use
	# characters, U+FFFD and control characters (Type3 fonts give \x00 for conjuncts and ि)
	# mean the PDF really doesn't say
	return bool(t) and (bool(_PUA.search(t)) or bool(_CONTROL.fullmatch(t)))


def _candidates(t):
	"""Possible real texts of a glyph whose ToUnicode text is t (InDesign and others give a glyph
	the text of its whole syllable, or nothing)."""
	if t and all(c in _DIGITS_SET for c in t):
		return [t]
	if t and _CONTROL.fullmatch(t):
		t = ""  # a Type3 font's \x00: nothing known about the glyph
	if t and _PUA.search(t):
		base = _PUA.sub("", t)
		if base:
			signs = [""] + _EXTRA_CANDS[1:] + ["\u0943"]
			return [base + x for x in signs] + [x + base for x in (I_SIGN, REPH)] + [base[:-1] + VIRAMA + base[-1:]]
		t = ""
	out = [t]
	if not t or t == "\ufffd" or not isDeva(t):
		if not t or t == "\ufffd":
			return _EXTRA_CANDS + ["\u0943", "\u0903", "\u093c"] + _CONS + [c + VIRAMA for c in _CONS] + ["\u0915\u094d\u0937", "\u0924\u094d\u0930", "\u091c\u094d\u091e", "\u0936\u094d\u0930", "\u0930\u0942", "\u0930\u0941"] + _SHAPE_CANDS
		return out
	core = t
	if core.startswith(REPH) and len(core) > 2:
		core = core[2:]
		out.append(core)
	k = len(core)
	while k > 0 and core[k - 1] in DEP_SIGNS:
		k -= 1
	if 0 < k < len(core):
		out.append(core[:k])
		out.append(core[k:])
		if core[k:] != core[-1]:
			out.append(core[-1])
	if I_SIGN in t:
		out.append(I_SIGN)
	if len(t) == 1 and t in DEP_SIGNS:
		out.append(REPH + t)  # a sign drawn with the reph above it as one glyph (the ै of गर्दै)
	out += ["", REPH]
	seen = []
	for c in out:
		if c not in seen:
			seen.append(c)
	return seen


_JUNK_SIGNS = set("0123456789<>@#$%^&*~`|\\=+_ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz")


def _isDevaSign(ch):
	"""A Devanagari letter or sign (not a digit, not a danda)."""
	return "\u0900" <= ch <= "\u0963" or "\u0971" <= ch <= "\u097f"


def _bfPreferences(fonts, allWords, isWord):
	"""What the ¿ key draws in each Preeti-family font of this document: रू in Preeti, but many
	PDFs (and fonts) give ु or रु for it. The words of the document decide: the reading that
	makes the most dictionary words, when it clearly wins."""
	byFont = {}
	for n, w in enumerate(allWords):
		_tick(n, 63)
		gl = w.glyphs
		f = gl[0][0] if gl else None
		if f is None or not f.legacy or f.legacy == "krutidev" or any(g[0] is not f for g in gl):
			continue
		raw = "".join(f.text(g[1]) for g in gl)
		if "\xbf" in raw:
			byFont.setdefault(id(f), (f, set()))[1].add(keyOf(raw))
	for f, words in byFont.values():
		if len(words) < 3:
			continue
		score = {}
		for sub in legacyFonts._BF_CHOICES:
			n = 0
			tab = legacyFonts._bfTable(f.legacy, sub)
			for n, raw in enumerate(words):
				_tick(n, 31)
				out = legacyFonts.preetiFamilyToUnicode(raw, f.legacy, tab).strip(_PUNCT)
				if out and isWord(out):
					n += 1
			score[sub] = n
		ranked = sorted(score.items(), key=lambda x: -x[1])
		if ranked[0][1] >= 3 and ranked[0][1] >= 2 * ranked[1][1]:
			f.bf = ranked[0][0]


_REPH_DOUBLE = re.compile("(र्([\u0915-\u0939]))\\2")
# a sign written twice in a row (some producers give a base glyph the text of its sign too:
# था + ा reads थाा). Unicode never has the same sign twice, so one goes: not a guess.
_DOUBLED = re.compile("([\u0901-\u0903\u093e-\u094c\u0962\u0963])\\1+")


def _undouble(s):
	return _DOUBLED.sub(r"\1", s) if s else s


def _ownTextReads(words, isWord, least=0.5):
	"""True if the PDF's own text of these words (its /ActualText, else each glyph's text in
	Unicode order) mostly makes dictionary words."""
	n = hits = 0
	for w in words[:600]:
		spans = set()
		shown = []
		toks = []
		spanned = False
		for i, g in enumerate(w.glyphs):
			sp = g[6]
			if sp is not None:
				spanned = True
				t = sp[1] if sp[0] not in spans else ""
				spans.add(sp[0])
			else:
				t = g[0].truth.get(g[1]) or g[0].text(g[1]) or ""
			shown.append(t)
			toks.append((t, i))
		text = "".join(shown) if spanned else "".join(t for t, i in reorder(toks))
		text = _REPH_DOUBLE.sub(r"\1", _undouble(_CONTROL.sub("", _PUA.sub("", text)))).strip(_PUNCT)
		if len(text) < 2 or not isDeva(text) or any(c in _DIGITS_SET for c in text):
			continue
		n += 1
		hits += all(isWord(p) for p in re.split(r"[-/]", text) if p)
	return n >= 20 and hits >= least * n


def _shapeKey(f, c):
	"""A Type3 glyph's identity: its drawing program (the same in all of a book's Type3 fonts)."""
	sh = getattr(f, "_shapes", None)
	if sh is None:
		sh = f._shapes = {}
	k = sh.get(c)
	if k is None:
		k = (id(f), c)
		t3 = getattr(f, "_t3", None)
		if t3:
			doc, procs, names = t3
			nm = names.get(c)
			st = doc.resolve(procs.get(nm)) if (nm and isinstance(procs, dict)) else None
			if isinstance(st, pdfReader.Stream):
				try:
					data = doc.decode(st)
					k = ("t3", zlib.crc32(data), len(data))
				except Exception:
					pass
		sh[c] = k
	return k


def _gluedJunk(allWords):
	"""{font id: codes} of glyphs in Unicode fonts whose text is one ASCII sign that, nearly every
	time it is used, sits inside a Devanagari word (ग0डक, प<Iम, काठमाड0): a conjunct or sign
	the PDF's text table gives a wrong text for. A real digit or bracket is not glued like that."""
	glued = {}
	total = {}
	for w in allWords:
		gl = w.glyphs
		n = len(gl)
		for i, g in enumerate(gl):
			f = g[0]
			if f.legacy or g[6] is not None:
				continue
			t = f.text(g[1])
			if len(t) != 1 or t not in _JUNK_SIGNS:
				continue
			k = (id(f), g[1])
			total[k] = total.get(k, 0) + 1
			pt = gl[i - 1][0].text(gl[i - 1][1]) if i > 0 else ""
			nt = gl[i + 1][0].text(gl[i + 1][1]) if i + 1 < n else ""
			if pt and _isDevaSign(pt[-1]) and (not nt or _isDevaSign(nt[0])):
				glued[k] = glued.get(k, 0) + 1
	out = {}
	for k, cnt in glued.items():
		if cnt >= 2 and cnt >= 0.8 * total[k]:
			out.setdefault(k[0], set()).add(k[1])
	return out


def _inferFonts(fonts, allWords, isWord, deadline, pause=None):
	"""Fonts with no reference (a commercial font, an unusual version): work out each glyph's real
	text from the whole document, choosing for every glyph the reading that makes the most
	dictionary words."""
	junk = _gluedJunk(allWords)
	groups = {}
	fontWords = None
	for f in fonts:
		if not f.used or f.legacy or _isSymbolFont(f):
			continue
		# only glyphs the PDF gives no text for (or U+FFFD), or an ASCII sign glued inside
		# Devanagari words (a conjunct whose text table says "0" or "<"), are worked out; glyphs
		# with real text keep it
		fj = junk.get(id(f), set())
		# a Devanagari font the add-on knows only partly (another version of Kalimati: Word's
		# PDFs give its ि and reph glyphs the text र, न, ह or इ): its other glyphs' texts are
		# only a first guess, checked against the dictionary like unknown ones
		weak = f.weak
		# (a glyph whose drawn shape and the PDF's own text say the same letter is that letter:
		# two readings that agree are not re-guessed. A park regulation's Mangal lost न, प, ल, म)
		deva = [c for c in f.used if (c not in f.truth or c in weak) and isDeva(f.truth.get(c) or f.text(c)) and not any(ch in _DIGITS_SET for ch in (f.truth.get(c) or f.text(c))) and not (c in f.truth and f.truth.get(c) == f.text(c))]
		# (not for Type3 fonts the add-on knows nothing about: their PDF texts are right far
		# more often than a guess - a 533-page book read 9% worse)
		if (f.truth or not getattr(f, "_t3", None)) and len(deva) >= 3 and sum(1 for c in f.used if isDeva(f.truth.get(c) or f.text(c))) >= 20:
			# ...but only when the PDF's own text for this font does not read: a font whose text
			# makes dictionary words (once a sign written twice is taken out) is what the page
			# says, and guessing its letters only breaks it (a situation report's Sama Devanagari:
			# जिल्ला प्रशासन कार्यालय was read हल्ला न का)
			if fontWords is None:
				fontWords = {}
				for w in allWords:
					seen = set()
					for g in w.glyphs:
						if id(g[0]) not in seen:
							seen.add(id(g[0]))
							fontWords.setdefault(id(g[0]), []).append(w)
			if not _ownTextReads(fontWords.get(id(f), ()), isWord):
				fj = fj | set(deva)
				junk[id(f)] = fj
		unknown = [c for c in f.used if (c not in f.truth or c in weak) and (_isUnknownText(f.text(c)) or c in fj) and not (f.text(c) and all(ch in _DIGITS_SET for ch in f.text(c)))]
		if not unknown:
			continue
		# subsets of one CID font share their glyph numbers; Type3 fonts share glyphs by their
		# drawing programs; any other simple font is on its own
		if f.cid and f.baseFont:
			gk = (f.baseFont, __import__("hashlib").sha256(f.program).digest()) if f.program else id(f)
		elif getattr(f, "_t3", None):
			gk = "\x00type3"
		else:
			gk = id(f)
		groups.setdefault(gk, []).append(f)
	if not groups:
		return
	# the words each font is used in (looked up once, not once per font: a book with hundreds of
	# Type3 fonts made this quadratic)
	wantIds = set(id(f) for flist in groups.values() for f in flist)
	wordsOf = {}
	for w in allWords:
		seen = None
		for g in w.glyphs:
			fi = id(g[0])
			if fi in wantIds and (seen is None or fi not in seen):
				wordsOf.setdefault(fi, []).append(w)
				if seen is None:
					seen = set()
				seen.add(fi)
	# (glyph inference is a help, never worth a long wait: a few seconds of work for a short
	# document, at most 40 seconds for a big book, in the background while it is already being
	# read. The work is counted in this thread's own processor time: NVDA's pauses and a busy
	# computer must not cut it short, or the same PDF would read differently from one day to the
	# next)
	clock = getattr(time, "thread_time", time.monotonic)
	work = clock() + max(5.0, min(40.0, 1.0 + len(allWords) / 800.0))
	if deadline <= time.monotonic():
		return

	def late():
		return time.monotonic() > deadline or clock() > work
	# the most used fonts first: if time runs out, the rare ones are left
	for base, flist in sorted(groups.items(), key=lambda kv: -sum(sum(f.used.values()) for f in kv[1])):
		if late():
			break
		fset = set(id(f) for f in flist)
		isT3 = base == "\x00type3"

		def gkey(f, c):
			return _shapeKey(f, c) if isT3 else c

		# unique glyph sequences (words) that use this font, with counts
		seqs = {}
		cand_words = {}
		for f in flist:
			for w in wordsOf.get(id(f), ()):
				cand_words[id(w)] = w
		for w in cand_words.values():
			key = tuple((id(g[0]) in fset, gkey(g[0], g[1]) if id(g[0]) in fset else (g[0].truth.get(g[1]) if g[0].truth.get(g[1]) is not None else g[0].text(g[1]))) for g in w.glyphs)
			seqs[key] = seqs.get(key, 0) + 1
		if not seqs:
			continue
		gj = set()
		for f in flist:
			gj |= set(gkey(f, c) for c in junk.get(id(f), ()))
		known = {}
		text0 = {}
		src = {}  # the subset whose text a glyph's first reading is
		for f in flist:
			for c in f.used:
				t = f.text(c)
				k = gkey(f, c)
				if c in f.truth and c not in f.weak:
					known[k] = f.truth[c]
				elif k in gj:
					if k not in text0:
						text0[k] = f.truth.get(c) or t
						src[k] = f
				elif not _isUnknownText(t):
					known.setdefault(k, f.truth.get(c) or t)
		for f in flist:
			for c in f.used:
				k = gkey(f, c)
				if k not in known:
					text0.setdefault(k, f.text(c))
		assign = {c: (_CONTROL.sub("", _PUA.sub("", t)) if t else "") for c, t in text0.items()}
		# (a glued ASCII sign keeps its own text unless a reading makes more dictionary words)
		cands = {}
		for c in assign:
			if c in gj:
				lst = [text0[c]] + (_candidates(text0[c]) if isDeva(text0[c]) else []) + _candidates("")
				seen = set()
				cands[c] = [x for x in lst if not (x in seen or seen.add(x))]
			else:
				cands[c] = _candidates(text0[c])
		usedBy = {}
		seqList = list(seqs.items())
		for si, (key, cnt) in enumerate(seqList):
			for inFont, v in key:
				if inFont and v in assign:
					usedBy.setdefault(v, set()).add(si)
		cache = {}

		def wordOf(key):
			toks = []
			for gi, (inFont, v) in enumerate(key):
				if inFont:
					t = known.get(v)
					if t is None:
						t = assign.get(v, "")
				else:
					t = v
				toks.append((t, gi))
			return "".join(t for t, g in reorder(toks))

		def score(si):
			key, cnt = seqList[si]
			w = _undouble(wordOf(key)).strip(_PUNCT)
			if not w or not isDeva(w) or any(c in _DIGITS_SET for c in w):
				return 0
			r = cache.get(w)
			if r is None:
				r = cache[w] = 1 if isWord(w) else 0
			return r * cnt

		topIds = {}
		order = sorted(assign, key=lambda c: -len(usedBy.get(c, ())))
		todo = set(order)
		for _pass in range(3):
			changed = False
			nextTodo = set()
			for c in order:
				ids = usedBy.get(c)
				if not ids or c not in todo:
					continue
				if late():
					break
				if pause:
					pause()
				cur = assign[c]
				# judged on the glyph's most frequent words; with many readings to try, a quick
				# first round on its 40 most frequent words keeps the 12 best (a glyph used in
				# thousands of words would otherwise take minutes)
				top = topIds.get(c)
				if top is None:
					top = topIds[c] = sorted(ids, key=lambda si: -seqList[si][1])[:200]
				base = sum(score(si) for si in top)
				if base >= 0.6 * sum(seqList[si][1] for si in top):
					continue  # its words are already dictionary words: the reading is right
				clist = cands[c]
				if len(clist) > 24 and len(top) > 20:
					# a first, cheaper round on the 10 most frequent words keeps the 24 best
					tiny = top[:10]
					ranked = []
					for cand in clist:
						assign[c] = cand
						ranked.append((sum(score(si) for si in tiny), cand))
					assign[c] = cur
					ranked.sort(key=lambda x: -x[0])
					clist = [x[1] for x in ranked[:24]]
					if cur not in clist:
						clist.append(cur)
				if len(clist) > 12 and len(top) > 6:
					small = top[:40] if len(top) > 80 else top[:max(6, len(top) // 2)]
					ranked = []
					for cand in clist:
						assign[c] = cand
						ranked.append((sum(score(si) for si in small), cand))
					assign[c] = cur
					ranked.sort(key=lambda x: -x[0])
					clist = [x[1] for x in ranked[:12]]
				best = (base, cur)
				for cand in clist:
					if cand == cur:
						continue
					assign[c] = cand
					sc = sum(score(si) for si in top)
					if sc > best[0]:
						best = (sc, cand)
				assign[c] = best[1]
				if best[1] != cur:
					changed = True
					# only glyphs sharing words with a changed one can gain in the next round
					for si in top:
						for inFont, v in seqList[si][0]:
							if inFont and v in assign:
								nextTodo.add(v)
			if not changed:
				break
			todo = nextTodo
		# a glued ASCII sign no reading improved stays as it was (not a guess); subsets of one font
		# share their glyph numbers but not their text tables (two Word PDFs joined into one: the
		# स् of स्थानीय is "स्" in one subset and "थ" in the other), so each subset takes what was
		# worked out wherever its own text differs from it
		for f in flist:
			if isT3:
				res = {c: v for c, v in assign.items() if not (c in gj and v == text0[c])}
				f.inferred = {c: res[gkey(f, c)] for c in f.used if gkey(f, c) in res}
			else:
				inf = {c: v for c, v in assign.items() if not (c in gj and v == text0[c])}
				if len(flist) > 1:
					inf.update(_subsetReadings(f, fset, assign, known, gj, inf, wordsOf, isWord, src))
				f.inferred = inf
			f.isWord = isWord


def _subsetReadings(f, fset, assign, known, gj, inf, wordsOf, isWord, src):
	"""Readings for one subset of a font whose subsets share glyph numbers but not their text
	tables (two Word PDFs joined into one: the स् of स्थानीय is "स्" in one subset and "थ" in the
	other): a glyph (the very same outline) whose text here differs from its text in the subset
	whose text was right there takes that text, when that clearly makes more of this subset's
	own words dictionary words."""
	out = {}
	cache = {}

	def score(font, w, c, t):
		# the subset's word as it reads it, with only this glyph's reading changed
		toks = []
		for gi, g in enumerate(w.glyphs):
			if g[0] is font and g[1] == c:
				x = t
			else:
				x = g[0].truth.get(g[1])
				if x is None:
					x = g[0].text(g[1])
			toks.append((x, gi))
		word = "".join(x for x, _g in reorder(toks)).strip(_PUNCT)
		r = cache.get(word)
		if r is None:
			r = cache[word] = len(word) >= 3 and isDeva(word) and bool(isWord(word))
		return r

	def wordsWith(font, c):
		ws = []
		for w in wordsOf.get(id(font), ()):
			if len(ws) >= 300:
				break
			if any(g[0] is font and g[1] == c for g in w.glyphs):
				ws.append(w)
		return ws

	for c, v in assign.items():
		if c in inf or c not in gj or c not in f.used:
			continue
		own = f.truth.get(c) or f.text(c)
		if not own or own == v or _isUnknownText(own) or not isDeva(own):
			continue
		# only the very same glyph (its outline): fonts of one name from different documents can
		# number their glyphs differently
		h = getattr(f, "hashOf", {}).get(c)
		s0 = src.get(c)
		if not h or s0 is None or s0 is f or getattr(s0, "hashOf", {}).get(c) != h:
			continue
		# the subset the reading comes from reads its own words right with it
		sw = wordsWith(s0, c)
		if not sw or sum(score(s0, w, c, v) for w in sw) < 0.7 * len(sw):
			continue
		ws = wordsWith(f, c)
		n = len(ws)
		mine = sum(score(f, w, c, own) for w in ws)
		theirs = sum(score(f, w, c, v) for w in ws)
		# only where this subset's own text makes few words and the other reading clearly more
		if n and mine < 0.5 * n and theirs - mine >= max(3, 0.3 * n):
			out[c] = v
	return out


def _gidForSimple(font, sf, code):
	tabs = getattr(font, "_cmapTabs", None)
	if tabs is None:
		tabs = font._cmapTabs = sf.cmapTables()
	t = tabs.get((3, 0))
	if t:
		return t.get(0xF000 + code) or t.get(code)
	t = tabs.get((1, 0))
	if t:
		return t.get(code)
	t = tabs.get((3, 1)) or tabs.get((0, 3))
	if t:
		ch = font.encodingMap.get(code, chr(code))
		return t.get(ord(ch)) if len(ch) == 1 else None
	return None


def _drawsDevanagari(font):
	"""True if the font's glyphs for plain letters (a, b, d, g...) have a Devanagari head line:
	English letters drawn as Devanagari = a Preeti-type font, whatever its name."""
	if not font.program:
		return None
	try:
		sf = sfnt.Font(font.program)
	except Exception:
		return None
	tried = hits = 0
	for code in font.used:
		t = font.text(code)
		if len(t) != 1 or not (("a" <= t <= "y") or t in ";/["):
			continue
		if font.cid:
			g = code if font.cidToGid is None else (font.cidToGid[code] if code < len(font.cidToGid) else 0)
		else:
			g = _gidForSimple(font, sf, code)
		if not g:
			continue
		tried += 1
		if sf.hasHeadLine(g):
			hits += 1
	if tried < 5:
		return None
	return hits >= 0.5 * tried


_KNOWN_LATIN_FONTS = (
	"arial", "calibri", "times", "helvetica", "tahoma", "verdana", "courier",
	"segoe", "cambria", "georgia", "trebuchet", "roboto", "opensans", "nirmala"
)


def _detectLegacyFonts(fonts, allWords, detector):
	"""A font with no legacy name (Arial, Times, a subset tag...) whose words read like Preeti or
	Kruti Dev is treated as that legacy font, judged over all of its text in the document."""
	# First recover the actual legacy keys from embedded outlines. This works
	# before text/script scoring and also for misleading Calibri/Cambria names.
	for f in fonts:
		if not f.program or not f.used:
			continue
		try:
			sf = sfnt.Font(f.program)
			def gid(code):
				if f.cid:
					return code if f.cidToGid is None else (f.cidToGid[code] if code < len(f.cidToGid) else 0)
				return _gidForSimple(f, sf, code)
			match = legacyGlyphs.identify(f, sf, gid)
			if match:
				f.legacy, f.legacyKeys, overrides = match
				f.legacyTable = dict(legacyFonts.keyTable(f.legacy))
				f.legacyTable.update(overrides)
				f.legacyTrusted = True
		except Exception:
			continue
	texts = {}
	for n, w in enumerate(allWords):
		_tick(n, 63)
		parts = {}
		for g in w.glyphs:
			f = g[0]
			if f.legacy:
				continue
			parts.setdefault(id(f), []).append(f.text(g[1]))
		for fid, p in parts.items():
			texts.setdefault(fid, []).append("".join(p))
	byId = {id(f): f for f in fonts}
	for fid, chars in texts.items():
		f = byId.get(fid)
		if f is None:
			continue
		sample = " ".join(chars)[:20000]
		if isDeva(sample):
			continue
		shape = _drawsDevanagari(f)
		if shape:
			a = sum(detector.wordScore(x, "preeti") for x in sample.split()[:400])
			b = sum(detector.wordScore(x, "krutidev") for x in sample.split()[:400])
			f.legacy = "krutidev" if b > a + 6 else "preeti"
			continue
		baseName = (f.baseFont or "").lower()
		if any(lf in baseName for lf in _KNOWN_LATIN_FONTS):
			continue
		if shape is False or len(sample) < 40:
			continue  # the glyphs are plain Latin letters: English, whatever the words look like
		alphaWords = [w for w in sample.split() if any(c.isalpha() for c in w)]
		if len(alphaWords) < 15:
			continue
		# rebuild words from the sample with spaces (each word was one glyph run)
		for enc in ("preeti", "krutidev"):
			dec = detector.decide(sample, enc, context=False)
			words = [t for t, flag in dec if t.strip() and any(c.isalpha() for c in t)]
			legacy = sum(1 for t, flag in dec if flag and t.strip() and any(c.isalpha() for c in t))
			if len(words) >= 15 and legacy >= 0.6 * len(words):
				converted = [legacyFonts.convert(w, enc) for w in words[:40]]
				from . import neLexicon
				if any(w and neLexicon.isWord(w) for w in converted if w):
					f.legacy = enc
					break
