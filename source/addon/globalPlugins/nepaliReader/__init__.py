# -*- coding: utf-8 -*-
# Nepali Reader for NVDA
# Reads Preeti / Kantipur / Sagarmatha / Himali / PCS Nepali and Kruti Dev (Hindi)
# legacy-font text as Devanagari, and repairs jumbled Devanagari from PDFs.
# Licensed under the GNU GPL v2 or later.
#
# Only DOCUMENT TEXT is touched: the add-on wraps NVDA's getTextInfoSpeech, which is what
# speaks text under the caret / review cursor, say all and browse mode. Menus, dialogs,
# buttons and NVDA's own messages never pass through it.

import bisect
import ctypes
import hashlib
import os
import pickle
import re
import threading
import time
import unicodedata
import zlib
from collections import OrderedDict, deque

import addonHandler
import api
import config
import globalPluginHandler
import NVDAObjects
import textInfos
import tones
import ui
import wx
from gui import guiHelper
from gui.settingsDialogs import NVDASettingsDialog, SettingsPanel
from logHandler import log
from scriptHandler import script

from . import detector
from . import devanagariRepair
from . import glyphOrder
from . import glyphRefs
from . import legacyFonts
from . import neLexicon
from . import pdfText
from . import pdfLayout
from . import visualScript
from . import diag
from . import multilangIntegration

addonHandler.initTranslation()

CONF_SECTION = "nepaliReader"
CONF_SPEC = {
	"enabled": "boolean(default=True)",
	"pdfFile": "boolean(default=True)",
	"mode": "option('off', 'auto', 'always', default='auto')",
	"encoding": "option('preeti', 'kantipur', 'sagarmatha', 'himali', 'himalaya', 'fontasy', 'pcs', 'sumod', 'krutidev', default='preeti')",
	"autoDetectKruti": "boolean(default=True)",
	"useFontNames": "boolean(default=True)",
	"repairUnicode": "boolean(default=True)",
	"switchLanguage": "boolean(default=True)",
	"visualCheck": "boolean(default=True)",
	"webFontOnly": "boolean(default=True)",
	"announceTableHeaders": "boolean(default=True)",
	"lastOnMode": "option('auto', 'always', default='auto')",
	"autoCheckUpdate": "boolean(default=True)",
	"lastUpdateCheck": "float(default=0.0)",
}
config.conf.spec[CONF_SECTION] = CONF_SPEC

MODES = ("off", "auto", "always")
MODE_LABELS = {
	# Translators: legacy font conversion mode
	"off": _("off"),
	# Translators: legacy font conversion mode
	"auto": _("automatic"),
	# Translators: legacy font conversion mode
	"always": _("always convert"),
}
ENCODING_LABELS = OrderedDict([
	("preeti", "Preeti"),
	("kantipur", "Kantipur"),
	("sagarmatha", "Sagarmatha"),
	("himali", "Himali (Himalb, Himalli)"),
	("himalaya", "Himalaya TT Font"),
	("sumod", "Sumod-Acharya"),
	("fontasy", "Fontasy Himali"),
	("pcs", "PCS Nepali"),
	("krutidev", "Kruti Dev (Hindi)"),
])

# Translators: input gestures category
CATEGORY = _("Nepali Reader")

CONTEXT_SECONDS = 300.0  # a window stays "known legacy" this long after confirmed legacy text
CHECK_INTERVAL = 0.2     # seconds between "is this a web page" lookups
VISUAL_SLOW = 0.05       # a screen check slower than this is switched off for that window class for a minute
PDF_FIRST_WAIT = 0.3     # the longest NVDA waits, once per PDF, for the file's text (a PDF read before)
# characters a PDF viewer shows that are not seen or heard: a joiner the PDF has instead of a
# space (सरकारी\u200dनिकाय), a soft hyphen
_INVISIBLE = "\u200b\u200c\u200d\u2060\ufeff\u00ad"
# Brave/Chrome put their status message in front of the first line of a PDF
_VIEWER_PREFIXES = ("Finished loading PDF", "Loading PDF")
QUIET_AFTER_KEY = 0.2    # background work rests this long after each key and each thing NVDA says

# Web browsers and chat apps: text there is Unicode, so only convert when the page names a legacy font.
WEB_APPS = {
	"chrome", "msedge", "firefox", "brave", "opera", "vivaldi", "iexplore", "msedgewebview2",
	"whatsapp", "whatsapp.root", "discord", "telegram", "slack", "ms-teams", "teams", "messenger",
	"signal", "viber", "skype", "zoom",
	# other Chromium / Firefox browsers
	"chromium", "thorium", "yandex", "arc", "duckduckgo", "librewolf", "waterfox", "floorp", "zen",
	"palemoon", "maxthon",
}

PDF_APPS = {
	"acrord32", "acrord64", "acrobat", "foxitreader", "foxitpdfreader", "foxitpdfeditor", "foxitphantompdf",
	"sumatrapdf", "pdfxedit", "pdfxcview", "nitropdf", "nitropdfreader", "pdfelement", "pdfgear", "drawboardpdf",
}

# Unicode Devanagari fonts: text in these is real Unicode (or plain English), never legacy
UNICODE_DEVANAGARI_FONTS = (
	"mangal", "kalimati", "nirmala", "noto sans devanagari", "noto serif devanagari", "aparajita",
	"kokila", "utsaah", "sanskrit text", "arial unicode", "lohit", "mukta", "hind", "annapurna",
	"devanagari", "kanchan", "madan",
)

# characters that carry letters in Preeti / Kruti Dev (letters, digits and the symbol keys)
_LEGACY_TRIGGER = frozenset(
	"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789[]{};'\\/|`~\"<>?!@#$%^&*()_+=-"
)


def conf():
	return config.conf[CONF_SECTION]


_ON = [None]  # Nepali mode on/off, the same in every NVDA configuration profile


def isOn():
	if _ON[0] is None:
		try:
			base = config.conf.profiles[0].get(CONF_SECTION, {})
			v = base.get("enabled", True)
			_ON[0] = v not in (False, "False", "false", "0", 0)
		except Exception:
			_ON[0] = bool(conf()["enabled"])
	return _ON[0]


def setOn(value):
	_ON[0] = bool(value)
	try:
		conf()["enabled"] = bool(value)
	except Exception:
		pass
	try:
		prof = config.conf.profiles[0]
		if CONF_SECTION not in prof:
			prof[CONF_SECTION] = {}
		prof[CONF_SECTION]["enabled"] = bool(value)
	except Exception:
		pass
	_switchSync[0]()


_switchSync = [lambda: None]  # set by the plugin: attaches to or detaches from NVDA to match isOn()
_menuSync = [lambda: None]  # set by the plugin so the settings panel can update the menu check mark


class _LRU(OrderedDict):
	def __init__(self, size=4000):
		super().__init__()
		self.size = size

	def get_(self, key):
		try:
			self.move_to_end(key)
			return self[key]
		except KeyError:
			return None

	def put(self, key, value):
		self[key] = value
		self.move_to_end(key)
		if len(self) > self.size:
			self.popitem(last=False)


class _DocState:
	"""Is this document's text layer damaged? Decided once per window from what is read:
	a fault mark that never occurs in correct text, or - over at least 40 words - a trial repair
	that turns 10% or more of the words from unknown into dictionary words."""

	def __init__(self):
		self.broken = False
		self.decided = False
		self.gain = 0
		self.words = 0
		self.known = 0
		self.seenWords = 0
		self.afterKnown = 0
		self.afterWords = 0
		self.warned = False
		self.unicodeWords = 0  # real Unicode Devanagari words seen in this window
		self.totalWords = 0    # total words observed in this window
		self.swaps = []        # this document's own letter swaps, learned from its whole text
		self.learning = False

	@property
	def isUnicodeDocument(self):
		"""A window showing real Unicode Nepali/Hindi: its English letters are English, not Preeti.
		If >= 20% of observed words are Unicode Devanagari (with at least 5 words), or >= 15 words:
		the document is a confirmed native Unicode document."""
		if self.unicodeWords >= 5 and (self.unicodeWords / max(1, self.totalWords) >= 0.20):
			return True
		return self.unicodeWords >= 15

	def recordWords(self, text):
		if not text:
			return
		ws = text.split()
		if not ws:
			return
		self.totalWords += len(ws)
		self.unicodeWords += sum(1 for w in ws if devanagariRepair.hasDevanagari(w))

	def observe(self, text):
		if self.decided:
			return
		if devanagariRepair.isBroken(text):
			# one typing slip (भयोे) is no damaged text layer: three lines with fault marks are
			# (a line with a fault mark still gets the full repair by itself)
			self.faultLines = getattr(self, "faultLines", 0) + 1
			if self.faultLines >= 3:
				self.broken = self.decided = True
				return
		k, w = devanagariRepair.wordStats(text)
		self.known += k
		self.seenWords += w
		if self.seenWords >= 60 and self.known < 0.5 * self.seenWords:
			# most "words" are not words at all: a damaged text layer (real text: 75-90% are words)
			self.broken = self.decided = True
			return
		before, after, n = devanagariRepair.repairGain(text)
		self.gain += before - after
		self.words += n
		if (self.words >= 40 and self.gain >= 0.10 * self.words) or (before - after >= 2 and before - after >= 0.3 * n):
			# enough evidence over the document, or one line where repair clearly turns
			# several unknown words into real words
			self.broken = self.decided = True
		elif self.words >= 300:
			self.decided = True

	def observeTyped(self, text):
		"""Typed text (outside a PDF): a fault mark is a typing or converter slip, not a damaged text
		layer. Only a document whose words are mostly not words at all counts as damaged."""
		if self.decided:
			return
		k, w = devanagariRepair.wordStats(text)
		self.known += k
		self.seenWords += w
		if self.seenWords >= 60 and self.known < 0.5 * self.seenWords:
			self.broken = self.decided = True
		elif self.seenWords >= 300:
			self.decided = True

	def afterRepair(self, fixed):
		"""Tracks repair statistics for the document."""
		k, n = devanagariRepair.wordStats(fixed)
		self.afterKnown += k
		self.afterWords += n


class _ConvertingTextInfo:
	"""Wraps a TextInfo for getTextInfoSpeech: same object, but getTextWithFields returns converted text."""

	def __init__(self, info, plugin, unit=None):
		self.__dict__["_nrInfo"] = info
		self.__dict__["_nrPlugin"] = plugin
		self.__dict__["_nrUnit"] = unit

	def __getattr__(self, name):
		return getattr(self.__dict__["_nrInfo"], name)

	def __setattr__(self, name, value):
		setattr(self.__dict__["_nrInfo"], name, value)

	@property
	def text(self):
		if not isOn():
			return self.__dict__["_nrInfo"].text
		info = self.__dict__["_nrInfo"]
		raw = info.text
		if not raw or len(raw) > 5000:
			return raw
		return self.__dict__["_nrPlugin"]._plainText(info)

	def getTextWithFields(self, formatConfig=None):
		if not isOn():
			return self.__dict__["_nrInfo"].getTextWithFields(formatConfig)
		return self.__dict__["_nrPlugin"]._convertFields(self.__dict__["_nrInfo"], formatConfig, unit=self.__dict__.get("_nrUnit"))

	def copy(self):
		if not isOn():
			return self.__dict__["_nrInfo"].copy()
		return _ConvertingTextInfo(self.__dict__["_nrInfo"].copy(), self.__dict__["_nrPlugin"], unit=self.__dict__.get("_nrUnit"))

	def setEndPoint(self, other, which):
		return self.__dict__["_nrInfo"].setEndPoint(_unwrap(other), which)

	def compareEndPoints(self, other, which):
		return self.__dict__["_nrInfo"].compareEndPoints(_unwrap(other), which)

	def isOverlapping(self, other):
		return self.__dict__["_nrInfo"].isOverlapping(_unwrap(other))


class _PlainTextInfo:
	"""Wraps a TextInfo for speaking selections: .text gives the real (converted) text, as reading
	says it (a character as character reading, a word as word reading)."""

	def __init__(self, info, plugin):
		self.__dict__["_nrInfo"] = info
		self.__dict__["_nrPlugin"] = plugin

	def __getattr__(self, name):
		return getattr(self.__dict__["_nrInfo"], name)

	def __setattr__(self, name, value):
		setattr(self.__dict__["_nrInfo"], name, value)

	@property
	def text(self):
		if not isOn():
			return self.__dict__["_nrInfo"].text
		info = self.__dict__["_nrInfo"]
		raw = info.text
		if not raw or len(raw) > 5000:
			return raw  # a very large selection is announced as it is (fast)
		return self.__dict__["_nrPlugin"]._selectionText(info)

	def getTextWithFields(self, formatConfig=None):
		if not isOn():
			return self.__dict__["_nrInfo"].getTextWithFields(formatConfig)
		return self.__dict__["_nrPlugin"]._convertFields(self.__dict__["_nrInfo"], formatConfig)

	def copy(self):
		if not isOn():
			return self.__dict__["_nrInfo"].copy()
		return _PlainTextInfo(self.__dict__["_nrInfo"].copy(), self.__dict__["_nrPlugin"])

	def setEndPoint(self, other, which):
		return self.__dict__["_nrInfo"].setEndPoint(_unwrap(other), which)

	def compareEndPoints(self, other, which):
		return self.__dict__["_nrInfo"].compareEndPoints(_unwrap(other), which)

	def isOverlapping(self, other):
		return self.__dict__["_nrInfo"].isOverlapping(_unwrap(other))


def keyOf_(info):
	try:
		return pdfText.keyOf(_memoText(_unwrap(info)))
	except Exception:
		return ""


def _realObj(obj):
	"""In browse mode NVDA gives a tree interceptor (virtual buffer): use its document object."""
	return getattr(obj, "rootNVDAObject", None) or obj


def _appName(obj):
	try:
		return (_realObj(obj).appModule.appName or "").lower()
	except Exception:
		for get in (api.getForegroundObject, api.getFocusObject):
			try:
				return (get().appModule.appName or "").lower()
			except Exception:
				pass
		return ""


# editors and terminals: what is typed there is code and English. Preeti is converted only where
# the font says Preeti, never guessed (in Antigravity a typed "e" was read भ)
_CODE_APPS = frozenset((
	"code", "code - insiders", "antigravity", "cursor", "windsurf", "devenv", "notepad++", "sublime_text",
	"windowsterminal", "cmd", "conhost", "powershell", "pwsh", "mintty", "idea64", "pycharm64",
	"webstorm64", "rider64", "clion64", "android studio", "studio64", "eclipse", "zed",
))


def _isCodeApp(obj):
	return _appName(obj) in _CODE_APPS


def _unwrap(info):
	while isinstance(info, (_PlainTextInfo, _ConvertingTextInfo)):
		info = info.__dict__["_nrInfo"]
	return info


def _wordSetOf(idx):
	"""The words of a PDF index (a set), made once."""
	ws = getattr(idx, "_wordSet", None)
	if ws is None:
		ws = set()
		for fixed, _amap, _enc, key in idx.words:
			w = (fixed if fixed is not None else key).strip(".,;:!?()[]{}\"'‘’“”-–—।॥|/")
			if w:
				ws.add(w)
		idx._wordSet = ws
	return ws


class _ReadMemo:
	"""What the add-on asked the document during one read (one key), by place in the document.

	Every question to the browser (the text of a range, the line around a place) goes to another
	process and is what makes reading slow: one arrow key in a PDF asked Chrome for the same line
	four or five times, and twice more for the text before a place whose length the offsets
	already give. Within one read each answer is asked once; the next read starts empty, so
	nothing is ever read from an older copy of the document."""

	MAX_AGE = 0.5  # (a read that was not started through the usual way still starts afresh)

	def __init__(self):
		self.texts = {}
		self.lines = {}
		self.neighbours = {}
		self.t = 0.0

	def begin(self):
		self.texts.clear()
		self.lines.clear()
		self.neighbours.clear()
		self.t = time.monotonic()

	def fresh(self):
		if time.monotonic() - self.t > self.MAX_AGE:
			self.begin()


_MEMO = _ReadMemo()


def _offsets(ti):
	"""(start, end) of a TextInfo that works with offsets (browse mode in Chrome, Edge and
	Firefox, edit fields), or None."""
	try:
		s = ti._startOffset
		e = ti._endOffset
	except Exception:
		return None
	if type(s) is int and type(e) is int and 0 <= s <= e:
		return s, e
	return None


def _memoText(ti):
	"""ti.text, asked of the document once per read for each range."""
	o = _offsets(ti)
	if o is None:
		return ti.text or ""
	_MEMO.fresh()
	k = (id(getattr(ti, "obj", None)), o)
	t = _MEMO.texts.get(k)
	if t is None:
		t = ti.text or ""
		_MEMO.texts[k] = t
	return t


def _memoLine(ti):
	"""A copy of ti expanded to its line, the line asked of the document once per read (a line
	depends only on where the range starts)."""
	o = _offsets(ti)
	k = None
	if o is not None:
		_MEMO.fresh()
		k = (id(getattr(ti, "obj", None)), o[0])
		got = _MEMO.lines.get(k)
		if got is not None:
			line = ti.copy()
			try:
				line._startOffset, line._endOffset = got
				if _offsets(line) == got:
					return line
			except Exception:
				pass
	line = ti.copy()
	line.expand(textInfos.UNIT_LINE)
	if k is not None:
		lo = _offsets(line)
		if lo is not None:
			_MEMO.lines[k] = lo
			# (the line's own start is the same line: asked next from there, it is known)
			_MEMO.lines[(k[0], lo[0])] = lo
	return line


def _offsetIn(line, lineText, ti):
	"""Where ti starts in its line, from the offsets when they count the line's characters
	(None when they do not: then the text before it is asked for)."""
	o, lo = _offsets(ti), _offsets(line)
	if o is None or lo is None or not lo[0] <= o[0] <= lo[1] or len(lineText) != lo[1] - lo[0]:
		return None
	return o[0] - lo[0]


_PLAIN_NUMBER = re.compile(r"^[/(]?[0-9]+(?:[.,:/\-][0-9]+)*[%)]?$|^[/(]?[0-9]*[.,/][0-9]+[%)]?$")

_OWN_COPY = [False]


def _ownCopy(text, notify=False):
	"""Puts text the add-on has already made right on the clipboard: the api.copyToClip hook
	passes it through untouched (looking it up or converting it a second time could change it)."""
	_OWN_COPY[0] = True
	try:
		return api.copyToClip(text, notify=notify)
	finally:
		_OWN_COPY[0] = False


def _ownCopyRich(plain, html, notify=False):
	"""Puts a copy that holds a table on the clipboard twice: as HTML (Word, Excel and mail paste
	a real table) and as plain text (one row per line, cells separated by tabs)."""
	try:
		import gui
		import winUser
		import winKernel
		data = pdfLayout.cfHtml(html) + b"\0"
		with winUser.openClipboard(gui.mainFrame.Handle):
			winUser.emptyClipboard()
			winUser.setClipboardData(winUser.CF_UNICODETEXT, plain)
			fmt = ctypes.windll.user32.RegisterClipboardFormatW("HTML Format")
			h = winKernel.HGLOBAL.alloc(winKernel.GMEM_MOVEABLE, len(data))
			with h.lock() as addr:
				ctypes.memmove(addr, data, len(data))
			if ctypes.windll.user32.SetClipboardData(fmt, h):
				h.forget()
		if notify:
			if hasattr(ui, "reportTextCopiedToClipboard"):
				ui.reportTextCopiedToClipboard(plain)
			else:
				# Translators: reported when a selection was copied
				ui.message(_("Copied to clipboard"))
		return True
	except Exception:
		log.debugWarning("Nepali Reader: could not put the table on the clipboard", exc_info=True)
		return _ownCopy(plain, notify)


class _StoryMap:
	"""A viewer document's whole text with what the index leaves out (spaces) taken out, and the
	offset of each of its letters: a place in the index is found in the viewer's text by it."""

	def __init__(self, info):
		import array
		self.length = info._getStoryLength()
		text = info._getTextRange(0, self.length)
		try:
			import textUtils
			conv = textUtils.getOffsetConverter(info.encoding)(text)
			self._toEnc = conv.strToEncodedOffsets
			self._toStr = conv.encodedToStrOffsets
		except Exception:
			self._toEnc = self._toStr = None
		parts = []
		offs = array.array("i")
		for m in pdfText._KEEP.finditer(text):
			parts.append(m.group())
			offs.extend(range(m.start(), m.end()))
		self.norm = "".join(parts).translate(pdfText._NORM)
		self.offs = offs

	def enc(self, k):
		"""The TextInfo offset of letter k of norm."""
		k = min(max(k, 0), len(self.offs) - 1)
		o = self.offs[k]
		return self._toEnc(o) if self._toEnc else o

	def at(self, offset):
		"""The letter of norm at (or after) a TextInfo offset."""
		o = offset
		if self._toStr:
			try:
				o = self._toStr(offset)
			except Exception:
				pass
		return bisect.bisect_left(self.offs, o)

	def find(self, needle, near=None, after=None):
		"""Letter of norm where needle is: the place nearest to `near`, or the first at or
		after `after`; -1 if not there."""
		if not needle:
			return -1
		if after is not None:
			return self.norm.find(needle, after)
		best = -1
		p = self.norm.find(needle)
		count = 0
		while p >= 0 and count < 400:
			if best < 0 or (near is not None and abs(p - near) < abs(best - near)):
				best = p
			if near is None:
				break
			p = self.norm.find(needle, p + 1)
			count += 1
		return best


_PATHLIKE = re.compile(r"^\s*(?:[A-Za-z]:[\\/]|\\\\|file:)")
# a web address or the query of one (Chrome's address bar while a PDF tab is open): never Preeti
_ADDRESS = re.compile(r"://|\bwww\.|[?&][A-Za-z_][\w.\-]*=|\.(?:com|org|net|gov|edu|np|io|in)(?:/|\b)")

# a viewer line that begins with a sign that follows its letter (not ि, which is drawn before its
# letter and so can begin a line of the page in a PDF whose text is in drawing order)
_SIGN_START = re.compile("^[  ]*[ऀ-ःऺ-ाी-ॏ॑-ॗॢॣ]")
_SIGNS_ONLY = re.compile("^[  ]*[ऀ-ःऺ-ॏ॑-ॗॢॣ]+[  ]*$")


def _sameLine(idx, before, prev, nxt):
	"""True when the viewer's line `nxt` is the rest of the line of the page that its line `prev`
	is on (`before`: the viewer line before `prev`). PDFium breaks a line of the page wherever a
	glyph is drawn outside the height of the text before it: in a large heading the ् of पाठ्यक्रम
	or the ु of प्रमुख drawn below its letter becomes a line of its own, and the rest of the word
	another ("पाठ", "्", "यक्रम"). Such a sign cannot begin a line of the page; the text after a line
	of signs only is the same line when the document has it there."""
	p = prev.rstrip("\r\n")
	n = nxt.rstrip("\r\n")
	if not p.strip() or not n.strip():
		return False
	if _SIGN_START.match(n):
		return True
	if idx is not None:
		got = idx.continuesLine(p, n)
		if got is not None:
			return got
	if _SIGNS_ONLY.match(p):
		got = idx.continuesLine(before, n) if idx is not None and before else None
		if got is None:
			return p.strip().endswith("्")  # a conjunct goes on
		return got
	return False


def _joinBrokenLines(idx, text):
	"""The text with the line breaks the viewer put inside a line of the page (_sameLine) taken out."""
	body = text.rstrip("\r\n")
	if "\n" not in body and "\r" not in body:
		return text
	parts = text.splitlines(True)
	out = [parts[0]]
	for k in range(1, len(parts)):
		if _sameLine(idx, parts[k - 2] if k > 1 else "", parts[k - 1], parts[k]):
			out[-1] = out[-1].rstrip("\r\n")
		out.append(parts[k])
	return "".join(out)


def _neighbourLine(info, forward):
	"""The text of the line before (or after) a TextInfo's text, or ""."""
	try:
		raw = _unwrap(info)
		o = _offsets(raw)
		k = None
		if o is not None:
			_MEMO.fresh()
			k = (id(getattr(raw, "obj", None)), o, forward)
			got = _MEMO.neighbours.get(k)
			if got is not None:
				return got
		other = raw.copy()
		other.collapse(end=forward)
		if not forward:
			if other.move(textInfos.UNIT_LINE, -1) == 0:
				if k is not None:
					_MEMO.neighbours[k] = ""
				return ""
		other.expand(textInfos.UNIT_LINE)
		text = _memoText(other)
		if k is not None:
			_MEMO.neighbours[k] = text
		return text
	except Exception:
		return ""


def _cm(pt):
	return ("%.2f" % (pt / 72.0 * 2.54)).rstrip("0").rstrip(".") + " cm"


def _applyStyles(fields, changes):
	"""fields with what the page shows of the text's format added where the viewer does not
	report it: bold / italic made by drawing (Word outlines the letters of a font that has no
	bold), underline, the paragraph's alignment and indentation. changes: [(offset in the text,
	(style bits, (align, left indent, first line indent) or None))]. What the viewer reports is
	never taken away."""
	try:
		import controlTypes
		TextAlign = getattr(controlTypes, "TextAlign", None)
	except Exception:
		TextAlign = None

	def bitsAt(off):
		bits = (0, None)
		for o, b in changes:
			if o <= off:
				bits = b
			else:
				break
		return bits

	def merged(fmt, key):
		bits, para = key if isinstance(key, tuple) else (key, None)
		f = textInfos.FormatField()
		if fmt:
			f.update(fmt)
		if bits & 1:
			f["bold"] = True
		if bits & 2:
			f["italic"] = True
		if bits & 4:
			f["underline"] = True
		if para:
			align, indent, first = para
			if align and TextAlign is not None and not f.get("text-align"):
				try:
					f["text-align"] = TextAlign(align)
				except ValueError:
					pass
			if indent and not f.get("left-indent"):
				f["left-indent"] = _cm(indent)
			if first > 0 and not f.get("first-line-indent"):
				f["first-line-indent"] = _cm(first)
			elif first < 0 and not f.get("hanging-indent"):
				f["hanging-indent"] = _cm(-first)
		return f

	out = []
	pos = 0
	cur = None        # the viewer's format at this point
	shown = None      # style bits of the last format given to NVDA
	pending = None    # index in out of a format not yet followed by text
	for f in fields:
		if isinstance(f, textInfos.FieldCommand) and f.command == "formatChange":
			cur = f.field
			out.append(f)
			pending = len(out) - 1
			shown = None
			continue
		if not isinstance(f, str) or not f:
			out.append(f)
			continue
		cuts = [o - pos for o, _b in changes if pos < o < pos + len(f)]
		pieces = []
		start = 0
		for cut in cuts + [len(f)]:
			if cut > start:
				pieces.append((start, f[start:cut]))
			start = cut
		for start, piece in pieces:
			bits = bitsAt(pos + start)
			if bits != shown:
				if pending is not None:
					out[pending] = textInfos.FieldCommand("formatChange", merged(cur, bits))
				elif bits != (0, None) or shown:
					out.append(textInfos.FieldCommand("formatChange", merged(cur, bits)))
				shown = bits
			pending = None
			out.append(piece)
		pos += len(f)
	return out


def _lineSpans(info):
	"""(whole line, its text, where the range starts in it, how much of it is in the range) for
	each line a TextInfo's range touches, or None when the TextInfo cannot tell."""
	try:
		raw = _unwrap(info)
		end = raw.copy()
		end.collapse(end=True)
		cur = raw.copy()
		cur.collapse()
		out = []
		for _k in range(400):
			line = _memoLine(cur)
			piece = line.copy()
			piece.setEndPoint(cur, "startToStart")
			if piece.compareEndPoints(end, "endToEnd") > 0:
				piece.setEndPoint(end, "endToEnd")
			text = _memoText(line)
			pt = _memoText(piece)
			if pdfText.keyOf(pt):
				off = _offsetIn(line, text, cur)
				if off is None:
					pre = line.copy()
					pre.setEndPoint(cur, "endToStart")
					off = len(_memoText(pre))
				out.append((line, text, off, len(pt)))
			if line.compareEndPoints(end, "endToEnd") >= 0:
				break
			nxt = line.copy()
			nxt.collapse(end=True)
			if nxt.compareEndPoints(cur, "startToStart") <= 0:
				break
			cur = nxt
		return out
	except Exception:
		return None


def _structureRoles():
	"""NVDA's roles for the table and heading fields the add-on gives NVDA in a PDF."""
	try:
		import controlTypes
		R = getattr(controlTypes, "Role", None)
		if R is not None:
			return {"table": R.TABLE, "cell": R.TABLECELL, "columnheader": R.TABLECOLUMNHEADER,
				"rowheader": R.TABLEROWHEADER, "heading": R.HEADING}
		return {"table": controlTypes.ROLE_TABLE, "cell": controlTypes.ROLE_TABLECELL,
			"columnheader": controlTypes.ROLE_TABLECOLUMNHEADER, "rowheader": controlTypes.ROLE_TABLEROWHEADER,
			"heading": controlTypes.ROLE_HEADING}
	except Exception:
		return None


def _controlStart(attrs, roles):
	field = textInfos.ControlField()
	for k, v in attrs.items():
		field[k] = roles[v] if k == "role" else v
	return textInfos.FieldCommand("controlStart", field)


