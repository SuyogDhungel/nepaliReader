# -*- coding: utf-8 -*-
# Nepali Reader for NVDA - repairs Unicode Devanagari text as PDF viewers extract it.
#
# Many Nepali/Hindi PDFs (InDesign, Word "save as PDF", iLovePDF ...) carry a broken text
# layer: the page looks right but the text NVDA receives is wrong. The rules below are based
# on the kinds of faults, not on particular words; every rule matches only sequences that
# cannot occur in correct Devanagari, so correct Unicode text passes through unchanged.
#
#   fault                                   example (extracted)   repaired
#   vowel signs repeated                    नााराायणीी            नारायणी
#   replacement / private-use characters    जि\ufffdल्ला            जिल्ला
#   stray Latin letters inside a word       प्राधिcकरण            प्राधिकरण
#   two vowel signs on one letter           रहेकाे                 रहेका
#   vowel sign or virama after a space      रहेकाे ा, घ ् टना       रहेका, घटना
#   virama after a vowel sign / doubled     विपद्का्, छन््          विपद्का, छन्
#   consonant repeated after reph           वर्गग                  वर्ग
#   anusvara / candrabindu repeated         साँँझ                  साँझ
#   ि before its consonant                  िशक्षा, ि शक्षा         शिक्षा
#   word split by a space                   कुु ल, जि ल्ला          कुल, जिल्ला
#     (joined only when the joined form is a dictionary word and the pieces are not)
#
# No NVDA dependencies.

import re
import unicodedata

try:
	from . import neLexicon
	from . import glyphOrder
except ImportError:  # unit tests
	import neLexicon
	import glyphOrder

_CONS = "\u0915-\u0939\u0958-\u095f"
_CLUSTER = "[" + _CONS + "]\u093c?(?:\u094d[" + _CONS + "]\u093c?)*"
_SIGNS = "\u093e-\u094c\u0962\u0963"   # dependent vowel signs
_MODS = "\u0900-\u0903"                # candrabindu, anusvara, visarga
_DEVA_LETTER = "\u0900-\u0963\u0971-\u097f"  # letters, signs (not digits, not danda)

_DEVANAGARI = re.compile("[\u0900-\u097f]")
_JUNK = re.compile("[\ufffd\u25cc\u00ad\ufeff\u200b\ue000-\uf8ff]")
# a non-Devanagari character glued between Devanagari letters: "प्राधिcकरण", "जोखि8म"
_GLUED = re.compile("(?<=[" + _DEVA_LETTER + "])[^\\s\u0900-\u097f\u200c\u200d।॥,.;:!?()\\[\\]{}'\"/\\-–—_‘’“”«»*+=<>·•…×÷]{1,2}(?=[" + _DEVA_LETTER + "])")
# signs that never stand inside a Nepali word: a PDF's text layer gives them for a glyph it has no
# letters for (सं&ा, बेप$ा on a map), and they are dropped rather than spoken
_JUNK_SIGNS = frozenset("$#@^~`&|\\\ufffd")
# in map/table labels some fonts store ि as a digit or symbol: "गाउँपा)लका", "नाग2रक", "धा7दङ"
_GLUED_I = re.compile("(?<=[" + _DEVA_LETTER + "])[0-9)(*#@!%&+=<>?|\\^~]([" + _CONS + "]\u093c?)(?=[" + _DEVA_LETTER + "]|\\s|$)")
_SPACE_SIGN = re.compile(" [" + _SIGNS + _MODS + "\u094d]+")
_SAME_SIGN = re.compile("(?<=[" + _CONS + "\u093c" + _SIGNS + _MODS + "])([" + _SIGNS + "])\\1+")
_SIGN_RUN = re.compile("([" + _SIGNS + "])[" + _SIGNS + "]+")
# the same, but only where the signs follow a letter (signs alone stand for letters in Word PDFs)
_SIGN_RUN_AFTER = re.compile("(?<=[" + _CONS + "\u093c" + _MODS + "])([" + _SIGNS + "])[" + _SIGNS + "]+")
_MOD_RUN = re.compile("([" + _MODS + "])\\1+")
_HALANT_RUN = re.compile("\u094d\u094d+")
_SIGN_HALANT = re.compile("([" + _SIGNS + _MODS + "])\u094d")
_SPACED_HALANT = re.compile("(?<=\\S) \u094d ?(?=\\S)")
_DOUBLED = re.compile("([\u093e\u0940-\u094c\u0901\u0902])\\1|\ufffd| \u094d|[" + _SIGNS + "]\u094d")
_REPH_DOUBLE = re.compile("(\u0930\u094d([" + _CONS + "]))\\2(?![\u094d\u093c])")
_MISPLACED_I = re.compile("(^|[^" + _CONS + "\u093c\u094d\\s])\u093f(" + _CLUSTER + ")")
_DETACHED_I = re.compile("(^|\\s)\u093f\\s?(" + _CLUSTER + ")")
_ORPHAN = re.compile("(?<=[" + _CONS + _SIGNS + _MODS + "\u094d]) [" + _SIGNS + _MODS + "\u094d]+(?=\\s|$|[\u0964\u0965,.;:!?)\\]])")
_ORPHAN_BEFORE_WORD = re.compile("(?<=[" + _SIGNS + _MODS + "]) [" + _SIGNS + _MODS + "]+(?= )")
_TOKEN = re.compile("\\S+|\\s+")
_EDGE_PUNCT = "\u0964\u0965,.;:!?()[]{}'\"\u2018\u2019\u201c\u201d-\u2013\u2014/"
# a piece after a space that cannot begin a word
_CANNOT_START = re.compile("^(?:[" + _SIGNS + _MODS + "\u094d]|\u0930\u094d|([" + _CONS + "])\u094d\\1)")


def hasDevanagari(text):
	return bool(_DEVANAGARI.search(text))


_DEVA_LETTER_ONLY = re.compile("[\u0900-\u0965\u0971-\u097f]")


def hasDevanagariLetters(text):
	"""Devanagari letters or signs; Devanagari digits and the danda alone do not count."""
	return bool(_DEVA_LETTER_ONLY.search(text or ""))


def lowWordRate(text, minWords=60, rate=0.5):
	"""A Unicode text whose words are mostly not words at all (real text: 75-90% are words)."""
	k, n = wordStats(text)
	return n >= minWords and k < rate * n


_HYBRID_BROKEN = re.compile(
	r"ा[\u200b\u200c\u200d\ufeff\s]*[\]\}]|[" + _CONS + r"](?:\u094d[" + _CONS + r"])?[\u200b\u200c\u200d\ufeff\s]*[\]\}]|"
	r"[" + _CONS + r"]\[|[" + _CONS + r"][\u00ac¬]|"
	r"\u093e[\u200b\u200c\u200d\ufeff]*[\u0947\u0948]"
)


def isBroken(text):
	"""Fault marks that never occur in correct text: doubled vowel signs, replacement characters,
	stray virama, symbols standing for ि. (A low share of real words is judged by the caller over
	a whole document, see wordStats.)
	A reph after its letter (गनर्) and व्र for क्र (पाठ्यव्रम) count only where the dictionary proves
	them: अन्तर्, निर् and धुहेव्रे are words."""
	return bool(_DOUBLED.search(text)) or _hasGluedI(text) or _hasGluedJunk(text) or bool(_HYBRID_BROKEN.search(_protectBrackets(text)[0])) or hasGluedDigitDamage(text) or _hasTrailingRephDamage(text) or _hasKraDamage(text) or ("सवनसाधारण" in text) or ("सवनसामान्य" in text)


def repairGain(text):
	"""(unknown words before, unknown words after a trial repair, words before).
	A damaged text layer loses many unknown words through repair; correct text almost none.
	Splitting is left out of the trial so long correct compounds do not count."""
	k0, n0 = wordStats(text)
	if n0 == 0:
		return 0, 0, 0
	global _noSplit
	_noSplit = True
	try:
		k1, n1 = wordStats(repair(text, broken=True))
	finally:
		_noSplit = False
	return n0 - k0, n1 - k1, n0


_noSplit = False


def wordStats(text):
	"""(dictionary words, Devanagari words) in `text`."""
	if not neLexicon.isLoaded():
		return 0, 0
	ws = [_core(w) for w in text.split()]
	ws = [w for w in ws if len(w) >= 2 and _DEVANAGARI.search(w)]
	return sum(1 for w in ws if _known(w)), len(ws)


def _lowWordRate(text):
	if not neLexicon.isLoaded():
		return False
	ws = [_core(w) for w in text.split()]
	ws = [w for w in ws if len(w) >= 2 and _DEVANAGARI.search(w)]
	if len(ws) < 3:
		return False
	unknown = sum(1 for w in ws if not _known(w))
	return unknown * 10 >= len(ws) * 4  # 40% or more are not words


def wordRate(text):
	"""Share of Devanagari words in `text` that are dictionary words (None if too few words)."""
	if not neLexicon.isLoaded():
		return None
	ws = [_core(w) for w in text.split()]
	ws = [w for w in ws if len(w) >= 2 and _DEVANAGARI.search(w)]
	if len(ws) < 3:
		return None
	return sum(1 for w in ws if _known(w)) / float(len(ws))


_BOUNDARY = r'(?=\s|[।॥,.;:!?()\[\]{}"\'\-\–\—]|$)'
_DEVA_LETTERS = r'[\u0904-\u0939\u0958-\u095f\u093e-\u094d]'
_GLUED_DIGIT_MAP = {
	'1': 'ज्ञ', '१': 'ज्ञ',
	'2': 'द्द', '२': 'द्द',
	'3': 'घ',  '३': 'घ',
	'4': 'द्ध', '४': 'द्ध',
	'5': 'छ',  '५': 'छ',
	'6': 'ट',  '६': 'ट',
	'7': 'ठ',  '७': 'ठ',
	'8': 'ड',  '८': 'ड',
	'9': 'ढ',  '९': 'ढ',
	'0': 'ण',
}
_PREETI_SHIFT_DIGIT_MAP = {
	'!': '१', '@': '२', '#': '३', '$': '४',
	'%': '५', '^': '६', '&': '७', '*': '८',
}
_GLUED_DIGITS = r'[0-9\u0966-\u096f]'

_GLUED_RE = re.compile(r'\S+')
_MAX_GLUED = 3


def gluedDigitPlan(word):
	"""None, or one reading per character of `word`.

	Digits typed on Preeti's number row stand for letters (6 = ट, 9 = ढ ...). A real digit
	beside Devanagari letters ("ना२ख" on a number plate, "वर्षीय२५", "धारा ९") is a digit. So a digit
	is read as a letter only when the word is NOT a dictionary word as written and IS one with
	the letters in place of the digits. Nothing is guessed when the dictionary is not loaded."""
	if not word or not neLexicon.isLoaded() or not _DIGITS.search(word):
		return None
	core = word.strip(_EDGE_PUNCT)
	if not core or not _DEVANAGARI.search(core):
		return None
	lead = word.index(core)
	if _known(core):
		return None
	cand = []
	for k, ch in enumerate(core):
		if ch not in _GLUED_DIGIT_MAP:
			continue
		prev = core[k - 1] if k else ""
		nxt = core[k + 1] if k + 1 < len(core) else ""
		if prev in _DIGIT_CHARS or nxt in _DIGIT_CHARS:
			continue  # part of a number
		if re.match(_DEVA_LETTERS, prev or " ") or re.match(_DEVA_LETTERS, nxt or " "):
			cand.append(k)
	if not cand or len(cand) > _MAX_GLUED:
		return None
	import itertools
	for size in range(1, len(cand) + 1):
		for pick in itertools.combinations(cand, size):
			out = list(core)
			for k in pick:
				out[k] = _GLUED_DIGIT_MAP[core[k]]
			if _known("".join(out)):
				plan = [c for c in word[:lead]]
				for k, ch in enumerate(core):
					plan.append(out[k] if k in pick else ch)
				plan.extend(word[lead + len(core):])
				return plan
	return None


_DIGIT_CHARS = frozenset("0123456789\u0966\u0967\u0968\u0969\u096a\u096b\u096c\u096d\u096e\u096f")


def hasGluedDigitDamage(text):
	"""True when some word is a dictionary word only after a glued digit is read as its letter."""
	for m in _GLUED_RE.finditer(text):
		w = m.group(0)
		if _DIGITS.search(w) and _DEVANAGARI.search(w) and gluedDigitPlan(w):
			return True
	return False


