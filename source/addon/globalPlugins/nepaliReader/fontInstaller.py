# -*- coding: utf-8 -*-
# Nepali Reader for NVDA - automatic per-user installer for bundled Nepali fonts.
# Checks on startup whether any .ttf / .otf / .ttc fonts in the add-on's `fonts/` folder
# are missing from Windows (system or per-user Fonts folders), and installs missing ones
# into %LOCALAPPDATA%\Microsoft\Windows\Fonts + HKCU\...\Fonts with zero admin prompts.

import ctypes
import os
import shutil
import threading

try:
	import winreg
except ImportError:
	winreg = None

try:
	from logHandler import log
except ImportError:
	import logging
	log = logging.getLogger("nepaliReader.fontInstaller")

FONT_EXTS = (".ttf", ".otf", ".ttc")
_REG_PATH = r"Software\Microsoft\Windows NT\CurrentVersion\Fonts"
_WM_FONTCHANGE = 0x001D
_HWND_BROADCAST = 0xFFFF


def bundledFontsDir():
	return os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts")


def systemFontsDir():
	windir = os.environ.get("WINDIR") or r"C:\Windows"
	return os.path.join(windir, "Fonts")


def userFontsDir():
	local = os.environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
	return os.path.join(local, "Microsoft", "Windows", "Fonts")


def _fontDisplayName(path):
	"""Read the font's Full Name (nameID 4) or Family (nameID 1) from its OpenType name table,
	falling back to the filename stem."""
	stem = os.path.splitext(os.path.basename(path))[0]
	ext = os.path.splitext(path)[1].lower()
	suffix = " (OpenType)" if ext == ".otf" else " (TrueType)"
	try:
		from . import sfnt
	except ImportError:
		try:
			import sfnt
		except ImportError:
			return stem + suffix
	try:
		with open(path, "rb") as fp:
			data = fp.read()
		f = sfnt.Font(data)
		t = f.table("name")
		if t:
			off, length = t
			if length >= 6:
				count = sfnt._u16(data, off + 2)
				str_off = off + sfnt._u16(data, off + 4)
				names = {}
				for i in range(count):
					rec = off + 6 + 12 * i
					if rec + 12 > off + length:
						break
					plat = sfnt._u16(data, rec)
					nid = sfnt._u16(data, rec + 6)
					slen = sfnt._u16(data, rec + 8)
					soff = str_off + sfnt._u16(data, rec + 10)
					if nid in (1, 4) and soff + slen <= len(data):
						raw = data[soff:soff + slen]
						if plat == 3:
							val = raw.decode("utf-16-be", "ignore").strip()
						elif plat == 1:
							val = raw.decode("latin-1", "ignore").strip()
						else:
							continue
						if val and (nid not in names or plat == 3):
							names[nid] = val
				best = names.get(4) or names.get(1)
				if best:
					return best + suffix
	except Exception:
		pass
	return stem + suffix


def _existingFontNames(dirs):
	existing = set()
	for d in dirs:
		if not d or not os.path.isdir(d):
			continue
		try:
			for name in os.listdir(d):
				if name.lower().endswith(FONT_EXTS):
					full = os.path.join(d, name)
					try:
						if os.path.isfile(full) and os.path.getsize(full) > 0:
							existing.add(name.lower())
					except OSError:
						pass
		except OSError:
			pass
	return existing


def _registerUserFont(reg_name, dest_path):
	if winreg is None:
		return
	with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, _REG_PATH, 0, winreg.KEY_SET_VALUE) as key:
		winreg.SetValueEx(key, reg_name, 0, winreg.REG_SZ, dest_path)


def _notifyWindows(installed_paths):
	try:
		gdi32 = ctypes.windll.gdi32
		user32 = ctypes.windll.user32
		for p in installed_paths:
			gdi32.AddFontResourceW(p)
		user32.SendNotifyMessageW(_HWND_BROADCAST, _WM_FONTCHANGE, 0, 0)
	except Exception:
		pass


def ensureInstalled(src_dir=None, sys_dir=None, user_dir=None, register_fn=None, notify_fn=None):
	"""Install any bundled fonts missing from system and user Fonts folders.
	Returns the list of newly installed font filenames."""
	src_dir = src_dir or bundledFontsDir()
	if not os.path.isdir(src_dir):
		return []
	try:
		candidates = [
			f for f in sorted(os.listdir(src_dir))
			if f.lower().endswith(FONT_EXTS) and os.path.isfile(os.path.join(src_dir, f))
		]
	except OSError:
		return []
	if not candidates:
		return []

	sys_dir = sys_dir or systemFontsDir()
	user_dir = user_dir or userFontsDir()
	existing = _existingFontNames((sys_dir, user_dir))

	missing = [f for f in candidates if f.lower() not in existing]
	if not missing:
		return []

	os.makedirs(user_dir, exist_ok=True)
	reg_fn = register_fn or _registerUserFont
	not_fn = notify_fn or _notifyWindows

	installed_names = []
	installed_paths = []
	for fname in missing:
		src_path = os.path.join(src_dir, fname)
		dest_path = os.path.join(user_dir, fname)
		try:
			shutil.copy2(src_path, dest_path)
			reg_name = _fontDisplayName(src_path)
			reg_fn(reg_name, dest_path)
			installed_names.append(fname)
			installed_paths.append(dest_path)
		except Exception:
			log.debugWarning("Nepali Reader: could not install font %s" % fname, exc_info=True)

	if installed_paths:
		not_fn(installed_paths)
		log.info("Nepali Reader: installed %d missing font(s): %s" % (len(installed_names), ", ".join(installed_names)))
	return installed_names


def ensureInstalledAsync():
	"""Run ensureInstalled() in a daemon background thread so NVDA startup never waits."""
	t = threading.Thread(target=ensureInstalled, name="NepaliReaderFontInstaller", daemon=True)
	t.start()
	return t