def _insertStructure(fields, groups, offs, idx, roles):
	"""fields with the table cell / heading fields of each group of words put around its text:
	at the start of the line (so NVDA counts them in the line's fields) or where the group's
	first word is. None when a place would not nest with the viewer's own fields."""
	def opens(ctx, prev):
		if ctx is None:
			return []
		if ctx[0] == "cell":
			table, cell = pdfLayout.cellAttrs(idx, ctx[1], ctx[2])
			if prev is not None and prev[0] == "cell" and prev[1] == ctx[1]:
				return [cell]
			return [table, cell]
		return [{"role": "heading", "level": ctx[1]}]

	def closes(ctx, nxt):
		if ctx is None:
			return 0
		if ctx[0] == "cell":
			return 1 if (nxt is not None and nxt[0] == "cell" and nxt[1] == ctx[1]) else 2
		return 1

	isCmd = lambda f: isinstance(f, textInfos.FieldCommand)
	n = len(fields)
	i0 = 0
	while i0 < n and isCmd(fields[i0]) and fields[i0].command in ("controlStart", "formatChange"):
		i0 += 1
	i1 = n
	while i1 > i0 and isCmd(fields[i1 - 1]) and fields[i1 - 1].command == "controlEnd":
		i1 -= 1
	# (the line's last ends close the viewer's fields opened in the line first, then the line's own)
	opened = 0
	for f in fields[i0:i1]:
		if isCmd(f):
			opened += 1 if f.command == "controlStart" else (-1 if f.command == "controlEnd" else 0)
	if opened > 0:
		i1 = min(n, i1 + opened)
	head = list(fields[:i0])
	body = fields[i0:i1]
	tail = list(fields[i1:])
	text = "".join(f for f in body if isinstance(f, str))
	# a line wholly in one table: the table field goes outside the viewer's innermost field (its
	# paragraph, different from line to line), so NVDA sees the same table on every line of it and
	# says "table with N rows" once, not at every row
	outer = None
	if groups and groups[0][0] is not None and groups[0][0][0] == "cell" and not text[:offs[0]].strip() \
			and all(g[0] is not None and g[0][0] == "cell" and g[0][1] == groups[0][0][1] for g in groups):
		outer = groups[0][0][1]
	events = []  # (offset, controlEnds, opens)
	prev = None
	for k, (ctx, _ids) in enumerate(groups):
		ends = closes(prev, ctx) if k else 0
		starts = opens(ctx, prev)
		if k == 0 and not text[:offs[0]].strip():
			if outer is not None:
				inner = max((i for i, f in enumerate(head) if isCmd(f) and f.command == "controlStart"), default=len(head))
				head.insert(inner, _controlStart(starts[0], roles))
				head.extend(_controlStart(a, roles) for a in starts[1:])
			else:
				head.extend(_controlStart(a, roles) for a in starts)
		elif ends or starts:
			events.append((offs[k], ends, starts))
		prev = ctx
	out = []
	pos = 0
	depth = 0
	ev = 0

	def emit(e):
		for _x in range(e[1]):
			out.append(textInfos.FieldCommand("controlEnd", None))
		out.extend(_controlStart(a, roles) for a in e[2])

	for f in body:
		if isinstance(f, str):
			rest = f
			while ev < len(events) and events[ev][0] < pos + len(rest):
				if depth != 0:
					return None
				cut = max(0, events[ev][0] - pos)
				if cut:
					out.append(rest[:cut])
				rest = rest[cut:]
				pos += cut
				emit(events[ev])
				ev += 1
			if rest:
				out.append(rest)
			pos += len(rest)
			continue
		if isCmd(f):
			# a group that starts exactly where a field of the viewer starts: its fields go first
			while depth == 0 and f.command in ("controlStart", "formatChange") and ev < len(events) and events[ev][0] <= pos:
				emit(events[ev])
				ev += 1
			if f.command == "controlStart":
				depth += 1
			elif f.command == "controlEnd":
				depth -= 1
				if depth < 0:
					return None  # the viewer closes one of the line's own fields here
		out.append(f)
	if ev < len(events):
		return None
	if depth != 0:
		return None
	if outer is not None:
		# the cell closes inside the viewer's field, the table after it
		out.append(textInfos.FieldCommand("controlEnd", None))
		return head + out + tail + [textInfos.FieldCommand("controlEnd", None)]
	for _x in range(closes(prev, None)):
		out.append(textInfos.FieldCommand("controlEnd", None))
	return head + out + tail


def _fieldBounds(ti, offset):
	"""(start, end) of the browse-mode buffer field holding offset (a table cell's text, a link),
	the same range NVDA limits its own words to; None outside a virtual buffer."""
	try:
		h = getattr(getattr(ti, "obj", None), "VBufHandle", None)
		if h is None:
			return None
		import NVDAHelper
		s = ctypes.c_int()
		e = ctypes.c_int()
		NVDAHelper.localLib.VBuf_getLineOffsets(h, offset, 0, False, ctypes.byref(s), ctypes.byref(e))
		if s.value <= offset < e.value:
			return (s.value, e.value)
	except Exception:
		pass
	return None


def _formatCopy(formatConfig=None):
	"""A plain dict of document formatting settings. NVDA's own settings section cannot be given
	to dict() (it iterates its keys only), so it is copied item by item."""
	src = formatConfig if formatConfig is not None else config.conf["documentFormatting"]
	if isinstance(src, dict):
		return dict(src)
	try:
		return dict(src.items())
	except Exception:
		pass
	try:
		return {k: src[k] for k in src}
	except Exception:
		return {}


def _isEnglishOutside(idx, piece):
	for tok in (piece or "").split():
		core = tok.strip(".,;:!?()[]{}\"'")
		if len(core) >= 3 and core.isascii() and core.isalpha() and detector.isEnglishWord(core.lower()) and not idx.knows(core):
			return True
	return False


class _PdfState:
	"""The PDF file behind one viewer window, and its rebuilt text."""

	def __init__(self):
		self.status = "new"   # new, building, ready, none
		self.index = None
		self.location = None
		self.full = False     # the index of the whole document (not only its first pages)


class _Stopped(BaseException):
	"""Nepali mode was switched off: background work ends at its next pause and keeps nothing.
	(Not an Exception, so the work's own error handling cannot swallow it.)"""


# when NVDA last took a key or spoke (time.monotonic()): background work keeps out of its way
_activity = [0.0]


def _noteActivity():
	_activity[0] = time.monotonic()


class _Yield:
	"""Background work gives NVDA the processor: it does not run at all while NVDA answers a key or
	speaks (Python runs one thread at a time, so a PDF being read made every key slow), and
	otherwise rests 15 ms after about 8 ms of work. When Nepali mode is switched off, the work
	stops at its next pause."""

	def __init__(self, work=0.008, rest=0.015, stopped=None, quiet=None, maxWait=1.0):
		self.work = work
		self.rest = rest
		self.stopped = stopped
		self.quiet = QUIET_AFTER_KEY if quiet is None else quiet
		self.maxWait = maxWait
		self.last = time.perf_counter()

	def __call__(self):
		if self.stopped is not None and self.stopped():
			raise _Stopped()
		waited = 0.0
		while True:
			idle = time.monotonic() - _activity[0]
			if idle >= self.quiet or waited >= self.maxWait:
				# (keys without a break: one slice of work, so the work still ends)
				break
			step = min(0.05, self.quiet - idle + 0.005)
			time.sleep(step)
			waited += step
			if self.stopped is not None and self.stopped():
				raise _Stopped()
		now = time.perf_counter()
		if waited:
			self.last = now
		elif now - self.last >= self.work:
			time.sleep(self.rest)
			self.last = time.perf_counter()


def _eagerPause(stopped=None):
	"""The pause for the first index of a PDF being read: until it is there, words and letters can
	only be guessed (a user who starts reading at once kept the work resting and heard guesses for a
	minute). It rests only while NVDA answers a key (60 ms) and takes a short turn at least every
	0.3 s: ready in about two seconds, and every key still answered at once."""
	return _Yield(stopped=stopped, quiet=0.06, maxWait=0.3, work=0.02, rest=0.01)


def _cacheDir():
	try:
		import globalVars
		base = globalVars.appArgs.configPath
	except Exception:
		base = os.path.expanduser("~")
	return os.path.join(base, "nepaliReader")


class _NepaliNormalizedObject(NVDAObjects.NVDAObject):
	"""Overlay class ensuring that object names (such as files in File Explorer,
	window titles, browser tabs) have their Devanagari text and stripped-matra slugs normalized."""

	def _get_name(self):
		try:
			getter = getattr(super(), "_get_name", None)
			orig = getter() if getter else None
		except Exception:
			orig = None
		if not orig:
			try:
				orig = getattr(super(), "name", None)
			except Exception:
				orig = None
		if not orig or not isOn():
			return orig
		if "%" in orig and ("://" in orig or _PATHLIKE.match(orig)):
			orig = devanagariRepair.decodeUrlName(orig)
		if "\u00e0" in orig:
			orig = devanagariRepair.decodeMojibake(orig)
		if devanagariRepair.hasDevanagari(orig):
			return devanagariRepair.cleanShuffled(orig)
		return orig

	def _get_value(self):
		try:
			getter = getattr(super(), "_get_value", None)
			orig = getter() if getter else None
		except Exception:
			orig = None
		if not orig:
			try:
				orig = getattr(super(), "value", None)
			except Exception:
				orig = None
		if not orig or not isOn():
			return orig
		s_orig = str(orig).strip()
		if s_orig in ("ज्ञ", "द्द", "द्ध"):
			return {"ज्ञ": "१", "द्द": "२", "द्ध": "४"}[s_orig]
		if "\u00e0" in s_orig:
			s_orig = devanagariRepair.decodeMojibake(s_orig)
		if devanagariRepair.hasDevanagari(s_orig):
			return devanagariRepair.cleanShuffled(s_orig)
		return orig


def _fontName(field):
	"""The font name of a format field as text. Some documents in Chrome give it as a COM object
	instead of a string; that stopped the conversion of the whole line."""
	if not field:
		return None
	try:
		name = field.get("font-name")
	except Exception:
		return None
	if name is None or isinstance(name, str):
		return name or None
	try:
		name = str(name)
	except Exception:
		return None
	# the text of a COM pointer ("<POINTER(IUnknown) object at ...>") is not a font name
	return None if name.startswith("<") else name