def fixGluedDigits(text):
	"""Fix Preeti digit keys left inside Devanagari words. Only where the dictionary proves it
	(see gluedDigitPlan); real digits, numbers, brackets and signs such as ! or % are never touched."""
	if not _DIGITS.search(text) or not neLexicon.isLoaded():
		return text
	def fix(m):
		w = m.group(0)
		if not (_DIGITS.search(w) and _DEVANAGARI.search(w)):
			return w
		plan = gluedDigitPlan(w)
		return "".join(plan) if plan else w
	return _GLUED_RE.sub(fix, text)

_BOUNDARY_OR_SFX = r'(?=\s|[।॥,.;:!?()\[\]{}"\'\-\–\—]|$|का|को|की|मा|ले|लाई|बाट|देखि|हरू|सँग)'
_PAT_TRAILING_REPH = re.compile(r'(?<!\u0930\u094d)([' + _CONS + r'](?:[\u093e-\u094c\u0901-\u0903])?)\u0930\u094d' + _BOUNDARY_OR_SFX)

# one Devanagari word (letters and signs; digits, danda and punctuation end it)
_DEVA_WORD = re.compile("[\u0900-\u0963\u0971-\u097f\u200c\u200d]+")


def _trailingRephFix(word):
	"""`word` with its reph moved in front of the letter it follows, if that makes a dictionary
	word of a word that is not one; else None.
	A letter + र् is a correct reph before the next letter (नि|र्|माण, श|र्|मा, का|र्|की) and the
	suffix look-ahead matches there too, so only the dictionary can tell the two apart."""
	if "\u0930\u094d" not in word or _known(word) or not _PAT_TRAILING_REPH.search(word):
		return None

	def rep(m):
		cluster = m.group(1)
		# Preserve 'पुनर्' (valid Nepali prefix stem)
		if cluster == 'न' and m.string[max(0, m.start() - 2):m.start()] == 'पु':
			return m.group(0)
		return '\u0930\u094d' + cluster
	cand = _PAT_TRAILING_REPH.sub(rep, word)
	return cand if cand != word and _known(cand) else None


def fixTrailingReph(text):
	"""Fix Preeti post-consonant reph typing order (e.g. गनर् -> गर्न, रेकडर् -> रेकर्ड, कमर् -> कर्म).
	Only where the dictionary proves it (see _trailingRephFix): निर्माण, शर्मा, कार्की, मार्का stay as
	they are (they were read र्निमाण, र्शमा, र्काकी, र्माका). Nothing is guessed without the dictionary."""
	if "\u0930\u094d" not in text or not neLexicon.isLoaded():
		return text
	return _DEVA_WORD.sub(lambda m: _trailingRephFix(m.group(0)) or m.group(0), text)


def _hasTrailingRephDamage(text):
	"""True when some word of `text` is a dictionary word only after its reph is moved (गनर्)."""
	if "\u0930\u094d" not in text or not neLexicon.isLoaded():
		return False
	return any(_trailingRephFix(m.group(0)) for m in _DEVA_WORD.finditer(text))

_COMPOSE_PAIRS = [
	(r'\u093e+[\u200b\u200c\u200d\ufeff]*\u0947', '\u094b'),
	(r'\u093e+[\u200b\u200c\u200d\ufeff]*\u0948', '\u094c'),
	(r'\u0947[\u200b\u200c\u200d\ufeff]*\u093e+', '\u094b'),
	(r'\u0948[\u200b\u200c\u200d\ufeff]*\u093e+', '\u094c'),
	(r'\u0905[\u200b\u200c\u200d\ufeff]*\u094b', '\u0913'),
	(r'\u0905[\u200b\u200c\u200d\ufeff]*\u094c', '\u0914'),
	(r'\u0905[\u200b\u200c\u200d\ufeff]*\u093e+[\u200b\u200c\u200d\ufeff]*\u0947', '\u0913'),
	(r'\u0905[\u200b\u200c\u200d\ufeff]*\u093e+[\u200b\u200c\u200d\ufeff]*\u0948', '\u0914'),
	(r'\u0905[\u200b\u200c\u200d\ufeff]*\u093e+', '\u0906'),
	(r'\u090f[\u200b\u200c\u200d\ufeff]*\u0947+', '\u0910'),
	(r'\u090f[\u200b\u200c\u200d\ufeff]*\u0948+', '\u0910'),
]

def composeMatras(text):
	"""Normalize decomposed Devanagari vowel signs and letters into atomic Unicode characters."""
	for pat, repl in _COMPOSE_PAIRS:
		text = re.sub(pat, repl, text)
	return text

_SLUG_SUFFIXES = [
	('बट', 'बाट'),
	('हरक', 'हरूको'),
	('हरम', 'हरूमा'),
	('हरल', 'हरूले'),
	('हर', 'हरू'),
	('लई', 'लाई'),
	('सग', 'सँग'),
	('दख', 'देखि'),
	('समम', 'सम्म'),
	('भतर', 'भित्र'),
	('क', 'का'),
	('म', 'मा'),
	('ल', 'ले'),
]

_SLUG_VOCAB = {
	# Organizations, Ministries, Authorities & Governance
	'परधकरण': 'प्राधिकरण',
	'मनतरलय': 'मन्त्रालय',
	'मन्तरलय': 'मन्त्रालय',
	'वभग': 'विभाग',
	'आयग': 'आयोग',
	'सरकर': 'सरकार',
	'रषटरय': 'राष्ट्रिय',
	'रष्ट्रय': 'राष्ट्रिय',
	'कनदरय': 'केन्द्रीय',
	'परदशक': 'प्रादेशिक',
	'सथनय': 'स्थानीय',
	'करयपलक': 'कार्यपालिका',
	'वयवसथपक': 'व्यवस्थापिका',
	'नययपलक': 'न्यायपालिका',
	'गउपलक': 'गाउँपालिका',
	'नगरपलक': 'नगरपालिका',
	'महनगरपलक': 'महानगरपालिका',
	'उपमहनगरपलक': 'उपमहानगरपालिका',
	'जहलल': 'जिल्ला',
	'जलल': 'जिल्ला',
	'परदश': 'प्रदेश',
	'परशसन': 'प्रशासन',
	'परशरन': 'प्रकाशन',
	'नदरशक': 'निर्देशिका',
	'नरदशक': 'निर्देशिका',
	'नयमवल': 'नियमावली',
	'अन': 'ऐन',
	'नयम': 'नियम',
	'परतवदन': 'प्रतिवेदन',
	'वरषक': 'वार्षिक',
	'मसक': 'मासिक',
	'दनक': 'दैनिक',
	'तरमसक': 'त्रैमासिक',
	'बलटन': 'बुलेटिन',
	'सचून': 'सूचना',
	'सचूना': 'सूचना',
	'सचुन': 'सूचना',
	'सचन': 'सूचना',
	'समचर': 'समाचार',
	'वजञपत': 'विज्ञप्ति',
	'वजञपकत': 'विज्ञप्ति',
	'बजत': 'बजेट',
	'यजन': 'योजना',
	'करयकर्म': 'कार्यक्रम',
	'करयक्रम': 'कार्यक्रम',
	'परयजन': 'परियोजना',
	'करयवध': 'कार्यविधि',
	'सञचलन': 'सञ्चालन',
	'करयनवयन': 'कार्यान्वयन',
	'मपदणड': 'मापदण्ड',
	'रणनत': 'रणनीति',
	'पनरनरमण': 'पुनर्निर्माण',
	'पनरसथपन': 'पुनर्स्थापना',
	'अनदन': 'अनुदान',
	'वतरण': 'वितरण',
	'समझत': 'सम्झौता',
	'परसतव': 'प्रस्ताव',
	'सवकत': 'स्वीकृति',
	'परमणकरण': 'प्रमाणीकरण',
	'रजपतर': 'राजपत्र',
	'सङघय': 'सङ्घीय',
	'अखतयर': 'अख्तियार',
	'दरपयग': 'दुरुपयोग',
	'सरवचच': 'सर्वोच्च',
	'अदलत': 'अदालत',
	'नणय': 'निर्णय',
	'नरणय': 'निर्णय',
	'आदश': 'आदेश',
	'उममदवर': 'उम्मेदवार',
	'नमवल': 'नामावली',
	'परकशत': 'प्रकाशित',
	'वशववदयलय': 'विश्वविद्यालय',
	'परकष': 'परीक्षा',
	'नयनतरण': 'नियन्त्रण',
	'करयलय': 'कार्यालय',
	'परतनधसभ': 'प्रतिनिधिसभा',
	'रषटरयसभ': 'राष्ट्रियसभा',
	'नरवचन': 'निर्वाचन',
	'सञचर': 'सञ्चार',
	'परवध': 'प्रविधि',
	'गह': 'गृह',
	'अरथ': 'अर्थ',
	'पररषटर': 'परराष्ट्र',
	'रकष': 'रक्षा',
	'भतक': 'भौतिक',
	'परवधर': 'पूर्वाधार',
	'यतयत': 'यातायात',
	'शहर': 'शहरी',
	'खनपन': 'खानेपानी',
	'ऊरज': 'ऊर्जा',
	'जलसरत': 'जलस्रोत',
	'सचइ': 'सिँचाइ',
	'कष': 'कृषि',
	'पशपनछ': 'पशुपन्छी',
	'भम': 'भूमि',
	'सहकर': 'सहकारी',
	'गरब': 'गरिबी',
	'उदयग': 'उद्योग',
	'वणजय': 'वाणिज्य',
	'आपरत': 'आपूर्ति',
	'ससकत': 'संस्कृति',
	'परयटन': 'पर्यटन',
	'नगरक': 'नागरिक',
	'उडडयन': 'उड्डयन',
	'शरम': 'श्रम',
	'रजगर': 'रोजगार',
	'समजक': 'सामाजिक',
	'सरकष': 'सुरक्षा',
	'वन': 'वन',
	'वतवरण': 'वातावरण',
	'यव': 'युवा',
	'खलकद': 'खेलकुद',
	'महल': 'महिला',
	'बलबलक': 'बालबालिका',
	'जयषठ': 'ज्येष्ठ',
	'जनसखय': 'जनसंख्या',

	# Education & Health
	'पठयकर्म': 'पाठ्यक्रम',
	'पठयक्रम': 'पाठ्यक्रम',
	'पठयपसतक': 'पाठ्यपुस्तक',
	'शकष': 'शिक्षा',
	'सवसथय': 'स्वास्थ्य',
	'अकपतल': 'अस्पताल',
	'हसपटल': 'अस्पताल',
	'उपचर': 'उपचार',
	'औषध': 'औषधि',
	'वकस': 'विकास',
	'कनदर': 'केन्द्र',
	'समसथ': 'संस्था',
	'समज': 'समाज',
	'महक': 'महिला',
	'अपङगत': 'अपाङ्गता',
	'वजञन': 'विज्ञान',

	# Disaster, Risk & Geography
	'वपद': 'विपद्',
	'जखम': 'जोखिम',
	'नयनकरण': 'न्यूनीकरण',
	'वयवसथपन': 'व्यवस्थापन',
	'पहर': 'पहिरो',
	'बढ': 'बाढी',
	'भकमप': 'भूकम्प',
	'आगलग': 'आगलागी',
	'शतलहर': 'शीतलहर',
	'सरपवश': 'सर्पदंश',
	'सरपदश': 'सर्पदंश',
	'सडक': 'सडक',
	'अवरध': 'अवरोध',
	'कषत': 'क्षति',
	'मऋतय': 'मृत्यु',
	'मरतक': 'मृतक',
	'घइत': 'घाइते',
	'घईत': 'घाइते',
	'बपतत': 'बेपत्ता',
	'अधययन': 'अध्ययन',
	'अनसनधन': 'अनुसन्धान',
	'सरवकषण': 'सर्वेक्षण',
	'मलयनकन': 'मूल्यांकन',
	'मलयङकन': 'मूल्याङ्कन',
	'ववरण': 'विवरण',
	'सथन': 'स्थान',
	'कषतर': 'क्षेत्र',
	'परभवत': 'प्रभावित',
	'तयर': 'तयारी',
	'रकथम': 'रोकथाम',
	'परतकरय': 'प्रतिकार्य',
	'पनरलभ': 'पुनर्लाभ',
	'पनरन्रमरण': 'पुनर्निर्माण',
	'जलवय': 'जलवायु',
	'मसक': 'मौसम',
	'जलधर': 'जलाधार',
	'नद': 'नदी',

	# Verbs, Connectors & Relational Words
	'गरएक': 'गरिएको',
	'गरक': 'गरेका',
	'गरन': 'गर्ने',
	'हद': 'हुँदा',
	'भएक': 'भएको',
	'हन': 'हुने',
	'रहक': 'रहेको',
	'तथ': 'तथा',
	'समबनध': 'सम्बन्धी',
	'समबनधम': 'सम्बन्धमा',
	'लग': 'लागि',
	'मरफत': 'मार्फत',
	'अनसर': 'अनुसार',
	'बमजमक': 'बमोजिम',
}

