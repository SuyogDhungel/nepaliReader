# -*- coding: utf-8 -*-
# Nepali Reader for NVDA - in-memory reading trace buffer and GitHub problem reporter.

from collections import deque
import json
import os
import platform
import threading
import time
import urllib.parse
import urllib.request

try:
	import wx
	import gui
	import ui
	import api
	import addonHandler
	addonHandler.initTranslation()
except ImportError:
	wx = None
	gui = None
	ui = None
	api = None
	def _(s):
		return s

REPORT_ENDPOINT = "http://130.210.108.248/nepali-reader-report"
REPO_ISSUES_NEW = "https://github.com/SuyogDhungel/nepaliReader/issues/new"
_RECENT = deque(maxlen=15)
_LOCK = threading.Lock()


def record(app="", title="", isPdf=False, pdfStatus=None, pdfFonts=None, fontNames=None, mode="", unit="", raw="", readAs=""):
	"""Record one recent reading instance in memory (fast, no disk I/O)."""
	raw_s = (raw or "").strip()
	read_s = (readAs or "").strip()
	if not raw_s and not read_s:
		return
	entry = {
		"ts": time.strftime("%H:%M:%S"),
		"app": app or "",
		"title": (title or "")[:120],
		"isPdf": bool(isPdf),
		"pdfStatus": pdfStatus,
		"pdfFonts": list(pdfFonts or [])[:12],
		"fontNames": sorted(set(f for f in (fontNames or []) if f))[:6],
		"mode": mode or "",
		"unit": str(unit or ""),
		"raw": raw_s[:220],
		"readAs": read_s[:220],
	}
	with _LOCK:
		if _RECENT and _RECENT[-1]["raw"] == entry["raw"] and _RECENT[-1]["readAs"] == entry["readAs"] and _RECENT[-1]["app"] == entry["app"]:
			return
		_RECENT.append(entry)


def recordSpoken(before, after, app="", title=""):
	"""Update the latest reading entry with the exact final spoken text after speech filtering,
	or record a direct speech-filtered utterance if no TextInfo entry was recorded."""
	b = (before or "").strip()
	a = (after or "").strip()
	if not a or "Report Problem - Nepali Reader" in title or a.startswith("Report has been submitted"):
		return
	with _LOCK:
		if _RECENT:
			last = _RECENT[-1]
			if last["readAs"] == b or last["raw"] == b or last["readAs"] in a or a in last["readAs"]:
				if b != a:
					last["readAs"] = a[:220]
				return
			if last["raw"] == b[:220] and last["readAs"] == a[:220]:
				return
		_RECENT.append({
			"ts": time.strftime("%H:%M:%S"),
			"app": app or "",
			"title": (title or "")[:120],
			"isPdf": False,
			"pdfStatus": None,
			"pdfFonts": [],
			"fontNames": [],
			"mode": "speech",
			"unit": "speech",
			"raw": b[:220],
			"readAs": a[:220],
		})


def recentEntries():
	with _LOCK:
		return list(_RECENT)


def _addonVersion():
	try:
		m = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "manifest.ini")
		with open(m, "r", encoding="utf-8") as f:
			for line in f:
				if line.startswith("version"):
					return line.split("=", 1)[1].strip().strip("\"'")
	except Exception:
		pass
	return "2.2.3"


def _nvdaVersion():
	try:
		import versionInfo
		return getattr(versionInfo, "version", "unknown")
	except Exception:
		return "unknown"


def buildReport(userNote="", plugin=None, confDict=None, enabled=None):
	lines = []
	lines.append("## Problem Report")
	if userNote and userNote.strip():
		lines.append("")
		lines.append("**Description:**")
		lines.append(userNote.strip())
	lines.append("")
	lines.append("### Environment")
	lines.append("- Add-on Version: `%s`" % _addonVersion())
	lines.append("- NVDA Version: `%s`" % _nvdaVersion())
	lines.append("- OS: `%s`" % platform.platform())
	if enabled is not None:
		lines.append("- Nepali Mode: `%s`" % ("ON" if enabled else "OFF"))
	if confDict:
		keys = ("mode", "encoding", "useFontNames", "visualCheck", "pdfFile", "repairUnicode", "autoDetectKruti")
		cfg_str = ", ".join("%s=%s" % (k, confDict.get(k)) for k in keys if k in confDict)
		if cfg_str:
			lines.append("- Settings: `%s`" % cfg_str)

	try:
		from . import fontInstaller
		ud = fontInstaller.userFontsDir()
		uf_count = len([f for f in os.listdir(ud) if f.lower().endswith(fontInstaller.FONT_EXTS)]) if os.path.isdir(ud) else 0
		lines.append("- Installed User Nepali Fonts: `%d`" % uf_count)
	except Exception:
		pass

	if plugin is not None:
		try:
			lines.append("- Attached: `%s`, Dictionary Ready: `%s`" % (
				getattr(plugin, "_attached", None), getattr(plugin, "_ready", None)
			))
			gmap = getattr(plugin, "_gestureMap", {}) or {}
			bound_keys = sorted(str(k) for k in gmap.keys())
			toggle_bound = any(all(p in k.lower() for p in ("nvda", "control", "shift", "space")) for k in bound_keys)
			lines.append("- Toggle Shortcut (`NVDA+Ctrl+Shift+Space`) Bound: `%s`" % toggle_bound)
			lines.append("- Bound Shortcuts: `%s`" % (", ".join(bound_keys) if bound_keys else "none"))
		except Exception:
			pass
		try:
			import globalPluginHandler
			import addonHandler
			addons = ["%s (%s)" % (a.name, a.version) for a in addonHandler.getRunningAddons() if "nepali" in (a.name or "").lower()]
			if addons:
				lines.append("- Running Nepali Add-ons: `%s`" % ", ".join(addons))
			insts = []
			for p in getattr(globalPluginHandler, "runningPlugins", []) or []:
				m = type(p).__module__ or ""
				if "nepali" in m.lower():
					insts.append("%s(attached=%s, toggle=%s)" % (
						m, getattr(p, "_attached", "?"),
						any(all(x in str(k).lower() for x in ("nvda", "control", "shift", "space")) for k in (getattr(p, "_gestureMap", {}) or {}))
					))
			if insts:
				lines.append("- Running Nepali Instances: `%s`" % ", ".join(insts))
		except Exception:
			pass
		try:
			fg = api.getForegroundObject() if api else None
			if fg:
				app = getattr(getattr(fg, "appModule", None), "appName", "") or ""
				lines.append("- Active Window: `%s` — %s" % (app, (getattr(fg, "name", "") or "")[:120]))
		except Exception:
			pass

	entries = recentEntries()
	lines.append("")
	lines.append("### Recent Reading Instances (%d)" % len(entries))
	if not entries:
		lines.append("_No recent reading instances captured yet._")
	else:
		for i, e in enumerate(reversed(entries[-10:]), 1):
			fonts_info = ", ".join(e["fontNames"]) if e["fontNames"] else "none/unknown"
			pdf_info = "pdf=%s" % e["isPdf"]
			if e["pdfStatus"]:
				pdf_info += "(%s)" % e["pdfStatus"]
			if e["pdfFonts"]:
				pdf_info += " pdfFonts=[%s]" % ", ".join(str(x) for x in e["pdfFonts"][:6])
			lines.append("%d. [%s] %s | %s | font=%s | %s | mode=%s" % (
				i, e["ts"], e["app"] or "?", e["title"] or "?", fonts_info, pdf_info, e["mode"]
			))
			lines.append("   Raw: %s" % e["raw"])
			lines.append("   Read: %s" % e["readAs"])
	return "\n".join(lines)