class GlobalPlugin(globalPluginHandler.GlobalPlugin):

	def chooseNVDAObjectOverlayClasses(self, obj, clsList):
		if isOn():
			clsList.insert(0, _NepaliNormalizedObject)

	def __init__(self, *args, **kwargs):
		super().__init__(*args, **kwargs)
		self._cache = _LRU()
		# the word counts are loaded with the dictionaries in the background, never by a reading
		glyphOrder.setAutoLoad(False)
		self._contextWindow = None
		self._contextEncoding = None
		self._contextUntil = 0.0
		self._recognizerClass = None
		self._visCache = _LRU(600)
		self._visSlow = {}
		self._webCheckTime = 0.0
		self._webResult = False
		self._patched = []
		self._docs = _LRU(50)  # window -> _DocState (is this document's text layer damaged?)
		self._pdfs = _LRU(30)  # window -> _PdfState (the PDF file and its rebuilt text)
		self._ready = False
		self._dictLoading = False
		self._attached = False
		self._generation = 0  # changes at every switch on and off: work of an earlier period stops
		self._retireOlderInstances()
		_switchSync[0] = self._applySwitch
		if isOn():
			self._attach()
		NVDASettingsDialog.categoryClasses.append(NepaliReaderSettingsPanel)
		self._menu = None
		try:
			wx.CallAfter(self._createMenu)
		except Exception:
			log.debugWarning("Nepali Reader: could not add menu", exc_info=True)
		try:
			# after every add-on has loaded, give up any key another command already uses
			wx.CallAfter(self._avoidGestureClashes)
			wx.CallLater(3500, self._startupReminder)
			if isOn() and conf().get("autoCheckUpdate", True):
				try:
					from . import updater
					updater.startAutoUpdateCheck(conf())
				except Exception:
					pass
		except Exception:
			log.debugWarning("Nepali Reader: gesture check failed", exc_info=True)
		try:
			from . import fontInstaller
			fontInstaller.ensureInstalledAsync()
		except Exception:
			log.debugWarning("Nepali Reader: font installer failed", exc_info=True)

	# ------------------------------------------------------------------
	# switching on and off (NVDA+Ctrl+Shift+Space, the menu, the settings)
	# ------------------------------------------------------------------

	def _applySwitch(self):
		if isOn():
			self._attach()
		else:
			self._detach()

	def _attach(self):
		"""Nepali mode on: hook NVDA's speech, copying, selection, words and tables, and start work."""
		if self._attached:
			return
		self._attached = True
		self._generation += 1
		self._loadDictionaryOnce()
		diag.start(_cacheDir())
		self._patchTextInfoSpeech()
		self._registerSpeechFilter()
		self._registerKeyWatch()
		try:
			multilangIntegration.install()
		except Exception:
			log.debugWarning("Nepali Reader: MultiLang initialization failed", exc_info=True)
		try:
			self._patchCopyAndSelection()
		except Exception:
			log.error("Nepali Reader: could not hook copying", exc_info=True)
		try:
			self._patchWordUnits()
		except Exception:
			log.debugWarning("Nepali Reader: could not hook word units", exc_info=True)
		try:
			self._patchTableNavigation()
		except Exception:
			log.debugWarning("Nepali Reader: could not hook table navigation", exc_info=True)
		devanagariRepair.docWords = self._docWordSet
		try:
			gen = self._generation
			# MultiLang may load after this add-on; the hooks are checked once, for the log
			wx.CallLater(2000, lambda: self._current(gen) and multilangIntegration.install())
			wx.CallLater(3000, lambda: self._current(gen) and self._checkHooks())
		except Exception:
			pass

	def _detach(self):
		"""Nepali mode off: every hook is removed and NVDA works exactly as without the add-on.
		Background work stops at its next pause and publishes nothing."""
		if not self._attached:
			return
		self._attached = False
		self._generation += 1
		self._unpatch()
		self._unregisterKeyWatch()
		diag.stop()
		try:
			multilangIntegration.uninstall()
		except Exception:
			log.debugWarning("Nepali Reader: could not restore MultiLang", exc_info=True)
		if devanagariRepair.docWords == self._docWordSet:
			devanagariRepair.docWords = None
		self._cache.clear()
		self._visCache.clear()
		self._docs.clear()
		self._pdfs.clear()
		self._clearContext()
		devanagariRepair.setDocumentSwaps([], None)
		devanagariRepair.setDocumentPattern(None)

	def _current(self, gen):
		"""True while Nepali mode is still on in the period that started this work."""
		return self._attached and self._generation == gen

	def _ensureDictionary(self):
		"""The word lists, now (for a command run while Nepali mode is off and nothing was loaded)."""
		if self._ready:
			return
		if self._dictLoading:
			t0 = time.monotonic()
			while not self._ready and time.monotonic() - t0 < 5.0:
				time.sleep(0.05)
			return
		self._dictLoading = True
		self._loadDictionary()

	def _loadDictionaryOnce(self):
		if self._ready or self._dictLoading:
			return
		self._dictLoading = True
		threading.Thread(target=self._loadDictionary, name="NepaliReaderDict", daemon=True).start()

	def _startupReminder(self):
		if isOn():
			# Translators: reminder spoken on NVDA startup
			ui.message(_(
				"Nepali Reader active. "
				"Recommendation: Keep Nepali mode off (NVDA+Ctrl+Shift+Space) when typing in English or navigating system menus, "
				"and turn it on when reading Nepali documents or PDFs."
			))

	def _checkHooks(self):
		try:
			import speech
			import speech.speech as sm
			from speech import sayAll
			diag.write("hooks: speech.speech=%s speech=%s sayAll=%s mode=%s enabled=%s" % (
				sm.getTextInfoSpeech is self._patchedGetTextInfoSpeech,
				getattr(speech, "getTextInfoSpeech", None) is self._patchedGetTextInfoSpeech,
				getattr(sayAll.SayAllHandler, "_getTextInfoSpeech", None) is self._patchedGetTextInfoSpeech,
				conf()["mode"], conf()["enabled"]))
		except Exception:
			diag.exception("hook check")

	def _avoidGestureClashes(self):
		"""Never take a key that NVDA itself, another add-on or the user has assigned.
		A clashing key is dropped from this add-on (the command stays in Input Gestures,
		where the user can give it a free key)."""
		import globalCommands
		import inputCore
		owners = [globalCommands.commands]
		owners += [p for p in globalPluginHandler.runningPlugins if p is not self]
		norm = getattr(inputCore, "normalizeGestureIdentifier", lambda g: g.lower())

		# Check for ClipSpeak or any other clipboard add-on explicitly
		hasClipAddon = any(
			("clipspeak" in type(p).__module__.lower() or "clipboard" in type(p).__module__.lower())
			for p in globalPluginHandler.runningPlugins if p is not self
		)

		for ident in list(getattr(self, "_gestureMap", {}).keys()):
			key = norm(ident)
			if key == norm("kb:NVDA+control+shift+space"):
				continue
			taken = None
			if key in ("kb:control+c", "kb:c+control") and hasClipAddon:
				taken = "clipspeak"
			if taken is None:
				for o in owners:
					gmap = getattr(o, "_gestureMap", None) or {}
					for k in gmap.keys():
						if norm(str(k)).lower() == key:
							taken = type(o).__module__
							break
					if taken:
						break
			if taken is None:
				try:
					for module, cls, scriptName in inputCore.manager.userGestureMap.getScriptsForGesture(key):
						if not (module or "").startswith("globalPlugins.nepaliReader"):
							taken = module
							break
				except Exception:
					pass

			if taken:
				try:
					self.removeGestureBinding(ident)
				except Exception:
					pass
				try:
					self._gestureMap.pop(ident, None)
				except Exception:
					pass
				log.info("Nepali Reader: %s is already used by %s, so it was left free" % (ident, taken))

	def _retireOlderInstances(self):
		"""Ensure no older or embedded Nepali Reader instance keeps running or steals gestures."""
		try:
			import sys
			for p in list(getattr(globalPluginHandler, "runningPlugins", []) or []):
				if p is self:
					continue
				modName = type(p).__module__ or ""
				isReader = (
					modName.endswith(("nepaliReader", "nepaliEspeakReader"))
					or ".nepaliReader." in modName
					or ".nepaliEspeakReader." in modName
					or (hasattr(p, "script_toggleNepaliMode") and hasattr(p, "_patchTextInfoSpeech"))
				)
				if not isReader:
					continue
				mod = sys.modules.get(modName)
				if mod is not None and hasattr(mod, "_DEFER"):
					try:
						mod._DEFER[0] = True
					except Exception:
						pass
				for fn in ("_detach", "_unpatch", "terminate"):
					try:
						if hasattr(p, fn):
							getattr(p, fn)()
					except Exception:
						pass
				try:
					p.removeGestureBinding("kb:NVDA+control+shift+space")
				except Exception:
					pass
				try:
					if hasattr(p, "_gestureMap"):
						for k in list(p._gestureMap.keys()):
							if "control+shift+space" in str(k).lower():
								p._gestureMap.pop(k, None)
				except Exception:
					pass
		except Exception:
			log.debugWarning("Nepali Reader: could not retire older instance", exc_info=True)

	def terminate(self):
		_switchSync[0] = lambda: None
		self._detach()
		self._unpatch()
		if devanagariRepair.docWords == self._docWordSet:
			devanagariRepair.docWords = None
		try:
			multilangIntegration.uninstall()
		except Exception:
			pass
		self._removeMenu()
		try:
			NVDASettingsDialog.categoryClasses.remove(NepaliReaderSettingsPanel)
		except ValueError:
			pass
		super().terminate()

	# ------------------------------------------------------------------
	# NVDA menu > Tools > Nepali Reader
	# ------------------------------------------------------------------

	def _createMenu(self):
		import gui
		toolsMenu = gui.mainFrame.sysTrayIcon.toolsMenu
		menu = wx.Menu()
		# Translators: menu item that turns the add-on on or off
		self._onOffItem = menu.AppendCheckItem(wx.ID_ANY, _("&Nepali mode (NVDA+Ctrl+Shift+Space)"))
		self._onOffItem.Check(isOn())
		gui.mainFrame.sysTrayIcon.Bind(wx.EVT_MENU, self._onMenuToggle, self._onOffItem)
		# Translators: menu item
		item = menu.Append(wx.ID_ANY, _("Convert selected text or clipboard"))
		gui.mainFrame.sysTrayIcon.Bind(wx.EVT_MENU, lambda e: wx.CallLater(300, self.script_convertSelection, None), item)
		# Translators: menu item to check for updates
		itemUpdate = menu.Append(wx.ID_ANY, _("&Check for updates..."))
		gui.mainFrame.sysTrayIcon.Bind(wx.EVT_MENU, lambda e: self._onCheckUpdates(), itemUpdate)
		# Translators: menu item to report a reading problem
		itemReport = menu.Append(wx.ID_ANY, _("&Report problem..."))
		gui.mainFrame.sysTrayIcon.Bind(wx.EVT_MENU, lambda e: self._onReportProblem(), itemReport)
		# Translators: menu item
		item = menu.Append(wx.ID_ANY, _("&Settings... (NVDA+Ctrl+L)"))
		gui.mainFrame.sysTrayIcon.Bind(wx.EVT_MENU, self._onMenuSettings, item)
		# Translators: name of the add-on's submenu in NVDA's Tools menu
		self._menu = toolsMenu.AppendSubMenu(menu, _("&Nepali Reader"))
		_menuSync[0] = self._syncMenu

	def _onCheckUpdates(self):
		from . import updater
		updater.checkUpdate(manual=True, configRef=conf())

	def _onReportProblem(self):
		from . import problemReporter
		try:
			c = conf()
			confDict = {k: c[k] for k in c.keys()}
		except Exception:
			confDict = {}
		wx.CallAfter(
			problemReporter.showReportDialog,
			plugin=self,
			confDict=confDict,
			enabled=isOn(),
			copyFn=_ownCopy,
		)

	def _removeMenu(self):
		try:
			if self._menu is not None:
				import gui
				gui.mainFrame.sysTrayIcon.toolsMenu.Remove(self._menu)
				self._menu = None
		except Exception:
			pass

	def _syncMenu(self):
		try:
			self._onOffItem.Check(isOn())
		except Exception:
			pass

	def _toggleEnabled(self):
		c = conf()
		newVal = not isOn()
		if newVal:
			if c.get("mode") == "off":
				last = c.get("lastOnMode", "auto")
				c["mode"] = "auto" if not last or last == "off" else last
		# attaches to NVDA when switched on, removes every hook and stops all work when switched off
		setOn(newVal)
		if newVal and not self._attached:
			self._attach()
		self._cache.clear()
		self._clearContext()
		self._syncMenu()
		return newVal

	def _onMenuToggle(self, evt):
		on = self._toggleEnabled()
		# Translators: announced when Nepali mode is switched on or off
		wx.CallLater(300, ui.message, _("Nepali mode on") if on else _("Nepali mode off"))

	def _onMenuSettings(self, evt):
		import gui
		wx.CallAfter(gui.mainFrame.popupSettingsDialog, NVDASettingsDialog, NepaliReaderSettingsPanel)

	def _loadDictionary(self):
		en_count = 0
		ne_count = 0
		try:
			en_count = detector.loadDictionary()
		except Exception:
			log.error("Nepali Reader: could not load English dictionary", exc_info=True)
		try:
			ne_count = neLexicon.load()
		except Exception:
			log.error("Nepali Reader: could not load Nepali dictionary", exc_info=True)
		try:
			devanagariRepair.loadConfusions()
		except Exception:
			log.error("Nepali Reader: could not load confusions map", exc_info=True)
		try:
			# word counts of running Nepali text: which form of a damaged word is the common one
			glyphOrder.setDictionary(neLexicon.isWord)
			glyphOrder.setEnglishCheck(detector.isEnglishWord)
			glyphOrder.loadFrequencies()
		except Exception:
			log.error("Nepali Reader: could not load Nepali word counts", exc_info=True)
		try:
			glyphRefs.load(cacheDir=_cacheDir())
		except Exception:
			log.error("Nepali Reader: could not load glyph references", exc_info=True)
		self._ready = True
		self._dictLoading = False
		self._cache.clear()
		log.debug("Nepali Reader: loaded %d English and %d Nepali/Devanagari entries" % (en_count, ne_count))

	# ------------------------------------------------------------------
	# hooking document speech
	# ------------------------------------------------------------------

	def _patchTextInfoSpeech(self):
		import speech
		import speech.speech as speechModule
		orig = speechModule.getTextInfoSpeech
		plugin = self

		def getTextInfoSpeech(info, *args, **kwargs):
			c = conf()
			if not isOn():
				return orig(_unwrap(info), *args, **kwargs)
			_noteActivity()
			unit = kwargs.get("unit")
			if unit is None:
				for a in args:
					if isinstance(a, str) and a.startswith("unit_"):
						unit = a
						break
					elif hasattr(textInfos, "UNIT_CHARACTER") and a in (
						textInfos.UNIT_CHARACTER, textInfos.UNIT_WORD, textInfos.UNIT_LINE, textInfos.UNIT_PARAGRAPH
					):
						unit = a
						break
			if c["mode"] != "off" or c["repairUnicode"] or c["switchLanguage"]:
				info = _ConvertingTextInfo(_unwrap(info), plugin, unit=unit)
			return orig(info, *args, **kwargs)

		self._origGetTextInfoSpeech = orig
		self._patchedGetTextInfoSpeech = getTextInfoSpeech
		speechModule.getTextInfoSpeech = getTextInfoSpeech
		self._patched.append((speechModule, "getTextInfoSpeech"))
		if getattr(speech, "getTextInfoSpeech", None) is orig:
			speech.getTextInfoSpeech = getTextInfoSpeech
			self._patched.append((speech, "getTextInfoSpeech"))
		try:
			from speech import sayAll
			handler = sayAll.SayAllHandler
			if handler is not None and getattr(handler, "_getTextInfoSpeech", None) is orig:
				handler._getTextInfoSpeech = getTextInfoSpeech
				self._patched.append((handler, "_getTextInfoSpeech"))
		except Exception:
			log.debugWarning("Nepali Reader: could not hook say all", exc_info=True)

	def _unpatch(self):
		for owner, name in self._patched:
			try:
				if getattr(owner, name, None) is self._patchedGetTextInfoSpeech:
					setattr(owner, name, self._origGetTextInfoSpeech)
			except Exception:
				log.debugWarning("Nepali Reader: could not unhook %s" % name, exc_info=True)
		self._patched = []
		for owner, name, orig, new in getattr(self, "_patched2", []):
			try:
				if getattr(owner, name, None) is new:
					setattr(owner, name, orig)
			except Exception:
				pass
		self._patched2 = []
		if getattr(self, "_speechFilterRegistered", False):
			try:
				import speech
				speech.filter_speechSequence.unregister(self._filterSpeechSequence)
			except Exception:
				pass
			self._speechFilterRegistered = False

	@staticmethod
	def _onGesture(gesture=None, **kwargs):
		# a key is about to be handled: background work (a PDF being read) rests until NVDA is done
		_noteActivity()
		return True

	def _registerKeyWatch(self):
		self._keyWatch = False
		try:
			import inputCore
			dec = getattr(inputCore, "decide_executeGesture", None)
			if dec is not None and hasattr(dec, "register"):
				dec.register(self._onGesture)
				self._keyWatch = True
		except Exception:
			log.debugWarning("Nepali Reader: could not watch keys", exc_info=True)

	def _unregisterKeyWatch(self):
		if getattr(self, "_keyWatch", False):
			try:
				import inputCore
				inputCore.decide_executeGesture.unregister(self._onGesture)
			except Exception:
				pass
			self._keyWatch = False

	def _registerSpeechFilter(self):
		self._speechFilterRegistered = False
		try:
			import speech
			if hasattr(speech, "filter_speechSequence") and hasattr(speech.filter_speechSequence, "register"):
				speech.filter_speechSequence.register(self._filterSpeechSequence)
				self._speechFilterRegistered = True
		except Exception:
			log.debugWarning("Nepali Reader: could not register speechSequence filter", exc_info=True)

	def _filterSpeechSequence(self, speechSequence):
		t0 = time.perf_counter()
		out = self._filterSpeechSequenceInner(speechSequence)
		took = time.perf_counter() - t0
		try:
			from . import problemReporter
			before_s = "".join(x for x in speechSequence if isinstance(x, str))
			after_s = "".join(x for x in out if isinstance(x, str))
			if after_s.strip():
				fg = api.getForegroundObject()
				problemReporter.recordSpoken(
					before_s,
					after_s,
					app=_appName(fg) if fg else "",
					title=getattr(fg, "name", "") if fg else "",
				)
		except Exception:
			pass
		if took > 0.03:
			diag.write("slow speech filter %dms | %r" % (took * 1000, "".join(x for x in speechSequence if isinstance(x, str))[:70]))
		return out

	def _filterSpeechSequenceInner(self, speechSequence):
		"""Ensures repeated table headers, cell navigation headers, object names,
		and selection announcements are converted and spoken with proper language tagging."""
		if not isOn():
			return speechSequence
		_noteActivity()
		c = conf()
		if c["mode"] == "off" and not c["repairUnicode"] and not c["switchLanguage"]:
			return speechSequence
		mode = c["mode"]
		repair = c["repairUnicode"]
		switchLang = c["switchLanguage"]
		if any(type(x).__name__ == "CharacterModeCommand" for x in speechSequence):
			# character by character speech (arrow keys, typing echo) is resolved from the document
			# text itself in _resolveCharacter; English letters must stay English here
			return speechSequence
		ctxEnc = self._inContext()
		defaultEnc = ctxEnc or c["encoding"]
		out = []
		try:
			from speech.commands import LangChangeCommand
		except ImportError:
			LangChangeCommand = None

		for item in speechSequence:
			if not isinstance(item, str):
				out.append(item)
				continue
			if not item or item.isspace():
				out.append(item)
				continue
			# a web address or file path (a PDF's document name is its file URL) is never Preeti
			urlish = "://" in item or bool(_PATHLIKE.match(item)) or bool(_ADDRESS.search(item))
			if urlish and "%" in item:
				item = devanagariRepair.decodeUrlName(item)  # file:///C:/.../%E0%A4%A7... as its name
			if "\u00e0" in item:
				item = devanagariRepair.decodeMojibake(item)  # a Devanagari file name shown as à¤§à¤°...
			text = item
			# If it looks like legacy text (e.g. repeated table headers, cell labels, selection)
			try:
				fg = api.getForegroundObject()
				isPdf = self._isPdfWindow(fg)
			except Exception:
				isPdf = False
			# a PDF whose text is Unicode Nepali: its ":" "," "-" are what they say (":" was read as
			# स्, the Preeti key, in a Unicode act read in Chrome)
			uniPdf = isPdf and not ctxEnc and self._pdfIsUnicode()
			inCtx = bool(ctxEnc or (isPdf and not uniPdf))
			try:
				inCode = _isCodeApp(fg)
			except Exception:
				inCode = False
			if mode != "off" and not urlish and not (inCode and not ctxEnc) and not self._fromDocument(item):
				# a short piece (a table header, a cell) only in a Preeti document or a PDF, and never a
				# plain number or page count ("/14", "100%", "1.5" are what they say); a symbol alone
				# only where Preeti has been seen
				core = text.strip()
				symbolsOnly = bool(core) and not any(ch.isalnum() for ch in core)
				# (punctuation that converted text has as well is never converted again: a Preeti M
				# read as ":" became स् here)
				plainPunct = symbolsOnly and all(ch in ":()/.,-\u2013\u2014?!\u2018\u2019" or ch.isspace() for ch in core)
				if (len(core) <= 4 and inCtx and not _PLAIN_NUMBER.match(core) and not (symbolsOnly and not ctxEnc) and not plainPunct
						and not detector.isEnglishWord(detector._core(text).lower())):
					conv_short = legacyFonts.convert(text.strip(), defaultEnc)
					if conv_short and (devanagariRepair.hasDevanagari(conv_short) or conv_short in (":", "५", "१", "२", "३", "४", "६", "७", "८", "९", "०")):
						if (neLexicon.isLoaded() and neLexicon.isWord(conv_short.strip(".,:;!?()[]{}"))) or any(ch in "!@#$%^&*()+=~`_{}[]\\|/<>?;'-" for ch in text) or conv_short in (":", "५", "१", "२", "३", "४", "६", "७", "८", "९", "०"):
							text = conv_short
				if text == item and not plainPunct and detector.looksLegacy(text, defaultEnc, context=inCtx):
					conv = detector.convertMixed(text, lambda t: legacyFonts.convert(t, defaultEnc) or t, encoding=defaultEnc, context=inCtx)
					if conv != text:
						text = conv
						if len(text.split()) >= 2 and mode == "auto":
							self._setContext(defaultEnc)
			if isPdf:
				# (before the repair, which drops a sign standing alone)
				text = devanagariRepair.visargaAsColon(text)
			if devanagariRepair.hasDevanagari(text) or any(ch in "%M" for ch in text):
				text = devanagariRepair.cleanShuffled(text)
				if repair:
					text = devanagariRepair.repairIn(text, pdf=isPdf, brokenDoc=self._isBrokenDoc())
			if isPdf and "\ufffd" in text:
				# a glyph the viewer could not name (PDF.js shows it as �): nothing to say
				text = text.replace("\ufffd", "")

			if switchLang and LangChangeCommand and devanagariRepair.hasDevanagari(text):
				if any(type(x).__name__ == "CharacterModeCommand" for x in speechSequence):
					out.append(text)
					continue
				isNe = multilangIntegration.isNepaliDevanagari(text)
				targetLang = "ne" if isNe else "hi"
				prevIsLang = bool(out and isinstance(out[-1], LangChangeCommand) and getattr(out[-1], "lang", "") == targetLang)
				if not prevIsLang:
					out.append(LangChangeCommand(targetLang))
					out.append(text)
					out.append(LangChangeCommand(None))
					continue
			out.append(text)
		return out

	def _patchCopyAndSelection(self):
		"""Copying (browse mode Ctrl+C, NVDA's review copy) and speaking a selection
		(Shift+arrows) use the real text too."""
		self._patched2 = []
		plugin = self
		origCopy = textInfos.TextInfo.copyToClipboard

		def copyToClipboard(info, notify=False):
			try:
				if isOn():
					raw = _unwrap(info).text or ""
					text = plugin._plainText(info)
					target = text if (text and text != raw) else raw
					central = plugin._centralText(info)
					if central is not None:
						# the PDF's own text: nothing may "repair" it a second time
						diag.write("copy (pdf) %r -> %r" % (raw[:80], (central or "")[:80]))
						clip = plugin._tableClip(info)
						if clip is not None:
							return _ownCopyRich(clip[0], clip[1], notify)
						if central != raw:
							return _ownCopy(textInfos.convertToCrlf(central), notify)
						return origCopy(_unwrap(info), notify)
					if devanagariRepair.hasDevanagari(target):
						cleaned = devanagariRepair.cleanShuffled(target)
						cleaned = devanagariRepair.repairIn(cleaned, pdf=plugin._isPdfWindow(info.obj), brokenDoc=plugin._isBrokenDoc())
						if cleaned and cleaned != raw:
							return _ownCopy(textInfos.convertToCrlf(cleaned), notify)
					elif text and text != raw:
						return _ownCopy(textInfos.convertToCrlf(text), notify)
			except Exception:
				log.debugWarning("Nepali Reader: copy failed", exc_info=True)
			return origCopy(_unwrap(info), notify)

		textInfos.TextInfo.copyToClipboard = copyToClipboard
		self._patched2.append((textInfos.TextInfo, "copyToClipboard", origCopy, copyToClipboard))

		try:
			from cursorManager import CursorManager
			origCursorCopy = CursorManager.script_copyToClipboard

			def cursorCopyToClipboard(mgr, gesture):
				if isOn():
					try:
						info = mgr.makeTextInfo(textInfos.POSITION_SELECTION)
						if not info.isCollapsed:
							raw = info.text or ""
							text = plugin._plainText(info)
							target = text if (text and text != raw) else raw
							central = plugin._centralText(info)
							if central is not None:
								diag.write("copy (pdf cursor) %r -> %r" % (raw[:80], (central or "")[:80]))
								clip = plugin._tableClip(info)
								if clip is not None:
									_ownCopyRich(clip[0], clip[1], notify=True)
									return
								if central != raw:
									_ownCopy(textInfos.convertToCrlf(central), notify=True)
									return
								return origCursorCopy(mgr, gesture)
							if devanagariRepair.hasDevanagari(target):
								cleaned = devanagariRepair.cleanShuffled(target)
								cleaned = devanagariRepair.repairIn(cleaned, pdf=plugin._isPdfWindow(mgr), brokenDoc=plugin._isBrokenDoc())
								if cleaned and cleaned != raw:
									_ownCopy(textInfos.convertToCrlf(cleaned), notify=True)
									return
							if not text or text == raw:
								c = conf()
								ctxEnc = plugin._inContext()
								defaultEnc = ctxEnc or c["encoding"]
								if c["mode"] != "off" and not plugin._docState().isUnicodeDocument:
									isPdf = plugin._isPdfWindow(mgr)
									conv = detector.convertMixed(raw, lambda t: legacyFonts.convert(t, defaultEnc) or t, encoding=defaultEnc, context=bool(ctxEnc or isPdf))
									if conv and conv != raw:
										text = conv
								if c["repairUnicode"] and text and devanagariRepair.hasDevanagari(text):
									text = devanagariRepair.repairIn(text, pdf=plugin._isPdfWindow(mgr), brokenDoc=plugin._isBrokenDoc())
							if text and text != raw:
								_ownCopy(textInfos.convertToCrlf(text), notify=True)
								return
					except Exception:
						log.debugWarning("Nepali Reader: cursor copy failed", exc_info=True)
				return origCursorCopy(mgr, gesture)

			CursorManager.script_copyToClipboard = cursorCopyToClipboard
			self._patched2.append((CursorManager, "script_copyToClipboard", origCursorCopy, cursorCopyToClipboard))
		except Exception:
			log.debugWarning("Nepali Reader: could not hook CursorManager copy", exc_info=True)

		try:
			origCopyToClip = api.copyToClip

			def copyToClip(text, notify=False):
				try:
					if isOn() and not _OWN_COPY[0] and isinstance(text, str) and text:
						viaIndex = plugin._pdfTextOfString(text)
						if viaIndex is not None:
							text = viaIndex.replace("\r\n", "\n").replace("\n", "\r\n") if "\n" in viaIndex else viaIndex
						elif devanagariRepair.hasDevanagari(text):
							cleaned = devanagariRepair.cleanShuffled(text)
							cleaned = devanagariRepair.repairIn(cleaned, pdf=False, brokenDoc=plugin._isBrokenDoc())
							if cleaned:
								text = cleaned
						elif conf()["mode"] != "off" and plugin._inContext() and detector.looksLegacy(text, plugin._inContext(), context=True):
							# (only in a Preeti document: other add-ons copy all kinds of text)
							enc = plugin._inContext()
							conv = detector.convertMixed(text, lambda t: legacyFonts.convert(t, enc) or t, encoding=enc, context=True)
							if conv:
								text = conv
				except Exception:
					pass
				return origCopyToClip(text, notify=notify)

			api.copyToClip = copyToClip
			self._patched2.append((api, "copyToClip", origCopyToClip, copyToClip))
		except Exception:
			log.debugWarning("Nepali Reader: could not hook api.copyToClip", exc_info=True)

		try:
			import speech
			import speech.speech as speechModule
			origSel = speechModule.speakSelectionChange

			def speakSelectionChange(oldInfo, newInfo, speakSelected=True, speakUnselected=True, generalize=False, priority=None, *args, **kwargs):
				rawOld, rawNew = _unwrap(oldInfo), _unwrap(newInfo)
				if not isOn():
					return origSel(rawOld, rawNew, speakSelected, speakUnselected, generalize, priority, *args, **kwargs)
				# NVDA's own selection speech (selected / unselected / selected instead, a single
				# character spelled), with every piece's text taken from the real text
				try:
					return origSel(_PlainTextInfo(rawOld, plugin), _PlainTextInfo(rawNew, plugin), speakSelected, speakUnselected, generalize, priority, *args, **kwargs)
				except Exception:
					diag.exception("selection speech")
				return origSel(rawOld, rawNew, speakSelected, speakUnselected, generalize, priority, *args, **kwargs)

			speechModule.speakSelectionChange = speakSelectionChange
			self._patched2.append((speechModule, "speakSelectionChange", origSel, speakSelectionChange))
			# (switching off puts back exactly what each module had)
			origSelTop = getattr(speech, "speakSelectionChange", origSel)
			speech.speakSelectionChange = speakSelectionChange
			self._patched2.append((speech, "speakSelectionChange", origSelTop, speakSelectionChange))
		except Exception:
			log.debugWarning("Nepali Reader: could not hook selection speech", exc_info=True)

		try:
			import speech.speech as speechModule
			# "selected ..." when focus comes back to a document that has a selection (switching back
			# to Chrome): NVDA speaks the selection's raw text, not through speakSelectionChange. Every
			# selection message goes through one helper (_getSelectionMessageSpeech in NVDA 2025 and
			# later, speakSelectionMessage before that)
			name = "_getSelectionMessageSpeech" if hasattr(speechModule, "_getSelectionMessageSpeech") else "speakSelectionMessage"
			origMsg = getattr(speechModule, name)

			def selectionMessage(message, text, *args, **kwargs):
				if isOn() and isinstance(text, str):
					try:
						text = plugin._selectionString(text)
					except Exception:
						diag.exception("selection message")
				return origMsg(message, text, *args, **kwargs)

			setattr(speechModule, name, selectionMessage)
			self._patched2.append((speechModule, name, origMsg, selectionMessage))
		except Exception:
			log.debugWarning("Nepali Reader: could not hook selection messages", exc_info=True)

	def _patchWordUnits(self):
		"""Word navigation and word selection (Ctrl+Arrow, Ctrl+Shift+Arrow) step over whole words:
		a PDF word the viewer breaks into pieces (मलु कु ी; Preeti btf{ split at its { key) is one
		word, as the page shows it."""
		plugin = self
		local = threading.local()
		owners = []
		try:
			import textInfos.offsets as tio
			owners.append(tio.OffsetsTextInfo)
		except Exception:
			pass
		try:
			import virtualBuffers
			owners.append(virtualBuffers.VirtualBufferTextInfo)
		except Exception:
			pass

		def make(orig):
			def _getWordOffsets(ti, offset):
				if getattr(local, "busy", False):
					return orig(ti, offset)
				local.busy = True
				try:
					res = orig(ti, offset)
					if not isOn():
						return res
					try:
						new = plugin._realWordOffsets(ti, offset, res)
					except Exception:
						diag.exception("word offsets")
						new = None
					return new if new is not None else res
				finally:
					local.busy = False
			return _getWordOffsets

		for owner in owners:
			orig = owner.__dict__.get("_getWordOffsets")
			if orig is None:
				continue
			new = make(orig)
			setattr(owner, "_getWordOffsets", new)
			self._patched2.append((owner, "_getWordOffsets", orig, new))

		# moving by character (Left / Right Arrow, Shift+Arrow) in a PDF: a space the viewer put
		# inside a word of the PDF is no stop of its own, so the letters said one by one are the
		# word as line reading says it
		charLocal = threading.local()

		def makeChar(orig):
			def _getCharacterOffsets(ti, offset):
				res = orig(ti, offset)
				if getattr(charLocal, "busy", False) or not isOn():
					return res
				charLocal.busy = True
				try:
					new = plugin._realCharOffsets(ti, offset, res, orig)
				except Exception:
					diag.exception("character offsets")
					new = None
				finally:
					charLocal.busy = False
				return new if new is not None else res
			return _getCharacterOffsets

		for owner in owners:
			orig = owner.__dict__.get("_getCharacterOffsets")
			if orig is None:
				continue
			new = makeChar(orig)
			setattr(owner, "_getCharacterOffsets", new)
			self._patched2.append((owner, "_getCharacterOffsets", orig, new))

	# -- tables and headings of a PDF, in the viewer itself -------------------------------

	def _pdfDocIndex(self, ti):
		"""The index (with its tables and headings) of the PDF a browse mode document shows."""
		try:
			obj = getattr(ti, "rootNVDAObject", None)
			if obj is None:
				obj = getattr(getattr(ti, "obj", None), "rootNVDAObject", None)
			if obj is None or not isOn() or not self._isPdfWindow(obj):
				return None
			idx = self._readyIndex(obj)
			if idx is None or not idx.layout:
				return None
			return idx
		except Exception:
			return None

	def _storyMap(self, ti):
		info = ti.makeTextInfo(textInfos.POSITION_FIRST)
		length = info._getStoryLength()
		cache = getattr(self, "_story", None)
		if cache is None or cache[0]() is not ti or cache[1].length != length:
			import weakref
			try:
				ref = weakref.ref(ti)  # (a closed document is not kept alive by the add-on)
			except TypeError:
				ref = lambda ti=ti: ti
			cache = (ref, _StoryMap(info))
			self._story = cache
			self._navPlaces = {}
		return cache[1]

	def _pdfCellAt(self, ti, info):
		"""(index, table number, cell number) of the cell at a position, or None."""
		idx = self._pdfDocIndex(ti)
		if idx is None or not idx.layout.get("tables"):
			return None
		try:
			one = info.copy()
			one.collapse()
			one.expand(textInfos.UNIT_CHARACTER)
			ids = self._pieceWords(one, idx)
		except Exception:
			return None
		cells = pdfLayout._layoutCache(idx)[1]
		for i in ids or ():
			if i in cells:
				return (idx, cells[i][0], cells[i][1])
		return None

	def _pdfCellInfo(self, ti, idx, tableNo, cellNo, startPos=None, at=None):
		"""The text of a cell in the viewer's document (from its first word to its last), found
		nearest to startPos, or at a known letter `at` of the story map."""
		import textInfos.offsets
		c = idx.layout["tables"][tableNo]["cells"][cellNo]
		if not c[5]:
			raise LookupError
		ids = sorted(c[5])
		sm = self._storyMap(ti)
		near = None
		if startPos is not None and hasattr(startPos, "_startOffset"):
			near = sm.at(startPos._startOffset)
		p = -1 if at is None else at
		for nd in (pdfLayout.needles(idx, ids[0]) if p < 0 else ()):
			p = sm.find(nd, near=near)
			if p >= 0:
				break
		if p < 0:
			raise LookupError
		whole = "".join(idx.words[i][3] for i in ids).translate(pdfText._NORM)
		real = "".join(pdfText.keyOf(idx.words[i][0] or idx.words[i][3]) for i in ids).translate(pdfText._NORM)
		end = -1
		for full in (whole, real):
			if full and sm.norm.startswith(full, p):
				end = p + len(full)
				break
		if end < 0:
			for nd in (idx.words[ids[-1]][3].translate(pdfText._NORM), pdfText.matchKey(idx.words[ids[-1]][0] or "")):
				q = sm.find(nd, after=p) if nd else -1
				if 0 <= q < p + 4000:
					end = q + len(nd)
					break
		if end < 0:
			end = p + 1
		return ti.makeTextInfo(textInfos.offsets.Offsets(sm.enc(p), sm.enc(end - 1) + 1))

	def _pdfQuickNav(self, ti, gen, itemType, direction, pos, orig=None):
		"""NVDA's quick navigation to tables and headings (T, H, 1 to 6), and its elements list:
		the viewer's own first; when the document has none, the PDF's tables and the headings its tags name."""
		got = False
		for item in gen:
			got = True
			yield item
		if got or direction not in ("next", "previous"):
			return

		# If the viewer document already provides native nodes of this type,
		# do not synthesize items across unloaded page chunks (which lands in sidebar thumbnails).
		if pos is not None and orig is not None:
			try:
				first_check = orig(ti, itemType, "next", None)
				if next(first_check, None) is not None:
					return
			except Exception:
				pass

		idx = self._pdfDocIndex(ti)
		if idx is None:
			return
		try:
			import browseMode
			import textInfos.offsets
			kind = "table" if itemType == "table" else "heading"
			level = int(itemType[7:]) if kind == "heading" and itemType[7:].isdigit() else None
			found = pdfLayout.targets(idx, kind, level)
			if not found:
				return
			sm = self._storyMap(ti)
			cache = self.__dict__.setdefault("_navPlaces", {})
			ckey = (id(idx.layout), kind, level)
			places = cache.get(ckey)
			if places is None:
				# where each one is in the viewer's text, in document order (found once)
				places = []
				after = 0
				for w, extra in found:
					p = -1
					for nd in pdfLayout.needles(idx, w):
						p = sm.find(nd, after=after)
						if p >= 0:
							break
					if p >= 0:
						places.append((p, w, extra))
						after = p + 1
				cache[ckey] = places
			plugin = self

			class _Item(browseMode.TextInfoQuickNavItem):
				@property
				def label(item):
					# (NVDA's elements list: the real text, not the viewer's)
					try:
						got = plugin._centralText(item.textInfo)
						if got and got.strip():
							return got.strip()
					except Exception:
						pass
					return super().label
			if pos is not None and hasattr(pos, "_startOffset"):
				cur = sm.at(pos._startOffset)
			else:
				cur = -1 if direction == "next" else len(sm.norm) + 1
			seq = [x for x in places if x[0] > cur] if direction == "next" else [x for x in reversed(places) if x[0] < cur]
			for p, w, extra in seq:
				if kind == "table":
					info = self._pdfCellInfo(ti, idx, extra[0], extra[1], at=p)
				else:
					info = ti.makeTextInfo(textInfos.offsets.Offsets(sm.enc(p), sm.enc(p)))
					info.expand(textInfos.UNIT_LINE)
				txt = (info.text or "").lower()
				if "thumbnail" in txt:
					continue
				try:
					obj = getattr(info, "NVDAObjectAtStart", None)
					if obj:
						name = (getattr(obj, "name", "") or "").lower()
						if "thumbnail" in name:
							continue
						import controlTypes
						btn = getattr(controlTypes, "ROLE_BUTTON", None)
						if btn is not None and getattr(obj, "role", None) == btn:
							continue
				except Exception:
					pass
				yield _Item(itemType, ti, info)
		except Exception:
			diag.exception("pdf quick navigation")

	def _patchTableNavigation(self):
		"""NVDA's table keys (Ctrl+Alt+arrows) and quick navigation (T, H) in a PDF in Chrome or
		Edge, for the tables and headings the add-on knows: NVDA's own commands, given the cells
		NVDA cannot see in the viewer. Any table the viewer itself has is NVDA's as before."""
		import virtualBuffers
		import documentBase
		VB = virtualBuffers.VirtualBuffer
		plugin = self
		TableCell = getattr(documentBase, "_TableCell", None)
		BASE = pdfLayout.TABLE_ID_BASE

		def ours(tid):
			return isinstance(tid, int) and BASE <= tid < BASE + 100000

		def mkCell(attrs):
			v = (attrs["table-id"], attrs["table-rownumber"], attrs["table-columnnumber"], attrs["table-rowsspanned"], attrs["table-columnsspanned"])
			return TableCell(*v) if TableCell is not None else v

		classes = [VB]
		try:
			from virtualBuffers import gecko_ia2  # Chrome, Edge, Brave, Firefox
			classes.append(gecko_ia2.Gecko_ia2)
		except Exception:
			pass

		tableDocClasses = list(classes)
		try:
			if hasattr(documentBase, "DocumentWithTableNavigation"):
				tableDocClasses.append(documentBase.DocumentWithTableNavigation)
		except Exception:
			pass


		def patchList(clsList, name, make):
			for cls in clsList:
				orig = cls.__dict__.get(name) if cls is not VB else getattr(cls, name, None)
				if orig is None:
					continue
				new = make(orig)
				setattr(cls, name, new)
				self._patched2.append((cls, name, orig, new))

		def patch(name, make):
			patchList(classes, name, make)

		def coords(orig):
			def _getTableCellCoords(self, info, *a, **k):
				try:
					cell = orig(self, info, *a, **k)
					if plugin._isPdfWindow(getattr(self, "rootNVDAObject", None) or self):
						try:
							nr, nc = self._getTableDimensions(info)
							if nc <= 1:
								raise LookupError
							if nr >= 2:
								tid = getattr(cell, "tableID", cell[0] if isinstance(cell, (list, tuple)) else 0)
								if not plugin._isViewerTableReal(self, info, tid, nr, nc):
									raise LookupError
						except LookupError:
							raise
						except Exception:
							pass
					return cell
				except LookupError:
					try:
						got = plugin._pdfCellAt(self, info)
						cell = mkCell(pdfLayout.cellAttrs(*got)[1]) if got is not None else None
					except Exception:
						diag.exception("pdf table cell coords")
						cell = None
					if cell is None:
						raise
					return cell
			return _getTableCellCoords

		def dims(orig):
			def _getTableDimensions(self, info, *a, **k):
				try:
					return orig(self, info, *a, **k)
				except LookupError:
					try:
						got = plugin._pdfCellAt(self, info)
					except Exception:
						got = None
					if got is None:
						raise
					t = got[0].layout["tables"][got[1]]
					return (t["nr"], t["nc"])
			return _getTableDimensions

		def cellAt(orig):
			def _getTableCellAt(self, tableID, startPos, row, column):
				if not ours(tableID):
					return orig(self, tableID, startPos, row, column)
				idx = plugin._pdfDocIndex(self)
				tn = tableID - BASE
				if idx is None or tn >= len(idx.layout.get("tables") or ()):
					raise LookupError
				ci = pdfLayout.cellCovering(idx, tn, row, column)
				if ci is None:
					raise LookupError
				try:
					return plugin._pdfCellInfo(self, idx, tn, ci, startPos)
				except LookupError:
					raise
				except Exception:
					diag.exception("pdf table cell")
					raise LookupError
			return _getTableCellAt

		def cellFields(cell):
			# NVDA's _TableCell (a dataclass; a tuple in old versions)
			if hasattr(cell, "tableID"):
				return cell.tableID, cell.row, cell.col, cell.rowSpan, cell.colSpan
			return tuple(cell[:5])

		def nearest(orig):
			def _getNearestTableCell(self, *args, **kw):
				try:
					if len(args) == 4 and not kw:
						startPos, cell, movement, axis = args
						tableID, row, col, rowSpan, colSpan = cellFields(cell)
					elif len(args) >= 8:
						tableID, startPos, row, col, rowSpan, colSpan, movement, axis = args[:8]
					else:
						tableID = None
				except Exception:
					tableID = None
				if not ours(tableID):
					return orig(self, *args, **kw)
				idx = plugin._pdfDocIndex(self)
				tn = tableID - BASE
				if idx is None or tn >= len(idx.layout.get("tables") or ()):
					raise LookupError
				t = idx.layout["tables"][tn]
				destRow, destCol = row, col
				if axis == "row":
					destRow += rowSpan if movement == "next" else -1
				else:
					destCol += colSpan if movement == "next" else -1
				# (cells with no text cannot be moved to: they are passed over, up to the table's edge)
				while 1 <= destRow <= t["nr"] and 1 <= destCol <= t["nc"]:
					try:
						return self._getTableCellAt(tableID, startPos, destRow, destCol)
					except LookupError:
						pass
					if axis == "row":
						destRow += 1 if movement == "next" else -1
					else:
						destCol += 1 if movement == "next" else -1
				raise LookupError
			return _getNearestTableCell

		def _setSelection(target, pos):
			if hasattr(target, "setSelection"):
				try:
					target.setSelection(pos)
					return
				except Exception:
					pass
			try:
				target.selection = pos
			except Exception:
				pass

		def tableMove(orig):
			def _tableMovementScriptHelper(self, movement, axis):
				if not isOn():
					return orig(self, movement, axis)
				isPdf = plugin._isPdfWindow(getattr(self, "rootNVDAObject", None) or self)
				if not isPdf:
					return orig(self, movement, axis)
				try:
					curSel = self.selection
					cell = self._getTableCellCoords(curSel)
				except Exception:
					return orig(self, movement, axis)
				try:
					destInfo = self._getNearestTableCell(curSel, cell, movement, axis)
				except LookupError:
					try:
						tones.beep(220, 40)
					except Exception:
						pass
					return
				except Exception:
					return orig(self, movement, axis)
				if destInfo is not None:
					caret = destInfo.copy()
					caret.collapse()
					_setSelection(self, caret)
					newCell = None
					try:
						newCell = self._getTableCellCoords(caret)
					except Exception:
						pass
					curRow = getattr(cell, "row", cell[1] if isinstance(cell, (list, tuple)) else None)
					curCol = getattr(cell, "col", cell[2] if isinstance(cell, (list, tuple)) else None)
					newRow = getattr(newCell, "row", newCell[1] if isinstance(newCell, (list, tuple)) else None) if newCell else None
					newCol = getattr(newCell, "col", newCell[2] if isinstance(newCell, (list, tuple)) else None) if newCell else None
					tableID = getattr(cell, "tableID", cell[0] if isinstance(cell, (list, tuple)) else None)
					prevCoord = (curRow, curCol) if curRow is not None and curCol is not None else None
					newCoord = (newRow, newCol) if newRow is not None and newCol is not None else prevCoord
					plugin._speakTableCell(self, destInfo, prevCoord=prevCoord, newCoord=newCoord,
					                       enteredTable=False, tableID=tableID)
					return
				return orig(self, movement, axis)
			return _tableMovementScriptHelper

		def moveLine(direction):
			def helper(orig):
				def script_moveByLine(self, gesture):
					if not isOn():
						return orig(self, gesture)
					isPdf = plugin._isPdfWindow(getattr(self, "rootNVDAObject", None) or self)
					if not isPdf:
						return orig(self, gesture)
					return plugin._handlePdfLineMove(self, gesture, direction, orig)
				return script_moveByLine
			return helper

		def layoutTable(orig):
			def isNVDAObjectPartOfLayoutTable(self, obj):
				if isOn() and plugin._isPdfWindow(getattr(self, "rootNVDAObject", None) or self):
					try:
						cc = getattr(obj, "tableColumnCount", None)
						if cc is not None:
							return cc <= 1
					except Exception:
						pass
					return False
				return orig(self, obj)
			return isNVDAObjectPartOfLayoutTable

		def nodes(orig):
			def _iterNodesByType(self, itemType, direction="next", pos=None):
				gen = orig(self, itemType, direction, pos)
				if itemType != "table" and not str(itemType).startswith("heading"):
					return gen
				return plugin._pdfQuickNav(self, gen, itemType, direction, pos, orig=orig)
			return _iterNodesByType

		patch("_getTableCellCoords", coords)
		patch("_getTableDimensions", dims)
		patch("_getTableCellAt", cellAt)
		patch("_getNearestTableCell", nearest)
		patch("isNVDAObjectPartOfLayoutTable", layoutTable)
		patch("_tableNav", tableMove)
		patchList(tableDocClasses, "_tableMovementScriptHelper", tableMove)
		patch("script_moveByLine_forward", moveLine(1))
		patch("script_moveByLine_back", moveLine(-1))
		patch("_iterNodesByType", nodes)

		local = threading.local()
		try:
			vbTI = virtualBuffers.VirtualBufferTextInfo
			origLine = getattr(vbTI, "_getLineOffsets", None)
			if origLine is not None:
				def makeLine(orig):
					def _getLineOffsets(self, offset):
						if getattr(local, "busy_line", False) or not isOn():
							return orig(self, offset)
						local.busy_line = True
						try:
							res = orig(self, offset)
							obj = getattr(self, "obj", None)
							rootObj = getattr(obj, "rootNVDAObject", None)
							if not plugin._isPdfWindow(obj) and not plugin._isPdfWindow(rootObj):
								return res
							page = plugin._pdfPageLine(self, offset)
							if page is not None:
								res = page
							joined = plugin._pdfJoinedLine(self, res)
							if joined is not None:
								res = joined
							new = plugin._pdfCellLineOffsets(self, offset, res)
							return new if new is not None else res
						except Exception:
							diag.exception("line offsets")
							return orig(self, offset)
						finally:
							local.busy_line = False
					return _getLineOffsets
				newLine = makeLine(origLine)
				setattr(vbTI, "_getLineOffsets", newLine)
				self._patched2.append((vbTI, "_getLineOffsets", origLine, newLine))
		except Exception:
			diag.exception("patch line offsets")

	@staticmethod
	def _setSelection(target, pos):
		if hasattr(target, "setSelection"):
			try:
				target.setSelection(pos)
				return
			except Exception:
				pass
		try:
			target.selection = pos
		except Exception:
			pass

	def _cellLineInfos(self, obj, cellInfo):
		"""Returns a list of TextInfo objects, each covering one line of the cell."""
		lines = []
		try:
			cellStart = getattr(cellInfo, "_startOffset", None)
			cellEnd = getattr(cellInfo, "_endOffset", None)
			raw = cellInfo.text or ""

			# 1. Newline-separated lines in raw text (only if multiple lines exist)
			if raw.strip().count("\n") >= 1:
				cStart = cellStart if cellStart is not None else 0
				idx = 0
				for part in raw.splitlines(True):
					p_len = len(part)
					if p_len > 0 and part.strip():
						seg = cellInfo.copy()
						if cellStart is not None and cellEnd is not None:
							seg._startOffset = cStart + idx
							seg._endOffset = cStart + idx + p_len
						lines.append(seg)
					idx += p_len
				if lines:
					return lines

			# 2. Virtual buffer UNIT_LINE expansion within cell
			if cellStart is not None and cellEnd is not None and cellEnd > cellStart:
				pos = cellStart
				seen = set()
				for _ in range(100):
					if pos >= cellEnd:
						break
					probe = cellInfo.copy()
					probe._startOffset = pos
					probe._endOffset = min(pos + 1, cellEnd)
					probe.expand(textInfos.UNIT_LINE)

					st = getattr(probe, "_startOffset", pos)
					en = getattr(probe, "_endOffset", pos + 1)
					st = max(cellStart, st)
					en = min(cellEnd, en)

					if st < en and (st, en) not in seen:
						seen.add((st, en))
						seg = cellInfo.copy()
						seg._startOffset = st
						seg._endOffset = en
						if (seg.text or "").strip():
							lines.append(seg)
						pos = max(en, getattr(probe, "_endOffset", en))
					else:
						pos += 1
					if pos <= st:
						pos = st + 1
				if len(lines) > 1:
					return lines
		except Exception:
			pass

		return [cellInfo.copy()]

	def _getConvertedFields(self, info):
		if info is None:
			return []
		if hasattr(self, "_convertFields"):
			try:
				return self._convertFields(info, None) or []
			except Exception:
				pass
		if hasattr(info, "getTextWithFields"):
			try:
				return info.getTextWithFields() or []
			except Exception:
				pass
		return []

	def _hasCellCoords(self, info):
		if info is not None and hasattr(info, "getTextWithFields"):
			try:
				for f in info.getTextWithFields():
					if isinstance(f, textInfos.FieldCommand) and f.command == "controlStart" and f.field:
						if f.field.get("table-rownumber") is not None or f.field.get("table-columnnumber") is not None:
							return True
			except Exception:
				pass
		for f in self._getConvertedFields(info):
			if isinstance(f, textInfos.FieldCommand) and f.command == "controlStart" and f.field:
				if f.field.get("table-rownumber") is not None or f.field.get("table-columnnumber") is not None:
					return True
		return False

	def _hasColumnHeader(self, info):
		if info is not None and hasattr(info, "getTextWithFields"):
			try:
				for f in info.getTextWithFields():
					if isinstance(f, textInfos.FieldCommand) and f.command == "controlStart" and f.field:
						if f.field.get("table-columnheadertext"):
							return True
			except Exception:
				pass
		for f in self._getConvertedFields(info):
			if isinstance(f, textInfos.FieldCommand) and f.command == "controlStart" and f.field:
				if f.field.get("table-columnheadertext"):
					return True
		return False

	def _hasRowHeader(self, info):
		if info is not None and hasattr(info, "getTextWithFields"):
			try:
				for f in info.getTextWithFields():
					if isinstance(f, textInfos.FieldCommand) and f.command == "controlStart" and f.field:
						if f.field.get("table-rowheadertext"):
							return True
			except Exception:
				pass
		for f in self._getConvertedFields(info):
			if isinstance(f, textInfos.FieldCommand) and f.command == "controlStart" and f.field:
				if f.field.get("table-rowheadertext"):
					return True
		return False

	def _hasTableRole(self, info):
		import controlTypes
		roles = _structureRoles() or {}
		tableRoles = {roles.get("table"), "table"} - {None}
		if hasattr(controlTypes, "Role") and hasattr(controlTypes.Role, "TABLE"):
			tableRoles.add(controlTypes.Role.TABLE)
		if info is not None and hasattr(info, "getTextWithFields"):
			try:
				for f in info.getTextWithFields():
					if isinstance(f, textInfos.FieldCommand) and f.command == "controlStart" and f.field:
						if f.field.get("role") in tableRoles:
							return True
			except Exception:
				pass
		for f in self._getConvertedFields(info):
			if isinstance(f, textInfos.FieldCommand) and f.command == "controlStart" and f.field:
				if f.field.get("role") in tableRoles:
					return True
		return False

	def _getColumnHeaderForCell(self, obj, cellInfo, tableID, row, col):
		if not conf().get("announceTableHeaders", True):
			return ""
		if cellInfo is not None and hasattr(cellInfo, "getTextWithFields"):
			try:
				for f in cellInfo.getTextWithFields():
					if isinstance(f, textInfos.FieldCommand) and f.command == "controlStart" and f.field:
						ht = f.field.get("table-columnheadertext")
						if ht:
							return str(ht).strip()
			except Exception:
				pass

		try:
			idx = self._readyIndex(getattr(obj, "rootNVDAObject", None) or obj)
			if idx is not None and getattr(idx, "layout", None) and idx.layout.get("tables"):
				tables = idx.layout["tables"]
				target_ti = None
				if tableID is not None and isinstance(tableID, int) and pdfLayout.TABLE_ID_BASE <= tableID < pdfLayout.TABLE_ID_BASE + len(tables):
					target_ti = tableID - pdfLayout.TABLE_ID_BASE
				elif cellInfo is not None:
					c_ids = self._pieceWords(cellInfo, idx)
					cells_map = pdfLayout.cellIndex(idx.layout)
					for ci_id in c_ids or ():
						if ci_id in cells_map:
							target_ti = cells_map[ci_id][0]
							break
				candidate_tables = [(target_ti, tables[target_ti])] if (target_ti is not None and 0 <= target_ti < len(tables)) else enumerate(tables)
				for ti, t in candidate_tables:
					cells = t.get("cells", [])
					r0, c0 = row - 1, col - 1
					for ci, c in enumerate(cells):
						if c[0] <= r0 < c[0] + c[2] and c[1] <= c0 < c[1] + c[3]:
							_t_attrs, c_attrs = pdfLayout.cellAttrs(idx, ti, ci)
							ht = c_attrs.get("table-columnheadertext")
							if ht:
								return str(ht).strip()
		except Exception:
			pass

		if row > 1 and hasattr(obj, "_getTableCellAt"):
			curSel = getattr(obj, "selection", None)
			try:
				h1 = obj._getTableCellAt(tableID, curSel, 1, col)
				t1 = " ".join((h1.text or "").split()) if h1 else ""
				if row > 2:
					try:
						h2 = obj._getTableCellAt(tableID, curSel, 2, col)
						t2 = " ".join((h2.text or "").split()) if h2 else ""
						if t1 and t2 and t1 != t2:
							return f"{t1} {t2}"
					except Exception:
						pass
				if t1:
					return t1
			except Exception:
				pass

		return ""

	def _getRowHeaderForCell(self, obj, cellInfo, tableID, row, col):
		if not conf().get("announceTableHeaders", True):
			return ""
		if cellInfo is not None and hasattr(cellInfo, "getTextWithFields"):
			try:
				for f in cellInfo.getTextWithFields():
					if isinstance(f, textInfos.FieldCommand) and f.command == "controlStart" and f.field:
						ht = f.field.get("table-rowheadertext")
						if ht:
							return str(ht).strip()
			except Exception:
				pass

		try:
			idx = self._readyIndex(getattr(obj, "rootNVDAObject", None) or obj)
			if idx is not None and getattr(idx, "layout", None) and idx.layout.get("tables"):
				tables = idx.layout["tables"]
				target_ti = None
				if tableID is not None and isinstance(tableID, int) and pdfLayout.TABLE_ID_BASE <= tableID < pdfLayout.TABLE_ID_BASE + len(tables):
					target_ti = tableID - pdfLayout.TABLE_ID_BASE
				elif cellInfo is not None:
					c_ids = self._pieceWords(cellInfo, idx)
					cells_map = pdfLayout.cellIndex(idx.layout)
					for ci_id in c_ids or ():
						if ci_id in cells_map:
							target_ti = cells_map[ci_id][0]
							break
				candidate_tables = [(target_ti, tables[target_ti])] if (target_ti is not None and 0 <= target_ti < len(tables)) else enumerate(tables)
				for ti, t in candidate_tables:
					cells = t.get("cells", [])
					r0, c0 = row - 1, col - 1
					for ci, c in enumerate(cells):
						if c[0] <= r0 < c[0] + c[2] and c[1] <= c0 < c[1] + c[3]:
							_t_attrs, c_attrs = pdfLayout.cellAttrs(idx, ti, ci)
							ht = c_attrs.get("table-rowheadertext")
							if ht:
								return str(ht).strip()
		except Exception:
			pass

		if col > 1 and hasattr(obj, "_getTableCellAt"):
			curSel = getattr(obj, "selection", None)
			try:
				h1 = obj._getTableCellAt(tableID, curSel, row, 1)
				t1 = " ".join((h1.text or "").split()) if h1 else ""
				if t1:
					return t1
			except Exception:
				pass

		return ""

	def _speakTableCell(self, obj, destInfo, prevCoord, newCoord, enteredTable=False, numRows=None, numCols=None, tableID=None):
		import speech
		import controlTypes

		parts = []
		hasTable = self._hasTableRole(destInfo)
		hasCoords = self._hasCellCoords(destInfo)
		hasHeader = self._hasColumnHeader(destInfo)
		hasRowHeader = self._hasRowHeader(destInfo)
		newRow = newCoord[0] if newCoord else None
		newCol = newCoord[1] if newCoord else None
		prevRow = prevCoord[0] if prevCoord else None
		prevCol = prevCoord[1] if prevCoord else None

		if enteredTable:
			if numRows and numCols and numCols >= 2 and not hasTable:
				# Translators: message when entering table
				parts.append(_("table with %s rows and %s columns") % (numRows, numCols))
			if not hasCoords and newRow is not None and newCol is not None:
				parts.append(_("row %s") % newRow)
				parts.append(_("column %s") % newCol)
		elif not hasCoords and newRow is not None and newCol is not None:
			rowChanged = (prevRow is None or prevRow != newRow)
			colChanged = (prevCol is None or prevCol != newCol)
			if rowChanged and colChanged:
				parts.append(_("row %s") % newRow)
				parts.append(_("column %s") % newCol)
			elif rowChanged:
				parts.append(_("row %s") % newRow)
			elif colChanged:
				parts.append(_("column %s") % newCol)

		if conf().get("announceTableHeaders", True) and newRow is not None and newCol is not None:
			rowChanged = (prevRow is None or prevRow != newRow)
			colChanged = (prevCol is None or prevCol != newCol)
			if (colChanged or enteredTable) and newRow > 1 and not hasHeader:
				ch = self._getColumnHeaderForCell(obj, destInfo, tableID, newRow, newCol)
				if ch:
					parts.append(ch)
			if (rowChanged or enteredTable) and newCol > 1 and not hasRowHeader:
				rh = self._getRowHeaderForCell(obj, destInfo, tableID, newRow, newCol)
				if rh:
					parts.append(rh)

		speech.cancelSpeech()
		if parts:
			speech.speakMessage(" ".join(parts))

		reason = getattr(getattr(controlTypes, "OutputReason", None), "CARET", None)
		k = {"reason": reason} if reason is not None else {}
		speech.speakTextInfo(destInfo, **k)

	def _probeTableEntry(self, obj, curSel, direction):
		try:
			if direction == 1:
				cand = curSel.copy()
				cand.expand(textInfos.UNIT_LINE)
				cand.collapse(end=True)
				candCell, candNr, candNc = None, 0, 0
				try:
					candCell = obj._getTableCellCoords(cand)
					candNr, candNc = obj._getTableDimensions(cand)
				except Exception:
					pass
				if candCell is None or candNc < 2:
					cand2 = cand.copy()
					if cand2.move(textInfos.UNIT_CHARACTER, 1):
						try:
							candCell = obj._getTableCellCoords(cand2)
							candNr, candNc = obj._getTableDimensions(cand2)
						except Exception:
							pass
				if candCell is None or candNc < 2:
					cand3 = curSel.copy()
					if cand3.move(textInfos.UNIT_LINE, 1):
						try:
							candCell = obj._getTableCellCoords(cand3)
							candNr, candNc = obj._getTableDimensions(cand3)
						except Exception:
							pass
				if candCell is not None and candNc >= 2:
					tId = getattr(candCell, "tableID", candCell[0] if isinstance(candCell, (list, tuple)) else 0)
					if candNr >= 2 and not self._isViewerTableReal(obj, cand, tId, candNr, candNc):
						candCell = None
					else:
						try:
							firstCell = obj._getTableCellAt(tId, curSel, 1, 1)
						except LookupError:
							firstCell = None
						if firstCell is not None:
							lines = self._cellLineInfos(obj, firstCell)
							if lines:
								return (lines[0], (1, 1), tId, candNr, candNc)

			elif direction == -1:
				cand = curSel.copy()
				cand.expand(textInfos.UNIT_LINE)
				cand.collapse(end=False)
				candCell, candNr, candNc = None, 0, 0
				cand2 = cand.copy()
				if cand2.move(textInfos.UNIT_CHARACTER, -1):
					try:
						candCell = obj._getTableCellCoords(cand2)
						candNr, candNc = obj._getTableDimensions(cand2)
					except Exception:
						pass
				if candCell is None or candNc < 2:
					cand3 = curSel.copy()
					if cand3.move(textInfos.UNIT_LINE, -1):
						try:
							candCell = obj._getTableCellCoords(cand3)
							candNr, candNc = obj._getTableDimensions(cand3)
						except Exception:
							pass
				if candCell is not None and candNc >= 2:
					tId = getattr(candCell, "tableID", candCell[0] if isinstance(candCell, (list, tuple)) else 0)
					if candNr >= 2 and not self._isViewerTableReal(obj, cand, tId, candNr, candNc):
						candCell = None
					else:
						try:
							lastCell = obj._getTableCellAt(tId, curSel, candNr, candNc)
						except LookupError:
							lastCell = None
						if lastCell is not None:
							lines = self._cellLineInfos(obj, lastCell)
							if lines:
								return (lines[-1], (candNr, candNc), tId, candNr, candNc)
		except Exception:
			diag.exception("probe table entry")
		return None

	def _handlePdfLineMove(self, obj, gesture, direction, orig):
		try:
			curSel = getattr(obj, "selection", None)
			if curSel is None:
				return orig(obj, gesture)
			cell = None
			nr, nc = 0, 0
			try:
				cell = obj._getTableCellCoords(curSel)
				nr, nc = obj._getTableDimensions(curSel)
			except Exception:
				cell = None
				nr, nc = 0, 0

			# If outside table (or in nc <= 1 card stack), probe if moving in this direction enters a table
			if cell is None or nc < 2:
				entryInfo = self._probeTableEntry(obj, curSel, direction)
				if entryInfo is not None:
					destLine, newCoord, tId, tNr, tNc = entryInfo
					caret = destLine.copy()
					caret.collapse()
					self._setSelection(obj, caret)
					self._speakTableCell(obj, destLine, prevCoord=None, newCoord=newCoord,
					                     enteredTable=True, numRows=tNr, numCols=tNc, tableID=tId)
					return
				return orig(obj, gesture)

			if hasattr(cell, "tableID"):
				tableID, curRow, curCol = cell.tableID, cell.row, cell.col
			else:
				tableID, curRow, curCol = cell[0], cell[1], cell[2]
			curStart = getattr(curSel, "_startOffset", None)

			# Retrieve the lines of the current cell
			try:
				curCellInfo = obj._getTableCellAt(tableID, curSel, curRow, curCol)
			except LookupError:
				curCellInfo = None

			curLines = self._cellLineInfos(obj, curCellInfo) if curCellInfo is not None else []
			curLineIdx = 0
			if curStart is not None and len(curLines) > 1:
				for i, l in enumerate(curLines):
					lStart = getattr(l, "_startOffset", None)
					lEnd = getattr(l, "_endOffset", None)
					if lStart is not None and lEnd is not None:
						if lStart <= curStart < lEnd:
							curLineIdx = i
							break
						elif curStart >= lEnd:
							curLineIdx = i
			elif curStart is None and len(curLines) > 1:
				for i, l in enumerate(curLines):
					if curSel.compareEndPoints(l, "startToStart") >= 0:
						curLineIdx = i

			curCellStart = getattr(curCellInfo, "_startOffset", None) if curCellInfo is not None else None

			if direction == 1:
				# 1. If current column has another line, step down to it!
				if curLineIdx + 1 < len(curLines):
					destLine = curLines[curLineIdx + 1]
					caret = destLine.copy()
					caret.collapse()
					self._setSelection(obj, caret)
					self._speakTableCell(obj, destLine, prevCoord=(curRow, curCol), newCoord=(curRow, curCol),
					                     enteredTable=False, tableID=tableID)
					return

				# 2. Reached the end of current column: find next column in chronological order
				destInfo = None
				r = curRow
				c = curCol + 1
				destCoord = None
				while r <= nr:
					while c <= nc:
						try:
							cand = obj._getTableCellAt(tableID, curSel, r, c)
							if cand is not None:
								candStart = getattr(cand, "_startOffset", None)
								if candStart is not None and curCellStart is not None and candStart == curCellStart:
									pass
								else:
									destInfo = cand
									destCoord = (r, c)
									break
						except LookupError:
							pass
						c += 1
					if destInfo is not None:
						break
					r += 1
					c = 1

				if destInfo is not None:
					candLines = self._cellLineInfos(obj, destInfo)
					destLine = candLines[0]
					caret = destLine.copy()
					caret.collapse()
					self._setSelection(obj, caret)
					self._speakTableCell(obj, destLine, prevCoord=(curRow, curCol), newCoord=destCoord,
					                     enteredTable=False, tableID=tableID)
					return
				else:
					# Reached end of table: let orig continue naturally to following line
					return orig(obj, gesture)

			elif direction == -1:
				# 1. If current column has a previous line, step up to it!
				if curLineIdx - 1 >= 0:
					destLine = curLines[curLineIdx - 1]
					caret = destLine.copy()
					caret.collapse()
					self._setSelection(obj, caret)
					self._speakTableCell(obj, destLine, prevCoord=(curRow, curCol), newCoord=(curRow, curCol),
					                     enteredTable=False, tableID=tableID)
					return

				# 2. At line 0 of current column: find previous column in chronological order
				destInfo = None
				r = curRow
				c = curCol - 1
				destCoord = None
				while r >= 1:
					while c >= 1:
						try:
							cand = obj._getTableCellAt(tableID, curSel, r, c)
							if cand is not None:
								candStart = getattr(cand, "_startOffset", None)
								if candStart is not None and curCellStart is not None and candStart == curCellStart:
									pass
								else:
									destInfo = cand
									destCoord = (r, c)
									break
						except LookupError:
							pass
						c -= 1
					if destInfo is not None:
						break
					r -= 1
					c = nc

				if destInfo is not None:
					candLines = self._cellLineInfos(obj, destInfo)
					destLine = candLines[-1]  # Land on the LAST line of the previous column
					caret = destLine.copy()
					caret.collapse()
					self._setSelection(obj, caret)
					self._speakTableCell(obj, destLine, prevCoord=(curRow, curCol), newCoord=destCoord,
					                     enteredTable=False, tableID=tableID)
					return
				else:
					# Reached start of table: let orig continue naturally to preceding line
					return orig(obj, gesture)

			# Outside table (or in nc <= 1 card stack): move natively without skipping
			return orig(obj, gesture)
		except Exception:
			diag.exception("pdf line move")
			return orig(obj, gesture)

	_BLOCK_ROLES = frozenset(("heading", "paragraph", "region", "landmark", "statusbar", "status"))

	def _pdfPageLine(self, ti, offset):
		"""(start, end) of the line at offset as the page shows it, or None (NVDA's own line then).
		Chrome gives NVDA a PDF's text as runs that do not all end with a line break: the last line
		of a page, the next page and its heading ran on as one line, and NVDA's wrap at its maximum
		line length then put the first word of a heading at the end of the line before it. A line
		here ends at a line break and where a page, heading or paragraph begins or ends; a longer
		line is wrapped at NVDA's maximum line length, as NVDA does."""
		try:
			total = ti._getStoryLength()
			if total <= 0 or not 0 <= offset < total:
				return None
			w0 = max(0, offset - 600)
			w1 = min(total, offset + 600)
			text = ti._getTextRange(w0, w1)
		except Exception:
			return None
		if len(text) != w1 - w0 or any(ord(ch) > 0xFFFF for ch in text):
			return None  # (offsets would not be characters)
		rel = offset - w0
		hb = text.rfind("\n", 0, rel)
		if hb < 0 and w0 > 0:
			return None
		a = w0 + hb + 1
		nb = text.find("\n", rel)
		if nb < 0 and w1 < total:
			return None
		z = w0 + nb + 1 if nb >= 0 else w1
		key = (id(getattr(ti, "obj", None)), total, a, z, hash(text[a - w0:z - w0]))
		cache = self.__dict__.setdefault("_pageLineCache", OrderedDict())
		cuts = cache.get(key)
		if cuts is None:
			cuts = []
			try:
				span = ti.copy()
				span._startOffset = a
				span._endOffset = z
				fields = span.getTextWithFields()
			except Exception:
				return None
			pos = a
			stack = []
			pending = False
			for f in fields:
				if isinstance(f, str):
					if f:
						if pending and pos > a:
							cuts.append(pos)
						pending = False
						pos += len(f)
				elif isinstance(f, textInfos.FieldCommand):
					if f.command == "controlStart":
						field = f.field or {}
						role = field.get("role")
						name = str(getattr(role, "name", role) or "").lower()
						block = name in self._BLOCK_ROLES or bool(field.get("landmark"))
						stack.append(block)
						if block:
							pending = True
					elif f.command == "controlEnd":
						if stack and stack.pop():
							pending = True
			if pos != z:
				return None  # the fields did not cover the text exactly
			cache[key] = cuts
			if len(cache) > 400:
				cache.popitem(last=False)
		start = max([a] + [c for c in cuts if c <= offset])
		end = min([z] + [c for c in cuts if c > offset])
		try:
			maxLen = int(config.conf["virtualBuffers"]["maxLineLength"])
		except Exception:
			maxLen = 100
		maxLen = max(maxLen, 10)
		seg = start
		while end - seg > maxLen:
			piece = text[seg - w0:seg - w0 + maxLen]
			cut = piece.rfind(" ")
			nxt = seg + cut + 1 if cut > 0 else seg + maxLen
			if offset < nxt:
				return (seg, nxt)
			seg = nxt
		return (seg, end)

	def _pdfJoinedLine(self, ti, res):
		"""(start, end) of a line of the page that the viewer gave as several lines (_sameLine: a
		sign drawn below its letter in a large heading), or None: Up and Down Arrow, say all and
		line reading take the whole line, as it is seen on the page."""
		start, end = res
		if end <= start:
			return None
		try:
			total = ti._getStoryLength()
		except Exception:
			return None
		idx = self._readyIndex(getattr(ti, "obj", None))
		text = ti._getTextRange

		def lineAt(o):
			return self._pdfPageLine(ti, o) or ti._getLineOffsets(o)

		def joins(prev, nxt, before):
			pt = text(*prev)
			nt = text(*nxt)
			if before is None and _SIGNS_ONLY.match(pt.rstrip("\r\n")) and not _SIGN_START.match(nt):
				before = ""
				if prev[0] > 0:
					bs, be = lineAt(prev[0] - 1)
					if be == prev[0]:
						before = text(bs, be)
			return _sameLine(idx, before or "", pt, nt)

		lines = [(start, end)]
		while len(lines) < 8 and lines[-1][1] < total:
			ns, ne = lineAt(lines[-1][1])
			if ns != lines[-1][1] or ne <= ns:
				break
			if not joins(lines[-1], (ns, ne), text(*lines[-2]) if len(lines) > 1 else None):
				break
			lines.append((ns, ne))
		while len(lines) < 8 and lines[0][0] > 0:
			ps, pe = lineAt(lines[0][0] - 1)
			if pe != lines[0][0] or pe <= ps:
				break
			if not joins((ps, pe), lines[0], None):
				break
			lines.insert(0, (ps, pe))
		if len(lines) == 1:
			return None
		return (lines[0][0], lines[-1][1])

	def _pdfCellLineOffsets(self, ti, offset, res):
		"""Splits a visual line in a PDF virtual buffer at table cell boundaries so that
		Down Arrow / Up Arrow line reading moves chronologically cell-by-cell."""
		lineStart, lineEnd = res
		if not (lineStart <= offset < lineEnd) or lineEnd - lineStart > 4000:
			return None
		lineText = ti._getTextRange(lineStart, lineEnd)
		if not lineText:
			return None

		# 1. Try add-on's PDF DocIndex
		idx = self._readyIndex(getattr(ti, "obj", None))
		if idx is not None and getattr(idx, "layout", None) and idx.layout.get("tables"):
			ids = self._lineWords(ti, idx, lineText)
			if ids:
				groups = pdfLayout.lineGroups(idx, ids)
				multiColCells = False
				for ctx, _wids in groups:
					if ctx and ctx[0] == "cell":
						t = idx.layout["tables"][ctx[1]]
						if t.get("nc", 0) >= 2:
							multiColCells = True
							break
				if multiColCells:
					offs = pdfLayout.groupOffsets(lineText, idx, groups)
					if offs is not None and len(offs) == len(groups):
						spans = []
						for k in range(len(groups)):
							s = lineStart + offs[k]
							e = lineStart + offs[k + 1] if k + 1 < len(offs) else lineEnd
							spans.append((s, e))
						if offs[0] > 0:
							spans.insert(0, (lineStart, lineStart + offs[0]))
						if len(spans) > 1:
							for s, e in spans:
								if s <= offset < e:
									return (s, e)
							if offset >= spans[-1][0]:
								return spans[-1]

		# 2. Try viewer's own virtual buffer fields
		try:
			lineInfo = ti.copy()
			lineInfo._startOffset = lineStart
			lineInfo._endOffset = lineEnd
			fields = lineInfo.getTextWithFields()
		except Exception:
			fields = None

		if fields:
			import controlTypes
			roles = _structureRoles() or {}
			tableRoles = {roles.get("table"), "table"} - {None}
			cellRoles = {roles.get("cell"), roles.get("columnheader"), roles.get("rowheader"),
				"cell", "columnheader", "rowheader"} - {None}
			spans = []
			pos = lineStart
			cur_start = lineStart
			cur_col_count = 0
			has_cell = False
			for f in fields:
				if isinstance(f, str):
					pos += len(f)
				elif isinstance(f, textInfos.FieldCommand):
					if f.command == "controlStart" and f.field:
						role = f.field.get("role")
						if role in tableRoles:
							try:
								cur_col_count = int(f.field.get("table-columncount") or 0)
							except (ValueError, TypeError):
								cur_col_count = 0
						elif role in cellRoles:
							if cur_col_count >= 2 or cur_col_count == 0:
								if pos > cur_start:
									spans.append((cur_start, pos))
								cur_start = pos
								has_cell = True
					elif f.command == "controlEnd" and has_cell:
						if pos > cur_start:
							spans.append((cur_start, pos))
							cur_start = pos
							has_cell = False
			if pos > cur_start:
				spans.append((cur_start, pos))
			if len(spans) > 1:
				for s, e in spans:
					if s <= offset < e:
						return (s, e)
				if offset >= spans[-1][0]:
					return spans[-1]

		return None

	def _isViewerTableReal(self, obj, info, tid, nr, nc):
		if nc < 2:
			return False
		if nr < 2:
			return True
		if obj is None or not hasattr(obj, "_getTableCellAt"):
			return True
		curSel = getattr(obj, "selection", None) or info
		has_multi = False
		# Check rows after the top row (r in 2 .. min(nr, 30))
		for r in range(2, min(nr + 1, 30)):
			distinct_cells = set()
			for c in range(1, nc + 1):
				try:
					cell = obj._getTableCellAt(tid, curSel, r, c)
					if cell is not None:
						txt = " ".join((cell.text or "").split())
						if txt:
							st = getattr(cell, "_startOffset", None)
							distinct_cells.add(st if st is not None else id(cell))
				except LookupError:
					pass
				except Exception:
					break
			if len(distinct_cells) >= 2:
				has_multi = True
				break
		return has_multi

	def _filterPdfViewerTableFields(self, info, fields):
		"""Adjusts table fields from the viewer in a PDF:
		- Suppresses table/cell announcements for single-column card stacks (nc <= 1) and
		  tables with multi-column top row but blank/single-column body rows, reading only text.
		- Removes table-layout suppression flags for multi-column tables (nc >= 2), so border-0 tables
		  announce table dimensions and row/column coordinates."""
		roles = _structureRoles() or {}
		tableRoles = {roles.get("table"), "table"} - {None}
		cellRoles = {roles.get("cell"), roles.get("columnheader"), roles.get("rowheader"),
			"cell", "columnheader", "rowheader"} - {None}

		tableDimensions = {}
		currentTableId = None
		for f in fields:
			if isinstance(f, textInfos.FieldCommand) and f.command == "controlStart" and f.field:
				role = f.field.get("role")
				if role in tableRoles:
					tid = f.field.get("table-id") or id(f.field)
					currentTableId = tid
					cc = f.field.get("table-columncount")
					rc = f.field.get("table-rowcount")
					try:
						cc = int(cc) if cc is not None else None
					except (ValueError, TypeError):
						cc = None
					try:
						rc = int(rc) if rc is not None else None
					except (ValueError, TypeError):
						rc = None
					tableDimensions[tid] = [rc, cc]
				elif role in cellRoles:
					colNum = f.field.get("table-columnnumber")
					try:
						colNum = int(colNum) if colNum is not None else 1
					except (ValueError, TypeError):
						colNum = 1
					if currentTableId is not None and currentTableId in tableDimensions:
						prev = tableDimensions[currentTableId][1]
						if prev is None or colNum > prev:
							tableDimensions[currentTableId][1] = colNum

		# If dimensions not in field, try obj._getTableDimensions
		for tid, dims in list(tableDimensions.items()):
			rc, cc = dims[0], dims[1]
			if cc is None or cc == 0 or rc is None or rc == 0:
				try:
					dNr, dNc = info.obj._getTableDimensions(info)
					if rc is None or rc == 0:
						dims[0] = dNr
					if cc is None or cc == 0:
						dims[1] = dNc
				except Exception:
					if dims[0] is None: dims[0] = 1
					if dims[1] is None: dims[1] = 1

		# Tables to suppress: single-column tables, or multi-column top row with blank / 1-col rest
		suppressIds = set()
		for tid, (rc, cc) in tableDimensions.items():
			if cc is not None and cc <= 1:
				suppressIds.add(tid)
			elif rc is not None and cc is not None and rc >= 2 and cc >= 2:
				if not self._isViewerTableReal(getattr(info, "obj", None), info, tid, rc, cc):
					suppressIds.add(tid)

		out = []
		suppressDepth = 0
		curId = None
		for f in fields:
			if isinstance(f, textInfos.FieldCommand):
				if f.command == "controlStart" and f.field:
					role = f.field.get("role")
					if role in tableRoles:
						curId = f.field.get("table-id") or id(f.field)
					tid = f.field.get("table-id") or curId
					if role in tableRoles and tid in suppressIds:
						suppressDepth += 1
						continue
					if role in cellRoles and (tid in suppressIds or suppressDepth > 0):
						suppressDepth += 1
						continue
					if role in tableRoles or role in cellRoles:
						f.field.pop("table-layout", None)
						f.field.pop("is-layout-table", None)
						f.field.pop("layout-table", None)
						f.field.pop("layout", None)
						if role in cellRoles and not conf().get("announceTableHeaders", True):
							f.field.pop("table-columnheadertext", None)
							f.field.pop("table-rowheadertext", None)
				elif f.command == "controlEnd":
					if suppressDepth > 0:
						suppressDepth -= 1
						continue
			out.append(f)
		return out

	def _realWordOffsets(self, ti, offset, res):
		"""(start, end) of the whole real word at `offset`, or None to keep the viewer's word."""
		start, end = res[0], res[1]
		lineStart, lineEnd = ti._getLineOffsets(offset)
		if not (lineStart <= offset < lineEnd) or lineEnd - lineStart > 4000:
			return None
		lineText = ti._getTextRange(lineStart, lineEnd)
		if not lineText or len(lineText) != lineEnd - lineStart:
			return None  # offsets are not one per character (characters outside the BMP)
		rel = offset - lineStart
		if lineText[rel].isspace():
			return None
		viewerStart = None
		pre = self._viewerPrefix(lineText) if lineText[:1] in "FL" else 0
		if pre and start - lineStart < pre < end - lineStart:
			# the browser's "Finished loading PDF" glued to the PDF's first word ("PDFDear"): its
			# own word, and the PDF's word after it its own
			if rel < pre:
				return (start, lineStart + pre)
			viewerStart = start = lineStart + pre
		idx = self._readyIndex(getattr(ti, "obj", None))
		if idx is not None:
			span = self._indexWordSpan(idx, lineText, rel)
		else:
			span = self._legacyWordSpan(lineText, rel, pdf=self._isPdfWindow(getattr(ti, "obj", None)))
			if span is not None:
				# never across a table cell, link or other control: only inside the piece of text
				# NVDA itself keeps words in (in browse mode, one field of the buffer)
				fb = _fieldBounds(ti, offset)
				if fb is not None:
					a = max(span[0], fb[0] - lineStart)
					b = min(span[1], fb[1] - lineStart)
					span = (a, b) if a <= rel < b else None
		if span is None:
			return (start, end) if viewerStart is not None else None
		if idx is not None:
			# the document's own word, exactly: a word of the viewer that holds the end of one real
			# word and the start of the next (xfdf|]b]z: हाम्रो देश) is cut where they meet,
			# so moving word by word never says a word twice
			ns, ne = lineStart + span[0], lineStart + span[1]
		else:
			ns = min(start, lineStart + span[0])
			ne = max(end, lineStart + span[1])
		if viewerStart is not None:
			ns = max(ns, viewerStart)
		if (ns, ne) == (start, end) and viewerStart is None:
			return None
		return (ns, ne)

	def _indexWordSpan(self, idx, lineText, rel):
		"""The word of the PDF's real text that the character at `rel` of the viewer's line belongs
		to, as (start, end) in the line (with its trailing spaces), or None."""
		for s, e in self._docWordSpans(idx, lineText):
			# (with the spaces after it, and a joiner the PDF has in place of a space: the next
			# word does not start on it again)
			while e < len(lineText) and (lineText[e] in " \t\xa0" or lineText[e] in _INVISIBLE):
				e += 1
			if s <= rel < e:
				return (s, e)
		return None

	def _docWordSpans(self, idx, lineText):
		"""(start, end) in the viewer's line of each word of the PDF's real text it holds (without
		the spaces after it; a space the viewer put inside a word is inside its span)."""
		cache = getattr(self, "_wordSpans", None)
		if cache is None:
			cache = self._wordSpans = _LRU(64)
		ck = (id(idx), lineText)
		spans = cache.get_(ck)
		if spans is None:
			spans = []
			key = pdfText.matchKey(lineText)
			p, h = idx._findLine(key) if key else (-1, 0)
			if p >= 0:
				spans = self._spansAt(idx, lineText, p, h)
			elif key:
				# a line not found as a whole (the viewer joined or split it differently): each of
				# its words between spaces that is found in the document, on its own; a word the
				# viewer gives in pieces ("ko| fu]", मलु कु ी) with its pieces together, when they
				# are one word of the document - as line reading reads them
				toks = list(re.finditer(r"\S+", lineText))
				t = 0
				while t < len(toks):
					done = False
					for size in (3, 2, 1):
						if t + size > len(toks):
							continue
						a, b = toks[t].start(), toks[t + size - 1].end()
						k = pdfText.matchKey(lineText[a:b])
						if len(k) < (2 if size == 1 else 4) or k in idx._ambiguousSourceKeys():
							continue
						q = idx._findPlaced(k) if hasattr(idx, "_findPlaced") else idx._find(k)
						if q >= 0:
							got = [(s0 + a, e0 + a) for s0, e0 in self._spansAt(idx, lineText[a:b], q, 0)]
							if size > 1 and not any(s0 < toks[t + 1].start() < e0 for s0, e0 in got):
								continue  # (pieces that are not one word together: each on its own)
							spans.extend(got)
							t += size
							done = True
							break
					if not done:
						t += 1
			cache.put(ck, spans)
		return spans

	def _realCharOffsets(self, ti, offset, res, orig):
		"""(start, end) of the character at `offset` with what is not a letter of its own taken in:
		a character the PDF does not show (a joiner in place of a space, सरकारी\u200dनिकाय), and a
		space the viewer put inside a word of the PDF ("ko| fu]" for प्रयोग, "xg' ]" for हुने).
		Moving by character then never stops where nothing would be said, or on a space line
		reading does not have. None to keep the viewer's character."""
		start, end = res[0], res[1]
		if end <= start:
			return None
		idx = self._readyIndex(getattr(ti, "obj", None))
		if idx is None:
			return None
		# (one short look first: only a space or a hidden character here or right after it needs
		# the line)
		near = ti._getTextRange(start, end + 1)
		if not near or not any(ch in " \xa0" or ch in _INVISIBLE for ch in near):
			return None
		lineStart, lineEnd = ti._getLineOffsets(offset)
		if not (lineStart <= start < end <= lineEnd) or lineEnd - lineStart > 4000:
			return None
		lineText = ti._getTextRange(lineStart, lineEnd)
		if not lineText or len(lineText) != lineEnd - lineStart:
			return None
		a, b = start - lineStart, end - lineStart
		changed = False
		if all(ch in _INVISIBLE for ch in lineText[a:b]):
			# a hidden character: with the character before it
			i = a
			while i > 0 and lineText[i - 1] in _INVISIBLE:
				i -= 1
			if i == 0 or lineText[i - 1] in "\r\n":
				return None
			a = orig(ti, lineStart + i - 1)[0] - lineStart
			changed = True
		j = b
		while j < len(lineText) and lineText[j] in _INVISIBLE:
			j += 1
		if j > b:
			b = j
			changed = True
		here = lineText[a:b]
		gap = " \xa0" + _INVISIBLE
		for s, e in self._docWordSpans(idx, lineText):
			if not (s <= a < e):
				continue
			j = b
			while j < e and lineText[j] in gap:
				j += 1
			if not here.strip(gap):
				# a space inside the word: one character with the one before it
				i = a
				while i > s and lineText[i - 1] in gap:
					i -= 1
				if i > s and j < e:
					return (orig(ti, lineStart + i - 1)[0], lineStart + j)
				break
			if b < j < e:
				# the character before a space inside the word: the space with it
				return (lineStart + a, lineStart + j)
			break
		return (lineStart + a, lineStart + b) if changed else None

	@staticmethod
	def _spansAt(idx, lineText, p, h):
		"""(start, end) in `lineText` of each document word it holds, the line found at p in the
		document text, its first h characters being the viewer's own."""
		spans = []
		starts = idx.starts
		cur = s0 = last = None
		# (counted along the line: a line whose characters the viewer gives in another order is
		# read in the document's order, its k-th character being the document's k-th - pdfText._placeIn)
		ki = -h
		for i, ch in enumerate(lineText):
			k = pdfText.keyOf(ch)
			if not k:
				continue
			if ki < 0:
				ki += len(k)
				continue
			q = p + ki
			ki += len(k)
			wi = bisect.bisect_right(starts, q) - 1
			if wi != cur:
				if cur is not None:
					spans.append((s0, last + 1))
				cur, s0 = wi, i
			last = i
		if cur is not None:
			spans.append((s0, last + 1))
		return spans

	def _legacyWordSpan(self, lineText, rel, pdf=False):
		"""A Preeti word that NVDA breaks at one of its sign keys (btf{, a'em\\g'): the whole word
		between spaces, or None for anything else (English keeps NVDA's own words). In a PDF whose
		real text is still being read, a word is what line reading takes as one: all of it between
		spaces (btf{ for दर्ता, not bt and f{)."""
		c = conf()
		if c["mode"] == "off":
			return None
		s = rel
		while s > 0 and not lineText[s - 1].isspace():
			s -= 1
		e = rel
		while e < len(lineText) and not lineText[e].isspace():
			e += 1
		run = lineText[s:e]
		if len(run) > 40 or not run.isascii() or run.isalnum() or not any(ch.isalpha() for ch in run):
			return None
		core = detector._core(run)
		if not core or detector.isEnglishWord(core.lower()):
			return None
		ctxEnc = self._inContext()
		if not ctxEnc and not detector.looksLegacy(run, c["encoding"], context=pdf and not self._pdfIsUnicode()):
			return None
		while e < len(lineText) and lineText[e] in " \t\xa0":
			e += 1
		return (s, e)

	def _selectionText(self, info):
		"""What a selected or unselected piece says: a character as character reading says it, a
		word as word reading says it, more as line reading (the PDF's real text when known)."""
		info = _unwrap(info)
		raw = info.text or ""
		if not raw or raw.isspace():
			return raw
		for unit in (textInfos.UNIT_CHARACTER, getattr(textInfos, "UNIT_WORD", "word")):
			try:
				u = info.copy()
				u.collapse()
				u.expand(unit)
				same = u.compareEndPoints(info, "startToStart") == 0 and u.compareEndPoints(info, "endToEnd") == 0
			except Exception:
				same = False
			if same:
				try:
					fields = self._convertFields(info, None, unit=unit)
					text = "".join(f for f in fields if isinstance(f, str))
					diag.write("select %s %r -> %r" % (unit, raw[:60], text[:60]))
					return text
				except Exception:
					diag.exception("selection by %s" % unit)
				break
		central = self._centralText(info)
		if central is not None:
			diag.write("select (pdf) %r -> %r" % (raw[:80], central[:80]))
			return central
		if devanagariRepair.hasDevanagari(raw):
			conv = devanagariRepair.cleanShuffled(raw)
			return devanagariRepair.repairIn(conv, pdf=self._isPdfWindow(info.obj), brokenDoc=self._isBrokenDoc())
		conv = self._plainText(info)
		if not conv or conv == raw:
			c = conf()
			ctxEnc = self._inContext()
			defaultEnc = ctxEnc or c["encoding"]
			if c["mode"] != "off" and not self._docState().isUnicodeDocument and not _ADDRESS.search(raw):
				inCtx = bool(ctxEnc or self._isPdfWindow(info.obj))
				if inCtx:
					c_mixed = detector.convertMixed(raw, lambda t: legacyFonts.convert(t, defaultEnc) or t, encoding=defaultEnc, context=inCtx)
					if c_mixed and c_mixed != raw:
						conv = c_mixed
			if c["repairUnicode"] and conv and devanagariRepair.hasDevanagari(conv):
				conv = devanagariRepair.repair(conv, broken=True)
		diag.write("select %r -> %r" % (raw[:80], (conv or "")[:80]))
		return conv

	def _selectionString(self, text):
		"""The real text of a selection NVDA has only as a string ("selected ..." when focus comes
		back to the document). Text that is already Nepali (from speakSelectionChange) is left as
		it is."""
		if not text or text.isspace() or len(text) > 5000:
			return text
		if devanagariRepair.hasDevanagariLetters(text) or not any(ch.isascii() and not ch.isspace() for ch in text):
			return text
		try:
			obj = api.getFocusObject()
		except Exception:
			obj = None
		if obj is not None and self._isPdfWindow(obj):
			idx = self._pdfIndex(obj)
			if idx is not None:
				got = self._indexText(None, idx, text)
				if got is not None:
					got = devanagariRepair.visargaAsColon(got) if "ः" in got else got
					diag.write("select (string) %r -> %r" % (text[:80], got[:80]))
					return got
		c = conf()
		if c["mode"] == "off" or _ADDRESS.search(text):
			return text
		ctxEnc = self._inContext()
		inCtx = bool(ctxEnc or (obj is not None and self._isPdfWindow(obj) and not self._pdfIsUnicode()))
		if not inCtx:
			return text
		enc = ctxEnc or c["encoding"]
		conv = detector.convertMixed(text, lambda t: legacyFonts.convert(t, enc) or t, encoding=enc, context=True)
		if conv and conv != text and "ः" in conv:
			conv = devanagariRepair.visargaAsColon(conv)
		diag.write("select (string) %r -> %r" % (text[:80], (conv or "")[:80]))
		return conv or text

	def _centralText(self, info):
		"""In a PDF whose real text is known, the one text every way of reading (line, word,
		character, selection, copy) shares: what the index says. None when there is no index."""
		try:
			info = _unwrap(info)
			if not isOn() or not self._isPdfWindow(info.obj):
				return None
			idx = self._pdfIndex(info.obj)
			if idx is None:
				return None
			raw = info.text or ""
		except Exception:
			diag.exception("central text")
			return None
		if not raw.strip():
			return raw
		# straight to the index, the same lookup word and line reading use (no field conversion
		# in between that could quietly hand the raw text back)
		new = None
		try:
			if "\n" in raw or "\r" in raw:
				out = []
				found = False
				for ln in raw.splitlines(True):
					body = ln.rstrip("\r\n")
					end = ln[len(body):]
					got = self._indexText(None, idx, body) if pdfText.keyOf(body) else None
					if got is not None:
						found = True
						out.append(got + end)
					else:
						out.append(ln)
				new = "".join(out) if found else None
			else:
				new = self._indexText(info, idx, raw)
		except Exception:
			diag.exception("central text lookup")
			new = None
		if new is None:
			try:
				new = self._plainText(info)
			except Exception:
				diag.exception("central text fallback")
				new = raw
		if new and "ः" in new:
			# Preeti's M alone is the colon (संस्करण : २०७२), as line reading says it
			new = devanagariRepair.visargaAsColon(new)
		return new

	def _pdfTextOfString(self, text):
		"""The real text of a plain string that is being copied out of a PDF viewer (other
		add-ons copy the raw text themselves): found through the index, or None."""
		try:
			if not isOn() or not isinstance(text, str) or not text.strip():
				return None
			obj = api.getFocusObject()
			if obj is None or not self._isPdfWindow(obj):
				return None
			idx = self._pdfIndex(obj)
			if idx is None:
				return None
			new = self._indexText(None, idx, text)
			diag.write("copy (string) %r -> %r" % (text[:80], (new or "")[:80]))
			return new
		except Exception:
			diag.exception("pdf string text")
			return None

	def _plainText(self, info):
		"""The real text of a TextInfo (Preeti converted, PDF text rebuilt), as plain text."""
		info = _unwrap(info)
		if not isOn():
			return info.text
		try:
			fields = self._convertFields(info, None)
		except Exception:
			diag.exception("plain text of a selection")
			return info.text
		return "".join(f for f in fields if isinstance(f, str))

	# ------------------------------------------------------------------
	# the PDF file itself: rebuild its text from the glyphs
	# ------------------------------------------------------------------

	def _pdfIndex(self, obj):
		"""The rebuilt text of the PDF in the foreground window, once ready (else None)."""
		c = conf()
		if not c["pdfFile"] or not self._ready:
			return None
		key = self._foregroundKey()
		st = self._pdfs.get_(key)
		if st is None:
			st = _PdfState()
			self._pdfs.put(key, st)
			try:
				import pdfLocateShim  # noqa: F401  (tests)
			except ImportError:
				pass
			try:
				from . import pdfLocate
				fg = api.getForegroundObject()
				url = pdfLocate._urlFromObject(obj)
				title = (fg.name or "") if fg else ""
				pid = getattr(fg, "processID", None)
			except Exception:
				log.debugWarning("Nepali Reader: could not look at the PDF window", exc_info=True)
				diag.exception("could not look at the PDF window")
				st.status = "none"
				return None
			st.status = "building"
			threading.Thread(target=self._buildPdf, args=(st, url, title, pid, self._generation), name="NepaliReaderPdf", daemon=True).start()
		if st.status == "building" and not getattr(st, "waited", False):
			# A PDF read before (its text kept in the cache) is ready in a moment: wait that long, once.
			# Never longer: NVDA can do nothing while it waits (it waited up to 4.5 s for a new or web
			# PDF, at every PDF opened). Until the file is read the lines are repaired as text.
			st.waited = True
			t0 = time.monotonic()
			while st.status == "building" and time.monotonic() - t0 < PDF_FIRST_WAIT:
				time.sleep(0.02)
			diag.write("pdf: waited %.2f s for the first pages (%s)" % (time.monotonic() - t0, st.status))
		return st.index if st.status == "ready" else None

	def _docWordSet(self):
		"""The words of the PDF in the foreground window (a set), once its index is ready, or None."""
		idx = self._readyIndex(None)
		if idx is None:
			return None
		return _wordSetOf(idx)

	def _readyIndex(self, obj):
		"""The PDF index of the foreground window if it is already built (never starts or waits)."""
		try:
			if not conf()["pdfFile"] or not self._ready:
				return None
			st = self._pdfs.get_(self._foregroundKey())
			if st is None or st.status != "ready":
				return None
			if obj is not None and not self._isPdfWindow(obj):
				return None
			return st.index
		except Exception:
			return None

	def _buildPdf(self, st, url, title, pid, gen=None):
		from . import pdfLocate
		stopped = (lambda: not self._current(gen)) if gen is not None else None
		try:
			try:
				import comtypes
				comtypes.CoInitialize()
			except Exception:
				pass
			loc = pdfLocate._pathFromUrl(url)
			if not loc or not (loc.startswith("http") or os.path.isfile(loc)):
				loc = pdfLocate.findFromTitle(title, pid)
			diag.write("pdf: url=%r title=%r -> %r" % (url, title, loc))
			data = None
			if loc:
				st.location = loc
				data = pdfLocate.readPdf(loc)
			if not data:
				loc2 = pdfLocate.findFromTitle(title, pid)
				if loc2 and loc2 != loc:
					diag.write("pdf fallback from title: %r -> %r" % (title, loc2))
					st.location = loc2
					data = pdfLocate.readPdf(loc2)
			if not data:
				log.debug("Nepali Reader: PDF file not found or could not be read for %r" % title)
				st.status = "none"
				return
			digest = hashlib.md5(data).hexdigest()
			cdir = _cacheDir()
			cfile = os.path.join(cdir, "pdf_%s_%d.idx" % (digest, pdfText.INDEX_VERSION))
			idx = None
			if os.path.exists(cfile):
				try:
					with open(cfile, "rb") as f:
						idx = pdfText.DocIndex.restore(pickle.loads(zlib.decompress(f.read())))
				except Exception:
					idx = None
			if idx is None:
				t0 = time.monotonic()
				pause = _Yield(stopped=stopped)
				eager = _eagerPause(stopped)
				if len(data) > 400 * 1024:
					# a long document: the first pages first, so reading can start at once
					try:
						first = pdfText.DocIndex.build(data, detector=detector, pause=eager, isWord=neLexicon.isWord, maxPages=2)
						if stopped is not None and stopped():
							raise _Stopped()
						first.prepare(eager)
						st.index = first
						st.status = "ready"
						self._cache.clear()
						diag.write("pdf: first pages ready in %.1f s" % (time.monotonic() - t0))
					except _Stopped:
						raise
					except Exception:
						diag.exception("first pages")
				idx = pdfText.DocIndex.build(data, detector=detector, pause=pause if st.status == "ready" else eager, isWord=neLexicon.isWord)
				if stopped is not None and stopped():
					raise _Stopped()
				log.info("Nepali Reader: rebuilt %s in %.1f s: %r" % (loc, time.monotonic() - t0, idx.stats))
				diag.write("pdf: rebuilt in %.1f s: %r" % (time.monotonic() - t0, idx.stats))
				try:
					os.makedirs(cdir, exist_ok=True)
					old = sorted((os.path.getmtime(os.path.join(cdir, n)), n) for n in os.listdir(cdir) if n.startswith("pdf_"))
					# indexes made by an older version of the add-on are never read again; of the
					# current ones the 60 most recent stay
					cur = "_%d.idx" % pdfText.INDEX_VERSION
					stale = [n for _t, n in old if not n.endswith(cur)]
					for n in stale + [n for _t, n in [x for x in old if x[1].endswith(cur)][:-60]]:
						try:
							os.remove(os.path.join(cdir, n))
						except OSError:
							pass
					with open(cfile, "wb") as f:
						f.write(zlib.compress(pickle.dumps(idx.dump(), protocol=4), 6))
				except Exception:
					log.debugWarning("Nepali Reader: could not save the PDF index", exc_info=True)
			if stopped is not None and stopped():
				raise _Stopped()
			# the tables a lookup needs, built before the index is used (built at the first key, NVDA
			# froze for up to three seconds on a long PDF; built after, the first lines read were
			# guessed): quickly for a PDF not ready yet, resting while the user reads the first
			# pages of a long PDF
			wasReady = st.status == "ready"
			used = False
			if not wasReady and len(idx.words) > 20000:
				# a long PDF read before (its text kept): its text at once, its tables right after
				# (they take seconds there; the text alone already reads most lines exactly)
				st.index = idx
				st.full = True
				st.status = "ready"
				self._cache.clear()
				wasReady = used = True
			t1 = time.monotonic()
			try:
				idx.prepare(_Yield(stopped=stopped) if wasReady else _eagerPause(stopped))
				_wordSetOf(idx)
				diag.write("pdf: lookup tables ready in %.1f s" % (time.monotonic() - t1))
			except _Stopped:
				raise
			except Exception:
				# (the index is still used: a lookup builds what it needs itself)
				diag.exception("lookup tables")
			if not used:
				st.index = idx
				st.full = True
				st.status = "ready"
				self._cache.clear()
		except _Stopped:
			# Nepali mode was switched off while this PDF was being read
			st.status = "none"
		except Exception:
			log.debugWarning("Nepali Reader: could not rebuild the PDF text", exc_info=True)
			diag.exception("could not rebuild the PDF text")
			st.status = "none"

	def _tableClip(self, info):
		"""(plain text, html) when a PDF selection takes in cells of a table, else None. Lines the
		index places exactly give their words (a table's words become the table); any other line
		(the viewer's toolbar, an image label) is copied as it is, in its place."""
		try:
			info = _unwrap(info)
			idx = self._readyIndex(info.obj)
			if idx is None or not (getattr(idx, "layout", None) or {}).get("tables"):
				return None
			raw = info.text or ""
			if not raw.strip():
				return None
			items = []
			idx.touched = []
			try:
				for ln in raw.splitlines():
					if not pdfText.keyOf(ln):
						continue
					before = len(idx.touched)
					got = self._indexText(None, idx, ln)
					ids = idx.touched[before:]
					items.append((got if got is not None else ln, ids if got is not None else []))
			finally:
				idx.touched = None
			clip = pdfLayout.clipLines(idx, items)
			if clip is not None:
				diag.write("copy (pdf table) %r" % clip[0][:120])
			return clip
		except Exception:
			diag.exception("table copy")
			return None

	def _perRunText(self, idx, grp, whole):
		"""The rebuilt text of each run of a group, or None when the runs cannot be looked up one
		by one (a run boundary inside a word) or would not add up to the whole group's text."""
		per = []
		for _i, t, _k, _e in grp:
			if not pdfText.keyOf(t):
				per.append(t)
				continue
			nt = self._indexText(None, idx, t)
			if nt is None:
				return None
			per.append(nt)
		if re.sub(r"\s+", "", "".join(per)) != re.sub(r"\s+", "", whole):
			return None
		return per

	def _indexText(self, info, idx, text):
		"""The real text for one run of what the viewer gave, or None if the index doesn't know it."""
		if "\u2068" in text or "\u2069" in text:
			# the viewer's own labels ("Page ⁨1⁩ of ⁨12⁩", the page thumbnails): never text of the
			# PDF (looking them up word by word took seconds on a long PDF)
			return None
		joined = _joinBrokenLines(idx, text)
		if joined != text:
			# one line of the page that the viewer broke into several (a sign below its letter)
			got = self._indexText(None if "\n" in joined.rstrip("\r\n") else info, idx, joined)
			return got if got is not None else joined
		for pre in _VIEWER_PREFIXES:
			# Brave/Chrome put their status message in front of the first line of the page
			if text.startswith(pre) and len(text) > len(pre):
				rest = text[len(pre):]
				got = self._indexText(None, idx, rest) if pdfText.keyOf(rest) else None
				return pre + (got if got is not None else rest)
		key = pdfText.keyOf(text)
		if not key:
			return None
		s_text = text.strip()
		if not s_text:
			return None
		if info is not None and len(text) <= 40:
			ctx = self._lineContext(info)
			if ctx and ctx[1] + len(text.rstrip()) <= self._viewerPrefix(ctx[0]):
				# a piece of the browser's own message in front of the first line: as it is
				self._noteEnglish(text.split())
				return text
		if all(unicodedata.category(ch) in ("Pi", "Pf") for ch in s_text):
			# a quotation mark alone (PDF.js gives “ and ” as pieces of their own): the closing one
			# was found as the opening one
			return None
		if s_text.isdigit() or _PLAIN_NUMBER.match(s_text):
			# A numeric-looking Preeti key can draw a consonant. Only use the
			# source position within a larger identified line, never a global
			# search which can hit an English number or viewer toolbar instead.
			ctx = self._lineContext(info) if info is not None else None
			if ctx and pdfText.matchKey(ctx[0]) != pdfText.matchKey(s_text):
				pieces = idx.spanAt(ctx[0], ctx[1], len(_memoText(_unwrap(info)) or text))
				if pieces and all(ok for _pc, ok in pieces):
					return "".join(pc for pc, _ok in pieces)
			return None
		if all("\u0900" <= c <= "\u0903" or "\u093a" <= c <= "\u094f" or "\u0951" <= c <= "\u0957" or "\u0962" <= c <= "\u0963" for c in s_text):
			# signs alone ("िा", PDFium's text of वा): only through their line, which says which
			# word they are; alone they could be any word
			ctx = self._lineContext(info) if info is not None else None
			if ctx and pdfText.matchKey(ctx[0]) != pdfText.matchKey(s_text):
				pieces = idx.spanAt(ctx[0], ctx[1], len(_memoText(_unwrap(info)) or text))
				if pieces and all(ok for _pc, ok in pieces):
					return "".join(pc for pc, _ok in pieces)
			return None
		lines = text.splitlines(True)
		if len(lines) > 2:
			# several lines (a paragraph, a selection, select all): line by line, keeping the line breaks
			out = []
			found = False
			for ln in lines:
				body = ln.rstrip("\r\n")
				end = ln[len(body):]
				new = self._indexText(None, idx, body) if pdfText.keyOf(body) else None
				if new is not None:
					found = True
					out.append(new + end)
				else:
					out.append(ln)
			return "".join(out) if found else None
		pieces = None
		inLine = False
		if info is not None and len(key) <= 400 and keyOf_(info) == key:
			# a character, word (also a long fill-in line of dots), or a selection in one line: find
			# it through its line
			ctx = self._lineContext(info)
			if ctx:
				lineText, offset = ctx
				if pdfText.keyOf(lineText) != key:
					inLine = True
					n = len(_memoText(_unwrap(info)) or text)
					pieces = idx.spanAt(lineText, offset, n)
		if pieces is None and inLine and len(key) <= 2 and devanagariRepair.hasDevanagari(text):
			# a letter or two of damaged Unicode text whose line is not found: anywhere in the
			# document they could be part of any word (घ of घटनाहरू read as घाइते)
			return None
		if pieces is None:
			pieces = idx.lookup(text)
		if pieces and any(not ok and _isEnglishOutside(idx, pc) for pc, ok in pieces):
			# an English word the document does not have: this is the viewer's own text (a "Fit to
			# page" button), not the page - a short word of it must not be read as Preeti (to = तय)
			pieces = None
		if pieces and (s_text.isdigit() or _PLAIN_NUMBER.match(s_text)) and any(devanagariRepair.hasDevanagariLetters(pc) for pc, _ in pieces):
			pieces = None
		if pieces and not any(ok for _p, ok in pieces):
			got = pdfText.matchKey("".join(pc for pc, _ok in pieces))
			if got != pdfText.matchKey(text) and pdfText.sameSignReordering(got, pdfText.matchKey(text)):
				# the document's own letters in its own order (PDFium puts a sign after the next
				# letter: प्रमखु for प्रमुख): what line reading says for these words
				pieces = [(pc, True) for pc, _ok in pieces]
		if not pieces or not any(ok for _p, ok in pieces):
			mixed = self._mixedRuns(idx, text)
			if mixed is not None:
				return mixed
			try:
				diag.write("index miss: %r key=%r" % (text[:90], key[:60]))
			except Exception:
				pass
			return None
		self._noteEnglish([pc for pc, ok in pieces if ok])
		out = []
		for piece, ok in pieces:
			if not piece:
				continue
			if not ok:
				if devanagariRepair.hasDevanagari(piece):
					piece = devanagariRepair.repair(piece, broken=True)
				elif any(c.isascii() and c.isalpha() for c in piece) and not detector.isEnglishWord(detector._core(piece)):
					cand = legacyFonts.convert(piece, "preeti")
					if cand and (devanagariRepair.hasDevanagari(cand) and (neLexicon.isWord(cand.strip(".,:;!?()")) or detector.wordScore(piece, "preeti") >= 3.0)):
						piece = cand
			out.append(piece)
		# spaces and signs the index has no letters for (a ▪ bullet) stay as the viewer shows them
		i = 0
		while i < len(text) and (text[i].isspace() or not pdfText.keyOf(text[i])):
			i += 1
		j = len(text)
		while j > i and (text[j - 1].isspace() or not pdfText.keyOf(text[j - 1])):
			j -= 1
		# (a hidden joiner the PDF has in place of a space is not kept: line reading has none)
		lead = "".join(ch for ch in text[:i] if ch not in _INVISIBLE)
		trail = "".join(ch for ch in text[j:] if ch not in _INVISIBLE)
		result_text = lead + " ".join(out) + trail
		if devanagariRepair.hasDevanagari(result_text):
			result_text = devanagariRepair.cleanShuffled(result_text)
			# what the PDF itself says is final: nothing downstream may "repair" it again (the
			# pieces the index did not know were already repaired one by one above)
			goodToks = set()
			allGood = True
			for pc, good in pieces:
				if not pc:
					continue
				if good:
					goodToks.update(pc.split())
				else:
					allGood = False
			devanagariRepair.markExact(" ".join(t for t in result_text.split() if allGood or t in goodToks))
		return result_text


	_DEVA_RUN = re.compile("[\u0900-\u097F][\u0900-\u097F\\s\\d.,:;!?()\\[\\]/%#@&*'\"\u201c\u201d\u2018\u2019\u2013\u2014+=-]*")

	def _mixedRuns(self, idx, text):
		"""A line where the viewer glued its own words to the page's text ("Unlabeled graphicपहिरो",
		its toolbar before the first line): each Devanagari run is looked up by itself and the
		rest stays as it is. Not for a line whose Latin letters are Preeti keys."""
		if not devanagariRepair.hasDevanagari(text) or not re.search(r"[A-Za-z]", text):
			return None
		latin = " ".join(re.findall(r"[A-Za-z][A-Za-z']*", text))
		try:
			if detector.looksLegacy(latin, "preeti"):
				return None
		except Exception:
			return None
		out = []
		pos = 0
		found = False
		for m in self._DEVA_RUN.finditer(text):
			out.append(text[pos:m.start()])
			run = m.group(0)
			body = run.rstrip()
			# (a run of digits only, like the date in a file name, is not looked up)
			letters = sum(1 for ch in body if "\u0915" <= ch <= "\u0939" or "\u0905" <= ch <= "\u0914")
			got = self._indexText(None, idx, body) if letters >= 2 and len(pdfText.keyOf(body)) >= 3 else None
			if got is not None:
				found = True
				out.append(got + run[len(body):])
			else:
				out.append(run)
			pos = m.end()
		out.append(text[pos:])
		return "".join(out) if found else None

	def _legacyAkshar(self, info, text, enc):
		"""The syllable a Preeti / Kruti Dev character belongs to, from the word around it."""
		ctx = self._lineContext(info)
		if not ctx:
			return None
		line, off = ctx
		if off >= len(line):
			return None
		ws = max(line.rfind(" ", 0, off), line.rfind("\t", 0, off)) + 1
		we = len(line)
		for sep in (" ", "\t", "\r", "\n"):
			k = line.find(sep, off)
			if k >= 0:
				we = min(we, k)
		word = line[ws:we]
		if not word or word == text.strip() or len(word) > 40:
			return None
		conv = legacyFonts.convert(word, enc) or ""
		aks = pdfText.aksharas(conv)
		if not aks:
			return None
		end = off - ws + len(text)
		if text.strip() == ("f" if enc == "krutidev" else "l"):
			end += 1  # the short i is typed before its consonant: it belongs to the next syllable
		upto = legacyFonts.convert(word[:end], enc) or ""
		k = min(max(len(pdfText.aksharas(upto)) - 1, 0), len(aks) - 1)
		return aks[k]

	@staticmethod
	def _lineContext(info):
		"""(text of the line holding info, offset of info in it) or None."""
		try:
			rawInfo = _unwrap(info)
			line = _memoLine(rawInfo)
			text = _memoText(line)
			off = _offsetIn(line, text, rawInfo)
			if off is None:
				pre = line.copy()
				pre.setEndPoint(rawInfo, "endToStart")
				off = len(_memoText(pre))
			return text, off
		except Exception:
			return None

	@staticmethod
	def _viewerPrefix(lineText):
		"""Length of the browser's own message in front of a PDF's first line ("Finished loading
		PDF"), 0 when there is none."""
		for pre in _VIEWER_PREFIXES:
			if lineText.startswith(pre) and len(lineText) > len(pre):
				return len(pre)
		return 0

	@staticmethod
	def _wordContext(info):
		"""(text of the word holding info, offset of info in it) or None."""
		try:
			rawInfo = _unwrap(info)
			word = rawInfo.copy()
			word.expand(textInfos.UNIT_WORD)
			pre = word.copy()
			pre.setEndPoint(rawInfo, "endToStart")
			return word.text, len(pre.text)
		except Exception:
			return None

	# ------------------------------------------------------------------
	# context
	# ------------------------------------------------------------------

	def _foregroundKey(self):
		try:
			fg = api.getForegroundObject()
			if not fg:
				return None
			# (the window's title is asked from the application: kept for a quarter of a second for
			# the same window - one key read asked for it up to ten times)
			now = time.monotonic()
			memo = getattr(self, "_fgMemo", None)
			if memo is not None and memo[0] is fg and now - memo[1] < 0.25:
				return memo[2]
			title = (fg.name or "").strip()
			key = (fg.windowHandle, title)
			self._fgMemo = (fg, now, key)
			return key
		except Exception:
			return None

	def _inContext(self):
		if self._contextEncoding is None or time.monotonic() > self._contextUntil:
			return None
		if self._foregroundKey() != self._contextWindow:
			return None
		return self._contextEncoding

	def _setContext(self, encoding):
		self._contextWindow = self._foregroundKey()
		self._contextEncoding = encoding
		self._contextUntil = time.monotonic() + CONTEXT_SECONDS

	def _clearContext(self):
		self._contextEncoding = None

	def _isPdfWindow(self, obj):
		"""Same answer for the same window for half a second (it is asked several times per line)."""
		now = time.monotonic()
		memo = getattr(self, "_pdfMemo", None)
		try:
			hwnd = api.getForegroundObject().windowHandle
		except Exception:
			hwnd = None
		if memo and memo[0] == hwnd and now - memo[1] < 0.5:
			return memo[2]
		res = self._isPdfWindowUncached(obj)
		self._pdfMemo = (hwnd, now, res)
		return res

	def _isPdfWindowUncached(self, obj):
		"""A PDF viewer, or a browser showing a PDF: fonts are usually not reported here."""
		try:
			app = _appName(obj)
			if app in PDF_APPS:
				return True
			fg = api.getForegroundObject()
			rawTitle = (fg.name if fg else "") or ""
			title = rawTitle.lower()
			if app not in WEB_APPS:
				# (a file name ending .pdf: a Word document named "convert to pdf" is no PDF, and its
				# typed text must not get the repair meant for PDFs)
				return bool(re.search(r"\.pdf\b", rawTitle, re.I))
			# a browser: decided once per tab and title
			key = (fg.windowHandle if fg else None, title)
			if not hasattr(self, "_pdfTabs"):
				self._pdfTabs = _LRU(100)
			now = time.monotonic()
			cached = self._pdfTabs.get_(key)
			if cached is not None and (cached[0] or now < cached[1]):
				return cached[0]
			from . import pdfLocate
			# the document's own address first (browse mode knows it): a web page is known to be
			# one at once, without walking through the page's objects or searching for files
			docUrl = (pdfLocate.documentUrl(obj) or "").lower()
			res = False
			if docUrl and pdfLocate._isPdfUrl(docUrl):
				res = True
			elif ".pdf" in title:
				res = True
			elif self._isPdfViewerObj(obj):
				res = True
			elif fg and self._isPdfViewerObj(fg):
				res = True
			else:
				try:
					foc = api.getFocusObject()
					if foc and self._isPdfViewerObj(foc):
						res = True
				except Exception:
					pass
			if not res:
				# (Chrome's own viewer: the page's address may be the PDF's without .pdf in it)
				url = (pdfLocate._urlFromObject(obj) or "").lower()
				res = bool(url and (pdfLocate._isPdfUrl(url) or ".pdf" in url))
			if not res and not docUrl and not (cached is not None and cached[2]):
				# (only when the address is unknown: a PDF shown under its own title)
				self._lookUpTitleLater(key, rawTitle, getattr(fg, "processID", None))
			# a page that is not a PDF stays so while its title stays the same (asked again every
			# second, the walk above made reading web pages slow)
			cacheExpiry = now + (10.0 if res else (20.0 if docUrl else 2.0))
			self._pdfTabs.put(key, (res, cacheExpiry, True))
			return res
		except Exception:
			return False

	def _lookUpTitleLater(self, key, title, pid):
		from . import pdfLocate
		gen = self._generation

		def work():
			try:
				found = pdfLocate.findFromTitle(title, pid)
			except Exception:
				found = None
			if found and self._current(gen):
				self._pdfTabs.put(key, (True, 0.0, True))
				self._pdfMemo = None
				diag.write("pdf window from its title: %r -> %r" % (title, found))

		threading.Thread(target=work, name="NepaliReaderPdfTitle", daemon=True).start()

	@staticmethod
	def _isPdfViewerObj(obj):
		"""Fast check if an object is inside Chrome/Edge/Brave PDF viewer without COM lag or freezes."""
		try:
			for target in (obj, getattr(obj, "treeInterceptor", None), getattr(obj, "rootNVDAObject", None)):
				if not target:
					continue
				ident = getattr(target, "documentConstantIdentifier", "") or ""
				if ident:
					low_id = str(ident).lower()
					if any(m in low_id for m in (".pdf", "mhjfbmdgcfjbbpaeojofohoefgiehjai", "application/pdf", "type=pdf", "=pdf")):
						return True
				name = (getattr(target, "name", None) or "").lower()
				val = (getattr(target, "value", None) or "").lower()
				desc = (getattr(target, "description", None) or "").lower()
				if any(marker in name or marker in val or marker in desc for marker in (
					".pdf", "application/pdf", "pdf is inaccessible", "text extracted",
					"pdf viewer", "pdf plugin", "mhjfbmdgcfjbbpaeojofohoefgiehjai"
				)):
					return True
			ti_obj = getattr(obj, "treeInterceptor", None) or obj
			if hasattr(ti_obj, "makeTextInfo"):
				try:
					ti = ti_obj.makeTextInfo(textInfos.POSITION_FIRST)
					txt = (ti.text or "")[:120].lower()
					if any(m in txt for m in ("pdf is inaccessible", "text extracted", "application/pdf")):
						return True
				except Exception:
					pass
		except Exception:
			pass
		return False

	@staticmethod
	def _isPdfViewerUiControl(obj):
		"""True if an object is a PDF viewer toolbar or navigation control (page number, zoom, etc.)
		and should NOT have PDF text lookup or legacy font translation applied."""
		if obj is None:
			return False
		try:
			names = (
				"page number", "zoom level", "zoom in", "zoom out", "fit to page",
				"rotate counterclockwise", "rotate clockwise", "print", "download",
				"save to google drive", "add text annotations", "draw", "undo", "redo",
				"more actions", "current page", "number of pages", "presentation mode",
				"two page view", "single page view", "thumbnails"
			)
			curr = obj
			for _ in range(4):
				if not curr:
					break
				name = (getattr(curr, "name", "") or "").strip().lower()
				if any(n in name for n in ("page number", "zoom level", "current page", "number of pages", "zoom in", "zoom out", "fit to page")):
					return True
				if name in names:
					return True
				desc = (getattr(curr, "description", "") or "").strip().lower()
				if any(n in desc for n in ("page number", "zoom level", "current page", "number of pages")):
					return True
				curr = getattr(curr, "parent", None)
		except Exception:
			pass
		return False

	def _isWebNonPdf(self, obj):
		"""True in a browser or chat app showing a normal page (not a PDF)."""
		try:
			app = _appName(obj)
			if app in WEB_APPS:
				return not self._isPdfWindow(obj)
		except Exception:
			pass
		return False

	# ------------------------------------------------------------------
	# screen check
	# ------------------------------------------------------------------

	@staticmethod
	def _grab(left, top, width, height):
		width = min(width, 2400)
		height = min(height, 160)
		import screenBitmap
		pixels = screenBitmap.ScreenBitmap(width, height).captureImage(left, top, width, height)
		raw = ctypes.string_at(ctypes.addressof(pixels), width * height * 4)
		verdict = visualScript.classifyBgra(raw, width, height)
		if verdict is None:
			# GDI capture is black while Screen Curtain is on; newer NVDA can capture through it
			try:
				from contentRecog import RecogImageInfo, recogUi
				if getattr(recogUi, "_isScreenCurtainActive", lambda: False)():
					pixels = recogUi._captureImage(RecogImageInfo(left, top, width, height, 1))
					raw = ctypes.string_at(ctypes.addressof(pixels), width * height * 4)
					verdict = visualScript.classifyBgra(raw, width, height)
			except Exception:
				pass
		return verdict

	def _visualVerdict(self, info, text):
		"""Pixels of exactly the text being spoken: DEVANAGARI / LATIN / None."""
		if len(text.strip()) < 2:
			return None
		key = (self._foregroundKey(), text)
		cached = self._visCache.get_(key)
		if cached is not None:
			return cached or None
		now = time.monotonic()
		wcls = ""
		try:
			wcls = getattr(_realObj(info.obj), "windowClassName", "")
			if self._visSlow.get(wcls, 0) > now:
				return None
			start = time.perf_counter()
			verdicts = []
			rects = getattr(info, "boundingRects", None)
			if rects:
				for r in list(rects)[:6]:
					if r.width > 4 and r.height > 4:
						v = self._grab(r.left, r.top, r.width, r.height)
						if v:
							verdicts.append(v)
			if time.perf_counter() - start > VISUAL_SLOW:
				self._visSlow[wcls] = now + 60
		except Exception:
			log.debugWarning("Nepali Reader: screen check failed", exc_info=True)
			self._visSlow[wcls] = now + 60
			return None
		verdict = None
		if verdicts:
			deva = verdicts.count(visualScript.DEVANAGARI)
			verdict = visualScript.DEVANAGARI if (deva * 2 >= len(verdicts) and deva) else (visualScript.LATIN if visualScript.LATIN in verdicts else None)
		self._visCache.put(key, verdict or "")
		return verdict

	# ------------------------------------------------------------------
	# conversion of one TextInfo's fields
	# ------------------------------------------------------------------

	def _recordRead(self, info, fields, c, unit):
		try:
			from . import problemReporter
			after = "".join(f for f in fields if isinstance(f, str))
			fnames = [f.field.get("font-name") for f in fields if isinstance(f, textInfos.FieldCommand) and f.command == "formatChange" and f.field and f.field.get("font-name")]
			st = self._pdfs.get_(self._foregroundKey())
			p_fonts = []
			if st and getattr(st, "index", None) and getattr(st.index, "stats", None):
				p_fonts = [fn for fn, _u in (st.index.stats.get("fonts") or [])]
			title = getattr(getattr(info, "obj", None), "name", "") or (st.title if st else "")
			problemReporter.record(
				app=_appName(info.obj),
				title=title,
				isPdf=self._isPdfWindow(info.obj),
				pdfStatus=st.status if st else None,
				pdfFonts=p_fonts,
				fontNames=fnames,
				mode=c.get("mode", ""),
				unit=unit,
				raw=self._lastRaw or "",
				readAs=after,
			)
		except Exception:
			pass

	def _convertFields(self, info, formatConfig, unit=None):
		c = conf()
		if not isOn():
			return info.getTextWithFields(formatConfig)
		_MEMO.begin()
		if diag.wanted():
			# (the text NVDA gave is kept from the conversion: asking the document again cost a
			# second read of every line)
			self._lastRaw = None
			t0 = time.perf_counter()
			fields = self._convertFieldsInner(info, formatConfig, c, unit=unit)
			took = (time.perf_counter() - t0) * 1000
			before = self._lastRaw if self._lastRaw is not None else "?"
			after = "".join(f for f in fields if isinstance(f, str))
			st = self._pdfs.get_(self._foregroundKey())
			# (how long the add-on took for this line, so a slow moment can be found in the log)
			diag.write("read %dms app=%s pdf=%s pdfState=%s mode=%s ready=%s | %r -> %r" % (
				took, _appName(info.obj), self._isPdfWindow(info.obj), st.status if st else None,
				c["mode"], self._ready, (before or "")[:70], after[:70]))
			self._recordRead(info, fields, c, unit)
			return fields
		t0 = time.perf_counter()
		fields = self._convertFieldsInner(info, formatConfig, c, unit=unit)
		took = time.perf_counter() - t0
		self._recordRead(info, fields, c, unit)
		if took > 0.05:
			diag.write("slow read %dms app=%s | %r" % (took * 1000, _appName(info.obj), (self._lastRaw or "")[:70]))
		return fields

	def _noteEnglish(self, pieces):
		"""Keeps the words a PDF's own text has just shown to be English (or other text the PDF has
		as it is): the speech filter must not turn them into Nepali (an English "to" of a Preeti
		PDF, read as a word, became तय there)."""
		try:
			said = self.__dict__.get("_docEnglish")
			if said is None:
				said = self._docEnglish = deque(maxlen=200)
			now = time.monotonic()
			for pc in pieces:
				if pc and pc.isascii() and pc.strip():
					said.append((now, pc.strip()))
		except Exception:
			pass

	def _fromDocument(self, item):
		"""True if every word of `item` (a piece of speech) is one the PDF's own text has just shown
		to be English."""
		said = self.__dict__.get("_docEnglish")
		toks = item.split()
		if not said or not toks or not item.isascii():
			return False
		now = time.monotonic()
		recent = {pc for t, pc in said if now - t <= 5}
		return all(tok in recent for tok in toks)

	def _resolveCharacter(self, info, formatConfig, c):
		"""Resolves a single character during Left/Right Arrow navigation, repairing hybrid residue,
		decomposed matras, glued digit keys, Preeti keys, and inverted reph from word context."""
		fields = info.getTextWithFields(formatConfig)
		orig_char = _memoText(info)
		if not orig_char:
			return fields

		fontEnc = None
		unicodeFont = False
		for field in fields:
			if isinstance(field, textInfos.FieldCommand) and field.command == "formatChange" and field.field:
				name = _fontName(field.field) or ""
				fontEnc = legacyFonts.encodingForFontName(name) or fontEnc
				unicodeFont = unicodeFont or any(f in name.lower() for f in UNICODE_DEVANAGARI_FONTS)
		if unicodeFont and not fontEnc and not self._isPdfWindow(info.obj) and not self._isBrokenDoc():
			return fields
		if not fontEnc and _isCodeApp(info.obj):
			return fields
		if fontEnc and not orig_char.isalpha() and not devanagariRepair.hasDevanagari(orig_char):
			converted = legacyFonts.convert(orig_char, fontEnc, trusted=True)
			for i, item in enumerate(fields):
				if isinstance(item, str):
					fields[i] = converted
			return fields

		# Check DocIndex first if reading a PDF (only when it is ready: a character never waits)
		if self._isPdfWindow(info.obj):
			ctx = self._lineContext(info)
			if ctx and ctx[1] < self._viewerPrefix(ctx[0]):
				return fields  # the browser's own "Finished loading PDF" in front of the first line
			idx = self._readyIndex(info.obj)
			if idx is not None:
				ctx = self._lineContext(info)
				if ctx:
					line, off = ctx
					chAt = idx.charAt(line, off, len(orig_char))
					if chAt and devanagariRepair.hasDevanagari(chAt):
						# Already resolved at this source position by the PDF index.
						# Running lexical cleanup again can change a correct glyph.
						for i, item in enumerate(fields):
							if isinstance(item, str):
								fields[i] = chAt
						return fields
					if chAt and chAt == orig_char:
						# English letter, digit, sign or quotation mark: the PDF itself says it is
						# itself, not a Preeti key (‘नेपाल: the ‘ is not ॅ)
						return fields
					if chAt and chAt.strip() and not any(ch.isalnum() for ch in chAt):
						# a mark the PDF draws for this key (Preeti's M alone is the colon)
						for i, item in enumerate(fields):
							if isinstance(item, str):
								fields[i] = chAt
						return fields
					if not orig_char.isascii() and not orig_char.isspace() and not devanagariRepair.hasDevanagari(orig_char):
						# a sign the line reading keeps as it is (सर्वाधिकार©: the © is not र)
						pieces = idx.lookup(line)
						if pieces and orig_char in "".join(pc for pc, ok in pieces if ok):
							return fields

		if orig_char in (" ", "\t", "\r", "\n", "\r\n"):
			# a space or line break is said as it is: nothing below changes it (no word holds it),
			# and asking the document for its word and the characters around it made every space
			# in a PDF slow (a third of a second each)
			return fields

		ctx = self._lineContext(info)
		word = None
		char_off = 0
		if ctx:
			line, off = ctx
			if 0 <= off < len(line) and line[off] not in (" ", "\t", "\r", "\n", "।", "॥"):
				ws = max(line.rfind(" ", 0, off), line.rfind("\t", 0, off)) + 1
				we = len(line)
				for sep in (" ", "\t", "\r", "\n", "।", "॥"):
					k = line.find(sep, off)
					if k >= 0:
						we = min(we, k)
				if ws <= off < we:
					word = line[ws:we]
					char_off = off - ws
		if not word:
			wctx = self._wordContext(info)
			if wctx:
				w_cand, w_off = wctx
				if w_cand and 0 <= w_off < len(w_cand) and w_cand[w_off] not in (" ", "\t", "\r", "\n", "।", "॥"):
					word = w_cand.strip()
					char_off = min(w_off, max(0, len(word) - 1))

		verdict = None
		if orig_char.isascii() and not orig_char.isspace():
			verdict = self._lineTokenVerdict(info, c, ctx)
			if verdict is False:
				return fields
			if verdict is None and word and word.isascii() and not self._wordLooksLegacy(word, c):
				return fields

		ptext = ""
		ntext = ""
		try:
			# the characters before and after it, from its line (asking the document for them
			# took six more calls into the browser); at either end of the line, from the document
			n = len(orig_char)
			inLine = bool(ctx) and 0 < ctx[1] and ctx[1] + n < len(ctx[0])
			if inLine:
				ptext = ctx[0][ctx[1] - 1]
				ntext = ctx[0][ctx[1] + n]
			else:
				raw = _unwrap(info)
				prev = raw.copy()
				if prev.move(textInfos.UNIT_CHARACTER, -1) != 0:
					prev.expand(textInfos.UNIT_CHARACTER)
					ptext = prev.text or ""
				nxt = raw.copy()
				if nxt.move(textInfos.UNIT_CHARACTER, 1) != 0:
					nxt.expand(textInfos.UNIT_CHARACTER)
					ntext = nxt.text or ""
		except Exception:
			pass

		ctxEnc = self._inContext()
		isPdf = self._isPdfWindow(info.obj)
		enc = ctxEnc or c["encoding"]
		inLegacy = bool(ctxEnc or verdict is True or (word and detector.looksLegacy(word, enc, context=bool(ctxEnc or verdict is True))))

		res = None

		# 1. A digit is a digit. It stands for a Preeti letter (बा६ -> बाट, यु४ -> युद्ध) only where the
		#    dictionary proves the word is that letter's word and not a word with a digit in it
		if orig_char in devanagariRepair._GLUED_DIGIT_MAP:
			if word and devanagariRepair.hasDevanagariLetters(word):
				plan = devanagariRepair.gluedDigitPlan(word)
				if plan and len(plan) == len(word) and 0 <= char_off < len(plan):
					res = plan[char_off]
				else:
					res = orig_char
			else:
				res = orig_char  # standalone digit or number (page numbers, list numbers, dates, amounts)

		# 2. Preeti shifted number row symbols (% -> ५, ! -> १, @ -> २, etc.)
		elif orig_char in devanagariRepair._PREETI_SHIFT_DIGIT_MAP:
			# only where the line reading itself turns this word into Nepali (a "!" or "%" after
			# a Unicode word is punctuation, not a digit key)
			res = devanagariRepair._PREETI_SHIFT_DIGIT_MAP[orig_char] if inLegacy else orig_char

		# 3. Preeti colon: M -> :
		elif orig_char == "M":
			if inLegacy or devanagariRepair.hasDevanagari(ptext) or (word and devanagariRepair.hasDevanagari(word)):
				res = ":"

		# 4. Preeti matra keys: ], }, [, ¬, {, |
		elif orig_char == "]":
			p = (word[char_off - 1] if word and char_off > 0 else "") or ptext
			if devanagariRepair.hasDevanagari(p):
				if any(p.endswith(s) for s in ("ो", "ौ", "े", "ै")):
					res = ""
				elif p.endswith("ा"):
					res = "ो"
				else:
					res = "े"
		elif orig_char == "}":
			p = (word[char_off - 1] if word and char_off > 0 else "") or ptext
			if devanagariRepair.hasDevanagari(p):
				if any(p.endswith(s) for s in ("ो", "ौ", "े", "ै")):
					res = ""
				elif p.endswith("ा"):
					res = "ौ"
				else:
					res = "ै"
		elif orig_char in ("[", "¬", "\u00ac"):
			p = (word[char_off - 1] if word and char_off > 0 else "") or ptext
			if devanagariRepair.hasDevanagari(p):
				res = "ृ" if orig_char == "[" else "ु"
		elif orig_char == "{":
			res = "र्"
		elif orig_char == "|":
			res = "्र"

		# 5. Keystroke resolution inside a word
		if res is None and word:
			# A. Legacy / Preeti word (ASCII)
			if not devanagariRepair.hasDevanagari(word) and c["mode"] != "off":
				conv = legacyFonts.convert(word, enc)
				if conv and (devanagariRepair.hasDevanagari(conv) or (neLexicon.isLoaded() and neLexicon.isWord(conv.strip(".,:;!?()[]{}"))) or inLegacy):
					c_cur = word[char_off] if 0 <= char_off < len(word) else orig_char
					p_cur = word[char_off - 1] if char_off > 0 else ""
					n_cur = word[char_off + 1] if char_off + 1 < len(word) else ""
					if c_cur == 'f' and n_cur == ']': res = 'ो'
					elif c_cur == ']' and p_cur == 'f': res = ''
					elif c_cur == 'f' and n_cur == '}': res = 'ौ'
					elif c_cur == '}' and p_cur == 'f': res = ''
					elif c_cur == 'P' and n_cur == ']': res = 'ऐ'
					elif c_cur == ']' and p_cur == 'P': res = ''
					elif c_cur == 'c' and n_cur == 'f': res = 'आ'
					elif c_cur == 'f' and p_cur == 'c': res = ''
					elif c_cur == '|': res = '्र'
					elif c_cur == '{': res = 'र्'
					elif c_cur == ']': res = 'े'
					elif c_cur == '}': res = 'ै'
					elif c_cur == '[': res = 'ृ'
					elif c_cur in ('\u00ac', '¬'): res = 'ु'
					elif c_cur.isdigit(): res = c_cur
					elif c_cur in legacyFonts.PREETI_MAP: res = legacyFonts.PREETI_MAP[c_cur]
					else: res = c_cur

			# B. Devanagari or hybrid word
			elif devanagariRepair.hasDevanagari(word):
				cleaned_word = devanagariRepair.cleanForCharNav(word)
				c_cur = word[char_off] if 0 <= char_off < len(word) else orig_char
				p_cur = word[char_off - 1] if char_off > 0 else ""
				if c_cur == ']' and any(p_cur.endswith(s) for s in ('ो', 'ौ', 'े', 'ै')):
					res = ''
				elif c_cur == '}' and any(p_cur.endswith(s) for s in ('ो', 'ौ', 'े', 'ै')):
					res = ''
				elif c_cur in ('g', 'x') and devanagariRepair.hasDevanagari(p_cur) and char_off == len(word) - 1:
					res = ''
				elif cleaned_word:
					if len(word) == len(cleaned_word):
						res = cleaned_word[char_off] if 0 <= char_off < len(cleaned_word) else orig_char
					else:
						import difflib
						sm = difflib.SequenceMatcher(None, word, cleaned_word)
						for tag, alo, ahi, blo, bhi in sm.get_opcodes():
							if alo <= char_off < ahi:
								if tag == "equal":
									res = cleaned_word[blo + (char_off - alo)]
								elif tag in ("replace", "insert"):
									sub_len = bhi - blo
									offset = char_off - alo
									res = cleaned_word[blo + offset] if offset < sub_len else ""
								elif tag == "delete":
									res = ""
								break

		# 6. Fallback standalone character mapping
		if res is None:
			if orig_char.isdigit():
				res = orig_char
			elif inLegacy and orig_char in legacyFonts.PREETI_MAP:
				res = legacyFonts.PREETI_MAP.get(orig_char)
			elif devanagariRepair.hasDevanagari(orig_char):
				res = devanagariRepair.composeMatras(orig_char)

		if res is not None:
			# converter-internal markers must never reach the speech
			res = res.replace("\ue001", "\u093f").replace("\ue002", "\u0930\u094d").replace("\ue003", "")
			if not res and orig_char.strip():
				# a key that is part of the sign before it (the े of ो) still says something: the
				# arrow key never lands on silence
				res = (legacyFonts.PREETI_MAP.get(orig_char) if inLegacy else None) or orig_char
			for idx, item in enumerate(fields):
				if isinstance(item, str):
					fields[idx] = res
		return fields

	def _lineToken(self, info, c, ctx):
		"""(word as written, word as the line reading says it) for the word under `info`, or None
		when that cannot be told. Character and word navigation use this so they always agree with
		line reading."""
		if not ctx:
			return None
		line, off = ctx
		try:
			raw = _unwrap(info)
			if self._readyIndex(raw.obj) is not None:
				# a PDF whose real text is known: words come from it, not from lining up tokens
				return None
			li = raw.copy()
			li.expand(textInfos.UNIT_LINE)
			fc = _formatCopy()
			fc["reportFontName"] = True
			fields = li.getTextWithFields(fc)
			orig = "".join(f for f in fields if isinstance(f, str))
			key = ("tokverdict", orig, self._inContext(), c["mode"], c["encoding"])
			cached = self._cache.get_(key)
			if cached is None:
				out = self._convertFieldList(li, list(fields), c, unit=textInfos.UNIT_LINE)
				conv = "".join(f for f in out if isinstance(f, str))
				cached = (orig, conv)
				self._cache.put(key, cached)
			orig, conv = cached
			if orig.rstrip("\r\n") != line.rstrip("\r\n"):
				return None
			toks = [m for m in re.finditer(r"\S+", orig)]
			ctoks = conv.split()
			if len(toks) != len(ctoks):
				return None
			for m, ct in zip(toks, ctoks):
				t = m.group(0)
				if ct != t and not any(ch.isascii() or "\u0900" <= ch <= "\u097f" for ch in t):
					return None  # the tokens do not line up (a bullet or sign left out of the reading)
				if m.start() <= off < m.end():
					return m.group(0), ct
		except Exception:
			log.debugWarning("Nepali Reader: could not decide the word for navigation", exc_info=True)
		return None

	def _lineTokenVerdict(self, info, c, ctx):
		"""True if the word under `info` is converted when its line is read, False if reading the line
		leaves it as it is (English, numbers), None if that cannot be told."""
		tok = self._lineToken(info, c, ctx)
		if tok is None:
			return None
		return tok[1] != tok[0]

	def _wordLooksLegacy(self, word, c):
		"""Fallback when the line cannot be examined: is this ASCII word Preeti?"""
		try:
			core = detector._core(word)
			if not core or not any(ch.isascii() and ch.isalpha() for ch in core):
				return False
			if detector.isEnglishWord(core.lower()):
				return False
			return detector.looksLegacy(word, self._inContext() or c["encoding"], context=bool(self._inContext()))
		except Exception:
			return True

	def _convertFieldsInner(self, info, formatConfig, c, unit=None):
		obj = getattr(info, "obj", None)
		if self._isPdfViewerUiControl(obj):
			return info.getTextWithFields(formatConfig)
		fields = self._convertFieldsCore(info, formatConfig, c, unit=unit)
		if self._isPdfWindow(obj):
			fields = self._filterPdfViewerTableFields(info, fields)
		return self._withLayout(info, fields, unit)

	def _convertFieldsCore(self, info, formatConfig, c, unit=None):
		try:
			rawText = _memoText(info)
			if rawText:
				self._docState().recordWords(rawText)
		except Exception:
			rawText = ""
		self._lastRaw = rawText

		if unit == textInfos.UNIT_CHARACTER:
			return self._resolveCharacter(info, formatConfig, c)

		if unit == getattr(textInfos, "UNIT_WORD", "word") and rawText.strip() and rawText.isascii() and c["mode"] != "off":
			# a word is read as the line reading reads it: English stays English, Preeti is converted
			# (also a number such as !(*) or @)&@ that the word alone cannot show to be Preeti)
			tok = self._lineToken(info, c, self._lineContext(info))
			if tok is not None:
				orig, conv = tok
				if conv == orig:
					# kept as line reading keeps it (English, a number): the speech filter must not
					# turn it into Nepali afterwards ("o," and "I/We" of a PDF still being read)
					self._noteEnglish([orig] + rawText.split())
					return info.getTextWithFields(formatConfig)
				if rawText.strip() == orig:
					fields = list(info.getTextWithFields(formatConfig))
					done = False
					for i, f in enumerate(fields):
						if isinstance(f, str):
							if not done:
								fields[i] = f.replace(orig, conv) if orig in f else conv
								done = True
							else:
								fields[i] = ""
					if done:
						return fields

		wantFont = c["useFontNames"] and c["mode"] != "off"
		fc = formatConfig
		if wantFont:
			fc = _formatCopy(formatConfig or None)
			fc["reportFontName"] = True
		fields = info.getTextWithFields(fc)
		try:
			fields = self._convertFieldList(info, fields, c, unit=unit)
		except Exception:
			log.error("Nepali Reader: conversion failed", exc_info=True)
			diag.exception("conversion failed")
			return fields
		if unit == getattr(textInfos, "UNIT_WORD", "word") and len(rawText.strip()) == 1 and not (rawText.strip().isascii() and rawText.strip().isalnum()) and not devanagariRepair.hasDevanagari(rawText) and c["mode"] != "off":
			fields = self._oneKeyWord(info, formatConfig, c, fields, rawText)
		return fields

	def _oneKeyWord(self, info, formatConfig, c, fields, rawText):
		"""A word of one character (NVDA's word for a Preeti sign key of a PDF line, | of k|:tfjgf)
		that word reading left as it is: what character reading says for it, so moving by word
		and selecting the word say the same."""
		try:
			said = "".join(f for f in fields if isinstance(f, str))
			if said.strip() != rawText.strip() or not self._isPdfWindow(info.obj):
				return fields
			ch = _unwrap(info).copy()
			ch.collapse()
			lead = len(rawText) - len(rawText.lstrip())
			if lead:
				ch.move(textInfos.UNIT_CHARACTER, lead)
			ch.expand(textInfos.UNIT_CHARACTER)
			got = "".join(f for f in self._resolveCharacter(ch, formatConfig, c) if isinstance(f, str))
			if not got.strip() or got.strip() == rawText.strip():
				return fields
			new = rawText.replace(rawText.strip(), got.strip(), 1)
			out = list(fields)
			done = False
			for i, f in enumerate(out):
				if isinstance(f, str):
					out[i] = "" if done else new
					done = True
			return out
		except Exception:
			diag.exception("one key word")
			return fields

	def _lineWords(self, info, idx, raw):
		"""The index words of the text of a TextInfo, each line at its own place in the document
		(a line that occurs several times - "० ० १ घाइतेलाई उपचारको लागि" in three rows - is placed
		by the lines around it). A line not found exactly is looked up as reading looks it up."""
		spans = _lineSpans(info)
		if spans is not None:
			# each line (or the part of it in the range: a table cell that starts mid-line) placed
			# through the whole line and the lines around it
			ids = []
			for line, text, off, length in spans:
				whole = off == 0 and length >= len(text.rstrip("\r\n"))
				got = idx.locate(text, lambda line=line: _neighbourLine(line, False), lambda line=line: _neighbourLine(line, True),
					part=None if whole else (off, max(1, length)), where=getattr(line, "_startOffset", None))
				if got is None:
					idx.touched = []
					try:
						self._indexText(None, idx, text[off:off + length] if not whole else text)
					finally:
						got = idx.touched
						idx.touched = None
				ids.extend(got or ())
			return ids
		lines = [ln for ln in raw.splitlines() if pdfText.keyOf(ln)]
		ids = []
		for k, ln in enumerate(lines):
			before = (lambda k=k: lines[k - 1]) if k > 0 else (lambda: _neighbourLine(info, False))
			after = (lambda k=k: lines[k + 1]) if k + 1 < len(lines) else (lambda: _neighbourLine(info, True))
			got = idx.locate(ln, before, after)
			if got is None:
				idx.touched = []
				try:
					self._indexText(None, idx, ln)
				finally:
					got = idx.touched
					idx.touched = None
			ids.extend(got or ())
		return ids

	def _pieceWords(self, info, idx):
		"""The index words of a word or character the user moved to, placed through its line (the
		same place line reading gives it)."""
		try:
			rawInfo = _unwrap(info)
			line = _memoLine(rawInfo)
			text = _memoText(line)
			off = _offsetIn(line, text, rawInfo)
			if off is None:
				pre = line.copy()
				pre.setEndPoint(rawInfo, "endToStart")
				off = len(_memoText(pre))
			length = max(1, len(_memoText(rawInfo)))
		except Exception:
			return None
		if not pdfText.keyOf(text):
			return None
		got = idx.locate(text, lambda: _neighbourLine(line, False), lambda: _neighbourLine(line, True), part=(off, length),
			where=getattr(line, "_startOffset", None))
		if got is None:
			# a line not found exactly: its words only if they are all in one cell
			lineIds = self._lineWords(line, idx, text)
			groups = pdfLayout.lineGroups(idx, lineIds or [])
			if len(groups) == 1:
				return groups[0][1][:1]
		return got

	def _withLayout(self, info, fields, unit=None):
		"""A PDF's tables and headings where they are on the page. Chrome and Edge give NVDA a PDF's
		text as plain lines: the cells of a table and the headings the PDF itself defines are given
		to NVDA here as its own table cell and heading fields, around exactly the words they hold,
		so NVDA reports them as it does on any web page (row, column, header cells, heading level,
		per its document formatting settings, only when they change). Nothing is added when the
		viewer reports them itself, or when the line's words cannot be placed exactly."""
		try:
			obj = info.obj
			if not self._isPdfWindow(obj):
				return fields
			idx = self._readyIndex(obj)
			layout = getattr(idx, "layout", None) if idx is not None else None
			if not layout or not (layout.get("tables") or layout.get("heads") or layout.get("styles") or layout.get("paras")):
				return fields
			roles = _structureRoles()
			if roles is None:
				return fields
			raw = _memoText(_unwrap(info))
			if not pdfText.keyOf(raw):
				return fields
			if unit in (textInfos.UNIT_CHARACTER, getattr(textInfos, "UNIT_WORD", "word")):
				ids = self._pieceWords(info, idx)
			else:
				ids = self._lineWords(info, idx, raw)
			if not ids:
				return fields
			text = "".join(f for f in fields if isinstance(f, str))
			piece = unit in (textInfos.UNIT_CHARACTER, getattr(textInfos, "UNIT_WORD", "word"))
			if piece:
				# a character or a word: all of it is in the one word it belongs to
				ids = ids[:1]
			# bold, italic, underline as the page draws them (the viewer's own formatting stays)
			changes = pdfLayout.pieceStyle(idx, ids[0]) if piece else pdfLayout.styleChanges(text, idx, ids)
			if changes:
				fields = _applyStyles(fields, changes)
			groups = pdfLayout.lineGroups(idx, ids)
			if not any(ctx for ctx, _ids in groups):
				return fields
			tableRoles = {roles.get("table"), roles.get("cell"), roles.get("columnheader"), roles.get("rowheader")} - {None}
			hasCellGroup = any(ctx and ctx[0] == "cell" for ctx, _ids in groups)
			mine = set(roles.values())
			for f in fields:
				if isinstance(f, textInfos.FieldCommand) and f.command == "controlStart" and f.field:
					r = f.field.get("role")
					if hasCellGroup and r in tableRoles:
						return self._filterPdfViewerTableFields(info, fields)
					if not hasCellGroup and r in mine:
						return self._filterPdfViewerTableFields(info, fields)
			offs = [0] if piece and len(groups) == 1 else pdfLayout.groupOffsets(text, idx, groups)
			if offs is None:
				diag.write("layout: words not placed in %r" % text[:80])
				return fields
			new = _insertStructure(fields, groups, offs, idx, roles)
			if new is None:
				diag.write("layout: fields not nested in %r" % text[:80])
				return fields
			if not conf().get("announceTableHeaders", True):
				for f in new:
					if isinstance(f, textInfos.FieldCommand) and f.command == "controlStart" and f.field:
						f.field.pop("table-columnheadertext", None)
						f.field.pop("table-rowheadertext", None)
			return new
		except Exception:
			diag.exception("layout fields")
			return fields

	@staticmethod
	def _mergeRuns(fields):
		"""Word and other apps cut a line into pieces at spelling-error marks, bookmarks and similar
		format changes. A Preeti/Devanagari word cut in the middle cannot be converted, so the pieces
		of one line that share the same font are joined into the first piece.
		Also handles Word's editable-mode font fallback where Preeti punctuation/symbol keys
		(] / : " [ { ; + .) get tagged as Mangal or another non-legacy font mid-word or on a Preeti line."""
		out = list(fields)
		# Detect if this field list has an active legacy font (e.g. Preeti)
		legacy_key = None
		for item in out:
			if isinstance(item, textInfos.FieldCommand) and item.command == "formatChange":
				name = _fontName(item.field)
				enc = legacyFonts.encodingForFontName(name) if name else None
				if enc:
					legacy_key = ((name or "").split(",")[0].strip().lower() or None, enc)
					break

		def _isFallbackPreetiPiece(txt, prev_was_legacy, next_is_legacy):
			if not txt or devanagariRepair.hasDevanagari(txt):
				return False
			if not all(ord(ch) < 256 or ch in legacyFonts.PREETI_MAP or ch in "÷–—‘’“”ˆ˜•…‰‹›" for ch in txt):
				return False
			# Glued directly to a legacy run without whitespace, or pure punctuation/Preeti symbol keys
			if prev_was_legacy and not txt[:1].isspace():
				return True
			if next_is_legacy and not txt[-1:].isspace():
				return True
			stripped = txt.strip()
			if stripped and not any(ch.isalpha() for ch in stripped):
				return True
			return False

		if legacy_key is not None:
			# Map each item index to its effective (fontLower, enc)
			eff_keys = []
			cur_k = (None, None)
			for item in out:
				if isinstance(item, textInfos.FieldCommand) and item.command == "formatChange":
					name = _fontName(item.field)
					cur_k = ((name or "").split(",")[0].strip().lower() or None, legacyFonts.encodingForFontName(name) if name else None)
				elif not (isinstance(item, str) or (isinstance(item, textInfos.FieldCommand) and item.command == "formatChange")):
					cur_k = (None, None)
				eff_keys.append(cur_k)

			# Replace formatChange fields for fallback-split ASCII pieces so _convertFieldList sees legacy encoding
			new_out = []
			cur_k = (None, None)
			last_fc_idx = None
			for idx_i, item in enumerate(out):
				if isinstance(item, textInfos.FieldCommand) and item.command == "formatChange":
					name = _fontName(item.field)
					cur_k = ((name or "").split(",")[0].strip().lower() or None, legacyFonts.encodingForFontName(name) if name else None)
					last_fc_idx = len(new_out)
					new_out.append(item)
				elif isinstance(item, str) and cur_k[1] is None and item:
					# Check adjacent text items: only a piece that touches the legacy text, with no
					# space between, is part of its word (an English word after a space is not)
					prev_leg = False
					for j in range(idx_i - 1, -1, -1):
						if isinstance(out[j], str) and out[j]:
							prev_leg = eff_keys[j][1] is not None and not out[j][-1:].isspace()
							break
						elif not isinstance(out[j], textInfos.FieldCommand) or out[j].command != "formatChange":
							break
					next_leg = False
					for j in range(idx_i + 1, len(out)):
						if isinstance(out[j], str) and out[j]:
							next_leg = eff_keys[j][1] is not None and not out[j][:1].isspace()
							break
						elif not isinstance(out[j], textInfos.FieldCommand) or out[j].command != "formatChange":
							break
					if _isFallbackPreetiPiece(item, prev_leg, next_leg):
						# Inherit legacy font for this piece
						if last_fc_idx is not None:
							fcopy = dict(new_out[last_fc_idx].field or {})
							fcopy["font-name"] = legacy_key[0]
							new_out[last_fc_idx] = textInfos.FieldCommand("formatChange", fcopy)
						else:
							new_out.append(textInfos.FieldCommand("formatChange", {"font-name": legacy_key[0]}))
						cur_k = legacy_key
					new_out.append(item)
				else:
					last_fc_idx = None
					new_out.append(item)
			out = new_out

		groups = []
		cur = None
		key = (None, None)
		lastWasText = False
		for i, item in enumerate(out):
			if isinstance(item, str):
				if not item:
					continue
				# only a piece that continues a word is joined: at a space the pieces stay apart,
				# so a bold or underlined word keeps its formatting where it is
				midWord = cur is not None and not out[cur[1][-1]][-1:].isspace() and not item[:1].isspace()
				if cur is not None and cur[0] == key and lastWasText and midWord:
					cur[1].append(i)
				elif legacy_key is not None and groups and groups[-1][0] == key and key[1] is not None and item.strip() in (".", "÷") and len(groups[-1][1]) >= 1:
					# Keep trailing Preeti danda (.) or slash (÷) with the preceding legacy word across a space
					if cur is not None and out[cur[1][-1]].isspace() and len(groups) >= 2 and groups[-2][0] == key:
						groups[-2][1].extend(cur[1])
						groups.pop()
						cur = groups[-1]
						cur[1].append(i)
					else:
						cur = (key, [i])
						groups.append(cur)
				else:
					cur = (key, [i])
					groups.append(cur)
				lastWasText = True
			elif isinstance(item, textInfos.FieldCommand) and item.command == "formatChange":
				name = _fontName(item.field)
				newKey = ((name or "").split(",")[0].strip().lower() or None, legacyFonts.encodingForFontName(name) if name else None)
				if newKey != key:
					key = newKey
					lastWasText = False
				# same font: spelling-error and similar marks do not break the line
			else:
				lastWasText = False
				cur = None
		for _key, idx in groups:
			if len(idx) > 1:
				out[idx[0]] = "".join(out[k] for k in idx)
				for k in idx[1:]:
					out[k] = ""
		return out

	def _learnDocument(self, obj, st):
		"""Read the damaged document's whole text once and learn its letter swaps in the background."""
		if not self._attached or not self._isPdfWindow(obj):
			return
		gen = self._generation
		try:
			ti = getattr(obj, "treeInterceptor", None)
			src = ti if ti is not None else obj
			text = src.makeTextInfo(textInfos.POSITION_ALL).text or ""
		except Exception:
			log.debugWarning("Nepali Reader: could not read the whole document", exc_info=True)
			return
		text = text[:300000]

		def work():
			try:
				# (20 s of processor time on a 40-page act: it gives way to NVDA at every word)
				swaps = devanagariRepair.learnDocumentSwaps(text, pause=_Yield(stopped=lambda: not self._current(gen)))
				if not self._current(gen):
					return
			except _Stopped:
				return
			except Exception:
				log.error("Nepali Reader: learning failed", exc_info=True)
				return
			try:
				st.swaps = swaps
				log.debug("Nepali Reader: learned %d swaps for this document" % len(st.swaps))
				if st.swaps:
					# Translators: said once when the add-on has worked out a damaged document's pattern
					wx.CallAfter(ui.message, _("Nepali Reader: learned this document's letter pattern"))
			except Exception:
				log.error("Nepali Reader: learning failed", exc_info=True)

		threading.Thread(target=work, name="NepaliReaderLearn", daemon=True).start()

	def _docState(self):
		key = self._foregroundKey()
		st = self._docs.get_(key)
		if st is None:
			st = _DocState()
			self._docs.put(key, st)
		return st

	def _pdfIsUnicode(self):
		"""The PDF in the foreground window is not a Preeti/Kruti Dev one: its text so far is Unicode
		Nepali, or its file has no legacy font."""
		key = self._foregroundKey()
		st = self._docs.get_(key)
		if st is not None and st.isUnicodeDocument:
			return True
		pst = self._pdfs.get_(key)
		idx = pst.index if pst is not None and pst.status == "ready" else None
		fonts = ((getattr(idx, "stats", None) or {}).get("fonts") or []) if idx is not None else []
		return bool(fonts) and not any(f[1] for f in fonts)

	def _isBrokenDoc(self):
		st = self._docs.get_(self._foregroundKey())
		return bool(st and st.broken)

	def _convertFieldList(self, info, fields, c, unit=None):
		mode = c["mode"]
		repair = c["repairUnicode"]
		fields = self._mergeRuns(fields)
		# 1. find each text run and the font that applies to it
		runs = []  # (index, text, fontKnown, encoding)
		fontKnown = False
		curEnc = None
		unicodeFont = False
		inPdfUi = False
		pdfUiIndices = set()
		pdfWin = self._isPdfWindow(info.obj)
		for i, item in enumerate(fields):
			if isinstance(item, str):
				if pdfWin and len(item) >= 9:
					# a heading drawn three or four times over itself (fake bold), given that often
					once = devanagariRepair.collapseOverprint(item)
					if once != item:
						fields[i] = item = once
				if not curEnc and "&" in item and ";" in item and any(ent in item for ent in ("&#", "&amp;", "&quot;", "&gt;", "&lt;", "&apos;")):
					import html
					fields[i] = item = html.unescape(item)
				if item and "\u00e0" in item:
					dec = devanagariRepair.decodeMojibake(item)
					if dec != item:
						fields[i] = item = dec
				if inPdfUi:
					pdfUiIndices.add(i)
					s_item = item.strip()
					if s_item in ("ज्ञ", "द्द", "द्ध"):
						fields[i] = item = {"ज्ञ": "१", "द्द": "२", "द्ध": "४"}[s_item]
				if item:
					runs.append((i, item, "unicode" if unicodeFont else fontKnown, curEnc))
			elif isinstance(item, textInfos.FieldCommand) and item.command == "formatChange":
				name = _fontName(item.field)
				fontKnown = bool(name)
				curEnc = legacyFonts.encodingForFontName(name) if name else None
				lower = (name or "").lower()
				unicodeFont = bool(name) and any(f in lower for f in UNICODE_DEVANAGARI_FONTS)
			elif isinstance(item, textInfos.FieldCommand) and item.command == "controlStart" and item.field:
				ctrlName = ((item.field.get("name") or "") + " " + (item.field.get("description") or "")).lower()
				if any(n in ctrlName for n in ("page number", "zoom", "fit to page", "rotate", "download", "print", "more actions", "current page")):
					inPdfUi = True
				for attr in ("table-rowheadertext", "table-columnheadertext", "name", "description", "value"):
					val = item.field.get(attr)
					if isinstance(val, str) and val:
						if not curEnc and "&" in val and ";" in val and any(ent in val for ent in ("&#", "&amp;", "&quot;", "&gt;", "&lt;", "&apos;")):
							import html
							val = html.unescape(val)
							item.field[attr] = val
						if curEnc and not inPdfUi:
							conv = legacyFonts.convert(val, curEnc)
							if conv and conv != val:
								item.field[attr] = conv
						elif self._isPdfWindow(info.obj) and not inPdfUi and detector.looksLegacy(val, "preeti"):
							conv = detector.convertMixed(val, legacyFonts.preetiFamilyToUnicode)
							if conv and conv != val:
								item.field[attr] = conv
						elif devanagariRepair.hasDevanagari(val) or val.strip() in ("ज्ञ", "द्द", "द्ध"):
							val_clean = devanagariRepair.cleanShuffled(val)
							if val_clean and val_clean != val:
								item.field[attr] = val_clean
			elif isinstance(item, textInfos.FieldCommand) and item.command == "controlEnd":
				inPdfUi = False
		if not runs:
			return fields
		out = list(fields)
		changed = False
		rebuilt = {}  # index -> True when the text came from the PDF file itself
		# text pieces that belong together: a line cut by format changes is joined, but
		# never across headings, links, list items or other controls (joining those put
		# one heading's text into another and left the other empty)
		groups = []
		cur = []
		runAt = {r[0]: r for r in runs}
		for i, item in enumerate(fields):
			if i in runAt:
				cur.append(runAt[i])
			elif isinstance(item, textInfos.FieldCommand) and item.command == "formatChange":
				continue
			elif isinstance(item, str):
				continue
			else:
				if cur:
					groups.append(cur)
				cur = []
		if cur:
			groups.append(cur)

		if self._isPdfWindow(info.obj):
			idx = self._pdfIndex(info.obj)
			if idx is not None:
				for grp in groups:
					whole = "".join(t for _i, t, _k, _e in grp)
					try:
						new = self._indexText(info if len(groups) == 1 else None, idx, whole)
					except Exception:
						log.debugWarning("Nepali Reader: PDF text lookup failed", exc_info=True)
						new = None
					if new is None:
						continue
					if len(grp) > 1 and new != whole:
						# several runs (a bold word, a change of font): each keeps its own text when
						# every run can be looked up by itself and together they say the same, so
						# NVDA still announces bold, italic or the font at the right word
						per = self._perRunText(idx, grp, new)
						if per is not None:
							for (i, _t, _k, _e), nt in zip(grp, per):
								rebuilt[i] = bool(nt and (devanagariRepair.hasDevanagari(nt) or nt != _t))
								if nt != _t:
									out[i] = nt
									changed = True
							continue
					first = grp[0][0]
					rebuilt[first] = bool(new and (devanagariRepair.hasDevanagari(new) or new != whole))
					if new != whole:
						out[first] = new
						for i, _t, _k, _e in grp[1:]:
							out[i] = ""
						changed = True
					for i, _t, _k, _e in grp[1:]:
							rebuilt[i] = False
				runs = [r for r in runs if r[0] not in rebuilt]
				if rebuilt and not runs:
					return self._withLanguage(out, rebuilt, c, unit=unit)

		webPage = repair and self._isWebNonPdf(info.obj)
		pdfLayer = repair and not webPage and self._isPdfWindow(info.obj)
		if repair:
			st = self._docState()
			if pdfLayer:
				devanagariRepair.setDocumentSwaps(st.swaps, (id(st), len(st.swaps)))
			# the moved-sign pattern is learned per document (window)
			devanagariRepair.setDocumentPattern(id(st))
			for grp in groups:
				active = [r for r in grp if r[0] not in rebuilt]
				if not active:
					continue
				whole = "".join(t for _i, t, _k, _e in grp)
				if not devanagariRepair.hasDevanagari(whole):
					continue
				hasPureAsciiLetters = any(not devanagariRepair.hasDevanagari(t) and any(ch.isascii() and ch.isalpha() for ch in t) for _i, t, _k, _e in grp)
				if len(grp) > 1 and not hasPureAsciiLetters:
					conv = devanagariRepair.cleanShuffled(whole)
					fixed = devanagariRepair.repairIn(conv, pdf=pdfLayer, brokenDoc=self._isBrokenDoc())
					if pdfLayer:
						st.unicodeWords += sum(1 for w in whole.split() if devanagariRepair.hasDevanagari(w))
						st.observe(whole)
						if st.broken:
							st.afterRepair(fixed)
							pst = self._pdfs.get_(self._foregroundKey())
							if not st.learning and (pst is None or pst.status == "none"):
								st.learning = True
								wx.CallAfter(self._learnDocument, info.obj, st)
					elif not webPage:
						st.observeTyped(whole)
					if fixed != whole:
						first = grp[0][0]
						out[first] = fixed
						for i, _t, _k, _e in grp[1:]:
							out[i] = ""
						changed = True
						rebuilt[first] = True
						for i, _t, _k, _e in grp[1:]:
							rebuilt[i] = False
				else:
					for i, text, known, enc in active:
						if not devanagariRepair.hasDevanagari(text):
							continue
						conv = devanagariRepair.cleanShuffled(text)
						fixed = devanagariRepair.repairIn(conv, pdf=pdfLayer, brokenDoc=self._isBrokenDoc())
						if pdfLayer:
							st.unicodeWords += sum(1 for w in text.split() if devanagariRepair.hasDevanagari(w))
							st.observe(text)
							if st.broken:
								st.afterRepair(fixed)
								pst = self._pdfs.get_(self._foregroundKey())
								if not st.learning and (pst is None or pst.status == "none"):
									st.learning = True
									wx.CallAfter(self._learnDocument, info.obj, st)
						elif not webPage:
							st.observeTyped(text)
						if fixed != text:
							out[i] = fixed
							changed = True
							rebuilt[i] = True
			runs = [r for r in runs if r[0] not in rebuilt]
		if mode == "off":
			if rebuilt or (c["switchLanguage"] and any(devanagariRepair.hasDevanagari(x) for x in out if isinstance(x, str))):
				return self._withLanguage(out, rebuilt, c, unit=unit)
			return out if changed else fields
		# 2. decide which runs are legacy text and with which encoding
		convert = {}  # index -> (encoding, protectEnglish)
		trustedRuns = set()
		unknown = []
		symRuns = []
		anyKnownFont = False
		inPdf = self._isPdfWindow(info.obj)
		ctxEnc = self._inContext()
		for i, text, known, enc in runs:
			if i in pdfUiIndices or not any(ch in _LEGACY_TRIGGER for ch in text):
				continue
			if not enc and _ADDRESS.search(text) and (not pdfWin or " " not in text.strip()):
				continue  # an address (u+sanrakshan+ain+pdf&oq=… was read as Preeti)
			if enc:
				convert[i] = (enc, False)  # the font says so
				trustedRuns.add(i)
			elif mode == "always":
				convert[i] = (self._inContext() or c["encoding"], False)
			elif known == "unicode":
				if devanagariRepair.hasDevanagari(text):
					continue  # Mangal, Kalimati, Nirmala...: real Unicode text
				if not any(ch.isascii() and ch.isalpha() for ch in text):
					if ctxEnc and not self._docState().isUnicodeDocument and any(ch in "!@#$%^&*()+=~`_{}[]\\|/<>?0123456789." for ch in text):
						symRuns.append((i, text, ctxEnc))
					continue
				if detector.looksLegacy(text, ctxEnc or c["encoding"], context=bool(ctxEnc)):
					unknown.append((i, text))
				continue
			elif devanagariRepair.hasDevanagari(text):
				if any(ch.isascii() and ch.isalpha() for ch in text) or any(detector.isPreetiSymbolNumber(w, hasDeva=True) for w in text.split()):
					anyKnownFont = anyKnownFont or bool(known)
					unknown.append((i, text))
				continue
			elif not any(ch.isascii() and ch.isalpha() for ch in text):
				# numbers/symbols: if in confirmed legacy context, convert!
				# numbers/symbols alone: they are Preeti only when the text next to them is Preeti
				# (decided below), never next to Unicode Nepali or English: "(राजनीतिक)" keeps "("
				if ctxEnc and not self._docState().isUnicodeDocument and not known and (detector.isPreetiSymbolNumber(text) or any(detector.isPreetiSymbolNumber(w) for w in text.split())):
					convert[i] = (enc or ctxEnc or c["encoding"] or "preeti", False)
					continue
				isUniDoc = self._docState().isUnicodeDocument
				if not isUniDoc and ctxEnc and any(ch in "!@#$%^&*()+=~`_{}[]\\|/<>?0123456789." for ch in text):
					symRuns.append((i, text, ctxEnc))
				continue
			else:
				# no font, or an ordinary font (Calibri, Arial...): Preeti text is often left in
				# the wrong font, so the text itself is checked
				anyKnownFont = anyKnownFont or bool(known)
				unknown.append((i, text))
		if unknown:
			isUniDoc = self._docState().isUnicodeDocument
			isWeb = self._isWebNonPdf(info.obj)
			if not (c["webFontOnly"] and isWeb):
				self._decideUnknown(info, unknown, convert, c, allowVisual=inPdf or not anyKnownFont, isUnicodeDoc=isUniDoc)
			else:
				# Web non-PDF: convert only if strongly legacy
				self._decideUnknown(info, unknown, convert, c, allowVisual=False, isUnicodeDoc=True)
		if symRuns:
			order = [r[0] for r in runs]
			texts = {r[0]: r[1] for r in runs}
			for i, text, useEnc in symRuns:
				k = order.index(i)
				near = [order[j] for j in (k - 1, k + 1) if 0 <= j < len(order)]
				if not near or any(devanagariRepair.hasDevanagari(texts[j]) for j in near):
					continue
				if all(j in convert for j in near):
					conv = legacyFonts.convert(text, useEnc)
					if conv and conv != text:
						convert[i] = (useEnc, False)
		if not convert:
			if rebuilt or (c["switchLanguage"] and any(devanagariRepair.hasDevanagari(x) for x in out if isinstance(x, str))):
				return self._withLanguage(out, rebuilt, c, unit=unit)
			return out if changed else fields
		# 3. convert, marking the language so the voice can switch
		result = []
		lastFormat = None
		switchLang = c["switchLanguage"]
		usedEnc = None
		count = 0
		for i, item in enumerate(out):
			if isinstance(item, textInfos.FieldCommand) and item.command == "formatChange":
				lastFormat = item.field
				result.append(item)
				continue
			if i in convert and isinstance(item, str):
				enc, protect = convert[i][0], convert[i][1]
				if len(convert[i]) > 2:
					newText = detector.convertTokens(convert[i][2], lambda t: legacyFonts.convert(t, enc) or t)
				else:
					newText = self._convertRun(item, enc, protect, trusted=i in trustedRuns)
				if newText != item:
					count += len(newText.split())
					usedEnc = enc
					if switchLang:
						if unit == textInfos.UNIT_CHARACTER:
							result.append(newText)
						else:
							result.append(self._formatWithLanguage(lastFormat, legacyFonts.languageForEncoding(enc)))
							result.append(newText)
							result.append(self._formatWithLanguage(lastFormat, None, restore=True))
					else:
						result.append(newText)
					continue
			if switchLang and isinstance(item, str) and (rebuilt.get(i) or devanagariRepair.hasDevanagari(item)):
				if unit == textInfos.UNIT_CHARACTER:
					result.append(item)
					continue
				curLang = (lastFormat.get("language") or "").lower() if lastFormat else ""
				isNe = multilangIntegration.isNepaliDevanagari(item) or bool(rebuilt.get(i))
				if not curLang.startswith("ne") and (isNe or not curLang.startswith("hi")):
					result.append(self._formatWithLanguage(lastFormat, "ne"))
					result.append(item)
					result.append(self._formatWithLanguage(lastFormat, None, restore=True))
					continue
			result.append(item)
		if usedEnc and c["mode"] == "auto" and count >= 2:
			self._setContext(usedEnc)
		return result

	def _withLanguage(self, out, rebuilt, c, unit=None):
		"""Mark text containing Devanagari (including rebuilt PDF text) as Nepali so synthesizers speak text and numbers."""
		if not c["switchLanguage"]:
			return out
		result = []
		lastFormat = None
		for i, item in enumerate(out):
			if isinstance(item, textInfos.FieldCommand) and item.command == "formatChange":
				lastFormat = item.field
				result.append(item)
				continue
			if isinstance(item, str) and (rebuilt.get(i) or devanagariRepair.hasDevanagari(item)):
				if unit == textInfos.UNIT_CHARACTER:
					result.append(item)
					continue
				curLang = (lastFormat.get("language") or "").lower() if lastFormat else ""
				isNe = multilangIntegration.isNepaliDevanagari(item) or bool(rebuilt.get(i))
				if not curLang.startswith("ne") and (isNe or not curLang.startswith("hi")):
					result.append(self._formatWithLanguage(lastFormat, "ne"))
					result.append(item)
					result.append(self._formatWithLanguage(lastFormat, None, restore=True))
					continue
			result.append(item)
		return result

	@staticmethod
	def _formatWithLanguage(baseField, language, restore=False):
		field = textInfos.FormatField()
		if baseField:
			field.update(baseField)
		if not restore:
			field["language"] = language
		return textInfos.FieldCommand("formatChange", field)

	def _convertRun(self, text, encoding, protectEnglish, trusted=False):
		key = ("run", text, encoding, protectEnglish, trusted)
		cached = self._cache.get_(key)
		if cached is not None:
			return cached
		lead = text[: len(text) - len(text.lstrip())]
		trail = text[len(text.rstrip()):]
		core = text.strip()
		if not core:
			return text
		if trusted:
			newText = lead + legacyFonts.convert(core, encoding, trusted=True) + trail
			self._cache.put(key, newText)
			return newText
		decisions = detector.forceDecide(core, protectEnglish=protectEnglish)
		newText = lead + detector.convertTokens(decisions, lambda s: legacyFonts.convert(s, encoding) or s) + trail
		if devanagariRepair.hasDevanagari(newText):
			newText = devanagariRepair.cleanShuffled(newText)
		self._cache.put(key, newText)
		return newText


	def _decideUnknown(self, info, unknown, convert, c, allowVisual=True, isUnicodeDoc=False):
		"""Runs with no font information (most PDFs): detector, window context and the screen check."""
		if _isCodeApp(info.obj):
			return
		joined = detector.cleanGluedTokens("".join(t for _, t in unknown))
		# window memory ("this document is Preeti") only for text without font information;
		# text in an ordinary font (Calibri...) is judged on its own words
		ctxEnc = self._inContext() if allowVisual else None
		encoding = ctxEnc or c["encoding"]
		used, decisions = self._detect(joined, encoding, bool(ctxEnc), c["autoDetectKruti"])
		legacyWords = sum(1 for t, f in decisions if f and not t.isspace())
		words = len(joined.split())
		verdict = None
		allEnglish = all(detector.isEnglishWord(detector._core(w)) for w in joined.split() if detector._core(w))
		if allEnglish:
			# English-looking words ("eft", "ag") are still Preeti when the screen shows Devanagari
			if not (allowVisual and c["visualCheck"] and words <= 3
					and self._visualVerdict(info, joined) == visualScript.DEVANAGARI):
				return
		if isUnicodeDoc and (legacyWords < 2 and legacyWords * 2 < words):
			hasStrong = any(f and (detector.isPreetiSymbolNumber(t) or detector.wordScore(t, used) >= detector.MIXED_WORD or detector._strongAlone(t, detector.wordScore(t, used), used)) for t, f in decisions if not t.isspace())
			if not hasStrong:
				return
		inPdf = self._isPdfWindow(info.obj)
		# the screen check is for English letters only (a line with Unicode Nepali shows Nepali on
		# screen whatever its English words are), and not needed once the PDF's own text is known
		hasDeva = devanagariRepair.hasDevanagari(joined)
		if allowVisual and c["visualCheck"] and not allEnglish and not hasDeva and (legacyWords or (ctxEnc and words <= 3) or (inPdf and self._readyIndex(info.obj) is None)):
			if legacyWords < 2 and not (legacyWords * 2 >= words and legacyWords >= 1):
				verdict = self._visualVerdict(info, joined)
		if verdict == visualScript.LATIN:
			return
		if verdict == visualScript.DEVANAGARI and self._mostlyLowerOrSymbols(joined):
			if not legacyWords:
				used = self._guessEncoding(joined, encoding, c["autoDetectKruti"])
			for i, _t in unknown:
				convert[i] = (used, False)
			return
		if ctxEnc and words == 1 and not detector.isEnglishWord(joined.strip().strip(".,:;")):
			# a single word / letter inside a document already confirmed as legacy (arrowing by character)
			for i, _t in unknown:
				convert[i] = (used, False)
			return
		if not legacyWords:
			# (one short word alone, in no Preeti document, is not converted: in an editor "e" was
			# read भ and "g" न. Three letters, or a Preeti sign key of its own, are needed)
			one = joined.strip().strip(".,:;")
			if words == 1 and (len(detector._core(one)) >= 3 or any(ch in detector._PREETI_SIGN_KEYS for ch in one)) and neLexicon.isLoaded() and not detector.isEnglishWord(one.lower()):
				conv_w = legacyFonts.convert(joined.strip(), used)
				if conv_w and (neLexicon.isWord(conv_w.strip(".,:;!?()[]{}")) or conv_w in (":", "५", "१", "२", "३", "४", "६", "७", "८", "९", "०")):
					for i, _t in unknown:
						convert[i] = (used, False)
					return
			return
		hasDeva = any("\u0900" <= c <= "\u097f" for c in joined)
		lineIsLegacy = not hasDeva and (legacyWords * 2 >= words or legacyWords >= 2)
		for i, text in unknown:
			if lineIsLegacy:
				# a Preeti line: convert its words, but keep words that clearly read as English
				part = detector.decide(text, used, context=True)
				if any(f for _, f in part):
					convert[i] = (used, True, part)
			else:
				# mixed line: convert only the words the detector picked
				part = detector.decide(text, used, context=False)
				if any(f for _, f in part):
					convert[i] = (used, True, part)

	@staticmethod
	def _mostlyLowerOrSymbols(text):
		letters = [ch for ch in text if ch.isascii() and ch.isalpha()]
		if not letters:
			return True
		return sum(1 for ch in letters if ch.isupper()) < 0.5 * len(letters)

	@staticmethod
	def _guessEncoding(text, default, autoKruti):
		if not autoKruti:
			return default
		words = text.split()
		other = "krutidev" if default != "krutidev" else "preeti"
		a = sum(detector.wordScore(w, default) for w in words)
		b = sum(detector.wordScore(w, other) for w in words)
		return other if b > a + 6 else default

	def _detect(self, text, encoding, inContext, autoKruti):
		key = ("det", text, encoding, inContext, autoKruti)
		cached = self._cache.get_(key)
		if cached is not None:
			return cached
		decisions = detector.decide(text, encoding, context=inContext)
		used = encoding
		if autoKruti and not any(f for _, f in decisions):
			other = "krutidev" if encoding != "krutidev" else "preeti"
			alt = detector.decide(text, other, context=False)
			# switch only when the other layout really reads better ("/fd ag" is Preeti राम बन)
			if any(f for _, f in alt) and self._guessEncoding(text, encoding, True) == other:
				decisions, used = alt, other
		result = (used, decisions)
		self._cache.put(key, result)
		return result


	# ------------------------------------------------------------------
	# scripts
	# ------------------------------------------------------------------

	@script(
		# Translators: input help for a command
		description=_("Turns Nepali mode on or off (reading Preeti, Kruti Dev and damaged Nepali PDFs correctly)"),
		category=CATEGORY,
		gesture="kb:NVDA+control+shift+space",
	)
	def script_toggleNepaliMode(self, gesture):
		on = self._toggleEnabled()
		tones.beep(880 if on else 330, 50)
		# Translators: announced when Nepali mode is switched on or off
		ui.message(_("Nepali mode on. Turn off with NVDA+Ctrl+Shift+Space for English typing or menus.") if on else _("Nepali mode off"))

	@script(
		# Translators: input help for a command
		description=_("Copies the selection; in Nepali mode the copied text is the correct Unicode Nepali"),
		category=CATEGORY,
		gesture="kb:control+c",
	)
	def script_copyFixed(self, gesture):
		focus = api.getFocusObject()
		ti = getattr(focus, "treeInterceptor", None) if focus else None
		# 1. BROWSE MODE:
		# Always delegate directly to NVDA's native treeInterceptor copy.
		# When Nepali mode is ON, our CursorManager / TextInfo hooks will automatically convert it.
		# When Nepali mode is OFF, native NVDA browse mode copies normally without interference.
		if ti is not None and not getattr(ti, "passThrough", True):
			if hasattr(ti, "script_copyToClipboard"):
				ti.script_copyToClipboard(gesture)
				return
			gesture.send()
			return

		# 2. FOCUS MODE:
		if not isOn():
			gesture.send()
			return

		src = focus
		info = None
		if src is not None:
			try:
				info = src.makeTextInfo(textInfos.POSITION_SELECTION)
			except Exception:
				info = None
		if info is not None and not info.isCollapsed:
			raw = info.text or ""
			new = self._plainText(info)
			target = new if (new and new != raw) else raw
			if devanagariRepair.hasDevanagari(target):
				cleaned = devanagariRepair.cleanShuffled(target)
				cleaned = devanagariRepair.repairIn(cleaned, pdf=self._isPdfWindow(src), brokenDoc=self._isBrokenDoc())
				if cleaned and cleaned != raw:
					_ownCopy(textInfos.convertToCrlf(cleaned), notify=True)
					return
			if not new or new == raw:
				c = conf()
				ctxEnc = self._inContext()
				defaultEnc = ctxEnc or c["encoding"]
				if c["mode"] != "off" and not self._docState().isUnicodeDocument:
					isPdf = self._isPdfWindow(src)
					conv = detector.convertMixed(raw, lambda t: legacyFonts.convert(t, defaultEnc) or t, encoding=defaultEnc, context=bool(ctxEnc or isPdf))
					if conv and conv != raw:
						new = conv
				if c["repairUnicode"] and new and devanagariRepair.hasDevanagari(new):
					new = devanagariRepair.repairIn(new, pdf=self._isPdfWindow(src), brokenDoc=self._isBrokenDoc())
			if new and new != raw:
				_ownCopy(textInfos.convertToCrlf(new), notify=True)
				return
		gesture.send()
		if focus is not None:
			wx.CallLater(300, self._fixClipboard, focus)

	def _fixClipboard(self, focus):
		"""After the application copied a selection of Preeti / damaged text, put the real text on
		the clipboard instead."""
		try:
			if not isOn():
				return
			if focus is None:
				focus = api.getFocusObject()
			src = focus
			ti = getattr(focus, "treeInterceptor", None)
			if ti is not None and not getattr(ti, "passThrough", True):
				src = ti  # browse mode: the selection is in the virtual document
			clip = api.getClipData() or ""
			if not clip:
				return
			if devanagariRepair.hasDevanagari(clip):
				cleaned = devanagariRepair.cleanShuffled(clip)
				cleaned = devanagariRepair.repairIn(cleaned, pdf=self._isPdfWindow(src), brokenDoc=self._isBrokenDoc())
				if cleaned and cleaned != clip:
					_ownCopy(textInfos.convertToCrlf(cleaned))
					return
			# what another program copied is changed only in a Preeti document or a PDF (never a
			# password, a code or an English text that merely looks like keys)
			ctxEnc = self._inContext()
			if conf()["mode"] != "off" and (ctxEnc or self._isPdfWindow(src)) and detector.looksLegacy(clip, ctxEnc or "preeti", context=True):
				enc = ctxEnc or conf()["encoding"]
				conv = detector.convertMixed(clip, lambda t: legacyFonts.convert(t, enc) or t, encoding=enc, context=True)
				if conv and conv != clip:
					_ownCopy(textInfos.convertToCrlf(conv))
		except Exception:
			log.debugWarning("Nepali Reader: could not fix the copied text", exc_info=True)

	@script(
		# Translators: input help for a command
		description=_("Cycles legacy Nepali/Hindi font reading between automatic, always convert and off"),
		category=CATEGORY,
	)
	def script_cycleMode(self, gesture):
		c = conf()
		mode = MODES[(MODES.index(c["mode"]) + 1) % len(MODES)]
		c["mode"] = mode
		if mode != "off":
			c["lastOnMode"] = mode
		self._syncMenu()
		self._cache.clear()
		self._clearContext()
		tones.beep({"off": 330, "auto": 660, "always": 880}[mode], 60)
		# Translators: announced when the conversion mode changes
		ui.message(_("Legacy fonts: {mode}").format(mode=MODE_LABELS[mode]))

	@script(
		# Translators: input help for a command
		description=_("Cycles the default legacy font: Preeti, Kantipur, Sagarmatha, Himali, PCS Nepali, Kruti Dev"),
		category=CATEGORY,
	)
	def script_cycleEncoding(self, gesture):
		c = conf()
		keys = list(ENCODING_LABELS)
		enc = keys[(keys.index(c["encoding"]) + 1) % len(keys)]
		c["encoding"] = enc
		self._cache.clear()
		self._clearContext()
		ui.message(ENCODING_LABELS[enc])

	@script(
		# Translators: input help for a command
		description=_(
			"Converts the selected text (or the clipboard if nothing is selected) from Preeti or Kruti Dev "
			"to Unicode, copies the result to the clipboard and reads it"
		),
		category=CATEGORY,
	)
	def script_convertSelection(self, gesture):
		text = ""
		try:
			obj = api.getFocusObject()
			ti = getattr(obj, "treeInterceptor", None)
			if ti and not getattr(ti, "passThrough", True):
				obj = ti
			info = obj.makeTextInfo(textInfos.POSITION_SELECTION)
			if not info.isCollapsed:
				text = info.text
		except Exception:
			pass
		if not text:
			try:
				text = api.getClipData()
			except Exception:
				text = ""
		if not text or text.isspace():
			# Translators: reported when there is nothing to convert
			ui.message(_("No selection or clipboard text to convert"))
			return
		c = conf()
		# an explicit request also works while Nepali mode is off; it needs the word lists
		self._ensureDictionary()
		encoding = self._inContext() or c["encoding"]
		try:
			fromPdf = self._isPdfWindow(api.getFocusObject())
		except Exception:
			fromPdf = False
		result = devanagariRepair.repairIn(text, pdf=fromPdf, brokenDoc=self._isBrokenDoc())
		decisions = detector.decide(result, encoding, context=True)
		if any(f for _, f in decisions):
			result = detector.convertTokens(decisions, lambda s: legacyFonts.convert(s, encoding) or s)
		elif any(ch.isascii() and ch.isalpha() for ch in result):
			# the user explicitly asked: convert everything except URLs and NVDA words
			result = detector.convertTokens(detector.forceDecide(result), lambda s: legacyFonts.convert(s, encoding) or s)
		_ownCopy(result)
		ui.message(result)

	@script(
		# Translators: input help for a command
		description=_("Opens Nepali Reader settings dialog"),
		category=CATEGORY,
		gesture="kb:NVDA+control+l",
	)
	def script_openSettings(self, gesture):
		import gui
		wx.CallAfter(gui.mainFrame.popupSettingsDialog, NVDASettingsDialog, NepaliReaderSettingsPanel)