def resolveSlugToken(token):
	"""Resolves a single stripped-matra Devanagari token back to clean Devanagari.
	Uses Tier 1 curated government vocabulary, and Tier 2 full 36,000+ word offline dictionary."""
	# 1. Tier 1: Curated official vocabulary & frequent participles
	if token in _SLUG_VOCAB:
		return _SLUG_VOCAB[token]
	for sfx_slug, sfx_real in _SLUG_SUFFIXES:
		if token.endswith(sfx_slug) and len(token) > len(sfx_slug):
			stem = token[:-len(sfx_slug)]
			if stem in _SLUG_VOCAB:
				return _SLUG_VOCAB[stem] + sfx_real

	# 2. Tier 2: Full 36,000+ word offline dictionary skeleton resolver
	try:
		dict_match = neLexicon.getSkeletonWord(token)
		if dict_match:
			return dict_match
		for sfx_slug, sfx_real in _SLUG_SUFFIXES:
			if token.endswith(sfx_slug) and len(token) > len(sfx_slug):
				stem = token[:-len(sfx_slug)]
				dict_match = neLexicon.getSkeletonWord(stem)
				if dict_match:
					return dict_match + sfx_real
	except Exception:
		pass

	return token

def normalizeFilenameSlugs(text):
	"""Normalizes stripped-matra Devanagari slugs in filenames, URLs, and window titles
	(e.g. '२०८२-०८३_परधकरणबट_गरएक_तथ_हद_गरक_पहर_अधययनक_सथनहर.pdf' ->
	      '२०८२-०८३_प्राधिकरणबाट_गरिएको_तथा_हुँदा_गरेका_पहिरो_अध्ययनका_स्थानहरू.pdf').
	Only triggers on strings containing underscores, hyphens, URL/file extensions, browser titles, or date slugs.
	"""
	is_slug_context = (
		'_' in text or
		bool(re.search(r'\.(?:pdf|docx|xlsx|doc|txt|html|htm|epub)(?:\b|$)', text, re.I)) or
		bool(re.search(r'[-–—]\s*(?:Google Chrome|Brave|Microsoft Edge|Edge|Firefox|Acrobat|Adobe|Foxit|SumatraPDF|File Explorer)', text, re.I)) or
		bool(re.search(r'(?:^|\s)[०-९0-9]{4}[-/_][०-९0-9]{1,2}[-/_][०-९0-9]{1,2}', text))
	)
	if not is_slug_context:
		return text

	tokens = re.split(r'([_\s\-./\\]+)', text)
	out = []
	for t in tokens:
		if (re.search(r'^[\u0900-\u097f]+$', t) and not re.search(r'[०-९0-9]', t)
				and not re.search(r'[\u0900-\u0903\u093a-\u094f\u0955-\u0957\u0962\u0963]', t)
				and not neLexicon.isWord(t)):
			# only a token stripped of all its signs is a slug (ऐन, बैङ्क are words as written)
			out.append(resolveSlugToken(t))
		else:
			out.append(t)
	return ''.join(out)


_EXACT = {}
_EXACT_MAX = 400000
_EXACT_STRIP = ".,;:!?()[]{}\"'‘’“”-–—।॥|/"


def markExact(text):
	"""Words rebuilt exactly from the document's own glyphs. They are final: no repair, clean-up or
	guess may change them afterwards (it turned सुदुर into सदर and शम्शेर into शमशेर)."""
	if not text:
		return
	if len(_EXACT) > _EXACT_MAX:
		_EXACT.clear()
	for tok in text.split():
		if _DEVANAGARI.search(tok):
			_EXACT[tok] = True
			_EXACT[tok.strip(_EXACT_STRIP)] = True


def isExact(text):
	"""True when every Devanagari word of `text` was marked exact."""
	if not _EXACT:
		return False
	seen = False
	for tok in text.split():
		if not _DEVANAGARI.search(tok):
			continue
		seen = True
		if tok not in _EXACT and tok.strip(_EXACT_STRIP) not in _EXACT:
			return False
	return seen


def _aroundExact(text, fn):
	"""When some words of `text` are exact (see markExact), repair only the stretches between them.
	None when no word is exact."""
	if not _EXACT:
		return None
	toks = re.split(r"(\s+)", text)
	flags = [bool(t) and not t.isspace() and bool(_DEVANAGARI.search(t)) and (t in _EXACT or t.strip(_EXACT_STRIP) in _EXACT) for t in toks]
	if not any(flags):
		return None
	out = []
	run = []
	def flush():
		if run:
			chunk = "".join(run)
			core = chunk.strip()
			if core:
				lead = chunk[:len(chunk) - len(chunk.lstrip())]
				trail = chunk[len(chunk.rstrip()):]
				chunk = lead + fn(core) + trail
			out.append(chunk)
			del run[:]
	for t, f in zip(toks, flags):
		if f:
			flush()
			out.append(t)
		else:
			run.append(t)
	flush()
	return "".join(out)


# after a Devanagari letter or sign; a digit is not enough: "कक्षा १०A", "दर ४ %", "१० M" are correct
_AFTER_DEVA_LETTER = "(?<=[\u0900-\u0963\u0971-\u097f])"
_STRAY_LATIN = re.compile(_AFTER_DEVA_LETTER + r'[a-zA-Z](?=\s|[।॥,.;:!?()\[\]{}"\'\-\–\—]|$)')
_HONORIFIC_FIVE = re.compile(r'(?<=श्री\s)%')
_PREETI_COLON = re.compile(_AFTER_DEVA_LETTER + r'\s*M(?=\s|[।॥,.;:!?()\[\]{}"\'\-\–\—]|$)')


# Preeti quotes æ and Æ recognized as ऋ and म्: ऋ...म् -> “...”
_PREETI_QUOTES = re.compile(r'ऋ([\u0900-\u097f]+?)म्' + _BOUNDARY)


def _preetiQuotes(m):
	"""“word” for ऋwordम् only when the word inside is a dictionary word and the whole is not
	a word: Sanskrit ऋतम्, ऋणम्, ऋषिम् are words ending in म्, not quotes."""
	inner = m.group(1)
	if len(inner) >= 2 and _known(inner) and not _known(m.group(0)) and not _known("ऋ" + inner):
		return "“" + inner + "”"
	return m.group(0)


# ि· (i sign + middle dot) stands for ङ्ग only where ि cannot be: not after a letter (a middle dot
# is also a separator: "पनि · अर्को", "नेपाली · हिन्दी")
_I_DOT = re.compile("(?<![" + _CONS + "\u093c])\u093f\\s*·")


def _preetiKeyResidue(text):
	"""Preeti keys left after Devanagari words in hybrid text."""
	# Trailing stray Preeti consonant glued to Devanagari word (ऐनg -> ऐन)
	text = _STRAY_LATIN.sub('', text)
	# Preeti % for the digit 5 of the honorific श्री ५ (श्री % -> श्री ५). Only there: a percent
	# sign after a number or a word ("दर ४ %", "वृद्धिदर %") is a percent sign.
	text = _HONORIFIC_FIVE.sub('५', text)
	# Preeti M used for colon after Devanagari (प्रस्तावना M -> प्रस्तावना :)
	return _PREETI_COLON.sub(' :', text)


# a pair [ ... ] or { ... } on one line
_BRACKET_PAIR = re.compile(r'\[[^\[\]\r\n]{1,60}\](?![' + _CONS + r'])')
_BRACE_PAIR = re.compile(r'(?<![' + _CONS + r'\u093e-\u094c\u0901-\u0903\u094d])\{[^\{\}\r\n]{1,60}\}(?![' + _CONS + r'])')
_CONS_OR_NUKTA = frozenset(chr(c) for c in list(range(0x0915, 0x093A)) + list(range(0x0958, 0x0960)) + [0x093C])
_DEVA_WORD_CHARS = frozenset(chr(c) for c in list(range(0x0900, 0x0964)) + list(range(0x0971, 0x0980)) + [0x200C, 0x200D])


def _isRiResidue(text, i):
	"""True if the [ at text[i] is the Preeti key of ृ left in hybrid text (क[षि is कृषि): the
	word with ृ in its place is a dictionary word."""
	if i == 0 or text[i - 1] not in _CONS_OR_NUKTA:
		return False
	a = i
	while a > 0 and text[a - 1] in _DEVA_WORD_CHARS:
		a -= 1
	b = i + 1
	while b < len(text) and text[b] in _DEVA_WORD_CHARS:
		b += 1
	return _known(text[a:i] + "\u0943" + text[i + 1:b])


def _protectBrackets(text):
	"""(text with its real bracket pairs replaced by place holders, the pairs).
	A pair is real unless its [ stands for ृ (see _isRiResidue). Before, only pairs with a space in
	front were kept, and a footnote or a wiki link glued to a word was "repaired":
	नेपाल[१] -> नेपालृ१], भूगोल[सम्पादन] -> भूगोलृसम्पादने."""
	saved = []
	if "[" not in text and "{" not in text:
		return text, saved

	def save(m):
		saved.append(m.group(0))
		return "\ue000%d\ue001" % (len(saved) - 1)

	def saveBracket(m):
		if _isRiResidue(m.string, m.start()):
			return m.group(0)
		return save(m)
	text = _BRACKET_PAIR.sub(saveBracket, text)
	text = _BRACE_PAIR.sub(save, text)
	return text, saved


def _restoreBrackets(text, saved):
	for k, orig in enumerate(saved):
		text = text.replace("\ue000%d\ue001" % k, orig)
	return text


# Preeti/Himali क्र drawn as व + ्र: पाठ्यव्रम, प्रव्रिया, कार्यव्रम
_KRA = re.compile("व्र(?=म|िया|े|ा|ी)")


def _kraFix(word):
	"""`word` with व्र read as क्र, if that makes a dictionary word of a word that is not one."""
	if "व्र" not in word or _known(word) or not _KRA.search(word):
		return None
	cand = _KRA.sub("क्र", word)
	return cand if _known(cand) else None


def fixKra(text):
	"""व्र -> क्र where the dictionary proves it (पाठ्यव्रम -> पाठ्यक्रम); व्रत, व्रती and other
	words with a real व्र stay as written."""
	if "व्र" not in text or not neLexicon.isLoaded():
		return text
	return _DEVA_WORD.sub(lambda m: _kraFix(m.group(0)) or m.group(0), text)


def _hasKraDamage(text):
	if "व्र" not in text or not neLexicon.isLoaded():
		return False
	return any(_kraFix(m.group(0)) for m in _DEVA_WORD.finditer(text))


# postpositions and endings Nepali also writes apart from their word ("सरकार को", "नेपाल सम्मको")
_POSTPOSITIONS = ("हरूको", "हरूका", "हरूमा", "हरूले", "हरूलाई", "हरू", "लाई", "बाट", "देखि", "सम्म", "सँगै", "सँग",
	"सहित", "भन्दा", "पनि", "भित्र", "माथि", "तिर", "समेत", "मात्र", "को", "का", "की", "मा", "ले", "मै", "कै")


def _knownForm(w):
	"""A dictionary word, a postposition, or one of them with postpositions on it (सम्मको, सँगै)."""
	if _known(w) or w in _POSTPOSITIONS:
		return True
	for p in _POSTPOSITIONS:
		if len(w) > len(p) and w.endswith(p) and _knownForm(w[:-len(p)]):
			return True
	return False


def _wordAround(s, i, j):
	"""(start, end) of the Devanagari word that the characters s[i:j] are glued into."""
	a = i
	while a > 0 and s[a - 1] in _DEVA_WORD_CHARS:
		a -= 1
	b = j
	while b < len(s) and s[b] in _DEVA_WORD_CHARS:
		b += 1
	return a, b


def _pairedParen(s, i):
	"""True if the bracket s[i] has its partner on the line: "क्षेत्र(काठमाडौं)", "(क)स्वदेशमा"."""
	if s[i] == "(":
		close, nxt = s.find(")", i + 1), s.find("(", i + 1)
		return close >= 0 and (nxt < 0 or close < nxt)
	if s[i] == ")":
		opn, prev = s.rfind("(", 0, i), s.rfind(")", 0, i)
		return opn >= 0 and opn > prev
	return False