def buildIssueUrl(reportText, title="Problem Report (Nepali Reader)"):
	# Keep total URL safe for browsers/GitHub (~7000 chars)
	max_body = 5800
	body = reportText
	if len(body) > max_body:
		body = body[:max_body] + "\n\n...(truncated; full report copied to clipboard)"
	qs = urllib.parse.urlencode({"title": title, "body": body})
	return "%s?%s" % (REPO_ISSUES_NEW, qs)


def _postReport(reportText, timeout=6.0):
	payload = json.dumps({
		"version": _addonVersion(),
		"report": reportText,
	}).encode("utf-8")
	req = urllib.request.Request(
		REPORT_ENDPOINT,
		data=payload,
		method="POST",
		headers={
			"Content-Type": "application/json; charset=utf-8",
			"User-Agent": "NepaliReader/" + _addonVersion(),
		},
	)
	with urllib.request.urlopen(req, timeout=timeout) as r:
		if not (200 <= getattr(r, "status", 200) < 300):
			raise RuntimeError("HTTP %s" % getattr(r, "status", "?"))
		return r.read().decode("utf-8", "replace")


def submitReport(userNote="", plugin=None, confDict=None, enabled=None, postFn=None, copyFn=None, notifyFn=None):
	report = buildReport(userNote=userNote, plugin=plugin, confDict=confDict, enabled=enabled)
	if copyFn:
		try:
			copyFn(report)
		except Exception:
			pass
	try:
		(postFn or _postReport)(report)
		if notifyFn:
			notifyFn(_("Report has been submitted. It will be fixed soon."))
		return True, report
	except Exception:
		# Save fallback file locally when offline or unreachable
		try:
			import globalVars
			base = globalVars.appArgs.configPath
		except Exception:
			base = os.path.expanduser("~")
		out_path = os.path.join(base, "nepaliReader-problem-report.txt")
		try:
			with open(out_path, "w", encoding="utf-8") as f:
				f.write(report)
		except Exception:
			pass
		if notifyFn:
			notifyFn(_("You appear to be offline. Report copied to clipboard."))
		return False, report


def showReportDialog(plugin=None, confDict=None, enabled=None, copyFn=None):
	if wx is None or gui is None:
		return
	gui.mainFrame.prePopup()
	try:
		dlg = wx.Dialog(gui.mainFrame, title=_("Report Problem - Nepali Reader"))
		sizer = wx.BoxSizer(wx.VERTICAL)
		lbl = wx.StaticText(dlg, label=_("Describe the problem (optional):"))
		sizer.Add(lbl, 0, wx.ALL, 10)
		txt = wx.TextCtrl(dlg, style=wx.TE_MULTILINE, size=(420, 120))
		sizer.Add(txt, 1, wx.EXPAND | wx.LEFT | wx.RIGHT, 10)
		btns = dlg.CreateStdDialogButtonSizer(wx.OK | wx.CANCEL)
		ok_btn = dlg.FindWindowById(wx.ID_OK)
		if ok_btn:
			ok_btn.SetLabel(_("Send Report"))
		sizer.Add(btns, 0, wx.EXPAND | wx.ALL, 10)
		dlg.SetSizerAndFit(sizer)
		dlg.CenterOnScreen()
		txt.SetFocus()
		res = dlg.ShowModal()
		note = txt.GetValue() if res == wx.ID_OK else None
		dlg.Destroy()
	finally:
		gui.mainFrame.postPopup()

	if note is None:
		return

	def _bg():
		def _notify(msg):
			if ui:
				wx.CallAfter(ui.message, msg)
		submitReport(
			userNote=note,
			plugin=plugin,
			confDict=confDict,
			enabled=enabled,
			copyFn=copyFn,
			notifyFn=_notify,
		)

	threading.Thread(target=_bg, name="NepaliReaderReport", daemon=True).start()