class NepaliReaderSettingsPanel(SettingsPanel):
	# Translators: title of the settings panel
	title = _("Nepali Reader")

	def makeSettings(self, settingsSizer):
		c = conf()
		helper = guiHelper.BoxSizerHelper(self, sizer=settingsSizer)
		# Translators: settings label
		self.enabledCheck = helper.addItem(wx.CheckBox(self, label=_("Nepali mode (NVDA+Ctrl+Shift+Space)")))
		self.enabledCheck.SetValue(isOn())
		# Translators: guidance note in settings dialog
		helper.addItem(wx.StaticText(self, label=_(
			"Recommendation: Keep Nepali mode disabled (NVDA+Ctrl+Shift+Space) when working in English documents, "
			"programming, or navigating system menus. Enable it when reading Nepali text or PDFs."
		)))
		# Translators: settings label
		self.pdfCheck = helper.addItem(wx.CheckBox(self, label=_("For PDFs, read the PDF file itself to get the exact Nepali text")))
		self.pdfCheck.SetValue(c["pdfFile"])
		# Translators: settings label
		self.modeChoice = helper.addLabeledControl(_("Legacy font reading:"), wx.Choice, choices=[MODE_LABELS[m] for m in MODES])
		self.modeChoice.SetSelection(MODES.index(c["mode"]))
		# Translators: settings label
		self.encChoice = helper.addLabeledControl(_("Default legacy font:"), wx.Choice, choices=list(ENCODING_LABELS.values()))
		self.encChoice.SetSelection(list(ENCODING_LABELS).index(c["encoding"]))
		# Translators: settings label
		self.krutiCheck = helper.addItem(wx.CheckBox(self, label=_("Also detect Hindi Kruti Dev text automatically")))
		self.krutiCheck.SetValue(c["autoDetectKruti"])
		# Translators: settings label
		self.fontCheck = helper.addItem(wx.CheckBox(self, label=_("Use font names (Preeti, Kantipur, Kruti Dev...) when the application reports them")))
		self.fontCheck.SetValue(c["useFontNames"])
		# Translators: settings label
		self.repairCheck = helper.addItem(wx.CheckBox(self, label=_("Repair jumbled Unicode Devanagari from PDFs")))
		self.repairCheck.SetValue(c["repairUnicode"])
		# Translators: settings label
		self.langCheck = helper.addItem(wx.CheckBox(self, label=_("Mark converted text as Nepali/Hindi so the voice can switch language")))
		self.langCheck.SetValue(c["switchLanguage"])
		# Translators: settings label
		self.visualCheck = helper.addItem(wx.CheckBox(self, label=_("Check the screen to confirm Nepali/Hindi lines when no font name is available")))
		self.visualCheck.SetValue(c["visualCheck"])
		# Translators: settings label
		self.webCheck = helper.addItem(wx.CheckBox(self, label=_("On web pages and chat apps, convert only text whose font is Preeti, Kruti Dev or similar")))
		self.webCheck.SetValue(c["webFontOnly"])
		# Translators: settings label
		self.announceHeadersCheck = helper.addItem(wx.CheckBox(self, label=_("Announce table column and row headers when navigating PDF tables")))
		self.announceHeadersCheck.SetValue(c.get("announceTableHeaders", True))
		# Translators: settings label
		self.updateCheck = helper.addItem(wx.CheckBox(self, label=_("Automatically check for updates from GitHub")))
		self.updateCheck.SetValue(c.get("autoCheckUpdate", True))

	def onSave(self):
		c = conf()
		setOn(self.enabledCheck.GetValue())
		c["pdfFile"] = self.pdfCheck.GetValue()
		c["mode"] = MODES[self.modeChoice.GetSelection()]
		if c["mode"] != "off":
			c["lastOnMode"] = c["mode"]
		c["encoding"] = list(ENCODING_LABELS)[self.encChoice.GetSelection()]
		c["autoDetectKruti"] = self.krutiCheck.GetValue()
		c["useFontNames"] = self.fontCheck.GetValue()
		c["repairUnicode"] = self.repairCheck.GetValue()
		c["switchLanguage"] = self.langCheck.GetValue()
		c["visualCheck"] = self.visualCheck.GetValue()
		c["webFontOnly"] = self.webCheck.GetValue()
		c["announceTableHeaders"] = self.announceHeadersCheck.GetValue()
		c["autoCheckUpdate"] = self.updateCheck.GetValue()
		_menuSync[0]()