def _gluedIFix(m):
	"""Replacement for a _GLUED_I match: the symbol read as ि after the next letter, only where the
	dictionary proves it (गाउँपा)लका is गाउँपालिका, नाग2रक is नागरिक). A bracket with its partner
	on the line, math (क+ख=ग, क>ख) and a word with ि in a wrong place are left as they are."""
	s = m.string
	i = m.start()
	if _pairedParen(s, i) or not neLexicon.isLoaded():
		return m.group(0)
	a, b = _wordAround(s, i, m.end())
	cand = s[a:i] + m.group(1) + "\u093f" + s[m.end():b]
	if _proven(cand) or (glyphOrder.frequency(cand) >= 20 and not glyphOrder.known(s[a:b])):
		return m.group(1) + "\u093f"
	return m.group(0)


def _hasGluedI(text):
	"""True when a symbol inside a word stands for ि (see _gluedIFix)."""
	for m in _GLUED_I.finditer(text):
		if _gluedIFix(m) != m.group(0):
			return True
	return False


def _gluedFix(m):
	"""Replacement for a _GLUED match: stray Latin letters inside a word are dropped
	(प्राधिcकरण); a digit or other sign only where the dictionary proves the word (जोखि8म), so
	ना2ख and कोभिड19को stay as written."""
	junk = m.group(0)
	if junk.isascii() and junk.isalpha():
		return ""
	if all(c in _JUNK_SIGNS for c in junk):
		return ""
	a, b = _wordAround(m.string, m.start(), m.end())
	if _proven(m.string[a:m.start()] + m.string[m.end():b]):
		return ""
	return junk


def _hasGluedJunk(text):
	"""True when a word is a dictionary word only without the signs glued inside it (जोखि8म)."""
	for m in _GLUED.finditer(text):
		a, b = _wordAround(m.string, m.start(), m.end())
		if _known(text[a:m.start()] + text[m.end():b]):
			return True
	return False


def cleanShuffled(text, legacyArtifacts=False):
	"""NFC cleanup by default; extraction/OCR reconstruction only with explicit damage context."""
	if not _DEVANAGARI.search(text):
		return text
	if isExact(text):
		return text
	mixed = _aroundExact(text, lambda t: cleanShuffled(t, legacyArtifacts))
	if mixed is not None:
		return mixed
	if not legacyArtifacts:
		return unicodedata.normalize("NFC", text)
	# (repeated words are NOT removed here: "जय जय", "बिस्तारै बिस्तारै" are real; text a PDF
	#  draws twice is removed by the PDF engine, which knows what the document contains)

	# Normalize stripped-matra slugs in filenames, URLs, and window titles
	text = normalizeFilenameSlugs(text)

	# Fix misconverted closing parenthesis after clause letters before digit fixing:
	# Both Shift+9 and Shift+0 used for ( ... ) in Preeti: ९क० -> (क)
	text = re.sub(r'(^|\s)९([\u0915-\u0939\u0958-\u095f](?:[०-९\u0966-\u096f]+)?)०(?=\s|[“"\'‘।॥,.;:!?\-]|$)', r'\1(\2)', text)
	# (क० -> (क), [क० -> [क], {क० -> {क}
	text = re.sub(r'([(\[{])([\u0915-\u0939\u0958-\u095f](?:[०-९\u0966-\u096f]+)?)०',
		lambda m: m.group(1) + m.group(2) + (')' if m.group(1) == '(' else ']' if m.group(1) == '[' else '}'), text)
	text = re.sub(r'(^|\s)([\u0915-\u0939\u0958-\u095f](?:[०-९\u0966-\u096f]+)?)०(?=\s|[“"\'‘])', r'\1\2)', text)

	# 1. First compose any decomposed vowel signs and normalize glued Preeti digits / trailing reph
	text = composeMatras(text)
	text = fixGluedDigits(text)
	text = fixTrailingReph(text)

	# 2. OCR confusions from Preeti glyphs
	# Preeti quotes æ and Æ recognized as ऋ and म्: ऋ...म् -> “...”
	text = _PREETI_QUOTES.sub(_preetiQuotes, text)
	# Preeti ´ (झ) recognized as ः (visarga) after म्: म्ः -> म्झ (e.g. सम्ःनु -> सम्झनु)
	text = re.sub(r'म्ः', 'म्झ', text)
	# Visual glyph confusions: ०ा (digit zero + aa matra) visually represents ण (e.g. प्रमा०ाीकर०ा -> प्रमाणीकरण)
	text = re.sub(r'०ा', 'ण', text)
	# ि· (i matra + middle dot) represents ङ्ग (e.g. लैि·क -> लैङ्गिक)
	text = re.sub(r'लैि·क', 'लैङ्गिक', text)
	text = _I_DOT.sub('ङ्ग', text)

	# Numbers are recovered from the actual legacy font/glyph mapping.
	# ज्ञ/द्द/द्ध are also legitimate conjuncts; word position is not proof
	# that they mean १/२/४. Page control repair belongs in the UI handler.

	_DEVA_BOUND_L = r'(?<![\u0900-\u097f])'
	_DEVA_BOUND_R = r'(?![\u0900-\u097f])'

	# Multi-digit numbers glued to Devanagari words without spaces (e.g. बस्ने१८ -> बस्ने १८, वर्षीय२५ -> वर्षीय २५)
	text = re.sub(r'(?<=[क-ह\u093e-\u094c])([0-9\u0966-\u096f]{2,})' + _BOUNDARY, r' \1', text)

	# Preeti hash key before digits in Devanagari context (e.g. संख्या #२२८४ -> संख्या २२८४)
	text = re.sub(r'(संख्या)\s*#\s*([०-९\u0966-\u096f0-9]+)', r'\1 \2', text)

	# Preeti ":" key typed between digits (e.g. १०स्०० -> १०:००, ५स्३० -> ५:३०)
	text = re.sub(r'(?<=[\u0966-\u096f0-9])स्(?=[\u0966-\u096f0-9])', ':', text)

	# Common font/OCR corruptions:
	text = re.sub(_DEVA_BOUND_L + r'महव' + _DEVA_BOUND_R, 'महत्त्व', text)
	text = re.sub(_DEVA_BOUND_L + r'महव(को|का|की|मा|ले|लाई|बाट|हरू|पूर्ण)', r'महत्त्व\1', text)
	text = re.sub(_DEVA_BOUND_L + r'महवराख्ने' + _DEVA_BOUND_R, 'महत्त्व राख्ने', text)
	text = re.sub(_DEVA_BOUND_L + r'निक(?:रु|रू)[ञन्]+ज' + _DEVA_BOUND_R, 'निकुञ्ज', text)
	text = re.sub(_DEVA_BOUND_L + r'वन्यज[न्स्त]+(?:रु|रू)' + _DEVA_BOUND_R, 'वन्यजन्तु', text)
	text = re.sub(_DEVA_BOUND_L + r'सरुविधा' + _DEVA_BOUND_R, 'सुविधा', text)
	text = re.sub(_DEVA_BOUND_L + r'छ(?:रु|रू)[टत्]+[यया]+इएको' + _DEVA_BOUND_R, 'छुट्याइएको', text)
	text = re.sub(_DEVA_BOUND_L + r'छ(?:रु|रू)[टत्]+[यया]+एको' + _DEVA_BOUND_R, 'छुट्याएको', text)
	text = re.sub(_DEVA_BOUND_L + r'छ(?:रु|रू)[टत्]+[यया]+उन' + _DEVA_BOUND_R, 'छुट्याउन', text)
	text = re.sub(_DEVA_BOUND_L + r'छ(?:रु|रू)[टत्]+[यया]+ई' + _DEVA_BOUND_R, 'छुट्याई', text)
	text = re.sub(_DEVA_BOUND_L + r'छ(?:रु|रू)[टत्]+[यया]+इने' + _DEVA_BOUND_R, 'छुट्याइने', text)
	text = re.sub(_DEVA_BOUND_L + r'प्रसले' + _DEVA_BOUND_R, 'प्रसङ्गले', text)
	text = re.sub(_DEVA_BOUND_L + r'सवनसाधारण' + _DEVA_BOUND_R, 'सर्वसाधारण', text)
	text = re.sub(_DEVA_BOUND_L + r'सवनसामान्य' + _DEVA_BOUND_R, 'सर्वसामान्य', text)

	# Standard table OCR split and confusion:
	text = re.sub(_DEVA_BOUND_L + r'संख्या/टिरण' + _DEVA_BOUND_R, 'संख्या/विवरण', text)
	text = re.sub(_DEVA_BOUND_L + r'मृत\s+क' + _DEVA_BOUND_R, 'मृतक', text)

	# 3. Restore dropped characters (e.g. unmapped Preeti ¿ -> रु / र) using the dictionary
	#    ("दु पयोग" -> "दुरुपयोग", "तु न्त" -> "तुरुन्त"). The second piece must be no word: a word
	#    next to a postposition written apart is correct ("विमा को" was read विमारको, "आधा सम्मको"
	#    आधारसम्मको, "का सँगै" कारसँगै)
	if neLexicon.isLoaded():
		def check_dropped_gap(m):
			a, b = m.group(1), m.group(2)
			if _knownForm(b):
				return m.group(0)
			for ins in ("रु", "र"):
				cand = a + ins + b
				if neLexicon.isWord(cand):
					return cand
			return m.group(0)
		text = re.sub(_DEVA_BOUND_L + r'([\u0900-\u0963\u0971-\u097f]{1,4})\s+([\u0900-\u0963\u0971-\u097f]{2,8})' + _DEVA_BOUND_R, check_dropped_gap, text)


	# Hybrid PDF / legacy font residue repairs:
	# Protect balanced brackets [ ... ] and { ... } that are real brackets (see _protectBrackets)
	text, _bracket_saved = _protectBrackets(text)

	# Stray/duplicate Preeti bracket after complete vowel sign (बनेको] -> बनेको, भएकोले] -> भएकोले, ज्ञानको} -> ज्ञानको):
	text = re.sub(r'([ोौेै])[\u200b\u200c\u200d\ufeff\s]*[\]\}]', r'\1', text)
	# aa-matra + ] -> o-matra (रहेका] -> रहेको, ज्ञानका] -> ज्ञानको, केन्द्रका] -> केन्द्रको, यसका] -> यसको, नेपालका] -> नेपालको)
	text = re.sub(r'ा[\u200b\u200c\u200d\ufeff\s]*\]', 'ो', text)
	# aa-matra + } -> au-matra
	text = re.sub(r'ा[\u200b\u200c\u200d\ufeff\s]*\}', 'ौ', text)
	# Consonant/conjunct + ] -> e-matra (शिक्षाल] -> शिक्षाले, पाइन] -> पाइने, रहन] -> रहने, क] -> के)
	text = re.sub(r'(?:(?<=[' + _CONS + r'])|(?<=[' + _CONS + r']\u094d[' + _CONS + r']))[\u200b\u200c\u200d\ufeff\s]*\]', 'े', text)
	# Consonant/conjunct + } -> ai-matra (पुर} -> पुरै, कुन} -> कुनै, यस्त} -> यस्तै)
	text = re.sub(r'(?:(?<=[' + _CONS + r'])|(?<=[' + _CONS + r']\u094d[' + _CONS + r']))[\u200b\u200c\u200d\ufeff\s]*\}', 'ै', text)
	# Consonant/conjunct + [ -> ri-matra (क[ -> कृ, प[ -> पृ, म[ -> मृ)
	text = re.sub(r'(?:(?<=[' + _CONS + r'])|(?<=[' + _CONS + r']\u094d[' + _CONS + r']))\[', 'ृ', text)
	# ¬ (Alt+0172 / 0xac) used as u-matra (स¬झाव -> सुझाव)
	text = re.sub(r'(?<=[' + _CONS + r'])[\u00ac¬]', 'ु', text)
	text = _preetiKeyResidue(text)

	text = _restoreBrackets(text, _bracket_saved)

	# Common legacy font glyph/OCR mistakes: व्रम -> क्रम
	text = fixKra(text)
	text = re.sub(r'माइव्रोसफ्ट', 'माइक्रोसफ्ट', text)

	# Repeated punctuation: '––' -> '–'
	text = re.sub(r'([–—\-])\1+', r'\1', text)

	# Final pass matra composition:
	text = composeMatras(text)

	return text


def cleanForCharNav(text):
	"""Cleans hybrid PDF / Preeti residue in text for character navigation, normalizing matra composition,
	glued digits, trailing reph, and broken conjunct glyphs."""
	if not _DEVANAGARI.search(text) and not any(c in text for c in '[]{}¬'):
		return text
	_DEVA_BOUND_L = r'(?<![\u0900-\u097f])'
	_DEVA_BOUND_R = r'(?![\u0900-\u097f])'
	# Fix misconverted closing parenthesis after clause letters before digit fixing:
	# Both Shift+9 and Shift+0 used for ( ... ) in Preeti: ९क० -> (क)
	text = re.sub(r'(^|\s)९([\u0915-\u0939\u0958-\u095f](?:[०-९\u0966-\u096f]+)?)०(?=\s|[“"\'‘।॥,.;:!?\-]|$)', r'\1(\2)', text)
	# (क० -> (क), [क० -> [क], {क० -> {क}
	text = re.sub(r'([(\[{])([\u0915-\u0939\u0958-\u095f](?:[०-९\u0966-\u096f]+)?)०',
		lambda m: m.group(1) + m.group(2) + (')' if m.group(1) == '(' else ']' if m.group(1) == '[' else '}'), text)
	text = re.sub(r'(^|\s)([\u0915-\u0939\u0958-\u095f](?:[०-९\u0966-\u096f]+)?)०(?=\s|[“"\'‘])', r'\1\2)', text)

	text, _bracket_saved = _protectBrackets(text)

	text = composeMatras(text)
	text = fixGluedDigits(text)
	text = fixTrailingReph(text)
	text = re.sub(r'म्ः', 'म्झ', text)
	text = re.sub(r'०ा', 'ण', text)
	text = re.sub(r'लैि·क', 'लैङ्गिक', text)
	text = _I_DOT.sub('ङ्ग', text)
	# Stray/duplicate Preeti bracket after complete vowel sign (बनेको] -> बनेको, भएकोले] -> भएकोले):
	text = re.sub(r'([ोौेै])[\u200b\u200c\u200d\ufeff\s]*[\]\}]', r'\1', text)
	text = re.sub(r'ा[\u200b\u200c\u200d\ufeff\s]*\]', 'ो', text)
	text = re.sub(r'ा[\u200b\u200c\u200d\ufeff\s]*\}', 'ौ', text)
	text = re.sub(r'(?:(?<=[' + _CONS + r'])|(?<=[' + _CONS + r']\u094d[' + _CONS + r']))[\u200b\u200c\u200d\ufeff\s]*\]', 'े', text)
	text = re.sub(r'(?:(?<=[' + _CONS + r'])|(?<=[' + _CONS + r']\u094d[' + _CONS + r']))[\u200b\u200c\u200d\ufeff\s]*\}', 'ै', text)
	text = re.sub(r'(?<=[' + _CONS + r'])\[', 'ृ', text)
	text = re.sub(r'(?<=[' + _CONS + r'])[\u00ac¬]', 'ु', text)
	text = _preetiKeyResidue(text)

	text = _restoreBrackets(text, _bracket_saved)
	text = fixKra(text)
	text = re.sub(r'माइव्रोसफ्ट', 'माइक्रोसफ्ट', text)
	text = re.sub(_DEVA_BOUND_L + r'महव' + _DEVA_BOUND_R, 'महत्त्व', text)
	text = re.sub(_DEVA_BOUND_L + r'महव(को|का|की|मा|ले|लाई|बाट|हरू|पूर्ण)', r'महत्त्व\1', text)
	text = re.sub(_DEVA_BOUND_L + r'महवराख्ने' + _DEVA_BOUND_R, 'महत्त्व राख्ने', text)
	text = re.sub(_DEVA_BOUND_L + r'निक(?:रु|रू)[ञन्]+ज' + _DEVA_BOUND_R, 'निकुञ्ज', text)
	text = re.sub(_DEVA_BOUND_L + r'वन्यज[न्स्त]+(?:रु|रू)' + _DEVA_BOUND_R, 'वन्यजन्तु', text)
	text = re.sub(_DEVA_BOUND_L + r'छ(?:रु|रू)[टत्]+[यया]+इएको' + _DEVA_BOUND_R, 'छुट्याइएको', text)
	text = re.sub(_DEVA_BOUND_L + r'प्रसले' + _DEVA_BOUND_R, 'प्रसङ्गले', text)
	text = re.sub(_DEVA_BOUND_L + r'संख्या/टिरण' + _DEVA_BOUND_R, 'संख्या/विवरण', text)
	text = re.sub(_DEVA_BOUND_L + r'मृत\s+क' + _DEVA_BOUND_R, 'मृतक', text)
	# Preeti ":" key typed between digits (e.g. १०स्०० -> १०:००, ५स्३० -> ५:३०)
	text = re.sub(r'(?<=[\u0966-\u096f0-9])स्(?=[\u0966-\u096f0-9])', ':', text)
	return text




_settled = [False]
_docPattern = [glyphOrder.Pattern()]


def setDocumentPattern(key):
	"""Learn and use the moved-sign pattern of the document identified by `key`."""
	_docPattern[0] = glyphOrder.patternFor(key)


def documentPattern():
	return _docPattern[0]


def repair(text, broken=None):
	"""Repair `text`. `broken`: True when the document is already known to have a broken
	text layer (the caller remembers this per window); None = decide from this text."""
	if not _DEVANAGARI.search(text):
		return text
	if isExact(text):
		return text
	mixed = _aroundExact(text, lambda t: repair(t, broken))
	if mixed is not None:
		return mixed
	if broken is None:
		broken = isBroken(text)
	if not _settled[0]:
		text = _JUNK.sub("", text)  # replacement and private-use characters first (जि\ufffdल्ला)
		# signs drawn one letter too far right, Preeti words inside the line, glued words: the
		# words this settles are final for this line, so the steps below repair only what lies
		# between them (never across lines: a word settled here is not settled anywhere else)
		got = []
		fixed = glyphOrder.fixLine(text, _docPattern[0], typed=not broken, convertPreeti=bool(broken),
			markExact=got.append)
		if fixed != text:
			added = []
			for tok in " ".join(got).split():
				for t in (tok, tok.strip(_EXACT_STRIP)):
					if t and _DEVANAGARI.search(t) and t not in _EXACT:
						_EXACT[t] = True
						added.append(t)
			_settled[0] = True
			try:
				return repair(fixed, broken)
			finally:
				_settled[0] = False
				for t in added:
					_EXACT.pop(t, None)
	text = cleanShuffled(text, legacyArtifacts=bool(broken))
	text = _JUNK.sub("", text)
	if broken:
		text = _GLUED_I.sub(_gluedIFix, text)
	text = _GLUED.sub(_gluedFix, text)
	text = _SAME_SIGN.sub(r"\1", text)  # first, so a doubled ि is not taken for a misplaced one
	if broken:
		text = _SPACED_HALANT.sub("", text)  # "घ ् टना" -> "घटना"
	if not broken:
		text = _placeI(text)
	if broken:
		text = _REPH_DOUBLE.sub(r"\1", text)
	text = _SIGN_RUN_AFTER.sub(r"\1", text)
	text = _MOD_RUN.sub(r"\1", text)
	text = _SIGN_HALANT.sub(r"\1", text)
	text = _HALANT_RUN.sub("\u094d", text)
	if not broken:
		text = _ORPHAN.sub(_dropOrphan, text)
		text = _ORPHAN_BEFORE_WORD.sub(_dropOrphan, text)
	text = _SIGN_RUN_AFTER.sub(r"\1", text)
	text = unicodedata.normalize("NFC", text)
	if broken:
		text = _joinSplitWords(text)
		text = _REPH_DOUBLE.sub(r"\1", text)
		text = _SIGN_RUN_AFTER.sub(r"\1", text)
	return text



# ---------------------------------------------------------------------------------------------
# Typed Unicode: web pages, Word, e-mail. The text is what people wrote, very often through an old
# Preeti-to-Unicode converter, and its faults are of a few kinds (counted on 72,000 news articles
# from five Nepali news sites):
#   ि before a half letter          केन्दि्रत, लोकपि्रय, टि्वटर      केन्द्रित, लोकप्रिय, ट्विटर
#   two vowel signs                  अर्काे, भएकोे, काठमाडाैं        अर्को, भएको, काठमाडौं
#   a sign typed twice               गर्दैै, सुुरु, नंं               गर्दै, सुरु, नं
#   ँ / ं typed before the sign      हँुदै, बंैक, सधँै                हुँदै, बैंक, सधैँ
#   Preeti's ँ read as ा             नयाा, पााच, बााकी               नयाँ, पाँच, बाँकी
#   Preeti keys left in the text     पु¥याउने, २०७३÷७४               पुर्‍याउने, २०७३/७४
#   अ + sign                         अाफ्नो, सीइअो                    आफ्नो, सीइओ
#   a virama typed twice             विद्युत््, खुट््टा                विद्युत्, खुट्टा
#   half letter + ा (Preeti f)        जिल्ल्ाा, स्व्ाास्थ्य             जिल्ला, स्वास्थ्य
#   a sign typed after a half letter  प्रस्ुतत                         प्रस्तुत
#   reph after its letter            निणर्ायक, वषर्ीय                 निर्णायक, वर्षीय
#   ्र typed after the vowel sign     दु्रत, गु्रप, थुपै्र              द्रुत, ग्रुप, थुप्रै
#   ि typed after another sign       लािग                             लागि
#   a visarga standing for a colon   समय ः ५ बजे                       समय : ५ बजे
# Only sequences that cannot occur in correct Unicode are changed. A word is never exchanged for
# another word, and words are never joined or split: that is for PDF text layers, whose faults
# come from glyphs, not from typing (on web pages it turned गरेपछि into गतेपछि).
# ---------------------------------------------------------------------------------------------
_EYELASH_KEY = re.compile("(?<=[\u0900-\u097f])\u00a5(?=[\u0900-\u097f])")
_SLASH_KEY = re.compile("(?<=[\u0900-\u097f])\u00f7(?=[\u0900-\u097f])")
_I_BEFORE_HALF = re.compile("([" + _CONS + "]\u093c?)\u093f\u094d((?:[" + _CONS + "]\u093c?\u094d)*[" + _CONS + "]\u093c?)")
_NASAL_BEFORE_SIGN = re.compile("([\u0901\u0902])([" + _SIGNS + "]+)")
_AA_TWICE = re.compile("\u093e\u093e+")
_HALF_AA = re.compile("\u094d\u093e")
_REPH_BEFORE_SIGN = re.compile("([" + _CONS + "]\u093c?)\u0930\u094d([" + _SIGNS + "])")
_RAKAR_AFTER_SIGN = re.compile("([\u093e\u0940-\u094c]+)\u094d\u0930")
_SIGN_AFTER_VIRAMA = re.compile("\u094d([" + _SIGNS + "]+)((?:[" + _CONS + "]\u093c?\u094d)*[" + _CONS + "]\u093c?)?")
_LONE_VISARGA = re.compile("(?<!\\S)\u0903(?=\\s|$)")
_FULL_VOWEL_SIGN = (("\u0906\u0948", "\u0914"), ("\u0906\u0947", "\u0913"),
	("\u093e\u094b", "\u094b"), ("\u094b\u093e", "\u094b"), ("\u093e\u094c", "\u094c"), ("\u094c\u093e", "\u094c"))
# ट or ड with ृ: Preeti's 6[ / 8[ typed for ट्ट / ड्ड (छुटृाछुट्टै); no Nepali word has टृ or डृ
_DOUBLED_BY_RI = re.compile("([\u091f\u0921])\u0943")
_TYPED_FAULT = re.compile(
	"\u093f\u094d|\u094d[" + _SIGNS + "]|[" + _SIGNS + _MODS + "]\u094d|[" + _SIGNS + "][" + _SIGNS + "]|[\u0901\u0902][" + _SIGNS + "]|"
	"([\u0900-\u0903])\\1|\u094d\u094d|[\u0900-\u097f][\u00a5\u00f7][\u0900-\u097f]|[\u0905\u0906\u090f][" + _SIGNS + "]|"
	"(?<!\\S)\u0903(?=\\s|$)|[\u091f\u0921]\u0943"
)


def visargaAsColon(text):
	"""A PDF's visarga standing alone is a colon typed with Preeti's M key (संविधान मूल कानून ः, or ः
	alone where the viewer gives it as a piece of its own): read as a colon."""
	if "\u0903" not in text:
		return text
	if text.strip() == "\u0903":
		return text.replace("\u0903", ":")
	return _LONE_VISARGA_PDF.sub(_colon, text)


# in a PDF also before a dash or bracket (नलागेमा यस ऐनमा ः–(क))
_LONE_VISARGA_PDF = re.compile("(?<!\\S)\u0903(?=[\\s\u2013\u2014\\-(),;]|$)")

# Fake bold: some PDFs draw a heading three or four times over itself, and some viewers (older
# PDF.js in Chrome's "PDF Viewer" extension) give the text that many times in a row:
# k|:tfjgk|:tfjgk|:tfjgk|:tfjgffff, a whole title four times. A piece of three or more characters,
# with letters in it, repeated at least three times in a row is kept once (two copies can be real
# Nepali: ठाउँठाउँ, बेला बेला).
_OVERPRINT = re.compile("(.{3,}?)\\1{2,}", re.S)
_OVERPRINT_SIGN = re.compile("([A-Za-z\\]\\}\\[\"'+\u093e-\u094c\u0901-\u0903])\\1{2,}")


def collapseOverprint(text):
	"""The text of a heading drawn three or four times over itself, once."""
	if len(text) < 9 or len(text) > 2000:
		return text

	def one(m):
		c = m.group(1)
		if sum(1 for ch in c if ch.isalpha() or "\u0900" <= ch <= "\u097f" and not "\u0966" <= ch <= "\u096f") < 2:
			return m.group(0)
		return c

	out = _OVERPRINT.sub(one, text)
	if out != text:
		# the sign drawn after the repeated piece is repeated as often (…jgffff: ा four times)
		out = _OVERPRINT_SIGN.sub(r"\1", out)
	return out


def _colon(m):
	"""A visarga standing alone after a word is a colon typed with Preeti's M key (समय ः ५ बजे);
	in a list of the signs themselves (ँ ं ः) it stays."""
	s = m.string
	i = m.start()
	while i > 0 and s[i - 1].isspace():
		i -= 1
	j = i
	while j > 0 and not s[j - 1].isspace():
		j -= 1
	return ":" if any(c in _DEVA_BASE or "\u0966" <= c <= "\u096f" or c.isalnum() for c in s[j:i]) else m.group(0)


def hasTypedFault(text):
	"""A sequence that never occurs in correct Unicode Devanagari (see repairTyped)."""
	return bool(_TYPED_FAULT.search(text))


def _aaTwice(m):
	"""ाा: Preeti's ँ key read as ा by a converter (नयाा, पााच); ा when ाँ makes no word."""
	s = m.string
	i, j = m.start(), m.end()
	a = i
	while a > 0 and not s[a - 1].isspace():
		a -= 1
	b = j
	while b < len(s) and not s[b].isspace():
		b += 1
	word = s[a:i] + "\u093e\u0901" + s[j:b]
	return "\u093e\u0901" if neLexicon.isWord(_core(word)) else "\u093e"


def repairTyped(text):
	"""Fix typed Unicode (web pages, documents) where it cannot be correct; correct text is unchanged."""
	if not _DEVANAGARI.search(text):
		return text
	if isExact(text):
		return text
	mixed = _aroundExact(text, repairTyped)
	if mixed is not None:
		return mixed
	text = glyphOrder.fixLine(text, None, typed=True, convertPreeti=False)
	text = unicodedata.normalize("NFC", text)
	if not _TYPED_FAULT.search(text):
		return text
	text = _EYELASH_KEY.sub("\u0930\u094d\u200d", text)
	text = _DOUBLED_BY_RI.sub("\\1\u094d\\1", text)
	text = _SLASH_KEY.sub("/", text)
	text = _I_BEFORE_HALF.sub("\\1\u094d\\2\u093f", text)
	text = _NASAL_BEFORE_SIGN.sub(lambda m: m.group(2) + m.group(1), text)
	# a reph typed after its letter (निणर्ायक): र् is never followed by a vowel sign
	text = _REPH_BEFORE_SIGN.sub("\u0930\u094d\\1\\2", text)
	# ्र typed after the vowel sign (दु्रत) belongs to the letter: द्रुत
	text = _RAKAR_AFTER_SIGN.sub("\u094d\u0930\\1", text)
	# Preeti's half letter + ा is the full letter (जिल्ल्ाा: the stroke completes ल)
	text = _HALF_AA.sub("", text)
	# a sign after a half letter belongs to the letter that completes the conjunct
	text = _SIGN_AFTER_VIRAMA.sub(lambda m: "\u094d" + m.group(2) + m.group(1) if m.group(2) else m.group(1), text)
	text = _AA_TWICE.sub(_aaTwice, text)
	text = composeMatras(text)
	for a, b in _FULL_VOWEL_SIGN:
		text = text.replace(a, b)
	text = _SAME_SIGN.sub(r"\1", text)
	# ि typed after another sign, before its letter (लािग): after the letter
	text = _placeI(text)
	text = _SIGN_RUN_AFTER.sub(r"\1", text)
	text = _MOD_RUN.sub(r"\1", text)
	text = _SIGN_HALANT.sub(r"\1", text)
	text = _HALANT_RUN.sub("\u094d", text)
	text = _LONE_VISARGA.sub(_colon, text)
	return unicodedata.normalize("NFC", text)


def repairIn(text, pdf=False, brokenDoc=False):
	"""The repair for where the text comes from: a PDF's text layer (or a document already shown
	to be damaged) gets the full repair; typed Unicode only loses what cannot be correct."""
	if brokenDoc:
		return repair(text, broken=True)
	if pdf:
		# a PDF whose text layer has not shown damage: only lines with fault marks, or with a word
		# that letter swaps turn into a common word (बालबाललका -> बालबालिका), get the full repair
		# (2.0.9; 1.8.2 changed 5 of 250 correct lines, 2.1.0 changed 118 by swapping letters in
		# correct words: नसकेको -> सिकेको, दिनुभयो -> दर्नुभयो)
		if isExact(text):
			return text  # (the PDF's own text, rebuilt exactly: nothing to look for in it)
		return repair(text, broken=True if (isBroken(text) or _swapEvidence(text)) else None)
	return repairTyped(text)

_DEVA_BASE = frozenset(chr(c) for c in list(range(0x0904, 0x093A)) + list(range(0x0958, 0x0962)) + list(range(0x0972, 0x0980)))


def _dropOrphan(m):
	"""An _ORPHAN match is dropped only after a word with a letter in it ("रहेकाे ा"): a list of the
	signs themselves ("ि ी ु ू", "ँ ं ः" in a lesson) is correct text."""
	s = m.string
	j = i = m.start()
	while j > 0 and not s[j - 1].isspace():
		j -= 1
	if any(c in _DEVA_BASE for c in s[j:i]):
		return ""
	return m.group(0)


def _placeI(text):
	prev = None
	while prev != text:
		prev = text
		text = _MISPLACED_I.sub(lambda m: m.group(1) + m.group(2) + "\u093f", text)
		text = _DETACHED_I.sub(lambda m: m.group(1) + m.group(2) + "\u093f", text)
	return text


def _core(tok):
	return tok.strip(_EDGE_PUNCT)


def _proven(word):
	"""The dictionary itself (no word counts): the proof needed before a character is dropped."""
	if not neLexicon.isLoaded() or not word:
		return False
	return neLexicon.isWord(word)


def _known(word):
	"""Dictionary word. र्‍य (with a joiner, the eyelash ra of गर्‍यो) and र्य are two spellings of the
	same word, and the dictionary has some words only one way (पुर्‍याइ was read सर्‍याइ, भर्याङ मर्याङ)."""
	if not neLexicon.isLoaded() or not word:
		return False
	if neLexicon.isWord(word):
		return True
	if "\u200d" in word or "\u200c" in word:
		plain = word.replace("\u200d", "").replace("\u200c", "")
		if plain and neLexicon.isWord(plain):
			return True
	if "\u0930\u094d\u092f" in word and neLexicon.isWord(word.replace("\u0930\u094d\u092f", "\u0930\u094d\u200d\u092f")):
		return True
	# words of running Nepali text (कोडको, बैंकले, वापत): left as they are
	return glyphOrder.solid(word)


_fixCache = {}


_DIGITS = re.compile("[0-9\u0966-\u096f]")


def _fixWord(w):
	"""`w` itself if it is a word; else `w` with one repeated piece removed, if that is a word
	("गर्नुभर्नुयो" -> "गर्नुभयो", "सूचसूना" -> "सूचना"); else None."""
	if _DIGITS.search(w):
		return w if _known(w) else None  # numbers are never "repaired"
	if _known(w):
		return w
	if isSpellingVariant(w):
		return w  # सुदुर is not damaged सदर
	if len(w) < 3 or len(w) > 30:
		return None
	if w in _fixCache:
		return _fixCache[w]
	found = None
	n = len(w)
	for L in (4, 3, 2, 1):
		for i in range(1, n - L + 1):
			piece = w[i:i + L]
			if piece in w[max(0, i - 8):i]:
				cand = w[:i] + w[i + L:]
				if _known(cand):
					found = cand
					break
		if found:
			break
	if len(_fixCache) > 20000:
		_fixCache.clear()
	_fixCache[w] = found
	return found


def _splitWord(w):
	"""Two words stuck together: "प्रधानमन्त्रीलेराष्ट्रिय" -> "प्रधानमन्त्रीले राष्ट्रिय"."""
	if len(w) < 6 or _noSplit:
		return None
	best = None
	for i in range(4, len(w) - 3):
		a, b = w[:i], w[i:]
		if b[0] in _SIGN_CHARS or a[-1] == "\u094d":
			continue
		if _splitPart(a) and _splitPart(b):
			if best is None or min(len(a), len(b)) > min(len(best[0]), len(best[1])):
				best = (a, b)
	if best is None or glyphOrder.known(w):
		return None  # a word of running text (पूर्वसूचना, आतिथ्यतामा) is not cut
	return best[0] + " " + best[1]


def _splitPart(p):
	"""A piece a stuck-together word may be cut into: a dictionary word, or a common word of the
	news text (a rare one, often a name or a typo there, is not enough: पञ्चासेमा is no पञ्चा सेमा)."""
	return _proven(p) or (glyphOrder.solid(p) and glyphOrder.frequency(p) >= 20)


_SIGN_CHARS = set(chr(c) for c in range(0x093E, 0x094E)) | {"\u0901", "\u0902", "\u0903", "\u093c"}
_DANDA_REPEAT = re.compile("^(\\S+?)([\u0964\u0965])(\\S+)$")


def _edges(tok):
	core = tok.strip(_EDGE_PUNCT)
	if not core:
		return "", tok, ""
	start = tok.index(core)
	return tok[:start], core, tok[start + len(core):]


JOIN_COST = 1.0
LENGTH_POWER = 1.4  # a word of n letters scores n ** LENGTH_POWER (longer real words win)


def _wscore(word):
	return len(word) ** LENGTH_POWER


def _groupWord(pieces):
	"""Text of pieces joined (no space), with outer punctuation kept apart. None if inner punctuation."""
	for k, p in enumerate(pieces):
		lead, core, trail = _edges(p)
		if not core or (k > 0 and lead) or (k < len(pieces) - 1 and trail):
			return None
	joined = "".join(pieces)
	return _edges(joined)


def _variants(pieces):
	"""Ways to read a group of pieces as one word: a piece that starts with a vowel sign either
	keeps it (the sign belongs to the letter before the space) or drops it (a repeated sign)."""
	outs = [""]
	for k, p in enumerate(pieces):
		lead, core, trail = _edges(p) if k == 0 else ("", p, "")
		if k > 0 and core and core[0] in _SIGN_CHARS:
			stripped = core.lstrip("".join(_SIGN_CHARS) + "\u094d")
			outs = [o + core for o in outs] + [o + stripped for o in outs]
		else:
			outs = [o + p for o in outs]
	return outs[:4]


_readCache = {}


def _readings(core, allowSwaps=True):
	"""Dictionary words this damaged piece could be; the longest wins (क्षति over क्षत)."""
	key = (core, allowSwaps)
	if key in _readCache:
		return _readCache[key]
	if len(_readCache) > 30000:
		_readCache.clear()
	r = _readingsUncached(core, allowSwaps)
	_readCache[key] = r
	return r


_VARIANT_PAIRS = (("\u093f", "\u0940"), ("\u0941", "\u0942"), ("\u0902", "\u0901"))


def isSpellingVariant(w):
	"""True if `w` is not a dictionary word but differs from one only in a short / long vowel sign
	(ि ी, ु ू) or ं ँ. "सुदुर" for "सुदूर" is a spelling the writer chose, not damage."""
	if not neLexicon.isLoaded() or not w or len(w) < 3:
		return False
	for a, b in _VARIANT_PAIRS:
		for x, y in ((a, b), (b, a)):
			if x not in w:
				continue
			if _known(w.replace(x, y)):
				return True
			for i, ch in enumerate(w):
				if ch == x and _known(w[:i] + y + w[i + 1:]):
					return True
	return False


def _readingsUncached(core, allowSwaps):
	found = []
	seen = set()
	stripped = core.lstrip("".join(_SIGN_CHARS) + "\u094d")
	if _known(core) or re.fullmatch(_CLUSTER, core):
		return core  # dictionary words and valid isolated conjuncts are not damaged
	if isSpellingVariant(core) and not _DOUBLED.search(core) and not _GLUED_I.search(core):
		return core  # the writer's own spelling of a real word: read as written
	decoded = _decodeWord(core) if _DOC_SWAPS else None
	if decoded:
		return decoded  # this document's own pattern explains the word
	for c in (core, _SIGN_RUN.sub(r"\1", _placeI(core)), stripped if stripped != core else ""):
		if c in seen or not c:
			continue
		seen.add(c)
		if _known(c):
			found.append(c)
			continue
		for f in (_fixWord(c), swapFix(c) if allowSwaps else None):
			if f:
				found.append(f)
	if not found:
		return None
	unique = set(found)
	return next(iter(unique)) if len(unique) == 1 else None


def _isRealPiece(piece):
	core = _edges(piece)[1]
	if not core or not _DEVANAGARI.search(core):
		return True
	return _known(core) or isSpellingVariant(core) or bool(_DIGITS.search(core))


def _swapReadingOf(core):
	"""A known word the letter-swap readings make of `core` (for glyphOrder), or None."""
	if not neLexicon.isLoaded() or len(core) < 3:
		return None
	r = _readings(core, allowSwaps=True)
	return r if r and r != core and _known(r) else None


glyphOrder.setSwapReading(_swapReadingOf)


def _swapEvidence(text):
	"""A word no list knows that letter swaps make a common word (seen 60 times or more in the
	news text): the line comes from a text layer with swapped glyphs."""
	if not neLexicon.isLoaded():
		return False
	for tok in text.split():
		core = _core(tok)
		if len(core) < 4 or not _DEVANAGARI.search(core) or glyphOrder.known(core):
			continue
		if _EXACT and (tok in _EXACT or core in _EXACT):
			continue  # (a word rebuilt exactly from the PDF is no evidence of swapped glyphs)
		r = _swapReadingOf(core)
		if r and glyphOrder.frequency(r) >= 60:
			return True
	return False


def _bestForm(pieces):
	"""(score, text) for one group of pieces read as one word."""
	if len(pieces) == 1:
		lead1, core1, trail1 = _edges(pieces[0])
		if core1 and glyphOrder.solid(core1):
			# a word of running Nepali text is kept: no letter swap (नसकेको was read सिकेको)
			return (_wscore(core1), pieces[0])
	phrase = " ".join(pieces)
	if len(pieces) > 1 and _known(phrase):
		return (_wscore(phrase), phrase)
	g = _groupWord(pieces)
	if g is None:
		return None
	lead, core, trail = g
	if len(pieces) == 1 and all(ch in _SIGN_CHARS or ch == "\u094d" for ch in core):
		r = swapFix(core) if len(core) >= 2 else None
		if r:
			return (_wscore(r) - 1.0, lead + r + trail)  # "ििा" -> "वटा"
		return (-1.0, pieces[0])  # a vowel sign on its own: belongs to a neighbour
	penalty = JOIN_COST * (len(pieces) - 1)
	forced = len(pieces) > 1 and _CANNOT_START.match(_edges(pieces[1])[1] or " ")
	if len(pieces) > 1 and not forced and (all(_edges(p)[1].endswith("\u094d") for p in pieces[:-1]) or (len(pieces) == 2 and _edges(pieces[0])[1] in ("प्र", "वि", "उप", "अनु", "प्रति", "सं", "सम्", "सु", "कु", "गैर"))):
		# a space after a halant or common prefix, inside a word the PDF viewer cut (सम् बन् धी,
		# पररच् छेद, प्र चलित): joined when the whole is a word, even if each piece is one by itself
		r = _readings(core, allowSwaps=True)
		if r and _known(r):
			forced = True
	if len(pieces) > 1 and not forced and all(_isRealPiece(p) for p in pieces):
		return None  # every piece is already a word (or a spelling of one): the space is real
	if forced:
		penalty = -0.5  # the second piece cannot begin a word: joining is certainly right
	best = None
	for v in (_variants(pieces) if len(pieces) > 1 else [core]):
		vl, vc, vt = _edges(v) if len(pieces) > 1 else (lead, v, trail)
		r = _readings(vc, allowSwaps=len(pieces) == 1 or bool(forced))
		if r and (best is None or len(r) > len(best[1])):
			best = (vl, r, vt)
	if best:
		return (_wscore(best[1]) - penalty, best[0] + best[1] + best[2])
	if len(pieces) == 1:
		split = _splitWord(core)
		if split:
			return (sum(_wscore(x) for x in split.split()) - 2.0, lead + split + trail)
		# not a known word: still apply the safe placement rules
		return (0.0, lead + _SIGN_RUN.sub(r"\1", _placeI(core)) + trail)
	if forced:
		v = _variants(pieces)[-1]
		return (0.0, _SIGN_RUN.sub(r"\1", _placeI(v)))
	return None


def _joinSplitWords(text):
	"""Dictionary-guided repair of one line. The line is cut into pieces at single spaces;
	the best grouping of pieces into words is chosen: dictionary words score their length,
	each join costs a little, so correct text (already real words) is left as it is.
	Inside a group, a repeated piece may be dropped and two stuck words may be split, but
	only when the result is a dictionary word."""
	toks = _TOKEN.findall(text)
	out = []
	i = 0
	while i < len(toks):
		# collect a run of Devanagari pieces separated by single spaces
		if toks[i].isspace() or not _DEVANAGARI.search(toks[i]):
			out.append(toks[i])
			i += 1
			continue
		run = [toks[i]]
		j = i + 1
		while j + 1 < len(toks) and toks[j] == " " and _DEVANAGARI.search(toks[j + 1]):
			run.append(toks[j + 1])
			j += 2
		out.append(_segment(run))
		i = j
	return "".join(out)


def _segment(pieces):
	original = " ".join(pieces)
	if _known(original):
		return original
	pieces = [_DANDA_REPEAT.sub(lambda m: m.group(1) + m.group(2) if m.group(3).strip(_EDGE_PUNCT) and m.group(1).endswith(m.group(3).strip(_EDGE_PUNCT)) else m.group(0), p) for p in pieces]
	n = len(pieces)
	best = [(0.0, [])] + [None] * n
	for end in range(1, n + 1):
		for size in range(1, min(4, end) + 1):
			start = end - size
			if best[start] is None:
				continue
			form = _bestForm(pieces[start:end])
			if form is None:
				continue
			score = best[start][0] + form[0]
			if best[end] is None or score > best[end][0] + 1e-9:
				best[end] = (score, best[start][1] + [form[1]])
	if best[n] is None:
		return " ".join(pieces)
	return " ".join(best[n][1])


# ---------------------------------------------------------------------------
# Letter swaps of damaged PDFs (MS Word "Save as PDF" and others)
#
# Some PDF makers store, for each glyph on the page, a wrong character: the ि glyph comes out
# as त / ज / र, ट as ि, स् as ज, the reph as the letter under it (कार्य -> कायय), and so on.
# The swaps happen glyph by glyph in on-screen order, so candidates are made in on-screen
# order (ि before its letter, reph after it), turned back into Unicode order, and accepted
# only if the result is a dictionary word. The swap table (confusions.json) was learned by
# aligning PDF text with OCR of the same pages (tools/learn_confusions.py).
# ---------------------------------------------------------------------------

REPH_MARK = ""
_CLUSTER_RE = re.compile(_CLUSTER)
_CONFUSIONS = []


def loadConfusions(path=None):
	global _CONFUSIONS
	import json
	import os
	if path is None:
		path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "confusions.json")
	try:
		with open(path, encoding="utf-8") as f:
			data = json.load(f)
	except (OSError, ValueError):
		_CONFUSIONS = []
		return 0
	pairs = []
	for key, count in data.items():
		src, _, dst = key.partition("\t")
		if src:
			pairs.append((src.replace("R", REPH_MARK), dst.replace("R", REPH_MARK), count))
	pairs.sort(key=lambda p: -p[2])
	_CONFUSIONS = pairs
	return len(pairs)


def toVisual(word):
	"""Unicode order -> on-screen order: ि before its consonant cluster, reph after its cluster."""
	out = []
	i = 0
	n = len(word)
	while i < n:
		reph = word.startswith("र्", i) and i + 2 < n and word[i + 2] in _CONS_SET
		start = i + 2 if reph else i
		m = _CLUSTER_RE.match(word, start) if start < n and word[start] in _CONS_SET else None
		if m:
			cl = m.group(0)
			end = m.end()
			if end < n and word[end] == "ि":
				out.append("ि" + cl)
				end += 1
			else:
				out.append(cl)
			if reph:
				out.append(REPH_MARK)
			i = end
		else:
			out.append(word[i])
			i += 1
	return "".join(out)


def fromVisual(text):
	"""On-screen order -> Unicode order (inverse of toVisual)."""
	out = []
	i = 0
	n = len(text)
	while i < n:
		ch = text[i]
		if ch == "ि" and i + 1 < n and text[i + 1] in _CONS_SET:
			m = _CLUSTER_RE.match(text, i + 1)
			out.append(m.group(0) + "ि")
			i = m.end()
			continue
		if ch == REPH_MARK:
			# attach र् before the cluster that precedes (skipping vowel signs)
			j = len(out) - 1
			while j >= 0 and all(c in _SIGNS_SET for c in out[j]):
				j -= 1
			if j >= 0:
				out[j] = "र्" + out[j]
			i += 1
			continue
		if ch in _CONS_SET:
			m = _CLUSTER_RE.match(text, i)
			out.append(m.group(0))
			i = m.end()
			continue
		out.append(ch)
		i += 1
	return "".join(out)


_CONS_SET = set(chr(c) for c in range(0x0915, 0x093A)) | set(chr(c) for c in range(0x0958, 0x0960))
_SIGNS_SET = set(chr(c) for c in range(0x093E, 0x094D)) | {"ँ", "ं", "ः", "ॢ", "ॣ"}
_swapCache = {}
# letters most often found stored as ि in Word-made PDFs (from the bulletin analysis)
_I_FOR = "\u091f\u0935\u0925\u0924\u0926\u0928\u0930\u0938\u0932\u0915\u092e\u092a\u092f\u0939\u0917\u092c\u091c\u091a\u0920\u0921"


def _structuralSwaps(w):
	"""Swaps that follow from how the glyphs are drawn: a consonant standing where a ि is drawn
	(right before another consonant) may be the ि; a doubled consonant may be consonant + reph."""
	pairs = []
	# a letter glyph stored as ि (Word PDFs: घिना = घटना, तिा = तथा, ििा = वटा)
	# ु drawn one letter too far right: "रामपरु" -> "रामपुर", "तबद्यतु" -> "बिद्युत"
	for k in range(len(w) - 2):
		if w[k] in _CONS_SET and w[k + 1] in _CONS_SET and w[k + 2] in "\u0941\u0942\u0943":
			pairs.append((w[k:k + 3], w[k] + w[k + 2] + w[k + 1], 0))
	for k in range(len(w) - 1):
		a, b = w[k], w[k + 1]
		if a in _CONS_SET and b in _CONS_SET and (k == 0 or w[k - 1] != "\u094d"):
			if a == b:
				pairs.append((a + b, a + REPH_MARK, 0))
			pairs.append((a + b, "\u093f" + b, 0))
	return pairs


def swapFix(word, maxSwaps=3):
	"""Return an unambiguous minimum-edit dictionary reading, otherwise None."""
	if not _CONFUSIONS or not neLexicon.isLoaded() or len(word) < 2 or len(word) > 25 or _DIGITS.search(word):
		return None
	cacheKey = (word, maxSwaps)
	if cacheKey in _swapCache:
		return _swapCache[cacheKey]
	frontier = [word]
	seen = {word}
	found = None
	for _depth in range(maxSwaps):
		nxt = []
		readings = set()
		complete = True
		for w in frontier:
			for src, dst, _count in _DOC_SWAPS + ([] if len(_DOC_SWAPS) >= 5 else _CONFUSIONS) + _structuralSwaps(w):
				if not src:
					continue
				start = w.find(src)
				while start >= 0:
					cand = w[:start] + dst + w[start + len(src):]
					if cand not in seen:
						seen.add(cand)
						logical = unicodedata.normalize("NFC", fromVisual(cand))
						if logical and neLexicon.isWord(logical):
							readings.add(logical)
							if len(readings) > 1:
								complete = False
								break
						nxt.append(cand)
						if len(seen) > 1500:
							complete = False
							break
					start = w.find(src, start + 1)
				if not complete:
					break
			if not complete:
				break
		if not complete:
			break  # ambiguity or truncated search is not evidence for a correction
		if readings:
			found = next(iter(readings))
			break
		if len(nxt) > 150:
			break
		frontier = nxt
	if len(_swapCache) > 20000:
		_swapCache.clear()
	_swapCache[cacheKey] = found
	return found


# ---------------------------------------------------------------------------
# Learning one document's own pattern
#
# Each damaged PDF stores its own wrong characters (Word writes a different glyph table for each
# document and font). Before reading, the whole document's text is read once; for the words that
# are not dictionary words, every single-letter swap (in on-screen order) is tried, and the swaps
# that turn many DIFFERENT words of this document into dictionary words are taken as this
# document's pattern. They are then tried first, before the general table.
# ---------------------------------------------------------------------------

_DOC_SWAPS = []          # (src, dst, count) learned for the document being read
_docSwapKey = None
_SWAP_TARGETS = ["ि", "र्"[0:0] + REPH_MARK, "", "स्"] + \
	[chr(c) for c in range(0x0915, 0x093A)] + \
	["ा", "ी", "ु", "ू", "ृ", "े", "ै", "ो", "ौ", "ं", "ँ", "्"]


def _applyAll(w, swaps):
	"""Apply learned swaps all at once (like decoding a cipher: ग->ि and ि->ग together swap them).
	Uses the first (strongest) meaning of each stored piece."""
	cands = _decodings(w, swaps, limit=1)
	return cands[0] if cands else w


def _decodings(w, swaps, limit=48):
	"""All readings of `w` under the learned swaps, where a stored piece may have several meanings
	(in some PDFs ि stands for ग, ध and ख). Strongest meanings first."""
	if not swaps:
		return [w]
	table = {}
	for src, dst, _n in swaps:
		table.setdefault(src, [])
		if dst not in table[src]:
			table[src].append(dst)
	lens = sorted({len(k) for k in table}, reverse=True)
	parts = []
	i = 0
	n = len(w)
	while i < n:
		for L in lens:
			piece = w[i:i + L]
			if len(piece) == L and piece in table:
				parts.append(table[piece] + ([piece] if limit > 1 else []))
				i += L
				break
		else:
			parts.append([w[i]])
			i += 1
	out = [""]
	for opts in parts:
		out = [o + x for o in out for x in opts][: max(limit, 1) * 4]
	return out[:limit]


def _decodeWord(w):
	"""A dictionary word this damaged word stands for under this document's pattern, or None."""
	readings = set()
	for cand in _decodings(w, _DOC_SWAPS):
		logical = unicodedata.normalize("NFC", fromVisual(cand))
		if logical != w and _known(logical):
			readings.add(logical)
			if len(readings) > 1:
				return None
	return next(iter(readings)) if readings else None


def learnDocumentSwaps(text, maxWords=300, minWords=5, rounds=12, timeLimit=20.0, pause=None):
	"""Learn this document's letter swaps from its own text, in rounds: each round finds the
	swap (a stored piece of 1-3 characters -> a letter or sign) that turns the most DIFFERENT
	unknown words into dictionary words, given the swaps already learned. timeLimit is processor
	time of this thread; pause() is called often (background work that gives way to NVDA)."""
	import time
	if not neLexicon.isLoaded():
		return []
	clock = getattr(time, "thread_time", time.process_time)
	start = clock()
	text = _basicClean(text)
	unknown = []
	seen = set()
	total = 0
	for tok in text.split():
		w = _core(tok)
		if len(w) < 3 or w in seen or _DIGITS.search(w) or not _DEVANAGARI.search(w) or not w.isprintable():
			continue
		seen.add(w)
		total += 1
		if not neLexicon.isWord(w):
			unknown.append(w)
		if len(unknown) >= maxWords:
			break
	learned = []

	def fixed(w):
		return neLexicon.isWord(unicodedata.normalize("NFC", fromVisual(w)))

	def explained(w):
		return any(fixed(c) for c in _decodings(w, learned, limit=24))

	for _round in range(rounds):
		if clock() - start > timeLimit:
			break
		pending = []
		for w in unknown:
			if pause is not None:
				pause()
			if not explained(w):
				pending.append(_applyAll(w, learned))
		counts = {}
		for v in pending:
			if pause is not None:
				pause()
			done = set()
			n = len(v)
			for i in range(n):
				for L in (1, 2, 3, 4, 5):
					if i + L > n:
						break
					src = v[i:i + L]
					if L > 3 and "\u094d" not in src:
						continue  # long pieces only for conjunct glyphs like ष्ट्र
					for dst in _SWAP_TARGETS:
						if dst == src:
							continue
						cand = v[:i] + dst + v[i + L:]
						if fixed(cand):
							key = (src, dst)
							if key not in done:
								done.add(key)
								counts[key] = counts.get(key, 0) + 1
			if clock() - start > timeLimit:
				break
		have = {(x[0], x[1]) for x in learned}
		meanings = {}
		for x in learned:
			meanings[x[0]] = meanings.get(x[0], 0) + 1
		counts = {k: v for k, v in counts.items() if k not in have and meanings.get(k[0], 0) < 3}
		if not counts:
			break
		(src, dst), n = max(counts.items(), key=lambda kv: (kv[1], -len(kv[0][0])))
		if n < minWords:
			break
		learned.append((src, dst, n))
	# keep the pattern only if, taken together, it explains a clear share of the unknown words
	if learned and unknown:
		good = sum(1 for w in unknown if explained(w))
		if good < 0.15 * len(unknown) or good < 10:
			return []
	return learned


def _basicClean(text):
	"""The safe, rule-only part of repair (no dictionary decisions), used before learning."""
	text = _JUNK.sub("", text)
	text = _SAME_SIGN.sub(r"\1", text)
	text = _SIGN_RUN_AFTER.sub(r"\1", text)
	text = _MOD_RUN.sub(r"\1", text)
	text = _SIGN_HALANT.sub(r"\1", text)
	text = _HALANT_RUN.sub("\u094d", text)
	return unicodedata.normalize("NFC", text)


def setDocumentSwaps(swaps, key):
	"""Use `swaps` (from learnDocumentSwaps) for the document identified by `key`."""
	global _DOC_SWAPS, _docSwapKey
	swaps_list = list(swaps) if swaps else []
	if key == _docSwapKey and _DOC_SWAPS == swaps_list:
		return
	_DOC_SWAPS = swaps_list
	_docSwapKey = key
	_swapCache.clear()
	_readCache.clear()


# -- last clean-up of a word rebuilt from a PDF ---------------------------------------------------

_M_FIX = re.compile("([\u092a\u092d])([\u093e-\u094c\u094d\u0902\u0901]*)m")
_M_LETTER = {"\u092a": "\u092b", "\u092d": "\u091d"}
_STRAY_REPH = re.compile("(\u093e)\u0930\u094d([\u0907\u0908])")


def finalClean(fixed, isWord=None):
	"""Small, certain corrections on a rebuilt word (None when nothing changes):
	* the Preeti overlay key m written after प or भ draws फ or झ (आप्mना is आफ्ना, बुभ्mदा is बुझ्दा);
	* a stray reph between ा and इ/ई (समेतलार्ई is समेतलाई);
	* an extra halant that makes a word unknown, removed only when the word then is a known one."""
	if not fixed:
		return None
	out = fixed
	if "m" in out:
		out = _M_FIX.sub(lambda m: _M_LETTER[m.group(1)] + m.group(2), out)
	if "\u0930\u094d" in out:
		out = _STRAY_REPH.sub("\\1\\2", out)
	if isWord is not None and "\u094d" in out:
		m = re.search("[\u0900-\u097f\u200d]+", out)
		core = m.group(0) if m else ""
		if core and not isWord(core):
			for i, c in enumerate(core):
				if c == "\u094d" and i > 0 and core[i - 1] in "\u092f\u0930\u0932\u0935":
					cand = core[:i] + core[i + 1:]
					if isWord(cand):
						out = out.replace(core, cand, 1)
						break
	return out if out != fixed else None


# ---------------------------------------------------------------------------
# Devanagari file names / titles shown as mojibake (UTF-8 bytes read as Windows-1252):
# "à¤§à¤°à¥_à¤®" is धर्म. Bytes that Windows-1252 has no character for (0x81 0x8D 0x8F 0x90 0x9D)
# are lost and shown as "_" (a name read as Latin-1 loses all of 0x80-0x9F: स्थानीय is
# "à¤¸à¥_à¤¥à¤¾à¤¨à¥_à¤¯"); such a letter is filled in only where exactly one choice makes a
# dictionary word, otherwise the word is left as it is.
# ---------------------------------------------------------------------------

_CP1252_TAIL = {}
for _b in range(0x80, 0xC0):
	try:
		_CP1252_TAIL[bytes([_b]).decode("cp1252")] = _b
	except UnicodeDecodeError:
		pass
_MOJI_RUN = re.compile("(?:\u00e0[\u00a4\u00a5][" + re.escape("".join(_CP1252_TAIL)) + "_])+")
_LOST_BYTES = (0x81, 0x8D, 0x8F, 0x90, 0x9D)
# (the letters Nepali uses among U+0900-091F and U+0940-095F)
_C1_BYTES = {0xA4: tuple(b for b in range(0x80, 0xA0) if b not in (0x80, 0x84, 0x8C, 0x8D, 0x8E, 0x91, 0x92)),
	0xA5: tuple(b for b in range(0x80, 0xA0) if b in (0x80, 0x81, 0x82, 0x83, 0x87, 0x88, 0x8B, 0x8C, 0x8D, 0x90))}
_MOJI_CACHE = {}
docWords = None  # () -> the words of the document in the foreground (set), or None


def decodeMojibake(text):
	"""Devanagari read back from UTF-8 shown as Windows-1252 (see above), or `text` unchanged."""
	if not text or "\u00e0" not in text:
		return text

	def run(m):
		s = m.group(0)
		chars = []
		lost = []
		for i in range(0, len(s), 3):
			b2 = 0xA4 if s[i + 1] == "\u00a4" else 0xA5
			b3 = _CP1252_TAIL.get(s[i + 2])
			if b3 is None:
				chars.append(None)
				lost.append(b2)
			else:
				chars.append(bytes([0xE0, b2, b3]).decode("utf-8"))
		if not lost:
			return "".join(chars)
		if len(lost) > 3 or not neLexicon.isLoaded():
			return s
		hit = _MOJI_CACHE.get(s)
		if hit is not None:
			return hit
		import itertools
		got = s
		for c1 in (False, True):
			found = set()
			for combo in itertools.product(*[[bytes([0xE0, b2, b]).decode("utf-8") for b in (_C1_BYTES[b2] if c1 else _LOST_BYTES)] for b2 in lost]):
				it = iter(combo)
				cand = "".join(c if c is not None else next(it) for c in chars)
				if _known(cand):
					found.add(cand)
			if len(found) > 1 and docWords is not None:
				# several words fit: the one the document itself has (गोरखा in a Gorkha PDF)
				try:
					inDoc = docWords()
				except Exception:
					inDoc = None
				if inDoc:
					found = {w for w in found if w in inDoc} or found
			if len(found) == 1:
				got = found.pop()
				break
			if found:
				break  # more than one word fits: left as it is
		if got != s:  # (a word left as it is may be told once the document is read)
			if len(_MOJI_CACHE) > 500:
				_MOJI_CACHE.clear()
			_MOJI_CACHE[s] = got
		return got

	return _MOJI_RUN.sub(run, text)


_PERCENT_RUN = re.compile(r"(?:%[0-9A-Fa-f]{2})+")


def decodeUrlName(text):
	"""A Devanagari file name in a URL (file:///C:/Users/.../%E0%A4%A7%E0%A4%B0...pdf, or the same
	name stored as mojibake and then percent-encoded) as its letters; `text` unchanged when no
	Devanagari comes out of it."""
	if not text or "%" not in text:
		return text
	import urllib.parse

	def dec(m):
		try:
			return urllib.parse.unquote(m.group(0), errors="strict")
		except Exception:
			return m.group(0)
	out = _PERCENT_RUN.sub(dec, text)
	if "\u00e0" in out:
		out = decodeMojibake(out)
	return out if hasDevanagari(out) else text
